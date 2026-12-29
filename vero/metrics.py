"""metrics.py — Shared financial metric calculations."""

import math
from collections.abc import Iterable
from dataclasses import dataclass
from statistics import NormalDist
from typing import TypedDict

import numpy as np
import pandas as pd

from vero.config import TRADING_DAYS_PER_YEAR
from vero.ledger import Holding, SavingsAccount, Transaction


class RiskSnapshot(TypedDict):
    sharpe:       float
    sharpe_ci:    tuple[float, float]
    volatility:   float
    max_drawdown: float
    sessions:     int      # trading days in the sample; under 252 for a recent listing


class Performance(TypedDict):
    dates:     list[str]
    portfolio: list[float]   # time-weighted growth, 100 at the first purchase
    benchmark: list[float]   # benchmark closes on the same dates


@dataclass(frozen=True)
class Overview:
    """Headline totals. Holdings without a quote are listed in `unpriced`, never valued at $0."""
    portfolio_value:  float
    savings_total:    float
    day_change:       float
    day_change_pct:   float   # fraction of the prior portfolio value; nan if unknown
    total_gain:       float
    total_gain_pct:   float   # fraction of the priced holdings' cost; nan if unknown
    monthly_interest: float
    unpriced:         tuple[str, ...]

    @property
    def net_worth(self) -> float:
        return self.portfolio_value + self.savings_total


def annualized_sharpe(returns: pd.Series, risk_free_rate: float) -> float:
    if returns.empty:
        return float('nan')
    annual_ret = returns.mean() * TRADING_DAYS_PER_YEAR
    annual_vol = returns.std(ddof=1) * np.sqrt(TRADING_DAYS_PER_YEAR)
    if annual_vol == 0:
        return float('nan')
    return (annual_ret - risk_free_rate) / annual_vol


def sharpe_ci(returns: pd.Series, sharpe: float, alpha: float = 0.05) -> tuple[float, float]:
    """Lo (2002) asymptotic CI. SE = sqrt((1 + SR²/2) / T) where T = days/252."""
    n = len(returns)
    if n < 2 or not np.isfinite(sharpe):
        return float('nan'), float('nan')
    T  = n / TRADING_DAYS_PER_YEAR
    se = np.sqrt((1 + 0.5 * sharpe ** 2) / T)
    z  = NormalDist().inv_cdf(1 - alpha / 2)
    return sharpe - z * se, sharpe + z * se


def max_drawdown(cumulative_returns: pd.Series) -> float:
    if cumulative_returns.empty:
        return float('nan')
    running_max = cumulative_returns.cummax()
    return float(((cumulative_returns - running_max) / running_max).min())


def momentum_signal(
    r1d: float,
    r1w: float,
    r1m: float,
    flat_band: float,
) -> tuple[str, str]:
    """1M sets the trend; 1D/1W qualify it. NaN inputs → NEUTRAL."""
    if not all(np.isfinite(v) for v in (r1d, r1w, r1m)):
        return 'NEUTRAL', 'insufficient data'
    if r1m < -flat_band:
        return 'BEARISH', 'bounce in downtrend' if (r1d > 0 or r1w > 0) else 'downtrend'
    if r1m > flat_band:
        return 'BULLISH', 'dip in uptrend' if (r1d < 0 or r1w < 0) else 'strong momentum'
    return 'NEUTRAL', 'mixed signals'


def risk_snapshot(
    returns: pd.Series,
    risk_free_rate: float,
    min_observations: int,
) -> RiskSnapshot | None:
    """Returns None if history is insufficient or volatility is zero."""
    trailing = returns.iloc[-TRADING_DAYS_PER_YEAR:].dropna()
    if len(trailing) < min_observations:
        return None

    sharpe = annualized_sharpe(trailing, risk_free_rate)
    if not np.isfinite(sharpe):
        return None

    annual_vol = trailing.std(ddof=1) * np.sqrt(TRADING_DAYS_PER_YEAR)
    ci         = sharpe_ci(trailing, sharpe)
    cumulative = (1 + trailing).cumprod()

    return RiskSnapshot(
        sharpe=sharpe,
        sharpe_ci=ci,
        volatility=annual_vol,
        max_drawdown=max_drawdown(cumulative),
        sessions=len(trailing),
    )


def cost_basis_weights(holdings: dict[str, Holding]) -> dict[str, float]:
    """Cost-basis weights — no live prices needed."""
    total = sum(h.cost for h in holdings.values())
    if total == 0:
        return {}
    return {ticker: h.cost / total for ticker, h in holdings.items()}


def overview(
    holdings: dict[str, Holding],
    prices: dict[str, float],
    prev_prices: dict[str, float],
    savings: Iterable[SavingsAccount] = (),
) -> Overview:
    priced = [t for t in holdings if math.isfinite(prices.get(t, float('nan')))]
    value  = sum(holdings[t].shares * prices[t] for t in priced)
    cost   = sum(holdings[t].cost for t in priced)
    change = sum(holdings[t].shares * (prices[t] - prev_prices.get(t, prices[t])) for t in priced)
    prior  = value - change
    accounts = list(savings)
    return Overview(
        portfolio_value=value,
        savings_total=sum(a.balance for a in accounts),
        day_change=change,
        day_change_pct=change / prior if prior > 0 else float('nan'),
        total_gain=value - cost,
        total_gain_pct=(value - cost) / cost if cost > 0 else float('nan'),
        monthly_interest=sum(a.monthly_interest for a in accounts),
        unpriced=tuple(t for t in holdings if t not in priced),
    )


def closes_at(closes: pd.DataFrame, tickers: Iterable[str], offset: int) -> dict[str, float]:
    """Each ticker's close at `offset` (-1 latest, -2 prior). Tickers without one are omitted."""
    result = {}
    for t in tickers:
        if t in closes.columns:
            s = closes[t].dropna()
            if len(s) >= -offset:
                result[t] = float(s.iloc[offset])
    return result


def trading_calendar(closes: pd.DataFrame, benchmark: str) -> pd.DatetimeIndex:
    """
    Sessions on which the benchmark traded (weekdays if it is unavailable).

    A mixed price frame has the union of every asset's dates: crypto adds weekends and
    foreign indices add US holidays. Annualizing those rows at 252/year understates
    volatility and shortens a "1-year" window, so statistics must use this calendar.
    """
    if benchmark in closes.columns and closes[benchmark].notna().any():
        return pd.DatetimeIndex(closes[benchmark].dropna().index)
    index = pd.DatetimeIndex(closes.index)
    return index[index.dayofweek < 5]


def portfolio_returns(
    closes: pd.DataFrame,
    weights: dict[str, float],
    calendar: pd.DatetimeIndex,
) -> pd.Series:
    """Daily returns at fixed weights, sampled on `calendar` so weekend moves land on Monday."""
    cols = [t for t in weights if t in closes.columns and closes[t].notna().any()]
    if not cols:
        return pd.Series(dtype=float)
    aligned = closes[cols].ffill().reindex(calendar)
    daily   = (aligned / aligned.shift(1) - 1).dropna(how='any')
    w       = pd.Series({t: weights[t] for t in cols})
    return daily.mul(w / w.sum(), axis=1).sum(axis=1)


def split_by_history(
    closes: pd.DataFrame,
    weights: dict[str, float],
    calendar: pd.DatetimeIndex,
    min_observations: int,
) -> tuple[dict[str, float], list[str]]:
    """
    Weights usable for risk, and the tickers listed too recently to include.

    Risk needs sessions every holding shares, so without this one new listing would hide it all.
    """
    cols    = [t for t in weights if t in closes.columns and closes[t].notna().any()]
    counts  = closes[cols].ffill().reindex(calendar).notna().sum()
    too_new = [t for t in cols if counts[t] <= min_observations]   # n returns need n + 1 closes
    return {t: w for t, w in weights.items() if t not in too_new}, too_new


def share_history(
    holdings: dict[str, Holding],
    transactions: Iterable[Transaction],
    calendar: pd.DatetimeIndex,
) -> pd.DataFrame:
    """
    Shares of each current holding owned at every session's close.

    Trades supply the timing. Counts are scaled so each ticker ends at the shares held now,
    which keeps this consistent with net worth even if the log and holdings have drifted.
    A holding without usable trades counts in full from its first purchase.
    """
    trades = sorted(transactions, key=lambda t: t.timestamp)
    owned: dict[str, pd.Series] = {}
    for ticker, h in holdings.items():
        log   = [t for t in trades if t.ticker == ticker]
        dates = pd.DatetimeIndex([t.timestamp[:10] for t in log])
        count = pd.Series([t.shares if t.action == 'buy' else -t.shares for t in log],
                          index=dates, dtype=float).cumsum()
        if count.empty or count.min() < -1e-6 or count.iloc[-1] <= 1e-9:
            count = pd.Series([1.0], index=pd.DatetimeIndex([h.start_date or calendar[0]]), dtype=float)
        count = count[~count.index.duplicated(keep='last')] * (h.shares / count.iloc[-1])
        owned[ticker] = count.reindex(calendar, method='ffill').fillna(0.0)
    return pd.DataFrame(owned, index=calendar)


def performance_series(
    closes: pd.DataFrame,
    holdings: dict[str, Holding],
    transactions: Iterable[Transaction],
    benchmark: str,
) -> Performance | None:
    """
    Time-weighted growth of the holdings you still own, each counted from its purchase.

    A day's return uses the shares held at the previous close, so buying more is never a gain.
    A purchase takes effect at that day's close, the price `--date` records.
    """
    held = {
        t: h for t, h in holdings.items()
        if h.shares > 0 and t in closes.columns and closes[t].notna().any()
    }
    if not held or benchmark not in closes.columns or closes[benchmark].notna().sum() < 2:
        return None
    calendar = trading_calendar(closes, benchmark)
    prices   = closes[list(held)].ffill().reindex(calendar)
    shares   = share_history(held, transactions, calendar).where(prices.notna(), 0.0)

    value   = (shares * prices).sum(axis=1)
    carried = (shares.shift(1) * prices).sum(axis=1)
    prior   = value.shift(1)
    returns = (carried / prior.where(prior > 0) - 1).fillna(0.0)

    start = value[value > 0].first_valid_index()
    if start is None:
        return None
    growth = 100 * (1 + returns[returns.index > start]).cumprod()
    if growth.empty:
        return None
    index = calendar[calendar.searchsorted(pd.Timestamp(str(start))):]
    return Performance(
        dates=[d.date().isoformat() for d in index],
        portfolio=[100.0, *(round(float(v), 6) for v in growth)],
        benchmark=[round(float(v), 4) for v in closes[benchmark].reindex(index)],
    )


def period_return(perf: Performance | None, sessions: int) -> float:
    """Portfolio return over the last `sessions`; nan unless something was owned throughout."""
    if perf is None or len(perf['portfolio']) <= sessions:
        return float('nan')
    return perf['portfolio'][-1] / perf['portfolio'][-(sessions + 1)] - 1


def ytd_return(perf: Performance | None, year: int) -> float:
    """Return since the prior year's final close; nan if nothing was owned then."""
    if perf is None or not perf['dates'][-1].startswith(str(year)):
        return float('nan')
    return period_return(perf, sum(d.startswith(str(year)) for d in perf['dates']))
