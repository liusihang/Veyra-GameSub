"""Convert the GameSub radio library to a full packed index with separate CHS/CHT cues."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3

import numpy as np

from gamesub.compact_postings import build
from gamesub.config import Config
from gamesub.resources import load_resources
from scripts.build_song_library import dump, sha
from scripts.compact_song_library import validate_representation


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)


def audio_revision(db):
    """Use the same acoustic identity as split_resource_pack.py."""
    digest = hashlib.sha256(db.execute("SELECT value FROM meta WHERE key='fingerprint'").fetchone()[0].encode())
    for row in db.execute('SELECT n,id,duration FROM tracks ORDER BY n'):
        digest.update((json.dumps(row, separators=(',', ':'))+'\n').encode())
    cursor = db.execute('SELECT h,n,t FROM fp ORDER BY h,n,t')
    while rows := cursor.fetchmany(250_000):
        digest.update(np.asarray(rows, dtype='<u4').tobytes())
    return digest.hexdigest()


CUES = ('SELECT t.id,c.a,c.b,c.src,c.zh,c.speaker FROM cue c JOIN tracks t ON t.n=c.n '
        'ORDER BY t.id,c.a,c.b,c.src,c.zh,c.speaker')
EXPORTED_CUES = 'SELECT audio_id,a,b,src,zh,speaker FROM subtitle_cue ORDER BY audio_id,a,b,src,zh,speaker'


def export_subtitles(source, destination, identity, revision):
    with closing(readonly(source)) as original, closing(sqlite3.connect(destination)) as out:
        if audio_revision(original) != identity:
            raise ValueError(f'Subtitle source has different audio IDs or fingerprints: {source}')
        out.executescript('CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);'
                          'CREATE TABLE subtitle_cue(audio_id TEXT,a REAL,b REAL,src TEXT,zh TEXT,speaker TEXT);'
                          'CREATE INDEX cue_time ON subtitle_cue(audio_id,a);')
        with out:
            out.executemany('INSERT INTO subtitle_cue VALUES(?,?,?,?,?,?)', original.execute(CUES))
            out.executemany('INSERT INTO meta VALUES(?,?)', [('resource_id', 'radio'),
                            ('audio_revision', identity), ('subtitle_revision', revision)])
        out.execute('VACUUM')
        if list(out.execute(EXPORTED_CUES)) != list(original.execute(CUES)):
            raise ValueError(f'Export differs from original captions: {source}')
        if out.execute('PRAGMA integrity_check').fetchone() != ('ok',):
            raise ValueError(f'Invalid subtitle SQLite file: {destination}')
        return dict(rows=out.execute('SELECT count(*) FROM subtitle_cue').fetchone()[0],
                    translated=out.execute("SELECT count(*) FROM subtitle_cue WHERE trim(zh)<>''").fetchone()[0],
                    source_sha256=sha(source), subtitle_rows_identical=True)


def make_pack(source, chs, cht, config, out):
    cfg = Config.load(config)
    with closing(readonly(source)) as original:
        source_meta = dict(original.execute('SELECT key,value FROM meta'))
        if source_meta.get('resource_id') != 'radio' or source_meta.get('fingerprint') != cfg.signature():
            raise ValueError('Expected the current split radio fingerprint database and its original configuration')
        identity = audio_revision(original)
        if source_meta.get('audio_revision') != identity:
            raise ValueError('The original radio audio revision does not match its fingerprint rows')
    out.mkdir(parents=True, exist_ok=False)
    source_hash = sha(source)
    index = build(source, out/'postings', cfg, source_hash, full_postings=True)
    metadata = out/'tracks.sqlite'
    with closing(readonly(source)) as original, closing(sqlite3.connect(metadata)) as small:
        original.backup(small)
        with small:
            small.execute('DROP TABLE fp')
            small.executemany('INSERT OR REPLACE INTO meta VALUES(?,?)', [
                ('fingerprint_storage', 'compact-packed32-full'), ('fingerprint_rows', str(index['source_rows']))])
        small.execute('VACUUM')
    index.update(binding='metadata_sha256', metadata_bytes=metadata.stat().st_size, metadata_sha256=sha(metadata))
    index.pop('source', None)   # The installed index does not use host paths.
    dump(out/'postings/index.json', index)
    shutil.copyfile(config, out/'engine.json')
    languages = {'zh-Hans': chs, 'zh-Hant': cht}
    translations = {language: f'subtitles.{language}.sqlite' for language in languages}
    proof = validate_representation(source, out, cfg)
    proof['subtitles'] = {language: export_subtitles(path, out/translations[language], identity, '2026-12-03-r3')
                          for language, path in languages.items()}
    row = dict(id='radio', enabled=True, revision='2026-12-04-compact-v1', backend='compact', priority=10,
               database='tracks.sqlite', config='engine.json', index='postings',
               subtitles={**translations, 'default': translations['zh-Hans']})
    dump(out/'resources.json', dict(version=1, resources=[row]))
    for language, expected in translations.items():
        resource, = load_resources(out/'resources.json', language)
        if resource.subtitles != (out/expected).resolve():
            raise ValueError(f'Wrong subtitle selected for {language}')
        library = resource.open()
        try:
            proof['tracks'] = len(library.tracks)
        finally:
            library.close()
    if sha(source) != source_hash:
        raise ValueError('Source database changed during conversion')
    proof.update(audio_revision=identity, source_sha256=source_hash, original_index_bytes=source.stat().st_size,
                 compact_index_bytes=metadata.stat().st_size+index['index_bytes'])
    dump(out/'representation-validation.json', proof)
    return proof


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('source', 'chs', 'cht', 'config', 'out'):
        parser.add_argument(f'--{flag}', type=Path, required=True)
    args = parser.parse_args()
    proof = make_pack(*(getattr(args, flag).resolve() for flag in ('source', 'chs', 'cht', 'config', 'out')))
    print(json.dumps({k: proof[k] for k in ('tracks', 'all_original_fingerprints_checked',
          'tuple_differences', 'subtitles', 'original_index_bytes', 'compact_index_bytes')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
