"""Burn existing police subtitles into the five normal-gameplay review videos."""
import argparse
from bisect import bisect_right
import csv
from functools import lru_cache
import json
from pathlib import Path
import re
import subprocess

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
REVIEW = (ROOT / 'outputs/警用电台-正常游玩录像验收-2026-12-04/人工校正').resolve()
OUT = REVIEW / '字幕审查版'
TEXT = (ROOT / 'outputs/警用电台-信息版本定稿-2026-12-04/全量-可用信息版本.csv').resolve()
WIDTH, PANEL = 640, 200


def run(args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def clock(seconds, srt=False):
    ms = round(seconds * 1000) if srt else round(seconds * 10) * 100
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return (f'{h:02}:{m:02}:{s:02},{ms:03}' if srt
            else f'{m + 60*h:02}:{s:02}.{ms // 100}')


def player_time(mapping, seconds):
    breaks = mapping['breaks']
    i = max(0, bisect_right([b['decoded_seconds'] for b in breaks], seconds) - 1)
    return seconds + breaks[i]['offset_seconds']


@lru_cache(maxsize=None)
def font(size):
    path = subprocess.check_output(['fc-match', '-f', '%{file}', 'PingFang SC'], text=True)
    return ImageFont.truetype(path, size)


def wrap(text, f, width):
    # Preserve words in English while allowing natural Chinese line breaks.
    words = text.split() if ' ' in text else list(text)
    separator = ' ' if ' ' in text else ''
    lines, line = [], ''
    for word in words:
        trial = line + (separator if line else '') + word
        if line and f.getlength(trial) > width:
            lines.append(line)
            line = word
        else:
            line = trial
    if line:
        lines.append(line)
    return lines


def card(path, event=None, untested=False):
    im = Image.new('RGB', (WIDTH, PANEL), '#101820')
    d = ImageDraw.Draw(im)
    if event is None:
        d.text((18, 22), '警用电台 · 人工校正', font=font(22), fill='#dce7ef')
        d.text((18, 66), '此段尚未运行匹配，可记录电台出现的时间。' if untested
               else '当前无候选字幕；听到电台可记录时间并补充。',
               font=font(19), fill='#9aabb9')
    else:
        color = '#8ad7cf' if event['verified'] else '#ffd178'
        header = (f"{event['event_id']}  {clock(event['start'])}—{clock(event['end'])}"
                  f"  {event['backend_label']}  {'波形核实' if event['verified'] else '待核实'}")
        d.text((18, 9), header, font=font(15), fill=color)
        y = 36
        zh_font = font(22)
        zh = wrap(event['zh'], zh_font, WIDTH - 36)
        assert len(zh) <= 2, (event['event_id'], zh)
        for line in zh:
            d.text((18, y), line, font=zh_font, fill='white')
            y += 29
        y = max(y + 8, 100)
        en_font = font(17)
        en = wrap(event['canonical_en'], en_font, WIDTH - 36)
        assert len(en) <= 3, (event['event_id'], en)
        for line in en:
            d.text((18, y), line, font=en_font, fill='#c7d3dd')
            y += 23
        assert y <= PANEL - 17, (event['event_id'], y)
        d.text((18, 180), '现有库字幕 · 候选内容待人工听校', font=font(12), fill='#8fa1b1')
    im.save(path)


def prepare():
    OUT.mkdir(exist_ok=True)
    media = json.loads((REVIEW / '播放文件核验.json').read_text())
    mappings = json.loads((REVIEW / '播放器时间映射.json').read_text())
    events = json.loads((REVIEW.parent / '正常录像验收汇总.json').read_text())['events']
    wanted = {e['audio_id'] for e in events}
    texts = {}
    with TEXT.open(encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            if row['asset_id'] in wanted:
                assert row['asset_id'] not in texts
                texts[row['asset_id']] = row
    assert texts.keys() == wanted
    table_times = {}
    table = (REVIEW / '候选核对表.md').read_text()
    for match in re.finditer(r'^\| (E\d{3}) \| (\d+):(\d+\.\d+)—(\d+):(\d+\.\d+) \|', table, re.M):
        key, am, asec, bm, bsec = match.groups()
        table_times[key] = (int(am)*60+float(asec), int(bm)*60+float(bsec))
    for i, e in enumerate(events, 1):
        e['event_id'] = f'E{i:03}'
        e.update({k: texts[e['audio_id']][k] for k in ['canonical_en', 'zh']})
        assert e['canonical_en'] and e['zh']
        # Keep exactly the candidate times used in the existing correction table.
        origin = e['waveform_origin'] if e['verified'] else e['predicted_origin']
        e['start'] = player_time(mappings[e['stem']], origin)
        e['end'] = player_time(mappings[e['stem']], origin + e['source_seconds'])
        e['backend_label'] = '、'.join(label for key, label in
                                     [('baseline', '基线'), ('target', '增强')]
                                     if key in e['backends'])
        # Check the time semantics against the already delivered table.
        a, b = table_times[e['event_id']]
        assert abs(a-e['start']) < .06 and abs(b-e['end']) < .06, e['event_id']
    manifest = []
    for m in media:
        stem = m['stem']
        video = Path(m['file'])
        duration = float(m['probe']['format']['duration'])
        es = sorted((e for e in events if e['stem'] == stem), key=lambda e: e['start'])
        for a, b in zip(es, es[1:]):
            assert a['end'] <= b['start'], ('overlapping candidates', a, b)
        folder = OUT / ('cards-' + stem)
        folder.mkdir(exist_ok=True)
        blank = folder / 'blank.png'
        card(blank)
        segments = [(0.0, blank)]
        for e in es:
            image = folder / (e['event_id'] + '.png')
            card(image, e)
            segments.extend([(e['start'], image), (e['end'], blank)])
        if m['test_seconds'] is not None:
            untested = folder / 'untested.png'
            card(untested, untested=True)
            segments.append((float(m['test_seconds']), untested))
        segments.sort(key=lambda pair: pair[0])
        concat = folder / 'cards.ffconcat'
        lines = ['ffconcat version 1.0']
        for j, (start, image) in enumerate(segments):
            end = segments[j+1][0] if j+1 < len(segments) else duration
            assert end > start
            lines += [f"file '{image.name}'", 'option framerate 1000', f'duration {end-start:.6f}']
        lines += [f"file '{segments[-1][1].name}'", 'option framerate 1000']
        concat.write_text('\n'.join(lines) + '\n')
        name = video.stem.replace('_全片', '_字幕审查版')
        srt = OUT / (name + '.srt')
        srt.write_text('\n\n'.join(f"{j}\n{clock(e['start'],True)} --> {clock(e['end'],True)}\n"
                                 f"[{e['event_id']} · {e['backend_label']} · "
                                 f"{'波形核实' if e['verified'] else '待核实'}]\n"
                                 f"{e['zh']}\n{e['canonical_en']}"
                                 for j, e in enumerate(es, 1)) + '\n', encoding='utf-8')
        manifest.append(dict(stem=stem, input=str(video), output=str(OUT/(name+'.mp4')),
                             srt=str(srt), cards=str(concat), events=es, duration=duration))
    payload = dict(text_source=str(TEXT), event_count=len(events), unique_assets=len(wanted),
                   timing='waveform origin for verified events; predicted origin for unresolved; decoded-to-player PTS mapping',
                   purpose='offline manual review, not a live subtitle latency demonstration',
                   sources=manifest)
    (OUT / '字幕清单.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n')
    md = ['# 字幕人工校正', '', '现有库的中英字幕，按既有候选位置离线对齐。编号与原核对表一致。', '',
          '“待核实”表示匹配尚需确认；“波形核实”也仍可人工纠正。PS5 两片五分钟以后的部分尚无匹配结果。', '']
    for m in manifest:
        md += [f"## {Path(m['output']).name}", '',
               f"[播放字幕版]({m['output']}) · [编辑 SRT]({m['srt']})", '',
               '| 编号 | 时间 | 英文 | 中文 | 人工修正 |', '|---|---|---|---|---|']
        for e in m['events']:
            md.append(f"| {e['event_id']} | {clock(e['start'])}—{clock(e['end'])} | "
                      f"{e['canonical_en'].replace('|','/')} | {e['zh'].replace('|','/')} | |")
        md += ['']
    (OUT / '字幕校正表.md').write_text('\n'.join(md) + '\n')
    print(json.dumps(dict(prepared=True, events=len(events), sources=len(manifest)), ensure_ascii=False), flush=True)


def render(stem=None):
    payload = json.loads((OUT / '字幕清单.json').read_text())
    for m in payload['sources']:
        if stem and m['stem'] != stem:
            continue
        target = Path(m['output'])
        if target.exists():
            raise FileExistsError(target)
        log = target.with_suffix('.render.log')
        args = ['ffmpeg', '-hide_banner', '-loglevel', 'warning', '-nostdin', '-copyts',
                '-i', m['input'], '-f', 'concat', '-safe', '0', '-i', m['cards'],
                '-filter_complex_threads', '1',
                '-filter_complex', f'[0:v]pad={WIDTH}:560:0:0:color=black[v];'
                '[v][1:v]overlay=0:360:eof_action=repeat:format=yuv420[out]',
                '-map', '[out]', '-map', '0:a:0', '-c:v', 'libx264', '-preset', 'veryfast',
                '-crf', '20', '-threads', '4', '-pix_fmt', 'yuv420p', '-fps_mode:v', 'passthrough',
                '-enc_time_base:v', 'filter',
                '-c:a', 'copy', '-avoid_negative_ts', 'disabled', '-movflags', '+faststart', str(target)]
        print('Rendering ' + m['stem'], flush=True)
        with log.open('w') as f:
            run(args, stdout=f, stderr=f)
        print('Completed ' + str(target), flush=True)


def verify():
    payload = json.loads((OUT / '字幕清单.json').read_text())
    original = {m['stem']: m for m in json.loads((REVIEW / '播放文件核验.json').read_text())}
    checked = []
    previews = []
    total_cues = 0
    for m in payload['sources']:
        video = Path(m['output'])
        probe = json.loads(subprocess.check_output([
            'ffprobe', '-v', 'error', '-show_entries',
            'stream=codec_type,width,height,start_time,duration,nb_frames:format=duration',
            '-of', 'json', str(video)], text=True))
        v = next(s for s in probe['streams'] if s['codec_type'] == 'video')
        a = next(s for s in probe['streams'] if s['codec_type'] == 'audio')
        assert (v['width'], v['height']) == (WIDTH, 560)
        source_streams = original[m['stem']]['probe']['streams']
        source_a = next(s for s in source_streams if s['codec_type'] == 'audio')
        source_v = next(s for s in source_streams if s['codec_type'] == 'video')
        assert abs(float(a['start_time']) - float(source_a['start_time'])) < .002
        assert abs(float(v['start_time']) - float(source_v['start_time'])) < .002
        assert abs(float(a['duration']) - float(source_a['duration'])) < .002
        assert abs(float(probe['format']['duration']) - m['duration']) < .08
        audio_sha = subprocess.check_output([
            'ffmpeg', '-v', 'error', '-i', str(video), '-map', '0:a:0',
            '-c:a', 'copy', '-f', 'hash', '-hash', 'sha256', '-'], text=True).strip()
        assert audio_sha == original[m['stem']]['audio_packet_sha256']
        srt_text = Path(m['srt']).read_text()
        for e in m['events']:
            assert e['zh'] in srt_text and e['canonical_en'] in srt_text
            assert srt_text.count(f"[{e['event_id']} ·") == 1
        total_cues += len(m['events'])
        # Prefer an unresolved candidate in the preview, so its marker is checked too.
        event = next((e for e in m['events'] if not e['verified']), m['events'][0])
        sample = event['start'] + min(1., (event['end']-event['start'])/2)
        preview = OUT / ('渲染核对-' + m['stem'] + '.png')
        run(['ffmpeg', '-v', 'error', '-ss', str(sample), '-i', str(video),
             '-frames:v', '1', '-y', str(preview)])
        previews.append(preview)
        checked.append(dict(stem=m['stem'], file=str(video), subtitle_events=len(m['events']),
                            audio_packet_sha256=audio_sha, audio_identical=True, probe=probe,
                            preview=str(preview), preview_event=event['event_id']))
    assert total_cues == payload['event_count'] == 49
    sheet = Image.new('RGB', (WIDTH*3, 560*2), '#18232d')
    for i, p in enumerate(previews):
        with Image.open(p) as im:
            sheet.paste(im, (i%3*WIDTH, i//3*560))
    sheet.save(OUT / '五段字幕画面核对.jpg', quality=90)
    (OUT / '字幕交付核验.json').write_text(json.dumps(
        dict(videos=len(checked), subtitle_events=total_cues, audio_unchanged=True,
             text_source=payload['text_source'], sources=checked), ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(dict(verified=True, videos=len(checked), subtitle_events=total_cues,
                          identical_audio_packets=True), ensure_ascii=False), flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['prepare', 'render', 'verify'])
    p.add_argument('--stem')
    a = p.parse_args()
    if a.action == 'prepare':
        prepare()
    elif a.action == 'render':
        render(a.stem)
    else:
        verify()
