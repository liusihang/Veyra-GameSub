"""Correct only reference differences supported by a separate game-audio ASR pass."""
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import argparse
import json
import math
import shutil
import socket
import subprocess
import tempfile

from faster_whisper import WhisperModel
from run import SMB, INPUT, OUTPUT, parse_srt, candidates
from align import align
from references import get_reference, get_amll_reference, ReferenceError
from correction_rules import proposals, confirm, confirm_local, proposals_short, confirm_short
from correction_verify import verify

TARGET='歌词校对稿-2026-12-03'
CODE=sha256(Path(__file__).read_bytes()).hexdigest()
PRIORITY=['722c7b59','e3624823','8d3d71c4','7c9f0754']
def stamp(n):
    sec,ms=divmod(n,1000);minute,sec=divmod(sec,60);hour,minute=divmod(minute,60)
    return f'{hour:02d}:{minute:02d}:{sec:02d},{ms:03d}'
def srt(cues):
    return ('\n\n'.join(f'{i}\n{stamp(b)} --> {stamp(e)}\n{t}' for i,(b,e,t) in enumerate(cues,1))+'\n').encode()

def run(args):
    assert socket.gethostname().split('.')[0]=='em'
    base=Path(__file__).resolve().parent.parent
    smb=SMB(base/'.smb-auth')
    input_data=smb.read(INPUT)
    tracks={h:r for line in input_data.splitlines() if (r:=json.loads(line)) for h in r['ids']}
    idx=json.loads(smb.read(OUTPUT+'/校对索引.json'))
    eligible={r['id'] for r in idx if r['state']=='aligned'}
    assert len(eligible)==311
    ids=sorted(eligible,key=lambda h:(PRIORITY.index(h) if h in PRIORITY else len(PRIORITY),tracks[h]['n'],h))
    if args.ids:
        assert set(args.ids)<=eligible
        ids=args.ids
    target=TARGET+('-short' if args.short else ('-local' if args.local else ('-pilot' if args.ids else '')))
    for path in ('srt','记录','运行'):smb.make(f'{target}/{path}')
    completed={}
    for name in smb.list(target+'/记录'):
        if not name.endswith('.json') or name[:-5] not in ids:continue
        d=json.loads(smb.read(target+'/记录/'+name))
        if d.get('code_sha256')==CODE and d.get('state')!='error':completed[d['id']]=d
    model=None; ref_cache={}
    def report(done=False,error=None):
        obj={'host':'em','target':len(ids),'processed':len(completed),'complete':done,'error':error,
             'states':dict(Counter(r['state'] for r in completed.values())),
             'accepted_cues':sum(r.get('changed_cues',0) for r in completed.values()),
             'audio_checks':sum(r.get('audio_checks',0) for r in completed.values()),
             'updated_utc':datetime.now(timezone.utc).isoformat()}
        smb.save(f'{target}/运行/progress.json',obj);print(json.dumps(obj,ensure_ascii=False),flush=True)
    report()
    try:
        for h in ids:
            if h in completed:continue
            row=tracks[h]
            old_bytes=smb.read(f'srt/{h}.srt')
            first=json.loads(smb.read(f'{OUTPUT}/逐录音/{h}.json'))
            assert sha256(old_bytes).hexdigest()==first['source_srt_sha256']
            cue_list=parse_srt(old_bytes,first['game_seconds'])
            result={'id':h,'n':row['n'],'artist':row['artist'],'title':row['title'],
                'code_sha256':CODE,'input_audit_sha256':sha256(input_data).hexdigest(),
                'source_srt_sha256':sha256(old_bytes).hexdigest(),'duration_seconds':first['game_seconds'],
                'asr_language':first['asr_language'],'state':'unchanged','changed_cues':0,'audio_checks':0,
                'changes':[],'pending':[]}
            ref=None
            if first['asr_language'] in {'en','es','pt'}:
                for evidence in candidates(row)+[e for e in row['evidence'] if e['status']=='zh' and e['source']=='AMLL TTML']:
                    if evidence['url']!=first.get('reference_url'):continue
                    try:
                        if row['n'] not in ref_cache:
                            ref_cache[row['n']]=(get_reference(evidence) if evidence['source']=='网易云音乐' else get_amll_reference(evidence))
                        ref=ref_cache[row['n']]
                    except ReferenceError as exc:
                        result['state']='reference_unavailable';result['error']=exc.status
                        if exc.status in {'blocked','throttled'}:raise
                    break
            else:result['state']='language_needs_review'
            updated=list(cue_list)
            if ref:
                result['reference_url']=ref['url']
                comparison=align([(b/1000,e/1000,t) for b,e,t in cue_list],ref['original'],ref['translation'])
                propose=proposals_short if args.short else proposals
                edits=propose([(b/1000,e/1000,t) for b,e,t in cue_list],ref['original'],comparison)
                result['proposals']=len(edits)
                if edits:
                    if model is None:
                        model=WhisperModel(str(base/'model/turbo'),device=args.device,
                            compute_type='int8_float16' if args.device=='cuda' else 'int8',cpu_threads=4,num_workers=1,local_files_only=True)
                    with tempfile.TemporaryDirectory(prefix='gta6-lyric-correct-') as temp:
                        temp=Path(temp);original_audio=temp/'game.opus'
                        with smb.smb.open_file(smb.key(f'original/{h}.opus'),'rb') as source,original_audio.open('wb') as dst:
                            shutil.copyfileobj(source,dst)
                        for p in edits:
                            ix=p['cue_index'];b,e,t=cue_list[ix]
                            if e-b>15000 or e-b<1000:
                                result['pending'].append({'cue':ix+1,'reason':'cue_duration'});continue
                            start=max(0,b/1000-.45);end=min(first['game_seconds'],e/1000+.45)
                            clip=temp/'cue.wav'
                            subprocess.run(['ffmpeg','-v','error','-y','-ss',str(start),'-t',str(end-start),'-i',str(original_audio),
                                            '-ar','16000','-ac','1',str(clip)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
                            segments,info=model.transcribe(str(clip),language=first['asr_language'],beam_size=5,
                                    condition_on_previous_text=False,vad_filter=False,word_timestamps=True)
                            words=[];texts=[]
                            for seg in segments:
                                texts.append(seg.text)
                                for w in seg.words or []:words.append({'word':w.word,'start':w.start,'end':w.end,'probability':w.probability})
                            result['audio_checks']+=1
                            confirmer=confirm_short if args.short else (confirm_local if args.local else confirm)
                            decision=confirmer(p,{'text':' '.join(texts),'words':words,'origin_seconds':start})
                            if decision['accepted']:
                                new=decision['corrected_text']
                                try:
                                    change={'cue':ix+1,'before_text_sha256':sha256(t.encode()).hexdigest(),
                                        'after_text_sha256':sha256(new.encode()).hexdigest(),'reason':decision['reason'],
                                        'reference_index':p['reference_index'],'score':p['score'],
                                        'confirmation_method':decision.get('confirmation_method','full_cue')}
                                    trial=updated.copy();trial[ix]=(b,e,new)
                                    verify(old_bytes,srt(trial),result['changes']+[change],first['game_seconds'])
                                except (ValueError,AssertionError) as exc:
                                    result['pending'].append({'cue':ix+1,'reason':'integrity_guard'});continue
                                updated=trial;result['changes'].append(change)
                            else:
                                result['pending'].append({'cue':ix+1,'reason':decision['reason']})
            checked=srt(updated) if result['changes'] else old_bytes
            integrity=verify(old_bytes,checked,result['changes'],first['game_seconds'])
            result['changed_cues']=len(result['changes'])
            result['srt_sha256']=sha256(checked).hexdigest()
            result['integrity']=integrity
            result['unresolved_cues']=first['cue_count']-first['cue_statuses'].get('exact',0)-result['changed_cues']
            if result['changes']:result['state']='corrected'
            smb.write(f'{target}/srt/{h}.srt',checked)
            smb.save(f'{target}/记录/{h}.json',result)
            completed[h]=result
            if len(completed)%10==0 or result['changes']:report()
        assert set(completed)==set(ids)
        smb.save(f'{target}/校对索引.json',sorted(completed.values(),key=lambda d:(d['n'],d['id'])))
        report(done=True)
    except Exception as exc:
        report(error=f'{type(exc).__name__}: {str(exc)[:140]}');raise

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--ids',nargs='+');p.add_argument('--device',choices=('cpu','cuda'),default='cuda');p.add_argument('--local',action='store_true');p.add_argument('--short',action='store_true')
    run(p.parse_args())
