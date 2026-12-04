"""Apply a returned cue_id/translated_text JSONL to a copy of the source subtitle DB."""
import argparse,json,sqlite3
from pathlib import Path

def apply(db,source,translation):
    def lines(p):
        with p.open(encoding='utf-8-sig') as f:
            for line in f:
                if line.strip():yield json.loads(line)
    wanted={}; updated=0
    for r in lines(translation):
        k=r['cue_id'];v=r['translated_text']
        if k in wanted or not isinstance(v,str) or not v.strip():raise ValueError(f'重复或空译文 {k}')
        wanted[k]=v
    with sqlite3.connect(db) as c,c:
        refs={k:n for k,n in c.execute('select id,n from tracks')}
        for r in lines(source):
            k=r['cue_id']
            if k not in wanted:continue
            ch=c.execute('update cue set zh=? where n=? and a=? and b=? and src=?',(wanted.pop(k),refs[r['audio_id']],r['start_time'],r['end_time'],r['source_text']))
            if ch.rowcount!=1:raise ValueError(f'库中无唯一匹配，检查版本或待复核状态：{k}')
            updated+=1
        if wanted:raise ValueError(f'未找到 {len(wanted)} 条 cue_id')
    return updated
if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ['database','source_jsonl','translations_jsonl']:p.add_argument(n,type=Path)
    a=p.parse_args();print(apply(a.database,a.source_jsonl,a.translations_jsonl))
