"""Full-library native-stereo regression, with an identical-PCM mono control."""
import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

import numpy as np
import soundfile as sf

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from gamesub.config import Config
from gamesub.compact_postings import CompactPostings
from gamesub.live import Display,Engine
from gamesub.multi import AudioWindow
from gamesub.target_fingerprint import TargetLibrary,TargetOptions,AssetReferences

OLD=ROOT/'outputs/警用电台-正常游玩录像验收-2026-12-04'
OUT=ROOT/'outputs/警用电台-双声道增强验收-2026-12-04'
WORK=ROOT/'local/police-stereo-20261204'
BASE=ROOT/'local/police-target-fingerprint-20261204'


def emit(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')


def prepare():
    if (OUT/'protocol.json').exists():raise FileExistsError(OUT/'protocol.json')
    protocol=json.loads((OLD/'protocol.json').read_text())
    sources=json.loads((OLD/'sources.json').read_text())
    for s in sources:
        # Fixed continuous windows, not selected according to new query output.
        s['seconds']=None if s['stem']=='ps5-chase' else 120.
        with Path(s['input']).open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==s['audio_sha256']
    protocol.update(scope='04 full-file plus first continuous 120s of each other normal source',
                    methods=['mono','stereo'],input='Same decoded 48 kHz stereo float32 PCM; no gain/EQ/noise/separation',
                    comparison='Both methods resample the same native PCM to index rate; stereo adds independent channel views',
                    code={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
                          for name in ['gamesub/target_fingerprint.py','gamesub/multi.py','gamesub/fingerprint.py',
                                       'gamesub/veyra_worker.py','gamesub/tracker.py','gamesub/live.py']})
    emit(OUT/'protocol.json',protocol);emit(OUT/'sources.json',sources)


def native_windows(path,cfg,start=0.,stop=None):
    with sf.SoundFile(path) as f:
        assert f.samplerate==48000 and f.channels==2
        origin=round(start*f.samplerate);f.seek(origin)
        last=min(f.frames,round(stop*f.samplerate)) if stop is not None else f.frames
        buf=np.empty((0,2),'float32');width=round(cfg.window*f.samplerate)
        while f.tell()<last:
            block=f.read(min(round(cfg.interval*f.samplerate),last-f.tell()),dtype='float32',always_2d=True)
            if not len(block):break
            buf=np.concatenate((buf,block))[-width:]
            if len(buf)>=round(cfg.warmup*f.samplerate):yield f.tell()/f.samplerate,buf


def run(method,focus=False,label=''):
    proto=json.loads((OUT/'protocol.json').read_text());cfg=Config(**proto['config'])
    library=WORK/'library.sqlite'
    idx=CompactPostings(BASE/'compact',library,cfg)
    lib=TargetLibrary(library,cfg,options=TargetOptions(**proto['options']),posting_index=idx)
    lib.references=AssetReferences(lib.db,ROOT/'outputs/警用电台-原声资产-2026-12-03',cfg.rate,WORK/'reference-cache')
    lib.audio_channel_mask=3
    # Compile the fixed index-compatible feature routines before timing.
    dummy=np.random.default_rng(29).normal(0,.01,cfg.rate*2).astype('float32')
    lib.raw(dummy);lib.target(dummy);lib.evidence(dummy,0.)
    name=('focus-' if focus else '')+method
    folder=OUT/((label+'-' if label else '')+name);folder.mkdir(exist_ok=True)
    try:
        for source in json.loads((OUT/'sources.json').read_text()):
            if focus and source['stem']!='ps5-chase':continue
            path=WORK/'native-pcm'/(source['stem']+'.wav')
            if not path.exists():
                path.parent.mkdir(exist_ok=True)
                cmd=['ffmpeg','-v','error','-i',source['input']]
                if source['seconds'] is not None:cmd+=['-t',str(source['seconds'])]
                subprocess.run(cmd+['-vn','-ac','2','-ar','48000','-c:a','pcm_f32le',str(path)],check=True)
            dest=folder/(source['stem']+'.jsonl')
            if dest.exists():raise FileExistsError(dest)
            display=Display();engine=Engine(lib,display);ms=[];discovered=set();locked=set();next_status=0
            started=time.monotonic()
            with dest.open('w') as f:
                for end,y in native_windows(path,cfg,354. if focus else 0.,374. if focus else None):
                    t=time.perf_counter();window=AudioWindow(y,48000,end,3)
                    lib.query_cache=window
                    try:found=engine.step(window.pcm(cfg,multichannel=method=='stereo'),end)
                    finally:lib.query_cache=None
                    elapsed=(time.perf_counter()-t)*1000;ms.append(elapsed)
                    diag=lib.last_diagnostics
                    row=dict(end_s=end,ms=elapsed,discovery=asdict(found) if found else None,
                             locked_id=display.line.audio_id,state=display.line.state,position=display.line.pos,
                             selected_view=diag.get('selected_view','mono'),
                             views=[dict(view=v['view'],stage=v['stage'],
                                         query_hashes=v.get('query_hashes',0)) for v in diag.get('views',[])])
                    f.write(json.dumps(row)+'\n');f.flush()
                    if found:discovered.add(found.audio_id)
                    if row['locked_id']:locked.add(row['locked_id'])
                    if end>=next_status:
                        next_status=end+120
                        emit(WORK/'progress.json',dict(method=method,source=source['stem'],seconds=end,
                                                      queries=len(ms),wall_seconds=time.monotonic()-started))
                        print(json.dumps(dict(method=method,source=source['stem'],seconds=end,queries=len(ms))),flush=True)
            summary=dict(source=source['stem'],method=method,queries=len(ms),mean_ms=float(np.mean(ms)),
                         p95_ms=float(np.percentile(ms,95)),over_500ms=sum(x>500 for x in ms),
                         discovery_ids=sorted(discovered),locked_ids=sorted(locked),wall_seconds=time.monotonic()-started)
            emit(dest.with_suffix('.summary.json'),summary)
            print('COMPLETE '+json.dumps(summary),flush=True)
    finally:lib.close()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['prepare','mono','stereo']);p.add_argument('--focus',action='store_true')
    p.add_argument('--label',default='')
    a=p.parse_args();prepare() if a.action=='prepare' else run(a.action,a.focus,a.label)
