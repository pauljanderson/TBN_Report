#!/usr/bin/env python3
"""Buy & hold comparison on the paper hub (tools/paper_pages.py), Paul 2026-12-17.

    python tools/test_paper_pages_bench.py
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paper_pages as pp  # noqa: E402

BENCH = {"QQQ": [(date(2026, 12, 1), 600.0, 606.0), (date(2026, 12, 2), 606.0, 594.0), (date(2026, 12, 3), 594.0, 612.0)],
         "SPY": [(date(2026, 12, 1), 700.0, 700.0), (date(2026, 12, 2), 700.0, 693.0), (date(2026, 12, 3), 693.0, 707.0)]}


def test_bench_curve_from_start_open():
    c = pp.bench_curves(BENCH, "2026-12-02")
    assert round(c["QQQ"]["2026-12-02"], 2) == round(10_000 * (594 / 606 - 1), 2)
    assert list(c["SPY"].index) == ["2026-12-02", "2026-12-03"]


def test_sleeve_on_axis_carries_and_zero_fills():
    s = pd.Series({"2026-12-02": 50.0})
    v = pp.on_axis(s, ["2026-12-01", "2026-12-02", "2026-12-03"])
    assert list(v) == [0.0, 50.0, 50.0]


def test_compare_stops_at_sleeve_last_day_and_verdict():
    sleeve = {"Arm A": pd.Series({"2026-12-01": 10.0, "2026-12-02": 300.0})}     # no 12/03 row yet
    h = pp.bench_compare("t", "2026-12-01", sleeve, BENCH, ["var(--s1)"], "", "test")
    # QQQ on 12/02 = 10k*(594/600-1) = -100 -> ahead by $400
    assert "ahead of QQQ by $400" in h, h[:600]
    assert "+$" not in h.split("ahead of QQQ by")[1][:3]                         # no stray sign after "by"
    assert h.count("<polyline") == 3


def test_no_prices_still_builds():
    assert "unavailable" in pp.bench_compare("t", "2026-12-01", {"A": pd.Series({"2026-12-01": 1.0})}, {}, [], "", "")


def test_rv1_book_splits_10k_across_day():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        pd.DataFrame({"date": ["2026-12-01", "2026-12-01", "2026-12-02"], "net_pct": [1.0, -3.0, 2.0],
                      "mode": "daily"}).to_csv(Path(d) / "ledger.csv", index=False)
        b = pp.rv1_book(Path(d), "2026-12-01", mode="daily")
        assert round(b["2026-12-01"], 2) == -100.0                  # mean -1% of $10k
        assert round(b["2026-12-02"], 2) == round(10_000 * (0.99 * 1.02 - 1), 2)


def main() -> int:
    for k, v in list(globals().items()):
        if k.startswith("test_"):
            v()
            print("ok", k)
    return 0


if __name__ == "__main__":
    sys.exit(main())
