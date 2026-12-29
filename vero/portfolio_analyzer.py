"""portfolio_analyzer.py — Deep analysis: CAGR, Sharpe (Lo 2002 CI), volatility, max drawdown."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.axes import Axes

from vero.config import (
    BENCHMARK, DATA_DIR, HOLDINGS_FILE, RISK_FREE_RATE, RISK_MIN_OBSERVATIONS, TRADING_DAYS_PER_YEAR, TRANSACTION_COST,
)
from vero.display import EMPTY
from vero.ledger import load_holdings
from vero.metrics import (
    annualized_sharpe, cost_basis_weights, max_drawdown, sharpe_ci, split_by_history, trading_calendar,
)
from vero.prices import PriceFetchError, fetch_closes

CHART_FILE         = DATA_DIR / 'portfolio_analysis.png'
_STYLE             = ['seaborn-v0_8', 'seaborn-v0_8-notebook', 'seaborn-v0_8-whitegrid']
_MARKER_SCALE      = 1000
_ANNOTATION_MARGIN = 1.2


@dataclass(frozen=True)
class AssetMetrics:
    annual_return:            float
    annual_return_arithmetic: float
    annual_volatility:        float
    sharpe_ratio:             float
    sharpe_ci:                tuple[float, float]  # (low, high), Lo (2002) 95% CI
    total_return:             float
    max_drawdown:             float
    cumulative_returns:       pd.Series


@dataclass(frozen=True)
class RollingMetrics:
    window:              int
    portfolio_sharpe:    pd.Series
    benchmark_sharpe:    pd.Series
    portfolio_drawdown:  pd.Series
    benchmark_drawdown:  pd.Series


@dataclass(frozen=True)
class AnalysisResult:
    portfolio:         AssetMetrics
    benchmark:         AssetMetrics
    individual_assets: dict[str, AssetMetrics]
    weights:           dict[str, float]
    benchmark_ticker:  str
    risk_free_rate:    float
    transaction_cost:  float
    rolling:           RollingMetrics | None = None


def compute_asset_metrics(returns: pd.Series, risk_free_rate: float) -> AssetMetrics:
    returns = returns.dropna()
    if returns.empty:
        raise ValueError("Insufficient return observations to compute metrics.")
    cumulative   = (1 + returns).cumprod()
    total_return = float(cumulative.iloc[-1] - 1)
    num_years    = len(returns) / TRADING_DAYS_PER_YEAR
    if num_years > 0 and total_return >= -1:
        cagr = (1 + total_return) ** (1 / num_years) - 1
    else:
        cagr = float('nan')
    sharpe = annualized_sharpe(returns, risk_free_rate)
    return AssetMetrics(
        annual_return            = cagr,
        annual_return_arithmetic = float(returns.mean() * TRADING_DAYS_PER_YEAR),
        annual_volatility        = float(returns.std(ddof=1) * np.sqrt(TRADING_DAYS_PER_YEAR)),
        sharpe_ratio             = sharpe,
        sharpe_ci                = sharpe_ci(returns, sharpe),
        total_return             = total_return,
        max_drawdown             = max_drawdown(cumulative),
        cumulative_returns       = cumulative,
    )


def compute_rolling_metrics(
    portfolio_returns: pd.Series,
    benchmark_returns: pd.Series,
    risk_free_rate: float,
    window: int = TRADING_DAYS_PER_YEAR,
) -> RollingMetrics:
    def sharpe(r: pd.Series) -> pd.Series:
        ann_mean = r.rolling(window).mean() * TRADING_DAYS_PER_YEAR
        ann_std  = r.rolling(window).std(ddof=1) * np.sqrt(TRADING_DAYS_PER_YEAR)
        return (ann_mean - risk_free_rate) / ann_std

    def drawdown(r: pd.Series) -> pd.Series:
        cum     = (1 + r).cumprod()
        peak    = cum.cummax()
        return (cum - peak) / peak

    return RollingMetrics(
        window             = window,
        portfolio_sharpe   = sharpe(portfolio_returns),
        benchmark_sharpe   = sharpe(benchmark_returns),
        portfolio_drawdown = drawdown(portfolio_returns),
        benchmark_drawdown = drawdown(benchmark_returns),
    )


def compute_analysis(
    returns: pd.DataFrame,
    weights: dict[str, float],
    benchmark: str,
    risk_free_rate: float,
    transaction_cost: float = 0.0,
    rolling_window: int | None = TRADING_DAYS_PER_YEAR,
) -> AnalysisResult:
    """`returns` needs a column for every holding and the benchmark, with no missing values."""
    if returns.empty:
        raise ValueError(
            "Not enough shared price history to analyze yet. Try again in a few days."
        )
    missing = (set(weights) | {benchmark}) - set(returns.columns)
    if missing:
        raise ValueError(f"Returns DataFrame is missing columns: {sorted(missing)}")

    portfolio_returns = returns[list(weights)].mul(pd.Series(weights), axis=1).sum(axis=1)
    benchmark_returns = returns[benchmark]

    # Models a single buy-and-hold entry: the cost is taken once, from the first day's return.
    portfolio_input = portfolio_returns.copy()
    if transaction_cost > 0:
        portfolio_input.iloc[0] = (1 + portfolio_input.iloc[0]) * (1 - transaction_cost) - 1

    rolling = (
        compute_rolling_metrics(portfolio_returns, benchmark_returns, risk_free_rate, rolling_window)
        if rolling_window is not None and rolling_window > 0 else None
    )

    return AnalysisResult(
        portfolio         = compute_asset_metrics(portfolio_input, risk_free_rate),
        benchmark         = compute_asset_metrics(benchmark_returns, risk_free_rate),
        individual_assets = {t: compute_asset_metrics(returns[t], risk_free_rate) for t in weights},
        weights           = dict(weights),
        benchmark_ticker  = benchmark,
        risk_free_rate    = risk_free_rate,
        transaction_cost  = transaction_cost,
        rolling           = rolling,
    )


def print_results(result: AnalysisResult) -> None:
    def fmt(val: float, fmt_str: str) -> str:
        return "n/a" if pd.isna(val) else fmt_str.format(val)

    bench_name = result.benchmark_ticker
    print("\nSummary")
    print('─' * 64)
    print(f"{'Metric':<26} {'Portfolio':>12} {bench_name:>12} {'Diff':>12}")
    print('─' * 64)

    metrics_map = [
        ('Annual Return (CAGR)',       'annual_return',            '{:.2%}'),
        ('Annual Return (Arithmetic)', 'annual_return_arithmetic', '{:.2%}'),
        ('Annual Volatility',          'annual_volatility',        '{:.2%}'),
        ('Sharpe Ratio',               'sharpe_ratio',             '{:.3f}'),
        ('Total Return',               'total_return',             '{:.2%}'),
        ('Max Drawdown',               'max_drawdown',             '{:.2%}'),
    ]
    for label, attr, value_fmt in metrics_map:
        port  = getattr(result.portfolio, attr)
        bench = getattr(result.benchmark, attr)
        diff  = port - bench
        print(f"{label:<26} {fmt(port, value_fmt):>12} "
              f"{fmt(bench, value_fmt):>12} {fmt(diff, value_fmt):>12}")

    sharpe_diff = result.portfolio.sharpe_ratio - result.benchmark.sharpe_ratio
    print(f"\nSharpe vs {bench_name}: {sharpe_diff:+.3f}")

    pl, ph = result.portfolio.sharpe_ci
    bl, bh = result.benchmark.sharpe_ci
    print("\nSharpe Ratio 95% CI (Lo 2002):")
    print(f"  {'Portfolio:':<16} [{pl:.3f}, {ph:.3f}]")
    print(f"  {bench_name + ':':<16} [{bl:.3f}, {bh:.3f}]")

    if result.transaction_cost > 0:
        print(f"\nTransaction cost: {result.transaction_cost:.2%} one-way entry — "
              "portfolio metrics reflect net-of-cost returns.")

    print("\nAssets")
    print('─' * 64)
    print(f"{'Ticker':<10} {'Weight':>10} {'Return':>15} {'Volatility':>12} {'Sharpe':>10}")
    print('─' * 64)
    for ticker, m in result.individual_assets.items():
        weight = result.weights[ticker]
        print(f"{ticker:<10} {weight:>9.1%} {m.annual_return:>14.2%} "
              f"{m.annual_volatility:>11.2%} {m.sharpe_ratio:>10.3f}")


def _plot_cumulative(ax: Axes, result: AnalysisResult) -> None:
    p = result.portfolio.cumulative_returns
    b = result.benchmark.cumulative_returns
    ax.plot(p.index, (p - 1) * 100, label='Portfolio', linewidth=2, color='#2E86AB')
    ax.plot(b.index, (b - 1) * 100, label=result.benchmark_ticker,
            linewidth=2, color='#A23B72', linestyle='--')
    ax.set_title('Cumulative Returns', fontweight='bold')
    ax.set_ylabel('Return (%)')
    ax.legend()


def _plot_risk_return(ax: Axes, result: AnalysisResult) -> None:
    rf_pct = result.risk_free_rate * 100
    for ticker, m in result.individual_assets.items():
        ax.scatter(m.annual_volatility * 100, m.annual_return * 100,
                   s=result.weights[ticker] * _MARKER_SCALE, alpha=0.6, label=ticker)
    ax.scatter(result.portfolio.annual_volatility * 100,
               result.portfolio.annual_return * 100,
               s=300, marker='*', color='gold', edgecolors='black',
               linewidth=2, label='Portfolio', zorder=5)
    ax.scatter(result.benchmark.annual_volatility * 100,
               result.benchmark.annual_return * 100,
               s=300, marker='D', color='red', edgecolors='black',
               linewidth=2, label=result.benchmark_ticker, zorder=5)
    ax.scatter(0, rf_pct, s=200, marker='^', color='#2CA02C', edgecolors='black',
               linewidth=1.5, label=f'Risk-Free ({result.risk_free_rate:.1%})', zorder=5)
    bench_vol = result.benchmark.annual_volatility * 100
    bench_ret = result.benchmark.annual_return * 100
    if bench_vol > 0:
        max_vol = max(m.annual_volatility * 100 for m in result.individual_assets.values()) * _ANNOTATION_MARGIN
        slope   = (bench_ret - rf_pct) / bench_vol
        cml_x   = np.linspace(0, max(max_vol, bench_vol * _ANNOTATION_MARGIN), 100)
        ax.plot(cml_x, rf_pct + slope * cml_x, color='#2CA02C',
                linewidth=1, linestyle=':', alpha=0.7, label='CML')
    ax.set_title('Risk-Return Profile', fontweight='bold')
    ax.set_xlabel('Volatility (Annual %)')
    ax.set_ylabel('CAGR (%)')
    ax.legend(loc='best')


def _plot_sharpe(ax: Axes, result: AnalysisResult) -> None:
    sharpe_data = {
        'Portfolio':              result.portfolio.sharpe_ratio,
        result.benchmark_ticker:  result.benchmark.sharpe_ratio,
    }
    cis = {
        'Portfolio':              result.portfolio.sharpe_ci,
        result.benchmark_ticker:  result.benchmark.sharpe_ci,
    }
    best   = max(sharpe_data.values())
    colors = ['#2E86AB' if v == best else '#A23B72' for v in sharpe_data.values()]
    bars = ax.bar(list(sharpe_data.keys()), list(sharpe_data.values()), color=colors, alpha=0.7)
    for i, key in enumerate(sharpe_data):
        ci_lo, ci_hi = cis[key]
        sr           = sharpe_data[key]
        if np.isfinite(ci_lo) and np.isfinite(ci_hi):
            ax.errorbar(i, sr, yerr=[[sr - ci_lo], [ci_hi - sr]],
                        fmt='none', color='black', capsize=6, capthick=1.5, linewidth=1.5)
    ax.set_title('Sharpe Ratio with 95% CI (Lo 2002)', fontweight='bold')
    ax.set_ylabel('Sharpe Ratio')
    ax.axhline(y=0, color='black', linestyle='-', linewidth=0.5)
    for bar in bars:
        height       = bar.get_height()
        va, offset   = ('bottom', 0.02) if height >= 0 else ('top', -0.02)
        ax.text(bar.get_x() + bar.get_width() / 2., height + offset,
                f'{height:.3f}', ha='center', va=va, fontweight='bold')


def _plot_allocation(ax: Axes, result: AnalysisResult) -> None:
    weights = list(result.weights.values())
    labels  = [f"{t}\n({w:.1%})" for t, w in result.weights.items()]
    cmap    = plt.get_cmap('Set3')
    colors  = [cmap(i) for i in range(len(result.weights))]
    ax.pie(weights, labels=labels, autopct='', colors=colors, startangle=90)
    ax.set_title('Portfolio Allocation', fontweight='bold')


def _plot_rolling_sharpe(ax: Axes, result: AnalysisResult) -> None:
    r = result.rolling
    if r is None:
        return
    ax.plot(r.portfolio_sharpe.index, r.portfolio_sharpe,
            label='Portfolio', linewidth=1.5, color='#2E86AB')
    ax.plot(r.benchmark_sharpe.index, r.benchmark_sharpe,
            label=result.benchmark_ticker, linewidth=1.5, color='#A23B72', linestyle='--')
    ax.axhline(y=0, color='black', linestyle='-', linewidth=0.5)
    ax.axhline(y=1, color='gray',  linestyle=':', linewidth=0.8, alpha=0.7)
    ax.set_title(f'Rolling Sharpe Ratio ({r.window // TRADING_DAYS_PER_YEAR}Y window)',
                 fontweight='bold')
    ax.set_ylabel('Sharpe Ratio')
    ax.legend()


def _plot_drawdown(ax: Axes, result: AnalysisResult) -> None:
    r = result.rolling
    if r is None:
        return
    p = r.portfolio_drawdown * 100
    b = r.benchmark_drawdown * 100
    ax.fill_between(p.index, p, 0, alpha=0.4, color='#2E86AB')
    ax.fill_between(b.index, b, 0, alpha=0.3, color='#A23B72')
    ax.plot(p.index, p, color='#2E86AB', linewidth=1, label='Portfolio')
    ax.plot(b.index, b, color='#A23B72', linewidth=1, linestyle='--',
            label=result.benchmark_ticker)
    ax.set_title('Underwater Chart (Drawdown from Peak)', fontweight='bold')
    ax.set_ylabel('Drawdown (%)')
    ax.legend()


def plot_dashboard(result: AnalysisResult, output_path: Path) -> None:
    plt.style.use(_STYLE)
    fig, axes = plt.subplots(3, 2, figsize=(16, 18))
    fig.suptitle('Vero — Analysis Dashboard', fontsize=16, fontweight='bold')

    _plot_cumulative   (axes[0, 0], result)
    _plot_risk_return  (axes[0, 1], result)
    _plot_sharpe       (axes[1, 0], result)
    _plot_allocation   (axes[1, 1], result)
    if result.rolling is not None:
        _plot_rolling_sharpe(axes[2, 0], result)
        _plot_drawdown      (axes[2, 1], result)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    plt.tight_layout(rect=(0, 0, 1, 0.96))
    plt.savefig(output_path, dpi=300, bbox_inches='tight')
    plt.close(fig)


def align_prices(prices: pd.DataFrame, benchmark: str) -> pd.DataFrame:
    """Fill short gaps, then keep the benchmark's sessions so crypto weekends land on Monday."""
    calendar = trading_calendar(prices, benchmark)   # before filling, which would hide closures
    return prices.ffill(limit=5).reindex(calendar)   # 5 rows covers a weekend plus a holiday


def fetch_returns(
    weights: dict[str, float], benchmark: str, start: str | None,
) -> tuple[pd.DataFrame, dict[str, float], list[str]]:
    """
    Daily returns on shared sessions, the weights they cover, and the holdings left out as too new.

    Every column needs the same dates, so one recent listing would otherwise shorten the whole analysis.
    """
    prices  = fetch_closes(list(dict.fromkeys([*weights, benchmark])), start, end=date.today().isoformat())
    missing = [t for t in [*weights, benchmark] if t not in prices.columns or prices[t].isna().all()]
    if missing:
        raise PriceFetchError(f"No price history for {', '.join(dict.fromkeys(missing))}. Check your connection, "
                              'or try again tomorrow if you bought today.')
    kept, too_new = split_by_history(prices, weights, trading_calendar(prices, benchmark), RISK_MIN_OBSERVATIONS)
    if not kept:   # everything was bought recently, so a short sample is all there is
        kept, too_new = weights, []
    total   = sum(kept.values())
    aligned = align_prices(prices[list(dict.fromkeys([*kept, benchmark]))], benchmark)
    returns = aligned.dropna().pct_change().dropna()
    return returns, {t: w / total for t, w in kept.items()} if too_new else kept, too_new


def main() -> None:
    holdings = load_holdings(HOLDINGS_FILE)
    if not holdings:
        print(EMPTY)
        return
    weights = cost_basis_weights(holdings)
    if not weights:
        sys.exit('Your holdings have no recorded cost, so there is nothing to weigh.')

    start = min((h.start_date for h in holdings.values() if h.start_date), default=None)
    try:
        returns, weights, too_new = fetch_returns(weights, BENCHMARK, start)
        result = compute_analysis(returns, weights, BENCHMARK, RISK_FREE_RATE, TRANSACTION_COST)
    except ValueError as exc:
        sys.exit(str(exc))
    if too_new:
        print(f"\nLeft out, too little price history: {', '.join(too_new)}")
    if len(returns) < TRADING_DAYS_PER_YEAR:
        print(f'\nBased on only {len(returns)} trading days of shared history.')
    print_results(result)
    plot_dashboard(result, CHART_FILE)
    print(f'\nChart saved to {CHART_FILE}')


if __name__ == "__main__":
    main()
