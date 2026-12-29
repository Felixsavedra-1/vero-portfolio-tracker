"""
generate_preview.py — Capture docs/dashboard-preview.png from the sample portfolio in vero/demo.py.

The page is written to a temporary folder, so it can never overwrite your own dashboard.
"""

import os
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

os.environ["VERO_DEFAULTS"] = "1"   # before vero loads, so your settings never reach a published image

from vero import dashboard  # noqa: E402
from vero.demo import demo_closes, demo_payload  # noqa: E402

DOCS_OUT  = Path(__file__).parent / "docs" / "dashboard-preview.png"
GENERATED = datetime.fromisoformat("2026-12-28T21:02:00+00:00")
VIEWED_AT = GENERATED + timedelta(minutes=2)


def open_demo(page: Page, folder: str) -> None:
    """Load the demo with a fake clock, so ages and animation frames are reproducible."""
    page.clock.install(time=VIEWED_AT)
    page.clock.pause_at(VIEWED_AT + timedelta(seconds=1))   # otherwise it runs while the page loads
    page.goto(dashboard.build_html(demo_payload(demo_closes(GENERATED.date()), GENERATED), Path(folder) / "demo.html").as_uri())


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        open_demo(page, tmp)
        page.clock.run_for(4000)
        page.screenshot(path=str(DOCS_OUT))
        browser.close()
    print(f"Screenshot saved to: {DOCS_OUT}")
