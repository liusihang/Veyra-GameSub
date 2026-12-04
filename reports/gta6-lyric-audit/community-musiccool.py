"""Compare list against public 音樂庫 post URLs; require verified creator, title and translation."""
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from importlib.machinery import SourceFileLoader
from pathlib import Path
from urllib.parse import urlparse, unquote
import json
import re

HERE=Path(__file__).resolve().parent
m=SourceFileLoader('community_catalog',str(HERE/'community-catalog.py')).load_module()
SITEMAP="https://www.music-cool.tw/sitemap.xml"
SOURCE="音樂庫 (music-cool.tw)"


def verify(n,artists,title,url):
    e={"n":n,"source":SOURCE,"url":url}
    try:
        doc=m.BeautifulSoup(m.get(url)[0],"html.parser")
        h=doc.select_one("h1.entry-title")
        text=h.get_text(" ",strip=True) if h else ""
    except Exception as error:
        return dict(e,status="unavailable",note=str(error))
    left=re.split(r"[：:]\s*(?:歌詞|歌  詞)",text,maxsplit=1)[0]
    split=re.split(r"\s*[-–—]\s*",left)
    intended=set(map(m.norm,artists))
    pairs=[(m.norm('-'.join(split[:i])),m.norm('-'.join(split[i:]))) for i in range(1,len(split))]
    expected=m.norm(title)
    def same_artist(a):
        return a in intended or any(a.startswith(b) and len(b)>=5 for b in intended)
    def same_title(t):
        return t==expected or (t.startswith(expected) and any(s in t[len(expected):] for s in ("feat","ft")))
    if not any(same_artist(aa) and same_title(tt) for aa,tt in pairs):
        return dict(e,status="candidate",note="歌手和标题的链接名近似；实际标题没有严格匹配，版本需另核。")
    article=doc.select_one(".post-body")
    translation = article and article.find(lambda t:t.name in {"h2","h3","h4","b","strong"} and bool(re.search("歌[詞词].{0,5}翻[譯译]",t.get_text(' ',strip=True))))
    if "翻譯" in text and translation:
        return dict(e,status="zh",note="艺人和标题核对，正文有歌词翻译区；未核对游戏内逐句和时间。")
    return dict(e,status="candidate",note="歌手标题对应；未自动认出正文翻译栏。")


def main():
    shards=m.locs(m.get(SITEMAP)[0])
    with ThreadPoolExecutor(max_workers=3) as pool:
        urls=[u for s in pool.map(lambda q:m.locs(m.get(q)[0]),shards) for u in s]
    paths={m.norm(urlparse(u).path.rsplit('/',1)[-1].removesuffix('.html')):u for u in urls}
    no_hit=[]
    todo=[]
    rows=m.get_rows()
    for n,artists,title in rows:
        exact=m.norm(title)
        urls=set()
        for a in map(m.norm,artists):
            if not a: continue
            us={u for slug,u in paths.items()
                if slug.startswith(a) and (slug[len(a):]==exact
                     or (len(slug)>=21 and len(slug[len(a):])>=6 and exact.startswith(slug[len(a):]))
                     or slug.startswith(a+exact+'feat') or slug.startswith(a+exact+'ft'))}
            urls|=us
        if urls:todo.extend((n,artists,title,u) for u in sorted(urls))
        else:no_hit.append(dict(n=n,source=SOURCE,url=SITEMAP,status="no_hit",note="站点文章目录未匹配艺人+标题；不同链接写法及站外未排除。"))
    print("MusicCool posts",len(paths),"matched metadata",len(todo),flush=True)
    assert len(todo)<=160
    with ThreadPoolExecutor(max_workers=3) as pool:
        confirmed=list(pool.map(lambda args:verify(*args),todo))
    out=HERE/'community-musiccool.jsonl'
    out.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in sorted(no_hit+confirmed,key=lambda r:(r['n'],r['url']))))
    print(dict(Counter(r["status"] for r in confirmed+no_hit)),flush=True)


if __name__=="__main__":main()
