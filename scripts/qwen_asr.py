"""Preparation only: submit selected audio, preserving provider timestamps in source seconds."""
import argparse, json,os,tempfile,math
from pathlib import Path
import numpy as np, soundfile as sf
from scipy.signal import resample_poly
from asr_hints import hint_options

MODEL='qwen-audio-3.1-asr-flash-message'
ENDPOINT='wss://cn-beijing.maas.qianwenaiapi.com/api-ws/v1/inference'

def setup_provider():
    import dashscope
    dashscope.api_key=os.environ['DASHSCOPE_API_KEY']
    dashscope.base_websocket_api_url=ENDPOINT

def recognize_chunk(wav, hints):
    from dashscope.audio.asr import Recognition
    params={}
    if hints.get('vocabulary'):
        params['vocabulary']=hints['vocabulary']
    if hints.get('context'):
        params['raw_input']={'context':[{'role':'user','content':[
            {'type':'input_text','text':hints['context']}]}]}
    rec=Recognition(model=MODEL,format='wav',sample_rate=16000,callback=None)
    return rec.call(str(wav),**params),rec.get_last_request_id()

def already_done(fn, hints):
    if not fn.exists():
        return False
    if json.loads(fn.read_text(encoding='utf-8')).get('asr_hints',{}) != hints:
        raise ValueError(f'{fn} 已用其他转录参数生成，请为这批对照指定新输出目录')
    return True

def one(path,out,*,hints=None):
    hints=hints or {}
    out.mkdir(parents=True,exist_ok=True); fn=out/(path.stem+'.json')
    if already_done(fn,hints):return
    setup_provider()
    with sf.SoundFile(path) as f,tempfile.TemporaryDirectory() as tmp:
        rate=f.samplerate; total=f.frames/rate; result=[]; ids=[]
        # Use silence near a boundary for long files and retain each block's origin.
        y=f.read(dtype='float32',always_2d=True).mean(axis=1)
        g=math.gcd(rate,16000);y=resample_poly(y,16000//g,rate//g) if rate!=16000 else y
        at=0
        while at<len(y):
            end=min(at+16000*50,len(y))
            if end<len(y):
                search=y[end-5*16000:end].reshape(-1,320)
                end=end-5*16000+(int(np.argmin(np.mean(search**2,axis=1)))+1)*320
            wav=Path(tmp)/'chunk.wav'; sf.write(wav,y[at:end],16000,subtype='PCM_16')
            response,request_id=recognize_chunk(wav,hints)
            if response.status_code!=200:
                raise RuntimeError(f'ASR {response.status_code}: {response.code}: {response.message}')
            items=response.get_sentence() or []
            if isinstance(items,dict):items=[items]
            for x in items:
                if not x.get('text','').strip():continue
                a,b=x.get('begin_time'),x.get('end_time')
                if a is None or b is None or not 0<=a<b:raise ValueError(f'服务未返回有效句级时间轴，fields={list(x)}')
                result.append(dict(audio_id=path.stem,start_time=at/16000+a/1000,end_time=min(total,at/16000+b/1000),
                    source_text=x['text'],translated_text='',speaker=x.get('speaker_id'),provider_sentence=x,chunk_offset=at/16000))
            ids.append(request_id);at=end
    tmp=fn.with_suffix('.partial')
    data=dict(model=MODEL,request_ids=ids,duration=total,cues=result)
    if hints:data['asr_hints']=hints
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding='utf-8'); tmp.replace(fn)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('output',type=Path);p.add_argument('files',type=Path,nargs='+')
    p.add_argument('--hotword',action='append',default=[]);p.add_argument('--context',default='')
    a=p.parse_args()
    try:hints=hint_options(a.hotword,a.context)
    except ValueError as exc:p.error(str(exc))
    for f in a.files:one(f,a.output,hints=hints)
