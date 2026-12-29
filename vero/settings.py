"""settings.py — Read and validate ~/.portfolio/config.toml, and edit its watchlist."""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


class SettingsError(ValueError):
    """A problem the user can fix by editing config.toml."""


def _ticker(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError('must be a ticker in quotes, e.g. "SPY"')
    return value.strip().upper()


def _rate(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 1:
        raise ValueError('must be a decimal from 0 to 1, e.g. 0.045 for 4.5%')
    return float(value)


def _timezone(value: Any) -> str:
    try:
        return ZoneInfo(value).key
    except Exception as exc:   # ZoneInfo raises several unrelated types for bad names
        raise ValueError('must be a timezone name, e.g. "America/New_York"') from exc


def _payment_day(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 28:
        raise ValueError('must be a whole number from 1 to 28')
    return value


def _tickers(value: Any) -> frozenset[str]:
    if not isinstance(value, list):
        raise ValueError('must be a list, e.g. ["SWPPX"]')
    return frozenset(_ticker(v) for v in value)


def _watchlist(value: Any) -> dict[str, str]:
    if isinstance(value, dict) and (stray := next((k for k in value if k in _KEYS), None)):
        raise ValueError(f"contains '{stray}'. Move that line to the top of the file, above [watchlist]")
    if not isinstance(value, dict) or not all(isinstance(v, str) for v in value.values()):
        raise ValueError('must be a table of TICKER = "Name" lines')
    return {_ticker(t): label for t, label in value.items()}


def _flag(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError('must be true or false')
    return value


# config.toml key -> (name in config.py, validator)
_KEYS: dict[str, tuple[str, Callable[[Any], object]]] = {
    'benchmark':            ('BENCHMARK', _ticker),
    'risk_free_rate':       ('RISK_FREE_RATE', _rate),
    'timezone':             ('BRIEF_TIMEZONE', _timezone),
    'interest_payment_day': ('INTEREST_PAYMENT_DAY', _payment_day),
    'mutual_funds':         ('MUTUAL_FUNDS', _tickers),
    'ai_descriptions':      ('AI_DESCRIPTIONS', _flag),
    'watchlist':            ('WATCHLIST', _watchlist),
}


def read_settings(path: Path) -> dict[str, object]:
    """Validated overrides keyed by their config.py names; empty when the file is absent."""
    if not path.exists():
        return {}
    try:
        raw = tomllib.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise SettingsError(f'Could not read {path}: {exc}') from exc
    out: dict[str, object] = {}
    for key, value in raw.items():
        if key not in _KEYS:
            raise SettingsError(f"Unknown setting '{key}' in {path}. Valid settings: {', '.join(_KEYS)}.")
        name, validate = _KEYS[key]
        try:
            out[name] = validate(value)
        except ValueError as exc:
            raise SettingsError(f"Setting '{key}' in {path} {exc}.") from exc
    return out


def write_watchlist(path: Path, watchlist: dict[str, str]) -> None:
    """Replace only the [watchlist] table, leaving every other line of the file as it is."""
    before = read_settings(path)   # refuse to edit a file that is already broken
    text   = path.read_text(encoding='utf-8') if path.exists() else ''
    rest   = re.sub(r'(?ms)^[ \t]*\[watchlist\].*?(?=^[ \t]*\[|\Z)', '', text).rstrip()
    rows   = ''.join(f'{json.dumps(t)} = {json.dumps(label, ensure_ascii=False)}\n' for t, label in watchlist.items())
    new    = (f'{rest}\n\n' if rest else '') + f'[watchlist]\n{rows}'

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(new, encoding='utf-8')
    try:
        intact = read_settings(tmp) == {**before, 'WATCHLIST': watchlist}
    except SettingsError:
        intact = False
    if not intact:
        tmp.unlink()
        raise SettingsError(f'Could not update the watchlist in {path} safely. Edit its [watchlist] table by hand.')
    tmp.replace(path)
