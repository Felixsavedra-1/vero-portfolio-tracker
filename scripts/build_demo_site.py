"""
Build the page behind the README's launch button: the real dashboard with the invented demo portfolio.
Usage: python scripts/build_demo_site.py [FOLDER]    (default: _site)

CI publishes the result to GitHub Pages. It can only contain demo data: VERO_DEFAULTS makes vero skip
personal settings, and nothing here loads holdings (tests/test_demo_site.py checks both).
"""

import contextlib
import html
import io
import os
import re
import shutil
import sys
from datetime import date, datetime, timezone
from pathlib import Path

os.environ["VERO_DEFAULTS"] = "1"   # before vero loads
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vero import dashboard  # noqa: E402
from vero.demo import demo_closes, demo_payload, print_brief  # noqa: E402
from vero.term import Theme  # noqa: E402

URL     = "https://felixsavedra-1.github.io/vero-portfolio-tracker/"
REPO    = "https://github.com/Felixsavedra-1/vero-portfolio-tracker"
INSTALL = f"pipx install git+{REPO}.git"
SUMMARY = "Your portfolio in one command: a daily brief in the terminal and a 3D dashboard, private to your computer."
ICON    = ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'><rect width='32' height='32' rx='7' fill='%230a0a0a'/>"
           "<circle cx='16' cy='16' r='9' fill='none' stroke='%23d9583f' stroke-width='5' stroke-dasharray='34 23'/>"
           "<circle cx='16' cy='16' r='9' fill='none' stroke='%232a9d84' stroke-width='5' stroke-dasharray='19 38' stroke-dashoffset='-36'/></svg>")

HEAD = f"""<title>Vero: live demo with a sample portfolio</title>
<meta name="description" content="{SUMMARY}">
<meta property="og:title" content="Vero">
<meta property="og:description" content="{SUMMARY}">
<meta property="og:type" content="website">
<meta property="og:url" content="{URL}">
<meta property="og:image" content="{URL}preview.png">
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="data:image/svg+xml,{ICON.replace('<', '%3C').replace('>', '%3E')}">
<style>
  .demo-bar {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 8px 20px;
    padding: 10px 20px; border-bottom: 1px solid var(--border); font: 14px/1.4 var(--font-sans, system-ui, sans-serif); }}
  .demo-bar a, .demo-terminal a {{ color: #e6e1dc; }}
  .demo-bar .demo-setup {{ padding: 5px 14px; color: #fff; background: #a83a28; border-radius: 3px; text-decoration: none; }}
  .demo-bar .demo-setup:hover {{ background: #bd4430; }}
  .demo-bar :focus-visible, .demo-terminal :focus-visible {{ outline: 2px solid #d9583f; outline-offset: 2px; }}
  .demo-terminal {{ grid-column: 1 / -1; min-width: 0; scroll-margin-top: 50px; padding: 32px; background: #0a0a0a; }}
  .demo-terminal h2 {{ margin-bottom: 6px; font-size: 18px; }}
  .demo-terminal p {{ color: #aaa39a; font-size: 14px; }}
  .demo-terminal pre {{ margin: 20px 0; overflow-x: auto; color: #e6e1dc; font: 13px/1.5 Menlo, Consolas, "DejaVu Sans Mono", monospace; }}
  @media (max-width: 560px) {{ .demo-terminal {{ padding: 24px 20px; }} }}
</style>"""

BAR = f"""<aside class="demo-bar" aria-label="About this demo">
  <strong>Demo. Every number is invented.</strong>
  <a class="demo-setup" href="{REPO}#quick-start" data-setup>Set up Vero</a>
  <a href="#demo-terminal">See it in the terminal</a>
  <a href="{REPO}">GitHub</a>
</aside>
"""
GUIDE = Path(__file__).with_name("setup_guide.html")


def ansi_to_html(text: str) -> str:
    """Convert the 24-bit colours written by vero.term.Theme into spans."""
    out = re.sub(
        r"\x1b\[(1;)?38;2;(\d+);(\d+);(\d+)m(.*?)\x1b\[0m",
        lambda m: f'<span style="color:rgb({m[2]},{m[3]},{m[4]}){";font-weight:600" if m[1] else ""}">{m[5]}</span>',
        html.escape(text), flags=re.S)
    if "\x1b" in out:
        raise RuntimeError("The brief contains a terminal code this page cannot show.")
    return out


def brief_html(width: int, day: date | None = None) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        print_brief(demo_closes(day or date.today()), Theme(24), width)
    return ansi_to_html(out.getvalue().strip("\n"))


def build(folder: Path) -> Path:
    page = dashboard.build_html(
        demo_payload(demo_closes(date.today()), datetime.now(timezone.utc)), folder / "index.html")
    text = page.read_text(encoding="utf-8")
    terminal = f"""<section class="demo-terminal" id="demo-terminal">
  <h2>The same portfolio in your terminal</h2>
  <p>Type <code>brief</code> each morning. This is its real output for the sample portfolio.</p>
  <pre tabindex="0" aria-label="Example terminal output">{brief_html(125)}</pre>
  <p>Sample portfolio. The companies are real, but every price, amount and signal is invented. Not investment advice.
  <a href="{REPO}#quick-start" data-setup>Set up your own</a></p>
</section>
"""
    guide = GUIDE.read_text(encoding="utf-8").replace("{{INSTALL}}", INSTALL).replace("{{REPO}}", REPO)
    for anchor, new in (
        ("<title>Vero</title>", HEAD),
        ('<div id="app">', BAR + '<div id="app">'),
        ("</main>", terminal + "</main>"),
        ("</body>", guide + "</body>"),
    ):
        if text.count(anchor) != 1:
            raise RuntimeError(f"Expected {anchor!r} exactly once in vero/dashboard.html.")
        text = text.replace(anchor, new)
    page.write_text(text, encoding="utf-8")
    shutil.copyfile(ROOT / "docs" / "dashboard-preview.png", folder / "preview.png")
    return page


if __name__ == "__main__":
    print(build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "_site"))
