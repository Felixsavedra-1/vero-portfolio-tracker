"""tests/test_term.py — Terminal styling primitives."""

import io

import pytest

from vero.term import PLAIN, RULE, Column, Theme, bar, detect, sparkline, table, visible_width


class _TTY(io.StringIO):
    def isatty(self) -> bool:
        return True


class TestDetect:
    def test_truecolor_and_256_fallback(self):
        assert detect(_TTY(), {'COLORTERM': 'truecolor'}).depth == 24
        assert detect(_TTY(), {'TERM': 'xterm-256color'}).depth == 8

    @pytest.mark.parametrize('stream,env', [
        (io.StringIO(), {'COLORTERM': 'truecolor'}),
        (_TTY(), {'NO_COLOR': '1', 'COLORTERM': 'truecolor'}),
        (_TTY(), {'TERM': 'dumb'}),
    ])
    def test_plain_when_piped_or_opted_out(self, stream, env):
        assert detect(stream, env) == PLAIN


class TestSparkline:
    def test_keeps_endpoints_when_resampling(self):
        out = sparkline(range(100), 10)
        assert len(out) == 10 and out[0] == '▁' and out[-1] == '█'

    def test_flat_short_and_nan(self):
        assert len(set(sparkline([5, 5, 5]))) == 1
        assert sparkline([1]) == ''
        assert len(sparkline([1, float('nan'), 2])) == 2


class TestBar:
    @pytest.mark.parametrize('fraction,filled', [(0, 0), (0.5, 5), (1, 10), (7, 10), (-1, 0)])
    def test_fill_is_clamped(self, fraction, filled):
        out = bar(fraction, 10)
        assert out.count('█') == filled and len(out) == 10

    def test_nan_is_blank(self):
        assert bar(float('nan'), 4) == '    '


class TestTable:
    COLUMNS = [Column('A', '<'), Column('Optional', drop=1), Column('B')]

    def test_alignment_ignores_escape_codes(self):
        row    = ('x', 'y', '+1.00')
        theme  = Theme(24)
        styled = tuple(theme.paint(c, 'pos') for c in row)
        widths = [visible_width(line) for line in table(self.COLUMNS, [styled, RULE], theme).splitlines()]
        assert widths == [visible_width(line) for line in table(self.COLUMNS, [row, RULE]).splitlines()]

    def test_drops_optional_columns_to_fit(self):
        out = table(self.COLUMNS, [('x', 'y', 'z')], width=8)
        assert 'Optional' not in out and 'z' in out

    def test_rejects_ragged_rows(self):
        with pytest.raises(ValueError):
            table(self.COLUMNS, [('only one',)])

    def test_wide_characters(self):
        assert visible_width('日本') == 4
