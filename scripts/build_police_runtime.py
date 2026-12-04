"""Join reviewed translations to actual occurrences (grammar, rule and root flag)."""
import argparse
import csv
import json
from pathlib import Path


def build(source, translations, output):
    with translations.open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    by_id = {r['条目ID']: r for r in rows}
    if len(by_id) != len(rows):
        raise ValueError('duplicate translation IDs')
    records, seen = set(), set()
    for filename in ('待译条目.jsonl', '官方译文候选.jsonl', '原值保留.jsonl'):
        with (source / filename).open(encoding='utf-8') as f:
            for line in f:
                unit = json.loads(line)
                uid = unit['unit_id']
                row = by_id[uid]
                if uid in seen or row['英文原文'] != unit['source_text'] or not row['简中译文']:
                    raise ValueError(f'inconsistent unit {uid}')
                seen.add(uid)
                for o in unit['occurrences']:
                    records.add((o['entry_id'], int(o['is_root_event']), o['rule_name'], uid, row['英文原文'], row['简中译文']))
    if seen != by_id.keys():
        raise ValueError('incomplete translation join')
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(('grammar', 'root', 'rule', 'id', 'en', 'zh'))
        w.writerows(sorted(records))
    return len(seen), len(records)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    for name in ('source', 'translations', 'output'):
        p.add_argument(name, type=Path)
    print(build(**vars(p.parse_args())))
