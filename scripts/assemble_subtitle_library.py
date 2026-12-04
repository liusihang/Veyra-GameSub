"""Build a separate GameSub release from delivered subtitles and existing fingerprints.

Run as a module from the repository root. Never write to previous releases.
"""
from pathlib import Path
import argparse
import csv
import hashlib
import json
import re
import sqlite3
import zipfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import closing
from itertools import zip_longest

from gamesub.config import Config

ROOT = Path(__file__).resolve().parents[1]
BASE = "outputs/GameSub-library-retranscribed.sqlite"
MIX = "outputs/GameSub-混音电台精校版/index.tsv"
VERSION = "2026-12-03-r3"
PREVIOUS = "outputs/GameSub-字幕文件库-2026-12-03-r2/GameSub/library.sqlite"
EXPORT = f"outputs/GameSub-字幕文件库-{VERSION}"
CUE_MAP = "双语字幕编号映射.jsonl"


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def ro(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def prepare(root, dest):
    """Copy the source-only base, append four newly available full-mix references."""
    from scripts.build_library import extract
    if dest.exists():
        raise FileExistsError(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    cfg = Config.load(root / "engine.json")
    tracks = rows(root / MIX)
    decoded = json.loads((root / 'local/extra-station-audit/decoded.json').read_text())
    graph = json.loads((root / 'local/extra-station-audit/graph_matches.json').read_text())
    references = {s['path']: (r, s) for r in decoded.values() for s in r['streams']}
    with closing(ro(root / BASE)) as base, closing(sqlite3.connect(dest)) as db:
        if base.execute("select value from meta where key='fingerprint'").fetchone() != (cfg.signature(),):
            raise ValueError("指纹参数不兼容")
        base.backup(db)
        db.execute("pragma cache_size=-98304")
        with ProcessPoolExecutor(min(4, len(tracks))) as pool:
            for item, (duration, fp) in zip(tracks, pool.map(extract, [(root / i['source_audio'], cfg) for i in tracks])):
                bank, stream = references[item['source_audio']]
                source_id = item['audio_id']
                records = [(r, stations) for r, stations in graph[bank['bank']]
                           if f"audio_{bank['bank']}_{r['stream_id']}_{r['stem_id']}" == source_id
                           and r['stem_id'] == stream['stream']]
                # ffprobe/container duration includes Opus pre-skip; libsndfile
                # reports decoded PCM frames. Check the actual OpusHead value.
                with (root/item['source_audio']).open('rb') as raw:
                    header = raw.read(512)
                at = header.index(b'OpusHead')
                pre_skip = int.from_bytes(header[at+10:at+12], 'little') / 48000
                if len(records) != 1 or abs(duration + pre_skip - float(item['source_duration_seconds'])) > .002 or not len(fp):
                    raise ValueError(f"新混音音轨的来源或长度不匹配: {source_id}")
                rec, stations = records[0]
                info = dict(audio_id=source_id, **rec, duration=duration, trackid=None,
                            markers=bank["markers"], radio_config_keys=stations, source_audio=item["source_audio"],
                            refs=[dict(category="mixed_radio", station=item["title"])])
                with db:
                    n = db.execute("insert into tracks(id,title,duration,info) values(?,?,?,?)",
                                   (source_id,item['title'],duration,json.dumps(info,ensure_ascii=False))).lastrowid
                    order = fp[:,1].argsort(kind='stable')
                    db.executemany("insert or ignore into fp values(?,?,?)", ((int(h),n,int(t)) for t,h in fp[order]))
                print(f"{source_id}: {duration:.2f} s", flush=True)
        db.execute("insert into meta values('subtitle_build_base',?)",(BASE,))
        db.commit()


CATEGORY = {
    'podcast':'01-播客','talk':'02-电台谈话','news':'03-新闻','advert':'04-广告',
    'banter':'05-主持人闲聊','speech':'06-DJ对白','ident':'07-台呼','show':'08-节目片段','mixed_radio':'09-长混音电台',
}
PUBLIC_INDEX = "dist/GameSub-bilingual-subtitles-2026-12-01/音轨索引.tsv"


def stamp(ms):
    return f'{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}'


def component(name):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', ' ', name).strip(' .')[:95].rstrip(' .') or '未命名'


def episode_parts(root):
    # Use the archived reconstruction of each episode to group, not to shift the
    # source-local playback clock. In particular some recordings contain two parts.
    parts = {}
    for line in (root/'outputs/电台谈话Opus/分段时间索引.md').read_text().splitlines():
        if not line.startswith('|') or '`audio_' not in line:
            continue
        unit, name, part, start, end, aid = (s.strip() for s in line.strip('|').split('|'))
        if name:
            episode = re.fullmatch(r'\[(.+)\.opus\]\(.+\)',name)[1]
            group = unit
        parts[aid.strip('`')] = (episode,group,part,start,end)
    return parts


def merge(root, dbpath, folder):
    import srt
    from scripts.sub_library_core import load_core
    from scripts.sub_library_radio import load_radio
    from scripts.sub_library_completion import load_completion, SNIPER
    core, core_notes = load_core(root)
    radio, radio_notes = load_radio(root)
    episodes = episode_parts(root)
    overlaps = sorted(core.keys() & radio.keys())
    if set(overlaps) != {aid for aid,(ep,u,*_) in episodes.items() if u in ('补充-A','补充-B')}:
        raise ValueError(f'意料之外的选择冲突: {overlaps}')
    extra, completion_maps, completion_notes = load_completion(root, radio)
    if (core.keys() | radio.keys()) & extra.keys() != {SNIPER}:
        raise ValueError('剩余电台和已精校版本存在未预期的重复录音')
    for row in extra.values():
        row['source_map'] = f'{EXPORT}/{CUE_MAP}'
    chosen = {**radio, **core, **extra}
    public = {r['音轨 ID']:r for r in rows(root/PUBLIC_INDEX)}
    by_group = Counter()
    inventory = []
    stats = Counter({s+k:0 for s in ('双语字幕','仅原文','暂无字幕') for k in ('音轨','条数')})
    with closing(sqlite3.connect(dbpath)) as db:
        if db.execute("select value from meta where key='subtitle_build_base'").fetchone() != (BASE,):
            raise ValueError('准备库不完整')
        tracks = db.execute("select n,id,title,duration,info from tracks order by id").fetchall()
        ids = {t[1] for t in tracks}
        if chosen.keys() != ids:
            raise ValueError(f"字幕或指纹覆盖不同：缺字幕 {ids-chosen.keys()}；缺指纹 {chosen.keys()-ids}")
        for n,aid,title,duration,info in tracks:
            md = json.loads(info)
            cat = md['refs'][0]['category']
            station = md['refs'][0].get('station') or title
            index = public.get(aid,{})
            unit, part = index.get('单元',''), index.get('原节目段','')
            episode = ''; off = ''
            if aid in episodes:
                episode, unit, part, off, _ = episodes[aid]
            elif cat=='podcast':
                episode = title
            row = chosen.get(aid)
            source = 'outputs/GameSub-source-retranscribed/srt/'+aid+'.srt'
            quality = '重转原文（未译）'
            cues = []
            if row:
                cues = row['cues']
                quality = row['quality']
                source = row['source']
                if not cues: raise ValueError(f"成品为空: {aid}")
                if not all(bool(zh.strip()) and bool(src.strip()) for _,_,src,zh,_ in cues):
                    raise ValueError(f"成品缺少一行: {aid}")
                if episode:
                    title = episode + (f' · 原段 {part}' if cat!='podcast' else '')
                elif index:
                    title = index['节目']
                elif cat=='mixed_radio':
                    title = row['title']
                md['subtitle_edition'] = dict(version=VERSION,quality=quality,source=source)
                md['cue_count'] = len(cues)
                db.execute("update tracks set title=?,info=? where n=?",(title,json.dumps(md,ensure_ascii=False),n))
                db.execute("delete from cue where n=?",(n,))
                db.executemany("insert into cue values(?,?,?,?,?,?)",
                               [(n,a/1000,b/1000,src,zh,speaker) for a,b,src,zh,speaker in cues])
            else:
                cues = [(round(a*1000),round(b*1000),src,zh or '',sp) for a,b,src,zh,sp in
                        db.execute("select a,b,src,zh,speaker from cue where n=? order by a",(n,))]
            status = '双语字幕' if row else ('仅原文' if cues else '暂无字幕')
            by_group[cat,status] += 1
            stats[status+'音轨'] += 1
            stats[status+'条数'] += len(cues)
            last = 0
            for i,(a,b,src,zh,_) in enumerate(cues,1):
                if not (last<=a<b<=round(duration*1000) and src.strip()):
                    raise ValueError(f'{aid} #{i} 时间无效或无原文: {last}, {a}, {b}, {duration}')
                last=b
            path=''; digest=''
            if cues:
                subdir = (unit+' - '+episode if unit else episode) if episode else station
                path = (Path(status)/CATEGORY[cat]/component(subdir)/f'{aid}.srt').as_posix()
                out = folder/path
                out.parent.mkdir(parents=True,exist_ok=True)
                content=''.join(f'{i}\n{stamp(a)} --> {stamp(b)}\n'+(zh+'\n' if zh else '')+src+'\n\n'
                                for i,(a,b,src,zh,sp) in enumerate(cues,1))
                out.write_text(content, encoding='utf-8')
                # Round-trip ALL exported blocks independently of the materializer.
                parsed = list(srt.parse(out.read_text(encoding='utf-8')))
                persisted = db.execute("select a,b,src,zh from cue where n=? order by a",(n,)).fetchall()
                if len(parsed)!=len(persisted) or any(
                    (r.index,round(r.start.total_seconds()*1000),round(r.end.total_seconds()*1000),r.content)
                    != (i,round(a*1000),round(b*1000),((zh+'\n') if zh else '')+src)
                    for i,(r,(a,b,src,zh)) in enumerate(zip(parsed,persisted),1)):
                    raise ValueError(f'SRT 回读与运行库不一致: {aid}')
                digest=sha(out)
            else:
                source=''; quality='无可靠转录'
            tid = md.get('trackid_effective') if md.get('trackid_effective') is not None else md.get('trackid')
            inventory.append([aid,status,CATEGORY[cat],station,title,unit,part,off,tid if tid is not None else '',
                              f'{duration:.3f}',len(cues),quality,source,(row or {}).get('source_map') or '',path,digest])
        db.execute("insert or replace into meta values('subtitle_edition',?)",(VERSION,))
        db.commit()
        if db.execute("pragma integrity_check").fetchall() != [('ok',)]:
            raise ValueError("SQLite 结构不完整")
        stats['指纹数'] = db.execute('select count(*) from fp').fetchone()[0]
        stats['指纹音轨'] = len(tracks)
        if db.execute('select count(distinct n) from fp').fetchone()[0] != len(tracks):
            raise ValueError("录音缺指纹")
    fields = ['audio_id','字幕状态','分类','电台或节目','标题','单元','原节目段','该段整集起点','TRACKID','音轨秒数','字幕条数','版本来源','项目内原稿','项目内编号映射','SRT 路径','SRT SHA256']
    with (folder/'音轨索引.tsv').open('w',encoding='utf-8-sig',newline='') as f:
        wr=csv.writer(f,delimiter='\t');wr.writerow(fields);wr.writerows(inventory)
    audit = dict(edition=VERSION,base=BASE,counts=dict(stats),by_category={cat:{s:by_group[cat,s] for s in
                 ('双语字幕','仅原文','暂无字幕')} for cat in CATEGORY},core=core_notes,radio=radio_notes,
                 completion=completion_notes,
                 precedence={k:{'selected':core[k]['source'],'superseded':radio[k]['source']} for k in overlaps})
    return audit, completion_maps


def verify_previous(previous, current):
    """Ensure the upgrade cannot alter recognition or displace accepted translations."""
    import unicodedata
    from collections import defaultdict
    from scripts.sub_library_core import PODCAST_SPLITS, _by_audio

    def words(text):
        return ''.join(c for c in unicodedata.normalize('NFKC', text).casefold()
                       if not (c.isspace() or unicodedata.category(c)[0]=='P'))

    def grouped_cues(db):
        groups = defaultdict(list)
        for n,a,b,src,zh,sp in db.execute('select n,a,b,src,zh,speaker from cue order by n,a'):
            groups[n].append((round(a*1000),round(b*1000),src,zh,sp))
        return groups

    revisions = _by_audio(ROOT/PODCAST_SPLITS/'manifest.json')
    unchanged = 0
    synchronized = []
    with closing(ro(previous)) as old, closing(ro(current)) as new:
        tracks = 'select n,id,duration from tracks order by n'
        track_rows = old.execute(tracks).fetchall()
        if track_rows != new.execute(tracks).fetchall():
            raise ValueError('识别音轨 ID、行号或时长相对上一版发生变化')
        bad = object()
        order = 'select h,n,t from fp order by h,n,t'
        if any(a != b for a,b in zip_longest(old.execute(order),new.execute(order),fillvalue=bad)):
            raise ValueError('指纹记录相对上一版发生变化')
        original, revised = grouped_cues(old), grouped_cues(new)
        for n,aid,_ in track_rows:
            before, after = original[n], revised[n]
            splits = {p['previous_number']:p for p in revisions.get(aid,{}).get('splits',[])}
            if len(after) != len(before)+len(splits):
                raise ValueError(f'{aid}: 字幕数量变化超出六处切点')
            j = 0
            for i, prior in enumerate(before,1):
                got = after[j]
                j += 1
                if split := splits.get(i):
                    tail = after[j]
                    j += 1
                    a,m,b = (split[k] for k in ('start_ms','split_ms','end_ms'))
                    if (prior[:2],got[:2],tail[:2])!=((a,b),(a,m),(m,b)) or not all(
                        words(prior[k])==words(got[k]+tail[k]) for k in (2,3)
                    ) or prior[4]!=got[4] or prior[4]!=tail[4]:
                        raise ValueError(f'{aid}: 第 {i} 条切点或中英台词不同')
                    synchronized.append(dict(audio_id=aid,**split))
                else:
                    if got != prior:
                        raise ValueError(f'{aid}: 第 {i} 条未原样保留')
                    unchanged += 1
    if len(synchronized)!=sum(len(v['splits']) for v in revisions.values()):
        raise ValueError('成片切点没有全部验收')
    return dict(same_tracks_and_durations=True, identical_fingerprint_rows=True,
                original_cues_unchanged=unchanged,synchronized_splits=synchronized)


def listening_views(folder):
    """Convenience views for people replaying full episodes, never references."""
    import srt
    from datetime import timedelta
    from shutil import copyfile
    from collections import defaultdict
    shows = defaultdict(list)
    out = folder/'整集回听'
    files = rows(folder/'音轨索引.tsv')
    for item in files:
        if item['单元'] and item['分类'] == CATEGORY['podcast']:
            dest = out/'播客'/(component(item['标题'])+'.srt')
            dest.parent.mkdir(parents=True, exist_ok=True)
            copyfile(folder/item['SRT 路径'], dest)
        elif item['该段整集起点']:
            ep = item['标题'].split(' · 原段 ')[0]
            off = item['该段整集起点']
            h,m,s,ms=map(int,re.split('[:.]',off))
            shows[ep].append(((3600*h+60*m+s)*1000+ms,item))
    for ep, segments in shows.items():
        path=out/'电台谈话'/(component(ep)+'.srt')
        path.parent.mkdir(exist_ok=True,parents=True)
        cues=[]
        for off, item in sorted(segments, key=lambda pair:pair[0]):
            for block in srt.parse((folder/item['SRT 路径']).read_text()):
                delta = timedelta(milliseconds=off)
                block.start+=delta; block.end+=delta; block.index=len(cues)+1
                if cues and cues[-1].end>block.start:
                    raise ValueError(f'拼接后时间重叠: {ep}')
                cues.append(block)
        path.write_text(srt.compose(cues,reindex=False),encoding='utf-8')
        if len(list(srt.parse(path.read_text())))!=len(cues): raise ValueError(path)
    return len(list(out.rglob('*.srt')))


def export_cue_maps(root, folder, completion_maps):
    """Keep delivery IDs separate from displayed block numbers, including rebased episodes."""
    import srt
    from functools import lru_cache
    @lru_cache(maxsize=16)
    def mapping(path):
        text=(root/path).read_text(encoding='utf-8-sig')
        return json.loads(text) if path.endswith('.json') else [json.loads(l) for l in text.splitlines() if l]
    @lru_cache(maxsize=4)
    def episode_cues(path):
        return {(round(b.start.total_seconds()*1000),round(b.end.total_seconds()*1000),b.content):b.index
                for b in srt.parse((root/path).read_text(encoding='utf-8-sig'))}
    total = 0
    with (folder/CUE_MAP).open('w',encoding='utf-8') as out:
        for item in rows(folder/'音轨索引.tsv'):
            if item['字幕状态']!='双语字幕': continue
            aid,path=item['audio_id'],item['项目内编号映射']
            blocks=list(srt.parse((folder/item['SRT 路径']).read_text()))
            if path:
                if aid in completion_maps:
                    orig=completion_maps[aid]
                else:
                    orig=[r for r in mapping(path) if r.get('audio_id',aid)==aid and not r.get('dropped_reason')]
                if len(orig)!=len(blocks): raise ValueError(f'编号映射与成品数量不符 {aid}: {path}')
            else:
                if item['单元'] not in ('补充-A','补充-B'): raise ValueError(f'未找到编号映射 {aid}')
                h,m,s,ms=map(int,re.split('[:.]',item['该段整集起点']))
                offset=(h*3600+m*60+s)*1000+ms
                parent=episode_cues(item['项目内原稿'])
            for i,b in enumerate(blocks):
                a,e=round(b.start.total_seconds()*1000),round(b.end.total_seconds()*1000)
                if path:
                    r=orig[i]
                    if (r['number'],r['start_ms'],r['end_ms'])!=(b.index,a,e) or not r.get('source_ids'):
                        raise ValueError(f'编号映射时间不符 {aid} #{b.index}: {path}')
                    record=dict(r,audio_id=aid)
                else:
                    record=dict(audio_id=aid,number=b.index,start_ms=a,end_ms=e,
                                episode_srt_number=parent[a+offset,e+offset,b.content],episode_offset_ms=offset)
                out.write(json.dumps(record,ensure_ascii=False,separators=(',',':'))+'\n')
                total+=1
    return total


def documentation(folder, audit):
    stat=audit['counts']
    (folder/'Veyra安装说明.txt').write_text(
        f'GameSub 字幕库更新 · {VERSION}\n\n'
        '适用于已装好的 Windows Veyra GameSub 私有版和独立 GameSub；本包更新字幕数据。\n'
        '1. 完全退出 Veyra。\n'
        '2. 在 veyra_qml_ui.exe 同级的 GameSub 目录里，把原 library.sqlite 备份到别处。\n'
        '3. 从更新 ZIP 取出 GameSub/library.sqlite，放回同一位置。不要把 GameSub 再嵌套一层。\n'
        '4. 启动 Veyra，在 GameSub 字幕显示模式选中文优先或双语。无需另行导入 SRT。\n'
        '独立 GameSub：备份并替换 GameSub.cmd 同级的 library.sqlite，或通过 --db 指定新版文件。\n'
        f"\n本版数据：{stat['指纹音轨']:,} 条录音，{stat['双语字幕音轨']:,} 条有双语字幕。\n"
        f"library.sqlite SHA256: {audit['database_sha256']}\n",encoding='utf-8-sig')
    groups='\n'.join(f"| {CATEGORY[k][3:]} | {v['双语字幕']} | {v['仅原文']} | {v['暂无字幕']} |"
                     for k,v in audit['by_category'].items())
    (folder/'使用说明.md').write_text(f"""# GameSub 字幕文件库 · {VERSION}

**{stat['双语字幕音轨']:,} 条识别音轨全部已有双语字幕，共 {stat['双语字幕条数']:,} 个显示块。** 音轨全部有双语字幕，指的是每条录音都有可显示的中英或中外字幕，歌曲及未听清的片段仍可留空。

- **Windows Veyra：** 完全退出 Veyra，备份安装目录内原有的 GameSub/library.sqlite，再把新版同名文件放回该位置。无需编译或覆盖 EXE。独立 GameSub 后端可以通过 --db 指向新版文件。
- **找字幕：** [音轨索引](音轨索引.tsv) 支持按节目、集数、分类、原段号、TRACKID 或 audio_id 查找。SRT 为 UTF-8；双语的第一部分为简中，第二部分为原语（含英语、西语等）。每个 SRT 文件名为原始 audio_id。
- **整集回听：** 整集回听/ 内有 20 集播客和 15 集电台谈话的节目名版本。谈话整集把原段的字幕时间加上已核对的整集起点并连续编号；同一资源只在识别库计数一次。对游戏实时识别请用 GameSub/library.sqlite。
- **校订出处：** 随附 双语字幕编号映射.jsonl，按 audio_id 和成品字幕序号可反查来源编号或整集精校原稿序号。音轨索引另列项目内原稿与映射出处；部分多轨共用一份映射，要按 audio_id 筛选。用户完整重排的《彼岸》前两组以整集原稿和各段起点追溯，不能套用旧译的字幕编号。《彼岸》第 1、2 集是本地归档顺序，分别对应未编号 A、B 组。TRACKID 仅填写资源已有的值；没有单一 TRACKID 的长混音保留原始标记表于数据库 tracks.info。
- **版本：** 收录 3,763 条剩余电台精校字幕及[最后一轮补听](最后一轮补听.md)。保留 r2 已同步的 Final Act 第一集对轴版。r3 同步 Drunk Kings #404、#405 和 The Safe Trap #022 共六处接话切点；其他字幕原样保留。详见 校验.json。
- **长混音：** The Sniper of La Perle 在 00:00:56.800–00:00:57.600 新补「我也是」。此前约 1.9 秒的叠加人声未可靠听清；其余回听区间主要是歌曲。

| 分类 | 双语音轨 | 仅原文 | 暂无字幕 |
|---|---:|---:|---:|
{groups}

警用频道的实时播报使用单独的规则及词库。本包覆盖按录音指纹识别的字幕。未改动旧库、游戏资源或已发布的 Veyra 程序包。
""",encoding='utf-8')


def archives(folder, dist):
    """Write two portable downloads, then compare their contents with the release."""
    for label,player in [('字幕文件库',False),('Veyra字幕库更新',True)]:
        import tempfile
        dest=dist/f'GameSub-{label}-{VERSION}.zip'
        if dest.exists(): raise FileExistsError(dest)
        with tempfile.NamedTemporaryFile(dir=dist,prefix='.subtitles-',suffix='.tmp',delete=False) as f:
            tmp = Path(f.name)
        try:
            if player:
                paths=[folder/'GameSub/library.sqlite',folder/'Veyra安装说明.txt']
            else:
                paths=sorted(p for p in folder.rglob('*') if p.is_file() and p.suffix!='.sqlite')
            with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED,compresslevel=4) as z:
                for p in paths: z.write(p,p.relative_to(folder))
            with zipfile.ZipFile(tmp) as z:
                if len(z.namelist())!=len(paths): raise ValueError('ZIP 文件数不符')
                for p in paths:
                    with z.open(p.relative_to(folder).as_posix()) as f:
                        if hashlib.file_digest(f,'sha256').hexdigest()!=sha(p):
                            raise ValueError(f'ZIP 内容不一致: {p}')
            tmp.rename(dest)
        finally:
            tmp.unlink(missing_ok=True)


def main():
    import tempfile
    from shutil import copyfile
    from scripts.sub_library_completion import LISTENED
    from scripts.smoke_subtitle_library import verify
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--prepared-db',type=Path,default=ROOT/PREVIOUS,
                   help='复用已准备的数据库（默认使用上一版识别库的完整指纹）')
    a=p.parse_args()
    out=ROOT/EXPORT
    if out.exists(): raise FileExistsError(out)
    prior=ROOT/PREVIOUS
    with tempfile.TemporaryDirectory(prefix='sub-library-',dir=ROOT/'local') as tmp:
        work=Path(tmp)
        folder=work/out.name
        dbpath=folder/'GameSub/library.sqlite'
        dbpath.parent.mkdir(parents=True)
        previous=work/'previous.sqlite'
        if any(Path(f'{prior}{suffix}').exists() for suffix in ('-wal','-journal')):
            raise ValueError('上一版发布库不应存在未合并日志')
        copyfile(prior,previous)
        if a.prepared_db.resolve()==prior.resolve():
            copyfile(previous,dbpath)
        elif a.prepared_db.is_file():
            with closing(ro(a.prepared_db)) as src, closing(sqlite3.connect(dbpath)) as dst: src.backup(dst)
        else:
            raise FileNotFoundError(a.prepared_db)
        print('数据库副本就绪，正在合并字幕',flush=True)
        audit,completion_maps=merge(ROOT,dbpath,folder)
        print(json.dumps(audit['counts'],ensure_ascii=False),flush=True)
        audit['listening_episodes']=listening_views(folder)
        audit['cue_maps']=export_cue_maps(ROOT,folder,completion_maps)
        audit['previous_comparison']=verify_previous(previous,dbpath)
        print('已核对字幕映射及上一版指纹，正在回放验证',flush=True)
        audit['file_playback']=verify(ROOT,dbpath,full_radio=True)
        if not audit['file_playback']['ok']:
            raise ValueError(f"运行时回放失败: {[c['case'] for c in audit['file_playback']['cases'] if not c['ok']]}")
        audit['database_sha256']=sha(dbpath)
        (folder/'校验.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2)+'\n', encoding='utf-8')
        copyfile(ROOT/LISTENED/'回填说明.md',folder/'最后一轮补听.md')
        documentation(folder,audit)
        with tempfile.TemporaryDirectory(prefix='.sub-library-',dir=out.parent) as staging:
            copied = Path(staging)/out.name
            print('已通过回放，正在复制共享库并生成下载包',flush=True)
            files = sorted(p for p in folder.rglob('*') if p.is_file())
            for directory in {p.parent.relative_to(folder) for p in files}:
                (copied/directory).mkdir(parents=True,exist_ok=True)
            with ThreadPoolExecutor(max_workers=12) as pool:
                for _ in pool.map(lambda p: copyfile(p,copied/p.relative_to(folder)),files):
                    pass
            if sha(copied/'GameSub/library.sqlite')!=audit['database_sha256']:
                raise ValueError('共享库副本校验不一致')
            archives(folder,ROOT/'dist')
            copied.rename(out)
        print(json.dumps(audit['counts'],ensure_ascii=False),flush=True)

if __name__=='__main__':
    main()
