"""term.py — Terminal styling primitives: colour, bars, sparklines, tables. Standard library only."""

from __future__ import annotations

import math
import os
import re
import shutil
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, TextIO

_ANSI   = re.compile(r'\033\[[0-9;]*m')
_BLOCKS = '▁▂▃▄▅▆▇█'
_EIGHTHS = ' ▏▎▍▌▋▊▉'
_GUTTER = '  '
_INDENT = '  '

ColorDepth = Literal[0, 8, 24]
Prompt     = Callable[[str], str]

# role -> (24-bit RGB, nearest xterm-256 index). Mirrors the dashboard's CSS tokens.
_ROLES: dict[str, tuple[tuple[int, int, int], int]] = {
    'pos':    ((111, 207, 155), 79),
    'neg':    ((236, 122, 104), 209),
    'accent': ((217, 88, 63), 167),
    'text':   ((230, 225, 220), 254),
    'dim':    ((170, 163, 154), 248),
    'rule':   ((92, 86, 80), 240),
}


@dataclass(frozen=True)
class Theme:
    """Immutable styling policy. `depth` 0 emits plain text, so renderers stay pure."""
    depth: ColorDepth = 0

    def paint(self, text: str, role: str, bold: bool = False) -> str:
        if not self.depth or not text:
            return text
        (r, g, b), index = _ROLES[role]
        color = f'38;2;{r};{g};{b}' if self.depth == 24 else f'38;5;{index}'
        return f"\033[{'1;' if bold else ''}{color}m{text}\033[0m"

    def signed(self, text: str, value: float) -> str:
        """Colour by the sign of `value`; zero and NaN stay dim."""
        role = 'pos' if value > 0 else 'neg' if value < 0 else 'dim'
        return self.paint(text, role)

    def dim(self, text: str) -> str:
        return self.paint(text, 'dim')

    def heading(self, text: str) -> str:
        return self.paint(text, 'accent', bold=True)

    def strong(self, text: str) -> str:
        return self.paint(text, 'text', bold=True)


PLAIN = Theme()


def confirm(prompt: Prompt, question: str) -> bool:
    return prompt(f'{question} [y/N] ').strip().lower() in ('y', 'yes')


def detect(stream: TextIO, env: Mapping[str, str] | None = None) -> Theme:
    """Colour only for interactive terminals that have not opted out (see no-color.org)."""
    env = os.environ if env is None else env
    if env.get('NO_COLOR') or env.get('TERM') == 'dumb' or not stream.isatty():
        return PLAIN
    return Theme(24 if env.get('COLORTERM') in ('truecolor', '24bit') else 8)


def terminal_width(stream: TextIO) -> int | None:
    """Columns available, or None (unbounded) when output is piped to a file or program."""
    return shutil.get_terminal_size().columns if stream.isatty() else None


def visible_width(text: str) -> int:
    """Printed columns: ignores ANSI codes and combining marks, counts wide glyphs as two."""
    return sum(
        0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in 'WF' else 1
        for c in _ANSI.sub('', text)
    )


def sparkline(values: Sequence[float], width: int = 12) -> str:
    """Resample `values` to at most `width` block characters, keeping both endpoints."""
    pts = [v for v in values if math.isfinite(v)]
    if len(pts) < 2:
        return ''
    n = min(width, len(pts))
    sampled = [pts[round(i * (len(pts) - 1) / (n - 1))] for i in range(n)] if n > 1 else pts[-1:]
    lo, hi = min(sampled), max(sampled)
    if hi == lo:
        return _BLOCKS[3] * n
    return ''.join(_BLOCKS[round((v - lo) / (hi - lo) * (len(_BLOCKS) - 1))] for v in sampled)


def bar(fraction: float, width: int = 10) -> str:
    """Horizontal bar with 1/8-cell resolution, padded to `width`. Out-of-range input is clamped."""
    if not math.isfinite(fraction):
        return ' ' * width
    eighths = round(min(max(fraction, 0.0), 1.0) * width * 8)
    full, rest = divmod(eighths, 8)
    return ('█' * full + (_EIGHTHS[rest] if rest else '')).ljust(width)


@dataclass(frozen=True)
class Column:
    header: str
    align: Literal['<', '>'] = '>'
    drop: int = 0   # 0 = always shown; otherwise higher values are dropped first


RULE: tuple[str, ...] = ()   # a row that renders as a horizontal divider


def _pad(text: str, width: int, align: str) -> str:
    gap = ' ' * max(width - visible_width(text), 0)
    return gap + text if align == '>' else text + gap


def table(
    columns: Sequence[Column],
    rows: Sequence[Sequence[str]],
    theme: Theme = PLAIN,
    width: int | None = None,
) -> str:
    """Align `rows` under `columns`, dropping optional columns until the table fits `width`."""
    body = [r for r in rows if r]
    if any(len(r) != len(columns) for r in body):
        raise ValueError('Every row must have one cell per column.')
    widths = [
        max([visible_width(c.header), *(visible_width(r[i]) for r in body)])
        for i, c in enumerate(columns)
    ]
    shown = list(range(len(columns)))

    def total() -> int:
        return sum(widths[i] for i in shown) + len(_GUTTER) * (len(shown) - 1)

    while width is not None and total() + len(_INDENT) > width:
        optional = [i for i in shown if columns[i].drop]
        if not optional:
            break
        shown.remove(max(optional, key=lambda i: columns[i].drop))

    def line(cells: Sequence[str]) -> str:
        return (_INDENT + _GUTTER.join(
            _pad(cells[i], widths[i], columns[i].align) for i in shown
        )).rstrip()

    rule = _INDENT + theme.paint('─' * total(), 'rule')
    header = line([theme.dim(c.header) for c in columns])
    return '\n'.join([header, rule, *(line(r) if r else rule for r in rows)])
