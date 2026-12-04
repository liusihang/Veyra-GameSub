#!/usr/bin/env python3
"""Create stills, an excerpt with sound, or a full episode from two JSON files."""
import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile

from PIL import Image, ImageDraw

from podcast_panel.model import Episode, FPS
from podcast_panel.render import H, SAFE_Y, W, Panel


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_jpeg(im, path):
    im.save(path, quality=94, subsampling=0, optimize=True)


def board(entries, panel, output, *, mobile=False):
    tile_w, tile_h = (390, 220) if mobile else (720, 405)
    margin, gap, header_h, labels_h = 20, 16, 59, 28
    rows = math.ceil(len(entries) / 2)
    im = Image.new("RGB", (2 * margin + 2 * tile_w + gap, header_h + rows * (tile_h + labels_h + gap)),
                   panel.p["background_start"])
    dr = ImageDraw.Draw(im, "RGBA")
    title = "390 × 220 · 底部 17% 安全区参考" if mobile else (
        f'{panel.ep.show["name_en"]} · {panel.ep.config["episode_code"]}')
    panel.type.top(dr, margin, 19, title, "mono", 19, panel.p["ivory"])
    for i, (label, frame) in enumerate(entries):
        x = margin + (i % 2) * (tile_w + gap)
        y = header_h + (i // 2) * (tile_h + labels_h + gap)
        tile = frame.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        if mobile:
            overlay = ImageDraw.Draw(tile, "RGBA")
            top = tile_h - round(.17 * tile_h)
            overlay.rectangle((0, top, tile_w - 1, tile_h - 1), fill=(*panel.p["sunset_coral"], 36))
            overlay.line((0, top, tile_w - 1, top), fill=(*panel.p["sunset_coral"], 130))
        im.paste(tile, (x, y))
        panel.type.top(dr, x, y + tile_h + 9, label, "mono", 13, panel.p["muted"])
    save_jpeg(im, output)


def stills(panel, out):
    ep = panel.ep
    entries = []
    for t in ep.config.get("preview_timestamps", []):
        if not 0 <= t < panel.audio.duration:
            raise ValueError(f"Preview time is outside audio: {t}")
        name = f"{t:06.2f}"
        im = panel.frame(t)
        save_jpeg(im, out / f"{name}.jpg")
        entries.append((f"{name} s", im))
    qa = panel.preflight["layout"]
    im = panel.frame(qa["longest_time"])
    save_jpeg(im, out / "longest.jpg")
    entries.append((f'LONGEST  /  #{qa["longest_cue"]}  /  {qa["longest_time"]:.2f} s', im))
    board(entries, panel, out / "review-board-v2.jpg")
    board(entries, panel, out / "mobile-390-qa.jpg", mobile=True)


def segments_for(panel, mode):
    segments = panel.ep.config["clip_segments"] if mode == "clip" else [[0., panel.audio.duration]]
    result = []
    for a, b in segments:
        if not 0 <= a < b <= panel.audio.duration + 1e-6:
            raise ValueError(f"Clip segment outside the audio: {(a, b)}")
        frames = round((b - a) * FPS) if mode == "clip" else panel.audio.frames
        if not frames or (mode == "clip" and abs(b - a - frames / FPS) > 1e-6):
            raise ValueError(f"Preview segment duration must land on a {FPS}fps frame: {(a, b)}")
        result.append((a, b, frames))
    if not result:
        raise ValueError("No video segments requested")
    return result


def write_chapters_meta(panel, path):
    chapters = panel.ep.chapters
    lines = [";FFMETADATA1\n"]
    for i, ch in enumerate(chapters):
        start_ms = round(ch["start"] * 1000)
        end_s = chapters[i + 1]["start"] if i + 1 < len(chapters) else panel.audio.duration
        end_ms = max(start_ms + 1, round(end_s * 1000))
        title = str(ch["title"]).replace("\\", "\\\\").replace("=", "\\=").replace(";", "\\;").replace("#", "\\#").replace("\n", " ")
        lines.append(f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={start_ms}\nEND={end_ms}\ntitle={title}\n")
    path.write_text("".join(lines), encoding="utf-8")


def encode(panel, segments, target, *, embed_chapters=False, encoder="x264"):
    single_full = (len(segments) == 1 and segments[0][0] == 0.
                   and abs(segments[0][1] - panel.audio.duration) < 1e-3
                   and panel.ep.audio.suffix.lower() == ".m4a")
    paths = [f"[src{i}]" for i in range(len(segments))]
    filters = [f"[1:a:0]asplit={len(paths)}{''.join(paths)}"] if len(paths) > 1 else []
    labels = []
    if not single_full:
        for i, (a, b, _) in enumerate(segments):
            low, high = f"{a:.9f}", f"{b:.9f}"
            src = paths[i] if len(paths) > 1 else "[1:a:0]"
            label = f"[audio{i}]"
            filters.append(f"{src}atrim=start={low}:end={high},asetpts=PTS-STARTPTS{label}")
            labels.append(label)
        if len(labels) > 1:
            filters.append(f"{''.join(labels)}concat=n={len(labels)}:v=0:a=1[outa]")
    if encoder == "nvenc":
        vcodec = ["-c:v", "h264_nvenc", "-preset", "p6", "-tune", "hq",
                  "-rc", "constqp", "-qp", "16", "-bf", "2",
                  "-spatial-aq", "1", "-temporal-aq", "1"]
    elif encoder == "x264":
        vcodec = ["-c:v", "libx264", "-preset", "medium", "-crf", "15",
                  "-x264-params", "deblock=-2,-2:aq-mode=2"]
    else:
        raise ValueError(f"Unsupported encoder: {encoder!r}")
    with tempfile.TemporaryDirectory(prefix=".render-", dir=target.parent) as tmp, tempfile.TemporaryFile() as log:
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
               "-video_size", f"{W}x{H}", "-framerate", str(FPS), "-i", "pipe:0", "-i", str(panel.ep.audio)]
        chapter_maps = []
        if embed_chapters and panel.ep.chapters:
            meta_path = Path(tmp) / "chapters.ffmetadata"
            write_chapters_meta(panel, meta_path)
            cmd += ["-f", "ffmetadata", "-i", str(meta_path)]
            chapter_maps = ["-map_chapters", "2"]
        title_meta = f'{panel.ep.show["name_en"]} — {panel.ep.config.get("episode_code", "")} {panel.ep.config.get("title_en", "")}'.strip()
        if single_full:
            audio_args = ["-map", "0:v:0", "-map", "1:a:0", "-c:a", "copy"]
        else:
            audio_args = ["-filter_complex", ";".join(filters), "-map", "0:v:0",
                          "-map", "[outa]" if len(labels) > 1 else labels[0], "-c:a", "aac", "-b:a", "192k"]
        cmd += [*audio_args, *chapter_maps,
                "-vf", "scale=out_color_matrix=bt709:flags=lanczos+accurate_rnd+full_chroma_int",
                *vcodec,
                "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-bsf:v", "h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1",
                "-metadata", f"title={title_meta}", "-movflags", "+faststart"]
        staging = Path(tmp) / target.name
        with subprocess.Popen(cmd + [str(staging)], stdin=subprocess.PIPE, stderr=log) as proc:
            try:
                with proc.stdin as pipe:
                    for a, _, n in segments:
                        for k in range(n):
                            pipe.write(panel.frame(a + k / FPS).tobytes())
            except BrokenPipeError:
                pass
            except BaseException:
                proc.terminate()
                raise
            if proc.wait():
                log.seek(0)
                raise RuntimeError(f"FFmpeg encoding failed: {log.read().decode(errors='replace').strip()}")
        staging.replace(target)


def clip_frames(panel, target, segments):
    requested = sorted(set(panel.ep.config.get("clip_frame_timestamps", [])))
    out = target.parent / "clip-frames"
    out.mkdir(exist_ok=True)
    selected = []
    for t in requested:
        done = 0
        for a, b, count in segments:
            if a <= t < b:
                n = min(count - 1, round((t - a) * FPS))
                selected.append((done + n, a + n / FPS))
                break
            done += count
        else:
            raise ValueError(f"Requested clip still is not in the excerpt: {t}")
    if not selected:
        return []
    if len({n for n, _ in selected}) != len(selected):
        raise ValueError("Requested clip stills must resolve to distinct output frames")
    picks = "+".join(f"eq(n\\,{n})" for n, _ in selected)
    with tempfile.TemporaryDirectory(prefix=".frames-", dir=out) as tmp:
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(target),
                        "-vf", f"select={picks}", "-fps_mode", "vfr", "-q:v", "2", str(Path(tmp) / "%03d.jpg")],
                       check=True)
        for i, (_, t) in enumerate(selected, 1):
            (Path(tmp) / f"{i:03d}.jpg").replace(out / f"{t:06.2f}.jpg")
    return [{"video_frame": n, "source_seconds": t, "output_seconds": n / FPS, "file": f"clip-frames/{t:06.2f}.jpg",
             "channel_activity": {k: round(panel.activity(k, t), 3) for k in panel.ids},
             "note_reveal": round(panel.note_at(t)[1], 3)} for n, t in selected]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episode", required=True, type=Path)
    parser.add_argument("--show", type=Path, help="override the episode's show JSON")
    parser.add_argument("--mode", required=True, choices=("stills", "clip", "full"))
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--output", type=Path, help="optional explicit MP4 output path for clip/full mode")
    parser.add_argument("--encoder", choices=("x264", "nvenc"), default="x264",
                        help="video encoder backend (use nvenc on GPU host em)")
    args = parser.parse_args()
    ep = Episode(args.episode, args.show)
    panel = Panel(ep)
    out = args.out_dir.resolve()
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "preflight.json", panel.preflight | {
        "episode": str(ep.path), "show": str(ep.show_path), "audio": str(ep.audio),
        "canvas": [W, H], "fps": FPS, "safe_zone_starts_y": SAFE_Y,
        "header_meta": panel.show_header_meta, "encoder": args.encoder})
    if args.mode == "stills":
        stills(panel, out)
    else:
        segments = segments_for(panel, args.mode)
        target = args.output.resolve() if args.output else out / ("preview-clip-v2.mp4" if args.mode == "clip" else "episode-panel-v2.mp4")
        target.parent.mkdir(parents=True, exist_ok=True)
        encode(panel, segments, target, embed_chapters=(args.mode == "full"), encoder=args.encoder)
        if args.mode == "clip":
            extracted = clip_frames(panel, target, segments)
            write_json(out / "clip-timeline.json", {"segments": segments, "transition_stills": extracted})
    print(f'{args.mode}: {out} | {panel.preflight["cues"]} cues, zero missing glyphs')


if __name__ == "__main__":
    main()
