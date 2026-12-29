"""
tests/test_metrics.py — Unit tests for metrics.py.

All tests are network-free and use synthetic data.
"""

import numpy as np
import pandas as pd
import pytest

from vero.ledger import Holding, SavingsAccount, Transaction
from vero.metrics import (
    cost_basis_weights,
    max_drawdown,
    momentum_signal,
    overview,
    performance_series,
    period_return,
    portfolio_returns,
    share_history,
    sharpe_ci,
    trading_calendar,
    ytd_return,
)


# ── Fixtures ────────────────────────────────────────────────────────────────────

def _holdings() -> dict[str, Holding]:
    return {
        'AXP': Holding(ticker='AXP', shares=3.0,   cost=300.0,
                       first_purchase='2023-01-03T09:30:00', label='American Express'),
        'IAU': Holding(ticker='IAU', shares=5.0,   cost=100.0,
                       first_purchase='2023-06-01T10:00:00', label='Gold (iShares)'),
        'BTC': Holding(ticker='BTC', shares=0.002, cost=100.0,
                       first_purchase='2024-01-01T00:00:00', label='Bitcoin'),
    }


# ── Weight helpers ──────────────────────────────────────────────────────────────

class TestCostBasisWeights:
    def test_sum_to_one(self):
        w = cost_basis_weights(_holdings())
        assert sum(w.values()) == pytest.approx(1.0)

    def test_correct_proportions(self):
        # AXP=$300, IAU=$100, BTC=$100 → 0.60, 0.20, 0.20
        w = cost_basis_weights(_holdings())
        assert w['AXP'] == pytest.approx(0.60)
        assert w['IAU'] == pytest.approx(0.20)
        assert w['BTC'] == pytest.approx(0.20)

    def test_single_holding_is_one(self):
        h = {'X': Holding('X', 1.0, 500.0, '2026-01-01', 'X')}
        assert cost_basis_weights(h)['X'] == pytest.approx(1.0)

    def test_zero_cost_returns_empty(self):
        h = {'X': Holding('X', 0.0, 0.0, '2026-01-01', 'X')}
        assert cost_basis_weights(h) == {}


# ── momentum_signal ─────────────────────────────────────────────────────────────

class TestMomentumSignal:
    FLAT_BAND = 0.01

    def test_nan_input_returns_neutral(self):
        signal, reason = momentum_signal(float('nan'), 0.01, 0.02, self.FLAT_BAND)
        assert signal == 'NEUTRAL'
        assert reason == 'insufficient data'

    def test_bearish_downtrend(self):
        signal, reason = momentum_signal(-0.01, -0.01, -0.05, self.FLAT_BAND)
        assert signal == 'BEARISH'
        assert reason == 'downtrend'

    def test_bearish_bounce(self):
        signal, reason = momentum_signal(0.01, -0.01, -0.05, self.FLAT_BAND)
        assert signal == 'BEARISH'
        assert reason == 'bounce in downtrend'

    def test_bullish_strong_momentum(self):
        signal, reason = momentum_signal(0.01, 0.01, 0.05, self.FLAT_BAND)
        assert signal == 'BULLISH'
        assert reason == 'strong momentum'

    def test_bullish_dip(self):
        signal, reason = momentum_signal(-0.01, 0.01, 0.05, self.FLAT_BAND)
        assert signal == 'BULLISH'
        assert reason == 'dip in uptrend'

    def test_flat_band_upper_edge_is_neutral(self):
        # r1m exactly at the flat band boundary does not count as bullish.
        signal, _ = momentum_signal(0.0, 0.0, self.FLAT_BAND, self.FLAT_BAND)
        assert signal == 'NEUTRAL'

    def test_flat_band_lower_edge_is_neutral(self):
        signal, _ = momentum_signal(0.0, 0.0, -self.FLAT_BAND, self.FLAT_BAND)
        assert signal == 'NEUTRAL'


# ── sharpe_ci ────────────────────────────────────────────────────────────────────

class TestSharpeCI:
    def test_too_few_observations_returns_nan(self):
        low, high = sharpe_ci(pd.Series([0.01]), sharpe=1.0)
        assert np.isnan(low)
        assert np.isnan(high)

    def test_non_finite_sharpe_returns_nan(self):
        low, high = sharpe_ci(pd.Series([0.01, 0.02]), sharpe=float('nan'))
        assert np.isnan(low)
        assert np.isnan(high)

    def test_known_bounds_lo_2002(self):
        # T = 252/252 = 1 year, sharpe = 1.0 → SE = sqrt(1.5) ≈ 1.224745,
        # z_0.975 ≈ 1.959964, so CI ≈ (-1.400, 3.400).
        returns    = pd.Series(np.zeros(252))
        low, high  = sharpe_ci(returns, sharpe=1.0)
        assert low  == pytest.approx(-1.4004558, abs=1e-5)
        assert high == pytest.approx(3.4004558, abs=1e-5)


# ── max_drawdown ─────────────────────────────────────────────────────────────────

class TestMaxDrawdown:
    def test_empty_series_returns_nan(self):
        assert np.isnan(max_drawdown(pd.Series(dtype=float)))

    def test_monotonic_increase_has_zero_drawdown(self):
        cumulative = pd.Series([1.0, 1.1, 1.2, 1.3])
        assert max_drawdown(cumulative) == pytest.approx(0.0)

    def test_known_peak_to_trough(self):
        # Peaks at 1.5, troughs at 0.75 → drawdown = (0.75 - 1.5) / 1.5 = -0.5.
        cumulative = pd.Series([1.0, 1.5, 1.0, 0.75, 1.2])
        assert max_drawdown(cumulative) == pytest.approx(-0.5)


# ── Calendar-aware portfolio series ──────────────────────────────────────────────

def _mixed_closes(days: int = 730) -> pd.DataFrame:
    """AXP and SPY trade on weekdays; BTC trades every day."""
    index   = pd.date_range('2024-01-01', periods=days)
    rng     = np.random.default_rng(7)
    weekday = index.dayofweek < 5
    frame   = pd.DataFrame({
        t: 100 * np.cumprod(1 + rng.normal(0.0004, 0.015, days)) for t in ('AXP', 'SPY', 'BTC-USD')
    }, index=index)
    frame.loc[~weekday, ['AXP', 'SPY']] = np.nan
    return frame


def _held(**shares: float) -> dict[str, Holding]:
    return {
        t: Holding(ticker=t, shares=n, cost=100.0, first_purchase='2024-01-01', label=t)
        for t, n in shares.items()
    }


class TestPortfolioReturns:
    WEIGHTS = {'AXP': 0.5, 'BTC-USD': 0.5}

    def test_crypto_does_not_add_weekend_sessions(self):
        closes  = _mixed_closes()
        returns = portfolio_returns(closes, self.WEIGHTS, trading_calendar(closes, 'SPY'))
        assert (returns.index.dayofweek < 5).all()
        span = returns.index[-1] - returns.index[-252]
        assert 345 <= span.days <= 356   # 252 weekdays, not 252 calendar days

    def test_weekend_move_lands_on_monday(self):
        closes = pd.DataFrame(
            {'SPY': [1.0, np.nan, np.nan, 1.0], 'BTC-USD': [100.0, 105.0, 110.0, 120.0]},
            index=pd.date_range('2025-01-03', periods=4),   # Fri to Mon
        )
        returns = portfolio_returns(closes, {'BTC-USD': 1.0}, trading_calendar(closes, 'SPY'))
        assert returns.tolist() == pytest.approx([0.20])

    def test_calendar_falls_back_to_weekdays(self):
        closes = _mixed_closes(14).drop(columns='SPY')
        assert (trading_calendar(closes, 'SPY').dayofweek < 5).all()

    def test_ticker_without_data_does_not_erase_the_series(self):
        closes = _mixed_closes(60).assign(BAD=np.nan)
        assert len(portfolio_returns(closes, {'AXP': 0.5, 'BAD': 0.5}, trading_calendar(closes, 'SPY'))) > 30


def _trade(ticker: str, day: str, shares: float, action: str = 'buy') -> Transaction:
    return Transaction(id=f'{ticker}{day}', timestamp=f'{day}T12:00:00', action=action, ticker=ticker,
                       shares=shares, dollars=0.0, price=0.0, realized_pnl=None, notes='')


def _week(**prices: list[float]) -> pd.DataFrame:
    n = len(next(iter(prices.values())))
    return pd.DataFrame({'SPY': [100.0] * n, **prices}, index=pd.bdate_range('2025-01-06', periods=n))


class TestShareHistory:
    CALENDAR = pd.bdate_range('2025-01-06', periods=5)

    def _shares(self, held: float, *trades: Transaction) -> list[float]:
        return share_history(_held(AXP=held), trades, self.CALENDAR)['AXP'].tolist()

    def test_out_of_order_log(self):
        trades = _trade('AXP', '2025-01-08', 2), _trade('AXP', '2025-01-07', 1)
        assert self._shares(3, *trades) == [0, 1, 3, 3, 3]

    def test_partial_sell(self):
        trades = _trade('AXP', '2025-01-06', 4), _trade('AXP', '2025-01-08', 1, 'sell')
        assert self._shares(3, *trades) == [4, 4, 3, 3, 3]

    def test_mismatched_log_is_scaled_to_current_shares(self):
        trades = _trade('AXP', '2025-01-06', 1), _trade('AXP', '2025-01-08', 1)
        assert self._shares(1, *trades) == [0.5, 0.5, 1, 1, 1]

    @pytest.mark.parametrize('trades', [
        (), (_trade('IAU', '2025-01-09', 1),), (_trade('AXP', '2025-01-09', 1, 'sell'),)])
    def test_unusable_log_falls_back_to_first_purchase(self, trades):
        assert self._shares(2, *trades) == [2] * 5   # first_purchase is 2024-01-01

    def test_weekend_trade_counts_from_next_session(self):
        assert self._shares(1, _trade('AXP', '2025-01-04', 1)) == [1] * 5


class TestPerformanceSeries:
    def test_deposit_is_not_a_gain(self):
        perf = performance_series(
            _week(AXP=[10.0] * 5), _held(AXP=100),
            [_trade('AXP', '2025-01-06', 1), _trade('AXP', '2025-01-08', 99)], 'SPY')
        assert perf['portfolio'] == pytest.approx([100.0] * 5)

    def test_holding_counts_only_after_purchase(self):
        """NEW doubles before it is bought; only its later 10% gain is ours."""
        closes = _week(AXP=[10.0, 10.0, 10.0, 10.0], NEW=[5.0, 10.0, 10.0, 11.0])
        perf = performance_series(
            closes, _held(AXP=1, NEW=1), [_trade('AXP', '2025-01-06', 1), _trade('NEW', '2025-01-08', 1)], 'SPY')
        assert perf['portfolio'] == pytest.approx([100, 100, 100, 105])

    def test_starts_at_first_purchase(self):
        perf = performance_series(_week(AXP=[1.0, 2.0, 3.0]), _held(AXP=1), [_trade('AXP', '2025-01-07', 1)], 'SPY')
        assert perf['dates'] == ['2025-01-07', '2025-01-08']
        assert perf['portfolio'] == pytest.approx([100, 150])

    def test_none_without_benchmark_or_second_session(self):
        assert performance_series(_week(AXP=[1.0, 2.0]).drop(columns='SPY'), _held(AXP=1), [], 'SPY') is None
        assert performance_series(_week(AXP=[1.0, 2.0]), _held(AXP=1), [_trade('AXP', '2025-01-07', 1)], 'SPY') is None


class TestPeriodReturns:
    PERF = {'dates': ['2024-12-30', '2024-12-31', '2025-01-02'], 'portfolio': [100.0, 110.0, 121.0],
            'benchmark': [1.0, 1.0, 1.0]}

    def test_nan_before_ownership(self):
        assert period_return(self.PERF, 2) == pytest.approx(0.21)
        assert np.isnan(period_return(self.PERF, 3))
        assert np.isnan(period_return(None, 1))

    def test_ytd_needs_a_prior_year_close(self):
        assert ytd_return(self.PERF, 2025) == pytest.approx(0.10)
        assert np.isnan(ytd_return({k: v[2:] for k, v in self.PERF.items()}, 2025))
        assert np.isnan(ytd_return(self.PERF, 2026))


class TestOverview:
    def test_day_change_and_net_worth(self):
        savings = [SavingsAccount(name='S', balance=1200.0, apy=0.05)]
        o = overview(_held(AXP=2), {'AXP': 110.0}, {'AXP': 100.0}, savings)
        assert o.net_worth == pytest.approx(1420.0)
        assert o.day_change == pytest.approx(20.0)
        assert o.day_change_pct == pytest.approx(0.10)
        assert o.monthly_interest == pytest.approx(5.0)

    def test_unpriced_cost_is_left_out_of_gain(self):
        o = overview(_held(AXP=2, IAU=1), {'AXP': 60.0}, {})
        assert o.total_gain == pytest.approx(20.0)
        assert o.total_gain_pct == pytest.approx(0.20)
        assert o.unpriced == ('IAU',)
