#!/usr/bin/env python3
"""Draw ``docs/images/harvs-rover-phases.png``, the phases of a sorting run in the Final report.

This is a diagram, not data. The group drew its first version, with four phases, for
Laboratory Activity 7; this script keeps that drawing's style, sizes and colors and shows
the three phases the report describes: approach, load and deliver.

Run from the repository root:

    python docs/images/make_phases_figure.py
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

from matplotlib import font_manager
from matplotlib import pyplot as plt
from matplotlib.patches import FancyArrowPatch, Rectangle

OUT = Path(__file__).resolve().parent / "harvs-rover-phases.png"

# Laboratory Activity 7 set its figures in Times New Roman.
for _font in (r"C:\Windows\Fonts\times.ttf", r"C:\Windows\Fonts\timesbd.ttf"):
    if Path(_font).exists():
        font_manager.fontManager.addfont(_font)
plt.rcParams["font.family"] = "serif"
plt.rcParams["font.serif"] = ["Times New Roman", "Liberation Serif", "DejaVu Serif"]

NAVY = "#173A5E"
TEAL = "#0B6B5F"
BROWN = "#8A4B0F"
BLUE = "#EAF2FA"

PHASES = [("1. APPROACH", "Steer L, F or R\ntoward the item;\nbeep when close"),
          ("2. LOAD", "Robot stopped;\na person puts the\nitem in the scoop"),
          ("3. DELIVER", "Drive to the matching\nmarker; stop and\nwait for unloading")]
STEPS = ["close:\nbuzzer", "scoop\nloaded"]
LOOP = "after unloading, the robot can start a new run"
NOTE = ("The laptop reads the phase from the camera frame; the ESP32 only follows the "
        "commands it receives.")


def arrow(ax, p, q, c=NAVY, lw=2.2):
    ax.add_patch(FancyArrowPatch(p, q, arrowstyle="-|>", mutation_scale=20, color=c, lw=lw,
                                 shrinkA=0, shrinkB=0))


def line(ax, xs, ys, c=NAVY, lw=2.2):
    ax.plot(xs, ys, color=c, lw=lw, solid_capstyle="butt")


def label(ax, x, y, text, size, color=NAVY, bold=False, style="normal"):
    ax.text(x, y, text, ha="center", va="center", fontsize=size, color=color,
            fontweight="bold" if bold else "normal", style=style, linespacing=1.15)


def main():
    # The canvas keeps the four-phase drawing's size and spacing, so the figure takes the
    # same room on the report page and its type prints at the same size.
    fig = plt.figure(figsize=(12.0, 4.4), dpi=170)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 1200)
    ax.set_ylim(0, 440)
    ax.axis("off")
    xs = [300, 600, 900]
    half = 105
    for x, (title, text) in zip(xs, PHASES):
        ax.add_patch(Rectangle((x - half, 170), 2 * half, 150, fc=BLUE, ec=NAVY, lw=2))
        label(ax, x, 288, title, 21, bold=True)
        label(ax, x, 220, text, 16)
    for a, b, step in zip(xs[:-1], xs[1:], STEPS):
        arrow(ax, (a + half, 245), (b - half, 245))
        label(ax, (a + b) / 2, 285, step, 14, TEAL, bold=True)
    line(ax, [xs[-1], xs[-1]], [170, 90], c=BROWN)
    line(ax, [xs[-1], xs[0]], [90, 90], c=BROWN)
    arrow(ax, (xs[0], 90), (xs[0], 170), c=BROWN)
    label(ax, 600, 62, LOOP, 16, BROWN, bold=True)
    label(ax, 600, 410, NOTE, 15, style="italic")
    fig.savefig(OUT)
    plt.close(fig)


if __name__ == "__main__":
    main()
