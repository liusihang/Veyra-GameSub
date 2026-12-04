"""RadioSub lyric collaboration: game recordings, reviewable edits, SQLite storage."""
from __future__ import annotations

import argparse
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import csv
from hashlib import sha256
import hmac
import ipaddress
import io
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import time
from typing import Literal
import uuid
import zipfile

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent.parent
DEFAULT_SOURCE = Path('/Volumes/sata12T/GTA6Video/outputs/GameSub-歌曲歌词初转-2026-12-03')
UNCERTAIN = re.compile(r'待核|听不清|无法辨|难以辨|unclear|inaudible', re.I)
INTERNAL_REVIEW_MARKER = re.compile(
    r'[\[【](?:时间|原词|词义|歌词听辨|译词|词句)?待(?:复)?核[\]】]|'
    r'[，,]\s*词句待(?:复)?核(?=[\]】])')
VOTE_THRESHOLD = 3
VOTE_COUNT_SQL = '''(SELECT count(*) FROM track_votes v WHERE v.track_id=t.id
    AND v.baseline_id=t.baseline_id AND v.revision=t.revision)'''
SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
 id TEXT PRIMARY KEY, title TEXT NOT NULL, artist TEXT NOT NULL,
 duration_ms INTEGER NOT NULL, initial_cues TEXT NOT NULL, cues TEXT NOT NULL,
 revision INTEGER NOT NULL DEFAULT 0, source_label TEXT NOT NULL,
 reference_url TEXT, exclusion_reason TEXT NOT NULL DEFAULT '',
 lyrics_checked INTEGER NOT NULL DEFAULT 0, timing_checked INTEGER NOT NULL DEFAULT 0,
 audio_path TEXT, vocals_path TEXT, uncertain_count INTEGER NOT NULL DEFAULT 0,
 cue_count INTEGER NOT NULL DEFAULT 0,
 baseline_id TEXT NOT NULL DEFAULT '',
 review_policy TEXT NOT NULL DEFAULT '',
 lyric_reference TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS submissions (
 id TEXT PRIMARY KEY, track_id TEXT NOT NULL REFERENCES tracks(id),
 base_revision INTEGER NOT NULL, base_cues TEXT NOT NULL, cues TEXT NOT NULL,
 author TEXT NOT NULL, note TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
 created_at TEXT NOT NULL, reviewed_at TEXT, reviewer_note TEXT NOT NULL DEFAULT '',
 accepted_revision INTEGER, kind TEXT NOT NULL DEFAULT 'edit',
 review_policy TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS submissions_track ON submissions(track_id, created_at);
CREATE INDEX IF NOT EXISTS submissions_status ON submissions(status, created_at);
CREATE TABLE IF NOT EXISTS track_votes (
 track_id TEXT NOT NULL REFERENCES tracks(id), baseline_id TEXT NOT NULL,
 revision INTEGER NOT NULL, voter_key TEXT NOT NULL, created_at TEXT NOT NULL,
 PRIMARY KEY (track_id,baseline_id,revision,voter_key)
);
"""


@dataclass
class Settings:
    source: Path = DEFAULT_SOURCE
    state: Path = PROJECT / 'local/lyric-collab'
    frontend: Path = HERE / 'frontend/dist'
    subtitle_dir: Path | None = None
    sample_limit: int | None = 12

    @property
    def database(self):
        return self.state / 'collaboration.sqlite3'


def now():
    return datetime.now(timezone.utc).isoformat()


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def lyric_text(text):
    """Keep source annotations internal, without changing actual lyric wording."""
    if not INTERNAL_REVIEW_MARKER.search(text):
        return text
    return '\n'.join(line for original in text.split('\n')
                     if (line := INTERNAL_REVIEW_MARKER.sub('', original).strip()))


def lyric_cues(cues):
    return [{**cue, 'text': lyric_text(cue['text']),
             'translation': lyric_text(cue.get('translation', ''))} for cue in cues]


@contextmanager
def connection(settings):
    db = sqlite3.connect(settings.database, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize(settings):
    settings.state.mkdir(parents=True, exist_ok=True)
    with connection(settings) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript(SCHEMA)
        columns = {r['name'] for r in db.execute('PRAGMA table_info(tracks)')}
        if 'baseline_id' not in columns:
            db.execute("ALTER TABLE tracks ADD COLUMN baseline_id TEXT NOT NULL DEFAULT ''")
        if 'lyric_reference' not in columns:
            db.execute("ALTER TABLE tracks ADD COLUMN lyric_reference TEXT NOT NULL DEFAULT ''")
        for table in ['tracks', 'submissions']:
            columns = {r['name'] for r in db.execute(f'PRAGMA table_info({table})')}
            if 'review_policy' not in columns:
                db.execute(f"ALTER TABLE {table} ADD COLUMN review_policy TEXT NOT NULL DEFAULT ''")
    for filename in ['reviewer-key.txt', 'voting-key.txt']:
        token_file = settings.state / filename
        if not token_file.exists():
            fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w') as f:
                f.write(secrets.token_urlsafe(32) + '\n')
    return (settings.state / 'reviewer-key.txt').read_text().strip()


def parse_srt(text, track_id, bilingual=False):
    cues = []
    for block in re.split(r'\n\s*\n', text.strip().replace('\r\n', '\n')):
        lines = block.strip().splitlines()
        stamp = next((i for i, line in enumerate(lines) if '-->' in line), None)
        if stamp is None:
            continue
        numbers = re.findall(r'(\d+):(\d+):(\d+)[,.](\d+)', lines[stamp])
        if len(numbers) != 2:
            raise ValueError(f'{track_id}: invalid SRT timestamp')
        times = [(int(h) * 3600 + int(m) * 60 + int(s)) * 1000 + int(ms.ljust(3, '0')[:3])
                 for h, m, s, ms in numbers]
        body = [x.strip() for x in lines[stamp + 1:] if x.strip()]
        translation = body[0] if bilingual and len(body) > 1 else ''
        original = '\n'.join(body[1:] if translation else body)
        if not original:
            continue
        cues.append(dict(id=f'{track_id}-{len(cues)+1:04d}', start_ms=times[0], end_ms=times[1],
                         text=original, translation=translation,
                         uncertain=bool(UNCERTAIN.search(original + translation))))
    return cues


def probe_audio_duration(path):
    if not path.is_file():
        raise RuntimeError(f'找不到对应游戏原音：{path}')
    result = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                             '-of', 'json', str(path)], capture_output=True, text=True,
                            timeout=30, check=True)
    return round(float(json.loads(result.stdout)['format']['duration']) * 1000)


def seed_catalog(settings, replace_unedited=False):
    """Import an explicit SRT collection, or Qwen samples. Preserve collaboration work."""
    with connection(settings) as db:
        existing = db.execute('SELECT count(*) FROM tracks').fetchone()[0]
        if existing and not replace_unedited:
            return None
        if existing and (db.execute('SELECT count(*) FROM submissions').fetchone()[0] or
                         db.execute('SELECT count(*) FROM track_votes').fetchone()[0] or
                         db.execute('SELECT count(*) FROM tracks WHERE revision>0').fetchone()[0]):
            raise RuntimeError('网站已有提交或修订或投票，不能整体更换底稿；现有数据保持不变')
    qwen = settings.source / '歌曲Qwen全量重转-2026-12-03'
    bilingual = settings.subtitle_dir
    exclusions = {}
    p = bilingual.parent / '排除清单.json' if bilingual else None
    if p and p.exists():
        data = json.loads(p.read_text())
        rows = data if isinstance(data, list) else data.get('records', data.get('excluded', []))
        for item in rows:
            if isinstance(item, dict):
                exclusions[item.get('id', '')] = item.get('reason', item.get('exclude_reason', '特殊录音，待确认'))
    records = sorted((qwen / '逐录音').glob('*.json'))
    if not records:
        raise RuntimeError(f'No game recording catalog at {qwen}')
    if bilingual:
        subtitles = {p.stem: p for p in sorted(bilingual.glob('*.srt'))}
        if not subtitles:
            raise RuntimeError(f'指定目录没有 SRT 文件：{bilingual}')
        metadata = {p.stem: p for p in records}
        unknown = sorted(subtitles.keys() - metadata.keys())
        if unknown:
            raise RuntimeError(f'以下字幕无法匹配游戏录音元数据：{", ".join(unknown)}')
        # Never fill gaps in an explicitly selected delivery with an older draft.
        records = [metadata[rid] for rid in sorted(subtitles)]
    if settings.sample_limit:
        records = records[:settings.sample_limit]
    selected_ids = {p.stem for p in records}
    durations = {}
    if bilingual:
        ids = [p.stem for p in records]
        with ThreadPoolExecutor(max_workers=4) as pool:
            values = pool.map(probe_audio_duration, [settings.source / 'original' / f'{rid}.opus' for rid in ids])
            durations = dict(zip(ids, values))
    timing_audit = {}
    evidence = bilingual.parent / 'cues.tsv' if bilingual else None
    summary = bilingual.parent / 'summary.json' if bilingual else None
    review_policy = (json.loads(summary.read_text()).get('delivery_policy', {}).get('version', '')
                     if summary and summary.is_file() else '')
    has_timing_audit = bool(evidence and evidence.is_file())
    if has_timing_audit:
        with evidence.open(encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f, delimiter='\t')
            required = {'id', 'cue', 'status', 'new_start', 'new_end'}
            if not required.issubset(reader.fieldnames or []):
                raise ValueError('逐句声学记录缺少必要字段，不能可靠关联待核标记')
            for row in reader:
                if row['id'] not in selected_ids:
                    continue
                key = (row['id'], int(row['cue']))
                if key in timing_audit:
                    raise ValueError(f'重复的逐句声学记录：{key}')
                timing_audit[key] = row
    imported = []
    for path in records:
        rec = json.loads(path.read_text())
        rid = rec['id']
        if not re.fullmatch(r'[a-f0-9]{8}', rid):
            raise ValueError(f'Invalid game recording ID: {rid}')
        initial = bilingual / f'{rid}.srt' if bilingual else None
        source_label = '双语字幕底稿 · 待人工核对'
        if initial and initial.exists():
            raw = initial.read_bytes()
            cues = parse_srt(raw.decode('utf-8-sig'), rid, bilingual=True)
            if has_timing_audit:
                source_label = ('当前修复版基准 · 明确问题复核' if review_policy
                                else '声学对齐修复底稿 · 待人工核对')
                for number, cue in enumerate(cues, 1):
                    row = timing_audit.pop((rid, number), None)
                    if row is None:
                        raise ValueError(f'{rid} 第 {number} 句缺少逐句声学记录')
                    if any(abs(cue[field] - round(float(row[column]) * 1000)) > 1
                           for field, column in [('start_ms', 'new_start'), ('end_ms', 'new_end')]):
                        raise ValueError(f'{rid} 第 {number} 句与声学记录的交付时间不一致')
                    if review_policy:
                        if row['status'] not in {'ready', 'repaired', 'review_required'}:
                            raise ValueError(f'{rid} 第 {number} 句不是当前交付口径的状态')
                        cue['uncertain'] = row['status'] == 'review_required'
                    else:
                        cue['uncertain'] = cue['uncertain'] or row['status'] == 'review'
        elif rid in exclusions:
            cues = []
            source_label = '器乐或特殊录音 · 可补充核对'
        else:
            initial = qwen / 'srt' / f'{rid}.srt'
            cues = parse_srt(initial.read_text(encoding='utf-8-sig'), rid) if initial.exists() else []
            source_label = 'Qwen 转录底稿 · 待人工核对'
        baseline_id = sha256(initial.read_bytes()).hexdigest()[:24] if initial and initial.is_file() else ''
        ref_path = qwen / '原词对照/逐录音' / f'{rid}.json'
        ref = json.loads(ref_path.read_text()) if ref_path.exists() else {}
        duration = durations.get(rid, round(rec['duration_seconds'] * 1000))
        validate_cues(cues, duration)
        audio = settings.source / 'original' / f'{rid}.opus'
        vocals = settings.source / 'vocals' / f'{rid}.flac'
        if bilingual and not audio.is_file():
            raise RuntimeError(f'{rid} 找不到对应游戏原音：{audio}')
        imported.append((rid, rec['title'], rec['artist'], duration, dumps(cues), dumps(cues),
                         source_label, ref.get('reference_url'), exclusions.get(rid, ''),
                         str(audio) if audio.is_file() else None,
                         str(vocals) if vocals.is_file() else None,
                         sum(c['uncertain'] for c in cues), len(cues), baseline_id, review_policy))
    if timing_audit:
        raise ValueError('逐句声学记录中存在无法关联到指定字幕的行')
    backup = None
    with connection(settings) as db:
        if existing:
            folder = settings.state / 'backups'
            folder.mkdir(exist_ok=True)
            backup = folder / f'catalogue-before-replace-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}.sqlite3'
            with sqlite3.connect(backup) as snapshot:
                db.backup(snapshot)
        db.execute('BEGIN IMMEDIATE')
        if existing:
            if (db.execute('SELECT count(*) FROM submissions').fetchone()[0] or
                    db.execute('SELECT count(*) FROM track_votes').fetchone()[0] or
                    db.execute('SELECT count(*) FROM tracks WHERE revision>0').fetchone()[0]):
                raise RuntimeError('导入期间网站产生了提交、修订或投票，已取消整体替换')
            db.execute('DELETE FROM tracks')
        db.executemany('''INSERT INTO tracks
          (id,title,artist,duration_ms,initial_cues,cues,source_label,reference_url,exclusion_reason,
           audio_path,vocals_path,uncertain_count,cue_count,baseline_id,review_policy) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', imported)
    return dict(imported=len(imported), with_cues=sum(bool(r[12]) for r in imported),
                cue_count=sum(r[12] for r in imported), uncertain_cues=sum(r[11] for r in imported),
                with_audio=sum(bool(r[9]) for r in imported), with_vocals=sum(bool(r[10]) for r in imported),
                backup=str(backup) if backup else None)


class Cue(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(min_length=1, max_length=80, pattern=r'^[a-zA-Z0-9_-]+$')
    start_ms: int = Field(ge=0, strict=True)
    end_ms: int = Field(gt=0, strict=True)
    text: str = Field(min_length=0, max_length=4000)
    translation: str = Field(default='', max_length=4000)
    uncertain: bool = False


class Proposal(BaseModel):
    model_config = ConfigDict(extra='forbid')
    base_revision: int = Field(ge=0)
    baseline_id: str = Field(default='', max_length=64)
    review_policy: str = Field(default='', max_length=80)
    author: str = Field(min_length=1, max_length=40)
    note: str = Field(default='', max_length=2000)
    cues: list[Cue] = Field(max_length=3000)


class Review(BaseModel):
    action: Literal['accept', 'reject']
    note: str = Field(default='', max_length=2000)
    lyrics_checked: bool = False
    timing_checked: bool = False


class Login(BaseModel):
    key: str = Field(min_length=1, max_length=200)


class VoteVersion(BaseModel):
    model_config = ConfigDict(extra='forbid')
    baseline_id: str = Field(default='', max_length=64)
    revision: int = Field(ge=0)


class VoteConfirmation(VoteVersion):
    lyrics_checked: Literal[True]
    timing_checked: Literal[True]


def validate_cues(cues, duration, inherited_cues=()):
    ids = set()
    last_end = 0
    inherited_empty = {c['id']: c for c in inherited_cues
                       if c['text'] == '' and c.get('translation', '') == ''}
    for i, c in enumerate(cues):
        if c['id'] in ids:
            raise ValueError(f'第 {i+1} 句的标识重复')
        ids.add(c['id'])
        prior = inherited_empty.get(c['id'])
        unchanged_empty = (prior is not None and c['text'] == '' and c.get('translation', '') == ''
                           and c['start_ms'] == prior['start_ms'] and c['end_ms'] == prior['end_ms'])
        if not c['text'].strip() and (c['text'] != '' or not (c['uncertain'] or unchanged_empty)):
            raise ValueError(f'第 {i+1} 句缺少原语歌词')
        if not 0 <= c['start_ms'] < c['end_ms'] <= duration:
            raise ValueError(f'第 {i+1} 句的时间超出录音范围，或结束早于开始')
        if c['start_ms'] < last_end:
            raise ValueError(f'第 {i+1} 句与上一句重叠，请调整边界')
        last_end = c['end_ms']


def get_track(db, rid):
    row = db.execute(f'SELECT t.*, {VOTE_COUNT_SQL} vote_count FROM tracks t WHERE t.id=?', (rid,)).fetchone()
    if row is None:
        raise HTTPException(404, '没有这个游戏录音')
    return row


def public_track(row, detail=False):
    fields = ['id', 'title', 'artist', 'duration_ms', 'revision', 'source_label', 'reference_url',
              'exclusion_reason', 'lyrics_checked', 'timing_checked', 'uncertain_count', 'cue_count', 'baseline_id', 'review_policy']
    out = {k: row[k] for k in fields}
    votes = row['vote_count'] if 'vote_count' in row.keys() else 0
    community = votes >= VOTE_THRESHOLD
    manual = bool(row['lyrics_checked'] and row['timing_checked'])
    out.update(vote_count=votes, vote_threshold=VOTE_THRESHOLD,
               verification_source='community' if community else 'reviewer' if manual else None,
               lyrics_checked=bool(row['lyrics_checked'] or community),
               timing_checked=bool(row['timing_checked'] or community))
    out.update(audio_available=bool(row['audio_path']), vocals_available=bool(row['vocals_path']))
    if detail:
        out['cues'] = lyric_cues(json.loads(row['cues']))
        out['lyric_reference'] = json.loads(row['lyric_reference']) if row['lyric_reference'] else None
    if 'pending_count' in row.keys():
        out['pending_count'] = row['pending_count']
    return out


def public_submission(row, detail=False):
    out = {k: row[k] for k in row.keys() if k not in ('cues', 'base_cues')}
    if detail:
        out['cues'] = lyric_cues(json.loads(row['cues']))
        out['base_cues'] = lyric_cues(json.loads(row['base_cues']))
    return out


def stamp(ms, lrc=False):
    h, rest = divmod(ms, 3600000)
    m, rest = divmod(rest, 60000)
    s, milli = divmod(rest, 1000)
    if lrc:
        return f'{h*60+m:02d}:{s:02d}.{milli//10:02d}'
    return f'{h:02d}:{m:02d}:{s:02d},{milli:03d}'


def make_srt(cues, bilingual=False):
    blocks = []
    for c in lyric_cues(cues):
        if not c['text'].strip():
            continue
        text = c['text']
        if bilingual and c.get('translation'):
            text = c['translation'] + '\n' + text
        blocks.append(f'{len(blocks)+1}\n{stamp(c["start_ms"])} --> {stamp(c["end_ms"])}\n{text}')
    return '\n\n'.join(blocks) + ('\n' if blocks else '')


def create_app(settings=None):
    settings = settings or Settings()
    reviewer_key = initialize(settings)
    voting_key = (settings.state / 'voting-key.txt').read_bytes().strip()
    app = FastAPI(title='RadioSub 歌词共校', docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    sessions = {}
    attempts = defaultdict(deque)

    def voter_key(request):
        # The ASGI peer is authoritative. Forwarded headers are handled only by
        # Uvicorn when an explicitly trusted reverse proxy is configured.
        try:
            address = ipaddress.ip_address(request.client.host)
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                address = address.ipv4_mapped
        except (ValueError, AttributeError):
            return None
        return hmac.new(voting_key, address.packed, sha256).hexdigest()

    def vote_status(db, row, request):
        key = voter_key(request)
        voted = bool(key and db.execute('''SELECT 1 FROM track_votes
            WHERE track_id=? AND baseline_id=? AND revision=? AND voter_key=?''',
            (row['id'], row['baseline_id'], row['revision'], key)).fetchone())
        public = public_track(row)
        return dict(count=public['vote_count'], required=VOTE_THRESHOLD, voted=voted,
                    completed=public['lyrics_checked'] and public['timing_checked'],
                    lyrics_checked=public['lyrics_checked'], timing_checked=public['timing_checked'],
                    verification_source=public['verification_source'], baseline_id=row['baseline_id'],
                    revision=row['revision'], can_vote=bool(key and row['cue_count'] and row['audio_path']))

    def vote_version(row, body):
        if row['revision'] != body.revision or row['baseline_id'] != body.baseline_id:
            raise HTTPException(409, '歌词底稿或修订已更新，请重新核对当前版本后投票')

    def rate_limit(request, bucket, maximum, seconds=60):
        ip = request.client.host if request.client else 'unknown'
        key = (bucket, ip)
        queue = attempts[key]
        t = time.monotonic()
        while queue and queue[0] < t - seconds:
            queue.popleft()
        if len(queue) >= maximum:
            raise HTTPException(429, '操作太频繁，请稍后再试')
        queue.append(t)
        if len(attempts) > 10000:
            stale = [k for k, q in attempts.items() if not q or q[-1] < t - 600]
            for k in stale:
                del attempts[k]

    def require_reviewer(request):
        token = request.cookies.get('radiosub_reviewer', '')
        if sessions.get(token, 0) < time.time():
            raise HTTPException(401, '请先进入审核模式')

    @app.middleware('http')
    async def request_boundary(request, call_next):
        if request.method in {'POST', 'PUT', 'DELETE', 'PATCH'}:
            origin = request.headers.get('origin')
            if origin and origin != str(request.base_url).rstrip('/'):
                return JSONResponse({'detail': '不接受其他网站发起的修改请求'}, status_code=403)
            if int(request.headers.get('content-length', '0')) > 2_000_000:
                return JSONResponse({'detail': '提交内容过大'}, status_code=413)
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'same-origin'
        response.headers['X-Frame-Options'] = 'DENY'
        if request.url.path.startswith('/api/') and '/audio/' not in request.url.path:
            response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/api/health')
    def health():
        with connection(settings) as db:
            count = db.execute('SELECT count(*) FROM tracks').fetchone()[0]
        return {'ok': True, 'recordings': count}

    @app.get('/api/stats')
    def stats():
        with connection(settings) as db:
            counts = dict(db.execute(f'''SELECT count(*) total,
                sum(cue_count>0) with_cues,
                sum(CASE WHEN NOT ((lyrics_checked AND timing_checked) OR vote_count>=?) THEN uncertain_count ELSE 0 END) uncertain_cues,
                sum(uncertain_count>0 AND NOT ((lyrics_checked AND timing_checked) OR vote_count>=?)) uncertain_tracks,
                sum((lyrics_checked AND timing_checked) OR vote_count>=?) completed,
                sum(audio_path IS NOT NULL) with_audio
                FROM (SELECT t.*, {VOTE_COUNT_SQL} vote_count FROM tracks t)''',
                (VOTE_THRESHOLD, VOTE_THRESHOLD, VOTE_THRESHOLD)).fetchone())
            counts.update(dict(db.execute('''SELECT sum(status='pending') pending,
                sum(status='accepted' AND kind='edit') accepted,
                count(DISTINCT CASE WHEN status='accepted' AND kind='edit' THEN author END) contributors
                FROM submissions''').fetchone()))
        return {k: v or 0 for k, v in counts.items()}

    @app.get('/api/tracks')
    def tracks():
        with connection(settings) as db:
            rows = db.execute(f'''SELECT t.*, {VOTE_COUNT_SQL} vote_count, (SELECT count(*) FROM submissions s
                WHERE s.track_id=t.id AND s.status='pending') pending_count
                FROM tracks t ORDER BY t.artist COLLATE NOCASE, t.title COLLATE NOCASE''').fetchall()
        return [public_track(r) for r in rows]

    @app.get('/api/tracks/{rid}')
    def track(rid: str, request: Request):
        with connection(settings) as db:
            row = get_track(db, rid)
            history = db.execute('''SELECT * FROM submissions WHERE track_id=?
                ORDER BY created_at DESC LIMIT 30''', (rid,)).fetchall()
            voting = vote_status(db, row, request)
        out = public_track(row, detail=True)
        out['history'] = [public_submission(s) for s in history]
        out['voting'] = voting
        return out

    @app.get('/api/tracks/{rid}/votes')
    def votes(rid: str, request: Request):
        with connection(settings) as db:
            return vote_status(db, get_track(db, rid), request)

    @app.post('/api/tracks/{rid}/votes')
    def confirm_vote(rid: str, body: VoteConfirmation, request: Request):
        rate_limit(request, 'vote', 60)
        key = voter_key(request)
        if not key:
            raise HTTPException(400, '无法识别当前连接的 IP，暂时不能投票')
        with connection(settings) as db:
            db.execute('BEGIN IMMEDIATE')
            row = get_track(db, rid)
            vote_version(row, body)
            if not row['cue_count'] or not row['audio_path']:
                raise HTTPException(422, '这首录音还没有可核对的歌词或音频')
            db.execute('''INSERT OR IGNORE INTO track_votes
                (track_id,baseline_id,revision,voter_key,created_at) VALUES (?,?,?,?,?)''',
                (rid, row['baseline_id'], row['revision'], key, now()))
            return vote_status(db, get_track(db, rid), request)

    @app.delete('/api/tracks/{rid}/votes')
    def withdraw_vote(rid: str, body: VoteVersion, request: Request):
        rate_limit(request, 'vote', 60)
        key = voter_key(request)
        if not key:
            raise HTTPException(400, '无法识别当前连接的 IP，暂时不能撤回投票')
        with connection(settings) as db:
            db.execute('BEGIN IMMEDIATE')
            row = get_track(db, rid)
            vote_version(row, body)
            db.execute('''DELETE FROM track_votes
                WHERE track_id=? AND baseline_id=? AND revision=? AND voter_key=?''',
                (rid, row['baseline_id'], row['revision'], key))
            return vote_status(db, get_track(db, rid), request)

    @app.get('/api/audio/{rid}/{kind}')
    def audio(rid: str, kind: Literal['original', 'vocals']):
        with connection(settings) as db:
            row = get_track(db, rid)
        path = row['audio_path' if kind == 'original' else 'vocals_path']
        if not path or not Path(path).is_file():
            raise HTTPException(404, '对应游戏录音暂时不可用，请确认素材盘已挂载')
        return FileResponse(path, media_type='audio/ogg' if kind == 'original' else 'audio/flac',
                            headers={'Cache-Control': 'private, max-age=3600'})

    @app.post('/api/tracks/{rid}/submissions', status_code=201)
    def submit(rid: str, proposal: Proposal, request: Request):
        rate_limit(request, 'submit', 20)
        author = proposal.author.strip()
        if not author:
            raise HTTPException(422, '请填写贡献者昵称')
        if any(c.text.strip() and not lyric_text(c.text).strip() for c in proposal.cues):
            raise HTTPException(422, '缺少原语歌词；待补内容可留空并用小旗标记，请勿把待核标签写入正文')
        cues = lyric_cues([c.model_dump() for c in proposal.cues])
        with connection(settings) as db:
            db.execute('BEGIN IMMEDIATE')
            row = get_track(db, rid)
            if row['baseline_id'] != proposal.baseline_id:
                raise HTTPException(409, '网站底稿已更换。你的旧草稿已保留，请对照新底稿整理后再提交')
            if row['review_policy'] != proposal.review_policy:
                raise HTTPException(409, '复核范围已更新。你的旧草稿已保留，请刷新并对照当前标记整理后再提交')
            if row['revision'] != proposal.base_revision:
                raise HTTPException(409, '这首歌已有新修订。你的草稿已保留，请先查看最新版本后再提交')
            try:
                validate_cues(cues, row['duration_ms'], lyric_cues(json.loads(row['cues'])))
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            if cues == lyric_cues(json.loads(row['cues'])):
                raise HTTPException(422, '还没有修改歌词或时间轴')
            sid = uuid.uuid4().hex
            db.execute('''INSERT INTO submissions
                (id,track_id,base_revision,base_cues,cues,author,note,created_at,review_policy)
                VALUES (?,?,?,?,?,?,?,?,?)''',
                       (sid, rid, row['revision'], row['cues'], dumps(cues), author,
                        proposal.note.strip(), now(), row['review_policy']))
        return {'id': sid, 'status': 'pending'}

    @app.get('/api/submissions')
    def submissions(status: Literal['pending', 'accepted', 'rejected', 'all'] = 'pending', rid: str | None = None):
        where, args = [], []
        if status != 'all':
            where.append('s.status=?')
            args.append(status)
        if rid:
            where.append('s.track_id=?')
            args.append(rid)
        with connection(settings) as db:
            rows = db.execute('''SELECT s.*,t.title,t.artist,t.revision current_revision FROM submissions s
                JOIN tracks t ON t.id=s.track_id ''' + (' WHERE ' + ' AND '.join(where) if where else '') +
                              ' ORDER BY s.created_at DESC LIMIT 200', args).fetchall()
        return [public_submission(r) for r in rows]

    @app.get('/api/submissions/{sid}')
    def submission(sid: str):
        with connection(settings) as db:
            row = db.execute('''SELECT s.*,t.title,t.artist,t.revision current_revision FROM submissions s
                JOIN tracks t ON t.id=s.track_id WHERE s.id=?''', (sid,)).fetchone()
            if not row:
                raise HTTPException(404, '没有这条提交')
        return public_submission(row, detail=True)

    @app.get('/api/reviewer/session')
    def reviewer_session(request: Request):
        return {'reviewer': sessions.get(request.cookies.get('radiosub_reviewer', ''), 0) > time.time()}

    @app.post('/api/reviewer/login')
    def login(body: Login, request: Request, response: Response):
        rate_limit(request, 'login', 10, 300)
        if not hmac.compare_digest(body.key, reviewer_key):
            raise HTTPException(401, '审核密钥不正确')
        t = time.time()
        for token in [k for k, expiry in sessions.items() if expiry < t]:
            del sessions[token]
        token = secrets.token_urlsafe(32)
        sessions[token] = t + 8 * 3600
        response.set_cookie('radiosub_reviewer', token, httponly=True, samesite='strict',
                            secure=request.url.scheme == 'https', max_age=8 * 3600)
        return {'reviewer': True}

    @app.post('/api/reviewer/logout')
    def logout(request: Request, response: Response):
        sessions.pop(request.cookies.get('radiosub_reviewer', ''), None)
        response.delete_cookie('radiosub_reviewer')
        return {'reviewer': False}

    @app.post('/api/submissions/{sid}/review')
    def review(sid: str, body: Review, request: Request):
        require_reviewer(request)
        with connection(settings) as db:
            db.execute('BEGIN IMMEDIATE')
            proposal = db.execute('SELECT * FROM submissions WHERE id=?', (sid,)).fetchone()
            if not proposal:
                raise HTTPException(404, '没有这条提交')
            if proposal['status'] != 'pending':
                raise HTTPException(409, '这条提交已经处理过')
            revision = None
            if body.action == 'accept':
                track = get_track(db, proposal['track_id'])
                if track['revision'] != proposal['base_revision']:
                    raise HTTPException(409, '已有其他修订合入，不能覆盖新版本。请退回并请贡献者基于最新版重提')
                if track['review_policy'] != proposal['review_policy']:
                    raise HTTPException(409, '复核范围已更新，请贡献者对照当前标记整理后重提')
                revision = track['revision'] + 1
                cues = json.loads(proposal['cues'])
                db.execute('''UPDATE tracks SET cues=?,revision=?,lyrics_checked=?,timing_checked=?,
                    cue_count=?,uncertain_count=? WHERE id=?''',
                           (proposal['cues'], revision, body.lyrics_checked, body.timing_checked,
                            len(cues), sum(c['uncertain'] for c in cues), track['id']))
            status = 'accepted' if body.action == 'accept' else 'rejected'
            db.execute('''UPDATE submissions SET status=?,reviewed_at=?,reviewer_note=?,accepted_revision=?
                WHERE id=?''', (status, now(), body.note.strip(), revision, sid))
        return {'status': status, 'revision': revision}

    @app.post('/api/submissions/{sid}/revert')
    def revert(sid: str, request: Request):
        require_reviewer(request)
        with connection(settings) as db:
            db.execute('BEGIN IMMEDIATE')
            proposal = db.execute('SELECT * FROM submissions WHERE id=?', (sid,)).fetchone()
            if not proposal or proposal['status'] != 'accepted':
                raise HTTPException(409, '只能撤回已合入的修订')
            track = get_track(db, proposal['track_id'])
            if track['review_policy'] != proposal['review_policy']:
                raise HTTPException(409, '复核范围已更新，请基于当前版本提交更正，避免恢复旧的复核标记')
            if track['revision'] != proposal['accepted_revision']:
                raise HTTPException(409, '此后已有其他修订，请基于当前版本提交更正，避免撤回别人的改动')
            revision = track['revision'] + 1
            cues = json.loads(proposal['base_cues'])
            db.execute('''UPDATE tracks SET cues=?,revision=?,lyrics_checked=0,timing_checked=0,
                cue_count=?,uncertain_count=? WHERE id=?''',
                       (proposal['base_cues'], revision, len(cues), sum(c['uncertain'] for c in cues), track['id']))
            db.execute("UPDATE submissions SET status='reverted' WHERE id=?", (sid,))
            revert_id = uuid.uuid4().hex
            db.execute('''INSERT INTO submissions
                (id,track_id,base_revision,base_cues,cues,author,note,status,created_at,reviewed_at,
                 accepted_revision,kind,review_policy) VALUES (?,?,?,?,?,?,?,'accepted',?,?,?,'revert',?)''',
                       (revert_id, track['id'], track['revision'], track['cues'], proposal['base_cues'],
                        '维护者', f'撤回修订 {sid[:8]}', now(), now(), revision, track['review_policy']))
        return {'id': revert_id, 'status': 'accepted', 'revision': revision}

    @app.get('/api/tracks/{rid}/export')
    def export(rid: str, format: Literal['srt', 'lrc', 'json'] = 'srt', bilingual: bool = True):
        with connection(settings) as db:
            track = get_track(db, rid)
        cues = lyric_cues(json.loads(track['cues']))
        if format == 'srt':
            content, mime = make_srt(cues, bilingual), 'text/plain; charset=utf-8'
        elif format == 'lrc':
            content = '\n'.join(f'[{stamp(c["start_ms"], lrc=True)}]{c["text"].replace(chr(10), " ")}'
                                for c in cues if c['text'].strip()) + '\n'
            mime = 'text/plain; charset=utf-8'
        else:
            content, mime = dumps(public_track(track, detail=True)), 'application/json'
        return Response(content, media_type=mime,
                        headers={'Content-Disposition': f'attachment; filename="{rid}.{format}"'})

    @app.get('/api/export')
    def export_reviewed(request: Request):
        require_reviewer(request)
        with connection(settings) as db:
            rows = db.execute(f'''SELECT t.*, {VOTE_COUNT_SQL} vote_count FROM tracks t
                WHERE revision>0 OR (lyrics_checked AND timing_checked) OR {VOTE_COUNT_SQL}>=?
                ORDER BY id''', (VOTE_THRESHOLD,)).fetchall()
        data = io.BytesIO()
        manifest = []
        with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED) as archive:
            for track in rows:
                cues = json.loads(track['cues'])
                archive.writestr(f'bilingual/{track["id"]}.srt', make_srt(cues, True))
                archive.writestr(f'original/{track["id"]}.srt', make_srt(cues))
                public = public_track(track)
                manifest.append({k: public[k] for k in ['id', 'title', 'artist', 'revision',
                    'lyrics_checked', 'timing_checked', 'vote_count', 'verification_source']})
            archive.writestr('revisions.json', dumps(manifest))
        return Response(data.getvalue(), media_type='application/zip',
                        headers={'Content-Disposition': 'attachment; filename="RadioSub-reviewed.zip"'})

    if settings.frontend.is_dir():
        app.mount('/', StaticFiles(directory=settings.frontend, html=True), name='frontend')
    return app


def main():
    parser = argparse.ArgumentParser(description='RadioSub 歌词共校')
    parser.add_argument('--source', type=Path, default=Path(os.getenv('RADIOSUB_SOURCE', str(DEFAULT_SOURCE))))
    parser.add_argument('--state', type=Path, default=Path(os.getenv('RADIOSUB_STATE', str(PROJECT / 'local/lyric-collab'))))
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--trusted-proxy', default='', help='仅信任指定代理 IP 的转发头，直连时保持为空')
    parser.add_argument('--import-only', action='store_true')
    parser.add_argument('--replace-unedited', action='store_true', help='备份并替换尚无提交和修订的试用底稿')
    parser.add_argument('--subtitle-dir', type=Path, help='明确选择已完成的双语 SRT 目录；默认只用 Qwen 初稿')
    parser.add_argument('--lyric-catalog', type=Path, help='接入已下载的逐曲交付.jsonl 外部原词，不改变字幕或时间')
    parser.add_argument('--sample', type=int, default=12, help='试用录音数量，默认 12；0 表示全库')
    args = parser.parse_args()
    settings = Settings(source=args.source, state=args.state, subtitle_dir=args.subtitle_dir,
                        sample_limit=args.sample)
    initialize(settings)
    result = seed_catalog(settings, replace_unedited=args.replace_unedited)
    if result:
        print(dumps(result), flush=True)
    if args.lyric_catalog:
        from reference_catalog import attach_references
        with connection(settings) as db:
            print(dumps(attach_references(db, args.lyric_catalog)), flush=True)
    if not args.import_only:
        import uvicorn
        uvicorn.run(create_app(settings), host=args.host, port=args.port,
                    proxy_headers=bool(args.trusted_proxy), forwarded_allow_ips=args.trusted_proxy)


if __name__ == '__main__':
    main()
