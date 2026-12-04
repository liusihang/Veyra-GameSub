"""Verify both NPC modes complete a known reply when its observations vanish."""
import argparse
import json
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch

import numpy as np
import soundfile as sf


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('database','subtitles','catalog','groups','audio','out'):
        p.add_argument('--'+key,type=Path,required=True)
    p.add_argument('--runtime',type=Path)
    p.add_argument('--npc-mode',choices=('precision','completion'),default='precision')
    a=p.parse_args()
    sys.path.insert(0,str(a.runtime.resolve() if a.runtime else Path(__file__).resolve().parents[1]))
    from gamesub.config import Config
    from gamesub.resources import Resource
    from gamesub.conversation import ConversationEngine, text_key
    if a.npc_mode == 'completion':
        from gamesub.conversation_completion import ConversationEngine
    from gamesub.fingerprint import Evidence,mono
    from gamesub.live import Display
    from gamesub.multi import Channel
    resource=Resource('npc',a.database.resolve(),Config(),subtitles=a.subtitles.resolve(),conversations=a.catalog.resolve())
    lib=resource.open()
    try:
        eligible=[]
        for line in a.groups.open():
            group=json.loads(line)
            if group['kind']!='structured_pairing_example' or len(group['clip_texts'])!=8:
                continue
            clips=group['clip_texts']
            for position in (3,5):
                before,reply,following=clips[position-1:position+2]
                duration=lambda c:lib.tracks[lib.by_id[c['audio_id']]][2]
                if (3.2<=duration(before) and .7<=duration(reply)<=3.8 and duration(following)>=3 and
                    duration(clips[1])>=1.2 and lib.cues(clips[1]['audio_id']) and lib.cues(reply['audio_id'])):
                    eligible.append((group,position))
        if not eligible:
            raise ValueError('No real grouped short-response test case')
        group,masked=eligible[0]
        blocks=[];segments=[];cursor=0
        for index,clip in enumerate(group['clip_texts']):
            aid=clip['audio_id'];wave,rate=sf.read(a.audio/(aid+'.opus'),dtype='float32',always_2d=True)
            samples=mono(wave,rate,lib.cfg.rate)
            start=cursor/lib.cfg.rate
            blocks.append(samples);cursor+=len(samples)
            segments.append(dict(audio_id=aid,context=clip['original_name'],start=start,end=cursor/lib.cfg.rate))
            # A variable observed gap deliberately differs from the old group splice.
            gap=round((.65 if index==masked-1 else .2)*lib.cfg.rate)
            blocks.append(np.zeros(gap,'float32'));cursor+=gap
        pcm=np.concatenate(blocks)
        target=segments[masked];after=segments[masked+1]
        display=Display();engine=ConversationEngine(lib,display)
        # Exercise the same caption presenter used by the threaded VASR channel,
        # including the embedded runtime's cue-end hold and replay revisions.
        channel=Channel.__new__(Channel)
        channel.resource=resource;channel.cv=threading.Condition()
        channel.published=display;channel.presentation=None;channel.presentation_token=None
        original_global,original_local=lib.evidence,engine.scoped.match
        masked_calls={'global':0,'context':0}
        def blocked(end):return target['start']<=end-100<=target['end']+.1
        def global_match(y,end,*args):
            if blocked(end):masked_calls['global']+=1;return Evidence()
            return original_global(y,end,*args)
        def local_match(y,end,ids):
            if blocked(end):masked_calls['context']+=1;return None
            return original_local(y,end,ids)
        trace=[];started=time.monotonic()
        with patch.object(lib,'evidence',side_effect=global_match),patch.object(engine.scoped,'match',side_effect=local_match):
            for elapsed in np.arange(lib.cfg.warmup,len(pcm)/lib.cfg.rate,lib.cfg.interval):
                stop=round(elapsed*lib.cfg.rate)
                window=pcm[max(0,stop-round(lib.cfg.window*lib.cfg.rate)):stop]
                engine.step(window,100+elapsed)
                snapshot=display.snapshot(100+elapsed)
                published=channel.caption(100+elapsed,0.)
                if published:
                    assert published['valid_until_us']>round((100+elapsed)*1e6)
                    assert not published['translated_text'].startswith(('[A]', '[B]', '[C]', '[D]'))
                trace.append(dict(time=round(float(elapsed),3),mode=display.conversation['mode'],
                                  audio_id=snapshot['audio_id'],text=snapshot['translated_text'],
                                  published_text=published['translated_text'] if published else '',
                                  published_audio_id=published['audio_id'] if published else '',
                                  anchor=display.conversation['anchor_audio_id'],work_ms=display.work_ms))
        missing=[r for r in trace if target['start']<=r['time']<target['end']]
        expected={cue[3] for cue in lib.cues(target['audio_id'])}
        completed=[r for r in missing if r['mode']=='predicted' and text_key(r['published_text']) in {text_key(t) for t in expected}]
        assert completed, ('Known audible reply was not completed',target,missing)
        canonical=lambda aid:lib.conversations.clips[aid]['acoustic_id']
        resync=[r for r in trace if after['start']<=r['time']<after['end'] and r['mode'] in ('matched','context') and
                r['anchor'] and canonical(r['anchor'])==canonical(after['audio_id'])]
        assert resync, ('No subsequent real-audio resync',after,trace)
        assert any(r['published_audio_id']==r['audio_id'] and r['published_text']==r['text'] for r in resync), ('Presenter did not publish resynchronized real caption',resync)
        engine.reset();assert not display.snapshot(100+len(pcm)/lib.cfg.rate)['translated_text']
        assert channel.caption(100+len(pcm)/lib.cfg.rate,0.) is None
        a.out.parent.mkdir(parents=True,exist_ok=True)
        a.out.with_suffix('.partial.json').write_text(json.dumps(dict(group=group['analysis_id'],segments=segments,trace=trace),ensure_ascii=False,indent=2)+'\n')
        # Reuse the same real first utterance; suppress observations for a short
        # interval inside it while preserving its actual PCM and caption clock.
        first=segments[0]
        first_anchors=[r for r in trace if r['time']<first['end']-engine.state.coast-1. and r['mode'] in ('matched','context') and r['text']]
        assert first_anchors, ('No initial caption anchor',first,trace[:12])
        cut_start=first_anchors[0]['time']+.5
        cut=(cut_start,cut_start+engine.state.coast+.5)
        display2=Display();engine2=ConversationEngine(lib,display2)
        local2=engine2.scoped.match
        def global_gap(y,end,*args):return Evidence() if cut[0]<=end-200<=cut[1] else original_global(y,end,*args)
        def local_gap(y,end,ids):return None if cut[0]<=end-200<=cut[1] else local2(y,end,ids)
        coast=[]
        with patch.object(lib,'evidence',side_effect=global_gap),patch.object(engine2.scoped,'match',side_effect=local_gap):
            for elapsed in np.arange(1.5,min(first['end'],cut[1]+1.),.5):
                stop=round(elapsed*lib.cfg.rate);engine2.step(pcm[max(0,stop-round(2.35*lib.cfg.rate)):stop],200+elapsed)
                if cut[0]<=elapsed<=cut[1]:
                    coast.append(dict(time=float(elapsed),mode=display2.conversation['mode'],text=display2.snapshot(200+elapsed)['translated_text']))
        assert any(r['mode']=='coast' and r['text'] for r in coast), coast
        assert any(not r['text'] for r in coast), ('Coast exceeded its bounded continuation',coast)
        result=dict(complete=True,group=group['analysis_id'],controlled_replay=True,caption_presentation=True,
                    masked_slot=masked+1,target=target,expected_translations=sorted(expected),
                    npc_mode=a.npc_mode,masked_queries=masked_calls,missing_reply_completed=True,prediction_frames=completed,
                    next_real_anchor=resync[0],same_clip_missing_observations=coast,
                    statistics=engine.statistics,elapsed_seconds=time.monotonic()-started,
                    work_ms_p95=float(np.percentile([r['work_ms'] for r in trace],95)),
                    segments=segments,trace=trace)
        a.out.parent.mkdir(parents=True,exist_ok=True)
        a.out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps({k:v for k,v in result.items() if k not in ('trace','segments')},ensure_ascii=False,indent=2))
    finally:lib.close()


if __name__=='__main__':main()
