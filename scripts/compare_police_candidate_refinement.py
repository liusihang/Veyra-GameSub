"""Compare pending-candidate refinement on the same frozen 2.35 s replays."""
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT/'outputs/警情音频-统一匹配库-2026-12-04/验证'
TRIAL = BASE/'候选续验-2026-12-05'
VIDEOS = ('01', '04')


def same(a, b):
    return (a['stem'] == b['stem'] and a['resource'] == b['resource']
            and a['audio_id'] == b['audio_id']
            and abs(a['predicted_origin']-b['predicted_origin']) <= .2)


def brief(e):
    return {k: e[k] for k in ('stem', 'resource', 'audio_id', 'predicted_origin',
                              'source_seconds', 'source_text', 'translated_text')}


def main():
    runs = {v: json.loads((TRIAL/v/('YouTube固定片段/独立核查.json' if v == 'baseline'
                                  else 'YouTube固定片段/独立核查-01,04.json')).read_text())
            for v in ('baseline', 'candidate')}
    for r in runs.values():
        r['events'] = [e for e in r['events'] if e['stem'] in VIDEOS]
    locks = {v: [e for e in r['events'] if e['locks']] for v, r in runs.items()}
    retained, lost, added, delays = [], [], [], []
    for e in locks['baseline']:
        found = next((n for n in locks['candidate'] if same(e, n)), None)
        if found:
            retained.append(e)
            delays.append(dict(**brief(e), delta_seconds=min(found['locks'])-min(e['locks'])))
        else:
            lost.append(e)
    added = [e for e in locks['candidate'] if not any(same(e, b) for b in locks['baseline'])]
    historical = json.loads((BASE/'YouTube固定片段/独立核查.json').read_text())
    historical['events'] = [e for e in historical['events'] if e['stem'] in VIDEOS]
    human = [e for e in historical['events'] if e['stem'] == '04' and e['audio_id'] in
             {'audio_69358000_161587e9', 'audio_1b76d000_15c5e539'}]

    def supported(e):
        return e['verified'] or any(same(e, h) for h in human)

    rows = []
    directed = []
    for stem in VIDEOS:
        a, b = [next(s for s in runs[v]['summaries'] if s['video'] == stem)
                for v in ('baseline', 'candidate')]
        rows.append(dict(video=stem, baseline_confirmed=a['locked_events'],
                         candidate_confirmed=b['locked_events'],
                         retained=sum(e['stem'] == stem for e in retained),
                         added=sum(e['stem'] == stem for e in added),
                         lost=sum(e['stem'] == stem for e in lost),
                         baseline_mean_ms=a['mean_sequential_ms'], candidate_mean_ms=b['mean_sequential_ms'],
                         baseline_p95_ms=a['p95_sequential_ms'], candidate_p95_ms=b['p95_sequential_ms']))
        for line in (TRIAL/'candidate/YouTube固定片段'/f'{stem}.jsonl').read_text().splitlines():
            row = json.loads(line)
            for r in row['results']:
                if r['discovery'] and (r.get('verification') or {}).get('directed'):
                    directed.append(dict(video=stem, end=row['end'], resource=r['resource'],
                                         discovery=r['discovery'], verification=r['verification'],
                                         state=r['line']['state'], work_ms=r['work_ms']))
    synth = {v: json.loads((TRIAL/v/'受控混音结果.json').read_text()) for v in runs}
    by = {c['stem']: c for c in synth['candidate']}
    positive = [c for c in synth['baseline'] if c['expected_ids']]
    negatives = [c for c in synth['candidate'] if not c['expected_ids']]
    synthetic = dict(positive_cases=len(positive),
                     baseline_correct=sum(c['expected_locked'] for c in positive),
                     candidate_correct=sum(by[c['stem']]['expected_locked'] for c in positive),
                     lost=[c['stem'] for c in positive if c['expected_locked'] and not by[c['stem']]['expected_locked']],
                     gained=[c['stem'] for c in positive if not c['expected_locked'] and by[c['stem']]['expected_locked']],
                     wrong_positive_locks=sum(len(c['unexpected_locked']) for c in by.values() if c['expected_ids']),
                     negative_cases=len(negatives), negative_wrong_locks=sum(len(c['unexpected_locked']) for c in negatives))
    result = dict(window_seconds=2.35, videos=list(VIDEOS), seconds=180*len(VIDEOS), rows=rows, synthetic=synthetic,
                  baseline_confirmed=len(locks['baseline']), candidate_confirmed=len(locks['candidate']),
                  retained=len(retained), lost=[brief(e) for e in lost],
                  added=[dict(**brief(e), verified=e['verified'], first_confirm=min(e['locks'])) for e in added],
                  candidate_supported=sum(supported(e) for e in locks['candidate']),
                  candidate_unresolved=[brief(e) for e in locks['candidate'] if not supported(e)],
                  historical_confirmed=sum(bool(e['locks']) for e in historical['events']),
                  historical_retained=sum(bool(e['locks']) and any(same(e, n) for n in locks['candidate'])
                                          for e in historical['events']),
                  long_baseline_confirmed=sum(e['source_seconds'] >= 4 for e in locks['baseline']),
                  long_retained=sum(e['source_seconds'] >= 4 for e in retained),
                  confirmation_changes=delays, confirmation_delta_median=float(np.median([d['delta_seconds'] for d in delays])),
                  directed_passes=directed,
                  limitation='Identical selected recordings (01 and 04, 3 min each) and complete indexes; no exhaustive gold. Serial offline timings exclude host, transport and startup, and are subject to machine and cache variation.')
    (TRIAL/'优化对照结果.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps({k: v for k, v in result.items() if k not in
                      ('confirmation_changes', 'directed_passes')}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
