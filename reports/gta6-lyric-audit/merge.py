"""Build the deduplicated Chinese lyric evidence index; retain no lyric text."""
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit
import argparse
import csv
import html
import json
import re

ROOT = Path(__file__).parent
DEFAULT_CATALOG = ROOT.parent / 'GTA6-电台曲目名单-2026-12-03.md'
FILES = ('platforms.jsonl','platforms_reviewed.jsonl','platforms_aliases.jsonl',
         'community.jsonl','originals.jsonl','amll.jsonl','manual.jsonl')
LABEL = {'zh':'查到中文译词', 'native_zh':'中文原词', 'instrumental':'器乐／无须译词',
         'original':'查到原词，未核到中译', 'partial':'只有零散唱词或译词',
         'platform_instrumental':'平台标为纯音乐，游戏版待核',
         'candidate':'有线索，待核', 'no_hit':'所查来源未命中', 'unavailable':'缺少可核来源'}
# Highlights a useful next action. All non-contradictory sources remain attached.
ORDER = ('native_zh','zh','instrumental','partial','original','platform_instrumental','candidate','no_hit','unavailable')
SHOW = set(ORDER[:-2])

def catalog(path):
    rows={}
    for line in path.read_text().splitlines():
        row=[html.unescape(x.strip()) for x in line.strip('|').split('|')]
        if len(row)!=5 or not row[0].isdecimal():continue
        n=int(row[0])
        assert n not in rows, n
        trackids=re.findall(r'\b[0-9a-f]{8}\b',row[4])
        assert len(trackids) in (1,2), (n,trackids)
        rows[n]=dict(n=n,artist=row[1],title=row[2],station=row[3],ids=trackids)
    assert sorted(rows)==list(range(1,797))
    assert len(set(v for r in rows.values() for v in r['ids']))==800
    return rows

def manifest(path, rows):
    data=json.loads(path.read_text())
    by_hash={r['hash']:r for r in data}
    assert len(by_hash)==800
    for r in rows.values():
        assert all(h in by_hash for h in r['ids']), r
        r['game_seconds']=[round(by_hash[h]['duration_ms']/1000,3) for h in r['ids']]
    return rows

def load(rows, partial):
    sources={}; found=defaultdict(list)
    curated={}
    for f in FILES:
        path=ROOT/f
        if not path.is_file():
            if not partial and f in ('platforms.jsonl','community.jsonl','originals.jsonl','amll.jsonl','manual.jsonl'):
                raise ValueError(f'missing {f}')
            continue
        tally=defaultdict(set)
        for i,l in enumerate(path.read_text().splitlines(),1):
            if not l.strip():continue
            d=json.loads(l)
            n,stat=d['n'],d['status']
            assert type(n)==int and n in rows, (f,i,n)
            assert stat in LABEL, (f,i,stat)
            u=d.get('url') or ''
            if u:
                assert urlsplit(u).scheme=='https' and urlsplit(u).netloc, (f,i,u)
            elif stat in {'zh','instrumental','native_zh','partial','original'}:
                raise ValueError(f'{f}:{i} needs evidence URL for {stat}')
            if f=='platforms_reviewed.jsonl' and d.get('exclude_primary'):
                curated[n]=f
            tally[d['source']].add(n)
            found[n].append(dict(d,evidence_file=f))
        for s,numbers in tally.items():
            sources.setdefault(s,set()).update(numbers)
    for n,f in curated.items():
        found[n]=[record for record in found[n] if record['evidence_file']!='platforms.jsonl']
    return found,{s:len(trackset) for s,trackset in sorted(sources.items())}

def link(label,url):
    return f'[{label}](<{url}>)'

def classification(d):
    # A platform may label a karaoke recording or a no-lyrics entry as pure music.
    if d['status']=='instrumental' and d['source']=='网易云音乐':
        return 'platform_instrumental'
    if d['status']=='native_zh' and d['source']=='网易云音乐' and d['n']!=278 and not d.get('reviewed_native'):
        return 'candidate'
    return d['status']

def merge(args):
    rows=manifest(args.manifest,catalog(args.catalog))
    evidence, sources=load(rows,args.partial)
    counts=Counter()
    counts_station=defaultdict(Counter)
    conflicts=[]
    for n,r in rows.items():
        ev=evidence[n]
        status_set={classification(d) for d in ev}
        if {'instrumental','zh'} <= status_set or {'instrumental','native_zh'} <= status_set:
            conflicts.append(n)
        r['status']=next((k for k in ORDER if k in status_set),'unavailable')
        r['evidence']=ev
        counts[r['status']]+=1
        for station in r['station'].split('、'):
            counts_station[station][r['status']]+=1
    out=args.out;out.mkdir(parents=True,exist_ok=True)
    (out/'覆盖统计.json').write_text(json.dumps({'songs':len(rows),'recordings':800,'counts':{s:counts[s] for s in ORDER},'source_coverage':sources,'conflicts':conflicts,'stations':counts_station},ensure_ascii=False,indent=2)+'\n')
    positive=lambda r: sorted((v for v in r['evidence'] if v['status'] in SHOW and v.get('url')), key=lambda d:(ORDER.index(d['status']),d['source'],d['url']))
    with (out/'逐曲来源.jsonl').open('w') as file:
        for r in rows.values():
            file.write(json.dumps(r,ensure_ascii=False)+'\n')
    with (out/'逐曲来源.tsv').open('w',encoding='utf-8-sig',newline='') as file:
        writer=csv.writer(file,delimiter='\t')
        writer.writerow(('序号','艺人','歌名','电台','游戏资源ID','游戏版秒数','调查结果','证据链接','证据说明','检索来源'))
        for r in rows.values():
            ps=positive(r)
            writer.writerow((r['n'],r['artist'],r['title'],r['station'],','.join(r['ids']),
                ','.join(str(v) for v in r['game_seconds']),LABEL[r['status']],
                '；'.join(dict.fromkeys(d['url'] for d in ps)),
                '；'.join(f"{d['source']}：{d.get('note','')}" for d in ps),
                '、'.join(dict.fromkeys(d['source'] for d in r['evidence']))))
    with (out/'逐曲来源.md').open('w') as file:
        def line(s):print(s,file=file)
        line('# GTA VI 歌词中文来源逐曲索引\n')
        line('以已保存的 796 个曲目组、800 个游戏 ID 为范围。链接证明对应作品有该来源；多数属于发行版或其他录制，实际采用前须核对游戏录音和时间轴。未命中是本次所查来源的状态。\n')
        for status in ORDER:
            line(f'## {LABEL[status]}（{counts[status]}）\n')
            line('| 序号 | 艺人 | 曲目 | 游戏 ID | 证据 |')
            line('| ---: | --- | --- | --- | --- |')
            for r in rows.values():
                if r['status']!=status:continue
                ev=list(dict.fromkeys(link(d['source'],d['url']) for d in positive(r)))
                artist=r['artist'].replace('|',r'\|'); title=r['title'].replace('|',r'\|')
                ids='、'.join(f'`{x}`' for x in r['ids'])
                proof='、'.join(ev) if ev else '—'
                line(f"| {r['n']} | {artist} | {title} | {ids} | {proof} |")
            line('')
    print({s:counts[s] for s in ORDER})
    print(sources)
    print('conflicts',conflicts)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--catalog',type=Path,default=DEFAULT_CATALOG)
    p.add_argument('--manifest',type=Path,required=True)
    p.add_argument('--out',type=Path,default=ROOT)
    p.add_argument('--partial',action='store_true')
    merge(p.parse_args())
