"""Promote only validated audio-confirmed local edits into the separate review draft."""
from collections import Counter
from datetime import datetime,timezone
from hashlib import sha256
from pathlib import Path
import json
import socket
import sys
from run import SMB
from correct_batch import TARGET
from correction_verify import verify

if __name__=='__main__':
    assert socket.gethostname().split('.')[0]=='em'
    base=Path(__file__).resolve().parent.parent;smb=SMB(base/'.smb-auth')
    load=lambda name:json.loads(smb.read(name))
    full=load(TARGET+'/校对索引.json')
    original_progress=load(TARGET+'/运行/progress.json')
    is_short='--short' in sys.argv
    sub=TARGET+('-short' if is_short else '-local')
    progress=load(sub+'/运行/progress.json')
    assert progress['complete'] and not progress['error']
    reviewed={r['id']:r for r in load(sub+'/校对索引.json')}
    verified=[]
    for r in full:
        if r['id'] not in reviewed:continue
        patch=reviewed[r['id']]
        assert patch['source_srt_sha256']==r['source_srt_sha256']
        assert not r['changed_cues'],'local lane expects unchanged initial candidate'
        h=r['id'];original=smb.read(f'srt/{h}.srt');data=smb.read(f'{sub}/srt/{h}.srt')
        assert sha256(original).hexdigest()==r['source_srt_sha256']
        check=verify(original,data,patch['changes'],r['duration_seconds'])
        assert check['cues_changed']==patch['changed_cues']
        verified.append((h,patch,data,r['audio_checks']))
    # Record every checked patch before any promotion; existing draft has user input only.
    smb.save(TARGET+('/运行/before-short-pass.json' if is_short else '/运行/full-cue-pass.json'),original_progress)
    for h,patch,data,prior_checks in verified:
        patch['first_attempt_audio_checks']=prior_checks
        patch['local_recheck_audio_checks']=patch['audio_checks']
        patch['audio_checks']+=prior_checks
        smb.write(f'{TARGET}/srt/{h}.srt',data)
        smb.save(f'{TARGET}/记录/{h}.json',patch)
    final=[load(f"{TARGET}/记录/{r['id']}.json") for r in full]
    smb.save(TARGET+'/校对索引.json',final)
    original_progress.update(states=dict(Counter(r['state'] for r in final)),
        accepted_cues=sum(r['changed_cues'] for r in final),
        audio_checks=sum(r['audio_checks'] for r in final),updated_utc=datetime.now(timezone.utc).isoformat())
    smb.save(TARGET+'/运行/progress.json',original_progress)
    print(json.dumps(original_progress,ensure_ascii=False))
