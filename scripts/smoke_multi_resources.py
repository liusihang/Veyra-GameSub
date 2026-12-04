"""Real-time VASR playback against independent radio and NPC resources."""
import argparse
import json
import os
from pathlib import Path
import queue
import struct
import subprocess
import sys
import threading
import time

import soundfile as sf

HEADER=struct.Struct('<4sIQqII')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--resources',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--runtime',type=Path)
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    sys.path.insert(0,str((args.runtime or root).resolve()))
    from gamesub.fingerprint import mono
    cases=[('radio',root/'local/windows-real-check.wav','audio_1d154d000_00000000_18c39e4a'),
           ('npc',Path('/Volumes/sata12T/GTA6Video/outputs/GameSub-NPC环境闲聊-扩展整理-2026-12-04/原始片段/audio/audio_59a132000_0a8ac5ee.opus'),'audio_59a132000_0a8ac5ee')]
    manifest=args.resources.resolve().with_name(f'.smoke-resources-{os.getpid()}.json')
    original_manifest=json.loads(args.resources.read_text())
    manifest.write_text(json.dumps(original_manifest))
    command=[sys.executable,'-u','-m','gamesub','--resources',str(manifest),'veyra-worker']
    cwd=(args.runtime or root).resolve()
    env=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',GAMESUB_OBS_PORT='0',PYTHONPATH=str(cwd))
    child=subprocess.Popen(command,cwd=cwd,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    events=[];received=queue.Queue()
    def consume():
        for line in child.stdout:received.put(json.loads(line))
    threading.Thread(target=consume,daemon=True).start()
    def send(kind,epoch=1,pts=0,payload=b''):
        child.stdin.write(HEADER.pack(b'VASR',kind,epoch,pts,len(payload),0)+payload);child.stdin.flush()
    def wait(predicate,seconds=8):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            try:event=received.get(timeout=end-time.monotonic())
            except queue.Empty:break
            events.append(event)
            if event['event'] in ('error','resource_error'):raise AssertionError(event)
            if predicate(event):return event
        raise AssertionError('Expected event missing; tail='+str(events[-4:]))
    results=[]
    try:
        wait(lambda e:e['event']=='ready')
        for epoch,(channel,path,aid) in enumerate(cases,10):
            send(1,epoch,payload=b'{}');send(2,epoch)
            wait(lambda e:e['event']=='caption' and e.get('epoch')==epoch and e.get('reason')=='reset')
            y,rate=sf.read(path,dtype='float32',always_2d=True)
            y=mono(y,rate,16000)[:80000].astype('<f4')
            origin=time.monotonic()+.12
            for start in range(0,len(y),800):
                pts=origin+start/16000
                time.sleep(max(0,pts-.12-time.monotonic()))
                send(3,epoch,round(pts*1e6),y[start:start+800].tobytes())
            def matched(e):
                return e['event']=='caption' and e.get('epoch')==epoch and any(c['channel']==channel and c['audio_id']==aid and c['translated_text'] for c in e.get('channels',[]))
            event=wait(matched)
            captions=[c for c in event['channels'] if c['channel']==channel]
            assert all(not c['translated_text'].startswith(('[A] ','[B] ')) for c in captions)
            assert event['valid_until_us']>event['playout_us']
            results.append(dict(channel=channel,audio_id=aid,source=captions[0]['source_text'],translation=captions[0]['translated_text'],matched=True))
            send(5,epoch)
            wait(lambda e:e['event']=='caption' and e.get('reason')=='gap' and not e['translation'])
        revised=json.loads(json.dumps(original_manifest))
        for resource in revised['resources']:
            if resource['id']=='npc':resource['enabled']=False
        pending=manifest.with_suffix('.part');pending.write_text(json.dumps(revised));pending.replace(manifest)
        wait(lambda e:e['event']=='resources_reloaded' and e['channels']==['radio'])
        pending.write_text(json.dumps(original_manifest));pending.replace(manifest)
        wait(lambda e:e['event']=='resources_reloaded' and set(e['channels'])=={'radio','npc'})
        send(4,11);child.stdin.close();child.wait(timeout=8)
        assert child.returncode==0,child.stderr.read().decode()
    finally:
        if child.poll() is None:child.terminate();child.wait(timeout=5)
        manifest.unlink(missing_ok=True)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(dict(complete=True,runtime=str(cwd),cases=results,reset_and_gap=True,live_manifest_reload=True),ensure_ascii=False,indent=2)+'\n')
    print(args.out.read_text())


if __name__=='__main__':main()
