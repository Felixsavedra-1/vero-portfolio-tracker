"""ledger.py — Portfolio data model and JSON I/O. All file access goes through this module."""

from __future__ import annotations

import calendar
import json
import math
import sys
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any

EPSILON        = 1e-9   # share counts below this are zero
SHARE_DECIMALS = 10

GOAL_KEY_PORTFOLIO = '__portfolio__'
GOAL_KEY_SAVINGS   = '__savings__'


@dataclass
class Holding:
    ticker:         str
    shares:         float
    cost:           float
    first_purchase: str
    label:          str

    @property
    def avg_cost_per_share(self) -> float:
        return self.cost / self.shares if self.shares > 0 else 0.0

    @property
    def start_date(self) -> str:
        return self.first_purchase[:10]


@dataclass
class Transaction:
    id:           str
    timestamp:    str   # ISO 8601
    action:       str
    ticker:       str
    shares:       float
    dollars:      float
    price:        float
    realized_pnl: float | None = None   # None on buys; dollar gain/loss on sells
    notes:        str = ""


class LedgerError(ValueError):
    """A trade that cannot be recorded or reversed; the message is written for the user."""


def _atomic_write(path: Path, data: object) -> None:
    _atomic_write_all({path: data})


def _atomic_write_all(files: dict[Path, object]) -> None:
    """Write every file in full beside its target before replacing any of them."""
    staged = {path: path.with_name(path.name + '.tmp') for path in files}
    try:
        for path, tmp in staged.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(files[path], indent=2), encoding='utf-8')
        for path, tmp in staged.items():
            tmp.replace(path)
    except OSError as exc:
        sys.exit(f"Failed to write {', '.join(map(str, files))}: {exc}")


def _coerce_float(value: object, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        v = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return default if not math.isfinite(v) else v


def _load_json(path: Path) -> Any:
    with open(path, encoding='utf-8') as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            sys.exit(f"Corrupt data file: {path}\nFix or remove the file to continue.")


def load_holdings(path: Path) -> dict[str, Holding]:
    if not path.exists():
        return {}
    data = _load_json(path)
    return {
        ticker: Holding(
            ticker=ticker,
            shares=_coerce_float(v.get('shares')),
            cost=_coerce_float(v.get('cost')),
            first_purchase=v.get('first_purchase') or v.get('start_date', ''),
            label=v.get('label', ticker),
        )
        for ticker, v in data.items()
    }


def _holdings_json(holdings: dict[str, Holding]) -> dict[str, object]:
    return {
        ticker: {
            'shares':         h.shares,
            'cost':           h.cost,
            'first_purchase': h.first_purchase,
            'label':          h.label,
        }
        for ticker, h in holdings.items()
    }


def save_holdings(holdings: dict[str, Holding], path: Path) -> None:
    _atomic_write(path, _holdings_json(holdings))


def load_transactions(path: Path) -> list[Transaction]:
    if not path.exists():
        return []
    raw = _load_json(path)
    result = []
    for i, r in enumerate(raw):
        timestamp = r.get('timestamp') or r.get('date', '')
        action    = (r.get('action') or r.get('type', '')).lower()
        txn_id    = r.get('id') or f"txn_{timestamp[:10]}_{r.get('ticker', '')}_{i}"
        pnl       = r.get('realized_pnl')
        if isinstance(pnl, float) and not math.isfinite(pnl):
            pnl = None
        result.append(Transaction(
            id=txn_id,
            timestamp=timestamp,
            action=action,
            ticker=r.get('ticker', ''),
            shares=_coerce_float(r.get('shares')),
            dollars=_coerce_float(r.get('dollars')),
            price=_coerce_float(r.get('price')),
            realized_pnl=pnl,
            notes=r.get('notes', ''),
        ))
    return result


def save_ledger(
    holdings: dict[str, Holding],
    transactions: list[Transaction],
    holdings_path: Path,
    transactions_path: Path,
) -> None:
    """Save positions and the trade log together, so neither can be written without the other."""
    _atomic_write_all({
        holdings_path:     _holdings_json(holdings),
        transactions_path: [asdict(t) for t in transactions],
    })


def make_id(timestamp: str, ticker: str) -> str:
    compact = timestamp[:23].translate(str.maketrans('', '', '-:T.'))
    return f'txn_{compact}_{ticker}'


def new_trade(action: str, ticker: str, shares: float, dollars: float, timestamp: str, notes: str = '') -> Transaction:
    shares = round(shares, SHARE_DECIMALS)
    if not (math.isfinite(shares) and math.isfinite(dollars) and shares > 0 and dollars >= 0):
        raise LedgerError('Shares must be more than zero and the amount cannot be negative.')
    return Transaction(
        id=make_id(timestamp, ticker), timestamp=timestamp, action=action, ticker=ticker,
        shares=shares, dollars=dollars, price=dollars / shares, notes=notes,
    )


def apply_trade(holdings: dict[str, Holding], trade: Transaction, label: str = '') -> None:
    """
    Update `holdings` in place for one trade. Every way of adding data goes through here.

    Sells use the average cost method and set `trade.realized_pnl`.
    """
    h = holdings.get(trade.ticker)
    if trade.action == 'buy':
        if h is None:
            holdings[trade.ticker] = Holding(
                trade.ticker, trade.shares, trade.dollars, trade.timestamp, label or trade.ticker)
            return
        h.shares += trade.shares
        h.cost   += trade.dollars
        if h.first_purchase and trade.timestamp[:10] < h.start_date:
            h.first_purchase = trade.timestamp
        return

    if h is None:
        raise LedgerError(f'{trade.ticker} is not in your portfolio.')
    if h.shares <= 0:
        raise LedgerError(f'{trade.ticker} has no shares to sell.')
    if trade.shares > h.shares * (1 + EPSILON):
        raise LedgerError(
            f'Cannot sell {trade.shares:.4f} shares — only {h.shares:.4f} held.\n'
            f'To sell everything: portfolio sell {trade.ticker} --shares {h.shares}'
        )
    cost_sold          = round(trade.shares / h.shares * h.cost, 2)
    trade.realized_pnl = round(trade.dollars - cost_sold, 2)
    h.shares -= trade.shares
    h.cost   -= cost_sold
    if abs(h.shares) < EPSILON:
        del holdings[trade.ticker]


def _replay(ticker: str, trades: list[Transaction]) -> tuple[float, str]:
    """Shares the log says are held, and when the current position was opened."""
    held, opened = 0.0, ''
    for t in sorted((t for t in trades if t.ticker == ticker), key=lambda t: t.timestamp[:10]):
        if held < EPSILON:
            opened = t.timestamp
        held += t.shares if t.action == 'buy' else -t.shares
    return held, opened


def undo_last(holdings: dict[str, Holding], trades: list[Transaction], label: str = '') -> Transaction:
    """Reverse the most recently logged trade in place and return it."""
    if not trades:
        raise LedgerError('There are no trades to undo.')
    trade     = trades[-1]
    ticker    = trade.ticker
    h         = holdings.get(ticker)
    logged, _ = _replay(ticker, trades)
    if abs(logged - (h.shares if h else 0.0)) > 1e-6 or (trade.action == 'sell' and trade.realized_pnl is None):
        raise LedgerError(
            f'Cannot undo safely: your {ticker} holding no longer matches the trade log. Nothing was changed.')

    earlier, opened = _replay(ticker, trades[:-1])
    if trade.action == 'buy':
        assert h is not None   # shares matched a log that ends with a buy
        h.shares -= trade.shares
        h.cost   -= trade.dollars
        if earlier < EPSILON:
            del holdings[ticker]
    else:
        cost_sold = trade.dollars - (trade.realized_pnl or 0.0)
        if h is None:
            h = holdings[ticker] = Holding(ticker, 0.0, 0.0, opened, label or ticker)
        h.shares += trade.shares
        h.cost   += cost_sold
    if ticker in holdings:
        holdings[ticker].first_purchase = opened
    trades.pop()
    return trade


@dataclass
class SavingsAccount:
    name:    str
    balance: float
    apy:     float   # decimal, e.g. 0.04 for 4%
    bank:    str = ''

    @property
    def monthly_interest(self) -> float:
        return self.balance * self.apy / 12

    @property
    def daily_interest(self) -> float:
        return self.balance * self.apy / 365


def load_savings(path: Path) -> list[SavingsAccount]:
    if not path.exists():
        return []
    data = _load_json(path)
    return [
        SavingsAccount(
            name=r['name'],
            balance=_coerce_float(r.get('balance')),
            apy=_coerce_float(r.get('apy')),
            bank=r.get('bank', ''),
        )
        for r in data
    ]


def save_savings(accounts: list[SavingsAccount], path: Path) -> None:
    _atomic_write(path, [
        {'name': a.name, 'balance': a.balance, 'apy': a.apy, 'bank': a.bank}
        for a in accounts
    ])


def load_goals(path: Path) -> dict[str, float]:
    if not path.exists():
        return {}
    return _load_json(path)


def save_goals(goals: dict[str, float], path: Path) -> None:
    _atomic_write(path, goals)


def payment_dates(payment_day: int, today: date) -> tuple[date, date]:
    """Returns (last_payment_date, next_payment_date) for a given day-of-month."""
    def safe_date(year: int, month: int, day: int) -> date:
        return date(year, month, min(day, calendar.monthrange(year, month)[1]))

    if today.day >= payment_day:
        last        = safe_date(today.year, today.month, payment_day)
        next_month  = today.month % 12 + 1
        next_year   = today.year + (1 if today.month == 12 else 0)
        next_       = safe_date(next_year, next_month, payment_day)
    else:
        prev_month  = (today.month - 2) % 12 + 1
        prev_year   = today.year - (1 if today.month == 1 else 0)
        last        = safe_date(prev_year, prev_month, payment_day)
        next_       = safe_date(today.year, today.month, payment_day)
    return last, next_


def accrued_interest(
    account: SavingsAccount,
    payment_day: int,
    today: date | None = None,
) -> float:
    """Interest accrued since the last payment date."""
    today = today or date.today()
    last, _ = payment_dates(payment_day, today)
    days = (today - last).days
    return account.daily_interest * days


def projected_next_payment(
    account: SavingsAccount,
    payment_day: int,
    today: date | None = None,
) -> float:
    """Projected interest for the full current cycle (last → next payment)."""
    today = today or date.today()
    last, next_ = payment_dates(payment_day, today)
    days = (next_ - last).days
    return account.daily_interest * days
