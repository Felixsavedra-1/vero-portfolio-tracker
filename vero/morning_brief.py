"""morning_brief.py — Daily portfolio and market snapshot."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from vero.config import (
    BENCHMARK, BRIEF_TIMEZONE, BRIEF_WINDOW_1D, BRIEF_WINDOW_1M, BRIEF_WINDOW_1W, BRIEF_WINDOW_2Y, BRIEF_WINDOW_5Y,
    GLOBAL_INDICES, HOLDINGS_FILE, INTEREST_PAYMENT_DAY, MOMENTUM_FLAT_BAND, MUTUAL_FUNDS, RISK_FREE_RATE,
    RISK_MIN_OBSERVATIONS, SAVINGS_FILE, TRADING_DAYS_PER_YEAR, TRANSACTIONS_FILE, WATCHLIST,
)
from vero import dashboard
from vero.display import EMPTY, dollar, pct, render_overview, signed_dollar
from vero.ledger import (
    Holding, SavingsAccount, Transaction,
    payment_dates, accrued_interest, projected_next_payment,
    load_holdings, load_savings, load_transactions,
)
from vero.metrics import (
    Overview, RiskSnapshot, closes_at, cost_basis_weights, momentum_signal, overview,
    performance_series, period_return, portfolio_returns, risk_snapshot, split_by_history, trading_calendar, ytd_return,
)
from vero.prices import fetch_closes, history_start
from vero.term import PLAIN, RULE, Column, Theme, detect, sparkline, table, terminal_width

_TZ = ZoneInfo(BRIEF_TIMEZONE)

_PERIODS     = ('1D', '1W', '1M', 'YTD', '2Y', '5Y')
_SIGNAL_MARK = {'BULLISH': ('▲', 1.0), 'BEARISH': ('▼', -1.0), 'NEUTRAL': ('~', 0.0)}


class MorningBrief:

    def __init__(
        self,
        holdings: dict[str, Holding],
        indices: dict[str, str],
        benchmark: str = BENCHMARK,
        risk_free_rate: float = RISK_FREE_RATE,
        watchlist: dict[str, str] | None = None,
        mutual_funds: frozenset[str] | None = None,
        savings: list[SavingsAccount] | None = None,
        transactions: list[Transaction] | None = None,
        theme: Theme = PLAIN,
        width: int | None = None,
        closes: pd.DataFrame | None = None,
    ) -> None:
        self.holdings       = holdings
        self.indices        = indices
        self.benchmark      = benchmark
        self.risk_free_rate = risk_free_rate
        self.watchlist      = watchlist or {}
        self.mutual_funds   = mutual_funds or frozenset()
        self._savings       = savings or []
        self._transactions  = transactions or []
        self._theme         = theme
        self._width         = width
        self._prices        = pd.DataFrame() if closes is None else closes

    def fetch(self) -> None:
        """One download covering the 5Y window and, if older, the earliest holding."""
        start = history_start(
            *(h.start_date for h in self.holdings.values()),
            *(t.timestamp for t in self._transactions if t.ticker in self.holdings),
        )
        tickers = list(dict.fromkeys(
            [*self.holdings, *self.indices.values(), self.benchmark, *self.watchlist]
        ))
        self._prices = fetch_closes(tickers, start)
        if self._prices.empty and self.holdings:
            raise ValueError("No data returned. Check your network connection or ticker symbols.")

    @property
    def closes(self) -> pd.DataFrame:
        """Every close downloaded for the brief, reusable by the dashboard."""
        return self._prices

    def _series(self, ticker: str) -> pd.Series:
        """The ticker's closes; empty when none were downloaded."""
        return self._prices[ticker].dropna() if ticker in self._prices.columns else pd.Series(dtype=float)

    def _period_return(self, ticker: str, sessions: int) -> float:
        s = self._series(ticker)
        return float(s.iloc[-1] / s.iloc[-(sessions + 1)] - 1) if len(s) > sessions else float('nan')

    def _ytd_return(self, ticker: str) -> float:
        s = self._series(ticker)
        years, year = pd.DatetimeIndex(s.index).year, datetime.now().year
        prior, current = s[years < year], s[years == year]
        if prior.empty or current.empty:
            return float('nan')
        return float(current.iloc[-1] / prior.iloc[-1] - 1)

    def _data_label(self, ticker: str) -> str:
        s = self._series(ticker)
        if s.empty:
            return 'no data'
        last = pd.Timestamp(s.index[-1]).date()
        days = (datetime.now(_TZ).date() - last).days
        if days <= 0:   # negative in the evening, once Asia has started its next day
            return 'today'
        return 'yesterday' if days == 1 else f'as of {last:%b} {last.day}'

    def _risk_weights(self) -> tuple[dict[str, float], list[str]]:
        return split_by_history(self._prices, cost_basis_weights(self.holdings),
                                trading_calendar(self._prices, self.benchmark), RISK_MIN_OBSERVATIONS)

    def _risk_snapshot(self) -> RiskSnapshot | None:
        weights, _ = self._risk_weights()
        returns    = portfolio_returns(self._prices, weights, trading_calendar(self._prices, self.benchmark))
        return risk_snapshot(returns, self.risk_free_rate, RISK_MIN_OBSERVATIONS)

    def _overview(self) -> Overview:
        return overview(
            self.holdings,
            closes_at(self._prices, self.holdings, -1),
            closes_at(self._prices, self.holdings, -2),
            self._savings,
        )

    def _returns(self, ticker: str) -> dict[str, float]:
        return {
            '1D':  self._period_return(ticker, BRIEF_WINDOW_1D),
            '1W':  self._period_return(ticker, BRIEF_WINDOW_1W),
            '1M':  self._period_return(ticker, BRIEF_WINDOW_1M),
            'YTD': self._ytd_return(ticker),
            '2Y':  self._period_return(ticker, BRIEF_WINDOW_2Y),
            '5Y':  self._period_return(ticker, BRIEF_WINDOW_5Y),
        }

    def _heading(self, title: str, detail: str = '') -> None:
        tail = self._theme.dim(f'  {detail}') if detail else ''
        print(f'\n  {self._theme.heading(title)}{tail}\n')

    def _table(self, columns: list[Column], rows: list[tuple[str, ...]]) -> None:
        print(table(columns, rows, self._theme, self._width))

    def _pct(self, val: float) -> str:
        return self._theme.signed(pct(val), val)

    def _spark(self, ticker: str) -> str:
        """One-month trend, coloured by its direction."""
        s = self._series(ticker).iloc[-(BRIEF_WINDOW_1M + 1):]
        return self._theme.signed(sparkline(s.tolist(), 11), s.iloc[-1] - s.iloc[0]) if len(s) > 1 else ''

    def render(self) -> None:
        now   = datetime.now(_TZ)
        zone  = 'ET' if _TZ.key == 'America/New_York' else now.tzname()
        stamp = f"{now:%A, %B} {now.day}, {now.year}  {now.hour % 12 or 12}:{now:%M %p} {zone}"
        rule  = self._theme.paint('━' * min(self._width or 68, 68), 'accent')
        print(f"\n{rule}\n  {self._theme.strong('Vero')}  {self._theme.dim(f'Vedra Research  ·  {stamp}')}\n{rule}\n")
        print(render_overview(self._overview(), self._theme))
        if self._savings:
            self._render_savings()
        if self.holdings:
            self._render_portfolio()
        if self.watchlist:
            self._render_watchlist()
        if self.indices:
            self._render_global_markets()
        self._render_risk()
        print()

    def _render_savings(self) -> None:
        t     = self._theme
        today = date.today()
        columns = [Column('Account', '<'), Column('Balance'), Column('APY'), Column('Interest/mo')]
        if show_bank := any(a.bank for a in self._savings):
            columns.insert(0, Column('Bank', '<', drop=2))
        if INTEREST_PAYMENT_DAY is not None:
            columns += [Column('Accrued', drop=1), Column('Next payment')]

        rows: list[tuple[str, ...]] = []
        total_accrued = total_projected = 0.0
        for a in self._savings:
            row = [t.strong(a.name), dollar(a.balance), f'{a.apy:.2%}',
                   t.signed(signed_dollar(a.monthly_interest), a.monthly_interest)]
            if show_bank:
                row.insert(0, t.dim(a.bank))
            if INTEREST_PAYMENT_DAY is not None:
                _, next_date     = payment_dates(INTEREST_PAYMENT_DAY, today)
                accrued          = accrued_interest(a, INTEREST_PAYMENT_DAY, today)
                projected        = projected_next_payment(a, INTEREST_PAYMENT_DAY, today)
                total_accrued   += accrued
                total_projected += projected
                row += [signed_dollar(accrued), f'{signed_dollar(projected)} in {(next_date - today).days}d']
            rows.append(tuple(row))

        interest = sum(a.monthly_interest for a in self._savings)
        total = [t.strong('Total'), t.strong(dollar(sum(a.balance for a in self._savings))), '',
                 t.signed(signed_dollar(interest), interest)]
        if show_bank:
            total.insert(0, '')
        if INTEREST_PAYMENT_DAY is not None:
            total += [signed_dollar(total_accrued), signed_dollar(total_projected)]

        self._heading('Savings')
        self._table(columns, [*rows, RULE, tuple(total)])

    def _render_portfolio(self) -> None:
        t, o   = self._theme, self._overview()
        latest = closes_at(self._prices, self.holdings, -1)
        prior  = closes_at(self._prices, self.holdings, -2)
        since  = min((h.start_date for h in self.holdings.values()), default='—')
        self._heading('Portfolio', f'{dollar(o.portfolio_value)}  ·  since {since}')

        columns = [
            Column('Ticker', '<'), Column('Price', drop=3), Column('Value'), Column('Wt', drop=5),
            Column('Gain', drop=4), Column('Today $', drop=2),
            Column('1D'), Column('1W'), Column('1M'), Column('YTD'),
            Column('2Y', drop=6), Column('5Y', drop=7), Column('1M trend', '<', drop=1),
        ]
        rows: list[tuple[str, ...]] = []
        for ticker, h in self.holdings.items():
            name    = t.strong(ticker) + (t.dim(' *') if ticker in self.mutual_funds else '')
            returns = self._returns(ticker)
            cells   = [self._pct(returns[p]) for p in _PERIODS]
            if ticker not in latest:
                rows.append((name, 'n/a', 'n/a', '—', '—', '—', *cells, ''))
                continue
            value  = h.shares * latest[ticker]
            weight = value / o.portfolio_value if o.portfolio_value else 0.0
            today  = h.shares * (latest[ticker] - prior.get(ticker, latest[ticker]))
            gain   = (value - h.cost) / h.cost if h.cost > 0 else float('nan')
            rows.append((
                name, dollar(latest[ticker]), dollar(value), f'{weight:.0%}', self._pct(gain),
                t.signed(signed_dollar(today), today), *cells, self._spark(ticker),
            ))

        # Counted from purchase dates, so a period that began before you owned anything is n/a.
        perf     = performance_series(self._prices, self.holdings, self._transactions, self.benchmark)
        combined = {
            '1D':  o.day_change_pct,
            '1W':  period_return(perf, BRIEF_WINDOW_1W),
            '1M':  period_return(perf, BRIEF_WINDOW_1M),
            'YTD': ytd_return(perf, datetime.now().year),
            '2Y':  period_return(perf, BRIEF_WINDOW_2Y),
            '5Y':  period_return(perf, BRIEF_WINDOW_5Y),
        }
        rows += [RULE, (
            t.strong('Portfolio'), '', t.strong(dollar(o.portfolio_value)), '', self._pct(o.total_gain_pct),
            t.signed(signed_dollar(o.day_change), o.day_change),
            *(self._pct(combined[p]) for p in _PERIODS), '',
        )]
        if self.benchmark in self._prices.columns:
            bench = self._returns(self.benchmark)
            blank = ('',) * 5
            rows += [
                (t.dim(self.benchmark), *blank, *(self._pct(bench[p]) for p in _PERIODS), self._spark(self.benchmark)),
                (t.dim('Alpha'), *blank, *(self._pct(combined[p] - bench[p]) for p in _PERIODS), ''),
            ]
        self._table(columns, rows)

        if perf:
            start = date.fromisoformat(perf['dates'][0])
            mine  = perf['portfolio'][-1] / perf['portfolio'][0] - 1
            index = perf['benchmark'][-1] / perf['benchmark'][0] - 1
            print(f"\n  {t.dim(f'Since {start:%b} {start.day}, {start.year}')}  Portfolio {self._pct(mine)}"
                  f"  {t.dim('·')}  {self.benchmark} {self._pct(index)}  {t.dim('·')}  Alpha {self._pct(mine - index)}")
        if self.mutual_funds & set(self.holdings):
            print(t.dim('\n  * Mutual fund NAV updates after 4 PM ET, so it reflects the prior close.'))

    def _render_watchlist(self) -> None:
        t = self._theme
        latest = closes_at(self._prices, self.watchlist, -1)
        rows: list[tuple[str, ...]] = []
        for ticker, label in self.watchlist.items():
            returns        = self._returns(ticker)
            signal, reason = self._watchlist_signal(ticker)
            mark, sign     = _SIGNAL_MARK[signal]
            rows.append((
                t.strong(ticker), label, dollar(latest.get(ticker, float('nan'))),
                *(self._pct(returns[p]) for p in ('1D', '1W', '1M', '2Y', '5Y')),
                self._spark(ticker), t.signed(f'{mark} {signal.capitalize()}', sign), t.dim(reason),
            ))
        self._heading('Watchlist')
        self._table([
            Column('Ticker', '<'), Column('Company', '<', drop=3), Column('Price'),
            Column('1D'), Column('1W'), Column('1M'), Column('2Y', drop=4), Column('5Y', drop=5),
            Column('1M trend', '<', drop=1), Column('Signal', '<'), Column('Why', '<', drop=2),
        ], rows)

    def _render_global_markets(self) -> None:
        self._heading('Global markets', 'local currency')
        self._table(
            [Column('Index', '<'), Column('1D'), Column('1M trend', '<', drop=1), Column('Data', '<')],
            [(label, self._pct(self._period_return(ticker, BRIEF_WINDOW_1D)), self._spark(ticker),
              self._theme.dim(self._data_label(ticker))) for label, ticker in self.indices.items()],
        )

    def _render_risk(self) -> None:
        risk = self._risk_snapshot()
        if risk is None:
            return
        t      = self._theme
        lo, hi = risk['sharpe_ci']
        ci     = f'95% CI {lo:.2f} to {hi:.2f}' if np.isfinite(lo) else 'CI n/a'
        _, too_new = self._risk_weights()
        mix    = "today's mix" + (f" without {', '.join(too_new)}" if too_new else '')
        sample = ('trailing 1 year' if risk['sessions'] >= TRADING_DAYS_PER_YEAR
                  else f"only {risk['sessions']} trading days of shared history")
        self._heading('Risk', f'{mix}, {sample}')
        for name, value, detail in (
            ('Sharpe',       f"{risk['sharpe']:.2f}",       ci),
            ('Volatility',   f"{risk['volatility']:.1%}",   'annualized'),
            ('Max drawdown', f"{risk['max_drawdown']:.1%}", 'peak to trough'),
        ):
            print(f'  {name:<13} {t.strong(f"{value:>7}")}  {t.dim(detail)}')

    def _watchlist_signal(self, ticker: str) -> tuple[str, str]:
        return momentum_signal(
            self._period_return(ticker, BRIEF_WINDOW_1D),
            self._period_return(ticker, BRIEF_WINDOW_1W),
            self._period_return(ticker, BRIEF_WINDOW_1M),
            MOMENTUM_FLAT_BAND,
        )


def main() -> None:
    parser = argparse.ArgumentParser(prog='brief', description='Daily snapshot, then the web dashboard.')
    parser.add_argument('--no-open', action='store_true', help='Do not open a browser')
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)

    holdings = load_holdings(HOLDINGS_FILE)
    savings  = load_savings(SAVINGS_FILE)

    if not holdings and not savings:
        print(EMPTY)
        return

    brief = MorningBrief(
        holdings=holdings,
        indices=GLOBAL_INDICES,
        benchmark=BENCHMARK,
        risk_free_rate=RISK_FREE_RATE,
        watchlist=WATCHLIST,
        mutual_funds=MUTUAL_FUNDS,
        savings=savings,
        transactions=load_transactions(TRANSACTIONS_FILE),
        theme=detect(sys.stdout),
        width=terminal_width(sys.stdout),
    )
    try:
        brief.fetch()
    except ValueError as exc:
        sys.exit(f'  {exc}')
    brief.render()

    page = dashboard.build_html(dashboard.build_payload(closes=brief.closes))
    if args.no_open:
        print(f'  Dashboard → {page.as_uri()}\n')
    else:
        dashboard.open_page(page)


if __name__ == '__main__':
    main()
