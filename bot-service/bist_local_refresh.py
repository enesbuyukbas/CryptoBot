"""Explicit local-only hourly refresh worker; never registered with AWS.

Run with --once to check the current slot or --watch to keep checking locally.
The 15-minute allowance is a research setting, not a Yahoo delivery guarantee.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
import time

from bist_intraday_history import _grid
from bist_reference import ISTANBUL
from bist_scan import write_json


def due_slot(now):
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('Timezone-aware clock required')
    closes = list(_grid(now.astimezone(ISTANBUL).date(), '1h').values())
    eligible = [close for close in closes
                if close + timedelta(minutes=15) <= now < close + timedelta(minutes=45)]
    return eligible[-1].astimezone(timezone.utc).isoformat() if eligible else None


def tick(now, state, run):
    """At most three attempts per slot, ten minutes apart; inject all I/O."""
    slot = due_slot(now)
    if slot is None:
        return state, 'outside_refresh_window'
    current = dict(state) if state.get('slot') == slot else dict(slot=slot, attempts=0, completed=False)
    if current['completed']:
        return current, 'already_completed'
    if current['attempts'] >= 3:
        return current, 'attempt_limit'
    if current.get('lastAttemptAt') and now < datetime.fromisoformat(current['lastAttemptAt']) + timedelta(minutes=10):
        return current, 'retry_wait'
    current.update(attempts=current['attempts'] + 1, lastAttemptAt=now.isoformat())
    current['completed'] = bool(run())
    return current, 'scan_completed' if current['completed'] else 'scan_failed'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--once', action='store_true')
    mode.add_argument('--watch', action='store_true')
    parser.add_argument('--cache-dir', required=True, type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    local = root / 'docs' / 'agent'
    local.mkdir(parents=True, exist_ok=True)
    # OS releases this lock on exit/crash, avoiding a permanent stale lock file.
    lock = (local / 'bist-refresh.lock').open('a+b')
    lock.seek(0); lock.write(b'0'); lock.flush(); lock.seek(0)
    try:
        if sys.platform == 'win32':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit('A local BIST refresh worker is already running')
    state_path = local / 'bist-refresh-state.json'
    state = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {}
    def run():
        command = [sys.executable, str(root / 'bot-service' / 'bist_scan.py'),
                   '--equity-only', '--output', str(local / 'bist-refresh-scan.json'),
                   '--cache-dir', str(args.cache_dir.resolve()),
                   '--equity-dashboard', str(local / 'bist-equity-dashboard.json')]
        with (local / 'bist-refresh-worker.log').open('a', encoding='utf-8') as log:
            try:
                return subprocess.run(command, cwd=root, stdout=log, stderr=log,
                                      timeout=1200, check=False).returncode == 0
            except subprocess.TimeoutExpired:
                return False
    try:
        while True:
            updated, status = tick(datetime.now(timezone.utc), state, run)
            if updated != state:
                write_json(state_path, updated)
            state = updated
            print(status, flush=True)
            if args.once:
                break
            time.sleep(60)
    finally:
        lock.close()


if __name__ == '__main__':
    main()
