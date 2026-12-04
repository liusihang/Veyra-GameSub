"""Group original cues for translators, once per audio asset, retaining stable cue IDs."""
import argparse,collections,csv,json,re
from pathlib import Path

def safe(s):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+','_',s).strip(' .')[:104] or 'unknown'

def group(source,out):
    rs={t['audio_id']:t for t in (json.loads(l) for l in (source/'resources.jsonl').open(encoding='utf-8'))}
    groups=collections.defaultdict(list)
    for line in (source/'source_cues.jsonl').open(encoding='utf-8'):
        r=json.loads(line);groups[r['audio_id']].append(r)
    out.mkdir(exist_ok=True,parents=True);count=0
    index=[]
    for id,t in rs.items():
        cats=t['categories'];ref=t['refs'][0];program=t.get('official_program_names',{}).get('en') or ref.get('station') or 'Unassigned'
        kind=next((x for x in ('podcast','news','advert','speech','talk','show','banter','ident') if x in cats),cats[0])
        if kind=='podcast':
            name=f"{t.get('episode_order',t.get('playlist_position',0)):02d} - {safe(t.get('display_title') or id)}.jsonl"
            path=out/kind/safe(program)/name
        else:
            # Each file is one category/station. Preserve all associations in the resource header.
            path=out/kind/(safe(program)+'.jsonl')
        if t['transcript_status']!='ready': path=out/'review'/(kind+'.jsonl')
        relative=path.relative_to(out)
        index.append((id,program,t.get('display_title') or ref.get('program'),t.get('trackid'),t.get('episode_number'),
            round(t['duration'],3),t['source_language'],t['transcript_status'],len(groups[id]),str(relative)))
        groups[id]=(path,t,groups[id])
    opened={}
    try:
        for id,entry in groups.items():
            path,t,cues=entry
            if path not in opened:
                path.parent.mkdir(exist_ok=True,parents=True);opened[path]=path.open('w',encoding='utf-8')
            f=opened[path]
            header=dict(type='resource',audio_id=id,program=t.get('official_program_names',{}),title=t.get('official_titles',{}),
                        duration=t['duration'],trackid=t.get('trackid'),trackid_status=t.get('trackid_status'),references=t['refs'])
            f.write(json.dumps(header,ensure_ascii=False)+'\n')
            for cue in cues:
                obj=dict(type='cue',**cue);f.write(json.dumps(obj,ensure_ascii=False)+'\n');count+=1
    finally:
        for f in opened.values(): f.close()
    with (out/'index.tsv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f,delimiter='\t');w.writerow('audio_id program title raw_trackid episode_number duration_seconds language_estimate status cues relative_file'.split());w.writerows(index)
    return len(index),count
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('source',type=Path);p.add_argument('output',type=Path);a=p.parse_args();print(group(a.source,a.output))
