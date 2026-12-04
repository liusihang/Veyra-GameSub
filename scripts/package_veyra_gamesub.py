"""Build a private, flat Windows x64 Veyra GameSub Edition from a v2.2.2 donor."""

import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import stat
import struct
import subprocess
import tempfile
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parent.parent
VERSION = "2.2.2"
UPSTREAM_COMMIT = "52481824847b6ad20c9872af1fa3575ff8b74141"
SOURCE_BASE = "f8e88cd23ffc8132c988eeeda64dd688f56ad307"
RELEASE = f"https://github.com/Likely7/Veyra-NRVideo/releases/tag/v{VERSION}"
DONOR_SHA256 = {
    "AMD": "782f71034a224b9b43ef9941cf0dd4455231c5feb5477a7d6d8a7c76dfcdfddd",
    "NVIDIA": "f0cc58393401c72718a12c830f6dd60d1d924b937b0463eee1b2a9da3819c037",
}
PLAYER = "veyra_qml_ui.exe"
BACKEND = "GameSub-Windows-x64"
BLOCK = 1 << 20
FORBIDDEN_NAMES = {
    "veyra.exe", "veyra_update_worker.exe", "current-version.txt", "portable-update-trust.json",
    "portable-package.txt", "package-manifest.json", "veyra-portable-update-v1.json",
}
PRIVATE_KEYS = {"api_key", "apikey", "token", "secret", "password", "cookie", "username", "user_id", "email", "path", "local_path"}


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def safe(path):
    parts = path.split("/")
    if any(not p or p in (".", "..") or p.endswith((" ", ".")) for p in parts):
        raise ValueError(f"Unsafe archive path: {path!r}")
    if re.search(r'[\\:*?"<>|\x00-\x1f]', path):
        raise ValueError(f"Unsafe archive path: {path!r}")
    return path


def members(archive):
    result = {}
    seen = set()
    for item in archive.infolist():
        name = safe(item.filename.rstrip("/"))
        if stat.S_ISLNK(item.external_attr >> 16) or item.flag_bits & 1:
            raise ValueError(f"Unexpected link or encrypted entry: {name}")
        if name.casefold() in seen:
            raise ValueError(f"Duplicate archive path: {name}")
        seen.add(name.casefold())
        if not item.is_dir():
            result[name] = item
    return result


def x64_pe(head, name, dll=False):
    if len(head) < 64 or head[:2] != b"MZ":
        raise ValueError(f"Not a Windows executable: {name}")
    pe = struct.unpack_from("<I", head, 60)[0]
    if pe + 24 > len(head) or head[pe:pe + 4] != b"PE\0\0":
        raise ValueError(f"Missing Windows PE header: {name}")
    machine, = struct.unpack_from("<H", head, pe + 4)
    flags, = struct.unpack_from("<H", head, pe + 22)
    if machine != 0x8664 or not flags & 0x0002 or bool(flags & 0x2000) != dll:
        raise ValueError(f"Not a Windows x64 {'DLL' if dll else 'EXE'}: {name}")
    return pe


def pe_imports(data, name, dll=False):
    pe = x64_pe(data, name, dll)
    nsections, = struct.unpack_from("<H", data, pe + 6)
    optional_size, = struct.unpack_from("<H", data, pe + 20)
    opt = pe + 24
    if struct.unpack_from("<H", data, opt)[0] != 0x20B or optional_size < 112:
        raise ValueError(f"Invalid PE32+ optional header: {name}")
    count, = struct.unpack_from("<I", data, opt + 108)
    sections = [struct.unpack_from("<IIII", data, opt + optional_size + 40 * i + 8) for i in range(nsections)]

    def offset(rva):
        for virtual_size, virtual_addr, raw_size, raw_addr in sections:
            delta = rva - virtual_addr
            if 0 <= delta < max(virtual_size, raw_size) and delta < raw_size:
                return raw_addr + delta
        raise ValueError(f"Unmapped import-table address in {name}: {rva:x}")

    found = set()
    # IMAGE_DIRECTORY_ENTRY_IMPORT and IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT.
    for index, words, dll_idx in ((1, 5, 3), (13, 8, 1)):
        if index >= count or 112 + 8 * (index + 1) > optional_size:
            continue
        rva, size = struct.unpack_from("<II", data, opt + 112 + 8 * index)
        if not rva or not size:
            continue
        start = offset(rva)
        for at in range(start, start + size, words * 4):
            row = struct.unpack_from(f"<{words}I", data, at)
            if not any(row):
                break
            address = row[dll_idx]
            if index == 13 and not row[0] & 1:
                address -= struct.unpack_from("<Q", data, opt + 24)[0]
            first = offset(address)
            last = data.find(b"\0", first, first + 256)
            if last < 0:
                raise ValueError(f"Unterminated DLL name in {name}")
            dep = data[first:last].decode("ascii").casefold()
            if not re.fullmatch(r"[a-z0-9_.+-]+\.dll", dep):
                raise ValueError(f"Invalid imported DLL name in {name}: {dep}")
            found.add(dep)
    return found


def extra_runtime(player, donor, stage, original, runtime_dirs, license_dirs):
    original_imports = pe_imports(donor.read(stage + PLAYER), "official veyra_qml_ui.exe")
    new_imports = pe_imports(player.read_bytes(), player.name)
    existing = {p.casefold() for p in original if "/" not in p}
    system = original_imports - existing
    system.update({"advapi32.dll", "bcrypt.dll", "crypt32.dll", "dwrite.dll", "kernel32.dll", "msvcrt.dll", "ntdll.dll",
                   "rpcrt4.dll", "ucrtbase.dll", "user32.dll", "usp10.dll", "version.dll", "winmm.dll", "ws2_32.dll"})
    available = {}
    for directory in runtime_dirs:
        for p in directory.resolve(strict=True).iterdir():
            key = p.name.casefold()
            if p.is_file() and not p.is_symlink() and key.endswith(".dll"):
                if key in available and available[key] != p and sha(available[key]) != sha(p):
                    raise ValueError(f"Two unequal runtime candidates have the same DLL name: {p.name}")
                available[key] = p
    included = {}
    pending = set(new_imports)
    while pending:
        name = pending.pop()
        if name in existing or name in system or name in included or name.startswith(("api-ms-win-", "ext-ms-")):
            continue
        file = available.get(name)
        if not file:
            raise ValueError(f"New PE import {name} is missing; provide its verified --extra-runtime-dir")
        included[name] = file
        pending.update(pe_imports(file.read_bytes(), file.name, dll=True))
    licenses = {}
    for desc in license_dirs:
        label, _, path = desc.partition("=")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", label) or not path:
            raise ValueError("Specify --extra-licenses-dir as component=/path/to/licenses")
        base = Path(path).resolve(strict=True)
        count = 0
        for file in base.rglob("*"):
            if file.is_file() and not file.is_symlink() and re.match(r"^(license|licence|copying|copyright|notice)", file.name, re.I):
                out = safe(f"licenses/GameSub-runtime/{label}/{file.relative_to(base).as_posix()}")
                if out in licenses or file.stat().st_size > 2 << 20:
                    raise ValueError(f"Duplicate or oversized component notice: {out}")
                licenses[out] = file
                count += 1
        if not count:
            raise ValueError(f"No license or notice files found for {label}")
    if included and not licenses:
        raise ValueError("New imported DLLs require their source licenses via --extra-licenses-dir")
    return included, licenses, sorted(new_imports - original_imports)


def verified_donor(path, sums):
    names = {f"Veyra-{VERSION}-{gpu}-win64-portable.zip": gpu for gpu in DONOR_SHA256}
    if path.name not in names:
        raise ValueError(f"Use the official Veyra v{VERSION} NVIDIA or AMD portable ZIP")
    gpu = names[path.name]
    matches = []
    for line in sums.read_text(encoding="utf-8-sig").splitlines():
        if match := re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?(.+)", line):
            if match[2] == path.name:
                matches.append(match[1].lower())
    expected = DONOR_SHA256[gpu]
    if matches != [expected] or sha(path) != expected:
        raise ValueError("The portable donor does not match the official SHA256SUMS entry")
    return gpu, expected


def donor_plan(donor, prefix, gpu):
    listing = members(donor)
    stage = f"{prefix}/versions/{VERSION}/"
    m = json.loads(donor.read(stage + "package-manifest.json"))
    if (m["version"], m["gpuPackage"], m["productSourceCommit"], m["releaseUrl"]) != (VERSION, gpu, UPSTREAM_COMMIT, RELEASE):
        raise ValueError("Official donor manifest does not match the pinned release build")
    copied = {}
    for row in m["files"]:
        path = safe(row["path"])
        if path in copied or row["size"] != listing[stage + path].file_size:
            raise ValueError(f"The donor manifest has a duplicate or incorrect entry: {path}")
        if path.casefold() in FORBIDDEN_NAMES or path.casefold().startswith(("logs/", "runtime_local/user-data-", "runtime_local/luts/")):
            raise ValueError(f"Unexpected updater or private data inside the official stage: {path}")
        copied[path] = row
    if copied[PLAYER]["sha256"].lower() != m["exeSha256"].lower():
        raise ValueError("Official donor EXE identity is inconsistent")
    need = {"LICENSE", "THIRD_PARTY_NOTICES.md", "Qt6Core.dll", "platforms/qwindows.dll", "qt.conf", "qml/Veyra/Main.qml", "avcodec-63.dll"}
    if not need <= copied.keys() or not any(p.startswith("shaders/") for p in copied):
        raise ValueError("Donor is missing required player components, shaders or notices")
    return stage, m, copied


def backend_plan(archive):
    listing = members(archive)
    prefix = BACKEND + "/"
    selected = {}
    for name, item in listing.items():
        if not name.startswith(prefix):
            raise ValueError("Expected one GameSub-Windows-x64 archive folder")
        rel = name[len(prefix):]
        if rel in ("library.sqlite", "engine.json") or rel.startswith(("runtime/", "libs/", "app/gamesub/", "licenses/", "ui/")):
            if rel.endswith((".rpf", ".opus", ".mp3", ".flac", ".ogg", ".wav", ".mp4", ".key", ".pem")):
                raise ValueError(f"Unexpected media or key file in GameSub runtime: {rel}")
            selected[rel] = item
    required = {"runtime/python.exe", "runtime/python312._pth", "app/gamesub/__main__.py", "app/gamesub/veyra_worker.py", "library.sqlite", "engine.json",
                "ui/Hud.qml", "ui/VideoOverlayLayer.qml", "ui/GameSubCaption.qml", "ui/PoliceChannelOverlay.qml"}
    if not required <= selected.keys():
        raise ValueError(f"GameSub backend lacks the Veyra worker or runtime; rebuild it: {sorted(required - selected.keys())}")
    with archive.open(selected["runtime/python.exe"]) as f:
        x64_pe(f.read(65536), "GameSub/runtime/python.exe")
    # The same filename may refer to an earlier build with a different pipe,
    # display or startup path. Package the Python sources tested in this checkout.
    for source in sorted((ROOT / "gamesub").rglob("*.py")):
        if source == ROOT / "gamesub/gui.py":  # intentionally omitted from the headless Windows runtime
            continue
        name = "app/" + source.relative_to(ROOT).as_posix()
        if name not in selected or archive.read(selected[name]) != source.read_bytes():
            raise ValueError(f"GameSub backend differs from the current source ({name}); rebuild it")
    pth = set(archive.read(selected["runtime/python312._pth"]).decode("ascii").splitlines())
    if not {"python312.zip", ".", "../libs", "../app", "import site"} <= pth:
        raise ValueError("The embedded GameSub Python cannot find its local libraries or application")
    return selected


def checked_library(archive, selected, path):
    cfg = json.loads(archive.read(selected["engine.json"]))
    if not isinstance(cfg, dict) or not all(isinstance(v, (float, int)) for v in cfg.values()):
        raise ValueError("GameSub engine.json must contain only numeric matcher settings")
    with archive.open(selected["library.sqlite"]) as src, path.open("wb") as out:
        shutil.copyfileobj(src, out, BLOCK)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        found = db.execute("select name, type from sqlite_master where name not like 'sqlite_%' and type != 'index'").fetchall()
        if set(found) != {(n, "table") for n in ("meta", "tracks", "fp", "cue")}:
            raise ValueError("Unexpected tables or SQL objects in the GameSub library")
        expected_fingerprint = json.dumps([1, cfg["rate"], cfg["density"], 512, 256])
        if db.execute("select key, value from meta").fetchall() != [("fingerprint", expected_fingerprint)]:
            raise ValueError("Unexpected metadata or matcher settings in the GameSub library")
        columns = {n: {row[1] for row in db.execute(f"pragma table_info({n})")} for n in ("meta", "tracks", "fp", "cue")}
        expected = {
            "meta": {"key", "value"}, "tracks": {"n", "id", "title", "duration", "info"}, "fp": {"h", "n", "t"},
            "cue": {"n", "a", "b", "src", "zh", "speaker"},
        }
        if columns != expected:
            raise ValueError("Unexpected schema in the GameSub library")
        for track, info_json in db.execute("select id, info from tracks"):
            todo = [json.loads(info_json)] if info_json else []
            while todo:
                value = todo.pop()
                if isinstance(value, dict):
                    if {str(k).casefold() for k in value} & PRIVATE_KEYS:
                        raise ValueError(f"Potential private data in GameSub track metadata: {track}")
                    todo.extend(value.values())
                elif isinstance(value, list):
                    todo.extend(value)
                elif isinstance(value, str) and re.search(r"(?:^|\s)(?:[A-Za-z]:[\\/]|/(?:Users|home|Volumes|media|tmp)/)", value):
                    raise ValueError(f"Potential private source path in GameSub track metadata: {track}")
        tracks = db.execute("select count(*) from tracks").fetchone()[0]
        cues = db.execute("select count(*) from cue").fetchone()[0]
        if tracks <= 0 or cues <= 0:
            raise ValueError("The backend must include a populated subtitle library")
    return {"tracks": tracks, "cues": cues}


def git(checkout, *args):
    return subprocess.check_output(["git", "-C", str(checkout), *args])


def changed_sources(checkout):
    if subprocess.run(["git", "-C", str(checkout), "merge-base", "--is-ancestor", SOURCE_BASE, "HEAD"]).returncode:
        raise ValueError("The GameSub branch must descend from the declared upstream source base")
    tracked = git(checkout, "diff", "--no-renames", "--name-only", "-z", SOURCE_BASE).split(b"\0")
    untracked = git(checkout, "ls-files", "--others", "--exclude-standard", "-z").split(b"\0")
    names = sorted({p.decode("utf-8") for p in tracked + untracked if p})
    allowed_roots = {"apps", "cmake", "docs", "i18n", "include", "qml", "scripts", "shaders", "src", "tests"}
    allowed_exact = {"CMakeLists.txt", "README.md", ".github/workflows/windows-build.yml",
                     ".gitattributes", "scripts/gamesub/Complete-Official-NVIDIA.cmd",
                     "tools/rife_models/make_rife_models.py",
                     "scripts/gamesub/python/gamesub/vendor/LICENSE-audfprint"}
    for path in names:
        safe(path)
        parts = PurePosixPath(path).parts
        if path not in allowed_exact and (parts[0] not in allowed_roots or
                (Path(path).name != "qmldir" and Path(path).suffix not in {".cpp", ".h", ".c", ".hpp", ".cmake", ".qml", ".json", ".md", ".py", ".txt", ".hlsl", ".hlsli", ".rc", ".ps1"})):
            raise ValueError(f"Unexpected source change in the integration tree: {path}")
        file = checkout / path
        if file.is_symlink() or file.resolve() != file:
            raise ValueError(f"Unexpected source link: {path}")
    needed = {"i18n/catalog.json", "src/ui/GameSubController.cpp", "qml/Veyra/Main.qml", "src/ui/bridge/Subtitles.cpp"}
    if not needed <= set(names):
        raise ValueError("The integration working tree does not contain the GameSub fork changes")
    return names, {p.decode("utf-8") for p in untracked if p}


def source_patch(checkout, names, untracked):
    tracked = sorted(set(names) - untracked)
    patch = git(checkout, "-c", "core.quotePath=false", "diff", "--binary", "--no-ext-diff", SOURCE_BASE, "--", *tracked) if tracked else b""
    for path in sorted(untracked):
        change = subprocess.run(["git", "-c", "core.quotePath=false", "diff", "--no-index", "--binary", "--", "/dev/null", path],
                                cwd=checkout, stdout=subprocess.PIPE, check=False)
        if change.returncode != 1 or not change.stdout:
            raise ValueError(f"Cannot include new corresponding source file: {path}")
        patch += change.stdout
    subprocess.run(["git", "apply", "--check", "--reverse", "--whitespace=nowarn", "-"], cwd=checkout, input=patch, check=True)
    return patch


def verify_built_player(player, checkout, names, donor_hash):
    data = player.read_bytes()
    x64_pe(data, player.name)
    fingerprint = hashlib.sha256(data).hexdigest()
    if fingerprint == donor_hash:
        raise ValueError("The provided EXE is the upstream donor, not the newly built GameSub host")
    catalog = sha(checkout / "i18n/catalog.json")
    marker = b"GameSub Edition i18n sha256=" + catalog.encode("ascii")
    for token in (marker, b"gameSubEnabled\0", b"gameSubStatus\0", b"gameSubHudSource\0", b"gameSubOffsetMs\0", b"gameSubDisplayMode\0",
                  b"officialUpdatesEnabled\0"):
        if token not in data:
            raise ValueError(f"The EXE is not the GameSub build for this catalog (missing {token.decode('ascii').rstrip(chr(0))})")
    built_at = player.stat().st_mtime_ns
    newer = [n for n in names if (n == "CMakeLists.txt" or n.startswith(("src/", "apps/", "include/", "cmake/", "i18n/")))
             and (checkout / n).is_file() and (checkout / n).stat().st_mtime_ns > built_at]
    if newer:
        raise ValueError(f"The EXE predates its matching C++ or i18n source changes: {newer}")
    return fingerprint, catalog


def stream_member(dest, name, source, entry, expected=None):
    digest = hashlib.sha256()
    with source.open(entry) as inp, dest.open(name, "w") as out:
        while block := inp.read(BLOCK):
            out.write(block)
            if expected:
                digest.update(block)
    if expected and digest.hexdigest() != expected.lower():
        raise ValueError(f"Donor member differs from the audited component: {entry}")


def output_name(revision, gpu):
    return f"Veyra-GameSub-{VERSION}-{revision}-{gpu}-win64-private"


def package(a):
    checkout = a.source.resolve(strict=True)
    gpu, donor_hash = verified_donor(a.donor, a.sha256sums)
    output_root = output_name(a.revision, gpu)
    output = (a.output or ROOT / "dist" / f"{output_root}.zip").resolve()
    names, untracked = changed_sources(checkout)
    with ZipFile(a.donor) as donor, ZipFile(a.backend) as backend:
        stage, official, original = donor_plan(donor, a.donor.stem, gpu)
        backend_files = backend_plan(backend)
        if a.check_inputs and a.exe is None:
            print(json.dumps({"donor": gpu, "donor_files": len(original), "backend_runtime_files": len(backend_files),
                              "upstream_commit": UPSTREAM_COMMIT, "source_base": SOURCE_BASE, "package_created": False}))
            return
        if a.exe is None:
            raise ValueError("Provide --exe from the successful veyra_qml_ui build")
        exe_hash, catalog = verify_built_player(a.exe, checkout, names, official["exeSha256"].lower())
        patch = source_patch(checkout, names, untracked)
        extras, extra_licenses, new_imports = extra_runtime(a.exe, donor, stage, original, a.extra_runtime_dir, a.extra_licenses_dir)
        if a.check_inputs:
            print(json.dumps({"donor": gpu, "gameSub_exe_sha256": exe_hash, "catalog_sha256": catalog, "added_dlls": list(extras),
                              "package_created": False}))
            return
        if output.exists():
            raise FileExistsError(output)
        shaders = a.shaders or a.exe.parent / "shaders"
        shader_files = {n for n in original if n.startswith("shaders/")}
        if a.reuse_donor_shaders:
            if any(n.startswith("shaders/") for n in names):
                raise ValueError("Shader source changed: provide --shaders from the same build")
        else:
            missing = sorted(n for n in shader_files if not (shaders / n.removeprefix("shaders/")).is_file())
            if missing:
                raise ValueError(f"Matching build shader directory {shaders} is missing: {', '.join(missing)}")
        qml = {n: checkout / n for n in set(original) | set(names) if n.startswith("qml/Veyra/")
               and not n.startswith("qml/Veyra/overlay/") and (checkout / n).is_file()}
        if "qml/Veyra/Main.qml" not in qml:
            raise ValueError("The component QML directory is incomplete")
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="veyra-gamesub-", dir=output.parent) as tmp:
            work = Path(tmp)
            database = work / "library.sqlite"
            counts = checked_library(backend, backend_files, database)
            receipt = {
                "edition": f"Veyra GameSub {VERSION} {a.revision}", "private": True, "official_updates": False,
                "gpu": gpu, "official_base_release": RELEASE, "upstream_commit": UPSTREAM_COMMIT,
                "source_base": SOURCE_BASE,
                "official_donor_sha256": donor_hash, "gamesub_host_sha256": exe_hash, "i18n_catalog_sha256": catalog,
                "gamesub_backend_sha256": sha(a.backend), "library": counts, "fork_patch_sha256": hashlib.sha256(patch).hexdigest(),
                "corresponding_upstream_source": official["correspondingSource"],
                "shader_source": "verified unchanged donor" if a.reuse_donor_shaders else "this build",
                "new_pe_imports": new_imports, "added_runtime_sha256": {p: sha(f) for p, f in sorted(extras.items())},
                "shader_sha256": {p: (original[p]["sha256"].lower() if a.reuse_donor_shaders else sha(shaders / p.removeprefix("shaders/")))
                                  for p in sorted(shader_files)},
            }
            artifact = work / "bundle.zip"
            prefix = output_root + "/"
            with ZipFile(artifact, "x", ZIP_DEFLATED, compresslevel=3) as dest:
                for path, row in sorted(original.items()):
                    if path in (PLAYER, "README.md") or path in qml or (path.startswith("qml/Veyra/") and path in names):
                        continue
                    if not a.reuse_donor_shaders and path in shader_files:
                        dest.write(shaders / path.removeprefix("shaders/"), prefix + path)
                    else:
                        stream_member(dest, prefix + path, donor, stage + path, row["sha256"])
                for path, file in sorted(qml.items()):
                    dest.write(file, prefix + path)
                dest.write(a.exe, prefix + PLAYER)
                for path, file in sorted((extras | extra_licenses).items()):
                    dest.write(file, prefix + path)
                for path, item in sorted(backend_files.items()):
                    src = prefix + "GameSub/" + path
                    if path == "library.sqlite":
                        dest.write(database, src)
                    else:
                        stream_member(dest, src, backend, item)
                dest.writestr(prefix + "START-HERE.txt", """Veyra GameSub Edition · 私用版 / Private edition

完整解压后直接双击 veyra_qml_ui.exe；不要从旧版 Veyra.exe 启动。
在专业模式的字幕菜单，或设置 → 播放，开启 GameSub 游戏字幕。
采集设备和音频输入都在 Veyra 里选择。当前完整库含原文，尚未装入中文翻译。
首次接卡可按 HDMI-CHECK.md 操作。OBS 浏览器源使用 http://127.0.0.1:8765/ 。
本包使用本地字幕库，不接入 Veyra 官方更新，不含 GTA 原始音频或 RPF。

Extract the whole folder and run veyra_qml_ui.exe, not an upstream launcher.
Enable GameSub subtitles in the Pro subtitle menu or Settings → Playback.
Choose the capture card's audio input in Veyra. This library contains original-language captions.
This private build does not use the upstream Veyra updater. No GTA audio or RPF files are included.
Source and build information: corresponding-source/BUILD.md.
""".encode("utf-8-sig"))
                dest.write(ROOT / "reports/Veyra-GameSub-实机检查.md", prefix + "HDMI-CHECK.md")
                dest.write(ROOT / "scripts/verify_veyra_gamesub.py", prefix + "corresponding-source/verify_veyra_gamesub.py")
                dest.writestr(prefix + "GameSub-build.json", json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
                dest.writestr(prefix + "corresponding-source/Veyra-GameSub.patch", patch)
                dest.write(checkout / "docs/GAMESUB_EDITION.md", prefix + "corresponding-source/HOST.md")
                dest.writestr(prefix + "corresponding-source/BUILD.md", source_note(receipt))
                dest.write(Path(__file__), prefix + "corresponding-source/package_veyra_gamesub.py")
            verify_output(artifact, prefix, receipt, qml, database)
            if output.exists():
                raise FileExistsError(output)
            artifact.replace(output)
        print(f"{output}\nSHA256 {sha(output)}\n{counts['tracks']} tracks · {counts['cues']} cues")


def source_note(receipt):
    links = "\n".join(f"- {key}: {url}" for key, url in receipt["corresponding_upstream_source"].items())
    return f"""# Corresponding source · Veyra GameSub private edition

The host source is based on Veyra commit `{SOURCE_BASE}`, which follows the v{VERSION} release commit `{UPSTREAM_COMMIT}`. Obtain the upstream GPL source below, check out `{SOURCE_BASE}`, and apply `Veyra-GameSub.patch` from its root (`git apply --check Veyra-GameSub.patch`, then `git apply Veyra-GameSub.patch`). The bundled Python module source is in `../GameSub/app/gamesub/`.

{links}

Build `veyra_qml_ui` on Windows x64 with CMake, MSVC 2022, Qt 6.8.3, and the upstream Windows SDK/runtime dependencies. See the upstream build instructions and `HOST.md` for the new source files, placement and tests. Qt compiles `i18n/catalog.json` directly into the rebuilt executable; QML remains in `qml/Veyra/`. This package uses the {receipt['gpu']} donor for its audited dependencies and notices. Shader origin: {receipt['shader_source']}. Match the compiled shader set when changing shader sources.

The official ZIP and its checksum were used to verify dependency provenance only. This modified host is not an upstream release and is not covered by the official update signature. The vendor components retain the terms under `../licenses/` and `../THIRD_PARTY_NOTICES.md`; GameSub/Python notices are in `../GameSub/licenses/`, `../GameSub/runtime/LICENSE.txt` and the dependency metadata. This private package is not a grant to redistribute the proprietary assets or game-derived subtitle data.
"""


def verify_output(path, prefix, receipt, qml, database):
    with ZipFile(path) as archive:
        listing = members(archive)
        if any(not name.startswith(prefix) or PurePosixPath(name).name.casefold() in FORBIDDEN_NAMES for name in listing):
            raise ValueError("The final ZIP contains an upstream launcher, update manifest or foreign folder")
        expected = {
            PLAYER: receipt["gamesub_host_sha256"], "GameSub/library.sqlite": sha(database),
            "corresponding-source/Veyra-GameSub.patch": receipt["fork_patch_sha256"],
            **receipt["shader_sha256"], **receipt["added_runtime_sha256"], **{n: sha(p) for n, p in qml.items()},
        }
        for name, digest in expected.items():
            with archive.open(prefix + name) as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                    raise ValueError(f"Final package verification failed: {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--donor", required=True, type=Path, help="Unmodified official v2.2.2 NVIDIA/AMD portable ZIP")
    parser.add_argument("--sha256sums", required=True, type=Path, help="Official release SHA256SUMS.txt")
    parser.add_argument("--backend", required=True, type=Path, help="Rebuilt GameSub Windows x64 ZIP with veyra-worker")
    parser.add_argument("--source", type=Path, default=ROOT / "integrations/Veyra-GameSub")
    parser.add_argument("--exe", type=Path, help="New veyra_qml_ui.exe compiled from --source")
    parser.add_argument("--shaders", type=Path, help="Shader output folder of the same build (default: beside --exe)")
    parser.add_argument("--reuse-donor-shaders", action="store_true", help="Explicitly retain the donor's shader binaries if their sources did not change")
    parser.add_argument("--extra-runtime-dir", action="append", type=Path, default=[], help="Scan this folder only for DLLs explicitly imported by the rebuilt player or its added DLLs")
    parser.add_argument("--extra-licenses-dir", action="append", default=[], help="Component license folder as component=path; repeat for each additional runtime")
    parser.add_argument("--revision", default="r1")
    parser.add_argument("--output", type=Path, help="Destination ZIP (must not exist)")
    parser.add_argument("--check-inputs", action="store_true", help="Check input identities without creating a package")
    a = parser.parse_args()
    if not re.fullmatch(r"r[1-9][0-9]*", a.revision):
        parser.error("--revision must be r1, r2, …")
    if a.shaders and a.reuse_donor_shaders:
        parser.error("Choose either --shaders or --reuse-donor-shaders")
    try:
        package(a)
    except (OSError, ValueError, KeyError, BadZipFile, struct.error, sqlite3.Error, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
