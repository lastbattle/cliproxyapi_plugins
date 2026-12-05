#!/usr/bin/env python3
"""Add a bounded evidence capture before the native TP2 recipe's low-memory stop."""
import argparse
from pathlib import Path
import shlex

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--recipe-dir', type=Path, required=True)
parser.add_argument('--watchdog', type=Path, required=True)
args = parser.parse_args()
path = args.recipe_dir / 'start.sh'
source = path.read_text()
marker = '        # mia-recipe-ops: bounded diagnostics before the low-memory stop\n'
needles = (
    '        MEMGUARD=0 "$REPO_ROOT/stop.sh" >> "$RUN_LOG_DIR/memguard.log" 2>&1 || true\n',
    '        MEMGUARD=0 "$REPO_ROOT/stop.sh" 2>&1 || true\n',
)
if marker in source:
    raise SystemExit('Hook already installed; inspect before replacing it.')
if sum(source.count(needle) for needle in needles) != 1:
    raise SystemExit('Unrecognized native memory guard; no changes made.')
needle = next(needle for needle in needles if needle in source)
command = shlex.quote(str(args.watchdog.resolve()))
hook = marker + f'        timeout 8s /usr/bin/python3 {command} --capture-quick >> "$RUN_LOG_DIR/memguard.log" 2>&1 || true\n'
path.write_text(source.replace(needle, hook + needle))
print('Installed bounded TP2 memory-guard capture hook; inspect git diff before starting.')
