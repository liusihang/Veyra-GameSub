"""Prepare read-only archive inventory; requires SixNG index + pinned AWC Tool checkout."""
import sys,gzip,csv,json,argparse
from collections import defaultdict
from pathlib import Path
import ijson

def main():
    p=argparse.ArgumentParser()
    for k in ('archive','work','awc','output'): p.add_argument(k,type=Path)
    a=p.parse_args(); a.output.mkdir(parents=True,exist_ok=True)
    sys.path.insert(0,str(a.awc.resolve()/'extractor'))
    import awc_gamedata as gd,awc_core
    cat=gd.catalog(gd.config_files(a.archive)); parts=gd.show_parts()
    terms=defaultdict(list)
    for station,refs in cat.items():
        for r in refs:
            terms[r.wave[1]&0x1fffffff].append((station,r))
    hits=defaultdict(list)
    ix=a.work/'index'; containers=json.loads((ix/'audio_containers_audio.json').read_text()) if (ix/'audio_containers_audio.json').exists() else {}
    archive_id=a.archive.name
    idx=ix/f'audio_{a.archive.stem}.json.gz'
    with gzip.open(idx) as f:
        stored=next(ijson.items(f,'archive_size'))
    if stored!=a.archive.stat().st_size: raise ValueError('归档长度与 SixNG 索引不一致')
    with gzip.open(idx) as f,gzip.open(a.output/'inventory.tsv.gz','wt',encoding='utf-8',newline='') as out:
        w=csv.writer(out,delimiter='\t')
        w.writerow('archive bank_offset stream_index stream_id stem_id original_name duration_seconds layout bank_container_hashes'.split())
        for bank in ijson.items(f,'banks.item'):
            off=bank['off']; bankhex=f'{off:x}'; names=bank.get('names',{})
            cont=containers.get(bankhex,{})
            def row(i,sid,stem,name,dur,layout):
                w.writerow([archive_id,bankhex,i,f'{sid:08x}',stem,name,round(dur,5),layout,','.join(cont)])
                target=(int(stem,16) if stem else sid)&0x1fffffff
                if target in terms and layout not in ('none','music'):
                    hits[target].append(dict(bank=bankhex,index=i,stream=f'{sid:08x}',stem=stem,original_name=name,
                      duration=dur,layout=layout,containers=list(cont)))
            for i,(sid,n,rate,codec,ch,layout,*_) in enumerate(bank['streams']):
                tag=['none','blocks','music','other','pcm16','pcmf32','xma2'][layout]
                dur=n/(48000*max(ch,1)) if tag=='blocks' else n/48000 if tag=='music' else n/rate if rate else 0
                row(i,sid,'',names.get(str(sid),''),dur,tag)
                if tag=='music':
                    aw=awc_core.AwcFile(a.archive,off,bank['size'])
                    for s in aw.streams:
                        row(i,sid,f'{s.id:08x}',names.get(str(s.id&0x1fffffff),''),s.header_samples/(48000*max(1,s.opus_channels)), 'stem')
    found={}; unresolved=0
    for target,refs in terms.items():
        for station,r in refs:
            opts=hits[target]
            exact=[o for o in opts if f'{r.wave[0]:08x}' in o['containers']]
            opts=exact or opts
            if len(opts)!=1: unresolved+=1; continue
            o=opts[0]; key='audio_'+'_'.join(x for x in [o['bank'],o['stream'],o['stem']] if x)
            item=found.setdefault(key,dict(o,audio_id=key,refs=[]))
            label=r.title or ''
            if r.kind=='podcast': label=f'{station} · Ep {r.artists[0]}'
            if target in parts:
                show,e,part=parts[target]; label=f'{show} · Ep {e}, Pt {part}'
            ref=dict(station=station,kind='show' if target in parts else r.kind,title=label,
                     bank_hash=f'{r.wave[0]:08x}',wave_hash=f'{r.wave[1]:08x}',link='container+stream' if exact else 'unique-stream')
            if ref not in item['refs']: item['refs'].append(ref)
    (a.output/'radio-resources.json').write_text(json.dumps(list(found.values()),ensure_ascii=False,indent=1),encoding='utf-8')
    print(json.dumps(dict(resources=len(found),unresolved_assignments=unresolved)))
if __name__=='__main__': main()
