"""Re-read every generated SRT and registered audio-backed change."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import csv
import io
import json
import socket

from run import SMB, OUTPUT
from correct_batch import TARGET
from correction_verify import verify

if __name__=='__main__':
    assert socket.gethostname().split('.')[0]=='em'
    base=Path(__file__).resolve().parent.parent
    smb=SMB(base/'.smb-auth')
    load=lambda name:json.loads(smb.read(f'{TARGET}/{name}'))
    progress=load('运行/progress.json')
    assert progress['complete'] is True and not progress['error']
    records=load('校对索引.json')
    old_idx=json.loads(smb.read(OUTPUT+'/校对索引.json'))
    expected={r['id'] for r in old_idx if r['state']=='aligned'}
    assert len(records)==len(expected)==311
    assert {r['id'] for r in records}==expected
    states=Counter()
    changed=0; cues=0; checks=0
    table=io.StringIO();writer=csv.writer(table,delimiter='\t')
    writer.writerow(('曲目序号','艺人','歌名','游戏ID','状态','修改条数','分句原音复核次数','仍待核条数','校对稿','证据记录'))
    for row in records:
        h=row['id']
        stored=load(f'记录/{h}.json')
        assert stored==row
        original=smb.read(f'srt/{h}.srt')
        corrected=smb.read(f'{TARGET}/srt/{h}.srt')
        assert sha256(original).hexdigest()==row['source_srt_sha256']
        assert sha256(corrected).hexdigest()==row['srt_sha256']
        validation=verify(original,corrected,row['changes'],row['duration_seconds'])
        assert validation==row['integrity']
        assert validation['cues_changed']==row['changed_cues']
        assert row['audio_checks']>=row['changed_cues']
        changed+=row['changed_cues'];cues+=validation['cue_count'];checks+=row['audio_checks'];states[row['state']]+=1
        writer.writerow((row['n'],row['artist'],row['title'],h,row['state'],row['changed_cues'],row['audio_checks'],
                         row['unresolved_cues'],f'srt/{h}.srt',f'记录/{h}.json'))
    assert dict(states)==progress['states']
    assert changed==progress['accepted_cues'] and checks==progress['audio_checks']
    smb.write(TARGET+'/校对索引.tsv',table.getvalue().encode('utf-8-sig'))
    summary={'host':'em','recordings':311,'states':dict(states),'cue_count':cues,'changed_cues':changed,
             'audio_checks':checks,'unchanged_source_srts':311,'cue_timings_preserved':True,'complete':True}
    smb.save(TARGET+'/运行/verification.json',summary)
    print(json.dumps(summary,ensure_ascii=False),flush=True)
