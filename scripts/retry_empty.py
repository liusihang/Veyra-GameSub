"""Check silent ASR results against voiced excerpts; preserve the original and flag recoveries for listening."""
import argparse,json,tempfile
from pathlib import Path
import soundfile as sf
from qwen_asr import one

def main(raw,audio,vad):
    regions=dict(json.loads(x) for x in vad.read_text().splitlines())
    for f in raw.glob('*.json'):
        orig=json.loads(f.read_text())
        if orig['cues'] or 'voiced_retry' in orig:continue
        id=f.stem; spans=regions.get(id,[])
        if not spans:continue
        start=max(0,spans[0][0]-.3);end=min(orig['duration'],spans[-1][1]+.3)
        with tempfile.TemporaryDirectory() as temp,sf.SoundFile(audio/(id+'.opus')) as ref:
            tmp=Path(temp)
            left=round(start*ref.samplerate);ref.seek(left);start=left/ref.samplerate
            y=ref.read(max(1,round((end-start)*ref.samplerate)),dtype='float32',always_2d=True)
            # Equalize loudness only for this explicitly marked retry.
            peak=max(float(abs(y).max()),1e-4);w=tmp/(id+'.wav');sf.write(w,y*.87/peak,ref.samplerate)
            one(w,tmp/'retry')
            result=json.loads((tmp/'retry'/(id+'.json')).read_text()); rows=result['cues']
        for r in rows:
            r['start_time']+=start;r['end_time']=min(r['end_time']+start,orig['duration']);r['chunk_offset']+=start
        orig['voiced_retry']=dict(begin=start,end=end,request_ids=result['request_ids'],recovered=len(rows),initial_cues=[])
        orig['cues']=rows
        part=f.with_suffix('.partial');part.write_text(json.dumps(orig,ensure_ascii=False,indent=1)); part.replace(f);print(id,len(rows),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for k in ('raw','audio','vad'):p.add_argument(k,type=Path)
    a=p.parse_args();main(a.raw,a.audio,a.vad)
