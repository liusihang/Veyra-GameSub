"""Index verified native police-radio assets missing from the existing officer pack."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sqlite3
import struct
import sys

import soundfile as sf

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from gamesub.config import Config
from gamesub.fingerprint import Library
from gamesub.police_fingerprint import OpusDecoder,preparation_mono,fast_analyzer,load_asset_reader
from gamesub.compact_postings import build
from build_police_matching_bundle import WORK,OUT,METADATA,emit,progress,ro,copy


def read_bank(source,bank):
    base=int(bank,16)
    with source.open('rb') as f:
        f.seek(base);magic,flags,count,end=struct.unpack('<4sIII',f.read(16));assert magic==b'ADAT'
        at=16+(4 if flags&0x400000 else 0)+(2*count if flags&0x10000 else 0)+(4*(count+1) if flags&0x200000 else 0)
        f.seek(base+at);entries=struct.unpack('<'+'I'*count,f.read(4*count));at+=4*count
        f.seek(base+at);descriptors=f.read(end-at);offset=0;size=end
        for entry in entries:
            for chunk in struct.unpack_from('<'+'Q'*(entry>>29),descriptors,offset):
                size=max(size,(chunk&0xfffffff)+((chunk>>28)&0xfffffff))
            offset+=8*(entry>>29)
        assert offset==len(descriptors) and base+size<=source.stat().st_size
        f.seek(base);blob=f.read(size);assert len(blob)==size
    return blob


def main():
    target=WORK/'supplement';target.mkdir(exist_ok=True)
    path=target/'fingerprints.sqlite'
    if path.exists():raise FileExistsError(path)
    coverage=json.loads((WORK/'radio-coverage.json').read_text());metadata=ro(METADATA)
    groups=defaultdict(list)
    for item in coverage['missing']:
        aid=item['asset_id'];locations=metadata.execute('select location_json from audio_locations where asset_id=?',(aid,)).fetchall()
        assert len(locations)==1,(aid,len(locations));location=json.loads(locations[0][0])
        groups[location['source_archive'],location['bank_offset_hex']].append((item,location))
    metadata.close();cfg=Config(max_postings=1000,interval=.25);lib=Library(path,cfg)
    lib.an=fast_analyzer(cfg.density);decoder=OpusDecoder()
    reader=load_asset_reader(ROOT/'outputs/警员对白-全量收录-2026-12-04')
    lib.db.execute('create table aliases(id TEXT PRIMARY KEY,n INTEGER,voice_group TEXT,bank TEXT,sid TEXT,stream_index INTEGER)')
    seen={};records=[];revision=hashlib.sha256();total=0
    for j,((archive,bank),items) in enumerate(sorted(groups.items()),1):
        source=Path(archive);blob=read_bank(source,bank);entries=reader.streams(blob)
        existing=ROOT/'outputs/警员对白-全量收录-2026-12-04/原始音频包/police_officers'/(bank+'.awc')
        group='police_officers' if existing.is_file() else 'police_radio_supplement'
        bank_path=OUT/'reference-assets/原始音频包'/group/(bank+'.awc')
        if group=='police_radio_supplement':
            bank_path.parent.mkdir(parents=True,exist_ok=True)
            temporary=bank_path.with_suffix('.partial');temporary.write_bytes(blob);temporary.replace(bank_path)
        for item,location in sorted(items,key=lambda row:row[1]['stream_index']):
            aid=item['asset_id'];entry=entries[int(location['stream_index'])]
            assert entry[0]==int(location['stream_id_hex'],16)
            pcm=decoder.decode(entry);digest=hashlib.sha256(pcm.tobytes()).hexdigest();key=entry[2],digest
            revision.update(aid.encode()+str(entry[2]).encode()+bytes.fromhex(digest))
            if key not in seen:
                y=preparation_mono(pcm,entry[2],cfg.rate);wav=target/'temporary.wav';sf.write(wav,y,cfg.rate,subtype='FLOAT')
                info=dict(voice_group=group,bank_offset_hex=bank,stream_id_hex=location['stream_id_hex'],
                    stream_index=location['stream_index'],pcm_sha256=digest,source_sample_rate=entry[2],
                    source_samples=len(pcm),source_kind='police',speech_context=item['metadata']['confirmed']['speech_context_name'],
                    text_status='not_transcribed',source_archive=str(source),original_metadata_asset_id=aid)
                lib.add(wav,aid,info['speech_context'],info);seen[key]=lib.by_id[aid]
            n=seen[key]
            lib.db.execute('insert into aliases values(?,?,?,?,?,?)',(aid,n,group,bank,location['stream_id_hex'],location['stream_index']))
            total+=1;records.append(dict(asset_id=aid,canonical_id=lib.tracks[n][0],speech_context=item['metadata']['confirmed']['speech_context_name'],
                source_audio_group=item['metadata']['audio_group'],voice_group=group,bank=bank,stream_index=location['stream_index'],
                duration=len(pcm)/entry[2],pcm_sha256=digest,text_status='not_transcribed',metadata_meaning_is_not_verbatim=True))
        lib.db.commit();progress('radio-supplement',banks=j,total_banks=len(groups),source_assets=total)
    identity=revision.hexdigest()
    lib.db.executemany('insert or replace into meta values(?,?)',[('resource_id','police_radio_supplement'),('audio_revision',identity)])
    lib.db.commit();rows=lib.db.execute('select count(*) from fp').fetchone()[0]
    zero=lib.db.execute('select count(*) from tracks t where not exists(select 1 from fp where n=t.n)').fetchone()[0]
    summary=dict(source_assets=total,canonical_tracks=len(lib.tracks),aliases=total-len(lib.tracks),fingerprints=rows,
        zero_hash_tracks=zero,audio_revision=identity,untranscribed_assets=total,banks=len(groups))
    assert total==coverage['missing_count'];lib.close()
    sub=sqlite3.connect(target/'subtitles.zh-Hans.sqlite')
    sub.executescript('create table meta(key TEXT PRIMARY KEY,value TEXT);create table subtitle_cue(audio_id TEXT,a REAL,b REAL,src TEXT,zh TEXT,speaker TEXT);')
    sub.executemany('insert into meta values(?,?)',[('resource_id','police_radio_supplement'),('audio_revision',identity)])
    sub.commit();sub.close()
    with path.open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
    summary['compact']=build(path,target/'compact-postings',cfg,digest,full_postings=True)
    (target/'temporary.wav').unlink(missing_ok=True)
    for file in target.rglob('*'):
        if file.is_file():copy(file,OUT/'supplement'/file.relative_to(target))
    emit(WORK/'supplement-summary.json',summary);emit(OUT/'supplement/字幕待补与原声目录.json',records)
    progress('supplement-ready',**{k:v for k,v in summary.items() if k!='compact'})


if __name__=='__main__':main()
