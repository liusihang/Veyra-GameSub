"""Verify subtitle panels using Bilibili's public Flash FM timestamps and seek thumbnails.
Never save caption text; the transient review panes live under TMPDIR, not the repo.
"""
from bisect import bisect_left
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from importlib.machinery import SourceFileLoader
from io import BytesIO
from pathlib import Path
from tempfile import mkdtemp
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from PIL import Image, ImageChops, ImageDraw, ImageStat
import json
import sys
import struct
import re

HERE = Path(__file__).resolve().parent
mod = SourceFileLoader("community_catalog", str(HERE / "community-catalog.py")).load_module()
NORM = mod.norm
BASE = "https://api.bilibili.com"
STATION = "https://www.bilibili.com/video/BV1aSy4zfEVm/"
BVID, CID, AID = "BV1aSy4zfEVm",44020009132,117649958767807
TIME_LINE = re.compile(r"(?m)^(\d\d):(\d\d):(\d\d)\s+(.+?)\s+-\s+(.+?)(?:\s*【\d{4}】)?\s*$")
MUSIC_CREDITS = re.compile(r"(?i)\(feat\..+?\)")
PRESENTATION = re.compile(r"(?i)\s+\((?:radio edit)\)$")
# Title differences checked against roster and pinned artist+track; explicit version words
# remain in the source evidence rather than being implied identical to the raw recording.
REVIEWED_ALIASES = {
    1159: 588, 3583: 377, 4660: 279, 8320: 491, 9640: 789, 10254: 775,
    12412: 587, 14472: 582, 15741: 729, 16511: 776, 16754: 380,
    17035: 341, 17517: 104, 17722: 558, 17925: 378,
}
PANEL = (75, 9, 382, 78)
GLYPHS = (170, 28, 321, 57)


def get(u):
    with urlopen(Request(u,headers={"User-Agent":"Mozilla/5.0"}),timeout=12) as r:
        return r.read()


def api(method, **query):
    j=json.loads(get(BASE+method+"?"+urlencode(query)))
    if j.get("code")!=0: raise RuntimeError((method,j.get("code"),j.get("message")))
    return j["data"]


def flash_times():
    d=api("/x/v2/reply/main",type=1,oid=AID,mode=3,next=0)
    top=d["top"]["upper"]
    replies=api("/x/v2/reply/reply",type=1,oid=AID,root=top["rpid"],pn=1,ps=20)["replies"]
    author=top["member"]["mid"]
    text="\n".join(unescape(x["content"]["message"]) for x in [top]+replies if x["member"]["mid"] == author)
    return sorted({int(h)*3600+int(m)*60+int(s):(t.strip(),a.strip()) for h,m,s,t,a in TIME_LINE.findall(text)}.items())


def match(times):
    bytitle=defaultdict(list)
    byart={}
    for n,artists,title in mod.get_rows():
        bytitle[NORM(title)].append(n)
        byart[n]=set(map(NORM,artists))
    matched={}
    for start,(title,artist) in times:
        options=(title, MUSIC_CREDITS.sub("",title).strip(), PRESENTATION.sub("",title).strip())
        artist_keys={NORM(artist)}|{NORM(a) for a in re.split(r"(?i)\s+(&|and|x|feat\.|ft\.)\s+|,\s+",artist) if a}
        nums={n for title in options for n in bytitle.get(NORM(title),[]) if artist_keys & byart[n]}
        if len(nums)==1:
            matched[start]=(nums.pop(),title,artist)
        else:
            print("unmatched",start,title,artist,sorted(nums))
    return matched


def raw_frame(sheet,ix,cellw,cellh,cols,rows):
    offset=ix%(cols*rows)
    x=offset%cols*cellw
    y=offset//cols*cellh
    return sheet.crop((x,y,x+cellw,y+cellh))


def main():
    times=flash_times()
    matched=match(times)
    alias_only = '--aliases-only' in sys.argv
    if alias_only:
        matched = {start:(REVIEWED_ALIASES[start],title,artist) for start,(title,artist) in times if start in REVIEWED_ALIASES}
    print("timed song entries",len(times),"matched",len(matched),flush=True)
    meta=api("/x/player/videoshot",bvid=BVID,cid=CID,index=1)
    stamps=meta["index"] or [v for (v,) in struct.iter_unpack(">H",get("https:"+meta["pvdata"]))]
    w,h,cols,rows=(meta[x] for x in ("img_x_size","img_y_size","img_x_len","img_y_len"))
    sample_indexes={}
    for i,(start,_) in enumerate(times):
        if start not in matched:
            continue
        stop=times[i+1][0] if i+1<len(times) else 18418
        requested=[int(start+fraction*(stop-start)) for fraction in (0.20,0.31,0.42,0.53,0.64,0.75,0.85)]
        sample_indexes[start]=sorted({min(bisect_left(stamps,t),len(stamps)-1) for t in requested})
    no_sub_ix=min(range(len(stamps)),key=lambda i:abs(stamps[i]-42))
    bysheet={ix//(cols*rows) for indexes in sample_indexes.values() for ix in indexes}|{no_sub_ix//(cols*rows)}
    def sheet(k):
        return k,Image.open(BytesIO(get("https:"+meta["image"][k])))
    with ThreadPoolExecutor(max_workers=3) as pool:
        images=dict(pool.map(sheet,sorted(bysheet)))
    def frame(ix):
        return raw_frame(images[ix//(cols*rows)],ix,w,h,cols,rows)
    reference=frame(no_sub_ix).crop(PANEL).convert('L')
    def panel_score(im):
        x=im.crop(PANEL).convert("L")
        # Actual Flash subtitle panel uniformly darkens the background and has light characters.
        darkening=ImageStat.Stat(reference).mean[0]-ImageStat.Stat(x).mean[0]
        glyph_hist=im.crop(GLYPHS).convert("L").histogram()
        return darkening, sum(glyph_hist[155:])
    outdir=Path(mkdtemp(prefix="gta6-lyric-audit-flash-"))
    evidence=[]
    panels=[]
    for start,ixs in sample_indexes.items():
        num,title,artist=matched[start]
        frame_list=[(ix,frame(ix)) for ix in ixs]
        scored=[(ix,im,panel_score(im)) for ix,im in frame_list]
        positives=[(ix,im,(dark,white)) for ix,im,(dark,white) in scored if dark >= 17 and white >= 10]
        ranked=sorted(positives if positives else scored,key=lambda e:(e[2][0],e[2][1]),reverse=True)
        ix,im,score=ranked[0]
        panels.append((num,title,stamps[ix],len(positives),score,im.crop(PANEL)))
        status="candidate"
        note=f"字幕视频的置顶时间轴同艺人同标题；歌曲内 {len(positives)}/{len(ixs)} 个进度预览有图层与文字信号，中文译词仍需目验"
        evidence.append(dict(n=num, status=status, url=f"{STATION}?t={stamps[ix]}", source="B站 伤感咩吖 · Flash FM", note=note, source_title=title, source_artist=artist))
    for off in range(0,len(panels),24):
        batch=panels[off:off+24]
        ww,hh=PANEL[2]-PANEL[0],PANEL[3]-PANEL[1]
        sr=Image.new("RGB",(3*ww,((len(batch)+2)//3)*(hh+14)),"white")
        draw=ImageDraw.Draw(sr)
        for j,(num,title,t,n,score,crop) in enumerate(batch):
            x,y=j%3*ww,j//3*(hh+14)
            sr.paste(crop,(x,y))
            ascii_title=title.encode("ascii","replace").decode()[:32]
            draw.text((x+1,y+hh),f'{num} {ascii_title} {t}s ({n}x)',fill="black")
        sr.save(outdir/f"flash-{off}.png")
    print("review sheets",outdir,flush=True)
    print("panels",dict(Counter(x[3] for x in panels)),flush=True)
    (HERE/("community-flash-alias-candidates.jsonl" if alias_only else "community-flash-candidates.jsonl")).write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in evidence))


if __name__ == "__main__":
    main()
