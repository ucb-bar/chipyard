"""Pack a run's results into one zip.

What goes in, with no per-folder lists:
  run.json        the run record (command, exit code, timing, git state with
                  submodule commits, experiments, host)
  output.log      everything the run printed
  files/...       every file in the run's folder that the run created or
                  changed, at its path in Chipyard, except
                    - build intermediates (object files, libraries, class
                      files, dependency files), and
                    - files over archive-max-file (default 100M; waveforms
                      usually), which manifest.json lists with their size
  manifest.json   what was stored and what was skipped, and why

Compression is zip deflate level 6 (zip's usual default: most of the size
gain of level 9 at a fraction of the time). Files that are already
compressed (.gz, .fst, .zip, ...) are stored as they are.

Runs with no record (make from a script, `command make`): `cy --archive --since 2h <folder>`
packs the files that folder changed in that window instead.
"""
from __future__ import annotations

import json
import os
import re
import time
import zipfile
from typing import Dict, List, Optional, Tuple

INTERMEDIATE = (".o", ".a", ".so", ".d", ".class", ".pyc", ".gch", ".pch")
COMPRESSED = (".gz", ".tgz", ".bz2", ".xz", ".zst", ".zip", ".jar", ".fst", ".lz4", ".7z",
              ".png", ".jpg", ".jpeg", ".gif", ".pdf")
LEVEL = 6


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._+-]+", "-", text).strip("-")[:60]


def default_name(rec: Dict) -> str:
    when = time.strftime("%Y%m%d-%H%M%S", time.localtime(rec.get("start", time.time())))
    parts = [when, os.path.basename(rec.get("folder", "")) or "chipyard"]
    parts += rec.get("targets", [])[:2] or ["default"]
    cfg = rec.get("variables", {}).get("CONFIG")
    if cfg:
        parts.append(cfg)
    return "_".join(_safe(p) for p in parts if p) + ".zip"


def select(files: List[Dict], max_file: int) -> Tuple[List[Dict], List[Dict]]:
    keep, skipped = [], []
    for f in files:
        if f["path"].endswith(INTERMEDIATE):
            skipped.append(dict(f, reason="build intermediate"))
        elif max_file and f["size"] > max_file:
            skipped.append(dict(f, reason=f"larger than {max_file >> 20} MiB (archive-max-file)"))
        else:
            keep.append(f)
    return keep, skipped


def write(root: str, rec: Dict, out_path: str, max_file: int, log_path: Optional[str] = None) -> Dict:
    keep, skipped = select(rec.get("files", []), max_file)
    stored, missing, raw = [], [], 0
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = out_path + ".part"
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=LEVEL, allowZip64=True) as z:
        z.writestr("run.json", json.dumps(rec, indent=1))
        if log_path and os.path.exists(log_path):
            z.write(log_path, "output.log")
        for f in keep:
            src = os.path.join(root, f["path"])
            if not os.path.isfile(src):
                missing.append(dict(f, reason="gone since the run"))
                continue
            how = zipfile.ZIP_STORED if f["path"].lower().endswith(COMPRESSED) else zipfile.ZIP_DEFLATED
            z.write(src, "files/" + f["path"], compress_type=how)
            stored.append(f)
            raw += f["size"]
        manifest = {
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "run": rec.get("id"),
            "command": rec.get("command"),
            "exit_code": rec.get("exit_code"),
            "stored": [f["path"] for f in stored],
            "skipped": [{"path": f["path"], "size": f["size"], "reason": f["reason"]} for f in skipped + missing],
            "compression": f"deflate level {LEVEL}; already-compressed files stored",
        }
        z.writestr("manifest.json", json.dumps(manifest, indent=1))
    os.replace(tmp, out_path)
    return {"path": out_path, "stored": len(stored), "skipped": len(skipped) + len(missing),
            "raw_bytes": raw, "zip_bytes": os.path.getsize(out_path)}


def human(n: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TiB"


_SINCE = re.compile(r"^(\d+(?:\.\d+)?)([smhd])$")


def parse_since(text: str) -> float:
    m = _SINCE.match(text.strip())
    if not m:
        raise SystemExit(f"cy: --since takes a duration like 30m, 2h or 1d, not {text!r}")
    return time.time() - float(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
