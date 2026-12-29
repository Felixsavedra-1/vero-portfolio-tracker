"""tests/test_demo_site.py — The public demo must never contain anything from the user's own files."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT   = Path(__file__).resolve().parents[1]
CANARY = 'CANARY'


def _home_full_of_private_data(home: Path) -> dict[str, str]:
    data = home / '.portfolio'
    data.mkdir()
    (data / 'holdings.json').write_text(json.dumps({CANARY: {
        'shares': 98765.4321, 'cost': 13579.24, 'first_purchase': '2020-01-01', 'label': CANARY}}))
    (data / 'savings.json').write_text(json.dumps([{'name': CANARY, 'balance': 98765.43, 'apy': 0.0987, 'bank': CANARY}]))
    (data / 'transactions.json').write_text('[]')
    (data / 'goals.json').write_text(json.dumps({'__portfolio__': 9876543}))
    (data / 'config.toml').write_text(
        f'benchmark = "{CANARY}"\ninterest_payment_day = 7\nrisk_free_rate = 0.2\n[watchlist]\n{CANARY} = "{CANARY}"\n')
    return {**os.environ, 'HOME': str(home), 'USERPROFILE': str(home), 'PYTHONDONTWRITEBYTECODE': '1'}


def _payload(page: Path) -> dict:
    text = page.read_text(encoding='utf-8')
    return json.loads(text.split('window.__DASH__ = ', 1)[1].split(';\n', 1)[0])


def test_public_page_ignores_private_files_and_settings(tmp_path):
    env = _home_full_of_private_data(tmp_path)
    out = tmp_path / 'site'
    subprocess.run([sys.executable, str(ROOT / 'scripts' / 'build_demo_site.py'), str(out)], env=env, check=True)

    assert sorted(p.name for p in out.iterdir()) == ['index.html', 'preview.png', 'three.min.js']
    text = (out / 'index.html').read_text(encoding='utf-8')
    assert CANARY not in text and str(tmp_path) not in text
    numbers = set(re.findall(r'\d+(?:\.\d+)?', text.replace(',', ' ')))   # whole numbers, not digit runs
    assert not numbers & {'98765.4321', '98765.43', '13579.24', '9876543', '0.0987'}
    data = _payload(out / 'index.html')
    assert data['demo'] is True and data['benchmark'] == 'SPY'
    assert data['totals']['payment_day'] is None
    assert 'Every number is invented' in text and '\x1b' not in text


def test_demo_command_ignores_private_settings(tmp_path):
    env = _home_full_of_private_data(tmp_path)
    (tmp_path / '.portfolio' / 'config.toml').write_text('broken = ')
    out = subprocess.run([sys.executable, str(ROOT / 'portfolio.py'), 'demo', '--no-open'],
                         env=env, check=True, capture_output=True, text=True, encoding='utf-8').stdout
    assert 'SWPPX' in out and CANARY not in out


def test_setup_guide_matches_vero():
    guide = (ROOT / 'scripts' / 'setup_guide.html').read_text(encoding='utf-8')
    commands = re.findall(r'<div class="cmd"><code>(.*?)</code>', guide)
    assert {'{{INSTALL}}', 'portfolio init', 'brief'} <= set(commands)

    source = (ROOT / 'vero' / 'onboarding.py').read_text(encoding='utf-8')
    example = re.search(r'<pre[^>]*>(.*?)</pre>', guide, re.S)[1]
    for line in example.splitlines():
        assert line.split(': <b>')[0] in source, 'the example must show the questions `portfolio init` really asks'
    assert not re.search(r'<(input|textarea|form|select)\b', guide), 'the page must never ask for financial data'
