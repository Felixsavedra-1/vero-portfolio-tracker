"""Capture the README's GIF from the demo portfolio.

One continuous film: type `brief`, read the terminal, watch the dashboard open over it, then tour
the rings, the performance chart, the watchlist and one company's price chart.

Time is driven by Playwright's fake clock: each frame advances the page exactly
FRAME_MS, so every requestAnimationFrame animation plays at true speed no matter
how slowly the headless WebGL renderer captures. A fake cursor is drawn into the
page so viewers can follow what is being hovered and clicked.

Output: docs/dashboard-preview.gif    Requires Playwright, ffmpeg and gifsicle.
"""

import io
import math
import subprocess
import sys
import tempfile
from datetime import datetime, tzinfo
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from playwright.sync_api import Browser, Page, ViewportSize, sync_playwright

from generate_preview import GENERATED, open_demo   # also makes vero skip personal settings

sys.path.insert(0, str(Path(__file__).parent / "scripts"))
from build_demo_site import brief_html  # noqa: E402

DOCS_OUT = Path(__file__).parent / "docs" / "dashboard-preview.gif"
VIEWPORT: ViewportSize = {"width": 1200, "height": 640}
FRAME_MS = 70              # about 14 fps
CSS_PLAYBACK_RATE = 0.2    # CSS transitions run on wall time; slow them to match capture speed
OUTPUT_WIDTH = 960
GIFSICLE_LOSSY = 30        # mild; higher values smear the dark background
LOOP_FADE_FRAMES = 12      # crossfade from the last frame back to the first for a seamless loop
DEMO_TICKER = "TSLA"

# The terminal is Ghostty with a solarized palette, on plain black.
TERMINAL_COLUMNS = 92      # narrow enough for type that is still readable at README width
LINE_PX = 24               # the font's own line height, so the bars of a trend join up
VIEW_PX = 23 * LINE_PX     # whole lines only, so text is never cut in half
FONT_URL = "https://cdn.jsdelivr.net/gh/JetBrains/JetBrainsMono@2.304/fonts/webfonts/JetBrainsMono-{}.woff2"
TERMINAL_PAGE = """<!DOCTYPE html><meta charset="utf-8"><style>
  @font-face {{ font-family: JBM; font-weight: 400; src: url({regular}); }}
  @font-face {{ font-family: JBM; font-weight: 600 700; src: url({bold}); }}
  body {{ margin: 0; height: 640px; background: #000; }}
  #win {{ position: absolute; inset: 18px 56px; overflow: hidden; background: #001419;
    border: 1px solid #24424c; border-radius: 11px; }}
  #bar {{ height: 34px; display: flex; align-items: center; gap: 8px; padding: 0 14px; }}
  #bar i {{ width: 12px; height: 12px; border-radius: 50%; }}
  #view {{ height: {view}px; overflow: hidden; margin: 2px 26px; }}
  pre {{ margin: 0; color: #839395; font: 18px/{line}px JBM, Menlo, monospace; font-variant-ligatures: none; }}
  .line {{ height: {line}px; overflow: hidden; visibility: hidden; }}
  b {{ color: #5fd700; }} #typed {{ color: #849900; }} #cursor {{ background: #839395; }}
</style>
<div id="win"><div id="bar"><i style="background:#ff5f57"></i><i style="background:#febc2e"></i><i style="background:#28c840"></i></div>
<div id="view"><pre><b>❯</b> <span id="typed"></span><span id="cursor"> </span></pre><pre>{lines}</pre></div></div>"""

# Arrow cursor injected into the page (screenshots never include the OS cursor).
CURSOR_JS = """
(() => {
  const c = document.createElement('div');
  c.id = '__demo_cursor';
  c.innerHTML = `<svg width="22" height="22" viewBox="0 0 22 22">
    <path d="M3 2 L3 17 L7 13.2 L9.8 19.5 L12.3 18.4 L9.6 12.3 L15 12.3 Z"
      fill="#e6e1dc" stroke="#0a0a0a" stroke-width="1.3" stroke-linejoin="round"/></svg>`;
  Object.assign(c.style, {position: 'fixed', left: '0', top: '0', zIndex: 99999,
    pointerEvents: 'none', transform: 'translate(-100px,-100px)',
    filter: 'drop-shadow(0 1px 2px rgba(0,0,0,.6))'});
  const r = document.createElement('div');
  Object.assign(r.style, {position: 'fixed', zIndex: 99998, pointerEvents: 'none',
    width: '28px', height: '28px', borderRadius: '50%', border: '1.5px solid #d9583f',
    opacity: '0', left: '0', top: '0'});
  document.body.append(r, c);
  window.__demoCursor = (x, y) => { c.style.transform = `translate(${x - 3}px,${y - 2}px)`; };
  window.__demoRipple = (x, y, p) => {   // p: 0..1 progress of the click ripple
    const s = 0.4 + p * 1.2;
    r.style.transform = `translate(${x - 14}px,${y - 14}px) scale(${s})`;
    r.style.opacity = String(p >= 1 ? 0 : 0.9 * (1 - p));
  };
})();
"""


def _ease(t: float) -> float:
    """easeInOutCubic — gentle start and stop for every scroll and glide."""
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def _frames(seconds: float) -> int:
    return max(1, round(seconds * 1000 / FRAME_MS))


class Recorder:
    def __init__(self, page: Page) -> None:
        self.page = page
        self.frames: list[Image.Image] = []
        self.mouse = (VIEWPORT["width"] * 0.5, -40.0)   # parked off-screen

    def shoot(self) -> None:
        self.page.clock.run_for(FRAME_MS)
        raw = self.page.screenshot()
        self.frames.append(Image.open(io.BytesIO(raw)).convert("RGB"))

    def hold(self, seconds: float) -> None:
        # Sub-pixel nudges keep re-firing mousemove the way a resting hand does, so ring
        # hover re-raycasts while the parallax camera settles.
        x, y = self.mouse
        for i in range(_frames(seconds)):
            if y >= 0:
                self.page.mouse.move(x, y + (0.3 if i % 2 else 0))
            self.shoot()

    def _place_mouse(self, x: float, y: float) -> None:
        self.mouse = (x, y)
        self.page.mouse.move(x, y)
        self.page.evaluate("([x, y]) => window.__demoCursor(x, y)", [x, y])

    def glide(self, x: float, y: float, seconds: float, scroll_to: float | None = None) -> None:
        """Ease the cursor (and optionally the scroll position) to a target together."""
        x0, y0 = self.mouse
        s0 = self.page.evaluate("window.scrollY")
        n = _frames(seconds)
        for i in range(1, n + 1):
            k = _ease(i / n)
            if scroll_to is not None:
                self.page.evaluate("y => window.scrollTo(0, y)", s0 + (scroll_to - s0) * k)
            self._place_mouse(x0 + (x - x0) * k, y0 + (y - y0) * k)
            self.shoot()

    def click(self) -> None:
        x, y = self.mouse
        self.page.mouse.down()
        self.page.mouse.up()
        n = _frames(0.4)
        for i in range(1, n + 1):
            self.page.evaluate("([x, y, p]) => window.__demoRipple(x, y, p)", [x, y, i / n])
            self.shoot()

    def doc_top(self, selector: str) -> float:
        return self.page.evaluate(
            "s => document.querySelector(s).getBoundingClientRect().top + window.scrollY", selector
        )

    def ring_point(self, selector: str, angle_deg: float, scroll_y: float) -> tuple[float, float]:
        """Viewport point on a ring's slice band at `angle_deg` (0 = right, counter-clockwise)
        once the page is scrolled to `scroll_y`."""
        box = self.page.locator(f"{selector} canvas").first.bounding_box()
        assert box, f"{selector} canvas not found"
        cx = box["x"] + box["width"] / 2
        cy = box["y"] + self.page.evaluate("window.scrollY") - scroll_y + box["height"] / 2
        r = min(box["width"], box["height"]) * 0.37
        a = math.radians(angle_deg)
        return cx + r * math.cos(a), cy - r * math.sin(a) * 0.92


def _smooth(t: float) -> float:
    return t * t * (3 - 2 * t)


class _DemoClock(datetime):
    """The brief prints the date it runs; use the dashboard's, so both shots agree."""

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:   # type: ignore[override]
        return GENERATED.astimezone(tz)


def film_terminal(page: Page) -> list[Image.Image]:
    """Type `brief`, print its real output, then read down it."""
    with patch("vero.morning_brief.datetime", _DemoClock):
        lines = brief_html(TERMINAL_COLUMNS, GENERATED.date()).split("\n")
    body = "".join(f'<div class="line">{line or " "}</div>' for line in lines)
    page.set_content(TERMINAL_PAGE.format(lines=body, line=LINE_PX, view=VIEW_PX,
                                           regular=FONT_URL.format("Regular"), bold=FONT_URL.format("Bold")))
    fonts = page.evaluate("Promise.all([400, 700].map(w => document.fonts.load(w + ' 18px JBM'))).then(f => f.flat().length)")
    if fonts != 2:
        raise RuntimeError("JetBrains Mono did not load. Check your network connection.")
    frames: list[Image.Image] = []

    def shoot(seconds: float = 0) -> None:
        frames.extend([Image.open(io.BytesIO(page.screenshot())).convert("RGB")] * _frames(seconds))

    def scroll(to: int, seconds: float) -> None:
        start, n = page.evaluate("document.getElementById('view').scrollTop"), _frames(seconds)
        for i in range(1, n + 1):
            page.evaluate("y => { document.getElementById('view').scrollTop = y }",
                          round(start + (to - start) * _smooth(i / n)))
            shoot()

    shoot(0.7)
    for n in range(1, len("brief") + 1):
        page.evaluate("t => { document.getElementById('typed').textContent = t }", "brief"[:n])
        shoot(0.14)
    shoot(0.4)
    page.evaluate("document.getElementById('cursor').remove()")
    for n in range(3, len(lines) + 3, 3):
        page.evaluate("n => [...document.querySelectorAll('.line')].slice(0, n).forEach(l => { l.style.visibility = 'visible'; })", n)
        if n * LINE_PX < VIEW_PX:   # lines below the fold need no frame of their own
            shoot()
    shoot(1.8)
    holdings = page.evaluate("""() => {
      const row = [...document.querySelectorAll('.line')].find(l => l.textContent.startsWith('  Portfolio'));
      return row.offsetTop - document.getElementById('view').offsetTop; }""")
    scroll(holdings, 0.9)
    shoot(2.0)
    scroll(10_000, 0.8)
    shoot(1.0)
    return frames


def open_over(terminal: Image.Image, dashboard: list[Image.Image]) -> list[Image.Image]:
    """Grow the dashboard out of the terminal until it fills the frame, dimming what is behind it."""
    w, h = terminal.size
    out = []
    for i, shot in enumerate(dashboard, 1):
        k = 1 - (1 - i / len(dashboard)) ** 3   # fast start, soft landing
        scale = 0.5 + 0.5 * k
        size = (round(w * scale), round(h * scale))
        x, y = (w - size[0]) // 2, round((h - size[1]) / 2 + 90 * (1 - k))
        frame = Image.blend(terminal, Image.new("RGB", (w, h)), 0.8 * k)
        window = Image.new("RGB", (size[0] + 2, size[1] + 2), "#5a4a44")   # a hairline edge
        window.paste(shot.resize(size, Image.Resampling.LANCZOS), (1, 1))
        frame.paste(Image.blend(frame.crop((x - 1, y - 1, x + size[0] + 1, y + size[1] + 1)), window, min(1, i / 2)),
                    (x - 1, y - 1))
        out.append(frame)
    out[-1] = dashboard[-1]
    return out


def film_dashboard(page: Page, terminal: Image.Image) -> list[Image.Image]:
    """Open over the terminal, then tour the page from the rings down to one company's analysis."""
    rec = Recorder(page)
    page.evaluate(CURSOR_JS)
    header_h = page.evaluate("document.querySelector('header')?.offsetHeight || 0")

    rec.hold(1.0)
    rec.frames = open_over(terminal, [rec.frames[0]] * 6 + rec.frames)   # mostly open before the numbers start
    rec.hold(1.0)

    ring_y = max(rec.doc_top("#chart-portfolio") - header_h - 90, 0)
    rec.glide(*rec.ring_point("#chart-portfolio", 45, ring_y), seconds=1.4, scroll_to=ring_y)
    rec.hold(1.7)

    perf_y = rec.doc_top("#performance-panel") - header_h - 12
    box = page.locator("#perf-wrap").bounding_box()
    assert box, "performance chart not found"
    middle = box["y"] + page.evaluate("window.scrollY") - perf_y + box["height"] * 0.5
    rec.glide(box["x"] + box["width"] * 0.15, middle, seconds=1.4, scroll_to=perf_y)
    rec.glide(box["x"] + box["width"] * 0.8, middle, seconds=2.2)
    rec.hold(0.4)

    wl_y = rec.doc_top("#watchlist-panel") - header_h - 12
    rec.glide(VIEWPORT["width"] * 0.55, VIEWPORT["height"] * 0.8, seconds=1.5, scroll_to=wl_y)
    name = page.locator(f'.wl-row[data-ticker="{DEMO_TICKER}"] .wl-name').bounding_box()
    assert name, "demo ticker row not found"
    rec.glide(name["x"] + min(name["width"], 90) * 0.5, name["y"] + name["height"] / 2, seconds=0.9)
    rec.hold(1.1)

    rec.click()
    an_y = rec.doc_top("#analysis-panel") - header_h - 12
    wrap = page.locator("#an-chart-wrap").bounding_box()
    assert wrap, "analysis chart not found"
    middle = wrap["y"] + page.evaluate("window.scrollY") - an_y + wrap["height"] * 0.55
    rec.glide(wrap["x"] + wrap["width"] * 0.08, middle, seconds=1.5, scroll_to=an_y)
    rec.hold(0.5)
    rec.glide(wrap["x"] + wrap["width"] * 0.9, middle, seconds=2.6)
    rec.hold(0.4)

    five_years = page.locator('#analysis-panel [data-tf="5Y"]').bounding_box()
    assert five_years, "5Y button not found"
    rec.glide(five_years["x"] + five_years["width"] / 2, five_years["y"] + five_years["height"] / 2, seconds=1.0)
    rec.click()
    rec.hold(1.8)
    return rec.frames


def encode(frames: list[Image.Image], out: Path, stats: str) -> None:
    """Two-pass palette encoding: far cleaner than quantizing each frame."""
    with tempfile.TemporaryDirectory() as tmp:
        for i, f in enumerate(frames):
            f.save(Path(tmp) / f"f{i:05d}.png", compress_level=1)
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-y", "-framerate", str(1000 / FRAME_MS),
             "-i", str(Path(tmp) / "f%05d.png"),
             "-vf", f"scale={OUTPUT_WIDTH}:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=256:stats_mode={stats}[p];"
                    f"[b][p]paletteuse=dither=none:diff_mode=rectangle",
             "-loop", "0", str(out)],
            check=True,
        )


def assemble_gif(terminal: list[Image.Image], dashboard: list[Image.Image]) -> None:
    """Encode the two scenes with a palette each, so neither shifts the other's colours, then join them."""
    first, last = terminal[0], dashboard[-1]
    fade = [Image.blend(last, first, (i + 1) / (LOOP_FADE_FRAMES + 1)) for i in range(LOOP_FADE_FRAMES)]
    with tempfile.TemporaryDirectory() as tmp:
        a, b = Path(tmp) / "terminal.gif", Path(tmp) / "dashboard.gif"
        encode(terminal, a, "full")
        encode(dashboard + fade, b, "diff")
        subprocess.run(["gifsicle", "-O3", "--no-warnings", "-b", str(a)], check=True)
        subprocess.run(["gifsicle", "-O3", f"--lossy={GIFSICLE_LOSSY}", "--no-warnings", "-b", str(b)], check=True)
        subprocess.run(["gifsicle", "--no-warnings", "--loopcount=forever", str(a), str(b), "-o", str(DOCS_OUT)], check=True)
    seconds = (len(terminal) + len(dashboard) + len(fade)) * FRAME_MS / 1000
    print(f"{DOCS_OUT}  ({DOCS_OUT.stat().st_size // 1024} KB, {seconds:.1f} s)")


def demo_page(browser: Browser, folder: str) -> Page:
    page = browser.new_page(viewport=VIEWPORT, timezone_id="America/New_York")   # the brief's time zone
    open_demo(page, folder)
    cdp = page.context.new_cdp_session(page)
    cdp.send("Animation.enable")
    cdp.send("Animation.setPlaybackRate", {"playbackRate": CSS_PLAYBACK_RATE})
    return page


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--use-gl=swiftshader", "--ignore-gpu-blocklist"])
        terminal  = film_terminal(browser.new_page(viewport=VIEWPORT))
        dashboard = film_dashboard(demo_page(browser, tmp), terminal[-1])
        browser.close()
    assemble_gif(terminal, dashboard)


if __name__ == "__main__":
    main()
