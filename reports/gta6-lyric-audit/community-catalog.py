"""Match the complete GTA track roster to public catalog metadata; store evidence links only."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen
from xml.etree.ElementTree import fromstring
import json
import re
import unicodedata

from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
LIST = HERE.parent / "GTA6-电台曲目名单-2026-12-03.md"
CHINESE = re.compile(r"[\u4e00-\u9fff]")
LB = "https://www.langbeats.app"
LP = "https://lyricspros.com"
SAFE_SUFFIX = re.compile(r"(?i)[\s_-]+(?:hd[\s_-]+upgrade|(?:official[\s_-]+)?(?:music[\s_-]+)?video|official[\s_-]+audio|(?:official[\s_-]+)?lyric(?:s|[\s_-]+video)?|hq[\s_-]+audio|album[\s_-]+version)$")


def norm(s):
    s = unicodedata.normalize("NFKD", unescape(unquote(s))).casefold()
    return "".join(x for x in s if unicodedata.category(x)[0] in "LN")


def get(url):
    with urlopen(Request(url, headers={"Accept-Encoding": "identity"}), timeout=14) as response:
        return response.read(), response.headers


def locs(data):
    return [i.text for i in fromstring(data).findall(".//{*}loc") if i.text]


def lyricspros_catalog():
    template = LP + "/wp-json/wp/v2/posts?_fields=title,link&per_page=100&page={}"
    first, headers = get(template.format(1))
    count = int(headers["X-WP-TotalPages"])
    with ThreadPoolExecutor(max_workers=3) as ex:
        pages = [json.loads(first)] + list(ex.map(lambda i:json.loads(get(template.format(i))[0]), range(2, count+1)))
    entries = [p for page in pages for p in page]
    assert len(entries) == int(headers["X-WP-Total"])
    for p in entries:
        rendered = p["title"]["rendered"]
        m = re.search(r"^(.*?)\s*(?:完整)?[歌詞词]{2}(?:[^｜|]{0,50})[｜|]\s*(.+)$",unescape(rendered))
        if m:
            yield m.group(2),m.group(1),p["link"]


def langbeats_catalog():
    index = locs(get(LB + "/sitemap.xml")[0])
    # The site groups canonical unprefixed song shards before the localized versions.
    for batch_start in range(1,len(index),3):
        with ThreadPoolExecutor(max_workers=3) as ex:
            shards = list(ex.map(lambda url:locs(get(url)[0]), index[batch_start:batch_start+3]))
        for urls in shards:
            if urls and all(re.match(r"^/(?:es|ja|zh)/",urlparse(u).path) for u in urls):
                return
            for u in urls:
                path = urlparse(u).path.split("/")
                if len(path) == 5 and path[2] == "song":
                    yield path[3],path[4],LB+"/zh"+urlparse(u).path


def get_rows():
    return [(int(n),tuple(a.strip() for a in re.split(r"(?i)\s+/(?:\s+)|\s+(?:feat\.|ft\.|featuring)\s+|,\s+",unescape(ar)) if a.strip()),unescape(t).strip())
            for n,ar,t in re.findall(r"^\| (\d+) \| ([^|]+) \| ([^|]+) \|",LIST.read_text(),re.M)]


def verify(source, n, url):
    evidence = {"n":n,"url":url,"source":source}
    try:
        html,_=get(url)
        s=BeautifulSoup(html,"html.parser")
    except Exception as e:
        return dict(evidence,status="unavailable",note=f"作品页无法读取：{e}")
    main=s.find('main') or s.find('article') or s
    if source == "Langbeats":
        # Lyrics lines use explicit lang=zh; count Chinese glyphs on the line elements only.
        lines=[a.get_text(" ",strip=True) for a in main.select('[lang="zh"]')]
        substantial=[line for line in lines if len(CHINESE.findall(line)) >= 3]
        if len(substantial)>=5:
            return dict(evidence,status="zh",note=f"中文页逐行翻译栏命中 {len(substantial)} 行汉字；平台文案未鉴定译者，未核对游戏版本或时间码")
        original=[a.get_text(" ",strip=True) for a in main.select('[lang]:not([lang="zh"])')]
        if len([line for line in original if line.strip()]) >= 5 and not substantial:
            return dict(evidence,status="original",note="作品页显示原词，未找到实际汉字译词；网页标题若写中文翻译，仍以正文为准")
        return dict(evidence,status="candidate",note="曲名和艺人匹配，未检出足够的中文歌词行")
    h2=[h.get_text(' ',strip=True) for h in main.find_all(['h2','h3'])]
    plain=main.get_text(' ',strip=True)
    if any(re.search(r"完整歌[詞词]|歌[詞词]與.*翻[譯译]|歌[詞词].*中[文譯译]|中[文譯译].*歌[詞词]",x) for x in h2) and re.search(r"中[文譯译]|繁體中",plain):
        return dict(evidence,status="zh",note="作品页列原文歌词与中文翻译；未核对游戏版本或时间码")
    return dict(evidence,status="candidate",note="目录匹配；作品页未可靠识别出中文翻译，需复核")


def main():
    p=argparse.ArgumentParser()
    p.add_argument("site", choices=("Langbeats","LyricsPros"))
    opt=p.parse_args()
    source=opt.site
    site=LB+'/sitemap.xml' if source == "Langbeats" else LP+'/wp-json/wp/v2/posts?_fields=title,link&per_page=100'
    tracks=get_rows()
    assert len(tracks)==796
    catalog=list(langbeats_catalog() if source=="Langbeats" else lyricspros_catalog())
    keys=defaultdict(list)
    for ar,title,url in catalog:
        arkn=norm(ar)
        keys[(arkn,norm(title))].append(url)
        noextra=SAFE_SUFFIX.sub("",title)
        if noextra!=title:
            keys[(arkn,norm(noextra))].append(url)
    print(source,"parsed song entries",len(catalog),flush=True)
    matched=defaultdict(list)
    misses=[]
    for n,artists,title in tracks:
        urls=sorted({u for ar in artists for u in keys.get((norm(ar),norm(title)),[])})
        if urls:
            matched[n]=urls
        else:
            misses.append({"n":n,"status":"no_hit","url":site,"source":source,"note":"仅本目录曲名、艺人严格比对未命中；别名、其他版本及站外未排除"})
    print(source,"matched",len(matched),"URLs",sum(map(len,matched.values())),flush=True)
    # Refuse unexpected request volume, rather than treating unusually many matches as valid.
    assert sum(map(len,matched.values()))<=200
    todo = [(source,n,u) for n,urls in matched.items() for u in urls]
    with ThreadPoolExecutor(max_workers=3) as ex:
        verified=list(ex.map(lambda args:verify(*args),todo))
    out=HERE/("community-"+source.lower()+".jsonl")
    out.write_text("".join(json.dumps(x,ensure_ascii=False)+"\n" for x in sorted(misses+verified,key=lambda x:(x["n"],x["url"]))))
    print(source, dict(Counter(x["status"] for x in misses+verified)),out,flush=True)


if __name__=="__main__":
    main()
