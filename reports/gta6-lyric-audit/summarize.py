"""Summarize the local, deduplicated source index without duplicating lyric text."""
import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit
from merge import LABEL, ORDER

p=Path(__file__).parent
out=p
stats=json.loads((out/'覆盖统计.json').read_text())
tracks={r['n']:r for l in (out/'逐曲来源.jsonl').read_text().splitlines() if (r:=json.loads(l))}
counts=stats['counts']
marks={
    11:'已有玩家中英对照；与平台来源可交叉核对。',
    47:'《B 小调弥撒》Sanctus 有中文唱词。使用前需要按游戏演出对齐。',
    129:'除平台外，另有逐词社区稿；有同曲多录音 ID 时仍分别校时。',
    278:'粤语原唱；有中文原词，因此单列。',
    424:'以原声专辑发行版为准；旧 demo 的部分歌词不同。',
    570:'Sexyy Red Remix；不可用于替代原版。',
    571:'Real Dimez 原版；任务片段只能支持听得到的部分。',
    209:'DWNPLY 游戏曲，与同名歌手或作品区分。',
    210:'DWNPLY 游戏曲；任务里的片段不代表整首。',
    733:'B 站标准版 P5 与发行录音可作参考；游戏内的录音时长另见索引。',
}
url_bundles={
    'www.bilibili.com':'B 站','music.163.com':'网易云',
    'lyricspros.com':'Lyrics Pros','www.langbeats.app':'Langbeats',
}

def detail(r):
    for d in r['evidence']:
        parse=urlsplit(d.get('url',''))
        if r['status'] in {'zh','native_zh'} and d['status'] not in {'zh','native_zh'}:
            continue
        if d['status'] in {'no_hit','unavailable'} or not parse.netloc:
            continue
        yield f"[{url_bundles.get(parse.netloc,d['source'])}](<{d['url']}>)"

with (out/'调查报告.md').open('w') as f:
    def put(s=''):print(s,file=f)
    put('# GTA VI 现有中文歌词调查｜2026-12-03')
    put()
    put(f"在本地名单的 {stats['songs']} 个曲目组、{stats['recordings']} 个游戏录音 ID 中，查到 **{counts['zh']} 首有现成中文译词**，另有 **{counts['native_zh']} 首有中文原词**。此数是本轮在具体来源中查到的下限；别名、未索引的译词、平台地区差异和游戏独占录音都可能影响检索。译词对应音乐作品，游戏录音的剪辑和时间轴需要另核。")
    put()
    put('逐首可点开证据：[按结果查看](逐曲来源.md) · [筛选表 TSV](逐曲来源.tsv) · [完整证据 JSONL](逐曲来源.jsonl) · [计数 JSON](覆盖统计.json)')
    put()
    put('| 调查结果 | 曲目数 |')
    put('| --- | ---: |')
    for s in ORDER:put(f"| {LABEL[s]} | {counts[s]} |")
    put()
    put('## 关键曲目\n')
    put('| 曲目（名单序号） | 本轮结果 | 可核对来源 | 版本说明 |')
    put('| --- | --- | --- | --- |')
    for n,remark in marks.items():
        r=tracks[n]
        shown='、'.join(list(dict.fromkeys(detail(r)))[:4]) or '—'
        put(f"| {r['artist']} — {r['title']}（{n}） | {LABEL[r['status']]} | {shown} | {remark} |")
    put()
    put('## 调查范围和核查方法\n')
    put('- 曲目范围以项目[原曲名单](曲目范围.md)为准；按序号合并证据，保留四组同名同艺人录音的全部 ID。游戏时长来自 NAS 的游戏录音索引。Rockstar [Credits](https://www.rockstargames.com/VI/credits)用于核对曲名和表演者，[官方音乐页](https://www.rockstargames.com/VI/music)用于核对专辑版本。')
    put('- 网易云：核对公开检索返回的曲名、艺人和版本，读取原词及译词字段，过滤署名等元数据，由独立字段、正文中可核对的中文行作为依据；用 Rockstar 别名复查一部分首轮未命中或未出译词的结果。行数比例没有逐句对齐，平台字段标注也不等同于翻译质量。详见[网易云取证方法](platforms.md)。')
    put('- 社区：筛查 Langbeats 和 Lyrics Pros 公开目录，逐页核对命中的译文，另查 B 站和其他直接发表译词的来源。B 站把实见歌曲字幕、仅视频或电台标题、仅 DJ 对白分开。详见[社区检索记录](community.md)。')
    put('- GTA 原声和剧情：以官方专辑、音乐署名、逐曲分 P 和可核歌词证据为准；不把游戏任务对白、曲名字幕或另一首同名歌计作全曲中译。详见[原声与剧情曲检索](originals.md)。')
    put('- AMLL：比对[官方开源词库固定快照](https://github.com/amll-dev/amll-ttml-db/tree/1f62b7b06f152f3087b1af90b9c5c0e1c217df40)，读取匹配文件的中文翻译角色或语言标签，仅保留链接和行数。')
    put('- 只看到少量歌词、只看到原词、版本有疑问和未命中采用不同状态。平台“纯音乐”标注独立列出；乐曲编制有明确证据时才确认无须译词。报告不附歌词正文。')
    put()
    put('## 按电台分布\n')
    put('跨电台曲目会在各电台各计一次；因此不把本表列相加当作全库总数。\n')
    put('| 电台 | 曲目数 | 查到中译 | 中文原词 | 确认器乐 | 其他状态 |')
    put('| --- | ---: | ---: | ---: | ---: | ---: |')
    for s,c in sorted(stats['stations'].items(),key=lambda item:(-sum(item[1].values()),item[0])):
        c=Counter(c)
        total=sum(c.values())
        put(f"| {s} | {total} | {c['zh']} | {c['native_zh']} | {c['instrumental']} | {total-c['zh']-c['native_zh']-c['instrumental']} |")
