"""Decide whether an automatic Analyze Matches invocation is still due.

The caller checks out main inside the data-commit lock before making this
choice, so concurrent triggers use the last published full report.
"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path


REPORT = Path(__file__).resolve().parents[1] / 'docs' / 'reports' / 'joint.json'


def should_run(event, latest, now):
    if event == 'workflow_dispatch':
        return True
    if event not in ('schedule', 'workflow_run'):
        return False
    slot = now.replace(minute=17, second=0, microsecond=0)
    if now < slot:
        slot -= timedelta(hours=1)
    if event == 'workflow_run' and now < slot + timedelta(minutes=8):
        return False  # give the hourly schedule first chance
    try:
        updated = datetime.fromisoformat(latest.replace('Z', '+00:00'))
    except (AttributeError, ValueError, TypeError):
        return True
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=timezone.utc)
    if updated > now + timedelta(minutes=5):
        return True  # a bad timestamp should not permanently block future reports
    return updated < slot and now - updated >= timedelta(minutes=50)


def main():
    try:
        latest = json.loads(REPORT.read_text(encoding='utf-8')).get('generated_at')
    except (OSError, ValueError, AttributeError):
        latest = None
    run = should_run(os.environ['GITHUB_EVENT_NAME'], latest, datetime.now(timezone.utc))
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
        print('run=' + str(run).lower(), file=out)
    print('[hourly] ' + ('start analysis' if run else 'skip: slot already covered or in grace period'))


if __name__ == '__main__':
    main()
