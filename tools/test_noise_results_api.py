#!/usr/bin/env python3
"""NOISE results page from Schwab API rows: parsing, FIFO round trips, cash reconciliation, page source label.

    python tools/test_noise_results_api.py
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "noise_trader"))
import schwab_results as sr  # noqa: E402


def tx(aid, time, sym, qty, px, net, fee=0.0, eff="OPENING", status="VALID"):
    cur = {"instrument": {"assetType": "CURRENCY", "symbol": "CURRENCY_USD"}, "amount": 0.0, "cost": -fee, "feeType": "SEC_FEE"}
    leg = {"instrument": {"assetType": "EQUITY", "symbol": sym}, "amount": qty, "cost": -net, "price": px, "positionEffect": eff}
    return {"activityId": aid, "time": time, "type": "TRADE", "status": status, "accountNumber": "99990000", "netAmount": net, "transferItems": [cur, leg]}


ROWS = [
    # newest first, as the API returns them
    tx(5, "2026-12-08T18:00:09+0000", "MSTR", 13.0, 63.16, -821.08, eff="CLOSING"),
    tx(4, "2026-12-08T15:00:05+0000", "MSTR", -13.0, 63.3071, 822.97, 0.02),
    tx(3, "2026-12-07T14:55:48+0000", "AVGO", 3.0, 306.54, -919.62, eff="CLOSING"),   # overnight short covered
    tx(2, "2026-12-04T17:00:10+0000", "AVGO", -3.0, 318.78, 956.32, 0.02),
    tx(1, "2026-11-18T19:00:00+0000", "QQQ", -1.0, 600.0, 600.0),                     # before --since: ignored
    tx(6, "2026-12-08T19:00:00+0000", "COIN", -1.0, 90.0, 90.0, status="CANCELED"),    # not booked: ignored
]


def test_parse_and_match():
    fills = sr.api_rows_to_fills(ROWS, date(2026, 11, 19))
    assert [f.sym for f in fills] == ["AVGO", "AVGO", "MSTR", "MSTR"], [f.sym for f in fills]
    assert fills[0].action == "Sell Short" and fills[1].action == "Buy to Cover"
    assert fills[0].day == date(2026, 12, 4) and fills[0].when.hour == 12      # 17:00 UTC = 12:00 ET
    assert abs(fills[0].fees - 0.02) < 1e-9
    trips, still = sr.match(fills)
    assert not still
    assert len(trips) == 2
    # P&L after fees must equal Schwab's net cash exactly when everything is closed
    assert abs(sum(t.pnl for t in trips) - sum(f.cash for f in fills)) < 1e-6
    avgo = trips[0]
    assert avgo.side == "short" and avgo.opened == date(2026, 12, 4) and avgo.closed == date(2026, 12, 7)
    assert abs(avgo.pnl - (956.32 - 919.62)) < 1e-6


def test_open_lot_reported():
    fills = sr.api_rows_to_fills(ROWS[1:4], date(2026, 11, 19))   # MSTR short still open
    trips, still = sr.match(fills)
    assert still == {"MSTR": [(-13, 63.3071, date(2026, 12, 8))]}, still


def test_page_says_api_source():
    fills = sr.api_rows_to_fills(ROWS, date(2026, 11, 19))
    trips, still = sr.match(fills)
    page = sr.report(trips, still, fills, "Schwab API, read 2026-12-08 16:20 ET", date(2026, 11, 19))
    assert "Schwab API" in page and "Held overnight" in page and "the export has no times" not in page
    assert "99990000" not in page                        # never an account number on a public page


BENCH = {"QQQ": [(date(2026, 12, 4), 600.0, 606.0), (date(2026, 12, 7), 606.0, 594.0), (date(2026, 12, 8), 594.0, 612.0)],
         "SPY": [(date(2026, 12, 4), 680.0, 680.0), (date(2026, 12, 7), 680.0, 673.2), (date(2026, 12, 8), 673.2, 686.8)]}


def test_bench_pnl_from_first_open():
    p = sr.bench_pnl(BENCH["QQQ"])
    assert round(p[date(2026, 12, 4)], 2) == 100.0          # $10k at the 600 open, 606 close = +1%
    assert round(p[date(2026, 12, 8)], 2) == 200.0
    assert sr.max_drawdown([0, 100, -100, 50]) == -200


def test_page_compares_with_buy_and_hold():
    fills = sr.api_rows_to_fills(ROWS, date(2026, 11, 19))
    trips, still = sr.match(fills)
    page = sr.report(trips, still, fills, "Schwab API", date(2026, 11, 19), BENCH, "test prices")
    assert "NOISE vs buying and holding QQQ or SPY" in page
    assert "QQQ buy &amp; hold" in page and "SPY buy &amp; hold" in page
    noise = sum(t.pnl for t in trips)
    word = "ahead of" if noise >= 200 else "behind"
    assert f"{word} QQQ by" in page, page[:3000]
    assert page.count("<polyline") == 3                      # NOISE + 2 benchmarks on the cumulative chart


def test_page_without_prices_still_builds():
    fills = sr.api_rows_to_fills(ROWS, date(2026, 11, 19))
    trips, still = sr.match(fills)
    page = sr.report(trips, still, fills, "Schwab API", date(2026, 11, 19), {}, "")
    assert "Cumulative P&amp;L" in page and "buy &amp; hold" not in page


def test_benchmark_failure_never_raises():
    class Broken:
        def price_history(self, *a, **k):
            raise RuntimeError("401")
    bench, src = sr.load_benchmarks(date(2026, 11, 19), Broken())   # falls back to the repo daily file
    assert isinstance(bench, dict)


def test_deposits_are_bought_not_counted_as_gain():
    # $20k at the 600 open; a $6,060 deposit on 12/05 (a Saturday) is bought at the next open (606 on 12/07)
    p = sr.bench_pnl(BENCH["QQQ"], 20_000.0, [(date(2026, 12, 5), 6_060.0)])
    assert round(p[date(2026, 12, 4)], 2) == 200.0                       # +1% on $20k
    assert round(p[date(2026, 12, 7)], 2) == round(20_000 / 600 * 594 + 10 * 594 - 26_060, 2)
    assert round(p[date(2026, 12, 8)], 2) == round((20_000 / 600 + 10) * 612 - 26_060, 2)
    assert round(sr.bench_pnl(BENCH["QQQ"], 20_000.0, [(date(2026, 12, 5), 6_060.0), (date(2026, 12, 8), -5_940.0)])
                 [date(2026, 12, 8)], 2) == round((20_000 / 600 + 10 - 10) * 612 - 20_120, 2)   # withdrawal sells


def test_page_uses_the_real_account_money():
    fills = sr.api_rows_to_fills(ROWS, date(2026, 11, 19))
    trips, still = sr.match(fills)
    acct = sr.Account(16_000.0, [(date(2026, 12, 5), 12_000.0)], "test deposits")
    page = sr.report(trips, still, fills, "Schwab API", date(2026, 11, 19), BENCH, "test prices", acct)
    assert "$16,000 account, plus $12,000.00 added Dec 5" in page, page[:4000]
    assert "Return on $28,000" in page and "on its $10,000" not in page
    noise = sum(t.pnl for t in trips)
    qqq = sr.bench_pnl(BENCH["QQQ"], 16_000.0, acct.flows)[date(2026, 12, 8)]
    assert f"{'ahead of' if noise >= qqq else 'behind'} QQQ by {sr.usd(abs(noise - qqq), sign=False)}" in page


def test_account_check_flags_missing_money():
    ok = sr.Account(16_000.0, [(date(2026, 12, 5), 12_000.0)], "api", liq=28_500.0)
    assert sr.reconcile(ok, 490.0) == ""                                   # off by $10: within tolerance
    assert "Account check failed" in sr.reconcile(ok, 100.0)              # $400 unexplained
    assert sr.reconcile(sr.Account(16_000.0, [], "api", liq=1.0, positions=2), 0.0) == ""   # open trades: skip
    fills = sr.api_rows_to_fills(ROWS, date(2026, 11, 19))
    trips, still = sr.match(fills)
    bad = sr.Account(16_000.0, [], "api", liq=99_000.0)
    assert "Account check failed" in sr.report(trips, still, fills, "Schwab API", date(2026, 11, 19), BENCH, "t", bad)


def test_account_falls_back_to_known_deposits():
    class Broken:
        def account_numbers(self):
            raise RuntimeError("401")
    a = sr.load_account(date(2026, 11, 19), Broken())
    assert a.start == sr.START_ACCOUNT and a.flows == list(sr.KNOWN_FLOWS) and a.liq is None


def main() -> int:
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
