"""tests/test_prices.py — Pure history helpers in prices.py. No network."""

import numpy as np
import pandas as pd
import pytest

from vero.metrics import momentum_signal
from vero.morning_brief import MorningBrief
from vero.prices import _cached, history_dates, history_windows


def _series(n: int, end: str = '2025-06-30') -> pd.Series:
    return pd.Series(np.linspace(100, 200, n), index=pd.bdate_range(end=end, periods=n))


@pytest.mark.parametrize('window,returns', [('1W', 5), ('1M', 21), ('3M', 63), ('6M', 126), ('2Y', 504)])
def test_window_of_n_returns_has_n_plus_one_closes(window, returns):
    assert len(history_windows(_series(600), 2025)[window]) == returns + 1


def test_short_history_leaves_window_empty():
    windows = history_windows(_series(30), 2025)
    assert len(windows['1M']) == 22
    assert windows['3M'] == [] and windows['5Y'] == []


def test_ytd_starts_from_prior_year_close():
    s = pd.Series([90.0, 100.0, 110.0], index=pd.to_datetime(['2024-12-30', '2024-12-31', '2025-01-02']))
    assert history_windows(s, 2025)['YTD'] == [100.0, 110.0]


def test_ytd_empty_without_prior_year():
    s = pd.Series([100.0, 110.0], index=pd.to_datetime(['2025-01-02', '2025-01-03']))
    assert history_windows(s, 2025)['YTD'] == []


def test_dates_align_with_the_end_of_every_window():
    s = _series(600)
    dates, windows = history_dates(s), history_windows(s, 2025)
    assert dates[-1] == '2025-06-30'
    assert dates[-len(windows['1M'])] == s.index[-22].date().isoformat()


def test_dashboard_signal_matches_brief():
    """Both interfaces must classify the same prices the same way."""
    from vero import dashboard
    rng = np.random.default_rng(3)
    for _ in range(40):
        s = pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.012, 60)), index=pd.bdate_range('2025-01-02', periods=60))
        brief = MorningBrief(holdings={}, indices={})
        brief._prices = s.to_frame('X')
        assert dashboard.signal(history_windows(s, 2025)) == brief._watchlist_signal('X')
    assert momentum_signal(float('nan'), 0, 0, 0.01)[0] == 'NEUTRAL'


def test_downloads_are_cached_and_a_failure_is_left_out(tmp_path, capsys):
    calls = []

    def fetch(ticker):
        calls.append(ticker)
        if ticker == 'BAD':
            raise RuntimeError('offline')
        return {'sector': 'Tech'}

    path = tmp_path / 'cache.json'
    for _ in range(2):
        assert _cached(path, ['OK', 'BAD'], ('sector',), 'fetch info', fetch) == {'OK': {'sector': 'Tech'}}
    assert calls == ['OK', 'BAD', 'BAD']
    assert 'could not fetch info for BAD' in capsys.readouterr().err
