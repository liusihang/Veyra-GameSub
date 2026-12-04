"""Produce human-readable original-language text beside the machine handoff."""
import argparse,json
from pathlib import Path
def ts(t):
    ms=round(t*1000)
    return f'{ms//3600000:02d}:{ms//60000%60:02d}:{ms//1000%60:02d}.{ms%1000:03d}'
def render(src,out):
    total=0
    for path in src.rglob('*.jsonl'):
        target=out/path.relative_to(src).with_suffix('.txt');target.parent.mkdir(parents=True,exist_ok=True)
        with path.open(encoding='utf-8') as f,target.open('w',encoding='utf-8') as w:
            for l in f:
                d=json.loads(l)
                if d['type']=='resource':
                    refs=d.get('references') or [{}]
                    program=d.get('program',{}).get('en') or refs[0].get('station') or ''
                    title=d.get('title',{}).get('en') or refs[0].get('program') or refs[0].get('category') or ''
                    w.write(f"\n{program} · {title}\n{d['audio_id']}  |  {ts(d['duration'])}\n\n")
                else:
                    w.write(f"[{ts(d['start_time'])} – {ts(d['end_time'])}] {d['source_text']}\n");total+=1
    return total
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('handoff',type=Path);p.add_argument('output',type=Path);a=p.parse_args();print(render(a.handoff,a.output))
