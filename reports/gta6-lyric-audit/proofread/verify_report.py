"""Verify the remote review bundle and generate the user-facing review queue."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import csv
import io
import json
import re
import socket

from run import INPUT, OUTPUT, SMB, parse_srt

STATUS={'aligned':'有可用对照锚点','weak_alignment':'对齐不足，优先听校',
        'manual_reference':'需要人工读取来源','reference_unavailable':'有计时来源线索，未能取得'}
DECS=('exact','close','review','ambiguous','unmatched')

def main():
    assert socket.gethostname().split('.')[0]=='em'
    base=Path(__file__).resolve().parent.parent
    smb=SMB(base/'.smb-auth')
    parent=OUTPUT
    get=lambda path:json.loads(smb.read(path))
    progress=get(f'{parent}/运行/progress.json')
    result=get(f'{parent}/运行/result.json')
    assert progress['complete'] is True and progress['error'] is None
    raw=smb.read(INPUT)
    digest=sha256(raw).hexdigest()
    expected={h:r for line in raw.splitlines() if (r:=json.loads(line))['status']=='zh' for h in r['ids']}
    assert len(expected)==461 and len({r['n'] for r in expected.values()})==458
    assert result['input_audit_sha256']==digest
    files={name for name in smb.list(f'{parent}/逐录音') if re.fullmatch(r'[0-9a-f]{8}\.json',name)}
    assert files=={f'{h}.json' for h in expected}
    saved={x['id']:x for x in get(f'{parent}/校对索引.json')}
    assert saved.keys()==expected.keys()
    records=[]
    for h,track in expected.items():
        r=get(f'{parent}/逐录音/{h}.json')
        assert r['id']==h and r['n']==track['n'] and r['state'] in STATUS
        assert r['input_audit_sha256']==digest
        src=smb.read(f'srt/{h}.srt')
        assert r['source_srt']==f'srt/{h}.srt'
        assert sha256(src).hexdigest()==r['source_srt_sha256']==saved[h]['source_srt_sha256']
        cues=parse_srt(src,r['game_seconds'])
        assert len(cues)==r['cue_count']
        if r['state'] in {'aligned','weak_alignment'}:
            assert len(r['cues'])==len(cues)==r['decision_count']
            for i,(decision,cue) in enumerate(zip(r['cues'],cues,strict=True),1):
                assert set(decision)<= {'cue','start_ms','end_ms','status','score','reference_span','reference_times','translation_indices','offset_seconds','reason'}
                assert (decision['cue'],decision['start_ms'],decision['end_ms'])==(i,cue[0],cue[1])
                assert decision['status'] in DECS
                if span:=decision.get('reference_span'):
                    assert 0<=span[0]<span[1]<=r['reference_lines'], (h,span,r['reference_lines'])
                assert all(0<=n<r['translation_lines'] for n in decision.get('translation_indices',[]))
        else:
            assert not r.get('cues') and not r['decision_count']
        records.append(r)
    counts=Counter(r['state'] for r in records)
    assert dict(counts)==result['counts']==progress['counts']
    cue_stats={k:sum(r.get('cue_statuses',{}).get(k,0) for r in records) for k in DECS}
    assert cue_stats==result['cue_statuses']
    summary={'input_manifest_sha256':digest,'songs':458,'recordings':461,'counts':dict(counts),
             'cue_statuses':cue_stats,'unchanged_input_srts':len(records),
             'translation_linked_strong_cues':sum(r.get('alignment',{}).get('translation_linked_cues',0) for r in records)}
    keys=['state','n','artist','title','id','game_seconds','asr_language','cue_count']
    buf=io.StringIO()
    writer=csv.writer(buf,delimiter='\t')
    writer.writerow(('校对状态','曲目序号','艺人','歌名','资源 ID','游戏版秒','初稿语种','初稿字幕条数',
        *('完全对照','接近或不同切句','需复核','重复段歧义','未匹配'),'中文对照锚点数','参考链接','校对记录'))
    for r in sorted(records,key=lambda d:(d['state']!='weak_alignment',d['state']!='aligned',d['n'],d['id'])):
        writer.writerow((STATUS[r['state']],*(r[k] for k in keys[1:]),
                         *(r.get('cue_statuses',{}).get(k,'') for k in DECS),
                         r.get('alignment',{}).get('translation_linked_cues',''),
                         r.get('reference_url') or '；'.join(r.get('other_references',[])),f"逐录音/{r['id']}.json"))
    smb.write(f'{parent}/校对队列.tsv',buf.getvalue().encode('utf-8-sig'))
    smb.save(f'{parent}/运行/verification.json',summary)
    print(json.dumps(summary,ensure_ascii=False))

if __name__=='__main__':
    main()
