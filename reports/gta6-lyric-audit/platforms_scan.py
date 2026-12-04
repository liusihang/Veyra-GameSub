"""Inspect the public NetEase catalogue and translation indicator without retaining lyrics."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import html
import json
from pathlib import Path
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
SONGS = ROOT / "reports/GTA6-电台曲目名单-2026-12-03.md"
DURATIONS = Path("/Volumes/sata12T/GTA6Video/outputs/GameSub-歌曲歌词初转-2026-12-03/manifest.json")
OUTPUT = Path(__file__).with_name("platforms.jsonl")
BASE = "https://music.163.com"
# Four outstanding threads, at most 3 starts per second across both endpoints.
RATE_LIMIT = 0.34
START_LOCK = threading.Lock()
STOP = threading.Event()
next_start = 0.0
ALIAS = {"georgelam": "林子祥"}
TITLE_ALIASES = {278: "敢爱敢做"}
PRIORITY = [570, 571, 209, 210, 568, 569, 572, 573, 574, 733, 597, 424, 11, 538, 278]
HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
KANA_HANGUL = re.compile(r"[\u3040-\u30ff\uac00-\ud7af]")
STAMP = re.compile(r"^\[(\d{1,3}:\d{2}(?:[.:]\d{1,3})?)\]")
CREDITS = re.compile(r"^\s*(?:作词|作詞|作曲|词[ /：:]|词作者|詞作者|曲[ /：:]|编曲|編曲|制作人|製作人|原唱|作词/|翻译|翻譯|歌手|演唱|歌词|歌詞|合音|和声|和聲|录音|錄音|混音|文案|特别鸣谢|詞/曲|监制|監製|音频编辑|音樂發行|出品|发行|發行|贝斯|貝斯|鼓组|吉他|众筹|收录|校对|校譯|校译|bpm|lyrics|lyricist|composed|written by|writer|produced|producer|translated|mix(?:ed|ing)|master(?:ed|ing)|engineer|audio)\s*[:：/]|未经许可|纯音乐[，, ]*请欣赏|純音樂[，, ]*請欣賞", re.I)
CLEAN_SUFFIX = re.compile(r"\s*[\[(](?:from\s+[^\])]+|feat\..*?|ft\..*?|with\s+[^\])]+)[\])]\s*$", re.I)
VERSION = re.compile(r"\b(?:remix|acoustic|live|extended|instrumental|radio edit|karaoke|re-recorded|demo|alternate|remaster(?:ed)?|sped up|slowed|clean|dirty|rework|dub|edit)\b", re.I)

def clean(t):
    s = unicodedata.normalize("NFKD", html.unescape(t))
    return "".join(c.lower() for c in s if c.isalnum())

def title_core(t):
    old = ""
    while old != t:
        old, t = t, CLEAN_SUFFIX.sub("", t).strip()
    return clean(t)

def parsed_artists(raw):
    return [x.strip() for x in re.split(r"\s+(?:FT\.?|FEAT\.?|FEATURING|&|×)\s+|\s+/\s+", html.unescape(raw), flags=re.I) if clean(x) not in {"special", "inhouse", "variousartists", "unknown"}]

def artist_keys(s):
    return {clean(s), clean(ALIAS.get(clean(s),s))}

def tracks():
    dur = {r["hash"]:round(r["duration_ms"]/1000,3) for r in json.loads(DURATIONS.read_text())}
    out = []
    for m in re.finditer(r"^\| (\d+) \| ([^|]*) \| ([^|]*) \| ([^|]*) \| (.+?)\s*\|$", SONGS.read_text(), re.M):
        n, artist, title, radio, ids = m.groups()
        ids = re.findall(r"`([0-9a-f]{8})`", ids)
        out.append((int(n),html.unescape(artist.strip()),html.unescape(title.strip()),[dur[x] for x in ids]))
    assert [x[0] for x in out] == list(range(1,797))
    return out

def request(endpoint, params):
    global next_start
    if STOP.is_set():
        raise RuntimeError("扫描停止，等待恢复")
    with START_LOCK:
        if STOP.is_set():
            raise RuntimeError("扫描停止，等待恢复")
        delay = next_start - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        next_start = time.monotonic() + RATE_LIMIT
    req = urllib.request.Request(BASE + endpoint + "?" + urllib.parse.urlencode(params), headers={"Accept":"application/json", "User-Agent":"GTA6Sub public catalogue audit"})
    try:
        with urllib.request.urlopen(req, timeout=12) as res:
            obj = json.load(res)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429, 503):
            STOP.set()
        raise
    if obj.get("code") in (401,403,429,503):
        STOP.set()
    if obj.get("code") != 200:
        raise RuntimeError(f"平台响应码 {obj.get('code')}")
    return obj

def timed_lines(payload):
    rows = []
    for line in (payload or "").splitlines():
        m = STAMP.match(line)
        if not m:
            continue
        body = STAMP.sub("",line).strip()
        body = re.sub(r"^\[(?:\d{1,3}:\d{2}(?:[.:]\d{1,3})?)\]","",body).strip()
        if not body or CREDITS.search(body) or not any(c.isalnum() for c in body):
            continue
        rows.append(body)
    return rows

def has_han(row):
    return bool(HAN.search(row))

def mostly_han(row):
    han_count = len(HAN.findall(row))
    return han_count >= 2 and han_count >= 0.35 * sum(c.isalpha() for c in row) and not KANA_HANGUL.search(row)

def analyze(obj):
    lrc = (obj.get("lrc") or {}).get("lyric","")
    tr = (obj.get("tlyric") or {}).get("lyric","")
    src, target = timed_lines(lrc), timed_lines(tr)
    zh_lines = sum(map(mostly_han,target))
    orig_han = sum(map(mostly_han,src))
    kana = sum(bool(KANA_HANGUL.search(row)) for row in src)
    result = {"source_lines":len(src),"translated_lines":len(target),"chinese_lines":zh_lines}
    if orig_han >= max(6,len(src)*.68) and kana <= max(1,len(src)*.04):
        result.update(status="native_zh", note="原词行本身以汉字为主；按所匹配版本核对")
    elif zh_lines >= 4 and zh_lines >= len(target)*.50 and len(src) >= 3:
        ratio = min(100,round(zh_lines / len(src)*100))
        result.update(status="zh", note=f"平台独立译词字段核验：{zh_lines} 行含中文，原词 {len(src)} 行；行数比 {ratio}% 并非逐句覆盖率")
    elif src and not any("纯音乐" in x or "純音樂" in x for x in src):
        result.update(status="original", note="匹配网易云曲目，有原词；该版本未确认中文译词")
    elif re.search(r"纯音乐[，, ]*请欣赏|純音樂[，, ]*請欣賞",lrc):
        result.update(status="instrumental", note="所匹配的平台版本明确标注纯音乐")
    elif obj.get("nolyric"):
        result.update(status="candidate", note="平台 nolyric 标记；不能据此断定纯器乐")
    else:
        result.update(status="candidate", note="已匹配平台曲目，但原词或译词字段不足以核验")
    return result

def title_match(target,actual):
    if title_core(target)==title_core(actual):
        return 3
    # Common mastering annotations of original release: allow separately, never merge live/remix edits.
    a = re.sub(r"\s*[-–]?[\[(]?\s*(?:(?:\d{4}\s+)?remaster(?:ed)?(?:\s+\d{4})?)\s*[\])]?$", "", actual, flags=re.I)
    if a != actual and title_core(a)==title_core(target):
        return 2
    return 0

def assess(row):
    n, raw_artist, target, durations = row
    artist = parsed_artists(raw_artist)
    lead = artist[0] if artist else raw_artist
    sq = TITLE_ALIASES.get(n,target)
    query = f"{lead} {sq}"
    info = {"n":n,"source":"网易云音乐","query":query,"target_duration_seconds":durations}
    url_for = lambda id: BASE+f"/song?id={id}"
    songs = (request("/api/search/get", {"s":query,"type":1,"limit":10,"offset":0}).get("result") or {}).get("songs",[])
    if isinstance(songs, dict):
        songs = list(songs.values())
    all_expected = set().union(*(artist_keys(a) for a in (artist or [lead])))
    exact=[]
    candidate = None
    for s in songs:
        sid, nm = s.get("id"),s.get("name","")
        artists = [a.get("name","") for a in s.get("artists",[]) if a.get("name")]
        actual = set().union(*(artist_keys(a) for a in artists))
        main = bool(actual & artist_keys(lead))
        artist_match = len(actual & all_expected)
        principal = bool(artists and artist_keys(artists[0]) & artist_keys(lead))
        if artist_match >= 2 and artists:
            principal = principal or bool(artist_keys(artists[0]) & all_expected)
        title = title_match(sq,nm)
        d = (s.get("duration") or 0)/1000
        delta = round(min(abs(i-d) for i in durations),3) if d else None
        near = delta is not None and delta <= max(12,min(durations)*.10)
        data = {"id":sid,"url":url_for(sid),"platform_title":nm,"platform_artists":artists,"platform_duration_seconds":d,"duration_delta_seconds":delta}
        if not title or not main or not principal:
            target_core, actual_core = title_core(sq), title_core(nm)
            related_title = min(len(target_core),len(actual_core)) >= 8 and (target_core in actual_core or actual_core in target_core)
            if candidate is None and ((title and artist_match) or (main and related_title)):
                candidate = data
            continue
        if re.search(r"\b(?:mix|clean|dirty|remix|live|cover|edit|explicit)\b",nm,re.I) and not re.search(r"\b(?:mix|clean|dirty|remix|live|cover|edit|explicit)\b",sq,re.I):
            continue
        score = (title, near, artist_match, -(delta or 0))
        exact.append((score,data))
    if not exact:
        if candidate:
            if n == 571 and "remix" in candidate.get("platform_title","").lower():
                return {**info,"status":"no_hit","url":"","note":"检索仅出现 Remix；未将其套到原版","other_version_url":candidate["url"]}
            return {**info,**candidate,"status":"candidate","note":"可能有关，曲名或艺人未严格命中；未纳入已核验译词"}
        return {**info,"status":"no_hit","url":"","note":"单次网易云公版检索未命中同曲同艺人"}
    exact.sort(key=lambda x:x[0], reverse=True)
    best=None
    checks=0
    for score,data in exact[:2]:
        obj = request("/api/song/lyric", {"id":data["id"],"os":"pc","lv":-1,"kv":-1,"tv":-1})
        result=analyze(obj)
        checks+=1
        combined = {**data, **result, "mastering_annotated":score[0]==2}
        if data["duration_delta_seconds"] is not None and data["duration_delta_seconds"] > max(5,min(durations)*.03):
            combined["note"]+="；与游戏音轨时长相差较大，不能直接套时轴"
        order={"zh":4,"native_zh":4,"original":3,"instrumental":2,"candidate":1}
        if best is None or order[result["status"]] > order[best["status"]]:
            best=combined
        if order[result["status"]] >= 4:
            break
    return {**info,**best,"lyric_checks":checks}

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--limit",type=int)
    args=ap.parse_args()
    rows=tracks()
    done=set()
    if OUTPUT.exists():
        for line in OUTPUT.read_text().splitlines():
            obj=json.loads(line)
            if obj["status"] != "unavailable":
                done.add(obj["n"])
    rank = {n:i for i,n in enumerate(PRIORITY)}
    todo=sorted((x for x in rows if x[0] not in done),key=lambda x: (rank.get(x[0],len(PRIORITY)),x[0]))
    counts=Counter()
    with OUTPUT.open("a",buffering=1) as out, ThreadPoolExecutor(max_workers=4) as pool:
        pending={pool.submit(assess,row):row for row in todo[:args.limit]}
        for f in as_completed(pending):
            row=pending[f]
            try:
                res=f.result()
            except Exception as exc:
                if STOP.is_set():
                    print(f"Stopped after response: {exc}; completed {len(done)+sum(counts.values())}/796",flush=True)
                    for future in pending:
                        future.cancel()
                    break
                res={"n":row[0],"query":f"{row[1]} {row[2]}","status":"unavailable","source":"网易云音乐","url":"","note":f"请求未完成：{type(exc).__name__}: {exc}"}
            counts[res["status"]]+=1
            print(json.dumps(res,ensure_ascii=False),file=out,flush=True)
            if sum(counts.values())%25==0:
                print(f"{len(done)+sum(counts.values())}/796 {dict(counts)}",flush=True)
    print(f"Batch summary: {dict(counts)}",flush=True)
if __name__=="__main__":
    main()
