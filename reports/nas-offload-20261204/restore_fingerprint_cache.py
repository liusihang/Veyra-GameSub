"""Restore the local research cache from the existing NAS master, without overwriting it."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

folder = Path(__file__).resolve().parent
entry, = [item for item in json.loads((folder / "SHA256-verification.json").read_text())["items"] if item["mode"] == "reuse_existing"]
source, target = Path(entry["remote"]), Path(entry["local"])
info, = entry["files"]
stamp = entry["restore_mtime_ns"]
assert source.is_file() and source.stat().st_size == info["bytes"], source
assert target.parent.is_dir() and not os.path.lexists(target), target
meta = json.loads((target.parent / "compact/index.json").read_text())
assert meta["source_mtime_ns"] == stamp and meta["source_bytes"] == info["bytes"]
available = shutil.disk_usage(target.parent).free
assert available > info["bytes"], "Not enough free disk space"
if sys.argv[1:] == ["--check"]:
    print("Inputs, space and index metadata are ready; cache was not restored.")
    sys.exit(0)
if sys.argv[1:]:
    sys.exit("Usage: restore_fingerprint_cache.py [--check]")
hasher = hashlib.sha256()
with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".restore-police-cache-", delete=False) as fd:
    partial = Path(fd.name)
    try:
        with source.open("rb") as reader:
            while chunk := reader.read(4 * 1024 * 1024):
                hasher.update(chunk)
                fd.write(chunk)
        fd.flush()
        os.fsync(fd.fileno())
        assert hasher.hexdigest() == info["sha256"], "NAS source SHA-256 mismatch"
        os.utime(partial, ns=(stamp, stamp))
        assert partial.stat().st_mtime_ns == stamp and partial.stat().st_size == info["bytes"]
        os.link(partial, target)
    finally:
        partial.unlink()
print("Restored:", target)
