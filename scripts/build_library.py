"""Build a whole library in one sorted SQLite pass. The live DB is replaced only on success."""
import argparse,concurrent.futures as cf,itertools,json,os,sqlite3,tempfile
from pathlib import Path
import numpy as np
import soundfile as sf
from gamesub.fingerprint import Library,mono,HOP
from gamesub.vendor.landmark import Analyzer,landmarks2hashes
from gamesub.config import Config

def extract(task):
    path,cfg=task
    an=Analyzer(cfg.density); out=[]
    with sf.SoundFile(path) as f:
        dur=f.frames/f.samplerate
        step=HOP*1024
        for start in range(0,round(dur*cfg.rate),step):
            left=max(0,start-HOP*96)
            f.seek(min(f.frames,round(left*f.samplerate/cfg.rate)))
            y=mono(f.read(round((start+step+HOP*96-left)*f.samplerate/cfg.rate),dtype='float32',always_2d=True),f.samplerate,cfg.rate)
            if len(y)<512 or not np.any(y):continue
            z=landmarks2hashes(an.peaks2landmarks(an.find_peaks(y,cfg.rate)))
            z[:,0]+=left//HOP
            out.append(z[(z[:,0]>=start//HOP)&(z[:,0]<(start+step)//HOP)])
    return dur,np.concatenate(out) if out else np.empty((0,2),np.int32)

def title(t):
    r=t['refs'][0]
    if r['category']=='podcast':
        return t.get('display_title') or f"{r['station']} · 播放列表 {t['playlist_position']}"+(f" · TRACKID {t['trackid']}" if t['trackid'] is not None else '')
    if r.get('kind')=='part':return f"{r['program']} · Ep {r['extra'][0]}, Pt {r['extra'][1]}"
    return ' · '.join(filter(None,(r.get('station'),r.get('program') or r.get('kind') or r['category'],t['stream_id'])))

def main():
    p=argparse.ArgumentParser()
    p.add_argument('directory',type=Path);p.add_argument('out',type=Path);p.add_argument('--config');p.add_argument('--workers',type=int,default=4);p.add_argument('--sample',action='store_true')
    a=p.parse_args(); cfg=Config.load(a.config)
    tracks=json.loads((a.directory/'language.json').read_text())
    if a.sample:
        tracks=list({t['audio_id']:t for cat in ('podcast','talk','news','advert','banter','speech','ident') for t in
             sorted([t for t in tracks if any(r['category']==cat for r in t['refs']) and t['duration']>=10],key=lambda x:x['duration'])[:2]}.values())
    if a.out.exists(): raise SystemExit('输出已存在：请选择新路径，避免覆盖已有字幕')
    tmp=a.out.with_name(a.out.name+'.building')
    if tmp.exists():raise SystemExit(f'先检查未完成的 {tmp}')
    a.out.parent.mkdir(parents=True,exist_ok=True)
    lib=Library(tmp,cfg);db=lib.db
    db.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA cache_size=-98304; CREATE TABLE unsorted(h INTEGER,n INTEGER,t INTEGER);")
    # Keep a bounded number of waveforms/results in flight.
    with cf.ProcessPoolExecutor(a.workers) as pool:
        for j in range(0,len(tracks),a.workers*3):
            batch=tracks[j:j+a.workers*3]
            for t,(dur,z) in zip(batch,pool.map(extract,[(a.directory/'audio'/(t['audio_id']+'.opus'),cfg) for t in batch])):
                n=db.execute('INSERT INTO tracks(id,title,duration,info) VALUES(?,?,?,?)',(t['audio_id'],title(t),dur,json.dumps(t,ensure_ascii=False))).lastrowid
                db.executemany('INSERT INTO unsorted VALUES(?,?,?)',((int(h),n,int(fr)) for fr,h in z))
            db.commit()
            if j//(a.workers*3)%10==0: print(f'{j+len(batch)}/{len(tracks)}',flush=True)
    db.executescript('INSERT OR IGNORE INTO fp SELECT h,n,t FROM unsorted ORDER BY h,n,t; DROP TABLE unsorted; VACUUM; PRAGMA journal_mode=DELETE;')
    print(dict(tracks=db.execute('select count(*) from tracks').fetchone()[0],hashes=db.execute('select count(*) from fp').fetchone()[0]),flush=True)
    db.close();tmp.replace(a.out)
if __name__=='__main__':main()
