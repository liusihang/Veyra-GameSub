"""Resolve language resources with the pinned community metadata readers and export separate Opus files."""
import argparse,sys,json,gzip,collections,struct
from pathlib import Path
import ijson
import soundfile as sf

def partial(s,h=0):
    for b in s.encode('latin1'):
        h=((h+b)*1025)&0xffffffff; h^=h>>6
    return h

def take(ctx,n):  # RadioSimulator Game/Util.cs: Hash.TakeId
    h=(partial(f'_{n:02}',ctx)*9)&0xffffffff
    return ((h^(h>>11))*32769)&0x1fffffff

def dump(p,obj):
    tmp=p.with_suffix('.partial')
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=1),encoding='utf-8'); tmp.replace(p)

# WKTT's episode playlists each point to one combined recording for Parts 2 and 3.
# Key on the configured category and the decoded AWC stream, not on adjacent banks.
BASTION_COMBINED = {('FD79E36E', '0e37c375'): (1, 'ee37c375'),
                   ('DF102503', '06ccdb88'): (2, 'a6ccdb88')}

def label_combined_talk(track):
    if track['trackid'] != 3101:
        return False
    for ref in track['refs']:
        if (ref['category'], ref['station'], ref['method']) != ('talk', 'WKTT Talk Radio', 'awc-tracklist'):
            continue
        match = BASTION_COMBINED.get((ref['kind'], track['stream_id']))
        if match:
            episode, wave_hash = match
            ref.update(kind='part', program='The Richard Bastion Show', extra=[episode, 2],
                       track_category_hash=ref['kind'], wave_hash=wave_hash)
            track.update(episode_number=episode, part_number=2, parts_covered=[2, 3],
                         resolved_name=f'wktt_bastion_ep{episode}_pt2_pt3')
            return True
    return False

def main():
    p=argparse.ArgumentParser()
    for n in ['archive','work','awc','out']:p.add_argument(n,type=Path)
    a=p.parse_args(); pth=str(a.archive.resolve()); a.out.mkdir(parents=True,exist_ok=True)
    sys.path.insert(0,str(a.awc.resolve()/'extractor'))
    import awc_core as co,awc_gamedata as gd,awc_tool as ui,awc_speech as speech
    ix=a.work/'index'; items=[]; orig={}; banks={}; wanted=collections.defaultdict(list)
    voice=json.loads((ix/'audio_voices_audio.json').read_text())
    contexts=['dj_intro','dj_outro','dj_to_ads','dj_to_news','dj_to_night','dj_to_day','dj_weather_good','dj_weather_bad','dj_tod_morning','dj_tod_afternoon','dj_tod_evening']
    cm={partial(c):c for c in contexts}
    for v,tab in voice.items():
        if not any(f'{partial(c):08x}' in tab for c in ('dj_intro','dj_outro')):continue
        for ctx,(container,count) in tab.items():
            for n in range(1,count+1):wanted[take(int(ctx,16),n)].append((v,ctx,n,container))
    containers=json.loads((ix/'audio_containers_audio.json').read_text())
    voice_hits=collections.defaultdict(list)
    with gzip.open(ix/f'audio_{a.archive.stem}.json.gz') as f:
        for b in ijson.items(f,'banks.item'):
            base=b['off']; banks[base]=b['size']; names=b.get('names',{})
            for i,s in enumerate(b['streams']):
                sid=s[0]
                if s[5]==2:
                    aw=co.AwcFile(pth,base,b['size']); it=co.item_from_awc(aw,len(items)); it['parent']=sid;items.append(it)
                elif s[5]==1 and sid in wanted:
                    for v,ctx,n,cont in wanted[sid]:
                        voice_hits[v].append((base,i,sid,ctx,n,cont,cont in containers.get(f'{base:x}',{})))
                if names and str(sid) in names and (sid in wanted or s[5]==2):orig[base,sid]=names[str(sid)]
    class Headless:
        _category=staticmethod(ui.App._category)
    info=ui.App._stations_read(Headless(),pth,items,set())
    if not info: raise RuntimeError('AWC 配置映射失败')
    by={i['base']:i for i in items+info['speech']}; tracks={}; bank_station={}
    def put(base,idx,sid,cat,station='',title='',kind='',extra=None,method='config',**fields):
        it=by.get(base)
        assert it and it['streams'][idx]['id']==sid,(base,idx,sid)
        sp=it.get('kind')=='speech'; stream=sid if sp else it['parent']
        id='audio_'+f'{base:x}_{stream:08x}'+('' if sp else f'_{sid:08x}')
        t=tracks.setdefault(id,dict(audio_id=id,archive=a.archive.name,bank=f'{base:x}',bank_size=banks[base],
            stream_index=idx,stream_id=f'{sid:08x}',parent_stream_id=f'{stream:08x}',layout='speech' if sp else 'stem',
            original_name=orig.get((base,sid)),trackid=it.get('tid'),markers=it.get('cues',[]),
            duration_estimate=it['streams'][idx]['sec'],refs=[]))
        r=dict(category=cat,station=station or None,program=title or None,kind=kind or None,extra=extra or [],method=method,**fields)
        if r not in t['refs']:t['refs'].append(r)
        return t
    for station,cats in info['stations'].items():
        for cat,rows in cats.items():
            if cat in ('music','set','bed','other'):continue
            for key,i,kind,title,extra,sid in rows:
                base=int(key.rsplit('@',1)[1])
                if cat=='speech': bank_station[base]=station
                t=put(base,i,sid,cat,station,title,kind,extra,'awc-radio-bank' if cat=='speech' else 'awc-tracklist')
                if cat=='podcast':
                    t['playlist_position']=int(extra[0]); t['episode_number']=None
                    # GameIndex groups Drunk Kings by title; playlist index may not be the public number.
                    if sid in info['named']:
                        import re
                        text=info['named'][sid][1]
                        t['display_title']=text
                        m=re.search(r'#\s*(\d+)',text)
                        if m:t['episode_number']=int(m.group(1))
                if kind=='part': t['episode_number'],t['part_number']=extra[:2]
    files=gd.config_files(pth)
    for k in gd.build_news(items,gd.parse_news(files)):
        put(k['base'],k['idx'],k['sid'],'news',title=k.get('title',''),method='awc-news-list')
    # RadioSimulator's filter on voices + take resolution + majority bank. Prefer direct container matches where available.
    for v,hits in voice_hits.items():
        exact=[x for x in hits if x[-1]]
        counts=collections.Counter(x[0] for x in (exact or hits)); mainbank=counts.most_common(1)[0][0]
        for base,i,sid,ctx,n,cont,ok in hits:
            if base!=mainbank and not ok:continue
            if base not in by:
                it=speech.item(speech.SpeechFile(pth,base,banks[base]),0);by[base]=it
            if by[base].get('kind')!='speech': continue
            put(base,i,sid,'speech',bank_station.get(base,''),kind=cm.get(int(ctx,16),''),method='voice-table+container' if ok else 'voice-table+bank-vote',
                voice=v,context_hash=ctx,take=n)
    # Keep paths stable across hosts. Preserve per-resource duration from the decoded file.
    out=sorted(tracks.values(),key=lambda t:(not any(r['category']=='podcast' for r in t['refs']),t['bank'],t['stream_index']))
    for t in out:
        label_combined_talk(t)
    dump(a.out/'language.json',out)
    directory=a.out/'audio';directory.mkdir(exist_ok=True)
    groups=collections.defaultdict(list)
    for t in out:groups[int(t['bank'],16)].append(t)
    for base,group in groups.items():
        ref=co.AwcRef(by[base]); jobs={}
        for t in group:
            path=directory/(t['audio_id']+'.opus')
            if not path.exists():jobs[t['stream_index']]=str(path.with_suffix('.tmp'))
        if jobs:
            ref.extract(jobs)
            for pp in jobs.values(): Path(pp).replace(Path(pp).with_suffix('.opus'))
        for t in group:
            path=directory/(t['audio_id']+'.opus'); meta=sf.info(path)
            if meta.frames<=0: raise ValueError(f'空音频: {path}')
            t['duration']=meta.duration; t['sample_rate']=meta.samplerate; t['channels']=meta.channels
    dump(a.out/'language.json',out)
    print(json.dumps(dict(resources=len(out),hours=sum(t['duration'] for t in out)/3600,
         categories={k:sum(any(r['category']==k for r in t['refs']) for t in out) for k in sorted({r['category'] for t in out for r in t['refs']})})))
if __name__=='__main__':main()
