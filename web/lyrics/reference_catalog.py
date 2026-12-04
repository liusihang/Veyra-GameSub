"""Attach downloaded original lyrics to their catalogued game recording IDs."""
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


TIMESTAMPS = re.compile(r'^\s*(?:\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\])+')
CREDIT = re.compile(
    r'^(?:(?:作[词詞曲]|编曲|編曲|制作人|製作人|出品|原唱|演唱|翻[译譯]|'
    r'歌词|歌詞|词曲|和声|监制|录音|混音|母带|母帶|词|曲|曲名|歌手|发行|發行|'
    r'lyrics?|lyricist|composer|written by|produced by|artist|title|album|'
    r'translation|copyright)\s*[:：/]|[纯純][音音][乐樂])', re.I)


def original_lines(text, timed):
    lines = []
    for line in text.splitlines():
        match = TIMESTAMPS.match(line)
        if timed and not match:
            continue
        line = (line[match.end():] if match else line).strip()
        if line and any(c.isalnum() for c in line) and not CREDIT.match(line):
            lines.append(line)
    return lines


def source_conflict(reference):
    """Reject an explicit other-artist header for the same title."""
    def key(text):
        return ''.join(c for c in text.casefold() if c.isalnum())
    for line in reference['lines'][:3]:
        header = re.match(r'^(.+?)\s+[-–—]\s+(.+?)\s*$', line)
        if header and key(header[2]) == key(reference['title']):
            artist = key(header[1])
            if not any(key(expected) in artist for expected in reference['artists'] if key(expected)):
                return '原词正文标明了另一位歌手的同名歌曲'
    return ''


def attach_references(db, catalog):
    """Use a portable source catalogue. Never copy release timestamps to game cues."""
    catalog = Path(catalog).resolve()
    root = catalog.parent
    tracks = {r['id']: r for r in db.execute('SELECT id,title,artist FROM tracks')}
    updates, rejected = {}, {}
    for raw in catalog.read_text(encoding='utf-8-sig').splitlines():
        if not raw.strip():
            continue
        row = json.loads(raw)
        original = row.get('original')
        ids = set(row['ids']) & tracks.keys()
        if not original or not ids:
            continue
        path = (root / original['file']).resolve()
        if not path.is_relative_to(root) or path.suffix not in {'.lrc', '.txt'}:
            raise ValueError('原词文件不在已选交付目录内')
        url = original['url']
        if urlsplit(url).scheme != 'https' or not urlsplit(url).netloc:
            raise ValueError('原词来源必须具有明确的 HTTPS 链接')
        lines = original_lines(path.read_text(encoding='utf-8-sig'), original['timed'])
        if not lines:
            raise ValueError(f'{path.name}: 没有原词正文')
        source = original['source']
        reference = dict(source='网易云音乐' if source.startswith('网易云') else source,
                         url=url, title=original.get('release_title') or row['title'],
                         artists=original.get('release_artists') or [row['artist']], lines=lines)
        conflict = source_conflict(reference)
        for rid in ids:
            if (row['title'], row['artist']) != (tracks[rid]['title'], tracks[rid]['artist']):
                raise ValueError(f'{rid}: 曲目与录音目录不一致')
            if rid in updates or rid in rejected:
                raise ValueError(f'{rid}: 重复的原词条目')
            if conflict:
                rejected[rid] = conflict
            else:
                updates[rid] = reference
    # All associations and files are validated before any database write.
    for rid, reference in updates.items():
        db.execute('UPDATE tracks SET lyric_reference=?,reference_url=? WHERE id=?',
                   (json.dumps(reference, ensure_ascii=False, separators=(',', ':')), reference['url'], rid))
    for rid in rejected:
        db.execute("UPDATE tracks SET lyric_reference='',reference_url=NULL WHERE id=?", (rid,))
    return dict(external_lyric_recordings=len(updates), rejected_sources=rejected,
                subtitle_text_and_times_unchanged=True)
