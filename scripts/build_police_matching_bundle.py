"""Assemble existing police resources without rebuilding their landmark postings."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
WORK=ROOT/'local/police-unified-matching-20261204'
OUT=ROOT/'outputs/警情音频-统一匹配库-2026-12-04'
DISPATCH=ROOT/'local/police-stereo-20261204/library.sqlite'
OFFICERS=ROOT/'local/police-officer-library-20261204/pack'
METADATA=ROOT/'outputs/警用无线电-音频元数据总对照-2026-12-04/音频元数据.sqlite'
TEXT=ROOT/'outputs/警用电台-信息版本定稿-2026-12-04/全量-可用信息版本.csv'
REVISION='d86816eb337f9cf20d978913ba6bbb321b07fc5b907619282c4a1968563c33ea'


def emit(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(path.suffix+'.partial')
    temp.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n');temp.replace(path)


def ro(path):return sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)


def progress(phase,**fields):
    row=dict(phase=phase,**fields);emit(WORK/'progress.json',row)
    print(json.dumps(row,ensure_ascii=False),flush=True)


def copy(source,destination):
    source,destination=Path(source),Path(destination)
    destination.parent.mkdir(parents=True,exist_ok=True)
    if destination.exists():
        if destination.stat().st_size!=source.stat().st_size:raise ValueError(f'Existing copy differs: {destination}')
        return
    temporary=destination.with_suffix(destination.suffix+'.partial')
    shutil.copy2(source,temporary)
    assert temporary.stat().st_size==source.stat().st_size
    temporary.replace(destination)


def copy_tree(source,destination):
    source,destination=Path(source),Path(destination)
    files=[p for p in source.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.name!='.DS_Store']
    for i,path in enumerate(files,1):
        copy(path,destination/path.relative_to(source))
        if i%100==0:progress('copy-assets',source=source.name,done=i,total=len(files))
    return len(files)


def snapshot(source,destination):
    destination.parent.mkdir(parents=True,exist_ok=True)
    if destination.exists():return
    temp=destination.with_suffix(destination.suffix+'.partial')
    if temp.exists():temp.unlink()
    source_db=ro(source)
    if source_db.execute('PRAGMA journal_mode').fetchone()[0]=='delete':
        # Keep a shared SQLite read lock while copying in large sequential
        # chunks. In rollback-journal mode this pins the committed main file
        # and avoids a 4-KiB network round trip for every backup page.
        source_db.execute('BEGIN')
        source_db.execute('SELECT count(*) FROM sqlite_master').fetchone()
        before=Path(source).stat()
        shutil.copy2(source,temp)
        after=Path(source).stat()
        assert (before.st_size,before.st_mtime_ns)==(after.st_size,after.st_mtime_ns)
        source_db.rollback();source_db.close();temp.replace(destination)
        progress('sqlite-snapshot',name=destination.name,method='read-locked-sequential-copy')
        return
    target=sqlite3.connect(temp)
    previous=[-1]
    def status(code,remaining,total):
        bucket=int(4*(total-remaining)/max(1,total))
        if bucket!=previous[0]:progress('sqlite-snapshot',name=destination.name,quarter=bucket);previous[0]=bucket
    source_db.backup(target,pages=8192,progress=status)
    target.close();source_db.close();temp.replace(destination)


def copy_base():
    WORK.mkdir(exist_ok=True);OUT.mkdir(exist_ok=True)
    for name,source,index in [('dispatch',DISPATCH,ROOT/'local/police-target-fingerprint-20261204/compact'),
                              ('officers',OFFICERS/'fingerprints.sqlite',OFFICERS/'compact-postings')]:
        progress('copy-fingerprints',resource=name)
        copy(source,OUT/name/'fingerprints.sqlite');copy_tree(index,OUT/name/'compact-postings')
    snapshot(OFFICERS/'subtitles.zh-Hans.sqlite',OUT/'officers/subtitles.zh-Hans.sqlite')
    for source in [ROOT/'outputs/警用电台-原声资产-2026-12-03',ROOT/'outputs/警员对白-全量收录-2026-12-04']:
        progress('copy-references',source=str(source))
        copy_tree(source/'原始音频包',OUT/'reference-assets/原始音频包')
    copy(ROOT/'outputs/警员对白-全量收录-2026-12-04/提取单条原声.py',OUT/'reference-assets/提取单条原声.py')
    progress('copy-metadata')
    snapshot(METADATA,OUT/'police-metadata.sqlite')
    progress('base-copied')


def subtitles():
    WORK.mkdir(exist_ok=True)
    target=WORK/'dispatch-subtitles.sqlite'
    if target.exists():raise FileExistsError(target)
    source=ro(DISPATCH);durations=dict(source.execute('select id,duration from tracks'));source.close()
    expected=len(durations);temp=target.with_suffix('.partial');db=sqlite3.connect(temp)
    db.execute('PRAGMA journal_mode=OFF');db.execute('PRAGMA synchronous=OFF')
    db.executescript('CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);'
        'CREATE TABLE subtitle_cue(audio_id TEXT,a REAL,b REAL,src TEXT,zh TEXT,speaker TEXT);'
        'CREATE TABLE subtitle_status(audio_id TEXT PRIMARY KEY,method TEXT,source_round TEXT,information_scope TEXT,uncertain_fields TEXT);')
    db.executemany('insert into meta values(?,?)',[('resource_id','police_dispatch'),('audio_revision',REVISION)])
    batch=[];status=[];done=blank=0
    with TEXT.open(encoding='utf-8-sig',newline='') as f:
        for row in csv.DictReader(f):
            aid=row['asset_id']
            if aid not in durations:continue
            duration=durations.pop(aid);src,zh=row['canonical_en'],row['zh']
            batch.append((aid,0.,duration,src,zh,'Central/heli dispatch'))
            status.append((aid,row['match_method'],row['source_round'],row['information_scope'],row['uncertain_fields_json']))
            done+=1;blank+=not bool(src or zh)
            if len(batch)>=10000:
                db.executemany('insert into subtitle_cue values(?,?,?,?,?,?)',batch)
                db.executemany('insert into subtitle_status values(?,?,?,?,?)',status);batch.clear();status.clear()
            if done%100000==0:progress('dispatch-subtitles',done=done,total=expected)
    db.executemany('insert into subtitle_cue values(?,?,?,?,?,?)',batch)
    db.executemany('insert into subtitle_status values(?,?,?,?,?)',status)
    assert not durations, list(durations)[:10]
    db.execute('create index subtitle_audio on subtitle_cue(audio_id,a)');db.commit()
    assert db.execute('pragma quick_check').fetchone()==('ok',)
    db.close();temp.replace(target)
    emit(WORK/'dispatch-subtitles.json',dict(tracks=done,blank=blank,source=str(TEXT)))
    progress('subtitles-ready',tracks=done,blank=blank)


def finish():
    from gamesub.config import Config
    folder=OUT/'dispatch';db=sqlite3.connect(folder/'fingerprints.sqlite')
    db.executemany('insert or replace into meta values(?,?)',[('resource_id','police_dispatch'),('audio_revision',REVISION)])
    db.commit();db.close()
    copy(WORK/'dispatch-subtitles.sqlite',folder/'subtitles.zh-Hans.sqlite')
    resources=[];cfg=Config.load(OFFICERS/'engine.json')
    config=dict(cfg.__dict__,interval=.25,window=2.35)
    for name,rid in [('dispatch','police_dispatch'),('officers','police_officers'),('supplement','police_radio_supplement')]:
        assert (OUT/name/'fingerprints.sqlite').is_file(),name
        part=OUT/name;index=json.loads((part/'compact-postings/index.json').read_text())
        revision=index.get('original_source_sha256') or index['source_sha256']
        db=sqlite3.connect(part/'fingerprints.sqlite')
        db.execute('insert or replace into meta values(?,?)',('postings_revision',revision));db.commit()
        identity=dict(db.execute('select key,value from meta'));db.close()
        index.update(binding='resource_revision',source='fingerprints.sqlite',source_bytes=(part/'fingerprints.sqlite').stat().st_size,
            resource_id=identity['resource_id'],audio_revision=identity['audio_revision'],postings_revision=revision,
            original_source_sha256=revision)
        index.pop('source_sha256',None)
        emit(part/'compact-postings/index.json',index)
        emit(OUT/name/'engine.json',config)
        resources.append(dict(id=rid,enabled=True,backend='police_target',database=f'{name}/fingerprints.sqlite',
            index=f'{name}/compact-postings',references='reference-assets',config=f'{name}/engine.json',
            subtitles={'zh-Hans':f'{name}/subtitles.zh-Hans.sqlite','default':f'{name}/subtitles.zh-Hans.sqlite'},
            police_metadata='police-metadata.sqlite',priority=30,revision='2026-12-05-window235-pending-v1'))
    copy_tree(ROOT/'gamesub',OUT/'python/gamesub')
    copy(ROOT/'requirements-fingerprint.txt',OUT/'requirements-fingerprint.txt')
    copy(ROOT/'requirements.txt',OUT/'requirements.txt')
    emit(OUT/'resources.json',dict(version=1,resources=resources))
    progress('ready-for-verification')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['copy','subtitles','finish'])
    a=p.parse_args();{'copy':copy_base,'subtitles':subtitles,'finish':finish}[a.action]()
