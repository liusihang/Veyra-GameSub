"""Compare fixed 2 s query windows to the delivered 2.35 s replay evidence."""
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'outputs/警情音频-统一匹配库-2026-12-04/验证'
TRIAL=BASE/'窗口2秒-2026-12-05'


def same(a,b):
    return (a['stem']==b['stem'] and a['resource']==b['resource']
        and a['audio_id']==b['audio_id'] and abs(a['predicted_origin']-b['predicted_origin'])<=.2)


def brief(e):
    return {k:e[k] for k in ['stem','resource','audio_id','predicted_origin','source_seconds','source_text','translated_text']}


def main():
    old=json.loads((BASE/'YouTube固定片段/独立核查.json').read_text())
    new=json.loads((TRIAL/'YouTube固定片段/独立核查.json').read_text())
    confirmed=[e for e in old['events'] if e['locks']]
    new_confirmed=[e for e in new['events'] if e['locks']]
    retained=[];lost=[];added=[];rows=[];delays=[]
    for e in confirmed:
        candidates=[n for n in new_confirmed if same(e,n)]
        if candidates:
            n=min(candidates,key=lambda n:abs(n['predicted_origin']-e['predicted_origin']))
            retained.append(e);delays.append(dict(**brief(e),confirmation_delta_seconds=min(n['locks'])-min(e['locks'])))
        else:lost.append(e)
    for e in new_confirmed:
        if not any(same(e,b) for b in confirmed):added.append(e)
    known_human=[e for e in confirmed if e['stem']=='04' and e['audio_id'] in
        {'audio_69358000_161587e9','audio_1b76d000_15c5e539'}]
    def supported(e):return e['verified'] or any(same(e,h) for h in known_human)
    for stem in ('01','02','03','04'):
        a=next(s for s in old['summaries'] if s['video']==stem);b=next(s for s in new['summaries'] if s['video']==stem)
        rows.append(dict(video=stem,baseline_confirmed=a['locked_events'],trial_confirmed=b['locked_events'],
            retained=sum(e['stem']==stem for e in retained),lost=sum(e['stem']==stem for e in lost),
            added=sum(e['stem']==stem for e in added),supported_trial=sum(e['stem']==stem and supported(e) for e in new_confirmed),
            unresolved_trial=sum(e['stem']==stem and not supported(e) for e in new_confirmed),
            baseline_mean_ms=a['mean_sequential_ms'],trial_mean_ms=b['mean_sequential_ms'],trial_p95_ms=b['p95_sequential_ms']))
    a=json.loads((BASE/'受控混音结果.json').read_text());b=json.loads((TRIAL/'受控混音结果.json').read_text())
    by={c['stem']:c for c in b};positive=[c for c in a if c['expected_ids']];negative=[c for c in b if not c['expected_ids']]
    synthetic=dict(baseline_correct=sum(c['expected_locked'] for c in positive),
        trial_correct=sum(by[c['stem']]['expected_locked'] for c in positive),positive_cases=len(positive),
        lost=[c['stem'] for c in positive if c['expected_locked'] and not by[c['stem']]['expected_locked']],
        gained=[c['stem'] for c in positive if not c['expected_locked'] and by[c['stem']]['expected_locked']],
        wrong_positive_locks=sum(len(c['unexpected_locked']) for c in b if c['expected_ids']),
        negative_cases=len(negative),negative_wrong_locks=sum(len(c['unexpected_locked']) for c in negative))
    result=dict(window_baseline=2.35,window_trial=2.,seconds=720,rows=rows,
        baseline_confirmed=len(confirmed),trial_confirmed=len(new_confirmed),retained=len(retained),lost=[brief(e) for e in lost],
        added=[dict(**brief(e),verified=e['verified']) for e in added],
        long_baseline_confirmed=sum(e['source_seconds']>=4 for e in confirmed),
        long_retained=sum(e['source_seconds']>=4 for e in retained),
        trial_unresolved=[brief(e) for e in new_confirmed if not supported(e)],
        confirmation_changes=delays,synthetic=synthetic,
        limitation='Output-event comparison on identical fixed recordings, not exhaustive recall; historical baseline timing is not a paired performance benchmark')
    (TRIAL/'窗口对照结果.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k not in ['confirmation_changes','lost','added','trial_unresolved']},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
