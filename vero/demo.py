"""
demo.py — `portfolio demo`: the brief and dashboard with a sample portfolio.

The companies are real. Every price, amount, date and signal is invented.
Works offline. Never reads or writes your holdings, and ignores your settings (see vero/__main__.py).
"""

from __future__ import annotations

import sys
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from vero import dashboard
from vero.ledger import GOAL_KEY_PORTFOLIO, GOAL_KEY_SAVINGS, Holding, SavingsAccount
from vero.morning_brief import MorningBrief
from vero.term import Theme, detect, terminal_width

SESSIONS = 1300

# ticker: (first price, price today, daily volatility)
DEMO_PRICES = {
    "SPY":  (426.0, 738.0, 0.010), "AAPL": (166.0, 342.0, 0.016), "SPCX": (161.0, 157.0, 0.026),
    "ANT":  (97.0, 152.0, 0.030),  "AXP":  (147.0, 306.0, 0.016), "JPM":  (136.0, 310.0, 0.014),
    "TSLA": (300.0, 388.0, 0.030),
}
INDEX_FUND = ("SWPPX", 0.0259)   # tracks SPY, at this fraction of its price
LISTED     = {"SPCX": "2026-06-12", "ANT": "2026-11-19"}   # no price exists before a stock is listed

# ticker, shares, sessions since it was bought, name
_BOUGHT = (
    ("SWPPX", 1450.0, 1290, "Schwab S&P 500 Index Fund"),
    ("SPCX",    82.0,  110, "SpaceX"),
    ("ANT",     75.0,   18, "Anthropic"),
    ("AAPL",    48.0,  640, "Apple"),
)

DEMO_SAVINGS = [
    SavingsAccount(name="Home",      balance=14850.0, apy=0.04, bank="Sample Bank"),
    SavingsAccount(name="Emergency", balance=9400.0,  apy=0.04, bank="Sample Bank"),
]
DEMO_GOALS = {GOAL_KEY_PORTFOLIO: 100_000.0, GOAL_KEY_SAVINGS: 40_000.0}

DEMO_WATCHLIST: list[dict[str, object]] = [
    {
        "ticker": "AXP", "label": "American Express", "sector": "Financial Services", "analysis": {},
        "description": "Issues charge and credit cards and runs the payment network behind them. Also offers savings and travel services.",
    },
    {
        "ticker": "JPM", "label": "JPMorgan", "sector": "Financial Services", "analysis": {},
        "description": "A large US bank. Covers everyday banking, credit cards, investment banking and asset management.",
    },
    {
        "ticker": "TSLA", "label": "Tesla", "sector": "Consumer Cyclical", "analysis": {},
        "description": "Makes electric cars, batteries and energy storage. Also runs a charging network and sells driver-assistance software.",
    },
]


def demo_holdings(closes: pd.DataFrame) -> dict[str, Holding]:
    """Bought at the demo's own closing prices, so cost, gain and performance agree."""
    held = {}
    for ticker, shares, sessions_ago, label in _BOUGHT:
        price = float(closes[ticker].iloc[-sessions_ago])
        day   = pd.DatetimeIndex(closes.index)[-sessions_ago].date().isoformat()
        held[ticker] = Holding(ticker, shares, round(shares * price, 2), day, label)
    return held


def demo_closes(end: date) -> pd.DataFrame:
    """Correlated random walks (one shared market factor) pinned to each start and end price."""
    rng    = np.random.default_rng(215)
    market = rng.normal(0, 1, SESSIONS)
    index  = pd.bdate_range(end=end, periods=SESSIONS)
    frame  = {}
    for ticker, (first, last, vol) in DEMO_PRICES.items():
        start  = int(index.searchsorted(pd.Timestamp(LISTED[ticker]))) if ticker in LISTED else 0
        walk   = np.cumsum(vol * (0.75 * market + 0.66 * rng.normal(0, 1, SESSIONS)))[start:]
        ramp   = np.linspace(0, 1, len(walk))
        bridge = walk - walk[0] - ramp * (walk[-1] - walk[0])
        prices = first * np.exp(ramp * np.log(last / first) + bridge)
        frame[ticker] = np.concatenate([np.full(start, np.nan), prices])
    fund, fraction = INDEX_FUND
    frame[fund] = frame["SPY"] * fraction
    return pd.DataFrame(frame, index=index)


def demo_payload(closes: pd.DataFrame, generated: datetime) -> dict[str, object]:
    return {
        "demo": True,
        **dashboard.assemble(closes, demo_holdings(closes), DEMO_SAVINGS, [], DEMO_GOALS,
                             DEMO_WATCHLIST, generated, generated.date()),
    }


def print_brief(closes: pd.DataFrame, theme: Theme, width: int | None) -> None:
    MorningBrief(
        demo_holdings(closes), indices={}, benchmark="SPY", savings=DEMO_SAVINGS,
        watchlist={str(c["ticker"]): str(c["label"]) for c in DEMO_WATCHLIST},
        mutual_funds=frozenset({INDEX_FUND[0]}), theme=theme, width=width, closes=closes,
    ).render()


def main(open_browser: bool = True) -> None:
    closes = demo_closes(date.today())
    theme  = detect(sys.stdout)
    print_brief(closes, theme, terminal_width(sys.stdout))
    page = dashboard.build_html(
        demo_payload(closes, datetime.now(UTC)),
        Path(tempfile.mkdtemp(prefix="vero-demo-")) / "demo.html",
    )
    print(f"  {theme.heading('Demo data')}  Every number above is invented, and nothing was saved.")
    print("  Ready to add your own? Run `portfolio init`.\n")
    if open_browser:
        dashboard.open_page(page)
    else:
        print(f"  Dashboard → {page.as_uri()}\n")
