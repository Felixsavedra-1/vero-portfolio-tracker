"""Entry point for `portfolio` and `python -m vero`."""

from __future__ import annotations

import os
import sys


def main() -> None:
    if sys.argv[1:2] == ['demo']:
        os.environ['VERO_DEFAULTS'] = '1'   # before vero.config loads, so the demo ignores your settings
    from vero.portfolio import main as run
    run()


if __name__ == '__main__':
    main()
