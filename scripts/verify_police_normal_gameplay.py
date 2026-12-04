"""Independent original-bank waveform checks after normal-gameplay retrieval."""
from collections import defaultdict
from dataclasses import asdict
import csv
import json
from pathlib import Path
import sys

import numpy as np
from scipy import signal
import soundfile as sf

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_police_normal_gameplay import OUT,WORK,LIBWORK,ASSETS,Config,CompactLibrary,CompactPostings,AssetReferences,emit
from gamesub.fingerprint import mono


def collect():
    events=[]
    for method in ['baseline','target']:
        for path in sorted((OUT/method).glob('*.jsonl')):
            by_id=defaultdict(list)
            for line in path.read_text().splitlines():
                r=json.loads(line)
                if r['discovery']:
                    m=r['discovery'];origin=r['end_s']-m['offset_seconds']
                    groups=by_id[m['audio_id']]
                    g=next((g for g in groups if abs(np.median(g['origins'])-origin)<.18),None)
                    if g is None:
                        g=dict(stem=path.stem,audio_id=m['audio_id'],method=method,origins=[],
                            discoveries=[],locks=[]);groups.append(g)
                    g['origins'].append(origin);g['discoveries'].append(r['end_s'])
                if r['locked_id']:
                    origin=r['end_s']-r['position']
                    group=next((g for g in by_id[r['locked_id']] if abs(np.median(g['origins'])-origin)<.18),None)
                    if group:group['locks'].append(r['end_s'])
            for groups in by_id.values():
                for g in groups:
                    g['predicted_origin']=float(np.median(g.pop('origins')))
                    events.append(g)
    return events


def main():
    p=json.loads((OUT/'protocol.json').read_text());cfg=Config(**p['config'])
    source=LIBWORK/'police-library.cache.sqlite'
    index=CompactPostings(LIBWORK/'compact',source,cfg)
    lib=CompactLibrary(source,cfg,index)
    refs=AssetReferences(lib.db,ASSETS,cfg.rate,WORK/'independent-reference-cache')
    events=collect();jobs=[]
    for event in sorted(events,key=lambda r:(r['stem'],r['audio_id'],r['predicted_origin'])):
        existing=next((j for j in jobs if j['stem']==event['stem'] and j['audio_id']==event['audio_id']
                       and abs(j['predicted_origin']-event['predicted_origin'])<.18),None)
        if existing is None:
            existing={k:event[k] for k in ['stem','audio_id','predicted_origin']};existing['backends']={};jobs.append(existing)
        existing['backends'][event['method']]={k:event[k] for k in ['discoveries','locks','predicted_origin']}
    folder=OUT/'waveform-check';folder.mkdir(exist_ok=True)
    sos=signal.butter(4,[400,3000],fs=cfg.rate,btype='bandpass',output='sos')
    results=[]
    try:
        for i,job in enumerate(jobs):
            reference=refs(job['audio_id']);seconds=len(reference)/cfg.rate
            pcm=OUT/'pcm'/(job['stem']+'.wav')
            begin=max(0,job['predicted_origin']-.75)
            with sf.SoundFile(pcm) as f:
                first=round(begin*f.samplerate);f.seek(first)
                raw=f.read(round((seconds+1.5)*f.samplerate),dtype='float32')
                rate=f.samplerate;begin=first/rate
            mixed=mono(raw,rate,cfg.rate)
            q=signal.sosfiltfilt(sos,mixed.astype(float));a=signal.sosfiltfilt(sos,reference.astype(float))
            num=signal.correlate(q,a,mode='full',method='fft')
            eq=signal.fftconvolve(q*q,np.ones(len(a)),mode='full')
            ea=signal.fftconvolve(np.ones(len(q)),(a*a)[::-1],mode='full')
            scores=num/np.sqrt(np.maximum(1e-20,eq*ea))
            lags=np.arange(len(scores))-(len(a)-1)
            overlap=np.minimum(len(q),lags+len(a))-np.maximum(0,lags)
            keep=overlap>=max(round(.4*cfg.rate),.75*len(a));scores[~keep]=0
            k=int(np.argmax(abs(scores)));origin=begin+lags[k]/cfg.rate
            err=abs(origin-job['predicted_origin'])
            verified=bool(keep[k] and abs(scores[k])>=.30 and err<=.075)
            row=dict(**job,source_seconds=seconds,primary_long_source=seconds>=4,
                abs_correlation=float(abs(scores[k])),correlation=float(scores[k]),
                source_coverage=float(overlap[k]/len(a)),waveform_origin=origin,
                origin_error_seconds=err,verified=verified,
                verdict='waveform_verified' if verified else 'unresolved',
                first_discovery_delay={m:min(r['discoveries'])-origin for m,r in job['backends'].items()},
                first_lock_delay={m:min(r['locks'])-origin if r['locks'] else None for m,r in job['backends'].items()})
            results.append(row)
            name=f'{i+1:03d}-{job["stem"]}-{job["audio_id"]}'
            row['original_mix_file']=str((folder/(name+'-original-mix.wav')).resolve())
            row['reference_file']=str((folder/(name+'-reference.wav')).resolve())
            sf.write(row['original_mix_file'],raw,rate,subtype='FLOAT')
            sf.write(row['reference_file'],reference,cfg.rate,subtype='FLOAT')
            emit(OUT/'独立波形核查.json',results)
            print(json.dumps(row,ensure_ascii=False),flush=True)
    finally:lib.db.close()
    flat=[]
    for r in results:
        flat.append({k:v for k,v in r.items() if k not in ['backends','first_discovery_delay','first_lock_delay']}
                    |dict(backends=','.join(sorted(r['backends'])),
                          baseline_locked=bool(r['backends'].get('baseline',{}).get('locks')),
                          target_locked=bool(r['backends'].get('target',{}).get('locks'))))
    if flat:
        with (OUT/'独立波形核查.csv').open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(flat[0]));w.writeheader();w.writerows(flat)
    summaries=[]
    primary=json.loads((OUT/'source-qualification.json').read_text())['primary']
    for path in sorted((OUT/'baseline').glob('*.summary.json')):
        b=json.loads(path.read_text());stem=b['source']['stem']
        if stem not in primary:continue
        t=json.loads((OUT/'target'/path.name).read_text())
        checks=[r for r in results if r['stem']==stem]
        sums=dict(stem=stem,title=b['source']['title'],url=b['source']['url'],
                  seconds=b['decoded_seconds'],queries=b['queries'])
        for name,s in [('baseline',b),('target',t)]:
            rr=[r for r in checks if name in r['backends']]
            valid=[r for r in rr if r['verified']]
            sums[name]=dict(discovery_events=len(rr),verified_events=len(valid),
                unresolved_events=sum(not r['verified'] for r in rr),
                verified_locked_events=sum(bool(r['backends'][name]['locks']) for r in valid),
                long_source_verified=sum(r['primary_long_source'] for r in valid),
                long_source_locked=sum(r['primary_long_source'] and bool(r['backends'][name]['locks']) for r in valid),
                mean_ms=s['mean_ms'],p95_ms=s['p95_ms'],over_500ms=s['over_500ms'])
        summaries.append(sums)
    emit(OUT/'正常录像验收汇总.json',dict(sources=summaries,events=results,
        note='No exhaustive independent speech annotation: do not report whole-video recall or call unresolved candidates false positives'))


if __name__=='__main__':main()
