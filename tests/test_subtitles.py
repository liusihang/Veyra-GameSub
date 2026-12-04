from pathlib import Path
import json, tempfile, sqlite3
from gamesub.subtitles import read
from scripts.import_translations import apply

def test_source_and_translations():
    with tempfile.TemporaryDirectory() as temp:
        folder=Path(temp)
        for ext,data in [('srt','1\n00:00:00,120 --> 00:00:02,030\n'),('vtt','WEBVTT\n\n00:00:00.120 --> 00:00:02.030\n')]:
            p=folder/('a.'+ext)
            for text,expected in [('Good morning.',('Good morning.','')),('早上好。',('','早上好。')),('Good morning.\n早上好。',('Good morning.','早上好。'))]:
                p.write_text(data+text+'\n\n')
                x=read(p)[0]
                assert (x['start_time'],x['end_time'],x['source_text'],x['translated_text'])==(.12,2.03,*expected)
            assert read(p,'source')[0]['source_text']==text

def test_translation_row_integrity_and_rollback():
    with tempfile.TemporaryDirectory() as temp:
        d=Path(temp);db=d/'x.sqlite'; c=sqlite3.connect(db)
        c.executescript("create table tracks(id,n); create table cue(n,a,b,src,zh); insert into tracks values('a',1);insert into cue values(1,0.,1.,'hello','');")
        c.close(); src=d/'src';tr=d/'tr'
        src.write_text(json.dumps(dict(cue_id='a:00001',audio_id='a',start_time=0,end_time=1,source_text='hello')))
        tr.write_text('{"cue_id":"a:00001","translated_text":"例"}\n{"cue_id":"bad","translated_text":"错"}')
        try:apply(db,src,tr)
        except ValueError:pass
        else:raise AssertionError('unknown cue ID accepted')
        with sqlite3.connect(db) as c:assert c.execute('select zh from cue').fetchone()==('',)
        tr.write_text('{"cue_id":"a:00001","translated_text":"例"}')
        assert apply(db,src,tr)==1
