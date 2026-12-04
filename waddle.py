"""
Waddle - a little doodle duck that lives just off-screen and runs in along the
top of the Windows taskbar to remind you to drink water and take breaks.

Waddle is hidden by default. It only shows up when a reminder is due, or when
you pick "Show Waddle" from the tray icon. Answer the reminder and it runs off
again until the next one.

Rendering notes
---------------
* The duck is a small vector "puppet": every frame it is drawn from a Pose
  (body, head, wing, tail, tuft, bill and two feet, each with its own
  transform) at 3x resolution and box-filtered down. That gives smooth,
  continuous squash & stretch, planted feet and spring-driven secondary motion
  instead of a handful of pre-baked sprites.
* Frames are shown through a Win32 layered window (UpdateLayeredWindow) with
  true per-pixel alpha, so edges are anti-aliased and everything outside the
  duck and its bubble is click-through.
* The process is DPI aware; all layout is in logical pixels and frames are
  rendered at physical resolution, so the duck stays sharp at 125 % scaling.
* Never call tk withdraw() on the layered window: it breaks
  UpdateLayeredWindow. "Hidden" means a fully transparent frame, off-screen.
"""

from __future__ import annotations

import collections
import ctypes
import io
import json
import math
import os
import random
import struct
import sys
import tempfile
import threading
import time
import traceback
import tkinter as tk
from dataclasses import dataclass
from datetime import date

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

APP_NAME = "Waddle"
MUTEX_NAME = "WaddleDuckSingleInstance"

# --------------------------------------------------------------------------- #
# palette
# --------------------------------------------------------------------------- #
NAVY = (38, 52, 99)            # doodle line colour
WHITE = (255, 255, 255)
SHADE = (226, 232, 248)        # cool belly shade
WING_SHADE = (236, 240, 252)
BILL = (255, 189, 62)
BILL_HI = (255, 221, 128)
BILL_LO = (244, 141, 50)
MOUTH = (178, 66, 88)
FEET = (255, 184, 58)
FEET_FAR = (234, 152, 46)
BLUSH = (250, 158, 164)

TEXT = NAVY
MUTED = (112, 121, 156)
WATER = (86, 166, 247)
WATER_LIGHT = (224, 239, 255)
WARM = (255, 196, 76)
WARM_LIGHT = (255, 243, 214)
CONFETTI = [(255, 207, 92), (110, 190, 245), (246, 150, 160), (150, 214, 170), (196, 170, 238)]

# --------------------------------------------------------------------------- #
# settings
# --------------------------------------------------------------------------- #
CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".waddle_duck.json")
LOG_PATH = os.path.join(tempfile.gettempdir(), "waddle.log")
KINDS = ("water", "break")
WATER_CHOICES = (15, 20, 30, 45, 60, 90)
BREAK_CHOICES = (30, 45, 60, 90, 120)
GOAL_CHOICES = (4, 6, 8, 10, 12)
DEFAULTS = {
    "water_minutes": 30,
    "break_minutes": 60,
    "snooze_minutes": 5,
    "daily_goal": 8,
    "sound": True,
    "water_count": 0,
    "break_count": 0,
    "water_day": "",
}
LIMITS = {"water_minutes": (1, 600), "break_minutes": (1, 600),
          "snooze_minutes": (1, 120), "daily_goal": (1, 30)}
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def today():
    return date.today().isoformat()


def load_config():
    """Read settings, ignoring anything missing, malformed or out of range."""
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for k, v in data.items():
                if k in DEFAULTS and type(v) is type(DEFAULTS[k]):
                    cfg[k] = v
    except (OSError, ValueError):
        pass
    for k, (lo, hi) in LIMITS.items():
        if not lo <= cfg[k] <= hi:
            cfg[k] = DEFAULTS[k]
    if cfg["water_day"] != today():
        cfg.update(water_day=today(), water_count=0, break_count=0)
    return cfg


def save_config(cfg):
    """Atomic write so a crash never leaves a half-written settings file."""
    try:
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        os.replace(tmp, CONFIG_PATH)
    except OSError:
        pass


def log_error(where):
    try:
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 256_000:
            os.remove(LOG_PATH)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} {where}\n{traceback.format_exc()}\n")
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# reminder clock & schedule
# --------------------------------------------------------------------------- #
CLOCK_OFFSET = 0.0      # tests can move the reminder clock forward


def clock():
    """Monotonic seconds used for all reminder scheduling."""
    return time.monotonic() + CLOCK_OFFSET


class Schedule:
    """When each reminder is next due. Pausing freezes the countdowns."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.paused_at = None
        self.due = {}
        for kind in KINDS:
            self.restart(kind)

    @property
    def paused(self):
        return self.paused_at is not None

    def _ref(self):
        return self.paused_at if self.paused else clock()

    def interval(self, kind):
        return self.cfg[f"{kind}_minutes"] * 60.0

    def restart(self, kind):
        """A full interval from now (after drinking / taking a break)."""
        self.due[kind] = self._ref() + self.interval(kind)

    def snooze(self, kind):
        self.due[kind] = self._ref() + self.cfg["snooze_minutes"] * 60.0

    def remaining(self, kind):
        return self.due[kind] - self._ref()

    def due_kinds(self):
        if self.paused:
            return []
        now = clock()
        return [k for k in KINDS if now >= self.due[k]]

    def pause(self):
        if not self.paused:
            self.paused_at = clock()

    def resume(self):
        if self.paused:
            shift = clock() - self.paused_at
            for k in KINDS:
                self.due[k] += shift
            self.paused_at = None


# --------------------------------------------------------------------------- #
# Windows helpers
# --------------------------------------------------------------------------- #
class RECT(ctypes.Structure):
    _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def work_area():
    """Primary-monitor area excluding the taskbar, in physical pixels."""
    try:
        r = RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0):
            return r.l, r.t, r.r, r.b
    except Exception:
        pass
    return 0, 0, 1920, 1040


def cursor_pos():
    p = POINT()
    try:
        ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
    except Exception:
        pass
    return p.x, p.y


def fullscreen_busy():
    """True while a full-screen game or presentation is running."""
    try:
        state = ctypes.c_int(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0:
            return state.value in (3, 4)   # QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE
    except Exception:
        pass
    return False


def already_running():
    try:
        ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)
        return ctypes.windll.kernel32.GetLastError() == 183    # ERROR_ALREADY_EXISTS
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


# Display scaling: layout is in logical pixels, rendering in physical pixels.
S = 1.0


def setup_dpi():
    global S
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)        # system DPI aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            return
    try:
        S = ctypes.windll.user32.GetDpiForSystem() / 96.0
    except Exception:
        dc = ctypes.windll.user32.GetDC(None)
        S = ctypes.windll.gdi32.GetDeviceCaps(dc, 88) / 96.0  # LOGPIXELSX
        ctypes.windll.user32.ReleaseDC(None, dc)
    S = max(1.0, S)


# --------------------------------------------------------------------------- #
# sound: a small synthesised quack (no audio files needed)
# --------------------------------------------------------------------------- #
_quack_wavs = {}


def _quack_wav(pitch):
    """A short nasal 'quack': a falling buzzy tone through two formants."""
    key = round(pitch, 2)
    if key in _quack_wavs:
        return _quack_wavs[key]
    rate, dur = 22050, 0.15
    n = int(rate * dur)
    rnd = random.Random(7)
    f1, b1, f2, b2 = 900.0, 260.0, 1650.0, 380.0
    phases = [0.0] * 14
    samples = []
    for i in range(n):
        t = i / n
        f0 = (520 - 170 * t ** 0.7) * pitch * (1 + 0.012 * math.sin(i / rate * 2 * math.pi * 34))
        env = min(1.0, i / (rate * 0.008)) * (1 - t) ** 1.4
        v = 0.0
        for h in range(1, 15):
            fh = f0 * h
            if fh > 6000:
                break
            g = 1 / (1 + ((fh - f1) / b1) ** 2) + 0.75 / (1 + ((fh - f2) / b2) ** 2) + 0.04
            phases[h - 1] += 2 * math.pi * fh / rate
            v += g * math.sin(phases[h - 1]) / h ** 0.35
        v += (rnd.random() - 0.5) * 0.08
        samples.append(v * env)
    peak = max(1e-6, max(abs(s) for s in samples))
    pcm = b"".join(struct.pack("<h", int(s / peak * 0.42 * 32767)) for s in samples)
    buf = io.BytesIO()
    import wave
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm + b"\0\0" * int(rate * 0.04))
    _quack_wavs[key] = buf.getvalue()
    return _quack_wavs[key]


def quack(times=1, pitch=1.0):
    def play():
        try:
            import winsound
            for i in range(times):
                winsound.PlaySound(_quack_wav(pitch * (1 + 0.08 * i)),
                                   winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        except Exception:
            pass
    threading.Thread(target=play, daemon=True).start()


# --------------------------------------------------------------------------- #
# small maths helpers
# --------------------------------------------------------------------------- #
def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def lerp(a, b, t):
    return a + (b - a) * t


def mix(c1, c2, t):
    """Opaque colour t of the way from c1 to c2. (ImageDraw does not blend on
    RGBA images - it overwrites - so tints are pre-mixed instead.)"""
    return tuple(round(a + (b - a) * t) for a, b in zip(c1[:3], c2[:3]))


def smoothstep(u):
    u = clamp(u, 0.0, 1.0)
    return u * u * (3 - 2 * u)


def sign(v):
    return 1 if v >= 0 else -1


class Spring:
    """Damped spring used for all the follow-through and overshoot."""
    __slots__ = ("x", "v", "target", "k", "c")

    def __init__(self, x=0.0, k=300.0, zeta=0.6):
        self.x = self.target = float(x)
        self.v = 0.0
        self.k = k
        self.c = 2 * zeta * math.sqrt(k)

    def step(self, dt):
        n = max(1, math.ceil(dt * 240))
        h = dt / n
        for _ in range(n):
            self.v += (-self.k * (self.x - self.target) - self.c * self.v) * h
            self.x += self.v * h
        return self.x

    def snap(self, x):
        self.x = self.target = float(x)
        self.v = 0.0

    def settled(self, eps=0.01):
        return abs(self.x - self.target) < eps and abs(self.v) < eps * 10


class Affine:
    """2-D affine transform: x' = a x + b y + c, y' = d x + e y + f."""
    __slots__ = ("a", "b", "c", "d", "e", "f")

    def __init__(self, a=1.0, b=0.0, c=0.0, d=0.0, e=1.0, f=0.0):
        self.a, self.b, self.c, self.d, self.e, self.f = a, b, c, d, e, f

    def __matmul__(self, o):
        return Affine(self.a * o.a + self.b * o.d, self.a * o.b + self.b * o.e,
                      self.a * o.c + self.b * o.f + self.c,
                      self.d * o.a + self.e * o.d, self.d * o.b + self.e * o.e,
                      self.d * o.c + self.e * o.f + self.f)

    def pt(self, x, y):
        return self.a * x + self.b * y + self.c, self.d * x + self.e * y + self.f

    def apply(self, pts):
        a, b, c, d, e, f = self.a, self.b, self.c, self.d, self.e, self.f
        return [(a * x + b * y + c, d * x + e * y + f) for x, y in pts]

    @staticmethod
    def move(tx, ty):
        return Affine(1, 0, tx, 0, 1, ty)

    @staticmethod
    def rot(deg, cx=0.0, cy=0.0):
        r = math.radians(deg)
        c, s = math.cos(r), math.sin(r)
        return Affine(c, -s, cx - c * cx + s * cy, s, c, cy - s * cx - c * cy)

    @staticmethod
    def scale(sx, sy, cx=0.0, cy=0.0):
        return Affine(sx, 0, cx - sx * cx, 0, sy, cy - sy * cy)


_TRIG = {}


def _trig(n):
    if n not in _TRIG:
        _TRIG[n] = [(math.cos(i * math.tau / n), math.sin(i * math.tau / n)) for i in range(n)]
    return _TRIG[n]


def ellipse(cx, cy, rx, ry, rot=0.0, grow=0.0, n=48):
    r = math.radians(rot)
    c, s = math.cos(r), math.sin(r)
    rx, ry = rx + grow, ry + grow
    return [(cx + rx * u * c - ry * v * s, cy + rx * u * s + ry * v * c) for u, v in _trig(n)]


def teardrop(cx, cy, rx, ry, rot=0.0, grow=0.0, tip=0.6, n=48):
    """Rounded at the front (+x), drawn out to a soft point at the back (-x)."""
    r = math.radians(rot)
    c, s = math.cos(r), math.sin(r)
    out = []
    for u, v in _trig(n):
        if u < 0:
            k = -u
            u = u * (1 + tip * k ** 3)
            v = v * (1 - 0.45 * k ** 2)
        x, y = (rx + grow) * u, (ry + grow) * v
        out.append((cx + x * c - y * s, cy + x * s + y * c))
    return out


def quad(p0, p1, p2, n=10):
    out = []
    for i in range(n + 1):
        t = i / n
        a, b, c = (1 - t) ** 2, 2 * (1 - t) * t, t * t
        out.append((a * p0[0] + b * p1[0] + c * p2[0], a * p0[1] + b * p1[1] + c * p2[1]))
    return out


# --------------------------------------------------------------------------- #
# the duck puppet
# --------------------------------------------------------------------------- #
@dataclass
class Pose:
    """Everything needed to draw one frame of the duck (facing right,
    logical units, feet on y = 0)."""
    facing: float = 1.0                 # -1..1, passes through 0 when turning
    bx: float = 0.0                     # body offset
    by: float = 0.0
    brot: float = 0.0                   # body lean (deg, + = forward)
    sx: float = 1.0                     # squash & stretch
    sy: float = 1.0
    hx: float = 0.0                     # head offset & tilt
    hy: float = 0.0
    hrot: float = 0.0
    wing: float = 0.0                   # wing raise (deg, + = up)
    tail: float = 0.0
    tuft: float = 0.0
    near: tuple = (0.0, 0.0, 0.0)       # foot (x offset, lift, toe angle)
    far: tuple = (0.0, 0.0, 0.0)
    eye: str = "open"                   # open wide half closed happy sleepy dizzy
    look: tuple = (0.0, 0.0)            # pupil offset
    bill: float = 0.0                   # 0 closed .. 1 wide open
    blush: float = 0.0                  # extra blush
    speed: float = 0.0                  # speed lines 0..1
    t: float = 0.0                      # time, for little wiggles


LW = 1.55            # outline width (logical px)


def gait(phase, run, g=1.0):
    """Walk/run cycle. phase 0..1, run 0..1 (walk..run), g = how much the
    cycle is blended in. Feet move backwards at ground speed while planted, so
    they don't skate. Returns ([near, far] feet, body bob, body sway)."""
    stride = 6.5 + 3.5 * run
    lift_h = 2.3 + 1.9 * run
    feet = []
    for i in range(2):
        ph = (phase + 0.5 * i) % 1.0
        if ph < 0.5:
            u = ph / 0.5
            fx, lift, toe = stride / 2 - u * stride, 0.0, 0.0
        else:
            u = (ph - 0.5) / 0.5
            fx = -stride / 2 + smoothstep(u) * stride
            lift = math.sin(math.pi * u) * lift_h
            toe = -math.sin(math.pi * u) * 24
        feet.append((fx * g, lift * g, toe * g))
    bob = g * (0.9 + 1.2 * run) * (0.5 - 0.5 * math.cos(2 * math.tau * phase))
    sway = g * (5.5 + 3 * run) * math.sin(math.tau * phase)
    return feet, bob, sway


class DuckPainter:
    """Draws a Pose at a given scale (physical px per logical px)."""
    SS = 3                        # supersampling
    X0, Y0, CW, CH = 44, 78, 88, 88   # ground point inside the canvas, canvas size (logical)

    def __init__(self, scale):
        self.scale = scale
        self.out_size = (math.ceil(self.CW * scale), math.ceil(self.CH * scale))
        self.size = (self.out_size[0] * self.SS, self.out_size[1] * self.SS)
        self.R = scale * self.SS
        self.anchor = (self.X0 * scale, self.Y0 * scale)   # ground point in output px

    def paint(self, p: Pose):
        R = self.R
        img = Image.new("RGBA", self.size, NAVY + (0,))
        d = ImageDraw.Draw(img, "RGBA")
        f = p.facing if abs(p.facing) > 0.14 else math.copysign(0.14, p.facing or 1)
        M0 = Affine(R * f, 0, self.X0 * R, 0, R, self.Y0 * R)
        lw_px = max(1, round(LW * R))

        def poly(T, pts, fill):
            d.polygon(T.apply(pts), fill=fill)

        def line(T, pts, fill, w=LW):
            px = T.apply(pts)
            wp = max(1, round(w * R))
            d.line(px, fill=fill, width=wp, joint="curve")
            r = wp / 2
            for x, y in (px[0], px[-1]):
                d.ellipse([x - r, y - r, x + r, y + r], fill=fill)

        Tb = (M0 @ Affine.move(p.bx, p.by) @ Affine.rot(p.brot, 0, -6)
              @ Affine.scale(p.sx, p.sy, 0, -6))
        Th = Tb @ Affine.move(p.hx, p.hy) @ Affine.rot(p.hrot, 7, -29)
        Tw = Tb @ Affine.rot(p.wing, 5, -21)
        Tt = Tb @ Affine.rot(-p.tail, -14, -21)
        Ttf = Th @ Affine.rot(p.tuft, 9, -49.5)

        # -- speed lines (doodle motion marks behind the body)
        if p.speed > 0.05:
            a = int(200 * clamp(p.speed, 0, 1))
            for i, y in enumerate((-13, -22, -31)):
                ln = 6 + 5 * (0.5 + 0.5 * math.sin(p.t * 23 + i * 2.1))
                x0 = -24 - 3 * i % 2
                line(M0, [(x0 - 4, y), (x0 - 4 - ln, y)], NAVY + (a,), 1.15)

        # -- legs & feet (feet live in the ground frame, legs stretch to the hips)
        for (hip_x, foot, col) in ((-3.5, p.far, FEET_FAR), (4.0, p.near, FEET)):
            fx, lift, toe = foot
            hip = Tb.pt(hip_x, -8.0)
            ank = (hip_x + fx, -2.3 - lift)
            ap = M0.pt(*ank)
            d.line([hip, ap], fill=NAVY, width=max(1, round(LW * 0.95 * R)))
            Tf = M0 @ Affine.rot(toe, *ank)
            poly(Tf, ellipse(ank[0] + 2.4, ank[1] + 0.15, 4.7, 2.25, grow=LW, n=32), NAVY)
            poly(Tf, ellipse(ank[0] + 2.4, ank[1] + 0.15, 4.7, 2.25, n=32), col)

        # -- one shared outline for tail + body + neck + head
        tail = dict(cx=-16.6, cy=-23.2, rx=5.4, ry=3.6, rot=30, tip=0.32)
        body = (-0.5, -18.6, 19.2, 12.4)
        neck = (7.0, -28.8, 8.4, 7.4)
        head = (9.0, -38.5, 11.6, 11.2)
        poly(Tt, teardrop(**tail, grow=LW), NAVY)
        poly(Tb, ellipse(*body, grow=LW, n=64), NAVY)
        poly(Th, ellipse(*neck, grow=LW), NAVY)
        poly(Th, ellipse(*head, grow=LW, n=64), NAVY)
        tuft = [quad((7.6, -49.0), (5.4, -51.5), (5.6, -54.6), 8),
                quad((10.4, -49.2), (11.0, -52.0), (13.4, -53.6), 8)]
        for tl in tuft:
            line(Ttf, tl, NAVY, LW * 1.05)

        poly(Tt, teardrop(**tail), WHITE)
        poly(Tb, ellipse(*body, n=64), WHITE)
        # cel-shaded belly: a shrunken copy of the body, carved by another one
        Tin = Tb @ Affine.scale(0.9, 0.9, 0, -7.4)
        poly(Tin, ellipse(*body, n=64), SHADE)
        Tcarve = Tb @ Affine.scale(0.94, 0.94, -2, -26)
        poly(Tcarve, ellipse(*body, n=64), WHITE)
        poly(Th, ellipse(*neck), WHITE)
        poly(Th, ellipse(*head, n=64), WHITE)

        # -- wing
        wing = dict(cx=-3.2, cy=-17.6, rx=9.4, ry=6.0, rot=9, tip=0.55)
        poly(Tw, teardrop(**wing, grow=LW), NAVY)
        poly(Tw, teardrop(**wing), WHITE)
        poly(Tw @ Affine.scale(0.8, 0.62, -3.2, -12.4), teardrop(**wing), WING_SHADE)
        line(Tw, quad((-8.2, -15.6), (-10.4, -14.6), (-12.8, -14.9), 6), NAVY, LW * 0.75)

        # -- face: blush, eye, bill
        bl = 1 + 0.35 * p.blush
        poly(Th, ellipse(12.2, -33.4, 3.2 * bl, 1.85 * bl, n=28), mix(WHITE, BLUSH, 0.8 + 0.2 * min(1, p.blush)))
        ex, ey = 14.0 + p.look[0], -40.6 + p.look[1]
        e = p.eye
        if e in ("open", "wide"):
            rx, ry = (2.25, 2.6) if e == "wide" else (1.75, 2.1)
            poly(Th, ellipse(ex, ey, rx, ry, n=28), NAVY)
            hr = 0.75 if e == "wide" else 0.6
            poly(Th, ellipse(ex + 0.55, ey - 0.8, hr, hr, n=16), WHITE)
        elif e == "half":
            poly(Th, ellipse(ex, ey + 0.55, 1.9, 1.15, n=28), NAVY)
        elif e in ("closed", "sleepy"):
            dip = 0.55 if e == "sleepy" else 0.9
            line(Th, [(ex + u, ey + 0.4 + dip * (1 - (u / 2.2) ** 2)) for u in
                      [-2.2 + 4.4 * i / 10 for i in range(11)]], NAVY, 1.25)
        elif e == "happy":
            line(Th, [(ex + u, ey + 0.9 - 1.5 * (1 - (u / 2.3) ** 2)) for u in
                      [-2.3 + 4.6 * i / 10 for i in range(11)]], NAVY, 1.3)
        elif e == "dizzy":
            sp = []
            for i in range(28):
                a = i / 27 * math.tau * 1.6 + p.t * 9
                rr = 0.3 + 2.0 * i / 27
                sp.append((ex + rr * math.cos(a), ey + rr * math.sin(a)))
            line(Th, sp, NAVY, 0.9)

        hinge = (17.0, -35.4)
        jaw = clamp(p.bill, 0, 1.2) * 30
        Tj = Th @ Affine.rot(jaw, *hinge)
        upper = (23.0, -37.1, 6.7, 3.45, -12)
        lower = (21.4, -33.5, 5.3, 2.4, 4)
        if p.bill > 0.04:
            mouth = (20.0, -35.0, 4.6, 1.2 + 2.4 * p.bill, 9 * p.bill)
            poly(Th, ellipse(*mouth, grow=LW, n=28), NAVY)
            poly(Th, ellipse(*mouth, n=28), MOUTH)
        poly(Tj, ellipse(*lower, grow=LW, n=32), NAVY)
        poly(Tj, ellipse(*lower, n=32), BILL_LO)
        poly(Th, ellipse(*upper, grow=LW, n=40), NAVY)
        poly(Th, ellipse(*upper, n=40), BILL)
        poly(Th, ellipse(22.6, -38.5, 3.7, 1.25, -12, n=24), BILL_HI)

        return img.reduce(self.SS)


# --------------------------------------------------------------------------- #
# Win32 layered window (true per-pixel alpha)
# --------------------------------------------------------------------------- #
class LayeredWindow:
    """Shows an RGBA image on the Tk top-level via UpdateLayeredWindow."""

    def __init__(self, root, w, h):
        from ctypes import wintypes as wt
        u32, g32 = ctypes.windll.user32, ctypes.windll.gdi32
        self.u32, self.g32 = u32, g32
        vp = ctypes.c_void_p
        u32.GetDC.restype = vp
        u32.GetAncestor.restype = vp
        u32.GetAncestor.argtypes = [vp, ctypes.c_uint]
        u32.GetWindowLongW.argtypes = [vp, ctypes.c_int]
        u32.SetWindowLongW.argtypes = [vp, ctypes.c_int, ctypes.c_long]
        u32.SetWindowPos.argtypes = [vp, vp, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_uint]
        u32.GetWindowRect.argtypes = [vp, ctypes.POINTER(RECT)]
        g32.CreateCompatibleDC.restype = vp
        g32.CreateCompatibleDC.argtypes = [vp]
        g32.CreateDIBSection.restype = vp
        g32.CreateDIBSection.argtypes = [vp, vp, ctypes.c_uint, ctypes.POINTER(vp), vp, ctypes.c_uint32]
        g32.SelectObject.restype = vp
        g32.SelectObject.argtypes = [vp, vp]

        class SIZE(ctypes.Structure):
            _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]

        class BLEND(ctypes.Structure):
            _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte),
                        ("alpha", ctypes.c_ubyte), ("fmt", ctypes.c_ubyte)]

        class BMIH(ctypes.Structure):
            _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
                        ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                        ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                        ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]

        self.SIZE = SIZE
        u32.UpdateLayeredWindow.argtypes = [vp, vp, ctypes.POINTER(POINT), ctypes.POINTER(SIZE),
                                            vp, ctypes.POINTER(POINT), ctypes.c_uint32,
                                            ctypes.POINTER(BLEND), ctypes.c_uint32]
        self.root = root
        self.hwnd = None
        self.failed = 0
        self.pos = (-32000, -32000)
        root.update_idletasks()
        self.ensure_window()

        self.w, self.h = w, h
        bmi = BMIH(ctypes.sizeof(BMIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        self.screen_dc = u32.GetDC(None)
        self.mem_dc = g32.CreateCompatibleDC(self.screen_dc)
        self.bits = vp()
        self.bitmap = g32.CreateDIBSection(self.mem_dc, ctypes.byref(bmi), 0,
                                           ctypes.byref(self.bits), None, 0)
        g32.SelectObject(self.mem_dc, self.bitmap)
        self.blend = BLEND(0, 0, 255, 1)                    # AC_SRC_OVER, AC_SRC_ALPHA

    def ensure_window(self):
        """Tk may (re)create its top-level when first mapped, so look it up
        each frame and make sure it is layered, tool-window, no-activate."""
        hwnd = self.u32.GetAncestor(self.root.winfo_id(), 2)      # GA_ROOT
        ex = self.u32.GetWindowLongW(hwnd, -20)                   # GWL_EXSTYLE
        want = 0x80000 | 0x80 | 0x08000000                        # LAYERED | TOOLWINDOW | NOACTIVATE
        if (ex & want) != want:
            self.u32.SetWindowLongW(hwnd, -20, ex | want)
        self.hwnd = hwnd

    def show(self, img, x, y):
        self.ensure_window()
        data = img.tobytes("raw", "BGRa")                         # premultiplied BGRA
        ctypes.memmove(self.bits, data, len(data))
        ok = self.u32.UpdateLayeredWindow(self.hwnd, self.screen_dc,
                                          ctypes.byref(POINT(int(x), int(y))),
                                          ctypes.byref(self.SIZE(self.w, self.h)), self.mem_dc,
                                          ctypes.byref(POINT(0, 0)), 0,
                                          ctypes.byref(self.blend), 2)   # ULW_ALPHA
        if ok:
            self.pos = (int(x), int(y))
        else:
            self.failed += 1
        return bool(ok)

    def raise_top(self):
        if self.hwnd:
            # HWND_TOPMOST, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
            self.u32.SetWindowPos(self.hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x2 | 0x1 | 0x10)

    def rect(self):
        r = RECT()
        if self.hwnd:
            self.u32.GetWindowRect(self.hwnd, ctypes.byref(r))
        return r.l, r.t, r.r, r.b


# --------------------------------------------------------------------------- #
# UI art: fonts, bubble card, buttons, pills, particles
# --------------------------------------------------------------------------- #
_fonts = {}


def ui_font(kind, px):
    key = (kind, px)
    if key not in _fonts:
        names = {"regular": ["segoeui.ttf", "arial.ttf"],
                 "semibold": ["seguisb.ttf", "segoeuib.ttf", "arialbd.ttf"],
                 "bold": ["segoeuib.ttf", "seguisb.ttf", "arialbd.ttf"]}[kind]
        for n in names:
            try:
                _fonts[key] = ImageFont.truetype(n, px)
                break
            except OSError:
                continue
        else:
            _fonts[key] = ImageFont.load_default()
    return _fonts[key]


def fade(img, a):
    """Multiply an RGBA image's alpha by a (0..1)."""
    if a >= 0.999:
        return img
    out = img.copy()
    out.putalpha(img.getchannel("A").point(lambda v: int(v * a)))
    return out


class Art:
    """Cached UI pieces, all drawn supersampled and shown at physical size."""
    K = 4

    def __init__(self, scale):
        self.s = scale
        self.cache = {}

    # ---- primitives ----
    def canvas(self, w, h):
        k = self.K * self.s
        img = Image.new("RGBA", (max(1, round(w * k)), max(1, round(h * k))), NAVY + (0,))
        return img, ImageDraw.Draw(img, "RGBA"), k

    def finish(self, img, w, h):
        return img.resize((max(1, round(w * self.s)), max(1, round(h * self.s))), Image.LANCZOS)

    def text(self, img, xy, s, kind, px, fill, anchor="lm"):
        d = ImageDraw.Draw(img, "RGBA")
        d.text((xy[0] * self.s, xy[1] * self.s), s, font=ui_font(kind, round(px * self.s)),
               fill=fill, anchor=anchor)

    def shadow(self, size_l, box, radius, blur=5, alpha=46, dy=3):
        """Soft drop shadow for a rounded box (logical coords)."""
        s = self.s
        img = Image.new("RGBA", (round(size_l[0] * s), round(size_l[1] * s)), NAVY + (0,))
        ImageDraw.Draw(img).rounded_rectangle([box[0] * s, (box[1] + dy) * s, box[2] * s, (box[3] + dy) * s],
                                              radius=radius * s, fill=NAVY + (alpha,))
        return img.filter(ImageFilter.GaussianBlur(blur * s))

    # ---- icons (drawn into an existing supersampled canvas) ----
    @staticmethod
    def drop_shape(cx, cy, r, k):
        """Teardrop pointing up, centre of the round part at (cx, cy)."""
        pts = []
        for i in range(48):
            a = i / 48 * math.tau
            x, y = math.cos(a), math.sin(a)
            if y < 0:
                x *= (1 + y) ** 1.15
                y *= 1.55
            pts.append(((cx + x * r) * k, (cy + y * r) * k))
        return pts

    def icon_drop(self, d, cx, cy, r, k, fill=WATER, outline=True):
        if outline:
            d.polygon(self.drop_shape(cx, cy, r + 1.2, k), fill=NAVY)
        d.polygon(self.drop_shape(cx, cy, r, k), fill=fill)
        d.ellipse([(cx - r * 0.55) * k, (cy - r * 0.35) * k, (cx - r * 0.15) * k, (cy + r * 0.25) * k],
                  fill=mix(fill, WHITE, 0.75))

    def icon_cup(self, d, cx, cy, k):
        L = lambda *v: [a * k for a in v]
        d.rounded_rectangle(L(cx - 7.6, cy - 3.6, cx + 5.6, cy + 7.6), radius=3.6 * k, fill=NAVY)
        d.ellipse(L(cx + 1.6, cy - 1.6, cx + 10.6, cy + 5.6), fill=NAVY)
        d.ellipse(L(cx + 4.4, cy + 0.6, cx + 8.2, cy + 3.6), fill=WARM_LIGHT)
        d.rounded_rectangle(L(cx - 6.2, cy - 2.2, cx + 4.2, cy + 6.2), radius=2.6 * k, fill=WARM)
        d.rectangle(L(cx - 6.2, cy - 2.2, cx + 4.2, cy - 0.2), fill=(255, 226, 150))
        for sx in (-3.4, 0.6):
            d.line([((cx + sx + 0.8 * math.sin(t * 0.9)) * k, (cy - 5.2 - t) * k) for t in range(0, 6)],
                   fill=NAVY, width=round(1.3 * k), joint="curve")

    def icon_check(self, d, x, y, k, col):
        d.line([(x * k, (y + 0.4) * k), ((x + 3.2) * k, (y + 3.4) * k), ((x + 8.6) * k, (y - 3.2) * k)],
               fill=col, width=round(2.0 * k), joint="curve")

    # ---- the reminder card ----
    CARD = (18, 18, 242, 128)        # logical box inside the window
    BTN_H = 28

    def card_layout(self, kind):
        x1, y1, x2, y2 = self.CARD
        by = y1 + 70
        snooze = (x1 + 14, by, x1 + 14 + 92, by + self.BTN_H)
        done = (x2 - 14 - 96, by, x2 - 14, by + self.BTN_H)
        return {"done": done, "snooze": snooze}

    def card_base(self, W, H, kind, count, goal, tail_x):
        key = ("card", kind, count, goal, round(tail_x))
        if key in self.cache:
            return self.cache[key]
        x1, y1, x2, y2 = self.CARD
        out = self.shadow((W, H), (x1, y1, x2, y2), 18, blur=6, alpha=52, dy=4)
        img, d, k = self.canvas(W, H)
        L = lambda *v: [a * k for a in v]
        tx = clamp(tail_x, x1 + 34, x2 - 34)
        # curved little tail, outlined by drawing it in navy then white, slightly inset
        tail_pts = quad((tx + 8, y2 - 6), (tx + 3, y2 + 6), (tx - 4, y2 + 15), 8) + \
            quad((tx - 4, y2 + 15), (tx - 4, y2 + 5), (tx - 11, y2 - 6), 8)
        g = 1.6
        d.rounded_rectangle(L(x1 - g, y1 - g, x2 + g, y2 + g), radius=(18 + g) * k, fill=NAVY)
        d.polygon([(x * k, y * k) for x, y in tail_pts], fill=NAVY)
        d.line([(x * k, y * k) for x, y in tail_pts], fill=NAVY, width=round(g * 2 * k), joint="curve")
        d.rounded_rectangle(L(x1, y1, x2, y2), radius=18 * k, fill=WHITE)
        inner = quad((tx + 6.2, y2 - 3), (tx + 1.6, y2 + 5.5), (tx - 3.2, y2 + 11.6), 8) + \
            quad((tx - 3.2, y2 + 11.6), (tx - 3.0, y2 + 3.5), (tx - 9.4, y2 - 3), 8)
        d.polygon([(x * k, y * k) for x, y in inner], fill=WHITE)

        # header badge
        bx, byy = x1 + 28, y1 + 27
        light = WATER_LIGHT if kind == "water" else WARM_LIGHT
        d.ellipse(L(bx - 16, byy - 16, bx + 16, byy + 16), fill=light)
        if kind == "water":
            self.icon_drop(d, bx, byy + 2.6, 6.2, k)
        else:
            self.icon_cup(d, bx - 1.2, byy + 0.6, k)

        # water meter
        if kind == "water":
            n = min(goal, 12)
            gap = min(13.0, 150 / max(1, n))
            for i in range(n):
                cx = x1 + 56 + i * gap
                filled = i < count
                self.icon_drop(d, cx, y1 + 55.5, 3.3, k, fill=WATER if filled else (233, 238, 250))
        img = self.finish(img, W, H)
        out.alpha_composite(img)

        # crisp text at native resolution
        if kind == "water":
            self.text(out, (x1 + 52, y1 + 19), "Did you drink water?", "semibold", 14.5, TEXT)
            sub = f"{count} of {goal} glasses today" if count < goal else f"Goal reached — {count} glasses!"
            self.text(out, (x1 + 52, y1 + 37), sub, "regular", 11.5, MUTED)
            if goal > 12:
                self.text(out, (x2 - 16, y1 + 55), f"{count}/{goal}", "semibold", 10, MUTED, "rm")
        else:
            self.text(out, (x1 + 52, y1 + 19), "Time for a break", "semibold", 14.5, TEXT)
            self.text(out, (x1 + 52, y1 + 37), "Stand up, stretch and", "regular", 11.5, MUTED)
            self.text(out, (x1 + 52, y1 + 52), "rest your eyes a moment.", "regular", 11.5, MUTED)
        if len(self.cache) > 80:
            self.cache.clear()
        self.cache[key] = out
        return out

    def button(self, label, primary, state, icon=False):
        """state: 'idle' | 'hover' | 'down'. Returns (image, dy logical)."""
        key = ("btn", label, primary, state, icon)
        if key in self.cache:
            return self.cache[key]
        w = 96 if primary else 92
        h = self.BTN_H
        pad = 3
        img, d, k = self.canvas(w + 2 * pad, h + 2 * pad + 2)
        L = lambda *v: [a * k for a in v]
        down = state == "down"
        lift = 0 if down else 2.2
        top = pad + (2.2 - lift)
        if primary:
            base = {"idle": (52, 70, 128), "hover": (66, 86, 150), "down": (44, 60, 112)}[state]
            lip = (24, 34, 66)
        else:
            base = {"idle": WHITE, "hover": (240, 244, 254), "down": (230, 236, 250)}[state]
            lip = NAVY
        r = h / 2
        if lift:
            d.rounded_rectangle(L(pad, pad + 2.2, pad + w, pad + 2.2 + h), radius=r * k, fill=lip)
        d.rounded_rectangle(L(pad, top, pad + w, top + h), radius=r * k, fill=NAVY)
        d.rounded_rectangle(L(pad + 1.5, top + 1.5, pad + w - 1.5, top + h - 1.5), radius=(r - 1.5) * k,
                            fill=base)
        if primary:   # glossy top highlight
            d.rounded_rectangle(L(pad + 7, top + 3.2, pad + w - 7, top + 8), radius=2.4 * k,
                                fill=mix(base, WHITE, 0.13 if state != "down" else 0.07))
        fg = WHITE if primary else TEXT
        f = ui_font("semibold", round(12.5 * self.s))
        tw = f.getlength(label) / self.s
        ic = 13 if icon else 0
        x0 = pad + (w - tw - ic) / 2
        if icon:
            self.icon_check(d, x0, top + h / 2, k, fg)
        out = self.finish(img, w + 2 * pad, h + 2 * pad + 2)
        self.text(out, (x0 + ic, top + h / 2 - 0.5), label, "semibold", 12.5, fg)
        self.cache[key] = (out, pad)
        return self.cache[key]

    # ---- pill (short status text) ----
    def pill(self, text, accent=None):
        key = ("pill", text, accent)
        if key in self.cache:
            return self.cache[key]
        f = ui_font("semibold", round(12 * self.s))
        tw = f.getlength(text) / self.s
        dot = 12 if accent else 0
        w, h, m = tw + 22 + dot, 24, 6
        out = self.shadow((w + 2 * m, h + 2 * m), (m, m, m + w, m + h), h / 2, blur=3, alpha=40, dy=2)
        img, d, k = self.canvas(w + 2 * m, h + 2 * m)
        L = lambda *v: [a * k for a in v]
        d.rounded_rectangle(L(m - 1.4, m - 1.4, m + w + 1.4, m + h + 1.4), radius=(h / 2 + 1.4) * k, fill=NAVY)
        d.rounded_rectangle(L(m, m, m + w, m + h), radius=h / 2 * k, fill=WHITE)
        if accent:
            d.ellipse(L(m + 10, m + h / 2 - 3.5, m + 17, m + h / 2 + 3.5), fill=accent)
        out.alpha_composite(self.finish(img, w + 2 * m, h + 2 * m))
        self.text(out, (m + 11 + dot, m + h / 2 - 0.5), text, "semibold", 12, TEXT)
        self.cache[key] = out
        return out

    # ---- particle sprites ----
    def sprite(self, kind, color=None):
        key = ("sp", kind, color)
        if key in self.cache:
            return self.cache[key]
        size = {"dust": 14, "confetti": 8, "drop": 14, "heart": 14, "sparkle": 14, "bang": 22,
                "z": 14, "shadow": 40}[kind]
        img, d, k = self.canvas(size, size)
        c = size / 2
        L = lambda *v: [a * k for a in v]
        if kind == "dust":
            d.ellipse(L(1, 1, size - 1, size - 1), fill=NAVY + (150,))
            d.ellipse(L(2.3, 2.3, size - 2.3, size - 2.3), fill=WHITE)
        elif kind == "confetti":
            d.rounded_rectangle(L(0.5, 2, size - 0.5, size - 2), radius=1 * k, fill=color)
        elif kind == "drop":
            self.icon_drop(d, c, c + 2, 3.8, k)
        elif kind == "heart":
            def heart(r):
                pts = []
                for i in range(64):
                    t = i / 64 * math.tau
                    x = 16 * math.sin(t) ** 3
                    y = -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))
                    pts.append(((c + x * r) * k, (c + y * r + 0.6) * k))
                return pts
            d.polygon(heart(0.36), fill=NAVY)
            d.polygon(heart(0.29), fill=(246, 130, 150))
        elif kind == "sparkle":
            def star(r, ri):
                pts = []
                for i in range(8):
                    a = i / 8 * math.tau - math.pi / 2
                    rr = r if i % 2 == 0 else ri
                    pts.append(((c + rr * math.cos(a)) * k, (c + rr * math.sin(a)) * k))
                return pts
            d.polygon(star(6.6, 2.4), fill=NAVY)
            d.polygon(star(5.0, 1.5), fill=WARM)
        elif kind == "bang":
            d.rounded_rectangle(L(c - 2.4, 2, c + 2.4, 14.5), radius=2.4 * k, fill=NAVY)
            d.ellipse(L(c - 2.5, 16, c + 2.5, 21), fill=NAVY)
            d.rounded_rectangle(L(c - 1.1, 3.3, c + 1.1, 13.2), radius=1.1 * k, fill=(255, 120, 110))
        elif kind == "z":
            d.line(L(3, 3.5, 11, 3.5, 3, 11, 11, 11), fill=NAVY, width=round(2.0 * k), joint="curve")
        elif kind == "shadow":
            pass
        if kind == "shadow":
            s = self.s
            out = Image.new("RGBA", (round(size * s), round(10 * s)), NAVY + (0,))
            ImageDraw.Draw(out).ellipse([4 * s, 3 * s, (size - 4) * s, 7.5 * s], fill=NAVY + (70,))
            out = out.filter(ImageFilter.GaussianBlur(1.6 * s))
        else:
            out = self.finish(img, size, size)
        self.cache[key] = out
        return out


def draw_glass(level=0.62, wave=0.0):
    """A little glass of water (logical 20x26 px) at physical resolution."""
    ss = 3
    k = S * ss
    img = Image.new("RGBA", (round(20 * S) * ss, round(26 * S) * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    P = lambda x, y: (x * k, y * k)
    x1, x2, top, bot, inset, lw = 2.5, 17.5, 3.0, 24.0, 1.6, 1.5
    d.polygon([P(x1, top), P(x2, top), P(x2 - inset, bot), P(x1 + inset, bot)], fill=NAVY + (255,))
    d.polygon([P(x1 + lw, top + 0.2), P(x2 - lw, top + 0.2), P(x2 - inset - lw * 0.8, bot - lw),
               P(x1 + inset + lw * 0.8, bot - lw)], fill=(236, 246, 255, 255))
    if level > 0.02:
        wy = bot - lw - (bot - top - 2.5) * level
        pts = [P(lerp(x1 + lw + 0.2, x2 - lw - 0.2, i / 12), wy + math.sin(i / 12 * 5 + wave) * 0.7)
               for i in range(13)]
        pts += [P(x2 - inset - lw * 0.8, bot - lw), P(x1 + inset + lw * 0.8, bot - lw)]
        d.polygon(pts, fill=WATER + (255,))
    d.line([P(x1 + 3.6, top + 3.5), P(x1 + 4.4, bot - 5)], fill=(255, 255, 255, 230),
           width=max(1, int(1.4 * k)))
    return img.reduce(ss)


def draw_cup(steam=0.0):
    """A warm mug with wisps of steam (logical 26x28 px)."""
    ss = 3
    k = S * ss
    img = Image.new("RGBA", (round(26 * S) * ss, round(28 * S) * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    B = lambda *v: [a * k for a in v]
    d.ellipse(B(13.5, 13, 23, 21.5), outline=NAVY + (255,), width=int(1.8 * k))
    d.rounded_rectangle(B(3, 11, 18, 26), radius=3.2 * k, fill=NAVY + (255,))
    d.rounded_rectangle(B(4.5, 12.5, 16.5, 24.5), radius=2 * k, fill=(255, 238, 214, 255))
    d.rectangle(B(4.5, 12.5, 16.5, 15), fill=(156, 98, 62, 255))
    d.ellipse(B(7, 17, 9.5, 19.5), fill=(255, 150, 162, 255))
    for i, x in enumerate((7.5, 12.5)):
        pts = [((x + math.sin(j / 9 * 5 + steam + i * 2) * 1.4) * k, (9.5 - j / 9 * 8) * k) for j in range(10)]
        d.line(pts, fill=(150, 160, 190, 200), width=int(1.3 * k), joint="curve")
    return img.reduce(ss)


class Particle:
    __slots__ = ("kind", "x", "y", "vx", "vy", "g", "life", "max", "size", "color", "rot", "vr", "drag")

    def __init__(self, kind, x, y, vx, vy, g, life, size=1.0, color=None, vr=0.0, drag=0.0):
        self.kind, self.x, self.y, self.vx, self.vy, self.g = kind, x, y, vx, vy, g
        self.life = self.max = life
        self.size, self.color, self.rot, self.vr, self.drag = size, color, random.uniform(0, 360), vr, drag


# --------------------------------------------------------------------------- #
# the app
# --------------------------------------------------------------------------- #
W, H = 260, 214            # overlay window size (logical px)
GROUND = H - 5             # feet line inside the window
DUCK_ZOOM = 1.1            # duck drawing size (1.0 = original art size)
DUCK_ROOM = 90             # space the duck needs above its feet
GRAVITY = 1900.0           # logical px / s^2
WALK_SPEED, RUN_SPEED, EXIT_SPEED = 72.0, 270.0, 320.0
ACCEL, DECEL = 1300.0, 1000.0
FPS = 60


class Duck:
    def __init__(self):
        self.cfg = load_config()
        save_config(self.cfg)
        self.schedule = Schedule(self.cfg)

        setup_dpi()
        self.PW, self.PH = round(W * S), round(H * S)
        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.geometry(f"{self.PW}x{self.PH}+-32000+-32000")
        self.root.report_callback_exception = self._tk_error
        self.c = tk.Canvas(self.root, width=self.PW, height=self.PH, highlightthickness=0, bd=0)
        self.c.pack()

        self.painter = DuckPainter(S * DUCK_ZOOM)
        self.art = Art(S)
        self.win = LayeredWindow(self.root, self.PW, self.PH)
        try:
            ctypes.windll.winmm.timeBeginPeriod(1)
        except Exception:
            pass

        # ---- world state (logical px) ----
        self.refresh_area()
        self.x = self.wl - 80.0
        self.air = 0.0
        self.vair = 0.0
        self.vx = 0.0
        self.ax = 0.0
        self.goal_x = None
        self.max_speed = RUN_SPEED
        self.dir = 1
        self.phase = 0.0

        # ---- springs (secondary motion) ----
        self.facing = Spring(1, k=520, zeta=0.85)
        self.lean = Spring(0, k=170, zeta=0.5)
        self.squash = Spring(1, k=520, zeta=0.3)
        self.head = Spring(0, k=210, zeta=0.42)
        self.head_dy = Spring(0, k=320, zeta=0.4)
        self.wing = Spring(0, k=520, zeta=0.5)
        self.tail = Spring(0, k=260, zeta=0.3)
        self.tuft = Spring(0, k=160, zeta=0.2)
        self.bill = Spring(0, k=900, zeta=0.6)
        self.gait = Spring(0, k=140, zeta=1.0)
        self.look_x = Spring(0, k=160, zeta=0.8)
        self.look_y = Spring(0, k=160, zeta=0.8)
        self.bubble = Spring(0, k=420, zeta=0.52)
        self.squash_hold = 1.0
        self.lean_bias = 0.0
        self.flapping = False
        self.flap_until = 0.0
        self.wag_until = 0.0
        self.bill_until = 0.0
        self.expr = None
        self.expr_until = 0.0
        self.extra_wing = 0.0
        self.extra_head = 0.0
        self.prop = None                # glass / mug beside the duck during a reminder
        self.next_blink = time.perf_counter() + 2.5
        self.blink_at = -1.0
        self.double_blink = False

        # ---- behaviour ----
        self.mode = "hidden"            # hidden | entering | present | leaving
        self.reminder = None            # kind currently being asked about
        self.queue = []                 # kinds waiting to be asked
        self.script = None
        self.script_wait = 0.0
        self.interruptible = True
        self.visit_end = 0.0
        self.bubble_on = False
        self.bubble_kind = None
        self.timers = []
        self.particles = []
        self.toast = None               # (text, accent, born, life)

        # ---- input ----
        self.hover = None
        self.pressed = None
        self.btn_rects = {}             # name -> physical rect inside the window
        self.press = None               # (cursor x, y) when the duck was pressed
        self.dragging = False
        self.grab = (0.0, 0.0)
        self.drag_hist = collections.deque(maxlen=6)
        self.last_frame = None
        self.win_xy = (0, 0)            # window top-left, logical

        self.cmds = collections.deque()  # commands from the tray thread
        self.tray = None
        self.quitting = False
        self.next_tray = 0.0
        self.next_topmost = 0.0
        self.next_busy_check = 0.0
        self.busy = False
        self.last_t = time.perf_counter()
        self.last_awake = time.monotonic()   # detects the PC sleeping
        self.frame_ms = collections.deque(maxlen=120)

        self.build_menu()
        self.bind_events()
        self.root.update()              # map once; never withdraw (breaks layering)
        self.blank = Image.new("RGBA", (self.PW, self.PH), (0, 0, 0, 0))
        self.win.show(self.blank, -32000, -32000)
        self.start_tray()
        self.root.after(16, self.tick)

    # ================================================================== #
    # public helpers (also used by the tests)
    # ================================================================== #
    @property
    def visible(self):
        return self.mode != "hidden"

    def buttons_ready(self):
        return self.reminder is not None and self.bubble_on and self.bubble.x > 0.97 and bool(self.btn_rects)

    def button_center(self, name):
        """Centre of a reminder button in window (physical) pixels."""
        x1, y1, x2, y2 = self.btn_rects[name]
        return (x1 + x2) // 2, (y1 + y2) // 2

    def trigger(self, kind):
        """Queue a reminder (it will run in if hidden)."""
        if kind in KINDS and kind != self.reminder and kind not in self.queue:
            self.queue.append(kind)

    # ================================================================== #
    # geometry
    # ================================================================== #
    def refresh_area(self):
        l, t, r, b = work_area()
        self.wl, self.wt, self.wr, self.wb = l / S, t / S, r / S, b / S

    # ================================================================== #
    # input
    # ================================================================== #
    def bind_events(self):
        c = self.c
        c.bind("<ButtonPress-1>", self.on_down)
        c.bind("<ButtonRelease-1>", self.on_up)
        c.bind("<Motion>", self.on_motion)
        c.bind("<Leave>", lambda e: self.set_hover(None))
        c.bind("<Button-3>", self.popup_menu)

    def button_at(self, px, py):
        if not self.buttons_ready():
            return None
        for name, (x1, y1, x2, y2) in self.btn_rects.items():
            if x1 <= px <= x2 and y1 <= py <= y2:
                return name
        return None

    def duck_at(self, px, py):
        f = self.last_frame
        if f is None or not (0 <= px < f.width and 0 <= py < f.height):
            return False
        if self.bubble.x > 0.05:
            x1, y1, x2, y2 = Art.CARD
            if x1 * S <= px <= x2 * S and y1 * S <= py <= (y2 + 16) * S:
                return False
        return f.getpixel((int(px), int(py)))[3] > 40

    def set_hover(self, what):
        if what != self.hover:
            self.hover = what
            try:
                self.c.config(cursor="hand2" if what else "")
            except tk.TclError:
                pass

    def on_motion(self, e):
        if self.press and not self.dragging:
            cx, cy = cursor_pos()
            if abs(cx - self.press[0]) + abs(cy - self.press[1]) > 6 * S:
                self.start_drag()
        if not self.dragging:
            b = self.button_at(e.x, e.y)
            self.set_hover(b or ("duck" if self.duck_at(e.x, e.y) else None))

    def on_down(self, e):
        b = self.button_at(e.x, e.y)
        if b:
            self.pressed = b
            return
        if self.duck_at(e.x, e.y) and self.mode in ("present", "entering", "leaving"):
            self.press = cursor_pos()

    def on_up(self, e):
        if self.pressed:
            b, self.pressed = self.pressed, None
            if self.button_at(e.x, e.y) == b:
                self.answer(b)
            return
        if self.dragging:
            self.end_drag()
        elif self.press:
            self.poke()
        self.press = None

    def start_drag(self):
        self.dragging = True
        cx, cy = cursor_pos()
        self.grab = (cx / S - self.x, cy / S - (self.wb - self.air))
        self.goal_x = None
        self.vx = 0
        self.drag_hist.clear()
        self.say(random.choice(["Whoa!", "Wheee!", "Up we go!", "Put me down!"]), life=1.3)
        self.flap_until = time.perf_counter() + 30
        self.bill.target = 0.7

    def end_drag(self):
        self.dragging = False
        self.press = None
        self.flap_until = time.perf_counter() + 0.25
        self.bill.target = 0
        h = list(self.drag_hist)
        if len(h) >= 2 and h[-1][2] - h[0][2] > 0.01:
            dt = h[-1][2] - h[0][2]
            self.vx = clamp((h[-1][0] - h[0][0]) / dt, -900, 900)
            self.vair = clamp(-(h[-1][1] - h[0][1]) / dt, -900, 900)
        else:
            self.vx = self.vair = 0.0

    def poke(self):
        now = time.perf_counter()
        if self.cfg["sound"]:
            quack(1, 1.08)
        self.bill_until = now + 0.25
        self.expr, self.expr_until = "happy", now + 0.9
        self.hop(13)
        for _ in range(3):
            self.emit("heart", spread=14)
        self.wag_until = now + 1.0
        if self.reminder is None and not self.dragging:
            self.say(self.stats_line(), life=2.6, accent=WATER)
            self.visit_end = max(self.visit_end, now + 3.5)

    # ================================================================== #
    # menus & tray
    # ================================================================== #
    def stats_line(self):
        n, g = self.cfg["water_count"], self.cfg["daily_goal"]
        if self.schedule.paused:
            return f"{n}/{g} glasses · reminders paused"
        m = max(0, math.ceil(self.schedule.remaining("water") / 60))
        return f"{n}/{g} glasses · next in {m} min"

    def build_menu(self):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="Remind me to drink now", command=lambda: self.trigger("water"))
        m.add_command(label="Remind me to take a break now", command=lambda: self.trigger("break"))
        m.add_command(label="Log a glass of water (+1)", command=self.log_glass)
        m.add_separator()
        m.add_command(label="Go hide", command=self.go_hide)
        m.add_command(label="Quit Waddle", command=self.quit)
        self.menu = m

    def popup_menu(self, e):
        x, y = cursor_pos()
        try:
            self.menu.tk_popup(x, y)
        finally:
            self.menu.grab_release()

    def start_tray(self):
        try:
            import pystray
        except Exception:
            return

        def cmd(*c):
            return lambda icon, item: self.cmds.append(c)

        def every(key, values, unit="min"):
            return pystray.Menu(*[
                pystray.MenuItem(f"Every {v} {unit}" if unit == "min" else f"{v} glasses",
                                 cmd("set", key, v), radio=True,
                                 checked=lambda item, v=v: self.cfg[key] == v)
                for v in values])

        def status(item):
            return f"Today: {self.cfg['water_count']} of {self.cfg['daily_goal']} glasses"

        menu = pystray.Menu(
            pystray.MenuItem(status, None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Show Waddle", cmd("show"), default=True),
            pystray.MenuItem("Remind me to drink now", cmd("water")),
            pystray.MenuItem("Remind me to take a break now", cmd("break")),
            pystray.MenuItem("Log a glass of water (+1)", cmd("drank")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Water reminder", every("water_minutes", WATER_CHOICES)),
            pystray.MenuItem("Break reminder", every("break_minutes", BREAK_CHOICES)),
            pystray.MenuItem("Daily goal", every("daily_goal", GOAL_CHOICES, unit="glasses")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Pause reminders", cmd("pause"), checked=lambda item: self.schedule.paused),
            pystray.MenuItem("Quack sound", cmd("sound"), checked=lambda item: self.cfg["sound"]),
            pystray.MenuItem("Start with Windows", cmd("startup"), checked=lambda item: startup_enabled()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Waddle", cmd("quit")),
        )
        try:
            self.tray = pystray.Icon("waddle", tray_icon_image(), APP_NAME, menu)
            self.tray.run_detached()
        except Exception:
            log_error("tray")
            self.tray = None

    def refresh_tray(self, force=False):
        now = time.monotonic()
        if not self.tray or (not force and now < self.next_tray):
            return
        self.next_tray = now + 15
        sch = self.schedule
        if sch.paused:
            title = f"Waddle · paused\n{self.cfg['water_count']}/{self.cfg['daily_goal']} glasses today"
        else:
            w = max(0, math.ceil(sch.remaining("water") / 60))
            b = max(0, math.ceil(sch.remaining("break") / 60))
            title = (f"Waddle · {self.cfg['water_count']}/{self.cfg['daily_goal']} glasses today\n"
                     f"Water in {w} min · break in {b} min")
        try:
            self.tray.title = title
            self.tray.update_menu()
        except Exception:
            pass

    def handle_cmds(self):
        while self.cmds:
            c = self.cmds.popleft()
            name = c[0]
            if name == "show":
                self.show_visit()
            elif name in KINDS:
                self.trigger(name)
            elif name == "drank":
                self.log_glass()
            elif name == "set":
                self.set_option(c[1], c[2])
            elif name == "pause":
                self.toggle_pause()
            elif name == "sound":
                self.cfg["sound"] = not self.cfg["sound"]
                save_config(self.cfg)
            elif name == "startup":
                set_startup(not startup_enabled())
            elif name == "quit":
                self.quit()
                return
            self.refresh_tray(force=True)

    def set_option(self, key, value):
        self.cfg[key] = value
        save_config(self.cfg)
        if key == "water_minutes":
            self.schedule.restart("water")
        elif key == "break_minutes":
            self.schedule.restart("break")

    def toggle_pause(self):
        if self.schedule.paused:
            self.schedule.resume()
        else:
            self.schedule.pause()
            self.queue.clear()
            if self.visible:
                self.reminder = None
                self.bubble_on = False
                self.say("Shh — reminders paused", life=1.6)
                self.run_script(self.script_leave(delay=1.0))

    def quit(self):
        if self.quitting:
            return
        self.quitting = True
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        try:
            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _tk_error(self, *args):
        log_error("tk callback")

    # ================================================================== #
    # reminders
    # ================================================================== #
    def check_day(self):
        if self.cfg["water_day"] != today():
            self.cfg.update(water_day=today(), water_count=0, break_count=0)
            save_config(self.cfg)

    def log_glass(self):
        """Tray / menu: logged a glass outside a reminder."""
        if self.reminder == "water":
            self.answer("done")
            return
        self.check_day()
        self.cfg["water_count"] += 1
        save_config(self.cfg)
        self.schedule.restart("water")
        if "water" in self.queue:
            self.queue.remove("water")
        if self.visible:
            self.celebrate(small=True)
            self.say(f"+1 glass · {self.cfg['water_count']}/{self.cfg['daily_goal']}", accent=WATER)

    def answer(self, action):
        """'done' or 'snooze' for the reminder currently shown."""
        kind = self.reminder
        if kind is None:
            return
        self.reminder = None
        self.bubble_on = False
        self.hover = self.pressed = None
        self.c.config(cursor="")
        if kind in self.queue:
            self.queue.remove(kind)
        if action == "done":
            self.check_day()
            self.cfg[f"{kind}_count"] += 1
            save_config(self.cfg)
            self.schedule.restart(kind)
            self.run_script(self.script_done(kind))
        else:
            self.schedule.snooze(kind)
            self.run_script(self.script_snooze())
        self.refresh_tray(force=True)

    def go_hide(self):
        if self.reminder:
            self.answer("snooze")
        elif self.visible:
            self.run_script(self.script_leave())

    def show_visit(self):
        if self.mode == "hidden":
            self.enter()
        elif self.reminder is None and self.interruptible:
            self.run_script(self.script_visit(greet=self.mode == "leaving"))
        else:
            self.hop(12)

    # ================================================================== #
    # scripted behaviour (generators that yield a wait time or a condition)
    # ================================================================== #
    def run_script(self, gen):
        self.script = gen
        self.script_wait = 0.0
        self.interruptible = False

    def step_script(self, dt):
        if self.script is None or self.dragging:
            return
        w = self.script_wait
        if callable(w):
            if not w():
                return
        else:
            w -= dt
            if w > 0:
                self.script_wait = w
                return
        try:
            nxt = next(self.script)
        except StopIteration:
            self.script = None
            return
        self.script_wait = 0.0 if nxt is None else nxt

    def arrived(self):
        return self.goal_x is None and self.air <= 0

    def walk_to(self, x, speed):
        self.goal_x = clamp(x, self.wl + W / 2 - 30, self.wr - W / 2 + 30) if self.mode == "present" else x
        self.max_speed = speed

    def enter(self):
        """Run in from a screen edge."""
        self.refresh_area()
        from_left = random.random() < 0.5
        span = self.wr - self.wl
        self.x = self.wl - 70 if from_left else self.wr + 70
        self.dir = 1 if from_left else -1
        self.facing.snap(self.dir)
        self.air = self.vair = self.vx = 0.0
        for s in (self.lean, self.head, self.head_dy, self.wing, self.tail, self.tuft, self.bill):
            s.snap(0)
        self.squash.snap(1)
        self.bubble.snap(0)
        self.particles.clear()
        self.toast = None
        self.mode = "entering"
        inset = span * random.uniform(0.2, 0.36)
        goal = self.wl + inset if from_left else self.wr - inset
        self.goal_x = clamp(goal, self.wl + W / 2, self.wr - W / 2)
        self.max_speed = RUN_SPEED
        self.run_script(self.script_arrive())
        self.win.raise_top()

    def script_arrive(self):
        self.interruptible = False
        yield self.arrived
        self.mode = "present"
        if self.queue:
            self.run_script(self.script_reminder(self.queue.pop(0)))
        else:
            self.run_script(self.script_visit(greet=True))
        yield 0

    def script_reminder(self, kind):
        self.interruptible = False
        self.mode = "present"
        self.reminder = kind
        if self.goal_x is not None or abs(self.vx) > 5:     # come to a stop first
            stop = self.x + self.vx * abs(self.vx) / (2 * DECEL)
            self.walk_to(stop, max(abs(self.vx), WALK_SPEED))
            yield self.arrived
        mid = (self.wl + self.wr) / 2
        self.dir = 1 if self.x < mid else -1
        yield 0.14
        # "Hey!" - hop with a flap and a little exclamation
        self.hop(17)
        self.flap_until = time.perf_counter() + 0.45
        self.bill_until = time.perf_counter() + 0.3
        self.emit("bang")
        if self.cfg["sound"]:
            quack(2)
        yield 0.36
        self.bubble_on = True
        self.expr = None
        px = self.x + self.dir * 30
        if not (self.wl + 20 < px < self.wr - 20):
            px = self.x - self.dir * 30
        self.prop = {"kind": kind, "x": px, "alpha": 0.0, "level": 0.7, "drink": False}
        gestures = ["hop", "wave", "look", "tap", "tilt", "point", "march",
                    "sip" if kind == "water" else "stretch"]
        while True:
            yield random.uniform(3.2, 5.5)
            if self.dragging or self.air > 0:
                continue
            g = random.choice(gestures)
            now = time.perf_counter()
            if g == "hop":
                self.hop(9)
                self.flap_until = now + 0.3
            elif g == "wave":
                self.extra_wing = 1.0
                self.timer(0.9, lambda: setattr(self, "extra_wing", 0.0))
            elif g == "look":
                self.extra_head = -10
                self.timer(0.8, lambda: setattr(self, "extra_head", 0.0))
            elif g == "tap":
                self.bill_until = now + 0.18
                self.wag_until = now + 0.8
            elif g == "tilt":
                self.extra_head = 9
                self.timer(0.7, lambda: setattr(self, "extra_head", 0.0))
            elif g == "point":                      # gesture up at the question
                self.extra_wing = 1.2
                self.extra_head = -12
                self.timer(1.0, lambda: (setattr(self, "extra_wing", 0.0), setattr(self, "extra_head", 0.0)))
            elif g == "march":                      # little steps on the spot
                for i in range(3):
                    self.timer(i * 0.32, lambda: self.hop(5))
            elif g == "sip":                        # lean toward the glass
                self.extra_head = 12
                self.bill_until = now + 0.3
                self.timer(0.8, lambda: setattr(self, "extra_head", 0.0))
            elif g == "stretch":                    # demonstrate the break
                self.expr, self.expr_until = "happy", now + 1.0
                self.squash_hold = 1.14
                self.extra_wing = 1.25
                self.timer(0.9, lambda: (setattr(self, "squash_hold", 1.0), setattr(self, "extra_wing", 0.0)))

    def script_done(self, kind):
        self.interruptible = False
        now = time.perf_counter()
        yield 0.12
        if kind == "water":
            if self.prop and self.prop["kind"] == "water":
                self.prop["drink"] = True
            n, g = self.cfg["water_count"], self.cfg["daily_goal"]
            goal = n == g
            self.celebrate(big=goal)
            self.say("Daily goal reached!" if goal else f"+1 glass · {n}/{g} today",
                     accent=WATER, life=1.9)
            if self.cfg["sound"]:
                quack(1, 1.2)
            yield 0.55
            self.hop(14)
            self.flap_until = time.perf_counter() + 0.4
            yield 0.75 if not goal else 1.2
        else:
            # big stretch: tall, wings up, happy eyes
            self.expr, self.expr_until = "happy", now + 1.6
            self.squash_hold = 1.16
            self.extra_wing = 1.25
            self.say("Nice stretch!", accent=WARM, life=1.8)
            for _ in range(5):
                self.emit("sparkle", spread=26)
            yield 0.75
            self.squash_hold = 1.0
            self.extra_wing = 0.0
            self.hop(10)
            yield 0.6
        yield from self.next_or_leave()

    def script_snooze(self):
        self.interruptible = False
        now = time.perf_counter()
        yield 0.1
        self.expr, self.expr_until = "sleepy", now + 1.1
        self.say(f"Okay — back in {self.cfg['snooze_minutes']} min", life=1.7)
        self.emit("z")
        for i in range(2):     # sleepy nod
            self.extra_head = 13
            yield 0.2
            self.extra_head = 0
            yield 0.2
        yield 0.25
        yield from self.next_or_leave()

    def next_or_leave(self):
        if self.queue:
            self.run_script(self.script_reminder(self.queue.pop(0)))
            yield 0
        else:
            yield from self.script_leave()

    def script_visit(self, greet=True):
        self.interruptible = False
        self.mode = "present"
        if self.goal_x is not None or abs(self.vx) > 5:
            stop = self.x + self.vx * abs(self.vx) / (2 * DECEL)
            self.walk_to(stop, max(abs(self.vx), WALK_SPEED))
            yield self.arrived
        self.interruptible = True
        if greet:
            mid = (self.wl + self.wr) / 2
            self.dir = 1 if self.x < mid else -1
            yield 0.12
            self.hop(12)
            self.extra_wing = 1.0
            self.timer(0.8, lambda: setattr(self, "extra_wing", 0.0))
            if self.cfg["sound"]:
                quack(1)
            self.bill_until = time.perf_counter() + 0.2
            self.say(f"Hi! {self.cfg['water_count']}/{self.cfg['daily_goal']} glasses today", accent=WATER,
                     life=2.6)
            yield 1.4
        self.visit_end = time.perf_counter() + random.uniform(6.5, 9.0)
        while time.perf_counter() < self.visit_end:
            r = random.random()
            if r < 0.45:
                off = random.choice([-1, 1]) * random.uniform(50, 140)
                self.walk_to(self.x + off, WALK_SPEED)
                yield self.arrived
            elif r < 0.6:
                self.hop(random.uniform(8, 15))
            elif r < 0.75:
                self.dir = -self.dir
            elif r < 0.88:
                self.extra_head = 18                       # preen
                self.bill_until = time.perf_counter() + 0.5
                yield 0.6
                self.extra_head = 0
            else:
                self.wag_until = time.perf_counter() + 1.2
            yield random.uniform(0.6, 1.6)
        yield from self.script_leave()

    def script_leave(self, delay=0.0):
        self.interruptible = False
        self.bubble_on = False
        if delay:
            yield delay
        self.interruptible = True
        self.mode = "leaving"
        centre = self.x
        to_left = (centre - self.wl) < (self.wr - centre)
        self.dir = -1 if to_left else 1
        self.say(random.choice(["Bye!", "See ya!", "Quack!", "Off I go!"]), life=1.2)
        yield 0.2                                    # turn
        self.squash_hold = 0.84                      # anticipation crouch
        self.lean_bias = -7
        yield 0.13
        self.squash_hold = 1.0
        self.lean_bias = 0.0
        self.walk_to(self.wl - 90 if to_left else self.wr + 90, EXIT_SPEED)
        yield self.arrived
        self.hide()

    def hide(self):
        self.mode = "hidden"
        self.script = None
        if self.reminder:                 # never lose an unanswered reminder
            self.queue.insert(0, self.reminder)
            self.reminder = None
        self.bubble_on = False
        self.prop = None
        self.goal_x = None
        self.vx = self.vair = self.air = 0.0
        self.toast = None
        self.particles.clear()
        self.timers.clear()
        self.dragging = False
        self.press = None
        self.btn_rects = {}
        self.last_frame = None
        self.win.show(self.blank, -32000, -32000)     # fully transparent, off-screen
        self.refresh_tray(force=True)

    # ================================================================== #
    # little actions
    # ================================================================== #
    def timer(self, delay, fn):
        self.timers.append((time.perf_counter() + delay, fn))

    def hop(self, height):
        """Crouch, then spring up."""
        if self.air > 0 or self.dragging:
            return
        self.squash_hold = 0.82

        def launch():
            self.squash_hold = 1.0
            if self.air <= 0 and not self.dragging:
                self.vair = math.sqrt(2 * GRAVITY * height)
                self.air = 0.01
                self.squash.v += 4.0
        self.timer(0.075, launch)

    def celebrate(self, big=False, small=False):
        now = time.perf_counter()
        self.expr, self.expr_until = "happy", now + (2.2 if big else 1.4)
        self.wag_until = now + 1.5
        self.flap_until = now + (0.9 if big else 0.5)
        self.hop(24 if big else 16)
        n = 46 if big else (10 if small else 22)
        for _ in range(n):
            self.emit("confetti")
        for _ in range(4 if small else 9):
            self.emit("drop")
        if big:
            for _ in range(6):
                self.emit("sparkle", spread=40)

    def say(self, text, life=2.2, accent=None):
        self.toast = (text, accent, time.perf_counter(), life)

    def emit(self, kind, spread=10):
        r = random.uniform
        hx = self.x + self.facing.x * 10
        hy = self.wb - self.air - 50
        fx = self.x - self.dir * 6
        fy = self.wb - 2
        if kind == "dust":
            p = Particle("dust", fx + r(-4, 4), fy - r(0, 3), -self.dir * r(10, 60), -r(8, 30), -20,
                         r(0.35, 0.55), size=r(0.45, 0.8))
        elif kind == "confetti":
            side = random.choice((-1, 1))
            p = Particle("confetti", hx + side * r(4, 14), hy - 12, side * r(70, 220), r(-400, -200), 900,
                         r(1.1, 1.7),
                         color=random.choice(CONFETTI), vr=r(-720, 720), drag=1.6)
        elif kind == "drop":
            side = random.choice((-1, 1))
            p = Particle("drop", hx + side * r(4, 12), hy - 10, side * r(60, 150), r(-340, -180), 1100,
                         r(0.8, 1.1), size=r(0.7, 1.0))
        elif kind == "heart":
            p = Particle("heart", hx + r(-spread, spread), hy - 4, r(-25, 25), r(-90, -55), -10, r(0.9, 1.2),
                         size=r(0.75, 1.05))
        elif kind == "sparkle":
            p = Particle("sparkle", hx + r(-spread, spread), hy + r(-10, 20), r(-30, 30), r(-80, -30), 0,
                         r(0.7, 1.0), size=r(0.6, 1.0), vr=r(-200, 200))
        elif kind == "z":
            p = Particle("z", hx + self.dir * 8, hy - 6, self.dir * 18, -34, 0, 1.3, size=0.7)
        elif kind == "bang":
            p = Particle("bang", self.x + self.dir * 16, self.wb - 78, 0, -30, 0, 0.9, size=1.0)
        else:
            return
        self.particles.append(p)
        if len(self.particles) > 160:
            del self.particles[:-160]

    # ================================================================== #
    # simulation
    # ================================================================== #
    def tick(self):
        if self.quitting:
            return
        t0 = time.perf_counter()
        delay = 250
        try:
            self.handle_cmds()
            if self.quitting:
                return
            delay = self.update(t0)
        except Exception:
            log_error("tick")
            delay = 100
        finally:
            if not self.quitting:
                try:
                    self.root.after(delay, self.tick)
                except tk.TclError:
                    pass

    def update(self, t0):
        """One step. Returns the delay (ms) until the next tick."""
        dt = clamp(t0 - self.last_t, 0.0, 0.05)
        self.last_t = t0
        self.check_wake()
        self.check_reminders()

        if self.mode == "hidden":
            if self.queue:
                self.enter()
            else:
                self.refresh_tray()
                return 250

        self.step_script(dt)
        self.run_timers(t0)
        self.physics(dt)
        self.animate(dt, t0)
        self.update_particles(dt)
        if self.mode != "hidden":
            self.render(t0)
            if t0 >= self.next_topmost:
                self.win.raise_top()
                self.next_topmost = t0 + 3
        self.refresh_tray()
        spent = time.perf_counter() - t0
        self.frame_ms.append(spent * 1000)
        return max(1, int((1 / FPS - spent) * 1000))

    WAKE_GAP = 5 * 60   # a pause this long between ticks means the PC was asleep

    def check_wake(self):
        """After sleep/hibernate, start both countdowns fresh instead of
        firing every reminder that 'expired' while the PC was off."""
        now = time.monotonic()
        gap, self.last_awake = now - self.last_awake, now
        if gap < self.WAKE_GAP:
            return
        for kind in KINDS:
            if kind != self.reminder:
                self.schedule.restart(kind)
        self.queue = [k for k in self.queue if k == self.reminder]

    def check_reminders(self):
        now = time.monotonic()
        if now >= self.next_busy_check:
            self.next_busy_check = now + 5
            self.check_day()
            self.busy = fullscreen_busy()
        if self.busy:
            return
        for kind in self.schedule.due_kinds():
            self.trigger(kind)
        # a reminder became due while the duck is just wandering or leaving
        if (self.queue and self.reminder is None and self.mode in ("present", "leaving")
                and self.interruptible and self.wl + 40 < self.x < self.wr - 40):
            self.run_script(self.script_reminder(self.queue.pop(0)))

    def run_timers(self, now):
        if not self.timers:
            return
        due = [t for t in self.timers if t[0] <= now]
        self.timers = [t for t in self.timers if t[0] > now]
        for _, fn in due:
            fn()

    def physics(self, dt):
        if self.dragging:
            cx, cy = cursor_pos()
            nx = cx / S - self.grab[0]
            feet = cy / S - self.grab[1]
            nx = clamp(nx, self.wl + 20, self.wr - 20)
            nair = clamp(self.wb - feet, 0, self.wb - self.wt - 90)
            if dt > 0:
                self.vx = lerp(self.vx, (nx - self.x) / dt, 0.5)
            self.x, self.air = nx, nair
            self.drag_hist.append((cx / S, cy / S, time.perf_counter()))
            self.vair = 0
            return

        prev_vx = self.vx
        if self.air > 0 or self.vair > 0:
            self.vair -= GRAVITY * dt
            self.air += self.vair * dt
            self.x += self.vx * dt
            self.vx *= (1 - 0.6 * dt)
            if self.air <= 0:
                impact = -self.vair
                self.air = self.vair = 0.0
                self.squash.v -= impact * 0.011
                if impact > 220:
                    for _ in range(3 if impact < 600 else 7):
                        self.emit("dust")
                if impact > 900:
                    self.vair = impact * 0.32
                    self.air = 0.01
                    self.expr, self.expr_until = "dizzy", time.perf_counter() + 1.6
                    self.say(random.choice(["Ow!", "Boing!", "@_@"]), life=1.2)
            if self.mode == "present":
                lo, hi = self.wl + 30, self.wr - 30
                if self.x < lo or self.x > hi:
                    self.x = clamp(self.x, lo, hi)
                    self.vx = -self.vx * 0.5
        elif self.goal_x is not None:
            dx = self.goal_x - self.x
            if abs(dx) < 0.8 and abs(self.vx) < 40:
                self.x, self.vx, self.goal_x = self.goal_x, 0.0, None
            else:
                want = sign(dx) * min(self.max_speed, math.sqrt(2 * DECEL * abs(dx)))
                dv = clamp(want - self.vx, -ACCEL * dt, ACCEL * dt)
                self.vx += dv
                nx = self.x + self.vx * dt
                if (self.goal_x - nx) * dx < 0:      # would overshoot
                    nx, self.vx, self.goal_x = self.goal_x, 0.0, None
                self.x = nx
            if abs(self.vx) > 12:
                self.dir = sign(self.vx)
        elif abs(self.vx) > 1:                       # sliding after a throw
            self.x += self.vx * dt
            self.vx *= max(0, 1 - 7 * dt)
            if abs(self.vx) > 150 and random.random() < 0.3:
                self.emit("dust")
            if self.mode == "present":
                self.x = clamp(self.x, self.wl + 30, self.wr - 30)
        else:
            self.vx = 0.0
        if dt > 0:
            self.ax = lerp(self.ax, (self.vx - prev_vx) / dt, min(1, dt * 12))

    def update_prop(self, dt):
        pr = self.prop
        if not pr:
            return
        if pr["drink"]:
            pr["level"] = max(0.0, pr["level"] - dt * 0.9)
            if pr["level"] <= 0:
                pr["drink"] = False
        want = 1.0 if (self.reminder == pr["kind"] or pr["drink"]) and self.mode != "leaving" else 0.0
        pr["alpha"] += clamp(want - pr["alpha"], -dt * 4, dt * 5)
        if pr["alpha"] <= 0 and want == 0:
            self.prop = None

    def animate(self, dt, now):
        self.update_prop(dt)
        on_ground = self.air <= 0 and not self.dragging
        speed = abs(self.vx) if on_ground else 0.0
        moving = speed > 6
        run = clamp((speed - 90) / 160, 0, 1)

        # gait: feet stay planted while walking (no sliding), cadence capped when running
        self.gait.target = 1.0 if moving else 0.0
        stride = 6.5 + 3.5 * run
        cadence = min(speed / (2 * stride), 4.2 + 2.6 * run)
        self.phase = (self.phase + cadence * dt) % 1.0
        if moving and random.random() < run * 0.35:
            self.emit("dust")

        # facing / turning
        self.facing.target = self.dir

        # lean into speed, lean back when braking
        v_f = self.vx * self.dir
        a_f = self.ax * self.dir if on_ground else 0
        lean = 9 * clamp(v_f / RUN_SPEED, -1.2, 1.2) + clamp(a_f * 0.004, -9, 7)
        if self.dragging:
            lean = clamp(-self.vx * 0.03, -25, 25) * self.dir
        elif self.air > 0:
            lean = clamp(self.vx * self.dir * 0.02, -10, 10) - clamp(self.vair * 0.01, -6, 6)
        self.lean.target = lean + self.lean_bias

        # squash & stretch: stretch while flying, otherwise whatever pose is held
        if self.air > 0 and not self.dragging:
            self.squash.target = 1 + clamp(self.vair * 0.00028, -0.06, 0.12)
        else:
            self.squash.target = self.squash_hold

        # wings
        flapping = now < self.flap_until or self.dragging
        base = 0.0
        if self.air > 0 or self.dragging:
            base = 22
        elif run > 0:
            base = 14 * run
        base += 55 * self.extra_wing
        self.wing.target = base

        # head follows body with lag; looks at the cursor a little
        cx, cy = cursor_pos()
        ex = (self.x + self.dir * 14) * S
        ey = (self.wb - self.air - 40) * S
        dxc, dyc = (cx - ex) / S, (cy - ey) / S
        dist = math.hypot(dxc, dyc)
        near = clamp(1.4 - dist / 450, 0, 1)
        self.look_x.target = clamp(dxc / 160, -1, 1) * 0.7 * self.dir * (0.3 + 0.7 * near)
        self.look_y.target = clamp(dyc / 160, -1, 1) * 0.6 * (0.3 + 0.7 * near)
        look_tilt = -6 * near if dyc < -30 and self.reminder else 0
        _, bob, sway = gait(self.phase, run, self.gait.x)
        self.head.target = -sway * 0.5 + look_tilt + self.extra_head
        self.head_dy.target = bob * 0.6 + (2.5 if self.extra_head > 15 else 0)
        self.tail.target = sway * 0.7 + (14 * math.sin(now * 22) if now < self.wag_until else 0)
        self.tuft.target = -(self.lean.x + sway) * 1.2 - self.vx * self.dir * 0.03 + self.vair * 0.02
        self.bill.target = 0.85 if now < self.bill_until else (0.6 if self.dragging else 0.0)

        for s in (self.gait, self.facing, self.lean, self.squash, self.head, self.head_dy, self.wing,
                  self.tail, self.tuft, self.bill, self.look_x, self.look_y):
            s.step(dt)
        self.bubble.target = 1.0 if (self.bubble_on and not self.dragging and self.air < 30) else 0.0
        self.bubble.step(dt)
        self.flapping = flapping

        # blinking
        if now >= self.next_blink and self.blink_at < 0:
            self.blink_at = now
            self.double_blink = random.random() < 0.18
        if self.blink_at >= 0 and now - self.blink_at > (0.36 if self.double_blink else 0.15):
            self.blink_at = -1
            self.next_blink = now + random.uniform(2.0, 5.5)

    def build_pose(self, now):
        p = Pose()
        p.t = now
        p.facing = self.facing.x
        g = self.gait.x
        speed = abs(self.vx) if self.air <= 0 else 0
        run = clamp((speed - 90) / 160, 0, 1)
        feet, bob, sway = gait(self.phase, run, g)
        if self.air > 0 or self.dragging:
            dangle = clamp(-self.vx * self.dir * 0.012, -4, 4)
            k = math.sin(now * 14) * (2.0 if self.dragging else 0.0)
            feet = [(dangle + k, 0.6, 18), (dangle - k - 1, 0.4, 22)]
        p.near, p.far = feet[0], feet[1]

        breathe = (1 - g) * 0.014 * math.sin(now * math.tau * 0.42)
        sy = self.squash.x + breathe
        p.sy = sy
        p.sx = 1 + (1 - sy) * 0.85
        p.by = -bob + max(0, 1 - sy) * 5
        p.brot = self.lean.x + sway
        p.hrot = self.head.x
        p.hy = self.head_dy.x - (sy - 1) * 3
        wing = self.wing.x
        if self.flapping:
            wing += 26 + 30 * math.sin(now * math.tau * 8.5)
        elif self.extra_wing:
            wing += 12 * math.sin(now * math.tau * 3.2)
        elif run > 0:
            wing += 7 * run * math.sin(2 * math.tau * self.phase)
        p.wing = wing
        p.tail = self.tail.x
        p.tuft = self.tuft.x
        p.bill = self.bill.x
        p.look = (self.look_x.x, self.look_y.x)
        p.speed = clamp((speed - 160) / 120, 0, 1)

        # eyes
        if self.expr and now < self.expr_until:
            p.eye = self.expr
            p.blush = 1.0 if self.expr == "happy" else 0.0
        else:
            self.expr = None
            if self.dragging:
                p.eye = "wide"
            elif self.blink_at >= 0:
                b = now - self.blink_at
                if self.double_blink and b > 0.18:
                    b -= 0.18
                p.eye = "half" if b < 0.035 or b > 0.11 else "closed"
            else:
                p.eye = "open"
        return p

    def update_particles(self, dt):
        alive = []
        for p in self.particles:
            p.vy += p.g * dt
            if p.drag:
                p.vx *= max(0, 1 - p.drag * dt)
                p.vy = min(p.vy, 160) if p.kind == "confetti" else p.vy
            p.x += p.vx * dt
            p.y += p.vy * dt
            p.rot += p.vr * dt
            p.life -= dt
            if p.life > 0:
                alive.append(p)
        self.particles = alive

    # ================================================================== #
    # rendering
    # ================================================================== #
    def render(self, now):
        wx = self.x - W / 2
        wy = self.wb - GROUND
        feet_y = GROUND - self.air                     # feet inside the window
        if feet_y < DUCK_ROOM:                         # carried up high: move the window up
            wy -= DUCK_ROOM - feet_y
            feet_y = DUCK_ROOM
        self.win_xy = (wx, wy)
        frame = Image.new("RGBA", (self.PW, self.PH), (0, 0, 0, 0))

        # ground contact shadow
        if self.wb - wy - (H - GROUND) <= H:
            sh = self.art.sprite("shadow")
            k = clamp(1 - self.air / 140, 0.3, 1)
            sw, shh = max(1, round(sh.width * k)), max(1, round(sh.height * k))
            s2 = fade(sh.resize((sw, shh), Image.BILINEAR), k)
            gy = (self.wb - wy) * S
            frame.alpha_composite(s2, (round(W / 2 * S - sw / 2), round(gy - (H - GROUND) * S - shh / 2 + 1)))

        self.draw_particles(frame, wx, wy, back=True)
        if self.prop and self.prop["alpha"] > 0.01:
            pr = self.prop
            px = pr["x"] - wx
            gy = self.wb - wy - (H - GROUND)            # ground line inside the window
            if pr["kind"] == "water":
                img, pos = draw_glass(pr["level"], now * 4), (px - 10, gy - 26 + math.sin(now * 3) * 0.6)
            else:
                img, pos = draw_cup(now * 3), (px - 13, gy - 28)
            self._paste_clipped(frame, fade(img, smoothstep(pr["alpha"])), round(pos[0] * S), round(pos[1] * S))
        duck = self.painter.paint(self.build_pose(now))
        ax, ay = self.painter.anchor
        frame.alpha_composite(duck, (round(W / 2 * S - ax), round(feet_y * S - ay)))

        self.btn_rects = {}
        bs = self.bubble.x
        if self.reminder:
            self.bubble_kind = self.reminder
        if bs > 0.02 and self.bubble_kind:      # also while shrinking away after an answer
            self.draw_bubble(frame, self.bubble_kind, bs)
        self.draw_particles(frame, wx, wy, back=False)
        self.draw_toast(frame, now)
        self.last_frame = frame
        self.win.show(frame, round(wx * S), round(wy * S))

    def draw_bubble(self, frame, kind, scale):
        tail_x = W / 2 + self.facing.x * 10
        base = self.art.card_base(W, H, kind, self.cfg["water_count"], self.cfg["daily_goal"], tail_x)
        layer = base.copy()
        lay = self.art.card_layout(kind)
        labels = {"done": ("I drank it" if kind == "water" else "Done", True),
                  "snooze": (f"Snooze {self.cfg['snooze_minutes']}m", False)}
        rects = {}
        for name, (x1, y1, x2, y2) in lay.items():
            label, primary = labels[name]
            state = "down" if self.pressed == name else ("hover" if self.hover == name else "idle")
            img, pad = self.art.button(label, primary, state, icon=primary)
            layer.alpha_composite(img, (round((x1 - pad) * S), round((y1 - pad) * S)))
            rects[name] = (round(x1 * S), round(y1 * S), round(x2 * S), round((y2 + 2) * S))
        x1, y1, x2, y2 = Art.CARD
        if scale >= 0.995 and abs(self.bubble.v) < 0.05:
            frame.alpha_composite(layer)
            self.btn_rects = rects
            return
        # pop animation: scale about the tail tip and fade
        s = clamp(scale, 0.05, 1.25)
        tip = (clamp(tail_x, x1 + 34, x2 - 34) - 4, y2 + 15)
        box = (0, 0, self.PW, round((y2 + 20) * S))
        crop = layer.crop(box)
        nw, nh = max(1, round(crop.width * s)), max(1, round(crop.height * s))
        scaled = crop.resize((nw, nh), Image.BILINEAR)
        scaled = fade(scaled, clamp(scale * 1.6 - 0.25, 0, 1))
        ox = round(tip[0] * S - tip[0] * S * s)
        oy = round(tip[1] * S - tip[1] * S * s)
        self._paste_clipped(frame, scaled, ox, oy)
        if scale > 0.97:
            self.btn_rects = rects

    @staticmethod
    def _paste_clipped(frame, img, ox, oy):
        x0, y0 = max(0, -ox), max(0, -oy)
        x1, y1 = min(img.width, frame.width - ox), min(img.height, frame.height - oy)
        if x1 > x0 and y1 > y0:
            frame.alpha_composite(img.crop((x0, y0, x1, y1)), (ox + x0, oy + y0))

    def draw_toast(self, frame, now):
        if not self.toast:
            return
        text, accent, born, life = self.toast
        age = now - born
        if age > life:
            self.toast = None
            return
        if self.bubble.x > 0.3:
            return
        pill = self.art.pill(text, accent)
        a = min(1.0, age / 0.14) * min(1.0, (life - age) / 0.3)
        rise = 10 * (1 - (1 - min(1.0, age / 0.4)) ** 3)
        pop = 0.85 + 0.15 * min(1.0, age / 0.12)
        img = pill if pop >= 0.999 else pill.resize((max(1, round(pill.width * pop)),
                                                      max(1, round(pill.height * pop))), Image.BILINEAR)
        img = fade(img, a)
        feet_y = GROUND - min(self.air, GROUND - DUCK_ROOM)
        cx = W / 2 * S
        cy = (feet_y - 76 - rise) * S
        self._paste_clipped(frame, img, round(cx - img.width / 2), round(cy - img.height / 2))

    def draw_particles(self, frame, wx, wy, back):
        for p in self.particles:
            if (p.kind == "dust") != back:
                continue
            t = p.life / p.max
            k = p.kind
            if k == "dust":
                spr = self.art.sprite("dust")
                sc = p.size * (0.5 + 0.9 * (1 - t))
                a = min(1.0, t * 1.6)
            elif k == "confetti":
                spr = self.art.sprite("confetti", p.color)
                sq = abs(math.cos(math.radians(p.rot * 1.7)))
                spr = spr.resize((max(1, round(spr.width * (0.25 + 0.75 * sq))), spr.height), Image.BILINEAR)
                spr = spr.rotate(p.rot, resample=Image.BICUBIC, expand=True)
                sc, a = 1.0, min(1.0, t * 3)
            elif k == "bang":
                spr = self.art.sprite("bang")
                age = p.max - p.life
                sc = 0.5 + 0.5 * min(1.0, age / 0.12) + 0.15 * math.sin(min(1.0, age / 0.3) * math.pi)
                a = min(1.0, t * 3)
            else:
                spr = self.art.sprite(k)
                sc = p.size
                a = min(1.0, t * 2.5)
                if k == "sparkle":
                    spr = spr.rotate(p.rot, resample=Image.BICUBIC)
                    sc *= 0.6 + 0.4 * math.sin(t * math.pi)
            if sc != 1.0:
                spr = spr.resize((max(1, round(spr.width * sc)), max(1, round(spr.height * sc))), Image.BILINEAR)
            spr = fade(spr, a)
            px = round((p.x - wx) * S - spr.width / 2)
            py = round((p.y - wy) * S - spr.height / 2)
            self._paste_clipped(frame, spr, px, py)

    def run(self):
        self.root.mainloop()


def tray_icon_image(size=64):
    """The duck's head, for the notification area."""
    k = 6.0
    painter = DuckPainter(k)
    img = painter.paint(Pose(look=(0.3, 0.2)))
    ax, ay = painter.anchor
    cx, cy, r = 13.0, -36.0, 22.0                 # badge circle around the head (logical)
    box = tuple(round(v) for v in (ax + (cx - r) * k, ay + (cy - r) * k, ax + (cx + r) * k, ay + (cy + r) * k))
    head = img.crop(box)
    side = head.width
    badge = Image.new("RGBA", (side, side), NAVY + (0,))
    d = ImageDraw.Draw(badge)
    d.ellipse([0, 0, side - 1, side - 1], fill=NAVY)
    lw = round(1.6 * k)
    d.ellipse([lw, lw, side - 1 - lw, side - 1 - lw], fill=WATER_LIGHT)
    mask = Image.new("L", (side, side), 0)
    ImageDraw.Draw(mask).ellipse([lw, lw, side - 1 - lw, side - 1 - lw], fill=255)
    head.putalpha(ImageChops.darker(head.getchannel("A"), mask))     # clip to the badge
    badge.alpha_composite(head)
    return badge.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    if already_running():
        sys.exit(0)
    Duck().run()
