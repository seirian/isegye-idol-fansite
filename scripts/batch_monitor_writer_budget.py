"""Admission control only: never inspect, acquire, remove, or expire a lock."""
import os
import re
import sys
import time

# The workflow has a 30-minute job limit. Leave at least 22 minutes measured
# from its first step for the writer, read-back, potential rollback and cleanup.
MAX_PREP_SECONDS = 8 * 60


def permit(start: str | None, now: int) -> bool:
    if not isinstance(start, str) or not re.fullmatch(r'[0-9]{1,12}', start):
        return False
    return 0 <= now - int(start) < MAX_PREP_SECONDS


def main() -> int:
    if permit(os.getenv('MONITOR_JOB_START'), int(time.monotonic())):
        return 0
    print('Monitor refresh deferred before SFTP: insufficient or unknown writer time budget.', file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
