"""Verify complete police-resource coverage and prepare private SSD replay paths."""
import argparse
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from build_police_matching_bundle import WORK,OUT,DISPATCH,OFFICERS,emit,ro
from gamesub.resources import load_resources
from gamesub.compact_postings import CompactPostings


def prepare_local():
    folder=WORK/'validation';folder.mkdir(exist_ok=True)
    manifest=json.loads((OUT/'resources.json').read_text())
    sources={'dispatch':DISPATCH,'officers':ROOT/'local/police-gunshop-misses-20261204/officers/fingerprints.sqlite',
             'supplement':WORK/'supplement/fingerprints.sqlite'}
    indexes={'dispatch':ROOT/'local/police-target-fingerprint-20261204/compact',
             'officers':OFFICERS/'compact-postings','supplement':WORK/'supplement/compact-postings'}
    subtitles={'dispatch':WORK/'dispatch-subtitles.sqlite','officers':ROOT/'local/police-gunshop-misses-20261204/officers/subtitles.zh-Hans.sqlite',
               'supplement':WORK/'supplement/subtitles.zh-Hans.sqlite'}
    import sqlite3
    for row in manifest['resources']:
        name=row['database'].split('/')[0];target=folder/(name+'.sqlite')
        if target.exists():raise FileExistsError(target)
        # APFS copy-on-write clone, never a hard link to the immutable source.
        subprocess.run(['cp','-c',str(sources[name]),str(target)],check=True)
        assert target.stat().st_ino!=sources[name].stat().st_ino
        meta=json.loads((OUT/name/'compact-postings/index.json').read_text())
        db=sqlite3.connect(target)
        db.executemany('insert or replace into meta values(?,?)',[(k,meta[k]) for k in ('resource_id','audio_revision','postings_revision')])
        db.commit();db.close()
        assert target.stat().st_size==meta['source_bytes']
        index=folder/(name+'-index');index.mkdir()
        for path in indexes[name].glob('*.npy'):(index/path.name).symlink_to(path.resolve())
        emit(index/'index.json',meta)
        row.update(database=str(target.resolve()),index=str(index.resolve()),references=str((OUT/'reference-assets').resolve()),
            config=str((OUT/name/'engine.json').resolve()),subtitles=str(subtitles[name].resolve()),
            police_metadata=str((OUT/'police-metadata.sqlite').resolve()))
    emit(folder/'resources.json',manifest)
    print('Private SSD resource manifest ready',flush=True)


def verify():
    import numpy as np
    resources=load_resources(OUT/'resources.json');results=[];radio_ids=set();banks={}
    for resource in resources:
        db=ro(resource.database);index=CompactPostings(resource.index,resource.database,resource.config)
        tracks=db.execute('select count(*) from tracks').fetchone()[0]
        aliases=db.execute('select count(*) from aliases').fetchone()[0] if db.execute("select 1 from sqlite_master where name='aliases'").fetchone() else tracks
        if resource.id!='police_dispatch':
            radio_ids.update(r[0] for r in db.execute('select id from aliases'))
        checks=0
        for h in np.random.default_rng(20261204).integers(0,1<<20,128):
            rows=db.execute('select n,t from fp where h=? limit ?',(int(h),resource.config.max_postings+1)).fetchall()
            expected=[] if len(rows)>resource.config.max_postings else [list(r) for r in rows]
            assert index.lookup(int(h)).tolist()==expected
            checks+=1
        for info, in db.execute('select info from tracks'):
            m=json.loads(info);key=m['voice_group'],m['bank_offset_hex'];banks[key]=max(banks.get(key,-1),int(m['stream_index']))
        sub=ro(resource.subtitles);subids={a for a, in sub.execute('select distinct audio_id from subtitle_cue')}
        text_tracks=sum(a in subids for a, in db.execute('select id from tracks'))
        results.append(dict(id=resource.id,tracks=tracks,source_aliases=aliases,text_tracks=text_tracks,
            fingerprints=index.meta['source_rows'],stored_postings=index.meta['stored_rows'],
            compact_lookup_checks=checks,lookup_differences=0,interval=resource.config.interval,
            identity=dict(db.execute('select key,value from meta'))))
        sub.close();db.close()
        print(json.dumps({k:v for k,v in results[-1].items() if k!='identity'},ensure_ascii=False),flush=True)
    metadata=ro(OUT/'police-metadata.sqlite')
    native={r[0] for r in metadata.execute("select asset_id from audio_metadata where category='police_radio'")}
    missing=sorted(native-radio_ids);assert not missing,missing[:10]
    for (group,bank),maximum in banks.items():
        file=OUT/'reference-assets/原始音频包'/group/(bank+'.awc')
        with file.open('rb') as f:magic,flags,count,header=struct.unpack('<4sIII',f.read(16))
        assert magic==b'ADAT' and maximum<count,(group,bank,maximum,count)
    value=dict(resources=results,total_tracks=sum(r['tracks'] for r in results),
        source_aliases=sum(r['source_aliases'] for r in results),
        fingerprints=sum(r['fingerprints'] for r in results),
        native_radio_metadata=len(native),native_radio_covered=len(native)-len(missing),missing_native_radio=missing,
        reference_banks=len(banks),reference_banks_found=len(banks),
        metadata_schema=metadata.execute('pragma user_version').fetchone()[0],
        official_parameter_translations=metadata.execute('select count(*) from official_parameter_translations').fetchone()[0],
        untranscribed_supplement_tracks=next(r['tracks']-r['text_tracks'] for r in results if r['id']=='police_radio_supplement'),
        installed=False,scope='Complete native-police-radio metadata coverage plus dispatch and full selected officer scene speech; physical-device acceptance pending')
    metadata.close();emit(OUT/'建库核验.json',value)
    print(json.dumps({k:v for k,v in value.items() if k!='resources'},ensure_ascii=False),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['local','verify'])
    a=p.parse_args();prepare_local() if a.action=='local' else verify()
