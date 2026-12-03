"""Real on-screen captures of the running app (temp settings, no sound).

    python submission/capture_screens.py
"""
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from PIL import ImageGrab  # noqa: E402

import waddle  # noqa: E402

waddle.CONFIG_PATH = os.path.join(tempfile.mkdtemp(prefix="waddle_shot_"), "settings.json")
waddle.quack = lambda *a, **k: None

d = waddle.Duck()
d.cfg["sound"] = False
d.cfg["water_count"] = 3


def grab(name, below=48):
    """Window box in physical pixels, plus a strip of the taskbar under it."""
    l, t, r, b = d.win.rect()
    img = ImageGrab.grab(bbox=(l, t, r, b + round(below * waddle.S)))
    img.save(os.path.join(HERE, name))
    print("saved", name, img.size)


def seq():
    d.trigger("water")
    yield lambda: d.buttons_ready()
    yield 0.5
    grab("screen_water_reminder.png")
    x, y = d.button_center("done")
    d.c.event_generate("<Motion>", x=x, y=y)          # hover state on the primary button
    yield 0.2
    grab("screen_water_reminder_hover.png")
    d.answer("done")
    yield 0.42
    grab("screen_drank_celebration.png")
    yield lambda: d.mode == "hidden"
    d.trigger("break")
    yield lambda: d.buttons_ready()
    yield 0.5
    grab("screen_break_reminder.png")
    d.answer("snooze")
    yield 0.35
    grab("screen_snooze_reaction.png")
    yield lambda: d.mode == "hidden"


steps = seq()
state = {"w": None}


def pump():
    w = state["w"]
    if callable(w) and not w():
        return d.root.after(30, pump)
    if isinstance(w, float) and time.time() < w:
        return d.root.after(15, pump)
    try:
        n = next(steps)
    except StopIteration:
        d.cmds.append(("quit",))
        return
    state["w"] = n if callable(n) else time.time() + n
    d.root.after(15, pump)


d.root.after(300, pump)
d.root.after(60_000, lambda: d.cmds.append(("quit",)))
d.run()
