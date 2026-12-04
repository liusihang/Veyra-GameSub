"""Targeted independent ASR for a failed language detection; NAS originals unchanged."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import socket
import sys
import tempfile

from faster_whisper import WhisperModel
from run import SMB, INPUT, OUTPUT, parse_srt, candidates, compact_decisions
from align import align
from references import get_reference

def ts(t):
    m,s=divmod(t,1000); m,q=divmod(m,60);h,m=divmod(m,60)
    return f'{h:02d}:{m:02d}:{q:02d},{s:03d}'

if __name__=='__main__':
    assert socket.gethostname().split('.')[0]=='em'
    base=Path(__file__).resolve().parent.parent
    smb=SMB(base/'.smb-auth')
    track_id='052da8ea'
    input_bytes=smb.read(f'srt/{track_id}.srt')
    status=json.loads(smb.read(f'status/{track_id}.json'))
    assert status['language']=='el'
    duration=status['duration_seconds']
    source=next(json.loads(x) for x in smb.read(INPUT).splitlines() if track_id.encode() in x)
    assert source['n']==733 and source['ids']==[track_id]
    ref=get_reference(candidates(source)[0])
    old=parse_srt(input_bytes,duration)
    review=lambda cues:align([(x/1000,y/1000,t) for x,y,t in cues],ref['original'],ref['translation'])
    old_audit=review(old)
    device=sys.argv[1] if len(sys.argv)>1 else 'cuda'
    assert device in ('cpu','cuda')
    model=WhisperModel(str(base/'model/turbo'),device=device,compute_type='int8_float16' if device=='cuda' else 'int8',
                       cpu_threads=4,num_workers=1,local_files_only=True)
    out=[]
    with tempfile.TemporaryDirectory() as td:
        local=Path(td)/f'{track_id}.flac'
        with smb.smb.open_file(smb.key(f'vocals/{track_id}.flac'),'rb') as infile, local.open('wb') as fout:
            import shutil
            shutil.copyfileobj(infile,fout)
        # Deliberately no external lyrics prompt: the new words must come from the game audio.
        segments,info=model.transcribe(str(local),language='en',beam_size=5,condition_on_previous_text=False,vad_filter=False)
        for seg in segments:
            text=' '.join(seg.text.split()).replace('-->','→')
            b,e=max(round(seg.start*1000),out[-1][1] if out else 0),min(round(duration*1000),round(seg.end*1000))
            if b<e and any(c.isalnum() for c in text):out.append((b,e,text))
    audit=review(out)
    old_status=Counter(c['status'] for c in old_audit['cues'])
    new_status=Counter(c['status'] for c in audit['cues'])
    result={'id':track_id,'source_srt_sha256':sha256(input_bytes).hexdigest(),
            'reference_url':ref['url'],'device':device,'game_seconds':duration,
            'original_language':status['language'],'rerun_language':info.language,
            'before':dict(old_status),'after':dict(new_status),
            'before_cues':len(old),'after_cues':len(out),'cues':compact_decisions(audit,out),
            'alignment':audit['metrics'],'replacement':'单独生成的游戏音频 ASR 候选，需听校'}
    p=f'{OUTPUT}/重识别'
    smb.make(p)
    strong=new_status['exact']+new_status['close']
    if len(out)>=8 and strong>=max(6,len(out)*.4) and strong>old_status['exact']+old_status['close']:
        data=('\n\n'.join(f'{i}\n{ts(x)} --> {ts(y)}\n{t}' for i,(x,y,t) in enumerate(out,1))+'\n').encode()
        parse_srt(data,duration)
        result['candidate_srt']=f'{p}/{track_id}.candidate.srt'
        smb.write(result['candidate_srt'],data)
    smb.save(f'{p}/{track_id}.json',result)
    print(json.dumps({k:v for k,v in result.items() if k not in ('cues','alignment')},ensure_ascii=False),flush=True)
