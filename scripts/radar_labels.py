"""Add scale numbers to every axis of the 3D profile radar chart, and show each
axis's real count next to its label (for example "Commit 80").

The radar from github-profile-3d-contrib only labels the Commit axis with its
scale (1, 10, 100, 1K, 10K). This copies that scale onto Issue, PullReq,
Review and Repo, so every axis can be read the same way. Safe to run twice.
"""
import glob
import math
import re
import sys

SCALE_RE = re.compile(
    r'<text style="font-size: 13px;" text-anchor="start" dominant-baseline="auto" '
    r'x="([-\d.]+)" y="(-[\d.]+)" class="fill-weak">([^<]+)</text>'
)
AXIS_RE = re.compile(
    r'(<g class="axis"><line x1="[-\d.]+" y1="[-\d.]+" x2="([-\d.]+)" y2="([-\d.]+)"[^>]*></line>'
    r'<text ([^>]*)>)([A-Za-z]+)(?:<tspan class="axis-count"[^>]*>[^<]*</tspan>)?<title>(\d+)</title></text></g>'
)
EXTRA_RE = re.compile(r'<g class="axis-scale">.*?</g>', re.S)


def short(n):
    n = int(n)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    if n >= 1000:
        return f"{n / 1000:.1f}K".replace(".0K", "K")
    return str(n)


def process(svg):
    svg = EXTRA_RE.sub("", svg)
    scale = [(float(y), label) for _, y, label in SCALE_RE.findall(svg)]
    axes = AXIS_RE.findall(svg)
    if not scale or not axes:
        return svg, False

    # Scale numbers on every axis except Commit, which already has them.
    parts = []
    for _, x2, y2, _, name, _ in axes:
        if name == "Commit":
            continue
        x2, y2 = float(x2), float(y2)
        length = math.hypot(x2, y2)
        ux, uy = x2 / length, y2 / length
        # Nudge each number a little to the side of the line, as on Commit.
        px, py = -uy * 9, ux * 9
        if py < 0:
            px, py = -px, -py
        for y, label in scale:
            r = -y
            x = ux * r + px
            yy = uy * r + py
            parts.append(
                f'<text style="font-size: 13px;" text-anchor="middle" '
                f'dominant-baseline="middle" x="{x:.2f}" y="{yy:.2f}" '
                f'class="fill-weak">{label}</text>'
            )
    extra = '<g class="axis-scale">' + "".join(parts) + "</g>"

    def add_count(m):
        head, name, count = m.group(1), m.group(5), m.group(6)
        tspan = (
            f'<tspan class="axis-count" dx="5" '
            f'style="fill: #fbbf24; font-weight: bold;">{short(count)}</tspan>'
        )
        return f"{head}{name}{tspan}<title>{count}</title></text></g>"

    svg = AXIS_RE.sub(add_count, svg)
    # Put the extra scale just before the radar shape, so the shape stays on top.
    i = svg.find('<polygon class="radar"')
    if i == -1:
        return svg, False
    return svg[:i] + extra + svg[i:], True


def main(paths):
    for path in paths or glob.glob("profile-3d-contrib/*.svg"):
        with open(path, encoding="utf-8") as f:
            svg = f.read()
        new, changed = process(svg)
        if changed and new != svg:
            with open(path, "w", encoding="utf-8") as f:
                f.write(new)
            print(f"radar labels added: {path}")


if __name__ == "__main__":
    main(sys.argv[1:])
