"""
config.py — Paths, defaults and the user's settings.

Later sources win: the defaults below, then config_local.py in a source checkout,
then ~/.portfolio/config.toml. VERO_DEFAULTS=1 skips both, so a demo never shows personal settings.
"""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

from vero.settings import SettingsError, read_settings

DATA_DIR:          Path = Path.home() / '.portfolio'
HOLDINGS_FILE:     Path = DATA_DIR / 'holdings.json'
TRANSACTIONS_FILE: Path = DATA_DIR / 'transactions.json'
SAVINGS_FILE:      Path = DATA_DIR / 'savings.json'
GOALS_FILE:        Path = DATA_DIR / 'goals.json'
SETTINGS_FILE:     Path = DATA_DIR / 'config.toml'

WATCHLIST: dict[str, str] = {}

# NAV is struck once daily after 4 PM ET — flagged with (*) in the brief.
MUTUAL_FUNDS: frozenset[str] = frozenset()

BENCHMARK: str = 'SPY'

RISK_FREE_RATE:        float = 0.045   # annual
TRANSACTION_COST:      float = 0.0     # fraction of the amount bought, e.g. 0.001
TRADING_DAYS_PER_YEAR: int   = 252

# Day of month savings accounts credit interest (1–28).
INTEREST_PAYMENT_DAY: int | None = None

# Opt-in: rewrite watchlist descriptions with Claude. Needs ANTHROPIC_API_KEY and `anthropic`.
AI_DESCRIPTIONS: bool = False

# Lookback windows in trading days.
BRIEF_WINDOW_1D: int = 1
BRIEF_WINDOW_1W: int = 5
BRIEF_WINDOW_1M: int = 21
BRIEF_WINDOW_2Y: int = 504
BRIEF_WINDOW_5Y: int = 1260

# Watchlist momentum signal: 1M returns within ±MOMENTUM_FLAT_BAND are NEUTRAL.
MOMENTUM_FLAT_BAND: float = 0.01

# Trading days of history needed before risk is shown.
RISK_MIN_OBSERVATIONS: int = 60

BRIEF_TIMEZONE: str = 'America/New_York'

# Prices are in each index's local currency.
GLOBAL_INDICES: dict[str, str] = {
    'S&P 500    (US)':        '^GSPC',
    'TSX        (Canada)':    '^GSPTSE',
    'Bolsa IPC  (Mexico)':    '^MXX',
    'Bovespa    (Brazil)':    '^BVSP',
    'FTSE 100   (UK)':        '^FTSE',
    'CAC 40     (France)':    '^FCHI',
    'DAX        (Germany)':   '^GDAXI',
    'Nikkei 225 (Japan)':     '^N225',
    'KOSPI      (Korea)':     '^KS11',
    'Shanghai   (China)':     '000001.SS',
    'Hang Seng  (Hong Kong)': '^HSI',
    'ASX 200    (Australia)': '^AXJO',
}

# Located by path, so it loads however Vero was started. An installed copy has no such file.
_PERSONAL = os.environ.get('VERO_DEFAULTS') != '1'
_LOCAL    = Path(__file__).resolve().parents[1] / 'config_local.py'
if _PERSONAL and _LOCAL.exists():
    globals().update({k: v for k, v in runpy.run_path(str(_LOCAL)).items() if k.isupper()})

try:
    globals().update(read_settings(SETTINGS_FILE) if _PERSONAL else {})
except SettingsError as exc:
    sys.exit(str(exc))
