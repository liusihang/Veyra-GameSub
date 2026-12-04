"""Export evidence-backed translation units from an existing GameSub corpus."""

import argparse
import collections
import csv
import json
from pathlib import Path

from reading_text import ts
from translation_handoff import safe


def rows(path):
    with path.open(encoding='utf-8') as f:
        yield from map(json.loads, f)


def export(source, out):
    groups = collections.defaultdict(dict)
    for asset in rows(source / 'resources.jsonl'):
        aid = asset['audio_id']
        if 'podcast' in asset['categories']:
            program = asset['official_program_names']['en']
            episode = asset['episode_order']
            key = ('podcast', '', program, episode)
            if key in groups:
                raise ValueError(f'More than one podcast asset for {key}')
            groups[key][1] = asset
            continue
        for ref in asset['refs']:
            if (ref['category'], ref['kind'], ref['method']) != ('talk', 'part', 'awc-tracklist'):
                continue
            episode, part = ref['extra']
            assert type(episode) is int and type(part) is int and episode > 0 and part > 0
            assert (asset.get('episode_number'), asset.get('part_number')) == (episode, part)
            key = ('talk', ref['station'], ref['program'], episode)
            if part in groups[key] and groups[key][part]['audio_id'] != aid:
                raise ValueError(f'Conflicting assets for {key} part {part}')
            groups[key][part] = asset

    known = {asset['audio_id'] for g in groups.values() for asset in g.values()}
    cues = collections.defaultdict(list)
    for cue in rows(source / 'source_cues.jsonl'):
        if cue['audio_id'] in known:
            cues[cue['audio_id']].append(cue)

    out.mkdir(parents=True, exist_ok=False)
    fields = ('unit_id', 'kind', 'station', 'program', 'order', 'episode_number', 'title',
              'status', 'parts_available', 'parts_missing_within_numbering', 'duration_seconds',
              'cue_count', 'audio_ids', 'jsonl', 'text')
    with (out / 'index.tsv').open('w', encoding='utf-8-sig', newline='') as index:
        writer = csv.DictWriter(index, fieldnames=fields, delimiter='\t')
        writer.writeheader()
        for (kind, station, program, order), assets in sorted(groups.items()):
            first = assets[min(assets)]
            title = (first.get('official_titles') or {}).get('en') or first.get('display_title') or ''
            episode = first.get('episode_number') if kind == 'podcast' else order
            starts = sorted(assets)
            coverage = set()
            for part in starts:
                span = assets[part].get('parts_covered', [part])
                if not span or span != list(range(part, part + len(span))) or coverage.intersection(span):
                    raise ValueError(f'Invalid or overlapping part range {span}: {program} episode {episode}')
                coverage.update(span)
            parts = sorted(coverage)
            missing = sorted(set(range(1, parts[-1] + 1)) - coverage)
            status = ('single_episode_asset' if kind == 'podcast' else
                      'known_part_gaps' if missing else 'contiguous_available_parts')
            unit_id = f'{kind}/{safe(station)}/{safe(program)}/{order:02d}' if station else f'{kind}/{safe(program)}/{order:02d}'
            stem = Path(unit_id + (f' - {safe(title)}' if title else ''))
            jp, tp = Path(f'{stem}.jsonl'), Path(f'{stem}.txt')
            ids = [assets[p]['audio_id'] for p in starts]
            header = dict(unit_id=unit_id, kind=kind, station=station or None, program=program, order=order,
                          episode_number=episode, title=title or None, status=status, parts_available=parts,
                          parts_missing_within_numbering=missing, audio_ids=ids,
                          duration_seconds=round(sum(assets[p]['duration'] for p in starts),3),
                          cue_count=sum(len(cues[i]) for i in ids))
            (out/jp).parent.mkdir(parents=True, exist_ok=True)
            with (out/jp).open('x', encoding='utf-8') as jf, (out/tp).open('x', encoding='utf-8') as tf:
                def add(row):
                    jf.write(json.dumps(row, ensure_ascii=False) + '\n')
                add({'type': 'unit', **header})
                tf.write(f'{program} · {title or f"Episode {episode}"}\n')
                if missing:
                    tf.write(f'[Missing part numbers: {", ".join(map(str, missing))}. Do not infer the missing dialogue.]\n')
                for part in sorted(set(starts) | set(missing)):
                    if part not in assets:
                        add({'type':'gap', 'part':part})
                        tf.write(f'\n[Part {part} is not in the source corpus.]\n')
                        continue
                    asset = assets[part]
                    aid = asset['audio_id']
                    block = cues[aid]
                    assert len(block) == asset['cue_count'] and asset['transcript_status'] == 'ready'
                    assert all(x['end_time'] <= y['start_time'] for x,y in zip(block, block[1:]))
                    extra = {'parts_covered': asset['parts_covered']} if 'parts_covered' in asset else {}
                    add(dict(type='resource', audio_id=aid, part=part, duration=asset['duration'],
                             references=asset['refs'], official_titles=asset.get('official_titles'),
                             official_program_names=asset.get('official_program_names'), **extra))
                    label = f"Parts {part}–{extra['parts_covered'][-1]} (one recording)" if extra else f'Part {part}'
                    tf.write(f'\n[{label} · {aid} · resource-local timestamps]\n')
                    for cue in block:
                        add({'type':'cue', **cue})
                        tf.write(f'[{ts(cue["start_time"])} – {ts(cue["end_time"])}] {cue["source_text"]}\n')
            writer.writerow({**header, 'station':station, 'title':title, 'jsonl':jp.as_posix(), 'text':tp.as_posix(),
                             'parts_available':','.join(map(str, parts)), 'parts_missing_within_numbering':','.join(map(str, missing)),
                             'audio_ids':','.join(ids)})
    return collections.Counter(kind for kind, *_ in groups)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('source', type=Path)
    p.add_argument('out', type=Path)
    a = p.parse_args()
    print(dict(export(a.source, a.out)))
