"""Match a pinned community TTML catalogue and retain link evidence only."""
from collections import defaultdict, Counter
import argparse
import html
import json
import re
import time
import unicodedata
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from xml.etree import ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).parent
REPO = 'amll-dev/amll-ttml-db'
REV = '1f62b7b06f152f3087b1af90b9c5c0e1c217df40'
RAW = f'https://raw.githubusercontent.com/{REPO}/{REV}'
INDEX = 'metadata/raw-lyrics-index.jsonl'
CAT = ROOT.parent / 'GTA6-电台曲目名单-2026-12-03.md'
HAN = re.compile(r'[\u3400-\u9fff\U00020000-\U000323af]')
LANG = '{http://www.w3.org/XML/1998/namespace}lang'
ROLE = '{http://www.w3.org/ns/ttml#metadata}role'
VERSION = re.compile(r'\b(remix|rmx|live|edit|dub|acoustic|cover|karaoke|demo|rework|instrumental|sped up|slowed|remaster(?:ed)?)\b', re.I)
TAGS = re.compile(r'\s*[\(\[][^\)\]]*[\)\]]\s*$')

def norm(s):
    s = unicodedata.normalize('NFKD', html.unescape(s).casefold()).replace('&', ' and ')
    return ''.join(c for c in s if c.isalnum())

def artists(s):
    return {norm(x) for x in re.split(r'\s+(?:ft\.?|feat\.?)\s+|\s+[/&×+]\s+|\s*,\s*', html.unescape(s), flags=re.I) if norm(x) not in {'', 'special', 'score', 'variousartists'}}

def catalog():
    for row in CAT.read_text().splitlines():
        fields = [html.unescape(x.strip()) for x in row.strip('|').split('|')]
        if len(fields) == 5 and fields[0].isdecimal():
            n,a,t,station,ids=fields
            yield int(n), a, t

def req(path):
    r = Request(f'{RAW}/{path}', headers={'User-Agent':'GTA6Sub citation metadata audit/1.0'})
    with urlopen(r, timeout=20) as f:
        return f.read()

def translation(root):
    lines, originals = [], []
    for e in root.iter():
        tag=e.tag.split('}')[-1]
        if tag == 'p': originals.append(e)
        if e.attrib.get(ROLE) == 'x-translation':
            lines.append((e.attrib.get(LANG, ''), ''.join(e.itertext())))
        if tag == 'translation':
            lang = e.attrib.get(LANG, '')
            lines.extend((lang, ''.join(s.itertext())) for s in e if s.tag.split('}')[-1] == 'text')
    vals = {re.sub(r'\s+', '', t) for lang, t in lines if (lang.lower().split('-')[0] in {'zh','yue'} or not lang) and len(HAN.findall(t)) >= 3}
    return len(vals), len(originals)

def run(inspect=False):
    tracks=defaultdict(list)
    for row in req(INDEX).splitlines():
        obj=json.loads(row)
        m=dict(obj['metadata'])
        if 'musicName' not in m or 'artists' not in m:continue
        for t in m['musicName']:
            tracks[norm(t)].append((t,m,obj['rawLyricFile']))
            base=TAGS.sub('',t)
            if base!=t and not VERSION.search(t[len(base):]):
                tracks[norm(base)].append((t,m,obj['rawLyricFile']))
    totals=Counter()
    with (ROOT/'amll.jsonl').open('w') as out:
        for n, a, t in catalog():
            hits={}
            for title,data,path in tracks.get(norm(t),[]):
                if a_set:=artists(a):
                    match = any(artists(v)&a_set or norm(v) in a_set for v in data['artists'])
                    if match: hits[path]=(title,data,path)
            if not hits:
                status='no_hit'
                if not inspect:
                    out.write(json.dumps(dict(n=n,status=status,source='AMLL TTML',url='',note='固定快照的题名与艺人未匹配'),ensure_ascii=False)+'\n')
                totals[status]+=1
                continue
            for title, data, path in hits.values():
                url=f'https://github.com/{REPO}/blob/{REV}/raw-lyrics/{path}'
                if inspect:
                    print(n,a,t,'->',title,' / '.join(data['artists']),path)
                    continue
                try:
                    count, originals = translation(ET.fromstring(req(f'raw-lyrics/{path}')))
                    status='zh' if count >= 3 else ('candidate' if count else 'original')
                    note=(f'词库题名 {title}；逐词源有 {count} 条至少 3 个汉字的不同译句（原词 {originals} 行）；游戏版时间轴待对齐'
                          if count else f'词库题名 {title}；有原词节点 {originals} 行，未核到中文译文')
                except HTTPError as e:
                    status, note = 'unavailable', f'TTML HTTP {e.code}'
                    if e.code in (403, 429):
                        raise
                except (OSError,ET.ParseError) as e:
                    status, note = 'unavailable', f'TTML 暂不可核：{type(e).__name__}'
                totals[status]+=1
                out.write(json.dumps(dict(n=n,status=status,source='AMLL TTML',url=url,note=note),ensure_ascii=False)+'\n')
                time.sleep(.3)
    print(dict(totals))

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--inspect',action='store_true')
    run(parser.parse_args().inspect)
