"""Build full-length game-mix music fingerprints and final subtitle resources."""
import argparse
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import time
import zipfile

import numpy as np
import soundfile as sf
import srt

from gamesub.config import Config
from gamesub.fingerprint import HOP, Library, mono
from gamesub.police_fingerprint import fast_analyzer
from gamesub.vendor.landmark import Analyzer, landmarks2hashes
from scripts.split_resource_pack import split

ANALYZER = None


def dump(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + '.part')
    part.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    part.replace(path)


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def progress(work, phase, **fields):
    row = dict(phase=phase, updated_at=time.time(), **fields)
    dump(work / 'progress.json', row)
    print(json.dumps(row, ensure_ascii=False), flush=True)


def public_cues(track):
    """Use final source/translation fields; internal diagnostics stay internal."""
    return [(c['start_ms'] / 1000, c['end_ms'] / 1000,
             c['text'], c['translation'], None)
            for c in track['cues'] if c['text'].strip()]


def inputs(source, subtitles):
    manifest_path = source / 'manifest.json'
    metadata_path = source / 'GameSub-歌曲Metadata-歌名歌手-2026-12-04.json'
    manifest = json.loads(manifest_path.read_text())
    metadata = json.loads(metadata_path.read_text())
    ids = {r['hash'] for r in manifest}
    assert len(manifest) == len(ids) == 800
    assert ids == metadata.keys()
    assert ids == {p.stem for p in (source / 'original').glob('*.opus')}
    with zipfile.ZipFile(subtitles) as archive:
        assert archive.testzip() is None
        summary = json.loads(archive.read('summary.json'))
        rows = json.loads(archive.read('internal/cleaned-cues.json'))['tracks']
        tracks = {r['id']: r for r in rows}
        assert len(tracks) == len(rows) == summary['recordings'] == 760
        assert tracks.keys() <= ids
        for aid, track in tracks.items():
            expected = public_cues(track)
            original = list(srt.parse(archive.read(f'original-srt/{aid}.srt').decode('utf-8-sig')))
            bilingual = list(srt.parse(archive.read(f'srt/{aid}.srt').decode('utf-8-sig')))
            assert len(expected) == len(original) == len(bilingual), aid
            for cue, src, both in zip(expected, original, bilingual, strict=True):
                a, b, text, zh, _ = cue
                assert (src.start.total_seconds(), src.end.total_seconds(), src.content) == (a, b, text), aid
                assert (both.start, both.end) == (src.start, src.end), aid
                assert both.content == '\n'.join(v for v in (zh, text) if v), aid
    identity = {str(p.resolve()): sha(p) for p in (manifest_path, metadata_path, subtitles)}
    records = []
    for n, item in enumerate(sorted(manifest, key=lambda x: x['hash']), 1):
        aid = item['hash']
        meta = metadata[aid]
        assert meta['title'].strip() and meta['artist'].strip()
        track = tracks.get(aid)
        instrumental = track is None or all(c[2] == '纯音乐，请欣赏' for c in public_cues(track))
        records.append(dict(n=n, id=aid, title=meta['title'], artist=meta['artist'],
                            instrumental=instrumental, has_final_subtitle=track is not None,
                            cues=public_cues(track) if track else None, source=item,
                            original_audio=str((source / 'original' / f'{aid}.opus').resolve())))
    return records, dict(input_files=identity, source_recordings=len(records),
                         final_subtitle_recordings=len(tracks),
                         recordings_without_subtitles=len(ids - tracks.keys()),
                         instrumental_recordings=sum(r['instrumental'] for r in records),
                         final_subtitle_cues=sum(len(public_cues(t)) for t in tracks.values()),
                         input_signature=hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest())


def cache_original(record, work):
    source = Path(record['original_audio'])
    destination = work / 'original' / source.name
    receipt = destination.with_suffix('.json')
    stamp = dict(source=str(source), size=source.stat().st_size, mtime_ns=source.stat().st_mtime_ns)
    if destination.exists() and receipt.exists():
        previous = json.loads(receipt.read_text())
        assert all(previous[k] == value for k, value in stamp.items()), source
        assert sha(destination) == previous['sha256'], destination
        return previous
    part = destination.with_suffix('.part')
    checksum = hashlib.sha256()
    with source.open('rb') as src, part.open('wb') as dst:
        while block := src.read(4 * 1024 * 1024):
            checksum.update(block)
            dst.write(block)
    assert part.stat().st_size == stamp['size']
    part.replace(destination)
    result = dict(stamp, sha256=checksum.hexdigest(), cached_audio=str(destination.resolve()))
    dump(receipt, result)
    return result


def initialize_worker(cfg):
    global ANALYZER
    ANALYZER = fast_analyzer(cfg.density)
    ANALYZER.target_sr = cfg.rate


def extract(record, work, cfg):
    target = work / 'hashes' / f"{record['id']}.npz"
    if target.exists():
        with np.load(target, allow_pickle=False) as cached:
            stats = json.loads(str(cached['stats']))
        assert stats['audio_sha256'] == record['audio_sha256']
        assert stats['fingerprint_signature'] == cfg.signature()
        return stats
    hashes, last_read_frame = [], 0
    with sf.SoundFile(record['cached_audio']) as audio:
        assert audio.frames > 0
        duration = audio.frames / audio.samplerate
        step = HOP * 1024
        windows = 0
        for start in range(0, round(duration * cfg.rate), step):
            left = max(0, start - HOP * 96)
            audio.seek(min(audio.frames, round(left * audio.samplerate / cfg.rate)))
            count = round((start + step + HOP * 96 - left) * audio.samplerate / cfg.rate)
            pcm = audio.read(count, dtype='float32', always_2d=True)
            last_read_frame = max(last_read_frame, audio.tell())
            y = mono(pcm, audio.samplerate, cfg.rate)
            windows += 1
            if len(y) < 512 or not np.any(y):
                continue
            z = landmarks2hashes(ANALYZER.peaks2landmarks(ANALYZER.find_peaks(y, cfg.rate)))
            z[:, 0] += left // HOP
            hashes.append(z[(z[:, 0] >= start // HOP) & (z[:, 0] < (start + step) // HOP)])
        assert last_read_frame == audio.frames, record['id']
        z = np.unique(np.concatenate(hashes), axis=0)
        assert len(z) > 0, record['id']
        times = np.unique(z[:, 0]) * HOP / cfg.rate
        stats = dict(id=record['id'], duration=duration, frames=audio.frames,
                     sample_rate=audio.samplerate, channels=audio.channels,
                     processed_until_frame=last_read_frame, full_audio_processed=True,
                     analysis_windows=windows, hash_count=len(z),
                     first_hash_seconds=float(times[0]), last_hash_seconds=float(times[-1]),
                     max_hash_gap_seconds=float(np.max(np.diff(times))) if len(times) > 1 else duration,
                     audio_sha256=record['audio_sha256'], fingerprint_signature=cfg.signature())
    part = target.with_suffix('.part')
    with part.open('wb') as stream:
        np.savez_compressed(stream, hashes=z, stats=json.dumps(stats))
    part.replace(target)
    return stats


def probe(records, work, cfg):
    selected = [records[0], next(r for r in records if not r['has_final_subtitle']),
                max(records, key=lambda r: sf.info(r['cached_audio']).duration)]
    cases = []
    for record in selected:
        with sf.SoundFile(record['cached_audio']) as audio:
            audio.seek(round(audio.frames * .45))
            pcm = audio.read(round(6 * audio.samplerate), dtype='float32', always_2d=True)
            y = mono(pcm, audio.samplerate, cfg.rate)
        stock, fast = Analyzer(cfg.density), fast_analyzer(cfg.density)
        a = landmarks2hashes(stock.peaks2landmarks(stock.find_peaks(y, cfg.rate)))
        b = landmarks2hashes(fast.peaks2landmarks(fast.find_peaks(y, cfg.rate)))
        assert np.array_equal(a, b), record['id']
        cases.append(dict(id=record['id'], identical_stock_hashes=True, hashes=len(a)))
    dump(work / 'stock-compatibility.json', dict(complete=True, cases=cases))


def unique_audio_records(records, stats, work):
    """Retain one version only when full decoded original audio is identical."""
    candidates = {}
    for record in records:
        st = stats[record['id']]
        with np.load(work / 'hashes' / f"{record['id']}.npz", allow_pickle=False) as cached:
            digest = hashlib.sha256(cached['hashes'].tobytes()).hexdigest()
        key = st['frames'], st['sample_rate'], st['channels'], digest
        candidates.setdefault(key, []).append(record)
    removed, groups = {}, []
    for group in candidates.values():
        if len(group) < 2:
            continue
        decoded = {}
        for record in group:
            checksum = hashlib.sha256()
            with sf.SoundFile(record['cached_audio']) as audio:
                while len(pcm := audio.read(65536, dtype='float32', always_2d=True)):
                    checksum.update(pcm.astype('<f4', copy=False).tobytes())
            decoded.setdefault(checksum.hexdigest(), []).append(record)
        for pcm_sha, same in decoded.items():
            if len(same) < 2:
                continue
            canonical = min(same, key=lambda r: (not r['has_final_subtitle'],
                             r['title'].upper().endswith('NIGHT'), r['id']))
            for record in same:
                stats[record['id']]['pcm_sha256'] = pcm_sha
                if record is not canonical:
                    removed[record['id']] = canonical['id']
            groups.append(dict(ids=sorted(r['id'] for r in same), canonical_id=canonical['id'],
                               pcm_sha256=pcm_sha, full_decoded_audio_identical=True))
    retained = [r for r in records if r['id'] not in removed]
    dump(work / 'removed-duplicate-recordings.json', dict(complete=True,
         policy='retain_one_version_of_identical_full_decoded_original_audio',
         input_recordings=len(records), retained_recordings=len(retained),
         removed_duplicates=removed, groups=groups))
    return retained, removed


def assemble(records, stats, work, cfg, summary):
    target = work / 'Music_library_CHS.sqlite'
    if target.exists():
        with sqlite3.connect(target) as db:
            assert db.execute("SELECT value FROM meta WHERE key='music_input_signature'").fetchone() == (summary['input_signature'],)
            assert db.execute("SELECT value FROM meta WHERE key='music_duplicate_policy'").fetchone() == ('retain_one_version',)
        return target
    part = target.with_suffix('.building')
    if part.exists():
        part.unlink()  # Recreate only our disposable assembly from the checked per-track cache.
    lib = Library(part, cfg)
    db = lib.db
    db.executescript('PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA temp_store=FILE; PRAGMA cache_size=-98304; CREATE TABLE unsorted(h INTEGER,n INTEGER,t INTEGER);')
    for i, record in enumerate(records, 1):
        st = stats[record['id']]
        info = dict(title=record['title'], artist=record['artist'],
                    display_title=record['title'], categories=['music'],
                    instrumental=record['instrumental'], has_final_subtitle=record['has_final_subtitle'],
                    source_audio_kind='game_original_full_mix', full_length=True,
                    source_audio_sha256=st['audio_sha256'], game_recording=record['source'],
                    original_audio=record['original_audio'], source_frames=st['frames'],
                    source_sample_rate=st['sample_rate'], source_channels=st['channels'])
        db.execute('INSERT INTO tracks VALUES(?,?,?,?,?)',
                   (record['n'], record['id'], f"{record['title']} — {record['artist']}", st['duration'], json.dumps(info, ensure_ascii=False)))
        with np.load(work / 'hashes' / f"{record['id']}.npz", allow_pickle=False) as cached:
            z = cached['hashes']
            db.executemany('INSERT INTO unsorted VALUES(?,?,?)',
                           ((int(h), record['n'], int(t)) for t, h in z))
        cues = record['cues'] if record['cues'] is not None else [(0., st['duration'], '', '纯音乐，请欣赏', None)]
        for a, b, src, zh, speaker in cues:
            assert 0 <= a < b <= st['duration'] + .12, (record['id'], a, b, st['duration'])
        db.executemany('INSERT INTO cue VALUES(?,?,?,?,?,?)', ((record['n'], *c) for c in cues))
        if i % 40 == 0:
            db.commit()
            progress(work, 'assembling', completed=i, total=len(records))
    db.executescript('INSERT OR IGNORE INTO fp SELECT h,n,t FROM unsorted ORDER BY h,n,t; DROP TABLE unsorted; VACUUM; PRAGMA journal_mode=DELETE;')
    with db:
        db.executemany('INSERT OR REPLACE INTO meta VALUES(?,?)', [
            ('music_input_signature', summary['input_signature']),
            ('music_duplicate_policy', 'retain_one_version'),
            ('music_source_audio', 'game_original_full_mix'),
            ('music_scope', 'unique_original_recordings_full_length_including_instrumentals'),
            ('subtitle_edition', 'GameSub-歌曲字幕最终版760份-2026-12-04')])
    assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
    summary.update(tracks=db.execute('SELECT count(*) FROM tracks').fetchone()[0],
                   fingerprints=db.execute('SELECT count(*) FROM fp').fetchone()[0],
                   cues=db.execute('SELECT count(*) FROM cue').fetchone()[0],
                   full_audio_hours=sum(stats[r['id']]['duration'] for r in records) / 3600)
    lib.close()
    part.replace(target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--subtitles', type=Path, required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    assert not args.out.exists(), args.out
    args.work.mkdir(parents=True, exist_ok=True)
    for child in ('original', 'hashes'):
        (args.work / child).mkdir(exist_ok=True)
    # Music benefits from a longer rolling window; the on-disk hash format is unchanged.
    cfg = Config(window=6., warmup=2.35)
    records, summary = inputs(args.source.resolve(), args.subtitles.resolve())
    dump(args.work / 'input-summary.json', summary)
    progress(args.work, 'copying_originals', completed=0, total=len(records))
    with ThreadPoolExecutor(args.workers) as pool:
        jobs = {pool.submit(cache_original, r, args.work): r for r in records}
        for i, job in enumerate(as_completed(jobs), 1):
            receipt = job.result()
            jobs[job].update(cached_audio=receipt['cached_audio'], audio_sha256=receipt['sha256'])
            if i % 40 == 0:
                progress(args.work, 'copying_originals', completed=i, total=len(records))
    dump(args.work / 'records.json', records)
    probe(records, args.work, cfg)
    stats = {}
    started = time.monotonic()
    with ProcessPoolExecutor(args.workers, initializer=initialize_worker, initargs=(cfg,)) as pool:
        jobs = {pool.submit(extract, r, args.work, cfg): r for r in records}
        for i, job in enumerate(as_completed(jobs), 1):
            result = job.result()
            stats[result['id']] = result
            if i % 20 == 0 or i == len(records):
                progress(args.work, 'extracting_full_audio', completed=i, total=len(records),
                         elapsed_seconds=round(time.monotonic() - started, 1))
    input_count = len(records)
    source_landmarks = sum(st['hash_count'] for st in stats.values())
    records, removed = unique_audio_records(records, stats, args.work)
    stats = {r['id']: stats[r['id']] for r in records}
    summary.update(input_inventory_recordings=input_count, source_recordings=len(records),
                   input_final_subtitle_recordings=summary['final_subtitle_recordings'],
                   input_final_subtitle_cues=summary['final_subtitle_cues'],
                   removed_duplicate_recordings=len(removed), unique_audio_recordings=len(records),
                   removed_duplicates=removed, source_landmarks=sum(st['hash_count'] for st in stats.values()),
                   extracted_input_landmarks=source_landmarks,
                   final_subtitle_recordings=sum(r['has_final_subtitle'] for r in records),
                   final_subtitle_cues=sum(len(r['cues'] or []) for r in records),
                   duplicate_policy='retain_one_version')
    summary['input_signature'] = hashlib.sha256((summary['input_signature'] + ':retain-one-version-v2').encode()).hexdigest()
    dump(args.work / 'records.json', records)
    dump(args.work / 'full-length-coverage.json', dict(recordings=stats, complete=True))
    database = assemble(records, stats, args.work, cfg, summary)
    if 'tracks' not in summary:
        with sqlite3.connect(database) as db:
            summary.update(tracks=db.execute('SELECT count(*) FROM tracks').fetchone()[0],
                           fingerprints=db.execute('SELECT count(*) FROM fp').fetchone()[0],
                           cues=db.execute('SELECT count(*) FROM cue').fetchone()[0],
                           full_audio_hours=sum(s['duration'] for s in stats.values()) / 3600)
    local_pack = args.work / 'music-pack'
    if not local_pack.exists():
        split(database, local_pack, 'music', '2026-12-04-full-original-unique-v2')
    cfg.save(local_pack / 'engine.json')
    document = json.loads((local_pack / 'resources.json').read_text())
    document['resources'][0].update(config='engine.json', priority=20)
    dump(local_pack / 'resources.json', document)
    dump(local_pack / 'summary.json', dict(summary, complete=True, source_audio='original', vocals_used=False))
    dump(local_pack / 'metadata.json', {r['id']: dict(title=r['title'], artist=r['artist'], instrumental=r['instrumental']) for r in records})
    shutil.copy2(args.work / 'full-length-coverage.json', local_pack / 'full-length-coverage.json')
    shutil.copy2(args.work / 'stock-compatibility.json', local_pack / 'stock-compatibility.json')
    shutil.copy2(args.work / 'removed-duplicate-recordings.json', local_pack / 'removed-duplicate-recordings.json')
    progress(args.work, 'copying_resource_pack', tracks=summary['tracks'], fingerprints=summary['fingerprints'])
    shutil.copytree(local_pack, args.out)
    for name in ('fingerprints.sqlite', 'subtitles.zh-Hans.sqlite'):
        assert sha(local_pack / name) == sha(args.out / name), name
    progress(args.work, 'built', complete=True, output=str(args.out.resolve()), **summary)


if __name__ == '__main__':
    main()
