"""Bench for the Antigravity account inside the widget itself.

    python scripts/test-agy-widget.py

Loads widget.pyw as a module in dev mode and drives a real Widget for a few
seconds (its window is placed off every screen). Nothing real is touched: the config
and the log are files in a temporary folder, the Antigravity login and CLI
are the fake ones of test-agy-accounts.py, and the roads to claude.ai are
closed, so no program is run and no request leaves the computer. Exit code 0
when every check holds.
"""
import importlib.machinery
import importlib.util

import json
import os
import sys
import time

# stdout is wrapped in UTF-8 by test-agy-accounts.py, loaded below: wrapped
# here as well, the first wrapper would close the stream on its way out.
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ['CLAUDE_USAGE_DEV'] = '1'
os.environ.pop('CLAUDE_USAGE_REAL_CC', None)


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_file_location(name, path, loader=loader)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# The fakes first: loading them points the Antigravity module at a login
# and a CLI of their own.
bench = load('agy_bench', os.path.join(HERE, 'test-agy-accounts.py'))
bench.NOW = time.time()
agy = bench.agy
w = load('widget', os.path.join(HERE, '..', 'src', 'widget.pyw'))
# A click elsewhere on the desk while this runs must not fold the views it
# opens: every press counts as one on the widget.
w._own_window_at = lambda x, y: True

w.CFG = os.path.join(bench.BENCH, 'config.json')
w.CFG_BAK = w.CFG + '.bak'
w.LOG_FILE = os.path.join(bench.BENCH, 'widget.log')


def refuse(*_a, **_k):
    raise PermissionError('the bench does not talk to claude.ai')


CLAUDE_ASKED = []


def claude_answer(src):
    """In place of claude.ai, for an account read with a session key."""
    CLAUDE_ASKED.append(src.get('id'))
    if CLAUDE_GONE['on']:
        raise PermissionError('expired')
    soon = (w.datetime.now(w.timezone.utc) + w.timedelta(hours=2)).isoformat()
    later = (w.datetime.now(w.timezone.utc) + w.timedelta(days=3)).isoformat()
    return {'five_hour': {'utilization': 42.0, 'resets_at': soon},
            'seven_day': {'utilization': 12.0, 'resets_at': later},
            'limits': [{'percent': 7.0, 'resets_at': later,
                        'scope': {'model': {'display_name': 'Fable'}}}]}, None


# No road to claude.ai from here, whatever the widget decides to read.
CLAUDE_GONE = {'on': False}
w._fetch_usage_key = claude_answer
REAL_FETCH_CC = w.fetch_usage_claude_code
REAL_CURL = w._curl_call
w.fetch_usage_claude_code = refuse
# An account not on show is read at every round here, not at its interval.
w.Widget._other_gap_s = lambda self, acc: 0
# Off every screen, and kept there: no window of a bench on the desk.
w._place_on_screen = lambda x, y, ww, hh, min_visible=20: (x, y, False)
w.Widget._schedule_update_check = lambda self: HOLD.__setitem__('widget', self)

HOLD = {}
CLI = bench.Cli()
REAL_RUN = w.agy_run
w.agy_run = CLI
CLAUDE = {'id': 'claude-1', 'name': 'Work', 'session_key': w.SESSION_KEY_PREFIX + 'x' * 40,
          'org_id': '11111111-2222-3333-4444-555555555555', 'email': bench.EMAIL,
          'plan': 'Max'}
AGY = {'id': 'agy-1', 'name': 'Antigravity', 'provider': 'antigravity',
       'agy_linked': True, 'session_key': '', 'org_id': '', 'email': bench.EMAIL,
       'plan': ''}
FAILED = []


def check(what, ok, detail=''):
    print(('ok    ' if ok else 'FAIL  ') + what + (f': {detail}' if detail and not ok else ''))
    if not ok:
        FAILED.append(what)


def model_checks():
    """What needs no window."""
    cfg = {'accounts': [dict(CLAUDE), dict(AGY)], 'active_account': 'agy-1'}
    claude, google = cfg['accounts']
    check('an antigravity account has one way in',
          w.account_methods(google) == (w.AUTH_AGY,) and w.has_credentials(cfg))
    check('a claude account keeps its own', w.account_methods(claude) == (w.AUTH_KEY,))
    check('the same address finds the claude account only',
          w.find_account_by_identity(cfg, None, bench.EMAIL) is claude
          and w.find_agy_account(cfg, bench.EMAIL.upper()) is google)
    google['session_key'] = claude['session_key']
    check('a stray session key reads nothing of it',
          w.account_methods(google) == (w.AUTH_AGY,))
    google['session_key'] = ''

    bench.fresh()
    data, rotation = w.fetch_usage(cfg)
    check('fetch_usage reads it in the widget\'s shape',
          rotation is None and data['provider'] == w.PROVIDER_AGY
          and data['five_hour']['utilization'] == 37.0
          and data['seven_day']['utilization'] == 10.0
          and w.scoped_model(data)[2] == 'Third-party Models'
          and data['slots']['first']['hours'] == 5.0, data)
    check('the self-test asks it anew', w._selftest_api(cfg) == ('ok', w.t('selftest_api_agy')))

    bench.fresh(email='someone.else@example.com')
    try:
        w.fetch_usage(cfg)
        check('another account is an error of its own', False, 'nothing raised')
    except w.AgyProblem as e:
        check('another account is an error of its own',
              'someone.else@example.com' in str(e)
              and not isinstance(e, PermissionError), str(e))

    bench.fresh()
    CLI.code, CLI.err, kept = 1, 'unknown command "usage"', CLI.out
    CLI.out = ''
    try:
        w.fetch_usage(cfg)
        check('a CLI that fails is said in its own words', False, 'nothing raised')
    except w.AgyProblem as e:
        check('a CLI that fails is said in its own words',
              'unknown command' in str(e) and str(e) != 'agy_cli_failed', str(e))
    CLI.code, CLI.err, CLI.out = 0, '', kept

    said = w.agy_say(agy.AgyError('agy_cli_failed', why=None))
    check('a sentence survives a missing value', said.endswith(': ?'), said)
    check('the real CLI is never run from a bench',
          REAL_RUN([bench.BINARY, 'usage', '--json'], 5) == (None, '', 'bench'))


REAL_MAINLOOP = w.tk.Tk.mainloop


def drive(root, *_a):
    """The main loop, with the script below running inside it: an answer
    from a worker thread is only delivered to a loop that is really running.
    The script yields (seconds, condition) to wait, and is sent back whether
    the condition came true in time."""
    steps = script(root)
    state = {'deadline': 0.0, 'until': None}

    def finish():
        try:
            root.destroy()
        except Exception:
            pass

    def advance(result=None):
        try:
            seconds, until = steps.send(result)
        except StopIteration:
            finish()
            return
        except Exception:
            import traceback
            check('the drive ran to its end', False, traceback.format_exc())
            finish()
            return
        state['deadline'], state['until'] = time.time() + seconds, until
        root.after(20, poll)

    def poll():
        until = state['until']
        if until is not None and until():
            advance(True)
        elif time.time() >= state['deadline']:
            advance(until is None)
        else:
            root.after(20, poll)

    root.after(50, advance)
    REAL_MAINLOOP(root)


def script(root):
    """What is done to the widget, step by step."""
    widget = HOLD['widget']
    labels = lambda: (widget.s_session.lbl.cget('text'),  # noqa: E731
                      widget.s_weekly.lbl.cget('text'),
                      widget.s_sonnet.lbl.cget('text'))
    def blocks():
        """The accounts under the bars: name -> (its lines, its note)."""
        found = {}
        if not widget.others_frame.winfo_manager():
            return found
        for made in widget._others_rows.values():
            lines = [(sec.lbl.cget('text'), f'{int(sec._pct)}%')
                     for sec in made['rows'].values()]
            note = made['note'].cget('text') if made['note'] is not None else ''
            found[made['head'].cget('text')] = (lines, note)
        return found

    try:
        check('the first answer lands', (yield 15, lambda: widget._has_usage))
        check('the other account is under the bars, with its own numbers',
              (yield 10, lambda: blocks().get('Work \u00b7 Claude', ([], ''))[0] != [])
              and blocks() == {'Work \u00b7 Claude': ([('Sessão atual', '42%')], '')},
              blocks())
        yield 0.3, None         # the new height lands at the next idle
        tall = widget.root.winfo_height()
        widget.root.update_idletasks()      # laid out, whatever the timers allowed
        other = widget._other_sections()[0]
        check('its bar is the size of the bars above, with its reset under it',
              other.cv.winfo_height() == widget.s_session.cv.winfo_height() == w.BAR_H
              and other.cv.winfo_width() == widget.s_session.cv.winfo_width()
              and other.lbl.cget('font') == widget.s_session.lbl.cget('font')
              and other.lbl_sub.cget('text').startswith('reset'),
              (other.cv.winfo_height(), other.cv.winfo_width(),
               widget.s_session.cv.winfo_width(), other.lbl_sub.cget('text')))
        check('and the window grew to hold it',
              widget.root.winfo_height() >= widget.root.winfo_reqheight() > 60,
              (tall, widget.root.winfo_reqheight(), widget.others_frame.winfo_reqheight()))
        widget._toggle_bar_of('claude-1', 'weekly')
        yield 0.3, None
        check('it shows the bars chosen for that account',
              blocks()['Work \u00b7 Claude'][0] == [('Sessão atual', '42%'),
                                                     (w.t('all_models'), '12%')]
              and widget._essential_bar_ids() == ['session'], blocks())
        widget._toggle_bar_of('claude-1', 'weekly')
        yield 0.3, None
        check('and follows the choice back',
              blocks()['Work \u00b7 Claude'][0] == [('Sessão atual', '42%')]
              and widget.root.winfo_height() == widget.root.winfo_reqheight(), blocks())
        CLAUDE_GONE['on'] = True
        widget.refresh()
        check('an account that cannot be read says why, in its own block',
              (yield 10, lambda: blocks()['Work \u00b7 Claude'][1] != '')
              and blocks()['Work \u00b7 Claude'] == ([], w.t('session_expired_short'))
              and widget._has_usage and not widget._last_error, blocks())
        CLAUDE_GONE['on'] = False
        widget.refresh()
        yield 10, lambda: blocks()['Work \u00b7 Claude'][1] == ''
        check('the bars are labelled for antigravity, in Portuguese',
              labels() == ('Gemini Models (5h)', 'Gemini Models (7d)', 'Third-party Models (5h)'),
              labels())
        check('the title says whose quota this is',
              widget.lbl_title.cget('text') == 'Antigravity', widget.lbl_title.cget('text'))
        check('the strip says the same',
              widget.ess_bars['sonnet'].lbl.cget('text') == 'Third-party Models (5h)')
        check('the session is the one toasts are counted on',
              bool(widget.cfg.get('toast_session_reset_at')))
        check('the claude model name is left alone',
              widget.cfg.get('model_label', 'Sonnet') == 'Sonnet')

        # One group, two windows: nothing to tell apart, so the usual names.
        CLI.out = bench.answer([{'name': 'Gemini Models', 'buckets': [
            bench.bucket('w', 'weekly', 0.9, 5 * 86400), bench.bucket('s', '5h', 0.6, 3600)]}])
        agy.forget()
        widget.refresh()
        check('one group alone keeps the usual names',
              (yield 15, lambda: labels()[0] == 'Sessão atual')
              and labels() == ('Sessão atual', 'Semanal (7d)', 'Sem outro limite'), labels())
        widget._set_language('en')
        yield 0.5, None
        check('the labels follow the language',
              labels() == ('Current Session', 'Weekly (7d)', 'No other limit'), labels())

        # An account whose only limit is weekly, as one really answered: the
        # week is on the bar the folded widget shows, and says what it is.
        toasted = widget.cfg.get('toast_session_reset_at')
        CLI.out = bench.answer(bench.weekly_only())
        agy.forget()
        widget.refresh()
        check('a week alone takes the first bar, under its own name',
              (yield 15, lambda: labels()[0] == 'Weekly (7d)')
              and labels() == ('Weekly (7d)', 'No other limit', 'No other limit')
              and widget._last_data['five_hour']['utilization'] == 3.6, labels())
        check('and is not announced as a session',
              widget.cfg.get('toast_session_reset_at') == toasted)
        CLI.out = bench.answer(bench.full())
        agy.forget()
        widget.refresh()
        yield 15, lambda: labels()[0] == 'Gemini Models (5h)'

        google = w.active_account(widget.cfg)
        widget._accounts_dialog()
        yield 0.8, None
        check('the accounts list draws both', 'accounts' in ' '.join(widget._dialogs))
        widget._account_details_dialog(google, lambda: None)
        yield 0.8, None
        page = widget._dialogs.get('account_details')
        texts = []

        def walk(node):
            for child in node.winfo_children():
                try:
                    texts.append(str(child.cget('text')))
                except Exception:
                    pass
                walk(child)
        walk(page)
        check('its page has one card, and none of claude\'s',
              w.t('auth_agy') in texts and w.t('acct_agy_here') in texts
              and w.t('auth_key') not in texts and w.t('auth_claude_code') not in texts,
              [x for x in texts if x][:12])
        page.destroy()
        claude = widget.cfg['accounts'][0]
        widget._account_details_dialog(claude, lambda: None)
        yield 0.8, None
        check('a claude account\'s page still draws',
              widget._dialogs['account_details'].winfo_exists())
        widget._dialogs['account_details'].destroy()

        widget._add_account(lambda: None)
        yield 0.8, None
        adding = widget._dialogs.get('add_account')
        texts.clear()
        walk(adding)
        check('adding offers the antigravity login',
              w.t('auth_agy') in texts and w.t('dlg_add_agy_detail') in texts)

        def click_card(dialog, title):
            def find(node):
                for child in node.winfo_children():
                    try:
                        if child.cget('text') == title:
                            return child
                    except Exception:
                        pass
                    hit = find(child)
                    if hit is not None:
                        return hit
            find(dialog).event_generate('<Button-1>', x=2, y=2)

        def click_agy(dialog):
            click_card(dialog, w.t('auth_agy'))

        def said(dialog, what):
            texts.clear()
            try:
                walk(dialog)
            except Exception:
                return False
            return any(what in x for x in texts)

        click_agy(adding)
        already = w.t('agy_already_added').format(name='Antigravity')
        check('the account already in the list is not added twice',
              (yield 10, lambda: said(adding, already))
              and len(widget.cfg['accounts']) == 2)
        adding.destroy()
        for dlg in list(widget._dialogs.values()):
            try:
                dlg.destroy()
            except Exception:
                pass

        widget._set_active_account('claude-1')
        yield 1.5, None
        check('the title names the account now on the bars',
              widget.lbl_title.cget('text') == 'Work \u00b7 Claude',
              widget.lbl_title.cget('text'))
        check('and the antigravity account took the block under them',
              (yield 10, lambda: 'Antigravity' in blocks()
               and blocks()['Antigravity'][0] != [])
              and blocks() == {'Antigravity': ([('Gemini Models (5h)', '37%')], '')},
              blocks())
        head = widget._others_rows[next(iter(widget._others_rows))]['head']
        head.event_generate('<Button-1>', x=2, y=2)
        check('a click on its name puts it back on the bars',
              (yield 10, lambda: widget.cfg['active_account'] == 'agy-1'
               and widget._has_usage)
              and 'Work \u00b7 Claude' in blocks(), blocks())
        widget._set_active_account('claude-1')
        yield 10, lambda: widget._has_usage
        check('a claude account gets its own labels back',
              labels()[1] == w.t('all_models') and labels()[2] == widget._sonnet_label(),
              labels())

        # Added from nothing, by the click alone.
        widget.cfg['accounts'] = [a for a in widget.cfg['accounts'] if a['id'] != 'agy-1']
        widget._add_account(lambda: None)
        yield 0.8, None
        click_agy(widget._dialogs['add_account'])
        made = lambda: next((a for a in widget.cfg['accounts']  # noqa: E731
                             if a.get('provider') == 'antigravity'), None)
        check('a click adds the account and shows it',
              (yield 15, lambda: made() is not None and widget._has_usage)
              and widget.cfg['active_account'] == made()['id']
              and made()['email'] == bench.EMAIL and made()['agy_linked'] is True, made())
        check('the dialog closed behind it',
              not widget._dialogs['add_account'].winfo_exists())
        check('and its bars are labelled', labels()[2] == 'Third-party Models (5h)', labels())
        saved = json.load(open(w.CFG, encoding='utf-8'))
        check('the account is on disk, with no secret in it',
              any(a.get('provider') == 'antigravity' for a in saved['accounts'])
              and bench.ACCESS not in json.dumps(saved)
              and bench.REFRESH not in json.dumps(saved))

        bench.write_login(email='someone.else@example.com')
        agy.forget()
        widget._set_active_account('claude-1')
        yield 0.5, None
        widget._set_active_account(made()['id'])
        yield 15, lambda: bool(widget._last_error)
        check('another account in the CLI is said, not drawn',
              'someone.else@example.com' in (widget._last_error or '')
              and not widget._has_usage, widget._last_error)
        widget._set_active_account('claude-1')
        check('and said in its block when it is not on the bars',
              (yield 10, lambda: widget._has_usage and 'someone.else@example.com'
               in blocks().get('Antigravity', ([], ''))[1])
              and not widget._last_error,
              (blocks(), widget._has_usage, widget._last_error))
        shown = lambda: bool(widget.others_frame.winfo_manager())  # noqa: E731
        fits = lambda: widget.root.winfo_height() == widget.root.winfo_reqheight()  # noqa: E731
        widget._toggle_essential()
        yield 4, lambda: not widget._reshaping
        yield 0.4, None
        check('the collapsed strip keeps to the account on the bars',
              widget._essential and not shown() and fits(),
              (widget.root.winfo_height(), widget.root.winfo_reqheight()))
        widget._toggle_expand()
        yield 4, lambda: not widget._reshaping
        yield 0.4, None
        check('expanded, the others are under the bars again',
              widget._expanded and shown() and fits(),
              (widget.root.winfo_height(), widget.root.winfo_reqheight()))
        widget._toggle_essential()
        yield 4, lambda: not widget._reshaping
        yield 0.4, None
        check('and in standard mode too', not widget._essential and shown() and fits(),
              (widget.root.winfo_height(), widget.root.winfo_reqheight()))

        # The ring layout: the same accounts, as rings.
        on = lambda x: bool(x.winfo_manager())  # noqa: E731
        # Every limit, for every account: the choices made above were each
        # account's own, and the rings follow them.
        for account in widget.cfg['accounts']:
            account.pop('bars', None)
        widget.cfg['essential_bars'] = ['session', 'weekly', 'sonnet']
        widget._toggle_rings()
        yield 4, lambda: not widget._reshaping
        yield 0.4, None
        check('the ring layout takes the place of the title bar and the bars',
              widget._rings and on(widget.rings_frame) and not on(widget.tb)
              and not on(widget.s_session.frame) and not shown() and fits()
              and widget.cfg.get('layout') == 'rings',
              (widget.root.winfo_height(), widget.root.winfo_reqheight()))
        mine = widget._rings_rows['claude-1']
        said = [(number.cget('text'), line.cget('text').split(' ')[0], bool(pic.cget('image')))
                for pic, number, line, _tip in mine['cells'].values()]
        check('a ring for every limit of the account on show',
              said == [('42%', '5h', True), ('12%', '7d', True), ('7%', 'Fable', True)]
              and mine['note'] is None, said)
        widget._toggle_bar_of('claude-1', 'weekly')
        yield 0.4, None
        check('the rings are the limits chosen for the account',
              list(widget._rings_rows['claude-1']['cells']) == ['session', 'sonnet']
              and widget.cfg['accounts'][0].get('bars') == ['session', 'sonnet']
              and widget.cfg['essential_bars'] == ['session', 'weekly', 'sonnet'] and fits(),
              list(widget._rings_rows['claude-1']['cells']))
        widget._toggle_bar_of('claude-1', 'weekly')
        yield 0.4, None
        mine = widget._rings_rows['claude-1']
        check('and all of them again when chosen',
              list(mine['cells']) == ['session', 'weekly', 'sonnet'] and fits())
        tip = mine['cells']['sonnet'][3]['text'].split('\n')
        check('whose it is and what it counts are on hover',
              tip[0] == 'Work \u00b7 Claude' and tip[1].endswith(': 7%') and len(tip) == 3, tip)
        other = next(v for k, v in widget._rings_rows.items() if k != 'claude-1')
        check('every row is under the name of its account',
              widget.rings_title.cget('text') == 'Work \u00b7 Claude' and mine['head'] is None
              and other['head'].cget('text') == 'Antigravity',
              (widget.rings_title.cget('text'),
               other['head'].cget('text') if other['head'] else None))
        check('an account that cannot be read says why in its row',
              other['cells'] == {} and 'someone.else@example.com' in other['note'].cget('text'),
              other['note'].cget('text') if other['note'] else None)
        check('the window is wide enough for three rings abreast',
              widget.root.winfo_width() >= widget.rings_frame.winfo_reqwidth())
        widget._toggle_essential()
        yield 4, lambda: not widget._reshaping
        yield 0.4, None
        r = widget.root
        corner = lambda: (r.winfo_x() + r.winfo_width(), r.winfo_y() + r.winfo_height())  # noqa: E731
        size = lambda: (r.winfo_width(), r.winfo_height())  # noqa: E731
        line = lambda: (widget.rings_frame.winfo_reqwidth(),  # noqa: E731
                        widget.rings_frame.winfo_reqheight())
        stood = corner()
        check('essential mode, in the ring layout, is one line of rings',
              widget._rings and widget._rings_strip and not widget._essential
              and on(widget.rings_frame) and not on(widget.rings_head)
              and widget.cfg.get('rings_strip') is True, widget.cfg.get('rings_strip'))
        check('low enough for the taskbar, as wide as its line, on the same corner',
              size() == line() and size()[1] <= 44 and corner() == stood,
              (size(), line(), corner(), stood))
        mine = widget._rings_rows['claude-1']
        said = [(number.cget('text'), under, bool(pic.cget('image')))
                for pic, number, under, _tip in mine['cells'].values()]
        check('a ring and a percentage for every limit',
              said == [('42%', None, True), ('12%', None, True), ('7%', None, True)], said)
        other = next(v for k, v in widget._rings_rows.items() if k != 'claude-1')
        check('an account that cannot be read is named and marked, why on hover',
              other['note'].cget('text') == 'Antigravity !'
              and 'someone.else@example.com' in other['note_hold']['text'],
              (other['note'].cget('text'), other['note_hold']['text'][:40]))
        widget._toggle_rings()
        yield 4, lambda: not widget._reshaping
        yield 0.4, None
        check('the strip of rings becomes the strip of bars',
              widget._essential and not widget._expanded and not widget._rings
              and not on(widget.rings_frame) and widget.cfg.get('layout') == 'bars'
              and corner() == stood, (corner(), stood))
        widget._toggle_rings()
        yield 4, lambda: not widget._reshaping
        yield 0.4, None
        check('and the strip of bars the strip of rings',
              widget._rings and widget._rings_strip and not widget._essential
              and size() == line() and corner() == stood, (size(), line(), corner(), stood))
        widget._toggle_essential()
        yield 4, lambda: not widget._reshaping
        yield 0.4, None
        check('standard mode brings the rows of rings back',
              widget._rings and not widget._rings_strip and on(widget.rings_head)
              and fits() and corner() == stood
              and r.winfo_width() >= widget.rings_frame.winfo_reqwidth(),
              (size(), corner(), stood))
        widget._toggle_rings()
        yield 4, lambda: not widget._reshaping
        yield 0.4, None
        check('back to the bars, title bar and all',
              not widget._rings and on(widget.tb) and on(widget.s_session.frame)
              and not on(widget.rings_frame) and shown() and fits(),
              (widget.root.winfo_height(), widget.root.winfo_reqheight()))
        r = widget.root
        was = (r.winfo_width(), r.winfo_x() + r.winfo_width(), r.winfo_y() + r.winfo_height())
        widget._toggle_rings()
        yield 4, lambda: not widget._reshaping
        yield 0.4, None
        ringed = (r.winfo_width(), r.winfo_x() + r.winfo_width(),
                  r.winfo_y() + r.winfo_height())
        widget._toggle_rings()
        yield 4, lambda: not widget._reshaping
        yield 0.4, None
        now = (r.winfo_width(), r.winfo_x() + r.winfo_width(), r.winfo_y() + r.winfo_height())
        check('the rings keep the corner the bars stood on, and the bars get their width back',
              ringed[1:] == was[1:] and now == was, (was, ringed, now))
        # A second Claude Code login, kept in a folder of its own.
        folder = os.path.join(os.path.dirname(w.CFG), '.claude-second')
        os.makedirs(folder, exist_ok=True)

        def sign_in(minutes):
            with open(os.path.join(folder, '.credentials.json'), 'w', encoding='utf-8') as f:
                json.dump({'claudeAiOauth': {
                    'accessToken': 'second-' + 'y' * 40,
                    'expiresAt': int((time.time() + 60 * minutes) * 1000),
                    'organizationUuid': CLAUDE['org_id'], 'accountUuid': 'seat-2'}}, f)

        asked = []

        def second_curl(url, cookie, timeout=20, retry_transient=True, headers=(), data=None):
            # The request itself, under the real reading and its reuse (2.13:
            # the answers are kept per login inside fetch_usage_claude_code).
            bearer = next((h for h in headers if h.startswith('Authorization: Bearer ')), '')
            asked.append(bearer[len('Authorization: Bearer '):])
            soon = (w.datetime.now(w.timezone.utc) + w.timedelta(hours=1)).isoformat()
            return 'HTTP/1.1 200 OK\r\n', json.dumps(
                {'five_hour': {'utilization': 61.0, 'resets_at': soon},
                 'seven_day': {'utilization': 23.0, 'resets_at': soon}})

        sign_in(60)
        w.fetch_usage_claude_code = REAL_FETCH_CC
        w._curl_call = second_curl
        check('a folder with a login of its own is offered, once',
              w.cc_dir_candidates(widget.cfg, home=os.path.dirname(folder)) == [folder])
        second = {'id': 'dir-1', 'name': 'second', 'cc_dir': folder, 'session_key': '',
                  'org_id': CLAUDE['org_id'], 'email': '', 'plan': ''}
        widget.cfg['accounts'].append(second)
        check('and not again once it is an account',
              w.cc_dir_candidates(widget.cfg, home=os.path.dirname(folder)) == []
              and w.account_methods(second) == (w.AUTH_CC_DIR,))
        check('the same organization still finds the account that is not a folder',
              w.find_account_by_org(widget.cfg, CLAUDE['org_id']) is widget.cfg['accounts'][0])
        widget._refresh_others()
        widget.refresh()
        yield 6, lambda: bool(widget._others.get('dir-1', {}).get('data'))
        yield 0.4, None
        mine = blocks().get('second \u00b7 Claude')
        check('its usage is read with the login of its folder, in a block of its own',
              bool(mine) and mine[0][0][1] == '61%'
              and asked and all(tok == 'second-' + 'y' * 40 for tok in asked),
              (mine, len(asked)))
        widget.refresh()
        yield 2, None
        check('and not asked for again within the gap', len(asked) == 1, len(asked))
        widget._account_details_dialog(second, lambda: None)
        yield 0.8, None
        page = widget._dialogs.get('account_details')
        texts = []

        def walk2(node):
            for child in node.winfo_children():
                try:
                    texts.append(str(child.cget('text')))
                except Exception:
                    pass
                walk2(child)
        walk2(page)
        check('its page has the one card of its folder',
              w.t('auth_cc_dir') in texts and w.t('acct_cc_dir_ok') in texts
              and w.t('auth_key') not in texts and w.t('auth_claude_code') not in texts,
              [x for x in texts if x][:10])
        page.destroy()
        sign_in(-5)
        w._CC_DIR_SEEN.clear()
        widget.refresh()
        yield 6, lambda: bool(widget._others.get('dir-1', {}).get('error'))
        yield 0.4, None
        why = w.t('cc_dir_expired').format(folder=w.cc_dir_show(folder))
        mine = blocks().get('second \u00b7 Claude') or ([], '')
        check('an expired login is said, with what renews it, and nothing is sent',
              mine[1] == why and len(asked) == 1, (mine, len(asked)))
        os.remove(os.path.join(folder, '.credentials.json'))
        try:
            w.fetch_usage_cc_dir(second)
            gone = None
        except w.CCDirProblem as e:
            gone = str(e)
        check('a folder with no login says so',
              gone == w.t('cc_dir_none').format(folder=w.cc_dir_show(folder)), gone)
        w.fetch_usage_claude_code = refuse
        w._curl_call = REAL_CURL

        # Added from the folder, by the click alone. The main login of this
        # bench is nobody's, so the folder is not taken for a second copy.
        widget.cfg['accounts'] = [a for a in widget.cfg['accounts'] if a['id'] != 'dir-1']
        sign_in(60)
        os.environ['CLAUDE_WIDGET_CC_HOME'] = os.path.dirname(folder)
        try:
            widget._add_account(lambda: None)
            yield 0.8, None
            click_card(widget._dialogs['add_account'], w.t('auth_cc_dir'))
            yield 1.0, None
        finally:
            del os.environ['CLAUDE_WIDGET_CC_HOME']
        second = next((a for a in widget.cfg['accounts'] if a.get('cc_dir')), None)
        check('a click on its card adds the folder as an account, under its name',
              second is not None and second['name'] == 'second'
              and second['cc_dir'] == folder and not second.get('session_key')
              and widget.cfg.get('active_account') == 'claude-1'
              and not widget._dialogs['add_account'].winfo_exists(),
              (second and second['cc_dir'] == folder, widget.cfg.get('active_account')))
        second['id'] = 'dir-1'

        # Which accounts are on the widget is chosen.
        ids = lambda: [a['id'] for a in widget._other_accounts()]  # noqa: E731
        by_id = lambda i: next(a for a in widget.cfg['accounts'] if a['id'] == i)  # noqa: E731
        agy_id = next(a['id'] for a in widget.cfg['accounts']
                      if a.get('provider') == 'antigravity')
        widget._toggle_account_shown('dir-1')
        yield 0.5, None
        check('an account taken off the widget is neither drawn nor read',
              'dir-1' not in ids() and 'second \u00b7 Claude' not in blocks()
              and second.get('hidden') is True, (ids(), list(blocks())))
        widget._toggle_account_shown('dir-1')
        yield 0.5, None
        check('and put back, it is again',
              'dir-1' in ids() and 'second \u00b7 Claude' in blocks()
              and 'hidden' not in second, (ids(), list(blocks())))
        widget._toggle_account_shown('claude-1')
        yield 4, lambda: widget.cfg.get('active_account') != 'claude-1'
        yield 0.5, None
        check('the account on the bars, taken off, hands them to the next one shown',
              widget.cfg.get('active_account') == agy_id
              and by_id('claude-1').get('hidden') is True
              and 'claude-1' not in ids(), (widget.cfg.get('active_account'), ids()))
        widget._toggle_account_shown('dir-1')
        widget._toggle_account_shown(agy_id)
        yield 0.5, None
        check('the last account on show stays',
              widget.cfg.get('active_account') == agy_id and ids() == []
              and not by_id(agy_id).get('hidden'), ids())
        widget._set_active_account('claude-1')
        yield 15, lambda: widget._has_usage
        yield 0.5, None
        # Since 13/12 the list keeps saying it is off: drawn while it is on the
        # bars, it goes again when another account takes them.
        check('an account taken off and put on the bars is drawn while there, '
              'still off the list',
              by_id('claude-1').get('hidden') is True
              and any(a['id'] == 'claude-1' for a in widget._display_accounts())
              and ids() == [agy_id], ids())
        widget.cfg['accounts'] = [a for a in widget.cfg['accounts']
                                  if a.get('provider') != 'antigravity' and not a.get('cc_dir')]
        widget._refresh_others()
        yield 0.3, None
        check('one account alone is the widget as it always was',
              blocks() == {} and widget.lbl_title.cget('text') == 'Claude Usage',
              (blocks(), widget.lbl_title.cget('text')))
    finally:
        pass


def rings_launch(root):
    """A widget whose config says "rings" from the start: the layout is
    drawn before any fetch has landed, which is a path of its own."""
    widget = HOLD['widget']
    on = lambda x: bool(x.winfo_manager())  # noqa: E731
    strip = '--rings-strip' in sys.argv[1:]
    check('a widget that opens in the ring layout draws it',
          widget._rings and on(widget.rings_frame) and not on(widget.tb)
          and not on(widget.s_session.frame) and widget._rings_strip == strip
          and on(widget.rings_head) != strip)
    cells = lambda aid: len(widget._rings_rows.get(aid, {}).get('cells', {}))  # noqa: E731
    check('its rings come with the answers',
          (yield 15, lambda: widget._has_usage and cells('agy-1') == 3
           and cells('claude-1') == 3), dict(widget._rings_rows))
    yield 0.5, None
    r = widget.root
    check('on the corner it was saved on',
          (r.winfo_x() + r.winfo_width(), r.winfo_y() + r.winfo_height()) == (-1790, 700),
          (r.winfo_x(), r.winfo_y(), r.winfo_width(), r.winfo_height()))
    if strip:
        check('one line, low enough for the taskbar',
              (r.winfo_width(), r.winfo_height()) == (widget.rings_frame.winfo_reqwidth(),
                                                      widget.rings_frame.winfo_reqheight())
              and r.winfo_height() <= 44, (r.winfo_width(), r.winfo_height()))
        return
    check('at the size they ask for',
          widget.root.winfo_height() == widget.root.winfo_reqheight()
          and widget.root.winfo_width() >= widget.rings_frame.winfo_reqwidth(),
          (widget.root.winfo_width(), widget.root.winfo_height(),
           widget.rings_frame.winfo_reqwidth(), widget.root.winfo_reqheight()))


def main():
    strip = '--rings-strip' in sys.argv[1:]
    rings = strip or '--rings' in sys.argv[1:]
    if rings:
        globals()['script'] = rings_launch
    else:
        model_checks()
    bench.fresh()
    with open(w.CFG, 'w', encoding='utf-8') as f:
        json.dump({'accounts': [CLAUDE, AGY], 'active_account': 'agy-1',
                   'language': 'pt-BR', 'expanded': True, 'x': -2000, 'y': 536,
                   # A saved place: the rows that come after launch must grow
                   # it from this bottom-right corner, not away from it.
                   **({'layout': 'rings', 'x': -2000, 'y': 536, 'width': 210,
                       'height': 164, 'rings_strip': strip,
                       'essential_bars': ['session', 'weekly', 'sonnet']}
                      if rings else {})}, f)
    w.tk.Tk.mainloop = drive
    w.Widget()
    if not rings:
        # Once more, from a config that opens in the ring layout: in a
        # process of its own, as a second window in this one would reuse
        # pictures made for a Tk that is gone.
        import subprocess
        for form, what in (('--rings', 'the widget opens in the ring layout too'),
                           ('--rings-strip', 'and in its strip')):
            again = subprocess.run([sys.executable, os.path.abspath(__file__), form],
                                   capture_output=True, timeout=120)
            lines = again.stdout.decode('utf-8', 'replace').splitlines()
            print('\n'.join('      ' + line for line in lines if line[:2] in ('ok', 'FA')))
            check(what, again.returncode == 0,
                  '\n'.join(lines[-25:]) + again.stderr.decode('utf-8', 'replace')[-1500:])
    try:
        log = open(w.LOG_FILE, encoding='utf-8').read()
    except OSError:
        log = ''
    faults = [line for line in log.splitlines()
              if any(mark in line for mark in ('TKERR', 'UNHANDLED', 'CRASH', 'Traceback'))]
    if FAILED or faults:
        print('--- log\n' + '\n'.join(log.splitlines()[-40:]))
    check('nothing failed behind the window', not faults, faults[:3])
    check('the log names no address and no token',
          bench.EMAIL not in log and bench.ACCESS not in log and bench.REFRESH not in log)
    print(f'{"FAILED" if FAILED else "OK"}: {len(FAILED)} check(s) failed')
    return 1 if FAILED else 0


if __name__ == '__main__':
    try:
        code = main()
    finally:
        import shutil
        shutil.rmtree(bench.BENCH, ignore_errors=True)
        sys.stdout.flush()
    # Not sys.exit: the widget leaves threads and exit handlers of its own.
    os._exit(code)
