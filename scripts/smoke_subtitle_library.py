"""Replay clean original Opus excerpts through GameSub's live matcher and display."""

import argparse
import csv
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess

import numpy as np

from gamesub.config import Config
from gamesub.fingerprint import Library, mono
from gamesub.live import Display, Engine
from scripts.translation_srt import parse_srt


ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = Path("outputs")
WORKFLOW = OUTPUTS / "gta6-translate"
PUBLIC = Path("dist/GameSub-bilingual-subtitles-2026-12-01")
SHORT = OUTPUTS / "GameSub-短内容用户精校-2026-12-02"
OTRO = OUTPUTS / "彼岸-双语精校-2026-12-01"
PRIORITY = WORKFLOW / "radio-priority-user-reviewed-2026-12-02"
RATE = 48_000
OFFSET_TOLERANCE_SECONDS = 0.15


@dataclass(frozen=True)
class Case:
    name: str
    audio_id: str
    source: Path
    target_seconds: float
    mode: str = "bilingual"
    audio: Path | None = None
    source_offset_seconds: float = 0.0


def _table(path):
    with path.open(encoding="utf-8-sig", newline="") as src:
        return list(csv.DictReader(src, delimiter="\t"))


def _json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _cases(root, full_radio=False):
    mixes = _table(root / OUTPUTS / "GameSub-混音电台精校版/index.tsv")

    def mix_case(label, name, target, mode="bilingual"):
        row = next(r for r in mixes if Path(r["srt"]).stem == name)
        source = WORKFLOW / f"mixed-radio-{name}/stage5/final_bilingual.srt"
        return Case(label, row["audio_id"], source, target, mode, Path(row["source_audio"]))

    main = _table(root / PUBLIC / "音轨索引.tsv")
    podcast = next(r for r in main if r["单元"] == "001")
    short_id = "audio_1cd8e1000_00000000_1eca1870"
    short = next(r for r in _json(root / SHORT / "交付索引.json") if r["audio_id"] == short_id)
    extra_id = "audio_2414f0000_00000000_0863603f"
    extra_index = _json(root / WORKFLOW / "radio-extra-delivery/coverage-audit.json")
    extra = next(r for r in extra_index["recording_manifest"] if r["audio_id"] == extra_id)
    priority_id = "audio_19dc4c000_00000000_07735cb6"
    priority = next(r for r in _json(root / PRIORITY / "manifest.json") if r["audio_id"] == priority_id)
    fallback_id = "audio_1acfdd000_1163a68f"
    if full_radio:
        from scripts.sub_library_completion import IDENT, LISTENED, REVIEWED, SNIPER
        from scripts.sub_library_core import FINAL_ACT_01, FINAL_ACT_SYNC, PODCAST_SPLITS
        listened = LISTENED / 'srt'
        sniper = next(r for r in mixes if r['audio_id'] == SNIPER)
        new_radio = [
            Case('剩余电台改为双语', fallback_id, REVIEWED / 'srt' / f'{fallback_id}.srt', 13.56),
            Case('补回葛洛丽亚纳台呼', IDENT, listened / f'{IDENT}.srt', 3.75),
            Case('长混音补回口播', SNIPER, listened / f'{SNIPER}.srt', 57.20,
                 audio=Path(sniper['source_audio'])),
            Case('长混音未确认人声留空', SNIPER, listened / f'{SNIPER}.srt', 55.80,
                 'no_cue', audio=Path(sniper['source_audio'])),
            Case('D149 回听修订', 'audio_2391a4000_1e161b62', listened / 'audio_2391a4000_1e161b62.srt', 3.70),
            Case('Final Act 第一集逮捕新闻对轴', FINAL_ACT_01, FINAL_ACT_SYNC, 49.20),
            Case('Final Act 第一集合并重复断句', FINAL_ACT_01, FINAL_ACT_SYNC, 97.85),
        ]
        for episode in _json(root/PODCAST_SPLITS/'manifest.json'):
            for split in episode['splits']:
                # Sample the second voice at the center of its new display interval.
                target = (split['split_ms'] + split['end_ms'])/2000
                new_radio.append(Case(f"{episode['title']} 第 {split['previous_number']} 条接话切点",
                                      episode['audio_id'],PODCAST_SPLITS/episode['file'],target))
    else:
        new_radio = [Case("未译原文回退", fallback_id,
                          OUTPUTS / f"GameSub-source-retranscribed/srt/{fallback_id}.srt", 13.56, "source_only")]
    return [
        mix_case("Radio On-U 对白", "Radio-On-U", 33.50),
        mix_case("Worldwide FM 后部对白", "Worldwide-FM", 6931.40),
        mix_case("The Vault Radio 后部对白", "The-Vault-Radio", 4646.40),
        mix_case("The Sniper of La Perle 对白", "The-Sniper-of-La-Perle", 2133.20),
        mix_case("Radio On-U 曲间字幕空白", "Radio-On-U", 18.50, "no_cue"),
        Case("播客", podcast["音轨 ID"], PUBLIC / podcast["SRT 相对路径"], 31.00),
        Case("短内容用户精校新闻", short_id, SHORT / "字幕" / short["relative_path"], 42.84),
        Case("补充电台双语", extra_id, Path(extra["final_srt"]), 27.90),
        Case("优先电台用户精校", priority_id, PRIORITY / priority["file"], 160.62),
        Case("《彼岸》A 组第 2 段", "audio_21c3b3000_00000000_18476758",
             OTRO / "El Otro Lado_未编号A组.srt", 21.28, source_offset_seconds=604.234),
        Case("《彼岸》B 组第 3 段", "audio_21d552000_00000000_1900b38b",
             OTRO / "El Otro Lado_未编号B组.srt", 21.61, source_offset_seconds=735.967),
        *new_radio,
    ]


def _seconds(stamp):
    hours, minutes, seconds = stamp.replace(",", ".").split(":")
    return 3600 * int(hours) + 60 * int(minutes) + float(seconds)


def _expected(root, case, true_position):
    """Look up the display independently in the accepted input SRT."""
    position = true_position + case.source_offset_seconds
    for cue in parse_srt((root / case.source).read_text(encoding="utf-8-sig")):
        a, b = map(_seconds, cue.timecode.split(" --> "))
        if a <= position < b:
            if case.mode == "no_cue":
                raise ValueError(f"{case.name}: 抽查点落在 SRT 字幕范围内")
            if case.mode == "source_only":
                src, zh = cue.text, ""
            else:
                lines = cue.text.splitlines()
                if len(lines) < 2 or len(lines) % 2:
                    raise ValueError(f"{case.name}: 参考双语字幕无法分行")
                half = len(lines) // 2
                src, zh = "\n".join(lines[half:]), "\n".join(lines[:half])
            return dict(
                source_text=src, translated_text=zh,
                cue_start_seconds=round(a - case.source_offset_seconds, 3),
                cue_end_seconds=round(b - case.source_offset_seconds, 3),
            )
    if case.mode != "no_cue":
        raise ValueError(f"{case.name}: 抽查点没有参考字幕")
    return dict(source_text="", translated_text="", cue_start_seconds=None, cue_end_seconds=None)


def _excerpt(root, case, start, duration):
    audio = case.audio or Path("local/language/audio") / f"{case.audio_id}.opus"
    raw = subprocess.check_output(
        ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{start:.6f}", "-i", str(root / audio),
         "-map", "0:a:0", "-t", f"{duration:.6f}", "-ar", str(RATE), "-ac", "2",
         "-f", "f32le", "pipe:1"],
        stderr=subprocess.PIPE,
    )
    samples = np.frombuffer(raw, dtype="<f4").reshape(-1, 2)
    if len(samples) < round(duration * RATE) - 1:
        raise ValueError(f"{case.name}: 原音频片段未解码到预期终点")
    return audio, samples


def _run_case(root, library, case):
    cfg = library.cfg
    lead_steps = min(12, int(case.target_seconds / cfg.interval))
    lead = lead_steps * cfg.interval
    start = case.target_seconds - lead
    observe_steps = {lead_steps}
    if case.mode == "no_cue":
        observe_steps.update({lead_steps - 1, lead_steps + 1})
    end_step = max(observe_steps)
    if start < 0:
        raise ValueError(f"{case.name}: 音频预热窗口超出录音")
    audio, samples = _excerpt(root, case, start, end_step * cfg.interval)
    display = Display()
    engine = Engine(library, display)
    observations = []
    for step in range(1, end_step + 1):
        end = round(step * cfg.interval * RATE)
        first = max(0, end - round(cfg.window * RATE))
        if end - first < round(cfg.warmup * RATE):
            continue
        elapsed = end / RATE
        engine.step(mono(samples[first:end], RATE, cfg.rate), elapsed)
        if step not in observe_steps:
            continue
        snapshot = display.snapshot(elapsed)
        true_position = start + elapsed
        expected = _expected(root, case, true_position)
        actual = {k: snapshot[k] for k in expected}
        offset = snapshot["offset_seconds"]
        delta = round(offset - true_position, 3) if offset is not None else None
        checks = dict(
            identified=snapshot["state"] == "LOCKED" and snapshot["audio_id"] == case.audio_id,
            aligned=delta is not None and abs(delta) <= OFFSET_TOLERANCE_SECONDS,
            display=actual == expected,
        )
        observations.append(dict(
            **checks, state=snapshot["state"], actual_audio_id=snapshot["audio_id"],
            reference_seconds=round(true_position, 3), playhead_seconds=offset, error_seconds=delta,
            matched_hashes=snapshot["matched_hash_count"], actual=actual, expected=expected,
        ))
    return dict(
        case=case.name, mode=case.mode, audio_id=case.audio_id, source=str(case.source),
        audio=str(audio), excerpt_start_seconds=round(start, 3), observations=observations,
        ok=len(observations) == len(observe_steps)
        and all(o["identified"] and o["aligned"] and o["display"] for o in observations),
    )


def verify(root, dbpath, *, full_radio=False):
    """Return a JSON-serializable smoke report. Audio, source SRT and DB are read-only."""
    root = Path(root).resolve()
    dbpath = Path(dbpath).resolve()
    library = Library(dbpath, Config.load(root / "engine.json"), readonly=True)
    try:
        cases = []
        for case in _cases(root, full_radio):
            try:
                cases.append(_run_case(root, library, case))
            except (OSError, ValueError, subprocess.CalledProcessError) as err:
                cases.append(dict(case=case.name, audio_id=case.audio_id, ok=False, error=str(err)))
    finally:
        library.db.close()
    count = sum(case["ok"] for case in cases)
    return dict(
        ok=count == len(cases), tested=count, total=len(cases),
        method="Clean source Opus excerpts through the runtime fingerprint matcher and subtitle display. No console, capture card or physical input tested.",
        offset_tolerance_seconds=OFFSET_TOLERANCE_SECONDS, cases=cases,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--full-radio", action="store_true", help="Check the complete radio translation edition")
    args = parser.parse_args()
    report = verify(args.root, args.db, full_radio=args.full_radio)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
