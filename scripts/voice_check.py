"""Audit for instrumental idents/ASR over silence; VAD alone is never a transcript."""
import argparse,concurrent.futures as cf,json,math
from pathlib import Path
import soundfile as sf
from scipy.signal import resample_poly
from faster_whisper.vad import get_speech_timestamps,VadOptions

def inspect(path):
    y,rate=sf.read(path,dtype='float32',always_2d=True)
    g=math.gcd(16000,rate); y=resample_poly(y.mean(axis=1),16000//g,rate//g)
    v=get_speech_timestamps(y,VadOptions(threshold=.4,min_speech_duration_ms=160,speech_pad_ms=60))
    return path.stem,[[round(a['start']/16000,3),round(a['end']/16000,3)] for a in v]
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('audio',type=Path);p.add_argument('output',type=Path);p.add_argument('--workers',type=int,default=3);a=p.parse_args()
    tmp=a.output.with_suffix('.partial')
    with cf.ProcessPoolExecutor(a.workers) as ex,tmp.open('w') as f:
        for id,v in ex.map(inspect,sorted(a.audio.glob('*.opus')),chunksize=4):f.write(json.dumps([id,v])+'\n')
    tmp.replace(a.output)
