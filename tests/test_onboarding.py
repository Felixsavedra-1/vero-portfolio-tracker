"""tests/test_onboarding.py — CSV import and guided setup, offline and in a temporary folder."""

import argparse
import json
from unittest.mock import patch

import pytest

from vero import onboarding
from vero.onboarding import TEMPLATE, cmd_import, cmd_init, parse_csv
from vero.prices import PriceFetchError, fetch_us_label
from vero.settings import read_settings

HEADER = 'ticker,shares,cost,date,notes\n'


@pytest.fixture
def home(tmp_path):
    files = {name: tmp_path / file for name, file in (
        ('HOLDINGS_FILE', 'holdings.json'), ('TRANSACTIONS_FILE', 'transactions.json'),
        ('SAVINGS_FILE', 'savings.json'), ('GOALS_FILE', 'goals.json'), ('SETTINGS_FILE', 'config.toml'))}
    with patch.multiple(onboarding, **files, WATCHLIST={}, fetch_us_label=lambda t: (f'{t} Inc.', True)):
        yield tmp_path


def _load(home, name):
    return json.loads((home / name).read_text())


def _answers(*lines):
    """A prompt that replays answers, then behaves like Ctrl-D."""
    queue = iter(lines)

    def prompt(_question):
        try:
            return next(queue)
        except StopIteration:
            raise EOFError from None
    return prompt


class TestParseCsv:
    def test_template_is_valid(self):
        trades, problems = parse_csv(TEMPLATE)
        assert not problems and [t.ticker for t in trades] == ['AAPL', 'VOO']

    def test_spreadsheet_formatting(self):
        trades, problems = parse_csv('\ufeffDate, Ticker, Cost, Shares\n2024-01-15, brk-b, "$1,500.50", "1,000"\n,,,\n')
        assert not problems
        t = trades[0]
        assert (t.ticker, t.shares, t.dollars, t.timestamp[:10], t.action) == ('BRK-B', 1000, 1500.5, '2024-01-15', 'buy')

    def test_reports_every_problem_by_line(self):
        _, problems = parse_csv(HEADER + 'AAPL,ten,1,2024-01-01,\nVOO,1,-5,01/02/2024,\n,1,1,2099-01-01,\nX,nan,1,2024-01-01,\n')
        text = '\n'.join(problems)
        for expected in ("line 2: shares 'ten'", 'line 3: cost cannot', "line 3: date '01/02/2024'",
                         'line 4: ticker is empty', 'line 4: date 2099-01-01 is in the future', 'line 5: shares'):
            assert expected in text

    def test_unquoted_thousands_are_caught(self):
        assert 'too many columns' in parse_csv(HEADER + 'AAPL,1,1,500,2024-01-01,\n')[1][0]

    @pytest.mark.parametrize('text, expected', [('', 'missing columns'), ('ticker,shares,date\n', 'column cost'), (HEADER, 'no rows')])
    def test_unusable_files(self, text, expected):
        assert expected in parse_csv(text)[1][0]


class TestImport:
    def _run(self, home, body, answer='y', dry_run=False):
        file = home / 'in.csv'
        file.write_text(HEADER + body)
        cmd_import(argparse.Namespace(file=str(file), dry_run=dry_run, template=False), prompt=_answers(answer))

    def test_lots_merge_into_one_holding(self, home):
        self._run(home, 'AAPL,2,300,2024-03-01,later\nAAPL,1,100,2024-01-15,\n')
        h = _load(home, 'holdings.json')['AAPL']
        assert (h['shares'], h['cost'], h['first_purchase'][:10], h['label']) == (3, 400, '2024-01-15', 'AAPL Inc.')
        assert [t['dollars'] for t in _load(home, 'transactions.json')] == [300, 100]

    @pytest.mark.parametrize('kwargs', [{'answer': 'n'}, {'dry_run': True}])
    def test_saves_nothing_without_confirmation(self, home, kwargs):
        self._run(home, 'AAPL,2,300,2024-03-01,\n', **kwargs)
        assert not (home / 'holdings.json').exists()

    def test_one_bad_row_saves_nothing(self, home):
        with pytest.raises(SystemExit, match='line 3'):
            self._run(home, 'AAPL,2,300,2024-03-01,\nVOO,0,300,2024-03-01,\n')
        assert not (home / 'holdings.json').exists()

    def test_second_import_warns_about_duplicates(self, home, capsys):
        self._run(home, 'AAPL,2,300,2024-03-01,\n')
        assert 'duplicates' not in capsys.readouterr().out
        self._run(home, 'AAPL,2,300,2024-03-01,\n', answer='n')
        assert 'duplicates, already recorded or repeated: AAPL 2024-03-01' in capsys.readouterr().out

    def test_foreign_currency_saves_nothing(self, home):
        with patch('vero.onboarding.fetch_us_label', fetch_us_label), \
             patch('vero.prices.fetch_profile', return_value=('Vodafone', 'GBp')), \
             pytest.raises(SystemExit, match='VOD.L is priced in GBp'):
            self._run(home, 'VOD.L,2,300,2024-03-01,\n')
        assert not (home / 'holdings.json').exists()

    def test_missing_file(self, home):
        with pytest.raises(SystemExit, match='Could not read'):
            cmd_import(argparse.Namespace(file=str(home / 'nope.csv'), dry_run=False, template=False))


class TestInit:
    FULL = ('aapl', 'ten', '10', '1500', '2024-01-15', '',      # one holding, with a typo corrected
            'Emergency', '5000', '4%', '',                      # savings
            'JPM', '',                                          # watchlist
            '100000', '')                                       # portfolio goal, no savings goal

    def test_saves_everything_after_confirmation(self, home):
        cmd_init(argparse.Namespace(), prompt=_answers(*self.FULL, 'y'))
        assert _load(home, 'holdings.json')['AAPL']['shares'] == 10
        assert _load(home, 'savings.json') == [{'name': 'Emergency', 'balance': 5000, 'apy': 0.04, 'bank': ''}]
        assert _load(home, 'goals.json') == {'__portfolio__': 100000}
        assert read_settings(home / 'config.toml') == {'WATCHLIST': {'JPM': 'JPM Inc.'}}

    def test_cancel_or_interrupt_saves_nothing(self, home):
        cmd_init(argparse.Namespace(), prompt=_answers(*self.FULL, 'n'))
        with pytest.raises(EOFError):
            cmd_init(argparse.Namespace(), prompt=_answers(*self.FULL[:5]))
        assert not list(home.iterdir())

    def test_second_run_adds_to_existing_data(self, home, capsys):
        cmd_init(argparse.Namespace(), prompt=_answers(*self.FULL, 'y'))
        cmd_init(argparse.Namespace(), prompt=_answers(
            'AAPL', '5', '1000', '', '', 'Emergency', '', '', '20000', 'y'))   # portfolio goal is not asked again
        assert _load(home, 'holdings.json')['AAPL']['shares'] == 15
        assert len(_load(home, 'transactions.json')) == 2
        assert _load(home, 'savings.json')[0]['balance'] == 5000
        assert _load(home, 'goals.json') == {'__portfolio__': 100000, '__savings__': 20000}
        assert 'already exists' in capsys.readouterr().out

    def test_foreign_ticker_is_asked_again(self, home, capsys):
        def lookup(ticker):
            if ticker == 'VOD.L':
                raise PriceFetchError('VOD.L is priced in GBp.')
            return ticker, True
        with patch('vero.onboarding.fetch_us_label', lookup):
            cmd_init(argparse.Namespace(), prompt=_answers('VOD.L', '', '', '', '', ''))
        assert 'priced in GBp' in capsys.readouterr().out
