"""dashboard.py — Build and open the animated web dashboard."""

from __future__ import annotations

import json
import math
import shutil
import webbrowser
from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import cast

import pandas as pd

from vero.config import (
    BENCHMARK, DATA_DIR, GOALS_FILE, HOLDINGS_FILE, INTEREST_PAYMENT_DAY, MOMENTUM_FLAT_BAND,
    RISK_FREE_RATE, RISK_MIN_OBSERVATIONS, SAVINGS_FILE, TRANSACTIONS_FILE, WATCHLIST,
)
from vero.display import EMPTY
from vero.ledger import (
    GOAL_KEY_PORTFOLIO, GOAL_KEY_SAVINGS, Holding, SavingsAccount, Transaction,
    payment_dates, accrued_interest, projected_next_payment,
    load_goals, load_holdings, load_savings, load_transactions,
)
from vero.metrics import (
    Overview, closes_at, cost_basis_weights, momentum_signal, overview, performance_series,
    portfolio_returns, risk_snapshot, split_by_history, trading_calendar,
)
from vero.prices import (
    PriceFetchError,
    fetch_closes, fetch_watchlist_analysis, fetch_watchlist_info, history_dates, history_start,
    history_windows,
)

OUT_FILE = DATA_DIR / "dashboard.html"
TEMPLATE = Path(__file__).parent / "dashboard.html"
THREE_JS = Path(__file__).parent / "vendor" / "three.min.js"


Windows = dict[str, list[float]]


def signal(windows: Windows) -> tuple[str, str]:
    """Same windows as the brief, so both interfaces always report the same signal."""
    def change(p: list[float]) -> float:
        return (p[-1] - p[0]) / p[0] if len(p) >= 2 and p[0] else float('nan')

    week = windows.get('1W', [])
    return momentum_signal(change(week[-2:]), change(week), change(windows.get('1M', [])), MOMENTUM_FLAT_BAND)


def holding_row(h: Holding, price: float | None, prev: float | None, trend: list[float]) -> dict[str, object]:
    row: dict[str, object] = {
        "ticker": h.ticker, "label": h.label, "shares": round(h.shares, 4), "cost": round(h.cost, 2),
        "price": None, "value": None, "gain_dollar": None, "gain_pct": None,
        "day_change_dollar": None, "day_change_pct": None, "history_1m": trend,
    }
    if price is None:
        return row
    value = h.shares * price
    prev  = price if prev is None else prev
    return row | {
        "price":             round(price, 2),
        "value":             round(value, 2),
        "gain_dollar":       round(value - h.cost, 2),
        "gain_pct":          round((value - h.cost) / h.cost * 100, 2) if h.cost > 0 else None,
        "day_change_dollar": round((price - prev) * h.shares, 2),
        "day_change_pct":    round((price - prev) / prev * 100, 2) if prev else None,
    }


def savings_row(account: SavingsAccount, today: date) -> dict[str, object]:
    row: dict[str, object] = {
        "name": account.name, "balance": round(account.balance, 2), "apy": account.apy, "bank": account.bank,
        "accrued": None, "projected_payment": None, "days_until_payment": None, "daily_earn": None,
    }
    if not INTEREST_PAYMENT_DAY:
        return row
    _, next_date = payment_dates(INTEREST_PAYMENT_DAY, today)
    return row | {
        "accrued":            round(accrued_interest(account, INTEREST_PAYMENT_DAY, today), 4),
        "projected_payment":  round(projected_next_payment(account, INTEREST_PAYMENT_DAY, today), 4),
        "days_until_payment": (next_date - today).days,
        "daily_earn":         round(account.daily_interest, 4),
    }


def _finite(val: float, digits: int = 4) -> float | None:
    """JSON has no NaN; the page renders null as a dash."""
    return round(float(val), digits) if math.isfinite(val) else None


def _risk(closes: pd.DataFrame, holdings: dict[str, Holding]) -> dict[str, object] | None:
    if closes.empty:
        return None
    calendar = trading_calendar(closes, BENCHMARK)
    weights, too_new = split_by_history(closes, cost_basis_weights(holdings), calendar, RISK_MIN_OBSERVATIONS)
    risk = risk_snapshot(portfolio_returns(closes, weights, calendar), RISK_FREE_RATE, RISK_MIN_OBSERVATIONS)
    if risk is None:
        return None
    return {
        "sharpe":       _finite(risk["sharpe"]),
        "ci_low":       _finite(risk["sharpe_ci"][0]),
        "ci_high":      _finite(risk["sharpe_ci"][1]),
        "volatility":   _finite(risk["volatility"], 6),
        "max_drawdown": _finite(risk["max_drawdown"], 6),
        "sessions":     risk["sessions"],
        "without":      too_new,
    }


def _totals(o: Overview, goals: dict[str, float]) -> dict[str, object]:
    return {
        "net_worth":        round(o.net_worth, 2),
        "portfolio_value":  round(o.portfolio_value, 2),
        "savings_total":    round(o.savings_total, 2),
        "day_change":       round(o.day_change, 2),
        "day_change_pct":   _finite(o.day_change_pct * 100),
        "total_gain":       round(o.total_gain, 2),
        "total_gain_pct":   _finite(o.total_gain_pct * 100),
        "monthly_interest": round(o.monthly_interest, 2),
        "unpriced":         list(o.unpriced),
        "portfolio_goal":   goals.get(GOAL_KEY_PORTFOLIO),
        "savings_goal":     goals.get(GOAL_KEY_SAVINGS),
        "payment_day":      INTEREST_PAYMENT_DAY,
    }


def assemble(
    closes: pd.DataFrame,
    holdings: dict[str, Holding],
    savings: list[SavingsAccount],
    trades: list[Transaction],
    goals: dict[str, float],
    watchlist: list[dict[str, object]],
    generated: datetime,
    today: date,
) -> dict[str, object]:
    """Everything the page needs. Pure, and shared with the demo so both show the same calculations."""
    latest  = closes_at(closes, closes.columns, -1)
    prior   = closes_at(closes, closes.columns, -2)
    windows = {t: history_windows(closes[t], today.year) for t in latest}

    def company(about: dict[str, object]) -> dict[str, object]:
        ticker        = str(about["ticker"])
        type_, reason = signal(windows.get(ticker, {}))
        return {
            **about,
            "price":   round(latest[ticker], 2) if ticker in latest else None,
            "signal":  type_,
            "reason":  reason,
            "history": windows.get(ticker, {}),
            "dates":   history_dates(closes[ticker]) if ticker in latest else [],
        }

    return {
        "generated":   generated.isoformat(),
        "savings":     [savings_row(a, today) for a in savings],
        "holdings":    [holding_row(h, latest.get(t), prior.get(t), windows.get(t, {}).get('1M', []))
                        for t, h in holdings.items()],
        "watchlist":   [company(about) for about in watchlist],
        "performance": performance_series(closes, holdings, trades, BENCHMARK),
        "not_counted": sorted({t.ticker for t in trades} - set(holdings)),
        "benchmark":   BENCHMARK,
        "risk":        _risk(closes, holdings),
        "totals":      _totals(overview(holdings, latest, prior, savings), goals),
    }


def build_payload(closes: pd.DataFrame | None = None) -> dict[str, object]:
    """The user's own data. Pass `closes` to reuse prices the caller already downloaded."""
    holdings = load_holdings(HOLDINGS_FILE)
    trades   = load_transactions(TRANSACTIONS_FILE)
    if closes is None:
        start = history_start(
            *(h.start_date for h in holdings.values()),
            *(t.timestamp for t in trades if t.ticker in holdings),
        )
        closes = fetch_closes(list(dict.fromkeys([*holdings, BENCHMARK, *WATCHLIST])), start)

    if holdings and closes.empty:   # keep the last good page rather than replace it with blanks
        raise PriceFetchError('No price data returned. Check your connection and ticker symbols.')

    tickers  = list(WATCHLIST)
    history  = {t: history_windows(closes[t]) for t in closes_at(closes, tickers, -1)}
    info     = fetch_watchlist_info(tickers)
    analysis = fetch_watchlist_analysis(tickers, history, info)
    watchlist: list[dict[str, object]] = [
        {"ticker": t, "label": label, "description": "", "sector": "", **info.get(t, {}), "analysis": analysis.get(t, {})}
        for t, label in WATCHLIST.items()
    ]
    payload = assemble(closes, holdings, load_savings(SAVINGS_FILE), trades, load_goals(GOALS_FILE),
                       watchlist, datetime.now(UTC), date.today())
    cast(list[dict], payload["holdings"]).sort(key=lambda r: -1.0 if r["value"] is None else r["value"], reverse=True)
    return payload


def build_html(payload: Mapping[str, object], out: Path | None = None) -> Path:
    """Inject `payload` into the template. Three.js is copied alongside so the page works offline."""
    out         = out or OUT_FILE
    template    = TEMPLATE.read_text(encoding="utf-8")
    placeholder = "// __DASH_DATA_PLACEHOLDER__"
    if template.count(placeholder) != 1:
        raise RuntimeError(f"Expected exactly one '{placeholder}' in {TEMPLATE.name}.")
    # Escape '<' so a value containing '</script>' cannot break out of the tag.
    data = json.dumps(payload, separators=(",", ":")).replace("<", "\\u003c")
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(THREE_JS, out.parent / THREE_JS.name)
    out.write_text(template.replace(placeholder, f"window.__DASH__ = {data};"), encoding="utf-8")
    return out


def open_page(page: Path) -> None:
    try:
        opened = webbrowser.open(page.as_uri())
    except (OSError, webbrowser.Error):
        opened = False
    if not opened:
        print(f"  Open manually → {page.as_uri()}")


def main(open_browser: bool = True) -> None:
    if not (load_holdings(HOLDINGS_FILE) or load_savings(SAVINGS_FILE)):
        print(EMPTY)
        return
    print("  Fetching portfolio data…")
    out = build_html(build_payload())
    print(f"  Dashboard written to {out}")
    if open_browser:
        open_page(out)
