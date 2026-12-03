"""
Waddle - a cartoon desktop duck that zooms around the bottom of your screen
and reminds you to drink water and take breaks.

Click the duck for a trick. Grab it and throw it. Right-click for options.
"""

import collections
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

from PIL import Image, ImageDraw, ImageTk

APP_NAME = "Waddle"
KEY = "#ff00fe"          # transparent colour key
KEY_RGB = (255, 0, 254)
W, H = 250, 196          # overlay window size
FEET_Y = H - 3           # where the duck's feet touch the ground (canvas coords)
TICK_MS = 22

NAVY = (43, 58, 110)          # doodle line colour
BODY = (255, 255, 255)
BEAK = (247, 183, 51)
BEAK_DARK = (229, 146, 34)
FEET = (247, 192, 62)
BLUSH = (248, 168, 150)
EYE = NAVY
INK = "#2b3a6e"
MUTED = "#6c7699"
WATER = "#8ec5ff"
FONT = "Segoe UI"
FONT_SEMI = "Segoe UI Semibold"

PHRASES = ["Quack!", "Wheee!", "Quack quack!", "*waddle waddle*", "Zoom zoom!",
           "I'm a duck!", "Bread? Bread??", "Splish splash!", "Stay hydrated!", "Hehe"]
CONFETTI = ["#f6d776", "#7cc4ea", "#f2a7a0", "#a8d5ba", "#c9b6e4"]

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


def quack(times=1):
    def _play():
        try:
            import winsound
            for _ in range(times):
                winsound.Beep(820, 60)
                winsound.Beep(600, 110)
        except Exception:
            pass
    threading.Thread(target=_play, daemon=True).start()


# --------------------------------------------------------------------------- #
# cartoon duck sprite renderer (supersampled for smooth edges)
# --------------------------------------------------------------------------- #
SP = 160      # sprite size in pixels
SS = 4        # supersampling factor
GROUND_IN_SPRITE = 150   # feet line inside the sprite
DUCK_SCALE = 0.40        # final on-screen size (~taskbar height)
DSP = int(SP * DUCK_SCALE)


class DuckArt:
    def __init__(self):
        self.cache = {}

    def get(self, step, wing, eye, beak, d, squash, tilt):
        key = (step, wing, eye, beak, d, squash, tilt)
        img = self.cache.get(key)
        if img is None:
            if len(self.cache) > 900:
                self.cache.clear()
            img = ImageTk.PhotoImage(self.render(*key))
            self.cache[key] = img
        return img

    def icon(self):
        img = self.render(-1, 0, "open", False, 1, 1.0, 0, flatten=False)
        img = img.crop(img.getbbox())
        side = max(img.size) + 8
        sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        sq.alpha_composite(img, ((side - img.width) // 2, (side - img.height) // 2))
        return sq.resize((64, 64), Image.LANCZOS)

    def render(self, step, wing, eye, beak, d, squash, tilt, flatten=True):
        big = Image.new("RGBA", (SP * SS, SP * SS), (0, 0, 0, 0))
        dr = ImageDraw.Draw(big)
        ox, oy = 18, 24          # duck art origin inside sprite (feet line at y=126)

        def B(x1, y1, x2, y2):
            return [(x1 + ox) * SS, (y1 + oy) * SS, (x2 + ox) * SS, (y2 + oy) * SS]

        def pts(*p):
            return [((x + ox) * SS, (y + oy) * SS) for x, y in p]

        def ell(cx, cy, rx, ry, rot=0.0, g=0.0):
            r = math.radians(rot)
            out = []
            for i in range(64):
                t = i / 64 * math.tau
                x, y = (rx + g) * math.cos(t), (ry + g) * math.sin(t)
                out.append((cx + x * math.cos(r) - y * math.sin(r),
                            cy + x * math.sin(r) + y * math.cos(r)))
            return pts(*out)

        def blob(shapes, fill):
            """Draw ellipses as one shape with a single navy outline."""
            for col, grow in ((NAVY, g), (fill, 0)):
                for sh in shapes:
                    dr.polygon(ell(*sh, g=grow), fill=col)

        lw = int(4.2 * SS)        # thick doodle line (still crisp when shrunk)
        g = lw / SS

        def stroke(*p):
            dr.line(pts(*p), fill=NAVY, width=lw, joint="curve")
            for x, y in (p[0], p[-1]):
                dr.ellipse(B(x - g / 2, y - g / 2, x + g / 2, y + g / 2), fill=NAVY)

        # ---- stubby legs & feet (step: -1 standing, else 0..7 walk cycle) ----
        if step < 0:
            swing, la, lb = 0, 0, 0
        else:
            a = step / 8 * math.tau
            swing, la, lb = math.sin(a) * 9, max(0, math.sin(a)) * 7, max(0, -math.sin(a)) * 7
        for fx, lift in ((48 - swing, lb), (70 + swing, la)):
            stroke((fx, 108), (fx, 118 - lift))
            blob([(fx + 5, 122 - lift, 11, 5.5, 0)], FEET)

        # ---- chubby body + big head + tail, one outline ----
        blob([(60, 87, 47, 28, 0),        # round body
              (82, 64, 20, 22, 0),        # neck
              (82, 38, 31, 29, 0),        # big head
              (19, 74, 17, 8, 40)],       # tail flick
             BODY)

        # ---- hair tuft ----
        stroke((80, 10), (77, 0))
        stroke((86, 10), (90, 1))

        # ---- wing (own layer so it can flap) ----
        layer = Image.new("RGBA", big.size, (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        ld.polygon(ell(56, 88, 21, 11, 16, g), fill=NAVY)
        ld.polygon(ell(56, 88, 21, 11, 16), fill=BODY)
        ld.line(pts((38, 83), (31, 77)), fill=NAVY, width=lw)
        
        angle = {0: 0, 1: -24, 2: -46}[wing]
        if angle:
            layer = layer.rotate(angle, resample=Image.BICUBIC,
                                 center=((74 + ox) * SS, (90 + oy) * SS))
        big.alpha_composite(layer)

        # ---- cartoon bill: rounded, slightly upturned, with a smile ----
        if beak:   # open, quacking
            blob([(117, 52, 13, 6, 18)], BEAK_DARK)
            dr.polygon(ell(115, 47, 9, 4, 10), fill=(196, 74, 74))
            blob([(119, 40, 16, 7, -10)], BEAK)
        else:
            blob([(118, 46, 15, 7.5, -6)], BEAK)
            dr.arc(B(104, 38, 130, 50), 20, 150, fill=NAVY, width=int(lw * 0.8))   # smile

        # ---- blush ----
        dr.ellipse(B(76, 47, 92, 56), fill=BLUSH)

        # ---- eye ----
        ex, ey = 94, 32
        if eye in ("open", "wide"):
            r = 6.5 if eye == "wide" else 5.2
            dr.ellipse(B(ex - r, ey - r, ex + r, ey + r * 1.15), fill=EYE)
            dr.ellipse(B(ex - r * 0.1, ey - r * 0.7, ex + r * 0.6, ey - r * 0.05), fill="white")
        elif eye == "happy":
            dr.arc(B(ex - 7, ey - 3, ex + 7, ey + 9), 200, 340, fill=EYE, width=lw)
        elif eye in ("blink", "sleep"):
            dr.arc(B(ex - 7, ey - 8, ex + 7, ey + 4), 20, 160, fill=EYE, width=lw)
        elif eye == "dizzy":
            stroke((ex - 5, ey - 5), (ex + 5, ey + 5))
            stroke((ex - 5, ey + 5), (ex + 5, ey - 5))

        # ---- doodle motion marks when excited ----
        if eye in ("wide", "dizzy"):
            stroke((46, 26), (36, 20))
            stroke((52, 12), (45, 3))
            stroke((120, 14), (128, 6))

        img = big.resize((SP, SP), Image.LANCZOS)

        # squash & stretch, anchored at the feet
        if squash != 1.0:
            sy = squash
            sx = 1 + (1 - sy) * 0.8
            nw, nh = max(1, int(SP * sx)), max(1, int(SP * sy))
            scaled = img.resize((nw, nh), Image.BICUBIC)
            canvas = Image.new("RGBA", (SP, SP), (0, 0, 0, 0))
            px = (SP - nw) // 2
            py = int(GROUND_IN_SPRITE - (GROUND_IN_SPRITE * sy))
            cut_x, cut_y = max(0, -px), max(0, -py)
            canvas.alpha_composite(scaled.crop((cut_x, cut_y, nw - cut_x, nh)),
                                   (max(0, px), max(0, py)))
            img = canvas

        if tilt:
            img = img.rotate(tilt, resample=Image.BICUBIC, center=(SP / 2, GROUND_IN_SPRITE))
        if d < 0:
            img = img.transpose(Image.FLIP_LEFT_RIGHT)

        img = img.resize((DSP, DSP), Image.LANCZOS)
        if not flatten:
            return img

        # flatten onto the colour key with a hard alpha edge
        alpha = img.getchannel("A").point(lambda a: 255 if a > 120 else 0)
        out = Image.new("RGB", img.size, KEY_RGB)
        out.paste(img.convert("RGB"), mask=alpha)
        return out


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
        self.art = DuckArt()

        self.wl, self.wt, self.wr, self.wb = work_area(self.root)
        self.ground = self.wb - H
        self.x = float(self.wl - W)       # starts off-screen
        self.y = float(self.ground)
        self.vx = 0.0
        self.vy = 0.0
        self.dir = 1
        self.target = None
        self.phase = 0.0
        self.tick_n = 0
        self.action = "idle"
        self.action_until = time.time() + 1.0
        self.squash = 1.0
        self.tilt = 0.0
        self.flap = 0
        self.particles = []
        self.blink_until = 0.0
        self.next_blink = time.time() + 3
        self.beak_until = 0.0
        self.happy_until = 0.0
        self.dizzy_until = 0.0
        self.spin_until = 0.0
        self.next_topmost = 0.0

        self.dragging = False
        self.drag_off = (0, 0)
        self.press_pos = (0, 0)
        self.drag_hist = []
        self.moved = False

        self.reminder = None          # "water" | "break" | None
        self.queue = []
        self.toast = None             # (text, until)
        self.next_hop = 0.0
        self.paused = False
        self.mode = "hidden"            # hidden | entering | present | leaving
        self.leave_at = None
        self.visit = None
        self.goal_x = 0.0
        self.cmds = collections.deque()  # commands from the tray thread
        self.tray = None
        self.quitting = False
        self.next_title = 0.0
        now = time.time()
        self.next_water = now + self.cfg["water_minutes"] * 60
        self.next_break = now + self.cfg["break_minutes"] * 60

        self.build_menu()
        self.bind_events()
        self.root.withdraw()
        self.start_tray()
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
        self.drag_hist = [(e.x_root, e.y_root, time.time())]

    def on_drag(self, e):
        if abs(e.x_root - self.press_pos[0]) + abs(e.y_root - self.press_pos[1]) > 4:
            if not self.moved:
                self.pop_text(random.choice(["Wheee!", "Whoa!", "Put me down!", "Flying!"]))
                self.beak_until = time.time() + 0.6
            self.moved = True
        if self.moved:
            nx = e.x_root - self.drag_off[0]
            self.tilt = max(-25, min(25, (nx - self.x) * -2))
            self.x = nx
            self.y = min(e.y_root - self.drag_off[1], self.ground)
            self.vx = self.vy = 0
            self.flap = 6
            self.drag_hist.append((e.x_root, e.y_root, time.time()))
            self.drag_hist = self.drag_hist[-6:]

    def on_release(self, e):
        self.dragging = False
        self.target = None
        if not self.moved:
            self.poke()
            return
        # throw!
        now = time.time()
        recent = [h for h in self.drag_hist if now - h[2] < 0.12]
        if len(recent) >= 2:
            dt = max(0.01, recent[-1][2] - recent[0][2])
            k = TICK_MS / 1000 / dt
            self.vx = max(-22, min(22, (recent[-1][0] - recent[0][0]) * k))
            self.vy = max(-22, min(22, (recent[-1][1] - recent[0][1]) * k))
            if abs(self.vx) > 1:
                self.dir = 1 if self.vx > 0 else -1
        self.action, self.action_until = "idle", now + 1.5

    def poke(self):
        now = time.time()
        trick = random.choice(["flip", "hearts", "dance", "zoom"])
        if self.cfg["sound"]:
            quack()
        self.beak_until = now + 0.4
        if trick == "flip" and self.on_ground():
            self.vy = -13
            self.spin_until = now + 0.7
            self.pop_text("Backflip!")
        elif trick == "hearts":
            self.vy = -6 if self.on_ground() else self.vy
            for _ in range(5):
                self.emit("heart", text="♥", color="#f2a7a0")
            self.happy_until = now + 1.5
        elif trick == "dance":
            self.set_action("dance", 2.5)
        else:
            self.set_action("run", 1.6)
            self.pop_text("Zoom!")
        if self.reminder is None and trick != "flip":
            mins = max(0, int((self.next_water - now) / 60))
            self.say(f"Water today: {self.cfg['water_count']}/{self.cfg['daily_goal']}  "
                     f"· next in {mins} min", 2.5)

    # ---------------- menu ----------------
    def build_menu(self):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="status", state="disabled")
        m.add_separator()
        m.add_command(label="Remind me to drink now", command=lambda: self.trigger("water"))
        m.add_command(label="Remind me to take a break now", command=lambda: self.trigger("break"))
        m.add_command(label="I just drank water (+1)", command=self.log_water)
        m.add_command(label="Do a dance!", command=lambda: self.set_action("dance", 4))
        m.add_command(label="Go hide", command=lambda: self.snooze() if self.reminder else self.leave())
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
        m.add_command(label="Quit Waddle", command=self.quit)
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
            self.say("Okay, I'll be quiet.", 2)
            self.leave_at = time.time() + 2
        else:
            now = time.time()
            self.next_water = now + self.cfg["water_minutes"] * 60
            self.next_break = now + self.cfg["break_minutes"] * 60
            self.say("I'm back on duty!", 2)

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
        if self.mode == "hidden":
            return
        self.say("Daily goal reached. Nice work!" if n == g else f"Nice! {n} of {g} glasses today", 3)
        self.celebrate(drops=True, big=(n == g))
        self.leave_at = time.time() + 2

    def celebrate(self, drops=False, big=False):
        now = time.time()
        for _ in range(40 if big else 22):
            self.emit("confetti")
        if drops:
            for _ in range(10):
                self.emit("drop")
        self.happy_until = now + 2.5
        self.set_action("dance", 3 if big else 2)
        if self.on_ground():
            self.vy = -10
        self.spin_until = now + 0.5
        self.flap = 20

    def trigger(self, kind):
        if self.reminder != kind and kind not in self.queue:
            self.queue.append(kind)

    def start_reminder(self, kind):
        self.reminder = kind
        self.toast = None
        self.target = None
        self.vy = -11
        self.flap = 30
        self.next_hop = time.time() + 2.2
        self.pop_text("!")
        if self.cfg["sound"]:
            quack(2)

    def done(self):
        kind, self.reminder = self.reminder, None
        if kind == "water":
            self.log_water()
        elif kind == "break":
            self.next_break = time.time() + self.cfg["break_minutes"] * 60
            self.say("Welcome back! Feeling fresh?", 3)
            self.celebrate()
            self.leave_at = time.time() + 2

    def snooze(self):
        kind, self.reminder = self.reminder, None
        later = time.time() + self.cfg["snooze_minutes"] * 60
        if kind == "water":
            self.next_water = later
        elif kind == "break":
            self.next_break = later
        self.say(f"Okay, back in {self.cfg['snooze_minutes']} min.", 2)
        self.set_action("idle", 1)
        self.leave_at = time.time() + 1.2

    def say(self, text, seconds):
        self.toast = (text, time.time() + seconds)

    # ---------------- coming & going ----------------
    def enter(self, visit=None):
        """Run in from a screen edge."""
        from_left = random.random() < 0.5
        span = self.wr - self.wl - W
        self.x = float(self.wl - W + 30) if from_left else float(self.wr - 30)
        self.y, self.vx, self.vy = float(self.ground), 0.0, 0.0
        self.dir = 1 if from_left else -1
        self.goal_x = self.wl + span * random.uniform(0.25, 0.75)
        self.mode = "entering"
        self.leave_at = None
        self.visit = visit
        self.particles.clear()
        self.place()
        self.root.deiconify()
        self.root.attributes("-topmost", True)

    def leave(self):
        """Run off the nearest screen edge."""
        if self.mode in ("hidden", "leaving"):
            return
        self.reminder = None
        centre = self.x + W / 2
        to_left = (centre - self.wl) < (self.wr - centre)
        self.goal_x = float(self.wl - W + 20) if to_left else float(self.wr - 20)
        self.mode = "leaving"
        self.leave_at = None
        self.pop_text(random.choice(["Bye!", "See you soon", "Quack!"]))

    def hide(self):
        self.mode = "hidden"
        self.toast = None
        self.particles.clear()
        self.root.withdraw()

    def start_tray(self):
        try:
            import pystray
        except Exception:
            return

        def cmd(*c):
            return lambda icon, item: self.cmds.append(c)

        def every(key, values):
            return pystray.Menu(*[
                pystray.MenuItem(f"{v} min", cmd("set", key, v), radio=True,
                                 checked=lambda item, v=v: self.cfg[key] == v)
                for v in values])

        menu = pystray.Menu(
            pystray.MenuItem("Show Waddle", cmd("show"), default=True),
            pystray.MenuItem("Remind me to drink now", cmd("water")),
            pystray.MenuItem("Remind me to take a break now", cmd("break")),
            pystray.MenuItem("I just drank water (+1)", cmd("drank")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Water reminder every", every("water_minutes", (1, 15, 20, 30, 45, 60, 90))),
            pystray.MenuItem("Break reminder every", every("break_minutes", (1, 25, 30, 45, 50, 60, 90, 120))),
            pystray.MenuItem("Pause reminders", cmd("pause"), checked=lambda item: self.paused),
            pystray.MenuItem("Quack sound", cmd("sound"), checked=lambda item: self.cfg["sound"]),
            pystray.MenuItem("Start with Windows", cmd("startup"), checked=lambda item: startup_enabled()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", cmd("quit")),
        )
        self.tray = pystray.Icon("waddle", self.art.icon(), APP_NAME, menu)
        self.tray.run_detached()

    def handle_cmds(self):
        while self.cmds:
            c = self.cmds.popleft()
            name = c[0]
            if name == "show":
                if self.mode in ("hidden", "leaving"):
                    self.enter(visit=8)
                    self.say(f"Water today: {self.cfg['water_count']} of {self.cfg['daily_goal']}", 3)
            elif name in ("water", "break"):
                self.trigger(name)
            elif name == "drank":
                self.log_water()
            elif name == "set":
                (self.water_var if c[1] == "water_minutes" else self.break_var).set(c[2])
                self.apply_intervals()
            elif name == "pause":
                self.pause_var.set(not self.paused)
                self.toggle_pause()
            elif name == "sound":
                self.sound_var.set(not self.cfg["sound"])
                self.toggle_sound()
            elif name == "startup":
                on = not startup_enabled()
                set_startup(on)
                self.startup_var.set(on)
            elif name == "quit":
                self.quit()
                return

    def update_tray_title(self, now):
        if not self.tray or now < self.next_title:
            return
        self.next_title = now + 20
        if self.paused:
            title = "Waddle \u00b7 paused"
        else:
            w = max(0, int((self.next_water - now) / 60))
            b = max(0, int((self.next_break - now) / 60))
            title = (f"Waddle \u00b7 {self.cfg['water_count']}/{self.cfg['daily_goal']} glasses\n"
                     f"Water in {w} min \u00b7 break in {b} min")
        try:
            self.tray.title = title
        except Exception:
            pass

    def quit(self):
        self.quitting = True
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()

    # ---------------- particles ----------------
    def head_pos(self):
        return self.x + W / 2 + self.dir * 10, self.y + FEET_Y - 50

    def emit(self, kind, text="", color=None, size=12):
        hx, hy = self.head_pos()
        fx, fy = self.x + W / 2 - self.dir * 16, self.y + FEET_Y - 2
        r = random.uniform
        if kind == "dust":
            p = dict(x=fx + r(-6, 6), y=fy - r(0, 6), vx=-self.dir * r(0.3, 1.8), vy=-r(0.2, 1.0),
                     g=0.0, life=24, size=r(4, 8), color="#dfe4f5")
        elif kind == "confetti":
            p = dict(x=hx, y=hy, vx=r(-5, 5), vy=r(-10, -4), g=0.35, life=80, size=r(3, 5),
                     color=random.choice(CONFETTI))
        elif kind == "drop":
            p = dict(x=hx, y=hy, vx=r(-3.5, 3.5), vy=r(-8, -3), g=0.4, life=60, size=r(3, 5),
                     color=WATER)
        elif kind == "note":
            p = dict(x=hx, y=hy, vx=r(-1.5, 1.5), vy=-r(1.2, 2), g=0.0, life=45, size=r(11, 14),
                     text=random.choice(["♪", "♫"]), color=random.choice(CONFETTI))
        elif kind == "z":
            p = dict(x=hx + self.dir * 10, y=hy, vx=self.dir * 0.6, vy=-0.8, g=0.0, life=70,
                     size=9, text="z", color="#2b3a6e", grow=True)
        elif kind == "heart":
            p = dict(x=hx + r(-15, 15), y=hy, vx=r(-1.5, 1.5), vy=-r(1.5, 3), g=0.02, life=50,
                     size=r(11, 15), text=text, color=color)
        else:  # popup text
            p = dict(x=hx, y=hy - 25, vx=r(-0.3, 0.3), vy=-1.0, g=0.015, life=60, size=size,
                     text=text, color=color or "white")
        p["kind"] = kind
        p["max"] = p["life"]
        self.particles.append(p)

    def pop_text(self, text, color=None, size=14):
        self.emit("text", text=text, color=color or random.choice(["#ffd93b", "white", "#7fe3ff"]),
                  size=size)

    def update_particles(self):
        alive = []
        for p in self.particles:
            p["x"] += p["vx"]
            p["y"] += p["vy"]
            p["vy"] += p["g"]
            p["life"] -= 1
            if p["kind"] == "note":
                p["vx"] = math.sin(p["life"] * 0.3) * 1.2
            if p["life"] > 0:
                alive.append(p)
        self.particles = alive[-150:]

    def draw_particles(self, back):
        c = self.c
        for p in self.particles:
            if (p["kind"] == "dust") != back:
                continue
            x, y = p["x"] - self.x, p["y"] - self.y
            t = p["life"] / p["max"]
            k = p["kind"]
            if k == "dust":
                s = p["size"] * (1.8 - t)
                c.create_oval(x - s, y - s, x + s, y + s, fill=p["color"], outline="")
            elif k == "confetti":
                s = p["size"]
                if (p["life"] // 4) % 2:
                    c.create_rectangle(x - s, y - s / 2, x + s, y + s / 2, fill=p["color"], outline="")
                else:
                    c.create_rectangle(x - s / 2, y - s, x + s / 2, y + s, fill=p["color"], outline="")
            elif k == "drop":
                s = p["size"]
                c.create_polygon(x, y - s * 1.8, x + s, y, x, y + s, x - s, y, smooth=True,
                                 fill=p["color"], outline="")
            else:
                size = int(p["size"] + (1 - t) * 6) if p.get("grow") else int(p["size"])
                if k == "text":
                    t_id = c.create_text(x, y, text=p["text"], font=(FONT_SEMI, 9), fill=INK)
                    x1, y1, x2, y2 = c.bbox(t_id)
                    pill = self.rrect(x1 - 8, y1 - 3, x2 + 8, y2 + 3, 9, fill="white", outline=INK, width=1.5)
                    c.tag_lower(pill, t_id)
                else:
                    c.create_text(x, y, text=p["text"], font=(FONT, size), fill=p["color"])

    def on_ground(self):
        return self.y >= self.ground and self.vy == 0

    def set_action(self, action, seconds):
        self.action = action
        self.action_until = time.time() + seconds
        self.target = None

    def pick_action(self):
        options = {"walk": 30, "run": 22, "hops": 14, "dance": 10, "spin": 7, "idle": 10,
                   "sleep": 4, "moonwalk": 5}
        a = random.choices(list(options), list(options.values()))[0]
        dur = {"walk": (3, 6), "run": (1.2, 2.5), "hops": (1.5, 3), "dance": (2.5, 4),
               "spin": (0.6, 1.0), "idle": (0.8, 2), "sleep": (5, 9), "moonwalk": (2, 3)}[a]
        self.set_action(a, random.uniform(*dur))
        if a == "run":
            self.pop_text(random.choice(["Zoom!", "Nyoom!", "Gotta go fast!"]))
        elif a == "spin":
            self.pop_text("Wheee!")
        elif a == "moonwalk":
            self.pop_text("Hee-hee!", "#b46bff")
        elif random.random() < 0.2:
            self.pop_text(random.choice(PHRASES))
            self.beak_until = time.time() + 0.4

    def behave(self, now):
        a = self.action
        lo, hi = self.wl, self.wr - W
        if a in ("walk", "run", "moonwalk"):
            spd = {"walk": 3.4, "run": 8.0, "moonwalk": 2.6}[a]
            if self.target is None:
                self.target = random.uniform(lo, hi)
            dx = self.target - self.x
            if abs(dx) <= spd:
                self.target = None
                if a == "run":
                    self.action_until = now
                return
            step = 1 if dx > 0 else -1
            self.dir = -step if a == "moonwalk" else step
            self.x += step * spd
            self.phase += {"walk": 0.42, "run": 0.95, "moonwalk": 0.35}[a]
            self.walking = True
            if a == "run" and self.tick_n % 3 == 0:
                self.emit("dust")
                self.flap = max(self.flap, 3)
        elif a == "hops":
            if self.x < lo + 20:
                self.dir = 1
            elif self.x > hi - 20:
                self.dir = -1
            self.vy = -random.uniform(7, 11)
            self.vx = self.dir * random.uniform(2.5, 4.5)
            self.flap = 8
        elif a == "dance":
            self.walking = True
            self.phase += 0.5
            if self.tick_n % 12 == 0:
                self.dir *= -1
            if self.tick_n % 24 == 0:
                self.vy = -6
            if self.tick_n % 10 == 0:
                self.emit("note")
            self.flap = max(self.flap, 2)
        elif a == "spin":
            if self.tick_n % 3 == 0:
                self.dir *= -1
        elif a == "sleep":
            if self.tick_n % 35 == 0:
                self.emit("z")
        elif a == "idle":
            if random.random() < 0.01:
                self.dir *= -1   # look around

    # ---------------- simulation ----------------
    def tick(self):
        now = time.time()
        self.tick_n += 1
        self.walking = False
        self.handle_cmds()
        if self.quitting:
            return
        self.update_tray_title(now)

        # reminders due?
        if not self.paused:
            if now >= self.next_water:
                self.trigger("water")
            if now >= self.next_break:
                self.trigger("break")

        if self.mode == "hidden":
            if self.queue:
                self.enter()
            self.root.after(300, self.tick)
            return
        if self.mode == "leaving" and self.queue:      # changed our mind
            self.mode = "present"
        if (self.mode == "present" and self.reminder is None and self.queue
                and not self.dragging):
            self.start_reminder(self.queue.pop(0))

        # physics
        if not self.dragging:
            if self.y < self.ground or self.vy < 0:
                self.vy += 0.9
                self.y += self.vy
                self.vx *= 0.995
                if self.y < self.wt:
                    self.y, self.vy = self.wt, abs(self.vy) * 0.3
                if self.y >= self.ground:
                    impact = self.vy
                    self.y, self.vy = self.ground, 0
                    if impact > 5:
                        self.squash = max(0.55, 1 - impact * 0.025)
                        for _ in range(3 if impact < 12 else 8):
                            self.emit("dust")
                    if impact > 16:
                        self.vy = -impact * 0.4          # bounce!
                        self.dizzy_until = now + 1.6
                        self.pop_text(random.choice(["Ow!", "Boing!", "@_@"]))
                        if self.cfg["sound"]:
                            quack()
                # stretch while flying up
                target = 1.12 if self.vy < -4 else 1.0
                self.squash += (target - self.squash) * 0.3
            else:
                self.squash += (1 - self.squash) * 0.22
                if abs(self.vx) > 0.2:                   # sliding
                    if abs(self.vx) > 3 and self.tick_n % 2 == 0:
                        self.emit("dust")
                    self.vx *= 0.86
                else:
                    self.vx = 0
            self.x += self.vx

            lo, hi = self.wl - W / 2 + 30, self.wr - W / 2 - 30
            if self.mode != "present":
                pass
            elif self.x < lo:
                self.x, self.vx, self.dir = lo, abs(self.vx) * 0.6, 1
            elif self.x > hi:
                self.x, self.vx, self.dir = hi, -abs(self.vx) * 0.6, -1

        # behaviour
        if not self.dragging and self.on_ground() and self.vx == 0:
            if self.mode in ("entering", "leaving"):
                dx = self.goal_x - self.x
                spd = 9.0
                if abs(dx) <= spd:
                    self.x = self.goal_x
                    if self.mode == "leaving":
                        self.hide()
                        self.root.after(300, self.tick)
                        return
                    self.mode = "present"
                    self.set_action("idle", 0.8)
                    if not self.queue:
                        self.leave_at = now + (self.visit or 4)
                else:
                    self.dir = 1 if dx > 0 else -1
                    self.x += self.dir * spd
                    self.phase += 0.95
                    self.walking = True
                    if self.tick_n % 3 == 0:
                        self.emit("dust")
            elif self.reminder:
                if now >= self.next_hop:
                    self.vy = -9
                    self.flap = 16
                    self.beak_until = now + 0.4
                    self.next_hop = now + 2.2
                    if random.random() < 0.5:
                        self.pop_text(random.choice(["Hey!", "Psst!", "Quack!!", "Look!"]))
            elif self.leave_at and now >= self.leave_at:
                self.leave()
            else:
                if now >= self.action_until:
                    self.pick_action()
                self.behave(now)

        if now < self.spin_until and self.tick_n % 3 == 0:
            self.dir *= -1

        # face animation
        if now >= self.next_blink:
            self.blink_until = now + 0.12
            self.next_blink = now + random.uniform(2, 5)
        if self.flap > 0:
            self.flap -= 1
        if self.toast and now > self.toast[1]:
            self.toast = None
        self.update_particles()

        if now >= self.next_topmost:      # stay above other windows
            self.root.attributes("-topmost", True)
            self.next_topmost = now + 5

        self.place()
        self.draw()
        self.root.after(TICK_MS, self.tick)

    def place(self):
        self.root.geometry(f"{W}x{H}+{int(self.x)}+{int(self.y)}")

    # ---------------- drawing ----------------
    def draw(self):
        self.c.delete("all")
        self.draw_particles(back=True)
        self.draw_duck()
        if self.reminder:
            self.draw_reminder()
        elif self.toast:
            self.draw_toast(self.toast[0])
        self.draw_particles(back=False)

    def rrect(self, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
               x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return self.c.create_polygon(pts, smooth=True, **kw)

    def bubble(self, x1, y1, x2, y2):
        """White card with a thin navy doodle outline and a small tail."""
        c = self.c
        tip_x = W / 2 + self.dir * 22
        self.rrect(x1, y1, x2, y2, 16, fill="white", outline=INK, width=2, tags="bubble")
        c.create_polygon(W / 2 - 9, y2 - 2, W / 2 + 9, y2 - 2, tip_x, y2 + 14,
                         fill="white", outline="", tags="bubble")
        c.create_line(W / 2 - 9, y2, tip_x, y2 + 14, fill=INK, width=2)
        c.create_line(W / 2 + 9, y2, tip_x, y2 + 14, fill=INK, width=2)

    def draw_toast(self, text):
        c = self.c
        t = c.create_text(W / 2, FEET_Y - 92, text=text, width=W - 60, justify="center",
                          font=(FONT, 10), fill=INK, tags="bubble")
        x1, y1, x2, y2 = c.bbox(t)
        c.delete(t)
        self.bubble(x1 - 16, y1 - 10, x2 + 16, y2 + 10)
        c.create_text(W / 2, FEET_Y - 92, text=text, width=W - 60, justify="center",
                      font=(FONT, 10), fill=INK, tags="bubble")

    def draw_reminder(self):
        c = self.c
        top = 8
        self.bubble(16, top, W - 16, top + 112)
        if self.reminder == "water":
            title = "Did you drink water?"
            body = f"{self.cfg['water_count']} of {self.cfg['daily_goal']} glasses today"
            done_label = "I drank it"
            accent = WATER
        else:
            title = "Time for a break"
            body = "Stand up, stretch, rest your eyes"
            done_label = "Done"
            accent = "#f7c03e"

        c.create_oval(34, top + 20, 42, top + 28, fill=accent, outline="")
        c.create_text(50, top + 24, text=title, anchor="w", font=(FONT_SEMI, 12), fill=INK)
        c.create_text(34, top + 50, text=body, anchor="w", font=(FONT, 9), fill=MUTED)

        if self.reminder == "water":   # progress dots
            goal = max(1, self.cfg["daily_goal"])
            n = min(self.cfg["water_count"], goal)
            gap = min(18, (W - 80) / goal)
            for i in range(goal):
                x = 38 + i * gap
                c.create_oval(x - 4, top + 66, x + 4, top + 74,
                              fill=WATER if i < n else "white", outline=INK, width=1.5)

        def button(x1, label, tag, fill, fg):
            y1 = top + 80
            self.rrect(x1, y1, x1 + 92, y1 + 24, 12, fill=fill, outline=INK, width=2, tags=tag)
            c.create_text(x1 + 46, y1 + 12, text=label, font=(FONT_SEMI, 9), fill=fg, tags=tag)

        button(W - 30 - 92, done_label, "btn_done", INK, "white")
        button(W - 30 - 92 - 100, "Snooze 5m", "btn_snooze", "white", INK)

    def draw_duck(self):
        c = self.c
        now = time.time()
        airborne = self.y < self.ground - 1

        # walk cycle frame
        if self.walking and not airborne:
            step = int((self.phase / math.tau) * 8) % 8
        else:
            step = -1

        # wing
        if self.flap > 0:
            wing = 1 + ((self.flap // 3) % 2)
        elif airborne:
            wing = 1
        else:
            wing = 0

        # eyes
        if now < self.dizzy_until:
            eye = "dizzy"
        elif self.action == "sleep" and not self.reminder and not airborne:
            eye = "sleep"
        elif now < self.happy_until or (self.action == "dance" and not self.reminder):
            eye = "happy"
        elif self.reminder or self.dragging:
            eye = "wide"
        elif now < self.blink_until:
            eye = "blink"
        else:
            eye = "open"

        beak = now < self.beak_until or self.dragging

        # tilt (waddle!)
        if self.dragging:
            tilt = self.tilt
            self.tilt *= 0.8
        elif self.walking and not airborne:
            amp = {"run": 10, "dance": 14}.get(self.action, 8)
            tilt = math.sin(self.phase) * amp
        elif airborne:
            tilt = max(-20, min(20, -self.vx * 2)) * self.dir
        elif self.action == "sleep":
            tilt = 4 + math.sin(now * 2) * 2
        else:
            tilt = 0
        tilt = int(round(tilt / 3) * 3) * self.dir

        sq = round(self.squash * 20) / 20

        img = self.art.get(step, wing, eye, beak, self.dir, sq, tilt)
        bob = -abs(math.sin(self.phase)) * 3 if self.walking and self.on_ground() else 0
        c.create_image(W / 2, FEET_Y + (SP - GROUND_IN_SPRITE) * DUCK_SCALE + bob, image=img, anchor="s",
                       tags="duck")

        # small glass beside the duck during a water reminder
        if self.reminder == "water":
            gx = W / 2 - self.dir * 38
            gy = FEET_Y - 12 + math.sin(now * 5) * 2
            c.create_polygon(gx - 6, gy - 9, gx + 6, gy - 9, gx + 5, gy + 9, gx - 5, gy + 9,
                             fill="white", outline=INK, width=2, tags="duck")
            c.create_polygon(gx - 5, gy - 2, gx + 5, gy - 2, gx + 4, gy + 8, gx - 4, gy + 8,
                             fill=WATER, outline="", tags="duck")

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    if already_running():
        sys.exit(0)
    Duck().run()
