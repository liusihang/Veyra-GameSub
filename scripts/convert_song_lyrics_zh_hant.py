"""Add an OpenCC traditional Chinese lyric pack without changing audio timing."""
import argparse
import csv
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import re
import shutil
import sqlite3

from opencc import OpenCC


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def save(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')


def timestamp(seconds):
    milliseconds=round(seconds*1000)
    minutes,ms=divmod(milliseconds,60000)
    hours,minutes=divmod(minutes,60)
    seconds,ms=divmod(ms,1000)
    return f'{hours:02}:{minutes:02}:{seconds:02},{ms:03}'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--srt-out',type=Path,required=True)
    args=parser.parse_args()
    assert not args.out.exists() and not args.srt_out.exists()
    source=args.source.resolve();out=args.out.resolve()
    shutil.copytree(source,out)
    source_db=source/'subtitles.zh-Hans.sqlite'
    hans_digest=digest(source_db)
    db=sqlite3.connect(source_db.as_uri()+'?mode=ro',uri=True)
    rows=db.execute('SELECT rowid,audio_id,a,b,src,zh,speaker FROM subtitle_cue ORDER BY rowid').fetchall()
    source_meta=dict(db.execute('SELECT key,value FROM meta'))
    kana=re.compile('[\u3041-\u3096\u30a1-\u30fa\uff66-\uff9f]')
    han=re.compile('[\u3400-\u9fff]')
    japanese={aid for _,aid,_,_,src,_,_ in rows if kana.search(src) and han.search(src)}
    converter=OpenCC('s2t')
    target=out/'subtitles.zh-Hant.sqlite'
    assert not target.exists()
    hant=sqlite3.connect(target)
    db.backup(hant)
    expected=[];changed_src=changed_zh=0
    with hant:
        for rowid,aid,a,b,src,zh,speaker in rows:
            new_src=src if aid in japanese else converter.convert(src)
            new_zh=converter.convert(zh)
            if src.isascii():assert src==new_src
            changed_src+=src!=new_src;changed_zh+=zh!=new_zh
            expected.append((rowid,aid,a,b,new_src,new_zh,speaker))
            if src!=new_src or zh!=new_zh:
                hant.execute('UPDATE subtitle_cue SET src=?,zh=? WHERE rowid=?',(new_src,new_zh,rowid))
        hant.executemany('INSERT OR REPLACE INTO meta VALUES(?,?)',[
            ('subtitle_revision',source_meta['subtitle_revision']+'-zh-Hant-opencc-s2t-v1'),
            ('language','zh-Hant'),('opencc_config','s2t'),('opencc_version',version('opencc'))])
    actual=hant.execute('SELECT rowid,audio_id,a,b,src,zh,speaker FROM subtitle_cue ORDER BY rowid').fetchall()
    assert actual==expected
    for before,after in zip(rows,actual,strict=True):
        assert before[:4]==after[:4] and before[6]==after[6]
        if before[1] in japanese:assert before[4]==after[4]
    assert hant.execute('PRAGMA integrity_check').fetchone()==('ok',)
    assert dict(hant.execute('SELECT key,value FROM meta'))['audio_revision']==source_meta['audio_revision']
    assert digest(source_db)==hans_digest==digest(out/'subtitles.zh-Hans.sqlite')
    manifest=json.loads((out/'resources.json').read_text())
    manifest['resources'][0]['subtitles']['zh-Hant']='subtitles.zh-Hant.sqlite'
    manifest['resources'][0]['revision']='2026-12-04-full-original-compact-v4-zh-Hans-zh-Hant'
    save(out/'resources.json',manifest)
    metadata=sqlite3.connect((out/'tracks.sqlite').as_uri()+'?mode=ro',uri=True)
    tracks=[(aid,json.loads(info)) for aid,info in metadata.execute('SELECT id,info FROM tracks ORDER BY id')]
    retained=[(aid,info) for aid,info in tracks if info['has_final_subtitle']]
    args.srt_out.mkdir(parents=True)
    srt_cues=0
    with (args.srt_out/'歌曲索引.tsv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream,delimiter='\t');writer.writerow(['錄音ID','歌名','歌手','繁體字幕'])
        for aid,info in retained:
            cues=hant.execute('SELECT a,b,src,zh FROM subtitle_cue WHERE audio_id=? ORDER BY a,rowid',(aid,)).fetchall()
            blocks=[]
            for n,(a,b,src,zh) in enumerate(cues,1):
                blocks.append(f'{n}\n{timestamp(a)} --> {timestamp(b)}\n'+'\n'.join(text for text in [zh,src] if text))
            (args.srt_out/f'{aid}.srt').write_text('\n\n'.join(blocks)+'\n')
            writer.writerow([aid,info['title'],info['artist'],f'{aid}.srt'])
            srt_cues+=len(cues)
    assert len(retained)==758 and srt_cues==32132
    report=dict(complete=True,method='OpenCC',opencc_version=version('opencc'),config='s2t',
                source_language='zh-Hans',target_language='zh-Hant',recordings=len(tracks),
                subtitle_rows=len(rows),changed_chinese_translation_rows=changed_zh,
                changed_chinese_source_rows=changed_src,japanese_source_tracks_preserved=sorted(japanese),
                foreign_ascii_source_unchanged=True,all_ids_times_speakers_unchanged=True,
                original_zhHans_sha256=hans_digest,zhHans_database_unchanged=True,
                srt_files=len(retained),srt_cues=srt_cues,source_audio_revision=source_meta['audio_revision'])
    save(out/'traditional-chinese-validation.json',report)
    save(args.srt_out/'转换说明.json',report)
    summary=json.loads((out/'summary.json').read_text())
    summary.update(subtitle_languages=['zh-Hans','zh-Hant'],opencc={'version':version('opencc'),'config':'s2t'},
                   traditional_lyric_rows=len(rows),traditional_subtitle_recordings=758)
    save(out/'summary.json',summary)
    hant.close();db.close();metadata.close()
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
