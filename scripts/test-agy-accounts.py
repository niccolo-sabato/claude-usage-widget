"""Bench for src/agy_accounts.py: the Antigravity CLI connector on fakes.

    python scripts/test-agy-accounts.py

Nothing here touches the real login, the real CLI or the network: the login
is a file in a temporary folder, the CLI is a file of noise with an invented
OAuth client in it, and the transport is a function that answers from a
script. Exit code 0 when every check holds.
"""
import base64
import io
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

if hasattr(sys.stdout, 'buffer'):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8',
                                  errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'src'))

BENCH = tempfile.mkdtemp(prefix='agy-bench-')
CRED = os.path.join(BENCH, 'login.json')
BINARY = os.path.join(BENCH, 'agy.exe')
STATE = os.path.join(BENCH, 'state')
os.environ['CLAUDE_WIDGET_AGY_CRED'] = CRED
os.environ['CLAUDE_WIDGET_AGY_BIN'] = BINARY
os.environ['CLAUDE_WIDGET_AGY_STATE'] = STATE
os.environ.pop('CLAUDE_WIDGET_AGY_HOST', None)

import agy_accounts as agy  # noqa: E402

# Invented, and assembled here so that no scanner takes them for real ones.
GOOD_ID = agy.CLIENT_ID_HINT
OTHER_ID = '884354919052-' + 'b' * 32 + '.apps.googleusercontent.com'
HEAD = 'GOC' + 'SPX-'
GOOD_SECRET = HEAD + 'g' * 28
WRONG_SECRET = HEAD + 'w' * 28
EMAIL = 'person@example.com'
REFRESH = '1//refresh-token-of-the-bench'
NOW = 1_800_000_000.0


def id_token(email):
    body = base64.urlsafe_b64encode(json.dumps({'email': email}).encode()).decode().rstrip('=')
    return f'header.{body}.signature'


def write_login(email=EMAIL, access='stale-access', expires_in=-3600, refresh=REFRESH):
    expiry = datetime.fromtimestamp(NOW + expires_in, timezone(timedelta(hours=-3)))
    # Seven fractional digits, as Go writes them.
    stamp = expiry.strftime('%Y-%m-%dT%H:%M:%S') + '.0044266-03:00'
    with open(CRED, 'w', encoding='utf-8') as f:
        json.dump({'token': {'access_token': access, 'token_type': 'Bearer',
                             'refresh_token': refresh, 'expiry': stamp,
                             'expires_in': 3599},
                   'auth_method': 'consumer', 'id_token_email': email}, f)


def write_binary():
    # Strings end to end with no separator, as in a Go binary, between noise.
    noise = bytes(range(256)) * 40
    with open(BINARY, 'wb') as f:
        f.write(noise + b'deprecated_as_an_error' + GOOD_ID.encode() + b'cannot fork')
        f.write(noise + WRONG_SECRET.encode() + b'CORTEX_STEP' + noise)
        f.write(OTHER_ID.encode() + b'[AuthProvider]' + noise)
        f.write(b'transport error' + GOOD_SECRET.encode() + b'universe' + noise)


def iso(seconds_from_now):
    return datetime.fromtimestamp(NOW + seconds_from_now, timezone.utc).strftime(
        '%Y-%m-%dT%H:%M:%S.123456789Z')


SUMMARY = {
    'groups': [
        {'displayName': 'Gemini models', 'buckets': [
            {'bucketId': 'gemini-5h', 'displayName': 'Gemini', 'window': '5h',
             'remainingFraction': 0.63, 'resetTime': iso(2 * 3600)},
            {'bucketId': 'gemini-weekly', 'displayName': 'Gemini', 'window': 'WEEKLY',
             'remainingFraction': 0.9, 'resetTime': iso(5 * 86400)}]},
        {'displayName': 'Third-party models', 'buckets': [
            {'bucketId': 'third-5h', 'displayName': 'Third-party', 'window': '18000s',
             'remainingFraction': 0.25, 'resetTime': iso(3600)},
            {'bucketId': 'off', 'displayName': 'Off', 'window': '5h',
             'remainingFraction': 0.1, 'disabled': True}]}],
}


class Net:
    """A transport that answers from a table and remembers what it was asked."""

    def __init__(self, summary=None, load=None, models=None):
        self.calls = []
        self.summary = SUMMARY if summary is None else summary
        self.load = load if load is not None else {
            'currentTier': {'id': 'free-tier', 'name': 'Antigravity Free'},
            'cloudaicompanionProject': 'project-of-the-bench'}
        self.models = models or {}
        self.token_answer = None      # (status, body) to force
        self.api_status = {}          # method -> status to force, once
        self.dead_hosts = set()
        self.email = EMAIL
        self.issued = 0

    def __call__(self, url, body, headers=(), form=False):
        self.calls.append((url, body, tuple(headers), form))
        if url == agy.TOKEN_URL:
            assert form, 'the token request is a form'
            sent = {k: v[0] for k, v in parse_qs(body).items()}
            assert sent['grant_type'] == 'refresh_token'
            if self.token_answer:
                return self.token_answer
            if sent['client_id'] != GOOD_ID:
                return 400, json.dumps({'error': 'unauthorized_client'})
            if sent['client_secret'] != GOOD_SECRET:
                return 401, json.dumps({'error': 'invalid_client'})
            if sent['refresh_token'] != REFRESH:
                return 400, json.dumps({'error': 'invalid_grant'})
            self.issued += 1
            return 200, json.dumps({'access_token': f'fresh-access-{self.issued}',
                                    'expires_in': 3599, 'token_type': 'Bearer',
                                    'id_token': id_token(self.email)})
        host, _, method = url.partition('/v1internal:')
        if host in self.dead_hosts:
            return None, ''
        auth = next((h for h in headers if h.startswith('Authorization: Bearer ')), '')
        token = auth.rpartition(' ')[2]
        forced = self.api_status.pop(method, None)
        if forced:
            return forced, json.dumps({'error': {'code': forced, 'message':
                                                 'You do not have a valid license.'}})
        if not token.startswith('fresh-access-') and token != 'live-access':
            return 401, json.dumps({'error': {'code': 401, 'status': 'UNAUTHENTICATED'}})
        if method == 'loadCodeAssist':
            return 200, json.dumps(self.load)
        if method == 'retrieveUserQuotaSummary':
            return 200, json.dumps(self.summary)
        if method == 'fetchAvailableModels':
            return 200, json.dumps(self.models)
        return 404, ''

    def asked(self, what):
        return [c for c in self.calls if what in c[0]]


CHECKS = []


def check(fn):
    CHECKS.append(fn)
    return fn


def fresh(**kw):
    agy.forget()
    write_login(**kw)
    write_binary()


def raises(kind, fn):
    try:
        fn()
    except kind as e:
        return e
    raise AssertionError(f'{kind.__name__} was not raised')


@check
def reads_the_stored_login():
    fresh()
    login = agy.read_login()
    assert login['refresh'] == REFRESH and login['email'] == EMAIL
    assert login['auth_method'] == 'consumer'
    assert abs(login['expires'] - (NOW - 3600)) < 1, login['expires']
    assert agy.login_present()


@check
def no_login_is_said_as_such():
    fresh()
    os.remove(CRED)
    assert not agy.login_present()
    assert raises(agy.NoLogin, agy.read_login).key == 'agy_no_login'
    with open(CRED, 'w') as f:
        f.write('not json')
    assert raises(agy.AgyError, agy.read_login).key == 'agy_login_unreadable'


@check
def finds_the_client_in_the_binary():
    fresh()
    pairs = agy.oauth_clients()
    assert pairs[0][0] == GOOD_ID, 'the hinted id is tried first'
    assert (GOOD_ID, GOOD_SECRET) in pairs and (OTHER_ID, WRONG_SECRET) in pairs
    assert len(pairs) == 4, pairs


@check
def renews_past_a_wrong_client():
    fresh()
    net = Net()
    result = agy.usage(net, expect_email=EMAIL, now=NOW)
    tokens = net.asked('oauth2.googleapis.com')
    assert len(tokens) == 2, 'one wrong secret, then the right one'
    assert result['email'] == EMAIL and result['plan'] == 'Antigravity Free'
    assert result['source'] == 'summary'
    assert [b['id'] for b in result['buckets']] == ['gemini-5h', 'gemini-weekly',
                                                    'third-5h', 'off']
    # The pairing that worked is tried first next time.
    assert agy.oauth_clients()[0] == (GOOD_ID, GOOD_SECRET)


@check
def places_the_buckets_on_the_bars():
    fresh()
    result = agy.usage(Net(), now=NOW)
    placed = agy.bars(result['buckets'], now=datetime.fromtimestamp(NOW, timezone.utc))
    assert placed['five_hour']['utilization'] == 37.0, placed
    assert placed['seven_day']['utilization'] == 10.0, placed
    assert placed['windows'] == {'session': 5.0, 'weekly': 168.0}
    assert len(placed['limits']) == 1, 'the disabled bucket stays out'
    third = placed['limits'][0]
    assert third['percent'] == 75.0 and third['window_hours'] == 5.0
    assert third['scope']['model']['display_name'] == 'Third-party'
    # A reset time the widget's own parser reads.
    assert datetime.fromisoformat(placed['five_hour']['resets_at']).tzinfo is not None


@check
def an_exhausted_bucket_is_full_not_missing():
    # proto3 leaves a zero out: no remainingFraction, a reset time.
    fresh()
    net = Net(summary={'buckets': [
        {'bucketId': 'w', 'window': 'weekly', 'resetTime': iso(86400)},
        {'bucketId': 'silent', 'window': '5h'}]})
    result = agy.usage(net, now=NOW)
    by_id = {b['id']: b for b in result['buckets']}
    assert by_id['w']['used'] == 100.0
    assert by_id['silent']['used'] is None
    placed = agy.bars(result['buckets'])
    assert placed['seven_day']['utilization'] == 100.0 and placed['five_hour'] is None


@check
def unknown_windows_are_placed_by_their_reset():
    now = datetime.fromtimestamp(NOW, timezone.utc)
    two = [{'id': 'a', 'name': 'A', 'hours': None, 'used': 20.0,
            'resets_at': agy._iso(agy.when(iso(6 * 86400)))},
           {'id': 'b', 'name': 'B', 'hours': None, 'used': 60.0,
            'resets_at': agy._iso(agy.when(iso(3600)))}]
    placed = agy.bars(two, now=now)
    assert placed['five_hour']['utilization'] == 60.0
    assert placed['seven_day']['utilization'] == 20.0
    daily = [{'id': 'd', 'name': 'Daily', 'hours': 24.0, 'used': 40.0,
              'resets_at': agy._iso(agy.when(iso(20 * 3600)))}]
    placed = agy.bars(daily, now=now)
    assert placed['seven_day']['utilization'] == 40.0 and placed['five_hour'] is None
    assert placed['windows']['weekly'] == 24.0, 'so that it is labelled as a day'


@check
def another_account_is_refused():
    fresh(email='someone.else@example.com')
    net = Net()
    e = raises(agy.OtherAccount, lambda: agy.usage(net, expect_email=EMAIL, now=NOW))
    assert e.data['email'] == 'someone.else@example.com'
    assert not net.calls, 'nothing is asked for an account that is not this one'
    # The stored address can lag: the token endpoint's word decides too.
    fresh()
    net = Net()
    net.email = 'someone.else@example.com'
    e = raises(agy.OtherAccount, lambda: agy.usage(net, expect_email=EMAIL, now=NOW))
    assert not net.asked('v1internal'), 'no quota is read under the wrong name'


@check
def a_refused_login_says_sign_in_again():
    fresh(refresh='1//revoked')
    e = raises(agy.LoginRefused, lambda: agy.usage(Net(), now=NOW))
    assert e.key == 'agy_login_refused'


@check
def the_clis_own_token_is_used_while_it_lasts():
    fresh(access='live-access', expires_in=1800)
    net = Net()
    agy.usage(net, now=NOW)
    assert not net.asked('oauth2.googleapis.com'), 'no renewal was needed'


@check
def a_refused_access_token_is_renewed_once():
    fresh(access='revoked-early', expires_in=1800)
    net = Net()
    result = agy.usage(net, now=NOW)
    assert len(net.asked('oauth2.googleapis.com')) == 2
    assert result['buckets']


@check
def without_the_cli_there_is_nothing_to_renew_with():
    fresh()
    os.remove(BINARY)
    assert raises(agy.AgyError, lambda: agy.usage(Net(), now=NOW)).key == 'agy_no_cli'
    # But its own token still reads, while it lasts.
    fresh(access='live-access', expires_in=1800)
    os.remove(BINARY)
    assert agy.usage(Net(), now=NOW)['buckets']


@check
def a_403_carries_the_servers_own_words():
    fresh()
    net = Net()
    net.api_status['retrieveUserQuotaSummary'] = 403
    e = raises(agy.Refused, lambda: agy.usage(net, now=NOW))
    assert e.key == 'agy_refused' and 'license' in e.data['why']


@check
def a_429_is_a_wait_not_a_fault():
    fresh()
    net = Net()
    net.api_status['retrieveUserQuotaSummary'] = 429
    assert raises(agy.RateLimited, lambda: agy.usage(net, now=NOW)).key == 'agy_rate_limited'


@check
def a_silent_host_hands_over_to_the_next():
    fresh()
    net = Net()
    net.dead_hosts.add(agy.HOSTS[0])
    assert agy.usage(net, now=NOW)['buckets']
    assert agy.hosts()[0] == agy.HOSTS[1], 'the one that answered is asked first'
    net.dead_hosts.update(agy.HOSTS)
    agy.forget()
    assert raises(agy.NoAnswer, lambda: agy.usage(net, now=NOW)).key == 'agy_no_answer'


@check
def the_models_answer_is_the_fallback():
    fresh()
    net = Net(summary={}, models={'models': {
        'gemini-3-pro': {'displayName': 'Gemini 3 Pro',
                         'quotaInfo': {'remainingFraction': 0.5, 'resetTime': iso(7200)}},
        'gemini-3-flash': {'displayName': 'Gemini 3 Flash',
                           'quotaInfo': {'remainingFraction': 0.5, 'resetTime': iso(7200)}},
        'other': {'displayName': 'Other', 'quotaInfo': {'remainingFraction': 0.8,
                                                        'resetTime': iso(86400 * 6)}},
        'no-quota': {'displayName': 'Nothing'}}})
    result = agy.usage(net, now=NOW)
    assert result['source'] == 'models'
    assert len(result['buckets']) == 2, 'two models of one pool are one bucket'
    placed = agy.bars(result['buckets'], now=datetime.fromtimestamp(NOW, timezone.utc))
    assert placed['five_hour']['utilization'] == 50.0
    assert placed['seven_day']['utilization'] == 20.0


@check
def nothing_to_show_gives_the_reason():
    fresh()
    net = Net(summary={}, load={'ineligibleTiers': [{
        'reasonCode': 'UNSUPPORTED_LOCATION',
        'reasonMessage': 'Antigravity is not available in your region.'}]})
    e = raises(agy.Refused, lambda: agy.usage(net, now=NOW))
    assert 'region' in e.data['why']
    fresh()
    assert raises(agy.AgyError, lambda: agy.usage(Net(summary={}), now=NOW)).key == 'agy_no_quota'


@check
def a_recent_answer_is_reused():
    fresh()
    net = Net()
    first = agy.usage(net, now=NOW)
    asked = len(net.calls)
    assert agy.usage(net, now=NOW + 30) is first
    assert len(net.calls) == asked, 'nothing was asked again'
    agy.usage(net, now=NOW + agy.USAGE_GAP_S + 1)
    assert len(net.calls) > asked
    # And never past a window that has reset.
    asked = len(net.calls)
    agy.usage(net, now=NOW + 3600 + 5)
    assert len(net.calls) > asked


@check
def the_project_falls_back_to_the_clis_cache():
    fresh()
    os.makedirs(os.path.join(STATE, 'cache'), exist_ok=True)
    with open(os.path.join(STATE, 'cache', 'default_project_id.txt'), 'w') as f:
        f.write('cached-project-1\n')
    net = Net(load={'currentTier': {'name': 'Free'}})
    agy.usage(net, now=NOW)
    sent = json.loads(net.asked('retrieveUserQuotaSummary')[0][1])
    assert sent == {'project': 'cached-project-1'}, sent
    os.remove(os.path.join(STATE, 'cache', 'default_project_id.txt'))


@check
def nothing_is_written_and_nothing_secret_is_said():
    fresh()
    before = open(CRED, 'rb').read()
    binary_before = os.path.getsize(BINARY)
    net = Net()
    result = agy.usage(net, now=NOW)
    assert open(CRED, 'rb').read() == before, 'the login is never written'
    assert os.path.getsize(BINARY) == binary_before
    said = agy.shape(result) + ' ' + ' '.join(
        str(part) for step in agy.doctor(net) for part in step)
    for secret in (REFRESH, 'fresh-access', 'stale-access', GOOD_SECRET, EMAIL,
                   'project-of-the-bench'):
        assert secret not in said, f'{secret!r} reached a report'
    # The refresh token travels in the body, never in the URL or a header.
    for url, body, headers, _form in net.calls:
        assert REFRESH not in url and all(REFRESH not in h for h in headers)


@check
def the_doctor_reads_as_a_report():
    fresh()
    steps = agy.doctor(Net())
    names = [s[0] for s in steps]
    assert names == ['cli', 'login', 'oauth client', 'host', 'plan', 'quota', 'bars'], names
    assert all(s[1] in ('ok', 'info') for s in steps), steps
    os.remove(CRED)
    agy.forget()
    assert agy.doctor(Net())[-1] == ('login', 'fail', 'agy_no_login')


def main():
    failed = 0
    for fn in CHECKS:
        try:
            fn()
        except Exception as e:
            failed += 1
            print(f'FAIL  {fn.__name__}: {type(e).__name__}: {e}')
        else:
            print(f'ok    {fn.__name__}')
    print(f'{len(CHECKS) - failed}/{len(CHECKS)} checks hold')
    return 1 if failed else 0


if __name__ == '__main__':
    try:
        code = main()
    finally:
        import shutil
        shutil.rmtree(BENCH, ignore_errors=True)
    sys.exit(code)
