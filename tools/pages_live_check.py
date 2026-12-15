#!/usr/bin/env python3
"""After a push, confirm GitHub Pages is really serving the new page; phone-alert (ntfy) if not.

Why: 2026-12-15 16:20 the NOISE job committed and pushed docs/noise.html fine, but GitHub's
deploy-pages step failed ("No artifacts named github-pages"), so the live page stayed on 12/14
and nothing told anyone. A successful `git push` is not proof the site updated; this is.

How: for each page, poll https://pauljanderson.github.io/TBN_Report/<path under docs/> (cache-busted)
until its text matches the committed blob at HEAD (CRLF-normalised). Gives up after --timeout
seconds, then sends one ntfy alert with the latest Pages workflow result.

    python tools/pages_live_check.py docs/noise.html               manual check
    python tools/pages_live_check.py docs/paper/index.html --timeout 60

Used by tools/noise_trader/schwab_results.py, tools/paper_pages.py and scripts/publish_github_pages.py.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Callable, Sequence
from urllib.request import Request, urlopen

REPO = Path(__file__).resolve().parents[1]
BASE = "https://pauljanderson.github.io/TBN_Report/"
RUNS_API = "https://api.github.com/repos/pauljanderson/TBN_Report/actions/runs?per_page=1"
UA = {"User-Agent": "tbn-pages-live-check"}


def norm(text: str) -> str:
    return text.replace("\r\n", "\n").strip()


def live_url(rel: str) -> str:
    rel = rel.replace("\\", "/")
    if not rel.startswith("docs/"):
        raise ValueError(f"{rel}: only files under docs/ are published")
    return BASE + rel[len("docs/"):]


def committed_text(rel: str, repo: Path = REPO) -> str:
    r = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=repo, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"git show HEAD:{rel} failed: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout.decode("utf-8", errors="replace")


def fetch(url: str) -> str:
    with urlopen(Request(f"{url}?v={uuid.uuid4().hex[:10]}", headers=UA), timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def last_workflow_note() -> str:
    try:
        with urlopen(Request(RUNS_API, headers=UA), timeout=20) as resp:
            r = json.load(resp)["workflow_runs"][0]
        return f"Last Pages run: {r['head_sha'][:8]} {r['status']}/{r.get('conclusion')} {r['html_url']}"
    except Exception as e:  # the alert matters more than this detail
        return f"(could not read the Pages workflow status: {e})"


def alert(title: str, msg: str) -> None:
    subprocess.run([sys.executable, str(REPO / "tools" / "ntfy_job_done.py"), "--audience", "paul",
                    "-t", title, "-m", msg], check=False, timeout=90)


def wait_live(rels: Sequence[str], timeout: float = 600, every: float = 30,
              fetcher: Callable[[str], str] = fetch, expected: Callable[[str], str] = committed_text,
              notify: Callable[[str, str], None] = alert, sleep: Callable[[float], None] = time.sleep,
              clock: Callable[[], float] = time.monotonic, note: Callable[[], str] = last_workflow_note) -> bool:
    """True once every page is live with the committed content; else alert once and return False."""
    want = {rel: norm(expected(rel)) for rel in rels}
    pending = dict(want)
    end = clock() + timeout
    last_err: dict[str, str] = {}
    while True:
        for rel in list(pending):
            try:
                if norm(fetcher(live_url(rel))) == pending[rel]:
                    del pending[rel]
                    print(f"[pages-check] live: {live_url(rel)}")
            except Exception as e:
                last_err[rel] = str(e)
        if not pending:
            return True
        if clock() >= end:
            break
        sleep(every)
    names = ", ".join(live_url(r) for r in pending)
    errs = "; ".join(f"{r}: {e}" for r, e in last_err.items() if r in pending)
    msg = (f"Pushed, but after {timeout / 60:.0f} min GitHub Pages still serves the old page: {names}. "
           f"{note()}" + (f" Fetch errors: {errs}" if errs else "") +
           " Fix: re-run the Pages workflow or re-run the job.")
    print(f"[pages-check] STALE: {msg}")
    notify("TBN page not updated", msg)
    return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pages", nargs="+", help="repo-relative paths under docs/")
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--every", type=float, default=30)
    a = ap.parse_args(argv)
    return 0 if wait_live(a.pages, a.timeout, a.every) else 3


if __name__ == "__main__":
    sys.exit(main())
