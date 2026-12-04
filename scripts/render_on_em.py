#!/usr/bin/env python3
"""Offload GTA VI podcast panel rendering to the LAN GPU server `em` (RTX 2080 Ti NVENC)."""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess

ROOT = Path(__file__).resolve().parents[1]
REMOTE_ROOT = "~/gta6-render/repo"
REMOTE_PY = "../.venv/bin/python"


def project_path(path: Path) -> Path:
    # Keep the project path for rsync even when the contents now live on the NAS.
    return Path(os.path.abspath(path))


def rel(path: Path) -> str:
    return project_path(path).relative_to(ROOT).as_posix()


def collect_inputs(ep_path: Path, show_override: Path | None) -> list[str]:
    ep_path = project_path(ep_path)
    ep = json.loads(ep_path.read_text(encoding="utf-8-sig"))
    show_path = project_path(ep_path.parent / ep["show"] if show_override is None else show_override)
    show = json.loads(show_path.read_text(encoding="utf-8-sig"))

    files: set[Path] = {
        ROOT / "scripts/render_podcast_panel.py",
        ROOT / "scripts/translation_srt.py",
        ROOT / "scripts/podcast_panel",
        ROOT / "data/podcast-panel/fonts",
        ep_path,
        show_path,
    }
    for key in ("srt", "audio", "wav", "roles_json"):
        if ep.get(key):
            p = ep_path.parent / ep[key]
            if p.exists():
                files.add(p)
    if show.get("show_artwork"):
        files.add(show_path.parent / show["show_artwork"])
    backdrop = show.get("backdrop") or {}
    if isinstance(backdrop, dict) and backdrop.get("image"):
        files.add(show_path.parent / backdrop["image"])
    for sp in show.get("speakers", []):
        if sp.get("portrait"):
            files.add(show_path.parent / sp["portrait"])
    fonts = show.get("fonts") or {}
    for ref in fonts.values():
        refs = ref if isinstance(ref, list) else [ref]
        for item in refs:
            if isinstance(item, dict) and item.get("file"):
                files.add(show_path.parent / item["file"])
    return sorted({rel(p) for p in files})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="em", help="SSH host alias (default: em)")
    parser.add_argument("--episode", required=True, type=Path)
    parser.add_argument("--show", type=Path)
    parser.add_argument("--mode", required=True, choices=("stills", "clip", "full"))
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--output", type=Path, help="explicit local MP4 output path for clip/full mode")
    parser.add_argument("--encoder", choices=("nvenc", "x264"), default="nvenc")
    args = parser.parse_args()

    ep_rel = rel(args.episode)
    show_rel = rel(args.show) if args.show else None
    out_rel = rel(args.out_dir)
    mp4_path = args.output or args.out_dir / ("preview-clip-v2.mp4" if args.mode == "clip" else "episode-panel-v2.mp4")
    mp4_rel = rel(mp4_path)
    mp4_local = mp4_path.resolve()

    sync_list = collect_inputs(args.episode, args.show)
    subprocess.run(["ssh", "-o", "BatchMode=yes", args.host, f"mkdir -p {REMOTE_ROOT}"], check=True)
    subprocess.run(["rsync", "-azRL", "--delete-excluded", *sync_list, f"{args.host}:{REMOTE_ROOT}/"],
                   cwd=ROOT, check=True)

    remote_cmd = [
        REMOTE_PY, "scripts/render_podcast_panel.py",
        "--episode", ep_rel,
        "--mode", args.mode,
        "--out-dir", out_rel,
        "--encoder", args.encoder,
    ]
    if show_rel:
        remote_cmd += ["--show", show_rel]
    if args.mode in ("clip", "full"):
        remote_cmd += ["--output", mp4_rel]

    quoted = " ".join(shlex.quote(x) for x in remote_cmd)
    subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=15",
         "-o", "ServerAliveCountMax=20", "-o", "TCPKeepAlive=yes", args.host,
         f"cd {REMOTE_ROOT} && flock -w 1800 /tmp/gta6-nvenc.lock bash -lc {shlex.quote(quoted)}"],
        check=True,
    )

    args.out_dir.resolve().mkdir(parents=True, exist_ok=True)
    subprocess.run(["rsync", "-az", f"{args.host}:{REMOTE_ROOT}/{out_rel}/", f"{args.out_dir.resolve()}/"],
                   check=True)
    if args.mode in ("clip", "full"):
        mp4_local.parent.mkdir(parents=True, exist_ok=True)
        staging = mp4_local.parent / f".{mp4_local.name}.pull"
        subprocess.run(["rsync", "-az", f"{args.host}:{REMOTE_ROOT}/{mp4_rel}", str(staging)], check=True)
        staging.replace(mp4_local)
        print(f"pulled GPU output from {args.host}: {mp4_local}")


if __name__ == "__main__":
    main()
