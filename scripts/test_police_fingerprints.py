"""Replay public gameplay through the radio fingerprint matcher, without ASR.

Outputs are evidence records; a fingerprint ID is not yet a translated cue.
The eight caption-supported intervals are positive checks, not a full gold set.
"""
import argparse
from dataclasses import asdict, replace
import json
from pathlib import Path
import time

import numpy as np
import soundfile as sf

from gamesub.config import Config
from gamesub.fingerprint import Library, mono
from gamesub.police_fingerprint import OpusDecoder, load_asset_reader, fast_analyzer, asset_ids
from gamesub.tracker import Tracker


def replay(lib, y, rate, cfg, label, out):
    lib.cfg = cfg
    tracker = Tracker(cfg)
    records = []
    elapsed = []
    total = len(y)/rate
    warmup = round(cfg.warmup * rate)
    window = round(cfg.window * rate)
    start = time.monotonic()
    with (out / (label+'.jsonl')).open('w') as f:
        for i in range(1, int(np.ceil(total/cfg.interval))+1):
            end = min(len(y), round(i*cfg.interval*rate))
            block = y[max(0,end-window):end]
            if len(block) < warmup:
                continue
            stamp = end/rate
            t = time.perf_counter()
            silent = 20*np.log10(max(1e-12, float(np.sqrt(np.mean(block*block))))) < cfg.silence_db
            evidence = lib.evidence(block, stamp, tracker.expected(stamp), cfg.interval)
            line = tracker.update(evidence, stamp, silent)
            ms = (time.perf_counter()-t)*1000
            elapsed.append(ms)
            r = dict(end_s=stamp, match_ms=round(ms, 3), ambiguous=evidence.ambiguous,
                     discovery=asdict(evidence.discovery) if evidence.discovery else None,
                     state=line.state, locked_id=line.audio_id, locked_position=line.pos,
                     continuation=asdict(evidence.continuation) if evidence.continuation else None)
            f.write(json.dumps(r)+'\n')
            records.append(r)
    return dict(label=label, input_seconds=total, windows=len(records),
                discovery_windows=sum(r['discovery'] is not None for r in records),
                locked_windows=sum(r['locked_id'] is not None for r in records),
                ambiguous_windows=sum(r['ambiguous'] for r in records),
                unique_discovery_ids=sorted({r['discovery']['audio_id'] for r in records if r['discovery']}),
                unique_locked_ids=sorted({r['locked_id'] for r in records if r['locked_id']}),
                match_ms_p50=float(np.median(elapsed)) if elapsed else None,
                match_ms_p95=float(np.quantile(elapsed,.95)) if elapsed else None,
                wall_seconds=time.monotonic()-start), records


def control_record(lib, pcm, rate, asset, group, cfg, out):
    n = lib.db.execute('SELECT n FROM aliases WHERE id=?',(asset,)).fetchone()[0]
    canonical = lib.tracks[n][0]
    y = mono(pcm.astype(np.float32)/32768,rate,cfg.rate)
    delay = .371  # unknown capture/frame boundary
    y = np.pad(y,(round(delay*cfg.rate),round(.8*cfg.rate)))
    summary, records = replay(lib,y,cfg.rate,cfg,asset,out)
    def correct(r):
        m = r['discovery']
        return m and m['audio_id']==canonical and abs(m['offset_seconds']-(r['end_s']-delay))<=.15
    first = next((r for r in records if correct(r)),None)
    lock = next((r for r in records if r['locked_id']==canonical
                 and abs(r['locked_position']-(r['end_s']-delay))<=.15),None)
    wrong = sorted({r['discovery']['audio_id'] for r in records if r['discovery'] and r['discovery']['audio_id']!=canonical})
    return dict(asset_id=asset,canonical_id=canonical,duration=len(pcm)/rate,
                voice_group=group,first_correct_s=first['end_s']-delay if first else None,
                first_lock_s=lock['end_s']-delay if lock else None,
                wrong_position_windows=sum(bool(r['discovery'] and r['discovery']['audio_id']==canonical
                    and abs(r['discovery']['offset_seconds']-(r['end_s']-delay))>.15) for r in records),
                wrong_discovery_ids=wrong,**summary)


def controls(lib, assets, manifest, cfg, out, extra=None, per_bank=3):
    reader = load_asset_reader(assets)
    decoder = OpusDecoder()
    rows = []
    for bi in (0,128,256,511,512,640,768,1023):
        b = manifest['banks'][bi]
        entries = reader.streams((assets/b['file']).read_bytes())
        names = asset_ids(b['offset_hex'], [e[0] for e in entries])
        for idx in np.linspace(0,len(entries)-1,per_bank,dtype=int):
            e = entries[idx]
            asset = names[idx]
            row = control_record(lib,decoder.decode(e),e[2],asset,b['group'],cfg,out)
            row['sample_set'] = 'spread_across_eight_banks'
            rows.append(row)
    if extra:
        for sample in json.loads(extra.read_text()):
            pcm, rate = sf.read(sample['wav_file'],dtype='int16')
            row = control_record(lib,pcm,rate,sample['asset_id'],sample['voice_group'],cfg,out)
            row['sample_set'] = 'sixteen_shortest_assets'
            rows.append(row)
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--library',type=Path,required=True)
    p.add_argument('--assets',type=Path,required=True)
    p.add_argument('--media',type=Path,required=True)
    p.add_argument('--cases',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--mode',choices=['radio','short'],default='radio')
    p.add_argument('--max-postings',type=int,default=240)
    p.add_argument('--only',nargs='*')
    p.add_argument('--skip-controls',action='store_true')
    p.add_argument('--controls-only',action='store_true')
    p.add_argument('--extra-controls',type=Path)
    a = p.parse_args()
    cfg = Config() if a.mode=='radio' else replace(Config(),window=1.8,interval=.25,warmup=.5,fresh=.4)
    cfg = replace(cfg,max_postings=a.max_postings)
    a.out.mkdir(parents=True,exist_ok=True)
    cfg.save(a.out/'config.json')
    lib = Library(a.library,cfg,readonly=True)
    # Same hashes, accelerated loops only; runtime matcher is unmodified.
    lib.an = fast_analyzer(cfg.density)
    lib.overlap_an = fast_analyzer(cfg.overlap_density)
    (a.out/'input.json').write_text(json.dumps(dict(library=str(a.library),assets=str(a.assets),mode=a.mode,
        method='Existing radio Library.evidence + Tracker, waveform fingerprints only; no ASR',
        tracks=len(lib.tracks)),indent=2))
    cases = json.loads(a.cases.read_text())
    labels = a.only or ['P01','P02','P03','P04','P05','P06','P07','P08',
                         'five-star','hideout','gunshop','escape','scanner']
    if a.controls_only:
        labels = []
    summaries = []
    for label in labels:
        y,rate = sf.read(a.media/(label+'.wav'),dtype='float32',always_2d=True)
        y = mono(y,rate,cfg.rate)
        summary, records = replay(lib,y,cfg.rate,cfg,label,a.out)
        case = next((c for c in cases if c['case_id']==label),None)
        if case:
            begin = case['reference_start_s']-case['clip_start_s']
            end = case['reference_end_s']-case['clip_start_s']
            relevant = [r for r in records if begin<=r['end_s']<=end+cfg.fresh]
            summary['reference'] = case
            summary['reference_discovery_windows'] = sum(r['discovery'] is not None for r in relevant)
            summary['reference_locked_windows'] = sum(r['locked_id'] is not None for r in relevant)
            first = next((r for r in relevant if r['discovery']),None)
            summary['first_detection_after_reference_s'] = first['end_s']-begin if first else None
        summaries.append(summary)
        (a.out/'replay-summary.json').write_text(json.dumps(summaries,indent=2,ensure_ascii=False)+'\n')
        print(json.dumps(summary,ensure_ascii=False),flush=True)
    if not a.skip_controls:
        c = controls(lib,a.assets,json.loads((a.assets/'原始音频包索引.json').read_text()),cfg,a.out,a.extra_controls)
        (a.out/'control-summary.json').write_text(json.dumps(c,indent=2)+'\n')
        print(json.dumps(dict(controls=len(c),correct_discoveries=sum(r['first_correct_s'] is not None for r in c),
                              correct_locks=sum(r['first_lock_s'] is not None for r in c),
                              controls_with_wrong_discovery=sum(bool(r['wrong_discovery_ids']) for r in c))),flush=True)
    lib.db.close()


if __name__=='__main__':
    main()
