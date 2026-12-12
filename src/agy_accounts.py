# -*- coding: utf-8 -*-
"""The quota of an Antigravity CLI account, asked of the CLI itself.

Google's Antigravity CLI (`agy`) has a command for exactly this,
`agy usage --json`, and this module is a reader of its answer: it runs that
command and turns what comes back into the widget's bars. It talks to no
server and uses no credential. An earlier draft called the CLI's private
endpoints with the CLI's own token; the backend tells its own client apart
from any other and refused ("this client is no longer supported"), which is
the kind of thing that changes again without notice. The command is the
interface Google wrote for this.

The one thing read besides that answer is who is signed in: the address in
the login the CLI keeps in the Windows Credential Manager. The quota belongs
to whoever signed in to `agy` last, and an account in the widget is one
Google account, so the two are compared before anything is shown. The entry
is read and never written, and nothing else in it is kept.

Like cc_accounts, this module draws nothing and knows no language: a failure
is an AgyError carrying the KEY of a sentence and the values that go in it.
The command is run by a function handed in by the caller,

    run(argv, timeout) -> (exit code or None, stdout text, stderr text)

with None for a command that could not be run or did not end in time, so a
bench can answer from a script instead of running anything.
"""
import base64
import ctypes
import json
import os
import re
import tempfile
import threading
import time
from ctypes import wintypes
from datetime import datetime, timedelta, timezone

CRED_TARGET = 'gemini:antigravity'

# How long one run may take. It starts the whole CLI: about three seconds on
# an ordinary day, and a first run after an update does more.
RUN_TIMEOUT_S = 45
# When an account is added, the user waits for it, and the run may be the
# one that updates the CLI: measured on 2026-12-12, a 300 MB download that
# took longer than RUN_TIMEOUT_S.
ADD_TIMEOUT_S = 120
# An answer is reused for this long. Each reading starts a program of a
# couple of hundred megabytes, and the windows it reports are hours and days
# long: asked at every refresh of the widget it would cost more than it tells.
USAGE_GAP_S = 5 * 60
# Reused a little less long than that: a reading due at that interval found
# the answer a moment short of it, reused it, and the next real one came at
# twice the interval (review of 2.13). The Claude Code login has the same
# slack (CC_REUSE_S against CC_MIN_GAP_S).
REUSE_S = USAGE_GAP_S - 5

# For benches: a file in place of the Credential Manager entry, and a path in
# place of the installed CLI.
ENV_CRED = 'CLAUDE_WIDGET_AGY_CRED'
ENV_TARGET = 'CLAUDE_WIDGET_AGY_TARGET'
ENV_BIN = 'CLAUDE_WIDGET_AGY_BIN'


class AgyError(RuntimeError):
    """A failure, as the key of its sentence and the values it takes."""

    def __init__(self, key, **data):
        super().__init__(key)
        self.key = key
        self.data = data


class NoLogin(AgyError):
    """The CLI holds no login on this computer."""


class OtherAccount(AgyError):
    """The CLI is signed in as another account than the one asked for."""


class NoCli(AgyError):
    """The CLI is not installed here."""


class CliFailed(AgyError):
    """The CLI ran and did not give the quota."""


_lock = threading.Lock()
_cache = {'key': None, 'at': 0.0, 'result': None}
# The address the CLI named at its last run, whoever's it was. The CLI of
# December 2026 keeps none in its stored login, and the account page said
# "in use here" with the CLI signed in as another account (review of 2.13).
_seen = {'email': ''}


def _bench_env(name):
    """One of the benches' overrides: read in dev mode only, never by an
    installed widget, which reads the real login and the real CLI (2.13)."""
    if os.environ.get('CLAUDE_USAGE_DEV') != '1':
        return None
    return os.environ.get(name)


def on_bench():
    """Whether the login is a bench's file, so that nothing real is run."""
    return bool(_bench_env(ENV_CRED))


def forget():
    """Drop what is remembered between calls."""
    _cache.update(key=None, at=0.0, result=None)


def last_email():
    """The address the CLI said it was signed in as at its last run, or ''
    before any. What the account page compares the account with when the
    stored login names nobody."""
    return _seen['email']


# ── the CLI ─────────────────────────────────────────────────────────────────

def binary():
    """The path of the installed CLI, or ''. Only where its installer puts
    it: a search of PATH could find a script of the same name first, run
    through cmd, or one in the folder the widget was started from (2.13)."""
    forced = _bench_env(ENV_BIN)
    if forced:
        return forced if os.path.isfile(forced) else ''
    local = os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'),
                                                           'AppData', 'Local')
    usual = os.path.join(local, 'agy', 'bin', 'agy.exe')
    return usual if os.path.isfile(usual) else ''


# ── the login: who is signed in, and nothing else ───────────────────────────

class _FILETIME(ctypes.Structure):
    _fields_ = [('low', wintypes.DWORD), ('high', wintypes.DWORD)]


class _CREDENTIAL(ctypes.Structure):
    _fields_ = [('Flags', wintypes.DWORD), ('Type', wintypes.DWORD),
                ('TargetName', wintypes.LPWSTR), ('Comment', wintypes.LPWSTR),
                ('LastWritten', _FILETIME), ('CredentialBlobSize', wintypes.DWORD),
                ('CredentialBlob', ctypes.POINTER(ctypes.c_ubyte)),
                ('Persist', wintypes.DWORD), ('AttributeCount', wintypes.DWORD),
                ('Attributes', ctypes.c_void_p), ('TargetAlias', wintypes.LPWSTR),
                ('UserName', wintypes.LPWSTR)]


_CRED_TYPE_GENERIC = 1


def _vault_read(target):
    """The bytes of a generic credential, or None when there is none.
    Read only: nothing here can write or delete an entry."""
    advapi = ctypes.WinDLL('advapi32', use_last_error=True)
    advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                 ctypes.POINTER(ctypes.POINTER(_CREDENTIAL))]
    advapi.CredReadW.restype = wintypes.BOOL
    advapi.CredFree.argtypes = [ctypes.c_void_p]
    found = ctypes.POINTER(_CREDENTIAL)()
    if not advapi.CredReadW(target, _CRED_TYPE_GENERIC, 0, ctypes.byref(found)):
        return None
    try:
        return ctypes.string_at(found.contents.CredentialBlob,
                                found.contents.CredentialBlobSize)
    finally:
        advapi.CredFree(found)


def _login_bytes():
    path = _bench_env(ENV_CRED)
    if path:
        try:
            with open(path, 'rb') as f:
                return f.read()
        except OSError:
            return None
    return _vault_read(_bench_env(ENV_TARGET) or CRED_TARGET)


def login_present():
    """Whether the CLI has a login here at all. Asks nothing of anyone."""
    try:
        return bool(_login_bytes())
    except Exception:
        return False


def id_token_email(token):
    """The address inside an OpenID token, or ''. Not verified: it is read
    to tell two accounts apart, not to trust anyone."""
    try:
        body = str(token).split('.')[1]
        body += '=' * (-len(body) % 4)
        return str(json.loads(base64.urlsafe_b64decode(body)).get('email') or '')
    except Exception:
        return ''


def read_login():
    """Who the CLI is signed in as: {'email', 'auth_method'}.

    The entry holds the CLI's tokens too. They are not returned, not kept
    and not used: the CLI does its own talking.
    """
    raw = _login_bytes()
    if not raw:
        raise NoLogin('agy_no_login')
    try:
        data = json.loads(raw.decode('utf-8-sig'))
        if not isinstance(data, dict):
            raise ValueError('not an object')
    except (ValueError, UnicodeDecodeError):
        raise AgyError('agy_login_unreadable')
    token = data.get('token') if isinstance(data.get('token'), dict) else {}
    email = str(data.get('id_token_email') or '') or id_token_email(token.get('id_token'))
    return {'email': email, 'auth_method': str(data.get('auth_method') or '')}


# ── times and windows ───────────────────────────────────────────────────────

_STAMP = re.compile(r'^(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)(?:\.(\d+))?\s*(Z|[+-]\d\d:?\d\d)?$')


def when(text):
    """A moment as an aware datetime, or None. RFC 3339 with any number of
    fractional digits (Go writes seven or nine, more than fromisoformat
    takes), or a count of milliseconds since 1970."""
    if text is None or text == '':
        return None
    if isinstance(text, (int, float)) or str(text).isdigit():
        try:
            return datetime.fromtimestamp(float(text) / 1000.0, timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
    m = _STAMP.match(str(text).strip())
    if not m:
        return None
    day, clock, fraction, zone = m.groups()
    try:
        moment = datetime.strptime(f'{day} {clock}', '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return None
    if fraction:
        moment += timedelta(microseconds=int((fraction + '000000')[:6]))
    if not zone or zone == 'Z':
        return moment.replace(tzinfo=timezone.utc)
    sign = 1 if zone[0] == '+' else -1
    digits = zone[1:].replace(':', '')
    offset = timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
    return moment.replace(tzinfo=timezone(sign * offset))


def _iso(moment):
    return moment.astimezone(timezone.utc).isoformat() if moment else None


_WORDS = (('weekly', 168), ('week', 168), ('daily', 24), ('day', 24),
          ('monthly', 720), ('month', 720), ('hourly', 1))
_AMOUNT = re.compile(r'(?<![\d.])(\d+(?:\.\d+)?)[\s_-]*(seconds?|secs?|s|minutes?|mins?|m|'
                     r'hours?|hrs?|h|days?|d|weeks?|w)(?![a-z])', re.I)
_UNIT_HOURS = {'s': 1 / 3600.0, 'm': 1 / 60.0, 'h': 1.0, 'd': 24.0, 'w': 168.0}


def window_hours(text):
    """How long a quota window is, in hours, read from what it is called:
    'weekly', '5h', 'five_hour', '18000s', 'PT5H', 'P7D'. None when the text
    says nothing of the kind (a model's name, an empty string)."""
    text = str(text or '').strip().lower()
    if not text:
        return None
    m = _AMOUNT.search(text)
    if m:
        unit = m.group(2)
        unit = 'm' if unit.startswith('mi') or unit == 'm' else unit[0]
        return float(m.group(1)) * _UNIT_HOURS[unit]
    if re.search(r'five[\s_-]*h', text):
        return 5.0
    for word, hours in _WORDS:
        if re.search(r'(?<![a-z])%s(?![a-z])' % word, text):
            return float(hours)
    return None


def _used(fraction, reset):
    """Percent used, from the fraction that remains. A window with a reset
    time and no fraction is taken as spent: a zero is the one value a
    serializer leaves out. With neither, nothing is known."""
    if fraction is None:
        return 100.0 if reset else None
    try:
        left = float(fraction)
    except (TypeError, ValueError):
        return None
    return round(min(100.0, max(0.0, (1.0 - left) * 100.0)), 1)


# ── the answer of `agy usage --json` ────────────────────────────────────────

def _pick(obj, *names):
    """The first of several spellings a field goes by (the command writes
    snake_case; the service behind it writes camelCase)."""
    for name in names:
        if isinstance(obj, dict) and obj.get(name) not in (None, ''):
            return obj[name]
    return None


def _one_line(text, limit=200):
    line = ' '.join(str(text or '').split())
    return line[:limit] + ('…' if len(line) > limit else '')


def parse_usage(text):
    """The buckets in the command's answer, in its own order.

    Each: {'id', 'name', 'label', 'window', 'hours', 'used', 'resets_at',
    'disabled'}. 'name' is the group the bucket belongs to ("Gemini
    Models"), which is what tells two weekly limits apart; 'label' is what
    the CLI calls the bucket itself. Raises ValueError for an answer that is
    not the command's, and CliFailed for one that says it failed.
    """
    start = str(text or '').find('{')
    if start < 0:
        raise ValueError('no JSON object')
    answer = json.loads(str(text)[start:])
    if not isinstance(answer, dict):
        raise ValueError('not an object')
    status = str(answer.get('status') or '')
    if status and status.upper() != 'SUCCESS':
        raise CliFailed('agy_cli_failed', why=_one_line(answer.get('response') or status))
    command = answer.get('command') if isinstance(answer.get('command'), dict) else {}
    data = command.get('data') if isinstance(command.get('data'), dict) else None
    if data is None:
        raise ValueError('no command data')
    groups = _pick(data, 'groups') or []
    if not isinstance(groups, list):
        raise ValueError('groups is not a list')
    loose = _pick(data, 'buckets') or []
    if isinstance(loose, list) and loose:
        groups = list(groups) + [{'name': '', 'buckets': loose}]
    out = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        group_name = str(_pick(group, 'name', 'display_name', 'displayName') or '')
        for b in _pick(group, 'buckets') or []:
            if not isinstance(b, dict):
                continue
            ident = str(_pick(b, 'id', 'bucket_id', 'bucketId') or '')
            label = str(_pick(b, 'name', 'display_name', 'displayName') or '')
            window = str(_pick(b, 'window', 'refresh_window_label',
                               'refreshWindowLabel') or '')
            reset = when(_pick(b, 'reset_time', 'resetTime'))
            out.append({
                'id': ident, 'name': group_name or label, 'label': label,
                'window': window,
                'hours': window_hours(window) or window_hours(ident),
                'used': _used(_pick(b, 'remaining_fraction', 'remainingFraction'), reset),
                'resets_at': _iso(reset),
                'disabled': bool(b.get('disabled')),
            })
    return out


def bars(buckets, now=None):
    """Place the buckets on the widget's three bars.

    {'five_hour': {...} or None, 'seven_day': {...} or None, 'limits': [...]},
    the shape the claude.ai answer has, so everything downstream of a fetch
    reads an Antigravity account the way it reads any other; 'slots' says
    what was really put on the first two, since the names of those keys no
    longer do.

    The first bar is the one the widget shows when it is folded, so it takes
    the tightest window the account has: the shortest, and an account whose
    only limit is weekly has its week there rather than an empty bar. The
    second bar takes the next one. What is left goes to `limits`, most used
    first, where the third bar shows the head of it.

    Buckets are ordered by the length of their window and, when a window
    could not be read from its name, by how soon it resets; the order of the
    answer breaks a tie, and its first group is the account's main one.
    """
    now = datetime.now(timezone.utc) if now is None else now
    live = [b for b in buckets if not b.get('disabled') and b.get('used') is not None]

    def length(b):
        if b.get('hours'):
            return b['hours']
        moment = when(b.get('resets_at'))
        if moment is None:
            return float('inf')
        # Not how long the window is, but no window is shorter than what is
        # left of it: enough to order one that says nothing else.
        return max(0.0, (moment - now).total_seconds() / 3600.0)

    main = live[0]['name'] if live else ''
    ordered = sorted(live, key=lambda b: (b.get('name') != main, length(b)))
    first = ordered[0] if ordered else None
    second = ordered[1] if len(ordered) > 1 else None
    rest = sorted(ordered[2:], key=lambda b: -b['used'])

    def bar(b):
        return {'utilization': b['used'], 'resets_at': b.get('resets_at')} if b else None

    def slot(b):
        return ({'name': b.get('name') or '', 'hours': b.get('hours'),
                 'main': b.get('name') == main} if b else None)

    return {'five_hour': bar(first), 'seven_day': bar(second),
            'limits': [{'percent': b['used'], 'resets_at': b.get('resets_at'),
                        'scope': {'model': {'display_name': b.get('name') or ''}},
                        'window_hours': b.get('hours')} for b in rest],
            'slots': {'first': slot(first), 'second': slot(second)}}


def shape(result):
    """One line about an answer, for the log: what each bucket is. No
    address in it."""
    parts = []
    for b in result.get('buckets') or []:
        hours = b.get('hours')
        parts.append('[%s|%s|window=%s|hours=%s|used=%s|reset=%s%s]' % (
            b.get('id') or '-', b.get('name') or '-', b.get('window') or '-',
            ('%g' % hours) if hours else '?', b.get('used'),
            'yes' if b.get('resets_at') else 'no',
            '|disabled' if b.get('disabled') else ''))
    return '%d bucket(s) %s' % (len(parts), ' '.join(parts))


# ── asking ──────────────────────────────────────────────────────────────────

def _window_passed(result, now):
    for b in result.get('buckets') or []:
        moment = when(b.get('resets_at'))
        if moment is not None and moment.timestamp() <= now:
            return True
    return False


# The line of the CLI's log that says whose login it used (2026-12-12:
# "server_oauth.go] OAuth: authenticated successfully as name@example.com").
_LOG_EMAIL = re.compile(r'authenticated successfully as\s+([^\s@]+@[^\s]+?)[.,;]?\s*$'
                        r'|applyAuthResult: email=([^,\s@]+@[^,\s]+)')


def _email_in_log(path):
    """The address the CLI says it signed in with, in the log of this run,
    or ''. The last it names: a login renewed during the run is said again.
    Read and forgotten: the log is deleted right after."""
    said = ''
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            for line in f:
                m = _LOG_EMAIL.search(line)
                if m:
                    said = (m.group(1) or m.group(2) or '').strip()
    except OSError:
        pass
    return said


def sweep_logs(folder):
    """Delete the logs a run left behind, at the widget's start: one stopped
    half way stayed until the next run, which may never come once the
    Antigravity account is removed (review of 2.13)."""
    _drop_old_logs(folder, None)


def _drop_old_logs(folder, keep):
    """Delete the logs of runs that were stopped half way: a CLI that updated
    itself past the time limit still held its log open when the run gave up,
    and the file stayed, with the address in it (2026-12-12)."""
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        path = os.path.join(folder, name)
        if (name.startswith('agy-usage-') and name.endswith('.log') and path != keep):
            try:
                if time.time() - os.path.getmtime(path) > 60:
                    os.remove(path)
            except OSError:
                pass


def _ask(run, scratch, timeout=RUN_TIMEOUT_S):
    """Run `agy usage --json` once: (buckets, the address its log names).

    The CLI writes a log of every run, with the address of the account in
    it, into its own folder: a new file each time. Its --log-file option
    sends this run's log to a file of ours instead, which is deleted as soon
    as the run is over, so that reading the quota every few minutes leaves
    nothing behind in either place. The address is read from it first: the
    CLI of December 2026 keeps none in its stored login (read_login).
    """
    path = binary()
    if not path:
        raise NoCli('agy_no_cli')
    folder = scratch or tempfile.gettempdir()
    # A name of its own for every run: one named by the process alone was
    # the one a run stopped half way had left, and the next run read it
    # (review of 2.13).
    log = os.path.join(folder, 'agy-usage-%d-%d.log' % (os.getpid(), time.time_ns()))
    _drop_old_logs(folder, log)
    said = ''
    try:
        code, out, err = run([path, '--log-file', log, 'usage', '--json'], timeout)
        said = _email_in_log(log)
    finally:
        try:
            os.remove(log)
        except OSError:
            pass
    if code is None:
        if 'timeout' in str(err).lower():
            raise CliFailed('agy_cli_timeout')
        raise CliFailed('agy_cli_failed', why=_one_line(err) or '?')
    try:
        buckets = parse_usage(out)
    except (ValueError, TypeError):
        if code != 0:
            raise CliFailed('agy_cli_failed',
                            why=_one_line(err or out) or 'exit %s' % code)
        raise CliFailed('agy_bad_answer')
    if not any(b['used'] is not None for b in buckets):
        raise CliFailed('agy_no_quota')
    return buckets, said


def usage(run, expect_email=None, now=None, fresh=False, scratch=None, timeout=None,
          since=None):
    """The quota of the account the CLI is signed in as.

    {'email', 'buckets', 'at'}. With expect_email, that address is the one
    the numbers must belong to: the login follows whoever signed in to the
    CLI last, and another account's quota is refused (OtherAccount), before
    the CLI is even run when its stored login names the address. The CLI of
    December 2026 keeps none there; then the address its log names is the
    one checked, and with none at all the quota is anybody's and is refused
    (2.13). An answer is reused for REUSE_S, though never past the reset of
    one of its windows; `fresh` asks anew. `since`: when the round this
    reading belongs to began, which the reuse counts from, as the readings
    are due from it. `scratch` is a folder of the caller's for the run's
    short-lived log; `timeout` how long the run may take (RUN_TIMEOUT_S).
    """
    now = time.time() if now is None else now
    stored = read_login()['email']
    if expect_email and stored and stored.lower() != expect_email.lower():
        raise OtherAccount('agy_other_account', email=stored)
    with _lock:
        cached = _cache['result']
        if (not fresh and cached is not None
                and (not stored or _cache['key'] == stored.lower())
                and (not expect_email
                     or (cached.get('email') or '').lower() == expect_email.lower())
                and 0 <= now - _cache['at'] < REUSE_S
                and not _window_passed(cached, now)):
            return cached
        buckets, said = _ask(run, scratch, timeout or RUN_TIMEOUT_S)
        # The login may have changed hands while the CLI ran, and then the
        # answer is the new one's: said, rather than drawn under the old name.
        after = read_login()['email'] or said
        email = after or stored
        if email:
            _seen['email'] = email
        if after and stored and after.lower() != stored.lower():
            forget()
        if expect_email and not email:
            # Whose the quota is cannot be told: shown, it could be anybody's
            # under this account's name.
            raise AgyError('agy_login_unreadable')
        result = {'email': email, 'buckets': buckets, 'at': now}
        # Kept under whose it is, even when refused below: with two accounts
        # of this CLI, the one signed in reuses it instead of running the CLI
        # a second time (second review of 2.13).
        _cache.update(key=email.lower(), result=result,
                      at=now if since is None else min(now, since))
        if expect_email and email.lower() != expect_email.lower():
            raise OtherAccount('agy_other_account', email=email)
        return result


def doctor(run, scratch=None):
    """The reading, step by step, for a report someone can paste:
    [(step, 'ok' | 'fail' | 'info', detail)]. An address is cut to its
    domain; nothing else in it names anyone."""
    steps = []
    path = binary()
    steps.append(('cli', 'ok' if path else 'fail', path or 'agy_no_cli'))
    if not path:
        return steps
    try:
        login = read_login()
    except AgyError as e:
        steps.append(('login', 'fail', e.key))
        return steps
    domain = login['email'].rpartition('@')[2]
    steps.append(('login', 'ok', 'account %s, method %s' % (
        ('...@' + domain) if domain else '(no address: taken from the run\'s log)',
        login['auth_method'] or '?')))
    forget()
    try:
        result = usage(run, fresh=True, scratch=scratch)
    except AgyError as e:
        detail = e.key
        if e.data.get('why'):
            detail += ': ' + re.sub(r'[\w.+-]+@', '...@', str(e.data['why']))
        steps.append(('usage', 'fail', detail))
        return steps
    steps.append(('usage', 'ok', shape(result)))
    placed = bars(result['buckets'])

    def said(bar, slot):
        if not bar:
            return '-'
        hours = (slot or {}).get('hours')
        return '%s%% of %s (%s)' % (bar['utilization'], (slot or {}).get('name') or '?',
                                    ('%gh' % hours) if hours else 'window unknown')

    steps.append(('bars', 'info', 'first=%s second=%s third=%s' % (
        said(placed['five_hour'], placed['slots']['first']),
        said(placed['seven_day'], placed['slots']['second']),
        ('%s%% of %s' % (placed['limits'][0]['percent'],
                         placed['limits'][0]['scope']['model']['display_name'] or '?'))
        if placed['limits'] else '-')))
    return steps
