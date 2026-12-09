#!/usr/bin/env python3
"""docs/paper/ hub builds from the paper loggers' logs: every page written, no NaN/None leaking into the HTML.

    python tools/test_paper_pages.py      (skips when drive/ has no NOISE logs, e.g. a fresh checkout)
"""
from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paper_pages as pp  # noqa: E402


def test_build():
    if not (pp.DRIVE / "noise_trader" / "basket_paper" / "days.csv").exists():
        print("skip: no paper logs here")
        return
    with tempfile.TemporaryDirectory() as d:
        out = Path(d)
        written = pp.build(out)
        names = {p.name for p in written}
        assert {"index.html", "noise.html"} <= names, names
        hub = (out / "index.html").read_text(encoding="utf-8")
        for p in written:
            text = p.read_text(encoding="utf-8")
            if p.name in ("index.html", "noise.html"):
                assert not re.search(r">\s*(nan|None|\+nan%|\$nan)\s*<", text, re.I), f"NaN/None in {p.name}"
        for link in re.findall(r"href='([a-z0-9_]+\.html)'", hub):
            assert (out / link).exists(), f"hub links to missing {link}"
        assert "Forward" in hub and "Backfill" in hub


def test_formatting():
    assert pp.usd(-11219.81) == "−$11,220" and pp.usd(44.88) == "+$44.88" and pp.pct(-1.5583) == "-1.56%"


def main() -> int:
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
