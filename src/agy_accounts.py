# -*- coding: utf-8 -*-
"""The Antigravity CLI login: read it, renew its short token, read its quota.

Antigravity CLI (`agy`) is what Google gives a personal account now that the
Gemini CLI serves only licensed organizations and API keys (since 18 June
2026). It signs in once in the browser and keeps the result in the Windows
Credential Manager, as a generic credential called `gemini:antigravity`:

    {"token": {"access_token": ..., "refresh_token": ..., "expiry": ...},
     "auth_method": "consumer", "id_token_email": ...}

This module reads that login, asks Google for a short access token with it,
and asks the same backend the CLI talks to how much of each quota window is
left. It draws nothing and imports no UI, and its network goes through a
transport the caller hands in, so the whole of it can be exercised against
fake answers.

WHAT IT DOES NOT DO, AND WHY

1.  It never writes the login. The access token it obtains lives in memory
    and dies with the process. Google does not rotate the refresh token on
    use, so a renewal made here takes nothing away from the CLI; writing the
    result back would only add a way of leaving the CLI with a half-written
    credential.

2.  It carries no OAuth client of its own. A refresh token can be renewed
    only by the client it was issued to, and that client is the CLI's. It is
    read at run time from the `agy` binary installed on this computer, never
    copied into this source: a client that Google replaces in an update is
    followed without a release of the widget, and nothing that looks like a
    credential sits in a public repository. Without the binary there is
    nothing to renew with, and the login is used only for as long as the
    CLI's own access token lasts.

3.  It never reports a number without knowing whose it is. One login exists
    per computer, and it follows whoever signed in last; an account in the
    widget names the Google address it expects, and another address is
    refused instead of being shown under the wrong name.

4.  No secret leaves this module. Tokens are spoken of by a fingerprint, and
    the shape() of an answer, which is what the log receives, holds bucket
    names, windows and fractions and nothing else.

WHAT IS MEASURED AND WHAT IS READ

The shape of the stored login and the renewal were measured against a real
login (2026-12-10). The quota messages were read from the protobuf
descriptors the CLI carries (`quota_summary.proto`, `model_configs.proto`,
`onboarding.proto`), not from a captured answer: the field names are exact,
while the values of `window` are not known, which is why window_hours() takes
every spelling of a duration it can recognise and bars() still places a bucket
whose window it could not read.

MESSAGES

Nothing here produces prose. A failure carries a message KEY and the values
that fill it, and the caller translates.
"""
import base64
import ctypes
import hashlib
import json
import mmap
import os
import re
import shutil
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

# ── where things live ──────────────────────────────────────────────────────
# Every one can be redirected, which is what lets a bench run on fakes.
HOME = os.path.expanduser('~')
CRED_TARGET = 'gemini:antigravity'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
# The host the CLI asks first for a personal account, then the one it falls
# back to (both are in its binary; the first is the one its log shows).
HOSTS = ('https://daily-cloudcode-pa.googleapis.com',
         'https://cloudcode-pa.googleapis.com')
API_VERSION = 'v1internal'
# Which client a renewal is tried with first. An identifier, not a secret: it
# is sent in the clear in every sign-in URL. The secret that goes with it is
# found in the binary.
CLIENT_ID_HINT = ('1071006060591-tmhssin2h21lcre235vtolojh4g403ep'
                  '.apps.googleusercontent.com')
# How the CLI introduces itself to loadCodeAssist (ClientMetadata).
METADATA = {'ideType': 'ANTIGRAVITY', 'platform': 'WINDOWS_AMD64',
            'pluginType': 'GEMINI'}

# A token this close to its end is not used: the request it would carry might
# land after it.
EXPIRY_MARGIN_S = 120
# The quota moves slowly and the CLI itself throttles this question: an
# answer is reused for this long.
USAGE_GAP_S = 120
# The plan and the project change with a subscription, not with a refresh.
ACCOUNT_GAP_S = 6 * 3600


def _from_env(name, default):
    v = os.environ.get(name)
    return v if v else default


def on_bench():
    """True when the login has been redirected to a file, i.e. during a test."""
    return bool(os.environ.get('CLAUDE_WIDGET_AGY_CRED'))


def state_dir():
    """Where the CLI keeps its own state (it lives inside the Gemini folder)."""
    return _from_env('CLAUDE_WIDGET_AGY_STATE',
                     os.path.join(HOME, '.gemini', 'antigravity-cli'))


def binary():
    """The installed CLI, or None. It is where the OAuth client is read."""
    forced = os.environ.get('CLAUDE_WIDGET_AGY_BIN')
    if forced:
        return forced if os.path.isfile(forced) else None
    local = os.environ.get('LOCALAPPDATA') or os.path.join(HOME, 'AppData', 'Local')
    for path in (os.path.join(local, 'agy', 'bin', 'agy.exe'),
                 shutil.which('agy') or ''):
        if path and os.path.isfile(path):
            return path
    return None


def hosts():
    forced = os.environ.get('CLAUDE_WIDGET_AGY_HOST')
    if forced:
        return (forced.rstrip('/'),)
    with _LOCK:
        good = _STATE.get('host')
    return ((good,) + tuple(h for h in HOSTS if h != good)) if good else HOSTS


# ── failures ───────────────────────────────────────────────────────────────

class AgyError(Exception):
    """A failure as a message key and the values that fill it.

    str() is the key: a line that reaches the log before anybody translated
    it says which failure it was, and nothing a translation would have said
    better.
    """

    def __init__(self, key, **data):
        super().__init__(key)
        self.key = key
        self.data = data


class NoLogin(AgyError):
    """No Antigravity CLI login on this computer."""


class LoginRefused(AgyError):
    """Google no longer accepts this login: only a new sign-in mends it."""


class OtherAccount(AgyError):
    """The login on this computer belongs to another Google account."""


class Refused(AgyError):
    """The backend answered, and its answer is no (a licence, a region, a
    plan). Its own sentence is carried as `why`."""


class RateLimited(AgyError):
    """Asked to slow down. It says nothing about the login."""


class NoAnswer(AgyError):
    """Nothing came back: the network, not the login."""


class Unexpected(AgyError):
    """An answer this module does not know how to read."""


class _Stale(Exception):
    """The access token was refused. Internal: one renewal is tried."""


# ── small things ───────────────────────────────────────────────────────────

_LOCK = threading.RLock()
# host: the one that answered last. working: the (client id, secret) a renewal
# succeeded with. Never written anywhere.
_STATE = {'host': None, 'working': None}
# refresh fingerprint -> {'access', 'expires', 'email'}
_ACCESS = {}
# refresh fingerprint -> (when read, {'project', 'plan', 'ineligible'})
_ACCOUNT = {}
# refresh fingerprint -> (when read, the usage answer)
_USAGE = {}
# (path, mtime, size) -> (client ids, client secrets)
_CLIENTS = {}


def forget():
    """Drop everything held in memory (a test, or a login that changed)."""
    with _LOCK:
        _STATE.update(host=None, working=None)
        for held in (_ACCESS, _ACCOUNT, _USAGE, _CLIENTS):
            held.clear()


def fingerprint(secret):
    """A short, one-way name for a secret, safe to log and to compare."""
    if not secret:
        return ''
    return hashlib.sha256(str(secret).encode('utf-8')).hexdigest()[:12]


def _json(text):
    try:
        data = json.loads(text or '')
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


_STAMP = re.compile(r'^(\d{4}-\d\d-\d\d)[Tt ](\d\d:\d\d:\d\d)(?:\.(\d+))?'
                    r'\s*([Zz]|[+-]\d\d:?\d\d)?$')


def when(text):
    """An RFC 3339 time as an aware datetime, or None.

    Go writes seven fractional digits and a timestamp from the API may carry
    nine; datetime.fromisoformat takes six, and before Python 3.11 not even a
    'Z'. A time with no zone is the local one, which is how Go wrote it.
    """
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        try:
            # Milliseconds when it is too large to be seconds.
            value = text / 1000.0 if text > 1e11 else float(text)
            return datetime.fromtimestamp(value, timezone.utc)
        except (ValueError, OSError, OverflowError):
            return None
    if not isinstance(text, str):
        return None
    m = _STAMP.match(text.strip())
    if not m:
        return None
    day, clock, frac, zone = m.groups()
    stamp = f'{day}T{clock}'
    if frac:
        stamp += '.' + (frac + '000000')[:6]
    if zone:
        zone = '+00:00' if zone in ('Z', 'z') else zone
        if ':' not in zone:
            zone = zone[:3] + ':' + zone[3:]
        stamp += zone
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.astimezone()


def _iso(moment):
    """An aware datetime the way the widget reads its reset times."""
    return moment.astimezone(timezone.utc).isoformat() if moment else None


def id_token_email(id_token):
    """The address inside an ID token, or ''. Read, not verified: it arrives
    over TLS from the endpoint that issued it, in answer to our own request."""
    try:
        payload = str(id_token).split('.')[1]
        payload += '=' * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload.encode('ascii')))
    except (IndexError, ValueError, TypeError):
        return ''
    email = data.get('email') if isinstance(data, dict) else None
    return email if isinstance(email, str) else ''


# ── the stored login ───────────────────────────────────────────────────────

class _FILETIME(ctypes.Structure):
    _fields_ = [('lo', ctypes.c_uint32), ('hi', ctypes.c_uint32)]


class _CREDENTIAL(ctypes.Structure):
    _fields_ = [('Flags', ctypes.c_uint32), ('Type', ctypes.c_uint32),
                ('TargetName', ctypes.c_wchar_p), ('Comment', ctypes.c_wchar_p),
                ('LastWritten', _FILETIME), ('CredentialBlobSize', ctypes.c_uint32),
                ('CredentialBlob', ctypes.POINTER(ctypes.c_ubyte)),
                ('Persist', ctypes.c_uint32), ('AttributeCount', ctypes.c_uint32),
                ('Attributes', ctypes.c_void_p), ('TargetAlias', ctypes.c_wchar_p),
                ('UserName', ctypes.c_wchar_p)]


_CRED_TYPE_GENERIC = 1


def _vault_read(target):
    """The blob of a generic credential, or None when there is none.

    Read only: CredReadW, then CredFree. Nothing in this module calls
    CredWrite or CredDelete.
    """
    try:
        advapi = ctypes.WinDLL('advapi32', use_last_error=True)
    except (AttributeError, OSError):
        return None             # not Windows: no vault to read
    advapi.CredReadW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                                 ctypes.POINTER(ctypes.POINTER(_CREDENTIAL))]
    advapi.CredReadW.restype = ctypes.c_int
    advapi.CredFree.argtypes = [ctypes.c_void_p]
    advapi.CredFree.restype = None
    found = ctypes.POINTER(_CREDENTIAL)()
    if not advapi.CredReadW(target, _CRED_TYPE_GENERIC, 0, ctypes.byref(found)):
        return None
    try:
        cred = found.contents
        return ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
    finally:
        advapi.CredFree(found)


def _stored_blob():
    path = os.environ.get('CLAUDE_WIDGET_AGY_CRED')
    if path:
        try:
            with open(path, 'rb') as f:
                return f.read()
        except OSError:
            return None
    return _vault_read(_from_env('CLAUDE_WIDGET_AGY_TARGET', CRED_TARGET))


def login_present():
    """Whether there is a login to read at all. Cheap: no network."""
    try:
        return bool(_stored_blob())
    except Exception:
        return False


def read_login():
    """The login the CLI keeps, as plain values.

    {'access', 'refresh', 'expires' (epoch seconds or None), 'email',
    'auth_method'}. NoLogin when there is none; AgyError('agy_login_unreadable')
    when something is there and it is not a login this module knows.
    """
    blob = _stored_blob()
    if not blob:
        raise NoLogin('agy_no_login')
    data = None
    for encoding in ('utf-8', 'utf-16-le'):
        try:
            data = json.loads(blob.decode(encoding))
            break
        except (ValueError, UnicodeDecodeError):
            continue
    if not isinstance(data, dict):
        raise AgyError('agy_login_unreadable')
    token = data.get('token')
    if not isinstance(token, dict):
        # An older or flatter layout: the tokens at the top level.
        token = data
    access = token.get('access_token') or ''
    refresh = token.get('refresh_token') or ''
    if not isinstance(access, str) or not isinstance(refresh, str) \
            or not (access or refresh):
        raise AgyError('agy_login_unreadable')
    expiry = when(token.get('expiry'))
    if expiry is None:
        expiry = when(token.get('expiry_date'))
    email = data.get('id_token_email') or id_token_email(token.get('id_token'))
    return {'access': access, 'refresh': refresh,
            'expires': expiry.timestamp() if expiry else None,
            'email': email if isinstance(email, str) else '',
            'auth_method': str(data.get('auth_method') or '')}


def default_project():
    """The project the CLI itself last used, from its own cache, or ''."""
    try:
        with open(os.path.join(state_dir(), 'cache', 'default_project_id.txt'),
                  encoding='utf-8') as f:
            value = f.read(200).strip()
    except (OSError, UnicodeDecodeError):
        return ''
    return value if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{2,120}', value) else ''


# ── the OAuth client, read from the installed CLI ──────────────────────────

_ID_TAIL = b'.apps.googleusercontent.com'
_ID_RE = re.compile(rb'\d{10,13}-[0-9a-z]{20,40}\.apps\.googleusercontent\.com')
_SECRET_HEAD = b'GOCSPX-'
_SECRET_RE = re.compile(rb'GOCSPX-[A-Za-z0-9_-]{28}')


def _scan_clients(path):
    """(client ids, client secrets) found in the CLI's binary.

    Found by their fixed markers, so a file of a few hundred megabytes is
    walked by find() over a memory map rather than read: a regular expression
    over the whole of it took the better part of a minute.
    """
    ids, secrets = [], []
    with open(path, 'rb') as f:
        mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            pos = 0
            while True:
                i = mm.find(_ID_TAIL, pos)
                if i < 0:
                    break
                # A Go binary keeps its strings end to end: the text before
                # the id belongs to another string, and the pattern picks the
                # id out of it.
                m = _ID_RE.search(mm[max(0, i - 60): i + len(_ID_TAIL)])
                if m:
                    found = m.group(0).decode('ascii')
                    if found not in ids:
                        ids.append(found)
                pos = i + len(_ID_TAIL)
            pos = 0
            while True:
                i = mm.find(_SECRET_HEAD, pos)
                if i < 0:
                    break
                m = _SECRET_RE.match(mm[i: i + 40])
                if m:
                    found = m.group(0).decode('ascii')
                    if found not in secrets:
                        secrets.append(found)
                pos = i + len(_SECRET_HEAD)
        finally:
            mm.close()
    return ids, secrets


def oauth_clients():
    """The (id, secret) pairs a renewal can be tried with, likeliest first.

    [] when the CLI is not installed. The binary does not say which secret
    belongs to which id, so every pairing is a candidate; the one that works
    is remembered for as long as the process lives.
    """
    path = binary()
    if not path:
        return []
    try:
        st = os.stat(path)
        key = (path, st.st_mtime_ns, st.st_size)
        with _LOCK:
            known = _CLIENTS.get(key)
        if known is None:
            known = _scan_clients(path)
            with _LOCK:
                _CLIENTS.clear()
                _CLIENTS[key] = known
    except (OSError, ValueError):
        return []
    ids, secrets = known
    ids = sorted(ids, key=lambda cid: cid != CLIENT_ID_HINT)
    pairs = [(cid, secret) for cid in ids for secret in secrets]
    with _LOCK:
        working = _STATE.get('working')
    if working in pairs:
        pairs.remove(working)
        pairs.insert(0, working)
    return pairs


# ── the short token ────────────────────────────────────────────────────────

def renew(login, post, now=None):
    """Ask Google for an access token with the stored refresh token.

    Returns (access token, email). The result is kept in memory under the
    refresh token's fingerprint and written nowhere.

    A wrong client is not a refusal of the login: Google answers
    invalid_client or unauthorized_client and the next pairing is tried.
    invalid_grant is the one answer that is about the login itself.
    """
    now = time.time() if now is None else now
    refresh = login.get('refresh')
    if not refresh:
        raise LoginRefused('agy_login_refused')
    pairs = oauth_clients()
    if not pairs:
        raise AgyError('agy_no_cli')
    for client_id, secret in pairs:
        status, text = post(TOKEN_URL, urlencode({
            'client_id': client_id, 'client_secret': secret,
            'refresh_token': refresh, 'grant_type': 'refresh_token'}),
            headers=(), form=True)
        if status is None:
            raise NoAnswer('agy_no_answer')
        answer = _json(text)
        access = answer.get('access_token')
        if status == 200 and isinstance(access, str) and access:
            try:
                lasts = float(answer.get('expires_in') or 0)
            except (TypeError, ValueError):
                lasts = 0.0
            email = id_token_email(answer.get('id_token')) or login.get('email') or ''
            with _LOCK:
                _STATE['working'] = (client_id, secret)
                _ACCESS[fingerprint(refresh)] = {
                    'access': access, 'expires': now + (lasts or 3000.0),
                    'email': email}
            return access, email
        error = answer.get('error')
        if error == 'invalid_grant':
            raise LoginRefused('agy_login_refused')
        if error in ('invalid_client', 'unauthorized_client'):
            continue
        if status == 429:
            raise RateLimited('agy_rate_limited')
        if status >= 500:
            raise Unexpected('agy_server_error', code=status)
        raise Unexpected('agy_unexpected', code=status)
    # Every pairing was the wrong client: a CLI newer than this module knows
    # how to read. The login is fine, and the CLI's own token still serves
    # while it lasts (access_token), so this says what to do, not "sign in".
    raise AgyError('agy_client_unknown')


def access_token(post, login=None, now=None, force=False):
    """(access token, email) for the stored login, renewing only when needed.

    In order: a token renewed earlier in this process, the CLI's own while it
    lasts (it has just been used, then), a renewal. `force` skips the first
    two: the token in hand was refused.
    """
    now = time.time() if now is None else now
    login = login or read_login()
    key = fingerprint(login.get('refresh') or login.get('access'))
    if not force:
        with _LOCK:
            held = _ACCESS.get(key)
        if held and held['expires'] - now > EXPIRY_MARGIN_S:
            return held['access'], held.get('email') or login.get('email') or ''
        expires = login.get('expires')
        if login.get('access') and expires and expires - now > EXPIRY_MARGIN_S:
            return login['access'], login.get('email') or ''
    else:
        with _LOCK:
            _ACCESS.pop(key, None)
    return renew(login, post, now)


# ── the backend ────────────────────────────────────────────────────────────

def _call(method, body, token, post):
    """POST one v1internal method. (status or None, answer).

    A host that does not answer, or does not know the method, hands over to
    the next; the one that answered is asked first from then on.
    """
    status = None
    for host in hosts():
        status, text = post(f'{host}/{API_VERSION}:{method}', json.dumps(body),
                            headers=(f'Authorization: Bearer {token}',), form=False)
        if status is None or status == 404:
            continue
        with _LOCK:
            _STATE['host'] = host
        return status, _json(text)
    return status, {}


def _server_words(answer):
    """The backend's own sentence for a refusal, cut to something a panel can
    hold, or ''."""
    error = answer.get('error') if isinstance(answer, dict) else None
    message = error.get('message') if isinstance(error, dict) else None
    if not isinstance(message, str):
        return ''
    message = ' '.join(message.split())
    return message if len(message) <= 220 else message[:217].rstrip() + '...'


def _check(status, answer):
    if status == 200:
        return
    if status is None:
        raise NoAnswer('agy_no_answer')
    if status == 401:
        raise _Stale()
    if status == 403:
        raise Refused('agy_refused', why=_server_words(answer) or 'HTTP 403')
    if status == 429:
        raise RateLimited('agy_rate_limited')
    if status >= 500:
        raise Unexpected('agy_server_error', code=status)
    raise Unexpected('agy_unexpected', code=status)


def _tier_name(tier):
    return tier.get('name') if isinstance(tier, dict) and isinstance(
        tier.get('name'), str) else ''


def account(token, post, key='', now=None):
    """{'project', 'plan', 'ineligible'} for the login behind `token`.

    The plan is the paid tier's name when there is one, the current tier's
    otherwise. The project is the backend's, or the one the CLI cached. A
    failure here is not the end: the quota can often be read without it, so
    only a refused token is passed on.
    """
    now = time.time() if now is None else now
    with _LOCK:
        held = _ACCOUNT.get(key) if key else None
    if held and now - held[0] < ACCOUNT_GAP_S:
        return held[1]
    status, answer = _call('loadCodeAssist', {'metadata': METADATA}, token, post)
    if status == 401:
        raise _Stale()
    out = {'project': '', 'plan': '', 'ineligible': ''}
    if status == 200:
        project = answer.get('cloudaicompanionProject')
        if isinstance(project, dict):
            project = project.get('id')
        out['project'] = project if isinstance(project, str) else ''
        out['plan'] = (_tier_name(answer.get('paidTier'))
                       or _tier_name(answer.get('currentTier')))
        if not out['plan']:
            for tier in answer.get('ineligibleTiers') or []:
                if isinstance(tier, dict) and isinstance(tier.get('reasonMessage'), str):
                    out['ineligible'] = ' '.join(tier['reasonMessage'].split())[:220]
                    break
    if not out['project']:
        out['project'] = default_project()
    if key and status == 200:
        with _LOCK:
            _ACCOUNT[key] = (now, out)
    return out


# ── reading the quota ──────────────────────────────────────────────────────

_UNIT_HOURS = (
    (('weeks', 'week', 'wk', 'w'), 168.0),
    (('days', 'day', 'd'), 24.0),
    (('hours', 'hour', 'hrs', 'hr', 'h'), 1.0),
    (('minutes', 'minute', 'mins', 'min', 'm'), 1 / 60.0),
    (('seconds', 'second', 'secs', 'sec', 's'), 1 / 3600.0),
)
_UNITS = {name: hours for names, hours in _UNIT_HOURS for name in names}
_NUMBER_WORDS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6,
                 'seven': 7, 'eight': 8, 'twelve': 12, 'twenty four': 24}
_AMOUNT = re.compile(r'(?<![\d.])(\d+(?:\.\d+)?)\s?(' + '|'.join(
    sorted(_UNITS, key=len, reverse=True)) + r')(?![a-z])')
_WORDS = (('weekly', 168.0), ('week', 168.0), ('monthly', 720.0), ('month', 720.0),
          ('daily', 24.0), ('hourly', 1.0))


def window_hours(text):
    """How long a quota window is, in hours, from however it is spelled.

    '5h', '5-hour', 'FIVE_HOUR', '18000s', 'PT5H', 'WEEKLY', '7d', 'rolling 5
    hours'. None for anything that does not say: a guess here would put a bar
    under the wrong label, and bars() has a better way of placing an unknown
    one. A unit counts only when no letter follows it, so the 5 of a model
    called "5 high" is not five hours.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    flat = re.sub(r'[\s_\-]+', ' ', text.strip().lower())
    for word, number in _NUMBER_WORDS.items():
        flat = re.sub(rf'(?<![a-z]){word}(?![a-z])', str(number), flat)
    m = _AMOUNT.search(flat)
    if m:
        hours = float(m.group(1)) * _UNITS[m.group(2)]
        return hours if hours > 0 else None
    for word, hours in _WORDS:
        if re.search(rf'(?<![a-z]){word}(?![a-z])', flat):
            return hours
    if re.search(r'(?<![a-z])day(?![a-z])', flat):
        return 24.0
    return None


def _used(fraction, reset):
    """Percent used, from the fraction left.

    🔴 A proto3 answer leaves a zero out: a bucket with nothing left
    arrives with no remainingFraction at all. With a reset time beside it
    that is "exhausted", which is the one moment the bar matters most; with
    no reset time either it is a bucket that says nothing, and stays out.
    """
    if isinstance(fraction, (int, float)) and not isinstance(fraction, bool):
        return round(min(100.0, max(0.0, (1.0 - float(fraction)) * 100.0)), 1)
    return 100.0 if reset else None


def _bucket(raw, group):
    window = raw.get('window') if isinstance(raw.get('window'), str) else ''
    ident = raw.get('bucketId') if isinstance(raw.get('bucketId'), str) else ''
    name = raw.get('displayName') if isinstance(raw.get('displayName'), str) else ''
    reset = when(raw.get('resetTime'))
    hours = window_hours(window) or window_hours(ident) or window_hours(name)
    return {'id': ident, 'name': name or group or ident, 'group': group,
            'window': window, 'hours': hours,
            'used': _used(raw.get('remainingFraction'), reset),
            'resets_at': _iso(reset), 'disabled': bool(raw.get('disabled'))}


def parse_summary(answer):
    """The buckets of a retrieveUserQuotaSummary answer, in the order given.

    Top-level buckets first, then each group's; a bucket named twice (a group
    that lists one of the top-level ones) is taken once.
    """
    out, seen = [], set()

    def take(raw, group):
        if not isinstance(raw, dict):
            return
        one = _bucket(raw, group)
        key = one['id'] or (group, one['name'], one['window'])
        if key in seen:
            return
        seen.add(key)
        out.append(one)

    for raw in answer.get('buckets') or []:
        take(raw, '')
    for group in answer.get('groups') or []:
        if not isinstance(group, dict):
            continue
        title = group.get('displayName') if isinstance(group.get('displayName'), str) else ''
        for raw in group.get('buckets') or []:
            take(raw, title)
    return out


def parse_models(answer):
    """Buckets from a fetchAvailableModels answer: the per-model quota.

    The fallback when the summary gives nothing. Models that share a pool
    report the same fraction and the same reset, so they are one bucket,
    named after the first of them.
    """
    models = answer.get('models')
    if not isinstance(models, dict):
        return []
    pools = {}
    for ident, detail in models.items():
        info = detail.get('quotaInfo') if isinstance(detail, dict) else None
        if not isinstance(info, dict):
            continue
        reset = when(info.get('resetTime'))
        used = _used(info.get('remainingFraction'), reset)
        if used is None:
            continue
        name = detail.get('displayName') if isinstance(detail.get('displayName'), str) else ''
        pools.setdefault((used, _iso(reset)), []).append(name or str(ident))
    out = []
    for (used, resets_at), names in pools.items():
        out.append({'id': '', 'name': names[0], 'group': '', 'window': '',
                    'hours': None, 'used': used, 'resets_at': resets_at,
                    'disabled': False, 'models': len(names)})
    return out


def bars(buckets, now=None):
    """Place the buckets on the widget's three bars.

    {'five_hour': {...} or None, 'seven_day': {...} or None, 'limits': [...]},
    the shape the claude.ai answer has, so everything downstream of a fetch
    reads an Antigravity account the way it reads any other.

    The session bar takes the first short window (twelve hours or less), the
    weekly bar the first long one (four days or more): the order is the
    backend's, and its first group is the account's main one. What is left
    goes to `limits`, most used first, where the third bar shows the head of
    it under its own name and window.

    When neither window is there (none could be read, or the account has
    only a daily one), the reset times decide: with two or more buckets the
    one that resets soonest is the session and the one that resets last the
    week; one bucket alone goes where its reset says. 'windows' carries how
    long each placed bucket really is, in hours or None, so the caller can
    label a daily bucket as daily instead of as a week; 'names' what the
    backend calls each, for a window whose length could not be read.
    """
    now = datetime.now(timezone.utc) if now is None else now
    live = [b for b in buckets if not b.get('disabled') and b.get('used') is not None]
    session = next((b for b in live if b.get('hours') and b['hours'] <= 12), None)
    weekly = next((b for b in live if b.get('hours') and b['hours'] >= 96), None)
    if session is None and weekly is None and live:
        def due(b):
            moment = when(b.get('resets_at'))
            return (moment - now).total_seconds() if moment else None

        timed = sorted((b for b in live if due(b) is not None), key=due)
        if len(timed) >= 2 and due(timed[0]) != due(timed[-1]):
            session, weekly = timed[0], timed[-1]
        elif timed:
            if due(timed[0]) <= 12 * 3600:
                session = timed[0]
            else:
                weekly = timed[0]
        else:
            session = live[0]

    def bar(b):
        return {'utilization': b['used'], 'resets_at': b.get('resets_at')} if b else None

    rest = sorted((b for b in live if b is not session and b is not weekly),
                  key=lambda b: -b['used'])
    limits = [{'percent': b['used'], 'resets_at': b.get('resets_at'),
               'scope': {'model': {'display_name': b.get('name') or ''}},
               'window_hours': b.get('hours')} for b in rest]
    return {'five_hour': bar(session), 'seven_day': bar(weekly), 'limits': limits,
            'windows': {'session': session.get('hours') if session else None,
                        'weekly': weekly.get('hours') if weekly else None},
            'names': {'session': (session.get('name') or '') if session else '',
                      'weekly': (weekly.get('name') or '') if weekly else ''}}


def shape(result):
    """One line about an answer, for the log: where it came from and what
    each bucket is. No token, no address, no project."""
    parts = []
    for b in result.get('buckets') or []:
        hours = b.get('hours')
        parts.append('[%s|%s|window=%s|hours=%s|used=%s|reset=%s%s]' % (
            b.get('id') or '-', b.get('name') or '-', b.get('window') or '-',
            ('%g' % hours) if hours else '?', b.get('used'),
            'yes' if b.get('resets_at') else 'no',
            '|disabled' if b.get('disabled') else ''))
    return '%s: %d bucket(s) %s' % (result.get('source') or '?', len(parts),
                                    ' '.join(parts))


def _window_passed(result, now):
    for b in result.get('buckets') or []:
        moment = when(b.get('resets_at'))
        if moment is not None and moment.timestamp() <= now:
            return True
    return False


def _read(token, email, post, key, now):
    acct = account(token, post, key, now)
    body = {'project': acct['project']} if acct['project'] else {}
    status, answer = _call('retrieveUserQuotaSummary', body, token, post)
    _check(status, answer)
    buckets, source = parse_summary(answer), 'summary'
    if not any(b['used'] is not None for b in buckets):
        # Nothing to draw in the summary: the per-model quota says the same
        # thing less neatly. Its own failure is not reported over an answer
        # that did come back.
        status, models = _call('fetchAvailableModels', body, token, post)
        if status == 401:
            raise _Stale()
        if status == 200:
            found = parse_models(models)
            if found:
                buckets, source = found, 'models'
    if not any(b['used'] is not None for b in buckets):
        if acct['ineligible']:
            raise Refused('agy_refused', why=acct['ineligible'])
        raise AgyError('agy_no_quota')
    return {'email': email, 'plan': acct['plan'], 'buckets': buckets,
            'source': source}


def usage(post, expect_email=None, now=None, fresh=False):
    """The quota of the login on this computer.

    {'email', 'plan', 'buckets', 'source'}. `expect_email` is the Google
    address the caller is about to show the numbers under: another one is
    OtherAccount, before anything is asked and again once the token endpoint
    has named the login itself.

    `post(url, body, headers=(), form=False)` -> (status or None, text) is
    the transport. `fresh` skips the reuse of a recent answer.
    """
    now = time.time() if now is None else now
    login = read_login()

    def same(a, b):
        return not a or not b or a.strip().lower() == b.strip().lower()

    if not same(expect_email, login.get('email')):
        raise OtherAccount('agy_other_account', email=login['email'])
    key = fingerprint(login.get('refresh') or login.get('access'))
    if not fresh:
        with _LOCK:
            held = _USAGE.get(key)
        if held and now - held[0] < USAGE_GAP_S and not _window_passed(held[1], now):
            return held[1]
    for attempt in (0, 1):
        token, email = access_token(post, login, now, force=bool(attempt))
        if not same(expect_email, email):
            raise OtherAccount('agy_other_account', email=email)
        try:
            result = _read(token, email, post, key, now)
        except _Stale:
            continue
        with _LOCK:
            _USAGE.clear()          # one login per computer: one answer kept
            _USAGE[key] = (now, result)
        return result
    raise LoginRefused('agy_login_refused')


def doctor(post):
    """What can be said about the login and its quota without a secret in it.

    A list of (step, 'ok' | 'fail' | 'info', detail) for a person to read and
    to paste into a bug report. Addresses are cut to their domain.
    """
    def domain(address):
        return ('...@' + address.split('@', 1)[1]) if address and '@' in address else '-'

    steps = []
    path = binary()
    steps.append(('cli', 'ok' if path else 'fail', path or 'not installed'))
    try:
        login = read_login()
    except AgyError as e:
        steps.append(('login', 'fail', e.key))
        return steps
    left = (login['expires'] - time.time()) if login.get('expires') else None
    steps.append(('login', 'ok', 'account %s, method %s, refresh token %s, access token %s' % (
        domain(login.get('email')), login.get('auth_method') or '-',
        'present' if login.get('refresh') else 'MISSING',
        'no expiry' if left is None else ('good for %d s' % left if left > 0
                                          else 'expired %d s ago' % -left))))
    if path:
        try:
            pairs = oauth_clients()
            ids = {cid for cid, _ in pairs}
            steps.append(('oauth client', 'ok' if pairs else 'fail',
                          '%d id(s), %d pairing(s)' % (len(ids), len(pairs))))
        except Exception as e:
            steps.append(('oauth client', 'fail', type(e).__name__))
    try:
        result = usage(post, fresh=True)
    except AgyError as e:
        detail = e.key + (': ' + str(e.data.get('why') or e.data.get('code') or '')
                          if e.data.get('why') or e.data.get('code') else '')
        steps.append(('quota', 'fail', detail))
        return steps
    with _LOCK:
        host = _STATE.get('host')
    steps.append(('host', 'info', host or '-'))
    steps.append(('plan', 'info', result.get('plan') or '-'))
    steps.append(('quota', 'ok', shape(result)))
    placed = bars(result['buckets'])
    steps.append(('bars', 'info', 'session=%s weekly=%s other=%d' % (
        (placed['five_hour'] or {}).get('utilization'),
        (placed['seven_day'] or {}).get('utilization'), len(placed['limits']))))
    return steps
