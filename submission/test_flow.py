"""End-to-end check of the reminder flow, driven through the real app.

    python submission/test_flow.py

* uses a temporary settings file and no sound
* moves the reminder clock forward instead of waiting 30 minutes
* clicks the real bubble buttons (synthetic mouse events on the window)

Verifies:
  1. hidden at start (no intro visit)
  2. a due water reminder makes the duck run in from a screen edge and ask
  3. "I drank it"  -> +1 glass, runs off, hidden, next water ~= interval,
                      and it does not come back before that
  4. "Snooze 5m"   -> runs off, hidden, next water ~= 5 min,
                      not back at 4m50s, back at 5m00s
  5. the same for the break reminder ("Done" / "Snooze 5m")
"""
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import waddle  # noqa: E402

tmp = tempfile.mkdtemp(prefix="waddle_test_")
waddle.CONFIG_PATH = os.path.join(tmp, "settings.json")
waddle.quack = lambda *a, **k: None            # silence

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""), flush=True)


d = waddle.Duck()
d.cfg["sound"] = False


def advance(seconds, kind):
    """Move the reminder clock forward; keep the *other* reminder's countdown
    where it was so the two flows don't overlap."""
    waddle.CLOCK_OFFSET += seconds
    for other in waddle.KINDS:
        if other != kind:
            d.schedule.due[other] += seconds


def on_screen():
    l, t, r, b = d.win.rect()
    sl, st, sr, sb = waddle.work_area()
    return d.visible and r > sl and l < sr and b > st and t < sb + 50


def click(name):
    x, y = d.button_center(name)
    d.c.event_generate("<Motion>", x=x, y=y)
    d.c.event_generate("<ButtonPress-1>", x=x, y=y)
    d.c.event_generate("<ButtonRelease-1>", x=x, y=y)


def flow():
    """Generator of steps; yields seconds to wait or a (predicate, timeout)."""
    # 1 -------------------------------------------------------------------
    yield 2.0
    check("hidden at start", d.mode == "hidden" and not on_screen() and d.reminder is None,
          f"mode={d.mode}, window at {d.win.rect()[:2]}")

    for kind, done_label in (("water", "I drank it"), ("break", "Done")):
        interval = d.cfg[f"{kind}_minutes"] * 60
        # 2 ---------------------------------------------------------------
        advance(d.schedule.remaining(kind) + 0.5, kind)
        entry = {}

        def entered():
            if d.mode == "entering" and "x" not in entry:
                entry["x"] = d.x
            return d.buttons_ready()
        yield entered, 15
        wl, wr = d.wl, d.wr
        from_edge = "x" in entry and (entry["x"] < wl + 40 or entry["x"] > wr - 40)
        check(f"{kind}: runs in from a screen edge", from_edge,
              f"first x={entry.get('x', 0):.0f}, screen {wl:.0f}..{wr:.0f}")
        check(f"{kind}: asks with two buttons", d.reminder == kind and on_screen()
              and set(d.btn_rects) == {"done", "snooze"},
              f"reminder={d.reminder}, label '{done_label}'")

        # 3 --- done ------------------------------------------------------
        count0 = d.cfg[f"{kind}_count"]
        click("done")
        t_click = waddle.clock()
        check(f"{kind}: '{done_label}' is counted", d.cfg[f"{kind}_count"] == count0 + 1,
              f"{count0} -> {d.cfg[f'{kind}_count']}")
        yield (lambda: d.mode == "hidden"), 12
        rem = d.schedule.remaining(kind) + (waddle.clock() - t_click)
        check(f"{kind}: runs off and hides after '{done_label}'", d.mode == "hidden" and not on_screen())
        check(f"{kind}: next {kind} reminder = interval", abs(rem - interval) < 1.0,
              f"{rem:.1f}s from click, expected {interval}s")
        advance(d.schedule.remaining(kind) - 10, kind)
        yield 1.5
        check(f"{kind}: does not come back 10 s before the interval", d.mode == "hidden")
        advance(10.5, kind)
        yield (lambda: d.buttons_ready() and d.reminder == kind), 15
        check(f"{kind}: comes back when the interval is up", d.reminder == kind)

        # 4 --- snooze ----------------------------------------------------
        click("snooze")
        t_click = waddle.clock()
        yield (lambda: d.mode == "hidden"), 12
        rem = d.schedule.remaining(kind) + (waddle.clock() - t_click)
        check(f"{kind}: runs off and hides after 'Snooze 5m'", d.mode == "hidden" and not on_screen())
        check(f"{kind}: snooze = exactly 5 min", abs(rem - 300) < 1.0, f"{rem:.1f}s from click")
        advance(d.schedule.remaining(kind) - 10, kind)
        yield 1.5
        check(f"{kind}: not back at 4m50s", d.mode == "hidden")
        advance(10.5, kind)
        yield (lambda: d.buttons_ready() and d.reminder == kind), 15
        check(f"{kind}: back after 5 min", d.reminder == kind)
        click("done")
        yield (lambda: d.mode == "hidden"), 12
        # keep the other reminder from interfering with the next round
        for k in waddle.KINDS:
            d.schedule.restart(k)

    frames = sorted(d.frame_ms)
    if frames:
        check("frame time comfortably under 16 ms (median)", frames[len(frames) // 2] < 12,
              f"median {frames[len(frames) // 2]:.1f} ms, p95 {frames[int(len(frames) * .95)]:.1f} ms")
    check("no layered-window update failures", d.win.failed == 0, f"failed={d.win.failed}")


steps = flow()
state = {"wait": None}


def pump():
    w = state["wait"]
    if w is not None:
        if isinstance(w, tuple):
            pred, deadline = w
            if not pred() and time.time() < deadline:
                d.root.after(30, pump)
                return
        elif time.time() < w:
            d.root.after(30, pump)
            return
    try:
        nxt = next(steps)
    except StopIteration:
        d.cmds.append(("quit",))
        return
    except Exception as e:
        check("test crashed", False, repr(e))
        d.cmds.append(("quit",))
        return
    if isinstance(nxt, tuple):
        state["wait"] = (nxt[0], time.time() + nxt[1])
    else:
        state["wait"] = time.time() + nxt
    d.root.after(30, pump)


d.root.after(100, pump)
d.root.after(240_000, lambda: d.cmds.append(("quit",)))   # safety net
d.run()

print(f"\n{sum(results)}/{len(results)} checks passed")
print("RESULT:", "PASS" if results and all(results) else "FAIL")
sys.exit(0 if results and all(results) else 1)
