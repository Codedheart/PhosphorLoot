"""Files the Phosphor apps share with each other, in %APPDATA%\\Phosphor.

The apps stay independent: each one only appends lines to its own file here
and reads the others' files if they exist. Nothing breaks when an app isn't
installed or running - its file is simply missing or stops growing.

  xp_samples.jsonl     Phosphor XP, once a minute while EXP is moving:
                       {"t": unix time, "lv": level or null, "pct": 12.34}
  loot_sessions.jsonl  Phosphor Loot, one line per finished stretch on a map
                       (see phosphor/history.py in Phosphor Loot)

This module is identical in both apps.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

MAX_BYTES = 4_000_000          # trim a file to its newer half past this size


def shared_dir() -> Path:
    base = os.environ.get("PHOSPHOR_SHARED")
    if base:
        p = Path(base)
    elif os.environ.get("PHOSPHOR_DATA"):                 # tests / portable runs
        p = Path(os.environ["PHOSPHOR_DATA"]) / "shared"
    elif os.name == "nt":
        p = Path(os.environ.get("APPDATA", Path.home())) / "Phosphor"
    else:
        p = Path.home() / ".phosphor"
    p.mkdir(parents=True, exist_ok=True)
    return p


def append(name: str, record: dict) -> bool:
    """Add one record as a line of JSON. Never raises: history is a nice-to-have."""
    try:
        path = shared_dir() / name
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, separators=(",", ":")) + "\n")
        if path.stat().st_size > MAX_BYTES:
            _trim(path)
        return True
    except OSError:
        return False


def read(name: str, since: float | None = None, until: float | None = None) -> list[dict]:
    """All records (optionally those with "t" or "end" in a time range).
    Half-written or damaged lines are skipped."""
    out = []
    try:
        with (shared_dir() / name).open(encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(r, dict):
                    continue
                t = r.get("t", r.get("end"))
                if since is not None and (t is None or t < since):
                    continue
                if until is not None and (t is None or t > until):
                    continue
                out.append(r)
    except OSError:
        pass
    return out


def _trim(path: Path) -> None:
    data = path.read_bytes()
    keep = data[len(data) // 2:]
    cut = keep.find(b"\n")
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(keep[cut + 1:] if cut >= 0 else b"")
    tmp.replace(path)
