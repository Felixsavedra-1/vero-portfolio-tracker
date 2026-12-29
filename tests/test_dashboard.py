"""tests/test_dashboard.py — Unit tests for dashboard.py. Disk-isolated via tmp_path."""

import json
from datetime import date
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from vero import dashboard
from vero.ledger import Holding, SavingsAccount, Transaction


def test_build_html_escapes_script_breakout(tmp_path):
    """A value containing '</script>' must not terminate the data <script> tag."""
    out = tmp_path / 'dashboard.html'
    payload = {'holdings': [{'label': 'Evil</script><img src=x onerror=alert(1)>'}]}

    with patch.object(dashboard, 'OUT_FILE', out):
        dashboard.build_html(payload)

    written = out.read_text()
    assert '</script><img' not in written
    assert '\\u003c/script>' in written


# ── holding_row ─────────────────────────────────────────────────────────

class TestHoldingRow:
    def test_price_present(self):
        holdings = {'AAPL': Holding(ticker='AAPL', shares=2.0, cost=200.0,
                                     first_purchase='2023-01-01', label='Apple')}
        prices      = {'AAPL': 150.0}
        prev_prices = {'AAPL': 148.0}
        history     = {'AAPL': {'1M': [140.0, 145.0, 150.0]}}

        row = dashboard.holding_row(holdings['AAPL'], prices['AAPL'], prev_prices['AAPL'], history['AAPL']['1M'])

        assert row['price'] == pytest.approx(150.0)
        assert row['value'] == pytest.approx(300.0)
        assert row['gain_dollar'] == pytest.approx(100.0)
        assert row['gain_pct'] == pytest.approx(50.0)
        assert row['day_change_dollar'] == pytest.approx(4.0)
        assert row['day_change_pct'] == pytest.approx(round((150.0 - 148.0) / 148.0 * 100, 2))
        assert row['history_1m'] == [140.0, 145.0, 150.0]

    def test_price_missing(self):
        holdings = {'XXX': Holding(ticker='XXX', shares=1.0, cost=50.0,
                                    first_purchase='2023-01-01', label='Unknown')}
        history = {'XXX': {'1M': [1.0, 2.0, 3.0]}}

        row = dashboard.holding_row(holdings['XXX'], None, None, history['XXX']['1M'])

        assert row['price'] is None
        assert row['value'] is None
        assert row['gain_pct'] is None
        assert row['gain_dollar'] is None
        assert row['day_change_dollar'] is None
        assert row['day_change_pct'] is None
        assert row['history_1m'] == [1.0, 2.0, 3.0]


# ── savings_row ──────────────────────────────────────────────────────────

class TestSavingsRow:
    def _account(self) -> SavingsAccount:
        return SavingsAccount(name='Test', balance=10_000.0, apy=0.04, bank='Bank')

    def test_with_interest_payment_day(self):
        with patch.object(dashboard, 'INTEREST_PAYMENT_DAY', 15):
            row = dashboard.savings_row(self._account(), date(2025, 3, 20))

        assert row['accrued'] == pytest.approx(5.4795, abs=1e-3)
        assert row['projected_payment'] == pytest.approx(33.9726, abs=1e-3)
        assert row['daily_earn'] == pytest.approx(1.0959, abs=1e-3)
        assert row['days_until_payment'] == 26

    def test_without_interest_payment_day(self):
        with patch.object(dashboard, 'INTEREST_PAYMENT_DAY', None):
            row = dashboard.savings_row(self._account(), date(2025, 3, 20))

        assert row['accrued'] is None
        assert row['projected_payment'] is None
        assert row['daily_earn'] is None
        assert row['days_until_payment'] is None


# ── signal ──────────────────────────────────────────────────────────────

class TestSignal:
    def test_derives_1d_from_last_two_1w_closes(self):
        history = {
            '1W': [100.0, 105.0, 110.0],
            '1M': [90.0, 95.0, 100.0, 105.0, 110.0],
        }
        assert dashboard.signal(history) == ('BULLISH', 'strong momentum')

    def test_insufficient_history_is_neutral(self):
        assert dashboard.signal({}) == ('NEUTRAL', 'insufficient data')


SOLD = Transaction(id='x', timestamp='2024-01-02T12:00:00', action='buy', ticker='OLD', shares=1.0,
                   dollars=1.0, price=1.0, realized_pnl=None, notes='')


# ── build_payload ────────────────────────────────────────────────────────────────

class TestBuildPayload:
    @pytest.fixture
    def payload(self):
        index    = pd.bdate_range(end=pd.Timestamp.now().normalize(), periods=320)
        rng      = np.random.default_rng(1)
        closes   = pd.DataFrame({t: 100 * np.cumprod(1 + rng.normal(0, 0.01, 320)) for t in ('AXP', 'SPY')}, index=index)
        holdings = {t: Holding(ticker=t, shares=2.0, cost=150.0, first_purchase='2023-01-01', label=t) for t in ('AXP', 'GONE')}
        savings  = [SavingsAccount(name='S', balance=500.0, apy=0.04)]
        with patch.multiple(dashboard, load_holdings=lambda _: holdings, load_savings=lambda _: savings,
                            load_goals=lambda _: {}, load_transactions=lambda _: [SOLD], WATCHLIST={}, BENCHMARK='SPY'), \
             patch.object(dashboard, 'fetch_closes', side_effect=AssertionError('must reuse closes')):
            yield dashboard.build_payload(closes=closes), closes

    def test_totals_exclude_and_name_unpriced(self, payload):
        data, closes = payload
        value = closes['AXP'].iloc[-1] * 2
        assert data['totals']['portfolio_value'] == pytest.approx(value, abs=0.01)
        assert data['totals']['net_worth'] == pytest.approx(value + 500, abs=0.01)
        assert data['totals']['total_gain'] == pytest.approx(value - 150, abs=0.01)
        assert data['totals']['unpriced'] == ['GONE']

    def test_performance_and_risk_present(self, payload):
        data, closes = payload
        assert len(data['performance']['dates']) == len(closes)
        assert data['not_counted'] == ['OLD']
        assert data['risk']['ci_low'] < data['risk']['sharpe'] < data['risk']['ci_high']

    def test_page_is_strict_json_and_works_offline(self, payload, tmp_path):
        out = dashboard.build_html(payload[0], tmp_path / 'd.html')
        assert (tmp_path / 'three.min.js').exists()
        assert 'https://cdn' not in out.read_text()
        json.dumps(payload[0], allow_nan=False)

    def test_empty_prices_still_build(self):
        with patch.multiple(dashboard, load_holdings=lambda _: {}, load_savings=lambda _: [],
                            load_goals=lambda _: {}, load_transactions=lambda _: [SOLD], WATCHLIST={}):
            data = dashboard.build_payload(closes=pd.DataFrame())
        assert data['performance'] is None and data['risk'] is None

    def test_period_totals_match_the_brief(self, payload):
        """The chart's 1M window and the brief's 1M total are the same number."""
        from vero.metrics import period_return
        perf = payload[0]['performance']
        assert perf['portfolio'][-1] / perf['portfolio'][len(perf['dates']) - 22] - 1 == period_return(perf, 21)
