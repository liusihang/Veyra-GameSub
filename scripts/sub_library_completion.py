"""Choose the remaining radio translations and the last original-audio corrections."""

from pathlib import Path

from scripts.sub_library_core import _bilingual, _read
from scripts.sub_library_radio import _cue_ids, _group, _indexed, _json, _jsonl, _require, _resource_details


WORKFLOW = Path('outputs/gta6-translate')
DELIVERY = WORKFLOW / 'radio-remaining-delivery-2026-12-02'
REVIEWED = WORKFLOW / 'radio-remaining-user-reviewed-2026-12-03'
LISTENED = WORKFLOW / 'radio-final-listening-2026-12-03'
IDENT = 'audio_1846ac000_00000000_1c50d0b7'
SNIPER = 'audio_187ed1000_00000000_0c561a3e'


def _listening_id(aid, a, b):
    return f'{aid}:listen:{a}-{b}'


def _display(row):
    return row['start_ms'], row['end_ms']


def _map_review(accepted, cues, change, aid, sources):
    """Carry forward exact maps; use the recorded edit block for re-cut cues."""
    old = _indexed(accepted, 'number')
    by_time = {_display(row): row for row in accepted}
    changed, old_edits = {}, set()
    if change:
        for block in change['changed_blocks']:
            previous = []
            for before in block['before']:
                k = before['n']
                if k in old_edits or _display(before) != _display(old[k]):
                    raise ValueError(f'{aid}: review does not match prior block #{k}')
                old_edits.add(k)
                previous.append(old[k])
            for after in block['after']:
                k = after['n']
                if k in changed:
                    raise ValueError(f'{aid}: repeated review block #{k}')
                changed[k] = after, previous
    mapped, unchanged = [], set()
    for number, (start, end, *_text) in enumerate(cues, 1):
        t = start, end
        if number not in changed:
            prior = by_time[t]
            if prior['number'] in old_edits:
                raise ValueError(f'{aid}: changed prior block reused as unchanged #{number}')
            unchanged.add(prior['number'])
            row = dict(prior, number=number)
        else:
            after, previous = changed[number]
            if _display(after) != t:
                raise ValueError(f'{aid}: review time does not match SRT #{number}')
            contributors = [p for p in previous if p['start_ms'] < end and start < p['end_ms']]
            source_ids = list(dict.fromkeys(s for p in contributors for s in p['source_ids']))
            row = dict(number=number, start_ms=start, end_ms=end,
                       source_ids=source_ids or [_listening_id(aid, start, end)],
                       source_alignment='review_overlap' if source_ids else 'new_listening',
                       prior_display_numbers=[p['number'] for p in contributors],
                       review_ids=change['review_ids'])
            if len(contributors) == 1 and _display(contributors[0]) == t:
                row.update(contributors[0], number=number, source_alignment='review_same_time')
        row['audio_id'] = aid
        row['original_source_ids'] = [sources[s]['source_id'] for s in row['source_ids'] if s in sources]
        mapped.append(row)
    if unchanged | old_edits != old.keys() or not changed.keys() <= set(range(1, len(cues) + 1)):
        raise ValueError(f'{aid}: review does not account for all prior/final blocks')
    return mapped


def _listening_map(aid, patch):
    a, b = _display(patch)
    return dict(audio_id=aid, number=patch['cue_number'], start_ms=a, end_ms=b,
                source_ids=[_listening_id(aid, a, b)], source_alignment='new_listening',
                final_listening_review=patch['review_id'])


def _revised_cues(root, patch, prior_cues=None, *, inserted=False):
    path = LISTENED / patch['file']
    cues = _bilingual(_read(root / path, patch['sha256']), path)
    ix = patch['cue_number'] - 1
    _require(cues[ix][:2] == _display(patch), path, 'last listening correction has different times')
    if prior_cues is None:
        _require(len(cues) == 1 and patch['previous_sha256'] is None, path, 'expected one new subtitle')
        return path, cues
    unchanged = cues[:ix] + cues[ix+1:]
    reference = prior_cues if inserted else prior_cues[:ix] + prior_cues[ix+1:]
    _require([c[:4] for c in unchanged] == [c[:4] for c in reference], path, 'unrelated subtitles changed')
    if inserted:
        return path, prior_cues[:ix] + [cues[ix]] + prior_cues[ix:]
    _require(cues[ix][:2] == prior_cues[ix][:2], path, 'last listening changed the existing cue time')
    return path, prior_cues[:ix] + [(*cues[ix][:4], prior_cues[ix][4])] + prior_cues[ix+1:]


def load_completion(root, radio):
    """Return additions, subtitle provenance, and release coverage metrics."""
    resources = _indexed(_jsonl(root / 'outputs/GameSub-source-retranscribed/resources.jsonl'), 'audio_id')
    approved = _json(root / DELIVERY / 'coverage_audit.json')
    reviewed = _json(root / REVIEWED / 'manifest.json')
    changes = _indexed(_jsonl(root / REVIEWED / 'changes.jsonl'), 'audio_id')
    overlay = _indexed(_json(root / LISTENED / 'manifest.json'), 'audio_id')
    _require(approved['all_complete'] and approved['source_coverage_complete']
             and approved['audio_ids_match_plan'], root / DELIVERY, 'original corpus delivery incomplete')
    additions, maps = {}, {}
    source_count = 0
    for batch, batch_rows in _group(reviewed, 'batch').items():
        previous = _group(_jsonl(root / DELIVERY / 'final_cue_maps' / f'{batch}.jsonl'), 'audio_id')
        sources = _group(_jsonl(root / DELIVERY / 'source_cue_maps' / f'{batch}.jsonl'), 'audio_id')
        _require(previous.keys() == sources.keys() == {r['audio_id'] for r in batch_rows},
                 root / DELIVERY, f'{batch}: source or display recording IDs differ')
        for row in batch_rows:
            aid = row['audio_id']
            path = REVIEWED / row['file']
            _require(aid not in additions and path.stem == aid, path, 'wrong or repeated audio ID')
            original = _indexed(sources[aid], 'id')
            displays = [r for r in previous[aid] if not r.get('dropped_reason')]
            cues = _bilingual(_read(root / path, row['sha256']), path)
            change = changes.get(aid)
            _require(len(cues) == row['final_cues'] and len(displays) == row['previous_final_cues']
                     and len(original) == row['source_cues'] and _cue_ids(previous[aid]) == original.keys()
                     and bool(change) == row['revision_changed'] and (not change or (
                         change['after_sha256'] == row['sha256'] and change['before_sha256'] == row['previous_sha256'])),
                     path, 'delivery and reviewed cue coverage differ')
            maps[aid] = _map_review(displays, cues, change, aid, original)
            speakers = [{original[k]['speaker'] for k in mapping['source_ids'] if k in original}
                        for mapping in maps[aid]]
            cues = [(*cue[:4], next(iter(sp)) if len(sp) == 1 else None)
                    for cue, sp in zip(cues, speakers, strict=True)]
            if patch := overlay.get(aid):
                _require(patch['previous_sha256'] == row['sha256'], path, 'last listening revision has wrong baseline')
                path, cues = _revised_cues(root, patch, cues)
                maps[aid][patch['cue_number']-1]['final_listening_review'] = patch['review_id']
            additions[aid] = dict(_resource_details(resources[aid], row['station']), source=path.as_posix(),
                                  quality='radio_final_listening' if patch else 'radio_remaining_reviewed', cues=cues)
            source_count += len(original)
    _require(len(additions) == approved['recordings'] and source_count == approved['source_cues']
             and changes.keys() <= additions.keys() and overlay.keys() - additions.keys() == {IDENT, SNIPER},
             root / REVIEWED, 'radio completion coverage differs')

    patch = overlay[IDENT]
    path, cues = _revised_cues(root, patch)
    additions[IDENT] = dict(_resource_details(resources[IDENT], 'Gloriana Blues Radio'), source=path.as_posix(),
                            quality='radio_final_listening', cues=cues)
    maps[IDENT] = [_listening_map(IDENT, patch)]

    patch = overlay[SNIPER]
    original_mix = radio[SNIPER]
    _read(root / original_mix['source'], patch['previous_sha256'])
    path, cues = _revised_cues(root, patch, original_mix['cues'], inserted=True)
    mix_map = [r for r in _jsonl(root / original_mix['source_map']) if not r.get('dropped_reason')]
    mix_map.insert(patch['cue_number']-1, _listening_map(SNIPER, patch))
    maps[SNIPER] = [dict(r, number=n, audio_id=SNIPER) for n, r in enumerate(mix_map, 1)]
    additions[SNIPER] = dict(original_mix, source=path.as_posix(), quality='mixed_radio_final_listening', cues=cues)

    return additions, maps, dict(
        new_radio_recordings=approved['recordings'],
        updated_reviewed_recordings=len(changes),
        last_listening_review=(LISTENED / '回填说明.md').as_posix(),
        last_listening_updated_recordings=len(overlay),
        unresolved_mix_window_ms=[54900, 56800],
    )
