"""Frozen synthetic game-style mixes and supplied gameplay windows, full police bundle."""
import argparse
from dataclasses import asdict,replace
import hashlib
import json
from math import gcd
from pathlib import Path
import subprocess
import sys
import time

import numpy as np
from scipy.signal import resample_poly
import soundfile as sf

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from build_police_matching_bundle import WORK,OUT,emit,ro
from gamesub.resources import load_resources
from gamesub.police_fingerprint import OpusDecoder,load_asset_reader
from gamesub.live import Display,Engine
from gamesub.multi import AudioWindow

TEST=OUT/'验证';RATE=48000
YOUTUBE=ROOT/'outputs/警用电台-YouTube游玩素材-2026-12-04'


def resample(x,rate):
    g=gcd(rate,RATE)
    return resample_poly(x,RATE//g,rate//g).astype('float32') if rate!=RATE else x.astype('float32')


def native(resource,aid):
    db=ro(resource.database);row=db.execute('select info from tracks where id=?',(aid,)).fetchone();db.close()
    m=json.loads(row[0]);reader=load_asset_reader(resource.references)
    blob=(resource.references/'原始音频包'/m['voice_group']/(m['bank_offset_hex']+'.awc')).read_bytes()
    entry=reader.streams(blob)[m['stream_index']];pcm=OpusDecoder().decode(entry)
    return resample(pcm.astype('float32')/32768,entry[2])


def rms(x):return float(np.sqrt(np.mean(np.square(x,dtype=float))))


def loop(x,n,shift=0):
    return np.resize(np.roll(x,shift),n).astype('float32')


def prepare():
    TEST.mkdir(exist_ok=True);folder=WORK/'mixes';folder.mkdir(exist_ok=True)
    if (TEST/'受控混音方案.json').exists():raise FileExistsError('Frozen protocol already exists')
    resources={r.id:r for r in load_resources(WORK/'validation/resources.json')}
    backgrounds={}
    bgroot=ROOT/'outputs/警用电台-目标指纹架构验收-2026-12-04/backgrounds'
    for key,name in [('engine','development-engine.wav'),('action','development-action.wav'),
                     ('speech','test-speech.wav'),('music','test-music.wav')]:
        y,sr=sf.read(bgroot/name,dtype='float32');backgrounds[key]=resample(y,sr)
    targets=[('dispatch','police_dispatch','audio_b3935000_0d08190e'),
             ('officer-radio','police_officers','audio_43f6a2000_0dc3fbd9'),
             ('officer-scene','police_officers','audio_36a183000_03830896'),
             ('supplement','police_radio_supplement','audio_669a90000_0025fa31')]
    cases=[];n=7*RATE;first=2*RATE
    for label,rid,aid in targets:
        x=native(resources[rid],aid);x=x*(.05/max(rms(x),1e-8))
        for mode,snr in [('clean',None),('engine',0.),('gunfire',-6.),('speech-spatial',-3.)]:
            y=np.zeros(n,'float32');y[first:first+len(x)]=x
            pan=-.7 if mode=='speech-spatial' and label=='officer-scene' else 0.
            angle=(pan+1)*np.pi/4;voice=np.column_stack((y*np.cos(angle),y*np.sin(angle)))
            if mode=='speech-spatial' and label=='officer-scene':
                voice+=.12*np.roll(voice,round(.04*RATE),axis=0)+.06*np.roll(voice,round(.08*RATE),axis=0)
            b=np.zeros_like(voice)
            if mode!='clean':
                key='engine' if mode=='engine' else 'action' if mode=='gunfire' else 'speech'
                left=loop(backgrounds[key],n,1341);right=loop(backgrounds[key],n,1341+round(.001*RATE))
                b=np.column_stack((left,.65*right));b/=max(rms(b),1e-8)
                if mode=='speech-spatial':
                    bed=loop(backgrounds['engine'],n,3121);b+=.3*np.column_stack((bed,np.roll(bed,17)))
                active=slice(first,first+len(x));b*=rms(voice[active])/max(rms(b[active]),1e-8)*10**(-snr/20)
            mixed=voice+b;gain=min(1.,.95/max(float(abs(mixed).max()),1e-9));mixed*=gain
            stem=label+'-'+mode;path=folder/(stem+'.wav');sf.write(path,mixed,RATE,subtype='FLOAT')
            cases.append(dict(stem=stem,file=str(path),expected_ids=[aid],resource=rid,voice_begin=2.,voice_seconds=len(x)/RATE,
                snr_db=snr,pan=pan,room_echo=mode=='speech-spatial' and label=='officer-scene',global_gain=gain))
    for key in backgrounds:
        x=loop(backgrounds[key],n,5827);x=x*(.05/max(rms(x),1e-8));y=np.column_stack((x,np.roll(x,43)*.8))
        path=folder/('negative-'+key+'.wav');sf.write(path,y,RATE,subtype='FLOAT')
        cases.append(dict(stem='negative-'+key,file=str(path),expected_ids=[],resource=None))
    manifest=[]
    for number in ['01','02','03','04']:
        files=list(YOUTUBE.glob(number+'_*.mkv'));assert len(files)==1
        file=files[0];probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries',
            'stream=codec_type,sample_rate,channels:format=duration','-of','json',str(file)],text=True))
        manifest.append(dict(stem=number,file=str(file),start=0.,seconds=180.,probe=probe))
    protocol=dict(seed=20261204,rate=RATE,channels=2,cases=cases,youtube=manifest,
        backgrounds={k:str(bgroot/n) for k,n in [('engine','development-engine.wav'),('action','development-action.wav'),('speech','test-speech.wav'),('music','test-music.wav')]},
        source='Engine/action: original core.policescanner car-engine/siren/gunfire banks; speech/music: existing game source audio',
        assumptions='Measured dispatch mid-band and central-channel behavior; no extra radio EQ on preprocessed source; scene pan/echo are controlled nuisance parameters, not a claim of exact runtime coefficients',
        game_effect_reference=str(ROOT/'reports/police-radio-acoustics-2026-12-04.md'),
        limitation='Synthetic mixes test hypotheses; online recordings have no exhaustive truth; physical capture acceptance awaits user recordings')
    emit(TEST/'受控混音方案.json',protocol)
    print(json.dumps(dict(positive=16,negative=4,youtube_seconds=720)),flush=True)


def opened(window_seconds=None):
    result=[]
    for r in load_resources(WORK/'validation/resources.json'):
        if window_seconds is not None:r=replace(r,config=replace(r.config,window=window_seconds))
        lib=r.open();d=Display();e=Engine(lib,d)
        result.append((r,lib,d,e))
    dummy=np.random.default_rng(781).normal(0,.01,(2*RATE,2)).astype('float32')
    window=AudioWindow(dummy,RATE,0.,3)
    for r,lib,d,e in result:
        lib.audio_channel_mask=3;lib.query_cache=window
        try:lib.evidence(window.pcm(r.config,multichannel=True),0.)
        finally:lib.query_cache=None
    return result


def replay(resources,path,output):
    times=[];locks=set();discovered=set();first={};queries=0
    resource_times={r.id:[] for r,_,_,_ in resources}
    for r,lib,d,e in resources:e.reset();lib.view_hint=None
    with sf.SoundFile(path) as f,output.open('w') as log:
        assert (f.samplerate,f.channels)==(RATE,2)
        buf=np.empty((0,2),'float32');step=RATE//4;width=round(max(r.config.window for r,_,_,_ in resources)*RATE)
        while f.tell()+step<=f.frames:
            block=f.read(step,dtype='float32',always_2d=True);buf=np.concatenate((buf,block))[-width:]
            if len(buf)<round(1.5*RATE):continue
            end=f.tell()/RATE;window=AudioWindow(buf,RATE,end,3);start=time.perf_counter();results=[]
            for r,lib,d,e in resources:
                resource_start=time.perf_counter()
                lib.query_cache=window
                try:hit=e.step(window.pcm(r.config,multichannel=True),end)
                finally:lib.query_cache=None
                resource_ms=(time.perf_counter()-resource_start)*1000
                resource_times[r.id].append(resource_ms)
                if hit:discovered.add(hit.audio_id)
                if d.line.state=='LOCKED' and d.line.match and d.line.match.capture_timestamp==end:
                    locks.add(d.line.audio_id);first.setdefault(d.line.audio_id,end)
                results.append(dict(resource=r.id,discovery=asdict(hit) if hit else None,
                    line=asdict(d.line),can_lock=e.last_evidence.can_lock,view=lib.last_diagnostics.get('selected_view'),
                    verification=lib.last_diagnostics.get('verification'),work_ms=resource_ms))
            ms=(time.perf_counter()-start)*1000;times.append(ms);queries+=1
            log.write(json.dumps(dict(end=end,ms=ms,results=results))+'\n')
            if end%60==0:
                print(json.dumps(dict(file=path.name,processed_seconds=end,locked_ids=len(locks)),ensure_ascii=False),flush=True)
    return dict(queries=queries,discovery_ids=sorted(discovered),locked_ids=sorted(locks),first_locks=first,
        mean_sequential_ms=float(np.mean(times)),p95_sequential_ms=float(np.percentile(times,95)),
        resource_work_ms={rid:dict(mean=float(np.mean(t)),p95=float(np.percentile(t,95))) for rid,t in resource_times.items()})


def run(action,number=None,window_seconds=None,output_root=None):
    protocol=json.loads((TEST/'受控混音方案.json').read_text());resources=opened(window_seconds);results=[]
    destination=Path(output_root) if output_root else TEST
    destination.mkdir(parents=True,exist_ok=True)
    try:
        cases=protocol['cases']
        if action=='smoke':cases=[x for x in cases if x['stem']=='supplement-clean']
        if action in ('synthetic','smoke'):
            folder=destination/('受控混音' if action=='synthetic' else '窗口回归');folder.mkdir(exist_ok=True)
            for case in cases:
                result=replay(resources,case['file'],folder/(case['stem']+'.jsonl'))
                result.update(stem=case['stem'],expected_ids=case['expected_ids'],window_seconds=resources[0][0].config.window,
                    expected_locked=bool(set(case['expected_ids'])&set(result['locked_ids'])),
                    unexpected_locked=sorted(set(result['locked_ids'])-set(case['expected_ids'])))
                emit(folder/(case['stem']+'.summary.json'),result);results.append(result)
                print(json.dumps(result,ensure_ascii=False),flush=True)
            emit(destination/('受控混音结果.json' if action=='synthetic' else '窗口回归结果.json'),results)
        else:
            source=next(s for s in protocol['youtube'] if s['stem']==number)
            pcm=WORK/('youtube-'+number+'.wav')
            if not pcm.exists():subprocess.run(['ffmpeg','-v','error','-nostdin','-n','-i',source['file'],'-t','180','-vn','-ar',str(RATE),'-ac','2','-c:a','pcm_f32le',str(pcm)],check=True)
            folder=destination/'YouTube固定片段';folder.mkdir(exist_ok=True)
            result=replay(resources,pcm,folder/(number+'.jsonl'));result.update(source=source,window_seconds=resources[0][0].config.window,scope='First continuous180s, original decoded audio; no EQ/denoise/separation; no exhaustive gold')
            emit(folder/(number+'.summary.json'),result);print(json.dumps(result,ensure_ascii=False),flush=True)
    finally:
        for r,lib,d,e in resources:lib.close()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['prepare','smoke','synthetic','video']);p.add_argument('--video',choices=['01','02','03','04'])
    p.add_argument('--window',type=float);p.add_argument('--output',type=Path);a=p.parse_args()
    prepare() if a.action=='prepare' else run(a.action,a.video,a.window,a.output)
