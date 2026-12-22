"""The always-on-top CRT overlay for Phosphor Loot (Tkinter)."""
from __future__ import annotations

import os
import queue
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import webbrowser
from pathlib import Path

import numpy as np
from PIL import Image, ImageTk

from . import history, glyphs as G
from . import messages as M
from . import minimap, ocr, themes, updater, winapi
from .capture import MapSeen, Reader, Recorder, Status
from .config import APP_NAME, Config, data_dir
from .monsters import MonsterBook
from .names import ItemBook
from .session import Session
from .tracker import Emitted
from .version import VERSION

ASSETS = Path(__file__).parent / "assets"
W_FULL = 320
DOUBLE_MS = 300            # a click on a link waits this long in case it's a double-click
UPDATE_CHECK_MS = 3600 * 1000      # while running: look for a newer release hourly (just a notice)
STARTUP_UPDATE_SEC = 60            # at launch: give up updating after this long and start tracking


def fmt_dur(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def fmt_int(n: float) -> str:
    return f"{int(round(n)):,}"


class Overlay:
    def __init__(self) -> None:
        winapi.set_dpi_aware()
        self.cfg = Config()
        self.cfg["click_through"] = False          # never start locked out
        self.q: "queue.Queue" = queue.Queue()
        self.cmds: "queue.Queue[str]" = queue.Queue()
        d = data_dir()
        self.glyph_path = d / "glyphs.json"
        self.learned = G.load_learned(self.glyph_path)
        G.rebuild(self.learned)
        self.monsters = MonsterBook(d / "monsters.json")
        self.items_book = ItemBook(d / "items.json")
        self.session = self._new_session()
        self.mark = history.mark(self.session)       # start of the current stretch on this map
        self.reader = Reader(self.cfg, self.q)
        self.map_glyph_path = d / "map_glyphs.json"
        self.map_font = minimap.load(self.map_glyph_path)
        self.reader.map_font = self.map_font
        self.map_seen: MapSeen | None = None      # latest minimap read
        self._map_votes: tuple[str, int] = ("", 0)

        self.status = ""
        self.status_until = 0.0
        self.reader_note = ""
        self.last_event_text = ""
        self.upd_q: "queue.Queue[tuple]" = queue.Queue()
        self.update_rel: updater.Release | None = None
        self.update_busy: str | None = None
        self.dialog: Dialog | None = None
        self.teach_win: tk.Toplevel | None = None
        self.debug_win: tk.Toplevel | None = None
        self._closing = False
        self._menu_open = False
        self._press_at: tuple[int, int] | None = None
        self.hits: list[tuple[tuple[int, int, int, int], object]] = []
        self.scroll = {"kills": 0, "items": 0}       # first row shown in each list
        self.scroll_areas: list[tuple[int, int, str, int]] = []   # (top, bottom, list, max offset)
        self.row_hits: list[tuple[int, int, str, str]] = []        # (top, bottom, list, label): right-click to hide
        self.history_win: tk.Toplevel | None = None
        self._click_job: str | None = None

        self.root = tk.Tk()
        self.root.report_callback_exception = self._log_exc
        self.root.title(APP_NAME)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self._set_alpha()
        self.root.geometry(f"+{int(self.cfg['x'])}+{int(self.cfg['y'])}")
        self._fonts()
        self.canvas = tk.Canvas(self.root, highlightthickness=0, bd=0, cursor="fleur")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self._drag_start)
        self.canvas.bind("<B1-Motion>", self._drag_move)
        self.canvas.bind("<ButtonRelease-1>", self._drag_end)
        self.canvas.bind("<Button-3>", self._menu)
        self.canvas.bind("<Double-Button-1>", self._double_click)
        self.canvas.bind("<MouseWheel>", self._wheel)                       # Windows / macOS
        self.canvas.bind("<Button-4>", lambda e: self._wheel(e, -1))        # X11
        self.canvas.bind("<Button-5>", lambda e: self._wheel(e, 1))
        self.hotkeys = winapi.Hotkeys(self.cfg["hotkeys"], self.cmds.put)
        self.root.after_idle(self._after_mapped)
        self.root.after(250, self._tick)
        self.root.after(2000, self._keep_on_top)
        self._starting = True              # until the launch-time update check is done
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self._report_last_update()
        self._render()

    # ---------------------------------------------------------------- setup
    def _new_session(self) -> Session:
        return Session(self.monsters, self.items_book, map_name=self.cfg["map"],
                       log_path=data_dir() / "loot_log.csv",
                       idle_sec=float(self.cfg.get("idle_pause_sec", 10)))

    def _after_mapped(self) -> None:
        self.root.update_idletasks()
        try:
            self.root.wait_visibility()
        except tk.TclError:
            pass
        self._apply_win_styles()

    def _log_exc(self, exc, val, tb) -> None:
        import traceback
        try:
            with (data_dir() / "error.log").open("a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "".join(traceback.format_exception(exc, val, tb)))
        except OSError:
            pass
        self.flash("INTERNAL ERROR - SEE error.log", 8)

    def _fonts(self) -> None:
        ttf = ASSETS / "VT323-Regular.ttf"
        if ttf.exists():
            winapi.add_private_font(str(ttf))
        fams = set(tkfont.families(self.root))
        if "VT323" in fams:
            fam, small, mid, big = "VT323", 15, 17, 26
        else:
            fam = next((f for f in ("Lucida Console", "Consolas", "Courier New", "DejaVu Sans Mono")
                        if f in fams), "TkFixedFont")
            small, mid, big = 9, 10, 16
        self.f_small = tkfont.Font(family=fam, size=small)
        self.f_mid = tkfont.Font(family=fam, size=mid)
        self.f_big = tkfont.Font(family=fam, size=big)

    @property
    def th(self) -> dict:
        return themes.get(self.cfg["theme"])

    def _set_alpha(self) -> None:
        self.root.attributes("-alpha", min(0.99, max(0.3, float(self.cfg["opacity"]))))

    def _apply_win_styles(self) -> None:
        hwnd = self.root.winfo_id()
        winapi.set_overlay_styles(hwnd, bool(self.cfg["click_through"]))
        self._set_alpha()
        winapi.exclude_from_capture(hwnd, bool(self.cfg["hide_from_capture"]))

    def _keep_on_top(self) -> None:
        if self._closing:
            return
        self.root.after(2000, self._keep_on_top)
        if not self._menu_open and self.root.state() != "withdrawn":
            self.root.attributes("-topmost", True)
            self.root.lift()

    def flash(self, msg: str, seconds: float = 5.0) -> None:
        self.status = msg
        self.status_until = time.monotonic() + seconds

    # ---------------------------------------------------------------- loop
    def _tick(self) -> None:
        if self._closing:
            return
        try:
            self._watch_reader()
            self._drain()
            self._drain_updates()
            if not self._closing:            # an update install can close us mid-tick
                self._render()
        finally:
            if not self._closing:
                self.root.after(250, self._tick)

    def _watch_reader(self) -> None:
        """If the reader thread ever stops going round (it shouldn't), log it and
        start a fresh one so tracking carries on."""
        r = self.reader
        if r.ident is None or self._closing:
            return                                 # not started yet / shutting down
        if not r.is_alive():
            r.log("reader thread ended unexpectedly - restarting it")
        elif r.paused.is_set() or time.monotonic() - r.heartbeat < 12.0:
            return
        else:
            r.log("reader stopped responding for 12 s - see hang.log; restarting it")
        r.stop()
        r.out = queue.Queue()                      # anything it says later goes nowhere
        fresh = Reader(self.cfg, self.q)
        fresh.map_font = self.map_font
        if r.lock.acquire(timeout=0.2):            # a stuck reader might be holding it
            try:
                fresh.tracker.unreadable = list(r.tracker.unreadable)
            finally:
                r.lock.release()
        self.reader = fresh
        fresh.start()
        self.flash("READER RESTARTED (LOGGED FOR TALUS)", 6)

    def _drain(self) -> None:
        while True:
            try:
                cmd = self.cmds.get_nowait()
            except queue.Empty:
                break
            if cmd == "pause":
                self.toggle_pause()
            elif cmd == "clickthrough":
                self.set_cfg("click_through", not self.cfg["click_through"])
            elif cmd == "compact":
                self.toggle_compact()
        while True:
            try:
                msg = self.q.get_nowait()
            except queue.Empty:
                return
            if isinstance(msg, Status):
                if msg.text.startswith(("RECORDED", "READ ERROR", "CAPTURE")):
                    self.flash(msg.text, 6)
                else:
                    self.reader_note = msg.text
            elif isinstance(msg, Emitted):
                self.session.handle(msg)
                self.last_event_text = msg.text
            elif isinstance(msg, MapSeen):
                self._on_map(msg)

    def _on_map(self, seen: MapSeen) -> None:
        """Switch maps when the minimap shows the same new name twice in a row."""
        self.map_seen = seen
        if seen.place is None or not (seen.street.readable or seen.place.readable):
            return
        if "?" in seen.street.text + seen.place.text:
            return                                    # unknown letters: footer offers teaching
        name = minimap.full_name(seen.street.text, seen.place.text)
        last, n = self._map_votes
        n = n + 1 if name == last else 1
        self._map_votes = (name, n)
        if n >= 2 and name != self.session.map_name:
            self._change_map(name)
            self.flash(f"MAP: {name.upper()}", 4)

    def _change_map(self, name: str) -> None:
        """New map: the stretch on the old one goes into the training history."""
        if name.strip() and name.strip() != self.session.map_name:
            history.save(self.session, self.mark)
            self.session.set_map(name)
            self.mark = history.mark(self.session)
        self.cfg["map"] = self.session.map_name
        self.cfg.save()

    def _map_needs_teaching(self) -> bool:
        seen = self.map_seen
        return bool(seen and seen.place is not None and self.cfg.get("auto_map", True)
                    and "?" in seen.street.text + seen.place.text)

    # ---------------------------------------------------------------- drawing
    def _render(self) -> None:
        c, th, s = self.canvas, self.th, self.session
        c.delete("all")
        self.hits = []
        self.scroll_areas = []
        self.row_hits = []
        W = max(W_FULL, int(self.f_mid.measure("M") * 32))
        L, R = 12, W - 12
        lh = self.f_mid.metrics("linespace")
        sh = self.f_small.metrics("linespace")
        y = 8

        def text(x, yy, t, font, color="fg", anchor="nw", glow=True):
            if glow:
                for dx, dy in ((-1, 0), (1, 0), (0, 1)):
                    c.create_text(x + dx, yy + dy, text=t, font=font, anchor=anchor, fill=th["glow"])
            return c.create_text(x, yy, text=t, font=font, anchor=anchor, fill=th[color])

        def rule(yy):
            c.create_line(L, yy, R, yy, fill=th["glow"], tags=("rule",))

        def hit(item, action):
            box = c.bbox(item)
            if box:
                self.hits.append((box, action))

        if self.cfg.get("compact"):
            y = self._render_compact(text, L, R, W, lh, sh)
            self._finish_frame(W, y)
            return

        # header
        text(L, y, "PHOSPHOR LOOT", self.f_small, "dim", glow=False)
        text(L + self.f_small.measure("PHOSPHOR LOOT "), y, "BETA", self.f_small, "warn", glow=False)
        idle = s.idle
        clock = fmt_dur(s.elapsed()) + ("  PAUSED" if s.paused else "  IDLE" if idle else "")
        text(R, y, clock, self.f_small, "warn" if s.paused else "dim" if idle else "mid",
             anchor="ne", glow=False)
        y += sh
        it = text(L, y, self._fit(s.map_name.upper(), W - 24, self.f_mid), self.f_mid, "mid")
        hit(it, self.ask_map)
        y += lh + 4
        rule(y)
        y += 6

        num = max(60, self.f_small.measure("1,000/h") + 4)     # last column: follows Windows display scaling

        # kills
        kh = s.per_hour(s.own_kills)
        text(L, y, f"KILLS {fmt_int(s.own_kills)}", self.f_big)
        text(R, y + (self.f_big.metrics("linespace") - lh) // 2, f"{fmt_int(kh)}/HR", self.f_mid, "mid", anchor="ne")
        y += self.f_big.metrics("linespace")
        hidden_m = set(self.cfg.get("hidden_monsters", []))
        rows = [r for r in s.kill_rows() if r[0] not in hidden_m]
        top = y
        for label, count, value in self._window(rows, "kills", int(self.cfg["max_kill_rows"])):
            col = "warn" if value is not None else "fg"
            it = text(L + 6, y, self._fit(label, W - 2 * num, self.f_small), self.f_small, col)
            if value is not None:
                hit(it, lambda v=value: self.ask_monster(v))
            text(R - num, y, f"x{count}", self.f_small, "fg", anchor="ne")
            text(R, y, f"{fmt_int(s.per_hour(count))}/h", self.f_small, "dim", anchor="ne", glow=False)
            self.row_hits.append((y, y + sh, "monsters", label))
            y += sh
        self._scrollbar("kills", len(rows), int(self.cfg["max_kill_rows"]), top, y, W)
        if not rows:
            text(L + 6, y, "waiting for your first kill...", self.f_small, "dim", glow=False)
            y += sh
        elif any(v is not None for _l, _c, v in rows):
            text(L + 6, y, "click a ? row to name it", self.f_small, "dim", glow=False)
            y += sh
        if s.share_count:
            text(L + 6, y, f"party kills {fmt_int(s.share_count)}  +{fmt_int(s.share_exp)} exp", self.f_small, "mid")
            y += sh
        y += 4
        rule(y)
        y += 6

        # drops
        hidden_i = set(self.cfg.get("hidden_items", []))
        items = [t for t in s.item_rows() if t.name not in hidden_i]
        text(L, y, "DROPS", self.f_mid)
        if s.own_kills:
            text(R, y, "per 100 kills", self.f_small, "dim", anchor="ne", glow=False)
        y += lh
        top = y
        for t in self._window(items, "items", int(self.cfg["max_item_rows"])):
            cut = t.name.endswith("...") or "?" in t.name
            it = text(L + 6, y, self._fit(t.name, W - 2 * num - 10, self.f_small), self.f_small, "warn" if cut else "fg")
            if cut:
                hit(it, lambda n=t.name: self.ask_item(n))
            text(R - num, y, f"x{fmt_int(t.qty)}", self.f_small, "fg", anchor="ne")
            if s.own_kills:
                text(R, y, f"{100 * t.qty / s.own_kills:.1f}", self.f_small, "dim", anchor="ne", glow=False)
            self.row_hits.append((y, y + sh, "items", t.name))
            y += sh
        self._scrollbar("items", len(items), int(self.cfg["max_item_rows"]), top, y, W)
        if not items:
            text(L + 6, y, "nothing picked up yet", self.f_small, "dim", glow=False)
            y += sh
        if s.mesos:
            text(L + 6, y, f"mesos +{fmt_int(s.mesos)}  ({fmt_int(s.per_hour(s.mesos))}/h)", self.f_small, "mid")
            y += sh

        # footer: status / teach / update
        y += 4
        rule(y)
        y += 4
        foot, col, act = self._footer()
        it = text(L, y, self._fit(foot, W - 24, self.f_small), self.f_small, col, glow=False)
        if act:
            hit(it, act)
        y += sh + 6
        self._finish_frame(W, y)

    def _footer(self) -> tuple[str, str, object]:
        now = time.monotonic()
        n_teach = len(self.reader.tracker.unreadable)
        if self.update_busy:
            return self.update_busy, "warn", None
        if self.status and now < self.status_until:
            return self.status, "warn", None
        if self.update_rel:
            return f"UPDATE {self.update_rel.tag} READY - CLICK", "warn", self.offer_update
        if self._map_needs_teaching():
            return "NEW MAP NAME - CLICK TO TEACH", "warn", self.teach_map
        if n_teach:
            return f"{n_teach} LINE{'S' if n_teach > 1 else ''} TO TEACH - CLICK", "warn", self.show_teach
        if self.reader_note:
            return self.reader_note, "dim", None
        return "reading messages", "dim", None

    def _render_compact(self, text, L, R, W, lh, sh) -> int:
        """Two lines: kills and mesos with their rates. A third only when
        something needs the player (an update, lines to teach) or the clock
        is stopped."""
        s = self.session
        y = 8
        state = "PAUSED" if s.paused else "IDLE - NO EXP" if s.idle and s.own_kills else ""
        text(L, y, f"KILLS {fmt_int(s.own_kills)}", self.f_mid)
        text(R, y, f"{fmt_int(s.per_hour(s.own_kills))}/HR", self.f_mid, "mid", anchor="ne")
        y += lh + 2
        text(L, y, f"MESOS {fmt_int(s.mesos)}", self.f_mid, "mid")
        text(R, y, f"{fmt_int(s.per_hour(s.mesos))}/HR", self.f_mid, "mid", anchor="ne")
        y += lh
        foot, col, act = self._footer()
        if col == "warn":
            it = text(L, y, self._fit(foot, W - 24, self.f_small), self.f_small, "warn", glow=False)
            if act:
                box = self.canvas.bbox(it)
                if box:
                    self.hits.append((box, act))
            y += sh
        elif state:
            text(L, y, state, self.f_small, "warn" if s.paused else "dim", glow=False)
            y += sh
        return y + 6

    def _finish_frame(self, W: int, y: int) -> None:
        c, th = self.canvas, self.th
        # scanlines, then keep 1-px rules and scrollbars above them so they never vanish
        for yy in range(0, y, 3):
            c.create_line(0, yy, W, yy, fill=th["scan"], stipple="" if winapi.IS_WIN else "gray50", tags=("scan",))
        c.tag_raise("rule")
        c.tag_raise("bar")
        c.configure(width=W, height=y, bg=th["bg"])
        self.W = W

    # ---------------------------------------------------------------- scrolling
    def _window(self, rows: list, key: str, shown: int) -> list:
        """The rows of a list that fit, starting at its scroll position."""
        top = max(0, min(self.scroll[key], len(rows) - shown))
        self.scroll[key] = top
        return rows[top:top + shown]

    def _scrollbar(self, key: str, total: int, shown: int, y0: int, y1: int, W: int) -> None:
        if total <= shown or y1 <= y0:
            return
        c, th = self.canvas, self.th
        most = total - shown
        self.scroll_areas.append((y0, y1, key, most))
        x = W - 6
        c.create_line(x, y0 + 1, x, y1 - 1, fill=th["glow"], tags=("bar",))
        h = y1 - y0
        t0 = y0 + int(h * self.scroll[key] / total)
        t1 = y0 + int(h * (self.scroll[key] + shown) / total)
        c.create_rectangle(x - 1, t0 + 1, x + 1, max(t0 + 3, t1 - 1), fill=th["mid"], outline="", tags=("bar",))
        # clicking the track above / below the thumb pages through the list
        self.hits.append(((x - 6, y0, x + 6, t0), lambda: self.scroll_by(key, -shown)))
        self.hits.append(((x - 6, t1, x + 6, y1), lambda: self.scroll_by(key, shown)))

    def scroll_by(self, key: str, rows: int) -> None:
        self.scroll[key] = max(0, self.scroll[key] + rows)       # clamped when drawn
        self._render()

    def _wheel(self, e, step: int | None = None) -> None:
        if step is None:
            step = -1 if e.delta > 0 else 1
        for y0, y1, key, most in self.scroll_areas:
            if y0 - 4 <= e.y <= y1 + 4:
                self.scroll[key] = max(0, min(most, self.scroll[key] + step))
                self._render()
                return

    def toggle_compact(self) -> None:
        self.set_cfg("compact", not self.cfg.get("compact"))
        self._render()

    def _double_click(self, e) -> None:
        if self._click_job:                     # the first click's action: cancel it
            self.root.after_cancel(self._click_job)
            self._click_job = None
        self.toggle_compact()

    def _fit(self, t: str, room: int, font) -> str:
        if font.measure(t) <= room:
            return t
        while t and font.measure(t + "…") > room:
            t = t[:-1]
        return t + "…"

    # ---------------------------------------------------------------- actions
    def toggle_pause(self) -> None:
        on = not self.session.paused
        self.session.pause(on)
        if on:
            self.reader.paused.set()
        else:
            self.reader.paused.clear()

    def new_session(self) -> None:
        history.save(self.session, self.mark)
        self.session = self._new_session()
        self.mark = history.mark(self.session)
        self.flash("NEW SESSION", 3)

    def set_cfg(self, key, value) -> None:
        self.cfg[key] = value
        self.cfg.save()
        if key in ("click_through", "hide_from_capture", "opacity"):
            self._apply_win_styles()
        if key == "idle_pause_sec":
            self.session.set_idle(float(value))

    def ask_map(self) -> None:
        if self._map_needs_teaching():
            self.teach_map()
            return
        seen = self.map_seen
        if seen and seen.place is not None and self.cfg.get("auto_map", True):
            self.flash("MAP NAME COMES FROM THE MINIMAP", 4)
            return

        def ok(v):
            self._change_map(v)
        self._prompt("WHICH MAP IS THIS?", "names are remembered per map", self.session.map_name,
                     lambda t: t.strip() or None, "TYPE A NAME", ok)

    def ask_monster(self, value: int) -> None:
        self._prompt(f"WHICH MONSTER GIVES {value} EXP?", "as it shows when you kill it", "",
                     lambda t: t.strip() or None, "TYPE A NAME",
                     lambda v: self.session.name_value(value, v))

    def ask_item(self, shown: str) -> None:
        stem = shown[:-3] if shown.endswith("...") else shown
        self._prompt("FULL ITEM NAME?", f"shown as: {shown}", stem,
                     lambda t: t.strip() or None, "TYPE THE NAME",
                     lambda v: self.session.name_item(shown, v))

    def start_recording(self, seconds: int = 60) -> None:
        folder = data_dir() / "recordings" / time.strftime("%Y%m%d-%H%M%S")
        rec = Recorder(folder, seconds)
        rec.note(f"game window: {self.reader.window_info}\nminimap: {self._map_debug()}\n"
                 f"version: {self._version_label()}\n")
        self.reader.recorder = rec
        self.flash(f"RECORDING {seconds}s...", seconds)

    def open_data(self) -> None:
        try:
            os.startfile(str(data_dir()))       # type: ignore[attr-defined]
        except Exception:
            webbrowser.open(data_dir().as_uri())

    def _prompt(self, title: str, hint: str, initial: str, parse, bad: str, on_ok) -> None:
        th = self.th
        win = tk.Toplevel(self.root, bg=th["bg"], highlightthickness=1, highlightbackground=th["dim"])
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        tk.Label(win, text=title, fg=th["mid"], bg=th["bg"], font=self.f_small).pack(padx=14, pady=(10, 4))
        var = tk.StringVar(value=initial)
        ent = tk.Entry(win, textvariable=var, width=24, justify="center", font=self.f_mid,
                       fg=th["fg"], bg=th["bg"], insertbackground=th["fg"], relief="flat",
                       highlightthickness=1, highlightbackground=th["dim"], highlightcolor=th["fg"])
        ent.pack(padx=14)
        tk.Label(win, text=hint, fg=th["dim"], bg=th["bg"], font=self.f_small).pack(padx=14, pady=(4, 0))
        msg = tk.Label(win, text="ENTER = OK   ESC = CANCEL", fg=th["dim"], bg=th["bg"], font=self.f_small)
        msg.pack(padx=14, pady=(2, 10))

        def ok(_e=None):
            v = parse(var.get())
            if v is None:
                msg.configure(text=bad, fg=th["warn"])
                return
            win.destroy()
            on_ok(v)

        ent.bind("<Return>", ok)
        ent.bind("<KP_Enter>", ok)
        win.bind("<Escape>", lambda _e: win.destroy())
        win.update_idletasks()
        x, y = self._menu_pos(win, self.root.winfo_rootx(), self.root.winfo_rooty())
        win.geometry(f"+{x}+{y}")
        win.after(50, lambda: (winapi.foreground(win.winfo_id()), ent.focus_force(), ent.select_range(0, "end")))
        self._prompt_win = win

    # ---------------------------------------------------------------- teaching
    def show_teach(self) -> None:
        """Lines the reader couldn't fully read: type what they say, it learns the letters."""
        if self.teach_win and self.teach_win.winfo_exists():
            self.teach_win.destroy()
        th = self.th
        with self.reader.lock:
            pending = list(self.reader.tracker.unreadable)[-5:]
        if not pending:
            return
        win = tk.Toplevel(self.root, bg=th["bg"], highlightthickness=1, highlightbackground=th["dim"])
        win.title("Phosphor Loot - teach the reader")
        win.attributes("-topmost", True)
        self.teach_win = win
        tk.Label(win, text="TYPE EXACTLY WHAT EACH LINE SAYS (CHECK IN GAME), THEN ENTER",
                 fg=th["mid"], bg=th["bg"], font=self.f_small).pack(anchor="w", padx=10, pady=(8, 4))
        self._teach_imgs = []
        for e in reversed(pending):
            row = tk.Frame(win, bg=th["bg"])
            row.pack(fill="x", padx=10, pady=4)
            bm = np.asarray(e.bitmap)
            run = ocr._main_run(ocr._segments(bm))       # just the message, not stray specks
            if run:
                bm = bm[:, max(0, run[0][0] - 2):run[-1][1] + 3]
            img = Image.fromarray((bm * 255).astype(np.uint8))
            img = img.resize((img.width * 3, img.height * 3), Image.NEAREST)
            ph = ImageTk.PhotoImage(img)
            self._teach_imgs.append(ph)
            tk.Label(row, image=ph, bg="black").pack(anchor="w")
            var = tk.StringVar(value=e.text)
            ent = tk.Entry(row, textvariable=var, width=48, font=self.f_mid, fg=th["fg"], bg=th["bg"],
                           insertbackground=th["fg"], relief="flat", highlightthickness=1,
                           highlightbackground=th["dim"], highlightcolor=th["fg"])
            ent.pack(anchor="w", fill="x")
            note = tk.Label(row, text="", fg=th["dim"], bg=th["bg"], font=self.f_small)
            note.pack(anchor="w")
            ent.bind("<Return>", lambda _e, e=e, var=var, note=note, row=row: self._teach(e, var.get(), note, row))
        tk.Label(win, text="ESC = CLOSE", fg=th["dim"], bg=th["bg"], font=self.f_small).pack(anchor="w", padx=10, pady=(0, 8))
        win.bind("<Escape>", lambda _e: win.destroy())
        win.after(200, lambda: win.winfo_exists() and winapi.exclude_from_capture(win.winfo_id(), True))

    def _teach(self, entry, typed: str, note: tk.Label, row: tk.Frame) -> None:
        try:
            learned = ocr.learn_from_line(entry.bitmap, typed)
        except ValueError as err:
            note.configure(text=str(err).upper(), fg=self.th["warn"])
            return
        for ch, specs in learned.items():
            have = self.learned.setdefault(ch, [])
            for sp in specs:
                if sp not in have:
                    have.append(sp)
        G.save_learned(self.glyph_path, self.learned)
        G.rebuild(self.learned)
        ocr.clear_cache()
        old = M.parse(entry.text, entry.colour)
        new = M.parse(typed, entry.colour)
        if isinstance(old, M.Pickup) and isinstance(new, M.Pickup) and old.name != new.name:
            self.session.rename_item(old.name, new.name)
        with self.reader.lock:
            if entry in self.reader.tracker.unreadable:
                self.reader.tracker.unreadable.remove(entry)
        letters = "".join(sorted(learned)) or "nothing new"
        note.configure(text=f"LEARNED: {letters}", fg=self.th["fg"])
        row.after(1200, row.destroy)

    def _map_debug(self) -> str:
        seen = self.map_seen
        if not self.cfg.get("auto_map", True):
            return "off"
        if not seen or seen.place is None:
            return "not found (open the minimap)"
        return f"{seen.street.text} / {seen.place.text}  at {seen.anchor}"

    def teach_map(self) -> None:
        """The minimap shows letters we don't know: type the name once."""
        seen = self.map_seen
        if not seen or not seen.masks:
            return
        th = self.th
        win = tk.Toplevel(self.root, bg=th["bg"], highlightthickness=1, highlightbackground=th["dim"])
        win.title("Phosphor Loot - new map name")
        win.attributes("-topmost", True)
        tk.Label(win, text="TYPE THE TWO LINES OF THE MAP NAME EXACTLY AS THE MINIMAP SHOWS THEM",
                 fg=th["mid"], bg=th["bg"], font=self.f_small).pack(anchor="w", padx=10, pady=(8, 4))
        self._map_imgs, vars_ = [], []
        for mask, rd in zip(seen.masks, (seen.street, seen.place)):
            cols = np.where(mask.any(axis=0))[0]
            if not len(cols):
                continue
            bm = mask[:, max(0, cols[0] - 2):cols[-1] + 3]
            img = Image.fromarray((bm * 255).astype(np.uint8))
            ph = ImageTk.PhotoImage(img.resize((img.width * 3, img.height * 3), Image.NEAREST))
            self._map_imgs.append(ph)
            tk.Label(win, image=ph, bg="black").pack(anchor="w", padx=10)
            v = tk.StringVar(value=rd.text)
            tk.Entry(win, textvariable=v, width=40, font=self.f_mid, fg=th["fg"], bg=th["bg"],
                     insertbackground=th["fg"], relief="flat", highlightthickness=1,
                     highlightbackground=th["dim"], highlightcolor=th["fg"]).pack(anchor="w", fill="x", padx=10, pady=(0, 6))
            vars_.append((mask, v))
        note = tk.Label(win, text="ENTER = SAVE   ESC = CLOSE", fg=th["dim"], bg=th["bg"], font=self.f_small)
        note.pack(anchor="w", padx=10, pady=(0, 8))

        def ok(_e=None):
            learned_all: dict = {}
            try:
                for mask, v in vars_:
                    for ch, specs in minimap.learn(mask, v.get(), self.map_font).items():
                        learned_all.setdefault(ch, []).extend(specs)
            except ValueError as err:
                note.configure(text=str(err).upper(), fg=th["warn"])
                return
            self.map_font.add(learned_all)
            minimap.save(self.map_glyph_path, self.map_font)
            self.reader.next_map = 0.0                 # read it again right away
            win.destroy()
            self.flash("LEARNED: " + ("".join(sorted(learned_all)) or "NOTHING NEW"), 5)

        win.bind("<Return>", ok)
        win.bind("<Escape>", lambda _e: win.destroy())
        win.after(200, lambda: win.winfo_exists() and winapi.exclude_from_capture(win.winfo_id(), True))

    def show_debug(self) -> None:
        """What the reader sees right now, and what it read."""
        if self.debug_win and self.debug_win.winfo_exists():
            self.debug_win.lift()
            return
        th = self.th
        win = tk.Toplevel(self.root, bg=th["bg"])
        win.title("Phosphor Loot - what it sees")
        win.attributes("-topmost", True)
        self.debug_win = win
        win.after(200, lambda: win.winfo_exists() and winapi.exclude_from_capture(win.winfo_id(), True))
        img_l = tk.Label(win, bg=th["bg"])
        img_l.pack(anchor="w", padx=8, pady=8)
        txt = tk.Label(win, fg=th["fg"], bg=th["bg"], font=self.f_small, justify="left", anchor="w")
        txt.pack(anchor="w", padx=8, pady=(0, 8))

        def refresh():
            if not win.winfo_exists():
                return
            nat = self.reader.last_native
            if nat is not None:
                im = Image.fromarray(nat).resize((nat.shape[1] * 2, nat.shape[0] * 2), Image.NEAREST)
                ph = ImageTk.PhotoImage(im)
                img_l.configure(image=ph)
                img_l.image = ph
            lines = [f"{l.slot}: [{l.colour or '-':6}] {l.text}" for l in self.reader.last_lines if l.text]
            g = self.reader.game_rect
            txt.configure(text="\n".join(lines[::-1] or ["(no messages)"]) +
                          f"\n\ngame window: {'%dx%d' % (g[2], g[3]) if g else 'not found (reading screen)'}"
                          f"   reads/s: {self.reader.fps:.0f}"
                          f"   last shift: {self.reader.tracker.last_shift}"
                          f"\nminimap: {self._map_debug()}"
                          f"\nwindow: {self.reader.window_info}")
            win.after(250, refresh)

        refresh()

    def show_history(self) -> None:
        """Every map you've trained on, best numbers per hour, and each run.
        Includes the stretch you're on now so it's there to compare."""
        if self.history_win and self.history_win.winfo_exists():
            self.history_win.destroy()
        th = self.th
        win = tk.Toplevel(self.root, bg=th["bg"])
        win.title("Phosphor Loot - training history")
        win.attributes("-topmost", True)
        self.history_win = win
        win.bind("<Escape>", lambda _e: win.destroy())
        txt = tk.Text(win, bg=th["bg"], fg=th["fg"], font=self.f_small, width=78, height=20, bd=0,
                      highlightthickness=0, wrap="none", cursor="arrow", padx=10, pady=8)
        bar = tk.Scrollbar(win, command=txt.yview)
        txt.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)
        for tag in ("dim", "mid", "warn"):
            txt.tag_configure(tag, foreground=th[tag])
        txt.tag_configure("link", foreground=th["fg"], underline=False)
        txt.tag_bind("link", "<Enter>", lambda _e: txt.configure(cursor="hand2"))
        txt.tag_bind("link", "<Leave>", lambda _e: txt.configure(cursor="arrow"))
        maps = history.load()
        now_rec = history.record(self.session, self.mark)
        if now_rec:                                    # the stretch in progress
            cur = next((m for m in maps if m.name == now_rec["map"]), None)
            run = history.Run(dict(now_rec, now=True), history.level_pct(
                now_rec["start"], now_rec["end"], history.shared.read(history.XP_FILE, since=now_rec["start"] - 120)))
            if cur:
                cur.runs.insert(0, run)
            else:
                maps.insert(0, history.MapSummary(now_rec["map"], [run]))
        state = {"open": maps[0].name if maps else None}

        def num(v):
            return "--" if v is None else fmt_int(v)

        def pct(v):
            return "--" if v is None else f"{v:.2f}%"

        def draw():
            txt.configure(state="normal")
            txt.delete("1.0", "end")
            if not maps:
                txt.insert("end", "No training saved yet.\n\n", "mid")
                txt.insert("end", "A run is saved when you change maps, start a new session or close the\n"
                                  "app, once you've fought for at least a minute. Phosphor XP, if it's\n"
                                  "running too, adds % of a level per hour.", "dim")
                txt.configure(state="disabled")
                return
            hdr = f"{'MAP':34}{'TIME':>8}{'KILLS/H':>9}{'EXP/H':>9}{'MESOS/H':>10}{'LV/H':>8}\n"
            txt.insert("end", hdr, "dim")
            for i, m in enumerate(maps):
                tag = f"map{i}"
                mark = "v " if state["open"] == m.name else "> "
                line = (f"{mark}{m.name[:32]:32}{fmt_dur(m.hours * 3600):>8}{num(m.per_hour('kills')):>9}"
                        f"{num(m.per_hour('exp')):>9}{num(m.per_hour('mesos')):>10}{pct(m.lv_per_hour):>8}\n")
                txt.insert("end", line, ("link", tag))
                txt.tag_bind(tag, "<Button-1>", lambda _e, n=m.name: toggle(n))
                if state["open"] != m.name:
                    continue
                for r in m.runs:
                    when = "now" if r.rec.get("now") else time.strftime("%b %d %H:%M", time.localtime(r.rec["start"]))
                    txt.insert("end", f"    {when:30}{fmt_dur(r.rec['active_sec']):>8}{num(r.per_hour('kills')):>9}"
                                      f"{num(r.per_hour('exp')):>9}{num(r.per_hour('mesos')):>10}"
                                      f"{pct(r.lv_per_hour):>8}\n", "mid")
                drops = m.drops_per_100()[:8]
                if drops:
                    txt.insert("end", "    drops per 100 kills: ", "dim")
                    txt.insert("end", ",  ".join(f"{k} {v:.1f}" for k, v in drops) + "\n", "dim")
                txt.insert("end", "\n")
            txt.insert("end", "\nClick a map to show its runs. LV/H needs Phosphor XP running at the same time.",
                       "dim")
            txt.configure(state="disabled")

        def toggle(name):
            state["open"] = None if state["open"] == name else name
            draw()

        draw()

    # ---------------------------------------------------------------- window
    def quit(self) -> None:
        if self._closing:
            return
        self._closing = True
        if self.dialog:
            self.dialog.close()
        if self.root.winfo_viewable():
            self.cfg["x"], self.cfg["y"] = self.root.winfo_rootx(), self.root.winfo_rooty()
        self.cfg.save()
        self.monsters.save()
        self.items_book.save()
        history.save(self.session, self.mark)
        self.reader.stop()
        self.hotkeys.stop()
        self.root.destroy()

    def _drag_start(self, e) -> None:
        self._dx, self._dy = e.x, e.y
        self._press_at = (e.x_root, e.y_root)

    def _drag_move(self, e) -> None:
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def _drag_end(self, e) -> None:
        start, self._press_at = self._press_at, None
        if start and abs(e.x_root - start[0]) < 4 and abs(e.y_root - start[1]) < 4:
            for (x0, y0, x1, y1), action in self.hits:       # a click, not a drag
                if x0 - 3 <= e.x <= x1 + 3 and y0 - 2 <= e.y <= y1 + 2:
                    # wait out a possible double-click (which switches the view)
                    self._click_job = self.root.after(DOUBLE_MS, lambda a=action: self._run_click(a))
                    return
        if self.root.winfo_viewable():
            self.cfg["x"], self.cfg["y"] = self.root.winfo_rootx(), self.root.winfo_rooty()
        self.cfg.save()

    # ---------------------------------------------------------------- hiding rows
    def hide_row(self, kind: str, label: str) -> None:
        """Hide a monster or drop from the lists, everywhere and for good
        (until shown again). It still counts in the totals and the history."""
        key = f"hidden_{kind}"
        if label not in self.cfg[key]:
            self.set_cfg(key, self.cfg[key] + [label])
        self._render()

    def show_row(self, kind: str, label: str) -> None:
        key = f"hidden_{kind}"
        self.set_cfg(key, [x for x in self.cfg[key] if x != label])
        self._render()

    def show_all_rows(self) -> None:
        self.set_cfg("hidden_monsters", [])
        self.set_cfg("hidden_items", [])
        self._render()

    def _run_click(self, action) -> None:
        self._click_job = None
        action()

    def _menu(self, e) -> None:
        th = self.th
        mk = lambda parent: tk.Menu(parent, tearoff=0, bg=th["bg"], fg=th["fg"],  # noqa: E731
                                    activebackground=th["glow"], activeforeground=th["fg"], font=self.f_small)
        m = mk(self.root)
        hk = self.cfg["hotkeys"]
        row = next(((kind, label) for y0, y1, kind, label in self.row_hits if y0 <= e.y < y1), None)
        if row and not self.cfg.get("compact"):
            kind, label = row
            m.add_command(label=f'Hide "{self._fit(label, 260, self.f_small)}"',
                          command=lambda: self.hide_row(kind, label))
            m.add_separator()
        m.add_command(label=("Resume" if self.session.paused else "Pause") + f"    [{hk['pause']}]",
                      command=self.toggle_pause)
        m.add_command(label="New session", command=self.new_session)
        m.add_command(label=("Expand" if self.cfg.get("compact") else "Compact view")
                      + f"    [{hk.get('compact', '')}]  (or double-click)", command=self.toggle_compact)
        idl = mk(m)
        iv = tk.IntVar(value=int(self.cfg.get("idle_pause_sec", 10)))
        for secs, lbl in ((0, "Off (always count)"), (10, "After 10 s"), (30, "After 30 s"), (60, "After 1 min")):
            idl.add_radiobutton(label=lbl, value=secs, variable=iv,
                                command=lambda v=secs: self.set_cfg("idle_pause_sec", v))
        m.add_cascade(label="Stop the clock when no EXP", menu=idl)
        m.add_command(label="Training history...", command=self.show_history)
        m.add_command(label="Set map name...", command=self.ask_map)
        vm = tk.BooleanVar(value=bool(self.cfg.get("auto_map", True)))
        m.add_checkbutton(label="Read map name from the minimap", variable=vm,
                          command=lambda: self.set_cfg("auto_map", not self.cfg.get("auto_map", True)))
        hidden = [("monsters", x) for x in self.cfg.get("hidden_monsters", [])] + \
                 [("items", x) for x in self.cfg.get("hidden_items", [])]
        hm = mk(m)
        for kind, label in hidden:
            hm.add_command(label=f"Show {label}", command=lambda k=kind, lb=label: self.show_row(k, lb))
        if hidden:
            hm.add_separator()
            hm.add_command(label="Show all", command=self.show_all_rows)
        else:
            hm.add_command(label="Right-click a monster or drop to hide it", state="disabled")
        m.add_cascade(label=f"Hidden rows ({len(hidden)})", menu=hm)
        m.add_separator()
        n = len(self.reader.tracker.unreadable)
        m.add_command(label=f"Teach the reader ({n})...", command=self.show_teach,
                      state="normal" if n else "disabled")
        m.add_command(label="What it sees...", command=self.show_debug)
        m.add_command(label="Record messages for 60 s (for Talus)", command=self.start_recording)
        m.add_command(label="Open data folder", command=self.open_data)
        m.add_separator()
        v2 = tk.BooleanVar(value=self.cfg["click_through"])
        m.add_checkbutton(label=f"Click-through    [{hk['clickthrough']}]", variable=v2,
                          command=lambda: self.set_cfg("click_through", not self.cfg["click_through"]))
        v3 = tk.BooleanVar(value=self.cfg["hide_from_capture"])
        m.add_checkbutton(label="Hide overlay from screen capture", variable=v3,
                          command=lambda: self.set_cfg("hide_from_capture", not self.cfg["hide_from_capture"]))
        sub = mk(m)
        ov = tk.DoubleVar(value=round(float(self.cfg["opacity"]), 2))
        for p in (0.5, 0.65, 0.8, 0.9, 0.99):
            sub.add_radiobutton(label=f"{int(round(p * 100))}%", value=p, variable=ov,
                                command=lambda p=p: self.set_cfg("opacity", p))
        m.add_cascade(label="Opacity", menu=sub)
        pal, tv = self._palette_menu(m)
        m.add_cascade(label="Color palette", menu=pal)
        m.add_separator()
        if self.update_rel:
            m.add_command(label=f"Install update {self.update_rel.tag}...", command=self.offer_update)
        m.add_command(label="Check for updates", command=lambda: self.check_updates(manual=True))
        av = tk.BooleanVar(value=bool(self.cfg.get("auto_update", True)))
        m.add_checkbutton(label="Check for updates automatically", variable=av,
                          command=lambda: self.set_cfg("auto_update", not self.cfg.get("auto_update", True)))
        m.add_command(label=f"{APP_NAME} {self._version_label()} (beta)", state="disabled")
        m.add_separator()
        m.add_command(label="Exit", command=self.quit)
        self._menu_vars = (v2, v3, ov, tv, av, vm)
        x, y = self._menu_pos(m, e.x_root, e.y_root)
        self._menu_open = True
        winapi.foreground(self.root.winfo_id())
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()
            self.root.after(300, lambda: setattr(self, "_menu_open", False))

    def _palette_menu(self, parent):
        th = self.th
        sub3 = tk.Menu(parent, tearoff=0, bg=th["bg"], fg=th["fg"], activebackground=th["glow"],
                       activeforeground=th["fg"], font=self.f_small)
        tv = tk.StringVar(value=self.cfg["theme"])
        self._swatches = []
        group = None
        for key, name, grp, col in themes.PALETTES:
            if grp != group:
                group = grp
                sub3.add_command(label=f"-- {grp.upper()} --", state="disabled", font=self.f_small)
            sw = self._swatch(col)
            self._swatches.append(sw)
            # each entry is drawn in its own palette, so the list previews itself
            sub3.add_radiobutton(label=f" {name}  ", image=sw, compound="left", value=key, variable=tv,
                                 font=self.f_mid, background=col["bg"], foreground=col["fg"],
                                 activebackground=col["glow"], activeforeground=col["fg"],
                                 selectcolor=col["fg"],
                                 command=lambda k=key: self.set_cfg("theme", k))
        return sub3, tv

    def _swatch(self, col: dict) -> ImageTk.PhotoImage:
        """Small chip: palette background with its text colours as bars."""
        h = max(12, self.f_mid.metrics("linespace") - 6)
        w = h * 3
        im = Image.new("RGB", (w, h), col["bg"])
        px = im.load()
        bars = (col["fg"], col["mid"], col["warn"])
        bw = (w - 4 * 3) // 3
        for i, c in enumerate(bars):
            rgb = tuple(int(c[j:j + 2], 16) for j in (1, 3, 5))
            x0 = 3 + i * (bw + 3)
            for x in range(x0, x0 + bw):
                for y in range(3, h - 3):
                    px[x, y] = rgb
        edge = tuple(int(col["dim"][j:j + 2], 16) for j in (1, 3, 5))
        for x in range(w):
            px[x, 0] = px[x, h - 1] = edge
        for y in range(h):
            px[0, y] = px[w - 1, y] = edge
        return ImageTk.PhotoImage(im, master=self.root)

    def _menu_pos(self, m, cx: int, cy: int) -> tuple[int, int]:
        m.update_idletasks()
        mw, mh = m.winfo_reqwidth(), m.winfo_reqheight()
        ox, oy = self.root.winfo_rootx(), self.root.winfo_rooty()
        ow, oh = self.root.winfo_width(), self.root.winfo_height()
        left, top, right, bottom = winapi.work_area(self.root.winfo_id()) or (
            0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        if ox + ow + 4 + mw <= right:
            x = ox + ow + 4
        elif ox - 4 - mw >= left:
            x = ox - 4 - mw
        else:
            x = min(max(cx, left), right - mw)
            return int(x), int(oy + oh + 4 if oy + oh + 4 + mh <= bottom else max(top, oy - 4 - mh))
        return int(x), int(max(top, min(max(cy - 10, top), bottom - mh)))

    # ---------------------------------------------------------------- updates
    @staticmethod
    def _version_label() -> str:
        return f"v{VERSION}" if updater.parse_version(VERSION) else "(from source)"

    def _report_last_update(self) -> None:
        try:
            result = updater.take_result()
        except OSError:
            return
        if result == "ok":
            self.flash(f"UPDATED TO {self._version_label().upper()}", 6)
        elif result == "fail":
            self.flash("UPDATE FAILED - OLD VERSION KEPT", 8)

    # ---------------------------------------------------------------- updates
    # At launch, before anything is tracked, a newer release is downloaded and
    # installed straight away (the app restarts into it). Once tracking has
    # started it never installs by itself: later checks only show a notice, so
    # a session is never cut short by an update.
    def _startup_update(self) -> None:
        where = updater.app_dir()
        if not (self.cfg.get("auto_update", True) and updater.parse_version(VERSION) and where
                and updater.location_problem(where) is None):
            self._begin_tracking()
            return
        self.update_busy = "CHECKING FOR UPDATES..."
        self.root.after(STARTUP_UPDATE_SEC * 1000, self._startup_timeout)
        stage = updater.staging_dir()

        def work():
            try:
                rel = updater.latest_release()
                mine = updater.parse_version(VERSION)
                if not rel or not updater.is_newer(rel.version, mine):
                    self.upd_q.put(("startup", None, f"up to date ({VERSION})"))
                    return
                if not rel.asset_url:
                    self.upd_q.put(("startup", rel, f"{rel.tag} has no {updater.ASSET} yet"))
                    return
                stage.mkdir(parents=True, exist_ok=True)
                z = updater.download(rel, stage / updater.ASSET, progress=lambda f: self.upd_q.put(("progress", f)))
                self.upd_q.put(("startup_ready", updater.extract(z, stage / "new"), rel))
            except Exception as e:
                self.upd_q.put(("startup", None, f"failed: {e}"))
        threading.Thread(target=work, daemon=True, name="loot-startup-update").start()

    def _startup_timeout(self) -> None:
        if self._starting:
            self._log_update(f"startup update gave up after {STARTUP_UPDATE_SEC}s")
            self._begin_tracking()

    def _begin_tracking(self) -> None:
        """Start reading the game (once), then keep an eye out for updates."""
        if not self._starting or self._closing:
            return
        self._starting = False
        self.update_busy = None
        self.reader.start()
        self.root.after(UPDATE_CHECK_MS, self._auto_check)

    def _log_update(self, msg: str) -> None:
        self.reader.log("update: " + msg)

    def _auto_check(self) -> None:
        if self._closing:
            return
        self.root.after(UPDATE_CHECK_MS, self._auto_check)
        if self.cfg.get("auto_update", True) and updater.parse_version(VERSION) and not self.update_busy \
                and not self.update_rel:
            self.check_updates(manual=False)

    def check_updates(self, manual: bool) -> None:
        if manual:
            self.flash("CHECKING FOR UPDATES...", 10)

        def work():
            try:
                self.upd_q.put(("checked", updater.latest_release(), manual, None))
            except Exception as e:
                self.upd_q.put(("checked", None, manual, str(e) or "UPDATE CHECK FAILED"))
        threading.Thread(target=work, daemon=True, name="loot-update-check").start()

    def _drain_updates(self) -> None:
        while True:
            try:
                msg = self.upd_q.get_nowait()
            except queue.Empty:
                return
            kind = msg[0]
            if kind == "startup":
                _k, rel, note = msg
                self._log_update("startup check: " + note)
                if rel:
                    self.update_rel = rel              # still building: offer it later
                self._begin_tracking()
            elif kind == "startup_ready":
                _k, new, rel = msg
                if self._starting:
                    self._log_update(f"installing {rel.tag} at startup")
                    self._install(new, rel)
                    if self._closing:
                        return
                    self._begin_tracking()             # install failed: carry on with this version
                else:                                  # too slow: tracking already began
                    self.update_rel = rel
            elif kind == "checked":
                _k, rel, manual, err = msg
                mine = updater.parse_version(VERSION)
                if not manual:
                    self._log_update("check: " + (err or (rel.tag if rel else "no release")))
                if err:
                    if manual:
                        self.flash(err.upper()[:60], 5)
                elif rel and mine and updater.is_newer(rel.version, mine):
                    self.update_rel = rel
                    if manual:
                        self.status_until = 0
                        self.offer_update()
                elif manual:
                    if not mine:
                        self.flash(f"LATEST IS {rel.tag} - GIT PULL" if rel else "NO RELEASES YET", 6)
                    else:
                        self.flash(f"UP TO DATE ({self._version_label().upper()})", 4)
            elif kind == "progress":
                self.update_busy = f"DOWNLOADING {int(msg[1] * 100)}%"
            elif kind == "ready":
                self._install(msg[1], msg[2])
                if self._closing:
                    return
            elif kind == "failed":
                self.update_busy = None
                if self._starting:
                    self._log_update("startup update failed: " + str(msg[1]))
                    self._begin_tracking()
                self.flash(f"UPDATE FAILED: {msg[1]}"[:60], 8)

    def _dialog(self, title: str, body: str, buttons) -> None:
        if self.dialog:
            self.dialog.close()
        self.dialog = Dialog(self, title, body, buttons)

    def offer_update(self) -> None:
        rel = self.update_rel
        if rel is None or self.update_busy:
            return
        open_page = lambda: webbrowser.open(rel.page_url)  # noqa: E731
        where = updater.app_dir()
        if where is None:
            self._dialog("UPDATE AVAILABLE", f"{rel.tag} is out. You're running {APP_NAME} from source: "
                         "update with `git pull` (or download the zip).", [("DOWNLOAD PAGE", open_page), ("OK", None)])
            return
        problem = updater.location_problem(where)
        if problem:
            self._dialog("CAN'T UPDATE HERE", problem, [("DOWNLOAD MANUALLY", open_page), ("OK", None)])
            return
        if not rel.asset_url:
            self._dialog("UPDATE AVAILABLE", f"{rel.tag} is out but has no {updater.ASSET} yet. "
                         "It may still be building - try again in a few minutes.",
                         [("DOWNLOAD PAGE", open_page), ("OK", None)])
            return
        self._dialog(f"UPDATE {rel.tag} AVAILABLE",
                     f"You have {self._version_label()}. {APP_NAME} will download the update, close, "
                     "swap in the new files and reopen.\n\nYour monster names, item names, taught "
                     "letters and log are saved separately and are kept.",
                     [("INSTALL", self._start_download), ("WHAT'S NEW", open_page), ("LATER", None)])

    def _start_download(self) -> None:
        rel = self.update_rel
        if rel is None or self.update_busy:
            return
        self.update_busy = "DOWNLOADING 0%"
        stage = updater.staging_dir()

        def work():
            try:
                stage.mkdir(parents=True, exist_ok=True)
                z = updater.download(rel, stage / updater.ASSET, progress=lambda f: self.upd_q.put(("progress", f)))
                self.upd_q.put(("progress", 1.0))
                self.upd_q.put(("ready", updater.extract(z, stage / "new"), rel))
            except updater.UpdateError as e:
                self.upd_q.put(("failed", str(e)))
            except Exception as e:
                self.upd_q.put(("failed", type(e).__name__.upper()))
        threading.Thread(target=work, daemon=True, name="loot-update-download").start()

    def _install(self, new, rel) -> None:
        self.update_busy = "INSTALLING..."
        try:
            bat = updater.write_helper(updater.staging_dir(), updater.app_dir(), new, rel.tag, os.getpid())
            updater.launch_helper(bat)
        except Exception as e:
            self.update_busy = None
            msg = str(e) if isinstance(e, updater.UpdateError) else type(e).__name__.upper()
            self.flash(f"UPDATE FAILED: {msg}"[:60], 8)
            return
        self.quit()

    def run(self) -> None:
        self.root.after(200, self._startup_update)
        self.root.mainloop()


class Dialog:
    def __init__(self, app: Overlay, title: str, body: str, buttons) -> None:
        self.app = app
        th = app.th
        self.win = w = tk.Toplevel(app.root, bg=th["dim"], padx=1, pady=1)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        inner = tk.Frame(w, bg=th["bg"], padx=12, pady=10, highlightthickness=1, highlightbackground=th["glow"])
        inner.pack(fill="both", expand=True)
        width = max(280, app.f_mid.measure("M") * 34)
        tk.Label(inner, text=title, bg=th["bg"], fg=th["warn"], font=app.f_mid, anchor="w").pack(fill="x")
        tk.Label(inner, text=body, bg=th["bg"], fg=th["fg"], font=app.f_small, anchor="w",
                 justify="left", wraplength=width).pack(fill="x", pady=(6, 10))
        row = tk.Frame(inner, bg=th["bg"])
        row.pack(fill="x")
        for label, action in buttons:
            b = tk.Label(row, text=f"[ {label} ]", bg=th["bg"], fg=th["mid"], font=app.f_small, cursor="hand2")
            b.pack(side="left", padx=(0, 10))
            b.bind("<Enter>", lambda e, b=b: b.configure(fg=th["fg"], bg=th["glow"]))
            b.bind("<Leave>", lambda e, b=b: b.configure(fg=th["mid"], bg=th["bg"]))
            b.bind("<Button-1>", lambda e, a=action: self._click(a))
        w.bind("<Escape>", lambda e: self.close())
        w.update_idletasks()
        root = app.root
        dw, dh = w.winfo_reqwidth(), w.winfo_reqheight()
        ox, oy, ow = root.winfo_rootx(), root.winfo_rooty(), root.winfo_width()
        left, top, right, bottom = winapi.work_area(root.winfo_id()) or (
            0, 0, root.winfo_screenwidth(), root.winfo_screenheight())
        x = ox + ow + 6 if ox + ow + 6 + dw <= right else max(left, ox - 6 - dw)
        w.geometry(f"+{int(x)}+{int(min(max(oy, top), bottom - dh))}")

    def _click(self, action) -> None:
        self.close()
        if action:
            action()

    def close(self) -> None:
        if self.win.winfo_exists():
            self.win.destroy()
        if self.app.dialog is self:
            self.app.dialog = None
