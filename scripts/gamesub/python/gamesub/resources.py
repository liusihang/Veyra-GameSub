"""Versioned, independent recognition resources and optional subtitle language packs."""
from dataclasses import dataclass, replace
import json
from pathlib import Path
import sqlite3

from .config import Config
from .fingerprint import Library


@dataclass(frozen=True)
class Resource:
    id: str
    database: Path
    config: Config
    backend: str = 'landmark'
    subtitles: Path | None = None
    index: Path | None = None
    references: Path | None = None
    priority: int = 0
    revision: str = ''
    conversations: Path | None = None
    police_metadata: Path | None = None

    def open(self):
        # SQLite connections belong to the recognition thread that opens them.
        if self.backend == 'landmark':
            lib = Library(self.database, self.config, readonly=True)
        elif self.backend in ('compact', 'police_target'):
            from .compact_postings import CompactPostings, CompactLibrary
            posting = CompactPostings(self.index, self.database, self.config)
            if self.backend == 'compact':
                lib = CompactLibrary(self.database, self.config, posting)
            else:
                from .target_fingerprint import TargetLibrary, AssetReferences
                lib = TargetLibrary(self.database, self.config, posting_index=posting)
                try:
                    lib.references = AssetReferences(lib.db, self.references, self.config.rate)
                except BaseException:
                    lib.close()
                    raise
        else:
            raise ValueError(f'Unknown recognition backend: {self.backend}')
        try:
            if not lib.tracks:
                raise ValueError(f'Empty resource: {self.id}')
            if self.subtitles:
                db = sqlite3.connect(self.subtitles.as_uri()+'?mode=ro', uri=True)
                lib.subtitle_db = db
                expected = lib.db.execute("SELECT value FROM meta WHERE key='resource_id'").fetchone()
                actual = db.execute("SELECT value FROM meta WHERE key='resource_id'").fetchone()
                if expected is None or actual != expected:
                    raise ValueError(f'Subtitle resource differs: {self.id}')
                generation = lib.db.execute("SELECT value FROM meta WHERE key='audio_revision'").fetchone()
                if generation is None or db.execute("SELECT value FROM meta WHERE key='audio_revision'").fetchone() != generation:
                    raise ValueError(f'Subtitle audio revision differs: {self.id}')
            if self.police_metadata:
                from .police_metadata import PoliceCatalog
                lib.police_metadata = PoliceCatalog(self.police_metadata)
            if self.conversations:
                if self.backend != 'landmark':
                    raise ValueError('NPC conversations require the landmark backend')
                from .conversation import ConversationCatalog
                lib.conversations = ConversationCatalog.load(self.conversations, lib)
            return lib
        except BaseException:
            lib.close()
            raise


def load_resources(path, language='zh-Hans'):
    path = Path(path).resolve()
    document = json.loads(path.read_text('utf-8'))
    if document.get('version') != 1 or not isinstance(document.get('resources'), list):
        raise ValueError('Resource manifest requires version=1 and resources[]')
    output, ids = [], set()
    for row in document['resources']:
        rid = row['id']
        if not isinstance(rid, str) or not rid or rid in ids:
            raise ValueError('Resource IDs must be nonempty and unique')
        ids.add(rid)
        if type(row.get('enabled', True)) is not bool:
            raise ValueError('enabled must be a boolean')
        if not row.get('enabled', True):
            continue
        def location(value):
            if isinstance(value, dict):
                value = value.get(language) or value.get('default')
                if value is None:
                    raise ValueError(f'{rid}: no resource for {language}')
            if not isinstance(value, str) or not value:
                raise ValueError(f'{rid}: missing resource path')
            result = (path.parent/value).resolve()
            if not result.exists():
                raise FileNotFoundError(result)
            return result
        cfg = Config.load(location(row['config'])) if isinstance(row.get('config'), str) else Config(**row.get('config', {}))
        backend = row.get('backend', 'landmark')
        if backend not in ('landmark', 'compact', 'police_target'):
            raise ValueError(f'Unknown recognition backend: {backend}')
        output.append(Resource(rid, location(row['database']), cfg, backend,
                               location(row['subtitles']) if row.get('subtitles') else None,
                               location(row['index']) if backend != 'landmark' else None,
                               location(row['references']) if backend == 'police_target' else None,
                               int(row.get('priority', 0)), str(row.get('revision', '')),
                               location(row['conversations']) if row.get('conversations') else None,
                               location(row['police_metadata']) if row.get('police_metadata') else None))
    if not output or len(output) > 8:
        raise ValueError('Enable between 1 and 8 recognition resources')
    return output


def capture_config(resources):
    # Capture cadence covers all modules; each worker applies its own rate/window.
    return replace(resources[0].config, window=max(r.config.window for r in resources),
                   interval=min(r.config.interval for r in resources),
                   warmup=min(r.config.warmup for r in resources))
