"""Live check of the Antigravity CLI connector (no UI).

    python scripts/test-agy-live.py          the report
    python scripts/test-agy-live.py --raw    the report, then the CLI's answer

Unlike test-agy-accounts.py, this one is real: it runs the installed CLI
(`agy usage --json`), which asks Google for the quota of the account it is
signed in as, and reads who that is from the login the CLI keeps in the
Windows Credential Manager. Nothing is written, and the log of the run is
deleted.

What it prints is meant to be pasted into a bug report: the name and window
of every quota bucket, how much of it is used, and where each one lands on
the widget's bars. An address is cut to its domain. --raw adds the answer as
the CLI gave it, which holds bucket names and fractions; anything shaped
like an address is masked all the same.
"""
import io
import re
import subprocess
import sys
import os

if hasattr(sys.stdout, 'buffer'):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8',
                                  errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'src'))

import agy_accounts as agy  # noqa: E402

RAW_LIMIT = 6000
answers = []


def mask(text):
    return re.sub(r'[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})', r'...@\1', str(text))


def run(argv, timeout):
    """As the widget runs it: no window, nothing on stdin, a time limit."""
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=timeout,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired:
        return None, '', 'timeout'
    except OSError as e:
        return None, '', str(e)
    out = r.stdout.decode('utf-8', 'replace')
    answers.append((r.returncode, out))
    return r.returncode, out, r.stderr.decode('utf-8', 'replace')


def main():
    raw = '--raw' in sys.argv[1:]
    failed = False
    for step, state, detail in agy.doctor(run):
        failed = failed or state == 'fail'
        print(f'{state:<5} {step:<7} {mask(detail)}')
    if raw:
        for code, out in answers:
            shown = mask(out.strip())
            more = '' if len(shown) <= RAW_LIMIT else f'\n... ({len(shown)} characters in all)'
            print(f'\n--- agy usage --json (exit {code})\n{shown[:RAW_LIMIT]}{more}')
    print('\nFAILED' if failed else '\nOK')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
