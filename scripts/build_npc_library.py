"""Build an offline NPC library compatible with GameSub's radio matcher.

Fingerprints use unique source clips; analysis groups and translation variants
remain separate metadata. No ASR, translation API, or installed library writes.
"""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import time
import zipfile

import numpy as np
import soundfile as sf

from gamesub.config import Config
from gamesub.fingerprint import Library, mono
from gamesub.police_fingerprint import fast_analyzer
from gamesub.vendor.landmark import Analyzer, landmarks2hashes

ROOT = Path(__file__).resolve().parents[1]
CATEGORIES = ['单方长篇', '双向及群体场景分段', '短句往返', '未配对及场景发言素材']
ANALYZER = None


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.part')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    temporary.replace(path)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def jsonl(path):
    with path.open() as stream:
        return [json.loads(line) for line in stream if line.strip()]


def prepare(source, translations, work):
    source_file = source / '全部源片段转录.jsonl'
    translation_file = translations / '全部分组中英对照.jsonl'
    group_file = ROOT / 'local/npc-group-translation-terra-20261204/groups.jsonl'
    inventory_file = source / '资源清单.json'
    sources = {r['audio_id']: r for r in jsonl(source_file)}
    groups = {r['analysis_id']: r for r in jsonl(group_file)}
    translated = {r['analysis_id']: r for r in jsonl(translation_file)}
    inventory = {r['audio_id']: r for r in json.loads(inventory_file.read_text())['resources']}
    assert len(sources) == len(inventory) == 32746 and sources.keys() == inventory.keys()
    assert len(groups) == len(translated) == 13662 and groups.keys() == translated.keys()
    identity = {str(p): sha(p) for p in [source_file, translation_file, group_file, inventory_file]}
    signature = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    rank = lambda g: (CATEGORIES.index(g['category']), -len(g['clip_texts']), g['analysis_id'])
    canonical = {}
    clips, variants, group_rows = [], [], []
    chosen = {}
    all_variants = defaultdict(set)
    for group in sorted(groups.values(), key=rank):
        gid = group['analysis_id']
        tr = translated[gid]
        assert tr['complete'] and tr['model'] == 'gpt-6.1-terra' and tr['reasoning_effort'] == 'xhigh'
        assert len(tr['lines']) == len(group['translation_rows'])
        group_rows.append((gid, group['category'], group['kind'], group['title'], group['duration_seconds'], group['arrangement']))
        offset_samples = 0
        starts = {}
        for position, clip in enumerate(group['clip_texts'], 1):
            aid = clip['audio_id']
            duration = sources[aid]['duration_seconds']
            start = offset_samples / 48000
            starts[position] = start
            clips.append((gid, position, aid, clip['role'], clip['voice'], clip['part'], clip['take'], start, start + duration))
            canonical.setdefault(aid, (gid, position))
            offset_samples += round(duration * 48000) + 14400
        assert abs((offset_samples - 14400) / 48000 - group['duration_seconds']) < 1 / 48000
        for row, original in zip(tr['lines'], group['translation_rows'], strict=True):
            assert {key: row[key] for key in original} == original
            aid, number = row['audio_id'], row['source_cue_number']
            src = sources[aid]['cues'][number - 1]
            assert src['source_text'] == row['source_text'] and row['zh'].strip()
            assert abs(row['start_time'] - starts[row['clip_position']] - src['start_time']) <= .00101
            assert abs(row['end_time'] - starts[row['clip_position']] - src['end_time']) <= .00101
            assert 0 <= src['start_time'] < src['end_time'] <= sources[aid]['duration_seconds'] + .001
            variants.append((gid, row['clip_position'], aid, number, row['role'], row['start_time'], row['end_time'], row['zh'], row['note']))
            all_variants[aid, number].add(row['zh'])
            if canonical[aid] == (gid, row['clip_position']):
                chosen[aid, number] = row
    expected = {(aid, i + 1) for aid, source_row in sources.items() for i in range(len(source_row['cues']))}
    assert expected == chosen.keys() == all_variants.keys()
    assert canonical.keys() == sources.keys()
    records = []
    for n, (aid, source_row) in enumerate(sources.items(), 1):
        info = dict(inventory[aid], source_audio=source_row['source_audio'],
                    refs=[dict(category='npc_ambient', kind=source_row['resource_family'])],
                    canonical_group=canonical[aid][0], canonical_clip_position=canonical[aid][1],
                    subtitle_edition=dict(model='gpt-6.1-terra', reasoning_effort='xhigh', human_listening_reviewed=False),
                    speaker_roles_internal_only=True)
        records.append(dict(n=n, audio_id=aid, source=source_row, info=info))
    summary = dict(source_audio_clips=len(records), source_hours=sum(r['duration_seconds'] for r in sources.values()) / 3600,
                   analysis_groups=len(groups), group_clip_occurrences=len(clips), unique_source_cues=len(chosen),
                   group_cue_occurrences=len(variants), source_clips_without_asr=sum(not r['cues'] for r in sources.values()),
                   cues_with_different_group_translations=sum(len(v) > 1 for v in all_variants.values()),
                   canonical_translation_rule='单方长篇、结构化多人分段、短句往返、未配对素材；同类别优先完整长组，最后按组号。每段音频全部 cues 选自同一组位置。',
                   input_signature=signature, input_files=identity)
    dump(work / 'input-summary.json', summary)
    return records, clips, variants, group_rows, chosen, summary


def probe(records, work, cfg):
    selected = []
    for family in sorted({r['source']['resource_family'] for r in records}):
        candidates = sorted([r for r in records if r['source']['resource_family'] == family], key=lambda r: r['source']['duration_seconds'])
        selected.extend([candidates[0], candidates[-1]])
    evidence = []
    for record in selected:
        pcm, rate = sf.read(record['source']['source_audio'], dtype='float32', always_2d=True)
        y = mono(pcm, rate, cfg.rate)
        ordinary = Analyzer(cfg.density)
        fast = fast_analyzer(cfg.density)
        stock_hashes = landmarks2hashes(ordinary.peaks2landmarks(ordinary.find_peaks(y, cfg.rate)))
        fast_hashes = landmarks2hashes(fast.peaks2landmarks(fast.find_peaks(y, cfg.rate)))
        assert np.array_equal(stock_hashes, fast_hashes), record['audio_id']
        assert abs(len(pcm) / rate - record['source']['duration_seconds']) < 1 / rate
        evidence.append(dict(audio_id=record['audio_id'], family=record['source']['resource_family'],
                             duration=len(pcm) / rate, hashes=len(stock_hashes), exact_stock_hashes=True))
    dump(work / 'stock-compatibility.json', dict(complete=True, cases=evidence, signature=cfg.signature()))
    print(json.dumps({'stock_compatibility_cases_passed': len(evidence)}), flush=True)


def initialize_worker():
    global ANALYZER
    ANALYZER = fast_analyzer(Config.load(ROOT / 'engine.json').density)


def extract(record):
    cfg = Config.load(ROOT / 'engine.json')
    pcm, rate = sf.read(record['source']['source_audio'], dtype='float32', always_2d=True)
    assert len(pcm)
    duration = len(pcm) / rate
    assert abs(duration - record['source']['duration_seconds']) < 1 / rate, record['audio_id']
    checksum = hashlib.sha256(f'{rate}:{pcm.shape}:'.encode() + pcm.astype('<f4', copy=False).tobytes()).hexdigest()
    y = mono(pcm, rate, cfg.rate)
    hashes = landmarks2hashes(ANALYZER.peaks2landmarks(ANALYZER.find_peaks(y, cfg.rate)))
    return record['n'], duration, checksum, np.unique(hashes, axis=0)


def make_database(path, records, clips, variants, group_rows, chosen, summary, cfg, workers, work):
    temporary = path.with_name(path.name + '.building')
    if path.exists():
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT value FROM meta WHERE key='npc_input_signature'").fetchone() == (summary['input_signature'],)
            assert db.execute("SELECT value FROM meta WHERE key='npc_build_phase'").fetchone() == ('complete',)
        return
    lib = Library(temporary, cfg)
    db = lib.db
    db.executescript('PRAGMA journal_mode=DELETE; PRAGMA synchronous=NORMAL; PRAGMA cache_size=-98304; PRAGMA temp_store=FILE;')
    previous = db.execute("SELECT value FROM meta WHERE key='npc_input_signature'").fetchone()
    if previous:
        assert previous == (summary['input_signature'],)
        assert db.execute('PRAGMA quick_check').fetchone() == ('ok',)
    else:
        with db:
            db.executescript('''
              CREATE TABLE unsorted(h INTEGER,n INTEGER,t INTEGER);
              CREATE TABLE npc_group(id TEXT PRIMARY KEY,category TEXT,kind TEXT,title TEXT,duration REAL,arrangement TEXT);
              CREATE TABLE npc_group_clip(group_id TEXT,position INTEGER,n INTEGER,role TEXT,voice TEXT,part INTEGER,take INTEGER,a REAL,b REAL,PRIMARY KEY(group_id,position));
              CREATE INDEX npc_clip_track ON npc_group_clip(n);
              CREATE TABLE npc_group_cue(group_id TEXT,position INTEGER,n INTEGER,cue_number INTEGER,role TEXT,a REAL,b REAL,zh TEXT,note TEXT,PRIMARY KEY(group_id,position,cue_number));
              CREATE INDEX npc_variant_track ON npc_group_cue(n,cue_number);
              CREATE TABLE npc_cue_origin(n INTEGER,cue_number INTEGER,group_id TEXT,position INTEGER,role TEXT,note TEXT,PRIMARY KEY(n,cue_number));
              CREATE TABLE npc_fp_state(n INTEGER PRIMARY KEY,duration REAL,pcm_sha256 TEXT,hash_count INTEGER,canonical_n INTEGER);
              CREATE TABLE npc_audio_alias(n INTEGER PRIMARY KEY,canonical_n INTEGER,pcm_sha256 TEXT);
            ''')
            by_id = {r['audio_id']: r['n'] for r in records}
            db.executemany('INSERT INTO tracks(n,id,title,duration,info) VALUES(?,?,?,?,?)',
                           [(r['n'], r['audio_id'], 'NPC闲聊 · ' + r['source']['original_name'], r['source']['duration_seconds'], json.dumps(r['info'], ensure_ascii=False)) for r in records])
            db.executemany('INSERT INTO npc_group VALUES(?,?,?,?,?,?)', group_rows)
            db.executemany('INSERT INTO npc_group_clip VALUES(?,?,?,?,?,?,?,?,?)',
                           [(gid, position, by_id[aid], role, voice, part, take, a, b) for gid, position, aid, role, voice, part, take, a, b in clips])
            db.executemany('INSERT INTO npc_group_cue VALUES(?,?,?,?,?,?,?,?,?)',
                           [(gid, position, by_id[aid], num, role, a, b, zh, note) for gid, position, aid, num, role, a, b, zh, note in variants])
            for record in records:
                n, aid = record['n'], record['audio_id']
                for number, cue in enumerate(record['source']['cues'], 1):
                    row = chosen[aid, number]
                    db.execute('INSERT INTO cue VALUES(?,?,?,?,?,NULL)', (n, cue['start_time'], cue['end_time'], cue['source_text'], row['zh']))
                    db.execute('INSERT INTO npc_cue_origin VALUES(?,?,?,?,?,?)', (n, number, record['info']['canonical_group'], row['clip_position'], row['role'], row['note']))
            db.executemany('INSERT INTO meta VALUES(?,?)', [('npc_input_signature', summary['input_signature']), ('npc_build_phase', 'extracting'),
                          ('npc_input_summary', json.dumps(summary, ensure_ascii=False)), ('speaker_roles_internal_only', 'true')])
    state = db.execute('SELECT n,pcm_sha256,canonical_n FROM npc_fp_state').fetchall()
    done = {n for n, _, _ in state}
    seen_pcm = {pcm: n for n, pcm, canonical in state if n == canonical}
    # Process subtitle-bearing clips first so an identical empty-ASR alias cannot hide captions.
    pending = sorted([r for r in records if r['n'] not in done], key=lambda r: (not bool(r['source']['cues']), -len(r['source']['text']), r['audio_id']))
    started = time.monotonic()
    completed = len(done)
    if pending:
        with ProcessPoolExecutor(max_workers=workers, initializer=initialize_worker) as pool:
            # Consume each bounded batch in priority order for deterministic alias selection.
            for begin in range(0, len(pending), workers * 8):
                batch = pending[begin:begin + workers * 8]
                with db:
                    for n, duration, pcm_sha, hashes in pool.map(extract, batch):
                        canonical = seen_pcm.setdefault(pcm_sha, n)
                        if n == canonical:
                            db.executemany('INSERT INTO unsorted VALUES(?,?,?)', ((int(h), n, int(t)) for t, h in hashes))
                        else:
                            db.execute('INSERT INTO npc_audio_alias VALUES(?,?,?)', (n, canonical, pcm_sha))
                        db.execute('INSERT INTO npc_fp_state VALUES(?,?,?,?,?)', (n, duration, pcm_sha, len(hashes), canonical))
                completed += len(batch)
                progress = dict(stage='extracting', completed=completed, target=len(records), workers=workers,
                                elapsed_seconds=round(time.monotonic() - started, 1))
                dump(work / 'progress.json', progress)
                if completed // 1000 != (completed - len(batch)) // 1000 or completed == len(records):
                    print(json.dumps(progress), flush=True)
    phase = db.execute("SELECT value FROM meta WHERE key='npc_build_phase'").fetchone()[0]
    if phase == 'extracting':
        dump(work / 'progress.json', dict(stage='sorting_fingerprints', completed=len(records), target=len(records)))
        print(json.dumps({'stage': 'sorting_fingerprints'}), flush=True)
        with db:
            db.execute('INSERT OR IGNORE INTO fp SELECT h,n,t FROM unsorted ORDER BY h,n,t')
            db.execute('DROP TABLE unsorted')
            db.execute("UPDATE meta SET value='sorted' WHERE key='npc_build_phase'")
    dump(work / 'progress.json', dict(stage='compacting_database', completed=len(records), target=len(records)))
    print(json.dumps({'stage': 'compacting_database'}), flush=True)
    db.execute('VACUUM')
    with db:
        db.execute("UPDATE meta SET value='complete' WHERE key='npc_build_phase'")
    assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
    db.close()
    temporary.replace(path)


def validate_database(path, records, variants, summary, cfg, work):
    lib = Library(path, cfg, readonly=True)
    db = lib.db
    assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
    counts = {table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in
              ['tracks', 'cue', 'fp', 'npc_group', 'npc_group_clip', 'npc_group_cue', 'npc_cue_origin', 'npc_fp_state', 'npc_audio_alias']}
    assert counts['tracks'] == counts['npc_fp_state'] == summary['source_audio_clips']
    assert counts['cue'] == counts['npc_cue_origin'] == summary['unique_source_cues']
    assert counts['npc_group'] == summary['analysis_groups']
    assert counts['npc_group_clip'] == summary['group_clip_occurrences'] and counts['npc_group_cue'] == len(variants)
    expected_fp = db.execute('SELECT sum(hash_count) FROM npc_fp_state WHERE n=canonical_n').fetchone()[0]
    assert counts['fp'] == expected_fp
    assert db.execute('SELECT count(*) FROM cue WHERE speaker IS NOT NULL').fetchone()[0] == 0
    assert db.execute('SELECT count(*) FROM fp WHERE n NOT IN (SELECT n FROM tracks)').fetchone()[0] == 0
    persisted_cues = defaultdict(list)
    for n, a, b, src, zh, speaker in db.execute('SELECT n,a,b,src,zh,speaker FROM cue ORDER BY n,a'):
        assert zh.strip() and not zh.startswith(('[A] ', '[B] '))
        persisted_cues[n].append((a, b, src, zh))
    variant_by_key = {(gid, pos, num): (aid, role, a, b, zh, note) for gid, pos, aid, num, role, a, b, zh, note in variants}
    id_by_n = {r['n']: r['audio_id'] for r in records}
    for gid, pos, n, num, role, a, b, zh, note in db.execute('SELECT * FROM npc_group_cue'):
        assert variant_by_key[gid, pos, num] == (id_by_n[n], role, a, b, zh, note)
    for record in records:
        rows = persisted_cues[record['n']]
        assert len(rows) == len(record['source']['cues'])
        for actual, original in zip(rows, record['source']['cues'], strict=True):
            assert actual[:3] == (original['start_time'], original['end_time'], original['source_text'])
    canonical = dict(db.execute('SELECT n,canonical_n FROM npc_fp_state'))
    sample = []
    for family in sorted({r['source']['resource_family'] for r in records}):
        candidates = sorted([r for r in records if r['source']['resource_family'] == family and r['source']['cues']], key=lambda r: (r['source']['duration_seconds'], r['audio_id']))
        for low, high, count in [(0, 1.5, 3), (1.5, 3, 3), (3, 100, 6)]:
            bucket = [r for r in candidates if low <= r['source']['duration_seconds'] < high]
            if bucket:
                sample.extend(bucket[i] for i in sorted(set(np.linspace(0, len(bucket) - 1, min(count, len(bucket)), dtype=int))))
    rng = np.random.default_rng(20261204)
    cases = []
    for record in sample:
        duration = record['source']['duration_seconds']
        start = .137 if duration > 3.5 else 0.
        length = min(cfg.window, duration - start - .02)
        with sf.SoundFile(record['source']['source_audio']) as audio:
            audio.seek(round(start * audio.samplerate))
            pcm = audio.read(round(length * audio.samplerate), dtype='float32', always_2d=True)
            y = mono(pcm, audio.samplerate, cfg.rate)
            endpoint = audio.tell() / audio.samplerate
        expected = id_by_n[canonical[record['n']]]
        for kind, query in [('clean', y), ('noise_12dB', y + rng.normal(0, max(1e-7, float(np.sqrt(np.mean(y*y)))) * 10**(-12/20), len(y)).astype('float32'))]:
            began = time.monotonic()
            match = lib.match(query, endpoint)
            correct = bool(match and match.audio_id == expected and abs(match.offset_seconds - endpoint) <= .15)
            cases.append(dict(audio_id=record['audio_id'], expected_audio_id=expected, family=record['source']['resource_family'],
                              source_duration=duration, kind=kind, correct=correct, result=asdict(match) if match else None,
                              expected_offset=endpoint, query_ms=round((time.monotonic()-began)*1000, 1)))
    negatives = []
    for kind, y in [('silence', np.zeros(round(cfg.window*cfg.rate), dtype='float32'))] + [('noise', rng.normal(0, .04, round(cfg.window*cfg.rate)).astype('float32')) for _ in range(8)]:
        match = lib.match(y, cfg.window)
        negatives.append(dict(kind=kind, correct=match is None, result=asdict(match) if match else None))
    assert all(r['correct'] for r in negatives), 'Negative-control false positive'
    assert any(r['correct'] for r in cases if r['kind'] == 'clean' and r['source_duration'] >= 3)
    strata = {}
    for kind in ['clean', 'noise_12dB']:
        for low, high in [(0, 1.5), (1.5, 3), (3, 100)]:
            rows = [r for r in cases if r['kind'] == kind and low <= r['source_duration'] < high]
            strata[f'{kind}:{low}-{high}s'] = dict(tested=len(rows), correct=sum(r['correct'] for r in rows),
                                                  no_match=sum(r['result'] is None for r in rows),
                                                  wrong_match=sum(r['result'] is not None and not r['correct'] for r in rows))
    fp_empty = db.execute('SELECT count(*) FROM npc_fp_state WHERE hash_count=0').fetchone()[0]
    fp_weak = db.execute('SELECT count(*) FROM npc_fp_state WHERE hash_count<?', (cfg.min_votes,)).fetchone()[0]
    receipt = dict(complete=True, tables=counts, fingerprint_signature=cfg.signature(), source_audio_clips=len(records),
                   tracks_without_hashes=fp_empty, tracks_below_min_votes=fp_weak, subtitle_text_and_local_times_verified=True,
                   all_group_translation_variants_preserved=True, display_role_prefixes=False, internal_roles_retained=True,
                   stock_matcher=True, match_test_summary=strata, negative_controls=negatives,
                   runtime_installation_performed=False, physical_game_capture_verified=False, database_sha256=sha(path))
    dump(work / 'recognition-cases.json', cases)
    dump(work / 'verification.json', receipt)
    lib.db.close()
    print(json.dumps(receipt, ensure_ascii=False), flush=True)
    return receipt


def publish(path, delivery, summary, receipt, cfg, work):
    delivery.mkdir(parents=True, exist_ok=True)
    target = delivery / 'GameSub' / path.name
    target.parent.mkdir(exist_ok=True)
    if not target.exists() or sha(target) != receipt['database_sha256']:
        temporary = target.with_name(target.name + '.part')
        shutil.copyfile(path, temporary)
        assert sha(temporary) == receipt['database_sha256']
        temporary.replace(target)
    cfg.save(delivery / 'GameSub/engine.json')
    for name in ['input-summary.json', 'stock-compatibility.json', 'recognition-cases.json', 'verification.json']:
        shutil.copyfile(work / name, delivery / name)
    archive_path = delivery / 'NPC_library_CHS.zip'
    temporary = work / 'NPC_library_CHS.zip.part'
    with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        archive.write(path, 'GameSub/' + path.name)
        archive.write(delivery / 'GameSub/engine.json', 'GameSub/engine.json')
    shutil.copyfile(temporary, archive_path.with_suffix('.zip.part'))
    archive_path.with_suffix('.zip.part').replace(archive_path)
    readme = f'''# NPC 路人音频指纹库（简体中文）

数据库：[GameSub/{path.name}](GameSub/{path.name})；打包下载：[NPC_library_CHS.zip](NPC_library_CHS.zip)。

收录 {summary['source_audio_clips']:,} 段源音频、{summary['source_hours']:.2f} 小时、{summary['unique_source_cues']:,} 条中英字幕；保留 {summary['analysis_groups']:,} 个分析组及 {summary['group_cue_occurrences']:,} 条组内字幕映射。每个源片段使用自己的局部时间轴，分析组的拼接顺序不会被当作游戏固定播放顺序。

默认译文优先取完整长组，其次取结构化多人分段、短句往返和未配对素材。同一源句在各组中的全部译文保留于 npc_group_cue。原英文和简中译稿均不重写。机器译稿，未全量人工听校。

指纹格式与电台相同，参数签名 `{cfg.signature()}`。标准 tracks/fp/cue 表可由现有 gamesub.fingerprint.Library 读取。完全相同的 PCM 只保留一套指纹，别名在 npc_audio_alias 中保留；所有源 audio_id 和原组关系仍可查询。

实际生成 {receipt['tables']['fp']:,} 条指纹；{receipt['tracks_without_hashes']} 段未生成有效地标，{receipt['tracks_below_min_votes']} 段的指纹条数少于默认 9 票门槛（包含前述无地标片段）。所有片段的元数据仍保留；收录数量不等于可实时稳定识别的数量。

字幕 src/zh 不含 A/B 显示前缀，cue.speaker 留空；A/B、声线及片段关系保留在 npc_group_clip、npc_group_cue 和 npc_cue_origin，供未来映射为路人甲乙丙丁。

独立 GameSub 使用 `--db /实际路径/GameSub/{path.name} --config /实际路径/GameSub/engine.json`。当前 Veyra 源码按界面简繁优先查找 Radio_library_CHS.sqlite 或 Radio_library_CHT.sqlite，并兼容 library.sqlite；自动查找名单不含 NPC_library_CHS.sqlite。本次交付为独立 NPC 库，应用端尚未接入。需要同时识别电台与 NPC 时，应另做合并或多库接入。

短音频可能不足以满足现有实时引擎的 1.5 秒预热和连续确认要求。数据库保留全部源片段，实际测试结果见 [verification.json](verification.json) 和 [recognition-cases.json](recognition-cases.json)。本次不把原音回放测试当作实机混音验收。

数据库 SHA256：`{receipt['database_sha256']}`。
'''
    (delivery / '使用说明.md').write_text(readme)
    dump(work / 'progress.json', dict(stage='complete', complete=True, delivery=str(delivery), database=str(target),
                                     database_sha256=receipt['database_sha256'], source_audio_clips=summary['source_audio_clips']))
    print(json.dumps({'stage': 'complete', 'database': str(target), 'zip': str(archive_path)}, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--translations', type=Path, required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--delivery', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=6)
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    cfg = Config.load(ROOT / 'engine.json')
    records, clips, variants, group_rows, chosen, summary = prepare(args.source, args.translations, args.work)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    probe(records, args.work, cfg)
    database = args.work / 'NPC_library_CHS.sqlite'
    make_database(database, records, clips, variants, group_rows, chosen, summary, cfg, args.workers, args.work)
    dump(args.work / 'progress.json', dict(stage='verifying', complete=False))
    receipt = validate_database(database, records, variants, summary, cfg, args.work)
    publish(database, args.delivery, summary, receipt, cfg, args.work)


if __name__ == '__main__':
    main()
