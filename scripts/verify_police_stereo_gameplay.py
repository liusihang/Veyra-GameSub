"""Independent full-source waveform checks for identical-PCM stereo regression."""
from collections import defaultdict
import argparse
import json
from pathlib import Path
import sys

import numpy as np
from scipy import signal
import soundfile as sf

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from gamesub.config import Config
from gamesub.target_fingerprint import AssetReferences
from gamesub.fingerprint import mono
from test_police_stereo_gameplay import OUT,WORK


def collect(stereo_dir='stereo'):
    jobs=[];timings={}
    for method in ['mono','stereo']:
        timings[method]=[]
        folder=stereo_dir if method=='stereo' else method
        for path in sorted((OUT/folder).glob('*.jsonl')):
            by_id=defaultdict(list)
            for line in path.read_text().splitlines():
                r=json.loads(line);timings[method].append(r['ms'])
                if r['discovery']:
                    m=r['discovery'];origin=r['end_s']-m['offset_seconds']
                    group=next((g for g in by_id[m['audio_id']] if abs(np.median(g['origins'])-origin)<.18),None)
                    if group is None:
                        group=dict(stem=path.stem,audio_id=m['audio_id'],origins=[],discoveries=[],locks=[])
                        by_id[m['audio_id']].append(group)
                    group['origins'].append(origin);group['discoveries'].append(r['end_s'])
                if r['locked_id']:
                    origin=r['end_s']-r['position']
                    group=next((g for g in by_id[r['locked_id']] if abs(np.median(g['origins'])-origin)<.18),None)
                    if group:group['locks'].append(r['end_s'])
            for groups in by_id.values():
                for g in groups:
                    predicted=float(np.median(g.pop('origins')))
                    job=next((j for j in jobs if j['stem']==g['stem'] and j['audio_id']==g['audio_id']
                              and abs(j['predicted_origin']-predicted)<.18),None)
                    if job is None:
                        job=dict(stem=g['stem'],audio_id=g['audio_id'],predicted_origin=predicted,methods={});jobs.append(job)
                    job['methods'][method]=dict(discoveries=g['discoveries'],locks=g['locks'])
    return jobs,timings


def check(q,reference,predicted,begin,rate):
    sos=signal.butter(4,[400,3000],fs=rate,btype='bandpass',output='sos')
    q=signal.sosfiltfilt(sos,q.astype(float));a=signal.sosfiltfilt(sos,reference.astype(float))
    num=signal.correlate(q,a,mode='full',method='fft')
    eq=signal.fftconvolve(q*q,np.ones(len(a)),mode='full')
    ea=signal.fftconvolve(np.ones(len(q)),(a*a)[::-1],mode='full')
    score=num/np.sqrt(np.maximum(1e-20,eq*ea))
    lags=np.arange(len(score))-(len(a)-1)
    overlap=np.minimum(len(q),lags+len(a))-np.maximum(0,lags)
    keep=overlap>=max(round(.4*rate),.75*len(a));score[~keep]=0
    k=int(np.argmax(abs(score)));origin=begin+lags[k]/rate;err=abs(origin-predicted)
    return dict(abs_correlation=float(abs(score[k])),origin=origin,origin_error=err,
                source_coverage=float(overlap[k]/len(a)),
                verified=bool(keep[k] and abs(score[k])>=.30 and err<=.075))


def main():
    import sqlite3
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stereo-dir',default='stereo')
    parser.add_argument('--output',default='独立核查与统计.json')
    args=parser.parse_args()
    cfg=Config(**json.loads((OUT/'protocol.json').read_text())['config'])
    db=sqlite3.connect((WORK/'library.sqlite').as_uri()+'?mode=ro',uri=True)
    refs=AssetReferences(db,ROOT/'outputs/警用电台-原声资产-2026-12-03',cfg.rate,WORK/'independent-reference-cache')
    jobs,timings=collect(args.stereo_dir);results=[];duration=0
    sources=json.loads((OUT/'sources.json').read_text())
    for source in sources:
        with sf.SoundFile(WORK/'native-pcm'/(source['stem']+'.wav')) as f:duration+=f.frames/f.samplerate
    for job in jobs:
        ref=refs(job['audio_id']);seconds=len(ref)/cfg.rate
        begin=max(0,job['predicted_origin']-.75)
        with sf.SoundFile(WORK/'native-pcm'/(job['stem']+'.wav')) as f:
            first=round(begin*f.samplerate);f.seek(first);begin=first/f.samplerate
            raw=f.read(round((seconds+1.5)*f.samplerate),dtype='float32',always_2d=True);rate=f.samplerate
        # Full-source verification must not reuse the bounded query window.
        stereo=np.column_stack([mono(raw[:,c],rate,cfg.rate) for c in range(raw.shape[1])])
        views={'mid':mono(stereo,cfg.rate,cfg.rate),'left':stereo[:,0],'right':stereo[:,1]}
        checks={name:check(q,ref,job['predicted_origin'],begin,cfg.rate) for name,q in views.items()}
        verified=any(c['verified'] for c in checks.values())
        row=dict(**job,source_seconds=seconds,verified=verified,checks=checks)
        results.append(row)
    db.close()
    totals={}
    for method,ms in timings.items():
        es=[e for e in results if method in e['methods']];good=[e for e in es if e['verified']]
        totals[method]=dict(queries=len(ms),output_events=len(es),verified_events=len(good),
                           verified_locked=sum(bool(e['methods'][method]['locks']) for e in good),
                           unresolved_events=sum(not e['verified'] for e in es),
                           unresolved_locked=sum(not e['verified'] and bool(e['methods'][method]['locks']) for e in es),
                           duration_groups={str(cut):dict(verified=sum(e['source_seconds']>=cut for e in good),
                               locked=sum(e['source_seconds']>=cut and bool(e['methods'][method]['locks']) for e in good))
                                            for cut in [2,3,4]},
                           mean_ms=float(np.mean(ms)),p95_ms=float(np.percentile(ms,95)),over_500ms=sum(x>500 for x in ms))
    lost=[dict(stem=e['stem'],audio_id=e['audio_id'],origin=e['predicted_origin']) for e in results
          if e['verified'] and 'mono' in e['methods'] and 'stereo' not in e['methods']]
    summaries=[]
    for s in sources:
        row=dict(stem=s['stem'])
        for method in ['mono','stereo']:
            es=[e for e in results if e['stem']==s['stem'] and method in e['methods']]
            row[method]=dict(verified=sum(e['verified'] for e in es),
                            locked=sum(e['verified'] and bool(e['methods'][method]['locks']) for e in es),
                            unresolved=sum(not e['verified'] for e in es))
        summaries.append(row)
    data=dict(seconds=duration,source_count=len(sources),query_directories=dict(mono='mono',stereo=args.stereo_dir),
              totals=totals,sources=summaries,
              lost_verified_mono=lost,events=results,
              verification='Post-retrieval original PCM check per L/R/mid, 400-3000 Hz, full-source coverage >=75%, |NCC|>=.30, origin error <=75ms; same criterion for both methods',
              limitation='No exhaustive independent full-video truth; unresolved does not mean false; processing latency excludes capture/transport/initial compilation')
    (OUT/args.output).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:v for k,v in data.items() if k!='events'},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
