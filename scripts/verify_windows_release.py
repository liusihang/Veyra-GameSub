"""Read-only integration check of a Windows release from its extracted runtime under Wine."""
import argparse,json,os,subprocess,sys,zipfile,sqlite3
from pathlib import Path

def main():
    p=argparse.ArgumentParser()
    for k in ('package','extract','wine','prefix','recording','truth','report'):p.add_argument(k,type=Path)
    a=p.parse_args();a.extract.mkdir(exist_ok=True,parents=True)
    with zipfile.ZipFile(a.package) as z:
        if z.testzip():raise ValueError('ZIP damaged')
        z.extractall(a.extract)
    root=next(a.extract.rglob('GameSub.cmd')).parent
    assert (root/'library.sqlite').is_file()
    truth=json.loads(a.truth.read_text()); wav='Z:'+str(a.recording.resolve()).replace('/','\\')
    env=dict(os.environ,WINEPREFIX=str(a.prefix.resolve()),WINEDEBUG='-all',GAMESUB_CLI_ONLY='1',PYTHONUTF8='1')
    def win(*args):
        cmd=[str(a.wine.resolve()),str(root.resolve()/'runtime/python.exe'),'-X','utf8','-m','gamesub','--db','library.sqlite','--config','engine.json',*args]
        r=subprocess.run(cmd,env=env,cwd=root,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=100)
        if r.returncode:raise RuntimeError(r.stderr.decode(errors='replace')[-1500:])
        return r.stdout.decode('utf-8-sig')
    m=json.loads(win('identify',wav,'--at','1.5','--length','2.35'));expect=truth['offset']+3.85
    assert m['audio_id']==truth['audio_id'] and abs(m['offset_seconds']-expect)<.2
    trace=[json.loads(l) for l in win('replay','--file',wav,'--no-web','--json','--offset-ms','150').splitlines() if l.strip()]
    active=[r for r in trace if r['audio_id']==truth['audio_id'] and r['source_text'].strip()]
    assert active and all(r['subtitle_offset_ms']==150 and r['cue_start_seconds']<=r['offset_seconds']+.151 and r['cue_end_seconds']>=r['offset_seconds']+.149 for r in active)
    assert not trace[-1]['source_text']
    with sqlite3.connect(root/'library.sqlite') as db:
        n=db.execute('select n from tracks where id=?',(truth['audio_id'],)).fetchone()[0]
        for r in active:assert db.execute('select count(*) from cue where n=? and a=? and b=? and src=?',(n,r['cue_start_seconds'],r['cue_end_seconds'],r['source_text'])).fetchone()[0]==1
        tracks=db.execute('select count(*) from tracks').fetchone()[0];cues=db.execute('select count(*) from cue').fetchone()[0]
    out=dict(environment='Windows x64 CPython under Wine on macOS; actual user archive excerpt; no PS5 capture',package_bytes=a.package.stat().st_size,
             resources=tracks,installed_cues=cues,audio_id=m['audio_id'],expected_offset_seconds=expect,observed_offset_seconds=m['offset_seconds'],
             matched_hashes=m['matched_hash_count'],live_nonempty_source_states=len(active),live_distinct_cues=len({r['cue_start_seconds'] for r in active}),offset_ms=150,cleared_on_exit=True)
    a.report.write_text(json.dumps(out,indent=2)+'\n');print(out)
if __name__=='__main__':main()
