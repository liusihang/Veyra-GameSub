"""Build police banks with the existing radio fingerprint format, resumably.

Per-bank compressed preparation results live on NAS. A local SQLite workspace
avoids millions of SMB B-tree writes; only the completed library is delivered.
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import time

import numpy as np

from gamesub.config import Config
from gamesub.fingerprint import Library
from gamesub.police_fingerprint import OpusDecoder, fast_analyzer, load_asset_reader, preparation_mono, asset_ids
from gamesub.vendor.landmark import landmarks2hashes


def prepare(task):
    source, work, bank, cfg = task
    out = Path(work) / 'banks' / (bank['offset_hex'] + '.npz')
    if out.exists():
        with np.load(out) as d:
            if str(d['source_sha']) != bank['sha256'] or str(d['signature']) != cfg.signature():
                raise ValueError(f'Stale bank result: {out}')
            return bank['offset_hex'], len(d['sid']), len(d['fp']), float(d['seconds']), True
    blob = (Path(source) / bank['file']).read_bytes()
    if hashlib.sha256(blob).hexdigest() != bank['sha256']:
        raise ValueError(f'Source bank changed: {bank["file"]}')
    reader = load_asset_reader(source)
    entries = reader.streams(blob)
    assert len(entries) == bank['streams']
    decoder = OpusDecoder()
    analyzer = fast_analyzer(cfg.density)
    all_fp, digests, sids, samples = [], [], [], []
    for i, e in enumerate(entries):
        sid, count, rate, packets = e
        pcm = decoder.decode(e)
        digest = hashlib.sha256(pcm.tobytes() + rate.to_bytes(4, 'little')).digest()
        y = preparation_mono(pcm, rate, cfg.rate)
        z = landmarks2hashes(analyzer.peaks2landmarks(analyzer.find_peaks(y, cfg.rate)))
        fp = np.empty((len(z), 3), np.int32)
        fp[:, 0] = i
        fp[:, 1:] = z
        all_fp.append(fp)
        digests.append(np.frombuffer(digest, np.uint8))
        sids.append(sid)
        samples.append(count)
    seconds = sum(samples) / 32000
    temp = out.with_suffix('.partial')
    with temp.open('wb') as f:
        np.savez_compressed(f, fp=np.concatenate(all_fp), sid=np.array(sids, np.int32),
                            samples=np.array(samples, np.int32), sha=np.array(digests),
                            signature=cfg.signature(), source_sha=bank['sha256'], seconds=seconds)
    temp.replace(out)
    return bank['offset_hex'], len(entries), sum(map(len, all_fp)), seconds, False


def merge(source, work, output, scratch, banks, cfg):
    final = output / 'police-library.sqlite'
    if final.exists():
        raise FileExistsError(final)
    scratch.mkdir(parents=True, exist_ok=True)
    build = scratch / 'police-library.building.sqlite'
    if build.exists():
        raise FileExistsError(f'Inspect existing merge workspace: {build}')
    lib = Library(build, cfg)
    db = lib.db
    db.executescript('''PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
      PRAGMA cache_size=-262144; PRAGMA temp_store=MEMORY;
      DROP INDEX bytrack;
      CREATE TABLE unsorted(h INTEGER,n INTEGER,t INTEGER);
      CREATE TABLE aliases(id TEXT PRIMARY KEY,n INTEGER,voice_group TEXT,bank TEXT,sid TEXT,stream_index INTEGER);
    ''')
    canonical = {}
    n = total = hashes = zero_hash = collision_groups = collision_streams = 0
    start = time.monotonic()
    for j, bank in enumerate(banks):
        with np.load(work / 'banks' / (bank['offset_hex'] + '.npz')) as d:
            mapping, keep = [], []
            names = asset_ids(bank['offset_hex'], d['sid'])
            _, counts = np.unique(d['sid'], return_counts=True)
            collision_groups += int(np.count_nonzero(counts>1))
            collision_streams += int(counts[counts>1].sum())
            for i, (sid, count, digest) in enumerate(zip(d['sid'], d['samples'], d['sha'])):
                sid = int(sid)
                asset_id = names[i]
                digest = digest.tobytes()
                if digest in canonical:
                    track = canonical[digest]
                    keep.append(False)
                else:
                    n += 1
                    track = n
                    canonical[digest] = n
                    keep.append(True)
                    info = dict(voice_group=bank['group'], bank_offset_hex=bank['offset_hex'],
                                stream_id_hex=f'{sid:08x}', stream_index=i, pcm_sha256=digest.hex(), text_status='unmapped')
                    db.execute('INSERT INTO tracks VALUES(?,?,?,?,?)',
                               (n, asset_id, asset_id, int(count)/32000, json.dumps(info)))
                mapping.append(track)
                db.execute('INSERT INTO aliases VALUES(?,?,?,?,?,?)',
                           (asset_id, track, bank['group'], bank['offset_hex'], f'{sid:08x}', i))
            z = d['fp']
            if len(z):
                z = z[np.array(keep)[z[:, 0]]]
                ids = np.array(mapping)[z[:, 0]]
                db.executemany('INSERT INTO unsorted VALUES(?,?,?)',
                               ((int(h), int(k), int(t)) for k, (_, t, h) in zip(ids, z)))
            hashes += len(z)
            zero_hash += len(set(np.nonzero(keep)[0]) - set(d['fp'][:, 0]))
            total += len(mapping)
        db.commit()
        if j % 32 == 0 or j+1 == len(banks):
            print(json.dumps(dict(stage='merge', banks=j+1, total_banks=len(banks), streams=total,
                                  unique_pcm=n, hashes=hashes, elapsed=round(time.monotonic()-start, 1))), flush=True)
    print(json.dumps(dict(stage='sort', hashes=hashes)), flush=True)
    db.executescript('''INSERT OR IGNORE INTO fp SELECT h,n,t FROM unsorted ORDER BY h,n,t;
        DROP TABLE unsorted; CREATE INDEX bytrack ON fp(n); CREATE INDEX alias_n ON aliases(n);''')
    stats = dict(source_streams=total, unique_pcm_tracks=n, byte_identical_aliases=total-n,
                 zero_hash_tracks=zero_hash, fingerprints=db.execute('SELECT count(*) FROM fp').fetchone()[0],
                 stream_id_collision_groups=collision_groups, stream_id_collision_streams=collision_streams,
                 banks=len(banks), signature=cfg.signature())
    db.execute('INSERT INTO meta VALUES(?,?)', ('police_build', json.dumps(stats)))
    db.commit()
    print(json.dumps(dict(stage='vacuum')), flush=True)
    db.execute('VACUUM')
    db.close()
    return complete_library(build, output, cfg, stats)


def complete_library(build, output, cfg, stats):
    """Verify the completed DB sequentially and deliver a checked NAS copy."""
    final = output / 'police-library.sqlite'
    if final.exists():
        raise FileExistsError(final)
    db = sqlite3.connect(build.resolve().as_uri()+'?mode=ro', uri=True)
    db.execute('PRAGMA cache_size=-1048576')
    check = db.execute('PRAGMA quick_check').fetchone()[0]
    assert check == 'ok', check
    stats['sqlite_quick_check'] = check
    for table, key in [('tracks','unique_pcm_tracks'),('aliases','source_streams'),('fp','fingerprints')]:
        assert db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] == stats[key]
    missing = db.execute('SELECT count(*) FROM aliases LEFT JOIN tracks ON aliases.n=tracks.n WHERE tracks.n IS NULL').fetchone()[0]
    assert missing == 0
    stats['aliases_without_track'] = missing
    stats['database_bytes'] = build.stat().st_size
    db.close()
    temp = final.with_suffix('.partial')
    shutil.copyfile(build, temp)
    def sha(path):
        with path.open('rb') as f:
            return hashlib.file_digest(f, 'sha256').hexdigest()
    stats['database_sha256'] = sha(build)
    assert sha(temp) == stats['database_sha256']
    temp.replace(final)
    cfg.save(output / 'fingerprint-config.json')
    (output / 'build-summary.json').write_text(json.dumps(stats, indent=2) + '\n')
    print(json.dumps(dict(stage='complete', **stats)), flush=True)
    return stats


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--assets', type=Path, required=True)
    p.add_argument('--work', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--scratch', type=Path, required=True)
    p.add_argument('--workers', type=int, default=6)
    p.add_argument('--limit-banks', type=int)
    p.add_argument('--prepare-only', action='store_true')
    a = p.parse_args()
    cfg = Config()
    source = json.loads((a.assets / '原始音频包索引.json').read_text())
    banks = source['banks'][:a.limit_banks]
    (a.work / 'banks').mkdir(parents=True, exist_ok=True)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.work / 'build-input.json').write_text(json.dumps(dict(assets=str(a.assets), banks=len(banks),
        source_index_sha256=hashlib.sha256((a.assets/'原始音频包索引.json').read_bytes()).hexdigest(),
        config=cfg.__dict__, pid=os.getpid()), indent=2))
    start = time.monotonic()
    count = streams = hashes = 0
    with cf.ProcessPoolExecutor(a.workers) as pool:
        futures = [pool.submit(prepare, (str(a.assets), str(a.work), b, cfg)) for b in banks]
        for f in cf.as_completed(futures):
            bank, ns, nh, seconds, cached = f.result()
            count += 1
            streams += ns
            hashes += nh
            if count % 8 == 0 or count == len(banks):
                progress = dict(stage='prepare', banks=count, total_banks=len(banks), streams=streams,
                                hashes=hashes, elapsed=round(time.monotonic()-start, 1), last_bank=bank)
                print(json.dumps(progress), flush=True)
                (a.work/'progress.json').write_text(json.dumps(progress))
    if not a.prepare_only:
        merge(a.assets, a.work, a.out, a.scratch, banks, cfg)


if __name__ == '__main__':
    main()
