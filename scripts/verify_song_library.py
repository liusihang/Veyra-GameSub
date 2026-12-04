"""Exercise every music recording at three positions with the runtime matcher."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict
import json
from pathlib import Path
import time

import numpy as np
import soundfile as sf

from gamesub.fingerprint import mono
from gamesub.resources import load_resources
from scripts.build_song_library import dump

LIBRARY = None


def initialize(manifest):
    global LIBRARY
    LIBRARY = load_resources(manifest)[0].open()


def query(task):
    record, position, start, noisy = task
    lib = LIBRARY
    cfg = lib.cfg
    trials = []
    lengths = [cfg.window] if noisy else list(dict.fromkeys([cfg.window, max(cfg.window, 6.), 12.]))
    with sf.SoundFile(record['cached_audio']) as audio:
        for length in lengths:
            length = min(length, audio.frames / audio.samplerate - start)
            audio.seek(round(start * audio.samplerate))
            pcm = audio.read(round(length * audio.samplerate), dtype='float32', always_2d=True)
            end = audio.tell() / audio.samplerate
            y = mono(pcm, audio.samplerate, cfg.rate)
            if noisy:
                rng = np.random.default_rng(int(record['id'], 16))
                rms = float(np.sqrt(np.mean(y * y)))
                y = .5 * y + rng.normal(0., .5 * rms / np.sqrt(10), len(y)).astype('float32')
            began = time.perf_counter()
            match = lib.match(y, end)
            elapsed = time.perf_counter() - began
            error = abs(match.offset_seconds - end) if match else None
            correct_id = match is not None and match.audio_id == record['id']
            passed = correct_id and error <= .2
            trials.append(dict(window_seconds=length, match=asdict(match) if match else None,
                               correct_id=correct_id, absolute_position_error=error,
                               passed=bool(passed), query_seconds=elapsed))
            if passed:
                break
    return dict(id=record['id'], title=record['title'], artist=record['artist'],
                instrumental=record['instrumental'], has_final_subtitle=record['has_final_subtitle'],
                position=position, start=start, noise_snr_db=10 if noisy else None,
                expected_matching_id=record['id'],
                gain=.5 if noisy else 1., passed=trials[-1]['passed'], trials=trials)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--pack', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    records = json.loads((args.work / 'records.json').read_text())
    coverage = json.loads((args.work / 'full-length-coverage.json').read_text())['recordings']
    summary = json.loads((args.pack / 'summary.json').read_text())
    assert len(records) == len(coverage) == summary['tracks'] == summary['unique_audio_recordings']
    resources = load_resources(args.pack / 'resources.json')
    assert len(resources) == 1 and resources[0].id == 'music'
    lib = resources[0].open()
    db = lib.db
    assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
    assert lib.subtitle_db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
    assert lib.by_id.keys() == {r['id'] for r in records}
    assert lib.by_id.keys().isdisjoint(summary['removed_duplicates'])
    assert json.loads((args.pack / 'metadata.json').read_text()).keys() == lib.by_id.keys()
    assert {r[0] for r in lib.subtitle_db.execute('SELECT DISTINCT audio_id FROM subtitle_cue')} == lib.by_id.keys()
    assert not db.execute("SELECT name FROM sqlite_master WHERE name='music_audio_alias'").fetchall()
    assert db.execute("SELECT value FROM meta WHERE key='music_duplicate_policy'").fetchone() == ('retain_one_version',)
    compact = getattr(lib, 'index', None)
    compact_counts = None
    if compact is not None and compact.meta.get('full_postings'):
        compact_counts = np.zeros(max(lib.tracks)+1, dtype=np.int64)
        for begin in range(0,len(compact.packed),1000000):
            ids = (compact.packed[begin:begin+1000000] >> compact.frame_bits).astype(np.int64)
            compact_counts += np.bincount(ids,minlength=len(compact_counts))
    total = 0
    for record in records:
        st = coverage[record['id']]
        assert st['full_audio_processed'] and st['frames'] == st['processed_until_frame']
        n = lib.by_id[record['id']]
        title, duration, encoded = db.execute('SELECT title,duration,info FROM tracks WHERE n=?', (n,)).fetchone()
        info = json.loads(encoded)
        assert title == f"{record['title']} — {record['artist']}"
        assert duration == st['duration']
        assert (info['title'], info['artist']) == (record['title'], record['artist'])
        assert info['source_audio_kind'] == 'game_original_full_mix' and info['full_length']
        assert info['source_audio_sha256'] == st['audio_sha256'] == record['audio_sha256']
        assert Path(info['original_audio']).parent.name == 'original'
        assert info['source_frames'] == st['frames']
        count = int(compact_counts[n]) if compact_counts is not None else db.execute('SELECT count(*) FROM fp WHERE n=?', (n,)).fetchone()[0]
        assert count == st['hash_count'] > 0, record['id']
        actual = lib.cues(record['id'])
        expected = record['cues'] if record['cues'] is not None else [[0., st['duration'], '', '纯音乐，请欣赏', None]]
        assert [list(c) for c in actual] == expected, record['id']
        total += count
    actual_total = compact.meta['source_rows'] if compact_counts is not None else db.execute('SELECT count(*) FROM fp').fetchone()[0]
    assert total == actual_total == summary['fingerprints']
    lib.close()
    tasks = []
    for record in records:
        duration = coverage[record['id']]['duration']
        for label, start in [('beginning', min(12., duration * .1)),
                             ('middle', duration * .5), ('ending', duration - 14.)]:
            tasks.append((record, label, start, False))
    noisy = [r for r in records if r['instrumental']]
    noisy.extend([r for r in records if not r['instrumental']][::20])
    for record in noisy:
        tasks.append((record, 'middle_noisy', coverage[record['id']]['duration'] * .5, True))
    rows = []
    with (args.work / 'recognition-cases.jsonl').open('w') as log, ProcessPoolExecutor(
            args.workers, initializer=initialize, initargs=(args.pack / 'resources.json',)) as pool:
        jobs = [pool.submit(query, task) for task in tasks]
        for i, job in enumerate(as_completed(jobs), 1):
            result = job.result()
            rows.append(result)
            log.write(json.dumps(result, ensure_ascii=False) + '\n')
            log.flush()
            if i % 100 == 0 or i == len(tasks):
                dump(args.work / 'validation-progress.json', dict(completed=i, total=len(tasks),
                     passed=sum(r['passed'] for r in rows), updated_at=time.time()))
                print(json.dumps(dict(completed=i, total=len(tasks))), flush=True)
    clean = [r for r in rows if r['noise_snr_db'] is None]
    noisy_rows = [r for r in rows if r['noise_snr_db'] is not None]
    successful = [r['trials'][-1] for r in clean if r['passed']]
    result = dict(complete=True, source_recordings=len(records), full_length_processed=len(records),
                  unique_audio_recordings=len(records), duplicate_policy='retain_one_version',
                  fingerprints=total, final_subtitles_exact=True,
                  clean_cases=len(clean), clean_passed=sum(r['passed'] for r in clean),
                  default_window_passed=sum(r['trials'][0]['passed'] for r in clean),
                  wrong_ids_after_retry=sum(bool(r['trials'][-1]['match']) and not r['trials'][-1]['correct_id'] for r in clean),
                  instrumental_clean_cases=sum(r['instrumental'] for r in clean),
                  instrumental_clean_passed=sum(r['instrumental'] and r['passed'] for r in clean),
                  no_subtitle_clean_cases=sum(not r['has_final_subtitle'] for r in clean),
                  no_subtitle_clean_passed=sum(not r['has_final_subtitle'] and r['passed'] for r in clean),
                  noisy_cases=len(noisy_rows), noisy_passed=sum(r['passed'] for r in noisy_rows),
                  successful_time_error_p95=float(np.quantile([t['absolute_position_error'] for t in successful], .95)),
                  successful_query_ms_p95=float(np.quantile([t['query_seconds'] * 1000 for t in successful], .95)),
                  failures=[r for r in rows if not r['passed']],
                  checked_position_counts=dict(Counter(r['position'] for r in rows)),
                  default_window_seconds=resources[0].config.window,
                  method='original game audio; unmodified runtime matcher; exact retained recording ID and <=0.20s position error; configured window then 6s/12s retry; noisy tests 10dB SNR and 0.5 gain',
                  hardware_capture_tested=False)
    dump(args.work / 'recognition-validation.json', result)
    dump(args.pack / 'recognition-validation.json', result)
    print(json.dumps({k: v for k, v in result.items() if k != 'failures'}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
