"""Frozen full-library baseline/target replay on normal gameplay recordings.

No source EQ, denoising, separation, amplitude normalization or added noise.
Post-match verification is a separate stage and never feeds retrieval hints.
"""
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
from gamesub.compact_postings import CompactPostings,CompactLibrary
from gamesub.fingerprint import mono
from gamesub.live import Display,Engine,replay_windows
from gamesub.target_fingerprint import TargetLibrary,TargetOptions,AssetReferences

WORK=ROOT/'local/police-normal-gameplay-20261204'
OUT=ROOT/'outputs/警用电台-正常游玩录像验收-2026-12-04'
PRIOR=ROOT/'outputs/警用电台-目标指纹架构验收-2026-12-04'
LIBWORK=ROOT/'local/police-target-fingerprint-20261204'
MEDIA=ROOT/'local/police-gameplay-validation-20261203/media'
ASSETS=ROOT/'outputs/警用电台-原声资产-2026-12-03'


def emit(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
    tmp.replace(path)


def digest(p):
    with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def prepare():
    OUT.mkdir(parents=True,exist_ok=True);WORK.mkdir(exist_ok=True)
    if (OUT/'protocol.json').exists():raise ValueError('Existing frozen protocol')
    sources=[]
    for stem in ['five-star','hideout','gunshop','escape']:
        source=json.loads((MEDIA/(stem+'-source.json')).read_text())
        path=MEDIA/(stem+'.m4a')
        assert digest(path)==source['audio_sha256'],stem
        sources.append(dict(**source,input=str(path),start=0.,seconds=None,
            scope='complete published audio track; not scanner compilation',
            admission='provisional normal gameplay; publication audit separately recorded'))
    emit(OUT/'sources.json',sources)
    p=json.loads((PRIOR/'protocol.json').read_text())
    options=json.loads((PRIOR/'selection.json').read_text())['options']
    code={name:digest(ROOT/name) for name in ['gamesub/config.py','gamesub/fingerprint.py',
        'gamesub/target_fingerprint.py','gamesub/compact_postings.py','gamesub/live.py',
        'gamesub/tracker.py','scripts/test_police_normal_gameplay.py']}
    protocol=dict(date='2026-12-04',config=p['config'],options=options,
        excludes=['BV1kxyozoE5F and all P01–P08 clips','target-separated or EQ-enhanced compilations','synthetic mixtures'],
        processing='FFmpeg decode + 16k mono, then original per-window resampling only',
        method='Actual replay_windows / Engine.step / Tracker, same full library and thresholds',
        corpus_sha256='d86816eb337f9cf20d978913ba6bbb321b07fc5b907619282c4a1968563c33ea',
        additional_sources='Freeze separate additional-source manifest before running those videos',
        short_calls='Record incidentally but do not use isolated <4s source clips as primary acceptance positives',
        independent_check=dict(band_hz=[400,3000],min_abs_correlation=.30,
            min_source_coverage=.75,max_origin_error_seconds=.075,
            failed_check='unresolved, not automatically a false match'),
        metrics='verified source events, locks, unresolved candidates, processing latency; no full-video recall without independent exhaustive gold',
        code=code)
    emit(OUT/'protocol.json',protocol)
    print(json.dumps(dict(prepared=True,sources=len(sources),output=str(OUT)),ensure_ascii=False),flush=True)


def decode(source):
    dest=OUT/'pcm'/(source['stem']+'.wav')
    dest.parent.mkdir(exist_ok=True)
    if not dest.exists():
        cmd=['ffmpeg','-v','error','-ss',str(source['start']),'-i',source['input']]
        if source['seconds'] is not None:cmd+=['-t',str(source['seconds'])]
        subprocess.run(cmd+['-vn','-ac','1','-ar','16000','-c:a','pcm_f32le',str(dest)],check=True)
    return dest


def run(method,manifest=None):
    protocol=json.loads((OUT/'protocol.json').read_text())
    cfg=Config(**protocol['config'])
    libpath=LIBWORK/'police-library.cache.sqlite'
    index=CompactPostings(LIBWORK/'compact',libpath,cfg)
    if method=='baseline':lib=CompactLibrary(libpath,cfg,index)
    else:
        lib=TargetLibrary(libpath,cfg,options=TargetOptions(**protocol['options']),posting_index=index)
        lib.references=AssetReferences(lib.db,ASSETS,cfg.rate,WORK/'candidate-reference-cache')
    assert getattr(lib,'query_cache',None) is None
    dummy=np.random.default_rng(29).normal(0,.01,cfg.rate*2).astype(np.float32)
    lib.hashes(dummy)
    if method=='target':lib.raw(dummy);lib.target(dummy)
    folder=OUT/method;folder.mkdir(exist_ok=True)
    sources=json.loads((manifest or OUT/'sources.json').read_text())
    summaries=[]
    try:
        for source in sources:
            dest=folder/(source['stem']+'.jsonl')
            if dest.exists():raise ValueError('Refusing to overwrite '+str(dest))
            pcm=decode(source)
            display=Display();engine=Engine(lib,display)
            rows=[];started=time.monotonic();last_progress=-1
            with dest.open('w') as output,sf.SoundFile(pcm) as f:
                for stamp,y in replay_windows(f,cfg):
                    if y is None:continue
                    tic=time.perf_counter();m=engine.step(mono(y,f.samplerate,cfg.rate),stamp)
                    ms=(time.perf_counter()-tic)*1000
                    ev=engine.last_evidence;line=display.line
                    diag=getattr(lib,'last_diagnostics',{})
                    row=dict(end_s=stamp,ms=ms,discovery=asdict(m) if m else None,
                        continuation=asdict(ev.continuation) if ev.continuation else None,
                        locked_id=line.audio_id,position=line.pos,state=line.state,
                        level_db=display.level,stage=diag.get('stage'),
                        candidates=diag.get('candidates',[]),verification=diag.get('verification'))
                    output.write(json.dumps(row)+'\n');output.flush();rows.append(row)
                    progress=int(stamp//120)
                    if progress>last_progress:
                        last_progress=progress
                        status=dict(method=method,source=source['stem'],audio_seconds=round(stamp,1),
                            queries=len(rows),discoveries=sum(r['discovery'] is not None for r in rows),
                            locks=sum(r['locked_id'] is not None for r in rows),
                            wall_seconds=round(time.monotonic()-started))
                        emit(WORK/'progress.json',status);print(json.dumps(status),flush=True)
                duration=f.frames/f.samplerate
            s=dict(source=source,method=method,decoded_seconds=duration,queries=len(rows),
                discovery_windows=sum(r['discovery'] is not None for r in rows),
                locked_windows=sum(r['locked_id'] is not None for r in rows),
                discovery_ids=sorted({r['discovery']['audio_id'] for r in rows if r['discovery']}),
                locked_ids=sorted({r['locked_id'] for r in rows if r['locked_id']}),
                mean_ms=float(np.mean([r['ms'] for r in rows])),
                p95_ms=float(np.percentile([r['ms'] for r in rows],95)),
                over_500ms=sum(r['ms']>500 for r in rows),wall_seconds=time.monotonic()-started,
                pcm_sha256=digest(pcm))
            emit(folder/(source['stem']+'.summary.json'),s);summaries.append(s)
            print('COMPLETE '+json.dumps(s,ensure_ascii=False),flush=True)
    finally:lib.db.close()
    return summaries


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['prepare','baseline','target'])
    p.add_argument('--manifest',type=Path);a=p.parse_args()
    if a.action=='prepare':prepare()
    else:run(a.action,a.manifest)
