"""Prepare finite police-radio translation inputs, retaining every grammar line.

This prepares text, references and an OfficeCLI workbook. It neither translates
nor guesses audio addresses. The output directory must not already exist.
"""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import unicodedata


ROOT = Path(__file__).resolve().parents[1]
GRAMMAR = ROOT / 'local/police-dispatch-data/dispatch/dispatch.json'
TM = ROOT / 'local/localization-memory/gta6.sqlite'
MARKUP = re.compile(r'~([^~\n]{1,120})~')
TIME_MARK = re.compile(r'~sl:[^~]+~', re.I)
WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)?", re.U)


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def jsonl(path, rows):
    with path.open('w') as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + '\n')


def clean(text):
    def token(match):
        name = match[1].casefold()
        return '' if name in {'s', 'b', 'w', 'r', 'g', 'y', 't', 'h', 'u', 'o', 'p', 'c'} or name.startswith('fo') else ' '
    return ' '.join(MARKUP.sub(token, text or '').split())


def normalized(text):
    text = unicodedata.normalize('NFKC', clean(text)).replace('’', "'").casefold()
    return ' '.join(WORD.findall(text))


def part_key(parts):
    return tuple((p['kind'], p.get('text') if p['kind'] == 'literal' else p['slot_hash']) for p in parts)


def limited(values, limit=3):
    values = list(dict.fromkeys(values))
    return '\n'.join(values[:limit]) + (f'\n另 {len(values) - limit} 项，见 JSON' if len(values) > limit else '')


def reference_group(names):
    names = ' '.join(names)
    if any(word in names for word in ('area', 'street', 'building', 'bridge', 'banks', 'gas stations', 'metro station', 'military base', 'parking structure', 'compound location', 'coast guard building')):
        return '地点与建筑'
    if any(word in names for word in ('speed', 'direction', 'lane', 'turn direction')):
        return '方向与速度'
    if any(word in names for word in ('automobile', 'aircraft', 'motorcycle', 'motorcylce', 'bicycle', 'boat', 'vehicle', 'tire')):
        return '车辆与载具'
    if any(word in names for word in ('crime', 'weapon', 'alarm', 'gang')):
        return '警情与危险'
    if any(word in names for word in ('clothing', 'headgear', 'color', 'height', 'build', 'age', 'ethnicity', 'gender', 'hair')):
        return '外观与人物'
    if any(word in names for word in ('unit', 'channel', 'district', 'caller')):
        return '呼号与称谓'
    return '语法词与其他'


def collect(grammar):
    units = {}
    occurrences = []
    for g in grammar['grammars']:
        roots = {name.casefold() for name in g['root_events']}
        for rule in g['rules']:
            by_line = defaultdict(list)
            for item in rule.get('lookup_map', []):
                by_line[item['line_index']].append(item)
            for index, line in enumerate(rule['lines']):
                has_slots = any(p['kind'] == 'slot' for p in line['parts'])
                kind = 'template' if not rule['is_lookup_table'] or has_slots else 'term'
                # A short lookup token may need a different Chinese form in
                # another slot (e.g. a pronoun's "is" versus "has" form).
                key = (kind, rule['name'].casefold() if kind == 'term' else '', part_key(line['parts']))
                if key not in units:
                    units[key] = dict(kind=kind, source_text=line['template'],
                                      translated_text='', parts=line['parts'],
                                      slot_names=[p['slot_name'] for p in line['parts'] if p['kind'] == 'slot'],
                                      occurrences=[], official_candidates=[])
                source = dict(entry_id=g['entry_id'], rule_hash=rule['key_hash'],
                              rule_name=rule['name'], line_index=index,
                              is_lookup_table=rule['is_lookup_table'],
                              is_root_event=rule['name'].casefold() in roots,
                              required_slots=line.get('required_slots', []),
                              lookup_keys=by_line[index])
                units[key]['occurrences'].append(source)
                occurrences.append((key, source))
    result = sorted(units.values(), key=lambda u: (u['kind'], u['source_text'].casefold(), repr(part_key(u['parts']))))
    counters = Counter()
    for unit in result:
        counters[unit['kind']] += 1
        unit['unit_id'] = f"{unit['kind']}_{counters[unit['kind']]:04}"
        unit['rule_names'] = sorted({o['rule_name'] for o in unit['occurrences']})
        unit['category'] = reference_group(unit['rule_names']) if unit['kind'] == 'term' else '句型与辅助片段'
        unit['audio_link_status'] = 'not_confirmed'
    assert sum(len(u['occurrences']) for u in result) == grammar['summary']['templates']
    return result


def match_official(units):
    candidates = defaultdict(list)
    for unit in units:
        if not unit['slot_names'] and normalized(unit['source_text']):
            candidates[normalized(unit['source_text'])].append(unit)
    grouped = defaultdict(dict)
    connection = sqlite3.connect(f'file:{TM}?mode=ro', uri=True)
    rows = 0
    for table, label, english, hans, hant in connection.execute('SELECT table_id,label_hash,american,chinesesimp,chinesetrad FROM tm WHERE american IS NOT NULL AND american != ""'):
        rows += 1
        if not hans and not hant:
            continue
        matches = [(normalized(english), 'whole_text', None, english)]
        if TIME_MARK.search(english):
            matches += [(normalized(part), 'timed_source_segment', i, part)
                        for i, part in enumerate(TIME_MARK.split(english)) if normalized(part)]
        for key, method, segment, match_text in matches:
            for unit in candidates.get(key, []):
                variant_key = (hans, hant, method)
                variants = grouped[unit['unit_id']]
                if variant_key not in variants:
                    variants[variant_key] = dict(zh_hans=hans, zh_hant=hant,
                                                 zh_hans_display=clean(hans),
                                                 match_method=method, source_records=[])
                variants[variant_key]['source_records'].append(dict(
                    table_id=table, label_hash=label, american=english,
                    matched_source_text=match_text, source_segment_index=segment))
    connection.close()
    for unit in units:
        unit['official_candidates'] = list(grouped[unit['unit_id']].values())
        if not any(p['kind'] == 'slot' for p in unit['parts']) and not re.search(r'[^\W_]', unit['source_text'], re.U):
            unit['status'] = 'keep_literal'
            unit['translated_text'] = unit['source_text']
        elif unit['kind'] == 'term' and re.fullmatch(r'[\d\s.,/#-]+', unit['source_text'] or ' '):
            unit['status'] = 'keep_literal'
            unit['translated_text'] = unit['source_text']
        elif any(c['zh_hans'] for c in unit['official_candidates']):
            unit['status'] = 'official_candidate_review'
        else:
            unit['status'] = 'needs_translation'
    return rows


def add_glossary_refs(units):
    terms = {}
    for unit in units:
        if unit['kind'] != 'term' or unit['category'] not in ('地点与建筑', '车辆与载具') or len(unit['source_text'].strip()) < 4:
            continue
        variants = [c for c in unit['official_candidates'] if c['match_method'] == 'whole_text' and c['zh_hans_display']]
        values = {c['zh_hans_display'] for c in variants}
        if len(values) == 1:
            terms[unit['source_text'].casefold()] = dict(
                english=unit['source_text'], zh_hans=next(iter(values)),
                source_unit_id=unit['unit_id'], source_records=[s for v in variants for s in v['source_records']])
    patterns = [(re.compile(r'(?<!\w)' + re.escape(key) + r'(?!\w)', re.I), value)
                for key, value in sorted(terms.items(), key=lambda kv: -len(kv[0]))]
    for unit in units:
        refs, covered = [], []
        for pattern, value in patterns:
            match = pattern.search(unit['source_text'])
            if match and not any(a <= match.start() and match.end() <= b for a, b in covered):
                refs.append(value)
                covered.append(match.span())
        unit['official_term_references'] = refs


def write_tsv(path, header, rows):
    with path.open('w', newline='') as handle:
        writer = csv.writer(handle, delimiter='\t')
        writer.writerow(header)
        writer.writerows(rows)


def source_summary(unit):
    return limited([f"{o['entry_id']}/{o['rule_hash']}/{o['line_index']}" for o in unit['occurrences']], 2)


def supporting_files(out, units, summary):
    source = out / 'source'
    connection = sqlite3.connect(f'file:{TM}?mode=ro', uri=True)
    connection.row_factory = sqlite3.Row
    tables = {r['table_id']: dict(r) for r in connection.execute('SELECT * FROM text_table')}
    connection.close()
    wanted = {s['table_id'] for u in units for c in u['official_candidates'] for s in c['source_records']}
    dump(source / '本地化表对应.json', {key: tables[key] for key in sorted(wanted)})
    for original, name in [
        (ROOT / 'reports/police-dispatch-localization-2026-12-02.md', '官方中文覆盖核查.md'),
        (ROOT / 'reports/police-dispatch-audio-link-audit-2026-12-02.md', '人声对应核查.md'),
        (ROOT / 'local/police-dispatch-audio-link-audit/summary.json', '人声对应核查摘要.json'),
    ]:
        if original.exists():
            shutil.copy2(original, source / name)
    instructions = f'''# 警方无线电待译资料

整理日期：2026-12-02。本包整理现有两份程序化警用播报语法，尚未开展翻译。

## 当前工作量

| 内容 | 去重后条目数 |
|---|---:|
| 需补译的句型及辅助片段 | {summary['needs_translation_templates']:,} |
| 需补译的查表词项 | {summary['needs_translation_terms']:,} |
| 已有官方简中候选，需核对语境 | {summary['official_candidate_units']:,} |
| 数字、地址编号或标点，保留原值 | {summary['keep_literal_units']:,} |
| 全部文本单元 | {summary['unique_units']:,} |

以上条目保留全部 {summary['raw_line_occurrences']:,} 条原始模板/词项记录的使用位置。
事件索引保留 498 个入口记录，变量定义保留 132 条声明。它们是文本记录数量，不是录音文件数。

## 使用方法

打开 `警用频道待译表.xlsx`，填写“待译句型”和“待译词项”的黄色简中译文列。
“官方候选待核”中的译文来自游戏本地化表，核对当前使用语境后填写简中定稿。
同一英文短句可能有多个官方译法，未替你自动选择。表内省略的较多来源或译法，保留在 JSONL 中。

花括号如 `{{suspect}}`、`{{street}}` 是真实变量。翻译时保留完整名称，可以按中文词序重排。
按完整句型处理冠词、人称、量词和单位，不把英文碎片逐个替换成中文。
`10-4` 这样的完整无线电答复仍列入待译句型，不能当普通数字略过。
同一原文在不同变量中承担不同语法作用时分开保留；相同变量跨语法对象重复的内容已经去重。

“官方词条参考”优先提供已核实的地点和载具名称，可用于组合地点等词项的翻译。
它只是组成部分的参考，不代表整条词项已有官方整句中文。

## 程序回填资料

- `待译条目.jsonl`：待译句型和词项，`translated_text` 为空，包含完整有序片段及所有使用位置。
- `官方译文候选.jsonl`：官方中简/繁候选、完整原文、匹配方式、表ID和label；仍需语境审核。
- `原值保留.jsonl`：不需新增中文的数字/标点等，`translated_text` 保留原值。
- `事件索引.json`：事件入口与相关条目ID。
- `变量定义.json`：原始变量名、hash、查表条数及词项示例。
- `source/dispatch.json`：原始语法快照；`source/本地化表对应.json` 记录英文表到简中/繁中表的对应方式。
- `source/官方中文覆盖核查.md`、`source/人声对应核查.md`：本次所依据的核查范围与证据。

每条记录的 `occurrences` 保留语法对象、规则hash、原始规则名、零起始行号、必要变量和查表键。
按 `unit_id` 回填译文；不要改动ID、英文原文、变量名或原始来源。
“完整原文匹配”与“原文时间分段匹配”在候选中分别标明；后者的中文是原始完整字幕，需人工对齐，不能直接当作该片段的译文。

## 人声音频状态

目前未确认这两份动态语法到具体人声 stream 的可靠连接，因此没有附人声剪辑，也没有编造SRT时间码。
每条记录 `audio_link_status=not_confirmed`。普通警员喊话和警用现场背景声不混入本包。

## 来源与核验

文本来自当前 `data.rpf@1ad43000` 与 `data.rpf@1ad85000`。
官方候选来自当前本地化库，完整扫描 {summary['tm_rows_scanned']:,} 条非空英文原文并比较时间标记分段。
语法变量和来源覆盖验证结果见 `verification.json`。
本次只整理资料，没有调用转录、翻译API，也没有改动原始归档或现有字幕库。
'''
    (out / 'README.md').write_text(instructions)


def workbook(out, staging, units, events, slots, summary):
    """Create and format through OfficeCLI, using its native TSV importer."""
    definitions = []
    header = ['条目ID', '英文原文', '简中译文', '所属规则', '变量或分类', '官方词条参考', '出现次数', '来源示例']
    for name, kind in [('待译句型', 'template'), ('待译词项', 'term')]:
        selected = [u for u in units if u['status'] == 'needs_translation' and u['kind'] == kind]
        rows = [[u['unit_id'], u['source_text'], '', limited(u['rule_names']),
                 ', '.join(u['slot_names']) if kind == 'template' else u['category'],
                 limited([f"{r['english']} → {r['zh_hans']}" for r in u['official_term_references']], 3),
                 len(u['occurrences']), source_summary(u)] for u in selected]
        definitions.append((name, header, rows, [19, 78, 65, 58, 42, 52, 12, 52]))
    selected = [u for u in units if u['status'] == 'official_candidate_review']
    rows = []
    for u in selected:
        candidates = u['official_candidates']
        translations = list(dict.fromkeys(c['zh_hans_display'] for c in candidates if c['zh_hans_display']))
        refs = [f"{s['table_id']}/{s['label_hash']}" for c in candidates for s in c['source_records']]
        rows.append([u['unit_id'], u['source_text'], '', limited(translations), limited(u['rule_names']),
                     len(translations), limited(refs, 2),
                     '需核对语境后定稿；按完整英文或原文时间分段精确匹配，未证明录音/事件对应。'])
    definitions.append(('官方候选待核', ['条目ID', '英文原文', '简中定稿', '官方简中候选', '所属规则', '简中候选数', '官方来源示例', '审核说明'], rows, [19, 72, 65, 65, 55, 13, 47, 65]))
    definitions.append(('事件入口', ['语法对象', '事件哈希', '原始事件名', '关联条目数', '关联条目ID'],
                        [[e['entry_id'], e['rule_hash'], e['event_name'], len(e['unit_ids']), ', '.join(e['unit_ids'])] for e in events],
                        [27, 15, 85, 15, 95]))
    definitions.append(('变量定义', ['语法对象', '变量哈希', '原始变量名', '对应查表条目数', '词项示例'],
                        [[s['entry_id'], s['key_hash'], s['name'], s['lookup_line_count'], limited(s['examples'], 4)] for s in slots],
                        [27, 15, 55, 20, 100]))
    keep = [u for u in units if u['status'] == 'keep_literal']
    definitions.append(('原值保留', ['条目ID', '原文', '运行时原值', '所属规则'],
                        [[u['unit_id'], u['source_text'], u['translated_text'], limited(u['rule_names'])] for u in keep],
                        [19, 45, 45, 80]))
    notes = [
        ['任务', '整理警方无线电待译资料，当前未开展翻译。'],
        ['主表', '先处理“待译句型”和“待译词项”的空白简中译文列。'],
        ['官方候选', '“官方候选待核”保留来源和多个译法；核对使用语境后再填写简中定稿。'],
        ['真实变量', '花括号属于游戏语法中的真实变量；翻译时完整保留变量名称，可调整顺序。'],
        ['中文句法', '按完整中文句型处理冠词、量词和人称，不逐词照搬英文片段顺序。'],
        ['数字与标点', '“原值保留”中的纯数字/标点已经填写原值，不计入新增翻译任务。'],
        ['官方词条参考', '只提供已找到完整官方对应的地点/载具词项；参考不等于整条已完成翻译。'],
        ['去重', '句型按有序片段去重；词项只在同一变量含义内去重，不跨变量合并人称/冠词等语法形式。全部使用位置保留在 JSONL 中。'],
        ['语音', '未确认动态句型对应的人声 stream，不附猜测录音、背景声或伪造时间轴。'],
        ['来源', 'source/dispatch.json 是本包语法快照；官方候选保存原始表ID与label。'],
        ['回填', '按条目ID回填译文；不要改英文原文、变量名或条目ID。'],
        ['统计', '条目数为去重后的文本单元，出现次数可追溯全部10057条原始模板/词项记录。'],
    ]
    for label, value in [('待译句型数', summary['needs_translation_templates']), ('待译词项数', summary['needs_translation_terms']),
                         ('官方候选待核数', summary['official_candidate_units']), ('原值保留数', summary['keep_literal_units'])]:
        notes.append([label, value])
    definitions.insert(0, ('说明', ['项目', '内容'], notes, [26, 125]))
    book = out / '警用频道待译表.xlsx'
    log = []
    def run(*args):
        proc = subprocess.run(['officecli', *map(str, args)], text=True, capture_output=True)
        log.append(dict(args=list(map(str, args)), returncode=proc.returncode,
                        stdout=proc.stdout, stderr=proc.stderr))
        dump(staging / 'officecli-log.json', log)
        if proc.returncode:
            raise RuntimeError(proc.stderr or proc.stdout)
        return proc.stdout
    run('create', book)
    run('set', book, '/Sheet1', '--prop', 'name=说明')
    for name, columns, rows, widths in definitions:
        if name != '说明':
            run('add', book, '/', '--type', 'sheet', '--prop', f'name={name}')
            run('get', book, f'/{name}')
        tsv = staging / f'{name}.tsv'
        write_tsv(tsv, columns, rows)
        run('import', book, f'/{name}', '--file', tsv, '--format', 'tsv', '--header')
        last_col = chr(64 + len(columns))
        last_row = len(rows) + 1
        commands = [dict(command='set', path=f'/{name}/A1:{last_col}{last_row}',
                         props={'font.name': 'Arial', 'font.size': '11pt', 'alignment.wrapText': 'true', 'alignment.vertical': 'top'}),
                    dict(command='set', path=f'/{name}/A1:{last_col}1',
                         props={'fill': '234254', 'font.color': 'FFFFFF', 'font.bold': 'true'}),
                    dict(command='set', path=f'/{name}', props={'freeze': 'C2' if len(columns) > 4 else 'A2', 'zoom': '85'}),
                    dict(command='set', path=f'/{name}/1:1', props={'height': '28'})]
        for i, width in enumerate(widths):
            commands.append(dict(command='set', path=f'/{name}/col[{chr(65+i)}]', props={'width': str(width)}))
        if rows:
            for start in range(2, last_row + 1, 1024):
                commands.append(dict(command='set', path=f'/{name}/{start}:{min(start+1023,last_row)}', props={'height': '96' if name != '说明' else '48'}))
        if name.startswith('待译') or name == '官方候选待核':
            commands.append(dict(command='set', path=f'/{name}/C2:C{last_row}', props={'fill': 'FFF4D6'}))
        batch = staging / f'{name}-format.json'
        dump(batch, commands)
        run('batch', book, '--input', batch, '--stop-on-error')
    commands = []
    for row_index, sheet in [(14, '待译句型'), (15, '待译词项'),
                             (16, '官方候选待核'), (17, '原值保留')]:
        count = next(len(item[2]) for item in definitions if item[0] == sheet)
        commands.append(dict(command='set', path=f'/说明/B{row_index}',
                             props={'formula': f"COUNTA('{sheet}'!A2:A{count+1})"}))
    batch = staging / 'summary-formulas.json'
    dump(batch, commands)
    run('batch', book, '--input', batch, '--stop-on-error')
    # Hashes that contain e/E must never be interpreted as scientific notation.
    # Numeric call signs and address identifiers also retain their exact text.
    commands = []
    for name, _, rows, _ in definitions:
        if name in ('事件入口', '变量定义'):
            for row_index, row in enumerate(rows, 2):
                commands.append(dict(command='set', path=f'/{name}/B{row_index}',
                                     props={'value': row[1], 'type': 'string', 'numberformat': '@'}))
        elif name == '原值保留':
            for row_index, row in enumerate(rows, 2):
                for col in ('B', 'C'):
                    commands.append(dict(command='set', path=f'/{name}/{col}{row_index}',
                                         props={'value': row[1], 'type': 'string', 'numberformat': '@'}))
        elif name == '待译句型':
            for row_index, row in enumerate(rows, 2):
                if re.fullmatch(r'[\d\s.,/#-]+', row[1] or ' '):
                    commands.append(dict(command='set', path=f'/{name}/B{row_index}',
                                         props={'value': row[1], 'type': 'string', 'numberformat': '@'}))
    for start in range(0, len(commands), 70):
        batch = staging / f'text-identifiers-{start//70:02}.json'
        dump(batch, commands[start:start+70])
        run('batch', book, '--input', batch, '--stop-on-error')
    run('save', book)
    run('validate', book)
    run('view', book, 'issues', '--json')
    run('view', book, 'html', '--out', staging / 'workbook-preview.html')
    return book


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--no-workbook', action='store_true')
    args = parser.parse_args()
    if args.out.exists():
        raise FileExistsError('Choose a new output directory; existing translation files are preserved.')
    grammar = json.loads(GRAMMAR.read_text())
    units = collect(grammar)
    scanned = match_official(units)
    add_glossary_refs(units)
    by_source = {(o['entry_id'], o['rule_hash'], o['line_index']): u['unit_id']
                 for u in units for o in u['occurrences']}
    events, slots = [], []
    for g in grammar['grammars']:
        rules = {r['name'].casefold(): r for r in g['rules']}
        for name in g['root_events']:
            rule = rules[name.casefold()]
            events.append(dict(entry_id=g['entry_id'], event_name=name, rule_hash=rule['key_hash'],
                               unit_ids=[by_source[(g['entry_id'], rule['key_hash'], i)] for i in range(len(rule['lines']))]))
        for slot in g['slots']:
            rule = rules.get(slot['name'].casefold(), {})
            slots.append(dict(entry_id=g['entry_id'], **slot, lookup_line_count=len(rule.get('lines', [])),
                              examples=[l['template'] for l in rule.get('lines', [])[:4]]))
    statuses = Counter(u['status'] for u in units)
    summary = dict(raw_line_occurrences=grammar['summary']['templates'], unique_units=len(units),
                   unique_templates=sum(u['kind'] == 'template' for u in units),
                   unique_terms=sum(u['kind'] == 'term' for u in units),
                   needs_translation_templates=sum(u['status'] == 'needs_translation' and u['kind'] == 'template' for u in units),
                   needs_translation_terms=sum(u['status'] == 'needs_translation' and u['kind'] == 'term' for u in units),
                   official_candidate_units=statuses['official_candidate_review'],
                   keep_literal_units=statuses['keep_literal'], root_event_entries=len(events),
                   declared_slot_entries=len(slots), tm_rows_scanned=scanned,
                   units_with_official_term_references=sum(bool(u['official_term_references']) for u in units),
                   audio_files_confirmed=0, translation_completed=False)
    assert len(by_source) == summary['raw_line_occurrences'] == 10057
    assert len(events) == 498 and len(slots) == 132
    assert len({u['unit_id'] for u in units}) == len(units)
    assert sum(statuses.values()) == len(units)
    args.out.mkdir(parents=True)
    source = args.out / 'source'
    source.mkdir()
    shutil.copy2(GRAMMAR, source / 'dispatch.json')
    jsonl(args.out / '待译条目.jsonl', [u for u in units if u['status'] == 'needs_translation'])
    jsonl(args.out / '官方译文候选.jsonl', [u for u in units if u['status'] == 'official_candidate_review'])
    jsonl(args.out / '原值保留.jsonl', [u for u in units if u['status'] == 'keep_literal'])
    dump(args.out / '事件索引.json', events)
    dump(args.out / '变量定义.json', slots)
    dump(args.out / 'summary.json', summary)
    supporting_files(args.out, units, summary)
    staging = ROOT / 'local/police-translation-prep'
    staging.mkdir(exist_ok=True)
    if not args.no_workbook:
        workbook(args.out, staging, units, events, slots, summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
