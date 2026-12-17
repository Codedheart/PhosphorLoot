"""Background reader: grabs the message column many times a second.

Screen capture is a plain desktop grab (mss / GDI BitBlt) of one small
rectangle, the same thing screenshot and streaming tools do. The game
process is never opened, read, hooked or sent input.

At 4K the rectangle is about 640x260 pixels; each grab is downsampled to the
game's 1080p UI scale and read by phosphor.ocr. Unchanged frames are skipped,
so an idle screen costs almost nothing.
"""
from __future__ import annotations

import csv
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import minimap, ocr, winapi
from .tracker import Emitted, Tracker

NATIVE_W, NATIVE_H = 1920, 1080
MARGIN = 3        # extra rows/cols so the 5x5 background filter has context

# Window classes that can carry "MapleStory" in their title but aren't the game
_NOT_GAME = ("Chrome_WidgetWin", "MozillaWindowClass", "CabinetWClass", "Notepad",
             "ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "TkTopLevel")


@dataclass
class Status:
    text: str


@dataclass
class MapSeen:
    """What the minimap says right now (None reads = no minimap on screen)."""
    street: "minimap.Read | None"
    place: "minimap.Read | None"
    masks: list
    anchor: tuple[int, int] | None


MIN_GAME_W, MIN_GAME_H = 800, 450   # smaller "MapleStory" windows are pop-ups, not the game
STALL_SEC = 15.0     # the message area not changing at all for this long is suspicious
MAP_EVERY = 2.0      # seconds between minimap checks (map changes aren't urgent)


def new_mss():
    import mss
    return (getattr(mss, "MSS", None) or mss.mss)()


def grab(sct, rect: tuple[int, int, int, int]) -> np.ndarray:
    x, y, w, h = rect
    shot = sct.grab({"left": int(x), "top": int(y), "width": int(w), "height": int(h)})
    a = np.frombuffer(shot.bgra, dtype=np.uint8).reshape(shot.height, shot.width, 4)
    return a[..., 2::-1].copy()  # BGRA -> RGB


def native_box(cfg) -> tuple[int, int, int, int, int]:
    """(x, y, w, h, bottom_row) of the area we read, in 1080p UI pixels.
    bottom_row is the newest line's capital row inside that area."""
    lines = int(cfg["msg_lines"])
    right = int(cfg["msg_right"])
    width = int(cfg["msg_width"])
    bottom = int(cfg["msg_bottom"])
    top = bottom - ocr.BOX_TOP - ocr.LINE_H * (lines - 1) - MARGIN
    y1 = min(NATIVE_H, bottom - ocr.BOX_TOP + ocr.LINE_H + MARGIN)
    x0 = max(0, right - width)
    return x0, top, right - x0, y1 - top, bottom - top


def screen_rect(game: tuple[int, int, int, int], box) -> tuple[tuple[int, int, int, int], float]:
    """Map a 1080p box onto the game's client area. Returns (rect, scale)."""
    gx, gy, gw, gh = game
    scale = gw / NATIVE_W
    x, y, w, h = box[:4]
    return (gx + round(x * scale), gy + round(y * scale), round(w * scale), round(h * scale)), scale


def to_native(img: np.ndarray, scale: float, size: tuple[int, int]) -> np.ndarray:
    k = round(scale)
    if k >= 1 and abs(scale - k) < 0.01:
        return img[::k, ::k][:size[1], :size[0]]
    from PIL import Image
    return np.asarray(Image.fromarray(img).resize(size, Image.NEAREST))


class Reader(threading.Thread):
    def __init__(self, cfg, out: "queue.Queue") -> None:
        super().__init__(daemon=True, name="phosphor-loot-reader")
        self.cfg = cfg
        self.out = out
        self.tracker = Tracker()
        self._stop = threading.Event()
        self.paused = threading.Event()
        self._hwnd: int | None = None
        self._next_find = 0.0
        self.game_rect: tuple[int, int, int, int] | None = None
        self.last_native: np.ndarray | None = None
        self.last_lines: list[ocr.Line] = []
        self.fps = 0.0
        self.recorder: Recorder | None = None
        self.lock = threading.Lock()          # guards tracker.unreadable for the UI
        self.map_font = minimap.MapFont()     # the UI swaps in the learned one
        self.map_anchor: tuple[int, int] | None = None
        self.next_map = 0.0                   # set to 0 to check the minimap right away
        self.last_map: MapSeen | None = None
        self.window_info = ""
        self.heartbeat = time.monotonic()     # last time the loop went round (the UI watches it)
        self.last_change = time.monotonic()
        self.stalled = False

    def stop(self) -> None:
        self._stop.set()

    # ------------------------------------------------------------ game window
    def locate_game(self) -> tuple[int, int, int, int] | None:
        """The game's client area. Re-checked every few seconds: other windows
        can carry "MapleStory" in their title too (a pop-up, a folder, a
        launcher), so we take the biggest one, and never anything too small
        to be the game."""
        now = time.monotonic()
        rect = winapi.client_rect(self._hwnd) if self._hwnd else None
        if now >= self._next_find or rect is None:
            self._next_find = now + 5.0
            best, best_area = None, 0
            for hwnd, title, cls, _i in winapi.list_windows(
                    self.cfg["window_titles"], exclude_titles=("Phosphor Loot",), exclude_classes=_NOT_GAME):
                r = winapi.client_rect(hwnd)
                if r is None or r[2] < MIN_GAME_W or r[3] < MIN_GAME_H:
                    continue
                if r[2] * r[3] > best_area:
                    best, best_area = (hwnd, title, cls, r), r[2] * r[3]
            if best is None:
                self._hwnd, rect = None, None
            else:
                self._hwnd, rect = best[0], best[3]
            info = f"{best[1]!r} [{best[2]}] {best[3][2]}x{best[3][3]} at {best[3][0]},{best[3][1]}" \
                if best else "none (reading the primary screen)"
            if info != self.window_info:
                self.window_info = info
                self.log(f"game window: {info}")
        self.game_rect = rect
        return rect

    def log(self, msg: str) -> None:
        """reader.log in the data folder: what the reader decided and why."""
        from .config import data_dir
        try:
            path = data_dir() / "reader.log"
            if path.exists() and path.stat().st_size > 200_000:
                path.replace(path.with_suffix(".old.log"))
            with path.open("a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
        except OSError:
            pass

    def _fallback_screen(self, sct) -> tuple[int, int, int, int]:
        m = sct.monitors[1]                   # primary monitor: assume fullscreen game
        return m["left"], m["top"], m["width"], m["height"]

    # ---------------------------------------------------------------- loop
    def run(self) -> None:
        while not self._stop.is_set():
            try:
                self._loop()
                return
            except Exception as e:
                import traceback
                from .config import data_dir
                try:
                    with (data_dir() / "error.log").open("a", encoding="utf-8") as f:
                        f.write(time.strftime("%Y-%m-%d %H:%M:%S reader: ") + traceback.format_exc())
                except OSError:
                    pass
                self.out.put(Status(f"READ ERROR: {e}"[:60]))
                self._stop.wait(5.0)

    def _loop(self) -> None:
        # If one pass ever takes longer than 10 s, Python writes where every
        # thread was stuck to hang.log in the data folder (for debugging).
        import faulthandler
        from .config import data_dir
        try:
            self._hang_file = (data_dir() / "hang.log").open("a", encoding="utf-8")
        except OSError:
            self._hang_file = None
        last_bytes = None
        frames, fps_t = 0, time.monotonic()
        with new_mss() as sct:
            while not self._stop.is_set():
                period = 1.0 / max(2.0, float(self.cfg["read_hz"]))
                t0 = time.monotonic()
                self.heartbeat = t0
                if self._hang_file is not None:
                    faulthandler.dump_traceback_later(10, repeat=False, file=self._hang_file)
                if self.paused.is_set():
                    self._stop.wait(0.2)
                    continue
                game = self.locate_game()
                found = game is not None
                if game is None:
                    game = self._fallback_screen(sct)
                box = native_box(self.cfg)
                rect, scale = screen_rect(game, box)
                try:
                    img = grab(sct, rect)
                except Exception as e:   # off-screen, monitor change...
                    self.out.put(Status(f"CAPTURE FAILED: {e}"[:60]))
                    self._stop.wait(1.0)
                    continue
                if self.cfg.get("auto_map", True) and t0 >= self.next_map:
                    self.next_map = t0 + MAP_EVERY
                    try:
                        self._check_map(sct, game)
                    except Exception:
                        self.map_anchor = None
                nat = to_native(img, scale, (box[2], box[3]))
                b = nat.tobytes()
                now = time.monotonic()
                changed = b != last_bytes
                if changed:
                    if self.stalled:
                        self.stalled = False
                        self.log("screen is changing again")
                        self.out.put(Status(""))
                    self.last_change = now
                elif not self.stalled and now - self.last_change > STALL_SEC:
                    self.stalled = True
                    self.log(f"message area hasn't changed for {STALL_SEC:.0f}s; window: {self.window_info}")
                    self.out.put(Status("SCREEN NOT CHANGING - RIGHT-CLICK > WHAT IT SEES"))
                if changed:
                    last_bytes = b
                    self.last_lines = ocr.read_column(nat, box[4], max_lines=int(self.cfg["msg_lines"]))
                    self.last_native = nat
                # unchanged frames still go to the tracker (cheap: no reading),
                # so messages settle and get counted while the screen sits still
                with self.lock:
                    events = self.tracker.update(self.last_lines, now) if self.last_lines else []
                for ev in events:
                    self.out.put(ev)
                rec = self.recorder
                if rec is not None:
                    if rec.done(now):
                        self.recorder = None
                        self.out.put(Status(f"RECORDED {rec.count} FRAMES"))
                    elif changed or now - rec.last_add >= 1.0:
                        rec.add(nat, now, self.last_lines)   # at least 1 frame/s, even if still
                frames += 1
                if t0 - fps_t >= 2.0:
                    self.fps = frames / (t0 - fps_t)
                    frames, fps_t = 0, t0
                    self.out.put(Status("SCREEN NOT CHANGING - RIGHT-CLICK > WHAT IT SEES" if self.stalled
                                           else "" if found else "NO GAME WINDOW - READING SCREEN"))
                self._stop.wait(max(0.0, period - (time.monotonic() - t0)))


    # ---------------------------------------------------------------- minimap
    def _grab_native(self, sct, game, box) -> np.ndarray:
        rect, scale = screen_rect(game, box)
        return to_native(grab(sct, rect), scale, (box[2], box[3]))

    def _check_map(self, sct, game) -> None:
        """Find the minimap (anywhere, it can be dragged) and read its name."""
        anchor = None
        if self.map_anchor is not None:
            # cheap: look just around where it was
            bx, by = self.map_anchor
            x0, y0 = max(0, bx - 460), max(0, by - 4)
            x1 = min(NATIVE_W, bx + minimap.BTN_W + 8)
            y1 = min(NATIVE_H, by + minimap.LINE_TOPS[1] + minimap.LINE_H + 4)
            nat = self._grab_native(sct, game, (x0, y0, x1 - x0, y1 - y0))
            hit = minimap.find(nat)
            if hit is not None:
                anchor = (hit[0] + x0, hit[1] + y0)
                local = (hit[0], hit[1])
        if anchor is None:
            nat = self._grab_native(sct, game, (0, 0, NATIVE_W, NATIVE_H))
            local = minimap.find(nat)
            anchor = local
        self.map_anchor = anchor
        if anchor is None:
            self.next_map = time.monotonic() + 3 * MAP_EVERY   # full-screen search: back off
            seen = MapSeen(None, None, [], None)
        else:
            street, place, masks = minimap.read_name(nat, local, self.map_font)
            seen = MapSeen(street, place, masks, anchor)
        self.last_map = seen
        self.out.put(seen)


class Recorder:
    """Saves what the reader sees (changed frames only) so a session can be
    replayed later to tune the reader. Nothing leaves the PC by itself."""

    def __init__(self, folder: Path, seconds: float) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.until = time.monotonic() + seconds
        self.t0 = time.monotonic()
        self.count = 0
        self.last_add = 0.0
        self._csv = (folder / "frames.csv").open("w", newline="", encoding="utf-8")
        self._w = csv.writer(self._csv)
        self._w.writerow(["frame", "t", "lines"])

    def note(self, text: str) -> None:
        (self.folder / "info.txt").write_text(text, encoding="utf-8")

    def done(self, now: float) -> bool:
        if now >= self.until:
            self._csv.close()
            return True
        return False

    def add(self, nat: np.ndarray, now: float, lines) -> None:
        from PIL import Image
        self.count += 1
        self.last_add = now
        name = f"frame_{self.count:05d}.png"
        Image.fromarray(nat).save(self.folder / name)
        self._w.writerow([name, f"{now - self.t0:.3f}", " | ".join(l.text for l in lines if l.text)])
        self._csv.flush()                 # so a recording is useful even if the app is closed early


def replay(folder: Path, bottom_row: int, lines: int = 9) -> list[tuple[float, Emitted]]:
    """Run a recorded folder through the reader and tracker (for testing)."""
    from PIL import Image
    tr = Tracker()
    out = []
    with (folder / "frames.csv").open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            nat = np.asarray(Image.open(folder / row["frame"]).convert("RGB"))
            t = float(row["t"])
            for ev in tr.update(ocr.read_column(nat, bottom_row, max_lines=lines), t):
                out.append((t, ev))
    out += [(t, ev) for ev in tr.flush(t + 1.0)]
    return out
