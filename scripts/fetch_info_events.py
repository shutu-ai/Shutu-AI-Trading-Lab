#!/usr/bin/env python3
"""Fetch the latest Federal Reserve monetary press release(s) into the
offline information-event schema (REAL-OPERATION-FIRST-RUN-20261128-R1
C线). The ONE command for the real info-source step.

What it does (conservative by design — see apps/info_gateway/
fed_releases.py for the full license/automation posture):

  1. ONE GET of the Board's monetary press-release RSS feed;
  2. ONE GET per selected release page (default: the newest item only);
  3. writes ``events.jsonl`` (the exact ``business.information``
     loader schema, recomputed content hashes, real pubDate PIT
     evidence) + ``fetch_report.json`` (license basis quote + URL +
     retrieval date, page sha256s, PIT note) into ``--output-dir``.

The output feeds ``run_business_mvp.py --mode daily --info-file``
directly (analyzers: RULE + the round-authorized real LLM when
``--llm-activation`` is supplied there).

Exit codes: 0 fetched; 2 usage refusal; 3 network/refusal failure
(feed or page unreachable, extraction insufficient).

"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from apps.info_gateway.fed_releases import (  # noqa: E402
    AUTOMATION_NOTE,
    FEED_URL,
    build_info_records,
    load_feed_document,
    write_fetch_outputs,
)

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE_REFUSED = 2
EXIT_FETCH_FAILED = 3

_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) ShutuTradingLab/0.3 (local research; public-domain source)"


def _get(url: str) -> str:
    request = urllib.request.Request(url, headers={
        "User-Agent": _USER_AGENT,
        "Accept": "application/rss+xml, text/html, */*",
    })
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
        if response.status != 200:
            raise RuntimeError(f"HTTP_{response.status}:{url}")
        return response.read().decode("utf-8", errors="strict")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fetch_info_events",
        description=(
            "Fetch the newest Federal Reserve monetary press release "
            "(public domain; conservative low-frequency access) into "
            "the offline information-event JSONL schema."))
    parser.add_argument("--output-dir", required=True, metavar="DIR",
                        help="output directory (created; events.jsonl + "
                             "fetch_report.json; existing events file "
                             "refuses — pass a fresh dir)")
    parser.add_argument("--max-items", type=int, default=1,
                        help="how many newest releases to fetch "
                             "(default 1)")
    parser.add_argument("--feed-url", default=FEED_URL,
                        help=f"feed URL (default {FEED_URL})")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.max_items < 1:
        print("REFUSED: --max-items must be >= 1", file=sys.stderr)
        return EXIT_USAGE_REFUSED
    output_dir = Path(args.output_dir)
    if (output_dir / "events.jsonl").exists():
        print("REFUSED: events.jsonl already exists — pass a fresh "
              "output dir (append-only audit, never overwrite)",
              file=sys.stderr)
        return EXIT_USAGE_REFUSED

    received = dt.datetime.now(dt.timezone.utc)
    try:
        feed_text = _get(args.feed_url)
        items = load_feed_document(feed_text)[:args.max_items]
        if not items:
            raise RuntimeError("feed carried no dated items")
        pages = {item.link: _get(item.link) for item in items}
        records, report = build_info_records(
            items, pages, received_at_utc=received)
    except (urllib.error.URLError, OSError, RuntimeError, ValueError) as exc:
        print(f"FETCH_FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        print("  the quantitative market-data path is NOT affected "
              "(information source is optional by design)",
              file=sys.stderr)
        return EXIT_FETCH_FAILED

    events_path, report_path = write_fetch_outputs(
        output_dir, records, report)
    print(f"[fetch_info_events] {len(records)} event(s) -> {events_path}")
    for record in records:
        print(f"  {record['event_id']} "
              f"published={record['published_at_utc']} "
              f"chars={len(record['content'])}")
    print(f"  report  : {report_path}")
    print(f"  license : {report['license_basis']['quote'][:72]}... "
          f"(retrieved {report['license_basis']['retrieved']})")
    print(f"  posture : {AUTOMATION_NOTE}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
