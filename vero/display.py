"""display.py — Terminal output formatting. Pure functions, no side effects."""

from __future__ import annotations

import math

from vero.ledger import GOAL_KEY_PORTFOLIO, GOAL_KEY_SAVINGS, Holding, Transaction
from vero.metrics import Overview
from vero.term import PLAIN, RULE, Column, Theme, bar, table

_NA   = 'n/a'
_NONE = '—'


def pct(val: float) -> str:
    return f'{val:+.2%}' if math.isfinite(val) else _NA


def dollar(val: float) -> str:
    if not math.isfinite(val):
        return _NA
    return f'-${abs(val):,.2f}' if val < 0 else f'${val:,.2f}'


def signed_dollar(val: float) -> str:
    if not math.isfinite(val):
        return _NA
    return f"{'+' if val >= 0 else '-'}${abs(val):,.2f}"


def _pnl_cell(dollars: float, pct_val: float, theme: Theme = PLAIN) -> str:
    return theme.signed(f'{signed_dollar(dollars)} ({pct(pct_val)})', dollars)


def _fit_label(s: str, width: int = 22) -> str:
    return s[:width - 1] + '…' if len(s) > width else s


def _calc_gain(value: float, cost: float) -> tuple[float, float]:
    """Returns (gain_dollar, gain_pct). gain_pct is nan when cost is zero."""
    gain_dollar = round(value - cost, 2)
    return gain_dollar, gain_dollar / cost if cost else float('nan')


def _market_values(holdings: dict[str, Holding], prices: dict[str, float]) -> dict[str, float]:
    return {
        t: h.shares * prices[t]
        for t, h in holdings.items()
        if h.shares > 0 and math.isfinite(prices.get(t, float('nan')))
    }


def unpriced_note(tickers: list[str] | tuple[str, ...], theme: Theme = PLAIN) -> str:
    """Totals never silently count a missing quote as $0; say what was left out."""
    if not tickers:
        return ''
    return theme.dim(f"  Value and P&L exclude {len(tickers)} unpriced: {', '.join(tickers)}")


EMPTY = '\n  No holdings yet. Run `portfolio init` to add yours, or `portfolio demo` to look around.\n'


def render_overview(o: Overview, theme: Theme = PLAIN) -> str:
    """Net worth headline shared by the brief and mirrored by the dashboard's top strip."""
    rows = [('Net worth', theme.strong(dollar(o.net_worth)))]
    if o.portfolio_value:
        rows += [
            ('Today', _pnl_cell(o.day_change, o.day_change_pct, theme)),
            ('Gain',  _pnl_cell(o.total_gain, o.total_gain_pct, theme)),
        ]
    if o.savings_total:
        rows.append(('Interest', theme.signed(f'{signed_dollar(o.monthly_interest)}/mo', o.monthly_interest)))
    lines = [f'  {theme.dim(f"{name:<10}")} {value}' for name, value in rows]
    if note := unpriced_note(o.unpriced, theme):
        lines.append(note)
    return '\n'.join(lines)


def render_holdings(
    holdings: dict[str, Holding],
    prices: dict[str, float],
    theme: Theme = PLAIN,
    width: int | None = None,
) -> str:
    if not holdings:
        return EMPTY

    values      = _market_values(holdings, prices)
    total_value = sum(values.values())
    columns = [
        Column('Ticker', '<'), Column('Name', '<', drop=4), Column('Shares', drop=3),
        Column('Avg $', drop=5), Column('Invested', drop=2), Column('Value'),
        Column('P&L'), Column('Wt'), Column('', '<', drop=7), Column('Since', '<', drop=6),
    ]

    rows: list[tuple[str, ...]] = []
    for ticker, h in holdings.items():
        name = theme.dim(_fit_label(h.label))
        if ticker not in values:
            rows.append((
                theme.strong(ticker), name, _NONE, _NONE, dollar(h.cost),
                _NA, _NA, _NONE, '', theme.dim(h.start_date),
            ))
            continue
        weight = values[ticker] / total_value if total_value else 0.0
        rows.append((
            theme.strong(ticker), name, f'{h.shares:.4f}', f'{h.avg_cost_per_share:,.2f}',
            dollar(h.cost), dollar(values[ticker]),
            _pnl_cell(*_calc_gain(values[ticker], h.cost), theme),
            f'{weight:.0%}', theme.paint(bar(weight, 8), 'accent'), theme.dim(h.start_date),
        ))

    invested    = sum(h.cost for h in holdings.values())
    priced_cost = sum(holdings[t].cost for t in values)
    rows += [RULE, (
        theme.strong('TOTAL'), '', '', '', dollar(invested),
        theme.strong(dollar(total_value)) if values else _NA,
        _pnl_cell(*_calc_gain(total_value, priced_cost), theme) if values else _NA,
        '', '', '',
    )]
    note = unpriced_note([t for t in holdings if t not in values], theme)
    return '\n'.join(['', table(columns, rows, theme, width), *([note] if note else []), ''])


def render_gains(
    transactions: list[Transaction],
    holdings: dict[str, Holding],
    prices: dict[str, float],
    ticker: str | None = None,
    theme: Theme = PLAIN,
    width: int | None = None,
) -> str:
    suffix = theme.dim(f' — {ticker}') if ticker else ''

    def section(title: str, detail: str = '') -> str:
        return f"  {theme.heading(title)}{theme.dim(f'  {detail}') if detail else ''}{suffix}\n"

    sells = [
        (t, t.realized_pnl) for t in transactions
        if t.action == 'sell' and t.realized_pnl is not None and ticker in (None, t.ticker)
    ]
    realized = sum(pnl for _, pnl in sells)
    lines = ['', section('REALIZED GAINS', 'completed sells')]
    if sells:
        lines.append(table(
            [Column('Date', '<'), Column('Ticker', '<'), Column('Shares', drop=1),
             Column('Proceeds'), Column('P&L')],
            [*((theme.dim(t.timestamp[:10]), theme.strong(t.ticker), f'{t.shares:.4f}',
                dollar(t.dollars), theme.signed(signed_dollar(pnl), pnl)) for t, pnl in sells),
             RULE,
             (theme.strong('Total'), '', '', dollar(sum(t.dollars for t, _ in sells)),
              theme.signed(signed_dollar(realized), realized))],
            theme, width,
        ))
    else:
        lines.append(theme.dim('  No realized gains yet.'))

    open_positions = {t: h for t, h in holdings.items() if ticker in (None, t)}
    values         = _market_values(open_positions, prices)
    unpriced       = [t for t in open_positions if t not in values]
    priced_cost    = sum(open_positions[t].cost for t in values)
    unrealized, unrealized_pct = _calc_gain(sum(values.values()), priced_cost)

    lines += ['', section('UNREALIZED GAINS', 'latest prices')]
    if open_positions:
        rows: list[tuple[str, ...]] = []
        for t, h in open_positions.items():
            priced = t in values
            rows.append((
                theme.strong(t), theme.dim(_fit_label(h.label)),
                f'{h.shares:.4f}' if priced else _NONE, dollar(h.cost),
                dollar(values[t]) if priced else _NA,
                _pnl_cell(*_calc_gain(values[t], h.cost), theme) if priced else _NA,
            ))
        if values:
            rows += [RULE, (
                theme.strong('Total'), '', '', dollar(sum(h.cost for h in open_positions.values())),
                dollar(sum(values.values())), _pnl_cell(unrealized, unrealized_pct, theme),
            )]
        lines.append(table(
            [Column('Ticker', '<'), Column('Name', '<', drop=2), Column('Shares', drop=1),
             Column('Cost basis'), Column('Value'), Column('Gain')],
            rows, theme, width,
        ))
        if note := unpriced_note(unpriced, theme):
            lines.append(note)
    else:
        lines.append(theme.dim('  No open positions.'))

    def summary_row(name: str, value: float, tail: str = '') -> str:
        return f'  {theme.dim(f"{name:<11}")} {theme.signed(signed_dollar(value), value)}{tail}'

    lines += ['', section('SUMMARY'), summary_row('Realized', realized)]
    if values:
        lines += [summary_row('Unrealized', unrealized), summary_row('Combined', realized + unrealized)]
    else:
        lines += [f'  {theme.dim("Unrealized ")} {_NA}',
                  summary_row('Combined', realized, ' (+ unrealized n/a)')]
    return '\n'.join([*lines, ''])


def render_history(
    transactions: list[Transaction],
    ticker: str | None = None,
    limit: int | None = None,
    theme: Theme = PLAIN,
    width: int | None = None,
) -> str:
    shown = [t for t in reversed(transactions) if ticker in (None, t.ticker)]
    if not shown:
        label = f' for {ticker.upper()}' if ticker else ''
        return f'\n  No transactions{label} yet.\n'
    if limit:
        shown = shown[:limit]

    rows = [(
        theme.dim(t.timestamp[:16].replace('T', ' ')), t.action, theme.strong(t.ticker),
        f'{t.shares:.4f}', dollar(t.dollars), dollar(t.price),
        theme.signed(signed_dollar(t.realized_pnl), t.realized_pnl)
        if t.realized_pnl is not None else theme.dim(_NONE),
        theme.dim(t.notes),
    ) for t in shown]
    columns = [
        Column('Time', '<'), Column('Action', '<'), Column('Ticker', '<'),
        Column('Shares', drop=1), Column('Amount'), Column('Price', drop=2),
        Column('P&L'), Column('Notes', '<', drop=3),
    ]
    n = len(shown)
    footer = theme.dim(f'  {n} transaction{"s" if n != 1 else ""}')
    return '\n'.join(['', table(columns, [*rows, RULE], theme, width), footer, ''])


def render_goals(
    goals: dict[str, float],
    invested: float,
    savings_total: float,
    theme: Theme = PLAIN,
) -> str:
    """Goal progress without a network call, so the portfolio is measured at cost basis."""
    lines = ['']
    for name, key, current, basis in (
        ('Portfolio', GOAL_KEY_PORTFOLIO, invested, 'invested at cost'),
        ('Savings',   GOAL_KEY_SAVINGS,   savings_total, 'saved'),
    ):
        goal = goals.get(key)
        if goal is None:
            lines.append(f'  {name:<10} {theme.dim("not set")}')
            continue
        done = current / goal if goal > 0 else 1.0
        lines.append(
            f'  {name:<10} {theme.paint(bar(done, 20), "accent")} {done:>5.0%}  '
            f'${current:,.0f} {theme.dim(f"{basis} of")} ${goal:,.0f}'
        )
    return '\n'.join([*lines, ''])
