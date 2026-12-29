# Architecture

> Reference for contributors and curious readers. The user-facing intro is in [README.md](README.md); this document covers the module layout, data model, and design rationale.

## Commands

```bash
# Set up environment
python -m venv venv
source venv/bin/activate
pip install -e '.[dev]'

# Portfolio management
python portfolio.py buy    TICKER DOLLARS [--date YYYY-MM-DD] [--price P] [--notes "..."]
python portfolio.py sell   TICKER DOLLARS [--date YYYY-MM-DD] [--price P] [--notes "..."]
python portfolio.py show
python portfolio.py gains  [--ticker TICKER]
python portfolio.py history [--ticker TICKER] [--limit N]
python portfolio.py remove TICKER

# --date fetches the closing price on that day (weekends/holidays resolve to prior trading day).

# Savings accounts (shown at the top of morning_brief.py)
python portfolio.py savings set   NAME BALANCE [--apy RATE] [--bank NAME]  # --apy required on first create
python portfolio.py savings remove NAME
python portfolio.py savings interest                                       # accrued + projected per cycle

# Goals (progress bars in the dashboard; `goal show` measures the portfolio at cost, offline)
python portfolio.py goal set portfolio AMOUNT   # set total portfolio value target
python portfolio.py goal set savings AMOUNT     # set total savings target
python portfolio.py goal remove portfolio|savings
python portfolio.py goal show

# Daily snapshot (also builds and opens the dashboard)
python morning_brief.py

# Dashboard only
python portfolio.py dashboard [--no-open]

# Deep analysis (generates ~/.portfolio/portfolio_analysis.png)
python portfolio_analyzer.py

# Demo dashboard with synthetic data (for screenshots)
python generate_preview.py

# Run all tests
pytest tests/

# Run a single test file
pytest tests/test_ledger.py -v
```

## Architecture

The `vero` package installs two commands, `portfolio` and `brief`. Entry modules share support modules for data (`ledger.py`), prices (`prices.py`), math (`metrics.py`) and terminal output (`display.py`, `term.py`). Settings come from `~/.portfolio/config.toml`; a checkout may also use `config_local.py` (gitignored), which `config.toml` overrides.

```
portfolio-cli/
├── vero/                     # The installed package
│   ├── __main__.py           # Entry point; makes `demo` ignore personal settings
│   ├── portfolio.py          # CLI router — every `portfolio` command
│   ├── onboarding.py         # `init` and `import`: parsing, preview, confirmation
│   ├── morning_brief.py      # `brief` — daily snapshot, then the dashboard
│   ├── portfolio_analyzer.py # `analyze` — deep analysis + 6-panel chart
│   ├── dashboard.py          # Build and open the web dashboard
│   ├── dashboard.html        # Dashboard template (window.__DASH__ injected at runtime)
│   ├── demo.py               # `demo` — invented portfolio, offline, never touches ~/.portfolio
│   ├── ledger.py             # Data model, trades, undo and JSON I/O
│   ├── prices.py             # yfinance wrapper
│   ├── metrics.py            # Shared finance math
│   ├── display.py            # Terminal reports — pure functions
│   ├── term.py               # Terminal primitives (stdlib only)
│   ├── settings.py           # Validate config.toml and edit its watchlist
│   ├── config.py             # Defaults, then config_local.py, then config.toml
│   └── vendor/three.min.js   # Three.js r150 (MIT)
├── portfolio.py, morning_brief.py, portfolio_analyzer.py  # Launchers for a checkout
├── generate_preview.py, generate_preview_gif.py           # README images from demo.py
├── scripts/
│   ├── build_demo_site.py        # Public demo page; CI publishes it to GitHub Pages
│   └── capture_launch_gif.py     # README launch button, from the dashboard's own ring
├── pyproject.toml            # Dependencies, version and the `portfolio` / `brief` commands
└── tests/
```

## Data storage

All portfolio data lives in `~/.portfolio/`, not in the project directory.

```
~/.portfolio/
├── holdings.json                      # current positions (written by portfolio.py)
├── transactions.json                  # trade log (written by portfolio.py; `undo` and `remove` can delete entries)
├── savings.json                       # savings accounts with balance + APY (written by portfolio.py)
├── config.toml                        # optional settings (edited by the user and `portfolio watch`)
├── goals.json                         # portfolio and savings targets (written by portfolio.py)
├── dashboard.html                     # generated dashboard (written by dashboard.py / morning_brief.py)
├── three.min.js                       # copied from vendor/ with each dashboard build
├── watchlist_descriptions_cache.json  # Claude-rewritten company descriptions, 30-day TTL
└── portfolio_analysis.png             # chart output (written by portfolio_analyzer.py)
```

Data files are created automatically on first use. The repo contains no personal data.

### config.py

Single source of truth for paths, risk parameters, watchlist, and benchmark.

Exports: `DATA_DIR`, `HOLDINGS_FILE`, `TRANSACTIONS_FILE`, `SAVINGS_FILE`, `GOALS_FILE`, `TRADING_DAYS_PER_YEAR`, `RISK_FREE_RATE`, `TRANSACTION_COST`, `BENCHMARK`, `WATCHLIST`, `MUTUAL_FUNDS`, `GLOBAL_INDICES`, `BRIEF_TIMEZONE`, `BRIEF_WINDOW_{1D,1W,1M}`, `MOMENTUM_FLAT_BAND`, `RISK_MIN_OBSERVATIONS`, `INTEREST_PAYMENT_DAY`.

### metrics.py

Pure financial-math functions, no I/O. Shared by the brief, the dashboard and `portfolio_analyzer.py`, so both interfaces report the same numbers.

- `annualized_sharpe(returns, rf)` — daily returns × 252 conventions
- `sharpe_ci(returns, sharpe, alpha=0.05)` — Lo (2002) asymptotic CI
- `max_drawdown(cumulative)` — peak-to-trough on a cumulative-return series
- `risk_snapshot(returns, rf, min_obs)` — up to a trailing year of `{sharpe, sharpe_ci, volatility, max_drawdown, sessions}`, `None` if history is insufficient
- `trading_calendar(closes, benchmark)` — the benchmark's sessions. Crypto trades on weekends and foreign indices on US holidays; annualizing those extra rows at 252/year understates volatility
- `portfolio_returns(closes, weights, calendar)` — fixed-weight daily returns on that calendar
- `share_history(holdings, transactions, calendar)` — shares owned at each session's close. The trade log supplies dates; counts are scaled to the shares held now
- `performance_series(closes, holdings, transactions, benchmark)` — time-weighted growth of current holdings, each counted from its purchase. Deposits are not gains. Tickers no longer held are excluded
- `period_return(perf, sessions)` / `ytd_return(perf, year)` — NaN when nothing was owned for the whole period
- `overview(holdings, prices, prev_prices, savings)` — net worth, day change and gain. Holdings without a quote are excluded and named in `unpriced`

### dashboard.py

Builds and opens the portfolio dashboard. `assemble(...)` is a pure function that turns prices and ledger data into the page's dict; the demo uses it too. `build_payload(closes=None)` loads the user's data, downloads prices once and calls it. `build_html(payload, out=OUT_FILE)` injects it into `dashboard.html` as `window.__DASH__`, copies Three.js alongside, and writes the page.

`morning_brief.main()` passes the closes it already downloaded.

**`dashboard.html`** — net worth strip, Three.js 3D ring charts, portfolio-vs-benchmark chart with a keyboard-accessible crosshair, risk panel, animated sparklines, watchlist with hover tooltips (description + sector) and click-to-analyze (returns, annualized vol, max drawdown, switchable price chart computed in-browser), portfolio + savings goal progress bars. Data is fully injected at build time; no server or network required. One shared `Loop` drives every ambient animation with frame-rate-independent easing and skips anything off screen. Slice colors are stored per ticker or account, so reordering never repaints them.

### ledger.py

Data model and all JSON I/O. Nothing else reads or writes the JSON files.

**`Holding` dataclass:** `ticker`, `shares` (float — fractional), `cost` (cumulative cost basis), `first_purchase` (ISO 8601 datetime), `label`. Exposes `avg_cost_per_share` and `start_date` (backward-compat property, returns `first_purchase[:10]`).

**`Transaction` dataclass:** `id`, `timestamp` (ISO 8601 full datetime), `action` (`"buy"` | `"sell"`), `ticker`, `shares`, `dollars`, `price`, `realized_pnl` (None on buys, float on sells), `notes`.

**`SavingsAccount` dataclass:** `name`, `balance` (float), `apy` (decimal, e.g. `0.04`), `bank` (str). Exposes `monthly_interest` property (`balance * apy / 12`).

**Trades:** `new_trade` validates, `apply_trade` updates holdings (average cost on sells), `undo_last` reverses the newest entry and refuses if holdings and log disagree, `save_ledger` writes both files together. `buy`, `sell`, `init` and `import` all use these.

**I/O functions:** `load_holdings`, `save_holdings`, `load_transactions`, `load_savings`, `save_savings` — all use atomic `.tmp` → rename writes. `load_holdings` and `load_transactions` normalize legacy field names (`start_date` → `first_purchase`, `date` → `timestamp`, `type` → `action`) and coerce NaN shares/price to 0.0.

**Weights:** `cost_basis_weights(holdings)` — no price data needed.

### prices.py

The only module that calls yfinance.

- `fetch_price(ticker)` — single ticker, raises `PriceFetchError` on failure
- `fetch_prices_batch(tickers)` — batch close prices in one network call
- `fetch_closes(tickers, start=None, end=...)` — daily closes for every ticker as one DataFrame, about five years by default
- `history_windows(series)` / `history_dates(series)` — pure slicing into `1W…5Y` windows; a window of n returns has n + 1 closes and is empty when history is too short
- `fetch_historical_price(ticker, date_str)` — closing price on/near a date (weekends fall back to prior trading day)
- `fetch_watchlist_info(tickers)` — `{description, sector}`; descriptions rewritten by Claude (haiku-4-5) only when `ai_descriptions = true` and `ANTHROPIC_API_KEY` is set, cached 30 days in `~/.portfolio/watchlist_descriptions_cache.json`
- `fetch_profile(ticker)` — `(name, currency)`, falls back to the ticker and `''` on any failure
- `fetch_us_label(ticker)` — `(name, verified)`; raises for tickers not priced in US dollars, since totals are plain sums

### display.py

Pure formatting functions — no network calls, no file I/O. Each function takes data structures and returns a formatted string.

Every renderer takes `theme=PLAIN, width=None`: plain and unbounded by default, styled and fitted when the caller passes the live terminal's settings.

- `render_overview(overview)` — net worth headline used by the brief.
- `render_goals(goals, invested, savings_total)` — goal progress bars, no network.
- `render_holdings(holdings, prices)` — current portfolio table with live P&L and weights. Weights are computed against the pre-calculated total portfolio value, not a running partial sum.
- `render_gains(transactions, holdings, prices, ticker=None)` — realized gains (from stored `realized_pnl` on SELL transactions) + unrealized gains (live prices). Optional `ticker` filter.
- `render_history(transactions, ticker=None, limit=None)` — transaction log, newest first.

### term.py

Standard-library terminal primitives. `detect(stream)` returns an immutable `Theme`: 24-bit color, 256-color fallback, or plain when piped, under `NO_COLOR`, or with `TERM=dumb`. `table(columns, rows, theme, width)` aligns by visible width and drops optional columns (highest `Column.drop` first) until the table fits. `confirm(prompt, question)` is the shared yes/no prompt.

### portfolio.py

CLI router. Business logic lives in `ledger`, `prices` and `display`; commands parse arguments, call those modules and print the result. `LedgerError`, `PriceFetchError` and `SettingsError` become one-line messages in `main()`.

**`buy`** — opens a new position or adds to an existing one (no separate `add` command). Fetches live price unless `--price` is given. Computes `shares = dollars / price`.

**`sell`** — reduces a position using the average cost method: `cost_sold = (shares_sold / total_shares) * total_cost`, `realized_pnl = proceeds - cost_sold`. Fully closes the position if shares drop below 1e-9.

**`_resolve_price(ticker, explicit)`** — returns `explicit` if given, otherwise calls `fetch_price` and prints the fetched price inline.

### morning_brief.py

`MorningBrief` class with a `main()` entry point. Prints a terminal-formatted daily snapshot: net worth, current portfolio value (shares × price), per-holding 1D/1W/1M/YTD returns with dollar P&L, alpha vs. SPY, global index moves, watchlist momentum signals, and a trailing 1-year risk snapshot.

**Pipeline:** `fetch()` → one `fetch_closes` call for all tickers; `render()` → formats and prints to stdout.

`main()` also builds the dashboard, passing `closes` so prices are not downloaded twice. Portfolio totals and alpha come from `performance_series`, so a period that began before the first purchase shows `n/a`. The risk section instead describes today's mix, including prices from before it was bought.

Mutual fund tickers (set via `MUTUAL_FUNDS` in config) are flagged `*` — NAV lags by one business day.

### portfolio_analyzer.py

Four layers, top to bottom:

1. **Data model** — frozen dataclasses: `AssetMetrics`, `RollingMetrics`, `AnalysisResult`.
2. **Pure compute** — `compute_asset_metrics(returns, rf)`, `compute_rolling_metrics(...)`, and `compute_analysis(returns, weights, benchmark, rf, transaction_cost, rolling_window) -> AnalysisResult`. No I/O — take a returns DataFrame, return a frozen dataclass. Directly unit-testable with synthetic data.
3. **Pure render** — `print_results(result)` and `plot_dashboard(result, output_path)` depend only on the dataclass.
4. **Prices** — `fetch_returns(weights, benchmark, start)` downloads through `prices.py`, aligns to the benchmark's sessions and leaves out holdings with too little history. `main()` names them and runs the layers above.

Metrics: CAGR, arithmetic annual return, volatility, Sharpe ratio with Lo (2002) 95% CI, total return, max drawdown — for the portfolio, benchmark, and each holding individually.

## Design notes

- Risk-free rate defaults to 4.5%; override with `risk_free_rate` in `~/.portfolio/config.toml`.
- Fractional shares are stored as native Python floats — no special encoding.
- `realized_pnl` is written to the transaction log at sell time (average cost method). `gains` reads it directly — no log replay needed.
- All test suites are network-free: data is injected directly into instance attributes or passed as plain dicts, bypassing all fetch calls.
- Anything public (demo page, README images) is built with `VERO_DEFAULTS=1`, so `config.py` skips `config_local.py` and `config.toml`. `tests/test_demo_site.py` fails if a private file reaches the page.
