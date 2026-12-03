"""Render the duck's poses and animation frames (with transparency) over a
light and a dark background, plus an animated walk-cycle GIF.

    python submission/make_contact_sheet.py
"""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from PIL import Image, ImageDraw  # noqa: E402

import waddle  # noqa: E402
from waddle import DuckPainter, Pose, gait  # noqa: E402

LIGHT = (246, 247, 251)
DARK = (32, 34, 44)


def walk_pose(phase, run=0.0, facing=1.0):
    feet, bob, sway = gait(phase, run)
    p = Pose(facing=facing)
    p.near, p.far = feet
    p.by = -bob
    p.brot = sway + 9 * run
    p.hrot = -sway * 0.5
    p.tail = sway * 0.7
    p.tuft = -sway * 1.2
    p.wing = 14 * run + 7 * run * math.sin(2 * math.tau * phase)
    p.speed = 1.0 if run > 0.9 else 0.0
    return p


def named_poses():
    out = []
    out.append(("idle", Pose()))
    out.append(("blink", Pose(eye="closed")))
    out.append(("happy", Pose(eye="happy", blush=1.0, wing=40, tail=10)))
    out.append(("quack", Pose(bill=0.9, eye="wide")))
    out.append(("crouch", Pose(sy=0.82, sx=1.15, by=0.9)))
    out.append(("jump", Pose(sy=1.1, sx=0.92, wing=50, near=(0, 0.6, 18), far=(-1, 0.4, 22), brot=-4)))
    out.append(("land", Pose(sy=0.78, sx=1.19, by=1.1)))
    out.append(("stretch", Pose(sy=1.16, sx=0.86, wing=70, eye="happy", blush=1)))
    out.append(("look up", Pose(hrot=-8, look=(0.4, -0.5))))
    out.append(("preen", Pose(hrot=18, hy=2.5, bill=0.4)))
    out.append(("sleepy", Pose(eye="sleepy", hrot=12)))
    out.append(("dizzy", Pose(eye="dizzy", t=0.3, brot=-6)))
    out.append(("turning", Pose(facing=0.35)))
    out.append(("facing left", Pose(facing=-1.0)))
    return out


def sheet(scale, cell, title_px=11):
    painter = DuckPainter(scale)
    rows = []
    rows.append([(n, painter.paint(p)) for n, p in named_poses()])
    rows.append([(f"walk {i}/8", painter.paint(walk_pose(i / 8))) for i in range(8)])
    rows.append([(f"run {i}/8", painter.paint(walk_pose(i / 8, run=1.0))) for i in range(8)])
    cols = max(len(r) for r in rows)
    pad = 10
    w = cols * cell + pad * 2
    h = len(rows) * (cell + 16) + pad * 2
    out = []
    for bg in (LIGHT, DARK):
        img = Image.new("RGBA", (w, h), bg + (255,))
        d = ImageDraw.Draw(img)
        font = waddle.ui_font("regular", title_px)
        for r, row in enumerate(rows):
            for c, (name, spr) in enumerate(row):
                x = pad + c * cell
                y = pad + r * (cell + 16)
                ax, ay = painter.anchor
                img.alpha_composite(spr, (round(x + cell / 2 - ax), round(y + cell - 6 - ay)))
                d.text((x + cell / 2, y + cell + 2), name, anchor="mt", font=font,
                       fill=(120, 126, 150) if bg == LIGHT else (170, 176, 200))
        out.append(img)
    full = Image.new("RGBA", (w, h * 2), (0, 0, 0, 0))
    full.alpha_composite(out[0], (0, 0))
    full.alpha_composite(out[1], (0, h))
    return full


def walk_gif(path, scale=2.5, run=0.0, frames=24):
    painter = DuckPainter(scale)
    imgs = []
    for i in range(frames):
        spr = painter.paint(walk_pose(i / frames, run=run))
        bg = Image.new("RGBA", spr.size, LIGHT + (255,))
        bg.alpha_composite(spr)
        imgs.append(bg.convert("P", palette=Image.ADAPTIVE))
    imgs[0].save(path, save_all=True, append_images=imgs[1:], duration=1000 // 30, loop=0, disposal=2)


if __name__ == "__main__":
    # actual on-screen size at 125 % scaling, and a 4x close-up
    sheet(1.25, 84, 10).save(os.path.join(HERE, "contact_sheet_actual_size.png"))
    sheet(4.0, 300, 18).save(os.path.join(HERE, "contact_sheet_4x.png"))
    walk_gif(os.path.join(HERE, "walk_cycle.gif"))
    walk_gif(os.path.join(HERE, "run_cycle.gif"), run=1.0, frames=12)
    print("saved contact sheets and gifs to", HERE)
