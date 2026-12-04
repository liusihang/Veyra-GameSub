"""Compare verified lyric references against NAS SRT; persist only cue review evidence."""
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import argparse
import json
import math
import re
import socket

from align import align
from references import ReferenceError, get_amll_reference, get_reference

HOST='192.168.2.210'
SHARE=r'\\192.168.2.210\sata12T\GTA6Video\outputs\GameSub-歌曲歌词初转-2026-12-03'
INPUT='中文歌词来源调查-2026-12-03/逐曲来源.jsonl'
OUTPUT='歌词校对第一轮-2026-12-03'
STEM=re.compile(r'^[0-9a-f]{8}$')
TIME=r'([0-9]{2}:[0-9]{2}:[0-9]{2},[0-9]{3})'
SRT_HEADER=re.compile(r'^'+TIME+r' --> '+TIME+r'$')
PRIORITY=(570,733,597,11,424,278)

class SMB:
    def __init__(self, auth):
        import smbclient
        self.smb=smbclient
        reg=dict(
            tuple(x.strip() for x in l.split('=',1))
            for l in auth.read_text().splitlines() if '=' in l)
        smbclient.register_session(HOST,username=reg['username'],password=reg['password'],connection_timeout=12)
    def key(self,path):
        return SHARE+'\\'+path.replace('/','\\')
    def read(self,path):
        with self.smb.open_file(self.key(path),'rb') as f:return f.read()
    def write(self,path,body):
        key=self.key(path)
        temp=key+'.part'
        with self.smb.open_file(temp,'wb') as f:f.write(body)
        self.smb.replace(temp,key)
    def make(self,path):
        self.smb.makedirs(self.key(path),exist_ok=True)
    def list(self,path):
        return self.smb.listdir(self.key(path))
    def save(self,path,obj):
        self.write(path, (json.dumps(obj,ensure_ascii=False,allow_nan=False,indent=2)+'\n').encode())

def ms(ts):
    h,m,s,f=map(int,re.split('[:,]',ts))
    return ((h*60+m)*60+s)*1000+f

def parse_srt(data, duration):
    lines=[]
    previous=0
    for ix,b in enumerate(re.split(r'\n\s*\n',data.decode('utf-8-sig').strip()),1):
        id, stamps, t = b.split('\n',2)
        pair=SRT_HEADER.fullmatch(stamps.strip())
        if id!=str(ix) or not pair or not t.strip():raise ValueError(f'invalid SRT cue {ix}')
        start,end=map(ms,pair.groups())
        if not previous<=start<end<=round(duration*1000)+200:raise ValueError(f'invalid SRT timing at cue {ix}')
        lines.append((start,end,t))
        previous=end
    return lines

def candidates(track):
    evs=[]
    for e in track['evidence']:
        u=urlsplit(e.get('url',''))
        id=parse_qs(u.query).get('id',[''])[0]
        if e['status']=='zh' and e['source']=='网易云音乐' and u.scheme=='https' and u.netloc=='music.163.com' and u.path=='/song' and id.isdecimal():
            evs.append((id,e))
    evs.sort(key=lambda item: (item[1]['evidence_file']!='platforms_reviewed.jsonl',
                                item[1].get('duration_delta_seconds') is None,
                                item[1].get('duration_delta_seconds') or 0))
    return list({id:e for id,e in reversed(evs)}.values())[::-1]

def review_grade(audit,n):
    statuses=Counter(c['status'] for c in audit['cues'])
    strong=statuses['exact']+statuses['close']
    which= '有可靠锚点' if strong>=max(4,math.ceil(n*.35)) else '对齐不足，优先听校'
    return which,dict(statuses)

def compact_decisions(audit,game):
    result=[]
    allowed=('status','score','reference_span','reference_times','translation_indices','offset_seconds','reason')
    for cue,out in zip(game,audit['cues'],strict=True):
        ix=out['cue_index']
        assert ix==len(result),(ix,len(result))
        result.append({'cue':ix+1,'start_ms':cue[0],'end_ms':cue[1], **{k:out[k] for k in allowed if k in out}})
    return result

def run(args):
    if socket.gethostname().split('.')[0]!='em':raise ValueError('production run is restricted to em')
    smb=SMB(args.auth)
    merged=smb.read(INPUT)
    songs=[json.loads(line) for line in merged.splitlines()]
    assert len(songs)==796 and len({h for x in songs for h in x['ids']})==800
    all_eligible=[x for x in songs if x['status']=='zh']
    assert len(all_eligible)==458 and sum(len(x['ids']) for x in all_eligible)==461
    todo=[x for x in all_eligible if args.pilot is None or x['n'] in args.pilot]
    if not todo:raise ValueError('no valid pilot tracks')
    order={n:i for i,n in enumerate(PRIORITY)}
    todo.sort(key=lambda x:(order.get(x['n'],len(PRIORITY)),x['n']))
    out=OUTPUT+('-pilot' if args.pilot is not None else '')
    for name in (out,f'{out}/逐录音',f'{out}/运行'):
        smb.make(name)
    expected={h for x in todo for h in x['ids']}
    index={}
    for name in smb.list(f'{out}/逐录音'):
        if not name.endswith('.json') or name[:-5] not in expected:continue
        result=json.loads(smb.read(f'{out}/逐录音/{name}'))
        if (result['input_audit_sha256']!=sha256(merged).hexdigest() or
                result.get('state') in {'reference_unavailable','error'}):continue
        index[result['id']]=result
    def counts():
        return Counter(i['state'] for i in index.values())
    def progress(done=False,error=None):
        obj={'host':'em','scope_songs':len(todo),'recordings':len(expected),'processed':len(index),
             'counts':dict(counts()),'complete':done,'error':error,'updated_utc':datetime.now(timezone.utc).isoformat()}
        smb.save(f'{out}/运行/progress.json',obj)
        print(json.dumps(obj,ensure_ascii=False),flush=True)
    progress()
    try:
        for track in todo:
            if all(id in index for id in track['ids']):continue
            urls=candidates(track)
            amll=[e for e in track['evidence'] if e['status']=='zh' and e['source']=='AMLL TTML'][:2]
            ref_info=None; err=None
            for evidence in urls[:2]:
                try:
                    ref_info=get_reference(evidence)
                    break
                except ReferenceError as e:
                    err=e.status
                    if e.status in {'throttled','blocked'}:raise
            if ref_info is None:
                for evidence in amll:
                    try:
                        ref_info=get_amll_reference(evidence)
                        break
                    except ReferenceError as e:
                        err=e.status
                        if e.status in {'throttled','blocked'}:break
            for h,d in zip(track['ids'],track['game_seconds'],strict=True):
                if h in index:continue
                assert STEM.fullmatch(h)
                srt=smb.read(f'srt/{h}.srt')
                status=json.loads(smb.read(f'status/{h}.json'))
                duration=status['duration_seconds']
                assert status['status']=='draft_srt'
                game=parse_srt(srt,duration)
                assert len(game)==status['srt_cues']
                entry={'n':track['n'],'artist':track['artist'],'title':track['title'],'id':h,
                       'source_srt':f'srt/{h}.srt','source_srt_sha256':sha256(srt).hexdigest(),
                       'input_audit_sha256':sha256(merged).hexdigest(),
                       'game_seconds':duration,'archive_index_seconds':d,
                       'asr_language':status['language'],'cue_count':len(game),'decision_count':0}
                if ref_info:
                    ev=next((e for e in urls+amll if e['url']==ref_info['url']),{})
                    platform_time=ref_info.get('duration_seconds') or ev.get('platform_duration_seconds')
                    result=align([(x/1000,y/1000,t) for x,y,t in game],ref_info['original'],ref_info['translation'])
                    detected,cue_statuses=review_grade(result,len(game))
                    decisions=compact_decisions(result,game)
                    entry.update(state='aligned' if detected=='有可靠锚点' else 'weak_alignment',
                        judgment=detected,reference_url=ref_info['url'],provider=ref_info.get('provider','netease'),
                        reference_lines=len(ref_info['original']),translation_lines=len(ref_info['translation']),
                        platform_seconds=platform_time,
                        duration_difference_seconds=round(platform_time-duration,3) if platform_time else None,
                        decision_count=len(decisions),alignment=result.get('metrics',{}),cue_statuses=cue_statuses,cues=decisions)
                else:
                    entry.update(state='reference_unavailable' if urls or amll else 'manual_reference',
                        reference_error=err,
                        other_references=list(dict.fromkeys(e['url'] for e in track['evidence'] if e['status']=='zh' and e.get('url'))))
                smb.save(f'{out}/逐录音/{h}.json',entry)
                index[h]=entry
                if len(index)%20==0:progress()
        records=sorted(index.values(),key=lambda e:(e['n'],e['id']))
        stats={x:sum(r.get('cue_statuses',{}).get(x,0) for r in records) for x in ('exact','close','review','ambiguous','unmatched')}
        summary=[{k:r[k] for k in ('n','artist','title','id','state','cue_count','decision_count','source_srt_sha256')} |
                 {k:r[k] for k in ('reference_url','duration_difference_seconds','cue_statuses','reference_error','other_references') if k in r} for r in records]
        assert {r['id'] for r in records}==expected
        assert sum(stats.values())==sum(r['decision_count'] for r in records)
        smb.save(f'{out}/校对索引.json',summary)
        smb.save(f'{out}/运行/result.json',{'songs':len(todo),'recordings':len(expected),'counts':dict(counts()),'cue_statuses':stats,'input_audit_sha256':sha256(merged).hexdigest()})
        progress(done=True)
    except Exception as e:
        progress(error=f'{type(e).__name__}: '+str(e)[:180])
        raise

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--auth',type=Path,required=True)
    p.add_argument('--pilot',type=int,nargs='+')
    run(p.parse_args())
