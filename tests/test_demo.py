"""tests/test_demo.py — The demo needs no network and never touches the user's files."""

from datetime import date
from unittest.mock import patch

import pytest

from vero import demo


def test_demo_runs_offline_without_user_files(capsys, tmp_path):
    forbidden = AssertionError('the demo must not do this')
    with patch('vero.prices.yf.download', side_effect=forbidden), patch('vero.prices.yf.Ticker', side_effect=forbidden), \
         patch('vero.ledger._load_json', side_effect=forbidden), patch('vero.ledger._atomic_write_all', side_effect=forbidden), \
         patch('vero.demo.tempfile.mkdtemp', return_value=str(tmp_path)):
        demo.main(open_browser=False)
    out = capsys.readouterr().out
    assert 'Net worth' in out and 'Demo data' in out and 'Risk' in out
    assert '"demo":true' in (tmp_path / 'demo.html').read_text(encoding='utf-8')


def test_costs_match_the_demo_prices():
    closes = demo.demo_closes(date(2031, 6, 2))
    for ticker, h in demo.demo_holdings(closes).items():
        assert h.avg_cost_per_share == pytest.approx(closes[ticker].loc[h.start_date], abs=0.01)


def test_no_price_exists_before_a_stock_was_listed():
    closes = demo.demo_closes(date(2026, 12, 28))
    held   = demo.demo_holdings(closes)
    for ticker, listed in demo.LISTED.items():
        assert closes[ticker].first_valid_index().date().isoformat() == listed
        assert held[ticker].first_purchase >= listed
