"""prices.py — The only module that calls yfinance; all others receive plain dicts."""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import warnings
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import yfinance as yf

from vero.config import (
    AI_DESCRIPTIONS,
    BRIEF_WINDOW_1M, BRIEF_WINDOW_1W, BRIEF_WINDOW_2Y, BRIEF_WINDOW_5Y, DATA_DIR,
)

# yfinance logs its own multi-line errors; callers here report failures in one line instead.
logging.getLogger('yfinance').setLevel(logging.CRITICAL)

HISTORY_DAYS  = 5 * 366 + 14   # calendar days, enough for BRIEF_WINDOW_5Y sessions
LOOKBACK_DAYS = 7              # spans any weekend and holiday, so a prior close always exists
_DESC_CACHE_FILE     = DATA_DIR / 'watchlist_descriptions_cache.json'
_ANALYSIS_CACHE_FILE = DATA_DIR / 'watchlist_analysis_cache.json'
_CACHE_TTL_DAYS = 30


def _load_cache(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _save_cache(path: Path, cache: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, indent=2))


def _is_cache_fresh(entry: dict) -> bool:
    ts = entry.get('cached_at')
    if not ts:
        return False
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return datetime.now(UTC) - dt < timedelta(days=_CACHE_TTL_DAYS)


def _cached(
    path: Path, tickers: list[str], keys: tuple[str, ...], task: str, fetch: Callable[[str], dict[str, str]],
) -> dict[str, dict[str, str]]:
    """`fetch` each ticker, reusing answers under 30 days old. Failures warn and are left out."""
    cache  = _load_cache(path)
    result = {}
    dirty  = False
    for ticker in tickers:
        entry = cache.get(ticker, {})
        if not _is_cache_fresh(entry):
            try:
                entry = {**fetch(ticker), 'cached_at': datetime.now(UTC).isoformat()}
            except Exception as exc:
                print(f'  Warning: could not {task} for {ticker} ({type(exc).__name__}): {exc}', file=sys.stderr)
                continue
            cache[ticker] = entry
            dirty = True
        result[ticker] = {k: entry.get(k, '') for k in keys}
    if dirty:
        _save_cache(path, cache)
    return result


def _first_sentences(text: str, n: int = 3) -> str:
    sentences = re.split(r'(?<=[.!?])\s+', text.strip())
    return ' '.join(sentences[:n])


def _ai_enabled() -> bool:
    return AI_DESCRIPTIONS and bool(os.environ.get('ANTHROPIC_API_KEY'))


def _rewrite_description(raw: str, ticker: str) -> str:
    """Rewrite via Claude if the user opted in; else fall back to first sentences."""
    if not _ai_enabled():
        return _first_sentences(raw)
    try:
        import anthropic
        client = anthropic.Anthropic()
        msg = client.messages.create(
            model='claude-haiku-4-5',
            max_tokens=150,
            messages=[{
                'role': 'user',
                'content': (
                    f"Describe {ticker} in 2-3 sentences. "
                    "Be blunt and factual. State what they make or sell, who buys it, "
                    "and one thing that sets them apart. "
                    "No adjectives like 'leading' or 'innovative'. No sentences starting "
                    "with 'The company'. No filler. Raw facts only.\n\n"
                    f"{raw}"
                ),
            }],
        )
        return msg.content[0].text.strip()
    except Exception as exc:
        print(
            f"  Warning: could not rewrite description for {ticker} "
            f"({type(exc).__name__}): {exc}",
            file=sys.stderr,
        )
        return _first_sentences(raw)


class PriceFetchError(ValueError):
    pass


def _last_close(series: pd.Series, label: str) -> float:
    s = series.dropna()
    if s.empty:
        raise PriceFetchError(f"No usable price data for {label}.")
    return float(s.iloc[-1])


def _close_series(data: pd.DataFrame) -> pd.Series:
    close = data['Close']
    return close.iloc[:, 0] if isinstance(close, pd.DataFrame) else close


def _close_frame(data: pd.DataFrame, tickers: list[str]) -> pd.DataFrame:
    if isinstance(data.columns, pd.MultiIndex):
        return pd.DataFrame(data['Close'])
    return data[['Close']].rename(columns={'Close': tickers[0]})


def _download(tickers: str | list[str], **window: str) -> pd.DataFrame:
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore', category=UserWarning, module='yfinance')
            data = yf.download(tickers, progress=False, auto_adjust=True, **window)
    except Exception as exc:   # yfinance leaks its HTTP library's exception types
        raise PriceFetchError(f'Could not reach Yahoo Finance ({type(exc).__name__}). Check your connection.') from exc
    return pd.DataFrame() if data is None else data


def fetch_price(ticker: str) -> float:
    data = _download(ticker, period='5d')

    if data.empty:
        raise PriceFetchError(
            f"No price data for '{ticker}'. Check the symbol and your connection."
        )

    return _last_close(_close_series(data), f"'{ticker}'")


def fetch_prices_batch(tickers: list[str]) -> dict[str, float]:
    """Batch close prices. Tickers that fail fetch are silently omitted."""
    if not tickers:
        return {}

    data = _download(tickers, period='5d')

    if data.empty:
        return {}

    close = _close_frame(data, tickers)
    last = close.ffill().iloc[-1]
    prices = {
        t: float(last[t])
        for t in tickers
        if t in last.index and pd.notna(last[t])
    }
    missing = [t for t in tickers if t not in prices]
    if missing:
        print(f"  Warning: price unavailable for {', '.join(missing)}", file=sys.stderr)
    return prices


def fetch_historical_price(ticker: str, date_str: str) -> float:
    """Closing price on or nearest to date_str; weekends/holidays resolve to the prior trading day."""
    try:
        target = date.fromisoformat(date_str)
    except ValueError as exc:
        raise PriceFetchError(f"Invalid date '{date_str}': {exc}") from exc
    start  = (target - timedelta(days=LOOKBACK_DAYS)).isoformat()
    end    = (target + timedelta(days=1)).isoformat()

    data = _download(ticker, start=start, end=end)

    if data.empty:
        raise PriceFetchError(
            f"No price data for '{ticker}' around {date_str}. "
            "Check the symbol and date, or pass --price manually."
        )

    return _last_close(_close_series(data), f"'{ticker}' around {date_str}")


def fetch_profile(ticker: str) -> tuple[str, str]:
    """(name, currency). Falls back to (ticker, '') when Yahoo is unreachable or lacks the symbol."""
    try:
        info = yf.Ticker(ticker).info
        return info.get('shortName') or info.get('longName') or ticker, info.get('currency') or ''
    except Exception:
        return ticker, ''


def fetch_us_label(ticker: str) -> tuple[str, bool]:
    """
    (name, verified) for a ticker about to be added. Raises if it is priced in another currency,
    because every total in Vero is a plain sum of dollars.
    """
    label, currency = fetch_profile(ticker)
    if currency not in ('', 'USD'):
        raise PriceFetchError(f'{ticker} is priced in {currency}. Vero supports US dollar investments only for now.')
    return label, bool(currency)


def history_start(*dates: str) -> str:
    """First day to download: about five years back, or the earliest of `dates` if older."""
    default = (date.today() - timedelta(days=HISTORY_DAYS)).isoformat()
    return min([default, *(d[:10] for d in dates if d)])


def fetch_closes(tickers: list[str], start: str | None = None, **until: str) -> pd.DataFrame:
    """Daily adjusted closes, one column per ticker, in one call. `end=` stops before that day."""
    if not tickers:
        return pd.DataFrame()
    data = _download(tickers, start=start or history_start(), **until)
    return pd.DataFrame() if data.empty else _close_frame(data, tickers)


# Trading-day lookbacks. A window of n returns needs n + 1 closes.
_WINDOWS = {
    '1W': BRIEF_WINDOW_1W, '1M': BRIEF_WINDOW_1M, '3M': 63, '6M': 126,
    '2Y': BRIEF_WINDOW_2Y, '5Y': BRIEF_WINDOW_5Y,
}


def history_windows(series: pd.Series, year: int | None = None) -> dict[str, list[float]]:
    """
    Closes per window, oldest first, matching the brief's return definitions exactly.

    A window is empty when history is too short, so a recent listing is never shown with a
    "5Y" return it does not have. YTD starts from the prior year's final close.
    """
    s      = series.dropna()
    values = [round(float(v), 4) for v in s]
    out    = {
        name: values[-(n + 1):] if len(values) > n else []
        for name, n in _WINDOWS.items()
    }
    years  = pd.DatetimeIndex(s.index).year
    year   = year or date.today().year
    prior  = int((years < year).sum())
    out['YTD'] = values[prior - 1:] if 0 < prior < len(values) else []
    return out


def history_dates(series: pd.Series) -> list[str]:
    """ISO dates for the longest window; every shorter window is a suffix of this list."""
    index = pd.DatetimeIndex(series.dropna().index)[-(BRIEF_WINDOW_5Y + 1):]
    return [d.date().isoformat() for d in index]


def fetch_watchlist_info(tickers: list[str]) -> dict[str, dict[str, str]]:
    """{ticker: {description, sector}}. Rewritten by Claude only if the user opted in."""
    def fetch(ticker: str) -> dict[str, str]:
        info = yf.Ticker(ticker).info
        raw  = info.get('longBusinessSummary') or ''
        return {
            'description': _rewrite_description(raw, ticker) if raw else '',
            'sector':      info.get('sector') or '',
        }

    return _cached(_DESC_CACHE_FILE, tickers, ('description', 'sector'), 'fetch info', fetch)


_ANALYSIS_KEYS = ('thesis', 'bull', 'bear', 'watch')


def _series_return(prices: list[float]) -> float | None:
    """Total return (%) across a price series, or None if it can't be computed."""
    if len(prices) < 2 or prices[0] == 0:
        return None
    return (prices[-1] / prices[0] - 1) * 100


def _generate_analysis(ticker: str, sector: str, returns: dict[str, float | None]) -> dict[str, str]:
    import anthropic
    client = anthropic.Anthropic()
    ret_line = ', '.join(f"{k} {v:+.1f}%" for k, v in returns.items() if v is not None)
    prompt = (
        f"You are an equity analyst. Write a tight investment brief for {ticker}"
        f"{f' ({sector})' if sector else ''}.\n"
        f"Recent total returns: {ret_line or 'no usable return history'}.\n\n"
        "Return ONLY a JSON object with exactly these keys, each 1-2 blunt, factual "
        "sentences. No filler, no adjectives like 'leading', 'strong', or 'innovative'.\n"
        '{"thesis": "core investment case", "bull": "upside scenario", '
        '"bear": "main risk", "watch": "the one metric or event to monitor next"}'
    )
    msg = client.messages.create(
        model='claude-sonnet-4-6',
        max_tokens=400,
        messages=[{'role': 'user', 'content': prompt}],
    )
    text = msg.content[0].text.strip()
    if text.startswith('```'):
        text = re.sub(r'^```[a-z]*\n?|\n?```$', '', text).strip()
    data = json.loads(text)
    return {k: str(data.get(k, '')).strip() for k in _ANALYSIS_KEYS}


def fetch_watchlist_analysis(
    tickers: list[str],
    history: dict[str, dict[str, list[float]]],
    info: dict[str, dict[str, str]],
) -> dict[str, dict[str, str]]:
    """{ticker: {thesis, bull, bear, watch}} from Claude; empty unless the user opted in."""
    if not _ai_enabled():
        return {}

    def fetch(ticker: str) -> dict[str, str]:
        windows = history.get(ticker, {})
        returns = {w: _series_return(windows.get(w, [])) for w in ('1M', '6M', 'YTD', '2Y', '5Y')}
        return _generate_analysis(ticker, info.get(ticker, {}).get('sector', ''), returns)

    return _cached(_ANALYSIS_CACHE_FILE, tickers, _ANALYSIS_KEYS, 'generate analysis', fetch)
