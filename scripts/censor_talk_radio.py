#!/usr/bin/env python3
"""Build original & Bilibili-censored audio (1 kHz beep) + masked SRT for GTA VI talk radio."""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from translation_srt import parse_srt


def psec(ts: str) -> float:
    h, m, sms = ts.strip().split(":")
    s, ms = sms.split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def parse_index_segments(index_md: Path, opus_name: str) -> list[dict]:
    """Read segment offsets and audio_ids for a talk-radio episode from 分段时间索引.md."""
    text = index_md.read_text(encoding="utf-8")
    segs: list[dict] = []
    collecting = False
    for line in text.splitlines():
        if not line.startswith("|") or line.startswith("|---") or "单元" in line:
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) < 6:
            continue
        _, prog, part, s_t, e_t, aid = cols[:6]
        m = re.search(r"\[([^\]]+\.opus)\]", prog)
        if m:
            collecting = (m.group(1) == opus_name)
        if collecting:
            def to_s(v: str) -> float:
                h, m_, s = v.split(":")
                return int(h) * 3600 + int(m_) * 60 + float(s)
            segs.append({
                "part": part,
                "start": to_s(s_t),
                "end": to_s(e_t),
                "audio_id": aid.strip("`"),
            })
    if not segs:
        raise ValueError(f"Episode {opus_name!r} not found in {index_md}")
    return segs


def load_episode_words(segments: list[dict], raw_dir: Path) -> list[dict]:
    """Build episode-level merged word timeline from Qwen ASR provider_sentence.words."""
    words: list[dict] = []
    for seg in segments:
        raw_path = raw_dir / f"{seg['audio_id']}.json"
        data = json.loads(raw_path.read_text(encoding="utf-8"))
        seg_offset = seg["start"]
        for cue in data.get("cues", []):
            chunk_off = float(cue.get("chunk_offset", 0.0))
            ps = cue.get("provider_sentence") or {}
            raw_words = ps.get("words") or []
            # Merge subword pieces that lack a leading whitespace into full tokens.
            cur_tok = None
            for w in raw_words:
                txt = str(w.get("text", ""))
                b = seg_offset + chunk_off + float(w["begin_time"]) / 1000.0
                e = seg_offset + chunk_off + float(w["end_time"]) / 1000.0
                if not txt:
                    continue
                starts_new = txt[0].isspace() or cur_tok is None or (b - cur_tok["end"] > 0.15)
                if starts_new:
                    if cur_tok is not None:
                        words.append(cur_tok)
                    cur_tok = {"text": txt.strip(), "start": b, "end": e}
                else:
                    cur_tok["text"] += txt
                    cur_tok["end"] = max(cur_tok["end"], e)
            if cur_tok is not None:
                words.append(cur_tok)
    words.sort(key=lambda w: (w["start"], w["end"]))
    for w in words:
        w["norm"] = re.sub(r"[^a-z0-9áéíóúüñ']+", "", w["text"].lower())
    return words


def norm_word(s: str) -> str:
    return re.sub(r"[^a-z0-9áéíóúüñ']+", "", s.lower())


def match_beep_phrase(phrase: str, cue_start: float, cue_end: float, cue_en: str,
                      all_words: list[dict]) -> tuple[list[tuple[float, float]], str]:
    """Locate a word or multi-word phrase inside [cue_start, cue_end] using ASR words, else interpolate."""
    tokens = [norm_word(tok) for tok in phrase.split() if norm_word(tok)]
    if not tokens:
        return [], "empty"
    win = [w for w in all_words if w["end"] >= cue_start - 0.35 and w["start"] <= cue_end + 0.35 and w["norm"]]
    hits: list[tuple[float, float]] = []
    n = len(tokens)
    for i in range(len(win) - n + 1):
        ok = True
        for j, target in enumerate(tokens):
            cand = win[i + j]["norm"]
            if cand == target or (len(target) >= 4 and (target in cand or cand in target)):
                continue
            ok = False
            break
        if ok:
            a = max(cue_start - 0.05, win[i]["start"])
            b = min(cue_end + 0.05, win[i + n - 1]["end"])
            if b > a:
                hits.append((a, b))
    if hits:
        return hits, "asr_word"
    # Fallback: proportional character position inside cue_en
    low_en = cue_en.lower()
    low_ph = phrase.lower()
    pos = low_en.find(low_ph)
    dur = max(0.25, cue_end - cue_start)
    if pos >= 0 and len(low_en) > 0:
        frac_a = pos / len(low_en)
        frac_b = (pos + len(low_ph)) / len(low_en)
        a = cue_start + frac_a * dur
        b = cue_start + frac_b * dur
        if b - a < 0.24:
            mid = (a + b) / 2
            a = max(cue_start, mid - 0.12)
            b = min(cue_end, mid + 0.12)
        return [(a, b)], "interpolated"
    # Last resort: center window
    mid = (cue_start + cue_end) / 2
    half = min(0.25, dur / 2)
    return [(mid - half, mid + half)], "cue_fallback"


def merge_intervals(spans: list[tuple[float, float]], pad_s: float, merge_gap_s: float,
                    total_dur: float) -> list[tuple[float, float]]:
    if not spans:
        return []
    expanded = sorted((max(0.0, a - pad_s), min(total_dur, b + pad_s)) for a, b in spans if b > a)
    merged = [expanded[0]]
    for a, b in expanded[1:]:
        pa, pb = merged[-1]
        if a <= pb + merge_gap_s:
            merged[-1] = (pa, max(pb, b))
        else:
            merged.append((a, b))
    return merged


def apply_beeps_to_pcm(pcm: np.ndarray, sr: int, spans: list[tuple[float, float]],
                       beep_hz: float, beep_dbfs: float, fade_ms: float) -> np.ndarray:
    """Replace each span in stereo float32 PCM with a smooth 1 kHz beep tone."""
    out = pcm.copy()
    amp = 10.0 ** (beep_dbfs / 20.0)
    fade_n = max(1, int(round(sr * fade_ms / 1000.0)))
    total_n = out.shape[0]
    for a, b in spans:
        i0 = max(0, int(round(a * sr)))
        i1 = min(total_n, int(round(b * sr)))
        length = i1 - i0
        if length <= 2:
            continue
        t = np.arange(length, dtype=np.float64) / sr
        tone = (amp * np.sin(2.0 * math.pi * beep_hz * t)).astype(np.float32)
        env = np.ones(length, dtype=np.float32)
        fn = min(fade_n, length // 2)
        if fn > 0:
            ramp = (0.5 * (1.0 - np.cos(np.pi * np.arange(fn) / fn))).astype(np.float32)
            env[:fn] = ramp
            env[-fn:] = ramp[::-1]
        # Crossfade original voice out and beep tone in to guarantee zero clicks.
        out[i0:i1, 0] = out[i0:i1, 0] * (1.0 - env) + tone * env
        out[i0:i1, 1] = out[i0:i1, 1] * (1.0 - env) + tone * env
    return out


def two_pass_loudnorm_to_m4a(src_wav_or_opus: Path, dst_m4a: Path) -> dict:
    """Two-pass EBU R128 loudnorm (-16 LUFS, -1.5 dBTP) to 48 kHz stereo 192k AAC (.m4a)."""
    p1 = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(src_wav_or_opus),
         "-af", "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json",
         "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    )
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p1.stderr, re.S)
    if not m:
        raise RuntimeError(f"loudnorm pass 1 failed to output stats:\n{p1.stderr[-500:]}")
    st = json.loads(m.group(0))
    af = (
        f"loudnorm=I=-16:TP=-1.5:LRA=11:linear=true:"
        f"measured_I={st['input_i']}:measured_LRA={st['input_lra']}:"
        f"measured_TP={st['input_tp']}:measured_thresh={st['input_thresh']}:"
        f"offset={st['target_offset']}"
    )
    dst_m4a.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".norm-", dir=dst_m4a.parent) as tmp:
        staging = Path(tmp) / dst_m4a.name
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-i", str(src_wav_or_opus),
             "-af", af, "-ar", "48000", "-ac", "2",
             "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
             str(staging)],
            check=True,
        )
        staging.replace(dst_m4a)
    return {
        "input_i": float(st["input_i"]),
        "target_i": -16.0,
        "target_tp": -1.5,
        "offset": float(st["target_offset"]),
    }


def format_srt_blocks(cues: list[dict]) -> str:
    parts = []
    for c in cues:
        parts.append(f"{c['number']}\n{c['timecode']}\n{c['text']}")
    return "\n\n".join(parts) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opus", required=True, type=Path, help="source audio file (.opus/.wav/.m4a)")
    parser.add_argument("--srt", required=True, type=Path)
    parser.add_argument("--audio-id", type=str, default=None,
                        help="single-segment ASR audio_id (bypasses --index-md for single-file podcasts)")
    parser.add_argument("--index-md", type=Path, default=Path("outputs/电台谈话Opus/分段时间索引.md"))
    parser.add_argument("--raw-dir", type=Path, default=Path("local/qwen-rerun-2026-11-30/raw"))
    parser.add_argument("--censor-config", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--skip-original-audio", action="store_true")
    args = parser.parse_args()

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg = json.loads(args.censor_config.read_text(encoding="utf-8-sig"))
    beep_hz = float(cfg.get("beep_hz", 1000.0))
    beep_dbfs = float(cfg.get("beep_dbfs", -18.0))
    pad_s = float(cfg.get("pad_ms", 25.0)) / 1000.0
    fade_ms = float(cfg.get("fade_ms", 12.0))
    merge_gap_s = float(cfg.get("merge_gap_ms", 90.0)) / 1000.0

    if args.audio_id:
        segments = [{"part": "1", "start": 0.0, "end": 0.0, "audio_id": args.audio_id}]
    else:
        segments = parse_index_segments(args.index_md, args.opus.name)
    all_words = load_episode_words(segments, args.raw_dir)

    raw_cues = parse_srt(args.srt.read_text(encoding="utf-8-sig"))
    by_num = {c.number: c for c in raw_cues}

    entries_by_cue: dict[str, list[dict]] = {}
    for entry in cfg.get("entries", []):
        num = str(entry["cue"])
        if num not in by_num:
            raise ValueError(f"censor_config references absent cue {num!r}")
        entries_by_cue.setdefault(num, []).append(entry)

    audit_rows: list[dict] = []
    all_raw_spans: list[tuple[float, float]] = []
    out_cues: list[dict] = []

    for c in raw_cues:
        lines = c.text.splitlines()
        split_at = len(lines) // 2
        # Match podcast_panel.model.languages split heuristic
        han = [i for i, s in enumerate(lines) if re.search(r"[\u3400-\u9fff]", s)]
        if len(lines) > 2 and han and han[-1] < len(lines) - 1:
            split_at = han[-1] + 1
        zh = "\n".join(lines[:split_at])
        en = "\n".join(lines[split_at:])
        orig_zh, orig_en = zh, en

        if c.number in entries_by_cue:
            a_s, b_s = map(psec, c.timecode.split(" --> "))
            cue_spans: list[tuple[float, float]] = []
            sources: list[str] = []
            cats: list[str] = []
            for entry in entries_by_cue[c.number]:
                cats.append(entry.get("category", "sensitive"))
                for old, new in entry.get("zh_replace", []):
                    if old not in zh:
                        raise ValueError(f"Cue {c.number}: zh_replace target {old!r} not found in {zh!r}")
                    zh = zh.replace(old, new)
                for old, new in entry.get("en_replace", []):
                    if old not in en:
                        raise ValueError(f"Cue {c.number}: en_replace target {old!r} not found in {en!r}")
                    en = en.replace(old, new)
                if entry.get("beep_spans"):
                    for sa, sb in entry["beep_spans"]:
                        cue_spans.append((float(sa), float(sb)))
                        sources.append("manual")
                else:
                    for ph in entry.get("beep_words", []):
                        spans, src = match_beep_phrase(ph, a_s, b_s, orig_en, all_words)
                        cue_spans.extend(spans)
                        sources.append(f"{ph}:{src}")
            all_raw_spans.extend(cue_spans)
            audit_rows.append({
                "cue": c.number,
                "timecode": c.timecode,
                "categories": sorted(set(cats)),
                "orig_zh": orig_zh,
                "censored_zh": zh,
                "orig_en": orig_en,
                "censored_en": en,
                "beep_spans": [[round(x, 3), round(y, 3)] for x, y in cue_spans],
                "match_sources": sources,
            })
        out_cues.append({"number": c.number, "timecode": c.timecode, "text": f"{zh}\n{en}"})

    # Write censored SRT
    censored_srt = out_dir / "渲染副本-审查版.srt"
    censored_srt.write_text(format_srt_blocks(out_cues), encoding="utf-8")

    # Decode original Opus to 48 kHz stereo float32 PCM
    sr = 48000
    raw_bytes = subprocess.check_output([
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-i", str(args.opus), "-ar", str(sr), "-ac", "2", "-f", "f32le", "-"
    ])
    pcm = np.frombuffer(raw_bytes, dtype=np.float32).reshape(-1, 2)
    total_dur = pcm.shape[0] / sr

    merged_spans = merge_intervals(all_raw_spans, pad_s, merge_gap_s, total_dur)
    censored_pcm = apply_beeps_to_pcm(pcm, sr, merged_spans, beep_hz, beep_dbfs, fade_ms)

    orig_norm_stats = None
    orig_m4a = out_dir / "统一响度-原版.m4a"
    if not args.skip_original_audio:
        orig_norm_stats = two_pass_loudnorm_to_m4a(args.opus, orig_m4a)

    censored_m4a = out_dir / "统一响度-审查版.m4a"
    with tempfile.TemporaryDirectory(prefix=".beep-", dir=out_dir) as tmp:
        tmp_wav = Path(tmp) / "censored.wav"
        wavfile.write(tmp_wav, sr, np.clip(censored_pcm, -1.0, 1.0).astype(np.float32))
        cens_norm_stats = two_pass_loudnorm_to_m4a(tmp_wav, censored_m4a)

    total_beep_sec = sum(b - a for a, b in merged_spans)
    asr_exact = sum(1 for r in audit_rows for s in r["match_sources"] if s.endswith(":asr_word") or s == "manual")
    total_matches = sum(len(r["match_sources"]) for r in audit_rows)
    summary = {
        "opus": str(args.opus),
        "srt": str(args.srt),
        "duration_s": round(total_dur, 3),
        "censored_cues": len(audit_rows),
        "merged_beep_count": len(merged_spans),
        "total_beep_seconds": round(total_beep_sec, 3),
        "exact_word_matches": f"{asr_exact}/{total_matches}",
        "beep_hz": beep_hz,
        "beep_dbfs": beep_dbfs,
        "original_audio_loudnorm": orig_norm_stats,
        "censored_audio_loudnorm": cens_norm_stats,
        "merged_spans": [[round(a, 3), round(b, 3)] for a, b in merged_spans],
        "rows": audit_rows,
    }
    (out_dir / "censor-audit.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Markdown report
    md = [
        f"# 审查版处理审计：{args.opus.stem}",
        "",
        f"- 原始音频：`{args.opus}`（{total_dur:.2f} s，只读未修改）",
        f"- 命中字幕条数：**{len(audit_rows)}** 条｜合并后哔声次数：**{len(merged_spans)}** 次｜累计消音时长：**{total_beep_sec:.2f} s**",
        f"- 词级精准对齐率：**{asr_exact}/{total_matches}**（{beep_hz:.0f} Hz 正弦波，{beep_dbfs:.1f} dBFS，{fade_ms:.0f} ms 交叉淡变）",
        f"- 审查版音频响度：**{cens_norm_stats['target_i']:.1f} LUFS / {cens_norm_stats['target_tp']:.1f} dBTP**（原声测得 {cens_norm_stats['input_i']:.2f} LUFS，linear 两遍归一化）",
        "",
        "| Cue | 时间码 | 类别 | 哔声区间 (s) | 原中文 | 审查版中文 | 匹配来源 |",
        "|---:|---|---|---|---|---|---|",
    ]
    for r in audit_rows:
        spans_str = ", ".join(f"{a:.2f}–{b:.2f}" for a, b in r["beep_spans"]) or "仅打码"
        src_str = ", ".join(r["match_sources"])
        md.append(
            f"| #{r['cue']} | `{r['timecode']}` | {','.join(r['categories'])} | `{spans_str}` | "
            f"{r['orig_zh'].replace('|', '｜').replace(chr(10), ' / ')} | "
            f"{r['censored_zh'].replace('|', '｜').replace(chr(10), ' / ')} | `{src_str}` |"
        )
    (out_dir / "censor-audit.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"censored build OK: {out_dir} | {len(audit_rows)} cues, {len(merged_spans)} beeps ({total_beep_sec:.2f}s), exact={asr_exact}/{total_matches}")


if __name__ == "__main__":
    main()
