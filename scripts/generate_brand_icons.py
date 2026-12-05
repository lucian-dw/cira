"""Generate CIRA OS desktop icons (cira-icon.png, cira-icon.ico, cira-mark.svg)
deterministically from the finalized Variant 3 Square C-gantry SVG geometry.
"""

from __future__ import annotations

import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
from matplotlib.path import Path as MplPath
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "src" / "cira" / "web"

MARK_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="4 4 222 212" fill="none">
  <g stroke="#12523b" stroke-width="10.5" stroke-linecap="round" stroke-linejoin="round">
    <path d="M 73 95 V 75 H 93" />
    <path d="M 127 75 H 147 V 95" />
    <path d="M 147 125 V 145 H 127" />
  </g>
  <path stroke="#3ea87a" stroke-width="11" stroke-linecap="round" stroke-linejoin="round" d="M 93 145 H 73 V 125" />
  <path fill="#17694c" d="M 192.9 54.1 A 100 100 0 1 0 192.9 165.9 L 169.5 149.8 C 178.5 138.5 193.5 126.8 221.1 119.2 A 0.8 0.8 0 0 0 220.8 117.7 C 188.5 123.6 164.5 145.0 152.8 157.6 A 64 64 0 1 1 152.8 62.4 C 164.5 75.0 188.5 96.4 220.8 102.3 A 0.8 0.8 0 0 0 221.1 100.8 C 193.5 93.2 178.5 81.5 169.5 70.2 Z" />
  <path fill="#17694c" d="M 146.5 103.0 Q 182 107.2 218.5 108.9 A 1.1 1.1 0 0 1 218.5 111.1 Q 182 112.8 146.5 117.0 Z" />
</svg>
"""


def _sample_arc(p0, r, large_arc, sweep, p1, steps=160):
    """Sample an exact SVG circular arc (rx == ry == r) in screen coordinates (y down)."""
    x0, y0 = p0
    x1, y1 = p1
    dx, dy = x1 - x0, y1 - y0
    d = math.hypot(dx, dy)
    if d == 0:
        return [p1]
    r = max(r, d / 2.0)
    mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    h = math.sqrt(max(0.0, r * r - (d / 2.0) ** 2))
    # Unit normal to p0->p1
    ux, uy = -dy / d, dx / d
    # Two candidate centers
    c1 = (mx + h * ux, my + h * uy)
    c2 = (mx - h * ux, my - h * uy)

    def _delta(center):
        a0 = math.atan2(y0 - center[1], x0 - center[0])
        a1 = math.atan2(y1 - center[1], x1 - center[0])
        da = a1 - a0
        if sweep:
            while da <= 0:
                da += 2 * math.pi
        else:
            while da >= 0:
                da -= 2 * math.pi
        return a0, da

    a0_1, da_1 = _delta(c1)
    a0_2, da_2 = _delta(c2)
    pick_1 = (abs(da_1) > math.pi) == bool(large_arc)
    cx, cy = c1 if pick_1 else c2
    a0, da = (a0_1, da_1) if pick_1 else (a0_2, da_2)
    return [
        (cx + r * math.cos(a0 + da * (k / steps)), cy + r * math.sin(a0 + da * (k / steps)))
        for k in range(1, steps + 1)
    ]


def _sample_cubic(p0, p1, p2, p3, steps=48):
    pts = []
    for k in range(1, steps + 1):
        t = k / steps
        mt = 1.0 - t
        x = mt**3 * p0[0] + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0]
        y = mt**3 * p0[1] + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1]
        pts.append((x, y))
    return pts


def _sample_quad(p0, p1, p2, steps=40):
    pts = []
    for k in range(1, steps + 1):
        t = k / steps
        mt = 1.0 - t
        x = mt**2 * p0[0] + 2 * mt * t * p1[0] + t**2 * p2[0]
        y = mt**2 * p0[1] + 2 * mt * t * p1[1] + t**2 * p2[1]
        pts.append((x, y))
    return pts


def _gantry_polygon():
    pts = [(192.9, 54.1)]
    pts += _sample_arc((192.9, 54.1), 100.0, 1, 0, (192.9, 165.9), steps=240)
    pts.append((169.5, 149.8))
    pts += _sample_cubic((169.5, 149.8), (178.5, 138.5), (193.5, 126.8), (221.1, 119.2))
    pts += _sample_arc((221.1, 119.2), 0.8, 0, 0, (220.8, 117.7), steps=12)
    pts += _sample_cubic((220.8, 117.7), (188.5, 123.6), (164.5, 145.0), (152.8, 157.6))
    pts += _sample_arc((152.8, 157.6), 64.0, 1, 1, (152.8, 62.4), steps=200)
    pts += _sample_cubic((152.8, 62.4), (164.5, 75.0), (188.5, 96.4), (220.8, 102.3))
    pts += _sample_arc((220.8, 102.3), 0.8, 0, 0, (221.1, 100.8), steps=12)
    pts += _sample_cubic((221.1, 100.8), (193.5, 93.2), (178.5, 81.5), (169.5, 70.2))
    pts.append((192.9, 54.1))
    return pts


def _beam_polygon():
    pts = [(146.5, 103.0)]
    pts += _sample_quad((146.5, 103.0), (182.0, 107.2), (218.5, 108.9))
    pts += _sample_arc((218.5, 108.9), 1.1, 0, 1, (218.5, 111.1), steps=16)
    pts += _sample_quad((218.5, 111.1), (182.0, 112.8), (146.5, 117.0))
    pts.append((146.5, 103.0))
    return pts


def render_icon(size: int = 512) -> Image.Image:
    # Supersample at 2x for ultra-clean anti-aliasing.
    render_px = size * 2
    dpi = 128
    fig = plt.figure(figsize=(render_px / dpi, render_px / dpi), dpi=dpi)
    fig.patch.set_alpha(0.0)
    ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
    ax.set_axis_off()
    ax.set_facecolor("none")

    # Map SVG viewBox (4..226 x 4..216 -> centered in 260x260 tile with comfortable padding)
    ax.set_xlim(-15, 245)
    ax.set_ylim(240, -20)  # Inverted y-axis matching SVG coordinates
    ax.set_aspect("equal")

    # Crisp pure-white rounded-square tile with subtle cool-mint rim for light & dark taskbars
    tile = mpatches.FancyBboxPatch(
        (-4, -9),
        238,
        238,
        boxstyle="round,pad=0,rounding_size=52",
        facecolor="#ffffff",
        edgecolor="#dce6df",
        linewidth=3.0,
        zorder=1,
    )
    ax.add_patch(tile)

    # Convert SVG stroke widths to points (260 units across render_px/dpi inches = render_px/dpi * 72 pt)
    pt_per_unit = (render_px / dpi) * 72.0 / 260.0

    # 3 forest ROI brackets
    for coords in (
        [(73, 95), (73, 75), (93, 75)],
        [(127, 75), (147, 75), (147, 95)],
        [(147, 125), (147, 145), (127, 145)],
    ):
        xs, ys = zip(*coords)
        ax.plot(
            xs,
            ys,
            color="#12523b",
            linewidth=10.5 * pt_per_unit,
            solid_capstyle="round",
            solid_joinstyle="round",
            zorder=2,
        )

    # Bottom-left signature emerald ROI bracket
    xs, ys = zip(*[(93, 145), (73, 145), (73, 125)])
    ax.plot(
        xs,
        ys,
        color="#3ea87a",
        linewidth=11.0 * pt_per_unit,
        solid_capstyle="round",
        solid_joinstyle="round",
        zorder=3,
    )

    # C-gantry & central beam
    for poly in (_gantry_polygon(), _beam_polygon()):
        patch = mpatches.PathPatch(
            MplPath(poly),
            facecolor="#17694c",
            edgecolor="none",
            zorder=4,
        )
        ax.add_patch(patch)

    fig.canvas.draw()
    rgba = np.asarray(fig.canvas.buffer_rgba())
    plt.close(fig)
    img = Image.fromarray(rgba, mode="RGBA")
    return img.resize((size, size), Image.Resampling.LANCZOS)


def main():
    WEB.mkdir(parents=True, exist_ok=True)
    (WEB / "cira-mark.svg").write_text(MARK_SVG, encoding="utf-8", newline="\n")
    icon_512 = render_icon(512)
    icon_512.save(WEB / "cira-icon.png", format="PNG", optimize=True)
    icon_512.save(
        WEB / "cira-icon.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(
        "Generated:",
        f"cira-mark.svg ({(WEB / 'cira-mark.svg').stat().st_size} B),",
        f"cira-icon.png ({(WEB / 'cira-icon.png').stat().st_size} B),",
        f"cira-icon.ico ({(WEB / 'cira-icon.ico').stat().st_size} B)",
    )


if __name__ == "__main__":
    main()
