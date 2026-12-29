# Contributing

Bug reports are as useful as code. Please don't include your real holdings or amounts; `portfolio demo` or made-up numbers are enough.

## Set up

```bash
python3 -m venv venv
source venv/bin/activate
pip install -e ".[dev]"
pytest tests/
mypy .
```

`python portfolio.py ...` and `python morning_brief.py` run the code from the checkout. They use the real `~/.portfolio/`, so set `HOME` to an empty folder when testing commands that save data.

## Guidelines

- Tests never use the network or `~/.portfolio/`.
- Only `vero/prices.py` fetches prices. Only `vero/ledger.py` reads or writes portfolio data.
- Anything that adds a trade goes through `apply_trade` and `save_ledger`, so holdings and the trade log stay in step.
- Tell the user what went wrong and what to do next, in one line.

[ARCHITECTURE.md](ARCHITECTURE.md) explains how the modules fit together.

The README images and the public demo page contain only invented numbers. `scripts/build_demo_site.py` builds the page. `generate_preview_gif.py` records the README GIF and `scripts/capture_launch_gif.py` the launch button; they need Playwright, ffmpeg, gifsicle and gifski.
