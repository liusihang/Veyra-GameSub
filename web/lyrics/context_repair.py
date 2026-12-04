"""Restore unclear lyric cues from the unique gap between external lyric anchors."""
from collections import defaultdict
from collections import Counter
from difflib import SequenceMatcher
import argparse
import csv
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
import uuid

from reference_catalog import CREDIT, TIMESTAMPS, source_conflict
from server import Settings, connection, dumps, lyric_text, make_srt, now, validate_cues


def words(text):
    text = re.sub(r'\[[^\]]*\]|【[^】]*】', '', text)
    text = unicodedata.normalize('NFKD', text.casefold())
    text = ''.join(c for c in text if not unicodedata.combining(c)).replace("'", '').replace('’', '')
    return re.findall(r'[^\W_]+', text)


def context_candidates(cues, lines, targets):
    """Return source-supported text only; never infer or modify game timestamps."""
    targets = set(targets)
    source, source_line, starts, ends = [], [], [], []
    for index, line in enumerate(lines):
        starts.append(len(source))
        tokens = words(line)
        source.extend(tokens)
        source_line.extend([index] * len(tokens))
        ends.append(len(source) - 1)
    game, game_cue, lengths = [], [], {}
    for index, cue in enumerate(cues):
        if index in targets:
            continue
        tokens = words(cue['text'])
        lengths[index] = len(tokens)
        game.extend(tokens)
        game_cue.extend([index] * len(tokens))
    matches = defaultdict(list)
    for a, b, size in SequenceMatcher(None, game, source, autojunk=False).get_matching_blocks():
        for offset in range(size):
            matches[game_cue[a + offset]].append(b + offset)
    anchors = {i: positions for i, positions in matches.items()
               if len(positions) == lengths[i]
               and positions == list(range(positions[0], positions[-1] + 1))}

    def end_of_anchor(position):
        line = source_line[position]
        # A release may put an ad-lib on the preceding line, e.g. "(focus)".
        main = re.sub(r'(?:\s*\([^()]*\))+(?:\s*[.,!?])?\s*$', '', lines[line])
        if position >= starts[line] + len(words(main)) - 1:
            return ends[line]
        return position

    def missing_lines(left_end, right_start):
        begin = end_of_anchor(left_end) + 1
        if begin >= right_start or begin >= len(source):
            return []
        first, last = source_line[begin], source_line[right_start - 1]
        if begin != starts[first] or right_start - 1 != ends[last]:
            return []
        return list(range(first, last + 1))

    runs = []
    for index in sorted(targets):
        if runs and index == runs[-1][-1] + 1:
            runs[-1].append(index)
        else:
            runs.append([index])
    result = {}
    for run in runs:
        left, right = run[0] - 1, run[-1] + 1
        if left not in anchors or right not in anchors:
            for index in run:
                result[index] = dict(status='unresolved', reason='上下句不能同时可靠关联外部原词')
            continue
        selected = missing_lines(anchors[left][-1], anchors[right][0])
        if len(selected) != len(run):
            for index in run:
                result[index] = dict(status='unresolved', reason='外部缺句与待补字幕无法一一对应')
            continue
        # Repeated choruses can offer different missing words after the same anchors.
        left_words, right_words = words(cues[left]['text']), words(cues[right]['text'])
        left_positions = [i + len(left_words) - 1 for i in range(len(source) - len(left_words) + 1)
                          if source[i:i + len(left_words)] == left_words]
        right_positions = [i for i in range(len(source) - len(right_words) + 1)
                           if source[i:i + len(right_words)] == right_words]
        alternatives = set()
        for a in left_positions:
            for b in right_positions:
                if not a < b <= a + 100:
                    continue
                gap = missing_lines(a, b)
                if len(gap) == len(run):
                    alternatives.add(tuple(lines[i] for i in gap))
        if len(alternatives) != 1:
            for index in run:
                result[index] = dict(status='unresolved', reason='重复段落存在多个不同的外部补词候选')
            continue
        for index, line in zip(run, selected):
            result[index] = dict(status='candidate', reason='前后句与外部原词顺序唯一对应',
                                 text=lines[line], reference_line=line + 1,
                                 left_cue=left + 1, right_cue=right + 1)
    return result


def timed_rows(path):
    rows = []
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        match = TIMESTAMPS.match(line)
        if not match:
            continue
        text = line[match.end():].strip()
        if text and any(c.isalnum() for c in text) and not CREDIT.match(text):
            rows.append((re.findall(r'\[[^\]]+\]', match[0])[0], text))
    return rows


def recovered_translation(cues, index, proposal, reference, catalog, source_root):
    unclear = re.compile(r'听不清|无法辨|未辨|不清|unclear|unintelligible', re.I)
    repeated = [lyric_text(c['translation']) for i, c in enumerate(cues)
                if i != index and words(c['text']) == words(proposal['text'])
                and c['translation'] and not unclear.search(c['translation'])]
    if repeated:
        return Counter(repeated).most_common(1)[0][0], '沿用同一游戏录音中相同原词的现有译文'
    original, chinese = catalog.get('original'), catalog.get('chinese_translation')
    if (catalog.get('same_source_entry') and original and chinese and original['timed']
            and chinese['timed'] and original['url'] == reference['url']):
        a, b = (source_root / original['file']).resolve(), (source_root / chinese['file']).resolve()
        if not a.is_relative_to(source_root) or not b.is_relative_to(source_root):
            raise ValueError('译词文件不在已选择的来源目录内')
        originals, translations = timed_rows(a), timed_rows(b)
        if [text for _, text in originals] == reference['lines']:
            stamp = originals[proposal['reference_line'] - 1][0]
            linked = [text for time, text in translations if time == stamp]
            if len(linked) == 1:
                return lyric_text(linked[0]), '采用同一外部来源、同一时间标签对应的现成译词'
    prior = lyric_text(cues[index]['translation'])
    if prior and not unclear.search(prior):
        return prior, '保留现有译词'
    return '', '移除失效的听不清占位；中文译词留空待补'


def build_plan(db, review_rows, catalog, source_root):
    tracks, groups, outcomes, rejected = {}, defaultdict(list), [], {}
    for issue in review_rows:
        rid = issue['id']
        if rid not in tracks:
            row = db.execute('SELECT * FROM tracks WHERE id=?', (rid,)).fetchone()
            if row is None:
                raise ValueError(f'{rid}: 复核清单中的录音不在网站')
            tracks[rid] = dict(row)
        cues = json.loads(tracks[rid]['cues'])
        cue_id = f'{rid}-{int(issue["cue"]):04d}'
        index = next((i for i, c in enumerate(cues) if c['id'] == cue_id), None)
        item = {k: issue[k] for k in ['id', 'title', 'artist', 'cue', 'review_kind']}
        item.update(status='unresolved', reason='', index=index)
        outcomes.append(item)
        if index is None or not cues[index]['uncertain']:
            item.update(status='skipped', reason='字幕已改动或不再待复核，保持当前状态')
            continue
        item['old'] = cues[index]
        if issue['review_kind'] != 'unrecognized_lyrics':
            item.update(status='timing_review', reason='时间问题不通过歌词上下文自动修复')
            continue
        groups[rid].append(item)
    for rid, items in groups.items():
        track = tracks[rid]
        reference = json.loads(track['lyric_reference']) if track['lyric_reference'] else None
        conflict = source_conflict(reference) if reference else ''
        if not reference or conflict:
            for item in items:
                item['reason'] = conflict or '没有可用的外部原词'
                if conflict:
                    item.update(status='source_rejected', source=reference['source'], url=reference['url'])
            if conflict:
                rejected[rid] = conflict
            continue
        cues = json.loads(track['cues'])
        candidates = context_candidates(cues, reference['lines'], [item['index'] for item in items])
        for item in items:
            proposal = candidates[item['index']]
            item.update(proposal, source=reference['source'], url=reference['url'])
            if proposal['status'] == 'candidate':
                translation, reason = recovered_translation(cues, item['index'], proposal, reference,
                                                            catalog.get(rid, {}), source_root)
                item.update(new={**item['old'], 'text': proposal['text'], 'translation': translation},
                            translation_reason=reason)
    return dict(tracks=tracks, outcomes=outcomes, rejected=rejected)


def apply_plan(db, plan):
    """Create auditable accepted revisions; preserve cue IDs, times and review flags."""
    changed = defaultdict(list)
    for item in plan['outcomes']:
        if item['status'] == 'candidate':
            changed[item['id']].append(item)
    db.execute('BEGIN IMMEDIATE')
    for rid in changed.keys() | plan['rejected'].keys():
        current = db.execute('SELECT * FROM tracks WHERE id=?', (rid,)).fetchone()
        before = plan['tracks'][rid]
        if any(current[k] != before[k] for k in ['revision', 'cues', 'lyric_reference', 'review_policy']):
            raise ValueError(f'{rid}: 生成方案后网站已有新改动，停止写入')
    for rid, items in changed.items():
        track = plan['tracks'][rid]
        cues = json.loads(track['cues'])
        for item in items:
            assert {k: v for k, v in item['old'].items() if k not in {'text', 'translation'}} == {
                k: v for k, v in item['new'].items() if k not in {'text', 'translation'}}
            cues[item['index']] = item['new']
        validate_cues(cues, track['duration_ms'])
        revision, timestamp = track['revision'] + 1, now()
        note = plan.get('notes', {}).get(rid)
        if not note:
            note = '按前后句与外部原词唯一对应补齐：' + '、'.join(
                f'第 {i["index"] + 1} 句（原词第 {i["reference_line"]} 行）' for i in items)
            note += '\n' + items[0]['url']
        db.execute('''INSERT INTO submissions
            (id,track_id,base_revision,base_cues,cues,author,note,status,created_at,reviewed_at,
             reviewer_note,accepted_revision,kind,review_policy)
            VALUES (?,?,?,?,?,?,?,'accepted',?,?,?,?,?,?)''',
            (uuid.uuid4().hex, rid, track['revision'], track['cues'], dumps(cues), plan.get('author', '自动上下文补词'), note,
             timestamp, timestamp, plan.get('reviewer_note', '用户授权批量推断；未作听音校时验收；现有时间与待复核小旗保留。'),
             revision, plan.get('kind', 'context_repair'), track['review_policy']))
        db.execute('''UPDATE tracks SET cues=?,revision=?,lyrics_checked=0,timing_checked=0,
            uncertain_count=? WHERE id=?''', (dumps(cues), revision, sum(c['uncertain'] for c in cues), rid))
    for rid in plan['rejected']:
        db.execute("UPDATE tracks SET lyric_reference='',reference_url=NULL WHERE id=?", (rid,))
    return len(changed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', type=Path, default=Settings().state)
    parser.add_argument('--review', type=Path, required=True)
    parser.add_argument('--sources', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    settings = Settings(state=args.state)
    source_root = args.sources.resolve()
    catalog = {rid: row for row in map(json.loads, (source_root / '逐曲交付.jsonl').read_text().splitlines())
               for rid in row['ids']}
    with args.review.open(encoding='utf-8-sig', newline='') as file:
        review_rows = list(csv.DictReader(file, delimiter='\t'))
    args.output.mkdir(parents=True, exist_ok=False)
    with connection(settings) as db:
        plan = build_plan(db, review_rows, catalog, source_root)
        summary = dict(review_rows=len(review_rows), outcomes=dict(Counter(i['status'] for i in plan['outcomes'])),
                       source_rejected=plan['rejected'], applied=args.apply,
                       timing_and_review_flags_unchanged=True, backup=None, changed_recordings=0)
        summary['recoverable_rows'] = sum(i['status'] == 'candidate' for i in plan['outcomes'])
        summary['remaining_lyric_issues'] = sum(i['review_kind'] == 'unrecognized_lyrics' and
                                              i['status'] != 'candidate' for i in plan['outcomes'])
        if args.apply:
            backup = settings.state / 'backups' / f'before-context-repair-{datetime.now():%Y%m%d-%H%M%S}.sqlite3'
            backup.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(backup) as saved:
                db.backup(saved)
            summary['backup'] = str(backup.resolve())
            summary['changed_recordings'] = apply_plan(db, plan)
            summary['outcomes']['text_restored_timing_review'] = summary['outcomes'].pop('candidate', 0)
    fields = ['id', 'title', 'artist', 'cue', 'review_kind', 'status', 'reason', 'source', 'url',
              'reference_line', 'left_cue', 'right_cue', 'old_text', 'new_text', 'old_translation',
              'new_translation', 'translation_reason', 'start_ms', 'end_ms']
    with (args.output / 'review-results.tsv').open('w', encoding='utf-8-sig', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=fields, delimiter='\t')
        writer.writeheader()
        for item in plan['outcomes']:
            old, new = item.get('old', {}), item.get('new', item.get('old', {}))
            out = {k: item.get(k, '') for k in fields}
            out.update(old_text=old.get('text', ''), new_text=new.get('text', ''),
                       old_translation=old.get('translation', ''), new_translation=new.get('translation', ''),
                       start_ms=old.get('start_ms', ''), end_ms=old.get('end_ms', ''))
            if args.apply and item['status'] == 'candidate':
                out['status'] = 'text_restored_timing_review'
            writer.writerow(out)
    (args.output / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')
    if args.apply:
        (args.output / 'corrected-srt').mkdir()
        with connection(settings) as db:
            for rid in {i['id'] for i in plan['outcomes'] if i['status'] == 'candidate'}:
                cues = json.loads(db.execute('SELECT cues FROM tracks WHERE id=?', (rid,)).fetchone()[0])
                (args.output / 'corrected-srt' / f'{rid}.srt').write_text(make_srt(cues, True))
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
