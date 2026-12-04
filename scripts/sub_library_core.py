"""Choose the accepted, recording-local bilingual subtitles for the main library."""

import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

if __package__:
    from .translation_srt import parse_srt
else:
    from translation_srt import parse_srt


MAIN = Path("dist/GameSub-bilingual-subtitles-2026-12-01")
SHORT = Path("outputs/GameSub-短内容用户精校-2026-12-02")
OMNI = Path("outputs/GameSub-短内容Omni修订-2026-12-02")
OTRO = Path("outputs/彼岸-双语精校-2026-12-01")
OTRO_TIMELINE = Path("outputs/电台谈话Opus/El Otro Lado_未编号组/分段时间索引.md")
OTRO_SEGMENT = re.compile(
    r"^\| ([AB])／([123]) \| (\d\d:\d\d:\d\d\.\d{3})"
    r" \| (\d\d:\d\d:\d\d\.\d{3}) \| `(audio_[\da-f_]+)` \|$",
    re.M,
)
SHORT_REVIEW = "短内容用户精校版（2026-12-02）"
OTRO_REVIEW = "《彼岸》用户精校版（2026-12-01）"
FINAL_ACT_01 = 'audio_1d3cda000_00000000_06af8ae7'
FINAL_ACT_SYNC = Path('outputs/Final-Act-电台面板成片/制作/006/渲染副本-syncfix.srt')
FINAL_ACT_SYNC_SHA256 = '4feabb7a46ac31d74071b82fb065d908fdcbf494456cfd46a21df0660e13259a'
PODCAST_SPLITS = Path('outputs/gta6-translate/podcast-timing-sync-2026-12-03-r3')


def _millis(stamp):
    h, m, s, ms = map(int, re.split(r"[:,.]", stamp))
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def _read(path, checksum=None):
    data = path.read_bytes()
    if checksum is not None and hashlib.sha256(data).hexdigest() != checksum:
        raise ValueError(f"字幕校验值与成品索引不符：{path}")
    return data.decode("utf-8-sig")


def _bilingual(text, path):
    rows, last_end = [], 0
    for i, cue in enumerate(parse_srt(text), 1):
        start, end = map(_millis, cue.timecode.split(" --> "))
        if int(cue.number) != i or not last_end <= start < end:
            raise ValueError(f"字幕编号或时间无效：{path} 第 {cue.number} 条")
        lines = cue.text.split("\n")
        # These editions put the Chinese block first. In multi-speaker blocks
        # each speaker has one line per language, in the same order.
        # Some translations keep a Latin name or slogan, so script alone does
        # not identify a translation.
        middle = len(lines) // 2
        if len(lines) < 2 or len(lines) % 2:
            raise ValueError(f"字幕语言块无法配对：{path} 第 {cue.number} 条")
        rows.append((start, end, "\n".join(lines[middle:]), "\n".join(lines[:middle]), None))
        last_end = end
    return rows


def _by_audio(path):
    rows = json.loads(_read(path))
    by_audio = {row["audio_id"]: row for row in rows}
    if len(rows) != len(by_audio):
        raise ValueError(f"精校索引包含重复音轨：{path}")
    return by_audio


def _otro_extra(root):
    segments = OTRO_SEGMENT.findall(_read(root / OTRO_TIMELINE))
    result = {}
    for episode, group in enumerate(("A", "B"), 1):
        path = OTRO / f"El Otro Lado_未编号{group}组.srt"
        cues = _bilingual(_read(root / path), path)
        parts = [(part, _millis(start), _millis(end), audio_id)
                 for g, part, start, end, audio_id in segments if g == group]
        if [part for part, *_ in parts] != ["1", "2", "3"]:
            raise ValueError(f"《彼岸》{group} 组缺少分段时间")
        count, prev_end = 0, 0
        for part, start, end, audio_id in parts:
            if start != prev_end or start >= end or audio_id in result:
                raise ValueError(f"《彼岸》{group} 组分段索引无效：{audio_id}")
            prev_end = end
            local = [(a - start, b - start, source, zh, speaker)
                     for a, b, source, zh, speaker in cues if start <= a and b <= end]
            if not local:
                raise ValueError(f"《彼岸》{group} 组缺少分段字幕：{audio_id}")
            count += len(local)
            result[audio_id] = dict(
                title=f"El Otro Lado · 第 {episode} 集", category="电台谈话",
                source=path.as_posix(), source_map="", quality=OTRO_REVIEW, cues=local,
                episode=str(episode), part=part, source_offset_ms=start, source_group=group,
            )
        if count != len(cues):
            raise ValueError(f"《彼岸》{group} 组存在超出分段范围的字幕")
    return result


def load_core(root: Path):
    """Return entries by source recording ID, plus provenance and counts."""
    short = _by_audio(root / SHORT / "交付索引.json")
    omni = _by_audio(root / OMNI / "已发布索引.json")
    splits = _by_audio(root / PODCAST_SPLITS / 'manifest.json')
    entries = {}
    used = Counter()
    with (root / MAIN / "音轨索引.tsv").open(encoding="utf-8-sig", newline="") as index:
        for row in csv.DictReader(index, delimiter="\t"):
            audio_id, unit = row["音轨 ID"], row["单元"]
            source, checksum = MAIN / row["SRT 相对路径"], row["SHA256"]
            if audio_id in entries or source.stem != audio_id:
                raise ValueError(f"主包音轨索引重复或文件名与音轨不符：{audio_id}")
            quality = row["版本"]
            source_map = source.parent / "注释" / "字幕编号映射.jsonl"
            text = _read(root / source, checksum)
            expected = int(row["成品字幕条数"])
            expected_end = _millis(row["最后字幕结束"])
            if revised := omni.get(audio_id):
                if revised["category"] != row["分类"] or revised["staged_sha256"] != checksum:
                    raise ValueError(f"主包未同步已发布的 Omni 修订：{audio_id}")
                source_map = (Path("outputs/gta6-translate") / revised["task"] / "delivery"
                              / "omni-review-2026-12-02" / "final_cue_map.jsonl")
                used["omni_in_main"] += 1
            if reviewed := short.get(audio_id):
                if reviewed["category"] != row["分类"] or reviewed["baseline_sha256"] != checksum:
                    raise ValueError(f"短内容精校与主包基线不一致：{audio_id}")
                source = SHORT / "字幕" / reviewed["relative_path"]
                source_map = source.with_suffix(".编号映射.json")
                text = _read(root / source, reviewed["sha256"])
                quality = SHORT_REVIEW
                expected = reviewed["blocks_after"]
                expected_end = None  # A few user timing changes are part of the final SRT.
                used["short_review_in_main"] += 1
                used["short_changed_in_main"] += int(reviewed["changed"])
            if unit == "025":
                # The text was revised, with the baseline cue IDs and times intact.
                source = OTRO / "第3集分段SRT" / f"{audio_id}.srt"
                text = _read(root / source)
                quality = OTRO_REVIEW
                used["otro_episode_3"] += 1
            if audio_id == FINAL_ACT_01:
                # The accepted panel video and recognition reference use the same audio clock.
                source = FINAL_ACT_SYNC
                source_map = source.with_suffix('.编号映射.jsonl')
                text = _read(root / source, FINAL_ACT_SYNC_SHA256)
                quality, expected = 'Final Act 第一集成片对轴版', 194
                used['final_act_episode_1_sync'] += 1
            if split := splits.get(audio_id):
                if checksum != split['previous_sha256'] or split['cue_count'] != expected + len(split['splits']):
                    raise ValueError(f'成片切点修订与底稿不一致：{audio_id}')
                source = PODCAST_SPLITS / split['file']
                source_map = PODCAST_SPLITS / split['map']
                text = _read(root / source, split['sha256'])
                quality, expected = '播客原版成片接话切点', split['cue_count']
                used['podcast_speaker_split_episodes'] += 1
            cues = _bilingual(text, source)
            if len(cues) != expected or (expected_end is not None and cues[-1][1] != expected_end):
                raise ValueError(f"成品字幕条数或结束时间与索引不符：{audio_id}")
            entries[audio_id] = dict(
                title=row["节目"], category=row["分类"], source=source.as_posix(),
                source_map=source_map.as_posix() if (root / source_map).is_file() else "",
                quality=quality, cues=cues, unit=unit, part=row["原节目段"],
            )

    if used['podcast_speaker_split_episodes'] != len(splits):
        raise ValueError('有成片切点修订未合入主包')
    extra = _otro_extra(root)
    if entries.keys() & extra.keys():
        raise ValueError("《彼岸》补充音轨已出现在主包索引，需要重新确认版本")
    notes = {
        "main_index": (MAIN / "音轨索引.tsv").as_posix(),
        "main_tracks": len(entries),
        **used,
        "otro_local_timeline": OTRO_TIMELINE.as_posix(),
        "otro_reviewed_extra_ids": list(extra),
    }
    entries.update(extra)
    return entries, notes
