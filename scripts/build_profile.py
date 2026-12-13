#!/usr/bin/env python3
"""Builds the animated SVGs and the auto-updated parts of README.md.

Runs in GitHub Actions on a schedule (see .github/workflows/profile.yml).
Uses only the Python standard library and the workflow's GITHUB_TOKEN, so
there is nothing to install and no third-party image service to go down.

What it regenerates every run:
  assets/header.svg        animated 3D banner (name and headline from config)
  assets/typing.svg        typewriter lines, including the repo you pushed last
  assets/stats.svg         contributions, streaks, repos, stars, languages
  assets/languages.svg     top languages by bytes across your public repos
  assets/cards/<repo>.svg  featured project cards (live description and stars)
  assets/footer.svg        animated wave footer
  README.md sections between <!--NAME:START--> and <!--NAME:END--> markers

Offline preview:  python3 scripts/build_profile.py --data snapshot.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import re
import sys
import urllib.error
import urllib.request
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
CARDS = ASSETS / "cards"
FONT = "'Segoe UI', Ubuntu, 'Helvetica Neue', Arial, sans-serif"
MONO = "'JetBrains Mono', 'Fira Code', Consolas, 'Courier New', monospace"

# Linguist colours for common languages; anything else gets a stable hashed colour.
LANG_COLORS = {
    "Python": "#3572A5", "JavaScript": "#f1e05a", "TypeScript": "#3178c6",
    "HTML": "#e34c26", "CSS": "#663399", "Java": "#b07219", "C": "#555555",
    "C++": "#f34b7d", "C#": "#178600", "Go": "#00ADD8", "Rust": "#dea584",
    "PHP": "#4F5D95", "Ruby": "#701516", "Kotlin": "#A97BFF", "Swift": "#F05138",
    "Dart": "#00B4AB", "Shell": "#89e051", "PLpgSQL": "#336790", "TSQL": "#e38c00",
    "PLSQL": "#dad8d8", "Jupyter Notebook": "#DA5B0B", "Vue": "#41b883",
    "Svelte": "#ff3e00", "Dockerfile": "#384d54", "R": "#198CE7",
    "MATLAB": "#e16737", "Scala": "#c22d40", "Lua": "#000080", "SCSS": "#c6538c",
}

# Language -> skillicons.dev id. Languages without an icon get a text badge.
LANG_ICONS = {
    "Python": "py", "JavaScript": "js", "TypeScript": "ts", "HTML": "html",
    "CSS": "css", "Java": "java", "C": "c", "C++": "cpp", "C#": "cs",
    "Go": "go", "Rust": "rust", "PHP": "php", "Ruby": "ruby", "Kotlin": "kotlin",
    "Swift": "swift", "Dart": "dart", "Shell": "bash", "PLpgSQL": "postgres",
    "Vue": "vue", "Svelte": "svelte", "Dockerfile": "docker", "R": "r",
    "MATLAB": "matlab", "Scala": "scala", "Lua": "lua", "Haskell": "haskell",
    "Perl": "perl", "Solidity": "solidity", "Elixir": "elixir",
    "Clojure": "clojure", "PowerShell": "powershell", "SCSS": "sass",
    "Jupyter Notebook": "py",
}


# --------------------------------------------------------------------------- data

def _request(url: str, token: str | None, body: dict | None = None):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "profile-readme-builder"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def fetch_live(username: str, token: str | None) -> dict:
    api = "https://api.github.com"
    user = _request(f"{api}/users/{username}", token)
    repos, page = [], 1
    while True:
        batch = _request(f"{api}/users/{username}/repos?per_page=100&type=owner&sort=pushed&page={page}", token)
        repos += batch
        if len(batch) < 100:
            break
        page += 1
    out = []
    for r in repos:
        langs = {}
        if not r.get("fork") and r.get("size", 0) > 0:
            try:
                langs = _request(r["languages_url"], token)
            except urllib.error.HTTPError:
                langs = {}
        out.append({
            "name": r["name"], "description": r.get("description") or "",
            "language": r.get("language"), "stars": r.get("stargazers_count", 0),
            "forks": r.get("forks_count", 0), "fork": r.get("fork", False),
            "archived": r.get("archived", False), "pushed_at": r.get("pushed_at"),
            "url": r["html_url"], "languages": langs, "size": r.get("size", 0),
        })
    contrib = None
    if token:
        try:
            contrib = fetch_contributions(username, token)
        except Exception as exc:  # stats card simply hides these rows
            print(f"contributions unavailable: {exc}", file=sys.stderr)
    return {
        "user": {"followers": user.get("followers", 0), "created_at": user.get("created_at"),
                 "public_repos": user.get("public_repos", 0)},
        "repos": out, "contributions": contrib,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
    }


def fetch_contributions(username: str, token: str) -> dict:
    query = """query($login:String!){ user(login:$login){ contributionsCollection {
      totalCommitContributions totalPullRequestContributions totalIssueContributions
      contributionCalendar { totalContributions weeks { contributionDays { date contributionCount } } } } } }"""
    res = _request("https://api.github.com/graphql", token, {"query": query, "variables": {"login": username}})
    cc = res["data"]["user"]["contributionsCollection"]
    days = [d for w in cc["contributionCalendar"]["weeks"] for d in w["contributionDays"]]
    days.sort(key=lambda d: d["date"])
    longest = run = 0
    for d in days:
        run = run + 1 if d["contributionCount"] > 0 else 0
        longest = max(longest, run)
    current = 0
    for i, d in enumerate(reversed(days)):
        if d["contributionCount"] > 0:
            current += 1
        elif i == 0:
            continue  # today with no contributions yet doesn't break the streak
        else:
            break
    week_starts = [w["contributionDays"][0]["date"] for w in cc["contributionCalendar"]["weeks"] if w["contributionDays"]]
    return {
        "week_starts": week_starts,
        "total": cc["contributionCalendar"]["totalContributions"],
        "commits": cc["totalCommitContributions"], "prs": cc["totalPullRequestContributions"],
        "issues": cc["totalIssueContributions"], "current_streak": current, "longest_streak": longest,
    }


# --------------------------------------------------------------------------- helpers

def color_for(lang: str) -> str:
    if lang in LANG_COLORS:
        return LANG_COLORS[lang]
    h = int(hashlib.md5(lang.encode()).hexdigest()[:6], 16)
    hue = h % 360
    return f"hsl({hue},70%,60%)"


def wrap(text: str, width: int, max_lines: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + (1 if cur else 0) <= width:
            cur = f"{cur} {w}".strip()
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: width - 1].rstrip(" .,") + "…"
    return lines


def x(s) -> str:
    return escape(str(s), quote=True)


def iso_cube(cx: float, cy: float, s: float, top: str, left: str, right: str, extra: str = "") -> str:
    k = 0.866 * s
    return (
        f'<g {extra}>'
        f'<polygon points="{cx},{cy - s} {cx + k},{cy - s / 2} {cx},{cy} {cx - k},{cy - s / 2}" fill="{top}"/>'
        f'<polygon points="{cx - k},{cy - s / 2} {cx},{cy} {cx},{cy + s} {cx - k},{cy + s / 2}" fill="{left}"/>'
        f'<polygon points="{cx},{cy} {cx + k},{cy - s / 2} {cx + k},{cy + s / 2} {cx},{cy + s}" fill="{right}"/>'
        f'</g>'
    )


# emerald, amber, coral, teal: warm and green shades, no purple or blue
CUBE_SETS = [("#6ee7b7", "#10b981", "#065f46"), ("#fcd34d", "#f59e0b", "#92400e"), ("#fdba74", "#f97316", "#9a3412"), ("#5eead4", "#14b8a6", "#115e59")]
SPECTRUM = ["#34d399", "#2dd4bf", "#fbbf24", "#fb923c"]


# The GitHub stats cards get their own shades so they stand apart from the featured cards.
STATS_SPECTRUM = ["#fb7185", "#f472b6", "#fda4af", "#fcd34d"]
STATS_CUBES = [("#fda4af", "#fb7185", "#9f1239"), ("#f9a8d4", "#ec4899", "#9d174d"),
               ("#fed7aa", "#fdba74", "#c2410c"), ("#fde68a", "#fcd34d", "#a16207")]


def spectrum_stops(colors: list[str] | None = None) -> str:
    colors = colors or SPECTRUM
    n = len(colors) - 1
    return "".join(f'<stop offset="{i / n:.2f}" stop-color="{c}"/>' for i, c in enumerate(colors))


def plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


# --------------------------------------------------------------------------- header

def iso_slab(cx: float, cy: float, a: float, h: float, top: str, left: str, right: str, edge: str) -> str:
    b = a * 0.5
    return (
        f'<polygon points="{cx - a},{cy} {cx},{cy + b} {cx},{cy + b + h} {cx - a},{cy + h}" fill="{left}"/>'
        f'<polygon points="{cx},{cy + b} {cx + a},{cy} {cx + a},{cy + h} {cx},{cy + b + h}" fill="{right}"/>'
        f'<polygon points="{cx},{cy - b} {cx + a},{cy} {cx},{cy + b} {cx - a},{cy}" fill="{top}" stroke="{edge}" stroke-width="1.4"/>'
    )


def header_svg(cfg: dict) -> str:
    W, H, horizon = 1200, 360, 282
    p = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="{x(cfg["name"])}">']
    p.append(f"""<defs>
<linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0e0f11"/><stop offset="1" stop-color="#17181b"/></linearGradient>
<radialGradient id="halo" cx=".5" cy=".42" r=".5"><stop offset="0" stop-color="#f59e0b" stop-opacity=".16"/><stop offset="1" stop-color="#f59e0b" stop-opacity="0"/></radialGradient>
<radialGradient id="haloL" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#10b981" stop-opacity=".2"/><stop offset="1" stop-color="#10b981" stop-opacity="0"/></radialGradient>
<radialGradient id="haloR" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#f97316" stop-opacity=".18"/><stop offset="1" stop-color="#f97316" stop-opacity="0"/></radialGradient>
<linearGradient id="hz" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="{W}" y2="0">{spectrum_stops()}</linearGradient>
<linearGradient id="floor" gradientUnits="userSpaceOnUse" x1="0" y1="{horizon}" x2="0" y2="{H}"><stop offset="0" stop-color="#2dd4bf" stop-opacity="0"/><stop offset=".6" stop-color="#34d399" stop-opacity=".3"/><stop offset="1" stop-color="#fbbf24" stop-opacity=".5"/></linearGradient>
<linearGradient id="bar" x1="0" x2="1" spreadMethod="reflect">{spectrum_stops()}
<animateTransform attributeName="gradientTransform" type="translate" values="-1 0;1 0" dur="4s" repeatCount="indefinite"/></linearGradient>
<linearGradient id="globe" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#2dd4bf" stop-opacity=".22"/><stop offset=".55" stop-color="#34d399" stop-opacity=".08"/><stop offset="1" stop-color="#f97316" stop-opacity=".14"/></linearGradient>
<linearGradient id="gstroke" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#5eead4"/><stop offset="1" stop-color="#fbbf24"/></linearGradient>
<pattern id="dots" width="24" height="24" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1" fill="#a8a29e" fill-opacity=".12"/></pattern>
<clipPath id="card"><rect width="{W}" height="{H}" rx="24"/></clipPath>
<clipPath id="ground"><rect x="0" y="{horizon}" width="{W}" height="{H - horizon}"/></clipPath>
</defs>
<style>
.t{{font-family:{FONT}}}
.fade{{animation:fi 1.2s ease-out both}}
@keyframes fi{{from{{opacity:0}}to{{opacity:1}}}}
</style>""")
    p.append('<g clip-path="url(#card)">')
    p.append(f'<rect width="{W}" height="{H}" fill="url(#bg)"/><rect width="{W}" height="{horizon}" fill="url(#dots)"/>')
    p.append(f'<ellipse cx="600" cy="150" rx="520" ry="200" fill="url(#halo)"/>'
             f'<ellipse cx="150" cy="170" rx="260" ry="170" fill="url(#haloL)"/><ellipse cx="1060" cy="150" rx="260" ry="170" fill="url(#haloR)"/>')
    # perspective floor, kept calm
    p.append(f'<g clip-path="url(#ground)"><rect x="0" y="{horizon}" width="{W}" height="{H - horizon}" fill="#0b0b0d"/>')
    for i in range(-16, 17):
        p.append(f'<line x1="600" y1="{horizon - 30}" x2="{600 + i * 90}" y2="{H + 40}" stroke="url(#floor)" stroke-width="1"/>')
    n = 6
    for i in range(n):
        b = f'-{i * 4 / n:.2f}s'
        anim = 'dur="4s" begin="{0}" repeatCount="indefinite" calcMode="spline" keyTimes="0;1" keySplines=".55 0 1 .45"'.format(b)
        p.append(f'<line x1="0" x2="{W}" y1="{horizon}" y2="{horizon}" stroke="url(#hz)" stroke-width="1">'
                 f'<animate attributeName="y1" values="{horizon};{H + 4}" {anim}/><animate attributeName="y2" values="{horizon};{H + 4}" {anim}/>'
                 f'<animate attributeName="stroke-opacity" values="0;.55" dur="4s" begin="{b}" repeatCount="indefinite"/></line>')
    p.append(f'<rect x="0" y="{horizon}" width="{W}" height="1.5" fill="url(#hz)" opacity=".75"/></g>')
    # left: floating isometric layer stack (data, models, apps)
    slabs = [(118, "#fb923c", "#c2410c", "#7c2d12", "#fdba74", 0.0, "APPS"),
             (162, "#fbbf24", "#b45309", "#78350f", "#fcd34d", 0.6, "MODELS"),
             (206, "#34d399", "#047857", "#064e3b", "#6ee7b7", 1.2, "DATA")]
    p.append('<g>')
    p.append('<ellipse cx="130" cy="252" rx="76" ry="13" fill="#000" opacity=".45"/>')
    for cy, top, left, right, edge, delay, label in reversed(slabs):
        p.append(f'<g><animateTransform attributeName="transform" type="translate" values="0 0;0 -6;0 0" dur="4.5s" begin="-{delay}s" repeatCount="indefinite" calcMode="spline" keyTimes="0;.5;1" keySplines=".45 0 .55 1;.45 0 .55 1"/>'
                 + iso_slab(130, cy, 72, 12, top + "", left, right, edge).replace(f'fill="{top}"', f'fill="{top}" fill-opacity=".28"')
                 + f'<circle cx="130" cy="{cy}" r="3" fill="{edge}"><animate attributeName="opacity" values="1;.3;1" dur="2.4s" begin="-{delay}s" repeatCount="indefinite"/></circle>'
                 + f'<text class="t" x="210" y="{cy + 10}" font-size="10.5" font-weight="700" letter-spacing="2" fill="{edge}" fill-opacity=".85">{label}</text></g>')
    p.append('</g>')
    # right: rotating wireframe globe with an orbiting satellite
    gx, gy, r = 1078, 158, 64
    p.append(f'<g><ellipse cx="{gx}" cy="{gy + r + 26}" rx="{r * .9:.0f}" ry="12" fill="#000" opacity=".45"/>'
             f'<circle cx="{gx}" cy="{gy}" r="{r}" fill="url(#globe)" stroke="url(#gstroke)" stroke-opacity=".9" stroke-width="1.4"/>')
    for lat in (-55, -28, 0, 28, 55):
        rad = math.radians(lat)
        rx = r * math.cos(rad)
        p.append(f'<ellipse cx="{gx}" cy="{gy + r * math.sin(rad):.1f}" rx="{rx:.1f}" ry="{rx * .16:.1f}" fill="none" stroke="#34d399" stroke-opacity=".38"/>')
    for i in range(6):
        p.append(f'<ellipse cx="{gx}" cy="{gy}" rx="{r}" ry="{r}" fill="none" stroke="#fcd34d" stroke-opacity=".45">'
                 f'<animate attributeName="rx" values="{r};0;{r}" keyTimes="0;.5;1" calcMode="spline" keySplines=".45 0 .55 1;.45 0 .55 1" dur="9s" begin="-{i * 1.5:.1f}s" repeatCount="indefinite"/></ellipse>')
    orbit = f"M {gx - 100} {gy} a 100 28 0 1 0 200 0 a 100 28 0 1 0 -200 0"
    p.append(f'<g transform="rotate(-18 {gx} {gy})"><path d="{orbit}" fill="none" stroke="#fb923c" stroke-opacity=".55" stroke-dasharray="3 6"/>'
             f'<circle r="5" fill="#5eead4"><animateMotion dur="7s" repeatCount="indefinite" path="{orbit}"/></circle></g></g>')
    # name: solid, high contrast, crisp extrusion (no blur)
    name = x(cfg["name"])
    fs = 50 if len(cfg["name"]) <= 24 else 42
    for d, shade in ((4, "#0a0a0b"), (3, "#1a1b1e"), (2, "#2a2b2f"), (1, "#44464c")):
        p.append(f'<text class="t" x="{600 + d * .6:.1f}" y="{150 + d}" text-anchor="middle" font-size="{fs}" font-weight="800" fill="{shade}">{name}</text>')
    p.append(f'<text class="t" x="600" y="150" text-anchor="middle" font-size="{fs}" font-weight="800" fill="#fafaf9">{name}</text>')
    p.append('<rect x="480" y="168" width="240" height="3" rx="1.5" fill="url(#bar)"/>')
    p.append(f'<text class="t fade" x="600" y="210" text-anchor="middle" font-size="20" font-weight="600" fill="#e7e5e4" style="animation-delay:.3s">{x(cfg["headline"])}</text>')
    p.append(f'<text class="t fade" x="600" y="240" text-anchor="middle" font-size="15.5" fill="#a8a29e" style="animation-delay:.7s" letter-spacing="1">{x(cfg["focus"])}</text>')
    p.append(f'<rect width="{W}" height="{H}" rx="24" fill="none" stroke="#2e3035"/></g></svg>')
    return "\n".join(p)


# --------------------------------------------------------------------------- typing

def typing_svg(lines: list[str]) -> str:
    W, H, fs = 820, 56, 22
    char_w = fs * 0.6
    slot, type_t, hold_t, del_t = 4.6, 1.7, 1.9, 0.6
    T = slot * len(lines)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="{x(" | ".join(lines))}">',
             f'<style>.c{{font-family:{MONO};font-size:{fs}px;fill:#fbbf5e}}</style>',
             '<defs><linearGradient id="tg" x1="0" x2="1">' + spectrum_stops() + '</linearGradient></defs>']
    for i, line in enumerate(lines):
        tw = len(line) * char_w
        x0 = (W - tw) / 2
        s = i * slot / T
        a = (i * slot + type_t) / T
        b = (i * slot + type_t + hold_t) / T
        c = (i * slot + type_t + hold_t + del_t) / T
        kt = f"0;{s:.4f};{a:.4f};{b:.4f};{c:.4f};1"
        widths = f"0;0;{tw:.1f};{tw:.1f};0;0"
        xs = f"{x0:.1f};{x0:.1f};{x0 + tw:.1f};{x0 + tw:.1f};{x0:.1f};{x0:.1f}"
        vis = f"0;1;1;1;0;0"
        parts.append(f'<clipPath id="m{i}"><rect x="{x0:.1f}" y="0" height="{H}" width="0">'
                     f'<animate attributeName="width" values="{widths}" keyTimes="{kt}" dur="{T}s" repeatCount="indefinite"/></rect></clipPath>')
        parts.append(f'<text class="c" x="{x0:.1f}" y="{H / 2 + fs * 0.35:.1f}" textLength="{tw:.1f}" lengthAdjust="spacingAndGlyphs" fill="url(#tg)" style="fill:url(#tg)" clip-path="url(#m{i})">{x(line)}</text>')
        parts.append(f'<rect y="{H / 2 - fs * 0.6:.1f}" width="3" height="{fs * 1.2:.1f}" fill="#fb923c" x="{x0:.1f}" opacity="0">'
                     f'<animate attributeName="x" values="{xs}" keyTimes="{kt}" dur="{T}s" repeatCount="indefinite"/>'
                     f'<animate attributeName="opacity" values="{vis}" keyTimes="{kt}" calcMode="discrete" dur="{T}s" repeatCount="indefinite"/></rect>')
    parts.append("</svg>")
    return "\n".join(parts)


# --------------------------------------------------------------------------- stats

def card_frame(W: int, H: int, title: str, inner: str, label: str) -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="{x(label)}">
<defs><linearGradient id="cbg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#141518"/><stop offset="1" stop-color="#1c1d21"/></linearGradient>
<linearGradient id="edge" x1="0" y1="0" x2="1" y2="1">{spectrum_stops(STATS_SPECTRUM)}</linearGradient>
<linearGradient id="ttl" x1="0" x2="1">{spectrum_stops(STATS_SPECTRUM)}</linearGradient></defs>
<style>.t{{font-family:{FONT}}} .f{{animation:f .7s ease-out both}} @keyframes f{{from{{opacity:0;transform:translateX(-6px)}}to{{opacity:1;transform:none}}}}</style>
<rect x="6" y="8" width="{W - 8}" height="{H - 10}" rx="16" fill="#000" opacity=".45"/>
<rect x="1" y="1" width="{W - 8}" height="{H - 10}" rx="16" fill="url(#cbg)" stroke="url(#edge)" stroke-opacity=".7" stroke-width="1.5"/>
<text class="t" x="24" y="36" font-size="18" font-weight="700" fill="url(#ttl)" style="fill:url(#ttl)">{x(title)}</text>
{inner}
</svg>"""


def stats_svg(data: dict, cfg: dict) -> str:
    W, H = 500, 210
    repos = [r for r in data["repos"] if not r["fork"] and r["name"] not in cfg["exclude_repos"]]
    stars = sum(r["stars"] for r in repos)
    langs = {l for r in repos for l in r["languages"] if l not in cfg["exclude_languages"]}
    c = data.get("contributions")
    rows = []
    if c:
        rows += [("Contributions (last year)", c["total"]), ("Commits", c["commits"]), ("Pull requests", c["prs"]),
                 ("Current streak", plural(c["current_streak"], "day")), ("Longest streak", plural(c["longest_streak"], "day"))]
    rows += [("Public repositories", len(repos)), ("Stars earned", stars), ("Languages used", len(langs))]
    rows = rows[:8]
    inner = []
    col_x = [24, 262]
    for i, (k, v) in enumerate(rows):
        cx = col_x[i // 4]
        y = 72 + (i % 4) * 34
        ci = STATS_CUBES[i % len(STATS_CUBES)]
        inner.append(f'<g class="f" style="animation-delay:{0.15 * i:.2f}s">'
                     + iso_cube(cx + 7, y - 6, 7, *ci)
                     + f'<text class="t" x="{cx + 22}" y="{y}" font-size="13.5" fill="#d6d3d1">{x(k)}</text>'
                     f'<text class="t" x="{cx + 214}" y="{y}" font-size="14.5" font-weight="700" fill="#fafaf9" text-anchor="end">{x(v)}</text></g>')
    return card_frame(W, H, "GitHub stats", "\n".join(inner), "GitHub stats")


def languages_svg(data: dict, cfg: dict) -> str:
    W, H = 500, 210
    totals: dict[str, int] = {}
    for r in data["repos"]:
        if r["fork"] or r["name"] in cfg["exclude_repos"]:
            continue
        for lang, b in r["languages"].items():
            if lang in cfg["exclude_languages"]:
                continue
            totals[lang] = totals.get(lang, 0) + b
    total = sum(totals.values()) or 1
    ranked = sorted(totals.items(), key=lambda kv: -kv[1])
    top = ranked[:8]
    other = sum(b for _, b in ranked[8:])
    if other:
        top = top[:7] + [("Other", other + sum(b for _, b in ranked[7:8]))]
    bar_x, bar_w, bar_y = 24, W - 56, 54
    inner = [f'<clipPath id="bar"><rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="10" rx="5">'
             f'<animate attributeName="width" from="0" to="{bar_w}" dur="1.4s" fill="freeze" calcMode="spline" keyTimes="0;1" keySplines=".2 .8 .2 1"/></rect></clipPath>',
             f'<rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="10" rx="5" fill="#26282c"/><g clip-path="url(#bar)">']
    cur = bar_x
    for lang, b in top:
        w = bar_w * b / total
        inner.append(f'<rect x="{cur:.2f}" y="{bar_y}" width="{w + 0.5:.2f}" height="10" fill="{"#78716c" if lang == "Other" else color_for(lang)}"/>')
        cur += w
    inner.append("</g>")
    for i, (lang, b) in enumerate(top):
        col, row = i // 4, i % 4
        lx = 26 + col * 236
        ly = 96 + row * 28
        pct = 100 * b / total
        colr = "#78716c" if lang == "Other" else color_for(lang)
        inner.append(f'<g class="f" style="animation-delay:{0.6 + 0.12 * i:.2f}s"><circle cx="{lx + 5}" cy="{ly - 4}" r="5.5" fill="{colr}"/>'
                     f'<text class="t" x="{lx + 18}" y="{ly}" font-size="13.5" fill="#d6d3d1">{x(lang)}</text>'
                     f'<text class="t" x="{lx + 212}" y="{ly}" font-size="13.5" font-weight="700" fill="#fafaf9" text-anchor="end">{pct:.1f}%</text></g>')
    if not totals:
        inner.append('<text class="t" x="24" y="110" font-size="14" fill="#a8a29e">No language data yet</text>')
    return card_frame(W, H, "Most used languages", "\n".join(inner), "Most used languages")


# --------------------------------------------------------------------------- project cards

def repo_card_svg(repo: dict, title: str, idx: int, live: bool = False) -> str:
    W, H = 440, 172
    t, l, r = CUBE_SETS[idx % len(CUBE_SETS)]
    nxt_t, nxt, _ = CUBE_SETS[(idx + 1) % len(CUBE_SETS)]
    desc = wrap(repo["description"] or "No description yet.", 54, 3)
    lang = repo["language"] or ""
    lines = "".join(f'<text class="t" x="24" y="{76 + i * 20}" font-size="13" fill="#d6d3d1">{x(s)}</text>' for i, s in enumerate(desc))
    title = title if len(title) <= 40 else title[:39] + "…"
    meta = ""
    if lang:
        meta += f'<circle cx="30" cy="{H - 30}" r="6" fill="{color_for(lang)}"/><text class="t" x="44" y="{H - 25}" font-size="13" fill="#a8a29e">{x(lang)}</text>'
    sx = 44 + len(lang) * 7.5 + 22 if lang else 24
    meta += (f'<path transform="translate({sx:.0f} {H - 38}) scale(.8)" fill="#fbbf24" d="M8 .25a.75.75 0 0 1 .673.418l1.882 3.815 4.21.612a.75.75 0 0 1 .416 1.279l-3.046 2.97.719 4.192a.751.751 0 0 1-1.088.791L8 12.347l-3.766 1.98a.75.75 0 0 1-1.088-.79l.72-4.194L.818 6.374a.75.75 0 0 1 .416-1.28l4.21-.611L7.327.668A.75.75 0 0 1 8 .25Z"/>'
             f'<text class="t" x="{sx + 18:.0f}" y="{H - 25}" font-size="13" fill="#a8a29e">{repo["stars"]}</text>')
    if live:
        meta += (f'<g transform="translate({W - 104} {H - 44})"><rect width="80" height="24" rx="12" fill="#052e1a" stroke="#22c55e"/>'
                 f'<circle cx="16" cy="12" r="4" fill="#22c55e"><animate attributeName="opacity" values="1;.25;1" dur="1.6s" repeatCount="indefinite"/></circle>'
                 f'<text class="t" x="28" y="16.5" font-size="12" font-weight="700" fill="#86efac">LIVE</text></g>')
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="{x(title)}">
<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#141518"/><stop offset="1" stop-color="#1c1d21"/></linearGradient>
<linearGradient id="e" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{l}"/><stop offset="1" stop-color="{nxt}"/></linearGradient>
<linearGradient id="tt" x1="0" x2="1"><stop offset="0" stop-color="{t}"/><stop offset="1" stop-color="{nxt_t}"/></linearGradient>
<linearGradient id="s" x1="0" x2="1"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".09"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>
<clipPath id="c"><rect x="1" y="1" width="{W - 10}" height="{H - 12}" rx="16"/></clipPath></defs>
<style>.t{{font-family:{FONT}}}</style>
<rect x="8" y="10" width="{W - 10}" height="{H - 12}" rx="16" fill="#000" opacity=".5"/>
<rect x="1" y="1" width="{W - 10}" height="{H - 12}" rx="16" fill="url(#g)" stroke="url(#e)" stroke-width="1.6"/>
<g clip-path="url(#c)"><rect x="-200" y="0" width="160" height="{H}" fill="url(#s)" transform="skewX(-20)">
<animate attributeName="x" values="-200;{W + 200}" dur="5s" begin="{idx * 0.7:.1f}s" repeatCount="indefinite"/></rect></g>
<g><animateTransform attributeName="transform" type="translate" values="0 0;0 -5;0 0" dur="3.6s" begin="-{idx * 0.5:.1f}s" repeatCount="indefinite"/>{iso_cube(W - 46, 40, 17, t, l, r)}</g>
<path transform="translate(22 26)" fill="#a8a29e" d="M2 2.5A2.5 2.5 0 0 1 4.5 0h8.75a.75.75 0 0 1 .75.75v12.5a.75.75 0 0 1-.75.75h-2.5a.75.75 0 0 1 0-1.5h1.75v-2h-8a1 1 0 0 0-.714 1.7.75.75 0 1 1-1.072 1.05A2.495 2.495 0 0 1 2 11.5Zm10.5-1h-8a1 1 0 0 0-1 1v6.708A2.486 2.486 0 0 1 4.5 9h8ZM5 12.25a.25.25 0 0 1 .25-.25h3.5a.25.25 0 0 1 .25.25v3.25a.25.25 0 0 1-.4.2l-1.45-1.087a.249.249 0 0 0-.3 0L5.4 15.7a.25.25 0 0 1-.4-.2Z"/>
<text class="t" x="46" y="39" font-size="{16.5 if len(title) <= 30 else 14.5}" font-weight="700" fill="url(#tt)">{x(title)}</text>
{lines}
{meta}
</svg>"""


# --------------------------------------------------------------------------- footer

def footer_svg() -> str:
    W, H = 1200, 120
    # three shaded waves, back to front: emerald, gold, orange; each fades from a bright crest to a dark base
    specs = [("#34d399", "#064e3b", .55, 9, 0), ("#fbbf24", "#78350f", .7, 12, -3), ("#fb923c", "#7c2d12", .85, 15, -6)]
    defs, waves = [], []
    for i, (top, base, op, dur, beg) in enumerate(specs):
        y = 40 + i * 14
        a = 18 - i * 3
        defs.append(f'<linearGradient id="w{i}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{top}"/><stop offset="1" stop-color="{base}"/></linearGradient>')
        d1 = f"M0 {y} C 200 {y - a} 400 {y + a} 600 {y} S 1000 {y - a} 1200 {y} V {H} H 0 Z"
        d2 = f"M0 {y} C 200 {y + a} 400 {y - a} 600 {y} S 1000 {y + a} 1200 {y} V {H} H 0 Z"
        waves.append(f'<path fill="url(#w{i})" fill-opacity="{op}" d="{d1}"><animate attributeName="d" values="{d1};{d2};{d1}" dur="{dur}s" begin="{beg}s" repeatCount="indefinite"/></path>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="footer">'
            f'<defs>{"".join(defs)}</defs>{"".join(waves)}</svg>')


# --------------------------------------------------------------------------- section titles and legends

SECTIONS = [
    ("about", "About me", "Who I am and what I build"),
    ("stack", "Tech stack", "Languages and tools, updated as I use new ones"),
    ("live", "Live projects", "My apps you can open and use right now"),
    ("contrib3d", "My contributions in 3D", "A year of my GitHub activity as a city of blocks"),
    ("stats", "GitHub stats", "Live numbers across all my public repositories"),
    ("featured", "Featured projects", "Hand-picked work from my studies, internship and own ideas"),
    ("latest", "Recently updated", "The repositories I pushed to most recently"),
    ("snake", "Contribution snake", "A snake that eats every day I contributed"),
]


def section_title_svg(title: str, subtitle: str, idx: int) -> str:
    W, H = 900, 84
    t, l, r = CUBE_SETS[idx % len(CUBE_SETS)]
    tw = len(title) * 14.6
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="{x(title)}">
<defs><linearGradient id="u" gradientUnits="userSpaceOnUse" x1="78" y1="0" x2="{78 + tw:.0f}" y2="0" spreadMethod="reflect">{spectrum_stops()}
<animateTransform attributeName="gradientTransform" type="translate" values="0 0;{tw:.0f} 0;0 0" dur="6s" repeatCount="indefinite"/></linearGradient>
<linearGradient id="fade" x1="0" x2="1"><stop offset="0" stop-color="#2e3035"/><stop offset="1" stop-color="#2e3035" stop-opacity="0"/></linearGradient></defs>
<style>.t{{font-family:{FONT}}}</style>
<ellipse cx="40" cy="70" rx="20" ry="4" fill="#000" opacity=".5"/>
<g><animateTransform attributeName="transform" type="translate" values="0 0;0 -4;0 0" dur="3.2s" repeatCount="indefinite" calcMode="spline" keyTimes="0;.5;1" keySplines=".45 0 .55 1;.45 0 .55 1"/>
{iso_cube(40, 30, 20, t, l, r)}</g>
<text class="t" x="78" y="40" font-size="27" font-weight="800" fill="#fafaf9">{x(title)}</text>
<rect x="78" y="50" width="{tw:.0f}" height="3" rx="1.5" fill="url(#u)"/>
<rect x="{84 + tw:.0f}" y="51" width="{W - 90 - tw:.0f}" height="1" fill="url(#fade)"/>
<text class="t" x="78" y="74" font-size="14" fill="#a8a29e">{x(subtitle)}</text>
</svg>"""


LEVELS = ["#1f2023", "#047857", "#34d399", "#fbbf24", "#fb923c"]


def _shade(hex_col: str, f: float) -> str:
    h = hex_col.lstrip("#")
    return "#" + "".join(f"{max(0, min(255, int(int(h[i:i + 2], 16) * f))):02x}" for i in (0, 2, 4))


def legend_svg(kind: str) -> str:
    W, H = 860, 60
    p = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="Colour legend">',
         f'<style>.t{{font-family:{FONT}}}</style>',
         f'<rect x="1" y="1" width="{W - 2}" height="{H - 2}" rx="12" fill="#141518" stroke="#2e3035"/>',
         '<text class="t" x="20" y="35" font-size="13.5" fill="#a8a29e">Less</text>']
    x0 = 62
    for i, col in enumerate(LEVELS):
        cx = x0 + i * 32 + 10
        if kind == "3d":
            top = "#3a3c42" if i == 0 else col
            h = 3 + i * 5
            p.append(iso_slab(cx, 41 - h, 10, h, top, _shade(top, .62), _shade(top, .42), _shade(top, 1.15)))
        else:
            p.append(f'<rect x="{cx - 8}" y="22" width="16" height="16" rx="3.5" fill="{col}"/>')
    sep = x0 + 5 * 32 + 6
    p.append(f'<text class="t" x="{sep}" y="35" font-size="13.5" fill="#a8a29e">More</text>')
    sep += 50
    p.append(f'<rect x="{sep}" y="16" width="1" height="28" fill="#2e3035"/>')
    if kind == "3d":
        note = "One block per day. Taller, warmer blocks mean more contributions that day."
    else:
        note = "One square per day. The snake eats every day that has contributions."
        for k, col in enumerate(["#fb923c", "#fbbf24", "#34d399"]):
            sz = 12 - k * 1.5
            p.append(f'<rect x="{sep + 18 + k * 13}" y="{30 - sz / 2:.1f}" width="{sz:.1f}" height="{sz:.1f}" rx="3" fill="{col}"/>')
        sep += 48
    p.append(f'<text class="t" x="{sep + 18}" y="35" font-size="13.5" fill="#d6d3d1">{x(note)}</text></svg>')
    return "".join(p)


def all_repos_md(data: dict, cfg: dict) -> str:
    repos = [r for r in data["repos"] if not r["fork"] and r["name"] not in cfg["exclude_repos"]]
    repos.sort(key=lambda r: r.get("pushed_at") or "", reverse=True)
    live = cfg.get("live_sites", {})
    lines = [f"<details>\n<summary><b>📂 View all {len(repos)} repositories</b></summary>\n",
             "| Repository | What it is | Language | ⭐ | Last push | Live |", "|---|---|---|---|---|---|"]
    for r in repos:
        desc = (r["description"] or ("No code yet" if not r.get("size", 1) else "")).replace("|", "/")
        if len(desc) > 90:
            desc = desc[:89].rstrip() + "…"
        site = f"[Open]({live[r['name']]})" if r["name"] in live else "-"
        lines.append(f'| [**{r["name"]}**]({r["url"]}) | {desc} | {r["language"] or "-"} | {r["stars"]} | {(r["pushed_at"] or "")[:10] or "-"} | {site} |')
    lines.append("\n</details>")
    return "\n".join(lines)


# --------------------------------------------------------------------------- README sections

def replace_section(text: str, name: str, body: str) -> str:
    pat = re.compile(rf"(<!--{name}:START-->)(.*?)(<!--{name}:END-->)", re.S)
    if not pat.search(text):
        print(f"marker {name} not found in README", file=sys.stderr)
        return text
    return pat.sub(lambda m: f"{m.group(1)}\n{body}\n{m.group(3)}", text)


def tech_stack_md(data: dict, cfg: dict) -> str:
    totals: dict[str, int] = {}
    for r in data["repos"]:
        if r["fork"] or r["name"] in cfg["exclude_repos"]:
            continue
        for lang, b in r["languages"].items():
            if lang not in cfg["exclude_languages"]:
                totals[lang] = totals.get(lang, 0) + b
    ordered = [l for l, _ in sorted(totals.items(), key=lambda kv: -kv[1])]
    icons, extra = [], []
    for lang in ordered:
        icon = LANG_ICONS.get(lang)
        if icon and icon not in icons:
            icons.append(icon)
        elif not icon:
            extra.append(lang)
    for t in cfg["tools"]:
        if t not in icons:
            icons.append(t)
    out = []
    per_row = 12
    for i in range(0, len(icons), per_row):
        out.append(f'<img src="https://skillicons.dev/icons?i={",".join(icons[i:i + per_row])}&perline={per_row}&theme=dark" alt="Tech stack: {", ".join(icons[i:i + per_row])}"/><br/>')
    if extra:
        badges = " ".join(
            f'<img src="https://img.shields.io/badge/{x(l.replace("-", "--").replace(" ", "%20"))}-0b1023?style=for-the-badge&logoColor=white" alt="{x(l)}"/>'
            for l in extra)
        out.append(badges)
    return "\n".join(out)


def featured_md(data: dict, cfg: dict, written: list[str]) -> str:
    cells = []
    for name in written:
        cells.append(f'<a href="https://github.com/{cfg["username"]}/{name}"><img src="assets/cards/{name}.svg" width="49%" alt="{x(name)}"/></a>')
    rows = []
    for i in range(0, len(cells), 2):
        rows.append("".join(cells[i:i + 2]))
    return "\n".join(rows)


def live_md(cfg: dict) -> str:
    """One badge per live site, centred, with a little space between them."""
    from urllib.parse import quote
    badges = []
    for name, url in cfg.get("live_sites", {}).items():
        title = cfg.get("featured_titles", {}).get(name, name.replace("-", " "))
        msg = quote(title.replace("-", "--").replace("_", "__"), safe="")
        badges.append(f'<a href="{x(url)}"><img src="https://img.shields.io/badge/LIVE-{msg}-16a34a?style=for-the-badge&logo=googlechrome&logoColor=white" alt="Live site: {x(title)}"/></a>')
    return "\n&nbsp;&nbsp;\n".join(badges) if badges else "<sub>No live sites yet.</sub>"


def latest_md(data: dict, cfg: dict) -> str:
    repos = [r for r in data["repos"] if not r["fork"] and r["name"] not in cfg["exclude_repos"]
             and r["pushed_at"] and r.get("size", 1) > 0]
    repos.sort(key=lambda r: r["pushed_at"], reverse=True)
    lines = ["| Repository | What it is | Language | Last push |", "|---|---|---|---|"]
    for r in repos[: cfg.get("latest_count", 5)]:
        desc = (r["description"] or "").replace("|", "/")
        if len(desc) > 90:
            desc = desc[:89].rstrip() + "…"
        when = r["pushed_at"][:10]
        lines.append(f'| [**{r["name"]}**]({r["url"]}) | {desc} | {r["language"] or "-"} | {when} |')
    return "\n".join(lines)


# --------------------------------------------------------------------------- main

def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    old = path.read_text(encoding="utf-8") if path.exists() else None
    if old != content:
        path.write_text(content, encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", help="use a saved data snapshot instead of the GitHub API")
    args = ap.parse_args()
    cfg = json.loads((ROOT / "profile.config.json").read_text(encoding="utf-8"))
    username = os.environ.get("GH_USER") or cfg["username"]
    cfg["username"] = username
    if args.data:
        data = json.loads(Path(args.data).read_text(encoding="utf-8"))
    else:
        data = fetch_live(username, os.environ.get("GITHUB_TOKEN"))

    lines = list(cfg["typing_lines"])
    if cfg.get("typing_latest_push"):
        recent = sorted((r for r in data["repos"] if not r["fork"] and r["name"] not in cfg["exclude_repos"]
                         and r["pushed_at"] and r.get("size", 1) > 0),
                        key=lambda r: r["pushed_at"], reverse=True)
        if recent:
            lines.append(f"Latest push: {recent[0]['name']}")

    write(ASSETS / "header.svg", header_svg(cfg))
    write(ASSETS / "typing.svg", typing_svg(lines))
    write(ASSETS / "stats.svg", stats_svg(data, cfg))
    write(ASSETS / "languages.svg", languages_svg(data, cfg))
    write(ASSETS / "footer.svg", footer_svg())
    for i, (slug, title, sub) in enumerate(SECTIONS):
        write(ASSETS / "titles" / f"{slug}.svg", section_title_svg(title, sub, i))
    write(ASSETS / "legend-3d.svg", legend_svg("3d"))
    write(ASSETS / "legend-snake.svg", legend_svg("snake"))
    c = data.get("contributions") or {}
    if c.get("week_starts"):
        write(ASSETS / "calendar.json", json.dumps({"total": c["total"], "week_starts": c["week_starts"]}) + "\n")

    by_name = {r["name"]: r for r in data["repos"]}
    written = []
    for i, name in enumerate(cfg["featured"]):
        repo = by_name.get(name)
        if not repo:
            continue
        title = cfg.get("featured_titles", {}).get(name, name.replace("-", " "))
        write(CARDS / f"{name}.svg", repo_card_svg(repo, title, i, name in cfg.get("live_sites", {})))
        written.append(name)

    readme_path = ROOT / "README.md"
    readme = readme_path.read_text(encoding="utf-8")
    readme = replace_section(readme, "TECH-STACK", tech_stack_md(data, cfg))
    readme = replace_section(readme, "LIVE", live_md(cfg))
    readme = replace_section(readme, "FEATURED", featured_md(data, cfg, written))
    readme = replace_section(readme, "LATEST", latest_md(data, cfg))
    readme = replace_section(readme, "ALL-REPOS", all_repos_md(data, cfg))
    write(readme_path, readme)
    print(f"built profile for {username}: {len(data['repos'])} repos, {len(written)} featured cards")


if __name__ == "__main__":
    main()
