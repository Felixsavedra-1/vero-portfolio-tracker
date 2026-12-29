from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from vero.config import TRADING_DAYS_PER_YEAR
from vero.portfolio_analyzer import (
    AnalysisResult,
    AssetMetrics,
    align_prices,
    compute_analysis,
    compute_asset_metrics,
    fetch_returns,
)
from vero.prices import PriceFetchError


@pytest.fixture(autouse=True)
def _mpl_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path))


def test_benchmark_can_also_be_held():
    returns = pd.DataFrame({'SPY': [0.01, -0.02, 0.03]})
    result = compute_analysis(returns, {'SPY': 1.0}, 'SPY', 0.0, rolling_window=None)
    assert result.portfolio.total_return == pytest.approx(result.benchmark.total_return)


# ── fetch_returns ────────────────────────────────────────────────────────────

def _prices(sessions: int, **listed: int) -> pd.DataFrame:
    """Closes for OLD, NEW and SPY; `NEW=18` lists NEW only for the last 18 sessions."""
    walk = np.exp(np.cumsum(np.random.default_rng(1).normal(0, 0.01, (sessions, 3)), axis=0)) * 100
    frame = pd.DataFrame(walk, columns=['OLD', 'NEW', 'SPY'], index=pd.bdate_range(end='2026-12-24', periods=sessions))
    for ticker, count in listed.items():
        frame.iloc[:-count, frame.columns.get_loc(ticker)] = np.nan
    return frame


def test_new_listing_does_not_shorten_the_analysis():
    with patch('vero.portfolio_analyzer.fetch_closes', return_value=_prices(700, NEW=18)):
        returns, weights, too_new = fetch_returns({'OLD': 0.4, 'NEW': 0.6}, 'SPY', None)
    assert len(returns) == 699
    assert weights == {'OLD': 1.0} and too_new == ['NEW']


def test_a_portfolio_bought_recently_is_still_analyzed():
    with patch('vero.portfolio_analyzer.fetch_closes', return_value=_prices(20)):
        returns, weights, too_new = fetch_returns({'OLD': 0.4, 'NEW': 0.6}, 'SPY', None)
    assert len(returns) == 19 and weights == {'OLD': 0.4, 'NEW': 0.6} and too_new == []


def test_no_prices_is_a_clear_error():
    with patch('vero.portfolio_analyzer.fetch_closes', return_value=pd.DataFrame()), \
         pytest.raises(PriceFetchError, match='No price history for OLD, SPY'):
        fetch_returns({'OLD': 1.0}, 'SPY', None)


# ── compute_asset_metrics: pure compute ───────────────────────────────────────

def test_asset_metrics_cagr_arithmetic_and_total():
    returns = pd.Series(
        [0.01, 0.00, -0.005],
        index=pd.to_datetime(['2024-01-02', '2024-01-03', '2024-01-04']),
    )
    m = compute_asset_metrics(returns, risk_free_rate=0.045)

    assert isinstance(m, AssetMetrics)
    expected_arith = np.mean([0.01, 0.00, -0.005]) * TRADING_DAYS_PER_YEAR
    expected_total = (1.01 * 1.0 * 0.995) - 1
    expected_years = 3 / TRADING_DAYS_PER_YEAR
    expected_cagr  = (1 + expected_total) ** (1 / expected_years) - 1

    assert m.annual_return_arithmetic == pytest.approx(expected_arith)
    assert m.total_return             == pytest.approx(expected_total)
    assert m.annual_return            == pytest.approx(expected_cagr)
    assert m.cumulative_returns.iloc[-1] == pytest.approx(1 + expected_total)


def test_asset_metrics_rejects_empty_input():
    with pytest.raises(ValueError, match="Insufficient return observations"):
        compute_asset_metrics(pd.Series(dtype=float), risk_free_rate=0.045)


# ── compute_analysis: end-to-end pure path ────────────────────────────────────

def _synthetic_returns() -> pd.DataFrame:
    """Three trading days of returns for a single-asset portfolio + benchmark."""
    return pd.DataFrame(
        {'AXP': [0.01, 0.00, -0.005], 'SPY': [0.002, 0.001, -0.001]},
        index=pd.to_datetime(['2024-01-02', '2024-01-03', '2024-01-04']),
    )


def _long_returns(n: int = 252, seed: int = 0) -> pd.DataFrame:
    """One year of synthetic daily returns — enough for reliable Sharpe/CAGR statistics."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range('2023-01-02', periods=n)
    return pd.DataFrame(
        {'AXP': rng.normal(0.0005, 0.012, n), 'SPY': rng.normal(0.0004, 0.009, n)},
        index=idx,
    )


def test_compute_analysis_returns_frozen_dataclass_with_expected_shape():
    result = compute_analysis(
        returns          = _synthetic_returns(),
        weights          = {'AXP': 1.0},
        benchmark        = 'SPY',
        risk_free_rate   = 0.045,
        transaction_cost = 0.0,
        rolling_window   = None,   # window > obs would be all-NaN; skip for the unit test
    )

    assert isinstance(result, AnalysisResult)
    assert result.benchmark_ticker == 'SPY'
    assert set(result.individual_assets) == {'AXP'}
    assert result.weights == {'AXP': 1.0}
    assert result.rolling is None

    expected_total = (1.01 * 1.0 * 0.995) - 1
    assert result.portfolio.total_return == pytest.approx(expected_total)


def test_sharpe_ci_is_finite_and_ordered_with_adequate_history():
    result = compute_analysis(
        returns          = _long_returns(),
        weights          = {'AXP': 1.0},
        benchmark        = 'SPY',
        risk_free_rate   = 0.045,
        transaction_cost = 0.0,
        rolling_window   = None,
    )
    lo, hi = result.portfolio.sharpe_ci
    assert np.isfinite(lo) and np.isfinite(hi), f"CI bounds must be finite, got ({lo}, {hi})"
    assert lo < hi, f"CI lower bound must be less than upper, got ({lo}, {hi})"
    assert np.isfinite(result.portfolio.annual_return), "CAGR must be finite with 1Y of data"


def test_compute_analysis_rejects_missing_columns():
    with pytest.raises(ValueError, match="missing columns"):
        compute_analysis(
            returns        = _synthetic_returns().drop(columns=['SPY']),
            weights        = {'AXP': 1.0},
            benchmark      = 'SPY',
            risk_free_rate = 0.045,
            rolling_window = None,
        )


def test_compute_analysis_rejects_empty_returns():
    with pytest.raises(ValueError, match="Not enough shared price history"):
        compute_analysis(
            returns        = pd.DataFrame(columns=['AXP', 'SPY']),
            weights        = {'AXP': 1.0},
            benchmark      = 'SPY',
            risk_free_rate = 0.045,
            rolling_window = None,
        )


def test_transaction_cost_haircuts_only_inception_return():
    """A 1% entry cost should reduce only the first day's return."""
    base = compute_analysis(
        returns=_synthetic_returns(), weights={'AXP': 1.0},
        benchmark='SPY', risk_free_rate=0.045,
        transaction_cost=0.0, rolling_window=None,
    )
    haircut = compute_analysis(
        returns=_synthetic_returns(), weights={'AXP': 1.0},
        benchmark='SPY', risk_free_rate=0.045,
        transaction_cost=0.01, rolling_window=None,
    )
    assert haircut.portfolio.total_return < base.portfolio.total_return
    # Benchmark is unaffected
    assert haircut.benchmark.total_return == pytest.approx(base.benchmark.total_return)


def test_individual_asset_metrics_match_standalone_compute():
    returns = _synthetic_returns()
    result  = compute_analysis(
        returns=returns, weights={'AXP': 1.0}, benchmark='SPY',
        risk_free_rate=0.045, rolling_window=None,
    )
    standalone = compute_asset_metrics(returns['AXP'], risk_free_rate=0.045)
    assert result.individual_assets['AXP'].sharpe_ratio == pytest.approx(standalone.sharpe_ratio)
    assert result.individual_assets['AXP'].annual_volatility == pytest.approx(standalone.annual_volatility)


def test_alignment_keeps_only_trading_days_and_rolls_weekend_moves_forward():
    prices = pd.DataFrame(
        {'SPY': [100.0, np.nan, np.nan, 101.0], 'BTC-USD': [100.0, 110.0, 120.0, 130.0]},
        index=pd.date_range('2025-01-03', periods=4),   # Fri to Mon
    )
    aligned = align_prices(prices, 'SPY')
    assert list(aligned.index.dayofweek) == [4, 0]
    assert aligned['BTC-USD'].pct_change().iloc[-1] == pytest.approx(0.30)
