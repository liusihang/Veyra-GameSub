"""Full gunshop replay with current stereo fingerprints and police reading hold."""
import argparse
from dataclasses import asdict
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

import numpy as np
import soundfile as sf

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from gamesub.config import Config
from gamesub.compact_postings import CompactPostings
from gamesub.fingerprint import Match,mono
from gamesub.live import Display,Engine
from gamesub.multi import AudioWindow,channel_presentation
from gamesub.target_fingerprint import TargetLibrary,TargetOptions,AssetReferences
from gamesub.tracker import Timeline
import render_police_gameplay_review as renderer
from verify_police_stereo_gameplay import check
from test_police_stereo_gameplay import native_windows

REVIEW=ROOT/'outputs/警用电台-正常游玩录像验收-2026-12-04/人工校正'
REQUESTED=REVIEW/'字幕审查版/02_枪械店抢劫_字幕审查版.mp4'
CLEAN=REVIEW/'02_枪械店抢劫_全片.mp4'
OUT=REVIEW/'字幕审查版/新算法-02枪械店抢劫-2026-12-04'
WORK=ROOT/'local/police-gunshop-rerun-20261204'
LIBWORK=ROOT/'local/police-stereo-20261204'
PROTOCOL=ROOT/'outputs/警用电台-双声道增强验收-2026-12-04/protocol.hint.json'


def emit(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')


def audio_hash(path):
    return subprocess.check_output(['ffmpeg','-v','error','-i',str(path),'-map','0:a:0',
        '-c:a','copy','-f','hash','-hash','sha256','-'],text=True).strip()


def configuration():
    p=json.loads(PROTOCOL.read_text())
    return Config(**p['config']),TargetOptions(**p['options'])


def match():
    OUT.mkdir(parents=True,exist_ok=True);WORK.mkdir(exist_ok=True)
    target=OUT/'逐窗匹配.jsonl'
    if target.exists():raise FileExistsError(target)
    packet_hash=audio_hash(REQUESTED);assert packet_hash==audio_hash(CLEAN)
    pcm=WORK/'gunshop-48k-stereo.wav'
    subprocess.run(['ffmpeg','-v','error','-nostdin','-n','-i',str(CLEAN),'-vn',
        '-ar','48000','-ac','2','-c:a','pcm_f32le',str(pcm)],check=True)
    cfg,options=configuration();library=LIBWORK/'library.sqlite'
    lib=TargetLibrary(library,cfg,options=options,
        posting_index=CompactPostings(ROOT/'local/police-target-fingerprint-20261204/compact',library,cfg))
    lib.references=AssetReferences(lib.db,ROOT/'outputs/警用电台-原声资产-2026-12-03',cfg.rate,LIBWORK/'reference-cache')
    lib.audio_channel_mask=3
    dummy=np.random.default_rng(29).normal(0,.01,2*cfg.rate).astype('float32')
    lib.raw(dummy);lib.target(dummy);lib.evidence(dummy,0.)
    display=Display();engine=Engine(lib,display);ms=[];next_status=0
    emit(OUT/'本次协议.json',dict(requested=str(REQUESTED.resolve()),clean_input=str(CLEAN.resolve()),
        audio_packet_sha256=packet_hash,config=asdict(cfg),options=asdict(options),library_tracks=len(lib.tracks),
        scope='Complete original soundtrack, no EQ/denoise/separation; native 48k stereo; fixed sample grid',
        presentation='Offline confirmed-window timeline plus reading hold; not a real-time end-to-end latency demonstration',
        code={f:hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in
              ['gamesub/target_fingerprint.py','gamesub/live.py','gamesub/tracker.py','gamesub/veyra_worker.py','gamesub/multi.py']}))
    try:
        with target.open('w') as f:
            for end,y in native_windows(pcm,cfg):
                if abs(end/cfg.interval-round(end/cfg.interval))>1e-6:continue
                started=time.perf_counter();window=AudioWindow(y,48000,end,3);lib.query_cache=window
                try:found=engine.step(window.pcm(cfg,multichannel=True),end)
                finally:lib.query_cache=None
                elapsed=(time.perf_counter()-started)*1000;ms.append(elapsed)
                row=dict(end_s=end,ms=elapsed,discovery=asdict(found) if found else None,
                    line=asdict(display.line),title=display.title,duration=display.duration,
                    source_kind=display.source_kind,selected_view=lib.last_diagnostics.get('selected_view'),
                    candidates=lib.last_diagnostics.get('candidates',[]))
                f.write(json.dumps(row)+'\n');f.flush()
                if end>=next_status:
                    next_status=end+120
                    print(json.dumps(dict(seconds=end,queries=len(ms)),ensure_ascii=False),flush=True)
        emit(OUT/'计算统计.json',dict(queries=len(ms),mean_ms=float(np.mean(ms)),p95_ms=float(np.percentile(ms,95)),
            over_500ms=sum(t>500 for t in ms),decoded_seconds=sf.info(pcm).duration))
    finally:lib.close()


def prepare():
    rows=[json.loads(s) for s in (OUT/'逐窗匹配.jsonl').read_text().splitlines()]
    cfg,_=configuration();events=[]
    for r in rows:
        m=r['discovery']
        if not m:continue
        origin=r['end_s']-m['offset_seconds']
        e=next((e for e in events if e['audio_id']==m['audio_id'] and abs(np.median(e['origins'])-origin)<.18),None)
        if e is None:
            e=dict(audio_id=m['audio_id'],origins=[],discoveries=[],locks=[]);events.append(e)
        e['origins'].append(origin);e['discoveries'].append(r['end_s'])
    for r in rows:
        line=r['line'];m=line['match']
        if line['state']!='LOCKED' or not m or abs(m['capture_timestamp']-r['end_s'])>1e-6:continue
        origin=r['end_s']-line['pos']
        e=next((e for e in events if e['audio_id']==line['audio_id'] and abs(np.median(e['origins'])-origin)<.18),None)
        if e:e['locks'].append(r['end_s'])
    wanted={e['audio_id'] for e in events};texts={}
    with renderer.TEXT.open(encoding='utf-8-sig',newline='') as f:
        for text in csv.DictReader(f):
            if text['asset_id'] in wanted:texts[text['asset_id']]=text
    library=LIBWORK/'library.sqlite'
    import sqlite3
    db=sqlite3.connect(library.resolve().as_uri()+'?mode=ro',uri=True)
    refs=AssetReferences(db,ROOT/'outputs/警用电台-原声资产-2026-12-03',cfg.rate,LIBWORK/'independent-reference-cache')
    pcm=WORK/'gunshop-48k-stereo.wav';duration=sf.info(pcm).duration
    for e in events:
        e['predicted_origin']=float(np.median(e.pop('origins')))
        reference=refs(e['audio_id']);e['source_seconds']=len(reference)/cfg.rate
        begin=max(0,e['predicted_origin']-.75)
        with sf.SoundFile(pcm) as f:
            first=round(begin*f.samplerate);f.seek(first);begin=first/f.samplerate
            raw=f.read(round((e['source_seconds']+1.5)*f.samplerate),dtype='float32',always_2d=True);rate=f.samplerate
        stereo=np.column_stack([mono(raw[:,c],rate,cfg.rate) for c in range(2)])
        e['checks']={n:check(q,reference,e['predicted_origin'],begin,cfg.rate) for n,q in
            [('mid',stereo.mean(axis=1)),('left',stereo[:,0]),('right',stereo[:,1])]}
        good=[v for v in e['checks'].values() if v['verified']];e['verified']=bool(good)
        e['start']=max(0,max(good,key=lambda v:v['abs_correlation'])['origin'] if good else e['predicted_origin'])
        e['end']=min(duration,e['start']+e['source_seconds'])
        e.update({k:texts.get(e['audio_id'],{}).get(k,'') for k in ['canonical_en','zh']})
        e['has_text']=bool(e['canonical_en'] or e['zh'])
    db.close();events.sort(key=lambda e:e['start'])
    for i,e in enumerate(events,1):e['event_id']=f'N{i:03}'
    old=next(m for m in json.loads((REVIEW/'字幕审查版/字幕清单.json').read_text())['sources'] if m['stem']=='gunshop')['events']
    for e in events:
        e['old_event_ids']=[o['event_id'] for o in old if o['audio_id']==e['audio_id'] and abs(o['start']-e['start'])<.3]
    # Reconstruct the actual confirmed Tracker timeline only after retrieval.
    # Subtitle strings never enter the candidate matcher.
    presenter=channel_presentation(cfg);display=Display();segments=[];current=None;j=0
    for tick in range(int(np.ceil(duration*20))+1):
        now=min(duration,tick/20)
        while j<len(rows) and rows[j]['end_s']<=now+1e-8:
            r=rows[j];line=dict(r['line']);m=line.pop('match')
            display.line=Timeline(**line,match=Match(**m) if m else None)
            display.duration=r['duration'];display.title=r['title'];display.source_kind=r['source_kind']
            text=texts.get(line['audio_id'],{})
            display.cues=[(0,display.duration,text.get('canonical_en',''),text.get('zh',''),'Central dispatch')] if text else []
            j+=1
        presenter.publish(display,round(now*1e6));caption=presenter.caption
        key=caption.get('presentation_id') if caption else None
        if key!=current:
            if current is not None:segments[-1]['end']=now
            current=key
            if caption:
                origin=caption['playout_us']/1e6-caption['matched_offset_seconds']
                e=min((e for e in events if e['audio_id']==caption['audio_id']),key=lambda e:abs(e['predicted_origin']-origin))
                segments.append(dict(e,start=now,end=duration,backend_label='逐声道·确认显示'))
    # Full-source candidate view is separate from what Tracker displayed.
    candidates=[dict(e,backend_label='逐声道·已锁定' if e['locks'] else '逐声道·仅候选') for e in events]
    payload=dict(events=events,confirmed_segments=segments,candidate_segments=candidates,
        subtitle_source=str(renderer.TEXT),duration=duration,
        old_review_comparison=dict(old_events=len(old),note='Old review merged baseline and old-enhanced candidates, including unlocked results; not equivalent to confirmed display count',
            retained_old_event_ids=sorted({o for e in events for o in e['old_event_ids']}),
            missing_old_event_ids=[o['event_id'] for o in old if not any(o['event_id'] in e['old_event_ids'] for e in events)]),
        counts=dict(candidates=len(events),verified=sum(e['verified'] for e in events),
            locked=sum(bool(e['locks']) for e in events),verified_locked=sum(e['verified'] and bool(e['locks']) for e in events),
            unmapped=sum(not e['has_text'] for e in events)))
    emit(OUT/'新算法匹配清单.json',payload)
    create_cards(payload)


def create_cards(payload):
    from PIL import Image,ImageDraw
    manifest=[]
    for mode,segments,label in [('confirmed',payload['confirmed_segments'],'确认显示'),('candidates',payload['candidate_segments'],'全部候选')]:
        folder=OUT/('cards-'+mode);folder.mkdir(exist_ok=True)
        blank=folder/'blank.png';image=Image.new('RGB',(640,200),'#101820');draw=ImageDraw.Draw(image)
        draw.text((18,20),'新算法 · 逐声道增强 · '+label,font=renderer.font(21),fill='#dce7ef')
        draw.text((18,65),'当前无确认字幕' if mode=='confirmed' else '当前无检索候选',font=renderer.font(19),fill='#9aabb9')
        draw.text((18,110),'离线确认窗回放，包含阅读保留；不表示实机端到端延迟。' if mode=='confirmed' else '源音频位置离线对齐；仅候选不代表自动显示。',font=renderer.font(16),fill='#9aabb9')
        image.save(blank)
        # Independent candidate ranges can overlap; use latest source onset in
        # the video and retain all overlapping rows in the table/JSON.
        points=sorted({0.,payload['duration'],*[e[k] for e in segments for k in ['start','end']]})
        transitions=[];last=None
        for t in points[:-1]:
            active=[e for e in segments if e['start']<=t<e['end']]
            e=max(active,key=lambda e:e['start']) if active else None
            identity=(e['event_id'],e['start']) if e else None
            if transitions and identity==last:continue
            last=identity;card=blank
            if e:
                card=folder/f"{e['event_id']}-{round(t*1000)}.png"
                text=dict(e)
                if not e['has_text']:text.update(zh='原声已匹配，现有字幕库暂无台词。',canonical_en=e['audio_id'])
                renderer.card(card,text)
            transitions.append((t,card))
        lines=['ffconcat version 1.0']
        for i,(t,card) in enumerate(transitions):
            end=transitions[i+1][0] if i+1<len(transitions) else payload['duration']
            lines += [f"file '{card.name}'",'option framerate 1000',f'duration {end-t:.6f}']
        lines += [f"file '{transitions[-1][1].name}'",'option framerate 1000']
        concat=folder/'cards.ffconcat';concat.write_text('\n'.join(lines)+'\n')
        name='02_枪械店抢劫_新算法_'+label+'审查版'
        srt=OUT/(name+'.srt')
        srt.write_text('\n\n'.join(f"{i}\n{renderer.clock(e['start'],True)} --> {renderer.clock(e['end'],True)}\n"
            f"[{e['event_id']} · {'波形核实' if e['verified'] else '待核实'} · {e['backend_label']}]\n{e['zh']}\n{e['canonical_en']}" for i,e in enumerate(segments,1))+'\n')
        manifest.append(dict(stem=mode,input=str(CLEAN.resolve()),output=str((OUT/(name+'.mp4')).resolve()),
            cards=str(concat.resolve()),srt=str(srt.resolve()),events=segments,duration=payload['duration']))
    emit(OUT/'字幕清单.json',dict(sources=manifest))
    md=['# 02 枪械店抢劫：新算法人工核对表','','全片原始双声道，当前逐声道增强；未进行EQ、降噪或分离。确认显示版按确认窗出现并延时消失，全部候选版按源音频位置对齐。','',
        '| 编号 | 原声位置 | 首次确认 | 波形复核 | 旧版编号 | 中文 | 英文 | 人工修正 |','|---|---|---|---|---|---|---|---|']
    for e in payload['events']:
        md.append(f"| {e['event_id']} | {renderer.clock(e['start'])}—{renderer.clock(e['end'])} | {renderer.clock(e['locks'][0]) if e['locks'] else '未锁定'} | {'核实' if e['verified'] else '待核实'} | {','.join(e['old_event_ids']) or '新增'} | {e['zh'].replace('|','/')} | {e['canonical_en'].replace('|','/')} | |")
    (OUT/'新算法人工核对表.md').write_text('\n'.join(md)+'\n')
    print(json.dumps(payload['counts'],ensure_ascii=False),flush=True)


def verify():
    from PIL import Image
    payload=json.loads((OUT/'新算法匹配清单.json').read_text())
    manifest=json.loads((OUT/'字幕清单.json').read_text());protocol=json.loads((OUT/'本次协议.json').read_text())
    results=[];previews=[]
    for m in manifest['sources']:
        video=Path(m['output'])
        probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries',
            'stream=codec_type,width,height,start_time,duration:format=duration','-of','json',str(video)],text=True))
        v=next(s for s in probe['streams'] if s['codec_type']=='video')
        a=next(s for s in probe['streams'] if s['codec_type']=='audio')
        assert (v['width'],v['height'])==(640,560)
        assert abs(float(probe['format']['duration'])-payload['duration'])<.08
        assert abs(float(a['duration'])-payload['duration'])<.002
        assert audio_hash(video)==protocol['audio_packet_sha256']
        # Decode every output frame to catch truncation/corrupt packets.
        decoded=subprocess.run(['ffmpeg','-v','error','-nostdin','-i',str(video),
            '-fps_mode:v','passthrough','-enc_time_base:v','demux','-f','null','-'],
            check=True,capture_output=True,text=True)
        if decoded.stderr.strip():raise RuntimeError(decoded.stderr)
        stamps=subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0',
            '-show_entries','packet=dts','-of','csv=p=0',str(video)],text=True)
        dts=[int(s.split(',')[0]) for s in stamps.splitlines() if s.strip() and s.split(',')[0]!='N/A']
        assert all(b>a for a,b in zip(dts,dts[1:]))
        es=m['events'];samples=[es[0],next((e for e in es if not e['verified']),es[-1])]
        for i,e in enumerate(samples):
            t=e['start']+min(.6,(e['end']-e['start'])/2)
            p=OUT/f"画面核对-{m['stem']}-{i+1}.png"
            subprocess.run(['ffmpeg','-v','error','-nostdin','-y','-ss',str(t),'-i',str(video),'-frames:v','1',str(p)],check=True)
            previews.append(p)
        results.append(dict(file=str(video),size=video.stat().st_size,duration=float(probe['format']['duration']),
            audio_unchanged=True,full_decode_passed=True,monotonic_video_dts=True,
            video_packets=len(dts),subtitle_segments=len(es)))
    sheet=Image.new('RGB',(1280,1120),'#101820')
    for i,p in enumerate(previews):
        with Image.open(p) as im:sheet.paste(im,(i%2*640,i//2*560))
    sheet.save(OUT/'新算法画面核对.jpg',quality=92)
    emit(OUT/'交付核验.json',dict(videos=results,counts=payload['counts'],
        audio_packet_sha256=protocol['audio_packet_sha256'],scope=protocol['presentation']))
    print(json.dumps(dict(verified=True,videos=results,counts=payload['counts']),ensure_ascii=False),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['match','prepare','render','verify'])
    p.add_argument('--stem',choices=['confirmed','candidates'])
    args=p.parse_args()
    if args.action=='match':match()
    elif args.action=='prepare':prepare()
    elif args.action=='render':renderer.OUT=OUT;renderer.render(args.stem)
    else:verify()
