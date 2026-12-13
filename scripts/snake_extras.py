"""Polish the contribution snake made by Platane/snk.

- Adds month names along the top and Mon / Wed / Fri down the left, like
  GitHub's own contribution graph.
- When the snake has eaten every green square, a card pops up for a few
  seconds with the year's contribution count, then the snake starts again.

Reads assets/calendar.json (written by build_profile.py) for the week dates
and the total; without it, the weeks are worked out from today's date.
Safe to run more than once on the same file.
"""
import datetime as dt
import glob
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAUSE_MS = 3600          # how long the celebration card stays up
CELL = 16                # snk draws one square every 16px
MARK = "<!--snake-extras-->"
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"


def load_calendar():
    p = ROOT / "assets" / "calendar.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            pass
    return {}


def stats_total():
    """Fallback: read the yearly total from the stats card."""
    p = ROOT / "assets" / "stats.svg"
    if p.exists():
        m = re.search(r"Contributions \(last year\)</text><text[^>]*>(\d+)<", p.read_text(encoding="utf-8"))
        if m:
            return int(m.group(1))
    return None


def week_starts(n_cols, cal):
    weeks = cal.get("week_starts") or []
    if len(weeks) == n_cols:
        return [dt.date.fromisoformat(w) for w in weeks]
    today = dt.date.today()
    last_sunday = today - dt.timedelta(days=(today.weekday() + 1) % 7)
    return [last_sunday - dt.timedelta(weeks=n_cols - 1 - i) for i in range(n_cols)]


def split_blocks(css):
    """Yield (start, end, name, body) for each @keyframes block."""
    for m in re.finditer(r"@keyframes ([\w-]+)\{", css):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        yield m.start(), i, m.group(1), css[m.end():i - 1]


def stretch_keyframes(body, k):
    """Scale every keyframe time by k (keeping 0% and 100%) and hold the last state to 100%."""
    rules = re.findall(r"([\d.%,\s]+)\{([^}]*)\}", body)
    out, last_i, last_p = [], None, -1.0
    has_100 = False
    for i, (sel, decl) in enumerate(rules):
        new_sel = []
        for part in sel.split(","):
            p = float(part.strip().rstrip("%"))
            if p >= 100:
                has_100 = True
                q = 100.0
            else:
                q = round(p * k, 3)
            if q > last_p:
                last_p, last_i = q, i
            new_sel.append(f"{q:g}%")
        out.append([new_sel, decl])
    if not has_100 and last_i is not None:
        out[last_i][0].append("100%")
    return "".join(f"{','.join(s)}{{{d}}}" for s, d in out)


def process(svg, cal, total):
    if MARK in svg:
        return svg
    vb = re.search(r'viewBox="([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+)" width="([\d.]+)" height="([\d.]+)"', svg)
    dur = re.search(r"(\d+)ms", svg)
    if not vb or not dur:
        return svg
    vx, vy, vw, vh = map(float, vb.group(1, 2, 3, 4))
    T = int(dur.group(1))
    T2 = T + PAUSE_MS
    k = T / T2

    # The moment the snake eats its last square: the latest first-keyframe of any cell.
    eats = [float(p) for p in re.findall(r"@keyframes c\w+\{([\d.]+)%", svg)]
    last_eat = max(eats) * k if eats else 100 * k

    # Stretch every animation so the loop has room for the celebration at the end.
    style_m = re.search(r"<style>(.*?)</style>", svg, re.S)
    css = style_m.group(1)
    pieces, pos = [], 0
    for a, b, name, body in split_blocks(css):
        pieces.append(css[pos:a])
        pieces.append(f"@keyframes {name}{{{stretch_keyframes(body, k)}}}")
        pos = b
    pieces.append(css[pos:])
    css = "".join(pieces).replace(f"{T}ms", f"{T2}ms")

    # Grid size from the squares themselves.
    xs = [float(v) for v in re.findall(r'<rect class="c[^"]*" x="([\d.]+)"', svg)]
    n_cols = int(round(max(xs) / CELL)) + 1 if xs else 53
    weeks = week_starts(n_cols, cal)

    ce = re.search(r"--ce:(#[0-9a-fA-F]{6})", css)
    light = ce and sum(int(ce.group(1)[i:i + 2], 16) for i in (1, 3, 5)) > 384
    label = "#57606a" if light else "#8b949e"
    panel_bg = "#ffffff" if light else "#15161a"
    panel_fg = "#1f2328" if light else "#f5f5f4"
    sub_fg = "#57606a" if light else "#a8a29e"

    # Month names: one at the first week of each month, as GitHub does.
    texts, last_col = [], -9
    for i, d in enumerate(weeks):
        prev = weeks[i - 1] if i else None
        if prev is None or d.month != prev.month:
            if i - last_col >= 3 and n_cols - i >= 2:
                texts.append(f'<text x="{i * CELL + 2}" y="-24" class="lbl">{MONTHS[d.month - 1]}</text>')
                last_col = i
    for row, name in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        texts.append(f'<text x="-24" y="{row * CELL + 12}" class="lbl" text-anchor="end">{name}</text>')

    # Celebration card, shown from just after the last bite until the loop restarts.
    start = min(last_eat + 1.5, 100 - PAUSE_MS / T2 * 100 * 0.9)
    fade = 450 / T2 * 100
    end = 99.4
    cx, cy = (n_cols * CELL) / 2, 7 * CELL / 2
    msg = f"{total} contributions in the last year" if total is not None else "Every contribution eaten"
    bw = max(300, len(msg) * 9.2 + 90)
    confetti = []
    colors = ["#34d399", "#fbbf24", "#fb923c", "#2dd4bf", "#fb7185"]
    for j in range(14):
        ang = j / 14 * 6.283
        r = 26 + (j % 3) * 10
        import math
        dx, dy = math.cos(ang) * (bw / 2 + r), math.sin(ang) * (34 + r * 0.6)
        confetti.append(
            f'<circle cx="0" cy="0" r="{2.5 + (j % 3)}" fill="{colors[j % len(colors)]}" '
            f'style="--dx:{dx:.0f}px;--dy:{dy:.0f}px" class="cf"/>'
        )
    celebrate_css = (
        f".lbl{{font:11px {FONT};fill:{label}}}"
        f".cel{{opacity:0;animation:cel {T2}ms linear infinite}}"
        f"@keyframes cel{{0%,{start:.3f}%{{opacity:0;transform:scale(.85)}}"
        f"{start + fade:.3f}%,{end - fade:.3f}%{{opacity:1;transform:scale(1)}}{end:.3f}%,100%{{opacity:0;transform:scale(.95)}}}}"
        f".cel{{transform-origin:{cx:.0f}px {cy:.0f}px;transform-box:view-box}}"
        f".cf{{opacity:0;animation:cf {T2}ms ease-out infinite}}"
        f"@keyframes cf{{0%,{start:.3f}%{{opacity:0;transform:translate(0,0)}}"
        f"{start + fade:.3f}%{{opacity:1}}{start + fade * 4:.3f}%{{opacity:1;transform:translate(var(--dx),var(--dy))}}"
        f"{start + fade * 7:.3f}%,100%{{opacity:0;transform:translate(var(--dx),var(--dy))}}}}"
    )
    css += celebrate_css

    card = (
        f'<g class="cel">'
        f'<g transform="translate({cx:.0f} {cy:.0f})">{"".join(confetti)}</g>'
        f'<rect x="{cx - bw / 2:.0f}" y="{cy - 30:.0f}" width="{bw:.0f}" height="60" rx="14" fill="{panel_bg}" '
        f'stroke="url(#celedge)" stroke-width="2"/>'
        f'<text x="{cx:.0f}" y="{cy - 2:.0f}" text-anchor="middle" style="font:700 17px {FONT};fill:{panel_fg}">'
        f'🎉 {msg}</text>'
        f'<text x="{cx:.0f}" y="{cy + 18:.0f}" text-anchor="middle" style="font:12px {FONT};fill:{sub_fg}">'
        f'Every green square eaten. Here we go again!</text></g>'
    )
    defs = ('<defs><linearGradient id="celedge" x1="0" x2="1">'
            + "".join(f'<stop offset="{i / 3:.2f}" stop-color="{c}"/>'
                      for i, c in enumerate(["#34d399", "#2dd4bf", "#fbbf24", "#fb923c"]))
            + "</linearGradient></defs>")

    svg = svg[:style_m.start(1)] + css + svg[style_m.end(1):]
    # Grow the canvas: room on the left for day names and on top for months.
    add_l, add_t = 36, 20
    nvx, nvy, nvw, nvh = vx - add_l, vy - add_t, vw + add_l, vh + add_t
    svg = svg.replace(vb.group(0), f'viewBox="{nvx:g} {nvy:g} {nvw:g} {nvh:g}" width="{nvw:g}" height="{nvh:g}"', 1)
    svg = svg.replace("</svg>", MARK + defs + "".join(texts) + card + "</svg>")
    return svg


def main(paths):
    cal = load_calendar()
    total = cal.get("total", stats_total())
    for path in paths or glob.glob(str(ROOT / "dist" / "snake*.svg")):
        p = Path(path)
        old = p.read_text(encoding="utf-8")
        new = process(old, cal, total)
        if new != old:
            p.write_text(new, encoding="utf-8")
            print(f"snake polished: {p.name}")


if __name__ == "__main__":
    main(sys.argv[1:])
