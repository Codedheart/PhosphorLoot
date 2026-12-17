"""Settings and learned data live in %APPDATA%\\PhosphorLoot (or ~/.phosphorloot)."""
from __future__ import annotations

import json
import os
from pathlib import Path

APP_NAME = "Phosphor Loot"


def data_dir() -> Path:
    base = os.environ.get("PHOSPHOR_DATA")
    if base:
        p = Path(base)
    elif os.name == "nt":
        p = Path(os.environ.get("APPDATA", Path.home())) / "PhosphorLoot"
    else:
        p = Path.home() / ".phosphorloot"
    p.mkdir(parents=True, exist_ok=True)
    return p


DEFAULTS: dict = {
    "window_titles": ["MapleStory Classic", "MapleStory"],
    # Where the pickup/EXP messages sit, in the game's 1920x1080 UI pixels.
    # The column is fixed in Classic (it can't be moved), right-aligned.
    "msg_right": 1920,          # right edge of the area we read
    "msg_width": 320,           # how far left we look (long pickup lines)
    "msg_bottom": 918,          # row of the newest line's capital letters
    "msg_lines": 9,             # how many lines up we read
    "read_hz": 20,              # reads per second (messages scroll fast)
    "map": "This map",
    "idle_pause_sec": 10,       # stop the clock after this long without EXP (0 = never)
    "auto_map": True,           # read the map name off the minimap
    "x": 80,
    "y": 80,
    "opacity": 0.9,
    "click_through": False,
    "hide_from_capture": True,
    "auto_update": True,
    "theme": "green",
    "compact": False,           # double-click the overlay to switch
    "max_kill_rows": 6,         # rows shown at once; the rest scroll
    "max_item_rows": 8,
    "hidden_monsters": [],      # rows hidden from the lists (right-click a row); still counted
    "hidden_items": [],
    "hotkeys": {
        "pause": "ctrl+shift+F10",
        "clickthrough": "ctrl+shift+F11",
        "compact": "ctrl+shift+F5",   # F6-F9 belong to Phosphor XP
    },
}


class Config(dict):
    def __init__(self) -> None:
        super().__init__(json.loads(json.dumps(DEFAULTS)))
        self.path = data_dir() / "config.json"
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            for k, v in saved.items():
                if k == "hotkeys" and isinstance(v, dict):
                    self["hotkeys"].update(v)
                elif k in DEFAULTS:
                    self[k] = v
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self, indent=2), encoding="utf-8")
        tmp.replace(self.path)
