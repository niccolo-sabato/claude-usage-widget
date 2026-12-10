"""Live check of the Antigravity CLI connector (no UI).

    python scripts/test-agy-live.py          the report
    python scripts/test-agy-live.py --raw    the report, then the quota answers

Unlike test-agy-accounts.py, this one is real: it reads the login the
Antigravity CLI keeps in the Windows Credential Manager, asks Google for a
short access token with it, and asks the CLI's own backend for the quota.

What it prints is meant to be pasted into a bug report: the name and window
of every quota bucket, how much of it is used, and where each one would land
on the widget's bars. No token, no project and no full e-mail address is
printed; the login is never written.

--raw adds the quota answers as the backend gave them, which is what settles
how the `window` field is really spelled. They hold bucket and model names
and fractions; anything shaped like an e-mail address or a token is masked
all the same.
"""
import io
import json
import os
import re
import subprocess
import sys

if hasattr(sys.stdout, 'buffer'):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8',
                                  errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'src'))

import agy_accounts as agy  # noqa: E402

RAW_METHODS = ('retrieveUserQuotaSummary', 'fetchAvailableModels', 'loadCodeAssist')
RAW_LIMIT = 6000
captured = []


def mask(text):
    text = re.sub(r'[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})', r'...@\1', text)
    text = re.sub(r'ya29\.[A-Za-z0-9._-]+', '<token>', text)
    text = re.sub(r'eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9._-]+', '<token>', text)
    return text


def post(url, body, headers=(), form=False):
    """The transport: curl, the body on its standard input so that the
    refresh token is never on a command line another process could read."""
    args = ['curl', '-sS', '-X', 'POST', '--max-time', '20', '-o', '-',
            '-w', '\n%{http_code}', '-H',
            'Content-Type: ' + ('application/x-www-form-urlencoded' if form
                                else 'application/json')]
    for header in headers:
        args += ['-H', header]
    args += ['--data-binary', '@-', url]
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    for extra in ((), ('--ssl-no-revoke',)):
        try:
            r = subprocess.run(args[:2] + list(extra) + args[2:],
                               input=body.encode('utf-8'), capture_output=True,
                               timeout=30, creationflags=flags)
        except (OSError, subprocess.TimeoutExpired) as e:
            print(f'  transport: {type(e).__name__}')
            return None, ''
        if r.returncode == 0:
            break
        err = r.stderr.decode('utf-8', 'replace').strip().splitlines()[:1]
        # Tried once more without the revocation lookup, and only when that
        # lookup is what failed: the request has not left then.
        if not extra and err and 'revocation' in err[0].lower():
            continue
        print(f'  transport: curl exit {r.returncode}: {mask(err[0]) if err else ""}')
        return None, ''
    text, _, code = r.stdout.decode('utf-8', 'replace').rpartition('\n')
    try:
        status = int(code)
    except ValueError:
        return None, ''
    method = url.rpartition(':')[2]
    if method in RAW_METHODS:
        captured.append((method, url.split('/')[2], status, text))
    return status, text


def project_free(text):
    """An answer without the project it names (loadCodeAssist carries it)."""
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if isinstance(data, dict) and 'cloudaicompanionProject' in data:
        data['cloudaicompanionProject'] = '<project>'
    return json.dumps(data, indent=1, ensure_ascii=False)


def main():
    raw = '--raw' in sys.argv[1:]
    failed = False
    for step, state, detail in agy.doctor(post):
        failed = failed or state == 'fail'
        print(f'{state:<5} {step:<13} {mask(str(detail))}')
    if raw:
        for method, host, status, text in captured:
            shown = mask(project_free(text))
            more = '' if len(shown) <= RAW_LIMIT else f'\n... ({len(shown)} characters in all)'
            print(f'\n--- {method} @ {host}: HTTP {status}\n{shown[:RAW_LIMIT]}{more}')
    print('\nFAILED' if failed else '\nOK')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
