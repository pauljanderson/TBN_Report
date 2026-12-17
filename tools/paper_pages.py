#!/usr/bin/env python3
"""Paper-trading hub for GitHub Pages: docs/paper/index.html plus each paper sleeve's own detail page.

Paul, 2026-12-08: "could i get reports on any of the paper trading we've done?" This reads the logs the paper
loggers already write (it never changes them), summarizes every sleeve on one page, and copies each logger's own
report next to it:

  NOISE bot paper book    drive/noise_trader/days.csv (+ days_qqq_only_until_20261124.csv): paper vs live, same bot
  NOISE basket paper      drive/noise_trader/basket_paper/            arms A / B / C, $10k each   -> noise.html (generated)
  RV1 vs SPY paper        drive/paul_experiments/rv1_spy_paper/       $10k per trade              -> rv1_spy.html
  RV1 09:45 gap reversal  drive/paul_experiments/rv1_paper/           $10k per trade (stopped)    -> rv1_0945.html
  Break paper (options)   drive/bigmoves_break_paper/                 real option quotes          -> break.html
  Big Move Radar shadow   drive/bigmoves_radar/                       straddle observations       -> radar.html
  Desi LVLS forward       drive/paul_experiments/desiano_lvls_forward levels vs placebo, not trades

"Forward" = logged on the day, after the close. "Backfill" = days replayed when a logger was first built; shown
separately, because only forward days are a real out-of-sample test.

    python tools/paper_pages.py            write docs/paper/
    python tools/paper_pages.py --push     write and push only docs/paper/ to origin/main
Scheduled as "TBN Paper Report" (weekdays 17:45 ET) through run_paper_pages.bat. Read-only on every log; no orders.
"""
from __future__ import annotations

import argparse
import html
import json
import shutil
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
DRIVE = REPO / "drive"
EXP = DRIVE / "paul_experiments"
OUT = REPO / "docs" / "paper"
URL = "https://pauljanderson.github.io/TBN_Report/paper/"
ET = ZoneInfo("America/New_York")
BASKET_FORWARD_FROM = "2026-11-19"   # basket_paper.py was scheduled 2026-11-19; earlier days were a --since backfill
STALE_DAYS = 4                       # no new log row for this many calendar days = "stopped"

COPIES = {   # docs/paper/<name> <- logger's own page
    "rv1_spy.html": EXP / "rv1_spy_paper" / "index.html",
    "rv1_0945.html": EXP / "rv1_paper" / "index.html",
    "break.html": DRIVE / "bigmoves_break_paper" / "scorecard.html",
    "radar.html": DRIVE / "bigmoves_radar" / "scorecard.html",
}

CSS = """
:root{color-scheme:light;--bg:#fff;--fg:#191919;--mut:#666;--line:rgba(11,11,11,.12);--pos:#1f7a4d;--neg:#c23b3b;
 --s1:#257de0;--s2:#e08a25;--s3:#7a5bbf;--q:#3d3d3d;--spy:#8a8a8a;--grid:#e7e7e7;--axis:#c2c2c2;--panel:#f7f7f7}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){color-scheme:dark;--bg:#191919;--fg:#efefef;--mut:#9c9c9c;
 --line:rgba(255,255,255,.12);--pos:#4fbf86;--neg:#eb6263;--s1:#338ced;--s2:#f0a04b;--s3:#a98ce8;--q:#e0e0e0;--spy:#9a9a9a;--grid:#303030;--axis:#474747;--panel:#222}}
:root[data-theme="dark"]{color-scheme:dark;--bg:#191919;--fg:#efefef;--mut:#9c9c9c;--line:rgba(255,255,255,.12);--pos:#4fbf86;
 --neg:#eb6263;--s1:#338ced;--s2:#f0a04b;--s3:#a98ce8;--q:#e0e0e0;--spy:#9a9a9a;--grid:#303030;--axis:#474747;--panel:#222}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1060px;margin:auto;padding:24px max(16px,env(safe-area-inset-left,0px)) 64px}
h1{font-size:24px;margin:0 0 4px} h2{font-size:17px;margin:30px 0 6px} .sub,.note{color:var(--mut)} .note{font-size:13px;max-width:80ch}
.wrap{overflow-x:auto} table{border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:13.5px;margin:6px 0}
th,td{padding:5px 10px;text-align:right;border-bottom:1px solid var(--line);white-space:nowrap} th{color:var(--mut);font-weight:600}
td.l,th.l{text-align:left;white-space:normal} .pos{color:var(--pos)} .neg{color:var(--neg)}
.tag{font-size:12px;padding:1px 7px;border-radius:9px;border:1px solid var(--line)} .run{color:var(--pos)} .stop{color:var(--mut)}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px 16px;margin:12px 0}
.card h2{margin:0 0 4px} a{color:var(--s1)}
svg{width:100%;height:auto;display:block;max-width:980px} svg text{fill:var(--mut);font-size:11px}
.legend span{margin-right:14px;font-size:13px} .legend i{display:inline-block;width:14px;height:3px;vertical-align:middle;margin-right:5px}
"""


# --------------------------------------------------------------------------- formatting
def usd(x: float) -> str:
    if x is None or pd.isna(x):
        return "–"
    return ("+" if x > 0 else "−" if x < 0 else "") + f"${abs(x):,.0f}" if abs(x) >= 100 else \
           ("+" if x > 0 else "−" if x < 0 else "") + f"${abs(x):,.2f}"


def pct(x: float) -> str:
    return "–" if x is None or pd.isna(x) else f"{x:+.2f}%"


def cls(x) -> str:
    return "" if x is None or pd.isna(x) or x == 0 else ("pos" if x > 0 else "neg")


def td(v, text=None, left=False) -> str:
    c = " ".join(c for c in (cls(v) if isinstance(v, (int, float)) else "", "l" if left else "") if c)
    return f"<td class='{c}'>{text if text is not None else html.escape(str(v))}</td>"


def status(last: str | None, today: date) -> str:
    if not last:
        return "<span class='tag stop'>no data</span>"
    age = (today - date.fromisoformat(str(last)[:10])).days
    return (f"<span class='tag run'>running</span>" if age <= STALE_DAYS
            else f"<span class='tag stop'>stopped {last}</span>")


def trade_stats(net_pct: pd.Series, net_usd: pd.Series) -> dict:
    n = len(net_pct)
    return {"n": n, "avg": net_pct.mean() if n else None, "win": 100 * (net_pct > 0).mean() if n else None,
            "usd": net_usd.sum() if n else 0.0}


# --------------------------------------------------------------------------- sleeves
def rv1_sleeve(folder: Path, name: str, page: str, what: str, today: date) -> dict:
    p = folder / "ledger.csv"
    if not p.exists():
        return {"name": name, "page": page, "what": what, "status": status(None, today), "rows": []}
    led = pd.read_csv(p)
    led = led[led["net_pct"].notna()]
    rows = []
    arms = sorted(led["arm"].unique()) if "arm" in led else [None]
    for arm in arms:
        for mode in ("daily", "backfill"):
            m = led[(led["mode"] == mode) & ((led["arm"] == arm) if arm else True)]
            if len(m):
                s = trade_stats(m["net_pct"], m["net_usd"])
                label = ("Forward" if mode == "daily" else "Backfill")
                rows.append((f"Arm {arm} · {label}" if arm else label, f"{m.date.min()} – {m.date.max()}", s))
    return {"name": name, "page": page, "what": what, "status": status(led.date.max() if len(led) else None, today),
            "rows": rows, "unit": "$10k per trade"}


def basket_sleeve(today: date) -> tuple[dict, pd.DataFrame, pd.DataFrame]:
    d = DRIVE / "noise_trader" / "basket_paper"
    days = pd.read_csv(d / "days.csv")
    trades = pd.read_csv(d / "trades.csv")
    trades["net_pct"] = 100 * trades["pnl"] / (trades["shares"] * trades["entry"])
    rows = []
    for arm in sorted(days.arm.unique()):
        for label, sel in (("Forward", lambda x: x.date >= BASKET_FORWARD_FROM), ("Backfill", lambda x: x.date < BASKET_FORWARD_FROM)):
            t = trades[(trades.arm == arm) & sel(trades)]
            dd = days[(days.arm == arm) & sel(days)]
            if len(dd):
                s = trade_stats(t["net_pct"], t["pnl"])
                s["usd"] = dd.pnl.sum()
                rows.append((f"Arm {arm} · {label}", f"{dd.date.min()} – {dd.date.max()}", s))
    return ({"name": "NOISE basket paper (arms A/B/C)", "page": "noise.html",
             "what": "The NOISE rules replayed each evening on Alpaca 1-minute bars: 50% QQQ + 10% in each of the 5 basket "
                     "stocks, $10,000 per arm, up to 4× leverage on calm days (the paper's sizing; live uses 1×). "
                     "A = rules as published, B = + 0.75-unit hard stop (what live trades), C = B + trailing stop.",
             "status": status(days.date.max(), today), "rows": rows, "unit": "$10k book per arm"}, days, trades)


def noise_bot_book() -> pd.DataFrame:
    """The live bot's own paper book next to its live book, per day (ALL symbols)."""
    nt = DRIVE / "noise_trader"
    frames = []
    q = nt / "days_qqq_only_until_20261124.csv"
    if q.exists():
        a = pd.read_csv(q)
        a = a[a.live.astype(str) == "True"].groupby("date", as_index=False)[["paper_pnl", "live_pnl"]].sum()
        frames.append(a)
    b = pd.read_csv(nt / "days.csv")
    frames.append(b[b.symbol == "ALL"][["date", "paper_pnl", "live_pnl"]])
    out = pd.concat(frames).groupby("date", as_index=False).sum()
    return out[(out.paper_pnl != 0) | (out.live_pnl != 0)]


def break_sleeve(today: date) -> dict:
    d = DRIVE / "bigmoves_break_paper"
    days = sorted(p for p in d.iterdir() if p.is_dir() and p.name.isdigit()) if d.exists() else []
    armed = breaks = 0
    for p in days:
        st = p / "state.json"
        if st.exists():
            arms = json.loads(st.read_text()).get("arms", {})
            armed += len(arms)
            breaks += sum(1 for a in arms.values() if a.get("status") not in ("none", "wait", None))
    last = f"{days[-1].name[:4]}-{days[-1].name[4:6]}-{days[-1].name[6:]}" if days else None
    return {"name": "Break paper (confirm, then buy one option leg)", "page": "break.html",
            "what": "After a High/Extreme radar alarm on a liquid name, a 0.5-ATR break within 30 minutes buys the next-day "
                    "ATM option on the break's side, priced at the real ask and sold at the real bid.",
            "status": status(last, today),
            "facts": f"{len(days)} days, {armed} alarms armed, {breaks} breaks so far, so no paper trades yet "
                     f"(the model expects a break on about 18% of alarms)."}


def radar_sleeve(today: date) -> dict:
    d = DRIVE / "bigmoves_radar"
    s = pd.read_csv(d / "scorecard_straddles.csv") if (d / "scorecard_straddles.csv").exists() else pd.DataFrame()
    window = json.loads((d / "FROZEN.json").read_text()).get("window", "") if (d / "FROZEN.json").exists() else ""
    days = sorted(p.name for p in d.iterdir() if p.is_dir() and p.name.isdigit()) if d.exists() else []
    last = f"{days[-1][:4]}-{days[-1][4:6]}-{days[-1][6:]}" if days else None
    tab = ""
    if len(s):
        g = s.groupby("role")
        tab = ("<div class='wrap'><table><tr><th class='l'>Straddle bought at the alarm</th><th>Count</th><th>Spread</th>"
               "<th>30 min</th><th>60 min</th><th>120 min</th><th>120 min at mid</th></tr>")
        for role in ("alarm", "control"):
            if role in g.groups:
                x = g.get_group(role)
                tab += (f"<tr><td class='l'>{'Alarm name' if role == 'alarm' else 'Control (random other name)'}</td>"
                        f"<td>{x.ret30_pct.notna().sum()}</td><td>{x.spread_pct.mean():.0f}%</td>"
                        + "".join(td(x[c].mean(), pct(x[c].mean())) for c in ("ret30_pct", "ret60_pct", "ret120_pct", "ret120_mid_pct"))
                        + "</tr>")
        tab += "</table></div>"
    return {"name": "Big Move Radar shadow (straddle observations)", "page": "radar.html",
            "what": f"Shadow scanner with settings frozen for the {window} test. For each alarm it records what an ATM "
                    "straddle would have done, bought at the ask and sold at the bid, next to a random control name. "
                    "It's a test of whether alarms pick moves, not a trading system.",
            "status": status(last, today), "table": tab}


def lvls_sleeve(today: date) -> dict:
    p = EXP / "desiano_lvls_forward" / "scores.csv"
    if not p.exists():
        return {}
    s = pd.read_csv(p)
    tab = ("<div class='wrap'><table><tr><th class='l'>Zones</th><th>Logged</th><th>Touched</th><th>Held 30 min</th>"
           "<th>Move 30 min after touch (ATR)</th></tr>")
    for grp, label in (("lvls", "Desi's levels"), ("placebo", "Placebo zones")):
        x = s[s.group == grp]
        t = x[x.status == "touched"]
        held = t.held30.astype(str).eq("True").mean() * 100 if len(t) else float("nan")
        tab += (f"<tr><td class='l'>{label}</td><td>{len(x)}</td><td>{len(t)}</td><td>{held:.0f}%</td>"
                + td(t.ret30.mean(), f"{t.ret30.mean():+.3f}") + "</tr>")
    tab += "</table></div>"
    return {"name": "Desi LVLS forward record (levels, not trades)", "page": None,
            "what": f"Desi's free daily levels on /ES, /NQ, QQQ and SPY, logged before the open and scored after the close "
                    f"against same-width placebo zones. {s.date.nunique()} days so far. Moves are signed toward a bounce.",
            "status": status(s.date.max(), today), "table": tab}


# --------------------------------------------------------------------------- pages
def sleeve_card(sl: dict) -> str:
    h = [f"<div class='card'><h2>{html.escape(sl['name'])} {sl['status']}</h2><p class='note'>{html.escape(sl['what'])}</p>"]
    if sl.get("rows"):
        h.append(f"<div class='wrap'><table><tr><th class='l'>Period</th><th class='l'>Dates</th><th>Trades</th><th>Win rate</th>"
                 f"<th>Avg per trade</th><th>Net $ ({html.escape(sl.get('unit', ''))})</th></tr>")
        for label, dates, s in sl["rows"]:
            win = "–" if s["win"] is None else f"{s['win']:.0f}%"
            h.append(f"<tr><td class='l'>{label}</td><td class='l'>{dates}</td><td>{s['n']}</td>"
                     f"<td>{win}</td>"
                     f"{td(s['avg'], pct(s['avg']))}{td(s['usd'], usd(s['usd']))}</tr>")
        h.append("</table></div>")
    if sl.get("facts"):
        h.append(f"<p>{html.escape(sl['facts'])}</p>")
    if sl.get("table"):
        h.append(sl["table"])
    if sl.get("page"):
        h.append(f"<p><a href='{sl['page']}'>Full detail →</a></p>")
    h.append("</div>")
    return "".join(h)


def lines_chart(series: dict[str, pd.Series], colors: list[str], label: str, dashes: list[str] | None = None) -> str:
    W, H, L, R, T, B = 980, 280, 64, 16, 14, 28
    idx = sorted(set().union(*[set(s.index) for s in series.values()]))
    allv = [v for s in series.values() for v in s.values] + [0.0]
    lo, hi = min(allv), max(allv)
    pad = (hi - lo) * 0.08 or 1
    lo, hi = lo - pad, hi + pad
    x = lambda i: L + i * (W - L - R) / max(1, len(idx) - 1)
    y = lambda v: T + (hi - v) / (hi - lo) * (H - T - B)
    p = [f'<line x1="{L}" x2="{W - R}" y1="{y(0):.1f}" y2="{y(0):.1f}" stroke="var(--axis)"/>']
    step = max(1.0, round((hi - lo) / 5 / 50) * 50)
    v = (lo // step + 1) * step
    while v < hi:
        if abs(v) > 1e-9:
            p.append(f'<line x1="{L}" x2="{W - R}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="var(--grid)"/>')
        p.append(f'<text x="{L - 6}" y="{y(v) + 4:.1f}" text-anchor="end">{usd(v).replace(".00", "")}</text>')
        v += step
    dashes = dashes or [""] * len(series)
    ends = []
    for (name, s), col, dash in zip(series.items(), colors, dashes):
        pts = " ".join(f"{x(idx.index(d)):.1f},{y(val):.1f}" for d, val in s.items())
        da = f' stroke-dasharray="{dash}"' if dash else ""
        p.append(f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-width="2"{da}><title>{html.escape(name)}</title></polyline>')
        d, val = s.index[-1], s.iloc[-1]
        ends.append([y(val) - 6, x(idx.index(d)) - 4, col, usd(val)])
    ends.sort()
    for k in range(1, len(ends)):               # keep end labels from overprinting
        ends[k][0] = max(ends[k][0], ends[k - 1][0] + 13)
    for yy, xx, col, txt in ends:
        p.append(f'<text x="{xx:.1f}" y="{yy:.1f}" text-anchor="end" style="fill:{col}">{txt}</text>')
    every = max(1, len(idx) // 8)
    for i, d in enumerate(idx):
        if i % every == 0 or i == len(idx) - 1:
            p.append(f'<text x="{x(i):.1f}" y="{H - 8}" text-anchor="middle">{d[5:]}</text>')
    legend = "".join(f"<span><i style='background:{c}{';opacity:.7' if dsh else ''}'></i>{html.escape(n)}</span>"
                     for n, c, dsh in zip(series, colors, dashes))
    return f"<div class='legend'>{legend}</div><svg viewBox='0 0 {W} {H}' role='img' aria-label='{html.escape(label)}'>{''.join(p)}</svg>"


# --------------------------------------------------------------------------- buy & hold comparison
BENCH_CAP = 10_000.0


def load_bench(since: str) -> tuple[dict, str]:
    """QQQ / SPY daily (date, open, close) from `since` on, shared with the NOISE live page. Schwab first (read-only),
    the repo daily file if that fails. Never raises: the hub must still build without prices."""
    sys.path.insert(0, str(REPO / "tools" / "noise_trader"))
    sys.path.insert(0, str(REPO / "tools"))
    try:
        import schwab_results as sr
    except Exception as e:  # noqa: BLE001
        print(f"benchmarks unavailable: {e}")
        return {}, ""
    client = None
    try:
        import schwab_api
        client = schwab_api.SchwabClient(schwab_api.load_config())
    except Exception as e:  # noqa: BLE001
        print(f"benchmarks: no Schwab client ({e}); using the repo daily file")
    return sr.load_benchmarks(date.fromisoformat(since), client)


def bench_curves(bench: dict, start: str) -> dict[str, pd.Series]:
    """$ gain of BENCH_CAP bought at `start`'s open (first trading day on/after it), at each close; str-date index."""
    out = {}
    for sym, rows in bench.items():
        r = [x for x in rows if str(x[0]) >= start]
        if r:
            o0 = r[0][1]
            out[sym] = pd.Series({str(d): BENCH_CAP * (c / o0 - 1) for d, _, c in r})
    return out


def on_axis(cum: pd.Series, axis: list[str]) -> pd.Series:
    """A sleeve's cumulative $ on every trading day of the axis (0 before its first day, carried over gaps)."""
    return cum.reindex(sorted(set(axis) | set(cum.index))).ffill().fillna(0.0).reindex(axis).ffill().fillna(0.0)


def max_dd(v: pd.Series) -> float:
    return float((v - v.cummax().clip(lower=0)).min()) if len(v) else 0.0


def bench_compare(title: str, start: str, sleeves: dict[str, pd.Series], bench: dict, colors: list[str],
                  how: str, src: str, chart: bool = True, end: str | None = None) -> str:
    """Chart + table + one-line verdict: each sleeve's cumulative $ on $10k vs QQQ / SPY buy & hold from `start`."""
    bc = bench_curves(bench, start)
    last = max((str(v.index.max()) for v in sleeves.values() if len(v)), default=None)
    end = min(x for x in (end, last) if x) if (end or last) else None   # same dates on both sides
    if end:
        bc = {k: v[v.index <= end] for k, v in bc.items()}
    if not bc:
        return f"<p class='note'>Buy &amp; hold comparison unavailable (no QQQ/SPY prices).</p>"
    axis = sorted(set().union(*[set(s.index) for s in bc.values()]))
    series = {k: on_axis(v, axis) for k, v in sleeves.items()}
    for sym in ("QQQ", "SPY"):
        if sym in bc:
            series[f"{sym} buy & hold"] = bc[sym].reindex(axis).ffill()
    q = series.get("QQQ buy & hold")
    sp = series.get("SPY buy & hold")
    lines = []
    for k in sleeves:
        v = series[k].iloc[-1]
        parts = [f"{'ahead of' if v >= b.iloc[-1] else 'behind'} {n} by {usd(abs(v - b.iloc[-1])).lstrip('+')}"
                 for n, b in (("QQQ", q), ("SPY", sp)) if b is not None]
        lines.append(f"<b>{html.escape(k)}</b> {usd(v)}: {' and '.join(parts)}")
    tbl = ("<div class='wrap'><table><tr><th class='l'>$10,000 from " + start[5:].replace("-", "/") +
           "</th><th>Gain</th><th>Return</th><th>Worst drop from a high</th></tr>"
           + "".join(f"<tr><td class='l'>{html.escape(k)}</td>{td(v.iloc[-1], usd(v.iloc[-1]))}"
                     f"{td(v.iloc[-1], pct(v.iloc[-1] / BENCH_CAP * 100))}<td>{usd(max_dd(v))}</td></tr>"
                     for k, v in series.items()) + "</table></div>")
    first = axis[0]
    h = [f"<h3 style='margin:14px 0 4px;font-size:15px'>{html.escape(title)}</h3>",
         f"<p>{'; '.join(lines)}.</p>"]
    if chart:
        h.append(lines_chart(series, colors + ["var(--q)", "var(--spy)"], title,
                             [""] * len(sleeves) + ["", "5 4"]))
    h += [tbl, f"<p class='note'>{how} Buy &amp; hold = $10,000 bought at the {first[5:].replace('-', '/')} open and valued "
               f"at each close, price only (no dividends). Prices: {html.escape(src)}. A few weeks is far too short to call a winner.</p>"]
    return "".join(h)


def rv1_book(folder: Path, start: str, arm: str | None = None, mode: str | None = None) -> pd.Series:
    """Cumulative $ of a $10,000 book split equally across each day's trades (compounded daily)."""
    led = pd.read_csv(folder / "ledger.csv")
    led = led[led.net_pct.notna() & (led.date >= start)]
    if arm:
        led = led[led.arm == arm]
    if mode:
        led = led[led["mode"] == mode]
    r = led.groupby("date").net_pct.mean() / 100
    return (BENCH_CAP * ((1 + r).cumprod() - 1)).sort_index()


def page(title: str, body: str, desc: str) -> str:
    now = datetime.now(ET)
    return ("<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)}</title><meta name='description' content='{html.escape(desc)}'><style>{CSS}</style></head>"
            f"<body><main>{body}<p class='note'>Generated {now:%Y-%m-%d %H:%M} ET by tools/paper_pages.py from the paper loggers' "
            "own logs. Paper only: no orders were sent for any of this. <a href='index.html'>Paper trading hub</a> · "
            "<a href='../noise.html'>NOISE live results</a> · <a href='../index.html'>TBN reports</a></p></main></body></html>")


def noise_page(days: pd.DataFrame, trades: pd.DataFrame, bot: pd.DataFrame, vs_hold: str = "") -> str:
    cum = {f"Arm {a}": days[days.arm == a].groupby("date").pnl.sum().cumsum() for a in sorted(days.arm.unique())}
    h = ["<h1>NOISE paper trading</h1><p class='sub'>Two paper records of the NOISE day-trading rules. Paper only.</p>",
         "<h2>1. Basket paper log: arms A, B and C, $10,000 each</h2>",
         "<p class='note'>Replayed each evening on Alpaca 1-minute bars with the backtest code. 50% QQQ + 10% in each basket stock, "
         "sized up to 4× on calm days as in the paper (live trades 1×, so live dollars are smaller). "
         f"Days before {BASKET_FORWARD_FROM} are a backfill made when the logger was built. A = rules as published; "
         "B = + 0.75-unit hard stop (the live rules); C = B + a 1.0/1.0 trailing stop.</p>",
         lines_chart(cum, ["var(--s1)", "var(--s2)", "var(--s3)"], "Cumulative paper P&L by arm"),
         f"<p class='note'>Cumulative from the first backfill day; the forward test starts {BASKET_FORWARD_FROM}.</p>"]
    if vs_hold:
        h.append(f"<h2 id='hold'>Forward test vs buying and holding QQQ or SPY</h2>{vs_hold}")
    t = trades.copy()
    h.append("<h2>By symbol, forward only</h2><div class='wrap'><table><tr><th class='l'>Symbol</th>"
             + "".join(f"<th>Arm {a} trades</th><th>Arm {a} avg</th><th>Arm {a} $</th>" for a in sorted(t.arm.unique())) + "</tr>")
    f = t[t.date >= BASKET_FORWARD_FROM]
    for sym in sorted(f.symbol.unique()):
        h.append(f"<tr><td class='l'>{sym}</td>")
        for a in sorted(t.arm.unique()):
            x = f[(f.symbol == sym) & (f.arm == a)]
            h.append(f"<td>{len(x)}</td>{td(x.net_pct.mean(), pct(x.net_pct.mean()))}{td(x.pnl.sum(), usd(x.pnl.sum()))}")
        h.append("</tr>")
    h.append("</table></div>")
    h.append("<h2>By day</h2><details><summary>Show table</summary><div class='wrap'><table><tr><th class='l'>Day</th>"
             + "".join(f"<th>Arm {a}</th>" for a in sorted(days.arm.unique())) + "</tr>")
    pv = days.pivot_table(index="date", columns="arm", values="pnl", aggfunc="sum").sort_index(ascending=False)
    for d, r in pv.iterrows():
        h.append(f"<tr><td class='l'>{d}{' (backfill)' if d < BASKET_FORWARD_FROM else ''}</td>"
                 + "".join(td(r[a], usd(r[a])) for a in pv.columns) + "</tr>")
    h.append("</table></div></details>")
    slip = bot.live_pnl.sum() - bot.paper_pnl.sum()
    h.append("<h2>2. The live bot's own paper book vs its live fills</h2>"
             "<p class='note'>The live trader keeps a paper copy that fills at its decision price. The gap between the two is "
             "real-world slippage. Only days the bot ran live are listed. Days the bot didn't finish (12/04, the power cut) "
             "aren't here; <a href='../noise.html'>NOISE live results</a> has Schwab's full record.</p>"
             f"<p>Paper {usd(bot.paper_pnl.sum())} vs live {usd(bot.live_pnl.sum())} over {len(bot)} days: slippage "
             f"<b class='{cls(slip)}'>{usd(slip)}</b>.</p>"
             "<div class='wrap'><table><tr><th class='l'>Day</th><th>Paper</th><th>Live</th><th>Live − paper</th></tr>")
    for _, r in bot.sort_values("date", ascending=False).iterrows():
        dlt = r.live_pnl - r.paper_pnl
        h.append(f"<tr><td class='l'>{r.date}</td>{td(r.paper_pnl, usd(r.paper_pnl))}{td(r.live_pnl, usd(r.live_pnl))}"
                 f"{td(dlt, usd(dlt))}</tr>")
    h.append("</table></div>")
    return page("NOISE paper trading", "".join(h), "Paper trading record for the NOISE intraday rules: three paper arms and the live bot's paper book vs live.")


def build(out: Path = OUT) -> list[Path]:
    today = datetime.now(ET).date()
    out.mkdir(parents=True, exist_ok=True)
    basket, bdays, btrades = basket_sleeve(today)
    bot = noise_bot_book()
    sleeves = [
        basket,
        rv1_sleeve(EXP / "rv1_spy_paper", "RV1 vs SPY paper", "rv1_spy.html",
                   "Of the 20 stocks with the highest first-minute relative volume, those whose 09:30 candle points against "
                   "SPY's move since the prior close: enter at 09:31 in the candle's direction, stop at the other side of the "
                   "candle, out at the close. $10,000 per trade, measured spreads included. The backtest expected about "
                   "−0.1% to −0.2% a trade after spreads.", today),
        rv1_sleeve(EXP / "rv1_paper", "RV1 09:45 gap-reversal paper", "rv1_0945.html",
                   "The 09:45 gap-reversal RV1 variant, $10,000 per trade, at most 5 a day, 0.12% cost a trade. "
                   "A = shorts that already moved 0.67 ATR our way (the version to judge), B = every candidate. Only "
                   "backfilled days so far: the daily logger isn't scheduled.", today),
        break_sleeve(today),
        radar_sleeve(today),
    ]
    lv = lvls_sleeve(today)
    if lv:
        sleeves.append(lv)

    # buy & hold comparisons, each from the sleeve's own forward start (Paul, 2026-12-17)
    bench, bsrc = load_bench("2026-11-16")
    fwd = bdays[bdays.date >= BASKET_FORWARD_FROM]
    arms = {f"Arm {a}": fwd[fwd.arm == a].groupby("date").pnl.sum().cumsum() for a in sorted(fwd.arm.unique())}
    basket_hold = bench_compare(f"NOISE basket arms since {BASKET_FORWARD_FROM[5:].replace('-', '/')} (forward)",
                                BASKET_FORWARD_FROM, arms, bench, ["var(--s1)", "var(--s2)", "var(--s3)"],
                                "Each arm is its own $10,000 paper book (up to 4× intraday on calm days, flat overnight).", bsrc)
    sleeves[0]["table"] = (sleeves[0].get("table", "") + bench_compare(
        f"Forward since {BASKET_FORWARD_FROM[5:].replace('-', '/')} vs buy & hold", BASKET_FORWARD_FROM, arms, bench,
        ["var(--s1)", "var(--s2)", "var(--s3)"], "Each arm is its own $10,000 paper book.", bsrc, chart=False)
        + "<p><a href='noise.html#hold'>Chart →</a></p>")
    rv1f = EXP / "rv1_spy_paper"
    if (rv1f / "ledger.csv").exists():
        led = pd.read_csv(rv1f / "ledger.csv")
        fstart = str(led[led["mode"] == "daily"].date.min())
        if fstart != "nan":
            sleeves[1]["table"] = bench_compare(
                f"Forward since {fstart[5:].replace('-', '/')} vs buy & hold", fstart,
                {"RV1 vs SPY": rv1_book(rv1f, fstart, mode="daily")}, bench, ["var(--s1)"],
                "The paper log puts $10,000 into every trade (up to 14 a day), so for a fair comparison this is a "
                "$10,000 book split equally across each day's trades, compounded daily, spreads included.", bsrc)
    rv2 = EXP / "rv1_paper"
    if (rv2 / "ledger.csv").exists():
        led = pd.read_csv(rv2 / "ledger.csv")
        st = str(led.date.min())
        sleeves[2]["table"] = bench_compare(
            f"Backfill {st[5:].replace('-', '/')} – {str(led.date.max())[5:].replace('-', '/')} vs buy & hold", st,
            {"Arm A": rv1_book(rv2, st, arm="A"), "Arm B": rv1_book(rv2, st, arm="B")}, bench,
            ["var(--s1)", "var(--s2)"], "Backfill only, not a forward test. $10,000 book split equally across each "
            "day's trades. Buy &amp; hold is measured over the same dates.", bsrc, chart=False, end=str(led.date.max()))
    bslip = bot.live_pnl.sum() - bot.paper_pnl.sum()
    body = ["<h1>Paper trading</h1>",
            f"<p class='sub'>Every TBN paper test, updated each weekday evening. Paper only: no orders. Updated {today:%b} {today.day}, {today.year}.</p>",
            "<p class='note'><b>Forward</b> = logged on the day, after the close: the real out-of-sample test. <b>Backfill</b> = "
            "days replayed when the logger was built, shown for reference. % per trade is net of costs; $ is on the stated "
            "position size.</p>",
            f"<div class='card'><h2>NOISE live bot: paper book vs live fills</h2><p class='note'>The live trader's own paper copy, "
            f"which fills at its decision price, next to what Schwab filled.</p><p>{len(bot)} live days: paper {usd(bot.paper_pnl.sum())}, "
            f"live {usd(bot.live_pnl.sum())}, slippage <b class='{cls(bslip)}'>{usd(bslip)}</b>. "
            "<a href='noise.html#bot'>Per day →</a> · <a href='../noise.html'>Live results from Schwab →</a></p></div>"]
    body += [sleeve_card(s) for s in sleeves]
    written = []
    (out / "index.html").write_text(page("TBN paper trading", "".join(body),
                                         "Hub of every TBN paper-trading test: forward and backfill results per sleeve."), encoding="utf-8")
    written.append(out / "index.html")
    (out / "noise.html").write_text(noise_page(bdays, btrades, bot, basket_hold).replace("<h2>2.", "<h2 id='bot'>2."),
                                    encoding="utf-8")
    written.append(out / "noise.html")
    for name, src in COPIES.items():
        if src.exists():
            shutil.copyfile(src, out / name)
            written.append(out / name)
        else:
            print(f"skip {name}: no {src}")
    return written


def push(folder: Path) -> bool:
    rel = folder.resolve().relative_to(REPO.resolve()).as_posix()

    def git(*args):
        r = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {(r.stderr or r.stdout).strip()}")
        return r.stdout
    git("add", "--", rel)
    if not git("status", "--porcelain", "--", rel).strip():
        print("paper pages unchanged; not committing")
        return False
    git("commit", "-m", f"Update paper trading pages ({datetime.now(ET):%Y-%m-%d %H:%M} ET)", "--", rel)
    branch = git("rev-parse", "--abbrev-ref", "HEAD").strip()
    git("push", "origin", "main" if branch == "main" else "HEAD:main")
    print(f"Pushed. Pages (live in ~1-2 min): {URL}")
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--push", action="store_true", help="commit and push only docs/paper/ to origin/main")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args(argv)
    out = Path(a.out)
    for p in build(out):
        print(f"wrote {p}")
    if a.push:
        if out.resolve() != OUT.resolve():
            print("--push only publishes docs/paper/")
            return 2
        if push(out):
            sys.path.insert(0, str(REPO / "tools"))
            from pages_live_check import wait_live
            rel = (out / "index.html").resolve().relative_to(REPO.resolve()).as_posix()
            if not wait_live([rel]):
                return 3   # pushed, but GitHub Pages never served it (alert already sent)
    return 0


if __name__ == "__main__":
    sys.exit(main())
