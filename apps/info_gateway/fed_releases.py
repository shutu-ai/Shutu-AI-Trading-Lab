"""Federal Reserve Board monetary press-release fetcher (C线, R1).

The one real information source activated this round, chosen on
license clarity first (operator instruction 2026-11-28: all sources
allowed, pick by what works) and then on actual network reachability
from this machine (api.bls.gov returns 403 from this egress; the
Board's site serves 200):

- License basis (retrieved 2026-11-28,
  https://www.federalreserve.gov/disclaimer.htm): "Unless otherwise
  indicated, information on Board's website is in the public domain
  and may be copied and distributed without permission." Local
  archiving (with timestamps + source URLs) and downstream processing
  (including LLM analysis) are covered; the Board's seals/logos are
  NOT (never copied here).
- Automation posture: the Board publishes no robots.txt (404,
  verified 2026-11-28) and no written automated-access permission —
  that is UNVERIFIED, so this fetcher is deliberately conservative:
  ONE feed GET + at most a few press-release page GETs per run,
  browser-identifying User-Agent, never a crawler.
- PIT honesty: ``published_at``/``available_at`` are the feed's
  ``pubDate`` (real publication evidence); ``available_at ==
  published_at`` records the model assumption "web page available at
  publication" — it is NOT vendor-verified availability. The fetch
  instant is recorded verbatim as ``received_at``.

Outputs are the EXACT loader schema of ``business.information``
(10 keys, recomputed ``content_hash``), so ``FileBackedInfoSource`` /
``load_info_events`` consume them unchanged, plus a fetch report
carrying the license basis, page digests and per-item provenance.
Extraction failure refuses (``EXTRACTION_INSUFFICIENT``) rather than
shipping a junk event.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Mapping, Sequence
from xml.etree import ElementTree

from trading_lab.business.information import content_hash_of

__all__ = [
    "TERMS_RETRIEVED", "FEED_URL", "FeedItem", "PageResult",
    "load_feed_document", "parse_statement_page", "build_info_records",
]

TERMS_RETRIEVED = "2026-11-28"
FEED_URL = "https://www.federalreserve.gov/feeds/press_monetary.xml"
DISCLAIMER_URL = "https://www.federalreserve.gov/disclaimer.htm"
_DISCLAIMER_QUOTE = (
    "Unless otherwise indicated, information on Board's website is in "
    "the public domain and may be copied and distributed without "
    "permission")
_EXTRACT_MIN_CHARS = 200

AUTOMATION_NOTE = (
    "conservative: one feed GET + a few release-page GETs per run, "
    "browser UA; the Board publishes no robots.txt (404, verified "
    f"{TERMS_RETRIEVED}) and no written automated-access permission — "
    "treated as UNVERIFIED, never crawled")


@dataclass(frozen=True)
class FeedItem:
    title: str
    link: str
    pub_date: dt.datetime   # UTC


@dataclass(frozen=True)
class PageResult:
    url: str
    html_sha256: str
    content: str
    pub_date: dt.datetime


def load_feed_document(rss_text: str) -> tuple[FeedItem, ...]:
    """Parse the RSS 2.0 feed into items sorted newest-first (by parsed
    pubDate; ties broken deterministically by link)."""
    root = ElementTree.fromstring(rss_text)
    items: list[FeedItem] = []
    for node in root.iter("item"):
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        raw_date = (node.findtext("pubDate") or "").strip()
        if not link or not raw_date:
            continue   # a non-dated entry carries no PIT evidence
        pub = parsedate_to_datetime(raw_date)
        if pub.tzinfo is None:
            raise ValueError(f"feed pubDate is naive: {raw_date!r}")
        items.append(FeedItem(title=title, link=link,
                              pub_date=pub.astimezone(dt.timezone.utc)))
    items.sort(key=lambda i: (-i.pub_date.timestamp(), i.link))
    return tuple(items)


class _ParagraphHarvester(HTMLParser):
    """Collect <p> texts outside nav/header/footer/aside/script/style."""

    _SKIP = {"nav", "header", "footer", "aside", "script", "style", "form"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_p = 0
        self._buf: list[str] = []
        self.paragraphs: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001
        if tag in self._SKIP:
            self._skip_depth += 1
        elif tag == "p" and self._skip_depth == 0:
            self._in_p += 1
            self._buf = []

    def handle_endtag(self, tag: str) -> None:  # noqa: ANN001
        if tag in self._SKIP:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag == "p" and self._in_p:
            text = " ".join("".join(self._buf).split())
            if text:
                self.paragraphs.append(text)
            self._in_p = 0
            self._buf = []

    def handle_data(self, data: str) -> None:  # noqa: ANN001
        if self._in_p:
            self._buf.append(data)


def parse_statement_page(html: str) -> str:
    """Verbatim-bound text extraction: paragraphs outside chrome,
    trimmed at the ``Last Update`` footer marker. Refuses (never
    approximates) when the extract is too short to be a release."""
    harvester = _ParagraphHarvester()
    harvester.feed(html)
    kept: list[str] = []
    for paragraph in harvester.paragraphs:
        if paragraph.startswith("Last Update"):
            break   # footer reached — everything after is chrome
        kept.append(paragraph)
    # skip leading chrome that survived (breadcrumbs etc.): start at the
    # first substantive paragraph
    start = 0
    for index, paragraph in enumerate(kept):
        if ("For release" in paragraph or "Federal Reserve" in paragraph):
            start = index
            break
    content = "\n\n".join(kept[start:]).strip()
    if len(content) < _EXTRACT_MIN_CHARS:
        raise ValueError(
            f"EXTRACTION_INSUFFICIENT:{len(content)} chars — refusing to "
            "ship a junk event (page layout may have changed)")
    return content


def build_info_records(
    items: Sequence[FeedItem],
    pages: Mapping[str, str],
    *,
    received_at_utc: dt.datetime,
) -> tuple[tuple[dict[str, str], ...], dict[str, object]]:
    """One loader-schema record per (item, page-text) pair, plus the
    fetch report. ``pages`` maps an item's link to its raw HTML."""
    if received_at_utc.tzinfo is None:
        raise ValueError("received_at_utc must be timezone-aware")
    received = received_at_utc.astimezone(dt.timezone.utc)
    records: list[dict[str, str]] = []
    page_report: dict[str, object] = {}
    for item in items:
        html = pages.get(item.link)
        if html is None:
            raise ValueError(f"PAGE_MISSING:{item.link}")
        content = parse_statement_page(html)
        if received < item.pub_date:
            raise ValueError(
                f"PIT_ORDER_INVALID:received {received.isoformat()} < "
                f"published {item.pub_date.isoformat()} — refusing to "
                "record a receipt before publication")
        slug = item.link.rsplit("/", 1)[-1].removesuffix(".htm")
        records.append({
            "event_id": (
                f"fed_monetary:{item.pub_date:%Y%m%d}:{slug}"),
            "asset": "SPY",
            "source": "federalreserve.gov",
            "source_url": item.link,
            "event_at_utc": item.pub_date.isoformat(),
            "published_at_utc": item.pub_date.isoformat(),
            # model assumption recorded as such: page available at
            # publication — never claimed as vendor-verified availability
            "available_at_utc": item.pub_date.isoformat(),
            "received_at_utc": received.isoformat(),
            "content": content,
            "content_hash": content_hash_of(content),
        })
        page_report[item.link] = {
            "pub_date_utc": item.pub_date.isoformat(),
            "sha256": hashlib.sha256(html.encode("utf-8")).hexdigest(),
            "content_chars": len(content),
        }
    report: dict[str, object] = {
        "feed_url": FEED_URL,
        "license_basis": {
            "quote": _DISCLAIMER_QUOTE,
            "source_url": DISCLAIMER_URL,
            "retrieved": TERMS_RETRIEVED,
            "note": "public domain: local archiving with timestamps and "
                    "downstream processing permitted; seals/logos excluded",
        },
        "automation_note": AUTOMATION_NOTE,
        "pit_note": (
            "available_at == published_at is the web-publication "
            "ASSUMPTION; received_at is the observed fetch instant"),
        "pages": page_report,
        "generated_records": len(records),
    }
    return tuple(records), report


def write_fetch_outputs(output_dir, records, report) -> tuple:  # noqa: ANN001
    """Write ``events.jsonl`` (loader schema) + ``fetch_report.json``."""
    from pathlib import Path as _Path

    out = _Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    events_path = out / "events.jsonl"
    events_path.write_text(
        "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n"
                for r in records),
        encoding="utf-8")
    report_path = out / "fetch_report.json"
    report_path.write_text(
        json.dumps(report, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return events_path, report_path
