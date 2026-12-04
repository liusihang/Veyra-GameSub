"""Package all music fingerprints in packed arrays plus a small metadata DB."""
import argparse
import json
from pathlib import Path
import shutil
import sqlite3
import time

import numpy as np

from gamesub.compact_postings import CompactPostings, build
from gamesub.config import Config
from gamesub.resources import load_resources
from scripts.build_song_library import dump, sha


def validate_representation(source, package, cfg):
    db = sqlite3.connect(source.resolve().as_uri()+'?mode=ro', uri=True)
    metadata = package/'tracks.sqlite'
    index = CompactPostings(package/'postings', metadata, cfg)
    small = sqlite3.connect(metadata.resolve().as_uri()+'?mode=ro', uri=True)
    assert db.execute('SELECT * FROM tracks ORDER BY n').fetchall() == small.execute('SELECT * FROM tracks ORDER BY n').fetchall()
    assert small.execute("SELECT name FROM sqlite_master WHERE name='fp'").fetchone() is None
    assert small.execute('PRAGMA integrity_check').fetchone() == ('ok',)
    position = 0
    cursor = db.execute('SELECT h,n,t FROM fp ORDER BY h,n,t')
    while rows := cursor.fetchmany(250000):
        original = np.asarray(rows, dtype=np.uint32)
        packed = index.packed[position:position+len(original)]
        assert np.array_equal(packed >> index.frame_bits, original[:, 1])
        assert np.array_equal(packed & index.frame_mask, original[:, 2])
        offsets = np.arange(position, position+len(original), dtype=np.uint32)
        assert np.all(index.offsets[original[:, 0]] <= offsets)
        assert np.all(offsets < index.offsets[original[:, 0]+1])
        position += len(original)
    assert position == len(index.packed) == index.meta['source_rows']
    rng = np.random.default_rng(2026120417)
    samples = set(rng.choice(len(index.counts), 800, replace=False).tolist())
    for mask in [(index.counts>0)&(index.counts<=cfg.max_postings), index.counts>cfg.max_postings,
                 index.counts==cfg.max_postings, index.counts==cfg.max_postings+1]:
        choices = np.flatnonzero(mask)
        samples.update(rng.choice(choices, min(100,len(choices)), replace=False).tolist())
    for h in samples:
        rows = db.execute('SELECT n,t FROM fp WHERE h=? LIMIT ?', (h,cfg.max_postings+1)).fetchall()
        expected = [] if len(rows)>cfg.max_postings else [list(row) for row in rows]
        assert index.lookup(h).tolist() == expected,h
    rows = small.execute('SELECT n,duration FROM tracks ORDER BY n').fetchall()
    reference_checks = []
    for n,duration in rows[::40]:
        center = round(duration*.5*cfg.rate/256)
        a,b = center,center+round(6*cfg.rate/256)
        expected = db.execute('SELECT t,h FROM fp WHERE n=? AND t BETWEEN ? AND ?', (n,a,b)).fetchall()
        assert index.reference_rows(n,a,b).tolist() == [list(row) for row in expected]
        reference_checks.append(dict(n=n,rows=len(expected)))
    small.close();db.close()
    return dict(complete=True,all_original_fingerprints_checked=position,tuple_differences=0,
                capped_lookup_checks=len(samples),lookup_differences=0,
                reference_range_checks=reference_checks,reference_differences=0,
                metadata_track_rows_identical=True,full_postings_preserved=True,
                full_sqlite_required_at_runtime=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--work', type=Path, required=True)
    args = parser.parse_args()
    source = args.source.resolve()
    work = args.work.resolve()
    package = work/'music-pack'
    assert not package.exists(),package
    package.mkdir(parents=True)
    cfg = Config.load(source/'engine.json')
    full = source/'fingerprints.sqlite'
    expected = json.loads((source/'package-verification.json').read_text())['files']['fingerprints.sqlite']['sha256']
    assert sha(full) == expected
    started = time.monotonic()
    index = build(full,package/'postings',cfg,expected,full_postings=True)
    metadata = package/'tracks.sqlite'
    original = sqlite3.connect(full.as_uri()+'?mode=ro',uri=True)
    small = sqlite3.connect(metadata)
    original.backup(small)
    small.execute('DROP TABLE fp')
    with small:
        small.executemany('INSERT OR REPLACE INTO meta VALUES(?,?)',[
            ('fingerprint_storage','compact-packed32-full'),
            ('fingerprint_rows',str(index['source_rows']))])
    small.execute('VACUUM')
    small.close();original.close()
    index.update(binding='metadata_sha256',metadata_bytes=metadata.stat().st_size,
                 metadata_sha256=sha(metadata))
    dump(package/'postings/index.json',index)
    for name in ['engine.json','subtitles.zh-Hans.sqlite','metadata.json','recordings.tsv',
                 'removed-duplicate-recordings.json','full-length-coverage.json','stock-compatibility.json']:
        shutil.copy2(source/name,package/name)
    document = json.loads((source/'resources.json').read_text())
    document['resources'][0].update(backend='compact',database='tracks.sqlite',index='postings',
                                   revision='2026-12-04-full-original-compact-v3')
    dump(package/'resources.json',document)
    summary = json.loads((source/'summary.json').read_text())
    summary.update(storage='compact-packed32-full',source_sqlite_sha256=expected,
                   source_sqlite_bytes=full.stat().st_size,metadata_bytes=metadata.stat().st_size,
                   posting_bytes=index['index_bytes'],full_sqlite_required_at_runtime=False,
                   query_analyzer='stock',numba_required_at_runtime=False)
    dump(package/'summary.json',summary)
    proof = validate_representation(full,package,cfg)
    proof['subtitle_database_identical'] = sha(package/'subtitles.zh-Hans.sqlite') == sha(source/'subtitles.zh-Hans.sqlite')
    assert proof['subtitle_database_identical']
    lib = load_resources(package/'resources.json')[0].open()
    assert len(lib.by_id)==798
    lib.close()
    assert sha(full)==expected
    dump(package/'representation-validation.json',proof)
    dump(work/'build-completion.json',dict(complete=True,package=str(package),
         original_runtime_bytes=full.stat().st_size+(source/'subtitles.zh-Hans.sqlite').stat().st_size,
         compact_runtime_bytes=metadata.stat().st_size+index['index_bytes']+(package/'subtitles.zh-Hans.sqlite').stat().st_size,
         full_fingerprints=index['source_rows'],build_seconds=time.monotonic()-started))
    print((work/'build-completion.json').read_text(),flush=True)


if __name__ == '__main__':
    main()
