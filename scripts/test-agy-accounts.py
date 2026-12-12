"""Bench for src/agy_accounts.py: the Antigravity CLI connector on fakes.

    python scripts/test-agy-accounts.py

Nothing here touches the real login or runs the real CLI: the login is a
file in a temporary folder, the CLI is an empty file, and the function that
would run it answers from a script. The answers have the shape `agy usage
--json` really gives (CLI 1.5.9). Exit code 0 when every check holds.
"""
import base64
import io
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone

if hasattr(sys.stdout, 'buffer'):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8',
                                  errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'src'))

BENCH = tempfile.mkdtemp(prefix='agy-bench-')
# The overrides below are read in dev mode only (2.13).
os.environ['CLAUDE_USAGE_DEV'] = '1'
CRED = os.path.join(BENCH, 'login.json')
BINARY = os.path.join(BENCH, 'agy.exe')
SCRATCH = os.path.join(BENCH, 'scratch')
os.makedirs(SCRATCH)
os.environ['CLAUDE_WIDGET_AGY_CRED'] = CRED
os.environ['CLAUDE_WIDGET_AGY_BIN'] = BINARY

import agy_accounts as agy  # noqa: E402

EMAIL = 'person@example.com'
# In the login as they are in a real one, to prove that they go nowhere.
REFRESH = '1//refresh-token-of-the-bench'
ACCESS = 'access-token-of-the-bench'
NOW = 1_800_000_000.0


def id_token(email):
    body = base64.urlsafe_b64encode(json.dumps({'email': email}).encode()).decode().rstrip('=')
    return f'header.{body}.signature'


def write_login(email=EMAIL, stored=True):
    token = {'access_token': ACCESS, 'token_type': 'Bearer', 'refresh_token': REFRESH,
             'expiry': '2027-01-15T07:40:37.0044266-03:00', 'expires_in': 3599}
    login = {'token': token, 'auth_method': 'consumer'}
    if stored:
        login['id_token_email'] = email
    else:
        token['id_token'] = id_token(email)
    with open(CRED, 'w', encoding='utf-8') as f:
        json.dump(login, f)


def iso(seconds_from_now):
    return datetime.fromtimestamp(NOW + seconds_from_now, timezone.utc).strftime(
        '%Y-%m-%dT%H:%M:%SZ')


def bucket(ident, window, left, reset_in, name='Limit Remaining', **more):
    b = {'id': ident, 'name': name, 'description': 'You have used some of it.',
         'window': window}
    if left is not None:
        b['remaining_fraction'] = left
    if reset_in is not None:
        b['reset_time'] = iso(reset_in)
    b.update(more)
    return b


def answer(groups, status='SUCCESS', response='Gemini Models\tWeekly Limit Remaining\t96%\n'):
    """What `agy usage --json` prints, around these groups."""
    return json.dumps({
        'conversation_id': '', 'status': status, 'response': response,
        'duration_seconds': 0, 'num_turns': 0,
        'usage': {'input_tokens': 0, 'output_tokens': 0, 'total_tokens': 0},
        'command': {'name': 'usage', 'data': {
            'description': 'Within each group, models share a weekly limit.',
            'groups': groups}}})


def weekly_only():
    """An account as one really answered: one group, one weekly limit."""
    return [{'name': 'Gemini Models', 'description': 'Models within this group: Gemini 4',
             'buckets': [bucket('gemini-weekly', 'weekly', 0.964356005191803, 6 * 86400,
                                name='Weekly Limit Remaining')]}]


def full():
    """Two groups, each with a five-hour and a weekly limit, and one off."""
    return [
        {'name': 'Gemini Models', 'buckets': [
            bucket('gemini-weekly', 'weekly', 0.9, 5 * 86400),
            bucket('gemini-5h', '5h', 0.63, 2 * 3600)]},
        {'name': 'Third-party Models', 'buckets': [
            bucket('third-5h', 'five_hour', 0.25, 3600),
            bucket('third-weekly', 'weekly', 0.8, 5 * 86400),
            bucket('off', '5h', 0.1, 3600, disabled=True)]}]


class Cli:
    """In place of running the CLI: answers from what it is set to, writes
    the log the real one would, and remembers what it was asked."""

    def __init__(self, groups=None):
        self.calls = []
        self.out = answer(full() if groups is None else groups)
        self.code = 0
        self.err = ''
        self.during = None
        self.logs = []

    def __call__(self, argv, timeout):
        self.calls.append((list(argv), timeout))
        if '--log-file' in argv:
            path = argv[argv.index('--log-file') + 1]
            self.logs.append(path)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(f'OAuth: authenticated successfully as {EMAIL}\n')
        if self.during:
            self.during()
        return self.code, self.out, self.err


CHECKS = []


def check(fn):
    CHECKS.append(fn)
    return fn


def fresh(**kw):
    agy.forget()
    write_login(**kw)
    with open(BINARY, 'wb') as f:
        f.write(b'not a program')


def raises(kind, fn):
    try:
        fn()
    except kind as e:
        return e
    raise AssertionError(f'{kind.__name__} was not raised')


def at(seconds=0):
    return datetime.fromtimestamp(NOW + seconds, timezone.utc)


@check
def reads_who_is_signed_in_and_nothing_else():
    fresh()
    login = agy.read_login()
    assert login == {'email': EMAIL, 'auth_method': 'consumer'}, login
    assert agy.login_present()
    # An older login names nobody outright: the address is in its ID token.
    fresh(stored=False)
    assert agy.read_login()['email'] == EMAIL


@check
def no_login_is_said_as_such():
    fresh()
    os.remove(CRED)
    assert not agy.login_present()
    assert raises(agy.NoLogin, agy.read_login).key == 'agy_no_login'
    with open(CRED, 'w') as f:
        f.write('not json')
    assert raises(agy.AgyError, agy.read_login).key == 'agy_login_unreadable'
    cli = Cli()
    assert raises(agy.AgyError, lambda: agy.usage(cli, now=NOW)).key == 'agy_login_unreadable'
    assert not cli.calls, 'the CLI is not run for nobody'


@check
def the_cli_is_asked_the_way_it_documents():
    fresh()
    cli = Cli()
    result = agy.usage(cli, now=NOW, scratch=SCRATCH)
    (argv, timeout), = cli.calls
    assert argv[0] == BINARY and argv[1] == '--log-file' and argv[3:] == ['usage', '--json']
    assert os.path.dirname(argv[2]) == SCRATCH and timeout == agy.RUN_TIMEOUT_S
    assert result['email'] == EMAIL
    assert [b['id'] for b in result['buckets']] == ['gemini-weekly', 'gemini-5h', 'third-5h',
                                                    'third-weekly', 'off']


@check
def the_runs_log_does_not_outlive_the_run():
    fresh()
    cli = Cli()
    agy.usage(cli, now=NOW, scratch=SCRATCH)
    assert cli.logs and not os.path.exists(cli.logs[0])
    cli.code, cli.out = 1, ''
    raises(agy.CliFailed, lambda: agy.usage(cli, now=NOW, fresh=True, scratch=SCRATCH))
    assert not os.listdir(SCRATCH), 'nor that of a run that failed'


@check
def a_real_answer_is_read():
    fresh()
    result = agy.usage(Cli(weekly_only()), now=NOW)
    b, = result['buckets']
    assert b['name'] == 'Gemini Models' and b['label'] == 'Weekly Limit Remaining'
    assert b['window'] == 'weekly' and b['hours'] == 168.0 and b['used'] == 3.6, b
    assert agy.when(b['resets_at']) == at(6 * 86400)


@check
def a_week_alone_goes_on_the_first_bar():
    fresh()
    placed = agy.bars(agy.usage(Cli(weekly_only()), now=NOW)['buckets'], now=at())
    assert placed['five_hour']['utilization'] == 3.6, 'not an empty bar where the widget folds'
    assert placed['seven_day'] is None and placed['limits'] == []
    assert placed['slots'] == {'first': {'name': 'Gemini Models', 'hours': 168.0, 'main': True},
                               'second': None}
    # A reset time the widget's own parser reads.
    assert datetime.fromisoformat(placed['five_hour']['resets_at']).tzinfo is not None


@check
def a_session_and_a_week_take_the_first_two():
    fresh()
    placed = agy.bars(agy.usage(Cli(), now=NOW)['buckets'], now=at())
    assert placed['five_hour']['utilization'] == 37.0, 'the shorter window, whatever the order'
    assert placed['seven_day']['utilization'] == 10.0
    assert placed['slots']['first']['hours'] == 5.0 and placed['slots']['second']['hours'] == 168.0
    assert [(x['scope']['model']['display_name'], x['window_hours'], x['percent'])
            for x in placed['limits']] == [('Third-party Models', 5.0, 75.0),
                                           ('Third-party Models', 168.0, 20.0)]
    assert all(x['percent'] != 90.0 for x in placed['limits']), 'the disabled one stays out'


@check
def two_weeks_are_told_apart_by_their_group():
    groups = [{'name': 'Gemini Models', 'buckets': [bucket('g', 'weekly', 0.5, 86400)]},
              {'name': 'Third-party Models', 'buckets': [bucket('t', 'weekly', 0.2, 86400)]}]
    placed = agy.bars(agy.parse_usage(answer(groups)), now=at())
    assert placed['slots']['first'] == {'name': 'Gemini Models', 'hours': 168.0, 'main': True}
    assert placed['slots']['second'] == {'name': 'Third-party Models', 'hours': 168.0,
                                         'main': False}
    assert placed['seven_day']['utilization'] == 80.0


@check
def a_spent_bucket_is_full_not_missing():
    groups = [{'name': 'G', 'buckets': [bucket('w', 'weekly', None, 86400),
                                        bucket('silent', '5h', None, None)]}]
    by_id = {b['id']: b for b in agy.parse_usage(answer(groups))}
    assert by_id['w']['used'] == 100.0, 'a zero is what a serializer leaves out'
    assert by_id['silent']['used'] is None
    placed = agy.bars(list(by_id.values()), now=at())
    assert placed['five_hour']['utilization'] == 100.0 and placed['seven_day'] is None


@check
def an_unnamed_window_is_ordered_by_its_reset():
    groups = [{'name': 'G', 'buckets': [bucket('long', '', 0.8, 6 * 86400),
                                        bucket('short', 'rolling', 0.4, 3600)]}]
    placed = agy.bars(agy.parse_usage(answer(groups)), now=at())
    assert placed['five_hour']['utilization'] == 60.0
    assert placed['seven_day']['utilization'] == 20.0
    assert placed['slots']['first']['hours'] is None, 'and its length is not invented'


@check
def the_services_own_spelling_is_read_too():
    text = json.dumps({'status': 'SUCCESS', 'command': {'data': {'groups': [{
        'displayName': 'Gemini Models', 'buckets': [{
            'bucketId': 'x', 'displayName': 'Weekly', 'refreshWindowLabel': 'Weekly',
            'remainingFraction': 0.25, 'resetTime': '2027-01-20T10:00:00.123456789Z'}]}]}}})
    b, = agy.parse_usage('update available\n' + text)
    assert (b['id'], b['name'], b['hours'], b['used']) == ('x', 'Gemini Models', 168.0, 75.0)
    assert b['resets_at'].startswith('2027-01-20T10:00:00.123456')


@check
def another_account_is_refused_before_the_cli_runs():
    fresh(email='someone.else@example.com')
    cli = Cli()
    e = raises(agy.OtherAccount, lambda: agy.usage(cli, expect_email=EMAIL, now=NOW))
    assert e.key == 'agy_other_account' and e.data['email'] == 'someone.else@example.com'
    assert not cli.calls
    assert agy.usage(cli, expect_email='SOMEONE.ELSE@example.com', now=NOW)['buckets']


@check
def a_login_that_changes_hands_mid_run_is_caught():
    fresh()
    cli = Cli()
    cli.during = lambda: write_login(email='someone.else@example.com')
    e = raises(agy.OtherAccount, lambda: agy.usage(cli, expect_email=EMAIL, now=NOW))
    assert e.data['email'] == 'someone.else@example.com'
    # With nobody expected, the answer is said to be the new one's.
    fresh()
    assert agy.usage(cli, now=NOW)['email'] == 'someone.else@example.com'


@check
def without_the_cli_there_is_nobody_to_ask():
    fresh()
    os.remove(BINARY)
    cli = Cli()
    assert raises(agy.NoCli, lambda: agy.usage(cli, now=NOW)).key == 'agy_no_cli'
    assert not cli.calls


@check
def each_way_of_failing_has_its_sentence():
    def failing(code, out='', err=''):
        fresh()
        cli = Cli()
        cli.code, cli.out, cli.err = code, out, err
        return raises(agy.CliFailed, lambda: agy.usage(cli, now=NOW))

    assert failing(None, err='timeout').key == 'agy_cli_timeout'
    e = failing(None, err='Access is denied')
    assert e.key == 'agy_cli_failed' and e.data['why'] == 'Access is denied'
    e = failing(1, err='unknown command "usage"')
    assert e.key == 'agy_cli_failed' and 'unknown command' in e.data['why']
    e = failing(0, out=answer([], status='ERROR', response='You are not logged\ninto Antigravity.'))
    assert e.key == 'agy_cli_failed' and e.data['why'] == 'You are not logged into Antigravity.'
    assert failing(0, out='Welcome to Antigravity').key == 'agy_bad_answer'
    assert failing(0, out=json.dumps({'status': 'SUCCESS'})).key == 'agy_bad_answer'
    assert failing(0, out=answer([])).key == 'agy_no_quota'
    assert len(failing(1, err='x' * 5000).data['why']) <= 201


@check
def a_recent_answer_is_reused():
    fresh()
    cli = Cli(weekly_only())
    first = agy.usage(cli, now=NOW)
    assert agy.usage(cli, now=NOW + agy.REUSE_S - 1) is first and len(cli.calls) == 1
    agy.usage(cli, now=NOW + agy.REUSE_S + 1)
    assert len(cli.calls) == 2
    agy.usage(cli, now=NOW + agy.REUSE_S + 2, fresh=True)
    assert len(cli.calls) == 3, 'unless it is asked anew'
    # Never past a window that has reset: the numbers are of the old one.
    fresh()
    cli = Cli()
    agy.usage(cli, now=NOW)
    agy.usage(cli, now=NOW + 60)
    assert len(cli.calls) == 1
    cli.out = answer(weekly_only())
    assert agy.usage(cli, now=NOW + 3601)['buckets'][0]['id'] == 'gemini-weekly'
    # Nor for another account than the one it was of.
    write_login(email='someone.else@example.com')
    agy.usage(cli, now=NOW + 3602)
    assert len(cli.calls) == 3


@check
def nothing_is_written_and_no_secret_is_said():
    fresh()
    before = open(CRED, 'rb').read()
    cli = Cli()
    result = agy.usage(cli, now=NOW, scratch=SCRATCH)
    assert open(CRED, 'rb').read() == before, 'the login is never written'
    assert open(BINARY, 'rb').read() == b'not a program'
    said = ' '.join([agy.shape(result), json.dumps(result), json.dumps(agy.read_login())]
                    + [str(part) for step in agy.doctor(cli, scratch=SCRATCH) for part in step])
    for secret in (REFRESH, ACCESS):
        assert secret not in said, f'{secret!r} reached a report'
    for argv, _timeout in cli.calls:
        assert not any(REFRESH in a or ACCESS in a or EMAIL in a for a in argv)


@check
def the_doctor_reads_as_a_report():
    fresh()
    steps = agy.doctor(Cli(weekly_only()), scratch=SCRATCH)
    assert [s[0] for s in steps] == ['cli', 'login', 'usage', 'bars'], steps
    assert all(s[1] in ('ok', 'info') for s in steps), steps
    assert EMAIL not in str(steps) and '...@example.com' in steps[1][2]
    assert 'first=3.6% of Gemini Models (168h) second=- third=-' in steps[3][2], steps[3]
    cli = Cli()
    cli.code, cli.out, cli.err = 1, '', f'no license for {EMAIL}'
    steps = agy.doctor(cli)
    assert steps[-1][:2] == ('usage', 'fail') and EMAIL not in steps[-1][2], steps[-1]
    os.remove(CRED)
    assert agy.doctor(Cli())[-1] == ('login', 'fail', 'agy_no_login')


@check
def windows_and_moments_are_read():
    for text in ('5h', '5-hour', 'FIVE_HOUR', 'five_hour', '18000s', 'PT5H', 'rolling 5 hours'):
        assert agy.window_hours(text) == 5.0, text
    for text in ('weekly', 'Weekly', 'P7D', '7d', '604800s', '1w', 'gemini-weekly'):
        assert agy.window_hours(text) == 168.0, text
    assert agy.window_hours('daily') == 24.0
    for text in ('Gemini 3 Pro', 'gemini-2.5-flash', 'claude 3 5 sonnet', 'rolling', ''):
        assert agy.window_hours(text) is None, text
    assert agy.when('2026-12-17T18:57:41Z') == datetime(2026, 12, 17, 18, 57, 41,
                                                         tzinfo=timezone.utc)
    assert agy.when('2026-11-16T07:40:37.0044266-03:00').utcoffset().total_seconds() == -10800
    assert agy.when('not a time') is None and agy.when(None) is None


def write_login_without_address():
    """A login as the CLI of December 2026 stores it: no address in it."""
    token = {'access_token': ACCESS, 'token_type': 'Bearer', 'refresh_token': REFRESH,
             'expiry': '2027-01-15T07:40:37.0044266-03:00', 'expires_in': 3599}
    with open(CRED, 'w', encoding='utf-8') as f:
        json.dump({'token': token, 'auth_method': 'consumer'}, f)


@check
def a_login_without_address_is_named_by_the_runs_log():
    # 2026-12-12: the CLI no longer stores the address, but its log of the
    # run says "authenticated successfully as" it. The account is checked
    # against that, and can be added.
    fresh()
    write_login_without_address()
    assert agy.read_login()['email'] == ''
    cli = Cli()
    result = agy.usage(cli, now=NOW, scratch=SCRATCH)
    assert result['email'] == EMAIL, result['email']
    assert agy.usage(Cli(), expect_email=EMAIL.upper(), now=NOW, fresh=True,
                     scratch=SCRATCH)['buckets']
    e = raises(agy.OtherAccount, lambda: agy.usage(Cli(), expect_email='other@example.com',
                                                   now=NOW, fresh=True, scratch=SCRATCH))
    assert e.data.get('email') == EMAIL
    # And nothing in the log either: whose the quota is cannot be told.
    quiet = Cli()
    quiet.logs_say = ''

    def no_name(argv, timeout):
        quiet.calls.append((list(argv), timeout))
        with open(argv[argv.index('--log-file') + 1], 'w', encoding='utf-8') as f:
            f.write('nothing about who\n')
        return quiet.code, quiet.out, quiet.err
    assert raises(agy.AgyError, lambda: agy.usage(no_name, expect_email=EMAIL, now=NOW,
                                                  fresh=True, scratch=SCRATCH)).key \
        == 'agy_login_unreadable'


@check
def the_log_of_a_run_stopped_half_way_does_not_stay():
    # 2026-12-12: a CLI updating itself past the time limit held its log
    # open, and the file stayed in the widget's folder, address and all.
    fresh()
    stale = os.path.join(SCRATCH, 'agy-usage-424242.log')
    with open(stale, 'w', encoding='utf-8') as f:
        f.write(f'OAuth: authenticated successfully as {EMAIL}\n')
    old = time.time() - 600
    os.utime(stale, (old, old))
    agy.usage(Cli(), now=NOW, fresh=True, scratch=SCRATCH)
    assert not os.path.exists(stale)


@check
def a_reading_due_at_its_interval_is_never_the_old_one():
    # Review of 2.13: reused for the whole interval, a reading due at it came
    # a moment short and reused the answer, and the next real one came at
    # twice the interval. The reuse counts from the start of the round.
    fresh()
    cli = Cli(weekly_only())
    agy.usage(cli, now=NOW + 3, since=NOW)
    agy.usage(cli, now=NOW + agy.USAGE_GAP_S - 2, since=NOW + agy.USAGE_GAP_S - 2)
    assert len(cli.calls) == 2, 'the round at the interval, less its slack, asks anew'


@check
def every_run_has_a_log_of_its_own_and_none_stays():
    # Review of 2.13: a log named by the process alone was the one a run
    # stopped half way had left, and the next run read it.
    fresh()
    cli = Cli(weekly_only())
    agy.usage(cli, now=NOW, fresh=True, scratch=SCRATCH)
    agy.usage(cli, now=NOW + 1, fresh=True, scratch=SCRATCH)
    assert len(set(cli.logs)) == 2, cli.logs
    assert not any(os.path.exists(p) for p in cli.logs)
    left = os.path.join(SCRATCH, 'agy-usage-1-2.log')
    with open(left, 'w', encoding='utf-8') as f:
        f.write(f'OAuth: authenticated successfully as {EMAIL}\n')
    old = time.time() - 600
    os.utime(left, (old, old))
    agy.sweep_logs(SCRATCH)
    assert not os.path.exists(left), 'swept at the start of the widget'


@check
def the_last_address_a_log_names_counts():
    path = os.path.join(SCRATCH, 'two-names.log')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('OAuth: authenticated successfully as first@example.com\n')
        f.write('OAuth: authenticated successfully as second@example.com\n')
    try:
        assert agy._email_in_log(path) == 'second@example.com'
    finally:
        os.remove(path)


@check
def the_address_the_cli_last_named_is_kept_for_the_account_page():
    # Review of 2.13: with no address in the stored login (the CLI of
    # December 2026), the account page said "in use here" while the CLI was
    # signed in as another account.
    fresh()
    with open(CRED, 'w', encoding='utf-8') as f:
        json.dump({'token': {'access_token': ACCESS, 'refresh_token': REFRESH},
                   'auth_method': 'consumer'}, f)
    assert agy.read_login()['email'] == ''
    raises(agy.OtherAccount, lambda: agy.usage(Cli(), expect_email='other@example.com',
                                               now=NOW, fresh=True, scratch=SCRATCH))
    assert agy.last_email() == EMAIL, agy.last_email()


@check
def a_refused_answer_is_kept_for_the_account_it_belongs_to():
    # Second review of 2.13: with two accounts of this CLI, the one not
    # signed in ran the CLI and threw the answer away, and the one signed in
    # ran it again a moment later.
    fresh()
    with open(CRED, 'w', encoding='utf-8') as f:
        json.dump({'token': {'access_token': ACCESS, 'refresh_token': REFRESH},
                   'auth_method': 'consumer'}, f)
    cli = Cli(weekly_only())
    raises(agy.OtherAccount, lambda: agy.usage(cli, expect_email='other@example.com',
                                               now=NOW, scratch=SCRATCH))
    got = agy.usage(cli, expect_email=EMAIL, now=NOW + 30, scratch=SCRATCH)
    assert got['email'] == EMAIL and len(cli.calls) == 1, len(cli.calls)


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
