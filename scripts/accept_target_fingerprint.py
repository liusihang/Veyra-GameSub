"""Reproducible full-index development and held-out noise tests; no short calls.

Run with the project's fingerprint environment. ``prepare`` fixes source IDs,
backgrounds and acceptance criteria before any retrieval. ``develop`` chooses
one extractor on the development split. ``evaluate`` never retunes options.
"""
import argparse
from collections import Counter
from dataclasses import asdict, replace
import csv
import hashlib
import json
from pathlib import Path
import random
import sqlite3
import struct
import subprocess
import sys
import time

import numpy as np
from scipy import signal
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from gamesub.config import Config
from gamesub.fingerprint import Library, mono
from gamesub.police_fingerprint import OpusDecoder, fast_analyzer, preparation_mono
from gamesub.compact_postings import CompactPostings, CompactLibrary
from gamesub.target_fingerprint import AssetReferences, TargetLibrary, TargetOptions, center_component

WORK = ROOT/'local/police-target-fingerprint-20261204'
NAS = Path('/Volumes/sata12T/GTA6Video')
ASSETS = NAS/'outputs/警用电台-原声资产-2026-12-03'
OUT = NAS/'outputs/警用电台-目标指纹架构验收-2026-12-04'
SAMPLE = NAS/'outputs/警用电台-随机1000条ASR-2026-12-03'
SONGS = NAS/'outputs/GameSub-歌曲歌词初转-2026-12-03'
RATE = 16000


def emit(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n')
    tmp.replace(path)


def ffread(path, start=0, seconds=12, channels=1):
    b = subprocess.check_output(['ffmpeg', '-v', 'error', '-ss', str(start), '-i', str(path),
        '-t', str(seconds), '-ar', str(RATE), '-ac', str(channels), '-f', 'f32le', 'pipe:1'])
    x = np.frombuffer(b, '<f4').copy()
    return x if channels == 1 else x.reshape(-1, channels)


def read_background(entry):
    """The same ADAT packet layout; background banks declare 12 kHz, not 32 kHz."""
    with Path('/Volumes/sata12T/Music/audio.rpf').open('rb') as f:
        f.seek(int(entry['bank_offset'], 16))
        blob = f.read(entry['size'])
    flags, count, header = struct.unpack_from('<III', blob, 4)
    assert blob[:4] == b'ADAT'
    at = 16+bool(flags & 0x400000)*4+bool(flags & 0x10000)*2*count+bool(flags & 0x200000)*4*(count+1)
    descriptors = struct.unpack_from(f'<{count}I', blob, at)
    at += 4*count
    parsed = []
    for descriptor in descriptors:
        chunks = {}
        for _ in range(descriptor >> 29):
            v = struct.unpack_from('<Q', blob, at)[0]
            at += 8
            chunks[v >> 56] = (v & ((1 << 28)-1), (v >> 28) & ((1 << 28)-1))
        off, size = chunks.get(0x76, chunks.get(0xfa))
        fmt = blob[off:off+size]
        n, rate = struct.unpack_from('<I', fmt)[0], struct.unpack_from('<H', fmt, 8)[0]
        off, size = chunks[0x55]
        packets = []
        for b in range(off, off+size, 2048):
            p, block = 0, blob[b:min(b+2048, off+size)]
            while p+2 <= len(block):
                length = struct.unpack_from('<H', block, p)[0]
                p += 2
                if not length:
                    break
                assert p+length <= len(block)
                packets.append(block[p:p+length])
                p += length
        parsed.append((descriptor & 0x1fffffff, n, rate, packets))
    assert at == header
    decoded = [preparation_mono(OpusDecoder().decode(p), p[2], RATE) for p in parsed]
    return decoded


def prepare():
    if (OUT/'protocol.json').exists():
        raise SystemExit('Protocol already fixed. Use the existing experiment or a new output directory.')
    OUT.mkdir(parents=True, exist_ok=True)
    rng = random.Random(2026120407)
    sample = list(csv.DictReader((SAMPLE/'随机抽样清单.csv').open(encoding='utf-8-sig')))
    candidates = [r for r in sample if float(r['duration_seconds']) >= 4]
    rng.shuffle(candidates)
    targets, banks = [], set()
    db = sqlite3.connect((WORK/'police-library.cache.sqlite').as_uri()+'?mode=ro', uri=True)
    for r in candidates:
        if r['bank_offset_hex'] in banks:
            continue
        banks.add(r['bank_offset_hex'])
        canonical = db.execute('SELECT tracks.id FROM aliases JOIN tracks USING(n) WHERE aliases.id=?',
                               (r['asset_id'],)).fetchone()[0]
        targets.append(dict(audio_id=canonical, original_id=r['asset_id'],
            bank=r['bank_offset_hex'], duration=float(r['duration_seconds']),
            file=str(SAMPLE/'试听WAV'/(r['asset_id']+'.wav')),
            split='development' if len(targets) < 8 else 'test',
            start=rng.uniform(.15, float(r['duration_seconds'])-3.15)))
        if len(targets) == 32:
            break
    db.close()
    assert len(targets) == 32
    bgdir = OUT/'backgrounds'
    bgdir.mkdir()
    links = json.loads((ROOT/'local/police-dispatch-audio/scanner-bank-links.json').read_text())
    linkmap = {r['containers'][0]['name'].rsplit('/', 1)[-1]: r for r in links}
    backgrounds = []
    for split, names in [('development', ['car_engine', 'car_engine_with_siren_and_gunfire']),
                         ('test', ['boat_engine', 'boat_engine_with_siren_and_gunfire'])]:
        for category, name in zip(('engine', 'action'), names):
            entry = linkmap[name]
            x = read_background(entry)[0]
            path = bgdir/(split+'-'+category+'.wav')
            sf.write(path, x, RATE, subtype='FLOAT')
            backgrounds.append(dict(split=split, category=category, file=str(path),
                source='audio.rpf@'+entry['bank_offset'], original_name=name,
                decoded_seconds=len(x)/RATE, looped_for_longer_queries=True))
    language = json.loads((NAS/'local/language/language.json').read_text())
    prior = json.loads((ROOT/'local/police-fingerprint-enhance-20261204/check-inputs.json').read_text())
    used = {r.get('source_id') for r in prior}
    for split in ('development', 'test'):
        options = [r for r in language if r['audio_id'] not in used
                   and any(v.get('category') == 'podcast' for v in r.get('refs', []))]
        r = rng.choice(options)
        used.add(r['audio_id'])
        source = NAS/'local/language/audio'/(r['audio_id']+'.opus')
        start = float(r['duration'])/2
        path = bgdir/(split+'-speech.wav')
        sf.write(path, ffread(source, start), RATE, subtype='FLOAT')
        backgrounds.append(dict(split=split, category='speech', file=str(path),
            source=str(source), source_id=r['audio_id'], start=start))
    music = json.loads((SONGS/'manifest.json').read_text())
    for split, r in zip(('development', 'test'), rng.sample(music, 2)):
        source = SONGS/'original'/(r['hash']+'.opus')
        start = float(r['audio'][0]['duration_seconds'])/2
        path = bgdir/(split+'-music.wav')
        sf.write(path, ffread(source, start), RATE, subtype='FLOAT')
        backgrounds.append(dict(split=split, category='music', file=str(path),
            source=str(source), source_id=r['hash'], title=r['title_key'], start=start))
    negatives = []
    for cat in ('speech', 'podcast', 'news', 'advert', 'talk'):
        options = [r for r in language if r['audio_id'] not in used and r.get('duration', 0) >= 12
                   and any(v.get('category') == cat for v in r.get('refs', []))]
        for r in rng.sample(options, 3):
            used.add(r['audio_id'])
            negatives.append(dict(category=cat, source_id=r['audio_id'],
                source=str(NAS/'local/language/audio'/(r['audio_id']+'.opus')),
                start=float(r['duration'])/2-5, seconds=10))
    protocol = dict(seed=2026120407, target_minimum_seconds=4,
        source_splits='8 development / 24 test, all source banks disjoint',
        target_groups=dict(Counter(r['voice_group'] for r in candidates)),
        query_seconds=[2, 3], test_snr_db=[0, -5, -10, -15, -20, -25],
        development_snr_db=[0, -10, -20], backgrounds=['engine', 'action', 'speech', 'music'],
        mix='native radio timbre + captured-reference tilt + game source background; 16k then original mono resampler',
        corpus='full 1066525-track, 226491119-posting SQLite; no candidate allow-list',
        config=asdict(replace(Config(), max_postings=1000)), options=asdict(TargetOptions()),
        acceptance=dict(accuracy='positive gain >= 10 percentage points at -5/-10/-15 dB pooled; clean 3s no regression',
            false_matches='zero wrong IDs or offsets on held-out mixtures and negative-only replay',
            localization='p95 absolute reference-position error <= 75 ms',
            realtime='p95 query <= 500 ms and mean <= 250 ms on this host; cold references reported separately',
            scope='offline prototype only; Windows capture, packaging and HDMI excluded'),
        selection='Development only: first zero-false option by recall, then lower p95. Test never retunes.',
        fixed_at_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        library=json.loads((WORK/'library-copy.json').read_text()))
    emit(OUT/'protocol.json', protocol)
    emit(OUT/'targets.json', targets)
    emit(OUT/'backgrounds.json', backgrounds)
    emit(OUT/'negatives.json', negatives)
    print(json.dumps(dict(prepared=True, output=str(OUT), targets=len(targets), backgrounds=len(backgrounds))), flush=True)


def mixtures(split, snrs=None):
    p = json.loads((OUT/'protocol.json').read_text())
    targets = [r for r in json.loads((OUT/'targets.json').read_text()) if r['split'] == split]
    backgrounds = [r for r in json.loads((OUT/'backgrounds.json').read_text()) if r['split'] == split]
    snrs = snrs if snrs is not None else p['development_snr_db' if split == 'development' else 'test_snr_db']
    for ti, target in enumerate(targets):
        original = ffread(Path(target['file']), 0, target['duration'])
        # A fixed mild channel change, independently chosen for each source.
        # No extra radio filter: it is already baked into the native source.
        tilt = (-.12, .12)[ti % 2]
        original = signal.lfilter([1, tilt], [1], original).astype(np.float32)
        for bi, bg in enumerate(backgrounds):
            if snrs == [None] and bi > 0:
                continue  # Clean input is independent of the background label.
            noise, sr = sf.read(bg['file'], dtype='float32')
            assert sr == RATE
            shift = (ti*1733+bi*2111) % len(noise)
            noise = np.roll(noise, shift)
            for seconds in p['query_seconds']:
                start = target['start']+(3-seconds)/2
                first = round(start*RATE)
                x = original[first:first+seconds*RATE]
                n = np.tile(noise, 1+len(x)//len(noise))[:len(x)]
                for snr in snrs:
                    scale = 0 if snr is None else np.sqrt(np.mean(x*x)/(max(1e-15, np.mean(n*n))*10**(snr/10)))
                    mixed = x+scale*n
                    mixed *= .8/max(1e-6, np.max(abs(mixed)))
                    desc = dict(key=f'{ti:02d}-{bi}-{seconds}-{snr}', split=split,
                        audio_id=target['audio_id'], bank=target['bank'], category=bg['category'],
                        seconds=seconds, snr_db=snr, expected_position=first/RATE+seconds,
                        measured_snr_db=float(10*np.log10(np.mean(x*x)/np.mean((scale*n)**2))) if scale else None)
                    yield desc, mono(mixed, RATE, 11025)


def make_library(method, opt=None):
    cfg = replace(Config(), max_postings=1000)
    path = WORK/'police-library.cache.sqlite'
    index_path = WORK/'compact'
    index = CompactPostings(index_path, path, cfg) if (index_path/'index.json').exists() else None
    if method == 'baseline':
        lib = CompactLibrary(path, cfg, index) if index else Library(path, cfg, readonly=True)
        lib.an = fast_analyzer(cfg.density)
        lib.overlap_an = fast_analyzer(cfg.overlap_density)
    else:
        lib = TargetLibrary(path, cfg, options=opt or TargetOptions(extraction=method), posting_index=index)
        lib.references = AssetReferences(lib.db, ASSETS, cfg.rate, WORK/'reference-cache')
    # Compile generic peak loops, outside timing. No evaluation audio is used.
    dummy = np.random.default_rng(72).normal(0, .01, 22050).astype(np.float32)
    if method == 'baseline':
        lib.hashes(dummy)
        lib._hashes(dummy, lib.overlap_an)
    else:
        lib.raw(dummy)
        lib.target(dummy)
    return lib


def summarize(rows):
    elapsed = [r['ms'] for r in rows]
    errors = [r['error'] for r in rows if r['correct']]
    return dict(queries=len(rows), correct=sum(r['correct'] for r in rows),
        wrong=sum(r['wrong'] for r in rows), recall=float(np.mean([r['correct'] for r in rows])),
        mean_ms=float(np.mean(elapsed)), p50_ms=float(np.median(elapsed)),
        p95_ms=float(np.percentile(elapsed, 95)),
        position_p95_ms=float(np.percentile(errors, 95)*1000) if errors else None,
        rescue_fraction=float(np.mean([r.get('stage') == 'rescue' for r in rows])))


def run_method(method, split, opt=None, limit=None, tag=None, snrs=None):
    dest = OUT/(tag or split)/(method+'.jsonl')
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise SystemExit(f'Run already exists: {dest}')
    lib = make_library(method, opt)
    rows = []
    started = time.monotonic()
    try:
        with dest.open('w') as f:
            for i, (desc, y) in enumerate(mixtures(split, snrs)):
                if limit is not None and i >= limit:
                    break
                before = time.perf_counter()
                ev = lib.evidence(y, desc['seconds'])
                ms = (time.perf_counter()-before)*1000
                m = ev.discovery
                error = abs(m.offset_seconds-desc['expected_position']) if m else None
                correct = bool(m and m.audio_id == desc['audio_id'] and error <= .075)
                diag = getattr(lib, 'last_diagnostics', {})
                row = dict(**desc, method=method, ms=ms, match=asdict(m) if m else None,
                    error=error, correct=correct, wrong=bool(m and not correct),
                    stage=diag.get('stage'), verification=diag.get('verification'),
                    sqlite_reads=diag.get('sqlite_reads'), cache_hits=diag.get('cache_hits'),
                    candidates=diag.get('candidates'))
                f.write(json.dumps(row)+'\n')
                f.flush()
                rows.append(row)
                if (i+1) % 48 == 0:
                    progress = dict(method=method, split=split, done=i+1,
                        elapsed=round(time.monotonic()-started), **summarize(rows))
                    emit(WORK/'progress.json', progress)
                    print(json.dumps(progress), flush=True)
    finally:
        lib.db.close()
    summary = dict(method=method, split=split, wall_seconds=time.monotonic()-started,
        options=asdict(opt or TargetOptions(extraction=method)) if method != 'baseline' else None,
        **summarize(rows))
    emit(dest.with_suffix('.summary.json'), summary)
    print(json.dumps(summary), flush=True)
    return summary


def develop():
    results = []
    for method in ('baseline', 'raw', 'weighted', 'stratified', 'whitened', 'adaptive', 'combined'):
        results.append(run_method(method, 'development'))
    eligible = [r for r in results if r['method'] != 'baseline' and r['wrong'] == 0]
    chosen = max(eligible, key=lambda r: (r['correct'], -r['p95_ms']))
    emit(OUT/'selection.json', dict(selected=chosen['method'], options=chosen['options'],
        reason='best zero-false development recall, tie broken by p95 latency', development=results))


def evaluate():
    selected = json.loads((OUT/'selection.json').read_text())
    run_method('baseline', 'test')
    run_method(selected['selected'], 'test', TargetOptions(**selected['options']))
    run_method('baseline', 'test', tag='clean', snrs=[None])
    run_method(selected['selected'], 'test', TargetOptions(**selected['options']), tag='clean', snrs=[None])


def negative(methods=None):
    selected = json.loads((OUT/'selection.json').read_text())
    descs = json.loads((OUT/'negatives.json').read_text())
    waves = []
    for i, d in enumerate(descs):
        x = ffread(Path(d['source']), d['start'], d['seconds'])
        waves.append((f'{i:02d}-{d["category"]}', x))
        sos = signal.butter(4, [300, 3300], fs=RATE, btype='bandpass', output='sos')
        waves.append((f'{i:02d}-{d["category"]}-phoneband', signal.sosfilt(sos, x).astype(np.float32)))
    for d in json.loads((OUT/'backgrounds.json').read_text()):
        if d['split'] == 'test':
            x, _ = sf.read(d['file'], dtype='float32')
            waves.append(('background-'+d['category'], np.tile(x, 1+10*RATE//len(x))[:10*RATE]))
    waves.extend([('noise', np.random.default_rng(93).normal(0, .02, 10*RATE).astype(np.float32)),
                  ('silence', np.zeros(10*RATE, np.float32))])
    for method in methods or ('baseline', selected['selected']):
        opt = TargetOptions(**selected['options']) if method != 'baseline' else None
        lib = make_library(method, opt)
        folder = OUT/'negative'
        folder.mkdir(exist_ok=True)
        dest = folder/(method+'.jsonl')
        if dest.exists():
            raise SystemExit(f'Run already exists: {dest}')
        from gamesub.live import Display, Engine
        display = Display()
        engine = Engine(lib, display)
        rows, total = [], 0
        try:
            with dest.open('w') as f:
                for label, x in waves:
                    engine.reset()
                    total += len(x)/RATE
                    for end in range(3*RATE, len(x)+1, RATE//2):
                        y = mono(x[end-3*RATE:end], RATE, 11025)
                        tic = time.perf_counter()
                        m = engine.step(y, end/RATE)
                        rows.append(dict(label=label, end=end/RATE,
                            discovery=asdict(m) if m else None, locked=display.line.audio_id,
                            ms=(time.perf_counter()-tic)*1000))
                        f.write(json.dumps(rows[-1])+'\n')
                emit(dest.with_suffix('.summary.json'), dict(method=method, seconds=total,
                    queries=len(rows), false_discoveries=sum(r['discovery'] is not None for r in rows),
                    false_locks=sum(r['locked'] is not None for r in rows),
                    p95_ms=float(np.percentile([r['ms'] for r in rows], 95))))
        finally:
            lib.db.close()


def equivalence():
    result = []
    for method in ('baseline', 'raw', 'weighted'):
        old = [json.loads(s) for s in (OUT/'development-sql'/(method+'.jsonl')).read_text().splitlines()]
        new = [json.loads(s) for s in (OUT/'development'/(method+'.jsonl')).read_text().splitlines()]
        assert len(old) == len(new)
        differences = [a['key'] for a, b in zip(old, new)
                       if a['key'] != b['key'] or a['match'] != b['match']]
        result.append(dict(method=method, queries=len(new), different_matches=differences,
            old_mean_ms=float(np.mean([r['ms'] for r in old])),
            new_mean_ms=float(np.mean([r['ms'] for r in new])),
            old_p95_ms=float(np.percentile([r['ms'] for r in old], 95)),
            new_p95_ms=float(np.percentile([r['ms'] for r in new], 95))))
    emit(OUT/'lookup-result-equivalence.json', result)
    print(json.dumps(result), flush=True)


def stream(methods=None):
    from gamesub.live import Display, Engine, replay_windows
    selected = json.loads((OUT/'selection.json').read_text())
    targets = [r for r in json.loads((OUT/'targets.json').read_text()) if r['split'] == 'test'][:8]
    backgrounds = [r for r in json.loads((OUT/'backgrounds.json').read_text()) if r['split'] == 'test']
    folder = OUT/'stream'
    folder.mkdir(exist_ok=True)
    clips = []
    for ti, target in enumerate(targets):
        x = ffread(Path(target['file']), 0, target['duration'])
        x = signal.lfilter([1, (-.12, .12)[ti % 2]], [1], x).astype(np.float32)
        prefix = RATE
        length = prefix+len(x)+2*RATE
        for bg in backgrounds:
            label = target['audio_id']+'-'+bg['category']
            n, sr = sf.read(bg['file'], dtype='float32')
            n = np.tile(n, 1+length//len(n))[:length]
            scale = np.sqrt(np.mean(x*x)/np.mean(n[prefix:prefix+len(x)]**2)*10)
            y = n*scale
            y[prefix:prefix+len(x)] += x
            y *= .8/max(1e-6, max(abs(y)))
            path = folder/(label+'.wav')
            sf.write(path, y, RATE, subtype='FLOAT')
            clips.append(dict(label=label, path=str(path), audio_id=target['audio_id'],
                begin=1., end=1.+len(x)/RATE, category=bg['category'], role='synthetic', snr_db=-10))
    clips.append(dict(label='real-P03',
        path=str(ROOT/'local/police-gameplay-validation-20261203/media/P03.wav'),
        audio_id='audio_58d3f000_072e31dd', begin=1.3126530612244898,
        end=1.3126530612244898+5.420045351473923, role='real_gameplay'))
    emit(folder/'inputs.json', clips)
    for method in methods or ('baseline', selected['selected']):
        lib = make_library(method, TargetOptions(**selected['options']) if method != 'baseline' else None)
        dest = folder/(method+'.jsonl')
        if dest.exists():
            raise SystemExit(f'Run already exists: {dest}')
        summaries = []
        try:
            with dest.open('w') as output:
                for desc in clips:
                    display = Display()
                    engine = Engine(lib, display)
                    rows = []
                    with sf.SoundFile(desc['path']) as f:
                        for stamp, x in replay_windows(f, lib.cfg):
                            if x is None:
                                continue
                            before = time.perf_counter()
                            m = engine.step(mono(x, f.samplerate, lib.cfg.rate), stamp)
                            line = display.line
                            active = desc['begin'] <= stamp <= desc['end']
                            correct = bool(active and line.audio_id == desc['audio_id']
                                and abs(line.pos-(stamp-desc['begin'])) <= .1)
                            row = dict(label=desc['label'], end_s=stamp, active=active,
                                discovery=asdict(m) if m else None, locked=line.audio_id,
                                position=line.pos, correct_lock=correct,
                                wrong_id=bool(line.audio_id and line.audio_id != desc['audio_id']),
                                ms=(time.perf_counter()-before)*1000)
                            rows.append(row)
                            output.write(json.dumps(row)+'\n')
                    first = next((r['end_s']-desc['begin'] for r in rows if r['correct_lock']), None)
                    summaries.append(dict(**desc, queries=len(rows), locked=first is not None,
                        first_lock_delay=first, wrong_lock_windows=sum(r['wrong_id'] for r in rows),
                        mean_ms=float(np.mean([r['ms'] for r in rows])),
                        p95_ms=float(np.percentile([r['ms'] for r in rows], 95))))
                    emit(dest.with_suffix('.summary.json'), summaries)
        finally:
            lib.db.close()


def spatial():
    selected = json.loads((OUT/'selection.json').read_text())
    lib = make_library(selected['selected'], TargetOptions(**selected['options']))
    folder = OUT/'spatial-development'
    folder.mkdir(exist_ok=True)
    rows = []
    try:
        for desc, y in mixtures('development', [-10, -20]):
            if desc['seconds'] != 3 or desc['category'] not in ('engine', 'speech'):
                continue
            # Recover the known mixture components ONLY to synthesize a stereo
            # test. The enhancement and matcher receive no component or ID.
            target = next(r for r in json.loads((OUT/'targets.json').read_text())
                          if r['audio_id'] == desc['audio_id'])
            full = ffread(Path(target['file']), 0, target['duration'])
            ti = int(desc['key'].split('-')[0])
            full = signal.lfilter([1, (-.12, .12)[ti % 2]], [1], full)
            a = round(target['start']*RATE)
            # Generate the exact original components by reusing the same
            # background offset and power convention as mixtures().
            bgs = [r for r in json.loads((OUT/'backgrounds.json').read_text()) if r['split'] == 'development']
            bi = next(i for i, r in enumerate(bgs) if r['category'] == desc['category'])
            n, _ = sf.read(bgs[bi]['file'], dtype='float32')
            n = np.roll(n, (ti*1733+bi*2111) % len(n))
            n = np.tile(n, 1+3*RATE//len(n))[:3*RATE]
            x = full[a:a+3*RATE]
            gain = np.sqrt(np.mean(x*x)/(np.mean(n*n)*10**(desc['snr_db']/10)))
            for pan in (0., .8):
                stereo = np.column_stack((x+gain*n*(1+pan), x+gain*n*(1-pan)))
                stereo = np.column_stack((mono(stereo[:, 0], RATE, 11025),
                                          mono(stereo[:, 1], RATE, 11025)))
                stereo = stereo.astype(np.float32)
                for variant, query in [('mid', stereo.mean(1)), ('center', center_component(stereo, 11025))]:
                    tic = time.perf_counter()
                    m = lib.evidence(query, 3).discovery
                    correct = bool(m and m.audio_id == desc['audio_id']
                        and abs(m.offset_seconds-desc['expected_position']) <= .075)
                    rows.append(dict(key=desc['key'], pan=pan, variant=variant,
                        correct=correct, wrong=bool(m and not correct), ms=(time.perf_counter()-tic)*1000))
        emit(folder/'results.json', rows)
    finally:
        lib.db.close()


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['prepare', 'pilot', 'develop', 'evaluate', 'negative', 'equivalence', 'stream', 'spatial'])
    p.add_argument('--method', default='combined')
    p.add_argument('--limit', type=int, default=48)
    a = p.parse_args()
    if a.action == 'prepare':
        prepare()
    elif a.action == 'pilot':
        run_method(a.method, 'development', limit=a.limit, tag='pilot')
    else:
        globals()[a.action]()
