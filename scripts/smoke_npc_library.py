"""Replay assembled NPC group audio through the unchanged radio Engine/Display."""
import argparse
import json
from pathlib import Path

import numpy as np
import soundfile as sf

from gamesub.config import Config
from gamesub.fingerprint import Library, mono
from gamesub.live import Display, Engine


def clip_at_capture_end(clips, end_time, rate):
    # The timestamp is exclusive. Label the last captured sample interval,
    # rather than the next, not-yet-captured sample at an exact clip boundary.
    reference = end_time - .5 / rate
    return next((clip for clip in clips if clip[0] <= reference < clip[1]), None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--config', type=Path, default=Path('engine.json'))
    args = parser.parse_args()
    cfg = Config.load(args.config)
    lib = Library(args.db, cfg, readonly=True)
    cases = [('G0425', 45), ('G0001', 35), ('D0001', 54), ('S0001', 30), ('Q00002', 30), ('R00001', 30)]
    results, detail = [], []
    for gid, maximum in cases:
        category, duration = lib.db.execute('SELECT category,duration FROM npc_group WHERE id=?', (gid,)).fetchone()
        audio_path = args.source / 'groups' / category / gid / '合并音频.opus'
        with sf.SoundFile(audio_path) as audio:
            pcm = audio.read(min(audio.frames, round(maximum * audio.samplerate)), dtype='float32', always_2d=True)
            rate = audio.samplerate
        clips = lib.db.execute('''SELECT p.a,p.b,p.n,coalesce(alias.canonical_n,p.n)
            FROM npc_group_clip p LEFT JOIN npc_audio_alias alias ON alias.n=p.n
            WHERE p.group_id=? ORDER BY p.position''', (gid,)).fetchall()
        display = Display()
        engine = Engine(lib, display)
        ticks, active, caption_ticks, correct, wrong, elapsed_ms = 0, 0, 0, 0, 0, []
        for tick in range(1, int(np.ceil(len(pcm) / (cfg.interval * rate))) + 1):
            end = min(len(pcm), round(tick * cfg.interval * rate))
            begin = max(0, end - round(cfg.window * rate))
            if end - begin < round(cfg.warmup * rate):
                continue
            seconds = end / rate
            stamp = 1000 + seconds
            engine.step(mono(pcm[begin:end], rate, cfg.rate), stamp)
            snapshot = display.snapshot(now=stamp)
            expected = clip_at_capture_end(clips, seconds, rate)
            ticks += 1
            elapsed_ms.append(snapshot['match_ms'])
            if snapshot['audio_id']:
                active += 1
            if snapshot['source_text'] or snapshot['translated_text']:
                caption_ticks += 1
                expected_id = lib.tracks[expected[3]][0] if expected else None
                position = seconds - expected[0] if expected else None
                valid = bool(expected and snapshot['audio_id'] == expected_id and abs(snapshot['offset_seconds'] - position) <= .15)
                n = lib.by_id[snapshot['audio_id']]
                actual_position = display.line.pos + stamp - display.line.stamp
                # Check the actual displayed text against the selected, clip-local cue.
                cue = lib.db.execute('''SELECT src,zh FROM cue WHERE n=? AND a<=? AND b>?
                    ORDER BY a DESC LIMIT 1''', (n, actual_position, actual_position)).fetchone()
                valid = valid and bool(cue and tuple(cue) == (snapshot['source_text'], snapshot['translated_text']))
                valid = valid and snapshot['speaker'] is None and not snapshot['translated_text'].startswith(('[A] ', '[B] '))
                correct += int(valid)
                wrong += int(not valid)
                detail.append(dict(group_id=gid, group_seconds=seconds, expected_audio_id=expected_id,
                                   correct=valid, display=snapshot))
        row = dict(group_id=gid, category=category, tested_seconds=len(pcm) / rate, ticks=ticks,
                   active_id_ticks=active, caption_ticks=caption_ticks, correct_caption_ticks=correct,
                   wrong_caption_ticks=wrong, match_ms_p50=round(float(np.median(elapsed_ms)), 1) if elapsed_ms else 0,
                   match_ms_p95=round(float(np.percentile(elapsed_ms, 95)), 1) if elapsed_ms else 0)
        results.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    lib.db.close()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    details_path = args.out.with_name('continuous-replay-details.jsonl')
    details_path.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in detail))
    long_cases_pass = all(row['correct_caption_ticks'] > 0 for row in results if row['group_id'] in ['G0425', 'D0001'])
    receipt = dict(complete=long_cases_pass and sum(row['wrong_caption_ticks'] for row in results) == 0,
                   stock_engine_and_display=True, lossy_assembled_opus=True,
                   physical_game_capture=False, cases=results,
                   correct_caption_ticks=sum(row['correct_caption_ticks'] for row in results),
                   wrong_caption_ticks=sum(row['wrong_caption_ticks'] for row in results))
    args.out.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n')
    assert long_cases_pass
    assert receipt['wrong_caption_ticks'] == 0, 'Unexpected displayed source or timeline; inspect replay details'
    print(json.dumps({'complete': True, 'receipt': str(args.out)}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
