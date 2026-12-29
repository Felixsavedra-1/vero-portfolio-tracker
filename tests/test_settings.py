"""tests/test_settings.py — config.toml validation and watchlist edits."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from vero.settings import SettingsError, read_settings, write_watchlist


@pytest.fixture
def path(tmp_path):
    return tmp_path / 'config.toml'


def test_missing_file_changes_nothing(path):
    assert read_settings(path) == {}


def test_reads_every_setting(path):
    path.write_text('benchmark = "voo"\nrisk_free_rate = 0.04\ntimezone = "Europe/Paris"\n'
                    'interest_payment_day = 5\nmutual_funds = ["swppx"]\nai_descriptions = true\n'
                    '[watchlist]\nJPM = "JPMorgan"\n"BRK-B" = "Berkshire"\n')
    assert read_settings(path) == {
        'BENCHMARK': 'VOO', 'RISK_FREE_RATE': 0.04, 'BRIEF_TIMEZONE': 'Europe/Paris',
        'INTEREST_PAYMENT_DAY': 5, 'MUTUAL_FUNDS': frozenset({'SWPPX'}), 'AI_DESCRIPTIONS': True,
        'WATCHLIST': {'JPM': 'JPMorgan', 'BRK-B': 'Berkshire'},
    }


@pytest.mark.parametrize('line, expected', [
    ('risk_free_rate = 4.5', "'risk_free_rate'.*0.045"),
    ('timezone = "Mars"', "'timezone'"),
    ('interest_payment_day = 31', "'interest_payment_day'.*28"),
    ('benchmrk = "SPY"', "Unknown setting 'benchmrk'"),
    ('benchmark = ', 'Could not read'),
    ('[watchlist]\nJPM = "x"\nbenchmark = "VOO"', 'above \\[watchlist\\]'),
])
def test_bad_settings_name_the_problem(path, line, expected):
    path.write_text(line)
    with pytest.raises(SettingsError, match=expected):
        read_settings(path)


def test_watchlist_edit_keeps_everything_else(path):
    path.write_text('# mine\nbenchmark = "VOO"  # index\n\n[watchlist]\nOLD = "Old"\n')
    write_watchlist(path, {'JPM': 'J.P. "Morgan" \\ Co', '^GSPC': 'Índice'})
    assert '# mine\nbenchmark = "VOO"  # index' in path.read_text(encoding='utf-8')
    assert read_settings(path) == {'BENCHMARK': 'VOO', 'WATCHLIST': {'JPM': 'J.P. "Morgan" \\ Co', '^GSPC': 'Índice'}}
    write_watchlist(path, {})
    assert read_settings(path) == {'BENCHMARK': 'VOO', 'WATCHLIST': {}}


def test_unusual_layout_is_refused_not_damaged(path):
    original = 'watchlist = { JPM = "JPMorgan" }\n'
    path.write_text(original)
    with pytest.raises(SettingsError, match='by hand'):
        write_watchlist(path, {'AXP': 'Amex'})
    assert path.read_text() == original
    assert [p.name for p in path.parent.iterdir()] == ['config.toml']


def test_settings_order_defaults_then_local_then_toml(tmp_path):
    """Runs a copy of config.py in a fresh interpreter with its own home folder."""
    source = Path(__file__).parents[1] / 'vero'
    (tmp_path / 'vero').mkdir()
    for name in ('__init__.py', 'config.py', 'settings.py'):
        shutil.copy(source / name, tmp_path / 'vero' / name)
    (tmp_path / 'config_local.py').write_text("BENCHMARK = 'LOCAL'\nRISK_FREE_RATE = 0.01\n")
    (tmp_path / '.portfolio').mkdir()
    (tmp_path / '.portfolio' / 'config.toml').write_text('benchmark = "TOML"\n')
    out = subprocess.run(
        [sys.executable, '-c', 'from vero import config as c; print(c.BENCHMARK, c.RISK_FREE_RATE, c.BRIEF_TIMEZONE)'],
        cwd=tmp_path, env={**os.environ, 'HOME': str(tmp_path), 'USERPROFILE': str(tmp_path)},
        capture_output=True, text=True, check=True).stdout
    assert out.split() == ['TOML', '0.01', 'America/New_York']
