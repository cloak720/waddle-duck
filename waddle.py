"""
Waddle - a little desktop duck that walks along the bottom of your screen
and reminds you to drink water and take breaks.

Right-click the duck for options. Drag it around. Click it to say hi.
"""

import ctypes
import json
import math
import os
import random
import sys
import threading
import time
import tkinter as tk
from datetime import date

APP_NAME = "Waddle"
KEY = "#ff00fe"          # transparent colour key
W, H = 290, 250          # overlay window size
TICK_MS = 30

YELLOW = "#ffd93b"
YELLOW_DARK = "#d9a400"
WING = "#f7c91e"
ORANGE = "#ff8c1a"
ORANGE_DARK = "#c9620a"
INK = "#2b2b2b"
WATER = "#3fa9f5"

CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".waddle_duck.json")
DEFAULTS = {
    "water_minutes": 30,
    "break_minutes": 60,
    "snooze_minutes": 5,
    "daily_goal": 8,
    "sound": True,
    "water_count": 0,
    "water_day": "",
}
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    if cfg["water_day"] != date.today().isoformat():
        cfg["water_day"] = date.today().isoformat()
        cfg["water_count"] = 0
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except OSError:
        pass


def work_area(root):
    """Screen area excluding the taskbar."""
    try:
        class RECT(ctypes.Structure):
            _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long),
                        ("r", ctypes.c_long), ("b", ctypes.c_long)]
        r = RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0):
            return r.l, r.t, r.r, r.b
    except Exception:
        pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight() - 40


def already_running():
    try:
        ctypes.windll.kernel32.CreateMutexW(None, False, "WaddleDuckSingleInstance")
        return ctypes.windll.kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return False


def launch_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = sys.executable
    return f'"{pyw}" "{os.path.abspath(__file__)}"'


def startup_enabled():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except Exception:
        return False


def set_startup(enabled):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if enabled:
                winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, launch_command())
            else:
                try:
                    winreg.DeleteValue(k, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


def quack():
    def _play():
        try:
            import winsound
            winsound.Beep(760, 70)
            winsound.Beep(560, 120)
        except Exception:
            pass
    threading.Thread(target=_play, daemon=True).start()


# --------------------------------------------------------------------------- #
# the duck
# --------------------------------------------------------------------------- #
class Duck:
    def __init__(self):
        self.cfg = load_config()
        save_config(self.cfg)

        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=KEY)
        try:
            self.root.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass

        self.c = tk.Canvas(self.root, width=W, height=H, bg=KEY, highlightthickness=0)
        self.c.pack()

        self.wl, self.wt, self.wr, self.wb = work_area(self.root)
        self.ground = self.wb - H
        self.x = float(random.randint(self.wl, max(self.wl, self.wr - W)))
        self.y = float(self.ground)
        self.vy = 0.0
        self.dir = 1
        self.target = None
        self.idle_until = time.time() + 1.5
        self.phase = 0.0
        self.walking = False
        self.flap = 0
        self.blink_until = 0.0
        self.next_blink = time.time() + 3
        self.next_topmost = 0.0

        self.dragging = False
        self.drag_off = (0, 0)
        self.press_pos = (0, 0)
        self.moved = False

        self.reminder = None          # "water" | "break" | None
        self.queue = []
        self.toast = None             # (text, until)
        self.next_hop = 0.0
        self.paused = False
        now = time.time()
        self.next_water = now + self.cfg["water_minutes"] * 60
        self.next_break = now + self.cfg["break_minutes"] * 60

        self.build_menu()
        self.bind_events()
        self.say("Quack! I'll keep you hydrated.", 3.5)
        self.place()
        self.tick()

    # ---------------- events ----------------
    def bind_events(self):
        c = self.c
        c.tag_bind("duck", "<ButtonPress-1>", self.on_press)
        c.tag_bind("duck", "<B1-Motion>", self.on_drag)
        c.tag_bind("duck", "<ButtonRelease-1>", self.on_release)
        c.tag_bind("duck", "<Button-3>", self.popup_menu)
        c.tag_bind("bubble", "<Button-3>", self.popup_menu)
        c.tag_bind("btn_done", "<Button-1>", lambda e: self.done())
        c.tag_bind("btn_snooze", "<Button-1>", lambda e: self.snooze())
        for tag in ("btn_done", "btn_snooze", "duck"):
            c.tag_bind(tag, "<Enter>", lambda e: c.config(cursor="hand2"))
            c.tag_bind(tag, "<Leave>", lambda e: c.config(cursor=""))

    def on_press(self, e):
        self.dragging = True
        self.moved = False
        self.press_pos = (e.x_root, e.y_root)
        self.drag_off = (e.x_root - self.x, e.y_root - self.y)

    def on_drag(self, e):
        if abs(e.x_root - self.press_pos[0]) + abs(e.y_root - self.press_pos[1]) > 4:
            self.moved = True
        if self.moved:
            self.x = e.x_root - self.drag_off[0]
            self.y = min(e.y_root - self.drag_off[1], self.ground)
            self.vy = 0
            self.flap = 6

    def on_release(self, e):
        self.dragging = False
        self.target = None
        self.idle_until = time.time() + 2
        if not self.moved:
            self.poke()

    def poke(self):
        if self.on_ground():
            self.vy = -7
        self.flap = 12
        if self.cfg["sound"]:
            quack()
        if self.reminder is None:
            mins = max(0, int((self.next_water - time.time()) / 60))
            self.say(f"Water today: {self.cfg['water_count']}/{self.cfg['daily_goal']}  "
                     f"· next in {mins} min", 3)

    # ---------------- menu ----------------
    def build_menu(self):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="status", state="disabled")
        m.add_separator()
        m.add_command(label="Remind me to drink now", command=lambda: self.trigger("water"))
        m.add_command(label="Remind me to take a break now", command=lambda: self.trigger("break"))
        m.add_command(label="I just drank water (+1)", command=self.log_water)
        m.add_separator()

        self.water_var = tk.IntVar(value=self.cfg["water_minutes"])
        wm = tk.Menu(m, tearoff=0)
        for v in (1, 15, 20, 30, 45, 60, 90):
            wm.add_radiobutton(label=f"{v} min", value=v, variable=self.water_var,
                               command=self.apply_intervals)
        m.add_cascade(label="Water reminder every", menu=wm)

        self.break_var = tk.IntVar(value=self.cfg["break_minutes"])
        bm = tk.Menu(m, tearoff=0)
        for v in (1, 25, 30, 45, 50, 60, 90, 120):
            bm.add_radiobutton(label=f"{v} min", value=v, variable=self.break_var,
                               command=self.apply_intervals)
        m.add_cascade(label="Break reminder every", menu=bm)

        self.goal_var = tk.IntVar(value=self.cfg["daily_goal"])
        gm = tk.Menu(m, tearoff=0)
        for v in (4, 6, 8, 10, 12):
            gm.add_radiobutton(label=f"{v} glasses", value=v, variable=self.goal_var,
                               command=self.apply_goal)
        m.add_cascade(label="Daily water goal", menu=gm)
        m.add_separator()

        self.pause_var = tk.BooleanVar(value=False)
        m.add_checkbutton(label="Pause reminders", variable=self.pause_var,
                          command=self.toggle_pause)
        self.sound_var = tk.BooleanVar(value=self.cfg["sound"])
        m.add_checkbutton(label="Quack sound", variable=self.sound_var,
                          command=self.toggle_sound)
        self.startup_var = tk.BooleanVar(value=startup_enabled())
        m.add_checkbutton(label="Start with Windows", variable=self.startup_var,
                          command=lambda: set_startup(self.startup_var.get()))
        m.add_separator()
        m.add_command(label="Quit Waddle", command=self.root.destroy)
        self.menu = m

    def popup_menu(self, e):
        now = time.time()
        if self.paused:
            status = "Reminders paused"
        else:
            w = max(0, int((self.next_water - now) / 60))
            b = max(0, int((self.next_break - now) / 60))
            status = (f"Water {self.cfg['water_count']}/{self.cfg['daily_goal']}  ·  "
                      f"drink in {w}m  ·  break in {b}m")
        self.menu.entryconfig(0, label=status)
        try:
            self.menu.tk_popup(e.x_root, e.y_root)
        finally:
            self.menu.grab_release()

    def apply_intervals(self):
        now = time.time()
        self.cfg["water_minutes"] = self.water_var.get()
        self.cfg["break_minutes"] = self.break_var.get()
        self.next_water = now + self.cfg["water_minutes"] * 60
        self.next_break = now + self.cfg["break_minutes"] * 60
        save_config(self.cfg)
        self.say("Got it! New schedule saved.", 2.5)

    def apply_goal(self):
        self.cfg["daily_goal"] = self.goal_var.get()
        save_config(self.cfg)

    def toggle_pause(self):
        self.paused = self.pause_var.get()
        if self.paused:
            self.queue.clear()
            self.reminder = None
            self.say("Okay, I'll be quiet.", 2.5)
        else:
            now = time.time()
            self.next_water = now + self.cfg["water_minutes"] * 60
            self.next_break = now + self.cfg["break_minutes"] * 60
            self.say("I'm back on duty!", 2.5)

    def toggle_sound(self):
        self.cfg["sound"] = self.sound_var.get()
        save_config(self.cfg)

    # ---------------- reminders ----------------
    def check_day(self):
        today = date.today().isoformat()
        if self.cfg["water_day"] != today:
            self.cfg["water_day"] = today
            self.cfg["water_count"] = 0
            save_config(self.cfg)

    def log_water(self):
        self.check_day()
        self.cfg["water_count"] += 1
        save_config(self.cfg)
        self.next_water = time.time() + self.cfg["water_minutes"] * 60
        n, g = self.cfg["water_count"], self.cfg["daily_goal"]
        self.say("Goal reached! Great job!" if n == g else f"Nice! {n}/{g} glasses today", 3)
        self.flap = 18

    def trigger(self, kind):
        if self.reminder != kind and kind not in self.queue:
            self.queue.append(kind)

    def start_reminder(self, kind):
        self.reminder = kind
        self.toast = None
        self.target = None
        self.vy = -9
        self.flap = 24
        self.next_hop = time.time() + 8
        if self.cfg["sound"]:
            quack()

    def done(self):
        kind, self.reminder = self.reminder, None
        if kind == "water":
            self.log_water()
        elif kind == "break":
            self.next_break = time.time() + self.cfg["break_minutes"] * 60
            self.say("Welcome back! Feeling fresh?", 3)
            self.flap = 18
        self.idle_until = time.time() + 2

    def snooze(self):
        kind, self.reminder = self.reminder, None
        later = time.time() + self.cfg["snooze_minutes"] * 60
        if kind == "water":
            self.next_water = later
        elif kind == "break":
            self.next_break = later
        self.say(f"Okay, asking again in {self.cfg['snooze_minutes']} min.", 2.5)
        self.idle_until = time.time() + 2

    def say(self, text, seconds):
        self.toast = (text, time.time() + seconds)

    # ---------------- simulation ----------------
    def on_ground(self):
        return self.y >= self.ground and self.vy == 0

    def tick(self):
        now = time.time()

        # reminders due?
        if not self.paused:
            if now >= self.next_water:
                self.trigger("water")
            if now >= self.next_break:
                self.trigger("break")
        if self.reminder is None and self.queue and not self.dragging:
            self.start_reminder(self.queue.pop(0))

        # physics
        if not self.dragging:
            if self.y < self.ground or self.vy != 0:
                self.vy += 0.8
                self.y += self.vy
                if self.y >= self.ground:
                    self.y = self.ground
                    self.vy = 0

        # wandering
        self.walking = False
        if not self.dragging and self.reminder is None and self.on_ground() and now >= self.idle_until:
            lo, hi = self.wl, self.wr - W
            if self.target is None:
                self.target = random.uniform(lo, hi)
            dx = self.target - self.x
            if abs(dx) < 2:
                self.target = None
                self.idle_until = now + random.uniform(2, 8)
            else:
                self.dir = 1 if dx > 0 else -1
                self.x += self.dir * min(1.6, abs(dx))
                self.walking = True
                self.phase += 0.32

        # attention hops while a reminder is open
        if self.reminder and now >= self.next_hop and self.on_ground():
            self.vy = -6
            self.flap = 12
            self.next_hop = now + 8

        # blinking
        if now >= self.next_blink:
            self.blink_until = now + 0.14
            self.next_blink = now + random.uniform(2.5, 6)

        if self.flap > 0:
            self.flap -= 1
        if self.toast and now > self.toast[1]:
            self.toast = None

        if now >= self.next_topmost:      # stay above other windows
            self.root.attributes("-topmost", True)
            self.next_topmost = now + 5

        self.x = max(self.wl - W / 2 + 40, min(self.x, self.wr - W / 2 - 40))
        self.place()
        self.draw()
        self.root.after(TICK_MS, self.tick)

    def place(self):
        self.root.geometry(f"{W}x{H}+{int(self.x)}+{int(self.y)}")

    # ---------------- drawing ----------------
    def draw(self):
        self.c.delete("all")
        if self.reminder:
            self.draw_reminder()
        elif self.toast:
            self.draw_toast(self.toast[0])
        self.draw_duck()

    def rrect(self, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
               x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return self.c.create_polygon(pts, smooth=True, **kw)

    def bubble(self, x1, y1, x2, y2):
        c = self.c
        tip_x = W / 2 + self.dir * 22
        self.rrect(x1, y1, x2, y2, 18, fill="white", outline=INK, width=2, tags="bubble")
        c.create_polygon(W / 2 - 12, y2 - 1, W / 2 + 12, y2 - 1, tip_x, y2 + 22,
                         fill="white", outline="", tags="bubble")
        c.create_line(W / 2 - 12, y2, tip_x, y2 + 22, fill=INK, width=2)
        c.create_line(W / 2 + 12, y2, tip_x, y2 + 22, fill=INK, width=2)

    def draw_toast(self, text):
        self.bubble(14, 62, W - 14, 118)
        self.c.create_text(W / 2, 90, text=text, width=W - 50, justify="center",
                           font=("Segoe UI", 10, "bold"), fill=INK, tags="bubble")

    def draw_reminder(self):
        c = self.c
        self.bubble(8, 4, W - 8, 128)
        if self.reminder == "water":
            title = "Quack! Water time"
            body = (f"Grab a glass of water.\n"
                    f"Today: {self.cfg['water_count']}/{self.cfg['daily_goal']} glasses")
            # water drop icon
            ix, iy = 30, 28
            c.create_polygon(ix, iy - 11, ix + 8, iy + 2, ix, iy + 9, ix - 8, iy + 2,
                             smooth=True, fill=WATER, outline="#1b7fc4", width=2)
            done_label = "Drank it!"
        else:
            title = "Quack! Break time"
            body = "Stand up, stretch, and look at\nsomething far away for 20 seconds."
            ix, iy = 30, 28
            c.create_oval(ix - 9, iy - 9, ix + 9, iy + 9, fill="#fff4c2", outline=INK, width=2)
            c.create_line(ix, iy, ix, iy - 6, fill=INK, width=2)
            c.create_line(ix, iy, ix + 5, iy, fill=INK, width=2)
            done_label = "Done!"

        c.create_text(W / 2 + 8, 28, text=title, font=("Segoe UI", 13, "bold"), fill=INK)
        c.create_text(W / 2, 64, text=body, font=("Segoe UI", 9), fill="#444",
                      justify="center")

        def button(x1, label, tag, fill, outline):
            self.rrect(x1, 92, x1 + 112, 118, 12, fill=fill, outline=outline, width=2, tags=tag)
            c.create_text(x1 + 56, 105, text=label, font=("Segoe UI", 10, "bold"),
                          fill="white", tags=tag)

        button(24, done_label, "btn_done", "#2eb872", "#1f8a54")
        button(W - 24 - 112, "Snooze 5m", "btn_snooze", "#8a8fa3", "#6b6f80")

    def draw_duck(self):
        c = self.c
        d = self.dir
        cx = W / 2
        feet_y = H - 6
        bob = -abs(math.sin(self.phase)) * 3 if self.walking else 0
        if self.reminder:
            bob += math.sin(time.time() * 6) * 1.5
        by = feet_y - 14 + bob   # body base

        def P(dx, dy, base=None):
            return cx + d * dx, (by if base is None else base) + dy

        def oval(dx1, dy1, dx2, dy2, **kw):
            x1, y1 = P(dx1, dy1)
            x2, y2 = P(dx2, dy2)
            return c.create_oval(min(x1, x2), y1, max(x1, x2), y2, tags="duck", **kw)

        def poly(pts, **kw):
            flat = []
            for dx, dy in pts:
                flat.extend(P(dx, dy))
            return c.create_polygon(flat, tags="duck", **kw)

        # shadow
        c.create_oval(cx - 30, feet_y - 3, cx + 30, feet_y + 4, fill="#9a9a9a",
                      outline="", tags="duck")

        # legs & feet
        swing = math.sin(self.phase) * 6 if self.walking else 0
        airborne = self.y < self.ground - 2
        for lx, s in ((-10, swing), (6, -swing)):
            hx, hy = P(lx, -4)
            fx = cx + d * (lx + s)
            fy = feet_y - (6 if airborne else 0)
            c.create_line(hx, hy, fx, fy, fill=ORANGE_DARK, width=4, capstyle="round",
                          tags="duck")
            a, b = fx - d * 3, fx + d * 11
            c.create_oval(min(a, b), fy - 3, max(a, b), fy + 3, fill=ORANGE,
                          outline=ORANGE_DARK, tags="duck")

        # tail
        poly([(-30, -30), (-46, -44), (-28, -16)], fill=YELLOW, outline=YELLOW_DARK, width=2)
        # body
        oval(-36, -42, 26, 0, fill=YELLOW, outline=YELLOW_DARK, width=2)

        # wing (flaps when excited)
        if self.flap > 0 and (self.flap // 3) % 2 == 0:
            poly([(-18, -28), (6, -26), (-26, -54)], fill=WING, outline=YELLOW_DARK, width=2)
        else:
            oval(-22, -32, 8, -12, fill=WING, outline=YELLOW_DARK, width=2)

        # head
        hb = math.sin(self.phase * 0.5) * 1.5 if self.walking else 0
        oval(2, -74 + hb, 40, -36 + hb, fill=YELLOW, outline=YELLOW_DARK, width=2)
        # beak
        poly([(36, -57 + hb), (56, -52 + hb), (36, -46 + hb)],
             fill=ORANGE, outline=ORANGE_DARK, width=2)
        # cheek
        oval(16, -50 + hb, 26, -44 + hb, fill="#ffb3a7", outline="")
        # eye
        if time.time() < self.blink_until:
            x1, y1 = P(23, -60 + hb)
            x2, y2 = P(31, -60 + hb)
            c.create_line(x1, y1, x2, y2, fill=INK, width=2, tags="duck")
        else:
            oval(23, -65 + hb, 31, -56 + hb, fill=INK, outline="")
            oval(27, -64 + hb, 29, -61 + hb, fill="white", outline="")

        # tiny water glass when a water reminder is up
        if self.reminder == "water":
            gx, gy = P(-52, -36)
            c.create_rectangle(gx - 7, gy - 10, gx + 7, gy + 12, fill="#e6f6ff",
                               outline="#5aa7d6", width=2, tags="duck")
            c.create_rectangle(gx - 5, gy - 1, gx + 5, gy + 10, fill=WATER, outline="",
                               tags="duck")

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    if already_running():
        sys.exit(0)
    Duck().run()
