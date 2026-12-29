# Vero Portfolio Tracker

<p align="center">
  <img src="docs/dashboard-preview.gif" width="100%" alt="Typing brief in a terminal prints net worth, savings, holdings, a watchlist and risk. The dashboard then opens over it, showing 3D allocation rings, performance against the S&P 500, the watchlist and one company's price chart">
</p>

<p align="center">
  <a href="https://github.com/Felixsavedra-1/vero-portfolio-tracker/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/Felixsavedra-1/vero-portfolio-tracker/ci.yml?branch=main&style=flat-square&label=tests&labelColor=0A0A0B" alt="Test status"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python_3.11+-0A0A0B?style=flat-square&logo=python" alt="Python 3.11 or newer"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0A0A0B?style=flat-square&labelColor=0A0A0B" alt="MIT license"></a>
</p>

<p align="center">
  <a href="https://felixsavedra-1.github.io/vero-portfolio-tracker/"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/launch.gif"><img src="docs/launch-light.gif" width="102" alt="Launch the live demo"></picture><br>
  <picture><source media="(prefers-color-scheme: dark)" srcset="docs/launch-text.svg"><img src="docs/launch-text-light.svg" width="220" alt="click to launch"></picture></a><br>
  <sub>live demo and setup guide</sub>
</p>

- **Terminal:** `brief` prints your net worth, savings, returns, watchlist and risk, then opens the dashboard.
- **Dashboard:** the same portfolio in 3D, compared with the S&P 500 from the day you bought each holding.
- **Private:** no account, bank login or tracking. Your holdings and amounts stay on your computer.

## Quick start

Open the [live page](https://felixsavedra-1.github.io/vero-portfolio-tracker/), or install it yourself with [pipx](https://pipx.pypa.io/stable/installation/):

```bash
pipx install git+https://github.com/Felixsavedra-1/vero-portfolio-tracker.git

portfolio init    # add your investments; nothing is saved until you confirm
brief             # terminal report, then the dashboard
```

## Details

<details>
<summary><b>Commands</b></summary>

<br>

| Command | What it does |
|:---|:---|
| `brief [--no-open]` | Daily brief, then the dashboard |
| `portfolio demo` | Look around with invented data |
| `portfolio init` | Set up step by step; adds to existing data |
| `portfolio import FILE [--dry-run]` | Add many holdings from a CSV file |
| `portfolio buy TICKER DOLLARS` | Record a purchase at the current price |
| `portfolio sell TICKER DOLLARS` | Record a sale |
| `portfolio undo` | Reverse the last recorded trade |
| `portfolio remove TICKER` | Remove a holding entered by mistake |
| `portfolio show` | Holdings with profit and loss |
| `portfolio gains [--ticker T]` | Realized and unrealized gains |
| `portfolio history [--ticker T] [--limit N]` | Recorded trades |
| `portfolio watch add\|remove\|list` | Companies to follow without owning |
| `portfolio savings set NAME BALANCE --apy RATE` | Add or update a savings account |
| `portfolio savings rename\|remove\|interest` | Manage accounts and see interest |
| `portfolio goal set portfolio\|savings AMOUNT` | Set a target; also `goal show`, `goal remove` |
| `portfolio dashboard [--no-open]` | Dashboard only |
| `portfolio analyze` | Deep analysis, with a chart saved to `~/.portfolio/` |

`buy` and `sell` record what you did. They never place an order. Both accept `--shares N` instead of dollars, `--date YYYY-MM-DD` to use that day's closing price, `--price P`, and `--notes "..."`.

</details>

<details>
<summary><b>Adding your investments</b></summary>

<br>

`portfolio init` asks for one holding at a time. To add many at once, use a CSV file:

```bash
portfolio import --template > holdings.csv    # fill this in
portfolio import holdings.csv                 # check the preview, then confirm
```

```csv
ticker,shares,cost,date,notes
AAPL,10,1500.00,2024-01-15,
VOO,2.5,1050.00,2024-03-01,first purchase
```

`cost` is the total you paid for those shares, not the price of one. `date` is `YYYY-MM-DD`. `notes` is optional. Use one row per purchase.

Every row is checked before anything is saved. If one row has a problem, nothing is imported and you see the line number. Add `--dry-run` to check a file without being asked to save.

After that, record trades as you make them. `buy` and `sell` never place an order.

```bash
portfolio buy AAPL 500
portfolio sell AAPL --shares 2
portfolio undo
```

</details>

<details>
<summary><b>Settings and updates</b></summary>

<br>

Everything works without settings. To change something, create `~/.portfolio/config.toml`:

```toml
benchmark = "VOO"
risk_free_rate = 0.045
interest_payment_day = 1

[watchlist]
JPM = "JPMorgan"
"BRK-B" = "Berkshire Hathaway"
```

| Setting | Default | Meaning |
|:---|:---|:---|
| `benchmark` | `"SPY"` | What your portfolio is compared with |
| `risk_free_rate` | `0.045` | Yearly rate used in the Sharpe ratio |
| `timezone` | `"America/New_York"` | Time shown in the brief |
| `interest_payment_day` | off | Day of the month your savings pay interest, 1 to 28 |
| `mutual_funds` | `[]` | Funds to mark `*`, because their prices update a day late |
| `ai_descriptions` | `false` | Claude-written company summaries. Needs `ANTHROPIC_API_KEY` and `pipx inject vero-portfolio anthropic` |

Keep `[watchlist]` last. `portfolio watch` edits it for you.

To update, back up or uninstall:

```bash
pipx upgrade vero-portfolio
cp -r ~/.portfolio ~/portfolio-backup
pipx uninstall vero-portfolio
```

Uninstalling leaves your data in `~/.portfolio/`.

</details>

<details>
<summary><b>Privacy, data and limits</b></summary>

<br>

Your holdings, amounts and savings stay in `~/.portfolio/` on your computer. There is no account, tracking or server.

Vero needs the internet for prices. It sends:

- **To Yahoo Finance:** the ticker symbols you own or watch, and the dates needed. Never share counts or amounts.
- **To Anthropic, only if you turn on `ai_descriptions`:** watchlist tickers with their public company description, sector and price returns.

The live demo and every image here use real company names with invented numbers.

- **You enter trades yourself.** Vero does not connect to banks or brokers.
- **US dollars only.** Investments priced in another currency are refused, not converted.
- **Prices come from Yahoo Finance** through [yfinance](https://github.com/ranaroussi/yfinance), which is intended for personal use. They can be delayed, missing or wrong.
- **Dividends, stock splits and taxes are not recorded.** Enter share counts as they are today, after any splits.
- This is not financial advice.

To work on the code, see [CONTRIBUTING.md](CONTRIBUTING.md) and [ARCHITECTURE.md](ARCHITECTURE.md).

</details>

---

<p align="center">
  <img src="VRcompany.png" width="250" alt="Vedra Research">
</p>
