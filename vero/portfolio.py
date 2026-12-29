"""portfolio.py — CLI entry point: every `portfolio` command."""

from __future__ import annotations

import argparse
import math
import sys
from datetime import date, datetime
from zoneinfo import ZoneInfo

from vero.config import (
    BRIEF_TIMEZONE, GOALS_FILE, HOLDINGS_FILE, INTEREST_PAYMENT_DAY, SAVINGS_FILE, SETTINGS_FILE,
    TRANSACTIONS_FILE, WATCHLIST,
)
from vero.display import EMPTY, dollar, render_gains, render_goals, render_history, render_holdings, signed_dollar
from vero.ledger import (
    LedgerError, SavingsAccount, Transaction,
    GOAL_KEY_PORTFOLIO, GOAL_KEY_SAVINGS,
    payment_dates, accrued_interest, projected_next_payment,
    apply_trade, load_goals, load_holdings, load_savings, load_transactions, new_trade,
    save_goals, save_holdings, save_ledger, save_savings, undo_last,
)
from vero.onboarding import cmd_import, cmd_init
from vero.prices import PriceFetchError, fetch_historical_price, fetch_price, fetch_prices_batch, fetch_profile, fetch_us_label
from vero.settings import SettingsError, write_watchlist
from vero.term import RULE, Column, Prompt, Theme, confirm, detect, table, terminal_width


def _screen() -> tuple[Theme, int | None]:
    """Styling for the current stdout: colour and width limits apply only to a live terminal."""
    return detect(sys.stdout), terminal_width(sys.stdout)


def _trade_ts(date_str: str | None) -> str:
    return f'{date_str}T12:00:00.000000' if date_str else datetime.now(ZoneInfo(BRIEF_TIMEZONE)).isoformat()


def _parse_date(date_str: str) -> str:
    try:
        d = date.fromisoformat(date_str)
    except ValueError:
        sys.exit(f"Invalid date '{date_str}'. Use YYYY-MM-DD format (e.g. 2024-01-15).")
    if d > date.today():
        sys.exit(f"Date {date_str} is in the future. Use a past or present date.")
    return date_str


def _resolve_price(ticker: str, explicit: float | None, date_str: str | None = None) -> float:
    if explicit is not None:
        _require_positive(explicit, 'Price')
        return explicit
    try:
        if date_str is not None:
            price = fetch_historical_price(ticker, date_str)
            print(f'  Fetched {ticker} price for {date_str}: ${price:,.2f}')
        else:
            price = fetch_price(ticker)
            print(f'  Fetched price for {ticker}: ${price:,.2f}')
    except PriceFetchError as e:
        sys.exit(str(e))
    return price


def _require_positive(value: float, what: str = 'Amount') -> None:
    if not (math.isfinite(value) and value > 0):
        sys.exit(f'{what} must be positive.')


def _trade_from_args(args: argparse.Namespace, action: str) -> Transaction:
    """Price a trade given in dollars or in shares."""
    price = _resolve_price(args.ticker, args.price, args.date)
    if args.shares is not None:
        shares, dollars = args.shares, round(args.shares * price, 2)
    else:
        shares, dollars = args.dollars / price, args.dollars
    trade = new_trade(action, args.ticker, shares, dollars, _trade_ts(args.date), args.notes or '')
    trade.price = price
    return trade


def _check_trade_args(args: argparse.Namespace) -> None:
    if (args.dollars is None) == (args.shares is None):
        sys.exit('Give either a dollar amount or --shares, for example:\n'
                 f'  portfolio {args.command} {args.ticker} 500\n'
                 f'  portfolio {args.command} {args.ticker} --shares 2.5')
    _require_positive(args.dollars if args.shares is None else args.shares)
    if args.date:
        args.date = _parse_date(args.date)


def cmd_buy(args: argparse.Namespace, prompt: Prompt = input) -> None:
    _check_trade_args(args)
    ticker   = args.ticker
    holdings = load_holdings(HOLDINGS_FILE)
    is_new   = ticker not in holdings
    label    = ''
    if is_new:
        label, _ = fetch_us_label(ticker)
        size     = f'Buy {args.shares:g} shares' if args.shares is not None else f'Invest ${args.dollars:,.2f}'
        if not confirm(prompt, f'\n  Opening new position: {ticker}  [{label}]\n  {size} — confirm?'):
            print('  Cancelled.\n')
            return

    trade = _trade_from_args(args, 'buy')
    apply_trade(holdings, trade, label)
    save_ledger(holdings, [*load_transactions(TRANSACTIONS_FILE), trade], HOLDINGS_FILE, TRANSACTIONS_FILE)

    h = holdings[ticker]
    if is_new:
        print(f'\n  Opened  {ticker}  {trade.shares:.4f} shares @ ${trade.price:,.2f}'
              f'  |  ${trade.dollars:,.2f} invested\n')
    else:
        print(
            f'\n  Bought  {ticker}  +{trade.shares:.4f} shares @ ${trade.price:,.2f}  |  +${trade.dollars:,.2f}\n'
            f'          Total: {h.shares:.4f} shares  |  ${h.cost:,.2f} invested\n'
        )


def cmd_sell(args: argparse.Namespace) -> None:
    _check_trade_args(args)
    holdings = load_holdings(HOLDINGS_FILE)
    if args.ticker not in holdings:
        sys.exit(f'{args.ticker} is not in your portfolio.')

    trade = _trade_from_args(args, 'sell')
    apply_trade(holdings, trade)
    save_ledger(holdings, [*load_transactions(TRANSACTIONS_FILE), trade], HOLDINGS_FILE, TRANSACTIONS_FILE)

    h      = holdings.get(args.ticker)
    status = f'{h.shares:.4f} shares remaining' if h else 'position closed'
    pnl    = trade.realized_pnl or 0.0
    print(
        f'\n  Sold    {args.ticker}  -{trade.shares:.4f} shares @ ${trade.price:,.2f}'
        f'  |  proceeds ${trade.dollars:,.2f}\n'
        f"          Realized P&L: {'+' if pnl >= 0 else '-'}${abs(pnl):,.2f}  |  {status}\n"
    )


def cmd_undo(_args: argparse.Namespace, prompt: Prompt = input) -> None:
    holdings = load_holdings(HOLDINGS_FILE)
    trades   = load_transactions(TRANSACTIONS_FILE)
    last     = trades[-1] if trades else None
    # Undoing the sale that closed a position recreates it, and the log does not store its name.
    label = fetch_profile(last.ticker)[0] if last and last.action == 'sell' and last.ticker not in holdings else ''
    trade = undo_last(holdings, trades, label)
    if not confirm(prompt, f'\n  Undo the last recorded trade?\n  {trade.timestamp[:10]}  {trade.action}  {trade.ticker}'
                              f'  {trade.shares:.4f} shares  ${trade.dollars:,.2f}'):
        print('  Cancelled.\n')
        return
    save_ledger(holdings, trades, HOLDINGS_FILE, TRANSACTIONS_FILE)
    h = holdings.get(trade.ticker)
    print(f'\n  Undone. {trade.ticker}: ' + (f'{h.shares:.4f} shares held.\n' if h else 'no longer held.\n'))


def cmd_show(_args: argparse.Namespace) -> None:
    holdings = load_holdings(HOLDINGS_FILE)
    if not holdings:
        print(EMPTY)
        return

    tickers = [t for t, h in holdings.items() if h.shares > 0]
    prices  = fetch_prices_batch(tickers) if tickers else {}
    theme, width = _screen()
    print(render_holdings(holdings, prices, theme, width))


def cmd_gains(args: argparse.Namespace) -> None:
    holdings     = load_holdings(HOLDINGS_FILE)
    transactions = load_transactions(TRANSACTIONS_FILE)
    tickers = [t for t, h in holdings.items() if h.shares > 0]
    prices  = fetch_prices_batch(tickers) if tickers else {}
    theme, width = _screen()
    print(render_gains(transactions, holdings, prices, args.ticker, theme, width))


def cmd_history(args: argparse.Namespace) -> None:
    if args.limit is not None and args.limit < 1:
        sys.exit('--limit must be 1 or more.')
    transactions = load_transactions(TRANSACTIONS_FILE)
    theme, width = _screen()
    print(render_history(transactions, args.ticker, args.limit, theme, width))


def cmd_remove(args: argparse.Namespace, prompt: Prompt = input) -> None:
    ticker   = args.ticker
    holdings = load_holdings(HOLDINGS_FILE)

    if ticker not in holdings:
        sys.exit(f'{ticker} is not in your portfolio.')

    h = holdings[ticker]
    if not confirm(prompt, f'  Remove {ticker} ({h.shares:.4f} shares, ${h.cost:,.2f} invested)?'):
        print('  Cancelled.')
        return
    del holdings[ticker]

    trades = load_transactions(TRANSACTIONS_FILE)
    kept   = [t for t in trades if t.ticker != ticker]
    count  = len(trades) - len(kept)
    if count and confirm(prompt, f"  Also delete its {count} logged trade{'s' if count > 1 else ''}?"
                                    ' Choose yes if it was entered by mistake.'):
        save_ledger(holdings, kept, HOLDINGS_FILE, TRANSACTIONS_FILE)
        print(f"  Removed {ticker} and its trade{'s' if count > 1 else ''}.")
        return
    save_holdings(holdings, HOLDINGS_FILE)
    print(f'  Removed {ticker}.')


def cmd_watch_add(args: argparse.Namespace) -> None:
    label, verified = fetch_us_label(args.ticker)
    if not verified:
        print(f'  Warning: could not look up {args.ticker}. Check the symbol and your connection.')
    write_watchlist(SETTINGS_FILE, {**WATCHLIST, args.ticker: args.name or label})
    print(f'\n  Watching {args.ticker}  {args.name or label}\n')


def cmd_watch_remove(args: argparse.Namespace) -> None:
    if args.ticker not in WATCHLIST:
        sys.exit(f'{args.ticker} is not on your watchlist.')
    write_watchlist(SETTINGS_FILE, {t: name for t, name in WATCHLIST.items() if t != args.ticker})
    print(f'\n  No longer watching {args.ticker}.\n')


def cmd_watch_list(_args: argparse.Namespace) -> None:
    if not WATCHLIST:
        print('\n  Your watchlist is empty. Add a company with `portfolio watch add TICKER`.\n')
        return
    theme, width = _screen()
    rows: list[tuple[str, ...]] = [(theme.strong(t), name) for t, name in WATCHLIST.items()]
    print(f"\n{table([Column('Ticker', '<'), Column('Company', '<')], rows, theme, width)}\n")


def _ordinal(n: int) -> str:
    suffix = {1: 'st', 2: 'nd', 3: 'rd'}
    return suffix.get(n % 10 if n not in (11, 12, 13) else 0, 'th')


def cmd_savings_set(args: argparse.Namespace) -> None:
    accounts = load_savings(SAVINGS_FILE)
    name     = args.name
    existing = next((a for a in accounts if a.name == name), None)
    for what, value in (('Balance', args.balance), ('APY', args.apy)):
        if value is not None and not (math.isfinite(value) and value >= 0):
            sys.exit(f'{what} must be non-negative.')
    if existing:
        if args.balance is not None:
            existing.balance = args.balance
        if args.apy is not None:
            existing.apy = args.apy / 100
        if args.bank is not None:
            existing.bank = args.bank
        save_savings(accounts, SAVINGS_FILE)
        print(f'\n  Updated  {name}  ${existing.balance:,.2f}  ({existing.apy:.2%} APY)\n')
        return
    if args.balance is None:
        sys.exit('BALANCE is required when adding a new savings account.')
    if args.apy is None:
        sys.exit('--apy is required when adding a new savings account.')
    accounts.append(SavingsAccount(
        name=name, balance=args.balance, apy=args.apy / 100, bank=args.bank or '',
    ))
    save_savings(accounts, SAVINGS_FILE)
    print(f'\n  Added  {name}  ${args.balance:,.2f}  ({args.apy / 100:.2%} APY)\n')


def cmd_savings_rename(args: argparse.Namespace) -> None:
    accounts = load_savings(SAVINGS_FILE)
    old_name = args.old_name
    new_name = args.new_name
    existing = next((a for a in accounts if a.name == old_name), None)
    if existing is None:
        sys.exit(f"'{old_name}' is not a savings account.")
    if new_name == old_name:
        sys.exit('New name must differ from the current name.')
    if any(a.name == new_name for a in accounts):
        sys.exit(f"'{new_name}' already exists as a savings account.")
    existing.name = new_name
    save_savings(accounts, SAVINGS_FILE)
    print(f'\n  Renamed  {old_name}  →  {new_name}\n')


def cmd_savings_remove(args: argparse.Namespace) -> None:
    accounts = load_savings(SAVINGS_FILE)
    filtered = [a for a in accounts if a.name != args.name]
    if len(filtered) == len(accounts):
        sys.exit(f"'{args.name}' is not a savings account.")
    save_savings(filtered, SAVINGS_FILE)
    print(f'\n  Removed  {args.name}.\n')


def cmd_savings_interest(_args: argparse.Namespace) -> None:
    if INTEREST_PAYMENT_DAY is None:
        print(f"\n  To track interest, add this line at the top of {SETTINGS_FILE}, using your bank's payment day:\n\n"
              '    interest_payment_day = 1\n')
        return
    accounts = load_savings(SAVINGS_FILE)
    if not accounts:
        print('\n  No savings accounts found.\n')
        return

    today        = date.today()
    _, next_date = payment_dates(INTEREST_PAYMENT_DAY, today)
    days_until   = (next_date - today).days
    theme, width = _screen()

    rows: list[tuple[str, ...]] = []
    totals = [0.0, 0.0, 0.0]
    for a in accounts:
        amounts = [
            a.daily_interest,
            accrued_interest(a, INTEREST_PAYMENT_DAY, today),
            projected_next_payment(a, INTEREST_PAYMENT_DAY, today),
        ]
        totals = [t + x for t, x in zip(totals, amounts, strict=True)]
        rows.append((
            theme.strong(a.name), dollar(a.balance), f'{a.apy:.2%}',
            *(theme.signed(signed_dollar(x), x) for x in amounts),
        ))
    rows += [RULE, (
        theme.strong('Total'), dollar(sum(a.balance for a in accounts)), '',
        *(theme.signed(signed_dollar(x), x) for x in totals),
    )]

    day = f'{INTEREST_PAYMENT_DAY}{_ordinal(INTEREST_PAYMENT_DAY)}'
    print(f"\n  {theme.heading('Savings interest')}  "
          f"{theme.dim(f'paid on the {day} of each month, next in {days_until}d')}\n")
    print(table([
        Column('Account', '<'), Column('Balance'), Column('APY', drop=1),
        Column('Daily', drop=2), Column('Accrued'), Column('Next payment'),
    ], rows, theme, width))
    print()


def cmd_goal_set(args: argparse.Namespace) -> None:
    _require_positive(args.amount, 'Goal')
    goals = load_goals(GOALS_FILE)
    key   = GOAL_KEY_PORTFOLIO if args.target == 'portfolio' else GOAL_KEY_SAVINGS
    goals[key] = args.amount
    save_goals(goals, GOALS_FILE)
    print(f'\n  Goal set: {args.target} → ${args.amount:,.0f}\n')


def cmd_goal_remove(args: argparse.Namespace) -> None:
    goals = load_goals(GOALS_FILE)
    key   = GOAL_KEY_PORTFOLIO if args.target == 'portfolio' else GOAL_KEY_SAVINGS
    if key in goals:
        del goals[key]
        save_goals(goals, GOALS_FILE)
        print(f'\n  Removed {args.target} goal.\n')
    else:
        print(f'\n  No {args.target} goal was set.\n')


def cmd_goal_show(_args: argparse.Namespace) -> None:
    invested = sum(h.cost for h in load_holdings(HOLDINGS_FILE).values())
    saved    = sum(a.balance for a in load_savings(SAVINGS_FILE))
    print(render_goals(load_goals(GOALS_FILE), invested, saved, detect(sys.stdout)))


# Deferred imports: plotting and statistics libraries would slow every other command.

def cmd_dashboard(args: argparse.Namespace) -> None:
    from vero import dashboard
    dashboard.main(open_browser=not args.no_open)


def cmd_demo(args: argparse.Namespace) -> None:
    from vero import demo
    demo.main(open_browser=not args.no_open)


def cmd_analyze(_args: argparse.Namespace) -> None:
    from vero import portfolio_analyzer
    portfolio_analyzer.main()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='portfolio',
        description='Track your investment portfolio from the terminal.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest='command', metavar='COMMAND')
    sub.required = True

    sub.add_parser('init', help='Set up your portfolio step by step').set_defaults(func=cmd_init)

    p_imp = sub.add_parser('import', help='Add many holdings at once from a CSV file')
    p_imp.add_argument('file', nargs='?', default=None, help='CSV with columns ticker,shares,cost,date[,notes]')
    p_imp.add_argument('--dry-run', action='store_true', help='Check and preview the file without saving')
    p_imp.add_argument('--template', action='store_true', help='Print a starter CSV file')
    p_imp.set_defaults(func=cmd_import)

    p_demo = sub.add_parser('demo', help='Look around with invented data; never touches yours')
    p_demo.add_argument('--no-open', action='store_true', help='Do not open a browser')
    p_demo.set_defaults(func=cmd_demo)

    for name, func, text in (
        ('buy',  cmd_buy,  'Buy a stock (opens new position or adds to existing)'),
        ('sell', cmd_sell, 'Sell a position (partial or full)'),
    ):
        p_trade = sub.add_parser(name, help=text)
        p_trade.add_argument('ticker', help='Ticker symbol, e.g. AAPL')
        p_trade.add_argument('dollars', type=float, nargs='?', default=None, help='Dollar amount (or use --shares)')
        p_trade.add_argument('--shares', type=float, default=None, help='Number of shares instead of a dollar amount')
        p_trade.add_argument('--date', default=None, metavar='YYYY-MM-DD',
                             help='Trade date — fetches the closing price on that day (default: today/live)')
        p_trade.add_argument('--price', type=float, default=None,
                             help='Override price instead of fetching (combine with --date to set both)')
        p_trade.add_argument('--notes', default='')
        p_trade.set_defaults(func=func)

    sub.add_parser('show', help='Show current holdings with live prices and P&L'
                   ).set_defaults(func=cmd_show)

    p_gains = sub.add_parser('gains', help='Show realized and unrealized P&L breakdown')
    p_gains.add_argument('--ticker', default=None, help='Filter to a single ticker')
    p_gains.set_defaults(func=cmd_gains)

    p_hist = sub.add_parser('history', help='Show transaction log')
    p_hist.add_argument('--ticker', default=None, help='Filter to a single ticker')
    p_hist.add_argument('--limit', type=int, default=None,
                        help='Show only the N most recent transactions')
    p_hist.set_defaults(func=cmd_history)

    p_dash = sub.add_parser('dashboard', help='Build and open the web dashboard')
    p_dash.add_argument('--no-open', action='store_true', help='Build the file without opening a browser')
    p_dash.set_defaults(func=cmd_dashboard)

    sub.add_parser('analyze', help='Deep analysis against the benchmark, with a chart'
                   ).set_defaults(func=cmd_analyze)

    sub.add_parser('undo', help='Reverse the last recorded trade').set_defaults(func=cmd_undo)

    p_watch = sub.add_parser('watch', help='Manage your watchlist')
    watch_sub = p_watch.add_subparsers(dest='watch_command', metavar='SUBCOMMAND', required=True)
    p_watch_add = watch_sub.add_parser('add', help='Follow a company')
    p_watch_add.add_argument('ticker')
    p_watch_add.add_argument('name', nargs='?', default='', help='Display name (default: looked up)')
    p_watch_add.set_defaults(func=cmd_watch_add)
    p_watch_rem = watch_sub.add_parser('remove', help='Stop following a company')
    p_watch_rem.add_argument('ticker')
    p_watch_rem.set_defaults(func=cmd_watch_remove)
    watch_sub.add_parser('list', help='Show your watchlist').set_defaults(func=cmd_watch_list)

    p_rem = sub.add_parser('remove', help='Remove a holding entered by mistake')
    p_rem.add_argument('ticker')
    p_rem.set_defaults(func=cmd_remove)

    p_sav = sub.add_parser('savings', help='Manage savings accounts')
    sav_sub = p_sav.add_subparsers(dest='savings_command', metavar='SUBCOMMAND')
    sav_sub.required = True

    p_sav_set = sav_sub.add_parser('set', help='Add or update a savings account')
    p_sav_set.add_argument('name',    help='Account name, e.g. "Car Fund"')
    p_sav_set.add_argument('balance', type=float, nargs='?', default=None,
                           help='Current balance in dollars (required when creating)')
    p_sav_set.add_argument('--apy',  type=float, default=None,
                           help='Annual percentage yield, e.g. 4.0 for 4%% (required when creating)')
    p_sav_set.add_argument('--bank', default=None,
                           help='Institution name shown in the morning brief, e.g. "Amex"')
    p_sav_set.set_defaults(func=cmd_savings_set)

    p_sav_ren = sav_sub.add_parser('rename', help='Rename a savings account')
    p_sav_ren.add_argument('old_name', help='Current account name')
    p_sav_ren.add_argument('new_name', help='New account name')
    p_sav_ren.set_defaults(func=cmd_savings_rename)

    p_sav_rem = sav_sub.add_parser('remove', help='Remove a savings account')
    p_sav_rem.add_argument('name', help='Account name to remove')
    p_sav_rem.set_defaults(func=cmd_savings_remove)

    sav_sub.add_parser('interest', help='Show accrued interest and next payment projections'
                       ).set_defaults(func=cmd_savings_interest)

    p_goal = sub.add_parser('goal', help='Set or view portfolio and savings goals')
    goal_sub = p_goal.add_subparsers(dest='goal_command', metavar='SUBCOMMAND')
    goal_sub.required = True

    p_goal_set = goal_sub.add_parser('set', help='Set a goal')
    p_goal_set.add_argument('target', choices=['portfolio', 'savings'],
                            help='"portfolio" or "savings"')
    p_goal_set.add_argument('amount', type=float, help='Target dollar amount')
    p_goal_set.set_defaults(func=cmd_goal_set)

    p_goal_rem = goal_sub.add_parser('remove', help='Remove a goal')
    p_goal_rem.add_argument('target', choices=['portfolio', 'savings'])
    p_goal_rem.set_defaults(func=cmd_goal_remove)

    goal_sub.add_parser('show', help='Show current goals'
                        ).set_defaults(func=cmd_goal_show)

    return parser


def main() -> None:
    args = _build_parser().parse_args()
    if hasattr(args, 'ticker') and args.ticker:
        args.ticker = args.ticker.strip().upper()
    try:
        args.func(args)
    except (KeyboardInterrupt, EOFError):
        sys.exit('\n  Stopped. Nothing was saved.')
    except (LedgerError, PriceFetchError, SettingsError) as exc:
        sys.exit(str(exc))


if __name__ == '__main__':
    main()
