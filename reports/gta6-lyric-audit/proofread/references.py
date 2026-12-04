"""Memory-only lyric reference for the already-audited NetEase catalogue IDs."""

from bisect import bisect_left
import html
import json
import re
import socket
import threading
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree as ET

HOST = 'music.163.com'
ENDPOINT = f'https://{HOST}/api/song/lyric'
MIN_INTERVAL = 0.60
MAX_RESPONSE_BYTES = 512 * 1024
MAX_STAMP_SECONDS = 7200
TIME_TOLERANCE = 0.25

_STAMP = re.compile(r'\[(\d{1,3}):([0-5]\d)(?:[.:](\d{1,3}))?\]')
_OFFSET = re.compile(r'(?mi)^\s*\[offset:\s*([+-]?\d+)\s*\]\s*$')
_HAN = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U000323af]')
_OTHER_SCRIPT = re.compile(r'[\u3040-\u30ff\uac00-\ud7af]')
_AMLL_ROOT = '/amll-dev/amll-ttml-db'
_AMLL_REV = '1f62b7b06f152f3087b1af90b9c5c0e1c217df40'
_AMLL_FILE = re.compile(r'[A-Za-z0-9_-]{8,85}\.ttml')
_AMLL_ROLE = '{http://www.w3.org/ns/ttml#metadata}role'
_AMLL_LANG = '{http://www.w3.org/XML/1998/namespace}lang'
_CREDITS = re.compile(
    r'^\s*(?:(?:作[词詞曲]|词作者|詞作者|编曲|編曲|制作人|製作人|监[制製]|原唱|翻[译譯]|歌手|演唱|歌词|歌詞|'
    r'合音|和[声聲]|录音|錄音|混音|出品|发[行]|發行|音樂發行|校[譯译对對]|'
    r'lyrics|lyricist|translated(?: by)?|composer|composed|written by|writer|producer|produced|'
    r'mix(?:ed|ing)?|master(?:ed|ing)?|engineer|audio)\s*(?:[:：/]| by\b)|'
    r'(?:未經許可|未经许可|[纯純][音音][乐樂][，, ]*(?:请|請)欣[赏賞]))',
    re.I,
)


class ReferenceError(Exception):
    """An expected fetch/validation failure. Inspect status, no response text."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ReferenceError('blocked', 'NetEase redirected the public lyric endpoint')


_opener = build_opener(_NoRedirect())
_lock = threading.Lock()
_last_request = 0.0
_stop_reason = None


def _track_id(evidence):
    if not isinstance(evidence, dict) or evidence.get('status') != 'zh':
        raise ReferenceError('unsupported', 'a confirmed translated evidence row is required')
    if any(evidence.get(k) for k in ('superseded','refused','discarded','excluded','skip')):
        raise ReferenceError('discarded', 'evidence was marked superseded or excluded')
    url = evidence.get('url')
    if not isinstance(url, str):
        raise ReferenceError('unsupported', 'evidence has no song URL')
    try:
        p = urlsplit(url)
        q = parse_qs(p.query, strict_parsing=True)
    except ValueError as exc:
        raise ReferenceError('invalid', 'malformed evidence URL') from exc
    if p.scheme != 'https' or p.netloc != HOST or p.path != '/song' or p.fragment:
        raise ReferenceError('unsupported', 'only confirmed HTTPS NetEase song pages are supported')
    ids = q.get('id', [])
    if set(q) != {'id'} or len(ids) != 1 or not re.fullmatch(r'[1-9]\d{0,19}', ids[0]):
        raise ReferenceError('invalid', 'invalid verified NetEase catalogue ID')
    track_id = int(ids[0])
    if 'id' in evidence and str(evidence['id']) != str(track_id):
        raise ReferenceError('invalid', 'stored catalogue ID does not match the song URL')
    if not evidence.get('platform_title') or not evidence.get('platform_artists'):
        raise ReferenceError('invalid', 'the stored row lacks verified title or artist metadata')
    return track_id


def _request(track_id):
    global _last_request, _stop_reason
    req = Request(ENDPOINT + '?' + urlencode(dict(id=track_id, os='pc', lv=-1, tv=-1)),
                  headers={'Accept':'application/json','User-Agent':'GTA6Sub lyric reference review/1.0'})
    with _lock:
        if _stop_reason:
            raise ReferenceError(_stop_reason,'further NetEase requests halted for this process')
        delay = MIN_INTERVAL - (time.monotonic() - _last_request)
        if delay > 0:
            time.sleep(delay)
        _last_request = time.monotonic()
        try:
            with _opener.open(req, timeout=12) as reply:
                if reply.headers.get_content_type() != 'application/json':
                    _stop_reason = 'blocked'
                    raise ReferenceError('blocked', 'NetEase returned a non-JSON public response')
                b = reply.read(MAX_RESPONSE_BYTES + 1)
        except ReferenceError as exc:
            if exc.status == 'blocked':
                _stop_reason = 'blocked'
            raise
        except HTTPError as exc:
            if exc.code == 429:
                _stop_reason = 'throttled'
                raise ReferenceError(_stop_reason, 'NetEase rate limited the public API') from None
            if exc.code in (401,403,451,503):
                _stop_reason = 'blocked'
                raise ReferenceError(_stop_reason, f'NetEase HTTP {exc.code}; halt requests') from None
            raise ReferenceError('unavailable', f'NetEase lyric HTTP {exc.code}') from None
        except (URLError, TimeoutError, socket.timeout, OSError):
            raise ReferenceError('unavailable', 'NetEase request did not complete') from None
        if len(b) > MAX_RESPONSE_BYTES:
            raise ReferenceError('invalid', 'NetEase response exceeds the JSON size limit')
        try:
            data = json.loads(b)
        except (ValueError, UnicodeError) as exc:
            raise ReferenceError('invalid','the NetEase lyric response was not valid JSON') from exc
        if not isinstance(data, dict):
            raise ReferenceError('invalid', 'unexpected NetEase lyric response structure')
        code = data.get('code')
        if code == 429:
            _stop_reason = 'throttled'
        elif code in (301,302,401,403,451,503):
            _stop_reason = 'blocked'
        if _stop_reason:
            raise ReferenceError(_stop_reason,'NetEase refused or rate limited public lyric access')
        if code != 200:
            raise ReferenceError('unavailable', 'NetEase did not return accessible lyrics')
        return data


def _timed_lines(raw):
    if not isinstance(raw, str):
        return []
    raw = raw.removeprefix('\ufeff')
    offset = _OFFSET.search(raw)
    delta = int(offset[1]) if offset and len(offset[1]) <= 9 else 0
    out = {}
    for line in raw.splitlines():
        line = line.strip()
        cursor, stamps = 0, []
        while match := _STAMP.match(line, cursor):
            m, s, ms = match.groups()
            seconds = 60 * int(m) + int(s) + int((ms or '').ljust(3,'0')) / 1000
            seconds = round(seconds + delta / 1000, 3)
            if 0 <= seconds <= MAX_STAMP_SECONDS:
                stamps.append(seconds)
            cursor = match.end()
        if not stamps:
            continue
        body = ' '.join(unicodedata.normalize('NFKC', html.unescape(line[cursor:])).split())
        if not body or not any(c.isalnum() for c in body) or _CREDITS.search(body):
            continue
        for seconds in stamps:
            out[seconds, body] = None
    return [list(pair) for pair in sorted(out,key=lambda pair:pair[0])]


def _is_chinese(line):
    return (len(_HAN.findall(line)) >= max(2, .35 * sum(c.isalpha() for c in line))
            and not _OTHER_SCRIPT.search(line))


def _field(data, name):
    value = data.get(name)
    return value.get('lyric','') if isinstance(value, dict) else ''


def _linked(seconds, stamps):
    i = bisect_left(stamps, seconds)
    return any(abs(stamps[j] - seconds) <= TIME_TOLERANCE for j in (i-1,i) if 0 <= j < len(stamps))


def get_reference(evidence):
    """Fetch an audited item. Returns timed original and linked Chinese text in RAM.

    On 403/429, no further API call is made from this process. The coordinator
    should stop reference fetching rather than start another process or route.
    """
    track_id = _track_id(evidence)
    data = _request(track_id)
    original = _timed_lines(_field(data,'lrc'))
    translation = _timed_lines(_field(data,'tlyric'))
    chinese = [row for row in translation if _is_chinese(row[1])]
    if len(original) < 3 or len(chinese) < 4 or len(chinese) < .5 * len(translation):
        raise ReferenceError('unavailable', 'original or translated timed lyrics are insufficient')
    stamps = [row[0] for row in original]
    linked = [row for row in chinese if _linked(row[0],stamps)]
    if len(linked) < 4 or len(linked) < .55 * len(chinese):
        raise ReferenceError('unlinked', 'Chinese timestamps are not sufficiently linked to original lines')
    duration = evidence.get('platform_duration_seconds')
    if isinstance(duration,(int,float)) and duration > 0 and stamps[-1] > duration + 6:
        raise ReferenceError('invalid', 'the reference extends beyond the audited recording length')
    return dict(original=original, translation=linked, url=f'https://{HOST}/song?id={track_id}',
                provider='netease', id=track_id, duration_seconds=duration)


_amll_stop = None
_amll_last = 0.0
_amll_lock = threading.Lock()


def _amll_file(evidence):
    if not isinstance(evidence,dict) or evidence.get('status') != 'zh' or evidence.get('source') != 'AMLL TTML':
        raise ReferenceError('unsupported','a confirmed AMLL translation evidence row is required')
    if any(evidence.get(k) for k in ('superseded','refused','discarded','excluded','skip')):
        raise ReferenceError('discarded','AMLL evidence was marked superseded or excluded')
    try:
        p = urlsplit(evidence.get('url',''))
    except (TypeError,ValueError) as exc:
        raise ReferenceError('invalid','malformed AMLL evidence URL') from exc
    prefix = f'{_AMLL_ROOT}/blob/{_AMLL_REV}/raw-lyrics/'
    filename = p.path.removeprefix(prefix)
    if p.scheme != 'https' or p.netloc != 'github.com' or p.query or p.fragment or not p.path.startswith(prefix) or not _AMLL_FILE.fullmatch(filename):
        raise ReferenceError('unsupported','only a checked-in TTML file from the audited AMLL snapshot is supported')
    return filename


def _amll_request(filename):
    global _amll_stop, _amll_last
    req = Request(f'https://raw.githubusercontent.com{_AMLL_ROOT}/{_AMLL_REV}/raw-lyrics/{filename}',
                  headers={'User-Agent':'GTA6Sub lyric reference review/1.0'})
    with _amll_lock:
        if _amll_stop:
            raise ReferenceError(_amll_stop,'further AMLL requests halted for this process')
        delay = MIN_INTERVAL - (time.monotonic() - _amll_last)
        if delay > 0:
            time.sleep(delay)
        _amll_last = time.monotonic()
        try:
            with _opener.open(req, timeout=12) as reply:
                if reply.headers.get_content_type() not in ('text/plain','text/xml','application/xml','application/ttml+xml'):
                    _amll_stop = 'blocked'
                    raise ReferenceError(_amll_stop,'AMLL raw endpoint did not return TTML')
                raw = reply.read(MAX_RESPONSE_BYTES + 1)
        except ReferenceError as exc:
            if exc.status == 'blocked':
                _amll_stop = exc.status
            raise
        except HTTPError as exc:
            if exc.code in (401,403,429,451,503):
                _amll_stop = 'throttled' if exc.code == 429 else 'blocked'
                raise ReferenceError(_amll_stop,f'AMLL HTTP {exc.code}; halt its requests') from None
            raise ReferenceError('unavailable',f'AMLL TTML HTTP {exc.code}') from None
        except (URLError,TimeoutError,socket.timeout,OSError):
            raise ReferenceError('unavailable','AMLL request did not complete') from None
    if len(raw) > MAX_RESPONSE_BYTES or re.search(rb'<!\s*(?:DOCTYPE|ENTITY)',raw,re.I):
        raise ReferenceError('invalid','AMLL document exceeds size or declaration limits')
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ReferenceError('invalid','malformed AMLL XML') from exc
    if root.tag not in ('tt','{http://www.w3.org/ns/ttml}tt'):
        raise ReferenceError('invalid','AMLL file is not a TTML document')
    return root


def _amll_seconds(value):
    if not isinstance(value,str):
        return None
    m = re.fullmatch(r'(?:([0-9]{1,3}):)?([0-5]?[0-9]):([0-5][0-9])(?:\.([0-9]{1,3}))?|([0-9]{1,4}(?:\.[0-9]{1,3})?)s?',value)
    if not m:
        return None
    h,mn,s,ms,explicit = m.groups()
    out = float(explicit) if explicit is not None else 3600*int(h or 0) + 60*int(mn) + int(s) + int((ms or '').ljust(3,'0')) / 1000
    return out if 0 <= out <= MAX_STAMP_SECONDS else None


def _amll_original_text(element):
    fragments = [element.text or '']
    for child in element:
        if child.attrib.get(_AMLL_ROLE) not in ('x-translation','x-roman','x-bg'):
            fragments.append(_amll_original_text(child))
        fragments.append(child.tail or '')
    return ''.join(fragments)


def _amll_translation_line(element, fallback_lang=''):
    lang = element.attrib.get(_AMLL_LANG,element.attrib.get('lang',fallback_lang))
    if lang and lang.lower().split('-')[0] not in ('zh','yue','cmn'):
        return ''
    line = ' '.join(unicodedata.normalize('NFKC',''.join(element.itertext())).split())
    return line if _is_chinese(line) else ''


def get_amll_reference(evidence):
    """Fetch a pinned AMLL TTML; hold source and translation only in memory."""
    filename = _amll_file(evidence)
    root = _amll_request(filename)
    by_key = {}
    for element in root.iter():
        if element.tag.split('}')[-1] != 'translation':
            continue
        lang = element.get(_AMLL_LANG,element.get('lang',''))
        for entry in element:
            if entry.tag.split('}')[-1] != 'text' or not entry.get('for'):
                continue
            if line := _amll_translation_line(entry,lang):
                by_key.setdefault(entry.get('for'),line)
    original, translation = [], []
    for p in root.iter():
        if p.tag not in ('p','{http://www.w3.org/ns/ttml}p') or (start := _amll_seconds(p.get('begin'))) is None:
            continue
        body = ' '.join(unicodedata.normalize('NFKC',_amll_original_text(p)).split())
        if not body or not any(c.isalnum() for c in body) or _CREDITS.search(body):
            continue
        original.append([start,body])
        line = next((line for child in p
                     if child.get(_AMLL_ROLE) == 'x-translation'
                     and (line := _amll_translation_line(child))), '')
        if not line:
            key = next((v for k,v in p.attrib.items() if k.split('}')[-1] == 'key'), None)
            line = by_key.get(key,'')
        if line:
            translation.append([start,line])
    if len(original) < 3 or len(translation) < 4:
        raise ReferenceError('unavailable','not enough linked AMLL original and translated lines')
    # BODY duration is the reference-file duration, not an authorization to reuse game timings.
    body = next((e for e in root if e.tag in ('body','{http://www.w3.org/ns/ttml}body')),None)
    dur = _amll_seconds(body.get('dur')) if body is not None else None
    return dict(original=sorted(original,key=lambda r:r[0]), translation=sorted(translation,key=lambda r:r[0]),
                url=evidence['url'], provider='amll', id=filename, duration_seconds=dur)
