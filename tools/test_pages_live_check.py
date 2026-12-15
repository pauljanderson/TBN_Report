#!/usr/bin/env python3
"""Tests for tools/pages_live_check.py (stale GitHub Pages alert, 2026-12-15 noise.html incident).

    python tools/test_pages_live_check.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pages_live_check as plc  # noqa: E402


class Fake:
    """Clock + sleep + live site + notifier, all in memory."""

    def __init__(self, served: list[str] | None = None, expected: str = "<p>generated 16:20</p>\n"):
        self.t = 0.0
        self.served = list(served or [])
        self.expected = expected
        self.alerts: list[tuple[str, str]] = []
        self.urls: list[str] = []

    def fetcher(self, url: str) -> str:
        self.urls.append(url)
        item = self.served.pop(0) if len(self.served) > 1 else self.served[0]
        if isinstance(item, Exception):
            raise item
        return item

    def run(self, rels=("docs/noise.html",), timeout=600, every=30) -> bool:
        return plc.wait_live(list(rels), timeout, every, fetcher=self.fetcher, expected=lambda r: self.expected,
                             notify=lambda t, m: self.alerts.append((t, m)), sleep=self.sleep,
                             clock=lambda: self.t, note=lambda: "Last Pages run: ab020da6 completed/failure")

    def sleep(self, s: float) -> None:
        self.t += s


def test_live_first_try_no_alert():
    f = Fake(["<p>generated 16:20</p>"])
    assert f.run() is True and f.alerts == []
    assert f.urls == [] or f.urls[0].startswith("https://pauljanderson.github.io/TBN_Report/noise.html")


def test_crlf_and_trailing_space_do_not_count_as_stale():
    f = Fake(["<p>generated 16:20</p>\r\n\r\n"])
    assert f.run() is True


def test_becomes_live_after_a_few_polls():
    f = Fake(["<p>generated 12/14</p>", "<p>generated 12/14</p>", "<p>generated 16:20</p>"])
    assert f.run() is True and f.alerts == [] and f.t == 60


def test_stale_page_alerts_once_with_workflow_note():
    # The exact 2026-12-15 failure: push fine, deploy failed, site kept serving yesterday's page.
    f = Fake(["<p>generated 2026-12-14 16:20 ET</p>"])
    assert f.run(timeout=600, every=30) is False
    assert len(f.alerts) == 1
    title, msg = f.alerts[0]
    assert "not updated" in title
    assert "noise.html" in msg and "ab020da6" in msg
    assert f.t >= 600


def test_fetch_errors_keep_polling_then_report():
    f = Fake([OSError("HTTP 404")])
    assert f.run(timeout=90, every=30) is False
    assert "HTTP 404" in f.alerts[0][1]


def test_multiple_pages_all_must_be_live():
    pages = {"https://pauljanderson.github.io/TBN_Report/a.html": "<p>generated 16:20</p>",
             "https://pauljanderson.github.io/TBN_Report/b.html": "old"}
    f = Fake()
    f.fetcher = lambda url: pages[url.split("?")[0]]
    assert f.run(rels=["docs/a.html", "docs/b.html"], timeout=60) is False
    assert "b.html" in f.alerts[0][1] and "a.html" not in f.alerts[0][1]


def test_url_mapping_and_cache_buster():
    assert plc.live_url("docs/paper/index.html") == "https://pauljanderson.github.io/TBN_Report/paper/index.html"
    assert plc.live_url("docs\\noise.html") == "https://pauljanderson.github.io/TBN_Report/noise.html"
    try:
        plc.live_url("drive/x.html")
    except ValueError:
        pass
    else:
        raise AssertionError("non-docs path must be refused")


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"{len(tests)} passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
