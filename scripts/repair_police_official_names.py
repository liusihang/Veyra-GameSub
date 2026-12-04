"""Batch official name repairs for the police metadata's Chinese place labels.

Uses local game text only. Writes a normalized SQLite correction table; original
audio records, native English and event links remain available for provenance.
"""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sqlite3


SLOTS = ('in area', 'at location', 'specific building with address - enterable only',
         'specific building - enterable only', 'specific building', 'building name on street',
         'building name', 'street crossing', 'street', 'area')
STOP = {'the', 'of', 'and', 'a', 'an', 'on', 'in', 'at', 'to', 'for', 'de', 'la', 'del', 'el'}
TOKEN = re.compile(r"[A-Za-z0-9]+(?:['’][A-Za-z0-9]+)*|&")
HAN = re.compile('[\u4e00-\u9fff]')
LATIN = re.compile('[A-Za-z]')
# These are ordinary UI concepts, not proper names. Their partial occurrence in
# a business name does not establish the business's official Chinese name.
GENERIC = {('cell', 'phone'), ('hair', 'and', 'beauty')}
TABLE_SQL = '''CREATE TABLE IF NOT EXISTS official_parameter_translations(
    slot_name TEXT NOT NULL, value_en TEXT NOT NULL, value_zh TEXT NOT NULL,
    original_zh_variants_json TEXT NOT NULL, evidence_json TEXT NOT NULL,
    method TEXT NOT NULL, PRIMARY KEY(slot_name,value_en)) WITHOUT ROWID'''


def tokens(text):
    return [(('and' if m.group() == '&' else m.group().replace("'", '').replace('’', '').casefold()),
             m.start(), m.end()) for m in TOKEN.finditer(text)]


def key(text):
    return tuple(t[0] for t in tokens(text))


def official_names(db):
    accepted = {key(row[0]) for row in db.execute("""SELECT english FROM term
        WHERE kind IN ('place','brand','organization') AND accepted=1 AND origin='gta6_archive'""")}
    candidates = defaultdict(list)
    for table, label, en, zh in db.execute('''SELECT table_id,label_hash,american,chinesesimp
            FROM tm WHERE table_id=?''', ('data.rpf@19be010',)):
        if not en or not zh or not HAN.search(zh) or len(en) > 100 or re.search('[\n!?~<>]', en):
            continue
        significant = [s for s in TOKEN.findall(en) if s.casefold() not in STOP and not s.isdigit() and s != '&']
        if key(en) not in accepted and (len(significant) < 2 or not all(w[0].isupper() or w[0].isdigit() for w in significant)):
            continue
        if key(en) in GENERIC or len(LATIN.findall(zh)) >= len(LATIN.findall(en)):
            continue
        candidates[key(en)].append(dict(table_id=table, label_hash=label, english=en, chinese=zh))
    # Conflicting official homographs need context, so do not choose one here.
    return {k: rows for k, rows in candidates.items() if len({r['chinese'] for r in rows}) == 1}


def repair_label(english, chinese, lookup):
    ts, native = tokens(chinese), key(english)
    replacements, evidence = [], []
    i = 0
    while i < len(ts):
        found = None
        for end in range(min(len(ts), i+12), i, -1):
            if any(HAN.search(chinese[ts[j][2]:ts[j+1][1]]) for j in range(i, end-1)):
                continue
            k = tuple(t[0] for t in ts[i:end])
            if k not in lookup or not any(native[j:j+len(k)] == k for j in range(len(native)-len(k)+1)):
                continue
            found = end, lookup[k][0], ts[i][1], ts[end-1][2]
            break
        if found:
            end, item, start_pos, end_pos = found
            replacements.append((start_pos, end_pos, item['chinese']))
            evidence.append(item)
            i = end
        else:
            i += 1
    result = chinese
    for start, end, zh in reversed(replacements):
        result = result[:start]+zh+result[end:]
    # Reviewed scanner aliases of the same business. The official name already
    # includes the material-supply meaning; avoid retaining an English suffix.
    powell = lookup.get(key("Powell's Construction"))
    if powell and any(' '.join(alias) in ' '.join(native) for alias in (
            key("Powell's Construction and Lumber Supply"), key('Powells Construction Supply'))):
        for old in ("Powell's Construction and Lumber用品供应", 'Powells Construction用品供应',
                    powell[0]['chinese']+' and Lumber用品供应', powell[0]['chinese']+'用品供应'):
            if old in result:
                result = result.replace(old, powell[0]['chinese'])
                evidence.append(powell[0])
    unique = {(e['table_id'], e['label_hash']): e for e in evidence}
    return result, list(unique.values())


def build(radio, official):
    lookup = official_names(official)
    rows = radio.execute('''SELECT parameter_id,slot_name,value_en,value_zh_variants_json
        FROM parameter_values WHERE slot_name IN ('''+','.join('?'*len(SLOTS))+')', SLOTS).fetchall()
    changes, unresolved = [], []
    for pid, slot, en, variants_json in rows:
        variants = json.loads(variants_json)
        results = [repair_label(en, old, lookup) for old in variants]
        changed = any(old != result[0] for old, result in zip(variants, results))
        if changed and len({text for text, _ in results}) == 1:
            new = results[0][0]
            evidence = {(e['table_id'], e['label_hash']): e for _, entries in results for e in entries}
            changes.append(dict(parameter_id=pid, slot_name=slot, value_en=en, value_zh=new,
                                original=variants, evidence=list(evidence.values()),
                                method='official_name_component_match'))
        else:
            new = variants[0] if variants else ''
        if LATIN.search(new):
            unresolved.append(dict(parameter_id=pid, slot_name=slot, value_en=en, value_zh=new,
                                   reason='remaining_unverified_name_or_descriptor' if changed
                                   else 'conflicting_variants' if len({s for s, _ in results}) > 1
                                   else 'no_unambiguous_official_match'))
    return changes, unresolved, dict(scanned=len(rows), official_names=len(lookup))


def install(path, changes):
    db = sqlite3.connect(path, timeout=30)
    try:
        if db.execute('PRAGMA user_version').fetchone()[0] != 3:
            raise ValueError('Requires metadata schema 3: '+str(path))
        db.execute('BEGIN IMMEDIATE')
        for row in changes:
            current = db.execute('''SELECT slot_name,value_en,value_zh_variants_json FROM parameter_values
                                     WHERE parameter_id=?''', (row['parameter_id'],)).fetchone()
            if not current or (current[0], current[1], json.loads(current[2])) != (
                    row['slot_name'], row['value_en'], row['original']):
                raise ValueError('Source dictionary changed: '+str(row['parameter_id']))
        db.execute(TABLE_SQL)
        for row in changes:
            old = db.execute('''SELECT value_zh FROM official_parameter_translations
                               WHERE slot_name=? AND value_en=?''', (row['slot_name'], row['value_en'])).fetchone()
            if old and old[0] != row['value_zh']:
                raise ValueError('Existing correction conflicts: '+row['value_en'])
            db.execute('''INSERT OR IGNORE INTO official_parameter_translations VALUES(?,?,?,?,?,?)''',
                       (row['slot_name'], row['value_en'], row['value_zh'], json.dumps(row['original'], ensure_ascii=False),
                        json.dumps(row['evidence'], ensure_ascii=False), row['method']))
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--database', type=Path, required=True)
    p.add_argument('--official', type=Path, required=True)
    p.add_argument('--out-dir', type=Path, required=True)
    p.add_argument('--install', type=Path, action='append', default=[])
    args = p.parse_args()
    radio = sqlite3.connect(args.database.resolve().as_uri()+'?mode=ro', uri=True)
    official = sqlite3.connect(args.official.resolve().as_uri()+'?mode=ro', uri=True)
    changes, unresolved, summary = build(radio, official)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    output = args.out_dir/'官方名称修正.sqlite'
    if output.exists():
        raise FileExistsError(output)
    with sqlite3.connect(output) as result:
        result.execute(TABLE_SQL)
        result.execute('''CREATE TABLE remaining_names(parameter_id INTEGER PRIMARY KEY,slot_name TEXT,
            value_en TEXT,value_zh TEXT,reason TEXT)''')
        for r in changes:
            result.execute('INSERT INTO official_parameter_translations VALUES(?,?,?,?,?,?)',
                (r['slot_name'],r['value_en'],r['value_zh'],json.dumps(r['original'],ensure_ascii=False),
                 json.dumps(r['evidence'],ensure_ascii=False),r['method']))
        result.executemany('INSERT INTO remaining_names VALUES(?,?,?,?,?)',
            [(r['parameter_id'],r['slot_name'],r['value_en'],r['value_zh'],r['reason']) for r in unresolved])
    radio.execute('CREATE TEMP TABLE repair_ids(parameter_id INTEGER PRIMARY KEY)')
    radio.executemany('INSERT INTO repair_ids VALUES(?)', [(r['parameter_id'],) for r in changes])
    affected = radio.execute('''SELECT COUNT(DISTINCT l.asset_id) FROM repair_ids r
        JOIN audio_parameter_links l ON l.parameter_id=r.parameter_id WHERE l.evidence='verified' ''').fetchone()[0]
    summary.update(changed_parameters=len(changes), fully_chinese=sum(not LATIN.search(r['value_zh']) for r in changes),
                   partially_repaired=sum(bool(LATIN.search(r['value_zh'])) for r in changes),
                   remaining_parameters=len(unresolved), affected_verified_audio=affected,
                   official_database=str(args.official.resolve()), metadata_database=str(args.database.resolve()),
                   installed=[])
    summary['official_source'] = dict(official.execute('SELECT key,value FROM meta').fetchall())
    # The temporary coverage query starts a read transaction. Release it before
    # opening a writer on the same database, otherwise our own reader blocks commit.
    radio.close()
    official.close()
    (args.out_dir/'changes.json').write_text(json.dumps(changes, ensure_ascii=False, indent=2)+'\n')
    for path in args.install:
        install(path, changes)
        summary['installed'].append(str(path.resolve()))
    (args.out_dir/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
