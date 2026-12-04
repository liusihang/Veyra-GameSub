"""Bounded concurrent preparation. One completed JSON per resource; no key stored in manifests."""
import argparse,json
from concurrent.futures import ThreadPoolExecutor,wait,FIRST_COMPLETED
from pathlib import Path
from asr_hints import load_profiles, select_hints
from qwen_asr import already_done, one
def main():
    p=argparse.ArgumentParser()
    p.add_argument('directory',type=Path);p.add_argument('out',type=Path);p.add_argument('--category',action='append')
    p.add_argument('--workers',type=int,default=6);p.add_argument('--limit',type=int);p.add_argument('--exclude-ids',type=Path)
    p.add_argument('--audio-id',action='append',help='只转录指定资源 ID，可重复')
    p.add_argument('--hints',type=Path,help='按资源、节目或电台选择词表与说明')
    p.add_argument('--hint-mode',choices=('hotwords','context','both'),default='hotwords')
    a=p.parse_args(); excluded=set(json.loads(a.exclude_ids.read_text())) if a.exclude_ids else set()
    if not a.hints and a.hint_mode != 'hotwords':p.error('--hint-mode 需要 --hints')
    tracks=json.loads((a.directory/'language.json').read_text())
    wanted=set(a.audio_id or [])
    unknown=wanted.difference(t['audio_id'] for t in tracks)
    if unknown:p.error('未知 audio_id: '+', '.join(sorted(unknown)))
    profiles=load_profiles(a.hints) if a.hints else {}
    files=[]
    for t in tracks:
        aid=t['audio_id']
        if aid in excluded or (wanted and aid not in wanted):continue
        if a.category and not any(r['category'] in a.category for r in t['refs']):continue
        hints=select_hints(t,profiles,a.hint_mode) if a.hints else {}
        if not already_done(a.out/(aid+'.json'),hints):files.append((t,hints))
    # Short jobs first within similar category; surface errors early.
    files.sort(key=lambda item:item[0]['duration']); files=files[:a.limit]
    todo=iter(files); done=0
    def run(t,hints):
        one(a.directory/'audio'/(t['audio_id']+'.opus'),a.out,hints=hints)
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        jobs={}
        while True:
            for _ in range(a.workers-len(jobs)):
                if (item:=next(todo,None)) is None: break
                t,hints=item
                jobs[ex.submit(run,t,hints)]=t
            if not jobs:break
            finished,_=wait(jobs,return_when=FIRST_COMPLETED)
            for future in finished:
                t=jobs.pop(future);future.result();done+=1
                if done<=5 or done%25==0 or done==len(files):print(f'{done}/{len(files)} {t["audio_id"]}',flush=True)
if __name__=='__main__':main()
