"""onboarding.py — Get existing investments into Vero: `portfolio init` and `portfolio import`."""

from __future__ import annotations

import argparse
import csv
import io
import math
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TypeVar

from vero.config import GOALS_FILE, HOLDINGS_FILE, SAVINGS_FILE, SETTINGS_FILE, TRANSACTIONS_FILE, WATCHLIST
from vero.display import dollar
from vero.ledger import (
    GOAL_KEY_PORTFOLIO, GOAL_KEY_SAVINGS, SavingsAccount, Transaction,
    apply_trade, load_goals, load_holdings, load_savings, load_transactions, new_trade,
    save_goals, save_ledger, save_savings,
)
from vero.prices import PriceFetchError, fetch_us_label
from vero.settings import write_watchlist
from vero.term import RULE, Column, Prompt, confirm, detect, table, terminal_width

T = TypeVar('T')

TEMPLATE = """\
ticker,shares,cost,date,notes
AAPL,10,1500.00,2024-01-15,
VOO,2.5,1050.00,2024-03-01,cost is the total paid for these shares
"""
_REQUIRED = ('ticker', 'shares', 'cost', 'date')


def parse_ticker(text: str) -> str:
    ticker = text.strip().upper()
    if not ticker or any(c.isspace() or c in ',;/' for c in ticker):
        raise ValueError(f"'{text.strip()}' is not a ticker symbol")
    return ticker


def parse_amount(text: str, what: str) -> float:
    try:
        value = float(text.strip().replace('$', '').replace(',', ''))
    except ValueError:
        raise ValueError(f"{what} '{text.strip()}' is not a number") from None
    if not math.isfinite(value) or value < 0:
        raise ValueError(f'{what} cannot be less than 0')
    return value


def parse_shares(text: str) -> float:
    shares = parse_amount(text, 'shares')
    if shares < 1e-9:
        raise ValueError('shares must be more than zero')
    return shares


def parse_past_date(text: str) -> str:
    try:
        day = date.fromisoformat(text.strip())
    except ValueError:
        raise ValueError(f"date '{text.strip()}' is not YYYY-MM-DD, e.g. 2024-01-15") from None
    if day > date.today():
        raise ValueError(f'date {day} is in the future')
    return day.isoformat()


def _purchase(ticker: str, shares: float, cost: float, day: str, notes: str = '') -> Transaction:
    return new_trade('buy', ticker, shares, cost, f'{day}T12:00:00.000000', notes)


def parse_csv(text: str) -> tuple[list[Transaction], list[str]]:
    """Every valid purchase and every problem, by line. Callers save nothing if there are problems."""
    reader  = csv.DictReader(io.StringIO(text.lstrip('\ufeff')), skipinitialspace=True)
    columns = [(name or '').strip().lower() for name in reader.fieldnames or []]
    if missing := [c for c in _REQUIRED if c not in columns]:
        return [], [f"line 1: missing column{'s' if len(missing) > 1 else ''} {', '.join(missing)}"]
    reader.fieldnames = columns

    trades: list[Transaction] = []
    problems: list[str] = []
    for row in reader:
        line   = reader.line_num
        extras = row.pop(None, None)
        cells  = {k: (v or '').strip() for k, v in row.items()}
        if not any(cells.values()):
            continue
        if extras:
            problems.append(f'line {line}: too many columns (put quotes around numbers like "1,500")')
            continue
        found = len(problems)

        def read(name: str, parse: Callable[[str], T], blank: T) -> T:
            try:
                if not cells[name]:
                    raise ValueError(f'{name} is empty')
                return parse(cells[name])
            except ValueError as exc:
                problems.append(f'line {line}: {exc}')
                return blank

        ticker = read('ticker', parse_ticker, '')
        shares = read('shares', parse_shares, 0.0)
        cost   = read('cost', lambda s: parse_amount(s, 'cost'), 0.0)
        day    = read('date', parse_past_date, '')
        if len(problems) == found:
            trades.append(_purchase(ticker, shares, cost, day, cells.get('notes', '')))
    if not trades and not problems:
        problems.append('the file has no rows')
    return trades, problems


@dataclass(frozen=True)
class _Checked:
    labels:     dict[str, str]
    unverified: list[str]


def _check_tickers(tickers: list[str], known: dict[str, str]) -> _Checked:
    """Look up names for new tickers. Exits if any is not priced in US dollars."""
    labels, unverified, foreign = dict(known), [], []
    for ticker in dict.fromkeys(tickers):
        if ticker in labels:
            continue
        try:
            labels[ticker], verified = fetch_us_label(ticker)
        except PriceFetchError as exc:
            foreign.append(str(exc))
            continue
        if not verified:
            unverified.append(ticker)
    if foreign:
        sys.exit('\n'.join([*foreign, 'Nothing was saved.']))
    return _Checked(labels, unverified)


def _same(a: Transaction, b: Transaction) -> bool:
    return (a.action, a.ticker, a.timestamp[:10]) == (b.action, b.ticker, b.timestamp[:10]) \
        and math.isclose(a.shares, b.shares, rel_tol=1e-6)


def _preview(trades: list[Transaction], checked: _Checked, logged: list[Transaction]) -> None:
    theme = detect(sys.stdout)
    rows: list[tuple[str, ...]] = [
        (theme.strong(t.ticker), checked.labels[t.ticker], f'{t.shares:,.4f}', dollar(t.dollars), t.timestamp[:10])
        for t in trades
    ]
    rows += [RULE, (theme.strong('Total'), '', '', theme.strong(dollar(sum(t.dollars for t in trades))), '')]
    print()
    print(table([
        Column('Ticker', '<'), Column('Name', '<', drop=1), Column('Shares'), Column('Total cost'), Column('Date'),
    ], rows, theme, terminal_width(sys.stdout)))
    if repeats := [t for i, t in enumerate(trades) if any(_same(t, other) for other in [*logged, *trades[:i]])]:
        names = ', '.join(f'{t.ticker} {t.timestamp[:10]}' for t in repeats)
        print(f'\n  Warning: possible duplicates, already recorded or repeated: {names}')
    if checked.unverified:
        print(f"\n  Warning: could not look up {', '.join(checked.unverified)}. Check the symbol and your connection.")


def _save_trades(trades: list[Transaction], labels: dict[str, str]) -> None:
    holdings = load_holdings(HOLDINGS_FILE)
    for t in trades:
        apply_trade(holdings, t, labels[t.ticker])
    save_ledger(holdings, [*load_transactions(TRANSACTIONS_FILE), *trades], HOLDINGS_FILE, TRANSACTIONS_FILE)


def cmd_import(args: argparse.Namespace, prompt: Prompt = input) -> None:
    if args.template:
        print(TEMPLATE, end='')
        return
    if args.file is None:
        sys.exit('Give a CSV file, or run `portfolio import --template` for a starter file.')
    try:
        text = Path(args.file).expanduser().read_text(encoding='utf-8-sig')
    except (OSError, UnicodeDecodeError) as exc:
        sys.exit(f'Could not read {args.file}: {getattr(exc, "strerror", None) or "save it as a UTF-8 CSV file"}.')

    trades, problems = parse_csv(text)
    if problems:
        sys.exit('\n'.join([f'{args.file} was not imported:', *(f'  {p}' for p in problems), 'Nothing was saved.']))

    holdings = load_holdings(HOLDINGS_FILE)
    checked  = _check_tickers([t.ticker for t in trades], {t: h.label for t, h in holdings.items()})
    _preview(trades, checked, load_transactions(TRANSACTIONS_FILE))
    if args.dry_run:
        print('\n  Dry run: nothing was saved.\n')
        return
    count = f"{len(trades)} purchase{'s' if len(trades) != 1 else ''}"
    if not confirm(prompt, f'\n  Add {count} to your portfolio?'):
        print('  Cancelled. Nothing was saved.\n')
        return
    _save_trades(trades, checked.labels)
    print(f'\n  Added {count}. Run `brief` to see your portfolio.\n')


def _ask(prompt: Prompt, question: str, parse: Callable[[str], T], default: T | None = None) -> T:
    """Repeat until the answer parses. A blank answer returns `default` when there is one."""
    while True:
        text = prompt(f'  {question}: ').strip()
        if not text and default is not None:
            return default
        try:
            return parse(text)
        except ValueError as exc:
            print(f'    {str(exc)[:1].upper()}{str(exc)[1:]}.')


def _ask_ticker(prompt: Prompt, question: str, labels: dict[str, str]) -> str:
    """A ticker with a known name in `labels`, or '' when the user is done."""
    while True:
        ticker = _ask(prompt, question, parse_ticker, default='')
        if not ticker or ticker in labels:
            return ticker
        try:
            label, verified = fetch_us_label(ticker)
        except PriceFetchError as exc:
            print(f'    {exc}')
            continue
        if not verified and not confirm(prompt, f'\n  Could not look up {ticker}. Use it anyway?'):
            continue
        labels[ticker] = label
        print(f'    {label}')
        return ticker


def cmd_init(_args: argparse.Namespace, prompt: Prompt = input) -> None:
    holdings = load_holdings(HOLDINGS_FILE)
    accounts = load_savings(SAVINGS_FILE)
    goals    = load_goals(GOALS_FILE)
    labels   = {t: h.label for t, h in holdings.items()}
    today    = date.today().isoformat()

    print('\n  Set up your portfolio. Nothing is saved until you confirm at the end.')
    if holdings or accounts:
        print('  You already have data. Anything you enter here is added to it.')

    print('\n  Investments: one at a time. Leave the ticker blank when you are done.')
    print('  Many holdings? Press Ctrl-C and use `portfolio import` with a CSV file.\n')
    trades: list[Transaction] = []
    while ticker := _ask_ticker(prompt, 'Ticker (e.g. AAPL)', labels):
        shares = _ask(prompt, 'Shares', parse_shares)
        cost   = _ask(prompt, 'Total paid, in dollars', lambda s: parse_amount(s, 'cost'))
        day    = _ask(prompt, 'Date bought, YYYY-MM-DD (blank for today)', parse_past_date, default=today)
        trades.append(_purchase(ticker, shares, cost, day))
        print()

    print('\n  Savings accounts: optional. Leave the name blank to continue.\n')
    new_accounts: list[SavingsAccount] = []
    while name := prompt('  Account name: ').strip():
        if any(a.name == name for a in [*accounts, *new_accounts]):
            print(f"    '{name}' already exists. Change it with `portfolio savings set`.")
            continue
        balance = _ask(prompt, 'Balance, in dollars', lambda s: parse_amount(s, 'balance'))
        apy     = _ask(prompt, 'APY, e.g. 4 for 4%', lambda s: parse_amount(s.replace('%', ''), 'APY'))
        new_accounts.append(SavingsAccount(name, balance, apy / 100))
        print()

    print('\n  Watchlist: optional. Companies to follow without owning them.\n')
    watch: dict[str, str] = {}
    while ticker := _ask_ticker(prompt, 'Ticker to watch (blank to continue)', labels):
        if ticker not in WATCHLIST:
            watch[ticker] = labels[ticker]

    print('\n  Goals: optional. Leave blank to skip.\n')
    new_goals: dict[str, float] = {}
    for key, name in ((GOAL_KEY_PORTFOLIO, 'Portfolio'), (GOAL_KEY_SAVINGS, 'Savings')):
        if key not in goals and (goal := _ask(prompt, f'{name} goal, in dollars',
                                              lambda s: parse_amount(s, 'goal'), default=0.0)):
            new_goals[key] = goal

    if not (trades or new_accounts or watch or new_goals):
        print('\n  Nothing to save. Try `portfolio demo` to look around first.\n')
        return
    if trades:
        _preview(trades, _Checked(labels, []), load_transactions(TRANSACTIONS_FILE))
    print()
    for a in new_accounts:
        print(f'  Savings    {a.name}  {dollar(a.balance)}  {a.apy:.2%} APY')
    if watch:
        print(f"  Watchlist  {', '.join(watch)}")
    for key, goal in new_goals.items():
        print(f"  Goal       {'Portfolio' if key == GOAL_KEY_PORTFOLIO else 'Savings'}  {dollar(goal)}")
    if not confirm(prompt, '\n  Save this?'):
        print('  Cancelled. Nothing was saved.\n')
        return

    if watch:   # first, because an unusual hand-edited config.toml is the one thing that can refuse
        write_watchlist(SETTINGS_FILE, {**WATCHLIST, **watch})
    if trades:
        _save_trades(trades, labels)
    if new_accounts:
        save_savings([*accounts, *new_accounts], SAVINGS_FILE)
    if new_goals:
        save_goals({**goals, **new_goals}, GOALS_FILE)
    print('\n  Saved. Run `brief` to see your portfolio.\n')
