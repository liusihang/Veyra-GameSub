"""Real-time native VASR pipe -> full-library stereo matcher -> timed caption."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import struct
import sys
import threading
import time

import soundfile as sf

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from gamesub import veyra_worker as worker
from gamesub.config import Config
from gamesub.compact_postings import CompactPostings
from gamesub.target_fingerprint import TargetLibrary,TargetOptions,AssetReferences

WORK=ROOT/'local/police-stereo-20261204'
OUT=ROOT/'outputs/警用电台-双声道增强验收-2026-12-04'
proto=json.loads((OUT/'protocol.json').read_text())
cfg=Config(**proto['config'])
text=json.loads((ROOT/'local/police-normal-gameplay-20261204/full-04/359-found-subtitle.json').read_text())
aid=text['asset_id']
opened=threading.Event()
trace=[]
capture_anchor=0
injected_delay_ms=0
delay_applied=False
class Resource:
    id='police_dispatch';config=cfg;priority=40
    def open(self):
        library=WORK/'library.sqlite'
        index=CompactPostings(ROOT/'local/police-target-fingerprint-20261204/compact',library,cfg)
        lib=TargetLibrary(library,cfg,options=TargetOptions(**proto['options']),posting_index=index)
        lib.references=AssetReferences(lib.db,ROOT/'outputs/警用电台-原声资产-2026-12-03',cfg.rate,WORK/'reference-cache')
        original_evidence=lib.evidence
        def evidence(samples,end,expected=None,elapsed=None):
            global delay_applied
            started=time.perf_counter()
            result=original_evidence(samples,end,expected,elapsed)
            if injected_delay_ms and not delay_applied and capture_anchor and 1.9 <= end-capture_anchor/1e6 <= 2.1:
                delay_applied=True
                threading.Event().wait(injected_delay_ms/1000)
            trace.append(dict(end=end,completed_us=worker._clock_us(),ms=(time.perf_counter()-started)*1000,
                              discovery=vars(result.discovery) if result.discovery else None,
                              expected=expected,view=lib.last_diagnostics.get('selected_view')))
            return result
        lib.evidence=evidence
        # The legacy full fingerprint DB has no attached subtitle pack. This
        # fixture supplies the EXISTING translation only after an ID is found;
        # no target allow-list, ID, timing or transcript enters the retriever.
        old_cues=lib.cues
        duration=lib.tracks[lib.by_id[aid]][2]
        lib.cues=lambda found: [(0.,duration,text['canonical_en'],text['zh'],'Central dispatch')] if found==aid else old_cues(found)
        opened.set()
        return lib


def main(delay_ms=0, seconds=12):
    global capture_anchor,injected_delay_ms
    injected_delay_ms=delay_ms
    os.environ['GAMESUB_OBS_PORT']='0'
    events=[];failures=[];lock=threading.Lock();ready=threading.Event()
    old_write=worker._write
    def output(event,**fields):
        with lock:
            if event!='credit':events.append(dict(event=event,received_us=worker._clock_us(),**fields))
        if event=='ready':ready.set()
    worker._write=output
    read,write=os.pipe()
    def serve():
        try:worker._serve_resources([Resource()],read)
        except BaseException as exc:failures.append(repr(exc))
    thread=threading.Thread(target=serve,daemon=True);thread.start()
    try:
        assert ready.wait(10) and opened.wait(15)
        with sf.SoundFile(WORK/'native-pcm/ps5-chase.wav') as f:
            assert (f.samplerate,f.channels)==(48000,2)
            f.seek(354*48000);pcm=f.read(seconds*48000,dtype='float32',always_2d=True)
        anchor=worker._clock_us()+150_000
        capture_anchor=anchor
        def send(kind,payload=b'',stamp=0):
            data=memoryview(struct.pack('<4sIQqII',b'VASR',kind,9,stamp,len(payload),0)+payload)
            while data:data=data[os.write(write,data):]
        send(2)
        send(1,json.dumps(dict(protocol=2,sample_rate=48000,channels=2,channel_mask=3,sample_format='f32le')).encode())
        for first in range(0,len(pcm),480):
            stamp=anchor+first*1_000_000//48000
            wait=(stamp-150_000-worker._clock_us())/1_000_000
            if wait>0:threading.Event().wait(wait)
            send(3,pcm[first:first+480].astype('<f4',copy=False).tobytes(),stamp)
        threading.Event().wait(.3)
        send(4);thread.join(5)
        assert not thread.is_alive() and not failures,failures
        matched=[e for e in events if e['event']=='caption' and any(
            c.get('audio_id')==aid for c in e.get('channels',[]))]
        grid_aligned=bool(trace) and all(abs((t['end']-anchor/1e6)/cfg.interval
            -round((t['end']-anchor/1e6)/cfg.interval))<2e-6 for t in trace)
        result=dict(success=bool(matched),known_case=aid,rate=48000,channels=2,
                    raw_pcm_sha256=hashlib.sha256(pcm.tobytes()).hexdigest(),
                    anchor_us=anchor,pcm_seconds=len(pcm)/48000,captions=matched,events=events,trace=trace,failures=failures,
                    injected_delay_ms=delay_ms,delay_applied=delay_applied,grid_aligned=grid_aligned,
                    scope='Actual OS pipe, native PCM parser and full-library MultiEngine; existing subtitle mapping supplied after lookup; no Windows host/capture claim')
        target='native-pipe-delayed-smoke.json' if delay_ms else 'native-pipe-smoke.json'
        (OUT/target).write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(dict(success=bool(matched),captions=len(matched),
                              first_received_video_seconds=354+(matched[0]['received_us']-anchor)/1e6 if matched else None),ensure_ascii=False),flush=True)
        assert matched,'The known missed call did not produce a native-pipe caption'
        assert grid_aligned,'A delayed query moved the native PCM window grid'
        assert not delay_ms or delay_applied,'The requested delay was not exercised'
        assert all(e['received_us']<e['valid_until_us'] for e in matched),'Caption arrived after expiry'
        assert any(c['translation']==text['zh'] for e in matched for c in e['channels'] if c['audio_id']==aid)
    finally:
        os.close(write);os.close(read);worker._write=old_write


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--delay-ms',type=int,default=0)
    parser.add_argument('--seconds',type=int,default=12)
    args=parser.parse_args();main(args.delay_ms,args.seconds)
