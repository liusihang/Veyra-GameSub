"""Post-retrieval whole-source checks and an auditable review sheet for four videos."""
from collections import defaultdict
import argparse
import csv
import json
from pathlib import Path
import sys

import numpy as np
import soundfile as sf

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from build_police_matching_bundle import OUT,WORK,emit,ro
from gamesub.resources import load_resources
from gamesub.target_fingerprint import AssetReferences
from gamesub.fingerprint import mono
from verify_police_stereo_gameplay import check


def collect(path):
    groups=defaultdict(list);timings=[];resource_times=defaultdict(list)
    for line in path.read_text().splitlines():
        row=json.loads(line);end=row['end'];timings.append(row['ms'])
        for r in row['results']:
            resource_times[r['resource']].append(r['work_ms'])
            matches=[]
            if r['discovery']:matches.append((r['discovery'],False))
            t=r['line'];m=t.get('match')
            if t['state']=='LOCKED' and m and m['capture_timestamp']==end:matches.append((m,True))
            for m,locked in matches:
                key=(r['resource'],m['audio_id']);origin=end-m['offset_seconds']
                g=next((g for g in groups[key] if abs(np.median(g['origins'])-origin)<.18),None)
                if g is None:
                    g=dict(resource=key[0],audio_id=key[1],origins=[],discoveries=[],locks=[],views=[])
                    groups[key].append(g)
                # A lock is a state transition from existing acoustic evidence,
                # not an additional independent position measurement.
                if not locked or not g['origins']:g['origins'].append(origin)
                g['locks' if locked else 'discoveries'].append(end)
                g['views'].append(r['view'])
    events=[]
    for gs in groups.values():
        for g in gs:
            g['predicted_origin']=float(np.median(g.pop('origins')))
            g['views']=sorted(set(v for v in g['views'] if v is not None));events.append(g)
    return events,dict(queries=len(timings),mean_sequential_ms=float(np.mean(timings)),
        p95_sequential_ms=float(np.percentile(timings,95)),over_250ms=sum(x>250 for x in timings),
        resource_work_ms={rid:dict(mean=float(np.mean(t)),p95=float(np.percentile(t,95))) for rid,t in resource_times.items()})


def main(numbers=None,directory=None):
    folder=Path(directory) if directory else OUT/'验证/YouTube固定片段';protocol=json.loads((OUT/'验证/受控混音方案.json').read_text())
    resources={r.id:r for r in load_resources(WORK/'validation/resources.json')}
    connections={rid:ro(r.database) for rid,r in resources.items()}
    refs={rid:AssetReferences(connections[rid],r.references,r.config.rate) for rid,r in resources.items()}
    subtitles={rid:ro(r.subtitles) for rid,r in resources.items()}
    results=[];totals=[];table=[]
    clips=folder/'听校片段';clips.mkdir(exist_ok=True)
    try:
        sources=[s for s in protocol['youtube'] if numbers is None or s['stem'] in numbers]
        for source in sources:
            stem=source['stem'];path=folder/(stem+'.jsonl')
            events,stats=collect(path)
            for i,g in enumerate(sorted(events,key=lambda g:g['predicted_origin']),1):
                rid=g['resource'];rate=resources[rid].config.rate;ref=refs[rid](g['audio_id']);seconds=len(ref)/rate
                begin=max(0,g['predicted_origin']-.75)
                with sf.SoundFile(WORK/('youtube-'+stem+'.wav')) as f:
                    f.seek(round(begin*f.samplerate));begin=f.tell()/f.samplerate
                    raw=f.read(round((seconds+1.5)*f.samplerate),dtype='float32',always_2d=True);sr=f.samplerate
                stereo=np.column_stack([mono(raw[:,c],sr,rate) for c in range(raw.shape[1])])
                views={'mid':mono(stereo,rate,rate),'left':stereo[:,0],'right':stereo[:,1]}
                checks={name:check(q,ref,g['predicted_origin'],begin,rate) for name,q in views.items()}
                verified=any(c['verified'] for c in checks.values())
                cues=subtitles[rid].execute('select src,zh from subtitle_cue where audio_id=? order by a',(g['audio_id'],)).fetchall()
                original=' '.join(c[0] or '' for c in cues);chinese=' '.join(c[1] or '' for c in cues)
                name=f'{stem}-{i:03d}-{g["audio_id"]}'
                original_file=clips/(name+'-原始混音.wav');reference_file=clips/(name+'-库内原声.wav')
                sf.write(original_file,raw,sr,subtype='FLOAT');sf.write(reference_file,ref,rate,subtype='FLOAT')
                row=dict(**g,stem=stem,source_seconds=seconds,verified=verified,checks=checks,
                    verdict='whole_source_verified' if verified else 'needs_listening',
                    source_text=original,translated_text=chinese,untranscribed=not bool(original or chinese),
                    original_mix_file=str(original_file.resolve()),reference_file=str(reference_file.resolve()),
                    clip_begin=begin)
                results.append(row)
                table.append(dict(video=stem,origin=round(g['predicted_origin'],3),seconds=round(seconds,3),
                    first_confirm=min(g['locks']) if g['locks'] else '',locked=bool(g['locks']),verified=verified,
                    resource=rid,audio_id=g['audio_id'],source_text=original,translated_text=chinese,
                    review='',correction=''))
            es=[r for r in results if r['stem']==stem]
            stats.update(video=stem,seconds=180,events=len(es),locked_events=sum(bool(r['locks']) for r in es),
                independently_verified=sum(r['verified'] for r in es),
                verified_locked=sum(r['verified'] and bool(r['locks']) for r in es),
                unresolved_locked=sum(not r['verified'] and bool(r['locks']) for r in es),
                untranscribed_locked=sum(r['untranscribed'] and bool(r['locks']) for r in es),
                long_verified=sum(r['verified'] and r['source_seconds']>=4 for r in es),
                long_verified_locked=sum(r['verified'] and bool(r['locks']) and r['source_seconds']>=4 for r in es))
            totals.append(stats);print(json.dumps(stats,ensure_ascii=False),flush=True)
        suffix='' if numbers is None else '-'+','.join(numbers)
        emit(folder/('独立核查'+suffix+'.json'),dict(seconds=180*len(sources),summaries=totals,events=results,
            criterion='Post-retrieval full original source, >=75% overlap, 400-3000 Hz zero-phase filter, abs NCC>=0.30, origin error<=75ms; independent mid/left/right views',
            limitation='No exhaustive independent gold: verified output is a lower bound; unresolved is not proof of error; timings are sum of sequential offline work and exclude host/transport/startup'))
        with (folder/('人工核对表'+suffix+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(table[0]) if table else ['video','origin','review']);w.writeheader();w.writerows(table)
    finally:
        for db in list(connections.values())+list(subtitles.values()):db.close()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--video',nargs='+',choices=['01','02','03','04']);p.add_argument('--directory',type=Path)
    a=p.parse_args();main(a.video,a.directory)
