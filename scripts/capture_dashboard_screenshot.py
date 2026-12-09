"""One-shot dashboard screenshot (evidence artifact, 2026-12-09 §7/§8).

Renders the REAL-state page in a headless browser and captures a
full-page PNG. Read-only against the live state root."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

PAGE = (REPO_ROOT / "artifacts" / "r10_state" / "runtime"
        / "market_intel_real.html").resolve()
OUT = (REPO_ROOT / "artifacts" / "evidence" / "r10" / "phase3"
       / "dashboard_screenshot_2026-12-09_batch.png").resolve()


def main() -> int:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1180, "height": 900})
        page.goto(PAGE.as_uri())
        page.wait_for_timeout(800)
        page.screenshot(path=str(OUT), full_page=True)
        browser.close()
    print(f"screenshot: {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
