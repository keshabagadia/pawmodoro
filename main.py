#!/usr/bin/env python3
"""Fat Cat Focus — Pomodoro timer with a fat cat companion."""

import os, sys, json, time
import threading
import queue
import urllib.request
import tkinter as tk
from tkinter import ttk, messagebox
import cv2
import numpy as np
from PIL import Image, ImageTk

CORNER_URL = "https://zokuzoku.github.io/assets/neko2.webm"

# When frozen by PyInstaller, videos are in sys._MEIPASS (read-only bundle).
# Config lives next to the exe so it persists across runs.
if getattr(sys, "frozen", False):
    ASSETS_DIR = sys._MEIPASS
    DATA_DIR   = os.path.dirname(sys.executable)
else:
    ASSETS_DIR = os.path.dirname(os.path.abspath(__file__))
    DATA_DIR   = ASSETS_DIR

CORNER_VIDEO = os.path.join(ASSETS_DIR, "neko2.webm")
WALK_VIDEO   = os.path.join(ASSETS_DIR, "neko1.webm")
CONFIG_FILE  = os.path.join(DATA_DIR,   "config.json")

DEFAULTS = {
    "focus_min": 25,
    "short_break_min": 5,
    "long_break_min": 15,
    "sessions_per_cycle": 4,
}

PINK   = "#FF69B4"
LPINK  = "#FFB6C1"
BG     = "#FFF0F5"
TEXT   = "#4A4A4A"
WHITE  = "#FFFFFF"
TRANSP        = "#000001"   # OS transparent key — near-black, not pure black
WALK_OUT_SECS = 3           # seconds before break ends to start walk-away


# ── Helpers ───────────────────────────────────────────────────────────────────

def video_aspect(path: str) -> float:
    cap = cv2.VideoCapture(path)
    w   = cap.get(cv2.CAP_PROP_FRAME_WIDTH)
    h   = cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
    cap.release()
    return w / h if h > 0 else 1.0


def apply_alpha(frame: np.ndarray) -> np.ndarray:
    """Replace near-pure-black decoder background with TRANSP key."""
    rgb   = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    black = np.all(rgb < 8, axis=2)   # only pixels the decoder zeroed out
    rgb[black] = (0, 0, 1)
    return rgb


# ── Video loop ────────────────────────────────────────────────────────────────

class VideoLoop:
    """Decodes frames on a background thread; renders on the main thread."""

    def __init__(self, root: tk.Misc, label: tk.Label, loop: bool = True, on_end=None, flip: bool = False):
        self._root    = root
        self._label   = label
        self._loop    = loop
        self._on_end  = on_end
        self._flip    = flip
        self._cap     = None
        self._job     = None
        self._w = self._h = 1
        self._running = False
        self._queue   = queue.Queue(maxsize=2)
        self._thread  = None

    def start(self, path: str, w: int, h: int):
        self.stop()
        self._w, self._h = max(1, w), max(1, h)
        self._cap     = cv2.VideoCapture(path)
        fps           = self._cap.get(cv2.CAP_PROP_FPS)
        self._delay   = max(16, int(1000 / fps)) if fps > 0 else 33
        self._running = True
        self._thread  = threading.Thread(target=self._decode_loop, daemon=True)
        self._thread.start()
        self._tick()

    def resize(self, w: int, h: int):
        self._w, self._h = max(1, w), max(1, h)

    def stop(self):
        self._running = False
        if self._job:
            try: self._root.after_cancel(self._job)
            except Exception: pass
            self._job = None
        if self._thread:
            self._thread.join(timeout=0.3)
            self._thread = None
        if self._cap:
            self._cap.release()
            self._cap = None
        while not self._queue.empty():
            try: self._queue.get_nowait()
            except queue.Empty: pass

    def _decode_loop(self):
        """Background: decode + resize + alpha, push numpy arrays to queue."""
        frame_sec = self._delay / 1000.0
        while self._running:
            t0  = time.time()
            cap = self._cap
            if cap is None:
                break
            ok, frame = cap.read()
            if not self._running:
                break
            if not ok:
                if self._loop:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    ok, frame = cap.read()
                else:
                    # Entry video finished — fire callback on main thread
                    if self._on_end:
                        self._root.after(0, self._on_end)
                    break
            if ok:
                if self._flip:
                    frame = cv2.flip(frame, 1)
                w, h  = self._w, self._h
                small = cv2.resize(frame, (w, h), interpolation=cv2.INTER_LINEAR)
                rgb   = apply_alpha(small)
                try:
                    self._queue.put_nowait(rgb)
                except queue.Full:
                    pass
            elapsed = time.time() - t0
            remaining = frame_sec - elapsed
            if remaining > 0:
                time.sleep(remaining)

    def _tick(self):
        """Main thread: pull latest frame from queue and paint it."""
        if not self._running:
            return
        try:
            rgb = self._queue.get_nowait()
            img = ImageTk.PhotoImage(Image.fromarray(rgb))
            self._label.configure(image=img)
            self._label.image = img
        except queue.Empty:
            pass
        self._job = self._root.after(self._delay, self._tick)


# ── App ───────────────────────────────────────────────────────────────────────

class FatCatFocus:

    CORNER_BASE = 120
    CORNER_MAX  = 200

    def __init__(self):
        self._cfg      = self._load_cfg()
        self._state    = "idle"
        self._secs     = 0
        self._sessions = 0
        self._paused   = False
        self._job             = None
        self._walk_job        = None
        self._walkout_job     = None
        self._walkout_started = False
        self._corner_x        = None
        self._corner_y = None

        self.root = tk.Tk()
        self.root.withdraw()

        self._ensure_videos()

        # Cache aspect ratios — avoids reopening the files repeatedly
        self._corner_ar = video_aspect(CORNER_VIDEO)
        self._walk_ar   = video_aspect(WALK_VIDEO)

        self._build_panel()
        self._build_corner()

    # ── Config ────────────────────────────────────────────────────────────────

    def _load_cfg(self):
        if os.path.exists(CONFIG_FILE):
            try:
                return {**DEFAULTS, **json.load(open(CONFIG_FILE))}
            except Exception:
                pass
        return dict(DEFAULTS)

    def _save_cfg(self):
        json.dump(self._cfg, open(CONFIG_FILE, "w"), indent=2)

    # ── Video setup ───────────────────────────────────────────────────────────

    def _ensure_videos(self):
        if getattr(sys, "frozen", False):
            return  # videos are bundled inside the exe
        if not os.path.exists(CORNER_VIDEO):
            self._download(CORNER_VIDEO, CORNER_URL)
        if not os.path.exists(WALK_VIDEO):
            messagebox.showerror(
                "Missing video",
                "neko1.webm not found.\n\n"
                "Copy it from your Brave extension:\n"
                r"C:\Users\<you>\AppData\Local\BraveSoftware\Brave-Browser\User Data"
                r"\Default\Extensions\elbikiflgfhjdjmficnigpeegjbhdidh\1.1.6_0\assets\neko1.webm"
                f"\n\nPaste it into:\n{BASE_DIR}"
            )
            raise SystemExit(1)

    def _download(self, dest: str, url: str):
        splash = tk.Toplevel(self.root)
        splash.title("Fat Cat Focus")
        splash.geometry("320x110")
        splash.resizable(False, False)
        splash.configure(bg=BG)
        splash.update()
        tk.Label(splash, text="Summoning the cat…  🐱",
                 font=("Segoe UI", 12, "bold"), bg=BG, fg=PINK).pack(pady=(18, 6))
        bar = ttk.Progressbar(splash, length=260, mode="determinate")
        bar.pack()
        splash.update()

        def _cb(n, bs, total):
            if total > 0:
                bar["value"] = min(100, n * bs * 100 / total)
                splash.update()

        urllib.request.urlretrieve(url, dest, _cb)
        splash.destroy()

    # ── Control panel ─────────────────────────────────────────────────────────

    def _build_panel(self):
        self.root.deiconify()
        self.root.title("Fat Cat Focus")
        self.root.geometry("270x340")
        self.root.resizable(False, False)
        self.root.configure(bg=BG)
        self.root.attributes("-topmost", True)

        tk.Label(self.root, text="🐱", font=("Segoe UI", 36), bg=BG).pack(pady=(12, 2))

        self._state_lbl = tk.Label(self.root, text="Ready to focus  🐾",
                                   font=("Segoe UI", 10, "bold"), bg=BG, fg=PINK)
        self._state_lbl.pack()

        self._timer_lbl = tk.Label(self.root, text="25:00",
                                   font=("Segoe UI", 40, "bold"), bg=BG, fg=TEXT)
        self._timer_lbl.pack()

        self._sess_lbl = tk.Label(self.root, text="Session 0 / 4",
                                  font=("Segoe UI", 9), bg=BG, fg=TEXT)
        self._sess_lbl.pack()

        row = tk.Frame(self.root, bg=BG)
        row.pack(pady=10)

        self._start_btn = tk.Button(
            row, text="Start", width=10,
            font=("Segoe UI", 10, "bold"),
            bg=PINK, fg=WHITE, activebackground="#e05aa0",
            relief="flat", cursor="hand2",
            command=self._on_start,
        )
        self._start_btn.pack(side="left", padx=4)

        tk.Button(
            row, text="Reset", width=8,
            font=("Segoe UI", 10), bg=LPINK, fg=TEXT,
            activebackground="#f0a0b0",
            relief="flat", cursor="hand2",
            command=self._on_reset,
        ).pack(side="left", padx=4)

        tk.Button(
            self.root, text="⚙  Settings",
            font=("Segoe UI", 9), bg=BG, fg=TEXT,
            activebackground=LPINK,
            relief="flat", cursor="hand2",
            command=self._open_settings,
        ).pack(pady=(0, 10))

        self.root.protocol("WM_DELETE_WINDOW", self._quit)
        self._refresh_display()

    # ── Corner widget ─────────────────────────────────────────────────────────

    def _corner_wh(self, h: int):
        return int(h * self._corner_ar), h

    def _build_corner(self):
        self._csize = self.CORNER_BASE
        w, h = self._corner_wh(self._csize)

        self._corner = tk.Toplevel(self.root)
        self._corner.overrideredirect(True)
        self._corner.attributes("-topmost", True)
        self._corner.configure(bg=TRANSP)
        self._corner.attributes("-transparentcolor", TRANSP)

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self._corner.geometry(f"{w}x{h}+{sw - w - 24}+{sh - h - 56}")

        self._corner_lbl = tk.Label(self._corner, bg=TRANSP, bd=0, highlightthickness=0)
        self._corner_lbl.pack()
        self._corner_vid = VideoLoop(self.root, self._corner_lbl)
        self._corner_vid.start(CORNER_VIDEO, w, h)

        self._corner_lbl.bind("<ButtonPress-1>",   self._cat_press)
        self._corner_lbl.bind("<B1-Motion>",      self._cat_drag)
        self._corner_lbl.bind("<ButtonRelease-1>", self._cat_release)

    def _set_corner_size(self, h: int):
        if h == self._csize:
            return
        self._csize = h
        w, h = self._corner_wh(h)
        self._corner_vid.resize(w, h)
        self._corner.geometry(f"{w}x{h}")  # resize only, don't reposition

    def _cat_press(self, e):
        self._press_x   = e.x_root
        self._press_y   = e.y_root
        self._dragging  = False

    def _cat_drag(self, e):
        if abs(e.x_root - self._press_x) > 3 or abs(e.y_root - self._press_y) > 3:
            self._dragging = True
        if self._dragging:
            cx = self._corner.winfo_x() + (e.x_root - self._press_x)
            cy = self._corner.winfo_y() + (e.y_root - self._press_y)
            self._corner_x = cx
            self._corner_y = cy
            self._corner.geometry(f"+{cx}+{cy}")
            self._press_x = e.x_root
            self._press_y = e.y_root

    def _cat_release(self, e):
        if not self._dragging:
            self._toggle_panel()

    def _toggle_panel(self):
        cx, cy = self._corner.winfo_x(), self._corner.winfo_y()
        if self.root.state() == "withdrawn":
            self.root.deiconify()
            self.root.lift()
        else:
            self.root.withdraw()
        # Restore position — withdraw/deiconify can snap child Toplevels
        self.root.after(20, lambda: self._corner.geometry(f"+{cx}+{cy}"))

    # ── Break overlay ─────────────────────────────────────────────────────────

    def _show_overlay(self):
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()

        self._overlay = tk.Toplevel(self.root)
        self._overlay.attributes("-fullscreen", True)
        self._overlay.attributes("-topmost", True)
        self._overlay.overrideredirect(True)
        self._overlay.configure(bg=TRANSP)
        self._overlay.attributes("-transparentcolor", TRANSP)

        # Timer pill (top-left area, matching extension's countdown position)
        pill = tk.Frame(self._overlay, bg=PINK, padx=24, pady=16)
        pill.place(relx=0.23, rely=0.04, anchor="n")
        msg = "Long break 🐱" if self._state == "long_break" else "Take a break! 🐱"
        tk.Label(pill, text=msg, font=("Segoe UI", 10), bg=PINK, fg=WHITE).pack()
        self._ov_timer = tk.Label(pill, text="", font=("Segoe UI", 36, "bold"), bg=PINK, fg=WHITE)
        self._ov_timer.pack()

        # Skip button (top-right)
        tk.Button(
            self._overlay, text="Skip →", font=("Segoe UI", 10),
            bg=LPINK, fg=TEXT, activebackground="#f0a0b0",
            relief="flat", cursor="hand2",
            command=self._skip_break,
        ).place(relx=1.0, rely=0.02, anchor="ne", x=-16)

        # Cat at full screen height, width auto from aspect ratio
        cat_h = sh
        cat_w = int(cat_h * self._walk_ar)
        self._ov_lbl = tk.Label(self._overlay, bg=TRANSP, bd=0, highlightthickness=0)
        # Start off-screen right, slide to center
        self._ov_center_x = (sw - cat_w) // 2
        self._ov_lbl.place(x=sw, y=0)  # off-screen right
        self._ov_vid = VideoLoop(self.root, self._ov_lbl,
                                 loop=False, on_end=self._on_entry_end)
        self._ov_vid.start(WALK_VIDEO, cat_w, cat_h)

        self._corner.withdraw()

        # Slide-in animation (3 seconds, matches CSS slide-in duration)
        self._slide_sw    = sw
        self._slide_from  = sw
        self._slide_to    = self._ov_center_x
        self._slide_start = time.time()
        self._animate_slide()

    def _animate_slide(self):
        if not hasattr(self, "_overlay") or not self._overlay.winfo_exists():
            return
        elapsed = time.time() - self._slide_start
        t = min(1.0, elapsed / 3.0)
        t = t * t * (3 - 2 * t)  # smoothstep
        x = int(self._slide_from + t * (self._slide_to - self._slide_from))
        self._ov_lbl.place(x=x)
        if t < 1.0:
            self._walk_job = self.root.after(16, self._animate_slide)

    def _on_entry_end(self):
        """Entry video (neko1) finished — swap to looping sleep video (neko2)."""
        if not hasattr(self, "_overlay") or not self._overlay.winfo_exists():
            return
        sh    = self.root.winfo_screenheight()
        sw    = self.root.winfo_screenwidth()
        cat_h = sh
        cat_w = int(cat_h * self._corner_ar)   # neko2 aspect ratio
        cx    = (sw - cat_w) // 2

        self._ov_vid.stop()
        self._ov_vid = VideoLoop(self.root, self._ov_lbl, loop=True)
        self._ov_vid.start(CORNER_VIDEO, cat_w, cat_h)
        self._ov_lbl.place(x=cx, y=0)

    def _start_walk_out(self):
        if not hasattr(self, "_overlay") or not self._overlay.winfo_exists():
            return
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        cat_h = sh
        cat_w = int(cat_h * self._walk_ar)
        center_x = (sw - cat_w) // 2

        # Swap to flipped neko1 (walks away to the right)
        self._ov_vid.stop()
        self._ov_vid = VideoLoop(self.root, self._ov_lbl, loop=True, flip=True)
        self._ov_vid.start(WALK_VIDEO, cat_w, cat_h)
        self._ov_lbl.place(x=center_x, y=0)

        # Slide off-screen to the right over WALK_OUT_SECS
        self._walkout_from    = center_x
        self._walkout_to      = sw
        self._walkout_sw      = sw
        self._walkout_start_t = time.time()
        self._animate_walk_out()

    def _animate_walk_out(self):
        if not hasattr(self, "_overlay") or not self._overlay.winfo_exists():
            return
        elapsed = time.time() - self._walkout_start_t
        t = min(1.0, elapsed / WALK_OUT_SECS)
        t = t * t * (3 - 2 * t)
        x = int(self._walkout_from + t * (self._walkout_to - self._walkout_from))
        self._ov_lbl.place(x=x)
        if t < 1.0:
            self._walkout_job = self.root.after(16, self._animate_walk_out)

    def _hide_overlay(self):
        if self._walkout_job:
            try: self.root.after_cancel(self._walkout_job)
            except Exception: pass
            self._walkout_job = None
        if self._walk_job:
            try: self.root.after_cancel(self._walk_job)
            except Exception: pass
            self._walk_job = None
        if hasattr(self, "_ov_vid"):
            self._ov_vid.stop()
        if hasattr(self, "_overlay") and self._overlay.winfo_exists():
            self._overlay.destroy()
        self._corner.deiconify()  # bring corner cat back

    def _skip_break(self):
        if self._job:
            self.root.after_cancel(self._job)
        self._hide_overlay()
        self._enter_focus()

    # ── Timer state machine ───────────────────────────────────────────────────

    def _on_start(self):
        if self._state == "idle":
            self._enter_focus()
        elif self._state == "focus":
            if self._paused:
                self._paused = False
                self._start_btn.config(text="Pause")
                self._tick()
            else:
                self._paused = True
                self._start_btn.config(text="Resume")
                if self._job:
                    self.root.after_cancel(self._job)

    def _on_reset(self):
        if self._job:
            self.root.after_cancel(self._job)
        self._hide_overlay()
        self._state    = "idle"
        self._paused   = False
        self._secs     = 0
        self._sessions = 0
        self._start_btn.config(text="Start", state="normal")
        self._state_lbl.config(text="Ready to focus  🐾")
        self._set_corner_size(self.CORNER_BASE)
        self._refresh_display()

    def _enter_focus(self):
        self._state  = "focus"
        self._paused = False
        self._secs   = self._cfg["focus_min"] * 60
        self._start_btn.config(text="Pause", state="normal")
        self._state_lbl.config(text="Focusing…  🐾")
        self._tick()

    def _enter_break(self):
        long        = self._sessions % self._cfg["sessions_per_cycle"] == 0
        self._state = "long_break" if long else "break"
        mins        = self._cfg["long_break_min"] if long else self._cfg["short_break_min"]
        self._secs  = mins * 60
        self._start_btn.config(text="—", state="disabled")
        self._state_lbl.config(text="Break time  🌸")
        self._set_corner_size(self.CORNER_BASE)
        self._walkout_started = False
        self._show_overlay()
        self._tick()

    def _tick(self):
        if self._paused:
            return
        if self._secs <= 0:
            self._on_phase_end()
            return
        self._secs -= 1
        self._refresh_display()

        # Trigger walk-away animation near break end
        if self._state in ("break", "long_break") and self._secs == WALK_OUT_SECS and not self._walkout_started:
            self._walkout_started = True
            self._start_walk_out()

        # Grow corner cat gently in the last 2 minutes of focus
        if self._state == "focus" and self._secs <= 120:
            t    = (120 - self._secs) / 120
            size = int(self.CORNER_BASE + t * (self.CORNER_MAX - self.CORNER_BASE))
            self._set_corner_size(size)

        self._job = self.root.after(1000, self._tick)

    def _on_phase_end(self):
        if self._state == "focus":
            self._sessions += 1
            self._enter_break()
        else:
            self._hide_overlay()
            self._enter_focus()

    # ── Display ───────────────────────────────────────────────────────────────

    def _refresh_display(self):
        secs = self._secs if self._secs else self._cfg["focus_min"] * 60
        m, s = divmod(secs, 60)
        txt  = f"{m:02d}:{s:02d}"
        self._timer_lbl.config(text=txt)
        if hasattr(self, "_ov_timer") and self._ov_timer.winfo_exists():
            self._ov_timer.config(text=txt)
        cycle = self._cfg["sessions_per_cycle"]
        pos   = self._sessions % cycle or (cycle if self._sessions else 0)
        self._sess_lbl.config(text=f"Session {pos} / {cycle}")

    # ── Settings ──────────────────────────────────────────────────────────────

    def _open_settings(self):
        w = tk.Toplevel(self.root)
        w.title("Settings")
        w.geometry("270x220")
        w.resizable(False, False)
        w.configure(bg=BG)
        w.attributes("-topmost", True)

        fields = [
            ("Focus (min)",                "focus_min"),
            ("Short break (min)",          "short_break_min"),
            ("Long break (min)",           "long_break_min"),
            ("Sessions before long break", "sessions_per_cycle"),
        ]
        vars_ = {}
        for i, (lbl, key) in enumerate(fields):
            tk.Label(w, text=lbl, bg=BG, fg=TEXT,
                     font=("Segoe UI", 9), anchor="w").grid(
                row=i, column=0, sticky="w", padx=16, pady=6)
            v = tk.IntVar(value=self._cfg[key])
            vars_[key] = v
            tk.Spinbox(w, from_=1, to=180, textvariable=v, width=5,
                       font=("Segoe UI", 9)).grid(row=i, column=1, padx=12, pady=6)

        def _save():
            for k, v in vars_.items():
                self._cfg[k] = v.get()
            self._save_cfg()
            if self._state == "idle":
                self._secs = 0
                self._refresh_display()
            w.destroy()

        tk.Button(w, text="Save", command=_save, width=10,
                  font=("Segoe UI", 10, "bold"),
                  bg=PINK, fg=WHITE, activebackground="#e05aa0",
                  relief="flat", cursor="hand2").grid(
            row=len(fields), column=0, columnspan=2, pady=14)

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def _quit(self):
        self._corner_vid.stop()
        if hasattr(self, "_ov_vid"):
            self._ov_vid.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    FatCatFocus().run()
