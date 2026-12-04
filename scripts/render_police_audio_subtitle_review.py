"""Audio-only black-background caption review of the four fixed gameplay excerpts."""
import argparse
import csv
from functools import lru_cache
import json
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
from PIL import Image,ImageDraw,ImageFont
import soundfile as sf

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'outputs/警情音频-统一匹配库-2026-12-04/验证/YouTube固定片段'
PCM=ROOT/'local/police-unified-matching-20261204'
WORK=ROOT/'local/police-subtitle-listening-20261205'
OUT=(ROOT/'outputs/警用电台-纯字幕听校-2026-12-05').resolve()
WIDTH,HEIGHT=1280,720
HUMAN={'audio_69358000_161587e9','audio_1b76d000_15c5e539'}


def emit(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')


def clock(t,srt=False):
    ms=max(0,round(t*1000));h,ms=divmod(ms,3600000);m,ms=divmod(ms,60000);s,ms=divmod(ms,1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}' if srt else f'{60*h+m:02d}:{s:02d}'


@lru_cache(None)
def font(size):
    name=subprocess.check_output(['fc-match','-f','%{file}','PingFang SC'],text=True)
    return ImageFont.truetype(name,size)


def wrap(text,f,width):
    words=text.split() if ' ' in text else list(text);sep=' ' if ' ' in text else ''
    rows=[];line=''
    for word in words:
        trial=line+(sep if line else '')+word
        if line and f.getlength(trial)>width:rows.append(line);line=word
        else:line=trial
    if line:rows.append(line)
    return rows


def draw(path,stem,t,active):
    image=Image.new('RGB',(WIDTH,HEIGHT),'#080a0e');d=ImageDraw.Draw(image)
    d.text((60,42),f'{stem}   {clock(t)} / 03:00',font=font(26),fill='#bec5cf')
    if active:
        blocks=[]
        for e in active:
            zh=e['translated_text'] or ('已匹配原声，字幕待补' if e['untranscribed'] else '')
            en=e['source_text']
            z=wrap(zh,font(42),WIDTH-140);a=wrap(en,font(30),WIDTH-140)
            h=30+len(z)*58+(16 if a else 0)+len(a)*42
            blocks.append((e,z,a,h))
        total=sum(b[3] for b in blocks)+34*(len(blocks)-1)
        assert total<=HEIGHT-190,(stem,t,total)
        y=max(120,(HEIGHT-total)//2)
        for e,z,a,h in blocks:
            d.text((70,y),f"{clock(e['start'])}–{clock(e['end'])}",font=font(22),fill='#9ca8b8');y+=30
            for row in z:
                x=(WIDTH-d.textlength(row,font=font(42)))/2
                d.text((x,y),row,font=font(42),fill='#ffd68c' if e['untranscribed'] else '#ffffff');y+=58
            if a:y+=16
            for row in a:
                x=(WIDTH-d.textlength(row,font=font(30)))/2
                d.text((x,y),row,font=font(30),fill='#d1d7e0');y+=42
            y+=34
    d.text((60,HEIGHT-57),'听到播报但没有对应字幕时，请记录编号和屏幕时间。',font=font(24),fill='#9ca8b8')
    image.save(path)


def prepare():
    OUT.mkdir(exist_ok=True);WORK.mkdir(exist_ok=True)
    data=json.loads((SOURCE/'独立核查.json').read_text())
    receipt=dict(date='2026-12-05',user_text='一样',judgment='same_source',
        scope='The two audio pairs shown immediately before the user reply',
        events=[{k:e[k] for k in ('stem','audio_id','predicted_origin','original_mix_file','reference_file')}
                for e in data['events'] if e['audio_id'] in HUMAN and e['stem']=='04'])
    assert len(receipt['events'])==2
    emit(SOURCE/'人工确认-2026-12-05.json',receipt);emit(OUT/'人工确认记录.json',receipt)
    # Human judgements remain distinct from the original machine waveform test.
    table=SOURCE/'人工核对表.csv'
    with table.open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f);fields=reader.fieldnames;rows=list(reader)
    for row in rows:
        if row['audio_id'] in HUMAN and row['video']=='04':row['review']='用户人工确认同一原声，2026-12-05'
    with table.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
    sources=[]
    for stem in ('01','02','03','04'):
        es=[]
        for event in data['events']:
            if event['stem']!=stem or not event['locks']:continue
            e=dict(event);good=[c for c in e['checks'].values() if c['verified']]
            start=max(good,key=lambda c:c['abs_correlation'])['origin'] if good else e['predicted_origin']
            e.update(start=round(max(0,start),3),end=round(min(180.,start+e['source_seconds']),3),human_confirmed=e['audio_id'] in HUMAN)
            assert e['end']>e['start'];es.append(e)
        es.sort(key=lambda e:e['start'])
        folder=WORK/stem;folder.mkdir(exist_ok=True)
        edges=sorted({0.,180.,*[float(t) for t in range(1,180)],*[e[k] for e in es for k in ('start','end')]})
        lines=['ffconcat version 1.0'];frames=[]
        for i,(t,end) in enumerate(zip(edges,edges[1:])):
            path=folder/f'{i:04d}.png';active=[e for e in es if e['start']<=t+1e-8<e['end']]
            draw(path,stem,t,active);frames.append(dict(start=t,end=end,file=str(path),active=[e['audio_id'] for e in active]))
            lines.extend([f"file '{path.name}'",'option framerate 1000',f'duration {end-t:.9f}'])
        lines.extend([f"file '{path.name}'",'option framerate 1000']);concat=folder/'frames.ffconcat';concat.write_text('\n'.join(lines)+'\n')
        output=OUT/(stem+'_纯字幕听校.mp4');srt=output.with_suffix('.srt')
        srt.write_text('\n\n'.join(f"{i}\n{clock(e['start'],True)} --> {clock(e['end'],True)}\n"
            +(e['translated_text'] or '已匹配原声，字幕待补')
            +('\n'+e['source_text'] if e['source_text'] else '') for i,e in enumerate(es,1))+'\n')
        sources.append(dict(stem=stem,pcm=str((PCM/('youtube-'+stem+'.wav')).resolve()),output=str(output),srt=str(srt),
            concat=str(concat),seconds=180.,events=es,frames=frames))
    manifest=dict(sources=sources,combined=str(OUT/'01–04_纯字幕听校合集_12分钟.mp4'),
        timing='Confirmed events aligned offline to original-source onset/end; not live confirmation latency; no reading hold to conceal gaps',
        audio='Continuous original decoded 48k stereo; no EQ/denoise/gain/time stretching; AAC 320k encoding for review MP4',
        selection='44 confirmed events only; unlocked candidate events are omitted so missing displayed captions remain visible',
        missing_text='Matched source without verbatim subtitle receives an explicit placeholder, not invented text')
    emit(OUT/'字幕与音轨清单.json',manifest)
    print(json.dumps(dict(prepared=len(sources),confirmed_events=sum(len(s['events']) for s in sources))),flush=True)


def render():
    manifest=json.loads((OUT/'字幕与音轨清单.json').read_text())
    for s in manifest['sources']:
        target=Path(s['output']);partial=target.with_name(target.stem+'.partial.mp4')
        subprocess.run(['ffmpeg','-v','error','-nostdin','-y','-f','concat','-safe','0','-i',s['concat'],
            '-i',s['pcm'],'-map','0:v:0','-map','1:a:0','-vf','fps=25,format=yuv420p',
            '-c:v','libx264','-preset','veryfast','-crf','23','-threads','2','-c:a','aac','-b:a','320k',
            '-t','180','-movflags','+faststart',str(partial)],check=True,timeout=300)
        partial.replace(target);print(json.dumps(dict(rendered=s['stem'],bytes=target.stat().st_size)),flush=True)
    concat=WORK/'videos.ffconcat';concat.write_text('ffconcat version 1.0\n'+''.join(
        f"file '{s['output']}'\nduration 180.000000\n" for s in manifest['sources']))
    target=Path(manifest['combined']);partial=target.with_name(target.stem+'.partial.mp4')
    command=['ffmpeg','-v','error','-nostdin','-y','-f','concat','-safe','0','-i',str(concat)]
    for s in manifest['sources']:command+=['-i',s['pcm']]
    command+=['-filter_complex','[1:a][2:a][3:a][4:a]concat=n=4:v=0:a=1[a]',
        '-map','0:v:0','-map','[a]','-c:v','copy','-c:a','aac','-b:a','320k','-t','720','-movflags','+faststart',str(partial)]
    subprocess.run(command,check=True,timeout=300);partial.replace(target)
    cues=[]
    for j,s in enumerate(manifest['sources']):
        for e in s['events']:cues.append((e['start']+180*j,e['end']+180*j,e))
    target.with_suffix('.srt').write_text('\n\n'.join(f"{i}\n{clock(a,True)} --> {clock(b,True)}\n"
        +f"[{e['stem']}] "+(e['translated_text'] or '已匹配原声，字幕待补')
        +('\n'+e['source_text'] if e['source_text'] else '') for i,(a,b,e) in enumerate(cues,1))+'\n')
    print(json.dumps(dict(combined=str(target),bytes=target.stat().st_size),ensure_ascii=False),flush=True)


def verify():
    m=json.loads((OUT/'字幕与音轨清单.json').read_text());results=[]
    jobs=[(Path(s['output']),180.,[(s,0)]) for s in m['sources']]
    jobs.append((Path(m['combined']),720.,[(s,180*i) for i,s in enumerate(m['sources'])]))
    for path,seconds,parts in jobs:
        probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries',
            'stream=codec_type,codec_name,width,height,sample_rate,channels,nb_frames:format=duration','-of','json',str(path)],text=True))
        video=next(s for s in probe['streams'] if s['codec_type']=='video');audio=next(s for s in probe['streams'] if s['codec_type']=='audio')
        assert (video['width'],video['height'],int(video['nb_frames']))==(WIDTH,HEIGHT,round(seconds*25))
        assert (audio['sample_rate'],audio['channels'])==('48000',2)
        assert abs(float(probe['format']['duration'])-seconds)<.06
        subprocess.run(['ffmpeg','-v','error','-xerror','-i',str(path),'-f','null','-'],check=True,timeout=300)
        comparisons=[]
        for s,offset in parts:
            for t in (5.,65.,125.,175.):
                with sf.SoundFile(s['pcm']) as f:
                    f.seek(round(t*f.samplerate));original=f.read(2*f.samplerate,dtype='float32',always_2d=True)
                raw=subprocess.check_output(['ffmpeg','-v','error','-ss',str(t+offset),'-i',str(path),'-t','2',
                    '-vn','-f','f32le','-acodec','pcm_f32le','-'])
                decoded=np.frombuffer(raw,'<f4').reshape(-1,2);assert decoded.shape==original.shape
                corr=[float(np.corrcoef(original[:,c],decoded[:,c])[0,1]) for c in range(2)]
                gain=[float(np.sqrt(np.mean(decoded[:,c]**2)/np.mean(original[:,c]**2))) for c in range(2)]
                assert min(corr)>.98 and all(.97<g<1.03 for g in gain),(path,t,corr,gain)
                comparisons.append(dict(source=s['stem'],time=t+offset,correlation=corr,rms_ratio=gain))
        results.append(dict(file=str(path),probe=probe,audio_checks=comparisons,full_decode=True))
        print(json.dumps(dict(verified=path.name,seconds=seconds),ensure_ascii=False),flush=True)
    emit(OUT/'交付核验.json',dict(files=results,selection='44 confirmed matches; continuous full 720s audio',
        limitation='Subtitle timing is aligned offline to source occurrence, not actual live response timing'))
    lines=['# 纯字幕听校版','','黑底、中英字幕和完整连续声音，没有游戏画面。各条均为原录像开头3分钟。',
        '','字幕来自本轮已确认的44组匹配，按原声起止位置离线对齐；没有提前补上未确认候选。',
        '没有匹配字幕时仍保留完整声音，方便记录漏检。重叠匹配同时显示，未做阅读延时掩盖下一句。',
        '','04约02:11有一条原声已匹配但台词待补，画面明确提示。先前两条待听校已按用户反馈记录人工确认一致，原波形统计保留。',
        '','声音未做增益、降噪、EQ或速度修改；MP4使用AAC 320k编码，原始解码WAV保持不变。',
        '',f"[播放12分钟合集]({m['combined']})",'', '| 分段 | 片长 | 播放 |','|---|---|---|']
    for s in m['sources']:lines.append(f"| {s['stem']} | 03:00 | [纯字幕听校]({s['output']}) |")
    lines+=['','合集屏幕始终显示原片编号和原片时间。可按“03，01:25，听到播报没有字幕”反馈。']
    (OUT/'开始听校.md').write_text('\n'.join(lines)+'\n')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['prepare','render','verify']);a=p.parse_args()
    globals()[a.action]()
