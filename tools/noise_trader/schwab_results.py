#!/usr/bin/env python3
"""NOISE results from Schwab's own transaction history (what the account really made, fees included).

Reads a Schwab "Transactions" CSV export (Accounts -> History -> Export), keeps the buys, sells and short sales from
--since on, matches them into round trips first-in-first-out per symbol, and writes an HTML report: cumulative P&L
over time, P&L per day, per-symbol and per-trade tables, and anything still open.

    run_noise_results.bat                         newest *Transactions*.csv in your Downloads folder
    run_noise_results.bat path\\to\\export.csv
    run_noise_results.bat --api --pages --push    pull fills from the Schwab API (read-only), write docs/noise.html, push it
    python tools/noise_trader/schwab_results.py [csv] [--since 2026-11-19] [--out file.html] [--no-open]

  --api reads the account's TRADE transactions straight from Schwab (GET only, through tools/schwab_api.py), with
  exact fill times, so no export is needed. It is what the daily "TBN NOISE Report" task runs after the close; the
  page is https://pauljanderson.github.io/TBN_Report/noise.html.

Notes
  * Everything from --since on is treated as NOISE (Paul, 2026-12-07: "everything from 11/19 on has been the NOISE
    system"). Earlier rows, and transfers/dividends/interest, are ignored.
  * The export has dates but no times. Schwab lists newest first, so the file is read bottom-up to get the order of
    fills within a day.
  * P&L uses Schwab's "Amount" column, so commissions and fees are in it. % per trade = P&L / entry notional.
  * Read-only: no Schwab login, no orders. Not a governed file (governance fingerprints only the trader itself).
"""
from __future__ import annotations

import argparse
import csv
import subprocess
import html
import json
import os
import sys
import webbrowser
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "drive" / "noise_trader" / "results" / "noise_schwab_results.html"
PAGES_OUT = REPO / "docs" / "noise.html"
PAGES_URL = "https://pauljanderson.github.io/TBN_Report/noise.html"
ET = ZoneInfo("America/New_York")
SINCE = "2026-11-19"
SIDE = {"Buy": 1, "Buy to Cover": 1, "Sell": -1, "Sell Short": -1}


@dataclass
class Fill:
    seq: int
    day: date
    sym: str
    action: str
    qty: int          # signed: + bought, - sold
    price: float
    cash: float       # Schwab "Amount": + cash in, - cash out (fees included)
    fees: float
    when: datetime | None = None   # ET fill time (API only; the CSV export has dates only)


@dataclass
class Trip:
    sym: str
    side: str         # "long" / "short"
    opened: date
    closed: date
    qty: int
    entry: float
    exit: float
    pnl: float        # $ after fees
    notional: float   # entry $

    @property
    def pct(self) -> float:
        return 100.0 * self.pnl / self.notional if self.notional else 0.0


def money(s: str) -> float:
    s = (s or "").strip().replace("$", "").replace(",", "")
    return float(s) if s else 0.0


def read_fills(path: Path, since: date) -> list[Fill]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    need = {"Date", "Action", "Symbol", "Quantity", "Price", "Amount"}
    if not rows or not need <= set(rows[0]):
        raise SystemExit(f"{path} doesn't look like a Schwab transactions export (needs columns {sorted(need)})")
    fills = []
    for i, r in enumerate(reversed(rows)):            # oldest first
        if r["Action"] not in SIDE or not r["Symbol"]:
            continue
        d = datetime.strptime(r["Date"].split(" ")[0], "%m/%d/%Y").date()
        if d < since:
            continue
        q = int(money(r["Quantity"]))
        fills.append(Fill(i, d, r["Symbol"], r["Action"], SIDE[r["Action"]] * q, money(r["Price"]),
                          money(r["Amount"]), money(r.get("Fees & Comm", ""))))
    return fills


def fills_from_api(since: date, client=None) -> list[Fill]:
    """TRADE transactions from the Schwab API (read-only GET), oldest first, with exact fill times."""
    if client is None:
        sys.path.insert(0, str(REPO / "tools"))
        import schwab_api
        client = schwab_api.SchwabClient(schwab_api.load_config())
    accts = client.account_numbers()
    if len(accts) != 1:
        raise SystemExit(f"expected exactly one linked Schwab account, found {len(accts)}")
    start = datetime(since.year, since.month, since.day, tzinfo=ET) - timedelta(hours=12)
    end = datetime.now(timezone.utc) + timedelta(minutes=5)
    raw = []
    while start < end:                                 # Schwab caps one call at 1 year
        stop = min(end, start + timedelta(days=360))
        raw += client.transactions(accts[0]["hashValue"], start, stop, types="TRADE") or []
        start = stop
    return api_rows_to_fills(raw, since)


def api_rows_to_fills(raw: list[dict], since: date) -> list[Fill]:
    rows = []
    seen = set()
    for t in raw:
        if t.get("type") != "TRADE" or t.get("status", "VALID") != "VALID" or t.get("activityId") in seen:
            continue
        seen.add(t.get("activityId"))
        items = t.get("transferItems") or []
        legs = [i for i in items if (i.get("instrument") or {}).get("assetType") not in ("CURRENCY", None)]
        if len(legs) != 1:
            raise SystemExit(f"Schwab transaction {t.get('activityId')} has {len(legs)} security legs; can't read it")
        leg = legs[0]
        when = datetime.fromisoformat(t["time"].replace("+0000", "+00:00")).astimezone(ET)
        if when.date() < since:
            continue
        qty = float(leg["amount"])
        if qty != int(qty) or not qty:
            raise SystemExit(f"Schwab transaction {t.get('activityId')} has quantity {qty}")
        fees = -sum(float(i.get("cost") or 0) for i in items if i is not leg)
        rows.append((when, t.get("activityId") or 0, leg["instrument"]["symbol"], int(qty), float(leg.get("price") or 0),
                     float(t["netAmount"]), fees, leg.get("positionEffect", "")))
    rows.sort(key=lambda r: (r[0], r[1]))
    out = []
    for i, (when, _, sym, q, px, cash, fees, eff) in enumerate(rows):
        action = ("Buy" if eff == "OPENING" else "Buy to Cover") if q > 0 else ("Sell Short" if eff == "OPENING" else "Sell")
        out.append(Fill(i, when.date(), sym, action, q, px, cash, fees, when))
    return out


def match(fills: list[Fill]) -> tuple[list[Trip], dict]:
    """FIFO round trips per symbol. Returns (trips, open lots {sym: [(qty, price, day)]})."""
    lots: dict[str, list[list]] = defaultdict(list)      # [signed qty left, cash per share, price, day]
    trips = []
    for f in fills:
        q, per = f.qty, f.cash / abs(f.qty)
        book = lots[f.sym]
        while q and book and (book[0][0] > 0) != (q > 0):
            lot = book[0]
            m = min(abs(lot[0]), abs(q))
            pnl = m * (lot[1] + per)
            trips.append(Trip(f.sym, "long" if lot[0] > 0 else "short", lot[3], f.day, m, lot[2], f.price, pnl,
                              m * abs(lot[1])))
            lot[0] += m if lot[0] < 0 else -m
            q += m if q < 0 else -m
            if lot[0] == 0:
                book.pop(0)
        if q:
            book.append([q, per, f.price, f.day])
    still = {s: [(l[0], l[2], l[3]) for l in b] for s, b in lots.items() if b}
    return trips, still


# --------------------------------------------------------------------------- benchmarks
BENCH = ("QQQ", "SPY")
BENCH_CAPITAL = 10_000.0      # default stake for bench_pnl() when no account is given (paper pages, tests)

# The money NOISE actually trades. From 11/23 the bot sizes from the WHOLE account's liquidation value each morning,
# so buy & hold must get the same money: the account at the start, plus every deposit on the day it arrived.
# START_ACCOUNT = account at the 11/19 open: the 11/24 09:20 sizing base $16,569.63 (days.csv) minus NOISE's
# 11/19-11/20 P&L $353.18; nothing else was ever held in the account. reconcile() re-checks it on every run.
START_ACCOUNT = 16_216.45
FLOW_TYPES = ("ACH_RECEIPT", "ACH_DISBURSEMENT", "CASH_RECEIPT", "CASH_DISBURSEMENT", "ELECTRONIC_FUND",
              "WIRE_IN", "WIRE_OUT", "JOURNAL")
KNOWN_FLOWS = ((date(2026, 12, 1), 1_000.0), (date(2026, 12, 4), 12_000.0))   # used only without the API
RECONCILE_TOL = 25.0          # $ the account may differ from start + deposits + NOISE P&L before the page warns


@dataclass
class Account:
    start: float
    flows: list                 # [(date, +deposit / -withdrawal)], oldest first
    source: str
    liq: float | None = None    # liquidation value now (API only)
    positions: int = 0          # open positions now (API only)


def flows_from_api(since: date, client) -> list[tuple[date, float]]:
    """Deposits (+) and withdrawals (-) from the Schwab API (read-only GET), by ET date."""
    accts = client.account_numbers()
    if len(accts) != 1:
        raise RuntimeError(f"expected exactly one linked Schwab account, found {len(accts)}")
    start = datetime(since.year, since.month, since.day, tzinfo=ET) - timedelta(hours=12)
    end = datetime.now(timezone.utc) + timedelta(minutes=5)
    out, seen = [], set()
    for ty in FLOW_TYPES:
        for t in client.transactions(accts[0]["hashValue"], start, end, types=ty) or []:
            if t.get("status", "VALID") != "VALID" or t.get("activityId") in seen or not t.get("netAmount"):
                continue
            seen.add(t.get("activityId"))
            when = t.get("tradeDate") or t.get("time")
            d = datetime.fromisoformat(when.replace("Z", "+00:00").replace("+0000", "+00:00")).astimezone(ET).date()
            if d >= since:
                out.append((d, float(t["netAmount"])))
    return sorted(out)


def load_account(since: date, client=None) -> Account:
    """The money NOISE has had to work with. Never raises: falls back to the frozen deposit list."""
    if client is not None:
        try:
            flows = flows_from_api(since, client)
            a = client.account(client.account_numbers()[0]["hashValue"], positions=True)
            sa = a.get("securitiesAccount", a)
            liq = (sa.get("currentBalances") or {}).get("liquidationValue")
            return Account(START_ACCOUNT, flows, "Schwab API deposits", float(liq) if liq is not None else None,
                           len(sa.get("positions") or []))
        except Exception as e:  # noqa: BLE001
            print(f"account: Schwab deposits read failed ({e}); using the frozen deposit list")
    return Account(START_ACCOUNT, list(KNOWN_FLOWS), "frozen deposit list (no API)")


def reconcile(acct: Account, noise_total: float) -> str:
    """'' if the account equals start + deposits + NOISE P&L (within RECONCILE_TOL), else a warning. Skipped when
    the API wasn't read or positions are open (open P&L isn't in the NOISE total yet)."""
    if acct.liq is None or acct.positions:
        return ""
    want = acct.start + sum(a for _, a in acct.flows) + noise_total
    gap = acct.liq - want
    if abs(gap) <= RECONCILE_TOL:
        return ""
    return (f"Account check failed: Schwab shows ${acct.liq:,.2f}, but start ${acct.start:,.2f} + deposits "
            f"${sum(a for _, a in acct.flows):,.2f} + NOISE {usd(noise_total)} = ${want:,.2f} (off by {usd(gap)}). "
            "A deposit, withdrawal or non-NOISE trade is missing, so the buy & hold comparison may be wrong.")


def bench_from_schwab(sym: str, since: date, client) -> list[tuple[date, float, float]]:
    """Daily (date, open, close) from Schwab price history (read-only GET)."""
    start = int(datetime(since.year, since.month, since.day, tzinfo=ET).timestamp() * 1000) - 86_400_000
    end = int(datetime.now(timezone.utc).timestamp() * 1000)
    raw = client.price_history(sym, periodType="year", frequencyType="daily", frequency=1,
                               startDate=start, endDate=end) or {}
    rows = [(datetime.fromtimestamp(c["datetime"] / 1000, ET).date(), float(c["open"]), float(c["close"]))
            for c in raw.get("candles", [])]
    return sorted(r for r in rows if r[0] >= since)


def bench_from_csv(sym: str, since: date) -> list[tuple[date, float, float]]:
    """Fallback: the repo's daily OHLCV file (may lag a day, or hold today's bar mid-session)."""
    path = REPO / "data" / "newdata" / "data" / f"{sym}.csv"
    out = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            d = date.fromisoformat(r["Date"][:10])
            if d >= since:
                out.append((d, float(r["Open"]), float(r["Close"])))
    return out


def load_benchmarks(since: date, client=None) -> tuple[dict, str]:
    """{sym: [(date, open, close), ...]} from inception on, and where the prices came from. Never raises: the
    results page must still publish if prices are unavailable."""
    out, src = {}, set()
    for sym in BENCH:
        rows = []
        if client is not None:
            try:
                rows, how = bench_from_schwab(sym, since, client), "Schwab daily prices"
            except Exception as e:  # noqa: BLE001
                print(f"benchmark {sym}: Schwab price history failed ({e}); using local daily file")
        if not rows:
            try:
                rows, how = bench_from_csv(sym, since), "repo daily file"
            except Exception as e:  # noqa: BLE001
                print(f"benchmark {sym}: no prices ({e})")
                continue
        if rows:
            out[sym] = rows
            src.add(how)
    return out, " + ".join(sorted(src))


def bench_pnl(rows: list[tuple[date, float, float]], start: float = BENCH_CAPITAL, flows=(),
              buy: str = "open") -> dict[date, float]:
    """$ gain of `start` bought at the first day's open (or close), plus each deposit (withdrawal) bought (sold) at
    the open of the first trading day on or after it arrived, valued at each close (price only). Gain = value minus
    the money put in so far, so deposits are never counted as gains."""
    shares = start / (rows[0][1] if buy == "open" else rows[0][2])
    put, out = start, {}
    early = [f for f in flows if f[0] <= rows[0][0]]          # money there before day 1: in at the same price
    for _, amt in early:
        shares += amt / (rows[0][1] if buy == "open" else rows[0][2])
        put += amt
    pending = sorted(f for f in flows if f[0] > rows[0][0])
    for d, o, c in rows:
        while pending and pending[0][0] <= d:
            shares += pending[0][1] / o
            put += pending.pop(0)[1]
        out[d] = shares * c - put
    return out


def max_drawdown(curve: list[float]) -> float:
    peak, dd = 0.0, 0.0
    for v in curve:
        peak = max(peak, v)
        dd = min(dd, v - peak)
    return dd


# --------------------------------------------------------------------------- report
CSS = """
.viz-root{color-scheme:light;--surface-1:#ffffff;--surface-2:#f7f7f7;--text-primary:#191919;--text-secondary:#666666;
 --grid:#e7e7e7;--axis:#c2c2c2;--series-1:#257de0;--series-2:#d9730d;--series-3:#7d7d7d;--pos:#257de0;--neg:#ec4647;--border:rgba(11,11,11,.10)}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])) .viz-root{color-scheme:dark;--surface-1:#191919;
 --surface-2:#222222;--text-primary:#efefef;--text-secondary:#9c9c9c;--grid:#303030;--axis:#474747;--series-1:#338ced;
 --series-2:#f0913a;--series-3:#a3a3a3;--pos:#338ced;--neg:#eb6263;--border:rgba(255,255,255,.10)}}
:root[data-theme="dark"] .viz-root{color-scheme:dark;--surface-1:#191919;--surface-2:#222222;--text-primary:#efefef;
 --text-secondary:#9c9c9c;--grid:#303030;--axis:#474747;--series-1:#338ced;--series-2:#f0913a;--series-3:#a3a3a3;--pos:#338ced;--neg:#eb6263;--border:rgba(255,255,255,.10)}
body{margin:0}
.viz-root{background:var(--surface-1);color:var(--text-primary);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;
 padding:24px 32px;min-height:100vh;box-sizing:border-box}
h1{font-size:20px;margin:0 0 4px} h2{font-size:15px;margin:28px 0 8px}
.sub{color:var(--text-secondary);margin:0 0 18px}
.tiles{display:flex;flex-wrap:wrap;gap:12px}
.tile{border:1px solid var(--border);border-radius:8px;padding:10px 14px;min-width:120px}
.tile .k{color:var(--text-secondary);font-size:12px} .tile .v{font-size:22px;font-variant-numeric:tabular-nums}
.chart{position:relative;max-width:980px}
svg{width:100%;height:auto;display:block}
svg text{fill:var(--text-secondary);font-size:11px;font-variant-numeric:tabular-nums}
.tip{position:absolute;pointer-events:none;background:var(--surface-1);border:1px solid var(--border);border-radius:6px;
 padding:6px 9px;font-size:12px;box-shadow:0 2px 8px rgba(0,0,0,.15);display:none;white-space:nowrap}
table{border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:13px}
th,td{padding:4px 10px;text-align:right;border-bottom:1px solid var(--border)} th{color:var(--text-secondary);font-weight:600}
td:first-child,th:first-child,td.l{text-align:left}
details{margin-top:8px} summary{cursor:pointer;color:var(--text-secondary)}
.note{color:var(--text-secondary);font-size:12px;max-width:980px}
.verdict{font-size:15px;max-width:980px;margin:14px 0 0}
"""

JS = """
function hover(id){
  const box=document.getElementById(id), svg=box.querySelector('svg'), tip=box.querySelector('.tip');
  box.querySelectorAll('[data-tip]').forEach(el=>{
    el.addEventListener('mousemove',e=>{const r=box.getBoundingClientRect();tip.innerHTML=el.dataset.tip;tip.style.display='block';
      let x=e.clientX-r.left+12; if(x+tip.offsetWidth>r.width) x=e.clientX-r.left-tip.offsetWidth-12;
      tip.style.left=x+'px';tip.style.top=(e.clientY-r.top-10)+'px';
      const g=box.querySelector('.cross'); if(g&&el.dataset.x){g.setAttribute('x1',el.dataset.x);g.setAttribute('x2',el.dataset.x);g.style.display='';}});
    el.addEventListener('mouseleave',()=>{tip.style.display='none';const g=box.querySelector('.cross');if(g)g.style.display='none';});
  });
}
hover('cum'); hover('daily');
"""


def usd(x: float, sign: bool = True) -> str:
    s = f"${abs(x):,.2f}"
    return (("+" if x > 0 else "−" if x < 0 else "") if sign else ("−" if x < 0 else "")) + s


def nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    lo, hi = min(lo, 0.0), max(hi, 0.0)
    span = hi - lo or 1.0
    raw = span / n
    mag = 10 ** int(f"{raw:e}".split("e")[1])
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start = int(lo // step) * step
    out, v = [], start
    while v <= hi + step * 0.999:
        out.append(round(v, 6))
        v += step
    return out


def svg_frame(ticks, y, W, H, L, R, T, B):
    parts = []
    for t in ticks:
        parts.append(f'<line x1="{L}" x2="{W - R}" y1="{y(t):.1f}" y2="{y(t):.1f}" stroke="var(--{"axis" if t == 0 else "grid"})" '
                     f'stroke-width="1"/>')
        parts.append(f'<text x="{L - 8}" y="{y(t) + 4:.1f}" text-anchor="end">{usd(t, sign=False).replace(".00", "")}</text>')
    return parts


def x_labels(days, x, H, B, every):
    out = []
    for i, d in enumerate(days):
        if i % every == 0 or i == len(days) - 1:
            out.append(f'<text x="{x(i):.1f}" y="{H - B + 18}" text-anchor="middle">{d:%b %-d}</text>'
                       if os.name != "nt" else
                       f'<text x="{x(i):.1f}" y="{H - B + 18}" text-anchor="middle">{d:%b} {d.day}</text>')
    return out


def cum_chart(days, cum, daily, extra: dict | None = None) -> str:
    """extra: {label: (css colour var, [value per day])} drawn as thinner lines, labelled at their right end."""
    extra = extra or {}
    W, H, L, R, T, B = 980, 300, 70, 120 if extra else 20, 16, 30
    allv = cum + [v for _, vs in extra.values() for v in vs]
    ticks = nice_ticks(min(allv), max(allv))
    lo, hi = ticks[0], ticks[-1]
    y = lambda v: T + (hi - v) / (hi - lo) * (H - T - B)
    n = len(days)
    x = lambda i: L + (i + 0.5) * (W - L - R) / n
    p = svg_frame(ticks, y, W, H, L, R, T, B)
    pts = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(cum))
    p.append(f'<line class="cross" y1="{T}" y2="{H - B}" stroke="var(--axis)" stroke-width="1" style="display:none"/>')
    last = n - 1
    ends = []                                   # (y, label, colour) for the right-hand labels
    for name, (col, vs) in extra.items():
        bpts = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(vs))
        p.append(f'<polyline points="{bpts}" fill="none" stroke="var({col})" stroke-width="1.6" stroke-linejoin="round"/>')
        ends.append([y(vs[last]), f"{name.split()[0]} {usd(vs[last])}", col])
    p.append(f'<polyline points="{pts}" fill="none" stroke="var(--series-1)" stroke-width="2.4" stroke-linejoin="round"/>')
    for i, (d, v, dv) in enumerate(zip(days, cum, daily)):
        if dv:
            p.append(f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="3.5" fill="var(--series-1)" stroke="var(--surface-1)" stroke-width="2"/>')
    if extra:
        ends.append([y(cum[last]), f"NOISE {usd(cum[last])}", "--series-1"])
        ends.sort()
        for k in range(1, len(ends)):           # keep the end labels 14px apart
            ends[k][0] = max(ends[k][0], ends[k - 1][0] + 14)
        for yy, lab, col in ends:
            p.append(f'<text x="{x(last) + 8:.1f}" y="{yy + 4:.1f}" style="fill:var({col});font-size:12px;font-weight:600">'
                     f'{html.escape(lab)}</text>')
    else:
        p.append(f'<text x="{x(last) - 8:.1f}" y="{y(cum[last]) - 10:.1f}" text-anchor="end" style="fill:var(--text-primary);font-size:12px">'
                 f'{usd(cum[last])}</text>')
    w = (W - L - R) / n
    for i, (d, v, dv) in enumerate(zip(days, cum, daily)):
        tip = f"<b>{d:%a %b} {d.day}</b><br>NOISE day {usd(dv)}<br>NOISE total {usd(v)}" + "".join(
            f"<br>{html.escape(name)} {usd(vs[i])}" for name, (_, vs) in extra.items())
        p.append(f'<rect x="{L + i * w:.1f}" y="{T}" width="{w:.1f}" height="{H - T - B}" fill="transparent" '
                 f'data-x="{x(i):.1f}" data-tip="{html.escape(tip)}"/>')
    p += x_labels(days, x, H, B, max(1, n // 10))
    return (f'<div class="chart" id="cum"><svg viewBox="0 0 {W} {H}" role="img" aria-label="Cumulative NOISE P&L by day, with QQQ and SPY buy and hold">'
            + "".join(p) + '</svg><div class="tip"></div></div>')


def daily_chart(days, daily) -> str:
    W, H, L, R, T, B = 980, 240, 70, 20, 16, 30
    ticks = nice_ticks(min(daily), max(daily))
    lo, hi = ticks[0], ticks[-1]
    y = lambda v: T + (hi - v) / (hi - lo) * (H - T - B)
    n = len(days)
    slot = (W - L - R) / n
    bw = max(4.0, min(28.0, slot - 2))                    # >= 2px gap between bars
    x = lambda i: L + (i + 0.5) * slot
    p = svg_frame(ticks, y, W, H, L, R, T, B)
    for i, (d, v) in enumerate(zip(days, daily)):
        y0, y1 = y(0), y(v)
        top, h = min(y0, y1), max(abs(y1 - y0), 1)
        r = min(4.0, h / 2, bw / 2)
        col = "var(--pos)" if v >= 0 else "var(--neg)"
        # rounded on the data end only, square on the zero baseline
        if v >= 0:
            path = (f"M{x(i) - bw / 2:.1f},{y0:.1f} V{top + r:.1f} Q{x(i) - bw / 2:.1f},{top:.1f} {x(i) - bw / 2 + r:.1f},{top:.1f} "
                    f"H{x(i) + bw / 2 - r:.1f} Q{x(i) + bw / 2:.1f},{top:.1f} {x(i) + bw / 2:.1f},{top + r:.1f} V{y0:.1f} Z")
        else:
            bot = top + h
            path = (f"M{x(i) - bw / 2:.1f},{y0:.1f} V{bot - r:.1f} Q{x(i) - bw / 2:.1f},{bot:.1f} {x(i) - bw / 2 + r:.1f},{bot:.1f} "
                    f"H{x(i) + bw / 2 - r:.1f} Q{x(i) + bw / 2:.1f},{bot:.1f} {x(i) + bw / 2:.1f},{bot - r:.1f} V{y0:.1f} Z")
        tip = f"<b>{d:%a %b} {d.day}</b><br>{'gain' if v >= 0 else 'loss'} {usd(v)}"
        p.append(f'<path d="{path}" fill="{col}"/>')
        p.append(f'<rect x="{x(i) - slot / 2:.1f}" y="{T}" width="{slot:.1f}" height="{H - T - B}" fill="transparent" '
                 f'data-tip="{html.escape(tip)}"/>')
    p += x_labels(days, x, H, B, max(1, n // 10))
    return (f'<div class="chart" id="daily"><svg viewBox="0 0 {W} {H}" role="img" aria-label="NOISE P&L per day">'
            + "".join(p) + '</svg><div class="tip"></div></div>')


def report(trips: list[Trip], still: dict, fills: list[Fill], source: str, since: date,
           bench: dict | None = None, bench_src: str = "", acct: Account | None = None) -> str:
    by_day = defaultdict(float)
    for t in trips:
        by_day[t.closed] += t.pnl
    days = sorted(by_day)
    daily = [by_day[d] for d in days]
    cum, run = [], 0.0
    for v in daily:
        run += v
        cum.append(run)
    total = run
    wins = [t for t in trips if t.pnl > 0]
    fees = sum(f.fees for f in fills)
    avg_pct = sum(t.pct for t in trips) / len(trips) if trips else 0.0
    tiles = [("Total P&L (after fees)", usd(total)),
             (f"Last day ({days[-1]:%b} {days[-1].day})" if days else "Last day", usd(daily[-1]) if daily else "–"), ("Round trips", f"{len(trips)}"),
             ("Win rate", f"{100 * len(wins) / len(trips):.0f}%" if trips else "–"),
             ("Avg per trade", f"{avg_pct:+.2f}%"), ("Avg on $10k", usd(avg_pct * 100)),
             ("Winning days", f"{sum(v > 0 for v in daily)} of {len(daily)}"),
             ("Best day", usd(max(daily)) if daily else "–"), ("Worst day", usd(min(daily)) if daily else "–"),
             ("Fees paid", f"${fees:,.2f}")]
    h = ['<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
         "<title>NOISE results</title>"
         "<meta name=\"claude:search\" content=\"Trading results report for an automated intraday strategy, built from a "
         "brokerage transaction export. Shows cumulative profit and loss as a line chart, daily gains and losses as bars, "
         "summary tiles, and per-symbol and per-trade tables. A P&amp;L tracker or equity curve.\">"
         f"<style>{CSS}</style></head><body><div class='viz-root'>",
         "<h1>NOISE results: what Schwab actually booked</h1>",
         f"<p class='sub'>{len(fills)} fills from {since:%b} {since.day}, {since.year} to {fills[-1].day:%b} {fills[-1].day.day}, "
         f"{fills[-1].day.year} · {html.escape(source)} · generated {datetime.now(ET):%Y-%m-%d %H:%M} ET</p>",
         "<div class='tiles'>" + "".join(f"<div class='tile'><div class='k'>{k}</div><div class='v'>{v}</div></div>" for k, v in tiles)
         + "</div>"]
    if days and bench:
        h += bench_section(days, daily, bench, bench_src, since, acct)
    if days:
        if not bench:                   # no prices: the plain NOISE-only curve
            h += ["<h2>Cumulative P&amp;L</h2>", cum_chart(days, cum, daily)]
        h += ["<h2>P&amp;L per day</h2>", daily_chart(days, daily),
              "<p class='note'>Each trade counts on the day it closed. Blue = gain, red = loss.</p>"]
    over = [t for t in trips if t.opened != t.closed]
    if over:
        h.append("<p class='note'>Held overnight (counted on the day closed): "
                 + "; ".join(f"{t.sym} {t.side} {t.qty} opened {t.opened:%m/%d}, closed {t.closed:%m/%d}, {usd(t.pnl)}" for t in over)
                 + ".</p>")
    if still:
        h.append("<h2>Still open</h2><table><tr><th>Symbol</th><th>Shares</th><th>Entry</th><th>Opened</th></tr>"
                 + "".join(f"<tr><td>{s}</td><td>{q:+d}</td><td>${px:,.2f}</td><td>{d:%m/%d}</td></tr>"
                           for s, lots in sorted(still.items()) for q, px, d in lots)
                 + "</table><p class='note'>Not in the P&amp;L above until closed.</p>")
    sym = defaultdict(list)
    for t in trips:
        sym[t.sym].append(t)
    h.append("<h2>By symbol</h2><table><tr><th>Symbol</th><th>Trades</th><th>Win rate</th><th>Avg per trade</th><th>P&amp;L</th></tr>")
    for s, ts in sorted(sym.items(), key=lambda kv: -sum(t.pnl for t in kv[1])):
        h.append(f"<tr><td>{s}</td><td>{len(ts)}</td><td>{100 * sum(t.pnl > 0 for t in ts) / len(ts):.0f}%</td>"
                 f"<td>{sum(t.pct for t in ts) / len(ts):+.2f}%</td><td>{usd(sum(t.pnl for t in ts))}</td></tr>")
    h.append(f"<tr><th>All</th><th>{len(trips)}</th><th></th><th>{avg_pct:+.2f}%</th><th>{usd(total)}</th></tr></table>")
    h.append("<h2>By day</h2><details><summary>Show table</summary><table><tr><th>Day</th><th>Trades</th><th>P&amp;L</th><th>Running total</th></tr>"
             + "".join(f"<tr><td>{d:%a %m/%d}</td><td>{sum(t.closed == d for t in trips)}</td><td>{usd(v)}</td><td>{usd(c)}</td></tr>"
                       for d, v, c in zip(days, daily, cum)) + "</table></details>")
    h.append("<h2>Every trade</h2><details><summary>Show all " + str(len(trips)) + " round trips</summary><table><tr><th>Closed</th>"
             "<th>Symbol</th><th>Side</th><th>Shares</th><th>Entry</th><th>Exit</th><th>P&amp;L</th><th>%</th></tr>"
             + "".join(f"<tr><td>{t.closed:%m/%d}</td><td class='l'>{t.sym}</td><td class='l'>{t.side}</td><td>{t.qty}</td>"
                       f"<td>${t.entry:,.2f}</td><td>${t.exit:,.2f}</td><td>{usd(t.pnl)}</td><td>{t.pct:+.2f}%</td></tr>"
                       for t in reversed(trips)) + "</table></details>")
    timed = all(f.when for f in fills)
    h.append("<p class='note'>" + ("From Schwab's own trade records, read through the API (fills, times and fees as booked). "
             if timed else "From Schwab's transaction export (fills and fees as booked). Fills within a day are ordered as "
             "Schwab lists them; the export has no times. ") + "Everything in the account from the start date on is NOISE. % per trade = P&amp;L ÷ entry notional; \"on $10k\" = that % applied "
             "to a $10,000 position.</p>")
    h.append(f"<script>{JS}</script></div></body></html>")
    return "\n".join(h)


def bench_section(days, daily, bench, bench_src, since, acct: Account | None = None) -> list[str]:
    """Cumulative NOISE vs QQQ / SPY buy & hold of the same money (the account at the start + each deposit)."""
    acct = acct or Account(BENCH_CAPITAL, [], "fixed stake")
    pnl = {s: bench_pnl(r, acct.start, acct.flows) for s, r in bench.items()}
    axis = sorted(set(days) | {d for m in pnl.values() for d in m})
    by_day = dict(zip(days, daily))
    ddaily = [by_day.get(d, 0.0) for d in axis]
    dcum, run = [], 0.0
    for v in ddaily:
        run += v
        dcum.append(run)
    extra = {}
    for s, col in zip(BENCH, ("--series-2", "--series-3")):
        if s in pnl:
            vals, last = [], 0.0
            for d in axis:                      # carry the last close over a day the file lacks
                last = pnl[s].get(d, last)
                vals.append(last)
            extra[f"{s} buy & hold"] = (col, vals)
    noise_tot = dcum[-1]
    put = acct.start + sum(a for d, a in acct.flows if d <= axis[-1])
    rows = [("NOISE (traded)", noise_tot, max_drawdown(dcum), dcum)]
    rows += [(k, v[1][-1], max_drawdown(v[1]), v[1]) for k, v in extra.items()]
    cmp = []
    for k, vs in extra.items():
        diff = noise_tot - vs[1][-1]
        cmp.append(f"{'ahead of' if diff >= 0 else 'behind'} {k.split()[0]} by {usd(abs(diff), sign=False)}")
    first = bench[next(iter(bench))][0][0]
    alt = []                                    # the same buy, but at the first day's close (sensitivity)
    for sym, r in bench.items():
        o0, c0 = r[0][1], r[0][2]
        alt.append(f"{sym} {usd(bench_pnl(r, acct.start, acct.flows, buy='close')[r[-1][0]])} "
                   f"(that day it went {(c0 / o0 - 1) * 100:+.1f}%)")
    deps = [(d, a) for d, a in acct.flows if d <= axis[-1]]
    dep_txt = (", plus " + " and ".join(f"{usd(a, sign=False)} {'added' if a > 0 else 'taken out'} {d:%b} {d.day}"
                                        for d, a in deps)) if deps else ""
    money = f"${acct.start:,.0f} account{dep_txt}"
    verdict = (f"<p class='verdict'>Since {since:%b} {since.day}, NOISE has made <b>{usd(noise_tot)}</b> trading the "
               f"{money}. That puts it <b>{' and '.join(cmp)}</b> on the same money just bought and held.</p>")
    tbl = ("<table><tr><th>Same money since " + f"{first:%b} {first.day}" + "</th><th>Gain</th>"
           f"<th>Return on ${put:,.0f}</th><th>Worst drop from a high</th></tr>"
           + "".join(f"<tr><td>{html.escape(k)}</td><td>{usd(t)}</td><td>{t / put * 100:+.2f}%</td><td>{usd(dd)}</td></tr>"
                     for k, t, dd, _ in rows) + "</table>")
    warn = reconcile(acct, noise_tot) if acct.source != "fixed stake" else ""
    return ["<h2>NOISE vs buying and holding QQQ or SPY</h2>", verdict,
            *( [f"<p class='verdict' style='color:var(--neg)'>{html.escape(warn)}</p>"] if warn else []),
            cum_chart(axis, dcum, ddaily, extra), tbl,
            f"<p class='note'>Buy &amp; hold = the account's ${acct.start:,.2f} bought at the {first:%b} {first.day} open, "
            "NOISE's first day, and each deposit bought at the open of the first trading day after it arrived "
            f"({html.escape(acct.source)}). Gains never include the deposits themselves. That is the same money NOISE "
            "sizes from: since Nov 23 it trades up to 50% of the account in QQQ and 10% in each basket stock (Nov 19-20 it "
            "was QQQ only, up to $10,000). Valued at each day's close; price only, dividends not included. "
            f"Prices: {html.escape(bench_src)}. NOISE is flat overnight, so it carries less overnight risk than holding. "
            f"Bought at the {first:%b} {first.day} close instead, buy &amp; hold would show " + "; ".join(alt) + ". "
            "A few weeks is far too short to call a winner.</p>"]


def newest_export() -> Path | None:
    dl = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Downloads"
    if not dl.is_dir():
        dl = Path("/mnt/c/Users/songg/Downloads")
    hits = sorted(dl.glob("*Transactions*.csv"), key=lambda p: p.stat().st_mtime)
    return hits[-1] if hits else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", nargs="?", help="Schwab transactions export (default: newest *Transactions*.csv in Downloads)")
    ap.add_argument("--since", default=SINCE, help=f"first NOISE day, YYYY-MM-DD (default {SINCE})")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--no-open", action="store_true", help="don't open the report in the browser")
    ap.add_argument("--api", action="store_true", help="read fills from the Schwab API (read-only) instead of an export")
    ap.add_argument("--pages", action="store_true", help=f"write {PAGES_OUT.relative_to(REPO)} (implies --no-open)")
    ap.add_argument("--push", action="store_true", help="commit and push only docs/noise.html to origin/main")
    a = ap.parse_args(argv)
    since = datetime.strptime(a.since, "%Y-%m-%d").date()
    client = None
    if a.api:
        sys.path.insert(0, str(REPO / "tools"))
        import schwab_api
        client = schwab_api.SchwabClient(schwab_api.load_config())
        fills = fills_from_api(since, client)
        source = f"Schwab API, read {datetime.now(ET):%Y-%m-%d %H:%M} ET"
    else:
        src = Path(a.csv) if a.csv else newest_export()
        if not src or not src.exists():
            print("No Schwab transactions CSV found. Export it from Schwab (History -> Export) or pass its path.")
            return 1
        fills = read_fills(src, since)
        source = f"Schwab transaction export of {datetime.fromtimestamp(src.stat().st_mtime):%Y-%m-%d %H:%M}"
    if not fills:
        print(f"No buys/sells on or after {since}.")
        return 1
    trips, still = match(fills)
    if a.pages:
        a.out, a.no_open = str(PAGES_OUT), True
    if a.push and Path(a.out).resolve() != PAGES_OUT.resolve():
        print("--push only publishes docs/noise.html; add --pages")
        return 2
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    bench, bench_src = load_benchmarks(since, client)
    acct = load_account(since, client)
    warn = reconcile(acct, sum(t.pnl for t in trips))
    if warn:
        print(warn)
        if a.push:
            subprocess.run([sys.executable, str(REPO / "tools" / "ntfy_job_done.py"), "--audience", "paul",
                            "-t", "NOISE page: account check failed", "-m", warn], check=False)
    out.write_text(report(trips, still, fills, source, since, bench, bench_src, acct), encoding="utf-8")
    csv_out = OUT.with_suffix(".csv") if a.pages else out.with_suffix(".csv")   # trade CSV stays out of docs/
    with open(csv_out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["opened", "closed", "symbol", "side", "qty", "entry", "exit", "pnl", "pct"])
        for t in trips:
            w.writerow([t.opened, t.closed, t.sym, t.side, t.qty, t.entry, t.exit, round(t.pnl, 2), round(t.pct, 3)])
    total = sum(t.pnl for t in trips)
    print(f"{len(fills)} fills -> {len(trips)} round trips, total {usd(total)} after fees; "
          f"open: {', '.join(f'{s} {sum(q for q, _, _ in l):+d}' for s, l in still.items()) or 'none'}")
    print(f"report: {out}")
    if a.push and push_page(out):
        sys.path.insert(0, str(REPO / "tools"))
        from pages_live_check import wait_live
        if not wait_live([out.resolve().relative_to(REPO.resolve()).as_posix()]):
            return 3   # pushed, but GitHub Pages never served it (alert already sent)
    if not a.no_open:
        webbrowser.open(out.resolve().as_uri())
    return 0


def push_page(path: Path) -> bool:
    """Commit only this page and push it to origin/main (GitHub Pages deploys from main). True if pushed."""
    rel = path.resolve().relative_to(REPO.resolve()).as_posix()
    def git(*args):
        r = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {(r.stderr or r.stdout).strip()}")
        return r.stdout
    git("add", "--", rel)
    if not git("status", "--porcelain", "--", rel).strip():
        print("page unchanged; not committing")
        return False
    git("commit", "-m", f"Update NOISE results page ({datetime.now(ET):%Y-%m-%d %H:%M} ET)", "--", rel)
    branch = git("rev-parse", "--abbrev-ref", "HEAD").strip()
    git("push", "origin", "main" if branch == "main" else "HEAD:main")
    print(f"Pushed. Page (live in ~1-2 min): {PAGES_URL}")
    return True


if __name__ == "__main__":
    sys.exit(main())
