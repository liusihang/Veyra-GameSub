"""Check correspondence across Qwen JSON, translator rows, source SRT and final runtime database."""
from pathlib import Path
import json,sqlite3,argparse,collections,re
import srt

def main():
    p=argparse.ArgumentParser()
    for n in ['source','translation','db','audio','raw','out']: p.add_argument(n,type=Path)
    a=p.parse_args();delivered={};filters=collections.Counter()
    for l in (a.source/'resources.jsonl').open():
        t=json.loads(l);id=t['audio_id'];assert id not in delivered
        assert (a.audio/(id+'.opus')).is_file() and (a.raw/(id+'.json')).is_file()
        delivered[id]=t
    ordered=collections.defaultdict(list);all_ids={}
    for l in (a.source/'source_cues.jsonl').open():
        r=json.loads(l);id=r['audio_id']; assert r['cue_id'] not in all_ids and id in delivered and not r['translated_text']
        assert 0<=r['start_time']<r['end_time']<=delivered[id]['duration']+.001
        assert not ordered[id] or ordered[id][-1]['end_time']<=r['start_time']
        assert r['source_text'].strip()
        all_ids[r['cue_id']]=r['source_text'];ordered[id].append(r)
    handed=set()
    for path in a.translation.rglob('*.jsonl'):
        active=None
        for line in path.open():
            r=json.loads(line)
            if r['type']=='resource':active=r['audio_id'];continue
            assert active==r['audio_id'] and r['cue_id'] not in handed and all_ids[r['cue_id']]==r['source_text']
            handed.add(r['cue_id'])
    assert handed==all_ids.keys()
    db=sqlite3.connect(a.db.resolve().as_uri()+'?mode=ro',uri=True);dbids=dict(db.execute('select id,n from tracks'))
    assert delivered.keys()==dbids.keys()
    def norm(s):return re.sub(r'\s','',s)
    raw_agree=0
    for id,t in delivered.items():
        got=ordered[id]
        assert len(got)==t['cue_count'],id
        if got:
            sr=list(srt.parse((a.source/'srt'/(id+'.srt')).read_text('utf-8')))
            assert [(round(c.start.total_seconds(),3),round(c.end.total_seconds(),3),c.content) for c in sr]==[(c['start_time'],c['end_time'],c['source_text']) for c in got],id
        raw=json.loads((a.raw/(id+'.json')).read_text())['cues']
        agree=norm(''.join(c['source_text'] for c in got))==norm(''.join(c['source_text'] for c in raw))
        if agree:raw_agree+=1
        else:filters['spacing_or_punctuation_different']+=1
        letters=lambda s:''.join(c for c in s if c.isalnum()).casefold()
        assert letters(''.join(c['source_text'] for c in got))==letters(''.join(c['source_text'] for c in raw)),id
        stored=db.execute('select a,b,src,zh from cue where n=? order by a',(dbids[id],)).fetchall()
        assert stored==([(r['start_time'],r['end_time'],r['source_text'],'') for r in got] if t['transcript_status']=='ready' else []),id
    stats=dict(resources_checked=len(delivered),source_cues=len(all_ids),translation_rows_with_identical_source=len(handed),
      raw_resources_equal_except_whitespace=raw_agree,all_resource_words_preserved=True,srt_and_db_timelines_verified=True,
      installed_source_cues=db.execute('select count(*) from cue').fetchone()[0],machine_translated_lines=0,
      notes=dict(filters))
    a.out.write_text(json.dumps(stats,indent=2)+'\n'); print(stats)
if __name__=='__main__':main()
