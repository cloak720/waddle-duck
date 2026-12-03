"""
Waddle - a cartoon desktop duck that zooms around the bottom of your screen
and reminds you to drink water and take breaks.

Click the duck for a trick. Grab it and throw it. Right-click for options.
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

from PIL import Image, ImageDraw, ImageTk

APP_NAME = "Waddle"
KEY = "#ff00fe"          # transparent colour key
KEY_RGB = (255, 0, 254)
W, H = 300, 300          # overlay window size
FEET_Y = H - 8           # where the duck's feet touch the ground (canvas coords)
TICK_MS = 22

OUT = (59, 42, 32)       # cartoon outline colour
YELLOW = (255, 214, 51)
YELLOW_LIGHT = (255, 241, 168)
YELLOW_SHADE = (247, 190, 30)
ORANGE = (255, 140, 26)
ORANGE_DARK = (214, 98, 10)
BLUSH = (255, 140, 160)
INK = "#2b2b2b"
WATER = "#3fa9f5"
FUN_FONT = "Comic Sans MS"

PHRASES = ["Quack!", "Wheee!", "Quack quack!", "*waddle waddle*", "Zoom zoom!",
           "I'm a duck!", "Bread? Bread??", "Splish splash!", "Stay hydrated!", "Hehe"]
CONFETTI = ["#ff5c8a", "#ffd93b", "#3fa9f5", "#2eb872", "#b46bff", "#ff8c1a"]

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

    def render(self, step, wing, eye, beak, d, squash, tilt):
        big = Image.new("RGBA", (SP * SS, SP * SS), (0, 0, 0, 0))
        dr = ImageDraw.Draw(big)
        ox, oy = 18, 24          # duck art origin inside sprite
        lw = 3 * SS

        def B(x1, y1, x2, y2):
            return [(x1 + ox) * SS, (y1 + oy) * SS, (x2 + ox) * SS, (y2 + oy) * SS]

        def pts(*p):
            return [((x + ox) * SS, (y + oy) * SS) for x, y in p]

        # ---- feet (step: -1 standing, else 0..7 walk cycle) ----
        if step < 0:
            swing, la, lb = 0, 0, 0
        else:
            a = step / 8 * math.tau
            swing, la, lb = math.sin(a) * 9, max(0, math.sin(a)) * 7, max(0, -math.sin(a)) * 7
        for fx, lift, col in ((50 - swing, lb, ORANGE_DARK), (66 + swing, la, ORANGE)):
            dr.line(pts((fx + 4, 104), (fx + 2, 120 - lift)), fill=OUT, width=7 * SS)
            dr.line(pts((fx + 4, 104), (fx + 2, 120 - lift)), fill=col, width=3 * SS)
            dr.ellipse(B(fx - 6, 117 - lift, fx + 20, 128 - lift), fill=col, outline=OUT, width=lw)

        # ---- tail ----
        dr.polygon(pts((22, 82), (2, 56), (12, 54), (24, 64), (36, 76)), fill=YELLOW,
                   outline=OUT, width=lw)
        # ---- body ----
        dr.ellipse(B(12, 60, 104, 118), fill=YELLOW, outline=OUT, width=lw)
        dr.ellipse(B(44, 84, 98, 114), fill=YELLOW_LIGHT)

        # ---- wing (drawn on its own layer so it can rotate) ----
        layer = Image.new("RGBA", big.size, (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        ld.ellipse(B(22, 74, 66, 100), fill=YELLOW_SHADE, outline=OUT, width=lw)
        ld.arc(B(30, 80, 60, 98), 20, 160, fill=OUT, width=2 * SS)
        angle = {0: 0, 1: -40, 2: -70}[wing]
        if angle:
            layer = layer.rotate(angle, resample=Image.BICUBIC,
                                 center=((62 + ox) * SS, (84 + oy) * SS))
        big.alpha_composite(layer)

        # ---- hair tuft ----
        dr.ellipse(B(66, -6, 78, 16), fill=YELLOW, outline=OUT, width=lw)
        dr.ellipse(B(76, -2, 92, 12), fill=YELLOW, outline=OUT, width=lw)
        # ---- head ----
        dr.ellipse(B(44, 6, 112, 74), fill=YELLOW, outline=OUT, width=lw)

        # ---- beak ----
        if beak:
            dr.ellipse(B(96, 50, 124, 72), fill=(150, 40, 40), outline=OUT, width=lw)   # mouth
            dr.ellipse(B(98, 58, 126, 74), fill=ORANGE_DARK, outline=OUT, width=lw)     # lower
            dr.ellipse(B(98, 38, 134, 54), fill=ORANGE, outline=OUT, width=lw)          # upper
        else:
            dr.ellipse(B(98, 50, 126, 64), fill=ORANGE_DARK, outline=OUT, width=lw)
            dr.ellipse(B(98, 40, 134, 56), fill=ORANGE, outline=OUT, width=lw)
            dr.arc(B(104, 46, 128, 58), 10, 170, fill=OUT, width=2 * SS)

        # ---- blush ----
        dr.ellipse(B(84, 54, 100, 63), fill=BLUSH)
        dr.ellipse(B(56, 52, 68, 60), fill=BLUSH)

        # ---- eyes: far eye then near eye ----
        for ex1, ey1, ex2, ey2 in ((64, 24, 82, 50), (82, 20, 104, 50)):
            cxm, cym = (ex1 + ex2) / 2, (ey1 + ey2) / 2
            if eye in ("open", "wide"):
                grow = 2 if eye == "wide" else 0
                dr.ellipse(B(ex1 - grow, ey1 - grow, ex2 + grow, ey2 + grow), fill="white",
                           outline=OUT, width=lw)
                pr = 4 if eye == "wide" else 6
                px = cxm + 2
                dr.ellipse(B(px - pr, cym - pr - 1, px + pr, cym + pr + 3), fill=(25, 20, 18))
                dr.ellipse(B(px - 1, cym - pr, px + 3, cym - pr + 4), fill="white")
            elif eye == "happy":
                dr.arc(B(ex1, cym - 4, ex2, cym + 10), 200, 340, fill=OUT, width=4 * SS)
            elif eye == "blink":
                dr.line(pts((ex1 + 1, cym + 2), (ex2 - 1, cym + 2)), fill=OUT, width=4 * SS)
            elif eye == "sleep":
                dr.arc(B(ex1, cym - 8, ex2, cym + 6), 20, 160, fill=OUT, width=4 * SS)
            elif eye == "dizzy":
                dr.line(pts((ex1 + 3, cym - 6), (ex2 - 3, cym + 6)), fill=OUT, width=4 * SS)
                dr.line(pts((ex1 + 3, cym + 6), (ex2 - 3, cym - 6)), fill=OUT, width=4 * SS)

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

        # flatten onto the colour key with a hard alpha edge (no pink fringe)
        alpha = img.getchannel("A")
        solid = Image.new("RGBA", img.size, OUT + (255,))
        solid.alpha_composite(img)
        out = Image.new("RGB", img.size, KEY_RGB)
        out.paste(solid.convert("RGB"), mask=alpha.point(lambda a: 255 if a > 100 else 0))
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
        self.x = float(random.randint(self.wl, max(self.wl, self.wr - W)))
        self.y = float(self.wt)          # drop in from the top!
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
        now = time.time()
        self.next_water = now + self.cfg["water_minutes"] * 60
        self.next_break = now + self.cfg["break_minutes"] * 60

        self.build_menu()
        self.bind_events()
        self.say("Quack! Reporting for hydration duty!", 3.5)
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
                self.emit("heart", text="♥", color="#ff5c8a")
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
            self.set_action("sleep", 8)
        else:
            now = time.time()
            self.next_water = now + self.cfg["water_minutes"] * 60
            self.next_break = now + self.cfg["break_minutes"] * 60
            self.say("I'm back on duty!", 2.5)
            self.set_action("dance", 2)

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
        self.say("GOAL REACHED! You're amazing!" if n == g else f"Nice! {n}/{g} glasses today", 3)
        self.celebrate(drops=True, big=(n == g))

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
        self.pop_text("!!", "#ff3b3b", 20)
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

    def snooze(self):
        kind, self.reminder = self.reminder, None
        later = time.time() + self.cfg["snooze_minutes"] * 60
        if kind == "water":
            self.next_water = later
        elif kind == "break":
            self.next_break = later
        self.say(f"Fiiine. Asking again in {self.cfg['snooze_minutes']} min.", 2.5)
        self.set_action("idle", 2)

    def say(self, text, seconds):
        self.toast = (text, time.time() + seconds)

    # ---------------- particles ----------------
    def head_pos(self):
        return self.x + W / 2 + self.dir * 25, self.y + FEET_Y - 110

    def emit(self, kind, text="", color=None, size=12):
        hx, hy = self.head_pos()
        fx, fy = self.x + W / 2 - self.dir * 35, self.y + FEET_Y - 4
        r = random.uniform
        if kind == "dust":
            p = dict(x=fx + r(-6, 6), y=fy - r(0, 6), vx=-self.dir * r(0.3, 1.8), vy=-r(0.2, 1.0),
                     g=0.0, life=24, size=r(4, 8), color="#d8d2c4")
        elif kind == "confetti":
            p = dict(x=hx, y=hy, vx=r(-5, 5), vy=r(-10, -4), g=0.35, life=80, size=r(3, 5),
                     color=random.choice(CONFETTI))
        elif kind == "drop":
            p = dict(x=hx, y=hy, vx=r(-3.5, 3.5), vy=r(-8, -3), g=0.4, life=60, size=r(3, 5),
                     color=WATER)
        elif kind == "note":
            p = dict(x=hx, y=hy, vx=r(-1.5, 1.5), vy=-r(1.2, 2), g=0.0, life=45, size=r(13, 17),
                     text=random.choice(["♪", "♫"]), color=random.choice(CONFETTI))
        elif kind == "z":
            p = dict(x=hx + self.dir * 10, y=hy, vx=self.dir * 0.6, vy=-0.8, g=0.0, life=70,
                     size=10, text="z", color="#7f8cff", grow=True)
        elif kind == "heart":
            p = dict(x=hx + r(-15, 15), y=hy, vx=r(-1.5, 1.5), vy=-r(1.5, 3), g=0.02, life=50,
                     size=r(14, 20), text=text, color=color)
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
                size = int(p["size"] + (1 - t) * 10) if p.get("grow") else int(p["size"])
                font = (FUN_FONT, size, "bold")
                c.create_text(x + 2, y + 2, text=p["text"], font=font, fill="#3b2a20")
                c.create_text(x, y, text=p["text"], font=font, fill=p["color"])

    # ---------------- behaviour ----------------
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

            lo, hi = self.wl - W / 2 + 55, self.wr - W / 2 - 55
            if self.x < lo:
                self.x, self.vx, self.dir = lo, abs(self.vx) * 0.6, 1
            elif self.x > hi:
                self.x, self.vx, self.dir = hi, -abs(self.vx) * 0.6, -1

        # behaviour
        if not self.dragging and self.on_ground() and self.vx == 0:
            if self.reminder:
                if now >= self.next_hop:
                    self.vy = -9
                    self.flap = 16
                    self.beak_until = now + 0.4
                    self.next_hop = now + 2.2
                    if random.random() < 0.5:
                        self.pop_text(random.choice(["Hey!", "Psst!", "Quack!!", "Look!"]))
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
        c = self.c
        tip_x = W / 2 + self.dir * 26
        self.rrect(x1 + 3, y1 + 4, x2 + 3, y2 + 4, 18, fill="#3b2a20", tags="bubble")  # shadow
        self.rrect(x1, y1, x2, y2, 18, fill="white", outline="#3b2a20", width=3, tags="bubble")
        c.create_polygon(W / 2 - 12, y2 - 2, W / 2 + 12, y2 - 2, tip_x, y2 + 20,
                         fill="white", outline="", tags="bubble")
        c.create_line(W / 2 - 12, y2, tip_x, y2 + 20, fill="#3b2a20", width=3)
        c.create_line(W / 2 + 12, y2, tip_x, y2 + 20, fill="#3b2a20", width=3)

    def draw_toast(self, text):
        self.bubble(14, 44, W - 14, 104)
        self.c.create_text(W / 2, 74, text=text, width=W - 50, justify="center",
                           font=(FUN_FONT, 11, "bold"), fill=INK, tags="bubble")

    def draw_reminder(self):
        c = self.c
        wob = math.sin(time.time() * 8) * 2
        self.bubble(8, 4 + wob, W - 8, 128 + wob)
        if self.reminder == "water":
            title = "Water time!"
            body = (f"Grab a glass of water!\n"
                    f"Today: {self.cfg['water_count']}/{self.cfg['daily_goal']} glasses")
            ix, iy = 34, 30 + wob
            c.create_polygon(ix, iy - 13, ix + 10, iy + 3, ix, iy + 11, ix - 10, iy + 3,
                             smooth=True, fill=WATER, outline="#1b7fc4", width=2)
            done_label = "Drank it!"
        else:
            title = "Break time!"
            body = "Stand up, stretch, and look at\nsomething far away for 20 s."
            ix, iy = 34, 30 + wob
            c.create_oval(ix - 11, iy - 11, ix + 11, iy + 11, fill="#fff4c2", outline=INK, width=2)
            c.create_line(ix, iy, ix, iy - 7, fill=INK, width=2)
            c.create_line(ix, iy, ix + 6, iy, fill=INK, width=2)
            done_label = "Done!"

        c.create_text(W / 2 + 12, 30 + wob, text=title, font=(FUN_FONT, 16, "bold"), fill="#ff6a3d")
        c.create_text(W / 2, 66 + wob, text=body, font=(FUN_FONT, 10), fill="#444",
                      justify="center")

        def button(x1, label, tag, fill, outline):
            y1 = 92 + wob
            self.rrect(x1, y1, x1 + 118, y1 + 28, 12, fill=fill, outline=outline, width=2, tags=tag)
            c.create_text(x1 + 59, y1 + 14, text=label, font=(FUN_FONT, 11, "bold"),
                          fill="white", tags=tag)

        button(22, done_label, "btn_done", "#2eb872", "#1f8a54")
        button(W - 22 - 118, "Snooze 5m", "btn_snooze", "#8a8fa3", "#6b6f80")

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
        c.create_image(W / 2, FEET_Y + (SP - GROUND_IN_SPRITE), image=img, anchor="s",
                       tags="duck")

        # tiny water glass when a water reminder is up
        if self.reminder == "water":
            gx = W / 2 - self.dir * 78
            gy = FEET_Y - 22 + math.sin(now * 6) * 3
            c.create_polygon(gx - 11, gy - 16, gx + 11, gy - 16, gx + 8, gy + 16, gx - 8, gy + 16,
                             fill="#e6f6ff", outline="#3b2a20", width=2, tags="duck")
            c.create_polygon(gx - 9, gy - 4, gx + 9, gy - 4, gx + 7, gy + 14, gx - 7, gy + 14,
                             fill=WATER, outline="", tags="duck")
            c.create_line(gx - 6, gy - 12, gx - 4, gy + 10, fill="white", width=2)

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    if already_running():
        sys.exit(0)
    Duck().run()
