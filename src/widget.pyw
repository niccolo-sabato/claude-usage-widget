"""
Claude AI Usage Widget for Windows 11

Floating always-on-top widget showing Claude.ai usage statistics.
W11 Material style, rounded corners, resizable, position/size saving.

Controls:
  - White dot (bottom-left): expand/collapse extra bars
  - Ochre dot (bottom-right): drag to resize, double-click for essential mode
  - Essential mode: hides title bar + section names, percentage shown inside bar
    Double-click ochre dot again to return to normal mode
  - Hamburger menu (≡) in title bar: settings, refresh, mode toggle

To get a new sessionKey when it expires:
  1. Go to claude.ai (logged in)
  2. F12 → Application → Cookies → https://claude.ai
  3. Find "sessionKey" row, copy the Value
  4. Paste via ≡ menu → Renew session

To start at Windows login:
  Hamburger menu -> General -> Start with Windows.
"""

import sys
import os
import ctypes


def _early_excepthook(exc_type, exc_value, exc_tb):
    """Report a failure that happens before the widget exists.

    Everything below this point can fail at import time, and the one that
    really does is `ssl`: right after an update the antivirus is still holding
    `_ssl.pyd`, the load fails, and the frozen build answers with PyInstaller's
    own red "Unhandled exception in script" window, which shows a traceback and
    says nothing about what to do. Suppressing that window with
    --disable-windowed-traceback on its own would trade an ugly message for no
    message at all, so the handler goes in FIRST, before the imports it has to
    survive: the traceback still reaches crash.log and the user gets a sentence
    they can act on. The full handler replaces this one once the module is up.

    Deliberately built out of sys, os and ctypes alone, which are already
    imported: a crash reporter that needs the thing that just failed reports
    nothing.
    """
    import traceback
    text = ''.join(traceback.format_exception(exc_type, exc_value, exc_tb))
    path = ''
    try:
        folder = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')),
                              'Claude Usage')
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, 'crash.log')
        with open(path, 'a', encoding='utf-8') as f:
            f.write('\n=== startup failure ===\n' + text)
    except OSError:
        pass
    if (os.environ.get('CLAUDE_USAGE_DEV') == '1'
            or (len(sys.argv) > 1 and sys.argv[1] in ('--cc', '--agy'))):
        # A modal box waits for a click, and a test bench has nobody to give
        # it one: this handler hung a test run until the window was closed by
        # hand. Nor has the command line (--cc): the scripts that run it often
        # work with nobody at the PC, waiting for its exit code. The log above
        # is written either way.
        return
    try:
        ctypes.windll.user32.MessageBoxW(
            None,
            'Claude Usage could not start.\n\n'
            'This usually clears by itself: another program was still holding '
            'one of its files. It will try again in a few seconds.\n\n'
            + (f'Details: {path}' if path else text[-400:]),
            'Claude Usage', 0x30)  # MB_ICONWARNING
    except Exception:
        pass


sys.excepthook = _early_excepthook

import re
import json
import uuid
import colorsys
import math
import ssl
import time
import signal
import atexit
import tempfile
import threading
import shutil
import base64
import socket
import subprocess
import webbrowser
import winreg
import urllib.request
import urllib.error
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime, timedelta, timezone
from PIL import Image, ImageDraw, ImageTk

# The Claude Code profiles live in their own module: it draws nothing and
# imports no tkinter, which is what lets the bench exercise it against fake
# credentials in a temporary directory. Running from source, its folder is not
# necessarily on the path; frozen, PyInstaller has already bundled it.
_SRC_DIR = os.path.dirname(os.path.abspath(__file__))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
import cc_accounts  # noqa: E402
# So does the reader of an Antigravity CLI account, on the same terms.
import agy_accounts  # noqa: E402

# ─── DPI awareness ──────────────────────────────────
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

# NOTE: SetCurrentProcessExplicitAppUserModelID was tried here to
# improve the taskbar progress overlay rendering on Win11 22H2+, but
# it disassociated the running process from the installer-supplied
# icon (Windows treats a new AUMID as a fresh app entity without an
# attached icon) - the taskbar showed the default placeholder
# instead of the Claude logo. Reverted: we live with the default
# rendering rather than break the icon.

# ─── Paths ───────────────────────────────────────────
# EXE_DIR: where the exe/script lives (Program Files or Scripts)
# DATA_DIR: writable folder for config, logs (AppData\Local\Claude Usage)
# _RES: bundled resources when running as PyInstaller exe
EXE_DIR = os.path.dirname(os.path.abspath(sys.argv[0] if sys.argv and sys.argv[0] else __file__))


def _resolve_local_appdata():
    """Per-user local AppData for config/logs. Prefer %LOCALAPPDATA%; fall back
    to %USERPROFILE%\\AppData\\Local so we never end up writing into Program
    Files (EXE_DIR) when a stripped autostart environment omits LOCALAPPDATA -
    a non-elevated write there fails or is redirected to VirtualStore, which is
    how settings 'vanish' between runs."""
    local = os.environ.get('LOCALAPPDATA')
    if local and os.path.isdir(local):
        return local
    profile = os.environ.get('USERPROFILE')
    if profile:
        candidate = os.path.join(profile, 'AppData', 'Local')
        if os.path.isdir(candidate):
            return candidate
    return local or EXE_DIR


def _ensure_data_dir():
    """Pick a writable folder for config/logs, trying the per-user AppData
    first, then the temp dir, then the exe's own folder. Never raises at import
    time (which would kill the process before any window or log exists)."""
    for base in (_resolve_local_appdata(), tempfile.gettempdir(), EXE_DIR):
        path = os.path.join(base, 'Claude Usage')
        try:
            os.makedirs(path, exist_ok=True)
            return path
        except OSError:
            continue
    return EXE_DIR  # give up gracefully; writes may fail but import survives


DATA_DIR = _ensure_data_dir()
_RES = getattr(sys, '_MEIPASS', EXE_DIR)  # bundled resources (icons) or same as EXE_DIR
# Migrate config.json from old location if needed
_old_cfg = os.path.join(EXE_DIR, 'config.json')
_new_cfg = os.path.join(DATA_DIR, 'config.json')
if os.path.exists(_old_cfg) and not os.path.exists(_new_cfg):
    try:
        shutil.copy2(_old_cfg, _new_cfg)
    except OSError:
        pass
CFG = _new_cfg
# Dev mode (env CLAUDE_USAGE_DEV=1): use a separate config so test runs never
# touch the real one, and skip single-instance (below) so the source can run
# alongside an installed copy. Invisible to normal users (env var unset).
if os.environ.get('CLAUDE_USAGE_DEV') == '1':
    CFG = os.path.join(DATA_DIR, 'config-dev.json')
    # 🔴 Nor the real Claude Code login. Two benches opened the account
    # window without pointing the credential paths anywhere, and the login
    # check the window starts ran on the user's real credentials, over the
    # network, with the right to bring their saved logins in step (found on
    # 2026-09-26). As with the notifications, the rule lives here so that no
    # tool can forget it: every path a test run has not set points into an
    # empty home of its own, where there is no login at all.
    # CLAUDE_USAGE_REAL_CC=1 lets a deliberate test on the real login through.
    if os.environ.get('CLAUDE_USAGE_REAL_CC') != '1':
        _dev_home = None
        for _var, _leaf in (('CLAUDE_WIDGET_CC_STORE', 'claude-accounts'),
                            ('CLAUDE_WIDGET_CC_CRED', 'credentials.json'),
                            ('CLAUDE_WIDGET_CC_CACHE', 'claude.json')):
            if not os.environ.get(_var):
                if _dev_home is None:
                    _dev_home = tempfile.mkdtemp(prefix='claude-usage-dev-')
                    atexit.register(shutil.rmtree, _dev_home, True)
                os.environ[_var] = os.path.join(_dev_home, _leaf)
# Backup companion for corruption recovery (see load_cfg/save_cfg).
CFG_BAK = CFG + '.bak'

def _find_res(name):
    """Locate a bundled resource: try _RES root, then _RES/assets, then
    EXE_DIR/assets, then the assets beside this file (the source loaded by
    another script, as the benches do)."""
    for base in (_RES, os.path.join(_RES, 'assets'), os.path.join(EXE_DIR, 'assets'),
                 os.path.join(os.path.dirname(os.path.abspath(__file__)), 'assets')):
        p = os.path.join(base, name)
        if os.path.exists(p):
            return p
    return os.path.join(_RES, name)  # fallback (may not exist)

ICO = _find_res('claude.ico')
ICO_BAR = _find_res('icon-bar.png')
ICO_GITHUB = _find_res('icon-github-16.png')
# The services' own marks inside the rings (2.13, the user's choice): the
# Claude logo and Gemini's coloured one, rendered from assets-source/*.svg.
LOGO_FILES = {'claude': _find_res('logo-claude.png'),
              'gemini': _find_res('logo-gemini.png')}
# Keep DIR as alias for DATA_DIR (used by log paths)
DIR = DATA_DIR

# ─── Theme ───────────────────────────────────────────
BG       = '#262624'
BG_TITLE = '#1e1e1c'
BAR_BG   = '#3a3a38'
FG       = '#e4e4e4'
DIM      = '#d0d0ce'
CLAUDE   = '#DA7756'
# The accent as a fill is the product's colour and never changes. As TEXT it
# has to hold against the surface behind it: on a light card #DA7756 reads at
# 2.4:1, so the light theme darkens it and the dark theme keeps it as it is.
CLAUDE_TEXT = '#DA7756'
RED      = '#E85858'
ORANGE   = '#E8A838'
BLUE     = '#5B9BD5'
PURPLE   = '#9B72CF'
HOVER_BG = '#3a3a38'
OCHRE    = '#C8962A'
DOT_W    = '#d0d0d0'
DOT_W_H  = '#ffffff'
DOT_W_D  = '#a0a09e'
DOT_GREEN   = '#6BC275'  # pre-refresh breathing dot, and the header's info text
MENU_BG  = '#2c2c2a'

# ─── Bar palette (fixed per bar) ─────────────────────
# Fill = used portion, track = unused portion, aligned to Claude.ai's usage UI.
# The track is a dark shade of the fill, shown only once the bar has usage; an
# empty bar keeps the neutral gray (BAR_BG). The optional dynamic palette
# (dynamic_fill) overrides these with a colour driven by the usage level.
BAR_FILL_SESSION  = '#fab219'   # amber - current session
BAR_TRACK_SESSION = '#311a00'
BAR_FILL_WEEKLY   = '#2a78d6'   # blue - weekly, all models
BAR_TRACK_WEEKLY  = '#032042'
BAR_FILL_HIGH     = '#d03b3b'   # red - high-usage tone, used for the third bar
BAR_TRACK_HIGH    = '#3c0e0e'
# Purple is our own accent (not in Claude's UI); track derived with the same
# darkening as the pairs above. One of the picker presets.
BAR_FILL_PURPLE   = '#9b72cf'
BAR_TRACK_PURPLE  = '#2a1d3a'

# Default fill per bar (overridable per bar via the colour picker) and the
# quick-pick presets the swatch offers.
BAR_DEFAULT_FILL = {'session': BAR_FILL_SESSION,
                    'weekly':  BAR_FILL_WEEKLY,
                    'sonnet':  BAR_FILL_HIGH}
BAR_PRESETS = [BAR_FILL_SESSION, BAR_FILL_WEEKLY, BAR_FILL_HIGH, BAR_FILL_PURPLE]

# ─── App ────────────────────────────────────────────
APP_VERSION = '2.13.0-test11'

# ─── Auto-update ────────────────────────────────────
UPDATE_REPO = 'niccolo-sabato/claude-usage-widget'
UPDATE_API_URL = f'https://api.github.com/repos/{UPDATE_REPO}/releases/latest'
UPDATE_RELEASES_URL = f'https://github.com/{UPDATE_REPO}/releases'
UPDATE_ASSET_NAME = 'ClaudeUsage-Setup.exe'
UPDATE_CHECK_INTERVAL_S = 24 * 3600       # default throttle between auto-checks
UPDATE_STARTUP_DELAY_MS = 10_000          # check 10s after widget ready
UPDATE_CHANGELOG_MAX_CHARS = 1400         # truncate release body shown in dialog

# ─── Layout ──────────────────────────────────────────
DEF_W    = 280
MIN_W    = 210
MIN_W_ESS = 150  # essential strip: no title bar to fit, so it may go smaller
MIN_H_E  = 46   # essential mode minimum height
MIN_H_N  = 90   # normal mode minimum height
PAD      = 12
BAR_H    = 16
TITLE_H  = 28
DOT_INSET = BAR_H // 2   # dot centre sits on the centre of the bar's right rounded
                         # cap (the ideal circle that completes the end semicircle)
DOT_DIAM  = 7     # pre-refresh dot diameter (matches the corner dots' footprint)
SUB_LABEL_PADX = 6   # the reset label's own left inset (Section.lbl_sub)
ESS_CONTROLS_INSET = 18  # gap the close/refresh/time block is placed at (place x=-18)
ESS_MENU_W = 62   # hamburger pill width; reserves >= the bottom-right controls'
                  # footprint so the per-bar reset text never collides with them
REFRESH  = 180_000  # 3 minutes
# The session key's interval may go down to this; the Claude Code login's
# has its own floor, CC_MIN_GAP_S (2.12).
REFRESH_MIN_S = 10
REFRESH_MAX_S = 3600
GLIDE_S  = 0.6      # a bar moves to a new reading over this long; 0 = jump
LIVE_TICK_MS = 5000       # the reset text re-reads the clock this often
GEOMETRY_WATCH_MS = 2000  # self-heal poll interval: detect live monitor-layout
                          # changes and reposition the widget (home / rescue)
ICON_CELL_W = 34   # fixed icon-column width in menus so labels align across fonts
ICON_CELL_H = 26

# ─── Fonts ───────────────────────────────────────────
# Text fonts are Tk named fonts, built by init_fonts() once the root exists
# and bound to the FT_* names below. Named fonts can be retargeted at runtime:
# _set_language() swaps the family and every widget already using them
# repaints, so a language change needs no restart.
#
# The Japanese family is not a cosmetic choice. Segoe UI carries no CJK
# glyphs, so Windows substitutes a gothic face glyph by glyph and, when a bold
# weight is asked for, emboldens it synthetically: at UI sizes that smears kana
# into an unreadable blob. Yu Gothic UI is the system Japanese UI family and
# ships real regular and bold faces.
_FONT_SPECS = {
    'FT':           ('Segoe UI', 9),
    'FT_B':         ('Segoe UI', 9, 'bold'),
    'FT_S':         ('Segoe UI', 8),
    'FT_BTN':       ('Segoe UI', 11),
    'FT_BAR':       ('Segoe UI', 9, 'bold'),    # Bar percentage + reset text
    'FT_DLG_TITLE': ('Segoe UI Semibold', 10),  # Dialog title bars
    'FT_DLG_H':     ('Segoe UI', 11, 'bold'),   # Section headers inside dialogs
    'FT_DLG_BODY':  ('Segoe UI', 10),           # Body text, entries
    'FT_DLG_HINT':  ('Segoe UI', 9),            # Hints / status lines
    'FT_DLG_HINT_LINK': ('Segoe UI', 9, 'normal', 'underline'),  # A link in one, under the pointer
    'FT_DLG_BTN':   ('Segoe UI', 10),           # Secondary pill button text
    'FT_DLG_BTN_B': ('Segoe UI', 10, 'bold'),   # Primary pill button text
    'FT_MENU':      ('Segoe UI', 10),           # Menu row text
    'FT_MENU_B':    ('Segoe UI', 10, 'bold'),   # Menu row text, selected
}

# Latin family -> family holding the same role that has Japanese glyphs.
JP_FAMILY = {
    'Segoe UI':          'Yu Gothic UI',
    'Segoe UI Semibold': 'Yu Gothic UI Semibold',
}


def _family_for(family, lang):
    return JP_FAMILY.get(family, family) if lang == 'ja' else family


def init_fonts(root, lang):
    """Create the named fonts. Run after the root exists, before any widget."""
    for name, spec in _FONT_SPECS.items():
        globals()[name] = tkfont.Font(
            root=root, name='cu_' + name, exists=False,
            family=_family_for(spec[0], lang), size=spec[1],
            weight=spec[2] if len(spec) > 2 else 'normal',
            underline=int(len(spec) > 3 and spec[3] == 'underline'))


def apply_font_lang(lang):
    """Point the named fonts at the family that has glyphs for `lang`."""
    for name, spec in _FONT_SPECS.items():
        globals()[name].configure(family=_family_for(spec[0], lang))


# Icon fonts stay plain tuples: their families are picked for glyph coverage,
# so they never follow the UI language.
FT_EMOJI = ('Segoe UI Emoji', 10)
# Geometry glyphs: dots, radio/check markers, category arrows. These are UI
# furniture, not text, so they must not follow the language either. The
# Japanese families draw the same codepoints full-width, which visibly inflates
# the corner dots and widens the fixed-width marker cells.
FT_DOT  = ('Segoe UI', 10)   # corner expand / resize dots
FT_MARK = ('Segoe UI', 10)   # menu radio, check and category-arrow glyphs
# The language menu lists each language under its own name, so the Japanese
# row stays Japanese even while the UI is English or Italian. Segoe UI has no
# CJK glyphs: Windows substitutes a face for kana but drops kanji outright,
# which rendered that row blank. Pin it to a family that has them.
FT_MENU_JP = ('Yu Gothic UI', 10)

# ─── Dialog / menu design system ─────────────────────
FT_EMOJI_11  = ('Segoe UI Emoji', 11)      # Emoji icons in dialogs/menus
# Segoe MDL2 Assets ships with Windows 10/11 and exposes a curated set of
# monochrome icons at a uniform visual weight via private-use codepoints.
# We use it only for the refresh icon (title bar, menu row, essential mode)
# so the three occurrences are pixel-identical; the rest of the menu keeps
# the original emoji+arrow icon set.
FT_MDL2_TB   = ('Segoe MDL2 Assets', 9)    # tight title bar / essential-mode size
FT_MDL2_MENU = ('Segoe MDL2 Assets', 10)   # same point size as FT_EMOJI for the menu row

ICON_REFRESH = '\uE72C'   # Segoe MDL2 Refresh glyph
ICON_KEY    = '\uE192'    # Segoe MDL2 Permissions (key) - edit account key
ICON_EDIT   = '\uE70F'    # Segoe MDL2 Edit (pencil) - rename account
ICON_DELETE = '\uE74D'    # Segoe MDL2 Delete (trash) - remove account
ICON_ADD    = '\uE710'    # Segoe MDL2 Add (plus) - add account

# Surface / state colors used by dialogs and menus (complement the theme)
# The light theme. Only the surfaces, the text and the tracks change: the
# bar fills and the Claude accent are the product's identity and stay put. Tk
# keeps the colour a widget was created with, so this is applied once at
# start-up (apply_theme) and a change asks for a restart.
LIGHT_THEME = {
    'BG': '#f4f3f1', 'BG_TITLE': '#e8e6e3', 'BAR_BG': '#e2e0dd',
    'FG': '#20201e', 'DIM': '#6a6a67', 'HOVER_BG': '#eceae7',
    'MENU_BG': '#fbfaf9', 'SOFT_BG': '#eceae7', 'SOFT_BG_HV': '#e0ddd9',
    'CLOSE_HV': '#f6dcdc', 'OCHRE': '#B5811A',
    'RED': '#C43D3D', 'ORANGE': '#B8801A', 'BLUE': '#2A6FB0', 'PURPLE': '#7A50B0',
    'CLAUDE_TEXT': '#A8482A', 'DOT_GREEN': '#2F6F35',
    # Matched to the weight the dark dots carry (measured as contrast against
    # their own background), not to their hex values.
    'DOT_W': '#5f5f5c', 'DOT_W_H': '#2a2a28', 'DOT_W_D': '#7b7b78',
    'BAR_TRACK_SESSION': '#f7e7c4', 'BAR_TRACK_WEEKLY': '#d8e6f7',
    'BAR_TRACK_HIGH': '#f7dcdc', 'BAR_TRACK_PURPLE': '#e9e0f6',
}
_DARK_THEME = {}


THEME = 'dark'


def apply_theme(name):
    """Rebind the colour globals for `name` ('dark' or 'light').

    Must run before any widget is built. The dark values are captured on the
    first call, so switching back restores the originals rather than a copy of
    them that could drift.
    """
    g = globals()
    if not _DARK_THEME:
        _DARK_THEME.update({k: g[k] for k in LIGHT_THEME})
    light = name == 'light'
    g.update(LIGHT_THEME if light else _DARK_THEME)
    g['THEME'] = 'light' if light else 'dark'
    _INK_CACHE.clear()


SOFT_BG    = '#2e2e2c'   # secondary pill button / card surface
SOFT_BG_HV = '#363634'   # secondary pill hover
PRIMARY_HV = '#E08060'   # primary pill hover
FOCUS_RING = '#C8652E'   # darker Claude for focused entry outline
CLOSE_HV   = '#3a1818'   # title bar close button hover tint

# Pill button padding presets - every dialog/menu button uses these so sizes
# stay visually consistent across the app.
PILL_PAD_PRIMARY_X   = 22  # baseline (96 DPI); scaled at use-site by dpi_scale
PILL_PAD_PRIMARY_Y   = 8
PILL_PAD_SECONDARY_X = 18
PILL_PAD_SECONDARY_Y = 8

# Dialog chrome constants
DLG_TB_HEIGHT = 34
DLG_PAD_X     = 20
DLG_PAD_TOP   = 18
DLG_PAD_BTM   = 16
SCREEN_MARGIN = 8        # minimum gap from screen edge
TASKBAR_GAP   = 50       # keep dialogs clear of the taskbar

# ─── Logging ────────────────────────────────────────
# A bench writes to a log of its own: sharing widget.log, of which only the
# last 200 lines are kept, it pushed the installed widget's history out during
# a test of the real one (2026-11-17).
LOG_FILE = os.path.join(DIR, 'widget-dev.log' if os.environ.get('CLAUDE_USAGE_DEV') == '1'
                        else 'widget.log')
CRASH_LOG_FILE = os.path.join(DIR, 'crash.log')
MAX_LOG_LINES = 200
MAX_CRASH_LOG_BYTES = 256 * 1024  # 256 KB cap; older entries are dropped.

_log_count = 0


def write_crash(tag, tb):
    """Append a traceback to crash.log, capped at MAX_CRASH_LOG_BYTES.

    Each entry starts with '--- timestamp tag ---' so older entries can be
    identified and truncated whole. The cap exists because the previous
    behaviour was unbounded append, which let the file grow without limit.
    """
    try:
        line = f'\n--- {datetime.now():%Y-%m-%d %H:%M:%S} {tag} ---\n{tb}'
        with open(CRASH_LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(line)
        # Trim from the front if we exceeded the cap.
        size = os.path.getsize(CRASH_LOG_FILE)
        if size > MAX_CRASH_LOG_BYTES:
            with open(CRASH_LOG_FILE, 'rb') as f:
                f.seek(size - MAX_CRASH_LOG_BYTES)
                tail = f.read()
            # Drop the first incomplete entry so the file starts on a header.
            cut = tail.find(b'\n--- ')
            if cut > 0:
                tail = tail[cut:]
            with open(CRASH_LOG_FILE, 'wb') as f:
                f.write(tail)
    except Exception:
        pass

def wlog(msg):
    """Append a timestamped line to widget.log, truncating when over MAX_LOG_LINES."""
    global _log_count
    line = f'{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}\n'
    try:
        with open(LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(line)
        _log_count += 1
        # Truncate periodically (every 50 writes) to keep file manageable
        if _log_count >= 50:
            _log_count = 0
            with open(LOG_FILE, 'r', encoding='utf-8') as f:
                lines = f.readlines()
            if len(lines) > MAX_LOG_LINES:
                with open(LOG_FILE, 'w', encoding='utf-8') as f:
                    f.writelines(lines[-MAX_LOG_LINES:])
    except Exception:
        pass

# ─── Win32 ITaskbarList3 (taskbar icon progress bar) ─


class TaskbarProgress:
    """Wrap ITaskbarList3 so the widget can paint a coloured progress
    bar underneath its taskbar icon (the same UI Edge / Explorer use
    during file copies and downloads).

    Only renders when the widget's window is visible in the taskbar:
    Windows ignores SetProgressValue calls on toolwindow-styled or
    hidden windows. The widget's taskbar visibility is itself a
    user-controlled toggle (see Widget._set_taskbar_visible).

    Bare ctypes COM, no pywin32. Vtable layout is fixed by the COM
    contract:
      0..2   IUnknown      (QueryInterface, AddRef, Release)
      3..7   ITaskbarList  (HrInit, AddTab, DeleteTab, ActivateTab, SetActiveAlt)
      8      ITaskbarList2 (MarkFullscreenWindow)
      9..    ITaskbarList3 (SetProgressValue, SetProgressState, ...)
    """
    _CLSID_TASKBARLIST = '{56FDF344-FD6D-11d0-958A-006097C9A090}'
    _IID_ITASKBARLIST3 = '{ea1afb91-9e28-4b86-90e9-9e9f8a5eefaf}'
    _CLSCTX_INPROC_SERVER = 0x1
    _COINIT_APARTMENTTHREADED = 0x2
    _S_OK = 0
    # TBPFLAG values
    NOPROGRESS    = 0
    INDETERMINATE = 1
    NORMAL        = 2  # green
    ERROR         = 4  # red
    PAUSED        = 8  # yellow

    class _GUID(ctypes.Structure):
        _fields_ = [('Data1', ctypes.c_ulong),
                    ('Data2', ctypes.c_ushort),
                    ('Data3', ctypes.c_ushort),
                    ('Data4', ctypes.c_ubyte * 8)]

    def __init__(self):
        self._ptr = None
        self._co_initialized = False
        try:
            ole = ctypes.windll.ole32
            # Apartment-threaded matches Tk's main thread model. If COM is
            # already initialized (e.g. by some extension) RPC_E_CHANGED_MODE
            # may be returned; that's fine, we just don't pair an Uninit.
            hr = ole.CoInitializeEx(None, self._COINIT_APARTMENTTHREADED)
            self._co_initialized = (hr == self._S_OK)

            clsid = self._GUID()
            iid = self._GUID()
            ole.CLSIDFromString(self._CLSID_TASKBARLIST,
                                ctypes.byref(clsid))
            ole.IIDFromString(self._IID_ITASKBARLIST3,
                              ctypes.byref(iid))

            ptr = ctypes.c_void_p()
            hr = ole.CoCreateInstance(
                ctypes.byref(clsid), None,
                self._CLSCTX_INPROC_SERVER,
                ctypes.byref(iid),
                ctypes.byref(ptr))
            if hr != self._S_OK or not ptr.value:
                raise RuntimeError(f'CoCreateInstance HRESULT {hr:#x}')
            self._ptr = ptr.value
            # ITaskbarList::HrInit must be called once before any other
            # method or SetProgressValue silently no-ops.
            self._invoke(3, ctypes.HRESULT)
            wlog('TASKBAR ITaskbarList3 ready')
        except Exception as e:
            wlog(f'TASKBAR init failed: {e}')
            self.close()

    def _invoke(self, vtable_index, restype, *args):
        """Call vtable[vtable_index] of self._ptr with the given args."""
        if not self._ptr:
            return None
        # Resolve method pointer: this -> *vtable -> vtable[index]
        vtable_addr = ctypes.cast(
            self._ptr, ctypes.POINTER(ctypes.c_void_p))[0]
        method_addr = ctypes.cast(
            vtable_addr, ctypes.POINTER(ctypes.c_void_p))[vtable_index]
        proto = ctypes.WINFUNCTYPE(
            restype, ctypes.c_void_p, *(type(a) for a in args))
        return proto(method_addr)(self._ptr, *args)

    def set_progress(self, hwnd, completed, total=100):
        """SetProgressValue (vtable index 9). 0-`total` -> 0-100% width."""
        try:
            self._invoke(
                9, ctypes.HRESULT,
                ctypes.c_void_p(hwnd),
                ctypes.c_ulonglong(int(completed)),
                ctypes.c_ulonglong(int(total)))
        except Exception as e:
            wlog(f'TASKBAR set_progress: {e}')

    def set_state(self, hwnd, state):
        """SetProgressState (vtable index 10). state is a TBPFLAG."""
        try:
            self._invoke(
                10, ctypes.HRESULT,
                ctypes.c_void_p(hwnd),
                ctypes.c_int(state))
        except Exception as e:
            wlog(f'TASKBAR set_state: {e}')

    def close(self):
        if self._ptr:
            try:
                # IUnknown::Release (vtable index 2)
                self._invoke(2, ctypes.c_ulong)
            except Exception:
                pass
            self._ptr = None
        if self._co_initialized:
            try:
                ctypes.windll.ole32.CoUninitialize()
            except Exception:
                pass
            self._co_initialized = False


# ─── Toast notifications ─────────────────────────────


def _xml_escape(s):
    return (str(s).replace('&', '&amp;')
            .replace('<', '&lt;').replace('>', '&gt;'))


# Stable AppUserModelID. Must match the key registered in HKCU below
# AND the value passed to CreateToastNotifier in the PowerShell snippet.
TOAST_AUMID = 'NiccoloSabato.ClaudeUsage'


def register_toast_aumid():
    """Register the widget's AUMID in HKCU so Windows surfaces our
    toasts as banner notifications (and lists them under Settings ->
    Notifications with the right name and icon). Without this, Windows
    accepts the toast call but routes it straight to Action Center
    silently - the user observed "PS exit=0 / TOAST delivered" in the
    log but no banner ever appeared.

    HKCU only, no admin required. Safe to re-run on every launch.
    """
    try:
        key_path = r'Software\Classes\AppUserModelId\\' + TOAST_AUMID
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as k:
            winreg.SetValueEx(k, 'DisplayName', 0, winreg.REG_SZ,
                              'Claude Usage')
            try:
                if os.path.isfile(ICO):
                    winreg.SetValueEx(k, 'IconUri', 0, winreg.REG_SZ, ICO)
            except Exception:
                pass
    except Exception as e:
        wlog(f'AUMID  register failed: {e}')


def show_toast(title, lines):
    """Fire a Windows toast notification with one heading + N body lines.

    `lines` is a list/tuple of strings; each one becomes a separate
    `<text>` element in the ToastGeneric template (Windows shows them
    stacked under the bold heading).

    The XML is base64-encoded and reconstituted inside PowerShell to
    bypass the quoting / encoding pitfalls of the previous Get-Content
    -Raw + LoadXml() approach (which silently fell back to "Nuova
    notifica" / "New notification" on this Windows 11 build because the
    string-vs-file LoadXml overload was getting confused). Both WinRT
    types (`Windows.UI.Notifications` and `Windows.Data.Xml.Dom`) are
    pre-loaded since PowerShell 5 doesn't auto-resolve them on a bare
    New-Object.

    Synchronous call with a 5 s timeout so failures are surfaced into
    widget.log instead of disappearing.
    """
    # 🔴 Never from a test run. Every bench, probe and photograph loads
    # this file with CLAUDE_USAGE_DEV=1, and on 2026-09-25 two of them fed the
    # widget a session at 40% and at 77% and sent the user real Windows
    # notifications, over and over, for sessions that did not exist. Muting
    # each tool one by one had already failed once the same evening, so the
    # rule lives here, where no tool can forget it. CLAUDE_USAGE_TOASTS=1 lets
    # a deliberate test of the notifications through.
    if (os.environ.get('CLAUDE_USAGE_DEV') == '1'
            and os.environ.get('CLAUDE_USAGE_TOASTS') != '1'):
        wlog(f'TOAST  (test run, not sent) {title}: {lines}')
        return
    try:
        if isinstance(lines, str):
            lines = [lines]
        body_xml = ''.join(f'<text>{_xml_escape(l)}</text>' for l in lines)
        xml = (
            '<toast><visual><binding template="ToastGeneric">'
            f'<text>{_xml_escape(title)}</text>{body_xml}'
            '</binding></visual></toast>'
        )
        xml_b64 = base64.b64encode(xml.encode('utf-8')).decode('ascii')
        ps = (
            "[Windows.UI.Notifications.ToastNotificationManager,"
            "Windows.UI.Notifications,ContentType=WindowsRuntime] | Out-Null;"
            "[Windows.Data.Xml.Dom.XmlDocument,"
            "Windows.Data.Xml.Dom.XmlDocument,"
            "ContentType=WindowsRuntime] | Out-Null;"
            f"$xml = [System.Text.Encoding]::UTF8.GetString("
            f"[Convert]::FromBase64String('{xml_b64}'));"
            "$d = New-Object Windows.Data.Xml.Dom.XmlDocument;"
            "$d.LoadXml($xml);"
            "$t = New-Object Windows.UI.Notifications.ToastNotification $d;"
            "[Windows.UI.Notifications.ToastNotificationManager]"
            f"::CreateToastNotifier('{TOAST_AUMID}').Show($t);"
        )
        result = subprocess.run(
            ['powershell', '-NoProfile', '-WindowStyle', 'Hidden',
             '-Command', ps],
            creationflags=subprocess.CREATE_NO_WINDOW,
            capture_output=True, text=True, timeout=5)
        if result.returncode != 0 or result.stderr.strip():
            wlog(f'TOAST  PS exit={result.returncode} '
                 f'stderr={result.stderr.strip()[:200]}')
        else:
            wlog(f'TOAST  delivered: {title!r}')
    except Exception as e:
        wlog(f'TOAST  show_toast failed: {e}')


# ─── API ─────────────────────────────────────────────
API_URL  = 'https://claude.ai/api/organizations/{}/usage'

# Claude Code keeps a subscription OAuth token on disk (cc_accounts.cred_file)
# and refreshes it every time the CLI runs. An account marked cc_linked reads
# that token instead of a pasted session key, so it never needs renewing by
# hand. The path is asked of cc_accounts every time, never copied here: a
# second definition is one a test can redirect and the other not.
CC_USAGE_URL = 'https://api.anthropic.com/api/oauth/usage'
# Who the token belongs to. Without this the login is blind: the widget
# would read somebody's numbers with no way to say whose they are, and
# would show them under whatever name the account happens to carry.
CC_PROFILE_URL = 'https://api.anthropic.com/api/oauth/profile'
# How an account chooses which credential to read with.
AUTH_AUTO, AUTH_KEY, AUTH_CC = 'auto', 'key', 'claude_code'
# An account of another service altogether: Google's Antigravity CLI, whose
# quota is asked of that CLI on this computer (agy_accounts). It has one way
# in, and none of Claude's. An account says which service it belongs to in
# 'provider'; one that says nothing is a Claude account, as every account was
# before there was a second service.
AUTH_AGY = 'antigravity'
# A Claude Code login kept in a folder of its own (CLAUDE_CONFIG_DIR): the
# account is the folder, read where it is (fetch_usage_cc_dir).
AUTH_CC_DIR = 'claude_code_dir'
PROVIDER_CLAUDE, PROVIDER_AGY = 'claude', 'antigravity'

# ─── i18n ───────────────────────────────────────────
LANG = {
    'en': {
        'current_session': 'Current Session',
        'all_models': 'All models (7d)',
        'model_scoped': '{model} only (7d)',
        'not_available': 'not available',
        'not_used': 'not used',
        'soon': 'soon',
        'reset_prefix': 'reset',
        'tip_resize': 'Drag to resize\nDouble-click to switch mode',
        'tip_expand': 'Click to see every bar',
        'tip_collapse': 'Click to go back to the strip',
        'tip_expand_rings': 'Click to see every ring',
        'tip_rings_mode': 'Click to switch mode',
        'days': ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
        'unit_d': 'd', 'unit_h': 'h', 'unit_min': 'min',
        'setup_required': 'Session key required to connect to Claude.ai.',
        'session_expired': 'Session expired. Renew your session key to keep tracking usage.',
        'error': 'error',
        'empty_response': 'Empty response',
        'plan_inactive': 'This account has no active subscription, so Claude reports no limits for it.',
        'no_org': 'No organization found',
        'session_expired_short': 'Session expired',
        'action_setup_now': 'Configure now',
        'action_renew_now': 'Renew session',
        'cc_use_login': 'Use Claude Code login',
        'cc_linking': 'Linking this computer\u2019s Claude Code login.',
        'dlg_retry': 'Try again',
        'dlg_use_key_instead': 'Use a session key',
        'cc_no_creds': 'Claude Code login not found. Run `claude` once and sign in.',
        'cc_no_org': "This account's Claude Code login does not say which organization it belongs to. Link it again from Accounts.",
        'plan_inactive_next': 'Renew it on claude.ai, or remove this account.',
        'plan_inactive_add': 'Renew it on claude.ai, then add the account again.',
        'no_plan_short': 'no plan',
        'cc_elsewhere_switch': 'Claude Code is now signed in as {email}. To read this account, switch Claude Code back to it (Accounts › Switch), or add its session key.',
        'cc_elsewhere_signin': 'Claude Code is now signed in as {email}. To read this account, sign in to Claude Code with it again, or add its session key.',
        'cc_token_expired': 'Claude Code login expired. Run `claude` once to refresh it.',
        'cc_rate_limited': 'Claude asked to slow down. Try again in a few minutes.',
        'cc_rate_limited_until': 'Claude asked to slow down. Trying again at {when}.',
        'cc_account_name': 'Claude Code',
        # Toast notifications
        'toast_title': 'Claude Usage',
        'toast_line_pct': 'Session: {pct}% reached at {now}',
        'toast_line_reset': 'Resets at {reset} (in {countdown})',
        'toast_line_no_reset': 'Session limit reached',
        # Menu
        'menu_refresh': 'Refresh',
        'menu_cat_display': 'Appearance',
        'menu_cat_data': 'Refresh & alerts',
        'menu_cat_general': 'General',
        'menu_mode_normal': 'Normal mode',
        'menu_mode_essential': 'Essential mode',
        'menu_layout_rings': 'Ring layout',
        'menu_layout_bars': 'Bar layout',
        'menu_open_config': 'Open config.json',
        'menu_open_claude': 'Go to Claude Usage',
        'menu_accounts': 'Accounts\u2026',
        'dlg_accounts_title': 'Accounts',
        'dlg_add_account': 'Add account',
        'dlg_bar_color': 'Bar colour',
        'dlg_presets': 'Presets',
        'dlg_account_name': 'Account name',
        'dlg_rename': 'Rename',
        'dlg_remove': 'Remove',
        'dlg_remove_confirm': 'Remove this account? The widget keeps its other accounts.',
        'dlg_update_key': 'Update session key',
        'dlg_no_accounts': 'No accounts yet.',
        'dlg_active': 'Active',
        'dlg_save': 'Save',
        'acct_source': 'data source',
        'acct_cc_here': 'in use here',
        'acct_cc_saved': 'saved',
        'acct_cc_dead': 'sign in again',
        'acct_cc_none': 'not saved',
        'acct_cc_reads': 'The widget reads this account through this login.',
        'acct_cc_in_use': 'Claude Code on this computer is signed in as this account.',
        'acct_cc_elsewhere': 'Claude Code is signed in as another account right now.',
        'acct_cc_unknown': 'It is not clear yet which account Claude Code is signed in as.',
        'acct_cc_no_login': 'Claude Code has no login on this computer right now: switching puts this one in use.',
        'acct_cc_how': 'To be able to switch to it, sign in to Claude Code once with this account: the widget saves the login by itself.',
        'acct_cc_how_manual': 'To be able to switch to it, sign in to Claude Code once with this account, then open this page again and press "Save this login".',
        'acct_cc_dead_how': 'Sign in to Claude Code with this account: the widget brings the saved login up to date by itself.',
        'acct_switch_here': 'Switch to this account',
        'acct_save_login': 'Save this login',
        'acct_key_why': 'Lets the widget update this account as often as you set, and read it while Claude Code is signed in as another one.',
        'acct_advanced': 'Advanced options',
        'acct_read_with': 'Read the data with',
        'key_expired_via_login': 'Session key expired: the numbers come through the Claude Code login, at most every 2 minutes, until you renew it.',
        'key_failing_via_login': 'The session key is not answering: the numbers come through the Claude Code login, at most every 2 minutes.',
        'key_expired_alone': 'Session key expired: renew it to keep the numbers coming.',
        'key_failing_alone': 'The session key is not answering.',
        'acct_key_freq': 'This way the account updates at the session key interval, from 10 seconds: claude.ai sets no limit.',
        'acct_cc_freq': "This way the account updates at the login interval, at most every 2 minutes: a limit of Anthropic's server, shared with Claude Code.",
        'acct_pref_hint': 'Automatic: the session key when there is one, otherwise the Claude Code login.',
        'key_state_expired': 'Expired',
        'key_state_failing': 'Not answering',
        'dlg_interval_accounts': 'How each account is updated:',
        'dlg_interval_row_key': '{name}: every {every}, session key',
        'dlg_interval_row_cc': '{name}: every {every}, Claude Code login',
        'dlg_interval_row_none': '{name}: no way to read it yet',
        'dlg_interval_row_agy': '{name}: every {every}, Antigravity CLI',
        'dlg_interval_add_key': 'Add session key',
        'every_s': '{n} s',
        'every_min': '{n} min',
        'every_min_s': '{m} min {s} s',
        'acct_saved_login': 'Saved login valid until {when}',
        'acct_saved_copy': 'saved {when}',
        'acct_refresh_copy': 'Update the saved login',
        'menu_open_repo': 'Open GitHub repo',
        'menu_notifications_on': 'Notifications: ON',
        'menu_notifications_off': 'Notifications: OFF',
        'menu_autostart_on': 'Start with Windows: ON',
        'menu_autostart_off': 'Start with Windows: OFF',
        'menu_taskbar_on': 'Taskbar icon: ON',
        'menu_taskbar_off': 'Taskbar icon: OFF',
        'menu_countdown': 'Countdown',
        'countdown_full': 'Numeric',
        'countdown_dot': 'Dot',
        'menu_essential_bars': 'Bars to show',
        'menu_sync_on': 'Sync time in bar: ON',
        'menu_colors_fixed': 'Bar colours: fixed',
        'menu_colors_dynamic': 'Bar colours: by usage',
        'menu_sync_off': 'Sync time in bar: OFF',
        'tip_countdown_dot': 'A pulsing dot signals when the next refresh is near.',
        'tip_countdown_full': 'Show the exact time left until the limit resets.',
        'tip_sync': 'Show the time of the last refresh next to each bar.',
        'menu_theme': 'Theme',
        'theme_dark': 'Dark',
        'theme_light': 'Light',
        'menu_reset_label': 'Under the bars',
        'menu_reset_time_on': 'Reset time: ON',
        'menu_reset_time_off': 'Reset time: OFF',
        'menu_reset_left_on': 'Time left: ON',
        'menu_reset_left_off': 'Time left: OFF',
        'tip_reset_time': 'Show the clock time each limit resets at.',
        'tip_reset_left': 'Show how long is left until each limit resets.\nTurn both off for the narrowest strip: hover a bar to read them.',
        'dlg_add_how': 'How do you want to connect it?',
        'dlg_add_cc_detail': 'Use the Claude Code login already on this computer. Nothing to paste, and it renews itself.',
        'dlg_add_key_detail': 'Paste a session key taken from the browser. It lasts about a month.',
        'info_plan': 'Plan',
        'info_org': 'Organisation',
        'info_extra': 'Extra usage',
        'info_on': 'on',
        'info_off': 'off',
        'info_session_reset': 'Session resets',
        'info_week_reset': 'Week resets',
        'pref_auto': 'Automatic',
        'dlg_remove_account': 'Remove account',
        'dlg_last_credential_title': 'Last credential',
        'dlg_last_credential': 'This is the only way this account can be read. Removing it keeps the account and its details, and you can add a credential again later.',
        'auth_claude_code': 'Claude Code login',
        'auth_key': 'Session key',
        'cc_here': 'Claude Code on this computer: {email}',
        'cc_here_checking': 'Checking the Claude Code login...',
        'cc_here_none': 'No Claude Code login on this computer',
        'cc_here_unknown': 'Claude Code on this computer: account not identified yet',
        'cc_here_unlisted': 'Claude Code on this computer: an account not in this list',
        'cc_here_renews': '(it renews its login at the next command)',
        'cc_link_failed': 'The account was not added.',
        'cc_other_account': 'That login belongs to {email}',
        'cc_state_absent': 'Not found on this computer',
        'cc_link': 'Link',
        'cc_unlink': 'Unlink',
        'key_add': 'Add a key',
        'key_remove': 'Remove',
        'key_state_present': 'Saved',
        'key_state_absent': 'Not set',
        'sub_active': 'Active',
        'sub_canceled': 'Cancelled',
        'sub_past_due': 'Payment overdue',
        'dlg_avatar_title': 'Account avatar',
        'avatar_kind_initials': 'Initials',
        'avatar_kind_text': 'Text',
        'avatar_kind_icon': 'Icon',
        'avatar_text_hint': 'Up to three characters.',
        'avatar_bg': 'Background',
        'avatar_fg': 'Symbol',
        'dlg_custom': 'Custom\u2026',
        'dlg_account_details': 'Account',
        'dlg_account_unknown': 'Identity not known yet',
        'dlg_account_no_method': 'No credential',
        'dlg_account_manage': 'Manage',
        'dlg_cc_here': 'Claude Code',
        'dlg_account_exists_title': 'Account already added',
        'dlg_update': 'Update',
        'dlg_login_other_account': 'Claude Code is signed in as another account, not this one. Sign in to Claude Code as this account first, then try again.',
        'dlg_account_exists': 'This is the same account as "{name}". Update it instead of adding a second one?',
        'tip_colors': 'Fixed: each bar keeps its own colour. By usage: every bar is coloured by its consumption (blue, amber, red).',
        'menu_split': 'Weekly split',
        'split_none': 'none',
        'split_parts': '{n} parts',
        'split_intro': 'Split the weekly bar into equal parts.',
        'split_remove': 'Remove split',
        'tip_split': 'Splits the weekly bar into equal parts.',
        'tip_notifications': 'Windows notification when session usage crosses a threshold.',
        'tip_autostart': 'Launch the widget automatically when you sign in to Windows.',
        'tip_taskbar': 'Show a taskbar button with a usage progress overlay.',
        'menu_refresh_interval': 'Refresh interval\u2026',
        'dlg_interval_title': 'Refresh interval',
        'dlg_interval_key_label': 'With the session key, in seconds (minimum {n}):',
        'dlg_interval_login_label': 'With the Claude Code login, in seconds (minimum {n}):',
        'dlg_interval_which': 'Each account uses the interval of the way it is read, as listed below.',
        'dlg_interval_invalid_key': 'Session key: enter a number between {lo} and {hi}.',
        'dlg_interval_invalid_login': 'Claude Code login: enter a number between {lo} and {hi}.',
        'menu_quit': 'Quit',
        'menu_language': 'Language',
        'menu_check_updates': 'Check for updates\u2026',
        # Update flow
        'update_banner_available': 'Update available: v{version}',
        'update_banner_update': 'Update',
        'update_banner_later': 'Later',
        'update_banner_skip': 'Skip',
        'update_dlg_title': 'Update available',
        'update_dlg_subtitle': 'Version {version} is available. You\u2019re currently running {current}.',
        'update_dlg_changelog': "What\u2019s new",
        'update_dlg_install': 'Install now',
        'update_dlg_cancel': 'Cancel',
        'update_dlg_no_changelog': 'No release notes provided.',
        'update_dlg_downloading': 'Downloading {percent}%  ({done} / {total})',
        'update_dlg_launching': 'Updating\u2026',
        'update_dlg_failed': 'Update failed: {error}',
        'update_dlg_open_page': 'View on GitHub',
        'update_check_uptodate': 'You\u2019re already on the latest version (v{version}).',
        'update_check_failed': 'Could not reach GitHub. Try again later.',
        'update_check_no_asset': 'New version available but the installer is missing from the release.',
        # Dialog
        'dlg_renew_title': 'Renew session',
        'dlg_setup_title': 'Welcome',
        'dlg_welcome_hint': 'Connect the widget to your Claude.ai account.',
        'dlg_step_guide': 'Where do I find my session key?',
        'dlg_step_paste': 'Paste your session key below',
        'dlg_open_guide': 'Open guide in browser',
        'dlg_paste_empty': 'Paste the session key in the field above.',
        'dlg_invalid_prefix': 'The value must start with sk-ant-',
        'dlg_verifying': 'Verifying\u2026',
        'dlg_error_prefix': 'Error',
        'dlg_renew_gone': 'This account was removed while the window was open: the key was not saved.',
        'dlg_connect': 'Connect',
        'dlg_cancel': 'Cancel',
        'key_invalid_or_expired': 'Invalid or expired session key',
        'net_err_revocation': 'Your network is blocking the certificate revocation check. A VPN, firewall or security suite is the usual cause.',
        'net_err_untrusted': 'The certificate could not be trusted. A proxy or antivirus inspecting HTTPS traffic is the usual cause.',
        'net_err_unreachable': 'Could not reach claude.ai. Check your internet connection.',
        'net_err_timeout': 'The connection to claude.ai timed out.',
        'net_err_reset': 'The connection to claude.ai was cut. Security software or a proxy along the way is the usual cause.',
        'net_err_tls': 'The secure connection to claude.ai failed.',
        'net_err_generic': 'The request to claude.ai failed.',
        'menu_selftest': 'Connection self-test\u2026',
        'selftest_title': 'Connection self-test',
        'selftest_hint': 'Checks how this PC reaches claude.ai. If a line fails, copy the report into a bug report.',
        'selftest_running': 'Running the checks\u2026',
        'selftest_copy': 'Copy report',
        'selftest_copied': 'Report copied to the clipboard.',
        'selftest_close': 'Close',
        'selftest_rerun': 'Run again',
        'selftest_summary_ok': 'Everything works: the widget can reach claude.ai.',
        'selftest_summary_warn': 'The connection works, but something on this PC could interfere.',
        'selftest_summary_fail': 'A check failed. The first failing line is the one to act on.',
        'selftest_summary_partial': 'The connection works. No account is configured, so the usage endpoint was not checked.',
        'selftest_dns_failed': 'claude.ai could not be resolved. Either this PC is offline, or a DNS that filters (Pi-hole, a company resolver, parental controls) is intercepting the name.',
        'selftest_step_curl': 'curl and TLS backend',
        'selftest_step_dns': 'Name resolution (claude.ai)',
        'selftest_step_tls': 'TLS handshake',
        'selftest_step_revoke': 'TLS handshake without revocation check',
        'selftest_step_proxy': 'Proxy configuration',
        'selftest_step_curlrc': 'curl configuration file',
        'selftest_step_api': 'Usage API',
        'selftest_curl_missing': 'curl not found. It ships with Windows 10 1803 and later.',
        'selftest_curl_backend': 'This curl does not use the Windows certificate store, so it can reject certificates Windows trusts.',
        'selftest_tls_ok': 'Certificate accepted',
        'selftest_revoke_not_needed': 'Not needed: the certificate check already passed.',
        'selftest_revoke_worked': 'Works without the revocation check, so the certificate is valid and the network is blocking the revocation lookup. The widget skips that lookup on its own.',
        'selftest_revoke_inconsistent': 'The handshake succeeded on the second attempt, so the revocation check was not the problem. It looks like a one-off failure.',
        'selftest_proxy_none': 'No proxy configured',
        'selftest_proxy_found': 'Proxy configured',
        'selftest_curlrc_none': 'None found',
        'selftest_curlrc_found': 'Found',
        'selftest_api_no_account': 'No account configured yet',
        'selftest_api_key_rejected': 'Session key rejected: renew it from the Accounts dialog.',
        'selftest_api_bad_body': 'Unexpected response from claude.ai',
        'selftest_api_ok': 'Usage data received',
        'dlg_pick_org_title': 'Choose organization',
        'dlg_pick_org_hint': 'This login belongs to more than one Claude organization, and each one is an account of its own. Choose the one to track; to track another as well, add the account again and choose it.',
        'dlg_pick_org_use': 'Use this org',
        'dlg_pick_org_added': 'already in the list',
        'reset_title': 'Limit resets',
        'reset_checking': 'Checking for resets\u2026',
        'reset_none': 'None available now. Anthropic grants them now and then, and they show up here.',
        'reset_paused': 'A reset is granted, but it is paused for now: it cannot be used yet.',
        'reset_kind_left': '{left} left \u00b7 until {when}',
        'reset_use': 'Use reset',
        'reset_needs_limit': 'It can be used once you reach a limit.',
        'reset_unusable': 'It cannot be used right now.',
        'reset_available': 'available',
        'reset_session_ready': 'A reset of the 5-hour limit is available ({n} a week).',
        'reset_session_next': 'The 5-hour reset can be used again from {when}.',
        'reset_session_use': 'Reset 5-hour limit',
        'reset_confirm_title': 'Use the reset?',
        'reset_confirm_session': 'The 5-hour usage of {name} goes back to zero now. The weekly limit still applies.',
        'reset_using': 'Using the reset\u2026',
        'reset_done': 'Done: the limits are reset.',
        'reset_failed_check': 'Could not check for resets: {why}',
        'reset_r_already_used': 'That reset was already used: nothing changed.',
        'reset_r_not_limited': 'Nothing was used: this reset only works at a limit, and you are not at one.',
        'reset_r_cooldown': 'Not available yet: try again later.',
        'reset_r_ineligible': 'This account cannot use the reset.',
        'reset_r_unavailable': 'The reset is not available any more: nothing was used.',
        'reset_r_rate_limited': 'Too many requests: try again in a minute.',
        'reset_r_auth': 'The session key was refused: update it, then try again.',
        'reset_r_no_answer': 'No answer from claude.ai. Check Settings > Usage on claude.ai before trying again.',
        'reset_r_changed': 'Nothing was used: the account changed in the meantime.',
        'reset_kind_session': '5-hour reset',
        'reset_kind_weekly': 'Weekly reset',
        'reset_kind_fable': 'Fable reset',
        'reset_kind_full': 'Full reset',
        'reset_lim_five_hour': '5-hour',
        'reset_lim_seven_day': 'weekly',
        'reset_lim_fable': 'Fable',
        'reset_lim_opus': 'Opus weekly',
        'reset_lim_sonnet': 'Sonnet weekly',
        'reset_refills_0': 'Refills your limits now.',
        'reset_refills_1': 'Refills your {a} limit now.',
        'reset_refills_2': 'Refills your {a} and {b} limits now.',
        'reset_refills_3': 'Refills your {a}, {b} and {c} limits now.',
        'reset_gives_back': 'It also gives back to your weekly limit what Fable used this week.',
        'reset_fable_nothing': 'Fable has used nothing this week, so for now there is nothing to give back.',
        'reset_early_hint': 'You still have {pct}% of your {limit} limit left: better kept for when you are close to it.',
        'reset_confirm_early': 'You still have {pct}% of your {limit} limit left.',
        'reset_blocked': 'It cannot be used while you are at your {limit} limit.',
        'reset_blocked_other': 'It cannot be used while you are at another limit it does not refill.',
        'reset_cannot_clear': 'It does not refill the limit you are at.',
        'reset_done_1': 'Done: the {a} limit is reset.',
        'reset_done_2': 'Done: the {a} and {b} limits are reset.',
        'reset_done_3': 'Done: the {a}, {b} and {c} limits are reset.',
        'reset_done_gives_back': 'What Fable used is back in your weekly limit.',
        'reset_confirm_grant': '{kind} for {name}. {what} This cannot be undone, and the week still restarts at its usual time ({week}).',
        'list_sep': ', ',
        'sentence_sep': ' ',
        # Antigravity CLI: an account read through the login `agy` keeps here.
        'auth_agy': 'Antigravity CLI login',
        'auth_cc_dir': 'Claude Code login in another folder',
        'dlg_add_cc_dir_detail': 'Show the usage of the account Claude Code is signed in as in {folder} (a second login, kept with CLAUDE_CONFIG_DIR). Nothing to paste: the login is read where it is and never changed.',
        'cc_dir_none': 'No Claude Code login in {folder}.',
        'cc_dir_expired': 'The Claude Code login in {folder} has expired. Run Claude Code with that folder once: it renews its own login.',
        'cc_dir_same_account': '{folder} is signed in as the same account as Claude Code’s main login, so it would show the same usage twice. Sign in there as the other account (/login), or click again to add it anyway.',
        'acct_cc_dir_ok': 'login valid',
        'acct_cc_dir_expired_chip': 'login expired',
        'acct_cc_dir_reads': 'The widget reads the Claude Code login kept in {folder} and asks for the usage of the account signed in there. The login stays Claude Code’s own: it is never renewed or changed from here, so it can be read for some hours after Claude Code last ran with that folder.',
        'menu_accounts_shown': 'Accounts to show',
        'menu_active_first': 'Active account always first',
        'tip_active_first': 'On the left in the strips, at the top in the other views. '
                            'The other accounts keep the order set here.',
        'menu_cat_show': 'What to show',
        'agy_account_name': 'Antigravity',
        'agy_weekly': 'Weekly (7d)',
        'agy_window': 'Limit ({window})',
        'agy_scoped': '{model} ({window})',
        'agy_other': 'Other limits',
        'dlg_add_agy_detail': 'Show Google\u2019s quota of the account the Antigravity CLI is signed in as on this computer. Nothing to paste: the CLI itself is asked.',
        'agy_state_absent': 'Not found on this computer. Run `agy` once and sign in.',
        'agy_linking': 'Asking the Antigravity CLI for the quota of its account.',
        'agy_already_added': 'This account is already in the list: "{name}".',
        'acct_agy_here': 'in use here',
        'acct_agy_reads': 'The widget asks the Antigravity CLI on this computer for this account\u2019s quota (`agy usage`). The login stays the CLI\u2019s own and is never changed from here.',
        'acct_agy_elsewhere': 'The Antigravity CLI on this computer is signed in as {email}, not as this account.',
        'acct_agy_elsewhere_chip': 'another account',
        'acct_agy_none': 'No Antigravity CLI login on this computer. Run `agy` and sign in.',
        'acct_agy_none_chip': 'not found',
        'agy_no_login': 'Antigravity CLI login not found. Run `agy` once and sign in.',
        'agy_login_unreadable': 'The Antigravity CLI login on this computer could not be read. Run `agy` and sign in again.',
        'agy_other_account': 'The Antigravity CLI is now signed in as {email}. To read this account, sign in to `agy` with it again.',
        'agy_no_cli': 'The Antigravity CLI was not found on this computer. Install it, then run `agy` once and sign in.',
        'agy_cli_failed': 'The Antigravity CLI could not give the quota: {why}',
        'agy_cli_timeout': 'The Antigravity CLI did not answer in time. It will be asked again at the next refresh.',
        'agy_add_timeout': 'The Antigravity CLI did not answer in time: it may be updating itself. Try again in a minute.',
        'agy_bad_answer': 'The Antigravity CLI answered in a form the widget does not know. Update the CLI (`agy update`) and the widget.',
        'agy_no_limit': 'No other limit',
        'others_switch_tip': 'Click to put this account on the main bars',
        'others_switch_tip_rings': 'Click to show this account first',
        'reset_in': 'in {}',
        'reading_note': 'Syncing\u2026',
        'others_switch_tip_active': 'Click to make this the active account',
        'agy_no_quota': 'The Antigravity CLI answered, but with no quota to show for this account.',
        'selftest_api_agy': 'Antigravity quota received',
        # Kept for legacy references - consolidated into dlg_step_* above
    },
    'it': {
        'current_session': 'Sessione Corrente',
        'all_models': 'Tutti i modelli (7gg)',
        'model_scoped': 'Solo {model} (7gg)',
        'not_available': 'non disponibile',
        'not_used': 'non utilizzato',
        'soon': 'tra poco',
        'reset_prefix': 'reset',
        'tip_resize': 'Trascina per ridimensionare\nDoppio clic per cambiare modalit\u00e0',
        'tip_expand': 'Clic per vedere tutte le barre',
        'tip_collapse': 'Clic per tornare alla striscia',
        'tip_expand_rings': 'Clic per vedere tutti gli anelli',
        'tip_rings_mode': 'Clic per cambiare modalità',
        'days': ['lun', 'mar', 'mer', 'gio', 'ven', 'sab', 'dom'],
        'unit_d': 'gg', 'unit_h': 'h', 'unit_min': 'min',
        'setup_required': 'Chiave di sessione necessaria per connettersi a Claude.ai.',
        'session_expired': 'Sessione scaduta. Rinnova la chiave di sessione per continuare.',
        'error': 'errore',
        'empty_response': 'Risposta vuota',
        'plan_inactive': 'Questo account non ha un abbonamento attivo, quindi Claude non riporta limiti.',
        'no_org': 'Nessuna organizzazione trovata',
        'session_expired_short': 'Sessione scaduta',
        'action_setup_now': 'Configura ora',
        'action_renew_now': 'Rinnova sessione',
        'toast_title': 'Claude Usage',
        'toast_line_pct': 'Sessione: {pct}% raggiunto alle {now}',
        'toast_line_reset': 'Reset alle {reset} (tra {countdown})',
        'toast_line_no_reset': 'Limite sessione raggiunto',
        'menu_refresh': 'Aggiorna',
        'menu_cat_display': 'Aspetto',
        'menu_cat_data': 'Aggiornamento e avvisi',
        'menu_cat_general': 'Generale',
        'menu_mode_normal': 'Modalit\u00e0 normale',
        'menu_mode_essential': 'Modalit\u00e0 essential',
        'menu_layout_rings': 'Layout ad anelli',
        'menu_layout_bars': 'Layout a barre',
        'menu_open_config': 'Apri config.json',
        'menu_open_claude': 'Vai a Claude Usage',
        'menu_accounts': 'Account\u2026',
        'dlg_accounts_title': 'Account',
        'dlg_add_account': 'Aggiungi account',
        'dlg_bar_color': 'Colore barra',
        'dlg_presets': 'Preset',
        'dlg_account_name': 'Nome account',
        'dlg_rename': 'Rinomina',
        'dlg_remove': 'Rimuovi',
        'dlg_remove_confirm': 'Rimuovere questo account? Gli altri account restano.',
        'dlg_update_key': 'Aggiorna chiave di sessione',
        'dlg_no_accounts': 'Nessun account.',
        'dlg_active': 'Attivo',
        'dlg_save': 'Salva',
        'acct_source': 'fonte dei dati',
        'acct_cc_here': 'in uso qui',
        'acct_cc_saved': 'salvato',
        'acct_cc_dead': 'accedi di nuovo',
        'acct_cc_none': 'non salvato',
        'acct_cc_reads': 'Il widget legge questo account con questo login.',
        'acct_cc_in_use': 'Claude Code su questo computer è autenticato con questo account.',
        'acct_cc_elsewhere': 'Claude Code adesso è autenticato con un altro account.',
        'acct_cc_unknown': 'Non è ancora chiaro con quale account è autenticato Claude Code.',
        'acct_cc_no_login': 'Claude Code non ha un accesso su questo computer in questo momento: passando, usa questo.',
        'acct_cc_how': 'Per poterci passare, accedi una volta a Claude Code con questo account: il widget salva l’accesso da solo.',
        'acct_cc_how_manual': 'Per poterci passare, accedi una volta a Claude Code con questo account, poi riapri questa pagina e premi "Salva questo accesso".',
        'acct_cc_dead_how': 'Accedi a Claude Code con questo account: il widget rimette in pari da solo l’accesso salvato.',
        'acct_switch_here': 'Passa a questo account',
        'acct_save_login': 'Salva questo accesso',
        'acct_key_why': 'Permette di aggiornare questo account alla frequenza impostata, e di leggerlo mentre Claude Code è autenticato con un altro.',
        'acct_advanced': 'Opzioni avanzate',
        'acct_read_with': 'Leggi i dati con',
        'key_expired_via_login': 'Chiave di sessione scaduta: i numeri arrivano dal login di Claude Code, al massimo ogni 2 minuti, finché non la rinnovi.',
        'key_failing_via_login': 'La chiave di sessione non risponde: i numeri arrivano dal login di Claude Code, al massimo ogni 2 minuti.',
        'key_expired_alone': 'Chiave di sessione scaduta: rinnovala perché i numeri continuino ad arrivare.',
        'key_failing_alone': 'La chiave di sessione non risponde.',
        'acct_key_freq': "In questo modo l'account si aggiorna con l'intervallo della chiave di sessione, da 10 secondi: claude.ai non pone limiti.",
        'acct_cc_freq': "In questo modo l'account si aggiorna con l'intervallo del login, al massimo ogni 2 minuti: un limite del server di Anthropic, condiviso con Claude Code.",
        'acct_pref_hint': "Automatico: la chiave di sessione se c'è, altrimenti il login di Claude Code.",
        'key_state_expired': 'Scaduta',
        'key_state_failing': 'Non risponde',
        'dlg_interval_accounts': 'Come si aggiorna ogni account:',
        'dlg_interval_row_key': '{name}: ogni {every}, chiave di sessione',
        'dlg_interval_row_cc': '{name}: ogni {every}, login di Claude Code',
        'dlg_interval_row_none': '{name}: ancora nessun modo per leggerlo',
        'dlg_interval_row_agy': '{name}: ogni {every}, Antigravity CLI',
        'dlg_interval_add_key': 'Aggiungi chiave di sessione',
        'every_s': '{n} s',
        'every_min': '{n} min',
        'every_min_s': '{m} min {s} s',
        'acct_saved_login': 'Accesso salvato valido fino al {when}',
        'acct_saved_copy': 'salvato il {when}',
        'acct_refresh_copy': 'Aggiorna l’accesso salvato',
        'menu_open_repo': 'Apri repo GitHub',
        'menu_notifications_on': 'Notifiche: attive',
        'menu_notifications_off': 'Notifiche: disattive',
        'menu_autostart_on': 'Avvia con Windows: attivo',
        'menu_autostart_off': 'Avvia con Windows: disattivo',
        'menu_taskbar_on': 'Icona taskbar: visibile',
        'menu_taskbar_off': 'Icona taskbar: nascosta',
        'menu_countdown': 'Conto alla rovescia',
        'countdown_full': 'Numerico',
        'countdown_dot': 'Puntino',
        'menu_essential_bars': 'Barre da mostrare',
        'menu_sync_on': 'Orario sync nella barra: attivo',
        'menu_colors_fixed': 'Colori barre: fissi',
        'menu_colors_dynamic': 'Colori barre: per consumo',
        'menu_sync_off': 'Orario sync nella barra: disattivo',
        'tip_countdown_dot': 'Un puntino che pulsa segnala quando manca poco al prossimo aggiornamento.',
        'tip_countdown_full': 'Mostra il tempo esatto che manca al reset del limite.',
        'tip_sync': 'Mostra accanto a ogni barra quando \u00e8 stato fatto l\u2019ultimo aggiornamento.',
        'menu_theme': 'Tema',
        'theme_dark': 'Scuro',
        'theme_light': 'Chiaro',
        'menu_reset_label': 'Sotto le barre',
        'menu_reset_time_on': 'Orario di reset: visibile',
        'menu_reset_time_off': 'Orario di reset: nascosto',
        'menu_reset_left_on': 'Tempo rimanente: visibile',
        'menu_reset_left_off': 'Tempo rimanente: nascosto',
        'tip_reset_time': 'Mostra a che ora si azzera ogni limite.',
        'tip_reset_left': 'Mostra quanto manca all\u2019azzeramento di ogni limite.\nSpegnili entrambi per la striscia pi\u00f9 stretta: passa il mouse su una barra per leggerli.',
        'dlg_add_how': 'Come vuoi collegarlo?',
        'dlg_add_cc_detail': 'Usa il login di Claude Code gi\u00e0 presente su questo computer. Niente da incollare, e si rinnova da solo.',
        'dlg_add_key_detail': 'Incolla una chiave di sessione presa dal browser. Dura circa un mese.',
        'info_plan': 'Piano',
        'info_org': 'Organizzazione',
        'info_extra': 'Crediti extra',
        'info_on': 'attivi',
        'info_off': 'non attivi',
        'info_session_reset': 'La sessione si azzera',
        'info_week_reset': 'La settimana si azzera',
        'pref_auto': 'Automatico',
        'dlg_remove_account': 'Rimuovi account',
        'dlg_last_credential_title': 'Ultima credenziale',
        'dlg_last_credential': '\u00c8 l\u2019unico modo in cui questo account pu\u00f2 essere letto. Rimuovendolo, l\u2019account e le sue informazioni restano, e potrai aggiungere una credenziale pi\u00f9 avanti.',
        'cc_account_name': 'Claude Code',
        'cc_token_expired': 'Login di Claude Code scaduto. Esegui `claude` una volta per rinnovarlo.',
        'cc_no_creds': 'Login di Claude Code non trovato. Esegui `claude` una volta e accedi.',
        'cc_no_org': 'Il login di Claude Code di questo account non dice a quale organizzazione appartiene. Collegalo di nuovo da Account.',
        'plan_inactive_next': 'Rinnovalo su claude.ai, oppure rimuovi questo account.',
        'plan_inactive_add': 'Rinnovalo su claude.ai, poi aggiungi di nuovo l’account.',
        'no_plan_short': 'nessun piano',
        'cc_elsewhere_switch': 'Claude Code adesso è autenticato come {email}. Per leggere questo account, fai tornare Claude Code qui (Account › Passa) oppure aggiungi la sua chiave di sessione.',
        'cc_elsewhere_signin': 'Claude Code adesso è autenticato come {email}. Per leggere questo account, accedi di nuovo a Claude Code con questo account oppure aggiungi la sua chiave di sessione.',
        'cc_rate_limited': 'Claude ha chiesto di rallentare. Riprova fra qualche minuto.',
        'cc_rate_limited_until': 'Claude ha chiesto di rallentare. Riprovo alle {when}.',
        'cc_use_login': 'Usa il login di Claude Code',
        'cc_linking': 'Collego il login di Claude Code di questo computer.',
        'dlg_retry': 'Riprova',
        'dlg_use_key_instead': 'Usa una chiave di sessione',
        'auth_claude_code': 'Login di Claude Code',
        'auth_key': 'Chiave di sessione',
        'cc_here': 'Claude Code su questo computer: {email}',
        'cc_here_checking': 'Controllo del login di Claude Code...',
        'cc_here_none': 'Nessun login di Claude Code su questo computer',
        'cc_here_unknown': 'Claude Code su questo computer: account non ancora identificato',
        'cc_here_unlisted': 'Claude Code su questo computer: un account che non è in questo elenco',
        'cc_here_renews': '(rinnova il login al prossimo comando)',
        'cc_link_failed': 'L’account non è stato aggiunto.',
        'cc_other_account': 'Quel login appartiene a {email}',
        'cc_state_absent': 'Non presente su questo computer',
        'cc_link': 'Collega',
        'cc_unlink': 'Scollega',
        'key_add': 'Aggiungi una chiave',
        'key_remove': 'Rimuovi',
        'key_state_present': 'Salvata',
        'key_state_absent': 'Non impostata',
        'sub_active': 'Attivo',
        'sub_canceled': 'Disdetto',
        'sub_past_due': 'Pagamento in ritardo',
        'dlg_avatar_title': 'Aspetto dell\u2019account',
        'avatar_kind_initials': 'Iniziali',
        'avatar_kind_text': 'Testo',
        'avatar_kind_icon': 'Icona',
        'avatar_text_hint': 'Fino a tre caratteri.',
        'avatar_bg': 'Sfondo',
        'avatar_fg': 'Simbolo',
        'dlg_custom': 'Personalizza\u2026',
        'dlg_account_details': 'Account',
        'dlg_account_unknown': 'Identit\u00e0 non ancora nota',
        'dlg_account_no_method': 'Nessuna credenziale',
        'dlg_account_manage': 'Gestisci',
        'dlg_cc_here': 'Claude Code',
        'dlg_account_exists_title': 'Account gi\u00e0 presente',
        'dlg_update': 'Aggiorna',
        'dlg_login_other_account': 'Claude Code è entrato con un altro account, non con questo. Prima fai entrare Claude Code con questo account, poi riprova.',
        'dlg_account_exists': '\u00c8 lo stesso account di "{name}". Vuoi aggiornarlo invece di aggiungerne un altro?',
        'tip_colors': 'Fissi: ogni barra tiene il suo colore. Per consumo: ogni barra \u00e8 colorata in base al consumo (blu, giallo, rosso).',
        'menu_split': 'Suddivisione settimanale',
        'split_none': 'nessuna',
        'split_parts': '{n} parti',
        'split_intro': 'Dividi la barra settimanale in parti uguali.',
        'split_remove': 'Rimuovi suddivisione',
        'tip_split': 'Divide la barra settimanale in parti uguali.',
        'tip_notifications': 'Notifica di Windows quando il consumo della sessione supera una soglia.',
        'tip_autostart': 'Avvia il widget automaticamente quando accedi a Windows.',
        'tip_taskbar': 'Mostra un pulsante nella taskbar con la barra di avanzamento del consumo.',
        'menu_refresh_interval': 'Intervallo aggiornamento\u2026',
        'dlg_interval_title': 'Intervallo aggiornamento',
        'dlg_interval_key_label': 'Con la chiave di sessione, in secondi (minimo {n}):',
        'dlg_interval_login_label': 'Con il login di Claude Code, in secondi (minimo {n}):',
        'dlg_interval_which': "Ogni account usa l'intervallo del modo in cui viene letto, come indicato qui sotto.",
        'dlg_interval_invalid_key': 'Chiave di sessione: inserisci un numero tra {lo} e {hi}.',
        'dlg_interval_invalid_login': 'Login di Claude Code: inserisci un numero tra {lo} e {hi}.',
        'menu_quit': 'Chiudi',
        'menu_language': 'Lingua',
        'menu_check_updates': 'Controlla aggiornamenti\u2026',
        'update_banner_available': 'Aggiornamento disponibile: v{version}',
        'update_banner_update': 'Aggiorna',
        'update_banner_later': 'Dopo',
        'update_banner_skip': 'Ignora',
        'update_dlg_title': 'Aggiornamento disponibile',
        'update_dlg_subtitle': '\u00c8 disponibile la versione {version}. Attualmente stai usando la {current}.',
        'update_dlg_changelog': 'Cosa cambia',
        'update_dlg_install': 'Installa ora',
        'update_dlg_cancel': 'Annulla',
        'update_dlg_no_changelog': 'Nessuna nota di rilascio disponibile.',
        'update_dlg_downloading': 'Download {percent}%  ({done} / {total})',
        'update_dlg_launching': 'Aggiornamento in corso\u2026',
        'update_dlg_failed': 'Aggiornamento fallito: {error}',
        'update_dlg_open_page': 'Vedi su GitHub',
        'update_check_uptodate': 'Stai gi\u00e0 usando la versione pi\u00f9 recente (v{version}).',
        'update_check_failed': 'Impossibile contattare GitHub. Riprova pi\u00f9 tardi.',
        'update_check_no_asset': 'Nuova versione disponibile ma l\u2019installer non \u00e8 stato trovato nella release.',
        'dlg_renew_title': 'Rinnova sessione',
        'dlg_setup_title': 'Benvenuto',
        'dlg_welcome_hint': 'Collega il widget al tuo account Claude.ai.',
        'dlg_step_guide': 'Dove trovo la chiave di sessione?',
        'dlg_step_paste': 'Incolla la chiave di sessione qui sotto',
        'dlg_open_guide': 'Apri guida nel browser',
        'dlg_paste_empty': 'Incolla la chiave di sessione nel campo sopra.',
        'dlg_invalid_prefix': 'Il valore deve iniziare con sk-ant-',
        'dlg_verifying': 'Verifica in corso\u2026',
        'dlg_error_prefix': 'Errore',
        'dlg_renew_gone': 'Questo account \u00e8 stato rimosso mentre la finestra era aperta: la chiave non \u00e8 stata salvata.',
        'dlg_connect': 'Connetti',
        'dlg_cancel': 'Annulla',
        'key_invalid_or_expired': 'Chiave di sessione non valida o scaduta',
        'net_err_revocation': 'La rete impedisce di verificare la revoca del certificato. Di solito la causa \u00e8 una VPN, un firewall o un antivirus.',
        'net_err_untrusted': 'Il certificato non risulta attendibile. Di solito la causa \u00e8 un proxy o un antivirus che ispeziona il traffico HTTPS.',
        'net_err_unreachable': 'Impossibile raggiungere claude.ai. Controlla la connessione.',
        'net_err_timeout': 'La connessione a claude.ai \u00e8 scaduta.',
        'net_err_reset': 'La connessione a claude.ai \u00e8 stata interrotta. Di solito la causa \u00e8 un antivirus o un proxy sul percorso.',
        'net_err_tls': 'La connessione sicura a claude.ai non \u00e8 riuscita.',
        'net_err_generic': 'La richiesta a claude.ai non \u00e8 riuscita.',
        'menu_selftest': 'Test di connessione\u2026',
        'selftest_title': 'Test di connessione',
        'selftest_hint': 'Verifica come questo PC raggiunge claude.ai. Se una riga fallisce, copia il report in una segnalazione.',
        'selftest_running': 'Verifiche in corso\u2026',
        'selftest_copy': 'Copia report',
        'selftest_copied': 'Report copiato negli appunti.',
        'selftest_close': 'Chiudi',
        'selftest_rerun': 'Ripeti',
        'selftest_summary_ok': 'Tutto funziona: il widget raggiunge claude.ai.',
        'selftest_summary_warn': 'La connessione funziona, ma qualcosa su questo PC potrebbe interferire.',
        'selftest_summary_fail': 'Una verifica non \u00e8 riuscita. La prima riga fallita \u00e8 quella su cui intervenire.',
        'selftest_summary_partial': 'La connessione funziona. Nessun account configurato, quindi l\u2019endpoint di utilizzo non \u00e8 stato verificato.',
        'selftest_dns_failed': 'claude.ai non \u00e8 stato risolto. O questo PC \u00e8 offline, o un DNS che filtra (Pi-hole, resolver aziendale, parental control) intercetta il nome.',
        'selftest_step_curl': 'curl e backend TLS',
        'selftest_step_dns': 'Risoluzione del nome (claude.ai)',
        'selftest_step_tls': 'Handshake TLS',
        'selftest_step_revoke': 'Handshake TLS senza controllo di revoca',
        'selftest_step_proxy': 'Configurazione proxy',
        'selftest_step_curlrc': 'File di configurazione di curl',
        'selftest_step_api': 'API di utilizzo',
        'selftest_curl_missing': 'curl non trovato. \u00c8 incluso in Windows 10 1803 e successivi.',
        'selftest_curl_backend': 'Questo curl non usa l\u2019archivio certificati di Windows, quindi pu\u00f2 rifiutare certificati che Windows considera validi.',
        'selftest_tls_ok': 'Certificato accettato',
        'selftest_revoke_not_needed': 'Non necessario: il controllo del certificato \u00e8 gi\u00e0 riuscito.',
        'selftest_revoke_worked': 'Funziona senza il controllo di revoca: il certificato \u00e8 valido ed \u00e8 la rete a bloccarne la verifica. Il widget salta quel controllo da solo.',
        'selftest_revoke_inconsistent': 'L\u2019handshake \u00e8 riuscito al secondo tentativo, quindi il controllo di revoca non era il problema. Sembra un errore isolato.',
        'selftest_proxy_none': 'Nessun proxy configurato',
        'selftest_proxy_found': 'Proxy configurato',
        'selftest_curlrc_none': 'Nessuno trovato',
        'selftest_curlrc_found': 'Trovato',
        'selftest_api_no_account': 'Nessun account configurato',
        'selftest_api_key_rejected': 'Chiave di sessione rifiutata: rinnovala dalla finestra Account.',
        'selftest_api_bad_body': 'Risposta inattesa da claude.ai',
        'selftest_api_ok': 'Dati di utilizzo ricevuti',
        'dlg_pick_org_title': 'Scegli organizzazione',
        'dlg_pick_org_hint': 'Questo login fa parte di pi\u00f9 organizzazioni Claude, e ognuna \u00e8 un account a s\u00e9. Scegli quella da monitorare; per seguirne anche un\u2019altra, aggiungi di nuovo l\u2019account e sceglila.',
        'dlg_pick_org_use': 'Usa questa',
        'dlg_pick_org_added': 'gi\u00e0 in elenco',
        'reset_title': 'Reset dei limiti',
        'reset_checking': 'Controllo dei reset\u2026',
        'reset_none': 'Nessuno disponibile adesso. Anthropic li concede di tanto in tanto, e compaiono qui.',
        'reset_paused': "C'è un reset concesso, ma per ora è in pausa: non si può ancora usare.",
        'reset_kind_left': 'Disponibili: {left} \u00b7 fino al {when}',
        'reset_use': 'Usa il reset',
        'reset_needs_limit': 'Si pu\u00f2 usare quando raggiungi un limite.',
        'reset_unusable': 'Non si pu\u00f2 usare in questo momento.',
        'reset_available': 'disponibile',
        'reset_session_ready': '\u00c8 disponibile un reset del limite di 5 ore ({n} a settimana).',
        'reset_session_next': 'Il reset del limite di 5 ore torna disponibile dal {when}.',
        'reset_session_use': 'Azzera il limite di 5 ore',
        'reset_confirm_title': 'Usare il reset?',
        'reset_confirm_session': 'L\u2019uso di 5 ore di {name} torna a zero adesso. Il limite settimanale resta.',
        'reset_using': 'Uso il reset\u2026',
        'reset_done': 'Fatto: i limiti sono azzerati.',
        'reset_failed_check': 'Non riesco a controllare i reset: {why}',
        'reset_r_already_used': 'Quel reset era gi\u00e0 stato usato: non \u00e8 cambiato niente.',
        'reset_r_not_limited': 'Non \u00e8 stato usato niente: questo reset funziona solo al limite, e non ci sei.',
        'reset_r_cooldown': 'Non ancora disponibile: riprova pi\u00f9 tardi.',
        'reset_r_ineligible': 'Questo account non pu\u00f2 usare il reset.',
        'reset_r_unavailable': 'Il reset non \u00e8 pi\u00f9 disponibile: non \u00e8 stato usato niente.',
        'reset_r_rate_limited': 'Troppe richieste: riprova fra un minuto.',
        'reset_r_auth': 'La chiave di sessione \u00e8 stata rifiutata: aggiornala e riprova.',
        'reset_r_no_answer': 'Nessuna risposta da claude.ai. Controlla Impostazioni > Utilizzo su claude.ai prima di riprovare.',
        'reset_r_changed': 'Non \u00e8 stato usato niente: nel frattempo l\u2019account \u00e8 cambiato.',
        'reset_kind_session': 'Reset di 5 ore',
        'reset_kind_weekly': 'Reset settimanale',
        'reset_kind_fable': 'Reset di Fable',
        'reset_kind_full': 'Reset completo',
        'reset_lim_five_hour': 'di 5 ore',
        'reset_lim_seven_day': 'settimanale',
        'reset_lim_fable': 'di Fable',
        'reset_lim_opus': 'settimanale di Opus',
        'reset_lim_sonnet': 'settimanale di Sonnet',
        'reset_refills_0': 'Azzera adesso i limiti.',
        'reset_refills_1': 'Azzera adesso il limite {a}.',
        'reset_refills_2': 'Azzera adesso i limiti {a} e {b}.',
        'reset_refills_3': 'Azzera adesso i limiti {a}, {b} e {c}.',
        'reset_gives_back': 'Restituisce anche al limite settimanale quanto ha usato Fable questa settimana.',
        'reset_fable_nothing': "Questa settimana Fable non ha usato niente: per ora non c'è niente da restituire.",
        'reset_early_hint': 'Ti resta ancora il {pct}% del limite {limit}: conviene tenerlo per quando ci sei vicino.',
        'reset_confirm_early': 'Ti resta ancora il {pct}% del limite {limit}.',
        'reset_blocked': 'Non si può usare mentre sei al limite {limit}.',
        'reset_blocked_other': 'Non si può usare mentre sei a un altro limite che non azzera.',
        'reset_cannot_clear': 'Non azzera il limite che hai raggiunto.',
        'reset_done_1': 'Fatto: il limite {a} è azzerato.',
        'reset_done_2': 'Fatto: i limiti {a} e {b} sono azzerati.',
        'reset_done_3': 'Fatto: i limiti {a}, {b} e {c} sono azzerati.',
        'reset_done_gives_back': 'Quanto ha usato Fable è tornato nel limite settimanale.',
        'reset_confirm_grant': '{kind} per {name}. {what} Non si può annullare, e la settimana riparte comunque alla solita ora ({week}).',
        'list_sep': ', ',
        'sentence_sep': ' ',
        'auth_agy': 'Login di Antigravity CLI',
        'auth_cc_dir': 'Login di Claude Code in un’altra cartella',
        'dlg_add_cc_dir_detail': 'Mostra il consumo dell’account con cui Claude Code è autenticato in {folder} (un secondo login, tenuto con CLAUDE_CONFIG_DIR). Niente da incollare: il login viene letto dov’è e non viene mai modificato.',
        'cc_dir_none': 'Nessun login di Claude Code in {folder}.',
        'cc_dir_expired': 'Il login di Claude Code in {folder} è scaduto. Avvia una volta Claude Code con quella cartella: rinnova da sé il proprio login.',
        'cc_dir_same_account': '{folder} è autenticata con lo stesso account del login principale di Claude Code, quindi mostrerebbe due volte lo stesso consumo. Accedi lì con l’altro account (/login), oppure clicca di nuovo per aggiungerla comunque.',
        'acct_cc_dir_ok': 'login valido',
        'acct_cc_dir_expired_chip': 'login scaduto',
        'acct_cc_dir_reads': 'Il widget legge il login di Claude Code tenuto in {folder} e chiede il consumo dell’account autenticato lì. Il login resta quello di Claude Code: da qui non viene mai rinnovato né modificato, quindi è leggibile per alcune ore dopo l’ultimo avvio di Claude Code con quella cartella.',
        'menu_accounts_shown': 'Account da mostrare',
        'menu_active_first': 'Account attivo sempre per primo',
        'tip_active_first': 'A sinistra nelle strisce, in alto nelle altre viste. '
                            'Gli altri account tengono l\u2019ordine scelto qui.',
        'menu_cat_show': 'Cosa mostrare',
        'agy_account_name': 'Antigravity',
        'agy_weekly': 'Settimanale (7gg)',
        'agy_window': 'Limite ({window})',
        'agy_scoped': '{model} ({window})',
        'agy_other': 'Altri limiti',
        'dlg_add_agy_detail': 'Mostra la quota Google dell\u2019account con cui Antigravity CLI \u00e8 autenticato su questo computer. Niente da incollare: si chiede alla CLI stessa.',
        'agy_state_absent': 'Non trovato su questo computer. Esegui `agy` una volta e accedi.',
        'agy_linking': 'Chiedo ad Antigravity CLI la quota del suo account.',
        'agy_already_added': 'Questo account \u00e8 gi\u00e0 nella lista: "{name}".',
        'acct_agy_here': 'in uso qui',
        'acct_agy_reads': 'Il widget chiede ad Antigravity CLI su questo computer la quota di questo account (`agy usage`). Il login resta quello della CLI e da qui non viene mai modificato.',
        'acct_agy_elsewhere': 'Antigravity CLI su questo computer \u00e8 autenticato come {email}, non con questo account.',
        'acct_agy_elsewhere_chip': 'altro account',
        'acct_agy_none': 'Nessun login di Antigravity CLI su questo computer. Esegui `agy` e accedi.',
        'acct_agy_none_chip': 'non trovato',
        'agy_no_login': 'Login di Antigravity CLI non trovato. Esegui `agy` una volta e accedi.',
        'agy_login_unreadable': 'Il login di Antigravity CLI su questo computer non si riesce a leggere. Esegui `agy` e accedi di nuovo.',
        'agy_other_account': 'Antigravity CLI adesso \u00e8 autenticato come {email}. Per leggere questo account, accedi di nuovo ad `agy` con questo account.',
        'agy_no_cli': 'Antigravity CLI non \u00e8 stato trovato su questo computer. Installalo, poi esegui `agy` una volta e accedi.',
        'agy_cli_failed': 'Antigravity CLI non ha potuto dare la quota: {why}',
        'agy_cli_timeout': 'Antigravity CLI non ha risposto in tempo. Verr\u00e0 interrogato di nuovo al prossimo aggiornamento.',
        'agy_add_timeout': 'Antigravity CLI non ha risposto in tempo: forse si sta aggiornando. Riprova tra un minuto.',
        'agy_bad_answer': 'Antigravity CLI ha risposto in una forma che il widget non conosce. Aggiorna la CLI (`agy update`) e il widget.',
        'agy_no_limit': 'Nessun altro limite',
        'others_switch_tip': 'Clicca per mettere questo account sulle barre principali',
        'others_switch_tip_rings': 'Clicca per mostrare per primo questo account',
        'reset_in': 'tra {}',
        'reading_note': 'Sincronizzazione in corso\u2026',
        'others_switch_tip_active': 'Clicca per rendere attivo questo account',
        'agy_no_quota': 'Antigravity CLI ha risposto, ma senza una quota da mostrare per questo account.',
        'selftest_api_agy': 'Quota di Antigravity ricevuta',
    },
    'ja': {
        'current_session': '\u73fe\u5728\u306e\u30bb\u30c3\u30b7\u30e7\u30f3',
        'all_models': '\u5168\u30e2\u30c7\u30eb (7\u65e5)',
        'model_scoped': '{model}\u306e\u307f (7\u65e5)',
        'not_available': '\u5229\u7528\u4e0d\u53ef',
        'not_used': '\u672a\u4f7f\u7528',
        'soon': '\u307e\u3082\u306a\u304f',
        'reset_prefix': '\u30ea\u30bb\u30c3\u30c8',
        'tip_resize': '\u30c9\u30e9\u30c3\u30b0\u3067\u30b5\u30a4\u30ba\u5909\u66f4\n\u30c0\u30d6\u30eb\u30af\u30ea\u30c3\u30af\u3067\u8868\u793a\u30e2\u30fc\u30c9\u5207\u66ff',
        'tip_expand': '\u30af\u30ea\u30c3\u30af\u3067\u5168\u30d0\u30fc\u3092\u8868\u793a',
        'tip_collapse': '\u30af\u30ea\u30c3\u30af\u3067\u5143\u306e\u8868\u793a\u306b\u623b\u3059',
        'tip_expand_rings': '\u30af\u30ea\u30c3\u30af\u3067\u5168\u30ea\u30f3\u30b0\u3092\u8868\u793a',
        'tip_rings_mode': '\u30af\u30ea\u30c3\u30af\u3067\u8868\u793a\u30e2\u30fc\u30c9\u5207\u66ff',
        'days': ['\u6708', '\u706b', '\u6c34', '\u6728', '\u91d1', '\u571f', '\u65e5'],
        # Latin unit markers rather than the kanji forms: those are full-width
        # and push the reset label past the end of the bar, where it clips.
        'unit_d': 'd', 'unit_h': 'h', 'unit_min': 'm',
        'setup_required': 'Claude.ai \u306b\u63a5\u7d9a\u3059\u308b\u306b\u306f\u30bb\u30c3\u30b7\u30e7\u30f3\u30ad\u30fc\u304c\u5fc5\u8981\u3067\u3059\u3002',
        'session_expired': '\u30bb\u30c3\u30b7\u30e7\u30f3\u6709\u52b9\u671f\u5207\u308c\u3002\u30bb\u30c3\u30b7\u30e7\u30f3\u30ad\u30fc\u3092\u66f4\u65b0\u3057\u3066\u304f\u3060\u3055\u3044\u3002',
        'error': '\u30a8\u30e9\u30fc',
        'empty_response': '\u5fdc\u7b54\u304c\u7a7a\u3067\u3059',
        'plan_inactive': '\u3053\u306e\u30a2\u30ab\u30a6\u30f3\u30c8\u306b\u306f\u6709\u52b9\u306a\u30b5\u30d6\u30b9\u30af\u30ea\u30d7\u30b7\u30e7\u30f3\u304c\u306a\u3044\u305f\u3081\u3001\u4e0a\u9650\u306f\u8868\u793a\u3055\u308c\u307e\u305b\u3093\u3002',
        'no_org': '\u7d44\u7e54\u304c\u898b\u3064\u304b\u308a\u307e\u305b\u3093',
        'session_expired_short': '\u30bb\u30c3\u30b7\u30e7\u30f3\u6709\u52b9\u671f\u5207\u308c',
        'action_setup_now': '\u4eca\u3059\u3050\u8a2d\u5b9a',
        'action_renew_now': '\u30bb\u30c3\u30b7\u30e7\u30f3\u66f4\u65b0',
        'toast_title': 'Claude Usage',
        'toast_line_pct': '\u30bb\u30c3\u30b7\u30e7\u30f3: {now}\u306b{pct}%\u306b\u9054\u3057\u307e\u3057\u305f',
        'toast_line_reset': '\u30ea\u30bb\u30c3\u30c8 {reset} (\u3042\u3068 {countdown})',
        'toast_line_no_reset': '\u30bb\u30c3\u30b7\u30e7\u30f3\u4e0a\u9650\u306b\u5230\u9054',
        'menu_refresh': '\u66f4\u65b0',
        'menu_cat_display': '外観',
        'menu_cat_data': '更新と通知',
        'menu_cat_general': '\u4e00\u822c',
        'menu_mode_normal': '\u901a\u5e38\u30e2\u30fc\u30c9',
        'menu_mode_essential': '\u30b7\u30f3\u30d7\u30eb\u30e2\u30fc\u30c9',
        'menu_layout_rings': 'リング表示',
        'menu_layout_bars': 'バー表示',
        'menu_open_config': 'config.json\u3092\u958b\u304f',
        'menu_open_claude': 'Claude Usage\u306b\u79fb\u52d5',
        'menu_accounts': '\u30a2\u30ab\u30a6\u30f3\u30c8\u2026',
        'dlg_accounts_title': '\u30a2\u30ab\u30a6\u30f3\u30c8',
        'dlg_add_account': '\u30a2\u30ab\u30a6\u30f3\u30c8\u3092\u8ffd\u52a0',
        'dlg_bar_color': '\u30d0\u30fc\u306e\u8272',
        'dlg_presets': '\u30d7\u30ea\u30bb\u30c3\u30c8',
        'dlg_account_name': '\u30a2\u30ab\u30a6\u30f3\u30c8\u540d',
        'dlg_rename': '\u540d\u524d\u3092\u5909\u66f4',
        'dlg_remove': '\u524a\u9664',
        'dlg_remove_confirm': '\u3053\u306e\u30a2\u30ab\u30a6\u30f3\u30c8\u3092\u524a\u9664\u3057\u307e\u3059\u304b\uff1f\u4ed6\u306e\u30a2\u30ab\u30a6\u30f3\u30c8\u306f\u6b8b\u308a\u307e\u3059\u3002',
        'dlg_update_key': '\u30bb\u30c3\u30b7\u30e7\u30f3\u30ad\u30fc\u3092\u66f4\u65b0',
        'dlg_no_accounts': '\u30a2\u30ab\u30a6\u30f3\u30c8\u304c\u3042\u308a\u307e\u305b\u3093\u3002',
        'dlg_active': '\u4f7f\u7528\u4e2d',
        'dlg_save': '\u4fdd\u5b58',
        'acct_source': 'データ元',
        'acct_cc_here': 'このPCで使用中',
        'acct_cc_saved': '保存済み',
        'acct_cc_dead': '再サインインが必要',
        'acct_cc_none': '未保存',
        'acct_cc_reads': 'ウィジェットはこのログインでこのアカウントを読み取ります。',
        'acct_cc_in_use': 'このコンピューターの Claude Code はこのアカウントでサインインしています。',
        'acct_cc_elsewhere': 'Claude Code は現在、別のアカウントでサインインしています。',
        'acct_cc_unknown': 'Claude Code がどのアカウントでサインインしているか、まだ確認できていません。',
        'acct_cc_no_login': 'このPCの Claude Code は今ログインしていません。切り替えるとこのログインが使われます。',
        'acct_cc_how': '切り替えられるようにするには、このアカウントで Claude Code に一度サインインしてください。ログインはウィジェットが自動で保存します。',
        'acct_cc_how_manual': '切り替えられるようにするには、このアカウントで Claude Code に一度サインインしてから、このページを開き直して「このログインを保存」を押してください。',
        'acct_cc_dead_how': 'このアカウントで Claude Code にサインインしてください。保存済みのログインはウィジェットが自動で更新します。',
        'acct_switch_here': 'このアカウントに切り替え',
        'acct_save_login': 'このログインを保存',
        'acct_key_why': '設定した間隔でこのアカウントを更新でき、Claude Code が別のアカウントでサインインしている間も読み取れます。',
        'acct_advanced': '詳細設定',
        'acct_read_with': 'データの取得方法',
        'key_expired_via_login': 'セッションキーの期限が切れています。更新するまで、数値は Claude Code のログインから最短2分ごとに取得します。',
        'key_failing_via_login': 'セッションキーが応答しません。数値は Claude Code のログインから最短2分ごとに取得します。',
        'key_expired_alone': 'セッションキーの期限が切れています。数値の取得を続けるには更新してください。',
        'key_failing_alone': 'セッションキーが応答しません。',
        'acct_key_freq': 'この方法では、セッションキー用の間隔（最短10秒）で更新します。claude.ai 側の制限はありません。',
        'acct_cc_freq': 'この方法では、ログイン用の間隔（最短2分）で更新します：Anthropic のサーバーによる制限で、Claude Code と共有されています。',
        'acct_pref_hint': '自動：セッションキーがあればそれを、なければ Claude Code のログインを使います。',
        'key_state_expired': '期限切れ',
        'key_state_failing': '応答なし',
        'dlg_interval_accounts': '各アカウントの更新:',
        'dlg_interval_row_key': '{name}：{every}ごと（セッションキー）',
        'dlg_interval_row_cc': '{name}：{every}ごと（Claude Code ログイン）',
        'dlg_interval_row_none': '{name}：まだ取得方法がありません',
        'dlg_interval_row_agy': '{name}：{every}ごと（Antigravity CLI）',
        'dlg_interval_add_key': 'セッションキーを追加',
        'every_s': '{n}秒',
        'every_min': '{n}分',
        'every_min_s': '{m}分{s}秒',
        'acct_saved_login': '保存済みログインの有効期限: {when}',
        'acct_saved_copy': '{when} に保存',
        'acct_refresh_copy': '保存済みのログインを更新',
        'menu_open_repo': 'GitHub\u30ea\u30dd\u30b8\u30c8\u30ea\u3092\u958b\u304f',
        'menu_notifications_on': '\u901a\u77e5: \u30aa\u30f3',
        'menu_notifications_off': '\u901a\u77e5: \u30aa\u30d5',
        'menu_autostart_on': 'Windows\u8d77\u52d5\u6642\u306b\u958b\u59cb: \u30aa\u30f3',
        'menu_autostart_off': 'Windows\u8d77\u52d5\u6642\u306b\u958b\u59cb: \u30aa\u30d5',
        'menu_taskbar_on': '\u30bf\u30b9\u30af\u30d0\u30fc\u30a2\u30a4\u30b3\u30f3: \u8868\u793a',
        'menu_taskbar_off': '\u30bf\u30b9\u30af\u30d0\u30fc\u30a2\u30a4\u30b3\u30f3: \u975e\u8868\u793a',
        'menu_countdown': '\u30ab\u30a6\u30f3\u30c8\u30c0\u30a6\u30f3',
        'countdown_full': '\u6570\u5024',
        'countdown_dot': '\u30c9\u30c3\u30c8',
        'menu_essential_bars': '\u8868\u793a\u3059\u308b\u30d0\u30fc',
        'menu_sync_on': '\u30d0\u30fc\u5185\u306e\u540c\u671f\u6642\u523b: \u30aa\u30f3',
        'menu_colors_fixed': '\u30d0\u30fc\u8272: \u56fa\u5b9a',
        'menu_colors_dynamic': '\u30d0\u30fc\u8272: \u6d88\u8cbb\u91cf',
        'menu_sync_off': '\u30d0\u30fc\u5185\u306e\u540c\u671f\u6642\u523b: \u30aa\u30d5',
        'tip_countdown_dot': '\u6b21\u306e\u66f4\u65b0\u304c\u8fd1\u3065\u304f\u3068\u70b9\u6ec5\u3059\u308b\u30c9\u30c3\u30c8\u3067\u77e5\u3089\u305b\u307e\u3059\u3002',
        'tip_countdown_full': '\u5236\u9650\u306e\u30ea\u30bb\u30c3\u30c8\u307e\u3067\u306e\u6b63\u78ba\u306a\u6b8b\u308a\u6642\u9593\u3092\u8868\u793a\u3057\u307e\u3059\u3002',
        'tip_sync': '\u5404\u30d0\u30fc\u306e\u6a2a\u306b\u6700\u5f8c\u306e\u66f4\u65b0\u6642\u523b\u3092\u8868\u793a\u3057\u307e\u3059\u3002',
        'menu_theme': '\u30c6\u30fc\u30de',
        'theme_dark': '\u30c0\u30fc\u30af',
        'theme_light': '\u30e9\u30a4\u30c8',
        'menu_reset_label': '\u30d0\u30fc\u306e\u4e0b\u306e\u8868\u793a',
        'menu_reset_time_on': '\u30ea\u30bb\u30c3\u30c8\u6642\u523b: \u30aa\u30f3',
        'menu_reset_time_off': '\u30ea\u30bb\u30c3\u30c8\u6642\u523b: \u30aa\u30d5',
        'menu_reset_left_on': '\u6b8b\u308a\u6642\u9593: \u30aa\u30f3',
        'menu_reset_left_off': '\u6b8b\u308a\u6642\u9593: \u30aa\u30d5',
        'tip_reset_time': '\u5404\u5236\u9650\u304c\u30ea\u30bb\u30c3\u30c8\u3055\u308c\u308b\u6642\u523b\u3092\u8868\u793a\u3057\u307e\u3059\u3002',
        'tip_reset_left': '\u30ea\u30bb\u30c3\u30c8\u307e\u3067\u306e\u6b8b\u308a\u6642\u9593\u3092\u8868\u793a\u3057\u307e\u3059\u3002\n\u4e21\u65b9\u30aa\u30d5\u3067\u6700\u3082\u7d30\u304f\u306a\u308a\u307e\u3059\u3002\u30d0\u30fc\u306b\u30ab\u30fc\u30bd\u30eb\u3092\u5408\u308f\u305b\u308b\u3068\u8aad\u3081\u307e\u3059\u3002',
        'dlg_add_how': '\u3069\u306e\u65b9\u6cd5\u3067\u63a5\u7d9a\u3057\u307e\u3059\u304b\uff1f',
        'dlg_add_cc_detail': '\u3053\u306ePC\u306b\u3042\u308bClaude Code\u306e\u30ed\u30b0\u30a4\u30f3\u3092\u4f7f\u3044\u307e\u3059\u3002\u8cbc\u308a\u4ed8\u3051\u306f\u4e0d\u8981\u3067\u3001\u81ea\u52d5\u7684\u306b\u66f4\u65b0\u3055\u308c\u307e\u3059\u3002',
        'dlg_add_key_detail': '\u30d6\u30e9\u30a6\u30b6\u304b\u3089\u53d6\u5f97\u3057\u305f\u30bb\u30c3\u30b7\u30e7\u30f3\u30ad\u30fc\u3092\u8cbc\u308a\u4ed8\u3051\u307e\u3059\u3002\u6709\u52b9\u671f\u9593\u306f\u7d041\u304b\u6708\u3067\u3059\u3002',
        'info_plan': '\u30d7\u30e9\u30f3',
        'info_org': '\u7d44\u7e54',
        'info_extra': '\u8ffd\u52a0\u30af\u30ec\u30b8\u30c3\u30c8',
        'info_on': '\u30aa\u30f3',
        'info_off': '\u30aa\u30d5',
        'info_session_reset': '\u30bb\u30c3\u30b7\u30e7\u30f3\u306e\u30ea\u30bb\u30c3\u30c8',
        'info_week_reset': '\u9031\u306e\u30ea\u30bb\u30c3\u30c8',
        'pref_auto': '\u81ea\u52d5',
        'dlg_remove_account': '\u30a2\u30ab\u30a6\u30f3\u30c8\u3092\u524a\u9664',
        'dlg_last_credential_title': '\u6700\u5f8c\u306e\u8a8d\u8a3c\u60c5\u5831',
        'dlg_last_credential': '\u3053\u306e\u30a2\u30ab\u30a6\u30f3\u30c8\u3092\u53d6\u5f97\u3059\u308b\u552f\u4e00\u306e\u65b9\u6cd5\u3067\u3059\u3002\u524a\u9664\u3057\u3066\u3082\u30a2\u30ab\u30a6\u30f3\u30c8\u3068\u60c5\u5831\u306f\u6b8b\u308a\u3001\u5f8c\u3067\u8a8d\u8a3c\u60c5\u5831\u3092\u8ffd\u52a0\u3067\u304d\u307e\u3059\u3002',
        'cc_account_name': 'Claude Code',
        'cc_token_expired': 'Claude Code \u306e\u30ed\u30b0\u30a4\u30f3\u306e\u6709\u52b9\u671f\u9650\u304c\u5207\u308c\u307e\u3057\u305f\u3002`claude` \u3092\u4e00\u5ea6\u5b9f\u884c\u3057\u3066\u66f4\u65b0\u3057\u3066\u304f\u3060\u3055\u3044\u3002',
        'cc_no_creds': 'Claude Code \u306e\u30ed\u30b0\u30a4\u30f3\u304c\u898b\u3064\u304b\u308a\u307e\u305b\u3093\u3002`claude` \u3092\u4e00\u5ea6\u5b9f\u884c\u3057\u3066\u30b5\u30a4\u30f3\u30a4\u30f3\u3057\u3066\u304f\u3060\u3055\u3044\u3002',
        'cc_no_org': 'このアカウントの Claude Code ログインには、所属する組織の情報がありません。アカウント画面から連携し直してください。',
        'plan_inactive_next': 'claude.ai で更新するか、このアカウントを削除してください。',
        'plan_inactive_add': 'claude.ai で更新してから、もう一度アカウントを追加してください。',
        'no_plan_short': 'プランなし',
        'cc_elsewhere_switch': 'Claude Code は現在 {email} でサインインしています。このアカウントを表示するには、Claude Code をこのアカウントに戻す (アカウント › 切り替え) か、セッションキーを追加してください。',
        'cc_elsewhere_signin': 'Claude Code は現在 {email} でサインインしています。このアカウントを表示するには、このアカウントで Claude Code にもう一度サインインするか、セッションキーを追加してください。',
        'cc_rate_limited': 'Claude \u304b\u3089\u901f\u5ea6\u3092\u843d\u3068\u3059\u3088\u3046\u6c42\u3081\u3089\u308c\u307e\u3057\u305f\u3002\u6570\u5206\u5f8c\u306b\u3082\u3046\u4e00\u5ea6\u304a\u8a66\u3057\u304f\u3060\u3055\u3044\u3002',
        'cc_rate_limited_until': 'Claude \u304b\u3089\u901f\u5ea6\u3092\u843d\u3068\u3059\u3088\u3046\u6c42\u3081\u3089\u308c\u307e\u3057\u305f\u3002{when} \u306b\u518d\u8a66\u884c\u3057\u307e\u3059\u3002',
        'cc_use_login': 'Claude Code \u306e\u30ed\u30b0\u30a4\u30f3\u3092\u4f7f\u3046',
        'cc_linking': '\u3053\u306e\u30b3\u30f3\u30d4\u30e5\u30fc\u30bf\u30fc\u306e Claude Code \u30ed\u30b0\u30a4\u30f3\u3092\u63a5\u7d9a\u3057\u3066\u3044\u307e\u3059\u3002',
        'dlg_retry': '\u518d\u8a66\u884c',
        'dlg_use_key_instead': '\u30bb\u30c3\u30b7\u30e7\u30f3\u30ad\u30fc\u3092\u4f7f\u3046',
        'auth_claude_code': 'Claude Code \u30ed\u30b0\u30a4\u30f3',
        'auth_key': '\u30bb\u30c3\u30b7\u30e7\u30f3\u30ad\u30fc',
        'cc_here': '\u3053\u306ePC\u306eClaude Code: {email}',
        'cc_here_checking': 'Claude Code\u306e\u30ed\u30b0\u30a4\u30f3\u3092\u78ba\u8a8d\u3057\u3066\u3044\u307e\u3059...',
        'cc_here_none': '\u3053\u306ePC\u306bClaude Code\u306e\u30ed\u30b0\u30a4\u30f3\u306f\u3042\u308a\u307e\u305b\u3093',
        'cc_here_unknown': 'このPCのClaude Code: アカウントはまだ特定できていません',
        'cc_here_unlisted': 'このPCのClaude Code: この一覧にないアカウント',
        'cc_here_renews': '(次のコマンドでログインを自動更新します)',
        'cc_link_failed': 'アカウントは追加されていません。',
        'cc_other_account': '\u305d\u306e\u30ed\u30b0\u30a4\u30f3\u306f {email} \u306e\u3082\u306e\u3067\u3059',
        'cc_state_absent': '\u3053\u306ePC\u306b\u306f\u3042\u308a\u307e\u305b\u3093',
        'cc_link': '\u9023\u643a',
        'cc_unlink': '\u89e3\u9664',
        'key_add': '\u30ad\u30fc\u3092\u8ffd\u52a0',
        'key_remove': '\u524a\u9664',
        'key_state_present': '\u4fdd\u5b58\u6e08\u307f',
        'key_state_absent': '\u672a\u8a2d\u5b9a',
        'sub_active': '\u6709\u52b9',
        'sub_canceled': '\u89e3\u7d04\u6e08\u307f',
        'sub_past_due': '\u652f\u6255\u3044\u672a\u5b8c\u4e86',
        'dlg_avatar_title': '\u30a2\u30ab\u30a6\u30f3\u30c8\u306e\u8868\u793a',
        'avatar_kind_initials': '\u982d\u6587\u5b57',
        'avatar_kind_text': '\u30c6\u30ad\u30b9\u30c8',
        'avatar_kind_icon': '\u30a2\u30a4\u30b3\u30f3',
        'avatar_text_hint': '3\u6587\u5b57\u307e\u3067\u3067\u3059\u3002',
        'avatar_bg': '\u80cc\u666f',
        'avatar_fg': '\u8a18\u53f7',
        'dlg_custom': '\u30ab\u30b9\u30bf\u30e0\u2026',
        'dlg_account_details': '\u30a2\u30ab\u30a6\u30f3\u30c8',
        'dlg_account_unknown': '\u60c5\u5831\u306f\u672a\u53d6\u5f97\u3067\u3059',
        'dlg_account_no_method': '\u8a8d\u8a3c\u60c5\u5831\u306a\u3057',
        'dlg_account_manage': '\u7ba1\u7406',
        'dlg_cc_here': 'Claude Code',
        'dlg_account_exists_title': '\u65e2\u306b\u8ffd\u52a0\u6e08\u307f',
        'dlg_update': '\u66f4\u65b0',
        'dlg_login_other_account': 'Claude Code はこのアカウントではなく、別のアカウントでサインインしています。先にこのアカウントで Claude Code にサインインしてから、もう一度お試しください。',
        'dlg_account_exists': '\u300c{name}\u300d\u3068\u540c\u3058\u30a2\u30ab\u30a6\u30f3\u30c8\u3067\u3059\u3002\u65b0\u3057\u304f\u8ffd\u52a0\u305b\u305a\u306b\u66f4\u65b0\u3057\u307e\u3059\u304b\uff1f',
        'tip_colors': '\u56fa\u5b9a: \u5404\u30d0\u30fc\u304c\u72ec\u81ea\u306e\u8272\u3092\u4fdd\u3061\u307e\u3059\u3002\u6d88\u8cbb\u91cf: \u3059\u3079\u3066\u306e\u30d0\u30fc\u304c\u6d88\u8cbb\u91cf\u306b\u5fdc\u3058\u3066\u8272\u5206\u3051\u3055\u308c\u307e\u3059 (\u9752\u3001\u9ec4\u3001\u8d64)\u3002',
        'menu_split': '\u9031\u9593\u30d0\u30fc\u306e\u5206\u5272',
        'split_none': '\u306a\u3057',
        'split_parts': '{n} \u5206\u5272',
        'split_intro': '\u9031\u9593\u30d0\u30fc\u3092\u7b49\u5206\u3057\u307e\u3059\u3002',
        'split_remove': '\u5206\u5272\u3092\u89e3\u9664',
        'tip_split': '\u9031\u9593\u30d0\u30fc\u3092\u7b49\u5206\u3057\u307e\u3059\u3002',
        'tip_notifications': '\u30bb\u30c3\u30b7\u30e7\u30f3\u4f7f\u7528\u91cf\u304c\u3057\u304d\u3044\u5024\u3092\u8d85\u3048\u308b\u3068Windows\u901a\u77e5\u3092\u8868\u793a\u3057\u307e\u3059\u3002',
        'tip_autostart': 'Windows\u306b\u30b5\u30a4\u30f3\u30a4\u30f3\u3059\u308b\u3068\u81ea\u52d5\u7684\u306b\u30a6\u30a3\u30b8\u30a7\u30c3\u30c8\u3092\u8d77\u52d5\u3057\u307e\u3059\u3002',
        'tip_taskbar': '\u30bf\u30b9\u30af\u30d0\u30fc\u306b\u4f7f\u7528\u72b6\u6cc1\u3092\u91cd\u306d\u305f\u30dc\u30bf\u30f3\u3092\u8868\u793a\u3057\u307e\u3059\u3002',
        'menu_refresh_interval': '\u66f4\u65b0\u9593\u9694\u2026',
        'dlg_interval_title': '\u66f4\u65b0\u9593\u9694',
        'dlg_interval_key_label': 'セッションキー使用時の間隔（秒、最低{n}）:',
        'dlg_interval_login_label': 'Claude Code ログイン使用時の間隔（秒、最低{n}）:',
        'dlg_interval_which': '各アカウントは、読み取り方法に応じた間隔で更新されます（下の一覧のとおり）。',
        'dlg_interval_invalid_key': 'セッションキー：{lo}から{hi}の数値を入力してください。',
        'dlg_interval_invalid_login': 'Claude Code ログイン：{lo}から{hi}の数値を入力してください。',
        'menu_quit': '\u7d42\u4e86',
        'menu_language': '\u8a00\u8a9e',
        'menu_check_updates': '\u66f4\u65b0\u3092\u78ba\u8a8d\u2026',
        'update_banner_available': '\u65b0\u3057\u3044\u30d0\u30fc\u30b8\u30e7\u30f3: v{version}',
        'update_banner_update': '\u66f4\u65b0',
        'update_banner_later': '\u3042\u3068\u3067',
        'update_banner_skip': '\u30b9\u30ad\u30c3\u30d7',
        'update_dlg_title': '\u65b0\u3057\u3044\u30d0\u30fc\u30b8\u30e7\u30f3\u304c\u3042\u308a\u307e\u3059',
        'update_dlg_subtitle': '\u30d0\u30fc\u30b8\u30e7\u30f3 {version} \u304c\u5229\u7528\u53ef\u80fd\u3067\u3059\u3002\u73fe\u5728\u306e\u30d0\u30fc\u30b8\u30e7\u30f3: {current}',
        'update_dlg_changelog': '\u5909\u66f4\u70b9',
        'update_dlg_install': '\u4eca\u3059\u3050\u66f4\u65b0',
        'update_dlg_cancel': '\u30ad\u30e3\u30f3\u30bb\u30eb',
        'update_dlg_no_changelog': '\u30ea\u30ea\u30fc\u30b9\u30ce\u30fc\u30c8\u306f\u3042\u308a\u307e\u305b\u3093\u3002',
        'update_dlg_downloading': '\u30c0\u30a6\u30f3\u30ed\u30fc\u30c9\u4e2d {percent}%  ({done} / {total})',
        'update_dlg_launching': '\u66f4\u65b0\u4e2d\u2026',
        'update_dlg_failed': '\u66f4\u65b0\u306b\u5931\u6557\u3057\u307e\u3057\u305f: {error}',
        'update_dlg_open_page': 'GitHub \u3067\u8868\u793a',
        'update_check_uptodate': '\u3059\u3067\u306b\u6700\u65b0\u30d0\u30fc\u30b8\u30e7\u30f3\u3067\u3059\uff08v{version}\uff09\u3002',
        'update_check_failed': 'GitHub \u306b\u63a5\u7d9a\u3067\u304d\u307e\u305b\u3093\u3002\u5f8c\u3067\u518d\u8a66\u884c\u3057\u3066\u304f\u3060\u3055\u3044\u3002',
        'update_check_no_asset': '\u65b0\u3057\u3044\u30d0\u30fc\u30b8\u30e7\u30f3\u306f\u3042\u308a\u307e\u3059\u304c\u3001\u30ea\u30ea\u30fc\u30b9\u306b\u30a4\u30f3\u30b9\u30c8\u30fc\u30e9\u30fc\u304c\u542b\u307e\u308c\u3066\u3044\u307e\u305b\u3093\u3002',
        'dlg_renew_title': '\u30bb\u30c3\u30b7\u30e7\u30f3\u66f4\u65b0',
        'dlg_setup_title': '\u3088\u3046\u3053\u305d',
        'dlg_welcome_hint': 'Claude.ai \u30a2\u30ab\u30a6\u30f3\u30c8\u3068\u30a6\u30a3\u30b8\u30a7\u30c3\u30c8\u3092\u63a5\u7d9a\u3057\u307e\u3059\u3002',
        'dlg_step_guide': '\u30bb\u30c3\u30b7\u30e7\u30f3\u30ad\u30fc\u306e\u53d6\u5f97\u65b9\u6cd5',
        'dlg_step_paste': '\u30bb\u30c3\u30b7\u30e7\u30f3\u30ad\u30fc\u3092\u4e0b\u306b\u8cbc\u308a\u4ed8\u3051\u307e\u3059',
        'dlg_open_guide': '\u30d6\u30e9\u30a6\u30b6\u3067\u30ac\u30a4\u30c9\u3092\u958b\u304f',
        'dlg_paste_empty': '\u4e0a\u306e\u30d5\u30a3\u30fc\u30eb\u30c9\u306b\u30bb\u30c3\u30b7\u30e7\u30f3\u30ad\u30fc\u3092\u8cbc\u308a\u4ed8\u3051\u3066\u304f\u3060\u3055\u3044\u3002',
        'dlg_invalid_prefix': '\u5024\u306f sk-ant- \u3067\u59cb\u307e\u308b\u5fc5\u8981\u304c\u3042\u308a\u307e\u3059',
        'dlg_verifying': '\u78ba\u8a8d\u4e2d\u2026',
        'dlg_error_prefix': '\u30a8\u30e9\u30fc',
        'dlg_renew_gone': '\u3053\u306e\u30a6\u30a3\u30f3\u30c9\u30a6\u3092\u958b\u3044\u3066\u3044\u308b\u9593\u306b\u30a2\u30ab\u30a6\u30f3\u30c8\u304c\u524a\u9664\u3055\u308c\u305f\u305f\u3081\u3001\u30ad\u30fc\u306f\u4fdd\u5b58\u3055\u308c\u3066\u3044\u307e\u305b\u3093\u3002',
        'dlg_connect': '\u63a5\u7d9a',
        'dlg_cancel': '\u30ad\u30e3\u30f3\u30bb\u30eb',
        'key_invalid_or_expired': '\u30bb\u30c3\u30b7\u30e7\u30f3\u30ad\u30fc\u304c\u7121\u52b9\u307e\u305f\u306f\u671f\u9650\u5207\u308c\u3067\u3059',
        'net_err_revocation': '\u30cd\u30c3\u30c8\u30ef\u30fc\u30af\u304c\u8a3c\u660e\u66f8\u306e\u5931\u52b9\u78ba\u8a8d\u3092\u30d6\u30ed\u30c3\u30af\u3057\u3066\u3044\u307e\u3059\u3002VPN\u30fb\u30d5\u30a1\u30a4\u30a2\u30a6\u30a9\u30fc\u30eb\u30fb\u30bb\u30ad\u30e5\u30ea\u30c6\u30a3\u30bd\u30d5\u30c8\u304c\u539f\u56e0\u306e\u5834\u5408\u304c\u3042\u308a\u307e\u3059\u3002',
        'net_err_untrusted': '\u8a3c\u660e\u66f8\u3092\u4fe1\u983c\u3067\u304d\u307e\u305b\u3093\u3002HTTPS\u901a\u4fe1\u3092\u691c\u67fb\u3059\u308b\u30d7\u30ed\u30ad\u30b7\u3084\u30a6\u30a4\u30eb\u30b9\u5bfe\u7b56\u30bd\u30d5\u30c8\u304c\u539f\u56e0\u306e\u5834\u5408\u304c\u3042\u308a\u307e\u3059\u3002',
        'net_err_unreachable': 'claude.ai \u306b\u63a5\u7d9a\u3067\u304d\u307e\u305b\u3093\u3002\u30a4\u30f3\u30bf\u30fc\u30cd\u30c3\u30c8\u63a5\u7d9a\u3092\u78ba\u8a8d\u3057\u3066\u304f\u3060\u3055\u3044\u3002',
        'net_err_timeout': 'claude.ai \u3078\u306e\u63a5\u7d9a\u304c\u30bf\u30a4\u30e0\u30a2\u30a6\u30c8\u3057\u307e\u3057\u305f\u3002',
        'net_err_reset': 'claude.ai \u3078\u306e\u63a5\u7d9a\u304c\u5207\u65ad\u3055\u308c\u307e\u3057\u305f\u3002\u30bb\u30ad\u30e5\u30ea\u30c6\u30a3\u30bd\u30d5\u30c8\u3084\u7d4c\u8def\u4e0a\u306e\u30d7\u30ed\u30ad\u30b7\u304c\u539f\u56e0\u306e\u5834\u5408\u304c\u3042\u308a\u307e\u3059\u3002',
        'net_err_tls': 'claude.ai \u3078\u306e\u5b89\u5168\u306a\u63a5\u7d9a\u306b\u5931\u6557\u3057\u307e\u3057\u305f\u3002',
        'net_err_generic': 'claude.ai \u3078\u306e\u30ea\u30af\u30a8\u30b9\u30c8\u306b\u5931\u6557\u3057\u307e\u3057\u305f\u3002',
        'menu_selftest': '\u63a5\u7d9a\u30c6\u30b9\u30c8\u2026',
        'selftest_title': '\u63a5\u7d9a\u30c6\u30b9\u30c8',
        'selftest_hint': '\u3053\u306ePC\u304cclaude.ai\u306b\u63a5\u7d9a\u3067\u304d\u308b\u304b\u3092\u78ba\u8a8d\u3057\u307e\u3059\u3002\u5931\u6557\u3057\u305f\u9805\u76ee\u304c\u3042\u308c\u3070\u3001\u30ec\u30dd\u30fc\u30c8\u3092\u30b3\u30d4\u30fc\u3057\u3066\u5831\u544a\u306b\u6dfb\u4ed8\u3057\u3066\u304f\u3060\u3055\u3044\u3002',
        'selftest_running': '\u78ba\u8a8d\u4e2d\u2026',
        'selftest_copy': '\u30ec\u30dd\u30fc\u30c8\u3092\u30b3\u30d4\u30fc',
        'selftest_copied': '\u30ec\u30dd\u30fc\u30c8\u3092\u30af\u30ea\u30c3\u30d7\u30dc\u30fc\u30c9\u306b\u30b3\u30d4\u30fc\u3057\u307e\u3057\u305f\u3002',
        'selftest_close': '\u9589\u3058\u308b',
        'selftest_rerun': '\u518d\u5b9f\u884c',
        'selftest_summary_ok': '\u3059\u3079\u3066\u6b63\u5e38\u3067\u3059\u3002claude.ai\u306b\u63a5\u7d9a\u3067\u304d\u3066\u3044\u307e\u3059\u3002',
        'selftest_summary_warn': '\u63a5\u7d9a\u306f\u3067\u304d\u3066\u3044\u307e\u3059\u304c\u3001\u5e72\u6e09\u3059\u308b\u53ef\u80fd\u6027\u306e\u3042\u308b\u8a2d\u5b9a\u304c\u3042\u308a\u307e\u3059\u3002',
        'selftest_summary_fail': '\u5931\u6557\u3057\u305f\u9805\u76ee\u304c\u3042\u308a\u307e\u3059\u3002\u6700\u521d\u306b\u5931\u6557\u3057\u305f\u884c\u304c\u539f\u56e0\u3067\u3059\u3002',
        'selftest_summary_partial': '\u63a5\u7d9a\u306f\u6b63\u5e38\u3067\u3059\u3002\u30a2\u30ab\u30a6\u30f3\u30c8\u304c\u672a\u8a2d\u5b9a\u306e\u305f\u3081\u3001\u4f7f\u7528\u91cf\u30a8\u30f3\u30c9\u30dd\u30a4\u30f3\u30c8\u306f\u78ba\u8a8d\u3057\u3066\u3044\u307e\u305b\u3093\u3002',
        'selftest_dns_failed': 'claude.ai \u306e\u540d\u524d\u89e3\u6c7a\u304c\u3067\u304d\u307e\u305b\u3093\u3002\u3053\u306ePC\u304c\u30aa\u30d5\u30e9\u30a4\u30f3\u3067\u3042\u308b\u304b\u3001\u30d5\u30a3\u30eb\u30bf\u30ea\u30f3\u30b0\u3092\u884c\u3046DNS (Pi-hole\u3001\u793e\u5185DNS\u3001\u30da\u30a2\u30ec\u30f3\u30bf\u30eb\u30b3\u30f3\u30c8\u30ed\u30fc\u30eb) \u304c\u540d\u524d\u3092\u906e\u65ad\u3057\u3066\u3044\u307e\u3059\u3002',
        'selftest_step_curl': 'curl\u3068TLS\u30d0\u30c3\u30af\u30a8\u30f3\u30c9',
        'selftest_step_dns': '\u540d\u524d\u89e3\u6c7a (claude.ai)',
        'selftest_step_tls': 'TLS\u30cf\u30f3\u30c9\u30b7\u30a7\u30a4\u30af',
        'selftest_step_revoke': '\u5931\u52b9\u78ba\u8a8d\u306a\u3057\u306eTLS\u30cf\u30f3\u30c9\u30b7\u30a7\u30a4\u30af',
        'selftest_step_proxy': '\u30d7\u30ed\u30ad\u30b7\u8a2d\u5b9a',
        'selftest_step_curlrc': 'curl\u306e\u8a2d\u5b9a\u30d5\u30a1\u30a4\u30eb',
        'selftest_step_api': '\u4f7f\u7528\u91cfAPI',
        'selftest_curl_missing': 'curl\u304c\u898b\u3064\u304b\u308a\u307e\u305b\u3093\u3002Windows 10 1803\u4ee5\u964d\u306b\u6a19\u6e96\u3067\u542b\u307e\u308c\u3066\u3044\u307e\u3059\u3002',
        'selftest_curl_backend': '\u3053\u306ecurl\u306fWindows\u306e\u8a3c\u660e\u66f8\u30b9\u30c8\u30a2\u3092\u4f7f\u7528\u3057\u3066\u3044\u306a\u3044\u305f\u3081\u3001Windows\u304c\u4fe1\u983c\u3059\u308b\u8a3c\u660e\u66f8\u3092\u62d2\u5426\u3059\u308b\u5834\u5408\u304c\u3042\u308a\u307e\u3059\u3002',
        'selftest_tls_ok': '\u8a3c\u660e\u66f8\u3092\u53d7\u3051\u5165\u308c\u307e\u3057\u305f',
        'selftest_revoke_not_needed': '\u4e0d\u8981\u3067\u3059\u3002\u8a3c\u660e\u66f8\u306e\u78ba\u8a8d\u306f\u3059\u3067\u306b\u6210\u529f\u3057\u3066\u3044\u307e\u3059\u3002',
        'selftest_revoke_worked': '\u5931\u52b9\u78ba\u8a8d\u306a\u3057\u3067\u306f\u6210\u529f\u3057\u307e\u3059\u3002\u8a3c\u660e\u66f8\u306f\u6b63\u5e38\u3067\u3001\u30cd\u30c3\u30c8\u30ef\u30fc\u30af\u304c\u5931\u52b9\u78ba\u8a8d\u3092\u30d6\u30ed\u30c3\u30af\u3057\u3066\u3044\u307e\u3059\u3002\u30a6\u30a3\u30b8\u30a7\u30c3\u30c8\u306f\u3053\u306e\u78ba\u8a8d\u3092\u81ea\u52d5\u7684\u306b\u30b9\u30ad\u30c3\u30d7\u3057\u307e\u3059\u3002',
        'selftest_revoke_inconsistent': '2\u56de\u76ee\u306e\u8a66\u884c\u3067\u306f\u6210\u529f\u3057\u305f\u305f\u3081\u3001\u5931\u52b9\u78ba\u8a8d\u304c\u539f\u56e0\u3067\u306f\u3042\u308a\u307e\u305b\u3093\u3002\u4e00\u6642\u7684\u306a\u5931\u6557\u3068\u8003\u3048\u3089\u308c\u307e\u3059\u3002',
        'selftest_proxy_none': '\u30d7\u30ed\u30ad\u30b7\u306f\u8a2d\u5b9a\u3055\u308c\u3066\u3044\u307e\u305b\u3093',
        'selftest_proxy_found': '\u30d7\u30ed\u30ad\u30b7\u304c\u8a2d\u5b9a\u3055\u308c\u3066\u3044\u307e\u3059',
        'selftest_curlrc_none': '\u898b\u3064\u304b\u308a\u307e\u305b\u3093',
        'selftest_curlrc_found': '\u691c\u51fa',
        'selftest_api_no_account': '\u30a2\u30ab\u30a6\u30f3\u30c8\u304c\u672a\u8a2d\u5b9a\u3067\u3059',
        'selftest_api_key_rejected': '\u30bb\u30c3\u30b7\u30e7\u30f3\u30ad\u30fc\u304c\u62d2\u5426\u3055\u308c\u307e\u3057\u305f\u3002\u30a2\u30ab\u30a6\u30f3\u30c8\u753b\u9762\u3067\u66f4\u65b0\u3057\u3066\u304f\u3060\u3055\u3044\u3002',
        'selftest_api_bad_body': 'claude.ai\u304b\u3089\u4e88\u671f\u3057\u306a\u3044\u5fdc\u7b54\u304c\u3042\u308a\u307e\u3057\u305f',
        'selftest_api_ok': '\u4f7f\u7528\u91cf\u30c7\u30fc\u30bf\u3092\u53d6\u5f97\u3057\u307e\u3057\u305f',
        'dlg_pick_org_title': '\u7d44\u7e54\u3092\u9078\u629e',
        'dlg_pick_org_hint': '\u3053\u306e\u30ed\u30b0\u30a4\u30f3\u306f\u8907\u6570\u306e Claude \u7d44\u7e54\u306b\u6240\u5c5e\u3057\u3066\u304a\u308a\u3001\u7d44\u7e54\u3054\u3068\u306b\u5225\u306e\u30a2\u30ab\u30a6\u30f3\u30c8\u3067\u3059\u3002\u8ffd\u8de1\u3059\u308b\u7d44\u7e54\u3092\u9078\u3093\u3067\u304f\u3060\u3055\u3044\u3002\u5225\u306e\u7d44\u7e54\u3082\u8ffd\u8de1\u3059\u308b\u306b\u306f\u3001\u30a2\u30ab\u30a6\u30f3\u30c8\u3092\u3082\u3046\u4e00\u5ea6\u8ffd\u52a0\u3057\u3066\u305d\u306e\u7d44\u7e54\u3092\u9078\u3073\u307e\u3059\u3002',
        'dlg_pick_org_use': '\u3053\u306e\u7d44\u7e54\u3092\u4f7f\u7528',
        'dlg_pick_org_added': '\u8ffd\u52a0\u6e08\u307f',
        'reset_title': '\u5236\u9650\u306e\u30ea\u30bb\u30c3\u30c8',
        'reset_checking': '\u30ea\u30bb\u30c3\u30c8\u3092\u78ba\u8a8d\u3057\u3066\u3044\u307e\u3059\u2026',
        'reset_none': '\u4eca\u4f7f\u3048\u308b\u30ea\u30bb\u30c3\u30c8\u306f\u3042\u308a\u307e\u305b\u3093\u3002Anthropic \u304b\u3089\u968f\u6642\u4ed8\u4e0e\u3055\u308c\u3001\u3053\u3053\u306b\u8868\u793a\u3055\u308c\u307e\u3059\u3002',
        'reset_paused': 'リセットが付与されていますが、現在は一時停止中のため使えません。',
        'reset_kind_left': '残り {left} 回 \u00b7 {when} まで',
        'reset_use': '\u30ea\u30bb\u30c3\u30c8\u3092\u4f7f\u3046',
        'reset_needs_limit': '\u5236\u9650\u306b\u9054\u3059\u308b\u3068\u4f7f\u3048\u307e\u3059\u3002',
        'reset_unusable': '\u4eca\u306f\u4f7f\u3048\u307e\u305b\u3093\u3002',
        'reset_available': '\u5229\u7528\u53ef\u80fd',
        'reset_session_ready': '5 \u6642\u9593\u306e\u5236\u9650\u306e\u30ea\u30bb\u30c3\u30c8\u304c\u4f7f\u3048\u307e\u3059\uff08\u9031 {n} \u56de\uff09\u3002',
        'reset_session_next': '5 \u6642\u9593\u306e\u5236\u9650\u306e\u30ea\u30bb\u30c3\u30c8\u306f {when} \u304b\u3089\u518d\u3073\u4f7f\u3048\u307e\u3059\u3002',
        'reset_session_use': '5 \u6642\u9593\u306e\u5236\u9650\u3092\u30ea\u30bb\u30c3\u30c8',
        'reset_confirm_title': '\u30ea\u30bb\u30c3\u30c8\u3092\u4f7f\u3044\u307e\u3059\u304b\uff1f',
        'reset_confirm_session': '{name} \u306e 5 \u6642\u9593\u306e\u4f7f\u7528\u91cf\u304c\u4eca\u3059\u3050\u30bc\u30ed\u306b\u623b\u308a\u307e\u3059\u3002\u9031\u9593\u306e\u5236\u9650\u306f\u305d\u306e\u307e\u307e\u9069\u7528\u3055\u308c\u307e\u3059\u3002',
        'reset_using': '\u30ea\u30bb\u30c3\u30c8\u3092\u4f7f\u3063\u3066\u3044\u307e\u3059\u2026',
        'reset_done': '\u5b8c\u4e86: \u5236\u9650\u304c\u30ea\u30bb\u30c3\u30c8\u3055\u308c\u307e\u3057\u305f\u3002',
        'reset_failed_check': '\u30ea\u30bb\u30c3\u30c8\u3092\u78ba\u8a8d\u3067\u304d\u307e\u305b\u3093\u3067\u3057\u305f: {why}',
        'reset_r_already_used': '\u3053\u306e\u30ea\u30bb\u30c3\u30c8\u306f\u3059\u3067\u306b\u4f7f\u308f\u308c\u3066\u3044\u307e\u3059\u3002\u4f55\u3082\u5909\u308f\u3063\u3066\u3044\u307e\u305b\u3093\u3002',
        'reset_r_not_limited': '\u4f55\u3082\u4f7f\u308f\u308c\u3066\u3044\u307e\u305b\u3093\u3002\u3053\u306e\u30ea\u30bb\u30c3\u30c8\u306f\u5236\u9650\u306b\u9054\u3057\u305f\u3068\u304d\u3060\u3051\u4f7f\u3048\u307e\u3059\u3002',
        'reset_r_cooldown': '\u307e\u3060\u4f7f\u3048\u307e\u305b\u3093\u3002\u3057\u3070\u3089\u304f\u3057\u3066\u304b\u3089\u3082\u3046\u4e00\u5ea6\u304a\u8a66\u3057\u304f\u3060\u3055\u3044\u3002',
        'reset_r_ineligible': '\u3053\u306e\u30a2\u30ab\u30a6\u30f3\u30c8\u3067\u306f\u30ea\u30bb\u30c3\u30c8\u3092\u4f7f\u3048\u307e\u305b\u3093\u3002',
        'reset_r_unavailable': '\u3053\u306e\u30ea\u30bb\u30c3\u30c8\u306f\u3082\u3046\u4f7f\u3048\u307e\u305b\u3093\u3002\u4f55\u3082\u4f7f\u308f\u308c\u3066\u3044\u307e\u305b\u3093\u3002',
        'reset_r_rate_limited': '\u30ea\u30af\u30a8\u30b9\u30c8\u304c\u591a\u3059\u304e\u307e\u3059\u30021 \u5206\u307b\u3069\u5f85\u3063\u3066\u304b\u3089\u3082\u3046\u4e00\u5ea6\u304a\u8a66\u3057\u304f\u3060\u3055\u3044\u3002',
        'reset_r_auth': '\u30bb\u30c3\u30b7\u30e7\u30f3\u30ad\u30fc\u304c\u62d2\u5426\u3055\u308c\u307e\u3057\u305f\u3002\u66f4\u65b0\u3057\u3066\u304b\u3089\u3082\u3046\u4e00\u5ea6\u304a\u8a66\u3057\u304f\u3060\u3055\u3044\u3002',
        'reset_r_no_answer': 'claude.ai \u304b\u3089\u5fdc\u7b54\u304c\u3042\u308a\u307e\u305b\u3093\u3002\u3082\u3046\u4e00\u5ea6\u8a66\u3059\u524d\u306b\u3001claude.ai \u306e\u8a2d\u5b9a > \u4f7f\u7528\u72b6\u6cc1\u3092\u78ba\u8a8d\u3057\u3066\u304f\u3060\u3055\u3044\u3002',
        'reset_r_changed': '\u4f7f\u7528\u3055\u308c\u3066\u3044\u307e\u305b\u3093: \u305d\u306e\u9593\u306b\u30a2\u30ab\u30a6\u30f3\u30c8\u304c\u5909\u308f\u308a\u307e\u3057\u305f\u3002',
        'reset_kind_session': '5時間のリセット',
        'reset_kind_weekly': '週間のリセット',
        'reset_kind_fable': 'Fable のリセット',
        'reset_kind_full': '完全リセット',
        'reset_lim_five_hour': '5時間',
        'reset_lim_seven_day': '週間',
        'reset_lim_fable': 'Fable ',
        'reset_lim_opus': 'Opus の週間',
        'reset_lim_sonnet': 'Sonnet の週間',
        'reset_refills_0': '制限を今すぐリセットします。',
        'reset_refills_1': '{a}の制限を今すぐリセットします。',
        'reset_refills_2': '{a}と{b}の制限を今すぐリセットします。',
        'reset_refills_3': '{a}、{b}、{c}の制限を今すぐリセットします。',
        'reset_gives_back': '今週 Fable が使った分も、週間の制限に戻ります。',
        'reset_fable_nothing': '今週 Fable はまだ何も使っていないため、今は戻る分がありません。',
        'reset_early_hint': '{limit}の制限はまだ {pct}% 残っています。上限に近づいてから使うのがおすすめです。',
        'reset_confirm_early': '{limit}の制限はまだ {pct}% 残っています。',
        'reset_blocked': '{limit}の制限に達している間は使えません。',
        'reset_blocked_other': 'リセット対象外の制限に達している間は使えません。',
        'reset_cannot_clear': '到達している制限はリセットされません。',
        'reset_done_1': '完了：{a}の制限をリセットしました。',
        'reset_done_2': '完了：{a}と{b}の制限をリセットしました。',
        'reset_done_3': '完了：{a}、{b}、{c}の制限をリセットしました。',
        'reset_done_gives_back': 'Fable が使った分は週間の制限に戻りました。',
        'reset_confirm_grant': '{kind}（{name}）：{what}取り消しはできません。週のリセットはいつもの時刻（{week}）のままです。',
        'list_sep': '、',
        'sentence_sep': '',
        'auth_agy': 'Antigravity CLI ログイン',
        'auth_cc_dir': '別フォルダーの Claude Code ログイン',
        'dlg_add_cc_dir_detail': '{folder} で Claude Code がサインインしているアカウントの使用量を表示します (CLAUDE_CONFIG_DIR で保持している 2 つ目のログイン)。貼り付けは不要で、ログインはその場で読み取るだけで変更しません。',
        'cc_dir_none': '{folder} に Claude Code のログインがありません。',
        'cc_dir_expired': '{folder} の Claude Code ログインは期限切れです。そのフォルダーで Claude Code を一度実行すると、自動的に更新されます。',
        'cc_dir_same_account': '{folder} は Claude Code のメインのログインと同じアカウントでサインインしているため、同じ使用量が 2 回表示されます。そこで別のアカウントにサインインするか (/login)、もう一度クリックしてこのまま追加してください。',
        'acct_cc_dir_ok': 'ログイン有効',
        'acct_cc_dir_expired_chip': 'ログイン期限切れ',
        'acct_cc_dir_reads': 'ウィジェットは {folder} にある Claude Code のログインを読み取り、そこでサインインしているアカウントの使用量を問い合わせます。ログインは Claude Code のもので、ここから更新や変更は行いません。そのため、そのフォルダーで Claude Code を最後に実行してから数時間のあいだ読み取れます。',
        'menu_accounts_shown': '表示するアカウント',
        'menu_active_first': 'アクティブなアカウントを常に先頭に表示',
        'tip_active_first': 'ストリップでは左端、ほかの表示では一番上に表示します。'
                            'ほかのアカウントはここで決めた順番のままです。',
        'menu_cat_show': '表示する内容',
        'agy_account_name': 'Antigravity',
        'agy_weekly': '週間 (7日)',
        'agy_window': '制限 ({window})',
        'agy_scoped': '{model} ({window})',
        'agy_other': 'その他の制限',
        'dlg_add_agy_detail': 'このPCで Antigravity CLI がサインインしているアカウントの Google 利用枠を表示します。貼り付けは不要で、CLI に直接問い合わせます。',
        'agy_state_absent': 'このPCにはありません。`agy` を一度実行してサインインしてください。',
        'agy_linking': 'Antigravity CLI にアカウントの利用枠を問い合わせています。',
        'agy_already_added': 'このアカウントはすでにリストにあります: "{name}"。',
        'acct_agy_here': 'このPCで使用中',
        'acct_agy_reads': 'ウィジェットは、このPCの Antigravity CLI にこのアカウントの利用枠を問い合わせます (`agy usage`)。ログインは CLI のもので、ここから変更することはありません。',
        'acct_agy_elsewhere': 'このPCの Antigravity CLI は、このアカウントではなく {email} でサインインしています。',
        'acct_agy_elsewhere_chip': '別のアカウント',
        'acct_agy_none': 'このPCに Antigravity CLI のログインがありません。`agy` を実行してサインインしてください。',
        'acct_agy_none_chip': 'ありません',
        'agy_no_login': 'Antigravity CLI のログインが見つかりません。`agy` を一度実行してサインインしてください。',
        'agy_login_unreadable': 'このPCの Antigravity CLI ログインを読み取れませんでした。`agy` を実行してサインインし直してください。',
        'agy_other_account': 'Antigravity CLI は現在 {email} でサインインしています。このアカウントを表示するには、このアカウントで `agy` にもう一度サインインしてください。',
        'agy_no_cli': 'このPCに Antigravity CLI が見つかりません。インストールしてから `agy` を一度実行してサインインしてください。',
        'agy_cli_failed': 'Antigravity CLI から利用枠を取得できませんでした: {why}',
        'agy_cli_timeout': 'Antigravity CLI が時間内に応答しませんでした。次の更新時にもう一度問い合わせます。',
        'agy_add_timeout': 'Antigravity CLI が時間内に応答しませんでした。更新中の可能性があります。1 分ほどしてからもう一度お試しください。',
        'agy_bad_answer': 'Antigravity CLI の応答がウィジェットの知らない形式です。CLI (`agy update`) とウィジェットを更新してください。',
        'agy_no_limit': '他の制限なし',
        'others_switch_tip': 'クリックすると、このアカウントをメインのバーに表示します',
        'others_switch_tip_rings': 'クリックすると、このアカウントを先頭に表示します',
        'reset_in': '\u3042\u3068 {}',
        'reading_note': '\u540c\u671f\u4e2d\u2026',
        'others_switch_tip_active': '\u30af\u30ea\u30c3\u30af\u3059\u308b\u3068\u3001\u3053\u306e\u30a2\u30ab\u30a6\u30f3\u30c8\u3092\u30a2\u30af\u30c6\u30a3\u30d6\u306b\u3057\u307e\u3059',
        'agy_no_quota': 'Antigravity CLI から応答がありましたが、このアカウントに表示できる利用枠がありません。',
        'selftest_api_agy': 'Antigravity の利用枠を取得しました',
    },
    'pt-BR': {
        'current_session': 'Sessão atual',
        'all_models': 'Todos os modelos (7d)',
        'model_scoped': 'Só {model} (7d)',
        'not_available': 'não disponível',
        'not_used': 'não usado',
        'soon': 'em breve',
        'reset_prefix': 'reset',
        'tip_resize': 'Arraste para redimensionar\nClique duplo para trocar de modo',
        'tip_expand': 'Clique para ver todas as barras',
        'tip_collapse': 'Clique para voltar à faixa',
        'tip_expand_rings': 'Clique para ver todos os anéis',
        'tip_rings_mode': 'Clique para trocar de modo',
        'days': ['seg', 'ter', 'qua', 'qui', 'sex', 'sáb', 'dom'],
        'unit_d': 'd', 'unit_h': 'h', 'unit_min': 'min',
        'setup_required': 'É preciso uma chave de sessão para conectar ao Claude.ai.',
        'session_expired': 'Sessão expirada. Renove a chave de sessão para continuar acompanhando o uso.',
        'error': 'erro',
        'empty_response': 'Resposta vazia',
        'plan_inactive': 'Esta conta não tem assinatura ativa, então o Claude não informa limites para ela.',
        'no_org': 'Nenhuma organização encontrada',
        'session_expired_short': 'Sessão expirada',
        'action_setup_now': 'Configurar agora',
        'action_renew_now': 'Renovar sessão',
        'cc_use_login': 'Usar o login do Claude Code',
        'cc_linking': 'Vinculando o login do Claude Code deste computador.',
        'dlg_retry': 'Tentar de novo',
        'dlg_use_key_instead': 'Usar uma chave de sessão',
        'cc_no_creds': 'Login do Claude Code não encontrado. Execute `claude` uma vez e entre na conta.',
        'cc_no_org': 'O login do Claude Code desta conta não diz a qual organização pertence. Vincule-o de novo em Contas.',
        'plan_inactive_next': 'Renove a assinatura no claude.ai ou remova esta conta.',
        'plan_inactive_add': 'Renove a assinatura no claude.ai e adicione a conta de novo.',
        'no_plan_short': 'sem plano',
        'cc_elsewhere_switch': 'O Claude Code agora está conectado como {email}. Para ler esta conta, traga o Claude Code de volta para ela (Contas › Trocar) ou adicione a chave de sessão dela.',
        'cc_elsewhere_signin': 'O Claude Code agora está conectado como {email}. Para ler esta conta, entre de novo no Claude Code com ela ou adicione a chave de sessão dela.',
        'cc_token_expired': 'O login do Claude Code expirou. Execute `claude` uma vez para renová-lo.',
        'cc_rate_limited': 'O Claude pediu para ir mais devagar. Tente de novo em alguns minutos.',
        'cc_rate_limited_until': 'O Claude pediu para ir mais devagar. Nova tentativa às {when}.',
        'cc_account_name': 'Claude Code',
        # Toast notifications
        'toast_title': 'Claude Usage',
        'toast_line_pct': 'Sessão: {pct}% atingido às {now}',
        'toast_line_reset': 'Reset às {reset} (em {countdown})',
        'toast_line_no_reset': 'Limite da sessão atingido',
        # Menu
        'menu_refresh': 'Atualizar',
        'menu_cat_display': 'Aparência',
        'menu_cat_data': 'Atualização e alertas',
        'menu_cat_general': 'Geral',
        'menu_mode_normal': 'Modo normal',
        'menu_mode_essential': 'Modo essencial',
        'menu_layout_rings': 'Layout em anéis',
        'menu_layout_bars': 'Layout em barras',
        'menu_open_config': 'Abrir config.json',
        'menu_open_claude': 'Ir para o uso no Claude',
        'menu_accounts': 'Contas…',
        'dlg_accounts_title': 'Contas',
        'dlg_add_account': 'Adicionar conta',
        'dlg_bar_color': 'Cor da barra',
        'dlg_presets': 'Predefinições',
        'dlg_account_name': 'Nome da conta',
        'dlg_rename': 'Renomear',
        'dlg_remove': 'Remover',
        'dlg_remove_confirm': 'Remover esta conta? As outras contas continuam no widget.',
        'dlg_update_key': 'Atualizar chave de sessão',
        'dlg_no_accounts': 'Nenhuma conta ainda.',
        'dlg_active': 'Ativa',
        'dlg_save': 'Salvar',
        'acct_source': 'fonte dos dados',
        'acct_cc_here': 'em uso aqui',
        'acct_cc_saved': 'salvo',
        'acct_cc_dead': 'entre de novo',
        'acct_cc_none': 'não salvo',
        'acct_cc_reads': 'O widget lê esta conta por este login.',
        'acct_cc_in_use': 'O Claude Code neste computador está conectado com esta conta.',
        'acct_cc_elsewhere': 'O Claude Code está conectado com outra conta no momento.',
        'acct_cc_unknown': 'Ainda não está claro com qual conta o Claude Code está conectado.',
        'acct_cc_no_login': 'O Claude Code está sem login neste computador no momento: ao trocar, este passa a ser usado.',
        'acct_cc_how': 'Para poder trocar para ela, entre uma vez no Claude Code com esta conta: o widget salva o login sozinho.',
        'acct_cc_how_manual': 'Para poder trocar para ela, entre uma vez no Claude Code com esta conta, depois abra esta página de novo e clique em "Salvar este login".',
        'acct_cc_dead_how': 'Entre no Claude Code com esta conta: o widget atualiza o login salvo sozinho.',
        'acct_switch_here': 'Trocar para esta conta',
        'acct_save_login': 'Salvar este login',
        'acct_key_why': 'Permite ao widget atualizar esta conta com a frequência que você definir, e lê-la enquanto o Claude Code está conectado com outra.',
        'acct_advanced': 'Opções avançadas',
        'acct_read_with': 'Ler os dados com',
        'acct_saved_login': 'Login salvo válido até {when}',
        'acct_saved_copy': 'salvo em {when}',
        'acct_refresh_copy': 'Atualizar o login salvo',
        'menu_open_repo': 'Abrir repositório no GitHub',
        'menu_notifications_on': 'Notificações: LIGADAS',
        'menu_notifications_off': 'Notificações: DESLIGADAS',
        'menu_autostart_on': 'Iniciar com o Windows: LIGADO',
        'menu_autostart_off': 'Iniciar com o Windows: DESLIGADO',
        'menu_taskbar_on': 'Ícone na barra de tarefas: LIGADO',
        'menu_taskbar_off': 'Ícone na barra de tarefas: DESLIGADO',
        'menu_countdown': 'Contagem regressiva',
        'countdown_full': 'Numérica',
        'countdown_dot': 'Ponto',
        'menu_essential_bars': 'Barras a exibir',
        'menu_sync_on': 'Hora da sincronização na barra: LIGADA',
        'menu_colors_fixed': 'Cores das barras: fixas',
        'menu_colors_dynamic': 'Cores das barras: por uso',
        'menu_sync_off': 'Hora da sincronização na barra: DESLIGADA',
        'tip_countdown_dot': 'Um ponto pulsante avisa quando a próxima atualização está perto.',
        'tip_countdown_full': 'Mostra o tempo exato que falta para o limite zerar.',
        'tip_sync': 'Mostra ao lado de cada barra a hora da última atualização.',
        'menu_theme': 'Tema',
        'theme_dark': 'Escuro',
        'theme_light': 'Claro',
        'menu_reset_label': 'Abaixo das barras',
        'menu_reset_time_on': 'Horário do reset: LIGADO',
        'menu_reset_time_off': 'Horário do reset: DESLIGADO',
        'menu_reset_left_on': 'Tempo restante: LIGADO',
        'menu_reset_left_off': 'Tempo restante: DESLIGADO',
        'tip_reset_time': 'Mostra o horário em que cada limite zera.',
        'tip_reset_left': 'Mostra quanto falta para cada limite zerar.\nDesligue os dois para a faixa mais estreita: passe o mouse sobre uma barra para ler.',
        'dlg_add_how': 'Como você quer conectá-la?',
        'dlg_add_cc_detail': 'Usa o login do Claude Code que já está neste computador. Nada para colar, e ele se renova sozinho.',
        'dlg_add_key_detail': 'Cole uma chave de sessão tirada do navegador. Dura cerca de um mês.',
        'info_plan': 'Plano',
        'info_org': 'Organização',
        'info_extra': 'Uso extra',
        'info_on': 'ligado',
        'info_off': 'desligado',
        'info_session_reset': 'A sessão zera',
        'info_week_reset': 'A semana zera',
        'pref_auto': 'Automático',
        'dlg_remove_account': 'Remover conta',
        'dlg_last_credential_title': 'Última credencial',
        'dlg_last_credential': 'Esta é a única forma de ler esta conta. Ao removê-la, a conta e os dados dela ficam, e você pode adicionar uma credencial de novo depois.',
        'auth_claude_code': 'Login do Claude Code',
        'auth_key': 'Chave de sessão',
        'cc_here': 'Claude Code neste computador: {email}',
        'cc_here_checking': 'Verificando o login do Claude Code...',
        'cc_here_none': 'Nenhum login do Claude Code neste computador',
        'cc_here_unknown': 'Claude Code neste computador: conta ainda não identificada',
        'cc_here_unlisted': 'Claude Code neste computador: uma conta que não está nesta lista',
        'cc_here_renews': '(ele renova o login no próximo comando)',
        'cc_link_failed': 'A conta não foi adicionada.',
        'cc_other_account': 'Esse login pertence a {email}',
        'cc_state_absent': 'Não encontrado neste computador',
        'cc_link': 'Vincular',
        'cc_unlink': 'Desvincular',
        'key_add': 'Adicionar chave',
        'key_remove': 'Remover',
        'key_state_present': 'Salva',
        'key_state_absent': 'Não definida',
        'sub_active': 'Ativa',
        'sub_canceled': 'Cancelada',
        'sub_past_due': 'Pagamento em atraso',
        'dlg_avatar_title': 'Avatar da conta',
        'avatar_kind_initials': 'Iniciais',
        'avatar_kind_text': 'Texto',
        'avatar_kind_icon': 'Ícone',
        'avatar_text_hint': 'Até três caracteres.',
        'avatar_bg': 'Fundo',
        'avatar_fg': 'Símbolo',
        'dlg_custom': 'Personalizada…',
        'dlg_account_details': 'Conta',
        'dlg_account_unknown': 'Identidade ainda não conhecida',
        'dlg_account_no_method': 'Sem credencial',
        'dlg_account_manage': 'Gerenciar',
        'dlg_cc_here': 'Claude Code',
        'dlg_account_exists_title': 'Conta já adicionada',
        'dlg_update': 'Atualizar',
        'dlg_login_other_account': 'O Claude Code está conectado com outra conta, não com esta. Entre no Claude Code com esta conta primeiro e tente de novo.',
        'dlg_account_exists': 'Esta é a mesma conta que "{name}". Atualizá-la em vez de adicionar uma segunda?',
        'tip_colors': 'Fixas: cada barra mantém a própria cor. Por uso: cada barra é colorida pelo consumo (azul, âmbar, vermelho).',
        'menu_split': 'Divisão semanal',
        'split_none': 'nenhuma',
        'split_parts': '{n} partes',
        'split_intro': 'Divide a barra semanal em partes iguais.',
        'split_remove': 'Remover divisão',
        'tip_split': 'Divide a barra semanal em partes iguais.',
        'tip_notifications': 'Notificação do Windows quando o uso da sessão cruza um limiar.',
        'tip_autostart': 'Abre o widget automaticamente quando você entra no Windows.',
        'tip_taskbar': 'Mostra um botão na barra de tarefas com o progresso do uso.',
        'menu_refresh_interval': 'Intervalo de atualização…',
        'dlg_interval_title': 'Intervalo de atualização',
        'menu_quit': 'Sair',
        'menu_language': 'Idioma',
        'menu_check_updates': 'Verificar atualizações…',
        # Update flow
        'update_banner_available': 'Atualização disponível: v{version}',
        'update_banner_update': 'Atualizar',
        'update_banner_later': 'Depois',
        'update_banner_skip': 'Pular',
        'update_dlg_title': 'Atualização disponível',
        'update_dlg_subtitle': 'A versão {version} está disponível. Você está usando a {current}.',
        'update_dlg_changelog': 'Novidades',
        'update_dlg_install': 'Instalar agora',
        'update_dlg_cancel': 'Cancelar',
        'update_dlg_no_changelog': 'Sem notas de versão.',
        'update_dlg_downloading': 'Baixando {percent}%  ({done} / {total})',
        'update_dlg_launching': 'Atualizando…',
        'update_dlg_failed': 'A atualização falhou: {error}',
        'update_dlg_open_page': 'Ver no GitHub',
        'update_check_uptodate': 'Você já está na versão mais recente (v{version}).',
        'update_check_failed': 'Não foi possível acessar o GitHub. Tente de novo mais tarde.',
        'update_check_no_asset': 'Há uma versão nova, mas o instalador não está na release.',
        # Dialog
        'dlg_renew_title': 'Renovar sessão',
        'dlg_setup_title': 'Boas-vindas',
        'dlg_welcome_hint': 'Conecte o widget à sua conta do Claude.ai.',
        'dlg_step_guide': 'Onde encontro minha chave de sessão?',
        'dlg_step_paste': 'Cole sua chave de sessão abaixo',
        'dlg_open_guide': 'Abrir o guia no navegador',
        'dlg_paste_empty': 'Cole a chave de sessão no campo acima.',
        'dlg_invalid_prefix': 'O valor deve começar com sk-ant-',
        'dlg_verifying': 'Verificando…',
        'dlg_error_prefix': 'Erro',
        'dlg_renew_gone': 'Esta conta foi removida enquanto a janela estava aberta: a chave não foi salva.',
        'dlg_connect': 'Conectar',
        'dlg_cancel': 'Cancelar',
        'key_invalid_or_expired': 'Chave de sessão inválida ou expirada',
        'net_err_revocation': 'Sua rede está bloqueando a verificação de revogação do certificado. A causa mais comum é uma VPN, um firewall ou um pacote de segurança.',
        'net_err_untrusted': 'Não foi possível confiar no certificado. A causa mais comum é um proxy ou antivírus inspecionando o tráfego HTTPS.',
        'net_err_unreachable': 'Não foi possível acessar claude.ai. Verifique sua conexão com a internet.',
        'net_err_timeout': 'A conexão com claude.ai expirou.',
        'net_err_reset': 'A conexão com claude.ai foi interrompida. A causa mais comum é um software de segurança ou um proxy no caminho.',
        'net_err_tls': 'A conexão segura com claude.ai falhou.',
        'net_err_generic': 'A requisição a claude.ai falhou.',
        'menu_selftest': 'Autoteste de conexão…',
        'selftest_title': 'Autoteste de conexão',
        'selftest_hint': 'Verifica como este PC chega ao claude.ai. Se alguma linha falhar, copie o relatório para um relato de bug.',
        'selftest_running': 'Executando as verificações…',
        'selftest_copy': 'Copiar relatório',
        'selftest_copied': 'Relatório copiado para a área de transferência.',
        'selftest_close': 'Fechar',
        'selftest_rerun': 'Executar de novo',
        'selftest_summary_ok': 'Tudo funciona: o widget consegue acessar o claude.ai.',
        'selftest_summary_warn': 'A conexão funciona, mas algo neste PC pode interferir.',
        'selftest_summary_fail': 'Uma verificação falhou. A primeira linha com falha é a que deve ser tratada.',
        'selftest_summary_partial': 'A conexão funciona. Nenhuma conta está configurada, então o endpoint de uso não foi verificado.',
        'selftest_dns_failed': 'Não foi possível resolver claude.ai. Ou este PC está offline, ou um DNS com filtro (Pi-hole, resolvedor da empresa, controle parental) está interceptando o nome.',
        'selftest_step_curl': 'curl e backend TLS',
        'selftest_step_dns': 'Resolução de nome (claude.ai)',
        'selftest_step_tls': 'Handshake TLS',
        'selftest_step_revoke': 'Handshake TLS sem verificação de revogação',
        'selftest_step_proxy': 'Configuração de proxy',
        'selftest_step_curlrc': 'Arquivo de configuração do curl',
        'selftest_step_api': 'API de uso',
        'selftest_curl_missing': 'curl não encontrado. Ele vem com o Windows 10 1803 e posteriores.',
        'selftest_curl_backend': 'Este curl não usa o repositório de certificados do Windows, então pode rejeitar certificados em que o Windows confia.',
        'selftest_tls_ok': 'Certificado aceito',
        'selftest_revoke_not_needed': 'Desnecessário: a verificação do certificado já passou.',
        'selftest_revoke_worked': 'Funciona sem a verificação de revogação, então o certificado é válido e a rede está bloqueando a consulta de revogação. O widget pula essa consulta sozinho.',
        'selftest_revoke_inconsistent': 'O handshake deu certo na segunda tentativa, então a verificação de revogação não era o problema. Parece uma falha isolada.',
        'selftest_proxy_none': 'Nenhum proxy configurado',
        'selftest_proxy_found': 'Proxy configurado',
        'selftest_curlrc_none': 'Nenhum encontrado',
        'selftest_curlrc_found': 'Encontrado',
        'selftest_api_no_account': 'Nenhuma conta configurada ainda',
        'selftest_api_key_rejected': 'Chave de sessão rejeitada: renove-a na janela Contas.',
        'selftest_api_bad_body': 'Resposta inesperada do claude.ai',
        'selftest_api_ok': 'Dados de uso recebidos',
        'dlg_pick_org_title': 'Escolher organização',
        'dlg_pick_org_hint': 'Este login pertence a mais de uma organização do Claude, e cada uma é uma conta à parte. Escolha a que quer acompanhar; para acompanhar outra também, adicione a conta de novo e escolha-a.',
        'dlg_pick_org_use': 'Usar esta organização',
        'dlg_pick_org_added': 'já está na lista',
        'reset_title': 'Resets de limite',
        'reset_checking': 'Verificando se há resets…',
        'reset_none': 'Nenhum disponível agora. A Anthropic concede resets de vez em quando, e eles aparecem aqui.',
        'reset_use': 'Usar reset',
        'reset_needs_limit': 'Pode ser usado quando você atingir um limite.',
        'reset_unusable': 'Não pode ser usado agora.',
        'reset_available': 'disponível',
        'reset_session_ready': 'Há um reset do limite de 5 horas disponível ({n} por semana).',
        'reset_session_next': 'O reset de 5 horas pode ser usado de novo a partir de {when}.',
        'reset_session_use': 'Zerar o limite de 5 horas',
        'reset_confirm_title': 'Usar o reset?',
        'reset_confirm_session': 'O uso de 5 horas de {name} volta a zero agora. O limite semanal continua valendo.',
        'reset_using': 'Usando o reset…',
        'reset_done': 'Pronto: os limites foram zerados.',
        'reset_failed_check': 'Não foi possível verificar os resets: {why}',
        'reset_r_already_used': 'Esse reset já tinha sido usado: nada mudou.',
        'reset_r_not_limited': 'Nada foi usado: este reset só funciona em um limite, e você não está em um.',
        'reset_r_cooldown': 'Ainda não disponível: tente de novo mais tarde.',
        'reset_r_ineligible': 'Esta conta não pode usar o reset.',
        'reset_r_unavailable': 'O reset não está mais disponível: nada foi usado.',
        'reset_r_rate_limited': 'Requisições demais: tente de novo em um minuto.',
        'reset_r_auth': 'A chave de sessão foi recusada: atualize-a e tente de novo.',
        'reset_r_no_answer': 'Sem resposta do claude.ai. Confira Configurações > Uso no claude.ai antes de tentar de novo.',
        'reset_r_changed': 'Nada foi usado: a conta mudou nesse meio-tempo.',
        # Antigravity CLI: conta lida pelo login que o `agy` guarda aqui.
        'auth_agy': 'Login do Antigravity CLI',
        'auth_cc_dir': 'Login do Claude Code em outra pasta',
        'dlg_add_cc_dir_detail': 'Mostra o uso da conta em que o Claude Code está conectado em {folder} (um segundo login, mantido com CLAUDE_CONFIG_DIR). Nada para colar: o login é lido onde está e nunca é alterado.',
        'cc_dir_none': 'Não há login do Claude Code em {folder}.',
        'cc_dir_expired': 'O login do Claude Code em {folder} expirou. Execute o Claude Code com essa pasta uma vez: ele renova o próprio login.',
        'cc_dir_same_account': '{folder} está conectada na mesma conta do login principal do Claude Code, então mostraria o mesmo uso duas vezes. Entre lá com a outra conta (/login), ou clique de novo para adicionar mesmo assim.',
        'acct_cc_dir_ok': 'login válido',
        'acct_cc_dir_expired_chip': 'login expirado',
        'acct_cc_dir_reads': 'O widget lê o login do Claude Code guardado em {folder} e pergunta o uso da conta conectada ali. O login continua sendo o do Claude Code: nunca é renovado nem alterado por aqui, então pode ser lido por algumas horas depois da última vez que o Claude Code rodou com essa pasta.',
        'menu_accounts_shown': 'Contas a exibir',
        'menu_active_first': 'Conta ativa sempre primeiro',
        'tip_active_first': 'À esquerda nas faixas, no topo nas outras visualizações. '
                            'As outras contas mantêm a ordem definida aqui.',
        'menu_cat_show': 'O que mostrar',
        'agy_account_name': 'Antigravity',
        'agy_weekly': 'Semanal (7d)',
        'agy_window': 'Limite ({window})',
        'agy_scoped': '{model} ({window})',
        'agy_other': 'Outros limites',
        'dlg_add_agy_detail': 'Mostra a cota do Google da conta em que o Antigravity CLI está conectado neste computador. Nada para colar: a pergunta é feita ao próprio CLI.',
        'agy_state_absent': 'Não encontrado neste computador. Execute `agy` uma vez e entre na conta.',
        'agy_linking': 'Perguntando ao Antigravity CLI a cota da conta dele.',
        'agy_already_added': 'Esta conta já está na lista: "{name}".',
        'acct_agy_here': 'em uso aqui',
        'acct_agy_reads': 'O widget pergunta ao Antigravity CLI deste computador a cota desta conta (`agy usage`). O login continua sendo o do CLI e nunca é alterado por aqui.',
        'acct_agy_elsewhere': 'O Antigravity CLI neste computador está conectado como {email}, não com esta conta.',
        'acct_agy_elsewhere_chip': 'outra conta',
        'acct_agy_none': 'Nenhum login do Antigravity CLI neste computador. Execute `agy` e entre na conta.',
        'acct_agy_none_chip': 'não encontrado',
        'agy_no_login': 'Login do Antigravity CLI não encontrado. Execute `agy` uma vez e entre na conta.',
        'agy_login_unreadable': 'Não foi possível ler o login do Antigravity CLI neste computador. Execute `agy` e entre de novo.',
        'agy_other_account': 'O Antigravity CLI agora está conectado como {email}. Para ler esta conta, entre de novo no `agy` com ela.',
        'agy_no_cli': 'O Antigravity CLI não foi encontrado neste computador. Instale-o, depois execute `agy` uma vez e entre na conta.',
        'agy_cli_failed': 'O Antigravity CLI não conseguiu informar a cota: {why}',
        'agy_cli_timeout': 'O Antigravity CLI não respondeu a tempo. Ele será consultado de novo na próxima atualização.',
        'agy_add_timeout': 'O Antigravity CLI não respondeu a tempo: talvez esteja se atualizando. Tente de novo em um minuto.',
        'agy_bad_answer': 'O Antigravity CLI respondeu em um formato que o widget não conhece. Atualize o CLI (`agy update`) e o widget.',
        'agy_no_limit': 'Sem outro limite',
        'others_switch_tip': 'Clique para colocar esta conta nas barras principais',
        'others_switch_tip_rings': 'Clique para mostrar esta conta primeiro',
        'reset_in': 'em {}',
        'reading_note': 'Sincronizando\u2026',
        'others_switch_tip_active': 'Clique para tornar esta a conta ativa',
        'agy_no_quota': 'O Antigravity CLI respondeu, mas sem cota para mostrar nesta conta.',
        'selftest_api_agy': 'Cota do Antigravity recebida',
        # 2.12 and 2.13: the reading, the intervals, the resets by kind.
        'key_expired_via_login': 'Chave de sessão expirada: os números chegam pelo login do Claude Code, no máximo a cada 2 minutos, até você renová-la.',
        'key_failing_via_login': 'A chave de sessão não está respondendo: os números chegam pelo login do Claude Code, no máximo a cada 2 minutos.',
        'key_expired_alone': 'Chave de sessão expirada: renove-a para continuar recebendo os números.',
        'key_failing_alone': 'A chave de sessão não está respondendo.',
        'acct_key_freq': 'Assim a conta é atualizada no intervalo da chave de sessão, a partir de 10 segundos: o claude.ai não impõe limite.',
        'acct_cc_freq': 'Assim a conta é atualizada no intervalo do login, no máximo a cada 2 minutos: um limite do servidor da Anthropic, compartilhado com o Claude Code.',
        'acct_pref_hint': 'Automático: a chave de sessão quando houver uma; senão, o login do Claude Code.',
        'key_state_expired': 'Expirada',
        'key_state_failing': 'Sem resposta',
        'dlg_interval_accounts': 'Como cada conta é atualizada:',
        'dlg_interval_row_key': '{name}: a cada {every}, chave de sessão',
        'dlg_interval_row_cc': '{name}: a cada {every}, login do Claude Code',
        'dlg_interval_row_none': '{name}: ainda não há como ler esta conta',
        'dlg_interval_row_agy': '{name}: a cada {every}, Antigravity CLI',
        'dlg_interval_add_key': 'Adicionar chave de sessão',
        'every_s': '{n} s',
        'every_min': '{n} min',
        'every_min_s': '{m} min {s} s',
        'dlg_interval_key_label': 'Com a chave de sessão, em segundos (mínimo {n}):',
        'dlg_interval_login_label': 'Com o login do Claude Code, em segundos (mínimo {n}):',
        'dlg_interval_which': 'Cada conta usa o intervalo da forma como é lida, como mostrado abaixo.',
        'dlg_interval_invalid_key': 'Chave de sessão: digite um número entre {lo} e {hi}.',
        'dlg_interval_invalid_login': 'Login do Claude Code: digite um número entre {lo} e {hi}.',
        'reset_paused': 'Há um reset concedido, mas ele está pausado por enquanto: ainda não pode ser usado.',
        'reset_kind_left': 'restam {left} · até {when}',
        'reset_kind_session': 'Reset de 5 horas',
        'reset_kind_weekly': 'Reset semanal',
        'reset_kind_fable': 'Reset do Fable',
        'reset_kind_full': 'Reset completo',
        'reset_lim_five_hour': 'de 5 horas',
        'reset_lim_seven_day': 'semanal',
        'reset_lim_fable': 'do Fable',
        'reset_lim_opus': 'semanal do Opus',
        'reset_lim_sonnet': 'semanal do Sonnet',
        'reset_refills_0': 'Zera seus limites agora.',
        'reset_refills_1': 'Zera agora o seu limite {a}.',
        'reset_refills_2': 'Zera agora os seus limites {a} e {b}.',
        'reset_refills_3': 'Zera agora os seus limites {a}, {b} e {c}.',
        'reset_gives_back': 'Também devolve ao seu limite semanal o que o Fable usou nesta semana.',
        'reset_fable_nothing': 'O Fable não usou nada nesta semana, então por enquanto não há nada para devolver.',
        'reset_early_hint': 'Ainda resta {pct}% do seu limite {limit}: é melhor guardar este reset para quando estiver perto dele.',
        'reset_confirm_early': 'Ainda resta {pct}% do seu limite {limit}.',
        'reset_blocked': 'Não pode ser usado enquanto você estiver no limite {limit}.',
        'reset_blocked_other': 'Não pode ser usado enquanto você estiver em outro limite que ele não zera.',
        'reset_cannot_clear': 'Ele não zera o limite em que você está.',
        'reset_done_1': 'Pronto: o limite {a} foi zerado.',
        'reset_done_2': 'Pronto: os limites {a} e {b} foram zerados.',
        'reset_done_3': 'Pronto: os limites {a}, {b} e {c} foram zerados.',
        'reset_done_gives_back': 'O que o Fable usou voltou para o seu limite semanal.',
        'reset_confirm_grant': '{kind} para {name}. {what} Não dá para desfazer, e a semana continua recomeçando no horário de sempre ({week}).',
        'list_sep': ', ',
        'sentence_sep': ' ',
    },
}

# ═══════════════════════════════════════════════════════
# Claude Code accounts: what the judgements say out loud
# ═══════════════════════════════════════════════════════
#
# cc_accounts.py produces KEYS and the values that fill them, never prose: it
# knows nothing about languages, and a module that answered in Italian would
# have made two of the three impossible. The sentences live here, in their own
# table so that they can be checked against the keys the module actually emits
# (tests/test_cc_i18n.py does exactly that, in all three languages).
#
# A judgement is a statement about what is; a remedy is the thing to do about
# it. Every judgement that is not "good" carries one, because telling somebody
# they have a problem without telling them what to do about it is the surest
# way of having them do nothing.
CC_LANG = {
    'en': {
        # what is
        'cc_j_already_active': 'Claude Code is already signed in as {name}.',
        'cc_j_answered': 'Claude answered.',
        'cc_j_200_not_data': 'Claude answered, but with a page instead of data.',
        'cc_j_403_page': 'Claude answered 403 with a page rather than data: that is the filter in front of the site, and it says nothing about these credentials.',
        'cc_j_refused_401': 'Claude refused these credentials (401).',
        'cc_j_refused_403': 'Claude refused these credentials (403, from the API itself).',
        'cc_j_archive_failed': 'Could not archive it: {why}',
        'cc_j_archived': '{name} is archived.',
        'cc_j_bad_name': '"{name}" is not a name a folder can take.',
        'cc_j_not_checked_stale': 'Not checked against Claude just now, which is normal for an account you are not signed in as. What the switch uses is the renewal of this saved login, valid until {renewal}.',
        'cc_j_checked_alive': 'Checked: the credentials work, and they are {email}.',
        'cc_j_file_corrupt': 'This file is not valid JSON: {path}',
        'cc_j_file_missing': 'This file is not there: {path}',
        'cc_j_file_unreadable': 'I cannot read {path}: {why}',
        'cc_j_live_no_email': 'The email is not in the identity cache yet.',
        'cc_j_live_no_org': 'The live credentials carry no organization, which is the normal state right after a sign-in.',
        'cc_j_live_no_token': 'The live credentials carry no access token.',
        'cc_j_live_ok': 'The live credentials are readable and complete.',
        'cc_j_live_unidentified': 'I cannot tell which account Claude Code is signed in as right now, so I changed nothing: a switch could have written an older login over the one just made.',
        'cc_j_live_moving': 'Claude Code was rewriting its login while I was switching, so I changed nothing.',
        'cc_r_identify_live': 'Try again in a few minutes. If Claude Code has been idle for hours, run one command in it first, so that it renews its login.',
        'cc_j_name_taken': 'A saved login called "{name}" already exists.',
        'cc_j_no_access': 'No access token.',
        'cc_j_no_answer': 'No answer from Claude.',
        'cc_j_no_block': 'This saved login holds no credentials.',
        'cc_j_no_org': 'No organization: this saved login is in the older format.',
        'cc_j_no_refresh': 'No refresh token, so it cannot renew itself.',
        'cc_j_no_refresh_expiry_access_alive': 'The renewal date is not recorded, but the access token is good until {when}.',
        'cc_j_no_refresh_expiry_access_dead': 'The renewal date is not recorded and the access token expired on {when}. The refresh token is there and may still work.',
        'cc_j_no_such_profile': 'There is no saved login called "{name}". Saved: {known}.',
        'cc_j_other_account': 'Those credentials work, but they belong to {email}.',
        'cc_j_outgoing_not_saved': 'I could not save the account you are leaving: {why}',
        'cc_j_profile_outdated': 'This saved login is behind: on {when} the account already carried a different refresh token.',
        'cc_j_rate_limited': 'Claude asked to slow down.',
        'cc_j_refresh_expired': 'The renewal expired on {when}.',
        'cc_j_refresh_soon': 'The renewal expires on {when}, in less than three days.',
        'cc_j_rename_failed': 'I could not rename it: {why}',
        'cc_j_renamed': '"{old}" is now called "{new}".',
        'cc_j_renamed_not_inside': 'The folder was renamed, but the name inside the file is still the old one.',
        'cc_j_server_error': 'Claude has a problem of its own (HTTP {code}).',
        'cc_j_snapshot_behind': 'This is the account in use and it works. Its saved login, from {saved}, is behind.',
        'cc_j_switched': 'Claude Code is now signed in as {name}.',
        'cc_j_unexpected_code': 'Unexpected answer from Claude (HTTP {code}).',
        'cc_j_unrecognised': 'No saved login matches the one on this computer. I tried: {tried}.',
        'cc_j_usable': 'Usable.',
        'cc_j_write_unverified': 'I could not verify what was written. The previous file is in {backups}.',
        # what to do about it
        'cc_r_applies_at_once': 'This takes effect at once and in every chat already open. Nothing to close or reopen.',
        'cc_r_archive_is_reversible': 'Nothing was destroyed: it is in {where}, and moving the folder back puts it in the list again.',
        'cc_r_check_connection': 'Check the connection.',
        'cc_r_check_permissions': 'Check who is allowed to read that file.',
        'cc_r_close_what_uses_it': 'Close whatever is using that folder.',
        'cc_r_email_is_a_label': 'The email is only a label: an account is recognised by its organization.',
        'cc_r_from_backup': 'Recover it from the backups folder.',
        'cc_r_nothing_to_do': 'Nothing to do.',
        'cc_r_pick_another_name': 'Pick another name.',
        'cc_r_pick_existing': 'Pick one of the saved logins.',
        'cc_r_resave_while_active': 'Save this login again while that account is the one signed in.',
        'cc_r_restore_from_backup': 'Put the previous file back from the backups folder.',
        'cc_r_save_current': 'Save the login of the account signed in now, so that it has one of its own.',
        'cc_r_save_now': 'Save it now: that brings the saved login back in step.',
        'cc_r_save_repairs_org': 'Saving the login again puts the organization back where it belongs.',
        'cc_r_sign_in': 'Run `claude` once and sign in.',
        'cc_r_sign_in_then_save': 'Sign in with that account, then save its login again.',
        'cc_r_switch_and_save': 'Switch to that account and save it again.',
        'cc_r_try_again': 'Try again.',
        'cc_r_try_again_soon': 'Try again in a moment.',
        'cc_r_try_later': 'Try again later: this one is not about your credentials.',
        'cc_r_wait_a_few_minutes': 'Wait a few minutes before asking again.',
        # how sure we are that this profile is the live account
        'cc_why_same_refresh': 'same refresh token as the live credentials',
        'cc_why_same_org_live': 'same organization as the live credentials',
        'cc_why_same_org_cache': 'same organization as the identity cache',
        # what was tried, when none of them worked
        'cc_try_refresh_print': 'the refresh token fingerprint',
        'cc_try_no_refresh_print': 'the refresh token fingerprint, which is missing',
        'cc_try_org_live': 'the organization in the live credentials',
        'cc_try_no_org_live': 'the organization in the live credentials, which is missing',
        'cc_try_org_cache': 'the organization in the identity cache',
        'cc_try_no_org_cache': 'the organization in the identity cache, which is missing',
        'cc_try_live_unreadable': 'the live credentials, which could not be read',
        'cc_try_org_server': 'the organization the server named for this login',
        # refusals
        'cc_e_bad_name': 'Letters, digits, space, dot, hyphen and underscore, up to 41 characters.',
        'cc_e_no_live_token': 'The live credentials carry no access token.',
        'cc_e_save_other_account': 'Not saved: the account signed in now is not the one this saved login belongs to, and saving would overwrite it with another account.',
        'cc_e_save_unproven': 'Not saved: I could not confirm which account is signed in now, and a wrong guess would overwrite this saved login with another account. Try again in a few minutes; if Claude Code has been idle for hours, run one command in it first.',
        'cc_e_save_older': 'Not saved: the login in use is an earlier state of this saved login, and saving would put it back over the later one.',
        # the window
        'cc_ui_switch': 'Switch',
        'cc_ui_close': 'Close',
        'cc_ui_snapshot_saved': 'Login saved on {when}. It is now in step with the one in use.',
        'cc_ui_switch_to': 'Switch to {name}',
        'cc_j_no_subscription': 'The subscription on {email} is not active any more, so Claude will not renew this login. Switching to it would leave Claude Code asking you to sign in at your next command.',
        'cc_r_renew_or_pick_other': 'Renew the subscription, or switch to another account.',
        'cc_ui_checking': 'Checking the credentials…',
        'cc_ui_saving_out': 'Saving the account you are leaving…',
        'cc_ui_switching': 'Switching…',
        'cc_ui_proceed': 'Switch anyway',
        'cc_ui_now_widget': 'Widget now showing: {name}',
        'cc_ui_verdict_good': 'Usable',
        'cc_ui_verdict_bad': 'Not usable',
        'cc_ui_verdict_unknown': 'Cannot tell',
        'cc_cli_uses': 'For this account the widget uses the saved login "{name}".',
        'cc_cli_saved_into': 'This account already has a saved login, "{name}": it was saved there.',
        'cc_cli_force': 'To switch anyway: claude-account.ps1 switch "{name}" -Force',
        'cc_cli_incoherent': 'The credentials file names the organization of one account while its tokens belong to another.',
        'cc_cli_synced': 'The saved login "{name}" is now in step with the one in use.',
        'cc_cli_usage': 'Usage: --cc list | save NAME | switch NAME [--force] | verify NAME | resolve NAME | sync | doctor, with --quiet for one line and --out FILE for the output.',
        'cc_cli_failed': 'The command failed; the reason is in widget.log.',
        'cc_cli_in_step': 'The saved login "{name}" is already in step with the one in use.',
        'cc_cli_unlisted': 'The account in use has no saved login yet: save it once, choosing its name.',
        'cc_cli_not_synced': 'The saved login "{name}" was left as it is: the login in use is one it had already moved past.',
        'cc_cli_not_written': 'The saved login "{name}" could not be brought in step. Run the same command again.',
        'cc_cli_sync_unverified': 'The saved login "{name}" was written, but it does not read back as the one in use. Run the same command again.',
        # the renewal and the check of a saved login (2026-09-30)
        'cc_j_renewed': 'The saved login was renewed: it works, and it is good until {until}.',
        'cc_j_renewed_no_date': 'The saved login was renewed: it works.',
        'cc_j_renew_unidentified': 'I cannot tell which account Claude Code is signed in to right now, so I did not renew the saved login of {name}: it could be an earlier copy of the login in use.',
        'cc_j_renew_refused': 'The server no longer accepts the saved login of {name}: switching to it would sign Claude Code out.',
        'cc_j_renew_refused_before': 'The server refused this saved login on {when}.',
        'cc_j_renew_in_use': 'This is the login Claude Code is using: it is not renewed from here.',
        'cc_j_renew_account_in_use': 'Claude Code is signed in to this account: its saved login is not renewed from here, because its token may be one Claude Code has already replaced.',
        'cc_j_renew_moved': 'The saved login of {name} changed while I was renewing it, so I changed nothing.',
        'cc_j_renew_busy': 'Another switch or check of a saved login was already under way on this computer, so I changed nothing.',
        'cc_j_renew_live_refused': 'The server refuses the login Claude Code is using right now, so I cannot tell whose it is, and I did not renew the saved login of {name}.',
        'cc_j_renew_same_signin': 'The saved login of {name} holds an earlier token of the login Claude Code is using now: it would sign Claude Code out, so it is not used.',
        'cc_j_renew_signin_unknown': 'The saved login of {name} has no sign-in date and the server has never confirmed its account: it could be an earlier token of the login Claude Code is using, so it is not used.',
        'cc_j_renew_live_undated': 'The login Claude Code is using has no sign-in date, and the server has never confirmed the account of the saved login of {name}: I cannot tell whether it is an earlier token of that login, so it is not used.',
        'cc_j_renew_installing': 'An update of the widget is being installed, so I changed nothing: try again once it is done.',
        'cc_j_label_contradicted': 'This saved login holds the same tokens as the saved login {other}, whose account the server has confirmed: its own label is wrong, so it is not used.',
        'cc_j_renew_not_kept': 'The server renewed the saved login of {name}, but I could not make sure its new tokens were saved, and the old ones no longer work.',
        'cc_j_renew_other': 'The server refused the request ({error}, HTTP {code}), not the login.',
        'cc_j_in_use_renews': 'In use by Claude Code, which renews it at its next command: there is nothing to check it with right now.',
        'cc_j_in_use_refused': 'The server refused the login Claude Code is using.',
        'cc_j_verified_in_use': 'In use by Claude Code, and it works.',
        'cc_r_login_again': 'Sign in to that account with /login in Claude Code: the widget saves the new login by itself.',
        'cc_ui_verify': 'Verify',
        'cc_ui_verify_tip': 'Renews the saved login now, to be sure the server still accepts it. The login Claude Code is using is checked without renewing it.',
        'cc_ui_verifying': 'Checking…',
        'cc_ui_renewing': 'Renewing the saved login, to be sure it works…',
        'cc_ui_unverified_risk': 'Switching without the check writes the login as it was saved: if the server no longer accepts it, Claude Code will ask you to sign in.',
        'cc_ui_st_in_use': 'In use by Claude Code on this computer',
        'cc_ui_st_in_use_ok': 'In use by Claude Code on this computer · checked {when}',
        'cc_ui_st_saved': 'Saved login · good until {until}',
        'cc_ui_st_saved_no_date': 'Saved login',
        'cc_ui_st_verified': 'Verified {when} · good until {until}',
        'cc_ui_st_verified_no_date': 'Verified {when}',
        'cc_ui_st_refused': 'Refused by the server {when}: sign in again with /login',
        'cc_ui_st_bad': 'Not usable: {why}',
        'cc_ui_st_unverified': 'Not verified {when}: {why}',
        'cc_ui_when_today': 'at {time}',
        'cc_ui_when_day': 'on {day} at {time}',
        'cc_ui_day': '{d}/{m}',
    },
    'it': {
        'cc_j_already_active': 'Claude Code è già autenticato come {name}.',
        'cc_j_answered': 'Claude ha risposto.',
        'cc_j_200_not_data': 'Claude ha risposto, ma con una pagina invece che con i dati.',
        'cc_j_403_page': 'Claude ha risposto 403 con una pagina invece che con i dati: è il filtro davanti al sito, e di queste credenziali non dice niente.',
        'cc_j_refused_401': 'Claude ha rifiutato queste credenziali (401).',
        'cc_j_refused_403': 'Claude ha rifiutato queste credenziali (403, risposta dell’API).',
        'cc_j_archive_failed': 'Non sono riuscito ad archiviarlo: {why}',
        'cc_j_archived': '{name} è archiviato.',
        'cc_j_bad_name': '"{name}" non è un nome che una cartella possa avere.',
        'cc_j_not_checked_stale': 'Non verificato su Claude adesso, ed è normale per un account con cui non sei autenticato. Il cambio usa il rinnovo di questo accesso salvato, valido fino al {renewal}.',
        'cc_j_checked_alive': 'Verificato: le credenziali funzionano, e sono di {email}.',
        'cc_j_file_corrupt': 'Questo file non è un JSON valido: {path}',
        'cc_j_file_missing': 'Questo file non c’è: {path}',
        'cc_j_file_unreadable': 'Non riesco a leggere {path}: {why}',
        'cc_j_live_no_email': 'L’email non è ancora nella cache di identità.',
        'cc_j_live_no_org': 'Le credenziali in uso non indicano l’organizzazione: è lo stato normale subito dopo un accesso.',
        'cc_j_live_no_token': 'Le credenziali in uso non hanno un token di accesso.',
        'cc_j_live_ok': 'Le credenziali in uso sono leggibili e complete.',
        'cc_j_live_unidentified': 'Non riesco a capire con quale account è entrato Claude Code in questo momento, quindi non ho cambiato niente: il cambio avrebbe potuto scrivere un accesso più vecchio sopra quello appena fatto.',
        'cc_j_live_moving': 'Claude Code stava riscrivendo il suo accesso mentre cambiavo account, quindi non ho cambiato niente.',
        'cc_r_identify_live': 'Riprova fra qualche minuto. Se Claude Code è fermo da ore, lancia prima un comando, così rinnova il suo accesso.',
        'cc_j_name_taken': 'Esiste già un accesso salvato che si chiama "{name}".',
        'cc_j_no_access': 'Nessun token di accesso.',
        'cc_j_no_answer': 'Nessuna risposta da Claude.',
        'cc_j_no_block': 'Questo accesso salvato non contiene credenziali.',
        'cc_j_no_org': 'Nessuna organizzazione: l’accesso salvato è nel formato vecchio.',
        'cc_j_no_refresh': 'Nessun token di rinnovo: non potrà rinnovarsi da solo.',
        'cc_j_no_refresh_expiry_access_alive': 'La data di rinnovo non è registrata, ma il token di accesso vale fino al {when}.',
        'cc_j_no_refresh_expiry_access_dead': 'La data di rinnovo non è registrata e il token di accesso è scaduto il {when}. Il token di rinnovo c’è e potrebbe funzionare ancora.',
        'cc_j_no_such_profile': 'Non esiste un accesso salvato che si chiama "{name}". Salvati: {known}.',
        'cc_j_other_account': 'Quelle credenziali funzionano, ma sono di {email}.',
        'cc_j_outgoing_not_saved': 'Non sono riuscito a salvare l’account che stai lasciando: {why}',
        'cc_j_profile_outdated': 'Questo accesso salvato è indietro: il {when} l’account portava già un altro token di rinnovo.',
        'cc_j_rate_limited': 'Claude ha chiesto di rallentare.',
        'cc_j_refresh_expired': 'Il rinnovo è scaduto il {when}.',
        'cc_j_refresh_soon': 'Il rinnovo scade il {when}, fra meno di tre giorni.',
        'cc_j_rename_failed': 'Non sono riuscito a rinominarlo: {why}',
        'cc_j_renamed': '"{old}" adesso si chiama "{new}".',
        'cc_j_renamed_not_inside': 'La cartella è stata rinominata, ma il nome dentro il file è rimasto quello vecchio.',
        'cc_j_server_error': 'Claude ha un problema suo (HTTP {code}).',
        'cc_j_snapshot_behind': 'È l’account che stai usando, e funziona. Il suo accesso salvato, del {saved}, è indietro.',
        'cc_j_switched': 'Claude Code adesso è autenticato come {name}.',
        'cc_j_unexpected_code': 'Risposta inattesa da Claude (HTTP {code}).',
        'cc_j_unrecognised': 'Nessun accesso salvato corrisponde al login su questo computer. Ho provato: {tried}.',
        'cc_j_usable': 'Utilizzabile.',
        'cc_j_write_unverified': 'Non ho potuto verificare ciò che è stato scritto. Il file precedente è in {backups}.',
        'cc_r_applies_at_once': 'Vale subito e per tutte le chat già aperte. Non serve chiudere né riaprire niente.',
        'cc_r_archive_is_reversible': 'Non è stato distrutto niente: sta in {where}, e rispostando la cartella torna nell’elenco.',
        'cc_r_check_connection': 'Controlla la connessione.',
        'cc_r_check_permissions': 'Controlla chi può leggere quel file.',
        'cc_r_close_what_uses_it': 'Chiudi ciò che sta usando quella cartella.',
        'cc_r_email_is_a_label': 'L’email è solo un’etichetta: un account si riconosce dalla sua organizzazione.',
        'cc_r_from_backup': 'Recuperalo dalla cartella delle copie.',
        'cc_r_nothing_to_do': 'Non c’è niente da fare.',
        'cc_r_pick_another_name': 'Scegli un altro nome.',
        'cc_r_pick_existing': 'Scegli uno degli accessi salvati.',
        'cc_r_resave_while_active': 'Salva di nuovo questo accesso mentre quell’account è quello autenticato.',
        'cc_r_restore_from_backup': 'Rimetti il file precedente dalla cartella delle copie.',
        'cc_r_save_current': 'Salva l’accesso dell’account autenticato adesso, così ne avrà uno suo.',
        'cc_r_save_now': 'Salvalo adesso: rimette in pari l’accesso salvato.',
        'cc_r_save_repairs_org': 'Salvare di nuovo l’accesso rimette a posto l’organizzazione.',
        'cc_r_sign_in': 'Esegui `claude` una volta e accedi.',
        'cc_r_sign_in_then_save': 'Accedi con quell’account, poi salva di nuovo il suo accesso.',
        'cc_r_switch_and_save': 'Passa a quell’account e salvalo di nuovo.',
        'cc_r_try_again': 'Riprova.',
        'cc_r_try_again_soon': 'Riprova fra poco.',
        'cc_r_try_later': 'Riprova più tardi: questo non dipende dalle tue credenziali.',
        'cc_r_wait_a_few_minutes': 'Aspetta qualche minuto prima di richiedere.',
        'cc_why_same_refresh': 'stesso token di rinnovo delle credenziali in uso',
        'cc_why_same_org_live': 'stessa organizzazione delle credenziali in uso',
        'cc_why_same_org_cache': 'stessa organizzazione della cache di identità',
        'cc_try_refresh_print': 'l’impronta del token di rinnovo',
        'cc_try_no_refresh_print': 'l’impronta del token di rinnovo, che manca',
        'cc_try_org_live': 'l’organizzazione nelle credenziali in uso',
        'cc_try_no_org_live': 'l’organizzazione nelle credenziali in uso, che manca',
        'cc_try_org_cache': 'l’organizzazione nella cache di identità',
        'cc_try_no_org_cache': 'l’organizzazione nella cache di identità, che manca',
        'cc_try_live_unreadable': 'le credenziali in uso, che non si leggono',
        'cc_try_org_server': 'l’organizzazione che il server ha indicato per questo login',
        'cc_e_bad_name': 'Lettere, numeri, spazio, punto, trattino e trattino basso, fino a 41 caratteri.',
        'cc_e_no_live_token': 'Le credenziali in uso non hanno un token di accesso.',
        'cc_e_save_other_account': 'Non salvato: l’account autenticato adesso non è quello a cui appartiene questo accesso salvato, e salvare lo sovrascriverebbe con un altro account.',
        'cc_e_save_unproven': 'Non salvato: non ho potuto confermare quale account è autenticato adesso, e sbagliando sovrascriverei questo accesso salvato con un altro account. Riprova fra qualche minuto; se Claude Code è fermo da ore, lancia prima un comando.',
        'cc_e_save_older': 'Non salvato: il login in uso è uno stato precedente di questo accesso salvato, e salvando lo si rimetterebbe sopra quello più recente.',
        'cc_ui_switch': 'Passa',
        'cc_ui_close': 'Chiudi',
        'cc_ui_snapshot_saved': 'Accesso salvato il {when}. Adesso è in pari con quello in uso.',
        'cc_ui_switch_to': 'Passa a {name}',
        'cc_j_no_subscription': 'L’abbonamento di {email} non è più attivo, quindi Claude non rinnoverà questo accesso. Passando a questo account, Claude Code ti chiederebbe di accedere al comando successivo.',
        'cc_r_renew_or_pick_other': 'Rinnova l’abbonamento, oppure passa a un altro account.',
        'cc_ui_checking': 'Verifico le credenziali…',
        'cc_ui_saving_out': 'Salvo l’account che stai lasciando…',
        'cc_ui_switching': 'Cambio account in corso…',
        'cc_ui_proceed': 'Passa lo stesso',
        'cc_ui_now_widget': 'Il widget ora mostra: {name}',
        'cc_ui_verdict_good': 'Utilizzabile',
        'cc_ui_verdict_bad': 'Non utilizzabile',
        'cc_ui_verdict_unknown': 'Non verificabile',
        'cc_cli_uses': 'Per questo account il widget usa l’accesso salvato "{name}".',
        'cc_cli_saved_into': 'Questo account ha già un accesso salvato, "{name}": è stato salvato lì.',
        'cc_cli_force': 'Per passare lo stesso: claude-account.ps1 switch "{name}" -Force',
        'cc_cli_incoherent': 'Il file delle credenziali indica l’organizzazione di un account, ma i suoi token sono di un altro.',
        'cc_cli_synced': 'L’accesso salvato "{name}" adesso è in pari con quello in uso.',
        'cc_cli_usage': 'Uso: --cc list | save NOME | switch NOME [--force] | verify NOME | resolve NOME | sync | doctor, con --quiet per una riga sola e --out FILE per l’uscita.',
        'cc_cli_failed': 'Il comando non è riuscito; il motivo è in widget.log.',
        'cc_cli_in_step': 'L’accesso salvato "{name}" è già in pari con quello in uso.',
        'cc_cli_unlisted': 'L’account in uso non ha ancora un accesso salvato: salvalo una volta, scegliendo tu il nome.',
        'cc_cli_not_synced': 'L’accesso salvato "{name}" è rimasto com’era: il login in uso è uno stato che aveva già superato.',
        'cc_cli_not_written': 'Non è stato possibile rimettere in pari l’accesso salvato "{name}". Rilancia lo stesso comando.',
        'cc_cli_sync_unverified': 'L’accesso salvato "{name}" è stato scritto, ma non si rilegge uguale a quello in uso. Rilancia lo stesso comando.',
        # il rinnovo e la verifica di un accesso salvato (30/9/2026)
        'cc_j_renewed': 'Accesso salvato rinnovato: funziona, ed è valido fino al {until}.',
        'cc_j_renewed_no_date': 'Accesso salvato rinnovato: funziona.',
        'cc_j_renew_unidentified': 'Non riesco a capire con quale account è entrato Claude Code in questo momento, quindi non ho rinnovato l’accesso salvato di {name}: potrebbe essere una copia precedente del login in uso.',
        'cc_j_renew_refused': 'Il server non accetta più l’accesso salvato di {name}: passarci farebbe uscire Claude Code.',
        'cc_j_renew_refused_before': 'Il server ha rifiutato questo accesso salvato il {when}.',
        'cc_j_renew_in_use': 'È il login che Claude Code sta usando: da qui non si rinnova.',
        'cc_j_renew_account_in_use': 'Claude Code è entrato con questo account: il suo accesso salvato non si rinnova da qui, perché il suo token potrebbe essere uno che Claude Code ha già sostituito.',
        'cc_j_renew_moved': 'L’accesso salvato di {name} è cambiato mentre lo rinnovavo, quindi non ho cambiato niente.',
        'cc_j_renew_busy': 'Su questo computer era già in corso un altro passaggio o una verifica di un accesso salvato, quindi non ho cambiato niente.',
        'cc_j_renew_live_refused': 'Il server rifiuta il login che Claude Code sta usando in questo momento, quindi non posso capire di chi sia, e non ho rinnovato l’accesso salvato di {name}.',
        'cc_j_renew_same_signin': 'L’accesso salvato di {name} contiene un token precedente del login che Claude Code sta usando: farebbe uscire Claude Code, quindi non lo uso.',
        'cc_j_renew_signin_unknown': 'L’accesso salvato di {name} non ha la data di accesso e il server non ne ha mai confermato l’account: potrebbe essere un token precedente del login che Claude Code sta usando, quindi non lo uso.',
        'cc_j_renew_live_undated': 'Il login che Claude Code sta usando non ha la data di accesso, e il server non ha mai confermato l’account dell’accesso salvato di {name}: non posso escludere che sia un token precedente di quel login, quindi non lo uso.',
        'cc_j_renew_installing': 'Si sta installando un aggiornamento del widget, quindi non ho cambiato niente: riprova quando ha finito.',
        'cc_j_label_contradicted': 'Questo accesso salvato contiene gli stessi token dell’accesso salvato {other}, il cui account è stato confermato dal server: la sua etichetta è sbagliata, quindi non lo uso.',
        'cc_j_renew_not_kept': 'Il server ha rinnovato l’accesso salvato di {name}, ma non ho potuto assicurarmi che i token nuovi fossero salvati, e quelli vecchi non funzionano più.',
        'cc_j_renew_other': 'Il server ha rifiutato la richiesta ({error}, HTTP {code}), non l’accesso.',
        'cc_j_in_use_renews': 'In uso da Claude Code, che lo rinnova al prossimo comando: adesso non c’è niente con cui verificarlo.',
        'cc_j_in_use_refused': 'Il server ha rifiutato il login che Claude Code sta usando.',
        'cc_j_verified_in_use': 'In uso da Claude Code, e funziona.',
        'cc_r_login_again': 'Entra in quell’account con /login in Claude Code: il widget salva da solo il nuovo accesso.',
        'cc_ui_verify': 'Verifica',
        'cc_ui_verify_tip': 'Rinnova adesso l’accesso salvato, per essere sicuri che il server lo accetti ancora. Il login che Claude Code sta usando viene controllato senza rinnovarlo.',
        'cc_ui_verifying': 'Verifico…',
        'cc_ui_renewing': 'Rinnovo l’accesso salvato, per essere sicuro che funzioni…',
        'cc_ui_unverified_risk': 'Passando senza la verifica scrivo l’accesso così com’è salvato: se il server non lo accetta più, Claude Code ti chiederà di rientrare.',
        'cc_ui_st_in_use': 'In uso da Claude Code su questo computer',
        'cc_ui_st_in_use_ok': 'In uso da Claude Code su questo computer · verificato {when}',
        'cc_ui_st_saved': 'Accesso salvato · valido fino al {until}',
        'cc_ui_st_saved_no_date': 'Accesso salvato',
        'cc_ui_st_verified': 'Verificato {when} · valido fino al {until}',
        'cc_ui_st_verified_no_date': 'Verificato {when}',
        'cc_ui_st_refused': 'Rifiutato dal server {when}: entra di nuovo con /login',
        'cc_ui_st_bad': 'Non utilizzabile: {why}',
        'cc_ui_st_unverified': 'Non verificato {when}: {why}',
        'cc_ui_when_today': 'alle {time}',
        'cc_ui_when_day': 'il {day} alle {time}',
        'cc_ui_day': '{d}/{m}',
    },
    'ja': {
        'cc_j_already_active': 'Claude Code はすでに {name} としてサインインしています。',
        'cc_j_answered': 'Claude が応答しました。',
        'cc_j_200_not_data': 'Claude は応答しましたが、データではなくページを返しました。',
        'cc_j_403_page': 'Claude は 403 をデータではなくページで返しました。サイトの手前のフィルターによるもので、この認証情報については何も示していません。',
        'cc_j_refused_401': 'Claude がこの認証情報を拒否しました (401)。',
        'cc_j_refused_403': 'Claude がこの認証情報を拒否しました (403、API 自身からの応答)。',
        'cc_j_archive_failed': 'アーカイブできませんでした: {why}',
        'cc_j_archived': '{name} をアーカイブしました。',
        'cc_j_bad_name': '「{name}」はフォルダー名として使えません。',
        'cc_j_not_checked_stale': '今は Claude に確認していません。サインインしていないアカウントでは普通のことです。切り替えに使うのはこの保存済みログインの更新有効期限で、{renewal} まで有効です。',
        'cc_j_checked_alive': '確認しました。認証情報は有効で、{email} のものです。',
        'cc_j_file_corrupt': 'このファイルは正しい JSON ではありません: {path}',
        'cc_j_file_missing': 'このファイルがありません: {path}',
        'cc_j_file_unreadable': '{path} を読み取れません: {why}',
        'cc_j_live_no_email': 'メールアドレスはまだ識別キャッシュにありません。',
        'cc_j_live_no_org': '現在の認証情報に組織がありません。サインイン直後の通常の状態です。',
        'cc_j_live_no_token': '現在の認証情報にアクセストークンがありません。',
        'cc_j_live_ok': '現在の認証情報は読み取れて、内容もそろっています。',
        'cc_j_live_unidentified': 'Claude Code が今どのアカウントでサインインしているか確認できないため、何も変更していません。切り替えると、今行ったばかりのログインの上に古いログインを書き込むおそれがありました。',
        'cc_j_live_moving': '切り替えの途中で Claude Code がログイン情報を書き換えていたため、何も変更していません。',
        'cc_r_identify_live': '数分後にもう一度お試しください。Claude Code を何時間も使っていない場合は、先に何かコマンドを実行して、ログインを更新させてください。',
        'cc_j_name_taken': '「{name}」という名前の保存済みログインはすでにあります。',
        'cc_j_no_access': 'アクセストークンがありません。',
        'cc_j_no_answer': 'Claude から応答がありません。',
        'cc_j_no_block': 'この保存済みログインに認証情報が入っていません。',
        'cc_j_no_org': '組織がありません。古い形式の保存済みログインです。',
        'cc_j_no_refresh': '更新トークンがないため、自動で更新できません。',
        'cc_j_no_refresh_expiry_access_alive': '更新期限は記録されていませんが、アクセストークンは {when} まで有効です。',
        'cc_j_no_refresh_expiry_access_dead': '更新期限が記録されておらず、アクセストークンも {when} に期限切れです。更新トークンは残っており、まだ使える可能性があります。',
        'cc_j_no_such_profile': '「{name}」という保存済みログインはありません。保存済み: {known}。',
        'cc_j_other_account': 'その認証情報は有効ですが、{email} のものです。',
        'cc_j_outgoing_not_saved': '切り替え元のアカウントを保存できませんでした: {why}',
        'cc_j_profile_outdated': 'この保存済みログインは古くなっています。{when} の時点でアカウントはすでに別の更新トークンを持っていました。',
        'cc_j_rate_limited': 'Claude から速度を落とすよう求められました。',
        'cc_j_refresh_expired': '更新期限が {when} に切れました。',
        'cc_j_refresh_soon': '更新期限は {when}、3 日を切っています。',
        'cc_j_rename_failed': '名前を変更できませんでした: {why}',
        'cc_j_renamed': '「{old}」は「{new}」になりました。',
        'cc_j_renamed_not_inside': 'フォルダー名は変わりましたが、ファイルの中の名前は古いままです。',
        'cc_j_server_error': 'Claude 側の問題です (HTTP {code})。',
        'cc_j_snapshot_behind': '今使っているアカウントで、動作しています。{saved} に保存したログインが古いだけです。',
        'cc_j_switched': 'Claude Code は {name} としてサインインしました。',
        'cc_j_unexpected_code': 'Claude から予期しない応答です (HTTP {code})。',
        'cc_j_unrecognised': 'このコンピューターのログインに一致する保存済みログインがありません。試したもの: {tried}。',
        'cc_j_usable': '使用できます。',
        'cc_j_write_unverified': '書き込み結果を確認できませんでした。直前のファイルは {backups} にあります。',
        'cc_r_applies_at_once': 'すぐに、開いているすべてのチャットに適用されます。閉じたり開き直したりする必要はありません。',
        'cc_r_archive_is_reversible': '何も削除していません。{where} にあり、フォルダーを戻せば一覧に戻ります。',
        'cc_r_check_connection': '接続を確認してください。',
        'cc_r_check_permissions': 'そのファイルの読み取り権限を確認してください。',
        'cc_r_close_what_uses_it': 'そのフォルダーを使っているものを閉じてください。',
        'cc_r_email_is_a_label': 'メールアドレスはラベルにすぎません。アカウントは組織で識別されます。',
        'cc_r_from_backup': 'バックアップのフォルダーから復元してください。',
        'cc_r_nothing_to_do': '何もする必要はありません。',
        'cc_r_pick_another_name': '別の名前にしてください。',
        'cc_r_pick_existing': '保存済みのログインから選んでください。',
        'cc_r_resave_while_active': 'そのアカウントでサインインしている間に、このログインを保存し直してください。',
        'cc_r_restore_from_backup': 'バックアップのフォルダーから直前のファイルを戻してください。',
        'cc_r_save_current': '今サインインしているアカウントのログインを保存してください。',
        'cc_r_save_now': '今すぐ保存してください。保存済みのログインが最新になります。',
        'cc_r_save_repairs_org': 'ログインを保存し直すと組織が元に戻ります。',
        'cc_r_sign_in': '`claude` を一度実行してサインインしてください。',
        'cc_r_sign_in_then_save': 'そのアカウントでサインインしてから、ログインを保存し直してください。',
        'cc_r_switch_and_save': 'そのアカウントに切り替えて、保存し直してください。',
        'cc_r_try_again': 'もう一度試してください。',
        'cc_r_try_again_soon': '少し待ってから試してください。',
        'cc_r_try_later': '後で試してください。認証情報の問題ではありません。',
        'cc_r_wait_a_few_minutes': '数分待ってから試してください。',
        'cc_why_same_refresh': '現在の認証情報と同じ更新トークン',
        'cc_why_same_org_live': '現在の認証情報と同じ組織',
        'cc_why_same_org_cache': '識別キャッシュと同じ組織',
        'cc_try_refresh_print': '更新トークンの指紋',
        'cc_try_no_refresh_print': '更新トークンの指紋 (ありません)',
        'cc_try_org_live': '現在の認証情報の組織',
        'cc_try_no_org_live': '現在の認証情報の組織 (ありません)',
        'cc_try_org_cache': '識別キャッシュの組織',
        'cc_try_no_org_cache': '識別キャッシュの組織 (ありません)',
        'cc_try_live_unreadable': '現在の認証情報 (読み取れませんでした)',
        'cc_try_org_server': 'サーバーがこのログインについて示した組織',
        'cc_e_bad_name': '英数字、スペース、ピリオド、ハイフン、アンダースコアで 41 文字までです。',
        'cc_e_no_live_token': '現在の認証情報にアクセストークンがありません。',
        'cc_e_save_other_account': '保存していません。今サインインしているアカウントはこの保存済みログインのアカウントではなく、保存すると別のアカウントで上書きしてしまいます。',
        'cc_e_save_unproven': '保存していません。今どのアカウントでサインインしているか確認できず、誤るとこの保存済みログインを別のアカウントで上書きしてしまいます。数分後にもう一度お試しください。Claude Code を何時間も使っていない場合は、先に何かコマンドを実行してください。',
        'cc_e_save_older': '保存していません。使用中のログインはこの保存済みログインの以前の状態で、保存すると新しい状態の上に古い状態を戻してしまいます。',
        'cc_ui_switch': '切り替え',
        'cc_ui_close': '閉じる',
        'cc_ui_snapshot_saved': '{when} にログインを保存しました。現在のログインと一致しています。',
        'cc_ui_switch_to': '{name} に切り替え',
        'cc_j_no_subscription': '{email} \u306e\u30b5\u30d6\u30b9\u30af\u30ea\u30d7\u30b7\u30e7\u30f3\u304c\u6709\u52b9\u3067\u306f\u306a\u3044\u305f\u3081\u3001\u3053\u306e\u30ed\u30b0\u30a4\u30f3\u306f\u66f4\u65b0\u3055\u308c\u307e\u305b\u3093\u3002\u5207\u308a\u66ff\u3048\u308b\u3068\u3001\u6b21\u306e\u30b3\u30de\u30f3\u30c9\u3067 Claude Code \u304c\u30b5\u30a4\u30f3\u30a4\u30f3\u3092\u6c42\u3081\u307e\u3059\u3002',
        'cc_r_renew_or_pick_other': '\u30b5\u30d6\u30b9\u30af\u30ea\u30d7\u30b7\u30e7\u30f3\u3092\u66f4\u65b0\u3059\u308b\u304b\u3001\u5225\u306e\u30a2\u30ab\u30a6\u30f3\u30c8\u306b\u5207\u308a\u66ff\u3048\u3066\u304f\u3060\u3055\u3044\u3002',
        'cc_ui_checking': '認証情報を確認しています…',
        'cc_ui_saving_out': '切り替え元のアカウントを保存しています…',
        'cc_ui_switching': '切り替えています…',
        'cc_ui_proceed': 'このまま切り替える',
        'cc_ui_now_widget': 'ウィジェットの表示: {name}',
        'cc_ui_verdict_good': '使用できます',
        'cc_ui_verdict_bad': '使用できません',
        'cc_ui_verdict_unknown': '判断できません',
        'cc_cli_uses': 'このアカウントには、ウィジェットは保存済みのログイン「{name}」を使います。',
        'cc_cli_saved_into': 'このアカウントには保存済みのログイン「{name}」があるため、そこに保存しました。',
        'cc_cli_force': 'それでも切り替える場合: claude-account.ps1 switch "{name}" -Force',
        'cc_cli_incoherent': '認証情報ファイルの組織と、トークンの持ち主のアカウントが一致しません。',
        'cc_cli_synced': '保存済みのログイン「{name}」を使用中のログインと同じ状態にしました。',
        'cc_cli_usage': '使い方: --cc list | save 名前 | switch 名前 [--force] | verify 名前 | resolve 名前 | sync | doctor。--quiet で1行、--out FILE で出力先を指定します。',
        'cc_cli_failed': 'コマンドが失敗しました。理由は widget.log に記録されています。',
        'cc_cli_in_step': '保存済みのログイン「{name}」は、すでに使用中のログインと同じ状態です。',
        'cc_cli_unlisted': '使用中のアカウントには、まだ保存済みのログインがありません。名前を決めて一度保存してください。',
        'cc_cli_not_synced': '使用中のログインは保存済みのログイン「{name}」が以前に持っていた状態のため、そのままにしました。',
        'cc_cli_not_written': '保存済みのログイン「{name}」を使用中のログインと同じ状態にできませんでした。同じコマンドをもう一度実行してください。',
        'cc_cli_sync_unverified': '保存済みのログイン「{name}」を書き込みましたが、読み直すと使用中のログインと一致しません。同じコマンドをもう一度実行してください。',
        # 保存済みログインの更新と確認（2026-09-30）
        'cc_j_renewed': '保存済みログインを更新しました。有効で、{until} まで使えます。',
        'cc_j_renewed_no_date': '保存済みログインを更新しました。有効です。',
        'cc_j_renew_unidentified': 'Claude Code が今どのアカウントでサインインしているか確認できないため、{name} の保存済みログインは更新していません。使用中のログインの以前のコピーかもしれません。',
        'cc_j_renew_refused': 'サーバーは {name} の保存済みログインをもう受け付けません。切り替えると Claude Code がサインアウトされます。',
        'cc_j_renew_refused_before': 'サーバーは {when} にこの保存済みログインを拒否しました。',
        'cc_j_renew_in_use': 'Claude Code が使用中のログインのため、ここからは更新しません。',
        'cc_j_renew_account_in_use': 'Claude Code はこのアカウントでサインイン中です。保存済みログインのトークンは Claude Code がすでに置き換えたものかもしれないため、ここからは更新しません。',
        'cc_j_renew_moved': '{name} の保存済みログインが更新中に変わったため、何も変更していません。',
        'cc_j_renew_busy': 'このPCで別の切り替えか保存済みログインの確認がすでに進行中だったため、何も変更していません。',
        'cc_j_renew_live_refused': 'サーバーは Claude Code が今使用中のログインを拒否しているため、どのアカウントのものか確認できず、{name} の保存済みログインは更新していません。',
        'cc_j_renew_same_signin': '{name} の保存済みログインには、Claude Code が今使っているログインの以前のトークンが入っています。使うと Claude Code がサインアウトされるため、使いません。',
        'cc_j_renew_signin_unknown': '{name} の保存済みログインにはサインイン日がなく、アカウントもサーバーで確認されていません。Claude Code が今使っているログインの以前のトークンかもしれないため、使用しません。',
        'cc_j_renew_live_undated': 'Claude Code が今使っているログインにはサインイン日がなく、{name} の保存済みログインのアカウントもサーバーで確認されていません。そのログインの以前のトークンでないとは言えないため、使用しません。',
        'cc_j_renew_installing': 'ウィジェットの更新をインストールしているため、何も変更していません。完了してからもう一度お試しください。',
        'cc_j_label_contradicted': 'この保存済みログインには、サーバーでアカウントが確認された保存済みログイン {other} と同じトークンが入っています。ラベルが間違っているため、使用しません。',
        'cc_j_renew_not_kept': 'サーバーは {name} の保存済みログインを更新しましたが、新しいトークンが保存されたか確認できませんでした。古いトークンはもう使えません。',
        'cc_j_renew_other': 'サーバーが拒否したのはリクエスト（{error}、HTTP {code}）で、ログインではありません。',
        'cc_j_in_use_renews': 'Claude Code が使用中で、次のコマンドで更新されます。今は確認に使えるものがありません。',
        'cc_j_in_use_refused': 'サーバーは Claude Code が使用中のログインを拒否しました。',
        'cc_j_verified_in_use': 'Claude Code が使用中で、有効です。',
        'cc_r_login_again': 'Claude Code で /login を実行してそのアカウントにサインインしてください。新しいログインはウィジェットが自動で保存します。',
        'cc_ui_verify': '確認',
        'cc_ui_verify_tip': '保存済みログインを今すぐ更新して、サーバーがまだ受け付けるか確かめます。Claude Code が使用中のログインは更新せずに確認します。',
        'cc_ui_verifying': '確認しています…',
        'cc_ui_renewing': '保存済みログインを更新して、使えるか確かめています…',
        'cc_ui_unverified_risk': '確認せずに切り替えると、保存されたままのログインを書き込みます。サーバーがもう受け付けない場合、Claude Code からサインインを求められます。',
        'cc_ui_st_in_use': 'このPCの Claude Code が使用中',
        'cc_ui_st_in_use_ok': 'このPCの Claude Code が使用中 · {when} に確認済み',
        'cc_ui_st_saved': '保存済みログイン · {until} まで有効',
        'cc_ui_st_saved_no_date': '保存済みログイン',
        'cc_ui_st_verified': '{when} に確認済み · {until} まで有効',
        'cc_ui_st_verified_no_date': '{when} に確認済み',
        'cc_ui_st_refused': '{when} にサーバーが拒否しました。/login でサインインし直してください',
        'cc_ui_st_bad': '使用できません: {why}',
        'cc_ui_st_unverified': '{when} は確認できませんでした: {why}',
        'cc_ui_when_today': '{time}',
        'cc_ui_when_day': '{day} {time}',
        'cc_ui_day': '{m}/{d}',
    },
    'pt-BR': {
        # o que é
        'cc_j_already_active': 'O Claude Code já está conectado como {name}.',
        'cc_j_answered': 'O Claude respondeu.',
        'cc_j_200_not_data': 'O Claude respondeu, mas com uma página em vez de dados.',
        'cc_j_403_page': 'O Claude respondeu 403 com uma página em vez de dados: é o filtro na frente do site, e isso não diz nada sobre estas credenciais.',
        'cc_j_refused_401': 'O Claude recusou estas credenciais (401).',
        'cc_j_refused_403': 'O Claude recusou estas credenciais (403, da própria API).',
        'cc_j_archive_failed': 'Não foi possível arquivar: {why}',
        'cc_j_archived': '{name} foi arquivado.',
        'cc_j_bad_name': '"{name}" não é um nome que uma pasta possa ter.',
        'cc_j_not_checked_stale': 'Não verificado com o Claude agora, o que é normal para uma conta em que você não está conectado. O que a troca usa é a renovação deste login salvo, válida até {renewal}.',
        'cc_j_checked_alive': 'Verificado: as credenciais funcionam e são de {email}.',
        'cc_j_file_corrupt': 'Este arquivo não é um JSON válido: {path}',
        'cc_j_file_missing': 'Este arquivo não existe: {path}',
        'cc_j_file_unreadable': 'Não consigo ler {path}: {why}',
        'cc_j_live_no_email': 'O e-mail ainda não está no cache de identidade.',
        'cc_j_live_no_org': 'As credenciais em uso não trazem a organização, o que é normal logo depois de entrar.',
        'cc_j_live_no_token': 'As credenciais em uso não trazem token de acesso.',
        'cc_j_live_ok': 'As credenciais em uso estão legíveis e completas.',
        'cc_j_live_unidentified': 'Não consigo saber com qual conta o Claude Code está conectado agora, então não mudei nada: uma troca poderia gravar um login mais antigo por cima do que acabou de ser feito.',
        'cc_j_live_moving': 'O Claude Code estava regravando o login dele enquanto eu fazia a troca, então não mudei nada.',
        'cc_r_identify_live': 'Tente de novo em alguns minutos. Se o Claude Code está parado há horas, execute um comando nele antes, para que ele renove o login.',
        'cc_j_name_taken': 'Já existe um login salvo chamado "{name}".',
        'cc_j_no_access': 'Sem token de acesso.',
        'cc_j_no_answer': 'Sem resposta do Claude.',
        'cc_j_no_block': 'Este login salvo não contém credenciais.',
        'cc_j_no_org': 'Sem organização: este login salvo está no formato antigo.',
        'cc_j_no_refresh': 'Sem token de renovação, então ele não consegue se renovar.',
        'cc_j_no_refresh_expiry_access_alive': 'A data da renovação não está registrada, mas o token de acesso vale até {when}.',
        'cc_j_no_refresh_expiry_access_dead': 'A data da renovação não está registrada e o token de acesso expirou em {when}. O token de renovação existe e talvez ainda funcione.',
        'cc_j_no_such_profile': 'Não existe login salvo chamado "{name}". Salvos: {known}.',
        'cc_j_other_account': 'Essas credenciais funcionam, mas pertencem a {email}.',
        'cc_j_outgoing_not_saved': 'Não consegui salvar a conta da qual você está saindo: {why}',
        'cc_j_profile_outdated': 'Este login salvo está atrasado: em {when} a conta já tinha outro token de renovação.',
        'cc_j_rate_limited': 'O Claude pediu para ir mais devagar.',
        'cc_j_refresh_expired': 'A renovação expirou em {when}.',
        'cc_j_refresh_soon': 'A renovação expira em {when}, em menos de três dias.',
        'cc_j_rename_failed': 'Não consegui renomear: {why}',
        'cc_j_renamed': '"{old}" agora se chama "{new}".',
        'cc_j_renamed_not_inside': 'A pasta foi renomeada, mas o nome dentro do arquivo ainda é o antigo.',
        'cc_j_server_error': 'O Claude está com um problema próprio (HTTP {code}).',
        'cc_j_snapshot_behind': 'Esta é a conta em uso e ela funciona. O login salvo dela, de {saved}, está atrasado.',
        'cc_j_switched': 'O Claude Code agora está conectado como {name}.',
        'cc_j_unexpected_code': 'Resposta inesperada do Claude (HTTP {code}).',
        'cc_j_unrecognised': 'Nenhum login salvo corresponde ao deste computador. Tentei: {tried}.',
        'cc_j_usable': 'Utilizável.',
        'cc_j_write_unverified': 'Não consegui conferir o que foi gravado. O arquivo anterior está em {backups}.',
        # o que fazer
        'cc_r_applies_at_once': 'Vale na hora e em todas as conversas já abertas. Nada para fechar ou reabrir.',
        'cc_r_archive_is_reversible': 'Nada foi destruído: está em {where}, e mover a pasta de volta a recoloca na lista.',
        'cc_r_check_connection': 'Verifique a conexão.',
        'cc_r_check_permissions': 'Verifique quem tem permissão para ler esse arquivo.',
        'cc_r_close_what_uses_it': 'Feche o que estiver usando essa pasta.',
        'cc_r_email_is_a_label': 'O e-mail é só um rótulo: uma conta é reconhecida pela organização.',
        'cc_r_from_backup': 'Recupere-o da pasta de backups.',
        'cc_r_nothing_to_do': 'Nada a fazer.',
        'cc_r_pick_another_name': 'Escolha outro nome.',
        'cc_r_pick_existing': 'Escolha um dos logins salvos.',
        'cc_r_resave_while_active': 'Salve este login de novo enquanto essa conta for a que está conectada.',
        'cc_r_restore_from_backup': 'Recoloque o arquivo anterior a partir da pasta de backups.',
        'cc_r_save_current': 'Salve o login da conta conectada agora, para que ela tenha o seu.',
        'cc_r_save_now': 'Salve agora: isso coloca o login salvo em dia.',
        'cc_r_save_repairs_org': 'Salvar o login de novo recoloca a organização no lugar.',
        'cc_r_sign_in': 'Execute `claude` uma vez e entre na conta.',
        'cc_r_sign_in_then_save': 'Entre com essa conta e salve o login dela de novo.',
        'cc_r_switch_and_save': 'Troque para essa conta e salve-a de novo.',
        'cc_r_try_again': 'Tente de novo.',
        'cc_r_try_again_soon': 'Tente de novo daqui a pouco.',
        'cc_r_try_later': 'Tente de novo mais tarde: isto não tem a ver com as suas credenciais.',
        'cc_r_wait_a_few_minutes': 'Espere alguns minutos antes de perguntar de novo.',
        # quanta certeza há de que este perfil é a conta em uso
        'cc_why_same_refresh': 'mesmo token de renovação das credenciais em uso',
        'cc_why_same_org_live': 'mesma organização das credenciais em uso',
        'cc_why_same_org_cache': 'mesma organização do cache de identidade',
        # o que foi tentado, quando nada funcionou
        'cc_try_refresh_print': 'a impressão digital do token de renovação',
        'cc_try_no_refresh_print': 'a impressão digital do token de renovação, que está faltando',
        'cc_try_org_live': 'a organização nas credenciais em uso',
        'cc_try_no_org_live': 'a organização nas credenciais em uso, que está faltando',
        'cc_try_org_cache': 'a organização no cache de identidade',
        'cc_try_no_org_cache': 'a organização no cache de identidade, que está faltando',
        'cc_try_live_unreadable': 'as credenciais em uso, que não puderam ser lidas',
        'cc_try_org_server': 'a organização que o servidor informou para este login',
        # recusas
        'cc_e_bad_name': 'Letras, dígitos, espaço, ponto, hífen e sublinhado, até 41 caracteres.',
        'cc_e_no_live_token': 'As credenciais em uso não trazem token de acesso.',
        'cc_e_save_other_account': 'Não salvo: a conta conectada agora não é a dona deste login salvo, e salvar gravaria outra conta por cima dele.',
        'cc_e_save_unproven': 'Não salvo: não consegui confirmar qual conta está conectada agora, e um palpite errado gravaria outra conta por cima deste login salvo. Tente de novo em alguns minutos; se o Claude Code está parado há horas, execute um comando nele antes.',
        'cc_e_save_older': 'Não salvo: o login em uso é um estado anterior deste login salvo, e salvar o colocaria por cima do mais recente.',
        # a janela
        'cc_ui_switch': 'Trocar',
        'cc_ui_close': 'Fechar',
        'cc_ui_snapshot_saved': 'Login salvo em {when}. Agora ele está em dia com o que está em uso.',
        'cc_ui_switch_to': 'Trocar para {name}',
        'cc_j_no_subscription': 'A assinatura de {email} não está mais ativa, então o Claude não vai renovar este login. Trocar para ele deixaria o Claude Code pedindo para você entrar no próximo comando.',
        'cc_r_renew_or_pick_other': 'Renove a assinatura ou troque para outra conta.',
        'cc_ui_checking': 'Verificando as credenciais…',
        'cc_ui_saving_out': 'Salvando a conta da qual você está saindo…',
        'cc_ui_switching': 'Trocando…',
        'cc_ui_proceed': 'Trocar mesmo assim',
        'cc_ui_now_widget': 'O widget agora mostra: {name}',
        'cc_ui_verdict_good': 'Utilizável',
        'cc_ui_verdict_bad': 'Não utilizável',
        'cc_ui_verdict_unknown': 'Não dá para saber',
        'cc_cli_uses': 'Para esta conta o widget usa o login salvo "{name}".',
        'cc_cli_saved_into': 'Esta conta já tem um login salvo, "{name}": foi salvo nele.',
        'cc_cli_force': 'Para trocar mesmo assim: claude-account.ps1 switch "{name}" -Force',
        'cc_cli_incoherent': 'O arquivo de credenciais cita a organização de uma conta, mas os tokens pertencem a outra.',
        'cc_cli_synced': 'O login salvo "{name}" agora está em dia com o que está em uso.',
        'cc_cli_usage': 'Uso: --cc list | save NOME | switch NOME [--force] | verify NOME | resolve NOME | sync | doctor, com --quiet para uma linha e --out ARQUIVO para a saída.',
        'cc_cli_failed': 'O comando falhou; o motivo está em widget.log.',
        'cc_cli_in_step': 'O login salvo "{name}" já está em dia com o que está em uso.',
        'cc_cli_unlisted': 'A conta em uso ainda não tem login salvo: salve-o uma vez, escolhendo o nome.',
        'cc_cli_not_synced': 'O login salvo "{name}" foi deixado como está: o login em uso é um pelo qual ele já tinha passado.',
        'cc_cli_not_written': 'Não foi possível colocar em dia o login salvo "{name}". Execute o mesmo comando de novo.',
        'cc_cli_sync_unverified': 'O login salvo "{name}" foi gravado, mas, ao ser lido de volta, não é o que está em uso. Execute o mesmo comando de novo.',
        # a renovação e a verificação de um login salvo
        'cc_j_renewed': 'O login salvo foi renovado: funciona, e vale até {until}.',
        'cc_j_renewed_no_date': 'O login salvo foi renovado: funciona.',
        'cc_j_renew_unidentified': 'Não consigo saber com qual conta o Claude Code está conectado agora, então não renovei o login salvo de {name}: ele pode ser uma cópia anterior do login em uso.',
        'cc_j_renew_refused': 'O servidor não aceita mais o login salvo de {name}: trocar para ele desconectaria o Claude Code.',
        'cc_j_renew_refused_before': 'O servidor recusou este login salvo em {when}.',
        'cc_j_renew_in_use': 'Este é o login que o Claude Code está usando: ele não é renovado por aqui.',
        'cc_j_renew_account_in_use': 'O Claude Code está conectado com esta conta: o login salvo dela não é renovado por aqui, porque o token pode ser um que o Claude Code já substituiu.',
        'cc_j_renew_moved': 'O login salvo de {name} mudou enquanto eu o renovava, então não mudei nada.',
        'cc_j_renew_busy': 'Outra troca ou verificação de login salvo já estava em andamento neste computador, então não mudei nada.',
        'cc_j_renew_live_refused': 'O servidor recusa o login que o Claude Code está usando agora, então não consigo saber de quem ele é, e não renovei o login salvo de {name}.',
        'cc_j_renew_same_signin': 'O login salvo de {name} guarda um token anterior do login que o Claude Code usa agora: ele desconectaria o Claude Code, então não é usado.',
        'cc_j_renew_signin_unknown': 'O login salvo de {name} não tem data de entrada e o servidor nunca confirmou a conta dele: pode ser um token anterior do login que o Claude Code usa, então não é usado.',
        'cc_j_renew_live_undated': 'O login que o Claude Code usa não tem data de entrada, e o servidor nunca confirmou a conta do login salvo de {name}: não consigo saber se é um token anterior daquele login, então não é usado.',
        'cc_j_renew_installing': 'Uma atualização do widget está sendo instalada, então não mudei nada: tente de novo quando ela terminar.',
        'cc_j_label_contradicted': 'Este login salvo guarda os mesmos tokens do login salvo {other}, cuja conta o servidor confirmou: o rótulo dele está errado, então não é usado.',
        'cc_j_renew_not_kept': 'O servidor renovou o login salvo de {name}, mas não consegui garantir que os tokens novos foram salvos, e os antigos não funcionam mais.',
        'cc_j_renew_other': 'O servidor recusou a requisição ({error}, HTTP {code}), não o login.',
        'cc_j_in_use_renews': 'Em uso pelo Claude Code, que o renova no próximo comando: não há com o que verificá-lo agora.',
        'cc_j_in_use_refused': 'O servidor recusou o login que o Claude Code está usando.',
        'cc_j_verified_in_use': 'Em uso pelo Claude Code, e funciona.',
        'cc_r_login_again': 'Entre nessa conta com /login no Claude Code: o widget salva o login novo sozinho.',
        'cc_ui_verify': 'Verificar',
        'cc_ui_verify_tip': 'Renova o login salvo agora, para ter certeza de que o servidor ainda o aceita. O login que o Claude Code está usando é verificado sem ser renovado.',
        'cc_ui_verifying': 'Verificando…',
        'cc_ui_renewing': 'Renovando o login salvo, para ter certeza de que funciona…',
        'cc_ui_unverified_risk': 'Trocar sem a verificação grava o login como foi salvo: se o servidor não o aceitar mais, o Claude Code vai pedir para você entrar.',
        'cc_ui_st_in_use': 'Em uso pelo Claude Code neste computador',
        'cc_ui_st_in_use_ok': 'Em uso pelo Claude Code neste computador · verificado {when}',
        'cc_ui_st_saved': 'Login salvo · vale até {until}',
        'cc_ui_st_saved_no_date': 'Login salvo',
        'cc_ui_st_verified': 'Verificado {when} · vale até {until}',
        'cc_ui_st_verified_no_date': 'Verificado {when}',
        'cc_ui_st_refused': 'Recusado pelo servidor {when}: entre de novo com /login',
        'cc_ui_st_bad': 'Não utilizável: {why}',
        'cc_ui_st_unverified': 'Não verificado {when}: {why}',
        'cc_ui_when_today': 'às {time}',
        'cc_ui_when_day': 'em {day} às {time}',
        'cc_ui_day': '{d}/{m}',
    },
}

for _code, _msgs in CC_LANG.items():
    LANG[_code].update(_msgs)

_current_lang = 'en'

# An Italian article before a number said with a vowel loses its own: "fino
# all'11/12", "l'8/12", "l'80%". The widget wrote "fino al 11/12" in every
# sentence with a date (2.13). The first of the month is "il primo", so
# "il 1/12" stays; a percentage of 1 is "l'1%".
_IT_ELIDE = re.compile(r"\b(il|al|dal|del|nel|sul) (\d{1,3})(?=[%/])")
_IT_ELIDED = {'il': "l'", 'al': "all'", 'dal': "dall'", 'del': "dell'",
              'nel': "nell'", 'sul': "sull'"}


def it_elide(text):
    """Italian text with the article elided before such numbers. A day
    written with its zero ("08/12") is said as without it (review of 2.13:
    "fino al 08/01" stayed)."""
    def fix(m):
        art, num = m.group(1), m.group(2)
        said = num.lstrip('0') or '0'
        if text[m.end()] == '%':
            vowel = said in ('1', '8', '11') or (len(said) == 2 and said[0] == '8')
        else:
            vowel = said in ('8', '11')
        return (_IT_ELIDED[art] + num) if vowel else m.group(0)
    return _IT_ELIDE.sub(fix, text)


class _ItText(str):
    """An Italian sentence that gets its articles right once filled in."""

    def format(self, *args, **kwargs):
        return it_elide(str.format(self, *args, **kwargs))


def t(key):
    """Translate a key using the current language (fallback to English)."""
    text = LANG.get(_current_lang, LANG['en']).get(key, LANG['en'].get(key, key))
    if _current_lang == 'it' and isinstance(text, str):
        return _ItText(text)
    return text

def set_lang(code):
    global _current_lang
    if code in LANG:
        _current_lang = code


def cc_fill(data):
    """The values of a judgement, ready to drop into a sentence.

    Dates arrive as datetimes and lists of message keys arrive as keys: both
    have to become text in the reader's language before the sentence is built,
    and neither can be done inside cc_accounts, which has no language.
    """
    out = {}
    for key, value in (data or {}).items():
        if isinstance(value, datetime):
            out[key] = f'{value:%d/%m/%Y %H:%M}'
        elif isinstance(value, (list, tuple)):
            # A list of message keys (what was tried) or of plain names.
            out[key] = ', '.join(t(str(v)) if str(v).startswith('cc_') else str(v)
                                 for v in value)
        elif isinstance(value, str) and value.startswith('cc_') and value in LANG['en']:
            # A refusal passed on as its key ("cc_e_save_unproven"): the window
            # printed it raw inside the sentence (review of 2026-09-26).
            out[key] = t(value)
        else:
            out[key] = value
    return out


def cc_when(moment):
    """When a saved login was checked: 'alle 09:12' today, 'il 29/9 alle
    09:12' before. '' for anything that is not a time."""
    if not isinstance(moment, datetime):
        return ''
    clock = f'{moment:%H:%M}'
    if moment.date() == datetime.now().date():
        return t('cc_ui_when_today').format(time=clock)
    return t('cc_ui_when_day').format(time=clock, day=cc_day(moment))


def cc_day(moment):
    """A date as day and month ('26/10'; '10/26' in Japanese). A saved login
    lasts weeks, so its year says nothing, and with it the status line of a
    row was cut short at 100%."""
    if not isinstance(moment, datetime):
        return '?'
    return t('cc_ui_day').format(d=moment.day, m=moment.month)


def cc_say(judgement, part='key'):
    """One judgement as a sentence. `part` is 'key' or 'remedy'.

    A missing value must never lose the sentence: a half-filled message still
    tells the user more than a bare identifier does.
    """
    name = (judgement or {}).get(part)
    if not name:
        return ''
    text = t(name)
    try:
        return text.format(**cc_fill(judgement.get('data')))
    except (KeyError, IndexError, ValueError):
        return text


# What the sub-label under each bar carries: the clock the window resets at,
# the time left until it does, or both. Module state rather than a parameter
# threaded through every caller, for the same reason the language is: the
# formatter is called from measurement code that has no view of the config.
_reset_parts = {'time': True, 'left': True}

def set_reset_parts(show_time, show_left):
    _reset_parts['time'] = bool(show_time)
    _reset_parts['left'] = bool(show_left)


# ═══════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════

# Config writes are atomic (temp file + os.replace) and serialised by this
# lock so a save triggered on the refresh worker thread can never interleave
# with one from the Tk main thread. CFG_BAK is defined in the paths section.
_cfg_lock = threading.RLock()


# ─── Session keys ───────────────────────────────────
# A claude.ai session key is a long opaque string with a stable prefix. That
# shape is checked wherever a key is about to be stored, because the same
# cookie is also how the server ENDS a session: `sessionKey=""` with
# Max-Age=0, or a deletion marker. Taking one of those literally once
# overwrote a valid key with two quote characters, after which every refresh
# got a 401 and the only good copy had already rotated out of the backup.
SESSION_KEY_PREFIX = 'sk-ant-'
SESSION_KEY_MIN_LEN = 40


def plausible_key(value):
    """True if `value` looks like a session key rather than a cleared cookie.

    Deliberately strict. Refusing a genuine key costs a missed rotation, and
    the current key keeps working until it expires; accepting a bogus one
    destroys the stored credential and locks the user out.
    """
    return (isinstance(value, str)
            and value.startswith(SESSION_KEY_PREFIX)
            and len(value) >= SESSION_KEY_MIN_LEN)


def _read_config(path):
    """The config at `path`: a dict, {} when missing or unusable, or None when
    the file is there but cannot be read.

    Unknown is not the same as empty. A caller about to discard a backup must
    not act on a guess, and an antivirus holding the file open for a moment is
    enough to produce one.
    """
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}          # no file, so nothing in it to lose
    except OSError:
        return None        # there but unreadable: unknown, not empty
    except ValueError:
        return {}          # unparseable: whatever is in there is unusable
    return data if isinstance(data, dict) else {}


def _account_keys(data):
    """{account id: session key} for every account in `data` that has one."""
    accounts = data.get('accounts')
    if not isinstance(accounts, list):
        return {}
    return {a.get('id'): a['session_key'] for a in accounts
            if isinstance(a, dict) and plausible_key(a.get('session_key'))}


def _account_ids(data):
    """The ids of every account in `data`, with or without a usable key."""
    accounts = data.get('accounts')
    if not isinstance(accounts, list):
        return set()
    return {a.get('id') for a in accounts if isinstance(a, dict)}


def _restore_keys_from_backup(cfg):
    """Put back session keys that a bad write clobbered. Returns True if any.

    Accounts are matched by id and an existing key is only ever replaced when
    it no longer looks like a key, so an account the user deleted cannot come
    back and a genuine rotation is never rolled back. Best effort: if the
    backup has been overwritten too there is nothing to recover, and the user
    is asked to paste the key again as before.
    """
    accounts = cfg.get('accounts')
    if not isinstance(accounts, list):
        return False
    broken = [a for a in accounts
              if isinstance(a, dict) and not plausible_key(a.get('session_key'))]
    if not broken or not CFG_BAK:
        return False
    backup = _read_config(CFG_BAK)
    if not backup:
        return False
    saved = _account_keys(backup)
    legacy = backup.get('session_key') if plausible_key(backup.get('session_key')) else None
    healed = 0
    for account in broken:
        key = saved.get(account.get('id'))
        if (key is None and legacy and len(broken) == 1 and len(accounts) == 1
                and not saved):
            # A config from before multi-account support keeps its key at the
            # top level, so the account this run just migrated has an id the
            # backup cannot know. Only when the backup holds nothing else: a
            # top-level key next to accounts is a mirror of one of them, and
            # taking it would hand this account somebody else's key.
            key = legacy
        if plausible_key(key):
            account['session_key'] = key
            healed += 1
    if healed:
        mirror_active(cfg)
        wlog(f'CFG    restored {healed} session key(s) from the backup')
    return bool(healed)


def sync_backup():
    """Make the backup match the current config, dropping the older generation.

    Called when the user removes an account: without it the backup would keep
    that account's key, since save_cfg deliberately refuses to overwrite a
    backup that still holds keys with one that does not.
    """
    try:
        if CFG_BAK and os.path.exists(CFG):
            shutil.copy2(CFG, CFG_BAK)
    except OSError:
        pass


def load_cfg():
    """Load config, tolerating a corrupt/truncated primary by recovering from
    the .bak written on the last successful save. Never raises: a hard failure
    returns {} (fresh start) instead of crashing the widget before it appears.

    A killed or force-closed write (e.g. the installer's CloseApplications
    during an auto-update) used to leave a half-written or empty config.json,
    which then failed to parse and either crashed startup or was silently
    replaced by defaults. Atomic writes plus this backup fallback remove that
    whole failure mode."""
    cfg = None
    quarantined = False  # primary was corrupt and moved aside -> rewrite it
    for path in (CFG, CFG_BAK):
        if not path or not os.path.exists(path):
            continue
        try:
            with open(path, encoding='utf-8') as f:
                loaded = json.load(f)
        except (json.JSONDecodeError, ValueError) as e:
            # Real corruption (truncated/garbled). Quarantine the bad primary
            # so a reboot does not keep tripping on it, then try the backup.
            wlog(f'CFG    corrupt {os.path.basename(path)}: {e}')
            if path == CFG:
                try:
                    os.replace(CFG, CFG + '.corrupt')
                    quarantined = True
                except OSError:
                    pass
            continue
        except OSError as e:
            # Transient (a sharing/lock violation, e.g. AV scanning the file):
            # the primary may be perfectly good, just unreadable right now. Fall
            # back to the backup for this run, but do NOT quarantine it or later
            # overwrite it with possibly-staler backup data.
            wlog(f'CFG    unreadable {os.path.basename(path)}: {e}')
            continue
        if isinstance(loaded, dict):
            cfg = loaded
            if path != CFG:
                wlog('CFG    recovered from backup')
            break
    if cfg is None:
        return {}
    # Rewrite the primary only when we quarantined it (so the on-disk file is
    # restored) or a migration changed the data. A backup used because of a
    # transient lock is intentionally NOT written back.
    changed = quarantined
    if cfg.get('refresh_ms') == 300_000:  # old 5-min refresh -> 3-min
        cfg['refresh_ms'] = REFRESH
        changed = True
    if 'accounts' not in cfg:  # wrap a legacy single key into the accounts list
        account_migrate(cfg)
        changed = True
    if _restore_keys_from_backup(cfg):
        changed = True
    if plan_rename(cfg):
        changed = True
    if changed:
        # Never let a heal-write failure turn a recovered-in-memory config into
        # a hard no-start: this function must not raise (see docstring).
        try:
            save_cfg(cfg)
        except Exception as e:
            wlog(f'CFG    heal-write failed: {e}')
    return cfg


def save_cfg(data):
    """Persist config atomically. Writes to a temp file in the same directory,
    flushes it to disk, then atomically replaces the target, so a crash or
    force-kill mid-write can never leave a truncated or empty config. The
    previous good file is copied to CFG_BAK first for recovery on next load."""
    with _cfg_lock:
        d = os.path.dirname(CFG) or '.'
        # Snapshot the current good file as the backup before overwriting it,
        # but not when that would drop the last copy of a key. An account that
        # is still listed and has lost its key was clobbered, and the backup is
        # all that is left of it; an account that is gone from the list was
        # removed on purpose, and its key is meant to go with it. Judging per
        # account, on that distinction, is what keeps the rule from freezing
        # the backup forever after a removal.
        try:
            if CFG_BAK and os.path.exists(CFG) and os.path.getsize(CFG) > 0:
                current, backup = _read_config(CFG), _read_config(CFG_BAK)
                if current is not None and backup is not None:
                    kept, listed = _account_keys(current), _account_ids(current)
                    if all(acct not in listed or acct in kept
                           for acct in _account_keys(backup)):
                        shutil.copy2(CFG, CFG_BAK)
        except OSError:
            pass
        fd, tmp = tempfile.mkstemp(dir=d, prefix='.cfg-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, CFG)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


# ─── Accounts ───────────────────────────────────────
# Multiple Claude.ai logins live under cfg['accounts']; cfg['active_account']
# holds the id of the selected one. The active account's key/org are mirrored
# back onto the top-level cfg['session_key']/cfg['org_id'] so fetch_usage and
# the refresh loop keep reading a single, stable location.

def _new_id():
    return uuid.uuid4().hex


def plan_rename(cfg):
    """Rename the plan labels a config kept from before Anthropic renamed its
    plans (PLAN_RENAMED). True when something changed."""
    changed = False
    accounts = cfg.get('accounts')
    # Whatever a damaged config holds there: load_cfg must not stop on it.
    # Nor on a plan that is not a string: a list is no key of a dict
    # (review of 2.13).
    for acc in accounts if isinstance(accounts, list) else []:
        if isinstance(acc, dict) and isinstance(acc.get('plan'), str) \
                and acc['plan'] in PLAN_RENAMED:
            acc['plan'] = PLAN_RENAMED[acc['plan']]
            changed = True
    if isinstance(cfg.get('plan'), str) and cfg['plan'] in PLAN_RENAMED:
        cfg['plan'] = PLAN_RENAMED[cfg['plan']]
        changed = True
    return changed


def account_migrate(cfg):
    """Ensure cfg carries an accounts list. A pre-multi-account config has a
    top-level session_key: wrap it as the first (active) account."""
    if cfg.get('accounts'):
        return
    accounts = []
    if cfg.get('session_key'):
        accounts.append({
            'id': _new_id(),
            'name': cfg.get('account_name') or 'Account 1',
            'session_key': cfg['session_key'],
            'org_id': cfg.get('org_id', ''),
            'email': cfg.get('email', ''),
            'plan': cfg.get('plan', ''),
        })
    cfg['accounts'] = accounts
    cfg['active_account'] = accounts[0]['id'] if accounts else None


def active_account(cfg):
    """The selected account dict, or None when no account is configured."""
    aid = cfg.get('active_account')
    for a in cfg.get('accounts', []):
        if a.get('id') == aid:
            return a
    return None


def mirror_active(cfg):
    """Copy the active account's key/org onto the top-level mirror."""
    a = active_account(cfg)
    if a:
        cfg['session_key'] = a.get('session_key', '')
        cfg['org_id'] = a.get('org_id', '')
        cfg['cc_linked'] = bool(a.get('cc_linked'))


def pretty_date(iso, with_time=False):
    """An ISO timestamp as a date somebody can read, or '' if it is not one."""
    if not iso:
        return ''
    try:
        d = datetime.fromisoformat(str(iso).replace('Z', '+00:00')).astimezone()
    except (ValueError, TypeError):
        return ''
    return f'{d:%d/%m/%Y %H:%M}' if with_time else f'{d:%d/%m/%Y}'


def token_expiry():
    """When the Claude Code token on disk stops being accepted, or ''.

    Worth showing: these last hours rather than weeks, which is the reason the
    widget keeps a session key as a fall-back instead of trusting the login on
    its own.
    """
    try:
        with open(cc_accounts.cred_file(), encoding='utf-8') as f:
            exp = (json.load(f).get('claudeAiOauth') or {}).get('expiresAt')
    except (OSError, ValueError):
        return ''
    if not exp:
        return ''
    try:
        return f'{datetime.fromtimestamp(exp / 1000):%d/%m/%Y %H:%M}'
    except (ValueError, OSError, OverflowError):
        return ''


# In how many equal parts the weekly bar can be split. Two is not offered: a
# week's budget cannot be spent in two days when every five hours has its own
# cap. Three was dropped once and brought back at the user's request
# (2026-09-26).
SPLIT_CHOICES = (3, 4, 5, 6, 7)


def elide(text, font, limit):
    """`text` cut with an ellipsis so that it measures no more than `limit`.

    🔴 A Tk label does not wrap and does not shrink: it asks for the
    width its text needs, the frame around it asks for the same, and the row
    ends up wider than the window, which is then clipped at its own edge. From
    outside that looks like the text sliding underneath the buttons on the
    right, which is what the account list did in Italian as soon as a second
    button appeared on the row.
    """
    if not text or limit <= 0:
        return text
    if font.measure(text) <= limit:
        return text
    dots = '\u2026'
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.measure(text[:mid] + dots) <= limit:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + dots if lo else dots


def account_provider(acc):
    """Which service an account belongs to. Claude unless it says otherwise:
    every account made before there was a second service says nothing."""
    return (PROVIDER_AGY if (acc or {}).get('provider') == PROVIDER_AGY
            else PROVIDER_CLAUDE)


def find_agy_account(cfg, email, skip_id=None):
    """The Antigravity account already tracking this Google address, if any.

    The address is the identity here: the quota is counted against the Google
    account, and there is no organization to tell two of them apart by.
    """
    if not email:
        return None
    for a in cfg.get('accounts', []):
        if (account_provider(a) == PROVIDER_AGY and a.get('id') != skip_id
                and (a.get('email') or '').lower() == email.lower()):
            return a
    return None


def account_methods(acc):
    """Which ways in this account has, best first.

    On auto the session key comes first. claude.ai sets no limit on how often
    it is read, while the endpoint the Claude Code login reads is shared with
    Claude Code itself and gives about one reading every few minutes once a
    short burst is spent, with blocks of an hour (measured on 2026-11-17). The
    login is the way back when there is no key or it stops working. It used
    to come first, because it renews itself while a session key has to be
    pasted again every few weeks, and the bar was then refreshed every three
    minutes whatever the interval. An explicit preference moves its own
    method to the front.
    """
    if account_provider(acc) == PROVIDER_AGY:
        # One way in, and it is not one of Claude's: the login the Antigravity
        # CLI keeps on this computer. A session key or a Claude Code login
        # left on such an account by hand reads nothing of it.
        return (AUTH_AGY,) if acc.get('agy_linked') else ()
    if acc.get('cc_dir'):
        # One way in here too: the login Claude Code keeps in that folder.
        # The account is the folder, not an organization: a session key or
        # the main login left on it would read somebody else's numbers.
        return (AUTH_CC_DIR,)
    out = []
    if str(acc.get('session_key') or '').startswith(SESSION_KEY_PREFIX):
        out.append(AUTH_KEY)
    if acc.get('cc_linked'):
        out.append(AUTH_CC)
    pref = acc.get('auth_pref', AUTH_AUTO)
    if pref in out:
        out.remove(pref)
        out.insert(0, pref)
    return tuple(out)


def find_account_by_identity(cfg, org_id, email, skip_id=None):
    """The account that already is this account, credentials or not.

    The organization decides, because it is what the usage is counted against.
    The email is the safety net for an account whose organization was never
    resolved. An account keeps both after its credentials are removed, which is
    what lets a later re-add find it instead of making a copy.
    """
    hit = find_account_by_org(cfg, org_id, skip_id)
    if hit is not None:
        return hit
    if not email:
        return None
    for a in cfg.get('accounts', []):
        # Among Claude accounts only: the same address can hold a Google
        # account too, and an Antigravity account found here would be given a
        # session key and an organization that are not its own.
        if a.get('email') and a['email'].lower() == email.lower() \
                and a.get('id') != skip_id \
                and account_provider(a) == PROVIDER_CLAUDE:
            return a
    return None


def find_account_by_org(cfg, org_id, skip_id=None):
    """The account already tracking this organization, if any.

    The organization is the identity: two credentials that resolve to it are
    two doors into the same usage counter, so the second one belongs on the
    account that is already there rather than on a copy of it.
    """
    if not org_id:
        return None
    for a in cfg.get('accounts', []):
        # Not an account that is a folder (cc_dir): two seats of one team
        # share the organization, each with limits of its own, and the
        # folder is what tells that account apart.
        if a.get('org_id') == org_id and a.get('id') != skip_id and not a.get('cc_dir'):
            return a
    return None


def migrate_cc_accounts(cfg):
    """Carry the first shape of the Claude Code login forward.

    It marked an account with auth='claude_code', which said how to read but
    not who the account was. The flag becomes cc_linked; the identity is filled
    in on the next successful read.
    """
    for a in cfg.get('accounts', []):
        if a.pop('auth', None) == AUTH_CC:
            a['cc_linked'] = True


def has_credentials(cfg):
    """True when the active account has any way of reading its usage."""
    acc = active_account(cfg)
    if acc is not None:
        return bool(account_methods(acc))
    return bool(cfg.get('session_key') and cfg.get('org_id'))



def set_active_key(cfg, key, org_id=None):
    """Write a (possibly rotated) key onto the active account and the mirror."""
    a = active_account(cfg)
    if a:
        a['session_key'] = key
        if org_id is not None:
            a['org_id'] = org_id
    cfg['session_key'] = key
    if org_id is not None:
        cfg['org_id'] = org_id


# Bubble tints for account avatars, keyed by a stable hash of the account id.
_BUBBLE_COLORS = ['#DA7756', '#5B9BD5', '#9B72CF', '#4CA98A', '#C9803B', '#B5687F']


def account_initials(name):
    """One or two uppercase initials from an account name for its avatar."""
    parts = [p for p in re.split(r'\s+', (name or '').strip()) if p]
    if not parts:
        return '?'
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[1][0]).upper()


# Glyphs offered as an account avatar. Segoe MDL2 Assets is on every
# Windows 10/11 and draws them all at one visual weight, so the set stays
# coherent and there is nothing to ship. Grouped by sense, six per row in the
# picker: who, what work, tools, marks, messages and time, then places.
AVATAR_ICONS = [
    '\uE77B', '\uE80F', '\uE821', '\uE731', '\uE825', '\uE7BE',
    '\uE943', '\uE99A', '\uE950', '\uE90F', '\uE713', '\uE945',
    '\uE82F', '\uE735', '\uE8D7', '\uE83D', '\uE8EC', '\uE909',
    '\uE715', '\uE90A', '\uE787', '\uE823', '\uE916', '\uE908',
    '\uE82D', '\uE7BF', '\uE8BE', '\uE7EC', '\uE709', '\uE76E',
]
# Symbol colours. White and near-black carry most cases; the four tints are
# there for a dark bubble that wants a softer mark than pure white.
AVATAR_FG_PRESETS = ['#ffffff', '#1e1e1c', '#FFE0B2', '#BBDEFB', '#C8E6C9',
                     '#F8BBD0']


def account_avatar(acc):
    """What the bubble shows: (mark, kind, colour).

    The initials of the name, unless the account was given a short text or one
    of the glyphs. `kind` is 'icon' or 'text' and decides the font.
    """
    av = acc.get('avatar') or {}
    fg = av.get('fg') or '#ffffff'
    if av.get('kind') == 'icon' and av.get('icon'):
        return av['icon'], 'icon', fg
    if av.get('kind') == 'text' and (av.get('text') or '').strip():
        return av['text'].strip()[:3], 'text', fg
    return account_initials(acc.get('name')), 'text', fg


def account_color(acc):
    """The account's avatar tint: the one it was given, else the derived one."""
    return acc.get('color') or bubble_color(acc.get('id'))


def bubble_color(acc_id):
    """Deterministic avatar tint so an account keeps its colour across runs."""
    try:
        n = int((acc_id or '0')[:8], 16)
    except ValueError:
        n = 0
    return _BUBBLE_COLORS[n % len(_BUBBLE_COLORS)]


def _hex_to_rgb(h):
    h = h.lstrip('#')
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _rgb_to_hex(rgb):
    return '#%02x%02x%02x' % tuple(max(0, min(255, round(c))) for c in rgb)


def derive_track(fill_hex, dark_value=0.229):
    """The 'unused' track colour for a bar fill, in the current theme.

    Dark theme: Claude's official fill/track pairs, keeping the hue, pushing
    saturation up a touch (x1.123, clamped) and dropping value to a fixed low
    0.229. Light theme: the same hue washed out instead of darkened, which is
    what the four hand-picked light tracks do, so a colour picked from the
    wheel or the usage-driven palette lands in the same family as them."""
    r, g, b = [c / 255 for c in _hex_to_rgb(fill_hex)]
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if THEME == 'light':
        r, g, b = colorsys.hsv_to_rgb(h, min(1.0, s * 0.22), 0.97)
    else:
        r, g, b = colorsys.hsv_to_rgb(h, min(1.0, s * 1.123), dark_value)
    return _rgb_to_hex((r * 255, g * 255, b * 255))


# The rings' track in the dark theme: a little lighter than the bars'. A ring
# is three to five pixels thick where a bar is a band, and the bars' track
# was lost on the dark window; a blue one most (the user, 14/12).
RING_TRACK_DARK_V = 0.32


def ring_track(fill_hex):
    """The 'unused' colour of a ring for a fill (derive_track): in the
    dark theme lighter than a bar's, in the light theme the same."""
    return derive_track(fill_hex, RING_TRACK_DARK_V)


# Dynamic (percentage-driven) palette: every bar shares the same scale, so the
# colour reads the consumption level rather than which bar it is.
DYN_LOW  = '#2a78d6'   # blue  - low usage
DYN_MID  = '#fab219'   # amber - mid usage
DYN_HIGH = '#d03b3b'   # red   - high usage


# How much of the reset label there is room for. Ordered widest first, so a
# caller can ask for "at least this narrow" with a comparison.
RESET_FULL = 0        # reset Sat 11:00 (2d 5h)
RESET_NO_PREFIX = 1   # Sat 11:00 (2d 5h)
RESET_COMPACT = 2     # 11:00 (2d 5h)


INK_LIGHT, INK_DARK = '#ffffff', '#20201e'
# Fills that keep white ink whatever the measurement says: see ink_on.
INK_KEEP_WHITE = (BAR_FILL_SESSION.lower(),)
_INK_CACHE = {}


def _relative_luminance(hex_color):
    """WCAG relative luminance, 0 (black) to 1 (white)."""
    out = []
    for c in (c / 255 for c in _hex_to_rgb(hex_color)):
        out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def contrast_ratio(a, b):
    """How far apart two colours read, 1 (identical) to 21 (black on white)."""
    la, lb = _relative_luminance(a), _relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def ink_on(color):
    """The text colour to use on `color`: white unless white would not read.

    Bar colours are chosen by the user, so neither ink is right everywhere:
    white measures 1.2:1 on the pale tracks of the light theme, where it truly
    disappears, while dark ink disappears on the deep tracks of the dark theme.
    White is kept wherever it clears 3:1 and dark ink takes over below that.

    The amber session fill is the one deliberate exception. It measures 1.8:1
    against white, so the rule would turn the percentage dark on it; the
    widget's owner looked at both and kept white, because at this size the
    number still reads and a single dark figure among white ones breaks a look
    the widget has had from the start. Recorded here rather than by loosening
    the threshold, which would have taken pale custom fills with it.
    """
    if color.lower() in INK_KEEP_WHITE:
        return INK_LIGHT
    hit = _INK_CACHE.get(color)
    if hit is None:
        hit = INK_LIGHT if contrast_ratio(color, INK_LIGHT) >= 3.0 else INK_DARK
        _INK_CACHE[color] = hit
    return hit


def dynamic_fill(pct):
    """Fill colour for the dynamic palette, stepped by usage percentage."""
    if pct >= 85:
        return DYN_HIGH
    if pct >= 50:
        return DYN_MID
    return DYN_LOW


def format_reset(iso_str, level=RESET_FULL, parts=None):
    """Format a reset time at one of three widths.

    RESET_FULL       'reset Sat 11:00 (2d 5h)'  the standard form
    RESET_NO_PREFIX  'Sat 11:00 (2d 5h)'        the word goes first: the clock
                                                and the countdown already say
                                                what it is
    RESET_COMPACT    '11:00 (2d 5h)'            side-by-side bars, where the
                                                weekday goes too

    The word is the widest part of the label that carries no information, so
    dropping it is what lets the window shrink below the full label (issue
    #10).

    Those three are the widths of the FULL label. The user also chooses which
    halves exist at all (set_reset_parts): with only the clock it reads
    'reset Sat 11:00', with only the time left 'reset 2d 5h', and the
    parentheses go with the clock, since they are there to set the countdown
    apart from a time of day. With neither, there is nothing to draw.
    """
    show_time, show_left = (parts if parts is not None
                            else (_reset_parts['time'], _reset_parts['left']))
    if not (show_time or show_left):
        return None
    if not iso_str:
        return None
    try:
        target = datetime.fromisoformat(iso_str)
    except (ValueError, TypeError):
        return None
    local = target.astimezone()
    now_local = datetime.now().astimezone()
    secs = (target - datetime.now(timezone.utc)).total_seconds()
    if secs <= 0:
        return t('soon')
    total_h = int(secs) // 3600
    total_m = (int(secs) % 3600) // 60
    ud, uh, umin = t('unit_d'), t('unit_h'), t('unit_min')
    if total_h >= 48:
        cd = f'{total_h // 24}{ud} {total_h % 24}{uh}'
    elif total_h > 0:
        cd = f'{total_h}{uh} {total_m:02d}{umin}'
    else:
        cd = f'{total_m}{umin}'
    if not show_time:
        return (cd if level >= RESET_NO_PREFIX
                else f'{t("reset_prefix")} {cd}')
    time_str = f'{local:%H:%M}'
    if level >= RESET_COMPACT or local.date() == now_local.date():
        when = time_str
    else:
        when = f'{t("days")[local.weekday()]} {time_str}'
    if not show_left:
        return (when if level >= RESET_NO_PREFIX
                else f'{t("reset_prefix")} {when}')
    if level >= RESET_NO_PREFIX:
        return f'{when} ({cd})'
    return f'{t("reset_prefix")} {when} ({cd})'


def pill(cv, x, y, w, h, color):
    """Draw a pill-shaped bar - ovals + rect, outline=fill to seal seams."""
    r = h / 2
    cv.create_oval(x, y, x + h, y + h, fill=color, outline=color, width=1)
    cv.create_oval(x + w - h, y, x + w, y + h, fill=color, outline=color, width=1)
    if w > h:
        cv.create_rectangle(x + r, y, x + w - r, y + h, fill=color, outline=color, width=0)


_MD_INLINE_RE = re.compile(r'(\*\*[^*\n]+?\*\*|`[^`\n]+?`|~~[^~\n]+?~~)')
_MD_HEADER_RE = re.compile(r'^\s*(#{1,6})\s+(.+?)\s*$')
_MD_BULLET_RE = re.compile(r'^\s*[-*]\s+(.+?)\s*$')

# Headers that mark boilerplate sections not useful inside the in-app update
# dialog (the user is already triggering the install). Case-insensitive.
_MD_SKIP_HEADERS = (
    'install', 'installation', 'installazione',
    'download',
    '\u30a4\u30f3\u30b9\u30c8\u30fc\u30eb',  # インストール
    '\u30c0\u30a6\u30f3\u30ed\u30fc\u30c9',  # ダウンロード
)


def strip_boilerplate_sections(markdown_str):
    """Drop the install/download section (and everything after it).

    GitHub release bodies typically end with an install section that's
    relevant when reading the release page on GitHub but redundant in the
    in-app update dialog - the user is already acting on the update via the
    Install button. We cut the text at the first header whose title matches
    one of the known install/download keywords.
    """
    out_lines = []
    for line in markdown_str.splitlines():
        h = _MD_HEADER_RE.match(line)
        if h:
            title = h.group(2).strip().lower()
            if any(k in title for k in _MD_SKIP_HEADERS):
                break
        out_lines.append(line)
    # Trim trailing blank lines so the rendered block doesn't end with gap.
    while out_lines and not out_lines[-1].strip():
        out_lines.pop()
    return '\n'.join(out_lines)


def _md_insert_inline(text_widget, line, base_tag=None):
    """Insert a line splitting on **bold**, `code`, and ~~strike~~ tokens."""
    parts = _MD_INLINE_RE.split(line)
    for part in parts:
        if not part:
            continue
        if part.startswith('**') and part.endswith('**'):
            tags = ('md_bold',) if not base_tag else (base_tag, 'md_bold')
            text_widget.insert('end', part[2:-2], tags)
        elif part.startswith('`') and part.endswith('`'):
            tags = ('md_code',) if not base_tag else (base_tag, 'md_code')
            text_widget.insert('end', part[1:-1], tags)
        elif part.startswith('~~') and part.endswith('~~'):
            tags = ('md_strike',) if not base_tag else (base_tag, 'md_strike')
            text_widget.insert('end', part[2:-2], tags)
        else:
            tags = (base_tag,) if base_tag else ()
            text_widget.insert('end', part, tags)


def render_markdown_into(text_widget, markdown_str, *, base_font, fg, header_fg):
    """Render a subset of Markdown (headers, bullets, bold, code, strike)
    into a pre-configured tk.Text widget using styled tags.

    Not a full parser - covers the patterns that appear in GitHub release
    notes we write (## Title, ### Install, `ClaudeUsage-Setup.exe`, **bold**,
    `- list items`). Everything else renders as plain text.
    """
    fam, size = base_font.cget('family'), base_font.cget('size')

    # Tag styles - tight spacing so a typical release note fits without
    # scrolling in the update dialog.
    text_widget.tag_configure('md_h',
                              font=(fam, size + 1, 'bold'),
                              foreground=header_fg,
                              spacing1=6, spacing3=1)
    text_widget.tag_configure('md_bold',
                              font=(fam, size, 'bold'),
                              foreground=header_fg)
    # Code spans: monospace + subtle accent color - no background tint.
    # The darker highlight read as random noise next to regular sentences.
    text_widget.tag_configure('md_code',
                              font=('Consolas', max(size - 1, 8)),
                              foreground=header_fg)
    text_widget.tag_configure('md_strike',
                              overstrike=1, foreground=fg)
    text_widget.tag_configure('md_bullet',
                              lmargin1=10, lmargin2=26, spacing1=1)
    text_widget.tag_configure('md_para', spacing1=1)

    text_widget.config(state='normal')
    text_widget.delete('1.0', 'end')

    for raw in markdown_str.splitlines():
        line = raw.rstrip()
        if not line:
            # Blank line becomes a small vertical gap.
            text_widget.insert('end', '\n')
            continue
        h = _MD_HEADER_RE.match(line)
        if h:
            _md_insert_inline(text_widget, h.group(2), 'md_h')
            text_widget.insert('end', '\n')
            continue
        b = _MD_BULLET_RE.match(line)
        if b:
            text_widget.insert('end', '\u2022  ', 'md_bullet')
            _md_insert_inline(text_widget, b.group(1), 'md_bullet')
            text_widget.insert('end', '\n')
            continue
        _md_insert_inline(text_widget, line, 'md_para')
        text_widget.insert('end', '\n')

    text_widget.config(state='disabled')


_PILL_IMAGE_CACHE = {}


def _every_text(secs):
    """A refresh interval in words: '30 s', '2 min', '1 min 30 s'."""
    secs = int(secs)
    if secs < 60:
        return t('every_s').format(n=secs)
    m, s = divmod(secs, 60)
    return t('every_min').format(n=m) if not s else t('every_min_s').format(m=m, s=s)


def _animations_on():
    """Whether Windows shows animations (Settings > Accessibility > Visual
    effects > Animation effects). A bar glides to a new reading only then,
    as other programs follow the same switch; True when it cannot be read."""
    try:
        on = ctypes.c_int(1)
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0):
            return bool(on.value)
    except Exception:
        pass
    return True


def _lerp_hex(c1, c2, frac):
    """Linear-interpolate two '#rrggbb' colors; frac in [0, 1]."""
    r1, g1, b1 = _hex_to_rgb(c1)
    r2, g2, b2 = _hex_to_rgb(c2)
    r = int(r1 + (r2 - r1) * frac)
    g = int(g1 + (g2 - g1) * frac)
    b = int(b1 + (b2 - b1) * frac)
    return f'#{r:02x}{g:02x}{b:02x}'


_DOT_IMG_CACHE = {}


def _dot_image(diameter, color):
    """A smooth, anti-aliased filled circle as a PhotoImage, transparent
    outside the disc. Rendered at 4x then LANCZOS-downscaled so the edges are
    clean (a font glyph's bounding box is asymmetric, which made the dot look
    off-centre; a rendered disc gives exact size and centring). Cached by
    (diameter, color) since the breathing cycle reuses a small set of colors.
    """
    key = (diameter, color)
    img = _DOT_IMG_CACHE.get(key)
    if img is None:
        ss = 4
        d = diameter * ss
        im = Image.new('RGBA', (d, d), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse((0, 0, d - 1, d - 1), fill=color)
        im = im.resize((diameter, diameter), Image.LANCZOS)
        img = ImageTk.PhotoImage(im)
        _DOT_IMG_CACHE[key] = img
    return img


_RING_IMG_CACHE = {}
_RING_PIC_CACHE = {}
RING_ICON_INK = {'claude': '#DA7756', 'gemini': '#8AB4F8'}


def _ring_dot_at(size, rad, gap):
    """The green dot of a ring `size` across, `rad` its radius and `gap`
    what is left between it and the ring, in pixels: top right, on the
    ring's diagonal, past the corner of the ring's picture when it needs
    the room there is beside it. In that corner it touched the ring (the
    user, 14/12). Returns its centre (x, y) from the picture's top left,
    and its radius."""
    rr = size / 2.0
    far = (rr + gap + rad) / math.sqrt(2)
    return rr + far, rr - far, rad


def _ring_dot_room(size, rad, gap):
    """How far the dot (_ring_dot_at) reaches past the ring's picture, up
    and to the right, in whole pixels: one at least."""
    x, y, rad = _ring_dot_at(size, rad, gap)
    return max(1, int(math.ceil(max(x + rad - size, rad - y))))


# How wide a service's logo is drawn inside its ring, as a share of the ring.
RING_LOGO_SHARE = 0.46
_LOGO_CACHE = {}


def _logo(kind, px):
    """A service's own logo (LOGO_FILES) at `px` pixels, RGBA, or None when
    it has none or its file is missing: the ring then draws its own shape."""
    key = (kind, px)
    if key not in _LOGO_CACHE:
        img = None
        path = LOGO_FILES.get(kind)
        try:
            if path and os.path.isfile(path):
                img = Image.open(path).convert('RGBA').resize((px, px), Image.LANCZOS)
        except Exception:
            img = None
        _LOGO_CACHE[key] = img
    return _LOGO_CACHE[key]


def _ring_image(size, width, pct, color, track, bg, kind, ink, dot_r, dot_gap, dot=None):
    """One limit of the ring layout as a PhotoImage: a ring `width` thick,
    filled clockwise from the top for `pct` percent, around the icon of whose
    limit it is ('claude', 'gemini', 'third' for the models another service
    resells, anything else for a limit of no known family).

    Drawn at 4x and scaled down, as the dots are: Tk's own arcs are not
    anti-aliased, and at this size a jagged circle is all there is to see.
    On the window's colour rather than on transparency, which Tk composes
    with a hard edge. Claude and Gemini are their own logos (_logo, the
    user's choice in 2.13: a drawn star was not Claude's); the other icons
    are drawn here. Cached by everything it is made of.
    """
    whole = None if pct is None else max(0, min(100, int(round(pct))))
    key = ('ring', size, width, whole, color, track, bg, kind, ink, dot_r, dot_gap, dot)
    img = _RING_IMG_CACHE.get(key)
    if img is not None:
        return img
    if len(_RING_IMG_CACHE) > 800:
        # Every percentage and every breath of the dot is a picture: kept
        # from growing without end (the labels hold the ones they show).
        _RING_IMG_CACHE.clear()
    room = _ring_dot_room(size, dot_r, dot_gap)
    pic = _ring_render(size, width, whole, color, track, bg, kind, ink, dot_r, dot_gap, dot)
    img = ImageTk.PhotoImage(pic.crop((room, room, room + size, room + size)))
    _RING_IMG_CACHE[key] = img
    return img


def _ring_dot_piece(size, width, pct, color, track, bg, kind, ink, dot_r, dot_gap, dot):
    """The piece of a ring's picture round its green dot, with the room
    past the picture the dot reaches into: laid over the ring's label, at
    (x, y) from its top left, it shows the whole dot and moves nothing
    (_place_ring_dot). Returns (PhotoImage, x, y)."""
    whole = None if pct is None else max(0, min(100, int(round(pct))))
    key = ('dot', size, width, whole, color, track, bg, kind, ink, dot_r, dot_gap, dot)
    got = _RING_IMG_CACHE.get(key)
    if got is not None:
        return got
    if len(_RING_IMG_CACHE) > 800:
        _RING_IMG_CACHE.clear()
    room = _ring_dot_room(size, dot_r, dot_gap)
    x, y, rad = _ring_dot_at(size, dot_r, dot_gap)
    x0 = max(0, int(math.floor(x - rad)) - 1)
    y1 = min(size, int(math.ceil(y + rad)) + 1)
    pic = _ring_render(size, width, whole, color, track, bg, kind, ink, dot_r, dot_gap, dot)
    img = ImageTk.PhotoImage(pic.crop((room + x0, 0, room + size + room, room + y1)))
    got = (img, x0, -room)
    _RING_IMG_CACHE[key] = got
    return got


def _ring_render(size, width, whole, color, track, bg, kind, ink, dot_r, dot_gap, dot):
    """The ring of _ring_image as a PIL picture, with _ring_dot_room
    pixels of the window's colour round it, where its dot reaches."""
    key = (size, width, whole, color, track, bg, kind, ink, dot_r, dot_gap, dot)
    im = _RING_PIC_CACHE.get(key)
    if im is not None:
        return im
    if len(_RING_PIC_CACHE) > 400:
        _RING_PIC_CACHE.clear()
    ss = 4
    side, thick = size * ss, width * ss
    # Drawn with the room the dot reaches into round it: the ring's own
    # picture and the piece of the dot past it are cut from this one
    # render, so the two meet pixel for pixel.
    room = _ring_dot_room(size, dot_r, dot_gap)
    o = room * ss
    total = size + 2 * room
    im = Image.new('RGB', (total * ss, total * ss), bg)
    d = ImageDraw.Draw(im)
    box = (o, o, o + side - 1, o + side - 1)
    d.arc(box, 0, 360, fill=track, width=thick)
    c = o + (side - 1) / 2.0
    if whole:
        # The stroke's middle, from the centre: the ring's radius less half
        # its width. Not from `c`, which counts the room round the ring
        # too: the round ends were drawn outside the ring (14/12).
        mid = (side - 1) / 2.0 - thick / 2.0

        def cap(angle):
            x = c + mid * math.cos(math.radians(angle))
            y = c + mid * math.sin(math.radians(angle))
            d.ellipse((x - thick / 2.0, y - thick / 2.0, x + thick / 2.0, y + thick / 2.0),
                      fill=color)

        end = -90 + 3.6 * whole
        if whole >= 100:
            d.arc(box, 0, 360, fill=color, width=thick)
        else:
            d.arc(box, -90, end, fill=color, width=thick)
            cap(-90)
            cap(end)
    if dot is not None:
        # The green dot of a reading about to come or on its way, `dot`
        # twelfths bright (_ring_dot_at).
        x, y, rad = _ring_dot_at(size, dot_r, dot_gap)
        cx_, cy_, rad = o + x * ss, o + y * ss, rad * ss
        d.ellipse((cx_ - rad, cy_ - rad, cx_ + rad, cy_ + rad),
                  fill=_lerp_hex(bg, DOT_GREEN, dot / 12.0))
    # A service's own logo is laid on the finished ring, at its final size:
    # scaled once from its large picture, it stays sharp.
    logo = _logo(kind, max(6, int(round(size * RING_LOGO_SHARE))))
    if logo is not None:
        out = im.resize((total, total), Image.LANCZOS)
        off = room + (size - logo.width) // 2
        out.paste(logo, (off, off), logo)
        _RING_PIC_CACHE[key] = out
        return out
    # The icon: about two fifths of the ring across.
    r = side * 0.2
    pen = max(ss, int(round(side / 26.0)))
    tint = RING_ICON_INK.get(kind, ink)

    def stroke(x0, y0, x1, y1):
        d.line((x0, y0, x1, y1), fill=tint, width=pen)
        for x, y in ((x0, y0), (x1, y1)):
            d.ellipse((x - pen / 2.0, y - pen / 2.0, x + pen / 2.0, y + pen / 2.0), fill=tint)

    if kind == 'claude':
        for k in range(8):
            a = math.radians(45 * k)
            stroke(c + 0.38 * r * math.cos(a), c + 0.38 * r * math.sin(a),
                   c + r * math.cos(a), c + r * math.sin(a))
    elif kind == 'gemini':
        # A four-pointed spark: four curves from point to point, each pulled
        # towards the centre.
        tips = [(0, -1), (1, 0), (0, 1), (-1, 0)]
        pts = []
        for k in range(4):
            (ax, ay), (bx, by) = tips[k], tips[(k + 1) % 4]
            mx, my = (ax + bx) * 0.09, (ay + by) * 0.09
            for step in range(12):
                u = step / 12.0
                pts.append((c + r * 1.08 * ((1 - u) ** 2 * ax + 2 * u * (1 - u) * mx + u * u * bx),
                            c + r * 1.08 * ((1 - u) ** 2 * ay + 2 * u * (1 - u) * my + u * u * by)))
        d.polygon(pts, fill=tint)
    elif kind == 'third':
        for dx in (-0.36 * r, 0.36 * r):
            d.ellipse((c + dx - 0.6 * r, c - 0.6 * r, c + dx + 0.6 * r, c + 0.6 * r),
                      outline=tint, width=pen)
    else:
        d.ellipse((c - 0.62 * r, c - 0.62 * r, c + 0.62 * r, c + 0.62 * r),
                  outline=tint, width=pen)
    out = im.resize((total, total), Image.LANCZOS)
    _RING_PIC_CACHE[key] = out
    return out


def _render_pill_image(w, h, color, radius=None, outline=None, outline_w=1):
    """Render an anti-aliased pill as a PhotoImage.

    Supersamples at 4x then downscales with LANCZOS so the curves are smooth
    instead of the aliased staircase that tkinter's native oval produces.
    `outline` draws a border in that colour, which is how a button that leaves
    the app is marked without giving it the weight of a filled one. Cached by
    every parameter because buttons rarely change dimensions.
    """
    if radius is None:
        radius = h // 2
    key = (w, h, color, radius, outline, outline_w)
    cached = _PILL_IMAGE_CACHE.get(key)
    if cached is not None:
        return cached
    scale = 4
    img = Image.new('RGBA', (w * scale, h * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        (0, 0, w * scale - 1, h * scale - 1),
        radius=radius * scale,
        fill=_hex_to_rgb(color) + (255,),
        outline=(_hex_to_rgb(outline) + (255,)) if outline else None,
        width=outline_w * scale if outline else 0,
    )
    img = img.resize((w, h), Image.LANCZOS)
    photo = ImageTk.PhotoImage(img)
    _PILL_IMAGE_CACHE[key] = photo
    return photo


def make_pill_button(parent, *, text, font, fg, bg, hover_bg, cmd,
                     icon=None, icon_font=None, padx=16, pady=8, parent_bg=None,
                     outline=None, outline_w=1):
    """Pill-shaped button with smooth (anti-aliased) curves.

    The pill background is a PIL image rendered at 4x and downscaled with
    LANCZOS so the rounded edges are clean on any display. Text and optional
    emoji icon are drawn on the Canvas above the image. `parent_bg` overrides
    the Canvas background so the pill blends with non-standard surfaces
    (e.g. the orange update banner).
    """
    parent.update_idletasks()
    m = tk.Label(parent, text=text, font=font)
    m.update_idletasks()
    text_w, text_h = m.winfo_reqwidth(), m.winfo_reqheight()
    m.destroy()

    icon_w = 0
    icon_h = 0
    if icon:
        mi = tk.Label(parent, text=icon, font=icon_font or font)
        mi.update_idletasks()
        icon_w, icon_h = mi.winfo_reqwidth(), mi.winfo_reqheight()
        mi.destroy()

    gap = 8 if icon else 0
    content_h = max(text_h, icon_h)
    btn_w = text_w + icon_w + gap + padx * 2
    btn_h = content_h + pady * 2

    canvas_bg = parent_bg if parent_bg is not None else parent.cget('bg')
    cv = tk.Canvas(parent, width=btn_w, height=btn_h,
                   bg=canvas_bg, highlightthickness=0, bd=0, cursor='hand2')

    img_normal = _render_pill_image(btn_w, btn_h, bg, outline=outline,
                                    outline_w=outline_w)
    img_hover  = _render_pill_image(btn_w, btn_h, hover_bg, outline=outline,
                                    outline_w=outline_w)
    # Keep refs on the widget so Python GC doesn't reap the PhotoImages.
    cv._pill_normal = img_normal
    cv._pill_hover  = img_hover
    cv._pill_outline = outline
    bg_item = cv.create_image(0, 0, image=img_normal, anchor='nw')

    cy = btn_h / 2
    if icon:
        # Center the icon+text pair as a group so measurement padding on the
        # text Label doesn't pull everything visually to one side.
        content_w = icon_w + gap + text_w
        start_x = (btn_w - content_w) / 2
        cv.create_text(start_x, cy - 1, text=icon, fill=fg,
                       font=icon_font or font, anchor='w')
        cv.create_text(start_x + icon_w + gap, cy, text=text,
                       fill=fg, font=font, anchor='w')
    else:
        # Anchor the Canvas text to the pill's geometric center.
        cv.create_text(btn_w / 2, cy, text=text, fill=fg,
                       font=font, anchor='center')

    cv.bind('<Enter>', lambda e: cv.itemconfigure(bg_item, image=img_hover))
    cv.bind('<Leave>', lambda e: cv.itemconfigure(bg_item, image=img_normal))
    cv.bind('<Button-1>', lambda e: cmd())
    return cv


def dwm_round(win, shadow=True):
    """Apply W11 rounded corners via DWM (no-op on W10)."""
    try:
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        if not hwnd:
            hwnd = win.winfo_id()
        val = ctypes.c_int(2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 33, ctypes.byref(val), ctypes.sizeof(val))
        if not shadow:
            GCL_STYLE = -26
            style = ctypes.windll.user32.GetClassLongPtrW(hwnd, GCL_STYLE)
            ctypes.windll.user32.SetClassLongPtrW(
                hwnd, GCL_STYLE, style & ~0x00020000)
            class MARGINS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_int), ("r", ctypes.c_int),
                            ("t", ctypes.c_int), ("b", ctypes.c_int)]
            m = MARGINS(0, 0, 0, 0)
            ctypes.windll.dwmapi.DwmExtendFrameIntoClientArea(
                hwnd, ctypes.byref(m))
    except Exception:
        pass


# ═══════════════════════════════════════════════════════
# Per-monitor geometry (Win32)
# ═══════════════════════════════════════════════════════
# Tk's winfo_vroot* only expose the bounding box of all monitors, which stays
# rectangular even when the physical layout is L-shaped. A saved position can
# then sit in an empty gap between monitors: inside the bounding box yet off
# every real screen, so the window is invisible. These helpers query
# the actual monitors so the check matches what Windows can really display.

class _RECT(ctypes.Structure):
    _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long),
                ('right', ctypes.c_long), ('bottom', ctypes.c_long)]


class _POINT(ctypes.Structure):
    _fields_ = [('x', ctypes.c_long), ('y', ctypes.c_long)]


_OWN_U32 = []


def _own_window_at(x, y):
    """Whether the window at the screen point (x, y) is one of this
    process's own: the widget, its menu, a tip, a dialog. In doubt, yes.
    A user32 of its own, so that the types set here touch no other
    caller of ctypes.windll.user32."""
    try:
        if not _OWN_U32:
            u = ctypes.WinDLL('user32')
            u.WindowFromPoint.argtypes = [_POINT]
            u.WindowFromPoint.restype = ctypes.c_void_p
            u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p,
                                                   ctypes.POINTER(ctypes.c_ulong)]
            u.GetWindowThreadProcessId.restype = ctypes.c_ulong
            _OWN_U32.append(u)
        u = _OWN_U32[0]
        hwnd = u.WindowFromPoint(_POINT(x, y))
        if not hwnd:
            return False
        pid = ctypes.c_ulong(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value == os.getpid()
    except Exception:
        return True


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [('cbSize', ctypes.c_ulong), ('rcMonitor', _RECT),
                ('rcWork', _RECT), ('dwFlags', ctypes.c_ulong),
                ('szDevice', ctypes.c_wchar * 32)]


class _DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [('cb', ctypes.c_ulong), ('DeviceName', ctypes.c_wchar * 32),
                ('DeviceString', ctypes.c_wchar * 128), ('StateFlags', ctypes.c_ulong),
                ('DeviceID', ctypes.c_wchar * 128), ('DeviceKey', ctypes.c_wchar * 128)]


_EDD_GET_DEVICE_INTERFACE_NAME = 0x1
_DISPLAY_DEVICE_ACTIVE = 0x1
_MONITOR_DEFAULTTONULL = 0
_MONITOR_DEFAULTTOPRIMARY = 1
_MONITOR_DEFAULTTONEAREST = 2
_MONITORENUMPROC = ctypes.WINFUNCTYPE(
    ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
try:
    ctypes.windll.user32.MonitorFromRect.restype = ctypes.c_void_p
    ctypes.windll.user32.MonitorFromRect.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    ctypes.windll.user32.GetMonitorInfoW.restype = ctypes.c_int
    ctypes.windll.user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    ctypes.windll.user32.EnumDisplayDevicesW.restype = ctypes.c_int
    ctypes.windll.user32.EnumDisplayDevicesW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong]
except Exception:
    pass


def _monitor_of(x, y, w, h, flag):
    """(device, rcMonitor, rcWork) of the monitor the given rect sits on, with
    the two rects as (l, t, r, b) tuples. With _MONITOR_DEFAULTTONULL returns
    None when the rect intersects no connected monitor; _MONITOR_DEFAULTTONEAREST
    and _MONITOR_DEFAULTTOPRIMARY always return a monitor."""
    try:
        r = _RECT(int(x), int(y), int(x + w), int(y + h))
        hmon = ctypes.windll.user32.MonitorFromRect(ctypes.byref(r), flag)
        if not hmon:
            return None
        mi = _MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(_MONITORINFOEXW)
        if not ctypes.windll.user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return None
        m, wk = mi.rcMonitor, mi.rcWork
        return (mi.szDevice,
                (m.left, m.top, m.right, m.bottom),
                (wk.left, wk.top, wk.right, wk.bottom))
    except Exception:
        return None


def _enum_monitors():
    """List every connected monitor as (device, (l, t, r, b) bounds)."""
    mons = []

    def _cb(hmon, hdc, lprc, data):
        try:
            mi = _MONITORINFOEXW()
            mi.cbSize = ctypes.sizeof(_MONITORINFOEXW)
            if ctypes.windll.user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                m = mi.rcMonitor
                mons.append((mi.szDevice, (m.left, m.top, m.right, m.bottom)))
        except Exception:
            pass
        return 1

    try:
        ctypes.windll.user32.EnumDisplayMonitors(
            None, None, _MONITORENUMPROC(_cb), 0)
    except Exception:
        pass
    return mons


def _primary_bounds():
    """(l, t, r, b) of the primary monitor, or None. Windows always puts the
    primary's top-left corner at the virtual-desktop origin, so the monitor
    holding (0, 0) is the primary one."""
    info = _monitor_of(0, 0, 1, 1, _MONITOR_DEFAULTTOPRIMARY)
    return info[1] if info else None


def _monitor_id(device):
    """The hardware identity of the monitor on a \\\\.\\DISPLAYn device, or ''
    when Windows gives none: its interface path, which holds the model read
    from its EDID and the port it is plugged into
    (\\\\?\\DISPLAY#SAM0E41#5&2b25e848&0&UID4353#{...}). Unlike the DISPLAYn
    name it stays the same between boots, and when another screen is made the
    primary, which nothing else here can tell apart from a swap of the names
    (review of #18). It belongs to the port, not to the unit: plugged into
    another port or dock the same monitor gets a new path (_on_anchor_monitor
    lets it take the new one), and two monitors of one model with their cables
    swapped trade paths. The first active monitor of the device is read: a
    mirrored device lists more than one, and a driver may list an inactive
    one first, which can be a monitor no longer there; with none active,
    none, and the rules decide."""
    try:
        for child in range(8):
            dd = _DISPLAY_DEVICEW()
            dd.cb = ctypes.sizeof(_DISPLAY_DEVICEW)
            if not ctypes.windll.user32.EnumDisplayDevicesW(
                    device, child, ctypes.byref(dd), _EDD_GET_DEVICE_INTERFACE_NAME):
                break
            if dd.DeviceID and dd.StateFlags & _DISPLAY_DEVICE_ACTIVE:
                return dd.DeviceID
    except Exception:
        pass
    return ''


def _monitor_model(path):
    """The model in a monitor's interface path (_monitor_id): the maker and
    product code its EDID gives, SAM0E41 in \\\\?\\DISPLAY#SAM0E41#5&...#{...};
    the whole path when it has no such part."""
    parts = (path or '').split('#')
    return (parts[1] if len(parts) > 2 else path or '').upper()


def _monitor_signature():
    """A hashable snapshot of the connected monitors (device + bounds) so a
    live layout or resolution change can be detected between polls."""
    return tuple(sorted(_enum_monitors()))


def _place_on_screen(x, y, w, h, min_visible=20):
    """Keep a saved window position visible after a monitor-layout change.

    Returns (x, y, moved). If at least `min_visible` px of the rect show on a
    connected monitor (full bounds, taskbar area included, so a widget parked
    on the taskbar is left where it is), the position is returned unchanged.
    Otherwise it is clamped into the work area of the monitor it overlaps, or
    the primary monitor if it overlaps none (moved=True), so it lands fully on
    screen; the user can drag it back.
    """
    on = _monitor_of(x, y, w, h, _MONITOR_DEFAULTTONULL)
    if on:
        _dev, (ml, mt, mr, mb), _wk = on
        if (min(x + w, mr) - max(x, ml) >= min_visible and
                min(y + h, mb) - max(y, mt) >= min_visible):
            return x, y, False
    fallback = _monitor_of(x, y, w, h, _MONITOR_DEFAULTTOPRIMARY)
    if not fallback:
        return x, y, False
    _dev, _m, (wl, wt, wr, wb) = fallback
    nx = max(wl, min(int(x), wr - w))
    ny = max(wt, min(int(y), wb - h))
    return nx, ny, True


# ═══════════════════════════════════════════════════════
# Showing a window whole
# ═══════════════════════════════════════════════════════
# 🔴 Measured on 2026-09-27, after the user found the menu and the account
# windows opening "broken, built in bands, with black rows through them": a
# Tk window parked off every screen is not painted at all (captured with
# PrintWindow: 48000 black pixels out of 48000). Every menu and dialog was
# built out there so that the building would not show, then moved onto the
# screen still empty and painted there piece by piece, in front of the user,
# and the dialogs were then measured and moved two or three times more, each
# move shifting everything in them. Now a new window is cloaked by DWM from
# its first map (laid out, painted and composed, but not shown), placed and
# painted where it belongs, and uncloaked in one frame once Tk has finished
# with it (Widget._present). A window on show that has to change is covered
# by a still picture of itself while the real one changes out of sight
# (Widget._hold). The same window cloaked at its real place was found whole
# after one turn of the event loop. The widget's own window changes the same
# way when the expand dot or the mode switch reshapes it (Widget._reshape).
#
# Private handles on the system libraries, so that the prototypes set here do
# not change the ones the rest of the file relies on through ctypes.windll.

_PARK = -20000              # where a new window is first mapped: off every screen
_DWMWA_CLOAK = 13
_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_SRCCOPY = 0x00CC0020
_HWND_TOPMOST = -1
_SWP_NOSIZE, _SWP_NOMOVE, _SWP_NOACTIVATE, _SWP_SHOWWINDOW = 0x1, 0x2, 0x10, 0x40
_STM_SETIMAGE = 0x0172
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_APPWINDOW = 0x00040000
_WS_EX_LAYERED = 0x00080000
_STILL_STYLE = (0x80000000       # a popup
                | 0x0000000E     # SS_BITMAP: the system paints the picture
                | 0x00000100)    # SS_NOTIFY: a click stops on it, never below it
_STILL_EX = (0x00000080          # tool window: no taskbar button
             | 0x00000008        # topmost, like every window of the widget
             | 0x08000000)       # never activated, never takes the focus


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [('biSize', ctypes.c_uint32), ('biWidth', ctypes.c_int32),
                ('biHeight', ctypes.c_int32), ('biPlanes', ctypes.c_uint16),
                ('biBitCount', ctypes.c_uint16), ('biCompression', ctypes.c_uint32),
                ('biSizeImage', ctypes.c_uint32), ('biXPelsPerMeter', ctypes.c_int32),
                ('biYPelsPerMeter', ctypes.c_int32), ('biClrUsed', ctypes.c_uint32),
                ('biClrImportant', ctypes.c_uint32)]


def _show_api():
    """The Win32 and DWM calls below, with their prototypes, or None when they
    cannot be had: every window then shows as it is placed, as before."""
    try:
        from ctypes import wintypes as wt
        u32 = ctypes.WinDLL('user32', use_last_error=True)
        g32 = ctypes.WinDLL('gdi32')
        k32 = ctypes.WinDLL('kernel32')
        dwm = ctypes.WinDLL('dwmapi')
        H = ctypes.c_void_p
        protos = (
            (u32.GetParent, H, [H]),
            (u32.GetWindowRect, wt.BOOL, [H, ctypes.POINTER(wt.RECT)]),
            (u32.GetUpdateRect, wt.BOOL, [H, ctypes.c_void_p, wt.BOOL]),
            (u32.GetWindowDC, H, [H]),
            (u32.ReleaseDC, ctypes.c_int, [H, H]),
            (u32.MonitorFromRect, H, [ctypes.POINTER(wt.RECT), wt.DWORD]),
            (u32.CreateWindowExW, H, [wt.DWORD, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                      wt.DWORD, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, H, H, H, H]),
            (u32.SendMessageW, H, [H, ctypes.c_uint, H, H]),
            (u32.UpdateWindow, wt.BOOL, [H]),
            (u32.RedrawWindow, wt.BOOL, [H, ctypes.c_void_p, H, ctypes.c_uint]),
            (u32.DestroyWindow, wt.BOOL, [H]),
            (u32.SetWindowPos, wt.BOOL, [H, H, ctypes.c_int, ctypes.c_int,
                                         ctypes.c_int, ctypes.c_int, ctypes.c_uint]),
            (u32.GetWindowLongW, ctypes.c_long, [H, ctypes.c_int]),
            (u32.GetLayeredWindowAttributes, wt.BOOL,
             [H, ctypes.POINTER(wt.DWORD), ctypes.POINTER(ctypes.c_ubyte),
              ctypes.POINTER(wt.DWORD)]),
            (u32.SetLayeredWindowAttributes, wt.BOOL,
             [H, wt.DWORD, ctypes.c_ubyte, wt.DWORD]),
            (g32.CreateCompatibleDC, H, [H]),
            (g32.CreateDIBSection, H, [H, ctypes.POINTER(_BITMAPINFOHEADER), ctypes.c_uint,
                                       ctypes.POINTER(ctypes.c_void_p), H, wt.DWORD]),
            (g32.SelectObject, H, [H, H]),
            (g32.BitBlt, wt.BOOL, [H, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, H, ctypes.c_int, ctypes.c_int,
                                   wt.DWORD]),
            (g32.DeleteObject, wt.BOOL, [H]),
            (g32.DeleteDC, wt.BOOL, [H]),
            (g32.GdiFlush, wt.BOOL, []),
            (k32.GetModuleHandleW, H, [ctypes.c_wchar_p]),
            (dwm.DwmSetWindowAttribute, ctypes.c_long,
             [H, wt.DWORD, ctypes.c_void_p, wt.DWORD]),
        )
        for fn, res, args in protos:
            fn.restype, fn.argtypes = res, args
        return {'u32': u32, 'g32': g32, 'k32': k32, 'dwm': dwm, 'wt': wt}
    except Exception:
        return None


_SHOW = _show_api()


def _frame_of(win):
    """The window Windows knows for a Tk toplevel: Tk hands back a child of it."""
    child = win.winfo_id()
    if _SHOW is None:
        return child
    return _SHOW['u32'].GetParent(child) or child


def _set_cloak(hwnd, on):
    """Take a window off the screen (on) or put it back, through DWM, without
    unmapping it: meanwhile it goes on being laid out and painted. True when
    DWM did it."""
    if _SHOW is None or not hwnd:
        return False
    try:
        v = ctypes.c_int(1 if on else 0)
        return _SHOW['dwm'].DwmSetWindowAttribute(
            hwnd, _DWMWA_CLOAK, ctypes.byref(v), ctypes.sizeof(v)) == 0
    except Exception:
        return False


def _on_taskbar(hwnd):
    """True when the window has a button on the taskbar: the widget's own
    does when the user turned it on (show_in_taskbar). Unknown counts as yes."""
    if _SHOW is None or not hwnd:
        return True
    try:
        ex = _SHOW['u32'].GetWindowLongW(hwnd, _GWL_EXSTYLE)
    except Exception:
        return True
    return bool(ex & _WS_EX_APPWINDOW) or not (ex & _WS_EX_TOOLWINDOW)


def _unpainted(win):
    """True while some part of the toplevel still waits for the paint message
    Windows sends before Tk draws it. Toplevels it hosts (a tooltip) are not
    part of it."""
    if _SHOW is None:
        return False
    try:
        hwnds = [_frame_of(win)]
        todo = [win]
        while todo:
            w = todo.pop()
            hwnds.append(w.winfo_id())
            todo.extend(c for c in w.winfo_children() if not isinstance(c, tk.Toplevel))
    except tk.TclError:
        return False
    return any(_SHOW['u32'].GetUpdateRect(h, None, False) for h in hwnds)


def _paint_now(win):
    """Deliver at once every paint message the toplevel is waiting for.

    Windows hands them out one per turn of the event loop, and a menu is some
    fifty windows: measured, the menu waited close to 200 ms for its last
    one. Tk turns each into an Expose event, drawn at the next idle."""
    if _SHOW is not None:
        try:
            # RDW_UPDATENOW | RDW_ALLCHILDREN: paints what is invalid, nothing more.
            _SHOW['u32'].RedrawWindow(_frame_of(win), None, None, 0x0100 | 0x0080)
        except (tk.TclError, OSError):
            pass


def _gdi_flush():
    if _SHOW is not None:
        try:
            _SHOW['g32'].GdiFlush()
        except Exception:
            pass


class _Still:
    """A still picture of a window on show, in its place.

    The window's own pixels, read from its surface, shown by a plain system
    STATIC popup set directly above it in the z-order and given the same
    corners and the same translucency (the widget's own window is 0.94
    opaque: a solid picture of it stood out while it was up). Taking the
    real window away behind it changes no pixel on screen. From its surface and not from the screen: a screen grab of the
    account list took in the account page lying over it, and would have left
    the page's ghost behind when the page was redrawn smaller. Built cloaked,
    painted at once (UpdateWindow), and uncloaked whole. It is never
    activated and answers nothing: a click on it is lost, as a click on a
    window being rebuilt always was.
    """

    def __init__(self, hwnd, rounded=True):
        api = _SHOW
        if api is None:
            raise OSError('no window API')
        u32, g32, wt = api['u32'], api['g32'], api['wt']
        self.hwnd = self._bmp = None
        r = wt.RECT()
        if not u32.GetWindowRect(hwnd, ctypes.byref(r)):
            raise OSError('the window has no rectangle')
        if not u32.MonitorFromRect(ctypes.byref(r), 0):   # MONITOR_DEFAULTTONULL
            raise OSError('the window is on no screen: nothing to keep still')
        x, y, w, h = r.left, r.top, r.right - r.left, r.bottom - r.top
        if w <= 0 or h <= 0:
            raise OSError('the window has no size')
        self.rect = (x, y, w, h)
        # 24 bits: no alpha channel for the system to blend the picture with.
        bi = _BITMAPINFOHEADER(ctypes.sizeof(_BITMAPINFOHEADER), w, -h, 1, 24, 0, 0, 0, 0, 0, 0)
        key, alpha, flags = wt.DWORD(), ctypes.c_ubyte(), wt.DWORD()
        layered = bool(u32.GetLayeredWindowAttributes(hwnd, ctypes.byref(key),
                                                      ctypes.byref(alpha), ctypes.byref(flags)))
        bits = ctypes.c_void_p()
        src = u32.GetWindowDC(hwnd)
        mem = g32.CreateCompatibleDC(src)
        self._bmp = g32.CreateDIBSection(mem, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
        try:
            if not self._bmp:
                raise OSError('no memory for the picture')
            old = g32.SelectObject(mem, self._bmp)
            ok = g32.BitBlt(mem, 0, 0, w, h, src, 0, 0, _SRCCOPY)
            g32.SelectObject(mem, old)
            if not ok:
                raise OSError('the window could not be read')
            self.hwnd = u32.CreateWindowExW(_STILL_EX | (_WS_EX_LAYERED if layered else 0),
                                            'Static', None, _STILL_STYLE,
                                            x, y, w, h, None, None,
                                            api['k32'].GetModuleHandleW(None), None)
            if not self.hwnd:
                raise OSError('the still window could not be created')
            if layered and not u32.SetLayeredWindowAttributes(self.hwnd, key.value,
                                                              alpha.value, flags.value):
                raise OSError('the still window could not take the translucency')
            if not _set_cloak(self.hwnd, True):
                raise OSError('the still window could not be cloaked')
            if rounded:
                pref = ctypes.c_int(2)                     # DWMWCP_ROUND, as dwm_round
                api['dwm'].DwmSetWindowAttribute(self.hwnd, _DWMWA_WINDOW_CORNER_PREFERENCE,
                                                 ctypes.byref(pref), ctypes.sizeof(pref))
            u32.SendMessageW(self.hwnd, _STM_SETIMAGE, None, self._bmp)   # IMAGE_BITMAP
            if not self.seat(hwnd, show=True):
                raise OSError('the still window could not be shown')
            u32.UpdateWindow(self.hwnd)
            _gdi_flush()
            _set_cloak(self.hwnd, False)
        except Exception:
            self.close()
            raise
        finally:
            g32.DeleteDC(mem)
            u32.ReleaseDC(hwnd, src)

    def seat(self, hwnd, show=False):
        """Directly above the window `hwnd`, below whatever is above it: put
        just under it, and the window then put under the picture. Only our
        own windows are named to Windows. The picture used to be put after
        the window above, and when that one was the system's
        (ForegroundStaging, which Windows keeps over the topmost windows, the
        widget's included) Windows refused, access denied (measured
        2026-09-28): the picture never showed, and the window it stood for
        went blank while it changed. The windows a window owns (the widget's
        popups) stay above it, and so above its picture."""
        u32 = _SHOW['u32']
        flags = _SWP_NOSIZE | _SWP_NOMOVE | _SWP_NOACTIVATE
        if not self.hwnd or not u32.SetWindowPos(self.hwnd, hwnd, 0, 0, 0, 0,
                                                 flags | (_SWP_SHOWWINDOW if show else 0)):
            return False
        u32.SetWindowPos(hwnd, self.hwnd, 0, 0, 0, 0, flags)
        return True

    def lift(self):
        """Back to the top of the topmost band, just after its window was."""
        if self.hwnd:
            _SHOW['u32'].SetWindowPos(self.hwnd, ctypes.c_void_p(_HWND_TOPMOST), 0, 0, 0, 0,
                                      _SWP_NOSIZE | _SWP_NOMOVE | _SWP_NOACTIVATE)

    def close(self):
        hwnd, bmp, self.hwnd, self._bmp = self.hwnd, self._bmp, None, None
        u32, g32 = _SHOW['u32'], _SHOW['g32']
        if hwnd:
            try:
                # The control may have kept a copy of its own: it is handed back
                # here, and freed with ours.
                held = u32.SendMessageW(hwnd, _STM_SETIMAGE, None, None)
                if held and held != bmp:
                    g32.DeleteObject(held)
                u32.DestroyWindow(hwnd)
            except Exception:
                pass
        if bmp:
            g32.DeleteObject(bmp)


# ═══════════════════════════════════════════════════════
# API
# ═══════════════════════════════════════════════════════

_BROWSER_UA = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36'
)


# Schannel status codes reported when the revocation check could not be
# completed (CRYPT_E_NO_REVOCATION_CHECK / CRYPT_E_REVOCATION_OFFLINE). They
# mean "could not verify", not "the certificate is revoked": a VPN, filtering
# DNS or security suite is blocking the CA's OCSP/CRL endpoint.
_REVOCATION_HINTS = ('0x80092012', '0x80092013', 'revocation')

# curl exit codes worth explaining in the user's own words.
CURL_COULDNT_RESOLVE_HOST = 6
CURL_COULDNT_CONNECT = 7
CURL_OPERATION_TIMEDOUT = 28
CURL_SSL_CONNECT_ERROR = 35
CURL_SEND_ERROR = 55
CURL_RECV_ERROR = 56
CURL_PEER_FAILED_VERIFICATION = 60

# Failures that are usually gone a moment later: a laptop resuming from
# standby, a VPN reconnecting, a connection dropped mid-flight. Worth one
# retry before telling the user anything is wrong.
_TRANSIENT_EXITS = (CURL_COULDNT_RESOLVE_HOST, CURL_COULDNT_CONNECT,
                    CURL_OPERATION_TIMEDOUT, CURL_SEND_ERROR, CURL_RECV_ERROR)
TRANSIENT_RETRY_DELAY_S = 1.5


# Anything account-identifying that must never reach a log, an error message
# or the self-test report, which users are asked to paste into public issues.
_SECRET_PATTERNS = (
    (re.compile(r'sk-ant-[A-Za-z0-9_\-]+'), 'sk-ant-***'),
    # Credentials in a URL, before the email rule can nibble at them. Matches a
    # bare intranet host too, which is the common shape of a corporate proxy.
    (re.compile(r'//[^/\s@]+@'), '//<redacted>@'),
    (re.compile(r'\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b'), '<org-id>'),
    (re.compile(r'[\w.+-]+@[\w-]+\.[\w.-]+'), '<redacted>'),
    # Up to the next path separator, not the next space: a Windows account
    # name can contain one ("C:\\Users\\Mario Rossi\\...").
    # With one backslash or two, or forward slashes: str(OSError) quotes
    # its path with repr(), which doubles every backslash, and the rule
    # never matched the lines that needed it (review of 2026-09-26).
    (re.compile(r'(?i)([A-Z]:(?:\\{1,2}|/)Users(?:\\{1,2}|/))[^\\/\r\n"\']+'),
     r'\1<user>'),
)


def _redact(text):
    """Strip account-identifying values from text that will be shown or shared.

    Applied at the points where such text enters the program rather than
    trusted to each caller, so a new caller cannot leak by omission. Covers
    session keys, organization ids, email addresses, credentials embedded in a
    proxy URL, and the Windows account name in a file path.
    """
    out = str(text)
    for pattern, replacement in _SECRET_PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def _decode_console(raw):
    """Decode output curl wrote to the console.

    curl uses the Windows ANSI code page for its messages, not UTF-8, so a
    strict UTF-8 decode fails on any localized text and 'replace' would turn
    accented characters into replacement marks.
    """
    try:
        return raw.decode('utf-8').strip()
    except UnicodeDecodeError:
        try:
            return raw.decode('mbcs', 'replace').strip()
        except (LookupError, ValueError):
            return raw.decode('utf-8', 'replace').strip()


def _first_line(text):
    """Keep only the first line of a console message.

    curl follows a certificate error with a fixed five-line advisory pointing
    at its documentation. The first line is the error; the rest would flood
    the widget's error panel, the log and the self-test report.
    """
    return text.split('\n', 1)[0].strip()


def _explain_curl_error(code, message):
    """Turn a curl failure into something the user can act on.

    The raw text is kept after the explanation: it is what a bug report needs,
    while the leading sentence is what tells the user whether to look at their
    network, their proxy or their key.
    """
    lower = message.lower()
    if any(h in lower for h in _REVOCATION_HINTS):
        hint = t('net_err_revocation')
    elif (code == CURL_PEER_FAILED_VERIFICATION
            or 'untrusted' in lower or '0x800b0109' in lower or '0x800b010a' in lower
            or 'local issuer' in lower or 'self-signed' in lower
            or 'self signed' in lower):
        # Exit 60 and the issuer wording come from an OpenSSL-backed curl
        # (Git, MSYS, conda) that validates against its own CA bundle rather
        # than the Windows store, so a root Windows trusts is rejected.
        hint = t('net_err_untrusted')
    elif code in (CURL_COULDNT_RESOLVE_HOST, CURL_COULDNT_CONNECT):
        hint = t('net_err_unreachable')
    elif code == CURL_OPERATION_TIMEDOUT:
        hint = t('net_err_timeout')
    elif code in (CURL_SEND_ERROR, CURL_RECV_ERROR):
        # A reset connection is not a slow one: something cut it deliberately.
        hint = t('net_err_reset')
    elif code == CURL_SSL_CONNECT_ERROR:
        hint = t('net_err_tls')
    else:
        hint = t('net_err_generic')
    return f'{hint} ({message})' if message else hint


def _curl_args(url, cookie, max_time, headers=()):
    """Argument list every claude.ai request shares.

    `-D -` dumps the response headers to stdout ahead of the body so the
    caller can read the status line: without it, a 401 error payload parses as
    valid JSON and gets mis-read as a missing organization.

    `--max-time` makes curl give up before Python's own timeout does. curl's
    default connect timeout is 300s, so against a firewall that silently drops
    the connection Python would be the one to time out, and its exception
    carries the whole command line - session key included.
    """
    args = ['-D', '-', '--max-time', str(max_time),
            '-H', f'User-Agent: {_BROWSER_UA}',
            '-H', 'anthropic-client-platform: web_claude_ai']
    if cookie:
        args += ['-H', f'Cookie: {cookie}']
    for h in headers:
        args += ['-H', h]
    return args + [url]


def _curl_attempt(url, cookie, extra=(), timeout=20, headers=()):
    """Run curl once. Returns (exit code, stdout bytes, decoded stderr).

    NOTE: claude.ai sits behind Cloudflare which fingerprints the TLS
    handshake (JA3) to detect non-browser clients. Python's urllib uses
    OpenSSL and gets a 403 challenge regardless of how browser-shaped
    the headers are. curl on Windows uses schannel - the same TLS stack
    Edge/Chrome use - so the JA3 matches a real browser. Schannel also
    uses the system CA store, so cert validation matches the browser.

    `-sS` hides the progress meter while keeping error messages: with `-s`
    alone a failure produced an empty stderr, which surfaced as a bare
    "curl:" with nothing after it and left users unable to tell a blocked
    certificate check from an expired key.

    stdout stays bytes: the API responses are UTF-8, but Python's text mode
    would decode with the Windows locale (cp1252) and raise on any non-latin1
    byte (accented names, Japanese org names, emoji), silently failing the
    whole call.

    stderr is redacted here, at the single point where it enters the program:
    everything downstream (the log, the message shown to the user, the
    self-test report) is then safe to share by construction.

    A Python-side timeout is reported as curl's own timeout exit code. Letting
    subprocess.TimeoutExpired escape would both bypass this pipeline and print
    the command line - session key included - into the log and the UI.
    """
    try:
        result = subprocess.run(
            ['curl', '-sS'] + list(extra) + _curl_args(url, cookie, timeout, headers),
            capture_output=True, timeout=timeout + 5,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return CURL_OPERATION_TIMEDOUT, b'', f'curl did not return within {timeout}s'
    return (result.returncode, result.stdout,
            _redact(_first_line(_decode_console(result.stderr))))


def _curl_call(url, cookie, timeout=20, retry_transient=True, headers=(), data=None):
    """Fetch a claude.ai URL; return (headers, body) or raise. With `data`,
    a POST of that body (which must hold nothing secret: it is an argument).

    Shared by every call so the transport behaves identically everywhere.
    Two recoveries are built in, each attempted at most once:

    - the revocation lookup is dropped only when that lookup is what failed.
      Certificate chain, hostname and expiry checks stay enforced, and a
      working network never reaches this path.
    - a transient failure is simply repeated after a short pause: waking from
      standby or a reconnecting VPN routinely costs one request.

    The connection self-test passes retry_transient=False, since it reports
    what a single attempt does and a retry would mask the symptom. So does a
    request that changes something (a reset used): the answer of a lost
    attempt may still have spent it.
    """
    body_args = ['--data-raw', data] if data is not None else []
    extra = []
    tried_no_revoke = tried_transient = False
    while True:
        code, out, err = _curl_attempt(url, cookie, extra + body_args, timeout, headers)
        if code == 0:
            break
        if not tried_no_revoke and any(h in err.lower() for h in _REVOCATION_HINTS):
            tried_no_revoke = True
            extra = ['--ssl-no-revoke']
            wlog('NET    revocation check unavailable, retrying without it')
            continue
        if retry_transient and not tried_transient and code in _TRANSIENT_EXITS:
            tried_transient = True
            wlog(f'NET    transient failure (curl exit {code}), retrying once: {err}')
            time.sleep(TRANSIENT_RETRY_DELAY_S)
            continue
        wlog(f'NET    curl exit {code}: {err}')
        raise RuntimeError(_explain_curl_error(code, err))
    if tried_no_revoke:
        wlog('NET    request succeeded with the revocation check skipped')

    stdout = out.decode('utf-8', 'replace')
    # Split on the LAST header/body boundary and read the LAST status line, so
    # an interim (1xx) header block emitted before the final response does not
    # get mistaken for the body or the status.
    sep = '\r\n\r\n' if '\r\n\r\n' in stdout else '\n\n'
    headers, found, body = stdout.rpartition(sep)
    if not found:
        headers, body = '', stdout
    return headers or stdout, body.strip()


def _http_status(headers):
    """Last HTTP status code in a header dump, or None."""
    codes = re.findall(r'HTTP/[\d.]+ (\d+)', headers)
    return int(codes[-1]) if codes else None


def _retry_after(headers):
    """The seconds a refusal asks to wait (its Retry-After), or 0 when it
    names none. Anthropic's API sends a number of seconds."""
    found = re.findall(r'(?im)^retry-after:\s*(\d+)', headers or '')
    return int(found[-1]) if found else 0


def _curl_get(url, session_key):
    """Authenticated GET returning the response body, or raising."""
    headers, body = _curl_call(url, f'sessionKey={session_key}')
    code = _http_status(headers)
    if code is not None:
        if code in (401, 403):
            raise RuntimeError(t('key_invalid_or_expired'))
        if code >= 400:
            raise RuntimeError(f'HTTP {code}')
    if not body:
        raise RuntimeError(t('empty_response'))
    return body


# ── Limit resets (#14) ─────────────────────────────────────────────────────
# Anthropic grants resets now and then (a model launch, a promotion, a month),
# and some plans also get a reset of the 5-hour limit once a week, offered at
# that limit. claude.ai shows them under Settings > Usage; the usage answer
# carries them when asked with the query below, as `cedar_ember` (the grants)
# and `juniper_tide` (the weekly 5-hour one), and both are null without it.
# 🔴 The grants are of different kinds, and the same grant is of another kind
# on another account (measured on 2026-11-19): November's "full limit reset"
# cleared the 5-hour and weekly limits on a Max account, and only the week
# on an Ultra account, which has no 5-hour limit; the Fable resets clear
# Fable's share of the week (seven_day_overage_included), the 5-hour limit
# where there is one, and give back to the week what Fable used. Until 2.12
# every grant was shown and confirmed as a reset of the 5-hour and weekly
# limits, with one button for the server's next grant. Kinds, what each
# refills and which grant a use takes follow Claude Code 2.1.327 (its
# functions mt, Yr, Ge and zr). Read from
# Claude Code 2.1.300, which uses the same blocks for /limit-reset, and
# measured on 2026-10-15. Only claude.ai may redeem one: the Claude Code token
# is answered "surface", so this takes the account's session key.
RESET_STATUS_URL = API_URL + '?at_wall=1&skip_spend=1'
RESET_CLAIM_URL = 'https://claude.ai/api/organizations/{}/reset_rate_limits'
RESET_PROGRAM_FULL = 'cedar_ember'
RESET_PROGRAM_SESSION = 'juniper_tide'
RESET_RESULTS = ('reset', 'already_used', 'not_limited', 'cooldown', 'ineligible',
                 'unavailable')
RESET_STATUS_REUSE_S = 60
# How long the outcome of a reset used stays on its card, through redraws and
# a page opened again.
RESET_NOTE_S = 300
_GRANT_ID = re.compile(r'^[a-z0-9_-]{1,40}$')      # what the server takes
# The kinds of grant, the smallest first, as Claude Code offers them.
RESET_KINDS = ('session', 'weekly', 'fable', 'full')
# The limits a grant can clear, as `clears` and `percent_used` name them, and
# the name each is said with (reset_limit_name). Fable's share of the week is
# Fable's when the grant gives back what Fable used, the week's otherwise.
_RESET_LIMITS = {'five_hour': 'five_hour', 'seven_day': 'seven_day',
                 'seven_day_opus': 'opus', 'seven_day_sonnet': 'sonnet',
                 'seven_day_overage_included': None}
# Under this share used of the limit it refills most, a reset's block
# advises keeping it for later (on the user's request, 2026-11-19).
RESET_EARLY_PCT = 80
# A reset that was not used, and the sentence that says why.
RESET_OUTCOME_KEYS = {
    'already_used': 'reset_r_already_used', 'not_limited': 'reset_r_not_limited',
    'cooldown': 'reset_r_cooldown', 'ineligible': 'reset_r_ineligible',
    'unavailable': 'reset_r_unavailable', 'rate_limited': 'reset_r_rate_limited',
    'auth': 'reset_r_auth', 'no_answer': 'reset_r_no_answer'}


def _iso_local(iso):
    """An ISO time from the server as a local datetime, or None."""
    try:
        return datetime.fromisoformat(str(iso).replace('Z', '+00:00')).astimezone()
    except (TypeError, ValueError):
        return None


def reset_when(iso):
    """A grant's end or a reset's time, as the account lines say a date:
    '23/10 01:00' ('10/23 01:00' in Japanese). '' for no time."""
    moment = _iso_local(iso)
    return f'{cc_day(moment)} {moment:%H:%M}' if moment else ''


def parse_resets(data):
    """The resets in a usage answer asked with RESET_STATUS_URL.

    {'grants': [...], 'next_grant': id or None, 'session': {...} or None,
    'weekly_resets_at': iso or None}. A grant is {'id', 'label', 'left',
    'total', 'ends_at', 'usable', 'needs_limit', 'clears', 'type',
    'gives_back', 'paused', 'at_wall', 'cannot_clear', 'percent', 'blocking',
    'reason', 'kind'}, kept only with a
    reset left and an id the server would take back. `session` is the 5-hour
    reset, only for an account the server offers it to: {'available',
    'next_at', 'per_week'}."""
    out = {'grants': [], 'next_grant': None, 'session': None, 'weekly_resets_at': None}
    if not isinstance(data, dict):
        return out
    full = data.get('cedar_ember')
    if isinstance(full, dict):
        out['weekly_resets_at'] = full.get('weekly_resets_at')
        exhausted = [b for b in full.get('exhausted') or [] if isinstance(b, str)]
        if full.get('eligible'):
            for g in full.get('grants') or []:
                if not isinstance(g, dict):
                    continue
                gid, left = g.get('id'), g.get('resets_left')
                if not (isinstance(gid, str) and _GRANT_ID.match(gid)):
                    continue
                if not isinstance(left, int) or isinstance(left, bool) or left <= 0:
                    continue
                total = g.get('resets_total')
                used = g.get('percent_used') if isinstance(g.get('percent_used'), dict) else {}
                clears = [c for c in g.get('clears') or [] if isinstance(c, str)]
                back = g.get('gives_back_weekly') is True
                # At a limit it refills (Claude Code 2.1.327, In and ae): using
                # it is not using it early.
                at_wall = any(b in clears or (b == 'seven_day' and back)
                              for b in exhausted)
                reason = g.get('unavailable_reason')
                grant = {
                    'id': gid, 'label': str(g.get('label') or ''), 'left': left,
                    'total': total if isinstance(total, int) and total >= left else left,
                    'ends_at': g.get('ends_at'),
                    'usable': bool(g.get('usable_now')) and not g.get('paused'),
                    'needs_limit': bool(g.get('use_requires_limit')),
                    'clears': clears,
                    'type': g.get('type') if g.get('type') in RESET_KINDS else None,
                    'gives_back': back,
                    'paused': bool(g.get('paused')),
                    'at_wall': at_wall,
                    # At a limit it does not refill (Br's cannot_clear).
                    'cannot_clear': bool(full.get('at_limit')) and not at_wall,
                    'percent': {k: v for k, v in used.items() if k in _RESET_LIMITS
                                and isinstance(v, int) and not isinstance(v, bool)
                                and 0 <= v <= 100},
                    'blocking': [b for b in g.get('blocking') or [] if isinstance(b, str)],
                    'reason': (reason if isinstance(reason, str) else
                               'cooldown' if full.get('cooldown_until') else None)}
                grant['kind'] = reset_kind(grant)
                out['grants'].append(grant)
            nxt = full.get('next_grant_id')
            if any(g['id'] == nxt for g in out['grants']):
                out['next_grant'] = nxt
    session = data.get('juniper_tide')
    if isinstance(session, dict) and session.get('eligible'):
        per_week = session.get('resets_per_week')
        out['session'] = {'available': bool(session.get('available')),
                          'next_at': session.get('next_available_at'),
                          'per_week': per_week if isinstance(per_week, int) and per_week > 0 else 1}
    return out


def reset_kind(grant):
    """A grant's kind (RESET_KINDS), as Claude Code 2.1.327 tells it: 'fable'
    when it gives back to the week what Fable used, else the kind the server
    names, else what it clears says (the 5-hour limit only: 'session'; no
    5-hour limit: 'weekly'; both: 'full')."""
    if grant.get('gives_back'):
        return 'fable'
    if grant.get('type') in RESET_KINDS:
        return grant['type']
    clears = grant.get('clears') or []
    five = 'five_hour' in clears
    other = any(c != 'five_hour' for c in clears)
    if five and not other:
        return 'session'
    return 'weekly' if other and not five else 'full'


def _reset_limit(clear, gives_back):
    """The name a limit in `clears` is said with, or None for one nobody
    needs told (Cowork, apps)."""
    if clear == 'seven_day_overage_included':
        return 'fable' if gives_back else 'seven_day'
    return _RESET_LIMITS.get(clear)


def reset_refills(grant):
    """The limits a grant refills, by name ('fable', 'five_hour',
    'seven_day', 'opus', 'sonnet'), Fable first when it gives back what
    Fable used (Claude Code 2.1.327, Yr)."""
    out = ['fable'] if grant.get('gives_back') else []
    for c in grant.get('clears') or []:
        name = _reset_limit(c, grant.get('gives_back'))
        if name and name not in out:
            out.append(name)
    return out


def reset_early(grant):
    """What is still left of the most used limit a grant refills, as (name,
    percent left): a reset used then is used before it is needed (Claude Code
    2.1.327, zr). None when the grant does not say; when that limit is
    reached; and when the grant works only at a limit, or the account is at a
    limit it refills (Claude Code's In: the card advised keeping a Fable reset
    at the weekly limit, the moment it is for; review of 2.12, first
    iteration). Fable's share of the week is named Fable's whatever the
    grant, as Claude Code names it: it was said as the weekly limit, then
    left out (second iteration)."""
    if grant.get('needs_limit') or grant.get('at_wall'):
        return None
    best = None
    for c in grant.get('clears') or []:
        used = (grant.get('percent') or {}).get(c)
        if used is not None and (best is None or used > best[1]):
            best = (c, used)
    if best is None or best[1] >= 100:
        return None
    name = ('fable' if best[0] == 'seven_day_overage_included'
            else _RESET_LIMITS.get(best[0]))
    return (name, 100 - best[1]) if name else None


def reset_fable_unused(grant):
    """A Fable reset in a week Fable used nothing: nothing to give back yet."""
    return (bool(grant.get('gives_back'))
            and (grant.get('percent') or {}).get('seven_day_overage_included') == 0)


def reset_advice(grant, card):
    """The limit the advice about using a reset early speaks of, as (name,
    percent left), or None. On the card (`card`) only while that limit is far
    from full; in the confirmation whenever it is not reached, as Claude Code
    says it. Never Fable's own limit when Fable used nothing: the block says
    that already."""
    early = reset_early(grant)
    if early is None or (early[0] == 'fable' and reset_fable_unused(grant)):
        return None
    if card and early[1] <= 100 - RESET_EARLY_PCT:
        return None
    return early


def reset_offers(status, now=None):
    """The grants by kind, in RESET_KINDS order: {'kind', 'grants', 'left',
    'total', 'target'}. `target` is the grant a use of that kind takes: the
    first usable one in the server's order, not ended (Claude Code 2.1.327,
    Ge). The user chooses the kind: the server's next grant is only the one
    Claude Code offers first at a limit."""
    now = time.time() if now is None else now
    groups = {}
    for g in (status or {}).get('grants') or []:
        if g.get('paused'):
            # Left out, as Claude Code does (_n): it can be used at no limit,
            # and it was counted among those left (review of 2.12, first
            # iteration).
            continue
        kind = g.get('kind') or reset_kind(g)
        group = groups.setdefault(kind, {'kind': kind, 'grants': [], 'left': 0,
                                         'total': 0, 'target': None})
        group['grants'].append(g)
        group['left'] += g.get('left') or 0
        group['total'] += g.get('total') or g.get('left') or 0
        end = _iso_local(g.get('ends_at'))
        if (group['target'] is None and g.get('usable')
                and (end is None or end.timestamp() > now)):
            group['target'] = g
    return [groups[k] for k in RESET_KINDS if k in groups]


def reset_limit_name(name):
    """A limit's name as the sentences take it ('weekly', 'di 5 ore')."""
    return t('reset_lim_' + name)


def reset_refills_text(grant):
    """'Refills your 5-hour and weekly limits now.'"""
    names = [reset_limit_name(n) for n in reset_refills(grant)]
    if not names:
        return t('reset_refills_0')
    if len(names) == 1:
        return t('reset_refills_1').format(a=names[0])
    if len(names) == 2:
        return t('reset_refills_2').format(a=names[0], b=names[1])
    return t('reset_refills_3').format(a=t('list_sep').join(names[:-2]),
                                       b=names[-2], c=names[-1])


_RESET_BLOCKED = {'five_hour': 'blocked_five_hour', 'seven_day': 'blocked_seven_day',
                  'opus': 'blocked_opus', 'sonnet': 'blocked_sonnet'}


def reset_reason_text(grant):
    """Why a grant cannot be used now, in Claude Code 2.1.327's order (Br): the
    server's own reason first; else a limit that blocks it; else a limit
    reached that it does not refill; else a limit it needs. The needs-a-limit
    flag used to win over the server's reason (review of 2.12, first
    iteration)."""
    reason = grant.get('reason')
    if reason is None:
        named = [n for n in (_RESET_LIMITS.get(b) for b in grant.get('blocking') or []) if n]
        if named:
            reason = _RESET_BLOCKED[named[0]]
        elif grant.get('blocking'):
            reason = 'blocked_other'
        elif grant.get('cannot_clear'):
            reason = 'cannot_clear'
        else:
            reason = 'needs_limit' if grant.get('needs_limit') else 'unavailable'
    if reason == 'cooldown':
        return t('reset_r_cooldown')
    if reason == 'blocked_seven_day' and grant.get('gives_back'):
        # Claude Code: "no Fable usage this week to give back".
        return t('reset_fable_nothing')
    limit = {v: k for k, v in _RESET_BLOCKED.items()}.get(reason)
    if limit:
        return t('reset_blocked').format(limit=reset_limit_name(limit))
    if reason == 'blocked_other':
        return t('reset_blocked_other')
    if reason == 'cannot_clear':
        return t('reset_cannot_clear')
    if reason == 'needs_limit':
        return t('reset_needs_limit')
    return t('reset_unusable')


def reset_done_text(grant):
    """What a use did, by what the grant refilled: "the limits are reset"
    was said after a Fable reset too (review of 2.12, first iteration)."""
    names = [reset_limit_name(n) for n in reset_refills(grant or {})]
    if not names:
        return t('reset_done')
    if len(names) == 1:
        done = t('reset_done_1').format(a=names[0])
    elif len(names) == 2:
        done = t('reset_done_2').format(a=names[0], b=names[1])
    else:
        done = t('reset_done_3').format(a=t('list_sep').join(names[:-2]),
                                        b=names[-2], c=names[-1])
    if (grant or {}).get('gives_back') and not reset_fable_unused(grant):
        done += t('sentence_sep') + t('reset_done_gives_back')
    return done


def reset_confirm_text(grant, name, week):
    """The confirmation of a use: the kind, what it refills, what it gives
    back, how much is still left of the limit it refills most, and that the
    week keeps its day."""
    what = [reset_refills_text(grant)]
    if grant.get('gives_back'):
        what.append(t('reset_gives_back'))
        if reset_fable_unused(grant):
            what.append(t('reset_fable_nothing'))
    early = reset_advice(grant, card=False)
    if early:
        what.append(t('reset_confirm_early').format(
            pct=early[1], limit=reset_limit_name(early[0])))
    return t('reset_confirm_grant').format(
        kind=t('reset_kind_' + (grant.get('kind') or reset_kind(grant))), name=name,
        what=t('sentence_sep').join(what), week=week)


def fetch_resets(session_key, org_id):
    """The resets claude.ai grants this account (parse_resets), or raising."""
    headers, body = _curl_call(RESET_STATUS_URL.format(org_id),
                               f'sessionKey={session_key}; lastActiveOrg={org_id}')
    code = _http_status(headers)
    if code in (401, 403):
        raise RuntimeError(t('key_invalid_or_expired'))
    if code is not None and code >= 400:
        raise RuntimeError(f'HTTP {code}')
    try:
        return parse_resets(json.loads(body))
    except ValueError:
        raise RuntimeError(t('empty_response'))


def claim_reset(session_key, org_id, program, grant_id=None):
    """Use a reset. Returns {'result', 'reason', 'left', 'cleared',
    'weekly_resets_at', 'next_at'}: `result` is one of RESET_RESULTS,
    'rate_limited' / 'auth' when claude.ai said so by its status, or
    'no_answer' when the outcome cannot be known (a server error, a result
    nobody knows). Raises when nothing came back: nobody knows either.

    One attempt only (see _curl_call). A full reset names its grant and
    carries a request id of its own, which is how the server tells a repeat
    from a second use (Claude Code sends the same three fields)."""
    body = {'program': program}
    if program == RESET_PROGRAM_FULL:
        if not (isinstance(grant_id, str) and _GRANT_ID.match(grant_id)):
            raise ValueError('a full reset needs the id of its grant')
        body['grant_id'] = grant_id
        body['request_id'] = uuid.uuid4().hex
    elif program != RESET_PROGRAM_SESSION:
        raise ValueError('unknown reset program')
    headers, text = _curl_call(RESET_CLAIM_URL.format(org_id),
                               f'sessionKey={session_key}; lastActiveOrg={org_id}',
                               retry_transient=False,
                               headers=('Content-Type: application/json',),
                               data=json.dumps(body))
    code = _http_status(headers)
    if code == 429:
        return {'result': 'rate_limited'}
    if code in (401, 403):
        return {'result': 'auth'}
    if code is not None and code >= 400:
        # A server error on a request that changes something says nothing
        # about whether it was done (a gateway timeout after the backend
        # committed): nobody knows. Its JSON error body was read as "not
        # available, nothing was used", which invited a second use (review of
        # 2.11, first iteration).
        return {'result': 'no_answer'}
    try:
        answer = json.loads(text)
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise RuntimeError(t('empty_response'))
    result = answer.get('result')
    left = answer.get('resets_left')
    # An outcome nobody knows (a new value, or none) is not "nothing was used".
    return {'result': result if result in RESET_RESULTS else 'no_answer',
            'reason': answer.get('reason'),
            'left': left if isinstance(left, int) and not isinstance(left, bool) else None,
            'cleared': [c for c in answer.get('cleared') or [] if isinstance(c, str)],
            'weekly_resets_at': answer.get('weekly_resets_at'),
            'next_at': answer.get('next_available_at')}


# The names of the plans that used to be Max 20x and Max 5x: Anthropic
# renamed them on 30 Oct 2026 (claude.com/pricing). Labels kept in a config
# from before are renamed at load (plan_rename).
PLAN_RENAMED = {'Max 20x': 'Ultra', 'Max 5x': 'Max'}


def plan_label(tier):
    """Human label for an org's rate_limit_tier ('default_claude_max_20x' ->
    'Ultra'), by the names Anthropic gives its plans today. Falls back to a
    title-cased form of any unknown tier."""
    if not tier:
        return ''
    s = tier.lower()
    if 'max_20x' in s or 'ultra' in s:
        return 'Ultra'
    if 'max' in s:
        return 'Max'
    if 'team' in s:
        return 'Team'
    if 'enterprise' in s:
        return 'Enterprise'
    if 'pro' in s:
        return 'Pro'
    if 'free' in s or s == 'default':
        return 'Free'
    return s.replace('default_', '').replace('claude_', '').replace('_', ' ').title()


def _org_uuid(o):
    return o.get('uuid') or o.get('id')


def _org_rank(o):
    """Rank an org for auto-selection: chat capability first, then a paid tier,
    then breadth of capabilities. Higher tuple sorts first. Used only as a
    tiebreaker when the browser's last-active org is unknown."""
    caps = set(o.get('capabilities') or [])
    tier = (o.get('rate_limit_tier') or '').lower()
    paid = any(k in tier for k in ('max', 'pro', 'team', 'enterprise'))
    return (1 if 'chat' in caps else 0, 1 if paid else 0, len(caps))


def fetch_account_info(session_key):
    """Resolve org_id plus the account identity (email, name, plan) from a
    session key.

    Returns {'org_id', 'email', 'name', 'plan', 'org_choices'}. Whenever the
    login can read more than one org, `org_choices` lists them all
    [{'id', 'name', 'tier'}], the default `org_id` first, for the caller to
    offer: a personal and a team org behind one login are two accounts
    (#16). `org_id` is None only when the browser's last-active org is
    unknown and none wins the ranking outright.

    Org selection strategy:
      1. List the user's orgs via /api/organizations.
      2. Keep only the orgs the widget can read usage for; fall back to the
         full list if none qualify.
      3. If exactly one remains, use it.
      4. Otherwise prefer the org /api/bootstrap reports as last active in the
         browser (account.lastActiveOrgId), matching what Claude.ai shows.
      5. If bootstrap gives nothing, rank by capability and auto-pick a clear
         winner; only on a genuine tie return org_id=None for the picker.

    The bootstrap call also carries the account's email and name, and the
    chosen org carries the rate-limit tier we turn into a plan label.
    """
    body = _curl_get('https://claude.ai/api/organizations', session_key)
    try:
        orgs = json.loads(body)
    except json.JSONDecodeError as e:
        raise RuntimeError(f'invalid response: {e}')
    # An error payload comes back as a dict ({"error": {...}} / {"detail": ...})
    # rather than a list: surface its message instead of the misleading "no
    # organization found".
    if isinstance(orgs, dict):
        err = orgs.get('error')
        msg = (err.get('message') if isinstance(err, dict) else err) or orgs.get('detail')
        raise RuntimeError(msg or t('key_invalid_or_expired'))
    if not isinstance(orgs, list) or not orgs:
        raise RuntimeError(t('no_org'))

    email = name = ''
    active_id = None
    try:
        boot = json.loads(_curl_get('https://claude.ai/api/bootstrap', session_key))
        acct = boot.get('account') or {}
        email = acct.get('email_address') or ''
        name = acct.get('full_name') or acct.get('display_name') or ''
        active_id = acct.get('lastActiveOrgId')
    except Exception as e:
        wlog(f'BOOT   bootstrap fallback failed: {e}')

    # Only orgs exposing 'chat' have usage the widget can read; a pure
    # Console-API org would leave every bar at 0. Keep the full list as a
    # fallback so a missing capabilities field never yields nothing.
    trackable = [o for o in orgs if 'chat' in (o.get('capabilities') or [])] or orgs
    ranked = sorted(trackable, key=_org_rank, reverse=True)

    def choices(first=None):
        """Every org the login can read, `first` at the top (stable sort)."""
        ordered = sorted(ranked, key=lambda o: _org_uuid(o) != first)
        return [{'id': _org_uuid(o), 'name': o.get('name') or _org_uuid(o),
                 'tier': o.get('rate_limit_tier') or ''} for o in ordered]

    def result(org, org_id=None):
        # One login can belong to a personal and a team organization (#16):
        # the default below is only a default, and the caller offers the
        # others, since each is an account of its own.
        oid = org_id or _org_uuid(org or {})
        return {'org_id': oid,
                'email': email, 'name': name,
                'plan': plan_label((org or {}).get('rate_limit_tier')),
                'org_choices': choices(oid) if len(trackable) > 1 else None}

    if len(trackable) == 1:
        return result(trackable[0])

    # Prefer the org Claude.ai itself currently routes to (authoritative even
    # if it is not in the listed orgs).
    if active_id:
        for o in orgs:
            if _org_uuid(o) == active_id:
                return result(o)
        return result(None, org_id=active_id)

    # No active org from bootstrap: rank the trackable orgs.
    if _org_rank(ranked[0]) == _org_rank(ranked[1]):
        wlog(f'ORG    ambiguous ({len(trackable)} orgs, no active) -> user picks')
        return {'org_id': None, 'email': email, 'name': name,
                'plan': '', 'org_choices': choices()}
    wlog(f'ORG    auto-picked by capability, 1 of {len(ranked)}')
    return result(ranked[0])


def org_account_name(info):
    """The name for a new account of a login that reads several orgs (#16):
    a team org's own name. A personal org is named after its owner ("x@y's
    Organization"), which says nothing the person's name does not, so it
    gives way to that."""
    org_name = (info or {}).get('org_name') or ''
    if org_name and not org_name.endswith("'s Organization"):
        return org_name
    return ''


def fetch_org_id(session_key):
    """Back-compat shim: just the org_id. Never returns None - resolves an
    ambiguous multi-org choice to the best-ranked candidate (no UI)."""
    info = fetch_account_info(session_key)
    if info['org_id']:
        return info['org_id']
    choices = info.get('org_choices') or []
    return choices[0]['id'] if choices else None


def scoped_model(d):
    """Third-bar data: the weekly per-model limit.

    Claude.ai moved this from d['seven_day_sonnet'] into the d['limits'] list,
    whose per-model entry carries scope.model.display_name (currently 'Fable',
    previously 'Sonnet'). Read that entry when present so the bar follows
    whatever model the weekly limit is scoped to, and fall back to the legacy
    sonnet bucket otherwise.

    Returns (percent, resets_at, model_name). model_name is None on the legacy
    path so the caller keeps its own localized label.
    """
    for lim in (d.get('limits') or []):
        model = (lim.get('scope') or {}).get('model') or {}
        name = model.get('display_name')
        if name:
            return lim.get('percent'), lim.get('resets_at'), name
    ss = d.get('seven_day_sonnet')
    if ss:
        return ss.get('utilization'), ss.get('resets_at'), None
    return None, None, None


def _rotated_key(headers, current):
    """The session key claude.ai issued in this response, or None.

    Two things this must not do, both of which cost the user their stored
    credential (see plausible_key):

    - read the value from anything other than a real Set-Cookie line. The
      substring turns up in diagnostic headers as well, and an unanchored
      search happily took `sessionKey=none` out of one of them.
    - accept a value that is not a key. The same cookie carries the server's
      way of ENDING a session, and `sessionKey=""` parsed as a two-character
      key that then replaced a working one.
    """
    for line in headers.splitlines():
        if not line.lower().startswith('set-cookie:'):
            continue
        match = re.search(r'sessionKey=("?)([^;\s"]*)\1', line)
        if match:
            new_key = match.group(2)
            if plausible_key(new_key):
                return new_key if new_key != current else None
            # Logged because this is the one place the strict check can be
            # wrong: if claude.ai ever changes the cookie's shape, every
            # rotation would be discarded and the only symptom, weeks later,
            # would be a key that expired. Length and prefix only.
            wlog(f'NET    ignored a session cookie that is not a key '
                 f'({len(new_key)} chars, prefix '
                 f'{"ok" if new_key.startswith(SESSION_KEY_PREFIX) else "no"})')
    return None


def read_claude_code_token():
    """(access token, plan) from Claude Code's credential file, or raise
    PermissionError with a message that says what to do."""
    try:
        with open(cc_accounts.cred_file(), encoding='utf-8') as f:
            oauth = json.load(f).get('claudeAiOauth') or {}
    except (OSError, ValueError):
        raise CCNoLogin()
    token = oauth.get('accessToken')
    if not token:
        raise CCNoLogin()
    return token, oauth.get('subscriptionType', '')


_CC_PROFILE_CACHE = {}


def fetch_claude_code_profile(force=False):
    """Who the Claude Code login on this machine belongs to.

    Cached against the token itself: the CLI renews the token often, while the
    identity behind it changes only when somebody else signs in, and that
    changes the token too. One login exists at a time, so a new token empties
    the cache rather than adding to it.
    """
    token, _plan = read_claude_code_token()
    tail = token[-12:]
    if not force and tail in _CC_PROFILE_CACHE:
        return _CC_PROFILE_CACHE[tail]
    headers, body = _curl_call(
        CC_PROFILE_URL, None,
        headers=(f'Authorization: Bearer {token}',
                 'anthropic-beta: oauth-2025-04-20'))
    code = _http_status(headers)
    if code in (401, 403):
        raise CCLoginExpired()
    if code == 429:
        # Named here too, so that the caller can tell "the login does not
        # work" from "wait a moment": they are two different things.
        raise RateLimited(t('cc_rate_limited'), retry_after=_retry_after(headers))
    if code and code >= 400:
        raise RuntimeError(f'HTTP {code}')
    try:
        d = json.loads(body or '{}')
    except json.JSONDecodeError as e:
        raise RuntimeError(f'invalid response: {e}')
    acct, org = d.get('account') or {}, d.get('organization') or {}
    # Everything the details window can honestly show. The payload carries no
    # renewal or expiry date, and the dates it does carry (when the account was
    # opened, when the subscription started) say nothing a user needs, so they
    # are left out rather than shown for the sake of filling space.
    prof = {'org_id': org.get('uuid') or '',
            'email': acct.get('email_address') or acct.get('email') or '',
            'name': acct.get('display_name') or acct.get('full_name') or '',
            'org_name': org.get('name') or '',
            'org_type': org.get('organization_type') or '',
            'billing': org.get('billing_type') or '',
            'sub_status': org.get('subscription_status') or '',
            'extra_usage': bool(org.get('has_extra_usage_enabled')),
            # By the tier alone: the credentials' subscriptionType is "max"
            # for Max and Ultra alike, and was stored as the plan (review of
            # 2.13). An empty one leaves the account's plan as it was.
            'plan': plan_label(org.get('rate_limit_tier'))}
    _CC_PROFILE_CACHE.clear()
    _CC_PROFILE_CACHE[tail] = prof
    return prof


def cc_http(url, headers):
    """The transport cc_accounts checks a profile with.

    Handed in rather than built there, so that module needs no network of its
    own and a bench can answer whatever it wants to try. It is the same curl
    path everything else uses: schannel, so Cloudflare sees a browser's TLS
    fingerprint, with the same redaction of anything curl prints.
    """
    try:
        headers_out, body = _curl_call(url, None, timeout=15,
                                       retry_transient=False,
                                       headers=tuple(headers))
    except Exception as e:
        wlog(f'CC     check could not be made: {_redact(str(e))}')
        return None, ''
    return _http_status(headers_out), body


# How the widget introduces itself to the token endpoint: as what it is. The
# endpoint answered curl's own agent with 429, and a named one normally
# (measured on 2026-09-30 with an invented token).
CC_AGENT = f'ClaudeUsageWidget/{APP_VERSION} (+https://github.com/niccolo-sabato/claude-usage-widget)'
# How long a quit, or an update, waits for a renewal, a switch or a check
# under way (cc_accounts.renewal_in_flight). Only a last resort: every step is
# bounded by its own timeouts, and the longest chain, a switch, adds up to
# about five minutes at worst (its identity reads, 2 x 20 s each; the
# subscription read; icacls, 15 s twice; the renewal's proof; cc_post, 25 s a
# run, twice, and again after invalid_scope; the outgoing identity). 30 s,
# then 180 s, were shorter than that (review of 2026-09-30, second and third
# iterations).
QUIT_RENEWAL_WAIT_S = 600


def cc_post(url, body, headers=()):
    """The transport cc_accounts renews a saved login with: (status or None,
    text).

    🔴 The body carries the renewal token, so curl reads it from its standard
    input and never finds it on its command line, where any process of the
    user could read it. The answer carries the new tokens: it is handed back
    and never logged.

    One retry only, without the revocation check and only when that check is
    what failed: the request has not left then. Any other failure is not
    tried again. The server may have renewed the token and the answer been
    lost, and asking again with the old token would turn "no answer" into a
    refusal of a login that the server had just renewed.
    """
    if cc_accounts.on_bench():
        # The credentials are fakes in a temporary folder (a bench): nothing
        # of theirs goes to the real server, whatever the bench forgot to
        # stand in for.
        wlog('CC     renewal not asked: these credentials belong to a bench')
        return None, ''
    args = ['curl', '-sS', '-X', 'POST', '--max-time', '20',
            '-H', 'Content-Type: application/json', '-H', f'User-Agent: {CC_AGENT}',
            '-o', '-', '-w', '\n%{http_code}']
    for h in headers:
        args += ['-H', h]
    args += ['--data-binary', '@-', url]
    tried_no_revoke = False
    while True:
        try:
            r = subprocess.run(args, input=body.encode('utf-8'), capture_output=True,
                               timeout=25, creationflags=subprocess.CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired:
            wlog('CC     renewal: no answer within 25 s')
            return None, ''
        except OSError as e:
            wlog(f'CC     renewal could not be asked: {_redact(str(e))}')
            return None, ''
        if r.returncode == 0:
            break
        err = _redact(_first_line(_decode_console(r.stderr)))
        if not tried_no_revoke and any(h in err.lower() for h in _REVOCATION_HINTS):
            tried_no_revoke = True
            args = args[:2] + ['--ssl-no-revoke'] + args[2:]
            continue
        wlog(f'CC     renewal: curl exit {r.returncode}: {err}')
        return None, ''
    text, _, code = r.stdout.decode('utf-8', 'replace').rpartition('\n')
    try:
        return int(code), text
    except ValueError:
        return None, ''


# 🔴 The usage endpoint the Claude Code login reads is shared with Claude Code
# itself (its fetchUtilization reads it too) and rations it. Measured on
# 2026-11-17 with the login read every 30 seconds: 26 readings, then about one
# every 4 to 5 minutes; earlier the same day a block of one hour (Retry-After
# 3600). An account read this way is refreshed at most this often (the
# interval is raised to it, _effective_refresh_ms), and the session key, which
# claude.ai does not ration, comes first when there is one (account_methods).
# Until 2.12 this was only a reuse of the answer counted from its arrival: a
# 60-second refresh found it a fraction of a second too young at 120 s, and
# the numbers were three minutes old whatever the interval.
CC_MIN_GAP_S = 120
# How long an answer is reused, counted from when it was asked for: a little
# under the gap, so that the refresh at the gap reads it anew, while a click on
# Refresh or a page opened in between does not ask again.
CC_REUSE_S = CC_MIN_GAP_S - 5


def is_login_way(via):
    """Whether `via` reads through a Claude Code login: the main one or one
    kept in another folder (2.13). Both bear the same ration."""
    return via in (AUTH_CC, AUTH_CC_DIR)


def login_refresh_ms(cfg):
    """The refresh interval of an account read through the Claude Code
    login: a setting of its own since 2.12, never under CC_MIN_GAP_S. Until
    the user sets it, the session key's raised to that floor."""
    ms = cfg.get('refresh_login_ms')
    if not isinstance(ms, int) or isinstance(ms, bool) or ms <= 0:
        ms = cfg.get('refresh_ms', REFRESH)
    return max(ms, CC_MIN_GAP_S * 1000)
# The login's answers, one per login: cache key (_cc_cache_key) -> {'data',
# 'read' (when it was asked), 'at' (when its reuse is counted from), 'org'}.
# One entry for every login until 2.13: with several accounts on show, each
# read through a login of its own pushed the others' answer out, and every
# reading became a request (review of pull request #22).
_CC_USAGE_CACHE = {}
_CC_CACHE_LOCK = threading.Lock()
_CC_CACHE_MAX = 16


def _cc_cached(cache_key):
    """The answer kept for `cache_key` while it may be reused: asked less
    than CC_REUSE_S ago, and no window of it started again since."""
    with _CC_CACHE_LOCK:
        entry = _CC_USAGE_CACHE.get(cache_key)
    if (entry is not None and time.time() - entry['at'] < CC_REUSE_S
            and not _windows_passed(entry['data'])):
        return entry
    return None


def _cc_keep(cache_key, data, asked, since=None, org=None):
    """Keep an answer of a login; past _CC_CACHE_MAX the oldest goes."""
    with _CC_CACHE_LOCK:
        _CC_USAGE_CACHE[cache_key] = {'data': data, 'read': asked, 'org': org or '',
                                      'at': min(asked, since) if since else asked}
        while len(_CC_USAGE_CACHE) > _CC_CACHE_MAX:
            del _CC_USAGE_CACHE[min(_CC_USAGE_CACHE,
                                    key=lambda k: _CC_USAGE_CACHE[k]['read'])]


def cc_cache_forget(org=None):
    """Drop the answers kept for an organization, or all of them: after a
    reset they are the numbers of before it."""
    with _CC_CACHE_LOCK:
        for k in [k for k, e in _CC_USAGE_CACHE.items()
                  if org is None or e.get('org') == org]:
            del _CC_USAGE_CACHE[k]


class CCLoginElsewhere(PermissionError):
    """Claude Code on this computer is signed in as another account.

    Not an expired credential: nothing is wrong with the account on show, it
    simply is not the one the single Claude Code login belongs to right now.
    Named so the message can say that, instead of "session expired, renew the
    session key" on an account that has no session key at all (2026-09-25).
    """

    def __init__(self, email):
        self.email = email or '?'
        super().__init__(t('cc_other_account').format(email=self.email))


class CCLoginExpired(PermissionError):
    """The Claude Code login on this computer has expired.

    Named so the message can say so. As a plain PermissionError it was taken
    for an expired session key: "Session expired, renew your session key", on
    an account that has none, with a button that asked for one (review of
    2026-09-26). Claude Code renews its own login at the next command it runs.
    """

    def __init__(self):
        super().__init__(t('cc_token_expired'))


class CCNoLogin(PermissionError):
    """There is no Claude Code login on this computer: no file, or no token.

    Named, as CCLoginExpired is: as a plain PermissionError it was read as an
    expired session key, "Session expired" with a button to renew a key the
    account may not even have (review of 2026-09-26, second iteration).
    """

    def __init__(self):
        super().__init__(t('cc_no_creds'))


class CCNoOrg(RuntimeError):
    """The account reads through Claude Code but does not know its own
    organization, so no number read that way could be shown as its own."""

    def __init__(self):
        super().__init__(t('cc_no_org'))


class RateLimited(RuntimeError):
    """The endpoint asked us to slow down. It says nothing about the
    credential, so it must never be reported as an expired login.
    `retry_after`: the seconds the server asked to wait, 0 when it named
    none."""

    def __init__(self, msg='', retry_after=0):
        super().__init__(msg)
        self.retry_after = retry_after


# How long the Claude Code reading is left alone after a 429. Measured on
# 2026-09-13: the OAuth usage endpoint answered 429 to every refresh for a
# whole session while the profile endpoint answered 200 for the same token, so
# the credential was fine and only the polling was too eager. Asking again a
# minute later keeps the limit tripped and the reading never comes back.
CC_RATE_LIMIT_PAUSE_S = 5 * 60
# The longest wait a 429's Retry-After is followed for. The server names one
# when it blocks for long (an hour on 2026-11-17) and 0 when it only rations;
# asking again during the hour got nothing but more refusals.
CC_RATE_LIMIT_MAX_S = 2 * 60 * 60
# organization -> until when its Claude Code reading is left alone. Per
# account: a rate limit on one login says nothing about another's, and one
# timestamp for everybody paused the account on show for the other's refusal
# (review of 2026-09-26).
_cc_paused = {}
# When the login of an organization last failed otherwise than with a 429 (a
# revoked token, a server error, a blocked host): while the session key can
# read the account instead, the login is not asked again before
# CC_MIN_GAP_S (fetch_usage; review of 2.12, fourth iteration).
_cc_failed = {}


def _cc_pause_until(acc):
    return _cc_paused.get((acc or {}).get('org_id') or '', 0.0)


class NoActivePlan(RuntimeError):
    """The account answered, and it has no plan to report limits for.

    `rotation` carries a session key claude.ai rotated on that same answer:
    raised before the return, the new key was thrown away, and a month later
    the account asked for a key to be pasted again (review of 2026-09-26).
    """

    def __init__(self, msg='', rotation=None):
        super().__init__(msg)
        self.rotation = rotation


def no_active_plan(data):
    """True when the answer is the one a lapsed subscription gives.

    🔴 Measured on 2026-09-21 against a real account whose subscription
    had lapsed: HTTP 200, every window null, `limits` an empty list. Shown as
    "not available", which is what the widget says about a value the server did
    not report, it read as a fault of the widget; and nothing anywhere said the
    plain fact, which is that the account has no plan any more.

    Only that exact shape counts. A missing key answers 401 and a fault answers
    nothing, and neither must ever be dressed up as "your subscription ended".
    """
    if not isinstance(data, dict):
        return False
    return (data.get('limits') == []
            and data.get('five_hour') is None
            and data.get('seven_day') is None)


def _cc_cache_key(token, expect_org):
    # The tail of the token, never the token: it tells the sessions apart
    # without carrying the secret around. The organization is part of the key
    # because an answer must NEVER be reusable for another account.
    return (token[-12:], expect_org or '')


def _live_org_hint():
    """The organization the live credentials file names, or None. A hint for
    choosing between "expired" and "another account" when the token cannot be
    asked about: the wrong choice only tries this account's saved login."""
    try:
        return cc_accounts.active().get('org')
    except Exception:
        return None


def _org_email(org):
    """The e-mail of an organization's saved login, for a message, or None."""
    try:
        return (cc_accounts.find_profile_for_org(org) or {}).get('email')
    except Exception:
        return None


def claude_code_token_expired():
    """True when the live Claude Code login's short token is known to have
    expired. Unknown counts as not expired: the server then says."""
    try:
        with open(cc_accounts.cred_file(), encoding='utf-8') as f:
            expires = (json.load(f).get('claudeAiOauth') or {}).get('expiresAt')
        return bool(expires) and int(expires) / 1000 <= time.time()
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def _windows_passed(data):
    """True when a usage answer describes a window that has already reset.

    Such an answer must not be served again from the reuse: its reset time is
    in the past, and every tick would take it for a reset just reached and
    refresh at once, for as long as the reuse lasts (review of 2026-09-26).
    """
    if not isinstance(data, dict):
        return False
    now = datetime.now(timezone.utc)
    stamps = [(data.get(k) or {}).get('resets_at') for k in ('five_hour', 'seven_day')]
    stamps += [x.get('resets_at') for x in (data.get('limits') or [])
               if isinstance(x, dict)]
    for stamp in stamps:
        if not stamp:
            continue
        try:
            when = datetime.fromisoformat(stamp)
        except (ValueError, TypeError):
            continue
        if when.tzinfo is not None and when <= now:
            return True
    return False


def fetch_usage_claude_code(retry_transient=True, expect_org=None, token=None, since=None):
    """Usage via the OAuth endpoint Claude Code itself uses. Same five_hour /
    seven_day shape as the claude.ai endpoint, so _on_data needs no change.

    `token` reads with a token the caller already vouches for (the saved copy
    of an account's login, see saved_login_token) instead of the live one.

    An expired login is CCLoginExpired, never a plain PermissionError: that
    one means "renew the session key", which is not what is wrong. A login
    known to have expired is not even sent: the server would refuse it on
    every refresh, and Claude Code renews it at its next command.
    """
    if token is None:
        token, _ = read_claude_code_token()
        if expect_org:
            # The token follows whoever signed in last. Reading it for an
            # account it does not belong to would put one account's numbers
            # under another account's name (issue #11). Asked from what is
            # already known first, so an expired login of ANOTHER account is
            # still reported as elsewhere, not as expired.
            known = _CC_PROFILE_CACHE.get(token[-12:])
            if known and known.get('org_id') and known['org_id'] != expect_org:
                raise CCLoginElsewhere(known.get('email'))
        if expect_org and claude_code_token_expired():
            # An expired token cannot be asked about, but the live file's own
            # key, written by the switch that put the login there, can say
            # whose it is. Another account's expired login is "elsewhere", so
            # this account's saved login is tried: reported as this account's
            # "login expired", an account with a good saved login looked broken
            # for hours after a switch (review of 2026-09-26).
            other = _live_org_hint()
            if other and other != expect_org:
                raise CCLoginElsewhere(_org_email(other))
        if claude_code_token_expired():
            raise CCLoginExpired()
        if expect_org:
            prof = fetch_claude_code_profile()
            if prof.get('org_id') and prof['org_id'] != expect_org:
                raise CCLoginElsewhere(prof.get('email'))
    cache_key = _cc_cache_key(token, expect_org)
    entry = _cc_cached(cache_key)
    if entry is not None:
        if no_active_plan(entry['data']):
            raise NoActivePlan(t('plan_inactive'))
        # With the time it was read: shown as "updated" at the time of this
        # refresh, a reused answer looked fresh (2026-11-17).
        return dict(entry['data'], _read_at=entry['read'])
    asked = time.time()
    headers, body = _curl_call(
        CC_USAGE_URL, None, retry_transient=retry_transient,
        headers=(f'Authorization: Bearer {token}', 'anthropic-beta: oauth-2025-04-20'))
    code = _http_status(headers)
    if code in (401, 403):
        raise CCLoginExpired()
    if code == 429:
        raise RateLimited(t('cc_rate_limited'), retry_after=_retry_after(headers))
    if code and code >= 400:
        raise RuntimeError(f'HTTP {code}')
    if not body:
        raise RuntimeError(t('empty_response'))
    try:
        data = json.loads(body)
    except json.JSONDecodeError as e:
        raise RuntimeError(f'invalid response: {e}')
    # Kept before the lapsed check: a lapsed account asked at every refresh
    # was exactly the storm the reuse exists to stop. Counted from the request:
    # from the answer's arrival, the refresh at the gap found it a fraction of
    # a second too young and the numbers came every third minute. `since`:
    # the start of the refresh this reading is part of. After a session key
    # that took its time to fail, the request went out later at one refresh
    # than at the next, and the next found the answer too young again
    # (review of 2.12, first iteration). `read`: when it was really read.
    _cc_keep(cache_key, data, asked, since, expect_org)
    if no_active_plan(data):
        raise NoActivePlan(t('plan_inactive'))
    return dict(data, _read_at=asked)


def saved_login_token(org):
    """The access token of this account's saved login, while it is still good.

    🔴 There is one Claude Code login per computer. When it moves to
    another account, an account that has only that login cannot be read the
    usual way - which is what the user met on 2026-09-25, as "session expired"
    and an empty bar. But the switch saved this account's login, and its short
    token stays valid for hours (only the account in use has it renewed). A
    read with it rotates nothing and spends nothing. None once it has expired,
    or when there is no saved login for the organization.

    Light, because it runs on the refresh thread every time Claude Code is
    signed in as another account: it reads the saved profiles and nothing else
    (it used to walk the live file, the identity cache and every historic copy
    on every tick). And before its numbers go under this account's name, the
    token is confirmed once to be this organization's: a profile labelled from
    the lagging cache, by an older build or by another tool, would otherwise
    show one account's usage as the other's. The answer is kept per token.
    When the server cannot be asked, the label is trusted rather than the bar
    emptied on a guess, and the question is asked again ten minutes later.
    """
    if not org:
        return None
    try:
        token, name = cc_accounts.usable_access_token(org)
    except Exception as e:
        wlog(f'FETCH  saved login unreadable: {_redact(str(e))}')
        return None
    if not token:
        return None
    key = cc_accounts.fingerprint(token)
    said = _SAVED_TOKEN_ORG.get(key)
    if said is None or (said[0] is None and time.time() - said[1] > 600):
        try:
            said = (cc_accounts.ask_server_org(token, cc_http), time.time())
        except Exception:
            said = (None, time.time())
        _SAVED_TOKEN_ORG[key] = said
    if said[0] and said[0] != org:
        wlog(f'FETCH  the saved login "{name}" belongs to another organisation, '
             f'not using it')
        return None
    return token


# token fingerprint -> (organisation the server named, or None; when asked)
_SAVED_TOKEN_ORG = {}


# ═══════════════════════════════════════════════════════
# Antigravity CLI
# ═══════════════════════════════════════════════════════
#
# The second service the widget reads. agy_accounts does the reading - it
# asks the CLI itself, with `agy usage --json` - and knows no language; what
# is here is the way that command is run, the sentence for each of its
# failures, and the answer put in the shape every bar already understands.

class AgyProblem(RuntimeError):
    """An Antigravity account could not be read, said in the user's language.

    Not a PermissionError: that one means "renew the session key", and an
    Antigravity account has none to renew.
    """


# What the last answer was made of, so that the log says it once and again
# only when it changes.
_agy_logged = {'structure': None}


def agy_run(argv, timeout):
    """Run the Antigravity CLI for agy_accounts: (exit code or None, stdout,
    stderr).

    With no window, and with nothing on its standard input: a CLI that
    decides to ask a question reads an end of file instead of leaving the
    widget waiting on an answer nobody can give. Past the time limit it is
    stopped. What it wrote on stderr comes back redacted and cut to a line,
    since it ends up in a message and in the log.
    """
    if agy_accounts.on_bench():
        wlog('AGY    not run: this login belongs to a bench')
        return None, '', 'bench'
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError as e:
        wlog(f'AGY    could not be run: {_redact(str(e))}')
        return None, '', _redact(str(e))
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        wlog(f'AGY    no answer within {timeout} s')
        # With every process it started: stopped alone, a child of the CLI
        # still holding its output left this reading waiting for ever, and
        # every refresh behind it (2.13).
        taskkill = os.path.join(os.environ.get('SystemRoot') or r'C:\Windows',
                                'System32', 'taskkill.exe')
        try:
            subprocess.run([taskkill, '/T', '/F', '/PID', str(proc.pid)],
                           capture_output=True, timeout=15,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            proc.kill()
        try:
            proc.communicate(timeout=5)
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        return None, '', 'timeout'
    return (proc.returncode, out.decode('utf-8', 'replace'),
            _redact(_first_line(err.decode('utf-8', 'replace'))))


def agy_say(error):
    """A failure of agy_accounts as a sentence. The key is the module's and
    the words are the table's; a missing value never loses the sentence."""
    text = t(error.key)
    try:
        return text.format(**{k: ('?' if v in (None, '') else v)
                              for k, v in (error.data or {}).items()})
    except (KeyError, IndexError, ValueError):
        return text


# Set by Refresh pressed by hand, taken by the next Antigravity reading: its
# answer is otherwise reused for USAGE_GAP_S, and the button did nothing (2.13).
_agy_fresh_next = {'on': False}


def fetch_usage_antigravity(acc, fresh=False, since=None):
    """Usage of an Antigravity account, in the shape of the claude.ai answer:
    five_hour, seven_day and limits, so _on_data reads it like any other.

    'provider' marks it and 'slots' says what each of the first two bars
    really holds (an account whose only limit is weekly has its week on the
    first). The address the account holds is the one the numbers must belong
    to: the CLI's login follows whoever signed in last, and another
    account's quota is refused rather than shown under this name.
    """
    try:
        got = agy_accounts.usage(agy_run, expect_email=(acc or {}).get('email') or None,
                                 fresh=fresh, scratch=DATA_DIR, since=since)
    except agy_accounts.AgyError as e:
        raise AgyProblem(agy_say(e))
    data = agy_accounts.bars(got['buckets'])
    data['provider'] = PROVIDER_AGY
    data['agy'] = {'email': got.get('email') or ''}
    # The time the CLI was asked: its answer is reused for USAGE_GAP_S, and
    # shown as read at every refresh it looked fresh (2.13).
    data['_read_at'] = got.get('at') or time.time()
    structure = tuple((b.get('id'), b.get('name'), b.get('window'), b.get('hours'),
                       b.get('disabled')) for b in got['buckets'])
    if structure != _agy_logged['structure']:
        _agy_logged['structure'] = structure
        wlog(f'AGY    {agy_accounts.shape(got)}')
    return data


class CCDirProblem(RuntimeError):
    """The Claude Code login kept in another folder cannot be read: there is
    none, or it has expired. Named, as AgyProblem is: such an account has no
    session key, and "session expired, renew your key" would lead nowhere."""


def cc_dir_show(folder):
    """A folder the way the user wrote it: ~/.claude-work under the home."""
    try:
        rel = os.path.relpath(folder, cc_accounts.HOME)
    except ValueError:
        return folder
    if rel.startswith('..') or os.path.isabs(rel):
        return folder
    return '~/' + rel.replace(os.sep, '/')


def cc_dir_login(folder):
    """What the Claude Code login kept in `folder` says of itself, or None
    when there is none. Read and nothing else: the file is Claude Code's."""
    try:
        with open(os.path.join(folder, '.credentials.json'), encoding='utf-8') as f:
            whole = json.load(f)
        oauth = whole.get('claudeAiOauth') or {}
        token = oauth.get('accessToken')
    except (OSError, ValueError, AttributeError):
        return None
    if not token:
        return None
    try:
        expires = int(oauth.get('expiresAt')) / 1000
    except (TypeError, ValueError):
        expires = None
    return {'token': token, 'expires': expires,
            'org': oauth.get('organizationUuid') or whole.get('organizationUuid') or '',
            'account': oauth.get('accountUuid') or ''}


def cc_dir_candidates(cfg, home=None):
    """The folders beside Claude Code's own that hold a login of their own
    and are not an account yet: ~/.claude-something, which is where a second
    login set up with CLAUDE_CONFIG_DIR usually lives. Not the widget's store
    of saved logins, and nothing at all on a test bench with no home given."""
    if home is None:
        home = os.environ.get('CLAUDE_WIDGET_CC_HOME') or (
            None if cc_accounts.on_bench() else cc_accounts.HOME)
    if not home:
        return []
    same = lambda path: os.path.normcase(os.path.abspath(path))  # noqa: E731
    skip = {same(a['cc_dir']) for a in cfg.get('accounts', []) if a.get('cc_dir')}
    skip |= {same(cc_accounts.store()), same(os.path.dirname(cc_accounts.cred_file()))}
    try:
        names = sorted(os.listdir(home))
    except OSError:
        return []
    found = []
    for name in names:
        path = os.path.join(home, name)
        if (name.lower().startswith('.claude-') and same(path) not in skip
                and os.path.isdir(path) and cc_dir_login(path)):
            found.append(path)
    return found


# folder -> {'pause': until when it is left alone after a refusal}
_CC_DIR_SEEN = {}


def fetch_usage_cc_dir(acc, since=None):
    """Usage of the account Claude Code is signed in as in the account's
    folder, with that login's own short token.

    🔴 Read, never renewed. A renewal rotates the login, and the Claude Code
    that runs with that folder would be left holding a token the server no
    longer knows: signed out by a widget. So an expired login is said, with
    what renews it (running Claude Code there), and nothing is sent.

    The account is the folder: whoever is signed in there is who it shows.
    Its answers are kept and reused as the main login's are (_cc_cached, by
    token), and after a refusal for asking too often it is left alone for as
    long as the server asked. Until 2.13 it paused five minutes whatever the
    server said, kept its answer from its arrival, and its numbers had no
    time of their own (review of pull request #22).
    """
    folder = acc.get('cc_dir') or ''
    shown = cc_dir_show(folder)
    login = cc_dir_login(folder)
    if login is None:
        raise CCDirProblem(t('cc_dir_none').format(folder=shown))
    if login['expires'] is not None and login['expires'] <= time.time():
        raise CCDirProblem(t('cc_dir_expired').format(folder=shown))
    key = os.path.normcase(os.path.abspath(folder))

    def paused():
        return RateLimited(t('cc_rate_limited_until').format(
            when=datetime.fromtimestamp(_CC_DIR_SEEN[key]['pause']).strftime('%H:%M')))

    if time.time() < (_CC_DIR_SEEN.get(key) or {}).get('pause', 0.0):
        raise paused()
    try:
        return fetch_usage_claude_code(expect_org=login['org'] or None,
                                       token=login['token'], since=since)
    except CCLoginExpired:
        raise CCDirProblem(t('cc_dir_expired').format(folder=shown))
    except RateLimited as e:
        wait = CC_RATE_LIMIT_PAUSE_S
        if getattr(e, 'retry_after', 0) > wait:
            wait = min(e.retry_after, CC_RATE_LIMIT_MAX_S)
        _CC_DIR_SEEN[key] = {'pause': time.time() + wait}
        wlog(f'FETCH  {AUTH_CC_DIR} is rate limited, leaving it alone for '
             f'{round(wait / 60)} minutes')
        raise paused()


def _fetch_usage_key(src):
    """The session-key read. `src` is the active account, or the config itself
    for a layout old enough not to have one.

    The key is read once, before the request: `src` is the account's own
    dict, and a key saved by hand while the request was out was read after
    it as the key the request had used, so a rotation of the old key reached
    the new one and the accounts holding it (review of 2.11, second
    iteration)."""
    key, org, acct_id = src['session_key'], src['org_id'], src.get('id')
    url = API_URL.format(org)
    cookie = f"sessionKey={key}; lastActiveOrg={org}"
    headers, body = _curl_call(url, cookie)
    if not body:
        raise RuntimeError(t('empty_response'))
    code = _http_status(headers)
    if code is not None:
        if code in (401, 403):
            raise PermissionError(t('session_expired_short'))
        if code >= 400:
            raise RuntimeError(f'HTTP {code}')
    rotation = None
    new_key = _rotated_key(headers, key)
    if new_key:
        # With the key the request carried: only accounts still holding it
        # take the new one (_apply_rotated_key).
        rotation = (acct_id, new_key, key)
    try:
        data = json.loads(body)
    except json.JSONDecodeError as e:
        raise RuntimeError(f'invalid response: {e}')
    if no_active_plan(data):
        raise NoActivePlan(t('plan_inactive'), rotation=rotation)
    return data, rotation


def fetch_usage(cfg):
    """Fetch usage data for the active account. See fetch_org_id for why curl.

    Returns (data, rotation): rotation is None, or (account_id, new_key,
    used_key) when
    Claude.ai rotated the session key. The persist is deliberately NOT done
    here: this runs on the refresh worker thread, and writing cfg off-thread
    could (a) serialise the dict while the UI thread mutates it and (b) land
    the new key on the wrong account if the user switched accounts mid-fetch.
    The caller applies the rotation on the main thread, targeting the exact
    account the key was issued for (see Widget._apply_rotated_key).

    An account may hold both credentials. They are tried in preference order,
    and falling back is silent on purpose: a token that expired while a good
    key is on file is not something the user has to act on, and saying so would
    train them to ignore the message that does matter. Only when nothing is
    left does the error of the preferred method surface.
    """
    acc = active_account(cfg)
    methods = account_methods(acc) if acc is not None else ()
    if not methods:
        # Deliberately weaker than plausible_key, which gates what may be
        # WRITTEN: here a wrong call would lock the user out of a widget that
        # works, so only a value that cannot be a credential at all counts.
        if acc is None and str(cfg.get('session_key') or '').startswith(SESSION_KEY_PREFIX):
            return _fetch_usage_key(cfg)
        wlog('FETCH  no usable credential stored, asking for one')
        raise PermissionError(t('session_expired_short'))
    errors = {}
    # When the round this reading belongs to began: the other accounts are
    # read one after another, and each one's reuse window counted from its
    # own start made a reading due at its interval come a little early and
    # reuse the answer of before (review of 2.13). The bars' own refresh
    # starts here.
    started = cfg.get('_round_started') or time.time()

    def read_by(via, data, rotation=None):
        """The answer with where it came from, when, and whether a session key
        tried before it failed: expired (refused), or not answering. The widget
        says so when it then reads through the login, which is limited to one
        reading every CC_MIN_GAP_S (2.12)."""
        if via == AUTH_CC:
            # The login answers again: no failure of it holds it back.
            _cc_failed.pop(acc.get('org_id') or '', None)
        out = dict(data)
        out['_read_via'] = via
        out.setdefault('_read_at', time.time())
        trouble = errors.get(AUTH_KEY) if via != AUTH_KEY else None
        out['_key_trouble'] = (None if trouble is None else 'expired'
                               if isinstance(trouble, PermissionError) else 'failing')
        return out, rotation

    for method in methods:
        # 🔴 The pause ALWAYS holds, even when it is the only way to read.
        # It used to be respected only when there was another credential:
        # with the Claude Code login alone the widget called the endpoint
        # already limited at every refresh, got another 429, and showed the
        # error over and over (25 Sep 2026, once every 20 seconds). Better
        # not to call, and to say when it will try again.
        if method == AUTH_CC and time.time() < _cc_pause_until(acc):
            continue
        # A login that has just failed otherwise (only a 429 pauses it, above)
        # is not asked again before CC_MIN_GAP_S while the key can read the
        # account instead: a revoked token, a server error or a blocked host
        # had the rationed endpoint asked at every tick of the key's interval,
        # down to 10 seconds (review of 2.12, fourth iteration; so since
        # 2.11.2). The only way in keeps being asked, at its own interval.
        if (method == AUTH_CC and len(methods) > 1
                and time.time() - _cc_failed.get(acc.get('org_id') or '', 0.0) < CC_MIN_GAP_S):
            continue
        try:
            # Through read_by like the others: without it the way, the time
            # of the numbers and the key's state were missing (2.13).
            if method == AUTH_AGY:
                fresh, _agy_fresh_next['on'] = _agy_fresh_next['on'], False
                return read_by(AUTH_AGY, fetch_usage_antigravity(acc, fresh=fresh,
                                                                 since=started))
            if method == AUTH_CC_DIR:
                return read_by(AUTH_CC_DIR, fetch_usage_cc_dir(acc, since=started))
            if method == AUTH_CC:
                org = acc.get('org_id')
                if not org:
                    # Without an organization there is no knowing WHOSE the
                    # numbers coming back would be, and showing them under
                    # the wrong name is worse than not showing them.
                    wlog('FETCH  claude_code has no organisation on this '
                         'account, not using it')
                    # With a reason of its own: skipped in silence, it left
                    # no error behind and the widget said "rate limited".
                    errors[method] = CCNoOrg()
                    continue
                try:
                    return read_by(AUTH_CC, fetch_usage_claude_code(expect_org=org,
                                                                    since=started))
                except CCLoginElsewhere as elsewhere:
                    # Claude Code has moved to another account: read this one
                    # with the copy of its login saved at the switch, while
                    # that copy lasts. When it does not, the reason stays the
                    # true one - never "session expired".
                    saved = saved_login_token(org)
                    if not saved:
                        raise
                    try:
                        return read_by(AUTH_CC, fetch_usage_claude_code(expect_org=org,
                                                                        token=saved,
                                                                        since=started))
                    except PermissionError:
                        raise elsewhere
            return read_by(AUTH_KEY, *_fetch_usage_key(acc))
        except RateLimited as e:
            if method == AUTH_CC:
                org_key = acc.get('org_id') or ''
                # A pause already running is not stretched: every attempt
                # used to push it forward, and the widget never came out of it.
                if time.time() >= _cc_paused.get(org_key, 0.0):
                    # As long as the server asked when it named a time: it
                    # blocked for an hour on 2026-11-17, and a try every five
                    # minutes in it got only refusals. With none named, five
                    # minutes, about how long it takes to give one back.
                    wait = CC_RATE_LIMIT_PAUSE_S
                    if getattr(e, 'retry_after', 0) > wait:
                        wait = min(e.retry_after, CC_RATE_LIMIT_MAX_S)
                    _cc_paused[org_key] = time.time() + wait
                    wlog(f'FETCH  {method} is rate limited, leaving it alone for '
                         f'{round(wait / 60)} minutes')
                # With the time in it from the very first refusal: the generic
                # sentence went on screen once per start before the timed one
                # took over, and it was the one the user read.
                e = RateLimited(t('cc_rate_limited_until').format(
                    when=datetime.fromtimestamp(_cc_paused[org_key]).strftime('%H:%M')))
            errors.setdefault(method, e)
        except Exception as e:
            # The reason is logged, not just the fact: a reading that quietly
            # falls back every minute looks like a working widget, and without
            # the reason nobody can tell a rate limit from an expired token.
            if len(methods) > 1:
                wlog(f'FETCH  {method} did not answer ({_redact(str(e))}), '
                     f'trying the other way')
            if method == AUTH_CC:
                _cc_failed[acc.get('org_id') or ''] = time.time()
            errors.setdefault(method, e)
    key_error = errors.get(AUTH_KEY)
    if isinstance(key_error, (PermissionError, NoActivePlan)):
        # An expired session key is the one thing the user can act on at once,
        # so it is said even when Claude Code has a reason of its own: behind
        # "signed in as another account" it went unnoticed, and the key was
        # the only way left to read this account (review of 2026-09-26).
        # A lapsed plan the key read is said first too: it is the account's
        # state, whatever Claude Code says, and it carries the session key
        # claude.ai rotated on that answer, lost when another error was
        # raised in its place (third iteration).
        raise key_error
    for method in methods:
        if method in errors:
            raise errors[method]
    # Every method was skipped, which can only be the paused one. The
    # message carries the time: "soon" says nothing to someone reading it
    # for the tenth time in two minutes; and only when it is a real time,
    # still to come.
    until = _cc_pause_until(acc)
    if until > time.time():
        raise RateLimited(t('cc_rate_limited_until').format(
            when=datetime.fromtimestamp(until).strftime('%H:%M')))
    raise RateLimited(t('cc_rate_limited'))


# ═══════════════════════════════════════════════════════
# Connection self-test
# ═══════════════════════════════════════════════════════
#
# One place to look when the widget cannot reach claude.ai. The checks follow
# the path a request actually takes - is curl there, does the name resolve,
# does the handshake complete, is anything intercepting it, is the key still
# good - so the first failing line is the cause rather than a symptom.
#
# The report is written to be pasted into a bug report, which is exactly why
# it carries no credentials: see _redact.

CLAUDE_ORIGIN = 'https://claude.ai/'
SELFTEST_DETAIL_MAX = 300


def _selftest_curl():
    """Is curl there, and does it use the Windows certificate store?

    A curl earlier in PATH (MSYS2, conda, or a tool shipping its own) may
    validate against its own CA bundle instead of Schannel, so certificates
    Windows trusts - a corporate root, an antivirus root - are rejected on a
    machine where the browser works fine.
    """
    try:
        result = subprocess.run(['curl', '-V'], capture_output=True, timeout=10,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        # A missing curl surfaces as WinError 2, which says nothing useful.
        return 'fail', t('selftest_curl_missing')
    line = (_decode_console(result.stdout).splitlines() or [''])[0]
    if result.returncode != 0 or not line:
        return 'fail', t('selftest_curl_missing')
    if 'schannel' in line.lower():
        return 'ok', line
    return 'warn', f"{t('selftest_curl_backend')} ({line})"


def _selftest_dns():
    """Does claude.ai resolve? Filtering DNS fails here, before any TLS."""
    try:
        infos = socket.getaddrinfo('claude.ai', 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        # Not "check your connection": the rest of the internet works fine for
        # someone whose resolver is the thing filtering claude.ai.
        return 'fail', f"{t('selftest_dns_failed')} ({e})"
    addresses = sorted({i[4][0] for i in infos})
    shown = ', '.join(addresses[:3])
    if len(addresses) > 3:
        shown += ', \u2026'
    return 'ok', shown


def _selftest_tls(skip_revocation=False):
    """Complete a handshake with claude.ai, with no credentials attached.

    Run twice when the first attempt fails: if dropping the revocation lookup
    is what makes it work, the certificate is fine and the network is blocking
    the CA's OCSP/CRL endpoint - a different problem, with a different fix,
    than a certificate that cannot be trusted at all.
    """
    extra = ['-o', os.devnull]  # keep the header dump, discard the page body
    if skip_revocation:
        extra.append('--ssl-no-revoke')
    code, out, err = _curl_attempt(CLAUDE_ORIGIN, '', extra)
    if code != 0:
        # Same explanation the widget shows anywhere else, so the diagnosis
        # reads in the user's language and not only in curl's.
        return 'fail', _explain_curl_error(code, err)
    status = _http_status(out.decode('utf-8', 'replace'))
    return 'ok', f"{t('selftest_tls_ok')} (HTTP {status})" if status else t('selftest_tls_ok')


# A proxy value may carry a 'scheme://' or a Windows 'protocol=' prefix in
# front of its credentials. Anchored, so it can only match an actual prefix.
_PROXY_PREFIX = re.compile(r'^(?:[A-Za-z][\w+.-]*(?:://|=))?')


def _mask_userinfo(value):
    """Drop any user:password@ from a proxy value.

    Done by shape rather than left to _redact, whose patterns cannot recognise
    credentials in front of a dotless intranet host name. Windows can list one
    proxy per protocol (`http=host;https=host`), so each part is masked while
    its `scheme://` or `protocol=` prefix is kept.
    """
    def mask(part):
        head, sep, host = part.rpartition('@')   # last @: a password may hold one
        if not sep:
            return part
        # Only a prefix counts as a prefix. Searching the whole head for '='
        # would find the padding of a base64 password and keep it.
        prefix = _PROXY_PREFIX.match(head).group(0)
        return f'{prefix}<redacted>@{host}'

    value = str(value)
    parts = value.split(';')
    if len(parts) > 1 and not all(_PROXY_PREFIX.match(p).group(0) for p in parts):
        parts = [value]     # not the per-protocol form: a ';' inside one value
    return ';'.join(mask(p) for p in parts)


def _selftest_proxy():
    """Report any proxy in the way. Not an error - just the usual suspect
    behind an untrusted certificate, since a proxy re-signs what it inspects."""
    found = []
    for var in ('HTTPS_PROXY', 'HTTP_PROXY', 'ALL_PROXY'):
        value = os.environ.get(var) or os.environ.get(var.lower())
        if value:
            found.append(f'{var}={_mask_userinfo(value)}')
    try:
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r'Software\Microsoft\Windows\CurrentVersion\Internet Settings') as key:
            if winreg.QueryValueEx(key, 'ProxyEnable')[0]:
                system = _mask_userinfo(winreg.QueryValueEx(key, 'ProxyServer')[0])
                found.append(f'system={system}')
    except OSError:
        pass
    if not found:
        return 'ok', t('selftest_proxy_none')
    return 'warn', f"{t('selftest_proxy_found')}: {'; '.join(found)}"


def _selftest_curlrc():
    """Report curl config files, which apply to every curl run on the machine.

    Only the presence and the directives that change TLS behaviour are
    reported: the file itself can hold credentials, so it is never quoted.
    """
    found = []
    directives = []
    for token, base in (('%CURL_HOME%', os.environ.get('CURL_HOME')),
                        ('%APPDATA%', os.environ.get('APPDATA')),
                        ('%USERPROFILE%', os.environ.get('USERPROFILE'))):
        if not base:
            continue
        for name in ('_curlrc', '.curlrc'):
            path = os.path.join(base, name)
            label = f'{token}\\{name}'
            if not os.path.isfile(path) or label in found:
                continue
            found.append(label)
            try:
                with open(path, encoding='utf-8', errors='replace') as f:
                    content = f.read().lower()
            except OSError:
                continue
            for directive in ('insecure', 'ssl-no-revoke', 'proxy', 'cacert'):
                if directive in content and directive not in directives:
                    directives.append(directive)
    if not found:
        return 'ok', t('selftest_curlrc_none')
    detail = f"{t('selftest_curlrc_found')}: {', '.join(found)}"
    if directives:
        detail += f" [{', '.join(directives)}]"
    return 'warn', detail


def _selftest_api(cfg):
    """The end-to-end check: the usage endpoint, with the configured key."""
    account = active_account(cfg) or {}
    methods = account_methods(account)
    if AUTH_AGY in methods:
        # An Antigravity account has no claude.ai endpoint to check: its own
        # reading is the end-to-end check, asked anew rather than reused.
        try:
            fetch_usage_antigravity(account, fresh=True)
        except Exception as e:
            return 'fail', _redact(str(e))
        return 'ok', t('selftest_api_agy')
    if AUTH_CC_DIR in methods:
        # A Claude Code login in a folder of its own: read as the widget
        # reads it. It fell through to the session key it does not have and
        # said "no account configured" (review of 2.13).
        try:
            fetch_usage_cc_dir(account)
        except Exception as e:
            return 'fail', _redact(str(e))
        return 'ok', t('selftest_api_ok')
    # The way the widget reads it: the session key first when there is one,
    # unless the login was chosen (2.12).
    if methods and methods[0] == AUTH_CC:
        try:
            fetch_usage_claude_code(retry_transient=False,
                                    expect_org=account.get('org_id'))
        except CCLoginElsewhere as e:
            # Claude Code is on another account: the widget reads this one
            # with its saved login while that lasts, and so does the check.
            # It used to report "session key rejected" (review of 2026-09-26).
            saved = saved_login_token(account.get('org_id'))
            if not saved:
                return 'fail', _redact(str(e))
            try:
                fetch_usage_claude_code(retry_transient=False,
                                        expect_org=account.get('org_id'), token=saved)
            except Exception as e2:
                return 'fail', _redact(str(e2))
        except (CCLoginExpired, CCNoLogin) as e:
            return 'fail', str(e)
        except PermissionError:
            return 'fail', t('selftest_api_key_rejected')
        except Exception as e:
            return 'fail', str(e)
        return 'ok', t('selftest_api_ok')
    key = account.get('session_key') or cfg.get('session_key')
    org_id = account.get('org_id') or cfg.get('org_id')
    if not key or not org_id:
        return 'skip', t('selftest_api_no_account')
    headers, body = _curl_call(API_URL.format(org_id),
                               f'sessionKey={key}; lastActiveOrg={org_id}',
                               retry_transient=False)
    status = _http_status(headers)
    if status in (401, 403):
        return 'fail', t('selftest_api_key_rejected')
    if status and status >= 400:
        return 'fail', f'HTTP {status}'
    try:
        json.loads(body)
    except (json.JSONDecodeError, ValueError):
        return 'fail', t('selftest_api_bad_body')
    return 'ok', t('selftest_api_ok')


def run_connection_selftest(cfg, on_step=None):
    """Run every check in request order and return the results.

    Each result is {'key', 'label', 'status', 'detail'} with status in ok /
    warn / fail / skip. on_step(step) fires as each check finishes so the
    dialog can fill in progressively instead of freezing until the last one
    returns.
    """
    steps = []

    def add(key, check):
        label = t('selftest_step_' + key)
        try:
            status, detail = check()
        except Exception as e:
            status, detail = 'fail', str(e)
        detail = _redact(detail)
        if len(detail) > SELFTEST_DETAIL_MAX:
            detail = detail[:SELFTEST_DETAIL_MAX].rstrip() + '\u2026'
        step = {'key': key, 'label': label, 'status': status, 'detail': detail}
        steps.append(step)
        wlog(f'SELFTEST {status:4} {label}: {detail}')
        if on_step:
            on_step(step)
        return step

    add('curl', _selftest_curl)
    add('dns', _selftest_dns)
    handshake = add('tls', _selftest_tls)

    def without_revocation():
        if handshake['status'] == 'ok':
            return 'skip', t('selftest_revoke_not_needed')
        status, detail = _selftest_tls(skip_revocation=True)
        if status != 'ok':
            return status, detail
        # Succeeding here is the diagnosis, not a clean result - but only if
        # the revocation lookup is what failed first. Otherwise the first
        # attempt simply hit a blip, and saying otherwise would send the user
        # after a problem they do not have.
        if any(h in handshake['detail'].lower() for h in _REVOCATION_HINTS):
            return 'warn', t('selftest_revoke_worked')
        return 'warn', t('selftest_revoke_inconsistent')

    add('revoke', without_revocation)
    add('proxy', _selftest_proxy)
    add('curlrc', _selftest_curlrc)
    add('api', lambda: _selftest_api(cfg))
    return steps


def selftest_verdict(steps):
    """Overall result: ok / warn / fail / partial.

    The end-to-end check against the usage endpoint decides the headline:

    - it succeeded, so whatever failed upstream was recovered from (the
      handshake that only works once the revocation lookup is dropped): a
      warning, not a broken connection;
    - it never ran because no account is configured: 'partial', since a green
      "everything works" would be a claim nothing verified.
    """
    api = next((s['status'] for s in steps if s.get('key') == 'api'), None)
    worst = ('fail' if not steps or any(s['status'] == 'fail' for s in steps)
             else 'warn' if any(s['status'] == 'warn' for s in steps)
             else 'ok')
    if worst == 'fail' and api == 'ok':
        return 'warn'
    if worst == 'ok' and api != 'ok':
        return 'partial'
    return worst


def selftest_report(steps):
    """Plain-text report for the clipboard. Credential-free by construction."""
    win = sys.getwindowsversion()
    # Windows 11 still reports itself as 10.0; the build number is what tells
    # them apart, and a report that says "Windows 10" on a Windows 11 machine
    # sends every bug report off on the wrong foot.
    name = '11' if win.build >= 22000 else '10'
    lines = [f'Claude Usage Widget {APP_VERSION} - connection self-test',
             f'Windows {name} ({win.major}.{win.minor}.{win.build})'
             f' | language: {_current_lang}',
             '']
    # English labels whatever the UI language: this text is written to be
    # pasted into an issue tracker where reports have to be comparable. The
    # header still records the language the details were produced in.
    lines += [f"[{s['status'].upper():4}] "
              f"{LANG['en'].get('selftest_step_' + s.get('key', ''), s['label'])}: "
              f"{s['detail']}" for s in steps]
    return _redact('\n'.join(lines))


# ═══════════════════════════════════════════════════════
# Auto-update
# ═══════════════════════════════════════════════════════

def _version_tuple(v):
    """Parse 'v2.8.0' / '2.8.0' into (2, 8, 0); returns (0,) on failure."""
    if not v:
        return (0,)
    v = v.strip().lstrip('vV')
    parts = []
    for chunk in v.split('.'):
        m = re.match(r'\d+', chunk)
        if not m:
            break
        parts.append(int(m.group(0)))
    return tuple(parts) if parts else (0,)


def _http_get(url, timeout=15, accept=None):
    """Simple HTTPS GET using urllib. Returns (status, bytes). Raises URLError on network failure."""
    req = urllib.request.Request(
        url,
        headers={
            'User-Agent': f'ClaudeUsageWidget/{APP_VERSION} (+{UPDATE_RELEASES_URL})',
            **({'Accept': accept} if accept else {}),
        },
    )
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return resp.status, resp.read()


def check_latest_release():
    """Query GitHub for the latest release metadata.

    Returns a dict {'version', 'tag', 'body', 'asset_url', 'asset_size', 'html_url'}
    or None if the API call fails (network error, rate limit, etc.).
    """
    try:
        status, raw = _http_get(UPDATE_API_URL, accept='application/vnd.github+json')
        if status != 200:
            wlog(f'UPDATE check HTTP {status}')
            return None
        data = json.loads(raw.decode('utf-8'))
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, OSError) as e:
        wlog(f'UPDATE check failed: {e}')
        return None
    tag = data.get('tag_name') or ''
    if data.get('draft') or data.get('prerelease'):
        return None
    asset_url = None
    asset_size = 0
    for a in data.get('assets') or []:
        if a.get('name') == UPDATE_ASSET_NAME:
            asset_url = a.get('browser_download_url')
            asset_size = a.get('size') or 0
            break
    return {
        'version': tag.lstrip('vV'),
        'tag': tag,
        'body': (data.get('body') or '').strip(),
        'asset_url': asset_url,
        'asset_size': asset_size,
        'html_url': data.get('html_url') or UPDATE_RELEASES_URL,
    }


def is_newer_version(latest, current=APP_VERSION):
    """True if `latest` is a semver-style version strictly newer than `current`."""
    return _version_tuple(latest) > _version_tuple(current)


def download_installer(url, dest_path, on_progress=None, chunk_size=65536):
    """Download the installer to `dest_path`, calling on_progress(downloaded, total).

    Returns the final path on success. Writes to a temp file and renames atomically
    so a partial download cannot be mistaken for a complete one. Raises on failure.
    """
    if not url:
        raise ValueError('no asset URL')
    tmp_path = dest_path + '.part'
    req = urllib.request.Request(
        url,
        headers={'User-Agent': f'ClaudeUsageWidget/{APP_VERSION}'},
    )
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
        total = int(resp.headers.get('Content-Length') or 0)
        downloaded = 0
        with open(tmp_path, 'wb') as f:
            while True:
                buf = resp.read(chunk_size)
                if not buf:
                    break
                f.write(buf)
                downloaded += len(buf)
                if on_progress:
                    try:
                        on_progress(downloaded, total)
                    except Exception:
                        pass
    # Reject a truncated download before it is renamed and executed elevated:
    # a dropped connection ends the read loop cleanly, leaving a short file.
    if downloaded == 0 or (total and downloaded != total):
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise IOError(f'incomplete download: {downloaded}/{total or "?"} bytes')
    if os.path.exists(dest_path):
        try:
            os.remove(dest_path)
        except OSError:
            pass
    os.replace(tmp_path, dest_path)
    return dest_path


# ═══════════════════════════════════════════════════════
# Usage Section
# ═══════════════════════════════════════════════════════

class Section:
    """One usage bar: header (label + pct) + bar canvas + sub-label."""

    def __init__(self, parent, label, fill, track):
        # fill = used portion; track = unused portion (shown only when pct > 0,
        # otherwise the bar keeps the neutral gray).
        self._fill = fill
        self._track = track
        self._dynamic = False        # percentage-driven palette (set by widget)
        self._pct = 0
        self._color = fill
        self._trackc = track         # the track colour actually drawn
        self._compact = False
        self._cd_txt = ''  # countdown text appended to pct
        self._err = False  # a failed refresh, said under the bar not inside it
        self._dot_phase = 'off'      # 'off' | 'on' (pre-refresh breathing dot)
        self._dot_level = 1.0        # breathing brightness 0..1 (0 = invisible)
        self._dot_bg = BAR_BG        # colour behind the dot, for the fade-out
        self._dot_img = None         # keeps the current dot PhotoImage from GC
        self._reset_level = RESET_FULL   # width of the reset sub-label
        self._resets_at = None           # last reset time, to re-render at another width
        self._state = 'empty'            # 'empty' | 'missing' | 'ok' (see _render_reset)
        self._split = 0                  # 0 = whole; else the equal parts shown
        self._no_number = False          # a preview with no reading: no number drawn
        self._disp = None                # percentage on screen while a glide runs; None = _pct
        self._glide_job = None
        self._color_now = None           # the colour on show while a glide runs
        self._glide_from = None

        self.frame = tk.Frame(parent, bg=BG)
        self.frame.pack(fill='x', padx=PAD, pady=(3, 0))

        self.hdr = tk.Frame(self.frame, bg=BG)
        self.hdr.pack(fill='x')
        self.lbl = tk.Label(self.hdr, text=label, font=FT, fg=FG, bg=BG)
        self.lbl.pack(side='left')
        self.lbl_info = tk.Label(self.hdr, text='', font=FT_S, fg=DOT_GREEN, bg=BG)
        self.lbl_info.pack(side='right')

        self.cv = tk.Canvas(self.frame, height=BAR_H, bg=BG,
                            highlightthickness=0, bd=0)
        self.cv.pack(fill='x', pady=(1, 0))
        self.cv.bind('<Configure>', lambda e: self._draw(e.width))

        self.lbl_sub = tk.Label(self.frame, text='', font=FT_S, fg=DIM, bg=BG,
                                anchor='w', padx=6, pady=0, bd=0,
                                highlightthickness=0)
        self.lbl_sub.pack(fill='x', pady=(2, 0))

    def set_compact(self, compact):
        self._compact = compact
        if compact:
            self.hdr.pack_forget()
        else:
            self.cv.pack_forget()
            self.lbl_sub.pack_forget()
            self.hdr.pack(fill='x')
            self.cv.pack(fill='x', pady=(1, 0))
            self.lbl_sub.pack(fill='x', pady=(2, 0))
        self._draw(self.cv.winfo_width())

    def set_countdown(self, txt):
        """Set countdown text shown after pct (e.g. '19:24 (270s)')."""
        self._cd_txt = txt
        self.lbl_info.config(text=txt)
        self._draw(self.cv.winfo_width())

    def set_dot_phase(self, phase):
        """Show/hide the pre-refresh breathing dot ('off' | 'on').

        The breathing brightness itself is driven by the Widget via
        set_dot_level; this only flips visibility and redraws.
        """
        if phase == self._dot_phase:
            return
        self._dot_phase = phase
        self._draw(self.cv.winfo_width())

    def set_dot_level(self, level):
        """Set breathing brightness 0..1 (0 = faded into the bar background,
        i.e. invisible) and recolour the dot in place without a full redraw."""
        self._dot_level = level
        if self._dot_phase == 'on':
            q = round(level * 12) / 12  # quantise so the image cache stays small
            color = _lerp_hex(self._dot_bg, DOT_GREEN, q)
            self._dot_img = _dot_image(DOT_DIAM, color)
            try:
                self.cv.itemconfigure('refresh_dot', image=self._dot_img)
            except Exception:
                pass

    def set_reset_level(self, level):
        """Redraw the reset label at a different width, from the value already
        held, so a window resize does not have to wait for the next fetch."""
        if level == self._reset_level:
            return
        self._reset_level = level
        self._render_reset()

    def clear(self):
        """Back to no value at all, as before the first reading.

        🔴 For a change of account. The bars used to keep the numbers of
        the account shown before until the new one answered - and when it did
        not, they kept them for good, with "error" underneath: one account's
        usage under another account's name (2026-09-25).
        """
        self._stop_glide()
        self._pct = 0
        self._resets_at = None
        self._state = 'empty'
        self._err = False
        self._color = BAR_BG
        self.lbl_sub.config(text='')
        self._draw(self.cv.winfo_width())

    def set_error(self, on, word=None):
        """Say (or stop saying) that the last refresh failed.

        It goes on the line under the bar, in place of the reset, because that
        is where the bar's words live and because the bar's interior is what
        every strip has to reserve room for. `word` replaces "error" when that
        is not what happened (a subscription that has lapsed).
        """
        word = word if on else None
        if on == self._err and word == getattr(self, '_err_word', None):
            return
        self._err = on
        self._err_word = word
        self._render_reset()

    def redraw_reset(self):
        """Re-render the sub-label after a change in what it should carry. The
        level governs how much room the text may take; this governs which parts
        of it exist at all."""
        self._render_reset()

    def reset_text(self, level=None):
        """The reset label as it would read at `level` (default: the current
        one). Used to measure a form before deciding to switch to it."""
        return format_reset(self._resets_at,
                            self._reset_level if level is None else level)

    def reset_display(self, level=None):  # noqa: D401 - see below
        """Exactly what _render_reset would write at `level`.

        The floor is measured from this and not from reset_text, because two of
        the three states draw a word instead of a time and neither of them goes
        through format_reset. Measuring the time alone let the strip shrink
        until those words ran under the controls.
        """
        if self._err:
            # Ahead of everything else, including the user's choice of what
            # this line carries: a refresh that failed is not a reset time.
            return getattr(self, '_err_word', None) or t('error')
        if self._state == 'empty':
            return self.lbl_sub.cget('text')
        if self._state == 'missing':
            # Said whatever the user chose to see: the setting governs which
            # parts of a RESET TIME to show, and this is not one, it is the
            # widget admitting it has no value for this limit. Silencing it
            # made an unreported limit look pixel-identical to a real 0%, in
            # the bar and in the hover tip alike.
            return t('not_available')
        if not (_reset_parts['time'] or _reset_parts['left']):
            # Asked for nothing under the bar. Distinct from the state above:
            # here there IS a value, the user just does not want the reset
            # spelled out under it.
            return ''
        cd = self.reset_text(level)
        if cd:
            return cd
        return t('not_used') if self._pct == 0 else ''

    def _render_reset(self):
        """Write the sub-label for the current data and width.

        Three states, and they must not be confused: nothing fetched yet says
        nothing at all, a value claude.ai did not report says 'not available',
        and a real zero says 'not used'. This runs again on every width change,
        so the state has to be remembered rather than inferred from the
        percentage: 'not available' and a genuine 0% both leave _pct at 0.
        """
        if self._state == 'empty' and not self._err:
            return
        self.lbl_sub.config(text=self.reset_display())

    def _stop_glide(self):
        job, self._glide_job = self._glide_job, None
        self._disp = None
        self._color_now = None
        if job:
            try:
                self.cv.after_cancel(job)
            except (tk.TclError, ValueError):
                pass

    def _glide(self, start, from_color=None):
        """Carry the bar from `start` to the real value over a moment, so a new
        reading arrives as movement and not as a jump, and its colour with it.
        Only what is drawn moves: _pct is already the true value for everything
        else that reads it."""
        self._stop_glide()
        self._glide_from = from_color
        end = self._pct
        t0 = time.monotonic()
        dur = GLIDE_S

        def step():
            self._glide_job = None
            try:
                k = min(1.0, (time.monotonic() - t0) / dur)
                e = 1 - (1 - k) ** 3
                self._disp = None if k >= 1 else start + (end - start) * e
                self._color_now = (_lerp_hex(self._glide_from, self._color, e)
                                   if (k < 1 and self._glide_from) else None)
                self._draw(self.cv.winfo_width())
                if k < 1:
                    self._glide_job = self.cv.after(16, step)
            except tk.TclError:
                self._disp = None
        step()

    def update(self, pct, resets_at):
        was_ok, was_pct = self._state == 'ok', self._pct
        self._stop_glide()
        self._resets_at = resets_at
        self._state = 'ok' if pct is not None else 'missing'
        if pct is None:
            self._pct = 0
            self._color = BAR_BG
            self._render_reset()
            self._draw(self.cv.winfo_width())
            return
        prev_color = self._color
        self._pct = max(0, min(100, pct))
        if self._dynamic:
            self._color = dynamic_fill(self._pct)
            self._trackc = derive_track(self._color)
        else:
            self._color = self._fill
            self._trackc = self._track
        self._render_reset()
        # Not on a bar out of sight (the rings hide them): it moved unseen,
        # sixteen times a second (2.13).
        if (was_ok and was_pct != self._pct and GLIDE_S > 0 and _animations_on()
                and self.cv.winfo_ismapped()):
            self._glide(was_pct, prev_color if self._dynamic else None)
        else:
            self._draw(self.cv.winfo_width())

    def set_split(self, parts):
        """Show the bar in `parts` equal parts, 0 to show it whole.

        🔴 Only the division, on the user's word (2026-09-25). The
        7-day window starts wherever Anthropic starts it - one of the user's
        accounts on a Tuesday at 02:59, the other on a Wednesday at 06:00 - so
        the parts cannot be tied to days of the week, and the mark that used
        to say where the usage "should" be by today rested on exactly that
        guess: on screen it looked placed at random, because it was.
        """
        parts = int(parts or 0)
        parts = parts if parts in SPLIT_CHOICES else 0
        if parts == self._split:
            return
        self._split = parts
        self._draw(self.cv.winfo_width())

    def _draw_split(self, w, fw):
        """The divisions: one short line each, centred on the bar's height.

        🔴 On the user's word, after trying both (2026-09-25): a single
        line in the middle reads better than a notch at each edge, which
        looked like two marks where there is one. The line is faint and the
        percentage is drawn after it, so where the two meet the number stays
        on top.
        """
        def under(x):
            if self._pct <= 0:
                return BAR_BG
            return self._color if x < fw else self._trackc

        for k in range(1, self._split):
            x = round(w * k / self._split)
            col = _lerp_hex(under(x), ink_on(under(x)), 0.35)
            self.cv.create_line(x, 4, x, BAR_H - 4, fill=col, tags='split')

    def set_dynamic(self, on):
        """Switch this bar between the percentage-driven palette and its own
        fixed colour, recomputing the drawn colours for the current value."""
        if on == self._dynamic:
            return
        self._dynamic = on
        if self._dynamic:
            self._color = dynamic_fill(self._pct)
            self._trackc = derive_track(self._color)
        else:
            self._color = self._fill
            self._trackc = self._track
        self._draw(self.cv.winfo_width())

    def set_colors(self, fill, track):
        """Change this bar's fixed fill/track (from the colour picker) and
        repaint. No effect on what is drawn while dynamic mode is active, but
        the values are kept for when it is turned off."""
        self._fill = fill
        self._track = track
        if not self._dynamic:
            self._color = fill
            self._trackc = track
            self._draw(self.cv.winfo_width())

    def _draw(self, w):
        if w < 2:
            return
        pct = self._pct if self._disp is None else self._disp     # what is on screen (see _glide)
        col = self._color_now or self._color
        self.cv.delete('all')
        # Track: neutral gray while the bar is empty, its dark colour once used.
        if pct > 0:
            track = derive_track(col) if self._color_now else self._trackc
        else:
            track = BAR_BG
        pill(self.cv, 0, 0, w, BAR_H, track)
        if pct > 0:
            fw = max(BAR_H, w * pct / 100)
            pill(self.cv, 0, 0, fw, BAR_H, col)
        pct_str = f'{pct:.0f}%' if pct > 0 else '0%'
        if self._compact and self._cd_txt:
            txt = f'{pct_str}  {self._cd_txt}'
        else:
            txt = pct_str
        if self._split and self._state == 'ok':
            self._draw_split(w, fw if pct > 0 else 0)
        # The text is centred, so it sits on the fill once the bar is past
        # half and on the track before that. Ask the one it is actually on.
        behind = col if (pct > 0 and fw >= w / 2) else track
        if not self._no_number:
            self.cv.create_text(w / 2, BAR_H / 2 - 1, text=txt,
                                fill=ink_on(behind), font=FT_BAR, anchor='center')
        # Pre-refresh breathing dot, centred on the bar's right rounded cap
        # (the centre of the ideal circle that completes the end semicircle).
        # Same glyph + size as the corner dots, at the pct text's vertical
        # level. It fades between the background behind it (invisible) and
        # solid green for a real appear/disappear breathing pulse.
        if self._dot_phase == 'on':
            cx = w - DOT_INSET
            cy = BAR_H / 2 - 1  # measured centre of the bar pill for this image
            fill_w = max(BAR_H, w * pct / 100) if pct > 0 else 0
            # What is under it: the fill, the bar's coloured track, or the
            # grey of an empty bar. To grey over a coloured track it left a
            # grey disc at the low of every breath (first review of 14/12).
            self._dot_bg = col if (pct > 0 and fill_w >= cx) else track
            q = round(self._dot_level * 12) / 12
            color = _lerp_hex(self._dot_bg, DOT_GREEN, q)
            self._dot_img = _dot_image(DOT_DIAM, color)
            self.cv.create_image(cx, cy, image=self._dot_img,
                                 anchor='center', tags='refresh_dot')


# ═══════════════════════════════════════════════════════
# Widget
# ═══════════════════════════════════════════════════════

class Widget:

    def __init__(self):
        self.cfg = load_cfg()
        # An account written by the first version of the Claude Code login
        # carries a flag that said how to read but not who the account was.
        migrate_cc_accounts(self.cfg)
        # Keep the top-level key/org in sync with the active account (config
        # could have been hand-edited, or an account removed).
        mirror_active(self.cfg)
        # Label for the weekly per-model bar. Claude.ai names the model in the
        # usage payload (see scoped_model); persist the last-seen name so the
        # bar reads correctly before the first fetch of a new session.
        self._model_label = self.cfg.get('model_label', 'Sonnet')
        # What the last answer of an Antigravity account said about its bars
        # (how long each window is, what the third one is called). The labels
        # are drawn from it; nothing of it is kept between sessions, and it
        # goes with the account (_set_active_account).
        self._agy_seen = {}
        # The last answer about every account, by id: the ones not on show
        # are drawn from it under the bars (_refresh_others), and an account
        # that leaves the bars is still there the moment it does.
        self._others = {}
        # The ids of the other accounts whose reading is on its way: their
        # dots stay on and a row with nothing yet says it is syncing (the
        # user, 14/12: an Antigravity reading took 25 s with nothing to see,
        # and the view looked broken). Main thread only (_kick_others).
        self._others_reading = set()
        # When each account's reading began and ended, monotonic: its green
        # dot breathes for it (_reading_phase).
        self._reading_at = {}
        # Each other account's gap, and when it was worked out (_other_gap_s).
        self._gap_kept = {}
        # The account whose reading on the bars is on its way (_show_refreshing).
        self._main_reading_id = None
        self._others_shape = None
        self._others_rows = {}
        # The same accounts in the bars' strip, after the bars on show
        # (_refresh_strip_others): bars of their own, as the blocks have.
        self._strip_others = {}
        self._strip_others_shape = None
        # The ring layout (_pack_rings): every account's limits as rings, in
        # place of the bars. A layout of standard mode: the essential strip
        # is its own, so a config that says both opens as the strip.
        self._rings = (self.cfg.get('layout') == 'rings'
                       and not self.cfg.get('essential', False))
        self._rings_shape = None
        self._rings_rows = {}
        # The ring layout's essential form: one line of small rings, for the
        # taskbar (_build_ring_strip). Only read while _rings is on.
        self._rings_strip = bool(self.cfg.get('rings_strip'))
        # The strip opened by the expand dot to every account's rows, every
        # limit: what the dot does to the bars' strip (_flip_rings_expand).
        # Not kept across a restart, as the bars' is not.
        self._rings_expanded = False
        # The theme decides the colour of every widget about to be created,
        # so it goes first: Tk has no way to repaint one afterwards.
        apply_theme(self.cfg.get('theme', 'dark'))
        # Load language from config, default English
        set_lang(self.cfg.get('language', 'en'))
        # And what the line under the bars carries, for the same reason: the
        # first measurement happens long before the menu can be opened.
        set_reset_parts(self.cfg.get('show_reset_time', True),
                        self.cfg.get('show_reset_left', True))
        self.root = tk.Tk()
        init_fonts(self.root, _current_lang)
        # Surface callback-level exceptions in the log. Tkinter normally
        # prints these to stderr, which is invisible for a pythonw/exe app,
        # so a typo inside an event handler (e.g. a bad screen distance)
        # would silently break the widget that was supposed to open.
        def _tk_cb_exc(exc, val, tb):
            import traceback
            wlog('TKERR  ' + ''.join(
                traceback.format_exception(exc, val, tb)).strip())
        self.root.report_callback_exception = _tk_cb_exc

        # DPI handling. Tk on Windows reads the system DPI to set its default
        # scaling factor (1 point = 1.333 px at 96 DPI, 2.0 px at 144 DPI,
        # etc). With SetProcessDpiAwareness(2) we render at the real per-
        # monitor DPI. dpi_scale is "how big is one logical pixel relative
        # to a 96-DPI baseline", used for paddings/margins that need to
        # grow with the user's text size.
        #
        # Optional debug override: set "debug_tk_scaling" in config.json
        # (e.g. 2.0 = simulate 150% Windows DPI without changing system
        # settings) to validate dialog layouts at higher DPI locally.
        override = self.cfg.get('debug_tk_scaling')
        if isinstance(override, (int, float)) and override > 0:
            try:
                self.root.tk.call('tk', 'scaling', float(override))
                wlog(f'INIT   tk scaling override = {override}')
            except Exception as e:
                wlog(f'INIT   tk scaling override failed: {e}')
        self.dpi_scale = self.root.winfo_fpixels('1i') / 96.0
        wlog(f'INIT   dpi_scale={self.dpi_scale:.3f}')

        self._job = None
        self._countdown_job = None
        self._tooltip_hides = []     # close every hover tooltip when a gesture starts
        self._shown_tips = set()     # tooltip windows on show (see _raise_covered_dialogs)
        self._has_usage = False       # a fetch has landed: the floor may act
        self._last_width = 0          # last width seen, to skip idle <Configure>
        self._fetch_busy = False      # a fetch is in flight; do not start another
        self._fetch_pending = False   # a refresh asked for while one was running
        self._fetch_lock = threading.Lock()   # guards the two flags above
        self._topmost_job = None
        self._pulse_job = None
        self._pulse_phase = 0.0
        self._countdown_secs = 0
        self._last_time = ''
        self._resets_at = []  # ISO reset times - trigger refresh when reached
        self._last_data = None  # last fetched usage dict (for ess-bar re-render)
        # Here, not at the first error: a widget that opens in the ring layout
        # draws its rows, which read it, before any fetch has said anything.
        self._last_error = None
        # Which account the fetches are for: bumped at every change of the
        # account on show, so an answer still on its way is recognised as
        # describing the previous one and dropped (see _set_active_account).
        self._fetch_gen = 0
        self._soft_note = None  # a wait, not a fault: said in the bars' hover text
        self._read_via = {}     # account id -> the credential its last reading came through
        self._key_trouble = {}  # account id -> 'expired' / 'failing' while the login stands in
        self._panel_down = None  # the error panel grew downward (see _fit_panel_height)
        self._dx = self._dy = 0
        self._expanded = False
        self._essential = False
        self._reshaping = False     # the expand dot or the mode switch at work
        self._rs_x = self._rs_y = self._rs_w = self._rs_h = 0
        self._rs_off = False        # the resize dot's gesture turned into a mode switch
        self._menu_win = None
        self._menu_click_job = None   # outside-click watcher while a menu is open
        # The same for a view the expand dot opened (_watch_open_view).
        self._open_watch_job = None
        self._open_btn_down = False
        self._menu_btn_down = False
        self._flyout_win = None       # category side-flyout Toplevel
        self._dialogs = {}            # key -> the live dialog of that kind
        self._open_dialogs = []       # every dialog, in the order it opened
        self._flyout_cat = None
        self._flyout_anchor = None

        self.root.title('Claude Usage')
        self.root.overrideredirect(True)
        self.root.attributes('-topmost', True)
        self.root.attributes('-alpha', 0.94)
        self.root.configure(bg=BG)

        try:
            self.root.iconbitmap(ICO)
        except Exception:
            pass

        # Read + validate the saved geometry BEFORE the first
        # update_idletasks(). winfo_vroot* talk to Windows directly so
        # they work without an idletasks pump. By calling geometry('+x+y')
        # here, the very first map (triggered by the idletasks below)
        # places the window at the saved position instead of at the
        # default Tk spawn spot - no startup flash.
        #
        # update_idletasks() must still run BEFORE _make_wintab_visible():
        # the helper reads winfo_id() to set WS_EX_TOOLWINDOW (hides from
        # taskbar + keeps topmost rock-solid against taskbar clicks).
        # Without the idletasks pump the HWND isn't ready, the EXSTYLE
        # write silently no-ops, and the widget regresses to acting like
        # a normal app window (flash on taskbar interaction).
        w = self.cfg.get('width', DEF_W)
        h = self.cfg.get('height', 41)
        # Prefer the monitor-anchored position (survives resolution / layout
        # changes); fall back to the raw saved coords. Either way _place_on_screen
        # is the final safety net: Tk's vroot bounding box can't see the
        # L-shaped gaps between monitors that leave a saved spot off every real
        # screen and invisible, so we validate against the actual
        # monitors instead.
        anchored = self._resolve_anchor(w, h)
        if anchored:
            x, y = anchored
            src = 'anchor'
        else:
            x, y = self.cfg.get('x', 100), self.cfg.get('y', 100)
            src = 'saved'
        ox, oy = x, y
        x, y, moved = _place_on_screen(x, y, w, h)
        # Keep cfg canonical/on-screen so later appliers (e.g. _restore_essential)
        # never re-apply a stale off-screen position.
        self.cfg['x'], self.cfg['y'] = x, y
        if moved:
            wlog(f'INIT   {src} ({ox},{oy}) off all monitors -> rescued to ({x},{y})')
        else:
            wlog(f'INIT   {src}=({x},{y}) {w}x{h} on screen')
        self.root.geometry(f'+{x}+{y}')

        self.root.update_idletasks()
        self._make_wintab_visible()

        # ITaskbarList3 wrapper for the Win11 progress overlay on the
        # taskbar icon. Initialised even when show_in_taskbar is off:
        # constructing the COM object eagerly prevents a stutter the
        # first time the user toggles the icon on. Calls into it are
        # safe no-ops while the icon isn't visible.
        self._taskbar = TaskbarProgress()
        self._last_session_pct = None
        # Make Windows recognise our AUMID so toast banners actually pop
        # (an unregistered AUMID causes Show() to succeed but Windows to
        # silently route the toast to Action Center without a banner).
        register_toast_aumid()
        # The taskbar entry can take a couple of seconds to register
        # after WS_EX_APPWINDOW is applied. Re-push the colour on a
        # short ramp so the bar settles into the correct state even if
        # the very first set_state was issued before Windows had
        # registered the icon.
        for delay in (1500, 3000, 6000):
            self.root.after(delay, self._push_taskbar_state)

        self._bar_icon = None
        try:
            self._bar_icon = tk.PhotoImage(file=ICO_BAR)
        except Exception:
            pass

        # GitHub Octocat used in the menu's "Open GitHub repo" row. Pre-
        # rendered to PNG (assets/icon-github-24.png) at build time so we
        # don't have to ship an SVG renderer; recoloured to match the
        # menu's FG so it lines up with the other icons.
        # The asset is a white silhouette, which is invisible on a light
        # menu, so it is tinted to the menu's own text colour at load.
        self._gh_icon = None
        try:
            if os.path.isfile(ICO_GITHUB):
                shape = Image.open(ICO_GITHUB).convert('RGBA')
                tinted = Image.new('RGBA', shape.size, _hex_to_rgb(FG) + (0,))
                tinted.putalpha(shape.getchannel('A'))
                self._gh_icon = ImageTk.PhotoImage(tinted)
        except Exception:
            pass

        self._build()

        # Re-apply geometry now that the UI is built so the height matches
        # the actual layout.
        self.root.update_idletasks()
        rh = self.root.winfo_reqheight()
        self.root.geometry(f'{w}x{rh}+{x}+{y}')
        self.root.minsize(MIN_W, 0)

        self.root.after(50, lambda: dwm_round(self.root, shadow=False))
        # Topmost recovery, three layers, all running on the Tk thread:
        #  1. WS_EX_NOACTIVATE on the window itself - eliminates the
        #     worst-case taskbar flash (focus transfer from widget to
        #     taskbar). Set in _make_wintab_visible.
        #  2. <Visibility> binding - Tk fires this when the window is
        #     covered/uncovered, instant SetWindowPos recovery.
        #  3. 10ms keep_topmost timer - safety net for cases Visibility
        #     misses (Tk's Visibility on Win32 isn't always reliable).
        # FocusOut is intentionally NOT bound: NOACTIVATE keeps the
        # widget out of the focus rotation, so the event would never fire.
        self._keep_topmost()
        self.root.bind('<Visibility>', lambda e: self._force_topmost())

        # Restore essential mode if it was active when last closed; otherwise
        # lay out the selected bars stacked for normal mode.
        if self.cfg.get('essential', False):
            self.root.after(100, self._restore_essential)
        else:
            self._pack_stacked()
            self._update_expand_visibility()
            self._launch_height()

        # The green dots of readings about to come (_draw_sync_dots).
        self._sync_dots_job = self.root.after(250, self._sync_dots_tick)

        if has_credentials(self.cfg):
            self.refresh()
            self._schedule()
            # Fill a migrated account's identity (name/email/plan) once.
            self.root.after(1500, self._backfill_identity)
        else:
            self._error(t('setup_required'),
                        action_label=t('action_setup_now'),
                        action_cmd=self._setup_dialog)
            self.root.after(300, self._setup_dialog)

        self._update_banner = None
        self._schedule_update_check()

        # The reset text follows the clock between fetches (#20).
        self.root.after(LIVE_TICK_MS, self._live_tick)
        # The accounts not on the bars, each at the interval of its way (2.13).
        self._others_busy = False
        self.root.after(self.OTHERS_TICK_MS, self._others_tick)

        # Pre-warm the slow paths that the first menu open would trigger on
        # a cold start: a Toplevel creation + Segoe UI Emoji font lookup.
        # Without this, the first right-click takes 3-5s while Tk and
        # Windows lazily initialize both; subsequent opens are instant.
        self.root.after(200, self._prewarm_menu)

        # Self-heal on live monitor changes: bring the widget home when its
        # monitor is re-added, or rescue it onto the primary if it vanished.
        self._mon_sig = _monitor_signature()
        self.root.after(GEOMETRY_WATCH_MS, self._geometry_watchdog)

        self.root.protocol('WM_DELETE_WINDOW', self._quit)

        # Protect against external termination (PowerToys, Task Manager, etc.)
        atexit.register(lambda: wlog('ATEXIT process shutting down'))
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGBREAK):
            try:
                signal.signal(sig, self._signal_quit)
            except (OSError, ValueError):
                pass

        wlog('START  widget started')
        self.root.mainloop()
        wlog('EXIT   mainloop ended')

    # ── Build UI ─────────────────────────────────────

    def _build(self):
        self.main = tk.Frame(self.root, bg=BG)
        self.main.pack(fill='both', expand=True)

        # ── Title bar ──
        self.tb = tk.Frame(self.main, bg=BG_TITLE, height=TITLE_H)
        self.tb.pack(fill='x')
        self.tb.pack_propagate(False)
        self.tb.bind('<Button-1>', self._drag_start)
        self.tb.bind('<B1-Motion>', self._drag_move)
        self.tb.bind('<ButtonRelease-1>', self._save_geometry_user)

        if self._bar_icon:
            ico = tk.Label(self.tb, image=self._bar_icon, bg=BG_TITLE, padx=4)
        else:
            ico = tk.Label(self.tb, text=' \u2731', font=('Segoe UI', 11),
                           fg=CLAUDE_TEXT, bg=BG_TITLE)
        ico.pack(side='left', padx=(6, 0))
        ico.bind('<Button-1>', self._drag_start)
        ico.bind('<B1-Motion>', self._drag_move)
        ico.bind('<ButtonRelease-1>', self._save_geometry_user)

        title = tk.Label(self.tb, text=self._title_text(), font=FT_B, fg=FG, bg=BG_TITLE)
        title.pack(side='left', padx=(2, 0))
        self.lbl_title = title
        title.bind('<Button-1>', self._drag_start)
        title.bind('<B1-Motion>', self._drag_move)
        title.bind('<ButtonRelease-1>', self._save_geometry_user)

        # Close (rightmost)
        self.btn_x = tk.Label(self.tb, text=' \u2715 ', font=FT_EMOJI,
                              fg=DIM, bg=BG_TITLE, cursor='hand2')
        self.btn_x.pack(side='right', padx=(0, 2))
        self.btn_x.bind('<Button-1>', lambda e: self._quit())
        self.btn_x.bind('<Enter>', lambda e: self.btn_x.config(fg=RED, bg=HOVER_BG))
        self.btn_x.bind('<Leave>', lambda e: self.btn_x.config(fg=DIM, bg=BG_TITLE))

        # Hamburger menu
        self.btn_menu = tk.Label(self.tb, text=' \u2261 ', font=('Segoe UI', 12),
                                 fg=DIM, bg=BG_TITLE, cursor='hand2')
        self.btn_menu.pack(side='right')
        self.btn_menu.bind('<Button-1>', self._show_menu)
        self.btn_menu.bind('<Enter>', lambda e: self.btn_menu.config(fg=FG))
        self.btn_menu.bind('<Leave>', lambda e: self.btn_menu.config(fg=DIM))

        # Right-click anywhere inside the widget opens the menu. Binding lives
        # on the root because every child's bindtag chain passes through it,
        # so this catches clicks on the canvas bar and on header labels too -
        # places per-widget bindings used to miss in essential mode.
        self.root.bind('<Button-3>', self._show_menu)

        # The reset labels drop the word 'reset' when the window is dragged
        # narrower than the full form, so the form has to be re-picked as the
        # width changes. set_reset_level is a no-op when nothing changed, which
        # keeps this cheap during a drag.
        self.root.bind('<Configure>', self._on_root_configure)

        # Refresh button - Segoe MDL2 refresh glyph at a compact size so it
        # matches the original ↻ footprint without the thin-arrow look.
        self.btn_r = tk.Label(self.tb, text=f' {ICON_REFRESH} ', font=FT_MDL2_TB,
                              fg=DIM, bg=BG_TITLE, cursor='hand2')
        self.btn_r.pack(side='right')
        self.btn_r.bind('<Button-1>', lambda e: self._refresh_by_hand())
        self.btn_r.bind('<Enter>', lambda e: self.btn_r.config(fg=BLUE))
        self.btn_r.bind('<Leave>', lambda e: self.btn_r.config(fg=DIM))

        # Last update time
        self.lbl_time = tk.Label(self.tb, text='', font=FT_S, fg=FG, bg=BG_TITLE)
        self.lbl_time.pack(side='right', padx=(0, 2))
        self.lbl_time.bind('<Button-1>', self._drag_start)
        self.lbl_time.bind('<B1-Motion>', self._drag_move)
        self.lbl_time.bind('<ButtonRelease-1>', self._save_geometry_user)

        # Separator
        self.sep = tk.Frame(self.main, bg=BAR_BG, height=1)
        self.sep.pack(fill='x')

        # ── Content ──
        self.content = tk.Frame(self.main, bg=BG)
        self.content.pack(fill='both', expand=True)

        labels = self._bar_labels()
        self.s_session = Section(self.content, labels['session'],
                                 *self._bar_ft('session'))

        # Expandable sections
        self.extra_frame = tk.Frame(self.content, bg=BG)
        self.s_weekly = Section(self.extra_frame, labels['weekly'],
                                *self._bar_ft('weekly'))
        self.s_sonnet = Section(self.extra_frame, labels['sonnet'],
                                *self._bar_ft('sonnet'))

        # Essential-collapsed multi-bar strip. Tk can't re-parent the originals,
        # so this row owns its own compact Section instances, shown side-by-side
        # only when essential AND collapsed. Fed the same data every refresh.
        # The accounts that are not on the bars, one compact block each
        # (_refresh_others). Packed under the stacked bars, never in the strip.
        self.others_frame = tk.Frame(self.content, bg=BG)
        # Those that come before the account on show in the order the user
        # chose (What to show), over its bars, and the name of the account on
        # show over them then (2.13).
        self.others_above = tk.Frame(self.content, bg=BG)
        self.active_head = tk.Frame(self.content, bg=BG)
        tk.Frame(self.active_head, bg=BAR_BG, height=1).pack(fill='x', padx=PAD, pady=(8, 4))
        self.active_name = tk.Label(self.active_head, text='', font=FT_B, fg=FG, bg=BG,
                                    anchor='w')
        self.active_name.pack(fill='x', padx=PAD)

        # The ring layout: a slim line of controls (the title bar is hidden
        # there), then a row of rings per account (_refresh_rings).
        self.rings_frame = tk.Frame(self.content, bg=BG)
        rings_head = self.rings_head = tk.Frame(self.rings_frame, bg=BG)
        rings_head.pack(fill='x', padx=(PAD, 2), pady=(2, 0))
        self.rings_menu = tk.Label(rings_head, text=' \u2261 ', font=('Segoe UI', 12),
                                   fg=DIM, bg=BG, cursor='hand2', pady=0)
        self.rings_menu.pack(side='right')
        self.rings_menu.bind('<Button-1>', self._show_menu)
        self.rings_menu.bind('<Enter>', lambda e: self.rings_menu.config(fg=FG))
        self.rings_menu.bind('<Leave>', lambda e: self.rings_menu.config(fg=DIM))
        self.rings_refresh = tk.Label(rings_head, text=f' {ICON_REFRESH} ', font=FT_MDL2_TB,
                                      fg=DIM, bg=BG, cursor='hand2', pady=0)
        self.rings_refresh.pack(side='right')
        self.rings_refresh.bind('<Button-1>', lambda e: self._refresh_by_hand())
        self.rings_refresh.bind('<Enter>', lambda e: self.rings_refresh.config(fg=BLUE))
        self.rings_refresh.bind('<Leave>', lambda e: self.rings_refresh.config(fg=DIM))
        self.rings_time = tk.Label(rings_head, text='', font=FT_S, fg=DIM, bg=BG, pady=0)
        self.rings_time.pack(side='right', padx=(0, 2))
        self.rings_title = tk.Label(rings_head, text='', font=FT_B, fg=FG, bg=BG,
                                    anchor='w', pady=0)
        self.rings_title.pack(side='left')
        self.rings_body = tk.Frame(self.rings_frame, bg=BG)
        self.rings_body.pack(fill='x')
        # With no title bar, the whole of it is the handle to move it by.
        for handle in (self.rings_frame, rings_head, self.rings_time, self.rings_title,
                       self.rings_body):
            self._bind_drag(handle)

        self.ess_row = tk.Frame(self.content, bg=BG)
        # The rule before the account on show's bars in the strip, when the
        # order puts another account before it (2.13).
        self.ess_active_rule = tk.Frame(self.ess_row, bg=BAR_BG, width=1)
        self.ess_bars = {
            'session': Section(self.ess_row, labels['session'],
                               *self._bar_ft('session')),
            'weekly':  Section(self.ess_row, labels['weekly'],
                               *self._bar_ft('weekly')),
            'sonnet':  Section(self.ess_row, labels['sonnet'],
                               *self._bar_ft('sonnet')),
        }
        for sec in self.ess_bars.values():
            # A bare tk.Canvas reports a large default requested width. Packed
            # side-by-side that forces the row far wider than the window, so the
            # extra bars get clipped off the right until you widen a lot. Pin
            # the requested width to 1 - the real width comes from fill='x' +
            # expand, which then splits the window evenly (halves for 2, etc.).
            sec.cv.config(width=1)
            # Also pin the reset sub-label's requested width to 1: otherwise a
            # longer reset string ('reset 1h 38min' vs 'reset 2gg 9h') makes one
            # bar's frame wider, so the bars don't split evenly. It still fills
            # via fill='x' and clips if the bar is narrower than the text.
            sec.lbl_sub.config(width=1)
            sec.set_compact(True)
            sec.frame.pack_forget()     # hidden until essential-collapsed
        # The reset-label form is chosen dynamically: see _sync_ess_reset_mode.

        # Whose numbers these are, on hover over the line under a bar. Zero
        # pixels, and it answers the question a user hit when every bar read
        # 0% because the widget was watching an account they had stopped using
        # (issue #11): the bars were right, the account was the surprise.
        # At once, as on the rings: the user reads the reset there (2.13).
        for sec in self._all_sections():
            tip = (lambda s=sec: self._bar_tip(s))
            self._tooltip(sec.lbl_sub, tip, persistent=True)
            # The bar itself too, not just the line under it: with both halves
            # of that line turned off it is blank, and the setting's own help
            # text tells the user to hover the bar to read the reset.
            self._tooltip(sec.cv, tip, persistent=True)
            sec.cv.bind('<Button-1>', lambda e, s=sec: self._bar_clicked(s), add='+')

        # Apply the saved palette mode to every bar now that they all exist.
        if self.cfg.get('bar_dynamic', False):
            for sec in self._all_sections():
                sec._dynamic = True
        self._apply_split()

        # Hamburger menu pill - shown on the right of the side-by-side strip
        # whenever essential mode is collapsed. It pushes the bars left so the
        # per-bar reset text clears the bottom-right controls, and opens the
        # menu on click.
        self._ess_menu_hover = False
        self.ess_menu = tk.Canvas(self.ess_row, width=ESS_MENU_W, height=BAR_H,
                                  bg=BG, highlightthickness=0, bd=0, cursor='hand2')
        self.ess_menu.bind('<Configure>', lambda e: self._draw_ess_menu(e.width))
        self.ess_menu.bind('<Button-1>', self._show_menu)
        self.ess_menu.bind('<Enter>', lambda e: (
            setattr(self, '_ess_menu_hover', True), self._draw_ess_menu()))
        self.ess_menu.bind('<Leave>', lambda e: (
            setattr(self, '_ess_menu_hover', False), self._draw_ess_menu()))
        self.ess_menu.pack_forget()

        # Bottom spacer
        self.bottom_pad = tk.Frame(self.content, bg=BG, height=6)
        self.bottom_pad.pack(fill='x')

        # ── Overlay elements (place() on main - always at window corners) ──

        # Expand dot - bottom-left
        self.btn_expand = tk.Label(self.main, text='\u25cf', font=FT_DOT,
                                   fg=DOT_W_D, bg=BG, cursor='hand2',
                                   bd=0, highlightthickness=0, padx=0, pady=0)
        self.btn_expand.place(x=6, rely=1.0, y=-4, anchor='sw')
        self.btn_expand.bind('<Button-1>', lambda e: self._toggle_expand())
        self.btn_expand.bind('<Enter>', lambda e: self.btn_expand.config(fg=DOT_W_H))
        self.btn_expand.bind('<Leave>', lambda e: self.btn_expand.config(
            fg=DOT_W if self._expanded or self._rings_expanded else DOT_W_D))
        # Nothing on screen said this dot opens the full view either, and it is
        # a toggle, so the text has to follow the state: a fixed 'click to
        # expand' would be wrong half of the time.
        self._tooltip(self.btn_expand,
                      lambda: t('tip_collapse' if self._expanded or self._rings_expanded
                                else 'tip_expand_rings' if self._rings else 'tip_expand'),
                      delay=500, persistent=True)

        # Resize dot - bottom-right (ALWAYS stays here)
        self.btn_resize = tk.Label(self.main, text='\u25cf', font=FT_DOT,
                                   fg=OCHRE, bg=BG, cursor='hand2',
                                   bd=0, highlightthickness=0, padx=0, pady=0)
        self.btn_resize.place(relx=1.0, x=-6, rely=1.0, y=-4, anchor='se')
        self.btn_resize.bind('<Button-1>', self._resize_start)
        self.btn_resize.bind('<B1-Motion>', self._resize_move)
        self.btn_resize.bind('<ButtonRelease-1>', self._save_geometry_resize)
        self.btn_resize.bind('<Double-Button-1>', self._resize_double)
        self.btn_resize.bind('<Enter>', lambda e: self.btn_resize.config(fg='#E06030'))
        self.btn_resize.bind('<Leave>', lambda e: self.btn_resize.config(fg=OCHRE))
        # Nothing on screen says this dot resizes the widget, and a user asked
        # for a feature that has been there all along (issue #10). The tooltip
        # hides on Button-1, so it never sits in the way of the drag it
        # describes. The ring layout is as wide as its rings: there the dot
        # only switches mode, with a click (_resize_start).
        self._tooltip(self.btn_resize,
                      lambda: t('tip_rings_mode' if self._rings else 'tip_resize'),
                      delay=500, persistent=True)
        # The strip of rings' refresh, the bars' strip's own sign: over the
        # mode dot, in the room the strip leaves above it, laid over it and
        # moving nothing (the user, 14/12: a refresh from the menu could not
        # be seen happening, and the strip had lost its button).
        self.strip_refresh = tk.Label(self.main, text=ICON_REFRESH, font=FT_MDL2_TB,
                                      fg=DIM, bg=BG, cursor='hand2',
                                      bd=0, highlightthickness=0, padx=2, pady=0)
        self.strip_refresh.bind('<Button-1>', lambda e: self._refresh_by_hand())
        self.strip_refresh.bind('<Enter>', lambda e: self.strip_refresh.config(fg=BLUE))
        self.strip_refresh.bind('<Leave>', lambda e: self.strip_refresh.config(
            fg=BLUE if getattr(self, '_refreshing', False) else DIM))

        # Essential mode controls - dynamic stack, right-aligned
        # Visual order left to right: ✕ ↻ HH:MM [resize dot]
        self.ess_bar = tk.Frame(self.main, bg=BG)
        self.ess_close = tk.Label(self.ess_bar, text='\u2715', font=FT_EMOJI,
                                  fg=DIM, bg=BG, cursor='hand2',
                                  bd=0, highlightthickness=0, padx=4, pady=0)
        self.ess_close.pack(side='left')
        self.ess_close.bind('<Button-1>', lambda e: self._quit())
        self.ess_close.bind('<Enter>', lambda e: self.ess_close.config(fg=RED))
        self.ess_close.bind('<Leave>', lambda e: self.ess_close.config(fg=DIM))
        self.ess_refresh = tk.Label(self.ess_bar, text=ICON_REFRESH, font=FT_MDL2_TB,
                                    fg=DIM, bg=BG, cursor='hand2',
                                    bd=0, highlightthickness=0, padx=2, pady=0)
        self.ess_refresh.pack(side='left')
        self.ess_refresh.bind('<Button-1>', lambda e: self._refresh_by_hand())
        self.ess_refresh.bind('<Enter>', lambda e: self.ess_refresh.config(fg=BLUE))
        self.ess_refresh.bind('<Leave>', lambda e: self.ess_refresh.config(fg=DIM))
        self.ess_time = tk.Label(self.ess_bar, text='', font=FT_S, fg=FG, bg=BG,
                                 bd=0, highlightthickness=0, padx=4, pady=0)
        self.ess_time.pack(side='left')

        # Error panel: message label + optional action button (e.g. "Configure now")
        self.err_frame = tk.Frame(self.content, bg=BG)
        self.lbl_err = tk.Label(self.err_frame, text='', font=FT_S, fg=RED, bg=BG,
                                wraplength=DEF_W - 30, justify='left', anchor='w')
        self.lbl_err.pack(fill='x', padx=PAD, pady=(0, 4))
        self.err_btn = tk.Label(self.err_frame, text='', font=FT_B, fg=BG,
                                bg=CLAUDE, cursor='hand2', padx=10, pady=3)
        self.err_btn.bind('<Enter>', lambda e: self.err_btn.config(bg='#E08060'))
        self.err_btn.bind('<Leave>', lambda e: self.err_btn.config(bg=CLAUDE))
        self._err_action = None

    # ── Toggle expand/collapse ─────────────────────

    def _reshape(self, change):
        """Change the widget's own layout and size, and show only the result.

        The expand dot and the mode switch used to cover the widget with a
        plain panel and grow it in ten steps 8 ms apart: every step uncovered
        a band that Windows showed black until Tk painted it, the bars came
        back all at once at the end, and the translucency was dropped for the
        ride and put back after it. The user asked for these to change the way
        the windows now open (2026-09-28). A still picture of the widget stays
        on screen while the real one, cloaked, is laid out, sized and painted
        (_hold), and the finished widget takes the picture's place in one
        frame (_present). A click meanwhile lands on the picture and is lost,
        as one during the animation was.

        🔴 Not while the widget has a button on the taskbar (show_in_taskbar):
        a window taken off the screen may take its button off the taskbar,
        and the progress drawn on it (not measured: the taskbar cannot be
        watched without showing it to the user). The change then shows as it
        is made, in one step, as it does when DWM refuses the cloak."""
        root = self.root
        self._reshaping = True
        # What _hold and _present ask of a window: on show (the user just
        # clicked it), rounded (dwm_round at start-up), and its geometry.
        root._revealed = True
        root._rounded = True
        root._place = lambda: (root.winfo_width(), root.winfo_height(),
                               root.winfo_x(), root.winfo_y())
        if not _on_taskbar(_frame_of(root)):
            self._hold(root)

        def done():
            self._reshaping = False
            # The update banner follows the widget: in the frame the widget
            # comes out in (_on_banner_follow waits for it).
            self._on_banner_follow()

        try:
            change()
            # The countdown on the bars the new layout carries it on, at once:
            # the ones that lost it are cleared (_apply_dot_phase), and the
            # new ones waited for the next tick (fourth review of 2.13).
            self._retick_countdown()
        finally:
            # Whatever happened, the widget comes back: _present uncloaks it.
            self._present(root, root._place, then=done, gone=done)

    def _toggle_expand(self):
        if self._reshaping:
            return
        if self._rings:
            # The ring layout's strip opens the same way (2.13).
            if self._rings_strip:
                self._reshape(self._flip_rings_expand)
            return
        # Expand is an essential-mode affordance only; normal mode already
        # shows the selected bars stacked (the dot is hidden there).
        if not self._essential:
            return
        self._reshape(self._flip_expand)

    def _flip_rings_expand(self):
        """Open the strip of rings to every account's rows, with every limit,
        or fold it back (_reshape): what the expand dot does to the bars'
        strip. The user missed it there (2.13)."""
        self._rings_expanded = not self._rings_expanded
        wlog(f'MODE   rings opened: {self._rings_expanded}')
        self.btn_expand.config(fg=DOT_W if self._rings_expanded else DOT_W_D)
        self._pack_rings()
        self._size_rings()
        self._save_geometry()
        self._start_open_watch()

    def _start_open_watch(self):
        """Watch the presses while a view the expand dot opened is open
        (_watch_open_view). The press that opened it is not one. The
        accounts it adds are read at once, not at the next round."""
        if self._every_account_view():
            try:
                self._kick_others()
            except Exception as e:
                wlog(f'FETCH  the round of the other accounts: {_redact(str(e))}')
        if self._open_watch_job is None and self._every_account_view():
            self._open_btn_down = self._any_mouse_down()
            self._open_watch_job = self.root.after(50, self._watch_open_view)

    def _watch_open_view(self):
        """Fold a view the expand dot opened on a press outside the widget:
        it is the strip opened for a look at every account, for a moment,
        not a window that stays (the user, 14/12: it stayed open like the
        standard view). A press on any window of the widget's own, its
        menu, a tip, the accounts window, leaves it open. Polled, as the
        menu's watcher is: the widget never takes the focus, so Tk is not
        told of a press on another application."""
        self._open_watch_job = None
        if not self._every_account_view():
            self._open_btn_down = False
            return
        try:
            down = self._any_mouse_down()
            if down and not self._open_btn_down and not self._reshaping:
                pt = _POINT()
                ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
                if not _own_window_at(pt.x, pt.y):
                    self._open_btn_down = down
                    wlog('MODE   opened view folded by a press outside')
                    self._toggle_expand()
                    return
            self._open_btn_down = down
        except Exception:
            pass
        self._open_watch_job = self.root.after(50, self._watch_open_view)

    def _flip_expand(self):
        """Open the strip to every bar stacked, or fold it back (_reshape)."""
        self._expanded = not self._expanded
        if self._expanded:
            # Expanding is 'see everything': show all bars stacked, with a bit
            # more bottom room for the essential-mode overlay controls.
            self.bottom_pad.config(height=24)
            self._pack_stacked(all_bars=True)
            self.btn_expand.config(fg=DOT_W)
            for sec in (self.s_session, self.s_weekly, self.s_sonnet):
                self._bind_drag_section(sec)
            self._start_open_watch()
        else:
            self.btn_expand.config(fg=DOT_W_D)
            self.bottom_pad.config(height=6)
            # back to the collapsed side-by-side strip
            self._enter_ess_collapsed()
        self.root.update_idletasks()
        # Re-floor for the layout now showing, both ways round. Collapsing
        # into the strip may need a wider minimum than the last compute (bars
        # added while expanded); expanding raises the floor to the standard-mode
        # minimum, which the strip is allowed to sit below. Only the collapse
        # side used to do this, so after an expand the stale lower floor stayed
        # in place until the next refresh, which then widened the window on its
        # own, at an arbitrary moment and with no user action behind it.
        self._update_minsize(keep_height=True)
        if self._essential and not self._expanded:
            # The expanded state floors at the standard-mode minimum, so a
            # refresh landing while expanded can have widened the window past
            # what the strip needs. Without this the strip would come back
            # wider and the next periodic save would store that as the user's
            # width for this bar count.
            self._restore_ess_width(keep_height=True)
            # Let it land: the height below reads the width back, and a stale
            # read would re-apply the wider one.
            self.root.update_idletasks()
        # Size to the freshly-laid-out content in BOTH directions, keeping the
        # bottom edge anchored. A saved collapsed height was wrong when the mode
        # changed between expand and collapse (e.g. expand in essential, switch
        # to normal, then collapse): it restored essential's small height
        # instead of normal's. winfo_reqheight() always reflects current mode.
        self._resize_bottom_anchored()
        self.root.update_idletasks()

    # ── Essential mode ─────────────────────────────

    def _toggle_essential(self):
        if self._reshaping:
            return
        wlog(f'MODE   toggle essential: {self._essential} -> {not self._essential}')
        self._reshape(self._flip_essential)

    def _flip_essential(self):
        """Switch between the essential strip and standard mode (_reshape)."""
        if self._rings:
            # The ring layout has an essential form of its own: one line of
            # rings. The bars' strip is not gone through. Opened, the strip
            # goes to standard mode, as the bars' strip opened does.
            self._rings_strip = not self._rings_strip
            self._rings_expanded = False
            self.btn_expand.config(fg=DOT_W_D)
            self.cfg['rings_strip'] = self._rings_strip
            save_cfg(self.cfg)
            self._pack_rings()
            self._update_expand_visibility()
            self._size_rings()
            self._save_geometry()
            return
        self._essential = not self._essential
        if self._essential:
            self.tb.pack_forget()
            self.sep.pack_forget()
            if self._expanded:
                self._expanded = False
                self.btn_expand.config(fg=DOT_W_D)
            self.bottom_pad.config(height=6)
            self.ess_bar.place(relx=1.0, x=-18, rely=1.0, y=-1, anchor='se')
            self._enter_ess_collapsed()
            # Standard mode has a higher floor than the strip, so the trip
            # through it widens the window; without this the strip would come
            # back at the standard width and the next periodic save would
            # store that as the user's preference for this bar count.
            restore_width = True
        else:
            restore_width = False
            self._expanded = False
            # Dim again: the dot comes back with the strip, folded (review of
            # 2.13; it came back in the opened colour).
            self.btn_expand.config(fg=DOT_W_D)
            self.ess_bar.place_forget()
            self.content.pack_forget()
            self.tb.pack(fill='x')
            self.sep.pack(fill='x')
            self.content.pack(fill='both', expand=True)
            self.bottom_pad.config(height=6)
            # Normal mode shows the selected bars stacked (same selection as
            # essential), and drags from the title bar only.
            self._pack_stacked()
            self._unbind_drag(self.content)
            for sec in (self.s_session, self.s_weekly, self.s_sonnet):
                self._unbind_drag_section(sec)
        self._update_expand_visibility()
        self.root.update_idletasks()
        self._update_minsize(keep_height=True)
        if restore_width:
            self._restore_ess_width(keep_height=True)
        # Let a widen from _update_minsize land before reading the geometry
        # back: the strip may sit below the standard-mode floor, and the stale
        # x would then be re-applied with the wider width, moving the widget
        # right instead of growing it leftward as intended.
        self.root.update_idletasks()
        # The height the new layout asks for, the bottom edge where it was.
        self._resize_bottom_anchored()
        self.root.update_idletasks()

    def _restore_essential(self):
        """Restore essential mode on startup - no animation, direct layout."""
        wlog(f'MODE   toggle essential: {self._essential} -> {not self._essential}')
        self._essential = True
        self.tb.pack_forget()
        self.sep.pack_forget()
        self.ess_bar.place(relx=1.0, x=-18, rely=1.0, y=-1, anchor='se')
        self._enter_ess_collapsed()
        self._update_expand_visibility()
        # Apply saved position directly
        w = self.cfg.get('width', DEF_W)
        x = self.cfg.get('x', 100)
        y = self.cfg.get('y', 100)
        self.root.update_idletasks()
        rh = self.root.winfo_reqheight()
        self.root.geometry(f'{w}x{rh}+{x}+{y}')
        self.root.attributes('-alpha', 0.94)
        self._update_minsize()
        self._restore_ess_width(on_launch=True)
        # The first reading started before the strip was laid out: its
        # marker on the strip's bars (fifth review of 2.13).
        self._retick_countdown()

    # ── Essential-collapsed multi-bar strip ──────────

    def _bind_drag_section(self, sec):
        """Bind drag on a Section's frame + its non-Canvas children."""
        self._bind_drag(sec.frame)
        for child in sec.frame.winfo_children():
            if not isinstance(child, tk.Canvas):
                self._bind_drag(child)

    def _unbind_drag_section(self, sec):
        """Remove drag handlers from a Section's frame + non-Canvas children."""
        self._unbind_drag(sec.frame)
        for child in sec.frame.winfo_children():
            if not isinstance(child, tk.Canvas):
                self._unbind_drag(child)

    def _draw_ess_menu(self, w=None):
        """Draw the hamburger pill: bar-style rounded background + three lines."""
        cv = self.ess_menu
        w = w or cv.winfo_width()
        if w < 2:
            return
        cv.delete('all')
        bg = HOVER_BG if self._ess_menu_hover else BAR_BG
        pill(cv, 0, 0, w, BAR_H, bg)
        cx, cy = w / 2, BAR_H / 2 - 1
        half = 5
        for dy in (-3, 0, 3):
            cv.create_line(cx - half, cy + dy, cx + half, cy + dy,
                           fill=FG, width=1)

    def _active_account_tip(self):
        """Which account the bars are showing, for the tooltip under them.

        States a fact and never a diagnosis: an account with genuinely no
        usage looks exactly like the wrong account, so naming the one being
        watched is all the widget can honestly say."""
        acc = active_account(self.cfg)
        if not acc:
            return ''
        lines = [acc.get('name') or t('dlg_accounts_title')]
        if acc.get('email'):
            lines.append(acc['email'])
        return '\n'.join(lines)

    def _bar_clicked(self, sec):
        """A click on a bar that says "error" does what the error panel's
        button does. In the strip the panel has no room, and its button - the
        way to Accounts, to renew a key, to claude.ai - was out of reach
        (review of 2026-09-26)."""
        if sec._err and self._err_action is not None:
            self._hide_tooltips()
            self._err_action()

    def _bar_tip(self, sec):
        """Hover text for the line under a bar: whose numbers these are, and
        the reset in full.

        The full form is added whenever the label is not already showing it,
        which is what makes hiding either half (or both) a fair trade rather
        than a loss: the strip gets narrower and the reading moves here.
        """
        lines = []
        acc = self._active_account_tip()
        if acc:
            lines.append(acc)
        full = format_reset(sec._resets_at, RESET_FULL, parts=(True, True))
        shown = sec.reset_display()
        # Only when it carries something the label does not. The word for
        # 'reset' is not something: the label drops it precisely because it
        # says nothing, and repeating the same line one word longer, two pixels
        # above where it already is, is noise.
        bare = full.removeprefix(t('reset_prefix') + ' ') if full else ''
        if full and shown not in (full, bare):
            lines.append(full)
        if sec._err and getattr(self, '_last_error', None):
            lines.append(self._last_error)
        elif getattr(self, '_soft_note', None):
            lines.append(self._soft_note)
        return '\n'.join(lines)

    def _on_root_configure(self, e):
        """Re-pick the reset-label form when the window's width changes.

        Only for the root's own event, and only on a real width change: this
        fires for every child too, and several times per pixel during a drag.
        """
        if e.widget is not self.root or e.width == self._last_width:
            return
        self._last_width = e.width
        try:
            self._sync_ess_reset_mode()
        except Exception as err:
            wlog(f'LAYOUT reset label: {err}')

    def _sync_ess_reset_mode(self):
        """Pick how much of the reset label there is room for.

        Side-by-side bars always take the compact form. A single bar keeps the
        full one while the window is wide enough and drops the word when it is
        not, which is what lets the window be dragged narrower than the full
        label (issue #10). The minimum width is computed from the narrow form,
        so this decision only changes what is shown, never what fits: it cannot
        feed back into itself.
        """
        width = self.root.winfo_width()
        bars = list(self.ess_bars.values()) + self._strip_other_sections()
        # Only the bars actually on screen decide, the same set the floor is
        # computed over: a hidden bar's longer label would otherwise drop the
        # word on a strip that had room for it. The other accounts' bars
        # share the strip when it is folded (2.13).
        shown = (self._strip_sections() if self._essential and not self._expanded
                 else [self.ess_bars[b] for b in self._essential_bar_ids()
                       if b in self.ess_bars])
        if len(shown) > 1:
            ess_level = RESET_COMPACT
        else:
            ess_level = self._reset_level_for(shown, width - self._single_label_reserve())
        for sec in bars:
            sec.set_reset_level(ess_level)
        stacked = [s for s in self._all_sections() if s not in bars]
        # The accounts under the bars follow, so that every bar on the widget
        # words its reset the same way.
        stacked += self._other_sections()
        for sec in stacked:
            sec.set_reset_level(self._reset_level_for(stacked, width - 2 * PAD))

    def _strip_reserved(self):
        """Pixels on the essential strip that the reset label cannot use.

        The label starts after the bar frame's padding and its own inset, and
        the close / refresh / sync-time block is PLACED over the right-hand
        side rather than packed beside it, so its footprint has to be reserved
        by hand. Measured, because that block grows with the display scaling
        while the paddings do not.

        Both the floor and the choice of label form go through this: when they
        disagreed, the full label came back before there was room for it and
        ran under the controls (worse the higher the DPI, where the mismatch
        outgrew the whole gain).
        """
        controls = self.ess_bar.winfo_reqwidth()
        if not self.ess_time.cget('text'):
            # The clock only appears once the first countdown tick writes it.
            # Reserve it up front, or the floor (and the label form measured
            # against it) would change under the user a moment later.
            controls += FT_S.measure('00:00')   # the label's own padx is already there
        return PAD + SUB_LABEL_PADX + controls + ESS_CONTROLS_INSET

    def _single_label_reserve(self):
        """What the reset label of a single bar in the strip cannot use: the
        placed controls (_strip_reserved), or, when other accounts take room
        on the line with no bar of their own (their name and a mark, 2.13),
        what the layout leaves the bar, less the label's inset. The larger:
        the second used to be smaller by a few pixels, and the names made it
        the larger one, so the full label was chosen and cut (review of 2.13)."""
        return max(self._strip_reserved(), self._ess_row_reserve(1) + SUB_LABEL_PADX)

    def _ess_row_reserve(self, n):
        """Horizontal space the collapsed strip spends around its `n` bars.

        Exactly what _enter_ess_collapsed packs: PAD outside the first bar, 3px
        between bars, 3px after the last, then the hamburger with its own
        (3, PAD) padding. Written once here because the floor has to reserve
        the same pixels the layout gives away, and the two used to disagree.
        """
        return (PAD + (n - 1) * 3 + 3 + 3 + ESS_MENU_W + PAD
                + self._strip_others_extra_w())

    def _bar_content_w(self):
        """Width the bar interior needs: the percentage plus whatever the
        countdown mode draws next to it, and room for the refresh dot.

        Measured on a worst-case sample rather than on the live text, whose
        width changes every second as the countdown ticks and would make the
        floor wobble with it. The sample is spaced exactly as Section._draw
        spaces it, two blanks and not one, or the reservation comes out a few
        pixels short of what is drawn.

        The text is centred and the dot sits on the right cap, so what has to
        be kept clear on each side is the dot's own half plus its inset: the
        margin below is that clearance, not decoration.

        A failed refresh used to write the word for 'error' here too, which
        every bar then had to reserve room for whether or not anything had
        failed. It is said under the bar now (Section.set_error), where the
        line is already sized for a longer text, so nothing reserves it twice.
        """
        sample = '100%'
        if self.cfg.get('show_sync_time', True):
            sample += '  00:00'
        if self._countdown_mode() == 'full':
            sample += '  (59min 59s)'
        return FT_BAR.measure(sample) + 2 * (DOT_INSET + DOT_DIAM // 2 + 1)

    @staticmethod
    def _reset_width(sections, level):
        """Width in pixels of the widest sub-label these sections would draw at
        `level`: the reset time when there is one, and the word drawn in its
        place when there is not."""
        widths = [FT_S.measure(sec.reset_display(level)) for sec in sections]
        return max(widths) if widths else 0

    def _reset_samples(self, level):
        """The reset label at `level` for the widest countdowns the formatter
        can produce: minutes only, hours and minutes, and each weekday of the
        days-and-hours form."""
        now = datetime.now(timezone.utc)
        offsets = [timedelta(minutes=59), timedelta(hours=47, minutes=59)]
        offsets += [timedelta(days=d, hours=23) for d in range(2, 9)]
        out = [format_reset((now + off).isoformat(), level) for off in offsets]
        return [s for s in out if s]

    def _reset_floor_width(self, sections, level):
        """Width the floor has to reserve for these sub-labels at `level`.

        Measured on the worst case the formatter can produce, not on the text
        showing right now: the live width changes as the countdown runs, and a
        floor that follows it drifted 24px across two bars and 36px across
        three, widening the window with no user action behind it. Same
        reasoning as _bar_content_w.

        Used for the side-by-side strip only, where the bar count multiplies
        the drift and the worst case costs nothing (it is the width the live
        measure already peaked at). A single bar keeps the live measure: there
        the worst case would reserve room for the longest countdown even when
        the reset is minutes away, and the floor would land above the one this
        release set out to lower.
        """
        widths = [0]
        for sec in sections:
            if not sec.reset_display(level):
                continue          # nothing under this bar: nothing to reserve
            if sec.reset_text(level) is None:
                # A word rather than a time ('not available' / 'not used'):
                # already stable, and the samples below would not cover it.
                widths.append(FT_S.measure(sec.reset_display(level)))
            else:
                widths.extend(FT_S.measure(s) for s in self._reset_samples(level))
        return max(widths)

    def _reset_level_for(self, sections, available):
        """The widest form that fits in `available` pixels.

        Measured on the live text: this is what the label reads at this moment,
        and the question is whether it fits. The floor asks a different one and
        measures the worst case instead (_reset_floor_width).
        """
        return (RESET_FULL if self._reset_width(sections, RESET_FULL) <= available
                else RESET_NO_PREFIX)

    def _sonnet_label(self):
        """Localized label for the weekly per-model bar, with the current
        model name (from the usage payload, persisted between sessions)."""
        return t('model_scoped').format(model=self._model_label)

    def _apply_model_label(self, name):
        """Update the per-model bar label to `name` (when the payload gives one)
        and repaint both the normal and essential-row labels."""
        if name and name != self._model_label:
            self._model_label = name
            self.cfg['model_label'] = name
            save_cfg(self.cfg)
        lbl = self._sonnet_label()
        self.s_sonnet.lbl.config(text=lbl)
        self.ess_bars['sonnet'].lbl.config(text=lbl)

    def _window_text(self, hours):
        """How long a window is, the way a bar's label says it: 5h, 24h, 7d."""
        if hours >= 48 and float(hours).is_integer() and int(hours) % 24 == 0:
            return f"{int(hours) // 24}{t('unit_d')}"
        return f"{hours:g}{t('unit_h')}"

    def _bar_labels(self):
        """The label of each bar, for the service of the account on show.

        A Claude account has the three it always had. An Antigravity account
        is labelled from what its last answer said: a window that is not the
        usual length says its own, and the third bar carries the name of the
        limit it shows with its window; a bar with nothing on it says so.
        Before any answer, the usual ones.
        """
        if account_provider(active_account(self.cfg)) != PROVIDER_AGY:
            return {'session': t('current_session'), 'weekly': t('all_models'),
                    'sonnet': self._sonnet_label()}
        return self._agy_labels(self._agy_seen)

    def _labels_of(self, acc, d):
        """The same three labels for any account, from an answer of its own:
        what the blocks of the accounts not on show are labelled with."""
        if account_provider(acc) != PROVIDER_AGY:
            name = scoped_model(d)[2] if d else None
            return {'session': t('current_session'), 'weekly': t('all_models'),
                    'sonnet': t('model_scoped').format(model=name or self._model_label)}
        return self._agy_labels(self._agy_seen_of(d) if d else {})

    def _agy_labels(self, seen):
        """An Antigravity account's labels, from what an answer said (_agy_seen_of)."""
        if not seen:
            return {'session': t('current_session'), 'weekly': t('agy_weekly'),
                    'sonnet': t('agy_other')}

        many = seen.get('many')

        def label(slot, first):
            if not slot:
                return t('agy_no_limit')
            hours, name = slot.get('hours'), slot.get('name')
            if not hours:
                # How long it is was not said, and a length written anyway
                # would be a guess stated as a fact.
                return name or t('agy_other')
            if (many or not slot.get('main')) and name:
                # The account counts more than one group of models (Gemini's,
                # and Claude's and GPT's): every bar says whose it is, or
                # "Current Session" beside "Claude and GPT models (5h)" reads
                # as the session of nothing in particular.
                return t('agy_scoped').format(model=name, window=self._window_text(hours))
            if hours <= 12 and first:
                return t('current_session')
            if hours == 168:
                return t('agy_weekly')
            return t('agy_window').format(window=self._window_text(hours))

        slots = seen.get('slots') or {}
        name, hours = seen.get('third') or (None, None)
        if name and hours:
            third = t('agy_scoped').format(model=name, window=self._window_text(hours))
        else:
            third = name or t('agy_no_limit')
        return {'session': label(slots.get('first'), True),
                'weekly': label(slots.get('second'), False), 'sonnet': third}

    def _account_label(self, acc, limit=22):
        """An account by name and service, cut to fit: "Work \u00b7 Claude",
        "Antigravity". The service is not said twice over a name that has it."""
        service = 'Antigravity' if account_provider(acc) == PROVIDER_AGY else 'Claude'
        name = (acc.get('name') or '').strip() or service
        text = name if service.lower() in name.lower() else f'{name} \u00b7 {service}'
        return text if len(text) <= limit else text[:limit - 1].rstrip() + '\u2026'

    def _title_text(self):
        """What the title bar says: the widget's name, or the account on the
        bars when that needs saying - an account of another service (folded
        to one bar, nothing else tells an Antigravity quota from Claude's),
        or one account among several, each of the others under its own name."""
        acc = active_account(self.cfg)
        if acc is None or (account_provider(acc) != PROVIDER_AGY
                           and len(self.cfg.get('accounts', [])) < 2):
            return 'Claude Usage'
        return self._account_label(acc, 20)

    def _relabel_bars(self):
        """Write every bar's label again, on the stacked bars and on the
        essential strip, and the title with them. Returns whether any of the
        bars' changed."""
        title = getattr(self, 'lbl_title', None)
        if title is not None and title.cget('text') != self._title_text():
            title.config(text=self._title_text())
        if not hasattr(self, 'ess_bars'):
            return False
        labels = self._bar_labels()
        changed = False
        for code, sec in (('session', self.s_session), ('weekly', self.s_weekly),
                          ('sonnet', self.s_sonnet)):
            for bar in (sec, self.ess_bars[code]):
                if bar.lbl.cget('text') != labels[code]:
                    bar.lbl.config(text=labels[code])
                    changed = True
        return changed

    @staticmethod
    def _agy_seen_of(d):
        """What an Antigravity answer says about its own bars: what the first
        two hold, the third one's name and window, and whether the account
        counts more than one group of models."""
        third = next((lim for lim in d.get('limits') or []
                      if ((lim.get('scope') or {}).get('model') or {}).get('display_name')),
                     None)
        slots = dict(d.get('slots') or {})
        groups = {s.get('name') for s in slots.values() if s and s.get('name')}
        groups.update(((lim.get('scope') or {}).get('model') or {}).get('display_name')
                      for lim in d.get('limits') or [])
        return {
            'slots': slots,
            'many': len(groups - {None, ''}) > 1,
            'third': ((third['scope']['model']['display_name'], third.get('window_hours'))
                      if third else None)}

    def _agy_note(self, d):
        """Keep what an Antigravity answer says about its own bars, and the
        address it is of for an account that did not have one yet."""
        self._agy_seen = self._agy_seen_of(d)
        acc = active_account(self.cfg)
        email = (d.get('agy') or {}).get('email')
        if (acc is not None and account_provider(acc) == PROVIDER_AGY
                and email and not acc.get('email')):
            acc['email'] = email
            save_cfg(self.cfg)

    # ── The accounts not on the bars ────────────────

    # How often the accounts not on the bars are looked at: each is read only
    # when its own interval has passed (_other_gap_s). Four times a second:
    # the green dot of a reading about to come is shown in its last seconds
    # (13/12), and at every ten the reading came up to ten seconds after it;
    # at every second, up to a second after the dot had gone (14/12). A look
    # reads nothing that is not due.
    OTHERS_TICK_MS = 250

    def _other_gap_s(self, acc):
        """How long an account not on the bars is left between readings: the
        interval of the way it is read, as the interval window says. One gap
        of 60 s for every account read two accounts on their logins twice as
        often as a login bears (review of pull request #22). No slack: the
        2 s taken off were for a round every 10 s, and with one every
        quarter of a second a login at its 120 s floor was asked at 118
        (first review of 14/12). Kept for GAP_KEEP_S: the dots ask for it
        ten times a second, and the way an account is read can take a look
        at the Claude Code login on disk."""
        aid = acc.get('id')
        now = time.monotonic()
        kept = self._gap_kept.get(aid)
        if kept is not None and now - kept[0] < self.GAP_KEEP_S:
            return kept[1]
        gap = max(1.0, self._effective_refresh_ms(acc) / 1000.0)
        self._gap_kept[aid] = (now, gap)
        return gap

    GAP_KEEP_S = 5.0

    def _others_drawn(self):
        """Whether the accounts not on the bars are on the widget now: their
        rings, their blocks, or their bars in the strip. Every layout has
        them since 2.13, the bars' strip last (the user's request)."""
        return True

    def _kick_others(self, by_hand=False):
        """Read the accounts not on the bars that are due, on a thread of
        their own. Not while a round is running, nor while nothing draws them.
        They were read inside the round of the bars, which waited for them
        (review of pull request #22). When each was tried is written here, on
        the main thread, which is the only one that touches _others.
        `by_hand`: a refresh pressed, which reads at once every account the
        server answers every time (_refresh_by_hand)."""
        if getattr(self, '_others_busy', False) or not self._others_drawn():
            return
        now = time.time()

        def gap(a):
            if (by_hand and not self._reads_by_login(a)
                    and self._likely_way(a) != AUTH_AGY):
                return 1.0
            return self._other_gap_s(a)

        due = [a for a in self._other_accounts()
               if now - (self._others.get(a.get('id')) or {}).get('tried', 0.0) >= gap(a)]
        if not due:
            return
        for a in due:
            self._others.setdefault(a['id'], {})['tried'] = now
        self._others_busy = True
        ids = {a['id'] for a in due}
        self._others_reading |= ids
        for i in ids:
            self._reading_began(i)
        if any(not (self._others.get(i) or {}).get('data') for i in ids):
            # A row with nothing to show says it is syncing, at once.
            self._refresh_others()

        def work():
            try:
                self._fetch_others(due, since=now)
            finally:
                # Each answer took its own off (_on_other); whatever a
                # round cut short goes here, after them, and only then may
                # the next round start: freed on this thread first, a round
                # begun before this ran lost its own state to it (first
                # review of 14/12).
                try:
                    self.root.after(0, self._others_round_over, ids, True)
                except (tk.TclError, RuntimeError):
                    self._others_busy = False

        try:
            threading.Thread(target=work, daemon=True).start()
        except Exception as e:
            self._others_busy = False
            self._others_round_over(ids)
            wlog(f'FETCH  could not start the round of the other accounts: {e}')

    def _others_round_over(self, ids, free=False):
        """A round of the other accounts is over: whatever it cut short is
        no longer on its way (each answer took its own off, _on_other).
        `free`: the round's thread is done, the next round may start."""
        for i in ids:
            self._reading_ended(i)
        self._others_reading.difference_update(ids)
        if free:
            self._others_busy = False

    def _others_tick(self):
        ok = False
        try:
            self._kick_others()
            ok = True
        except Exception as e:
            wlog(f'FETCH  the round of the other accounts: {_redact(str(e))}')
        finally:
            self.root.after(self._others_next_ms() if ok else self.OTHERS_TICK_MS,
                            self._others_tick)

    def _others_next_ms(self):
        """Until the next look at the other accounts: OTHERS_TICK_MS, or less
        when one falls due sooner, so that its reading starts as its dot's
        last breath ends, not up to a look later (14/12)."""
        wait = self.OTHERS_TICK_MS / 1000.0
        if not getattr(self, '_others_busy', False):
            now = time.time()
            for a in self._other_accounts():
                tried = (self._others.get(a.get('id')) or {}).get('tried')
                if tried:
                    wait = min(wait, max(0.0, tried + self._other_gap_s(a) - now))
        return max(5, int(wait * 1000) + 1)

    def _display_accounts(self):
        """The accounts on the widget, in the order they are drawn: the
        list's own, which the user sets in What to show (2.13), with the
        account on show moved first when "active account first" is on (the
        default, as it always was drawn). A strip goes left to right, the
        other views top to bottom."""
        on_show = active_account(self.cfg)
        every = self._every_account_view()
        shown = [a for a in self.cfg.get('accounts', [])
                 if isinstance(a, dict) and a.get('id')
                 and (every or a is on_show or not a.get('hidden'))]
        if on_show is not None and on_show in shown and self.cfg.get('active_first', True):
            shown.remove(on_show)
            shown.insert(0, on_show)
        return shown

    def _accounts_before_active(self):
        """The ids drawn before the account on show (_display_accounts)."""
        ids = [a['id'] for a in self._display_accounts()]
        on_show = self.cfg.get('active_account')
        return ids[:ids.index(on_show)] if on_show in ids else []

    def _forget_blocks(self):
        """Take the other accounts' blocks off the window, above and under
        the bars, and the name over the bars that goes with those above."""
        for frame in (self.others_frame, self.others_above, self.active_head):
            frame.pack_forget()

    def _every_account_view(self):
        """Whether the view on screen shows every account, those taken off
        What to show too: the views the expand dot opens, the bars' and the
        rings'. Standard mode and the strips keep to the list (the user's
        choice, 14/12)."""
        return bool((self._essential and self._expanded)
                    or (self._rings and self._rings_strip and self._rings_expanded))

    def _other_accounts(self):
        """Every account but the one on the bars, in the list's order, that
        the user has not taken off the widget ("Accounts to show"), or every
        one in a view the expand dot opened (_every_account_view). One taken
        off is not read either, but there."""
        on_show = self.cfg.get('active_account')
        every = self._every_account_view()
        return [a for a in self.cfg.get('accounts', [])
                if a.get('id') and a.get('id') != on_show
                and (every or not a.get('hidden'))]

    def _toggle_account_shown(self, acc_id):
        """Take an account off the widget, or put it back. The last one on
        show stays, as the last bar does. The account on the bars, taken off,
        hands them to the next one that is shown."""
        accounts = [a for a in self.cfg.get('accounts', []) if a.get('id')]
        acc = next((a for a in accounts if a['id'] == acc_id), None)
        if acc is None:
            return
        if acc.get('hidden'):
            acc.pop('hidden', None)
        else:
            left = [a for a in accounts if not a.get('hidden') and a['id'] != acc_id]
            if not left:
                return
            acc['hidden'] = True
            if self.cfg.get('active_account') == acc_id:
                # That one reads the bars of its own: a second refresh here
                # was a second request (review of #22).
                self._set_active_account(left[0]['id'])
                save_cfg(self.cfg)
                self._refresh_others()
                return
        save_cfg(self.cfg)
        self._refresh_others()
        self._kick_others()

    def _move_account(self, acc_id, step):
        """Move an account one place up (-1) or down (1) the list: the order
        the widget draws the accounts in (_display_accounts), the menu and
        the accounts window list them in (2.13)."""
        accs = self.cfg.get('accounts', [])
        idx = [i for i, a in enumerate(accs) if isinstance(a, dict) and a.get('id')]
        pos = next((k for k, i in enumerate(idx) if accs[i].get('id') == acc_id), None)
        if pos is None or not 0 <= pos + step < len(idx):
            return
        i, j = idx[pos], idx[pos + step]
        accs[i], accs[j] = accs[j], accs[i]
        save_cfg(self.cfg)
        self._apply_bar_selection()

    def _toggle_active_first(self):
        """The account on show always first, or at its place in the order
        (_display_accounts)."""
        self.cfg['active_first'] = not self.cfg.get('active_first', True)
        save_cfg(self.cfg)
        self._apply_bar_selection()

    def _fetch_others(self, accounts, since=None):
        """Read `accounts`, which are not on the bars (_kick_others, on a
        thread of their own), one at a time: the widget shows every account's
        usage at once, and each of them is read the way it would be on the
        bars (fetch_usage, on a view of the config in which it is the active
        one). A failure is that account's alone and is said in its own block;
        nothing here touches the bars, nor _others. `since`: when the round
        began, which every reading of it counts its reuse from."""
        for n, acc in enumerate(accounts, 1):
            aid = acc.get('id')
            data = err = None
            keep = False
            try:
                data, rotation = fetch_usage({'accounts': [acc], 'active_account': aid,
                                              '_round_started': since})
                if rotation:
                    self.root.after(0, self._apply_rotated_key, *rotation)
            except NoActivePlan as e:
                err = str(e) or t('no_plan_short')
                if e.rotation:
                    self.root.after(0, self._apply_rotated_key, *e.rotation)
            except RateLimited as e:
                # A wait, not a fault: what is drawn stays (_on_other).
                err, keep = _redact(e), True
            except (AgyProblem, CCDirProblem) as e:
                # Whole, as on the bars: it may name the address the CLI is
                # signed in as, which is what the user needs to read.
                err = str(e)
            except (CCLoginElsewhere, CCLoginExpired, CCNoLogin, CCNoOrg) as e:
                err = str(e)
            except PermissionError:
                err = t('session_expired_short')
            except Exception as e:
                err = _redact(e)
            wlog(f'FETCH  account {n} not on show: ' + ('ok' if data else _redact(err)))
            try:
                self.root.after(0, self._on_other, aid, data, err, keep)
            except (tk.TclError, RuntimeError):
                return

    def _on_other(self, aid, data, err, keep=False):
        """An answer about an account that is not on the bars (main thread).
        The way it was read and the state of its key are kept as for the
        account on show (_on_data), so that its page, the accounts list and
        the interval window say it. A wait that keeps the numbers of before
        is said under them: they were left with no sign of their age."""
        self._others_reading.discard(aid)
        self._reading_ended(aid)
        state = self._others.setdefault(aid, {})
        if data is not None:
            state.update(data=data, error=None, note=None)
            via = data.get('_read_via')
            if via:
                self._read_via[aid] = via
            trouble = data.get('_key_trouble')
            if trouble or via == AUTH_KEY or via is None:
                self._key_trouble[aid] = trouble
        elif keep and state.get('data'):
            state.update(note=err)
        else:
            state.update(data=None, error=err, note=None)
        self._refresh_others()

    def _others_view(self):
        """What the blocks under the bars should say now: per account, its
        name, the bars it has among the ones chosen to be shown, or a note."""
        codes = ('session', 'weekly', 'sonnet')
        view = []
        for acc in self._other_accounts():
            sel = (codes if (self._essential and self._expanded)
                   else tuple(self._bar_ids_of(acc)))
            state = self._others.get(acc['id']) or {}
            d, note, rows = state.get('data'), state.get('error') or '', []
            error = bool(note)
            if d:
                labels = self._labels_of(acc, d)
                fh, sd = d.get('five_hour') or {}, d.get('seven_day') or {}
                sp, sr, _name = scoped_model(d)
                values = {'session': (fh.get('utilization'), fh.get('resets_at')),
                          'weekly': (sd.get('utilization'), sd.get('resets_at')),
                          'sonnet': (sp, sr)}
                have = [c for c in codes if values[c][0] is not None]
                # The same bars as above; and never none, when the account
                # has a number at all: an account is not hidden by a choice
                # made for another service's bars.
                rows = [(c, labels[c]) + values[c]
                        for c in ([c for c in have if c in sel] or have[:1])]
                # Said under its numbers: a wait that kept them, or a key
                # in trouble the login stands in for (2.13).
                trouble = self._key_trouble.get(acc['id'])
                note = (state.get('note')
                        or (t('key_expired_via_login' if trouble == 'expired'
                              else 'key_failing_via_login')
                            if trouble and is_login_way(d.get('_read_via')) else '')
                        or ('' if rows else '-'))
            elif not note:
                # Not read yet: syncing while its reading is on its way.
                note = (t('reading_note') if acc['id'] in self._others_reading
                        else '\u2026')
            view.append({'id': acc['id'], 'title': self._account_label(acc, 32),
                         'rows': rows, 'note': note, 'error': error,
                         'reading': not d and acc['id'] in self._others_reading})
        return view

    def _refresh_others(self, fit=True):
        """Draw the accounts that are not on the bars, each in a block of its
        own under them: name, then a bar per limit, or the reason it could
        not be read. The bars are the very ones of the account on show (a
        Section each): same height, same number inside, same line under them
        for the reset. They were thin lines once, and a widget with two sizes
        of bar read as two widgets. A click on the name puts that account
        on the bars. Built again only when what there is to show changes its
        shape; otherwise the texts are written into what is there. The title
        goes with it, since it names the account on the bars when there are
        several. Not in the collapsed strip, which has no room: expanded, or
        in standard mode."""
        if not hasattr(self, 'others_frame'):
            return
        title = getattr(self, 'lbl_title', None)
        if title is not None and title.cget('text') != self._title_text():
            title.config(text=self._title_text())
        known = {a.get('id') for a in self.cfg.get('accounts', [])}
        for gone in [k for k in self._others if k not in known]:
            del self._others[gone]
        if self._rings:
            # The same accounts, drawn as rings: the blocks have no place there.
            self._forget_blocks()
            self._refresh_rings(fit)
            return
        if self._essential and not self._expanded:
            # The strip: their bars in the line, after the ones on show.
            self._forget_blocks()
            self._refresh_strip_others()
            return
        view = self._others_view()
        # Those the order puts before the account on show go over its bars
        # (2.13); the shape counts where each one is.
        above = set(self._accounts_before_active())
        shape = tuple((v['id'], tuple(r[0] for r in v['rows']), bool(v['note']),
                       v['id'] in above) for v in view)
        frame = self.others_frame
        before = ((frame.winfo_reqheight() if frame.winfo_manager() else 0)
                  + (self.others_above.winfo_reqheight()
                     if self.others_above.winfo_manager() else 0))
        if shape != self._others_shape:
            for parent in (frame, self.others_above):
                for child in parent.winfo_children():
                    child.destroy()
            self._others_rows = {}
            first_above = True
            for v in view:
                if v['id'] in above:
                    # Right under the title bar, the first needs no rule.
                    self._build_other(v, self.others_above, rule=not first_above)
                    first_above = False
                else:
                    self._build_other(v, frame)
            self._others_shape = shape
        wrap = max(120, self.root.winfo_width() - 2 * PAD)
        for v in view:
            made = self._others_rows[v['id']]
            made['head'].config(text=v['title'], cursor=(
                'hand2' if self._can_switch_to(v['id']) else 'arrow'))
            for code, label, pct, resets_at in v['rows']:
                sec = made['rows'][code]
                sec.lbl.config(text=label)
                # As the bars above are, whatever was chosen since this one
                # was made: colour, palette, the weekly bar's parts.
                sec.set_colors(*self._bar_ft(code))
                sec.set_dynamic(bool(self.cfg.get('bar_dynamic', False)))
                if code == 'weekly':
                    sec.set_split(self.cfg.get('weekly_split', 0))
                sec.set_reset_level(self.s_session._reset_level)
                sec.update(pct, resets_at)
            if made['note'] is not None:
                made['note'].config(text=v['note'], wraplength=wrap,
                                    fg=RED if v.get('error')
                                    else DOT_GREEN if v.get('reading') else DIM)
        stacked = not (self._essential and not self._expanded)
        under = [v for v in view if v['id'] not in above]
        if under and stacked and self.bottom_pad.winfo_manager():
            # With room under the last thin bar: the resize dot sits on the
            # window's corner, and drawn over the bar's end it read as part of it.
            frame.pack(fill='x', before=self.bottom_pad, pady=(0, 8))
        else:
            frame.pack_forget()
        # Over the bars: the accounts the order puts first, then the name of
        # the account on show, which the title bar alone no longer places.
        first_bar = (self.s_session.frame if self.s_session.frame.winfo_manager()
                     else self.extra_frame if self.extra_frame.winfo_manager() else None)
        if above and stacked and first_bar is not None:
            self.others_above.pack(fill='x', before=first_bar)
            self.active_name.config(text=self._account_label(active_account(self.cfg) or {}))
            self.active_head.pack(fill='x', before=first_bar)
        else:
            self.others_above.pack_forget()
            self.active_head.pack_forget()
        if fit:
            self.root.update_idletasks()
            after = ((frame.winfo_reqheight() if frame.winfo_manager() else 0)
                     + (self.others_above.winfo_reqheight()
                        if self.others_above.winfo_manager() else 0))
            if after != before:
                self._fit_panel_height()

    # ── The other accounts in the bars' strip ───────

    def _strip_other_sections(self):
        """The bars of the other accounts in the bars' strip, in order."""
        return [sec for made in self._strip_others.values()
                for sec in made['bars'].values()]

    def _strip_sections(self):
        """Every bar of the bars' strip, in order: the account on show's,
        then the other accounts' (2.13)."""
        return ([self.ess_bars[b] for b in self._essential_bar_ids() if b in self.ess_bars]
                + self._strip_other_sections())

    def _strip_others_extra_w(self):
        """What the other accounts add to the strip besides their bars: the
        rule before each, and the name of one that has no bar to show."""
        extra = 0
        for made in self._strip_others.values():
            extra += 1 + 3
            if made['note'] is not None:
                extra += made['note'].winfo_reqwidth() + 3
        return extra

    def _build_strip_others(self, view):
        """The widgets of the other accounts in the strip: a rule, then a
        bar for each limit (a Section, as the bars on show), or, with none
        to show, the account's name and a mark. Packed by
        _enter_ess_collapsed."""
        for made in self._strip_others.values():
            for gone in [made['rule'], made['note']] + [
                    s.frame for s in made['bars'].values()]:
                if gone is not None:
                    try:
                        gone.destroy()
                    except tk.TclError:
                        pass
        self._strip_others = {}
        for v in view:
            rule = tk.Frame(self.ess_row, bg=BAR_BG, width=1)
            self._bind_drag(rule)
            bars, holds, note = {}, {}, None
            for code, label, _pct, _resets in v['rows']:
                sec = Section(self.ess_row, label, *self._bar_ft(code))
                sec.frame.pack_forget()
                # As the bars on show: their width is the strip's share.
                sec.cv.config(width=1, cursor='hand2')
                sec.lbl_sub.config(width=1)
                sec.set_compact(True)
                self._bind_drag_section(sec)
                hold = {'text': ''}
                for part in (sec.cv, sec.lbl_sub):
                    self._tooltip(part, lambda h=hold: h['text'])
                # A click on another account's bar puts it on the bars, as a
                # click on its name does in the blocks: on the release of a
                # press that did not move, as on the strips' names.
                self._bind_click(sec.cv, lambda aid=v['id']: self._switch_account(aid))
                bars[code], holds[code] = sec, hold
            if not v['rows']:
                note = tk.Label(self.ess_row, text='', font=FT_S, fg=DIM, bg=BG,
                                cursor='hand2', padx=0, pady=0)
                self._bind_drag(note)
                hold = {'text': ''}
                self._tooltip(note, lambda h=hold: h['text'])
                self._bind_click(note, lambda aid=v['id']: self._switch_account(aid))
                holds['note'] = hold
            self._strip_others[v['id']] = {'rule': rule, 'bars': bars, 'note': note,
                                           'holds': holds}

    def _refresh_strip_others(self):
        """The other accounts in the bars' strip, after a thin rule each, as
        the strip of rings has them: the user asked for the bars to show the
        accounts chosen, as the rings do (2.13). Whose bar and which limit
        are on hover; a click puts that account on the bars. The strip is
        laid out again only when the shape changes."""
        if self._update_strip_others() and self.ess_row.winfo_manager():
            # The line holds more bars, or fewer: laid out, floored and given
            # its width for that many, as a change of the bars chosen is. At
            # the strip's own height: the error panel, packed under it and
            # kept out of sight, came into view (second review of 2.13).
            self._enter_ess_collapsed()
            self._update_minsize(keep_height=True)
            self._restore_ess_width(keep_height=True)
            if self._countdown_job:
                # Counted again in the form this many bars take, as a change
                # of the bars chosen does (_apply_bar_selection); none is
                # started where none ran (an error).
                self._set_pulse(False)
                self._apply_dot_phase('off')
                self._retick_countdown()

    def _update_strip_others(self):
        """Write the other accounts' numbers into their bars in the strip,
        built again first when the shape changed. Returns whether it did."""
        view = self._others_view()
        shape = tuple((v['id'], tuple(r[0] for r in v['rows'])) for v in view)
        changed = shape != self._strip_others_shape
        if changed:
            self._build_strip_others(view)
            self._strip_others_shape = shape
        dynamic = bool(self.cfg.get('bar_dynamic', False))
        for v in view:
            made = self._strip_others[v['id']]
            for code, label, pct, resets_at in v['rows']:
                sec = made['bars'][code]
                sec.lbl.config(text=label)
                sec.set_colors(*self._bar_ft(code))
                sec.set_dynamic(dynamic)
                if code == 'weekly':
                    sec.set_split(self.cfg.get('weekly_split', 0))
                # Side by side, every bar of the strip takes the short form.
                sec.set_reset_level(RESET_COMPACT)
                sec.update(pct, resets_at)
                full = format_reset(resets_at, RESET_FULL, parts=(True, True)) or ''
                said = f'{label}: {int(pct)}%' if pct is not None else label
                made['holds'][code]['text'] = '\n'.join(
                    x for x in (v['title'], said, full, v['note']) if x)
            if made['note'] is not None:
                mark = '!' if v['error'] else '…'
                made['note'].config(text=f"{v['title']} {mark}",
                                    fg=RED if v['error']
                                    else DOT_GREEN if v.get('reading') else DIM)
                made['holds']['note']['text'] = '\n'.join(
                    x for x in (v['title'], v['note'] if v['error'] else '') if x)
        return changed

    # ── The ring layout ─────────────────────────────

    RING_D = 52
    RING_W = 5

    def _ring_kind(self, acc, group):
        """Whose icon goes inside a ring: the service's own models, or, on
        an Antigravity account, the family its group of models names."""
        if account_provider(acc) != PROVIDER_AGY:
            return 'claude'
        low = (group or '').lower()
        if 'gemini' in low:
            return 'gemini'
        if 'claude' in low or 'gpt' in low:
            return 'third'
        return 'other'

    def _rings_view(self):
        """What the ring layout should say now: per account, the one on show
        first, a ring for every limit it has a number for, or a note."""
        on_show = active_account(self.cfg)
        opened = self._rings_opened()
        view = []
        for acc in self._display_accounts():
            mine = acc is on_show
            # The account on show after an error: its numbers are no longer
            # vouched for (the bars say "error" under them), so no rings.
            state = ({'data': None if self._last_error else self._last_data} if mine
                     else self._others.get(acc['id']) or {})
            d, error, cells = state.get('data'), state.get('error') or '', []
            who = self._account_label(acc, 40)
            if d:
                labels = self._labels_of(acc, d)
                agy = account_provider(acc) == PROVIDER_AGY
                fh, sd = d.get('five_hour') or {}, d.get('seven_day') or {}
                sp, sr, model = scoped_model(d)
                seen = self._agy_seen_of(d) if agy else {}
                slots = seen.get('slots') or {}
                first, second = slots.get('first') or {}, slots.get('second') or {}
                third = seen.get('third') or (None, None)
                limits = (
                    ('session', fh.get('utilization'), fh.get('resets_at'),
                     first.get('name'), first.get('hours') if agy else 5),
                    ('weekly', sd.get('utilization'), sd.get('resets_at'),
                     second.get('name'), second.get('hours') if agy else 168),
                    # Claude's own third limit is a week like the second: it
                    # is told apart by the model it is of, not by its length.
                    ('sonnet', sp, sr, third[0] if agy else model,
                     third[1] if agy else None))
                # The limits chosen for this account ("Bars to show"), and
                # never none when it has a number at all, as in the blocks.
                # Opened by the expand dot, every limit, as the bars' strip
                # opens to every bar.
                sel = (('session', 'weekly', 'sonnet') if self._rings_expanded
                       else self._bar_ids_of(acc))
                have = [x for x in limits if x[1] is not None]
                for code, pct, resets_at, group, hours in (
                        [x for x in have if x[0] in sel] or have[:1]):
                    short = self._window_text(hours) if hours else (group or '')
                    when = (format_reset(resets_at, RESET_NO_PREFIX, parts=(True, False))
                            or ('' if pct else t('not_used')))
                    full = format_reset(resets_at, RESET_FULL, parts=(True, True)) or ''
                    tip = '\n'.join(x for x in (who, f'{labels[code]}: {int(pct)}%', full,
                                                 self._soft_note if mine else '') if x)
                    sub = ' \u00b7 '.join(x for x in (short, when) if x)
                    left = (format_reset(resets_at, RESET_NO_PREFIX, parts=(False, True))
                            if opened else None)
                    if left and left != t('soon'):
                        # The strip opened shows every detail: the time left
                        # too, under the reset (the user, 14/12). Past the
                        # reset the line above already says 'soon'.
                        sub += '\n' + t('reset_in').format(left)
                    cells.append((code, self._ring_kind(acc, group), float(pct),
                                  sub, tip))
            reading_now = (acc['id'] in self._others_reading if not mine
                           else getattr(self, '_refreshing', False))
            if not d and not error and not (mine and self._last_error):
                # Not read yet: the rings it will have, empty, with its
                # service's logo and no number; its green dot breathes on
                # them while it is read. Its name and a mark in their place
                # looked broken at start (the user, 14/12).
                kind = 'gemini' if account_provider(acc) == PROVIDER_AGY else 'claude'
                tip = '\n'.join(x for x in (who, t('reading_note') if reading_now else '')
                                if x)
                for code in self._bar_ids_of(acc):
                    cells.append((code, kind, None, '', tip))
            if cells:
                note = ''
            elif error:
                note = error
            elif mine and self._last_error:
                # Why is in the panel under the rings; the strip has no panel.
                note = self._last_error if self._ring_strip() else ''
                error = note
            elif reading_now:
                # Read, but nothing to draw, and read again now: said, in
                # the dot's green (the user, 14/12).
                note = t('reading_note')
            else:
                note = '\u2026'
            view.append({'id': acc['id'], 'cells': cells, 'note': note,
                         'reading': not cells and not error and reading_now,
                         'bad': bool(error) and not cells,
                         'who': self._title_text() if mine else self._account_label(acc)})
        return view

    def _refresh_rings(self, fit=True):
        """Draw the ring layout: a row per account, a ring per limit around
        the icon of its models, the percentage under it, then the window and
        the reset. Whose row and which limit are on hover. As the blocks are
        (_refresh_others): built again only when the shape of what there is
        to show changes."""
        view = self._rings_view()
        strip = self._ring_strip()
        on_show_id = self.cfg.get('active_account')
        # The account on show counts: its row, when first, is named on the
        # line of controls and has no name of its own (first review of 14/12).
        shape = (strip, on_show_id) + tuple(
            (v['id'], tuple(c[0] for c in v['cells']), bool(v['note'])) for v in view)
        body = self.rings_body
        before = self.rings_frame.winfo_reqheight()
        # The width the rows ask for too, out of the strip: an account's
        # first numbers widen its empty rings' cells without making them
        # taller, and the window kept a width that cut them (fifth review
        # of 14/12).
        before_w = self._rings_needed_w() if (fit and not strip) else None
        if shape != self._rings_shape:
            for child in body.winfo_children():
                child.destroy()
            self._rings_rows = {}
            if strip:
                self._build_ring_strip(view)
            else:
                for n, v in enumerate(view):
                    # The account on show, when it is first, is named on the
                    # line of controls; any other first row has no rule above.
                    self._build_ring_row(v, first=(n == 0 and v['id'] == on_show_id),
                                         rule=n > 0)
            self._rings_shape = shape
        opened = self._rings_opened()
        size = self.dp(self.RING_STRIP_D if strip
                       else self.RING_OPEN_D if opened else self.RING_D)
        width = self.dp(self.RING_STRIP_W if strip
                        else self.RING_OPEN_W if opened else self.RING_W)
        dot_r, dot_gap = (self.RING_DOT_STRIP if strip
                          else self.RING_DOT_OPEN if opened else self.RING_DOT)
        dot_r, dot_gap = dot_r * self.dpi_scale, dot_gap * self.dpi_scale
        notes = []
        # The line of controls names the account on show, wherever its row is.
        self.rings_title.config(text=self._title_text())
        for n, v in enumerate(view):
            made = self._rings_rows[v['id']]
            if made['head'] is not None:
                made['head'].config(text=v['who'], cursor=(
                    'hand2' if self._can_switch_to(v['id']) else 'arrow'))
            for code, kind, pct, sub, tip in v['cells']:
                pic, number, line, hold = made['cells'][code]
                # The colour of that bar, or the palette when the bars use it,
                # as on the bars: the rings always used the palette (2.13).
                fill = self._bar_ft(code)[0]
                if self.cfg.get('bar_dynamic', False) and pct is not None:
                    fill = dynamic_fill(pct)
                # Lighter than a bar's in the dark theme (ring_track).
                track = ring_track(fill)
                # What the ring is drawn from, kept for its green dot
                # (_draw_sync_dots), which it keeps through a new reading.
                pic._ring_args = (size, width, pct, fill, track, BG, kind, DIM,
                                  dot_r, dot_gap)
                # The ring without its dot: the piece laid over it shows the
                # whole dot (_place_ring_dot), the ring's picture stays put.
                img = _ring_image(*pic._ring_args)
                pic.config(image=img)
                pic._img = img          # Tk keeps no reference of its own
                self._place_ring_dot(pic)
                # An empty ring, not read yet: no number (_rings_view).
                number.config(text='' if pct is None else f'{int(pct)}%')
                if line is not None:
                    line.config(text=sub)
                hold['text'] = tip
            if made['note'] is None:
                continue
            if strip:
                # No room to say why: who, and a mark; why is on hover.
                mark = '!' if v['bad'] else '\u2026'
                made['note'].config(text=f"{v['who']} {mark}", fg=(
                    RED if v['bad'] else DOT_GREEN if v['reading'] else DIM))
                made['note_hold']['text'] = '\n'.join(
                    x for x in (v['who'], v['note'] if v['bad'] else '') if x)
            else:
                notes.append((made['note'], v))
        if notes:
            # Wrapped at the rings' own width, measured without them: at the
            # window's, a long note asked for the width it had been wrapped
            # to, and the window kept any width it had (second review of 2.13).
            wrap = max(120, self._rings_needed_w() - 2 * PAD)
            for note, v in notes:
                note.config(text=v['note'], wraplength=wrap,
                            fg=RED if v['bad'] else DOT_GREEN if v['reading'] else DIM)
        if fit:
            self.root.update_idletasks()
            if strip:
                self._fit_ring_strip()
            elif (self.rings_frame.winfo_reqheight() != before
                    or self._rings_needed_w() != before_w):
                self._update_minsize(keep_height=True)
                self._fit_panel_height()

    def _rings_needed_w(self):
        """The width the ring rows ask for, from what has a width of its own:
        the line of controls, the names, three equal columns of rings. Not
        the notes nor the error panel, which wrap to it (second review of
        2.13: measured with them, a long note kept whatever width the window
        had, and the panel was cut at a narrower one)."""
        self.root.update_idletasks()
        w = 0
        if self.rings_head.winfo_manager():
            w = self.rings_head.winfo_reqwidth() + PAD + 2
        cell = 0
        for made in self._rings_rows.values():
            if made['head'] is not None:
                w = max(w, made['head'].winfo_reqwidth() + 2 * PAD)
            for pic, _number, _line, _hold in made['cells'].values():
                cell = max(cell, pic.master.winfo_reqwidth())
        return max(MIN_W, w, 3 * cell + 2 * PAD)

    RING_STRIP_D = 26
    RING_STRIP_W = 3
    # The strip opened: smaller than the ring layout's own, the user found
    # them too big there (14/12); the strip's are 26.
    RING_OPEN_D = 36
    RING_OPEN_W = 4
    # The green dot of each form's rings (_ring_dot_at): its radius and the
    # gap it leaves to the ring, at 96 DPI. A size of its own for each, not a
    # share of the ring: a little larger on the strip's small rings, and on
    # the ring layout's large ones smaller than the share was, which the
    # user found too big (14/12).
    RING_DOT_STRIP = (2.4, 1.6)
    RING_DOT_OPEN = (2.7, 2.0)
    RING_DOT = (3.0, 2.4)

    def _rings_opened(self):
        """Whether the widget is the strip of rings opened by the expand dot."""
        return self._rings and self._rings_strip and self._rings_expanded

    def _ring_strip(self):
        """Whether the widget is the ring layout's one line of rings: its
        strip, and not opened by the expand dot."""
        return self._rings and self._rings_strip and not self._rings_expanded

    def _ring_clicked(self, acc_id):
        """A click on a ring does what a click on a bar does: on the account
        on show in error, what the error panel's button does (renew the key,
        open Accounts). The rings had nothing to click (2.13)."""
        if (acc_id == self.cfg.get('active_account') and self._last_error
                and self._err_action is not None):
            self._hide_tooltips()
            self._err_action()

    def _ring_mark_clicked(self, acc_id):
        """The strip's mark of an account that could not be read: its error's
        action on the account on show, that account on show for another, so
        that what is wrong can be read and acted on. The strip has no panel."""
        if acc_id == self.cfg.get('active_account'):
            self._ring_clicked(acc_id)
        else:
            self._hide_tooltips()
            self._switch_account(acc_id)

    def _build_ring_strip(self, view):
        """The ring layout in essential mode: every account on one line, a
        small ring per limit with its percentage beside it, a rule between
        accounts, and the menu at the end. Low enough for the taskbar, which
        is what essential mode is for. Whose ring and which limit are on
        hover, as nothing else on the line says it."""
        row = tk.Frame(self.rings_body, bg=BG)
        # Room on the left for the expand dot, which stands in that corner
        # as on the bars' strip (2.13).
        row.pack(fill='x', padx=(self.dp(self.STRIP_DOT_ROOM), 0), pady=self.dp(3))
        self._bind_drag(row)
        for n, v in enumerate(view):
            if n:
                tk.Frame(row, bg=BAR_BG, width=1).pack(side='left', fill='y',
                                                       padx=(1, 8), pady=3)
            cells = {}
            for code in (c[0] for c in v['cells']):
                cell = tk.Frame(row, bg=BG)
                cell.pack(side='left', padx=(0, 8))
                pic = tk.Label(cell, bg=BG, bd=0, padx=0, pady=0)
                pic.pack(side='left')
                pic._dot_over = self._ring_dot_label()
                # As wide as what it says: the line is refitted when a number
                # gains or loses a digit (_fit_ring_strip), which is rare, and
                # a column for "100%" under every "7%" cost a fifth of the line.
                number = tk.Label(cell, text='', font=FT_B, fg=FG, bg=BG, padx=0, pady=0)
                number.pack(side='left', padx=(3, 0))
                hold = {'text': ''}
                for part in (cell, pic, number):
                    self._bind_drag(part)
                # One tip for the whole ring, shown at once: the picture and
                # the number are inside it (_tooltip).
                hide = self._tooltip(cell, lambda h=hold: h['text'])
                for part in (cell, pic, number):
                    part.bind('<Button-1>', lambda e, aid=v['id'], h=hide: (
                        h(), self._ring_clicked(aid)), add='+')
                cells[code] = (pic, number, None, hold)
            note, note_hold = None, {'text': ''}
            if v['note']:
                note = tk.Label(row, text='', font=FT_S, fg=DIM, bg=BG, padx=0, pady=0,
                                cursor='hand2')
                note.pack(side='left', padx=(0, 6))
                self._bind_drag(note)
                self._tooltip(note, lambda h=note_hold: h['text'])
                # On a click, not on the press: the mark is also a handle to
                # drag the widget by (review of 2.13).
                self._bind_click(note, lambda aid=v['id']: self._ring_mark_clicked(aid))
            self._rings_rows[v['id']] = {'cells': cells, 'note': note, 'head': None,
                                         'note_hold': note_hold}
        # The menu: one button as high as the rings, as narrow as the pill it
        # was, its three lines as they were and centred, clear of the mode dot
        # in the corner. The user found the sign too small and too close to
        # that dot (2.13); the refresh put under it made it small again, and
        # went (13/12). Made wider and its lines bolder too, it was "huge"
        # (14/12): only its height changes.
        cv = tk.Canvas(row, width=self.dp(22), height=self.dp(30), bg=BG,
                       highlightthickness=0, bd=0, cursor='hand2')
        cv.pack(side='left', padx=(0, self.dp(self.STRIP_DOT_ROOM)))
        cv._hover = False
        cv.bind('<Button-1>', self._show_menu)
        cv.bind('<Enter>', lambda e: (setattr(cv, '_hover', True), self._draw_strip_menu()))
        cv.bind('<Leave>', lambda e: (setattr(cv, '_hover', False), self._draw_strip_menu()))
        self._strip_menu = cv
        self._draw_strip_menu()

    # What the strip of rings leaves at each end for the dot in that corner.
    STRIP_DOT_ROOM = 20

    def _ring_dot_label(self):
        """The label that shows a ring's green dot whole, laid over the
        room past the ring's picture (_place_ring_dot). In the rings' body,
        which holds every row: in the ring's own frame it was cut at the
        frame's edge."""
        lbl = tk.Label(self.rings_body, bg=BG, bd=0, padx=0, pady=0,
                       highlightthickness=0)
        self._bind_drag(lbl)
        return lbl

    def _place_ring_dot(self, pic):
        """Show the ring's green dot whole, or take it away: the piece of
        the picture round it, laid over the ring's label and the room past
        it. Nothing else moves."""
        over = getattr(pic, '_dot_over', None)
        args = getattr(pic, '_ring_args', None)
        if over is None or not over.winfo_exists():
            return
        q = getattr(pic, '_dot_q', None)
        if q is None or args is None:
            if getattr(over, '_at', None) is not None:
                over.place_forget()
                over._at = None
            return
        img, x, y = _ring_dot_piece(*args, dot=q)
        over.config(image=img)
        over._img = img             # Tk keeps no reference of its own
        # Placed and raised once, not at every breath: each was a child
        # window of Windows moved and raised twenty times a second for
        # every ring, and the widget stalled for up to a second (14/12).
        if getattr(over, '_at', None) != (x, y):
            over.place(in_=pic, x=x, y=y, anchor='nw')
            over.lift()
            over._at = (x, y)

    def _draw_strip_menu(self):
        """The strip of rings' menu button: a rounded tile, anti-aliased, with
        three lines, as the bars' strip's pill."""
        cv = getattr(self, '_strip_menu', None)
        if cv is None or not cv.winfo_exists():
            return
        w, h = int(cv.cget('width')), int(cv.cget('height'))
        cv.delete('all')
        tile = _render_pill_image(w, h, HOVER_BG if cv._hover else BAR_BG,
                                  radius=self.dp(7))
        cv._tile = tile                 # Tk keeps no reference of its own
        cv.create_image(0, 0, image=tile, anchor='nw')
        cx, cy = w / 2, h / 2
        half, gap, pen = self.dp(5), self.dp(3), max(1, self.dp(1))
        for dy in (-gap, 0, gap):
            cv.create_line(cx - half, cy + dy, cx + half, cy + dy, fill=FG, width=pen)

    def _show_refreshing(self, on):
        """Every refresh button blue while a reading is on its way: the title
        bar's and the ring layout's line. The account on show's rings
        breathe for it (_reading_phase); its bars say '\u2022\u2022\u2022'."""
        aid = self.cfg.get('active_account')
        was = getattr(self, '_main_reading_id', None)
        if on and aid and was != aid:
            # A reading for another account than the one before: that one's
            # answer is dropped (_set_active_account), its dot stops (first
            # review of 14/12: it breathed on for minutes, and the new one's
            # reading had none).
            if was:
                self._reading_ended(was)
            self._reading_began(aid)
            self._main_reading_id = aid
        elif not on:
            if was:
                self._reading_ended(was)
            self._main_reading_id = None
        self._refreshing = on
        self.btn_r.config(fg=BLUE if on else DIM)
        self.rings_refresh.config(fg=BLUE if on else DIM)
        if getattr(self, 'strip_refresh', None) is not None:
            self.strip_refresh.config(fg=BLUE if on else DIM)
        if self._rings and getattr(self, '_last_data', None) is None:
            # The rings of an account with nothing yet say it is syncing,
            # or no longer (_rings_view).
            self._refresh_others()

    def _put_size(self, w, h):
        """The window to this size from its bottom-right corner, where the
        widget stands still, and no further up or left than the edges of its
        monitor. Applied at once (see _update_minsize)."""
        x, y = self.root.winfo_x(), self.root.winfo_y()
        cw, ch = self.root.winfo_width(), self.root.winfo_height()
        if (cw, ch) == (w, h):
            return
        left, top = x + cw - w, y + ch - h
        area = self._widget_monitor_area()
        if left < area[0] <= x:
            left = area[0]
        if top < area[1] <= y:
            top = area[1]
        self.root.geometry(f'{w}x{h}+{left}+{top}')
        self.root.update_idletasks()

    def _fit_ring_strip(self):
        """The strip of rings is as wide and as high as its line: there is
        nothing in it to stretch. The error panel, packed under it, stays out
        of sight, as it does under the bars' strip."""
        self.root.update_idletasks()
        w, h = self.rings_frame.winfo_reqwidth(), self.rings_frame.winfo_reqheight()
        self.root.minsize(w, 0)
        self._put_size(w, h)

    def _size_rings(self):
        """The window to what the ring layout asks for in the form it is in."""
        self.root.update_idletasks()
        if self._ring_strip():
            self._fit_ring_strip()
            return
        self.root.minsize(1, 0)
        needed = self._rings_needed_w()
        if self.err_frame.winfo_manager():
            # The error panel wrapped to the rings' width before the height
            # is measured: wrapped after, its last line and its button were
            # cut (third review of 2.13).
            self.lbl_err.config(wraplength=max(120, needed - 2 * PAD))
            self.root.update_idletasks()
        self._put_size(needed, self.root.winfo_reqheight())
        self._update_minsize(keep_height=True)

    def _build_ring_row(self, v, first, rule=True):
        """One account's row of the ring layout: its name, then three equal
        columns, so the rings of every account stand in line whatever their
        number. `first`: the account on show at the top, named on the line of
        controls above it (rings_title). Every other row has its name, under
        a rule unless it is the top one (`rule`), and a click on another
        account's name puts that account on show, as in the blocks under the
        bars."""
        head = None
        if not first:
            if rule:
                tk.Frame(self.rings_body, bg=BAR_BG, height=1).pack(fill='x', padx=PAD,
                                                                     pady=(8, 0))
            mine = v['id'] == self.cfg.get('active_account')
            head = tk.Label(self.rings_body, text='', font=FT_B, fg=FG, bg=BG,
                            anchor='w', cursor='arrow' if mine else 'hand2', pady=0)
            head.pack(fill='x', padx=PAD, pady=(4, 0))
            if not mine:
                head.bind('<Button-1>', lambda e, aid=v['id']: self._switch_shown(aid))
                # The ring layout has no bars to put it on (second review of
                # 2.13). None on an account that cannot be put on show.
                self._tooltip(head, lambda aid=v['id']: (
                    '' if not self._can_switch_to(aid)
                    else t('others_switch_tip_rings') if self.cfg.get('active_first', True)
                    else t('others_switch_tip_active')), delay=700)
        row = tk.Frame(self.rings_body, bg=BG)
        row.pack(fill='x', padx=PAD, pady=(6, 0))
        self._bind_drag(row)
        for n in range(3):
            row.columnconfigure(n, weight=1, uniform='ring')
        cells = {}
        for n, code in enumerate(c[0] for c in v['cells']):
            cell = tk.Frame(row, bg=BG)
            cell.grid(row=0, column=n, sticky='n')
            pic = tk.Label(cell, bg=BG, bd=0, padx=0, pady=0)
            pic.pack()
            pic._dot_over = self._ring_dot_label()
            number = tk.Label(cell, text='', font=FT_B, fg=FG, bg=BG, pady=0)
            number.pack(pady=(3, 0))
            line = tk.Label(cell, text='', font=FT_S, fg=DIM, bg=BG, pady=0)
            line.pack()
            hold = {'text': ''}
            for part in (cell, pic, number, line):
                # The drag first: the tooltip adds its own to it.
                self._bind_drag(part)
            # One tip for the whole ring, shown at once (_build_ring_strip).
            hide = self._tooltip(cell, lambda h=hold: h['text'])
            for part in (cell, pic, number, line):
                part.bind('<Button-1>', lambda e, aid=v['id'], h=hide: (
                    h(), self._ring_clicked(aid)), add='+')
            cells[code] = (pic, number, line, hold)
        note = None
        if v['note']:
            note = tk.Label(row, text='', font=FT_S, fg=DIM, bg=BG, anchor='w',
                            justify='left')
            note.grid(row=1, column=0, columnspan=3, sticky='w', pady=(0, self.dp(8)))
            self._bind_drag(note)
        self._rings_rows[v['id']] = {'cells': cells, 'note': note, 'head': head,
                                     'note_hold': None}

    def _build_other(self, v, parent=None, rule=True):
        """One account's block: a rule, its name, and a bar for each limit
        (a Section, as on the account on show), or the line that says why
        there is none. In `parent`: under the bars, or over them when the
        order puts it first (2.13), where the top one has no rule."""
        block = tk.Frame(parent or self.others_frame, bg=BG)
        block.pack(fill='x', pady=(8 if rule else 4, 0))
        if rule:
            tk.Frame(block, bg=BAR_BG, height=1).pack(fill='x', padx=PAD, pady=(0, 4))
        head = tk.Label(block, text='', font=FT_B, fg=FG, bg=BG, anchor='w',
                        cursor='hand2')
        head.pack(fill='x', padx=PAD)
        head.bind('<Button-1>', lambda e, aid=v['id']: self._switch_shown(aid))
        self._tooltip(head, lambda aid=v['id']: (
            t('others_switch_tip') if self._can_switch_to(aid) else ''), delay=700)
        rows = {}
        for code in (r[0] for r in v['rows']):
            # A Section packs itself, with the margins of the bars above.
            sec = Section(block, '', *self._bar_ft(code))
            sec.cv.config(width=1)      # its width is the window's (fill='x')
            rows[code] = sec
        note = None
        if v['note']:
            note = tk.Label(block, text='', font=FT_S, fg=DIM, bg=BG, anchor='w',
                            justify='left')
            note.pack(fill='x', padx=PAD)
        self._others_rows[v['id']] = {'head': head, 'rows': rows, 'note': note}

    def _other_sections(self):
        """The bars of the accounts that are not on show, in their blocks."""
        return [sec for made in self._others_rows.values()
                for sec in made['rows'].values()]

    def _every_section(self):
        """Every bar there is: the account on show's, both sets, and the
        other accounts', in their blocks and in the strip."""
        return self._all_sections() + self._other_sections() + self._strip_other_sections()

    def _update_ess_bars(self, d):
        """Push fetched usage onto the essential-row bars with the right
        reset-label form for the current bar count."""
        if not d:
            return
        fh = d.get('five_hour')
        sd = d.get('seven_day')
        sp, sr, _ = scoped_model(d)
        self.ess_bars['session'].update(fh['utilization'] if fh else None,
                                        fh.get('resets_at') if fh else None)
        self.ess_bars['weekly'].update(sd['utilization'] if sd else None,
                                        sd.get('resets_at') if sd else None)
        self.ess_bars['sonnet'].update(sp, sr)
        # After the data, not before: the form is chosen by measuring the text,
        # and on the first fetch there was none to measure.
        self._sync_ess_reset_mode()

    def _enter_ess_collapsed(self):
        """Lay out the selected bars side-by-side for collapsed essential mode.

        The stacked originals (s_session + extra_frame) are hidden and the
        ess_row strip is shown instead, each selected bar sharing the width
        left of the hamburger equally (halved for 2, thirded for 3). Drives the
        per-bar refresh dot via the normal countdown tick; the parenthetical
        countdown is off here.
        """
        bars = self._essential_bar_ids()
        self.s_session.frame.pack_forget()
        self.extra_frame.pack_forget()
        self._forget_blocks()
        self.rings_frame.pack_forget()
        self.bottom_pad.pack_forget()
        self.ess_menu.pack_forget()
        for sec in self.ess_bars.values():
            sec.frame.pack_forget()
        # The other accounts after the ones on show (2.13), made or brought
        # up to date first: their bars share the line with these.
        self._update_strip_others()
        self.ess_active_rule.pack_forget()
        for made in self._strip_others.values():
            for w_ in [made['rule'], made['note']] + [
                    s.frame for s in made['bars'].values()]:
                if w_ is not None:
                    w_.pack_forget()
        n = len(self._strip_sections())
        top_pad = 3  # same top spacing for single- and multi-bar (was cramped at 1)
        # Reserve the hamburger on the right first so the bars fill the
        # remaining width on the left (and the reset text clears the
        # bottom-right controls).
        self.ess_menu.pack(side='right', anchor='n', padx=(3, PAD),
                           pady=(top_pad, 0))
        self._draw_ess_menu(ESS_MENU_W)
        placed = [0, 0]                 # bars placed, accounts placed

        def place_bar(sec):
            i = placed[0]
            sec.set_compact(True)
            left = PAD if i == 0 and placed[1] == 0 else 3
            right = 3 if i == n - 1 else 0  # small gap before the hamburger
            sec.frame.pack(side='left', expand=True, fill='both',
                           padx=(left, right), pady=(top_pad, 0))
            placed[0] += 1

        # Every account in the order drawn (_display_accounts): the one on
        # show first unless the user chose otherwise (2.13), each after a thin
        # rule but the first, as in the strip of rings.
        on_show = self.cfg.get('active_account')
        order = self._display_accounts()
        if not any(a['id'] == on_show for a in order):
            order = [{'id': on_show}] + order      # no account yet: its empty bars
        for acc in order:
            if acc['id'] == on_show:
                rule, secs, note = self.ess_active_rule, [self.ess_bars[b] for b in bars], None
            else:
                made = self._strip_others.get(acc['id'])
                if made is None:
                    continue
                rule, secs, note = made['rule'], list(made['bars'].values()), made['note']
            if placed[0] or placed[1]:
                rule.pack(side='left', fill='y', padx=(3, 0), pady=(top_pad + 2, 4))
            for sec in secs:
                place_bar(sec)
            if note is not None:
                note.pack(side='left', anchor='n',
                          padx=(PAD if not (placed[0] or placed[1]) else 3, 0),
                          pady=(top_pad, 0))
            placed[1] += 1
        self.ess_row.pack(fill='x')
        self.bottom_pad.pack(fill='x')
        self._reassert_error_order()
        # Re-render the bars with the reset-label form for this bar count.
        self._update_ess_bars(self._last_data)
        # Whole strip is draggable (Canvas skipped; right-click menu still
        # reaches the bars through the root <Button-3> binding).
        self._bind_drag(self.content)
        self._bind_drag(self.ess_row)
        for b in bars:
            self._bind_drag_section(self.ess_bars[b])

    def _reassert_error_order(self):
        """Keep the error panel below the bars after a content re-pack.

        _error() packs err_frame last; the layout swaps here forget+repack
        bottom_pad, which would otherwise leave a visible error message
        sitting ABOVE the bar. Re-pin it to the bottom when it is showing.
        """
        if self.err_frame.winfo_ismapped():
            self.err_frame.pack_forget()
            self.err_frame.pack(fill='x', pady=(4, 0))

    def _pack_stacked(self, all_bars=False):
        """Lay out bars stacked. Normal mode shows the selected 'bars to show';
        essential-expanded (all_bars=True) shows every bar, since expanding is
        the 'see everything' action. The caller owns drag binding and the
        bottom_pad height."""
        if self._rings:
            self._pack_rings()
            return
        sel = ['session', 'weekly', 'sonnet'] if all_bars else self._essential_bar_ids()
        self._set_pulse(False)
        self._apply_dot_phase('off')
        self.ess_menu.pack_forget()
        self.ess_row.pack_forget()
        self.bottom_pad.pack_forget()
        self._forget_blocks()
        self.rings_frame.pack_forget()
        self.s_session.frame.pack_forget()
        self.extra_frame.pack_forget()
        self.s_weekly.frame.pack_forget()
        self.s_sonnet.frame.pack_forget()
        if 'session' in sel:
            self.s_session.set_compact(False)
            self.s_session.frame.pack(fill='x', padx=PAD, pady=(3, 0))
        show_extra = False
        for code, sec in (('weekly', self.s_weekly), ('sonnet', self.s_sonnet)):
            if code in sel:
                sec.set_compact(False)
                sec.frame.pack(fill='x', padx=PAD, pady=(3, 0))
                show_extra = True
        if show_extra:
            self.extra_frame.pack(fill='x')
        self.bottom_pad.pack(fill='x')
        # Under the bars, above the pad: the caller fits the height.
        self._refresh_others(fit=False)
        self._reassert_error_order()

    def _pack_rings(self):
        """Lay out the ring layout: no title bar, no bars; the slim line of
        controls and a row of rings per account, or, in essential mode, the
        one line of rings and nothing else. The caller fits the size."""
        self._set_pulse(False)
        self._apply_dot_phase('off')
        # What the line says until the countdown says more (_rings_time_idle).
        self.rings_time.config(text=self._rings_time_idle())
        for gone in (self.tb, self.sep, self.ess_menu, self.ess_row, self.bottom_pad,
                     self.others_frame, self.others_above, self.active_head,
                     self.s_session.frame, self.extra_frame,
                     self.rings_frame, self.rings_head):
            gone.pack_forget()
        line = self._ring_strip()
        if not line:
            self.rings_head.pack(fill='x', padx=(PAD, 2), pady=(2, 0),
                                 before=self.rings_body)
        self.rings_frame.pack(fill='x')
        if not line:
            # The dots in the corners clear the rows' lines: no room of their
            # own, unlike the bars' strip opened, which has its controls there.
            self.bottom_pad.config(height=6)
            self.bottom_pad.pack(fill='x')
        self._refresh_others(fit=False)
        self._place_strip_refresh()
        # The error panel under the rings again. Asked of the packer, not of
        # the screen: under the strip the panel is packed and out of sight.
        if self.err_frame.winfo_manager():
            self.err_frame.pack_forget()
            self.err_frame.pack(fill='x', pady=(4, 0))

    def _toggle_rings(self):
        if self._reshaping:
            return
        wlog(f'MODE   toggle rings: {self._rings} -> {not self._rings}')
        self._reshape(self._flip_rings)

    def _flip_rings(self):
        """Switch between the bars and the rings (_reshape). The mode goes
        along: a strip of bars becomes the strip of rings, and back. The
        bars' own strip is left and entered through standard mode, where the
        two layouts share the window."""
        strip = (self._rings_strip if self._rings
                 else self._essential and not self._expanded)
        if not self._rings and self._essential:
            self._flip_essential()
        self._rings = not self._rings
        # Either way the strip of rings comes, or goes, folded.
        self._rings_expanded = False
        self.btn_expand.config(fg=DOT_W_D)
        self.cfg['layout'] = 'rings' if self._rings else 'bars'
        if self._rings:
            self.root.update_idletasks()
            self.cfg['bars_width'] = self.root.winfo_width()
            self._rings_strip = strip
            self.cfg['rings_strip'] = strip
        save_cfg(self.cfg)
        if not self._rings:
            self._bars_width_back()
            # The error panel's own width again: the rings wrap it to theirs.
            self.lbl_err.config(wraplength=DEF_W - 30)
            self.rings_frame.pack_forget()
            self.content.pack_forget()
            self.tb.pack(fill='x')
            self.sep.pack(fill='x')
            self.content.pack(fill='both', expand=True)
        self._pack_stacked()
        self.root.update_idletasks()
        if self._rings:
            self._size_rings()
        else:
            self._update_minsize(keep_height=True)
            self.root.update_idletasks()
            self._resize_bottom_anchored()
            self.root.update_idletasks()
            if strip:
                self._flip_essential()
        # The expand dot belongs to the strips, of bars and of rings.
        self._update_expand_visibility()
        self._save_geometry()

    def _bars_width_back(self):
        """Leaving the ring layout: the width the bars had before it. The
        rings need their three columns and may have widened the window; the
        bars would keep that width, stretched. From the right edge, as every
        change of width is; _update_minsize, which the caller runs next, puts
        the real floor back."""
        was = self.cfg.pop('bars_width', None)
        self.root.update_idletasks()
        cur = self.root.winfo_width()
        if not isinstance(was, int) or was <= 0 or was == cur:
            return
        self.root.minsize(1, 0)
        right = self.root.winfo_x() + cur
        self.root.geometry(f'{was}x{self.root.winfo_height()}+{right - was}'
                           f'+{self.root.winfo_y()}')
        self.root.update_idletasks()

    def _resize_bottom_anchored(self):
        """Fit the height to the content, keeping the bottom edge fixed so the
        widget grows upward (safe when parked on the taskbar)."""
        self.root.update_idletasks()
        w = self.root.winfo_width()
        bottom = self.root.winfo_y() + self.root.winfo_height()
        new_h = self.root.winfo_reqheight()
        self.root.geometry(f'{w}x{new_h}+{self.root.winfo_x()}+{bottom - new_h}')

    def _update_expand_visibility(self):
        """The expand dot applies only to essential mode, and to the ring
        layout's strip: standard mode always shows the selected bars or
        rings, so there is nothing to expand there."""
        if self._essential or (self._rings and self._rings_strip):
            self.btn_expand.place(x=6, rely=1.0, y=-4, anchor='sw')
        else:
            self.btn_expand.place_forget()
        self._place_strip_refresh()

    def _place_strip_refresh(self):
        """The strip of rings' refresh over the mode dot, in the strip
        only: opened, the line of controls has its own."""
        btn = getattr(self, 'strip_refresh', None)
        if btn is None:
            return
        if self._ring_strip():
            btn.place(in_=self.btn_resize, relx=0.5, rely=0.0, anchor='s')
            btn.lift()
        else:
            btn.place_forget()

    def _bind_drag(self, w):
        # Drag handlers only. The menu binding lives on root (_build) so
        # right-click opens it no matter where in the widget the user clicks
        # - including over the Canvas bar, where per-widget Button-3 bindings
        # previously didn't fire because Canvas is skipped in the drag bind.
        w.bind('<Button-1>', self._drag_start)
        w.bind('<B1-Motion>', self._drag_move)
        w.bind('<ButtonRelease-1>', self._save_geometry_user)

    def _unbind_drag(self, w):
        w.unbind('<Button-1>')
        w.unbind('<B1-Motion>')
        w.unbind('<ButtonRelease-1>')

    @staticmethod
    def _bind_click(w, fn):
        """Run `fn` on a click of `w`: the release of a press the pointer
        did not move from. For a control that is also a handle to drag the
        widget by: acting on the press switched the account under a drag
        that had only begun (review of 2.13)."""
        def press(e):
            w._pressed_at = (e.x_root, e.y_root)

        def release(e):
            at, w._pressed_at = getattr(w, '_pressed_at', None), None
            if at and abs(e.x_root - at[0]) <= 3 and abs(e.y_root - at[1]) <= 3:
                fn()
        w.bind('<Button-1>', press, add='+')
        w.bind('<ButtonRelease-1>', release, add='+')

    def _update_minsize(self, keep_height=False):
        """Single minimum width for both modes, tuned to essential-mode content.

        Both essential and normal mode use the same floor (whichever is wider
        between the essential content and the normal title bar). This keeps
        the essential-mode controls (close / refresh / time on the right)
        from clipping when the user switches modes, and the standard-mode
        title bar from clipping either.
        """
        self.root.update_idletasks()
        if self._ring_strip():
            self._fit_ring_strip()
            return
        if self._rings:
            # Three rings abreast, each with its line of text: what the rows
            # ask for, and never less than standard mode's own floor. And
            # never more: the ring layout is not resized (2.13), and a width
            # a test build let the user drag wider stayed for good.
            needed = self._rings_needed_w()
            self.root.minsize(needed, 0)
            cur_w = self.root.winfo_width()
            # Not narrower while the error panel shows: the account in error
            # has no rings, and the window went in and out at every passing
            # error. The panel wraps to the width there is (second review).
            panel = bool(self.err_frame.winfo_manager())
            self.lbl_err.config(wraplength=max(120, (cur_w if panel and cur_w > needed
                                                     else needed) - 2 * PAD))
            if cur_w > 1 and (cur_w < needed or (cur_w > needed and not panel)):
                x = self.root.winfo_x()
                left = x + cur_w - needed
                edge = self._widget_monitor_area()[0]
                if left < edge <= x:
                    left = edge
                # From the bottom edge too, when the height goes with it: the
                # rows grow this layout upward (_fit_panel_height), and a
                # height written from the top here moved the widget down by
                # whatever had arrived since the last fit.
                y, cur_h = self.root.winfo_y(), self.root.winfo_height()
                h = cur_h if keep_height else self.root.winfo_reqheight()
                top = y + cur_h - h
                if top < y:
                    top = max(top, min(y, self._widget_monitor_area()[1]))
                self.root.geometry(f'{needed}x{h}+{left}+{top}')
                self.root.update_idletasks()
            return
        # Measured on the narrow form over the bars actually on screen, not on
        # whatever the label happens to be showing: the floor is how small the
        # user may drag the window, and below the full label the widget
        # switches forms rather than clipping (see _sync_ess_reset_mode).
        # Falls back to the rendered width before the first fetch, when there
        # is no reset time to measure yet.
        collapsed = self._essential and not self._expanded
        # In the strip, every bar of it: the other accounts' too (2.13).
        shown = self._strip_sections() if collapsed else [self.s_session]
        text_w = self._reset_width(shown, RESET_NO_PREFIX)
        tb_w = self.tb.winfo_reqwidth() + 8
        # The essential strip is allowed below the standard-mode floor: it has
        # no title bar to fit, and going small is the whole point of it. On the
        # way back to standard mode the block below widens the window again.
        # _strip_reserved is the same measure the label form is chosen with, so
        # the two cannot disagree about how much room the text really has.
        needed = max(MIN_W_ESS if collapsed else MIN_W,
                     text_w + self._strip_reserved(), tb_w)
        # Collapsed essential mode with multiple side-by-side bars needs more
        # width: current min already fits 2 bars (each halved); 3 bars need
        # +50% (one extra third) to stay readable.
        if self._essential and not self._expanded:
            n = len(shown)
            if n > 1:
                # Each bar must fit its own compact reset text, plus the
                # reserved hamburger column on the right. Multi-bar always
                # shows the dot (see _countdown_mode), so the bar itself must
                # also fit '13% 19:11' and the dot without overlap; the sync
                # time adds width when shown.
                bar_text_w = self._reset_floor_width(shown, RESET_COMPACT)
                # What the bar itself draws, measured. This used to be a pair
                # of constants (104 with the sync time, 92 without) that ran
                # wider than the real content, and since it is multiplied by
                # the bar count it decided the floor on its own: hiding the
                # reset text under the bars bought nothing at two or three
                # bars until this followed the content like everything else.
                inside = self._bar_content_w()
                # Each label carries its own inset on both sides, and the bars
                # are separated by a small gap.
                per_bar = max(bar_text_w + 2 * SUB_LABEL_PADX + 3, inside)
                # The strip reserves the hamburger column AND, on the row
                # below, the placed control block: whichever is wider decides,
                # and the block is measured so it follows the display scaling
                # while ESS_MENU_W does not.
                side = max(self._ess_row_reserve(n), self._strip_reserved())
                needed = max(needed, n * per_bar + side)
                if n >= 3:
                    needed = max(needed, int(round(MIN_W * 1.5)))
            else:
                # The hamburger takes the same reserved column here, and the
                # bar shrinks to make room for it, so the text needs that
                # width back. The bar interior has to be reserved as well, or
                # the shorter reset label would let the window shrink until the
                # percentage and countdown drawn inside the bar are the ones
                # that clip.
                needed = max(needed, text_w + self._single_label_reserve(),
                             self._bar_content_w() + self._ess_row_reserve(1))
        self.root.minsize(needed, 0)
        # Widen to the minimum only when the current width is below it (never
        # more than needed, and never shrink the user's width). Anchor the
        # RIGHT edge so the extra width grows to the LEFT, keeping the menu /
        # hamburger on the right in place.
        cur_w = self.root.winfo_width()
        if cur_w > 1 and cur_w < needed:
            right = self.root.winfo_x() + cur_w
            y = self.root.winfo_y()
            # keep_height: the caller sets the height itself once the width has
            # landed (_flip_expand, _flip_essential), from the bottom edge the
            # widget had: a height written here would move that edge first.
            h = self.root.winfo_height() if keep_height else self.root.winfo_reqheight()
            self.root.geometry(f'{needed}x{h}+{right - needed}+{y}')
            # Apply it now. Tk would defer the move to an idle handler, and the
            # 10ms topmost re-assert can land first and drop it: the window
            # would take the new width but keep the old x, growing rightward
            # into whatever the user parked it next to.
            self.root.update_idletasks()

    def _launch_height(self):
        """At launch: the height the content asks for now, on the bottom edge
        the widget was saved with. The rows that come with the first answers
        (the other accounts' blocks, the rings) grow it upward from there
        (_fit_panel_height), back to where it was. Set from the saved top, it
        climbed by the height of those rows at every launch, and off the top
        of its monitor in the end."""
        self.root.update_idletasks()
        x, y = self.root.winfo_x(), self.root.winfo_y()
        w = self.root.winfo_width()
        new_h = self.root.winfo_reqheight()
        saved = self.cfg.get('height')
        if isinstance(saved, int) and saved > 0 and 'y' in self.cfg:
            top = self._widget_monitor_area()[1]
            lower = y + saved - new_h
            if lower >= top or y < top:
                y = lower
        self.root.geometry(f'{w}x{new_h}+{x}+{y}')
        # Now, not at Tk's next idle moment: the topmost re-assert can land
        # first and drop the move (see _update_minsize).
        self.root.update_idletasks()

    def _auto_height(self):
        self.root.update_idletasks()
        x, y = self.root.winfo_x(), self.root.winfo_y()
        w = self.root.winfo_width()
        new_h = self.root.winfo_reqheight()
        self.root.geometry(f'{w}x{new_h}+{x}+{y}')

    def _restore_ess_width(self, on_launch=False, keep_height=False):
        """Essential-collapsed: set the width to the user's saved width for the
        current bar count (if wider than the minimum), else the minimum. Grows
        or shrinks, anchored to the right edge, and updates the height too."""
        if not (self._essential and not self._expanded):
            return
        self.root.update_idletasks()
        minw = self.root.minsize()[0]
        # Every bar of the strip counts, the other accounts' too (2.13).
        n = str(len(self._strip_sections()))
        saved = self.cfg.get('ess_width', {}).get(n)
        if saved:
            target = max(minw, saved)
        elif on_launch and not self._has_usage:
            # No preference to apply, and before the first fetch the minimum is
            # only an estimate: the labels it is measured from do not exist
            # yet. Shrinking to it would narrow the strip on launch and snap it
            # back wide a second later, when the real ones arrive. Only launch
            # declines: a mode switch or a bar-count change is a deliberate
            # action and must still bring the strip back down, including on a
            # widget that is offline and has never had a fetch land.
            return
        else:
            target = minw
        cur = self.root.winfo_width()
        if cur > 1 and cur != target:
            right = self.root.winfo_x() + cur
            y = self.root.winfo_y()
            # See _update_minsize: the caller sets the height itself.
            h = self.root.winfo_height() if keep_height else self.root.winfo_reqheight()
            self.root.geometry(f'{target}x{h}+{right - target}+{y}')
            # Apply it now, for the reason spelled out in _update_minsize: Tk
            # defers the move to an idle handler, the 10ms topmost re-assert
            # can land first and drop it, and the window would then take the
            # new width while keeping the old x. Two of the four callers add
            # this flush for their own reasons; the other two used to lose the
            # move, which walked the strip's right edge sideways.
            self.root.update_idletasks()

    # ── Resize via dot drag ────────────────────────

    def _resize_start(self, e):
        self._hide_tooltips()
        if self._rings:
            # The ring layout is as wide as its rings, and the user asked
            # for this dot to only switch between its strip and its rows
            # there (2.13): a press does it. The second press of a double
            # click, the habit of the bars, changes nothing more
            # (_resize_double), nor does the drag or the release.
            self._rs_off = True
            self._toggle_essential()
            return
        self._rs_off = False
        self._rs_x = e.x_root
        self._rs_y = e.y_root
        self._rs_w = self.root.winfo_width()
        self._rs_h = self.root.winfo_height()
        # Drop the translucency for the drag: a layered (alpha < 1) window is
        # recomposited in full every frame while resizing, which is what makes
        # the edge and the placed controls lag. Restored on release.
        self.root.attributes('-alpha', 1.0)

    def _resize_move(self, e):
        # Width-only resize: keep the current height (no relayout) so each drag
        # event is cheap and the window edge tracks the cursor without lagging.
        # Honors the dynamic minimum from _update_minsize so the content never
        # clips when dragging narrow.
        if self._rs_off:
            return
        if not self._primary_down():
            # A release Tk never saw (_drag_move): the gesture ends here.
            self._rs_off = True
            self._save_geometry_resize()
            return
        min_w = self.root.wm_minsize()[0] or MIN_W
        w = max(min_w, self._rs_w + (e.x_root - self._rs_x))
        x, y = self.root.winfo_x(), self.root.winfo_y()
        self.root.geometry(f'{w}x{self._rs_h}+{x}+{y}')

    def _resize_double(self, e):
        """A double click on the resize dot: the mode switch. Its second
        press is still the gesture the first one began, and a move before
        the release gave the new mode the old one's height from that first
        press (_resize_move), saved on the release. The animation used to
        write over it; the widget now changes in one step, and nothing did
        (review of 2026-09-28). The rest of this gesture resizes nothing.
        In the ring layout the first press has switched already."""
        self._rs_off = True
        if self._rings:
            return
        self._toggle_essential()

    # ── Data ─────────────────────────────────────────

    def _refresh_by_hand(self):
        """Refresh pressed: as every refresh, and an Antigravity reading asked
        of the CLI anew rather than its answer of a few minutes before. The
        other accounts on show are read too, those the server answers every
        time: with several accounts on the strip, a refresh that moved one of
        them looked broken (2.13). A login, or the CLI, keeps its own gap."""
        _agy_fresh_next['on'] = True
        self.refresh()
        self._kick_others(by_hand=True)

    def refresh(self):
        # One fetch at a time. A slow network can now cost a minute per fetch
        # (a retried request, twice over) and the refresh interval goes down to
        # 10s, so without this the worker threads would pile up. Queued rather
        # than dropped: refresh() is also how an account switch asks for its
        # data, and that request must not be lost.
        with self._fetch_lock:
            if self._fetch_busy:
                self._fetch_pending = True
                wlog('FETCH  queued: a fetch is already running')
                return
            self._fetch_busy = True
            self._fetch_pending = False
        if self._countdown_job:
            self.root.after_cancel(self._countdown_job)
            self._countdown_job = None
        self._set_pulse(False)
        self._apply_dot_phase('off')
        self._show_refreshing(True)
        if self._rings:
            self.rings_time.config(text='\u2022\u2022\u2022')
        for tgt in self._countdown_targets():
            tgt.set_countdown('\u2022\u2022\u2022')
        try:
            threading.Thread(target=self._fetch, daemon=True).start()
        except Exception as e:
            # The flag is released by the thread, so a thread that never
            # started would leave the widget unable to refresh again.
            with self._fetch_lock:
                self._fetch_busy = False
            wlog(f'FETCH  could not start the worker: {e}')

    def _fetch(self):
        wlog('FETCH  thread started')
        try:
            self._fetch_once()
            # And then the other accounts that are due, in their own round.
            try:
                self.root.after(0, self._kick_others)
            except (tk.TclError, RuntimeError):
                pass
        finally:
            # Always released, or the widget would never refresh again. Read
            # and cleared under the lock: a refresh queued at this exact
            # moment must not fall between the two.
            with self._fetch_lock:
                self._fetch_busy = False
                pending, self._fetch_pending = self._fetch_pending, False
            if pending:
                try:
                    self.root.after(0, self.refresh)
                except (tk.TclError, RuntimeError):
                    pass

    def _fetch_once(self):
        # The account this read is for. An answer that lands after the account
        # on show has changed describes the previous one and is dropped: it
        # used to be drawn under the new account's name (review of 2026-09-26).
        gen = self._fetch_gen
        try:
            data, rotation = fetch_usage(self.cfg)
            wlog('FETCH  data received, dispatching to main thread')
            self.root.after(0, self._on_data, data, gen)
            if rotation:
                # By account id, so it lands on the account it was issued for
                # whatever is on show by then.
                self.root.after(0, self._apply_rotated_key, *rotation)
        except CCLoginElsewhere as e:
            wlog('FETCH  claude code is signed in as another account')
            self._after_fetch(gen, lambda em=e.email: self._error(
                self._elsewhere_text(em), t('menu_accounts'), self._accounts_dialog))
        except CCLoginExpired as e:
            # Not the session key: an account read only through Claude Code
            # has none, and the button to renew one led nowhere.
            wlog('FETCH  the claude code login has expired')
            self._after_fetch(gen, lambda msg=str(e): self._error(msg))
        except CCNoLogin as e:
            # No login at all, which is not a session key to renew: the
            # account may not have one (review of 2026-09-26).
            wlog('FETCH  no claude code login on this computer')
            self._after_fetch(gen, lambda msg=str(e): self._error(msg))
        except CCDirProblem as e:
            # The login of a folder: not a session key to renew, and it says
            # itself what renews it.
            wlog(f'FETCH  claude code folder: {_redact(e)}')
            self._after_fetch(gen, lambda msg=str(e): self._error(msg))
        except AgyProblem as e:
            # Said whole on screen and redacted in the log: the sentence may
            # name the address the CLI is signed in as, which is what the
            # user needs to read. And never "session expired": there is no
            # session key on such an account, so the way out is its own page.
            wlog(f'FETCH  antigravity: {_redact(e)}')
            self._after_fetch(gen, lambda msg=str(e): self._error(
                msg, t('menu_accounts'), self._accounts_dialog))
        except PermissionError:
            wlog('FETCH  session expired (401/403)')
            self._after_fetch(gen, lambda: self._error(
                t('session_expired'), t('action_renew_now'), self._renew_session))
        except NoActivePlan as e:
            wlog('FETCH  the account has no active plan')
            self._after_fetch(gen, lambda msg=str(e): self._no_plan(msg))
            if e.rotation:
                self.root.after(0, self._apply_rotated_key, *e.rotation)
        except CCNoOrg as e:
            wlog('FETCH  the linked login does not name its organisation')
            self._after_fetch(gen, lambda msg=str(e): self._error(
                msg, t('menu_accounts'), self._accounts_dialog))
        except RateLimited as e:
            # 🔴 Not a fault: a wait (see _on_rate_limited).
            msg = _redact(e)
            wlog(f'FETCH  {msg}')
            self._after_fetch(gen, lambda: self._on_rate_limited(msg))
        except Exception as e:
            # Redacted: an exception raised below the transport can still carry
            # the request that produced it, and this text is both logged and
            # shown on screen.
            msg = _redact(e)
            wlog(f'FETCH  exception: {msg}')
            self._after_fetch(gen, lambda: self._error(msg))

    def _after_fetch(self, gen, show):
        """Hand a fetch's outcome to the main thread, unless the account on
        show has changed since the fetch started."""
        def deliver():
            if gen != self._fetch_gen:
                wlog('FETCH  dropped an answer about the account shown before')
                return
            show()
        try:
            self.root.after(0, deliver)
        except (tk.TclError, RuntimeError) as e:
            wlog(f'FETCH  could not report back: {_redact(str(e))}')

    def _elsewhere_text(self, email):
        """What to do when Claude Code is signed in as another account, which
        depends on what exists: a saved login of this account can be switched
        back to; without one, the way back is to sign in again. The same
        sentence in every language (the Japanese used to give other advice)."""
        acc = active_account(self.cfg) or {}
        try:
            saved = cc_accounts.has_profile_for_org(acc.get('org_id'))
        except Exception:
            saved = False
        return t('cc_elsewhere_switch' if saved else 'cc_elsewhere_signin').format(
            email=email or '?')

    def _relayout_if_bars_changed(self, drawn_before):
        """Lay the bars out again when the ones drawn for the account on
        show (_essential_bar_ids) are no longer `drawn_before`: a reading, or
        the lack of one, changed which limits have a number (2.13)."""
        if self._essential_bar_ids() == drawn_before:
            return
        if self._menu_open():
            # Laid out under an open menu, the widget closed it: done when
            # the menu closes (_close_menu).
            self._relayout_after_menu = True
        else:
            self._apply_bar_selection()

    def _no_plan(self, msg):
        """A lapsed subscription is a state of the account, not a fault.

        The bars empty (their numbers belonged to a plan that is over), the
        word under them says why, and the panel says what to do. It used to
        read as "error" with the old numbers frozen (review of 2026-09-26).
        """
        for bar in self._all_sections():
            bar.clear()
        self._has_usage = False
        drawn_before = self._essential_bar_ids()
        self._last_data = None
        # With no reading the bars drawn are the chosen ones again: laid out
        # now, or the next plan's first reading, choosing the same, found
        # nothing to lay out and a chosen bar stayed hidden (review of 2.13).
        self._relayout_if_bars_changed(drawn_before)
        # The relayout ticks the countdown again; no refresh is counted down
        # to under a lapsed plan (_error leaves it quiet, second review).
        if self._countdown_job:
            self.root.after_cancel(self._countdown_job)
            self._countdown_job = None
        self._last_session_pct = None
        self._push_taskbar_state()
        self._error(msg + ' ' + t('plan_inactive_next'),
                    t('menu_open_claude'), self._open_claude_usage,
                    word=t('no_plan_short'))

    def _on_rate_limited(self, msg):
        """A rate limit is a wait, not a fault.

        With numbers on screen they stay, the widget goes back to rest instead
        of showing "refreshing" for the whole pause, and the reason is a soft
        note in the bars' hover text rather than a red panel (review of
        2026-09-26: busy for five minutes, stale numbers, no reason anywhere).
        With nothing on screen yet there is nothing to keep, and it is said.
        """
        if not self._has_usage:
            self._error(msg)
            return
        if self._last_error or any(sec._err for sec in self._all_sections()):
            # An error from before the pause is no longer true, and it kept
            # its panel, its hover text and its click for the whole five
            # minutes, while the retry time appeared nowhere (review of
            # 2026-09-26).
            self._clear_error()
        self._soft_note = msg
        self._show_refreshing(False)
        self._start_countdown()

    def _apply_rotated_key(self, acct_id, new_key, used_key=None):
        """Persist a key Claude.ai rotated during a fetch. Runs on the main
        thread. Writes the key onto the exact account it was issued for (by id),
        never onto 'whatever account is active now' - the user may have switched
        mid-fetch. The top-level mirror is touched only if that account is still
        the active one.

        The value is checked once more here, at the point that actually
        writes: this is the only path that replaces a working key without the
        user asking, so it is the one place where a wrong value is silent and
        permanent."""
        if not plausible_key(new_key):
            wlog('FETCH  refused a rotated key that does not look like one')
            return
        try:
            accounts = self.cfg.get('accounts', [])
            if acct_id is None:          # a config of before the accounts: the mirror
                old = self.cfg.get('session_key')
            else:
                old = next((a.get('session_key') for a in accounts
                            if a.get('id') == acct_id), None)
            if used_key is not None and old != used_key:
                # The account's key changed while the request was out (a key
                # updated by hand): the rotation is about a key it no longer
                # holds, and spread from the new one it reached accounts of
                # another login (review of 2.11, first iteration).
                wlog('FETCH  rotated key dropped: the account holds another key now')
                return
            shared = 0
            for a in accounts:
                if a.get('id') == acct_id:
                    a['session_key'] = new_key
                elif old and a.get('session_key') == old:
                    # The key is the login's, not the org's: an account of
                    # the same login in another org (a personal and a team
                    # one, #16) held the old key too, and would be left with
                    # one claude.ai has retired.
                    a['session_key'] = new_key
                    shared += 1
            if (acct_id is None or self.cfg.get('active_account') == acct_id
                    or (old and self.cfg.get('session_key') == old)):
                self.cfg['session_key'] = new_key
            if old:
                # The same login's key: what was read with the old one stays
                # its own (the resets on an open page, _reset_card), or a
                # rotation while the page was open turned the reset's button
                # into "the account changed" (review of 2.11, second iteration).
                self.__dict__.setdefault('_rotated_prints', {})[
                    cc_accounts.fingerprint(old)] = cc_accounts.fingerprint(new_key)
            save_cfg(self.cfg)
            wlog(f'FETCH  rotated session key persisted ({len(new_key)} chars'
                 + (f', {shared} more account(s) of the same login' if shared else '') + ')')
        except Exception as e:
            # A persist failure must not surface as a fetch error: the usage
            # data already arrived fine and the in-memory key stays valid.
            wlog(f'FETCH  rotated key persist failed: {e}')

    def _on_data(self, d, gen=None):
        if gen is not None and gen != self._fetch_gen:
            wlog('FETCH  dropped an answer about the account shown before')
            return
        # _restore_ess_width declines to size the strip on launch, because
        # before any data the floor is measured from labels that do not exist
        # yet. That is a deferral, not a skip: this is where it is honoured,
        # once, now that the real labels are on screen. Without it a width the
        # floor had pushed the window to was carried into every later session,
        # since nothing else ever narrows the strip.
        first_fetch = not self._has_usage
        self._has_usage = True
        self._soft_note = None
        self._clear_error()
        # Which way it was read decides how often it is read: the session
        # key's interval or the Claude Code login's. A reading that changes it
        # (a session key expired, or renewed, a first reading through the
        # login) sets the next refresh again, measured against the interval
        # that refresh was really set with (_armed_ms): measured against the
        # account's own ways, a timer left by the account shown before stayed
        # (review of 2.12, first iteration).
        acc = active_account(self.cfg)
        acc_id = acc.get('id') if acc else None
        via = d.get('_read_via')
        reschedule = False
        if via and acc_id:
            self._read_via[acc_id] = via
            reschedule = (getattr(self, '_job', None) is not None
                          and self._effective_refresh_ms() != getattr(self, '_armed_ms', None))
        trouble = d.get('_key_trouble')
        # Only a reading that tried the key says how the key is: one through
        # the login chosen first never tries it, and wiped a key known to be
        # expired (review of 2.12, third iteration).
        if acc_id and (trouble or via == AUTH_KEY or via is None):
            self._key_trouble[acc_id] = trouble
        if trouble:
            # Not an error: the numbers are there. But they now come every two
            # minutes, and only the user can renew the key (2.12).
            self._soft_note = t('key_expired_via_login' if trouble == 'expired'
                                else 'key_failing_via_login')
        fh = d.get('five_hour')
        self.s_session.update(fh['utilization'] if fh else None,
                              fh.get('resets_at') if fh else None)
        sd = d.get('seven_day')
        self.s_weekly.update(sd['utilization'] if sd else None,
                             sd.get('resets_at') if sd else None)
        sp, sr, sname = scoped_model(d)
        self.s_sonnet.update(sp, sr)
        if d.get('provider') == PROVIDER_AGY:
            # Not through _apply_model_label: it keeps the name for the next
            # session as the Claude model's, which this is not.
            self._agy_note(d)
            self._relabel_bars()
        else:
            self._apply_model_label(sname)
        # Mirror the same data onto the essential-row bars (shown only in
        # collapsed essential mode, but kept in sync so the switch is instant).
        # The bars drawn are the chosen ones that have a number: laid out
        # again when this reading changes which (2.13).
        drawn_before = self._essential_bar_ids()
        self._last_data = d
        self._relayout_if_bars_changed(drawn_before)
        self._update_ess_bars(d)
        # Collect reset times for instant refresh when they arrive. Only times
        # still to come: one already past would fire a refresh at once, and at
        # every tick after it for as long as a reused answer carried it.
        self._resets_at = []
        now_utc = datetime.now(timezone.utc)
        for rs in (fh.get('resets_at') if fh else None,
                   sd.get('resets_at') if sd else None, sr):
            if rs:
                try:
                    when = datetime.fromisoformat(rs)
                except (ValueError, TypeError):
                    continue
                if when.tzinfo is not None and when > now_utc:
                    self._resets_at.append(when)
        # The time the numbers were read, not the time of this refresh: a
        # reused answer shown at the time of each refresh looked fresh while it
        # was three minutes old (2026-11-17).
        read_at = d.get('_read_at')
        now = f'{datetime.fromtimestamp(read_at) if read_at else datetime.now():%H:%M}'
        self._last_time = now
        self._show_refreshing(False)
        third ='third' if d.get('provider') == PROVIDER_AGY else self._model_label
        wlog(f'FETCH  ok: session={fh["utilization"] if fh else "?"} weekly={sd["utilization"] if sd else "?"} {third}={sp if sp is not None else "?"}')
        # Threshold notifications on session usage (5-hour window).
        if fh and fh.get('utilization') is not None:
            # The toast says "Session: 75%". On an Antigravity account the
            # first bar may be a week, and a week is not announced as one.
            first = ((d.get('slots') or {}).get('first') or {}).get('hours')
            if d.get('provider') != PROVIDER_AGY or (first and first <= 12):
                self._check_thresholds(int(fh['utilization']),
                                       fh.get('resets_at'))
            self._last_session_pct = fh['utilization']
            self._push_taskbar_state()
        if reschedule:
            wlog(f'SCHED  {acc.get("name")} now read through {via}: refresh every '
                 f'{self._effective_refresh_ms() // 1000}s')
            self._schedule()
        # Kept by account too: when this one leaves the bars it is drawn at
        # once in a block of its own, from this answer.
        on_show = self.cfg.get('active_account')
        if on_show:
            # No note either: a wait of before is over (review of 2.13).
            self._others.setdefault(on_show, {}).update(
                data=d, error=None, note=None, tried=time.time())
        self._refresh_others()
        self._start_countdown()
        self._update_minsize()
        # Again, now that the countdown has written the clock into the strip's
        # control block: that block is what the label form is measured against,
        # and on the very first fetch it was still missing its widest part.
        self._sync_ess_reset_mode()
        if first_fetch:
            self._restore_ess_width()
        # Auto-save on each refresh (protection against kill), and only after
        # the floor above: _save_geometry stores a width above the minimum as
        # the user's preference for this bar count, and the pre-fetch floor is
        # systematically lower than the real one, so saving first made the very
        # first refresh invent a preference the user never set.
        self._save_geometry()

    TOAST_THRESHOLDS = (25, 50, 75, 90, 95, 100)

    @staticmethod
    def _stable_reset_key(resets_at):
        """Strip microseconds from claude.ai's resets_at ISO string.

        The API returns values like '2026-04-30T18:19:59.881978+00:00'
        and the microsecond portion drifts every fetch even though the
        underlying 5-hour session window is the same. Comparing the raw
        strings was making _check_thresholds think a new session had
        started on every refresh and re-fired the 25/50 toasts on every
        tick.
        """
        if not resets_at:
            return None
        # Keep YYYY-MM-DDTHH:MM:SS plus tz suffix (anything after '.' is
        # microseconds; cut everything between the dot and the next '+'
        # or '-' that introduces the tz offset).
        s = str(resets_at)
        if '.' in s:
            dot = s.index('.')
            tz_pos = -1
            for i, ch in enumerate(s[dot:], start=dot):
                if ch in ('+', '-', 'Z'):
                    tz_pos = i
                    break
            if tz_pos > 0:
                s = s[:dot] + s[tz_pos:]
            else:
                s = s[:dot]
        return s

    def _check_thresholds(self, percentage, resets_at):
        """Fire a Windows toast when the session usage crosses one of
        the configured thresholds (25 / 50 / 75 / 90 / 95 / 100 %).

        State (last threshold notified, current session reset time) lives
        in config so it survives widget restarts within the same 5-hour
        window. Counter resets automatically when a new session starts
        (resets_at changes - compared as a microsecond-stripped key so
        natural API-side jitter doesn't false-trigger the reset).

        An earlier version of this widget also pulsed the taskbar
        progress bar with TBPF_INDETERMINATE for ~1.5 s at each
        crossing. The animated stripes looked like a "loading"
        indicator with no obvious meaning, so the pulse was removed and
        the toast notification is the only cue now.
        """
        # Sync the saved session-reset key. On a mismatch (genuine new
        # five-hour session, OR the widget was off when the user
        # crossed one or more thresholds) we align the counter with
        # the highest threshold the current percentage has already
        # crossed - silencing thresholds that aren't fresh anymore.
        # If the user opens the widget at 60 % they've already passed
        # 25 / 50 hours / minutes ago, the toasts for those would feel
        # spurious; only 75 / 90 / 95 / 100 are still meaningful for
        # the rest of this session.
        # A fresh session at 0 % keeps `last = 0`, so 25 / 50 / ...
        # fire as it climbs.
        # Microsecond drift on resets_at is already filtered out by
        # _stable_reset_key, so this branch only runs on a real
        # session boundary or a cold widget startup.
        key = self._stable_reset_key(resets_at)
        if key and self.cfg.get('toast_session_reset_at') != key:
            new_last = 0
            for th in self.TOAST_THRESHOLDS:
                if percentage >= th:
                    new_last = th
            self.cfg['toast_session_reset_at'] = key
            self.cfg['toast_last_threshold'] = new_last
            save_cfg(self.cfg)
        if not self.cfg.get('notifications_enabled', True):
            return
        last_t = self.cfg.get('toast_last_threshold', 0)
        for threshold in self.TOAST_THRESHOLDS:
            if percentage >= threshold and last_t < threshold:
                wlog(f'TOAST  session crossed {threshold}% '
                     f'(now {percentage}%)')
                self._fire_threshold_toast(percentage, resets_at)
                last_t = threshold
        if last_t != self.cfg.get('toast_last_threshold', 0):
            self.cfg['toast_last_threshold'] = last_t
            save_cfg(self.cfg)

    def _fire_threshold_toast(self, percentage, resets_at):
        """Build the rich toast body (% + now + reset time + countdown)
        and ship it to Windows.

        Lines:
          [bold] Claude Usage
          Session: 75% reached at 14:30
          Resets at 16:45 (in 2h 15m)

        If we don't have a usable resets_at the second body line falls
        back to a simple "Session limit reached" string so the toast
        still surfaces the milestone.
        """
        now = datetime.now().strftime('%H:%M')
        reset_label = ''
        countdown_label = ''
        if resets_at:
            try:
                reset_dt = datetime.fromisoformat(resets_at)
                reset_label = reset_dt.astimezone().strftime('%H:%M')
                delta = reset_dt - datetime.now(timezone.utc)
                total_min = max(0, int(delta.total_seconds() // 60))
                hours, mins = divmod(total_min, 60)
                if hours > 0:
                    countdown_label = f'{hours}h {mins:02d}m'
                else:
                    countdown_label = f'{mins}m'
            except (ValueError, TypeError):
                pass
        line1 = t('toast_line_pct').format(pct=int(percentage), now=now)
        if reset_label and countdown_label:
            line2 = t('toast_line_reset').format(
                reset=reset_label, countdown=countdown_label)
        else:
            line2 = t('toast_line_no_reset')
        show_toast(t('toast_title'), [line1, line2])

    def _update_clock(self):
        """Update the current time in title bar and essential controls."""
        now = f'{datetime.now():%H:%M}'
        self.lbl_time.config(text=now)
        self.ess_time.config(text=now)

    def _start_countdown(self):
        """Start countdown timer to next refresh: the one that is set
        (_schedule), which started its interval when the reading did. The
        countdown started a whole interval when the answer came, a second
        or so later, and the next reading came while it still said 1 or 2:
        the green dot breathed once or twice of its three times (the user,
        14/12). The first step is the part of a second over, so that every
        tick after it falls on a whole second before the refresh."""
        due = getattr(self, '_sched_due', None)
        left = (due - time.monotonic()) if (due is not None
                                            and getattr(self, '_job', None)) else None
        if left is None or left <= 0:
            left = self._effective_refresh_ms() // 1000
        self._countdown_to(left)

    def _countdown_to(self, left):
        """Run the countdown to a reading `left` seconds away: what it says
        now drawn at once (the second it is in), and every tick after it on
        a whole second before that reading, the part of a second over
        taken off the first step."""
        if self._countdown_job:
            self.root.after_cancel(self._countdown_job)
            self._countdown_job = None
        whole = int(left)
        part = left - whole
        if part < 0.02:
            self._countdown_secs = whole
            self._tick_countdown()
            return
        secs = whole + 1
        self._countdown_secs = secs
        self._tick_countdown()
        if self._countdown_job:
            step = secs - self._countdown_secs
            self.root.after_cancel(self._countdown_job)
            wait = max(0.0, step - (1.0 - part))
            self._countdown_due = time.monotonic() + wait
            self._countdown_job = self.root.after(int(round(wait * 1000)),
                                                  self._tick_countdown)

    def _reads_by_login(self, acc=None):
        """Whether `acc` (the account on show by default) is read through the
        Claude Code login (_likely_way)."""
        acc = acc if acc is not None else active_account(self.cfg)
        return acc is not None and is_login_way(self._likely_way(acc))

    def _likely_way(self, acc, cc_st=None):
        """The way `acc` is read, as every view says it (the account page's
        source mark, the accounts list, the interval window, the countdown):
        each had a rule of its own and they disagreed (review of 2.12, third
        iteration). The way of its last reading while it still has it (a way
        removed says nothing any more, first iteration); else the way
        fetch_usage will end on: the login when the session key is known to
        fail and the login is there; the key when the login comes first but
        cannot be read here (Claude Code on another account and no saved
        login still good, the page's rule of 2026-09-26); else the first of
        its ways. `cc_st`: Claude Code's state when the caller has it read."""
        methods = account_methods(acc)
        acc_id = acc.get('id')
        via = self._read_via.get(acc_id)
        if via in methods:
            return via
        if not methods:
            return None
        if self._key_trouble.get(acc_id) and AUTH_CC in methods:
            return AUTH_CC
        if (methods[0] == AUTH_CC and AUTH_KEY in methods
                and not self._login_readable(acc, cc_st)):
            return AUTH_KEY
        return methods[0]

    def _login_readable(self, acc, cc_st=None):
        """Whether this computer can read `acc` through the Claude Code
        login: Claude Code signed in as it, or its saved login still good.
        Reads the disk: asked only when the login comes first and nothing
        else says which way is read."""
        org = acc.get('org_id')
        if not org:
            return False
        try:
            st = cc_st if cc_st is not None else self._cc_state()
            live = (st or {}).get('live') or {}
            if live.get('org') == org and cc_accounts.holds_login(live):
                return True
            return bool(cc_accounts.usable_access_token(org)[0])
        except Exception as e:
            wlog(f'CC     could not tell whether the login is readable: {_redact(str(e))}')
            return True

    def _rearm_on_show(self):
        """The account on show lost a way in (its key removed, its login
        unlinked): the next refresh set again at the interval of the way
        left, and the countdown with it, as the interval window's Save does;
        and no hover note about a key the login stood in for. Set again
        alone, the timer left the countdown on the old interval, to reach 0
        with no reading (review of 2.12, third iteration)."""
        if self._soft_note in (t('key_expired_via_login'), t('key_failing_via_login')):
            self._soft_note = None
        self._schedule()
        # The countdown only when it was running: under an error panel it is
        # quiet, and starting it put the last reading's time beside the error
        # (review of 2.12, fourth iteration). The next reading starts it.
        if self._countdown_job:
            self._start_countdown()

    def _forget_way(self, acc_id, key_changed=True):
        """Forget how an account was last read: its credentials or its choice
        of way changed, and only its next reading can tell again. When its
        session key changed (`key_changed`), forget too whether that key was
        in trouble: a key renewed for an account not on show kept saying
        "Expired" in red (review of 2.12, first iteration). Only then: a way
        chosen, or a login linked or unlinked, leave the key as it was, and a
        key known to be expired was shown as working (second iteration)."""
        self._read_via.pop(acc_id, None)
        if key_changed:
            self._key_trouble.pop(acc_id, None)

    def _effective_refresh_ms(self, acc=None):
        """The refresh interval as it is really kept for `acc` (the account on
        show by default): the session key's, or the Claude Code login's when
        the account is read that way (two settings since 2.12, each with its
        floor: the login's endpoint bears no more than one in CC_MIN_GAP_S).
        The countdown counts this, so it says when the next reading comes."""
        acc = acc if acc is not None else active_account(self.cfg)
        if self._reads_by_login(acc):
            return login_refresh_ms(self.cfg)
        ms = self.cfg.get('refresh_ms', REFRESH)
        if acc is not None and self._likely_way(acc) == AUTH_AGY:
            # The CLI's answer is reused for USAGE_GAP_S: under that the
            # countdown promised readings that never came (2.13).
            return max(ms, agy_accounts.USAGE_GAP_S * 1000)
        return ms

    # ── Countdown display helpers ───────────────────

    def _chosen_bar_ids(self):
        """The bars chosen for the account on show, in display order, as the
        menu shows them: its own choice or the widget's. Any bar may be left
        out, but one always stays."""
        return self._bar_ids_of(active_account(self.cfg))

    def _essential_bar_ids(self):
        """The bars drawn for the account on show: the chosen ones that have a
        number in its last reading. A plan with no 5-hour limit kept an empty
        session bar here, where the rings and the blocks of the other
        accounts had none (2.13). Never none: with nothing chosen that has a
        number, the first bar that has one; before a reading, the choice."""
        chosen = self._chosen_bar_ids()
        have = self._bars_with_numbers(getattr(self, '_last_data', None))
        if not have:
            return chosen
        return [b for b in chosen if b in have] or have[:1]

    @staticmethod
    def _bars_with_numbers(d):
        """The bars a reading has a number for, in display order; None with
        no reading."""
        if not d:
            return None
        fh, sd = d.get('five_hour') or {}, d.get('seven_day') or {}
        sp, _sr, _name = scoped_model(d)
        values = {'session': fh.get('utilization'), 'weekly': sd.get('utilization'),
                  'sonnet': sp}
        return [c for c in ('session', 'weekly', 'sonnet') if values[c] is not None]

    def _bar_ids_of(self, acc):
        """The bars chosen for one account, in display order: its own choice
        ('bars' on the account, made in Accounts and bars) or, while it has
        none, the widget's ('essential_bars'). Never none."""
        own = (acc or {}).get('bars')
        ids = own if isinstance(own, list) and own else self.cfg.get('essential_bars',
                                                                      ['session'])
        out = [b for b in ('session', 'weekly', 'sonnet') if b in ids]
        return out or ['session']

    def _countdown_mode(self):
        """Effective countdown mode. Multi-bar essential always uses the dot
        ('Essential'): the numeric countdown is too wide for narrow side-by-side
        bars, so the menu setting only applies to single-bar / normal mode."""
        mode = self.cfg.get('countdown_display', 'dot')
        if (self._essential and not self._expanded
                and len(self._strip_sections()) > 1):
            return 'dot'
        return mode

    def _set_theme(self, name):
        """Remember the theme and restart the widget, which builds it into
        the interface: the user had to restart it by hand from the row under
        the themes (13/12)."""
        if self.cfg.get('theme', 'dark') == name:
            return
        self.cfg['theme'] = name
        save_cfg(self.cfg)
        wlog(f'THEME  theme -> {name}')
        self.root.after(100, self._restart_widget)

    def _restart_widget(self):
        """Relaunch and quit, so a new theme is built into the interface.

        Order matters. The geometry is written first, because the new process
        reads the config while this one is still alive. Then the
        single-instance lock is let go: the new process checks it on start,
        and with this one still holding it the child would raise this window
        and exit, leaving nothing running a moment later. If the lock cannot
        be released, nothing is restarted and the widget stays up.
        """
        self._save_geometry()
        mutex = globals().get('_mutex')
        if mutex:
            try:
                k32 = ctypes.WinDLL('kernel32', use_last_error=True)
                k32.ReleaseMutex(mutex)
                k32.CloseHandle(mutex)
                globals()['_mutex'] = None
            except Exception as e:
                wlog(f'RESTART single-instance lock not released: {e}')
                return
        try:
            args = ([sys.executable] if getattr(sys, 'frozen', False)
                    else [sys.executable, os.path.abspath(__file__)])
            subprocess.Popen(args, creationflags=subprocess.DETACHED_PROCESS
                             | subprocess.CREATE_NEW_PROCESS_GROUP, close_fds=True)
        except Exception as e:
            wlog(f'RESTART failed: {e}')
            return
        wlog('RESTART relaunched, quitting')
        self._quit()

    def _toggle_reset_part(self, part, close=True):
        """Show or hide one half of the line under the bars: the clock the
        window resets at, or the time left until it does.

        Both halves off is allowed. The strip then narrows to what the bars
        themselves need, which is the point of the setting on a multi-bar
        strip, and the reading is still one hover away (see _bar_tip). The
        floor is measured from this text, so everything that depends on it is
        recomputed here.
        """
        key = 'show_reset_time' if part == 'time' else 'show_reset_left'
        new = not self.cfg.get(key, True)
        self.cfg[key] = new
        save_cfg(self.cfg)
        set_reset_parts(self.cfg.get('show_reset_time', True),
                        self.cfg.get('show_reset_left', True))
        wlog(f'RESET  {key} -> {new}')
        if close:
            self._close_menu()
        for sec in self._all_sections():
            sec.redraw_reset()
        if self._essential and not self._expanded:
            self._enter_ess_collapsed()
            self._update_minsize()
            # Come down to the narrower floor the change just allowed, unless
            # the user has a width of their own for this bar count.
            self._restore_ess_width()
            self._auto_height()
        else:
            self._update_minsize()
        self._sync_ess_reset_mode()

    def _all_sections(self):
        """Every Section instance (originals + the essential-row bars)."""
        secs = [self.s_session, self.s_weekly, self.s_sonnet]
        ess = getattr(self, 'ess_bars', None)
        if ess:
            secs.extend(ess.values())
        return secs

    def _countdown_targets(self):
        """Sections that currently display the live refresh countdown / dot.
        None with the rings, whose line of controls says it (rings_time): the
        hidden session bar kept the countdown, and a dot pulsing unseen."""
        if self._rings:
            return []
        ess = getattr(self, 'ess_bars', None)
        if ess and self._essential and not self._expanded:
            return [ess[b] for b in self._essential_bar_ids()]
        if self._essential and self._expanded:
            return [self.s_session]         # every bar is drawn there
        # The first bar drawn: a plan with no 5-hour limit has no session
        # bar in standard mode (second review of 2.13).
        first = (self._essential_bar_ids() or ['session'])[0]
        return [{'session': self.s_session, 'weekly': self.s_weekly,
                 'sonnet': self.s_sonnet}.get(first, self.s_session)]

    def _apply_dot_phase(self, phase):
        """Set the dot phase on the active targets; clear it everywhere else
        so a stale dot never lingers after a mode/layout switch."""
        targets = self._countdown_targets()
        for sec in self._all_sections():
            sec.set_dot_phase(phase if sec in targets else 'off')
            # Nor a countdown's text on a bar that no longer carries it: the
            # weekly bar kept a frozen time once the session bar took it back
            # (third review of 2.13).
            if sec not in targets and sec._cd_txt:
                sec.set_countdown('')

    # How long before a reading the green dot shows, one breath a second.
    SYNC_DOT_S = 3

    def _next_reading_in(self, acc_id):
        """Seconds until the account's next reading, or None when none is
        counted down to: the account on show by its countdown, another by
        its own round (_kick_others)."""
        if acc_id == self.cfg.get('active_account'):
            # The refresh that is set, to the part of a second: the
            # countdown's ticks run a little late each, and its dot came that
            # much late (14/12). None where no countdown runs (an error).
            due = getattr(self, '_sched_due', None)
            if (not self._countdown_job or due is None
                    or not getattr(self, '_job', None)):
                return None
            return due - time.monotonic()
        acc = next((a for a in self._other_accounts() if a.get('id') == acc_id), None)
        tried = (self._others.get(acc_id) or {}).get('tried')
        if acc is None or not tried:
            return None
        return tried + self._other_gap_s(acc) - time.time()

    def _reading_began(self, acc_id):
        """A reading of the account starts: its dot breathes from now
        (_reading_phase)."""
        self._reading_at[acc_id] = [time.monotonic(), None]

    def _reading_ended(self, acc_id):
        at = self._reading_at.get(acc_id)
        if at is not None and at[1] is None:
            at[1] = time.monotonic()

    def _reading_phase(self, acc_id):
        """Seconds since the account's reading began, while its dot shows
        for it: the whole reading, then to the end of the breath it is in,
        and one breath at least, so that a reading of half a second, a
        refresh asked from the menu, is seen (the user, 14/12: it looked
        as if nothing happened). None otherwise."""
        at = self._reading_at.get(acc_id)
        if at is None:
            return None
        began, ended = at
        gone = time.monotonic() - began
        if ended is None:
            # One that never said it ended is not drawn for ever.
            return gone if gone < 180 else None
        return gone if gone < max(1.0, math.ceil(ended - began)) else None

    def _draw_sync_dots(self):
        """The green dot of a reading about to come, in its last SYNC_DOT_S
        seconds, one slow breath a second: in the corner of every ring, its
        account's time, and on the other accounts' bars (the bars on show
        have theirs from the countdown, _tick_countdown). The user asked
        for it on the rings, in the room a ring leaves in the corner of its
        square, moving nothing (13/12). It stays on, breathing, until the
        reading has come: an Antigravity reading takes up to half a minute,
        and with nothing to see the view looked broken (14/12). True while
        one shows."""
        # Only with the dot as the countdown's form: its numeric form says
        # the same in words. Gone everywhere at once when that is chosen.
        allowed = self._countdown_mode() == 'dot'
        any_on = False
        active = self.cfg.get('active_account')
        for acc in self._display_accounts():
            aid = acc['id']
            gone = self._reading_phase(aid) if allowed else None
            reading = gone is not None
            left = self._next_reading_in(aid) if allowed and not reading else None
            on = reading or (left is not None and 0 < left <= self.SYNC_DOT_S)
            if reading:
                # From dark, as the breaths before it end: one breath a
                # second from the reading's start.
                level = (1 - math.cos(2 * math.pi * (gone % 1.0))) / 2
            elif on:
                level = (1 - math.cos(2 * math.pi * ((self.SYNC_DOT_S - left) % 1.0))) / 2
            else:
                level = 0.0
            any_on = any_on or on
            if self._rings:
                made = self._rings_rows.get(aid) or {}
                q = round(level * 12) if on else None
                for pic, _number, _line, _hold in (made.get('cells') or {}).values():
                    args = getattr(pic, '_ring_args', None)
                    if args is None or getattr(pic, '_dot_q', None) == q:
                        continue
                    # Only the piece over the ring changes with a breath.
                    pic._dot_q = q
                    self._place_ring_dot(pic)
            elif aid != active:
                secs = list(((self._others_rows.get(aid) or {}).get('rows') or {}).values())
                secs += list(((self._strip_others.get(aid) or {}).get('bars') or {}).values())
                for sec in secs:
                    sec.set_dot_phase('on' if on else 'off')
                    if on:
                        sec.set_dot_level(level)
        return any_on

    def _sync_dots_tick(self):
        """Run _draw_sync_dots: often while a dot shows, seldom otherwise."""
        busy = False
        try:
            busy = self._draw_sync_dots()
        except Exception as e:
            wlog(f'DOTS   {e}')
        finally:
            # Between dots, a look every tenth of a second: at every quarter
            # the first breath began up to a quarter of a second late (14/12).
            # Nothing is drawn while no dot shows.
            self._sync_dots_job = self.root.after(50 if busy else 100, self._sync_dots_tick)

    def _set_pulse(self, active):
        """Start/stop the breathing animation of the refresh dot(s)."""
        if active:
            if self._pulse_job is None:
                self._pulse_phase = 0.0  # start faded-out, breathe in
                self._pulse_tick()
        elif self._pulse_job is not None:
            self.root.after_cancel(self._pulse_job)
            self._pulse_job = None

    def _pulse_tick(self):
        """Breathing fade for the pre-refresh dot on all targets: one slow
        breath a second, so the last SYNC_DOT_S seconds are that many breaths
        (13/12; it used to run faster in the last 10 s). Cosine fade between
        fully invisible (0) and solid green (1) so it reads as a real
        appear/disappear pulse."""
        period = 1.0
        self._pulse_phase = (self._pulse_phase + 0.05 / period) % 1.0
        level = (1 - math.cos(2 * math.pi * self._pulse_phase)) / 2
        for tgt in self._countdown_targets():
            tgt.set_dot_level(level)
        self._pulse_job = self.root.after(50, self._pulse_tick)

    def _tick_countdown(self):
        """Update countdown with adaptive cadence:
          s >  60: tick every 30s
          30 < s <= 60: tick every 10s (so display updates at 60, 50, 40, 30)
          s <= 30: tick every 1s
        """
        now_utc = datetime.now(timezone.utc)
        for rt in self._resets_at:
            if rt <= now_utc:
                wlog('RESET  reset time reached, refreshing now')
                self._resets_at = []
                self._countdown_job = None
                self._set_pulse(False)
                self._apply_dot_phase('off')
                self.refresh()
                return
        s = self._countdown_secs
        self._update_clock()
        mode = self._countdown_mode()
        if s > 0:
            # Compose the countdown text shown on the bar / header per mode.
            # 'dot' and 'hidden' both keep the last-update time visible; 'dot'
            # adds the breathing dot instead of the numeric parenthetical.
            show_time = self.cfg.get('show_sync_time', True)
            tpref = f'{self._last_time} ' if show_time else ''
            if mode in ('dot', 'hidden'):
                cd_txt = self._last_time if show_time else ''
            elif s >= 60:
                m, sec = divmod(s, 60)
                cd_txt = f'{tpref}({m}min {sec:02d}s)'
            else:
                cd_txt = f'{tpref}({s}s)'
            for tgt in self._countdown_targets():
                tgt.set_countdown(cd_txt)
            if self._rings:
                # The time the numbers were read, and the countdown when it is
                # shown: the rings' line had the clock, which made old numbers
                # look fresh (2.13).
                self.rings_time.config(text=cd_txt)
            # Pre-refresh breathing dot (dot mode): only in the last
            # SYNC_DOT_S seconds, one slow breath a second (13/12: from 30 s
            # on, with an interval of 30 s it never went away).
            if mode == 'dot' and s <= self.SYNC_DOT_S and self._countdown_targets():
                self._apply_dot_phase('on')
                self._set_pulse(True)
            else:
                self._apply_dot_phase('off')
                self._set_pulse(False)
            # Schedule the next tick with adaptive cadence.
            if s > 60:
                # Snap to the next 30s tick boundary on the way down to 60.
                skip = min(30, s - 60)
            elif s > 30:
                # 60 -> 50 -> 40 -> 30 - one tick every 10s.
                skip = min(10, s - 30)
            else:
                skip = 1
            self._countdown_secs -= skip
            # When the next tick comes: a redraw before it adds back what is
            # left of the step (_retick_countdown).
            self._countdown_due = time.monotonic() + skip
            self._countdown_job = self.root.after(skip * 1000, self._tick_countdown)
        else:
            for tgt in self._countdown_targets():
                tgt.set_countdown('')
            self._apply_dot_phase('off')
            self._set_pulse(False)
            self._countdown_job = None

    # ── Live view ───────────────────────────────────

    def _live_tick(self):
        """Keep "resets in 2h 05min" true between fetches. The text used to be
        written when a reading arrived and left to go stale until the next one.
        Only a change of the text costs anything: the floor is re-measured then,
        as it is after a fetch."""
        try:
            if not self._reshaping:
                changed = False
                for sec in self._every_section():
                    if sec._state == 'ok' and not sec._err and sec._resets_at:
                        before = sec.lbl_sub.cget('text')
                        sec.redraw_reset()
                        if sec.lbl_sub.cget('text') != before:
                            changed = True
                if changed:
                    self._sync_ess_reset_mode()
                    self._update_minsize()
                if self._rings_opened():
                    # The time left under the opened rings (first review of
                    # 14/12: written at a reading only, it went stale). A
                    # line that comes or goes with the clock alone, past a
                    # reset or at the 48 hours, refits the window (second
                    # review): it kept an empty band, or a cut cell.
                    size = (self.rings_frame.winfo_reqheight(), self._rings_needed_w())
                    self._refresh_rings(fit=False)
                    # Measured once Tk has laid the new lines out: read at
                    # once, the height was the one before (third review).
                    self.root.update_idletasks()
                    if (self.rings_frame.winfo_reqheight(),
                            self._rings_needed_w()) != size:
                        # As a reading refits it, the error panel's rules
                        # kept (third review: _size_rings narrowed the
                        # window under the panel).
                        self._update_minsize(keep_height=True)
                        self._fit_panel_height()
        except Exception as e:
            wlog(f'LIVE   tick error: {e}')
        finally:
            self.root.after(LIVE_TICK_MS, self._live_tick)

    def _clear_error(self):
        """Hide the error panel and drop any pending action binding."""
        had_panel = bool(self.err_frame.winfo_manager())
        self._last_error = None
        self.err_btn.pack_forget()
        self.err_frame.pack_forget()
        if had_panel:
            self._fit_panel_height()
        # Also when the strip skipped the fit: the next panel chooses afresh.
        self._panel_down = None
        for sec in self._all_sections():
            sec.set_error(False)
        if self._err_action is not None:
            try:
                self.err_btn.unbind('<Button-1>')
            except Exception:
                pass
            self._err_action = None

    def _error_panel_height(self):
        """What the error panel adds to the window now: 0 when it is not
        shown, and in the collapsed strip, which keeps its size."""
        try:
            if self.err_frame.winfo_manager() and not self._ring_strip() and not (
                    self._essential and not self._expanded):
                return self.err_frame.winfo_height() + 4    # its pady above
        except (tk.TclError, AttributeError):
            pass
        return 0

    def _fit_panel_height(self):
        """Give the window the height its content now asks for, growing
        upward so a widget parked on the taskbar stays where it is. The error
        panel used to be packed into a window of fixed height and drawn below
        its bottom edge, the explanation and its button with it (review of
        2026-09-26). The collapsed strip has no room for the panel and keeps
        its size: there the bars say it, and a click on one does it.

        Upward only while there is room: at the top of its monitor the widget
        grows downward instead, or its title bar, the one handle to drag it
        by, went off the screen with the error (third iteration). The way it
        grew when the panel appeared holds until the panel goes, so it
        shrinks back the same way, and _save_geometry takes the panel off the
        right edge."""
        if (self._essential and not self._expanded) or self._ring_strip():
            return
        try:
            self.root.update_idletasks()
            w, h = self.root.winfo_width(), self.root.winfo_height()
            x, y = self.root.winfo_x(), self.root.winfo_y()
            new_h = self.root.winfo_reqheight()
            showing = bool(self.err_frame.winfo_manager())
            down = self._panel_down
            if showing and down is None:
                down = (y + h - new_h) < self._widget_monitor_area()[1]
                self._panel_down = down
            new_y = y if down else y + h - new_h
            if not down and new_h > h:
                # Rows of accounts, not the panel: upward as far as the top
                # of its monitor, and downward for the rest.
                top = self._widget_monitor_area()[1]
                if new_y < top <= y:
                    new_y = top
            self.root.geometry(f'{w}x{new_h}+{x}+{new_y}')
            # Now: left to Tk's next idle moment, the topmost re-assert can
            # land first and drop the move, and the window took the new
            # height from its old top, downward (see _update_minsize).
            self.root.update_idletasks()
            if not showing:
                self._panel_down = None
        except tk.TclError:
            pass

    def _error(self, msg, action_label=None, action_cmd=None, word=None):
        """Show an error panel. If action_label/action_cmd are given, render a
        button below. `word` is what the bars say under them, when "error" is
        not the right word (a lapsed plan is not a fault)."""
        # The message can carry an e-mail (whose login Claude Code is on):
        # the screen shows it, the log does not keep it.
        wlog(f'ERROR  {_redact(msg)}')
        # Kept for the bars' hover text: in the strip the panel is not on
        # show, and the bars said "error" with no way to learn why.
        self._last_error = msg
        # What was kept of the account on the bars is no longer known to be
        # true: moved to a block under them, it would show numbers that the
        # bars themselves have stopped vouching for.
        getattr(self, '_others', {}).pop(self.cfg.get('active_account'), None)
        self.lbl_err.config(text=msg)
        self.err_btn.pack_forget()
        if self._err_action is not None:
            try:
                self.err_btn.unbind('<Button-1>')
            except Exception:
                pass
            self._err_action = None
        if action_label and action_cmd:
            self._err_action = action_cmd
            self.err_btn.config(text=f' {action_label} ')
            self.err_btn.bind('<Button-1>', lambda e: action_cmd())
            self.err_btn.pack(anchor='w', padx=PAD, pady=(0, 4))
        self.err_frame.pack(fill='x', pady=(4, 0))
        self._fit_panel_height()
        self._set_pulse(False)
        self._apply_dot_phase('off')
        # Under every bar, and the countdown inside them goes quiet: the word
        # belongs on the line that carries the bar's words, not in the pill.
        for sec in self._all_sections():
            sec.set_error(True, word)
        for tgt in self._countdown_targets():
            tgt.set_countdown('')
        self._show_refreshing(False)
        if self._rings:
            # Off the busy marker, cleared as the bars' countdown is: the
            # account in error has no rings to date (review of 2.13; it kept
            # the marker for as long as the error lasted).
            self.rings_time.config(text='')
            self._refresh_rings()
        self._update_minsize()

    def _schedule(self):
        # One chain only: setup after the last account was removed added a
        # second one beside the start-up chain, and every tick ran twice for
        # the rest of the session (review of 2026-09-26).
        if getattr(self, '_job', None):
            try:
                self.root.after_cancel(self._job)
            except (tk.TclError, ValueError):
                pass
        ms = self._effective_refresh_ms()
        # The interval it was set with: a reading that changes what it should
        # be (_on_data) sets it again.
        self._armed_ms = ms
        # When it comes: the countdown counts to it (_start_countdown).
        self._sched_due = time.monotonic() + ms / 1000.0
        # A new interval, a new account or a new way of reading it: the
        # other accounts' gaps are worked out again (_other_gap_s).
        getattr(self, '_gap_kept', {}).clear()
        self._job = self.root.after(ms, self._schedule_tick)

    def _schedule_tick(self):
        wlog('SCHED  tick -> scheduled refresh')
        try:
            self.refresh()
        except Exception as e:
            wlog(f'SCHED  refresh error: {e}')
        try:
            # A sign-in made while the widget was running is caught here; one
            # made while it was closed is caught by the first tick.
            self._cc_watch_login()
        except Exception as e:
            wlog(f'CC     login watch error: {_redact(str(e))}')
        self._schedule()

    # ── Drag ─────────────────────────────────────────

    def _hide_tooltips(self):
        """Close any hover tooltip. Called when a gesture starts, so a tip
        cannot sit over the widget while it is being moved or resized."""
        for hide in self._tooltip_hides:
            try:
                hide()
            except Exception:
                pass

    def _drag_start(self, e):
        self._hide_tooltips()
        # Where the press was in the window, by screen coordinates: the same
        # whichever part of the widget the moves are reported on.
        self._drag_on = True
        self._dx = e.x_root - self.root.winfo_x()
        self._dy = e.y_root - self.root.winfo_y()

    def _drag_move(self, e):
        """Move the widget with the pointer while the button is held.

        🔴 Only while it is really held (2.13): after a release Tk never saw,
        the user's Antigravity account added from the accounts window, Tk
        took every move over the widget for a drag, and the widget ran away
        from the pointer. The hardware's word ends such a drag, as its
        release would have."""
        if not getattr(self, '_drag_on', False):
            return
        if not self._primary_down():
            self._drag_on = False
            self._save_geometry_user()
            return
        self.root.geometry(f'+{e.x_root - self._dx}+{e.y_root - self._dy}')

    @staticmethod
    def _primary_down():
        """Whether the primary mouse button is down now, as the hardware
        says (the right one when the buttons are swapped). True when it
        cannot be told, which leaves a drag as it always was."""
        try:
            u32 = ctypes.windll.user32
            vk = 0x02 if u32.GetSystemMetrics(23) else 0x01     # SM_SWAPBUTTON
            return bool(u32.GetAsyncKeyState(vk) & 0x8000)
        except Exception:
            return True

    def _on_anchor_monitor(self):
        """True if the widget currently sits on its anchor's monitor, or has no
        anchor yet. False when it is displaced onto a different monitor (a
        temporary off-screen rescue), so the home anchor is kept and the widget
        can return home once its monitor is back.

        When the anchor holds the hardware identity of its screen (_monitor_id),
        the identity decides while that screen is connected: the widget is on
        it, or only lent another one. With its screen nowhere today, a screen
        of another model, or in another place, or one the anchor saw beside
        its own ('others': a twin of the same model, put in its place when it
        was switched off), is lent; the same model in the same place is the
        same monitor given a new path by another port or dock, so the rules
        below decide and a sure match takes the new identity: held to the old
        one, it was never home again (third and fourth reviews of #18). An
        identity two screens give is not trusted, as in _find_anchor_monitor.

        Without an identity, only a monitor that is surely the anchor's
        counts: the same bounds (the same place in the layout, whatever its
        \\\\.\\DISPLAYn name today: the names can swap between boots), or the
        same name in the same role (its resolution changed). Where
        _find_anchor_monitor only guesses, to give the widget a sensible place
        (the primary for an anchor that was on the primary, the only secondary
        for one that was on a secondary, a name now worn by a screen in another
        role), the widget is only lent that screen: counted as home, the anchor
        was rewritten there and the widget never went back to its own (review
        of #18)."""
        a = self.cfg.get('anchor')
        if not isinstance(a, dict):
            return True
        cur = _monitor_of(self.cfg['x'], self.cfg['y'],
                          self.cfg['width'], self.cfg['height'],
                          _MONITOR_DEFAULTTONULL)
        if cur is None:
            return False
        mid = a.get('id')
        if mid:
            known = {d: _monitor_id(d) for d, _m in _enum_monitors()}
            ids = list(known.values())
            here = known.get(cur[0], '')
            if ids.count(mid) == 1:
                return here == mid
            if here and mid not in ids and (
                    _monitor_model(here) != _monitor_model(mid)
                    or tuple(cur[1]) != tuple(a.get('mon') or ())
                    or here in (a.get('others') or ())):
                return False
        bounds = tuple(a.get('mon') or ())
        if bounds and tuple(cur[1]) == bounds:
            return True
        if cur[0] != a.get('device'):
            return False
        primary = _primary_bounds()
        return (not bounds or not primary
                or (tuple(cur[1]) == tuple(primary)) == (bounds[:2] == (0, 0)))

    def _save_geometry(self, e=None, update_anchor=None, user=False):
        """Save current position, size and mode. The 'home' anchor is refreshed
        only when the widget is on its own anchor monitor (or has none yet):
        a deliberate drag/resize passes update_anchor=True; a save taken while
        the widget sits rescued on another monitor leaves the anchor untouched
        so it can return home later."""
        # Resting state is translucent; restore it after a resize drag (which
        # turns the window opaque for smoothness) ends on this release.
        try:
            self.root.attributes('-alpha', 0.94)
        except Exception:
            pass
        try:
            self.cfg['x'] = self.root.winfo_x()
            self.cfg['y'] = self.root.winfo_y()
            self.cfg['width'] = self.root.winfo_width()
            self.cfg['height'] = self.root.winfo_height()
            # The error panel is transient: the window grew upward to show it
            # (_fit_panel_height), and saved as it was it reopened that much
            # higher, climbing a panel at every quit made while an error was
            # up (review of 2026-09-26). The home is the window without it.
            panel = self._error_panel_height()
            if panel:
                if not self._panel_down:
                    self.cfg['y'] += panel
                self.cfg['height'] = max(1, self.cfg['height'] - panel)
            self.cfg['expanded'] = self._expanded
            self.cfg['essential'] = self._essential
            # Per-bar-count width memory (essential-collapsed only): remember a
            # width the user set WIDER than the minimum, keyed by how many bars
            # are shown, so it is restored when that bar count is shown again.
            # A width at the minimum stores nothing (means "no preference").
            # Only a save the user caused may touch it. The floor follows the
            # reset text, so it rises on its own as a countdown grows and the
            # window widens with it; an automatic save wrote that width down as
            # a deliberate choice, and _restore_ess_width then handed it back at
            # every mode change and every launch. The user's own width always
            # comes through here: the resize drag ends on _save_geometry_user.
            if user and self._essential and not self._expanded:
                n = str(len(self._strip_sections()))
                minw = self.root.minsize()[0]
                store = self.cfg.setdefault('ess_width', {})
                if self.cfg['width'] > minw + 2:
                    store[n] = self.cfg['width']
                elif n in store:
                    del store[n]
            automatic = update_anchor is None
            if automatic:
                update_anchor = self._on_anchor_monitor()
            if update_anchor:
                self._refresh_anchor(automatic)
            save_cfg(self.cfg)
        except Exception as ex:
            wlog(f'SAVE   save_geometry error: {ex}')

    def _refresh_anchor(self, automatic):
        """Write the home anchor from the saved geometry. An automatic save
        keeps the hardware identity the anchor holds when Windows gives none
        at that moment (a screen enumerated again after sleep, a remote
        session): written empty, it was lost until the next sure home. A
        drag writes what it finds (third review of #18)."""
        anchor = self._compute_anchor(self.cfg['x'], self.cfg['y'],
                                      self.cfg['width'], self.cfg['height'])
        if not anchor:
            return
        old = self.cfg.get('anchor')
        if automatic and not anchor.get('id') and isinstance(old, dict) and old.get('id'):
            anchor['id'] = old['id']
            anchor['others'] = anchor.get('others') or old.get('others') or []
        self.cfg['anchor'] = anchor

    def _save_geometry_user(self, e=None):
        """Move-drag release: persist geometry AND refresh the home anchor (the
        user deliberately moved the widget).

        Not user=True: that flag governs the per-bar-count WIDTH memory, and a
        move says nothing about width. The floor follows the reset text and can
        push the window wider on its own; without this distinction the next time
        the user nudged the widget across the desktop, that width would be
        written down as a deliberate choice and handed back at every launch.
        """
        self._drag_on = False
        self._save_geometry(e, update_anchor=True)

    def _save_geometry_resize(self, e=None):
        """Resize-dot release: the one gesture that states a width, so the one
        that may write (or clear) the saved width for this bar count."""
        self._save_geometry(e, update_anchor=True, user=True)

    def _geometry_watchdog(self):
        """Keep the widget where the user put it across live monitor changes.

        Repositions only when the set of connected monitors changes, so it never
        fights manual dragging. On a layout change: if the home monitor is back,
        return the widget to its anchored spot; if the home spot is now off every
        screen, rescue it onto the primary. Between layout changes only an
        all-off-screen safety net can act (which normal use never triggers).
        Either way the save leaves the home anchor alone unless the widget is
        surely back on its own monitor (_on_anchor_monitor), so a temporary
        rescue never erases where the user placed it."""
        try:
            x, y = self.root.winfo_x(), self.root.winfo_y()
            w, h = self.root.winfo_width(), self.root.winfo_height()
            sig = _monitor_signature()
            if sig != self._mon_sig:
                self._mon_sig = sig
                target = self._resolve_anchor(w, h) or (x, y)
                nx, ny, _moved = _place_on_screen(target[0], target[1], w, h)
                if (nx, ny) != (x, y):
                    wlog(f'WATCH  layout changed -> move ({x},{y}) to ({nx},{ny})')
                    self.cfg['x'], self.cfg['y'] = nx, ny
                    self.root.geometry(f'+{nx}+{ny}')
                    self.root.update_idletasks()
                    self._save_geometry()
            else:
                nx, ny, moved = _place_on_screen(x, y, w, h)
                if moved:
                    wlog(f'WATCH  off all monitors ({x},{y}) -> rescued to ({nx},{ny})')
                    self.cfg['x'], self.cfg['y'] = nx, ny
                    self.root.geometry(f'+{nx}+{ny}')
                    self.root.update_idletasks()
                    self._save_geometry()
        except Exception as ex:
            wlog(f'WATCH  geometry_watchdog error: {ex}')
        finally:
            self.root.after(GEOMETRY_WATCH_MS, self._geometry_watchdog)

    # ── Monitor-anchored position (survives layout / resolution changes) ──

    def _compute_anchor(self, x, y, w, h):
        """Describe the position relative to the nearest corner of the monitor
        it sits on, so it can be reproduced after a resolution or layout change.
        Uses monitor bounds (taskbar area included) so a widget parked on the
        taskbar keeps its edge placement. The monitor is kept three ways, for
        _find_anchor_monitor: its hardware identity, its name and its bounds;
        the identities of the other screens connected go with them, for
        _on_anchor_monitor to know a twin of the same model."""
        info = _monitor_of(x, y, w, h, _MONITOR_DEFAULTTONEAREST)
        if not info:
            return None
        device, (ml, mt, mr, mb), _wk = info
        left = (x + w / 2) < (ml + mr) / 2
        top = (y + h / 2) < (mt + mb) / 2
        dx = int(x - ml) if left else int(mr - (x + w))
        dy = int(y - mt) if top else int(mb - (y + h))
        others = [i for i in (_monitor_id(d) for d, _m in _enum_monitors() if d != device) if i]
        return {'device': device, 'id': _monitor_id(device), 'others': others,
                'mon': [ml, mt, mr, mb],
                'corner': ('t' if top else 'b') + ('l' if left else 'r'),
                'dx': dx, 'dy': dy}

    def _find_anchor_monitor(self, a):
        """Locate the saved anchor monitor among the connected ones. Returns
        (l, t, r, b) or None.

        The \\\\.\\DISPLAYn device names are not stable across boots (docks,
        USB-C/DisplayPort adapters, GPU enumeration order): after a restart the
        same two screens can come back with their names swapped. Matched by name
        first, the widget pinned on the primary opened on the secondary at the
        same corner offset (seen on 2026-11-06: anchor DISPLAY1 at
        [0,0,1920,1080], DISPLAY1 now the left screen). So, most reliable first:
          0. its hardware identity (_monitor_id), when the anchor has one and
             exactly one connected screen gives it: the screen itself, wherever
             it is and whatever its name or role today (another screen made the
             primary looks, by name and bounds, exactly like swapped names);
          1. same name and same bounds: nothing changed;
          2. same bounds: the layout is the same, the names moved;
          3. the role: the anchor was on the primary (its bounds start at the
             origin, where Windows always puts the primary) -> today's primary;
             a secondary -> today's only secondary, when there is just one;
          4. same name, whatever its role today (a resolution change on a
             secondary with more than two screens; a laptop booted with its lid
             closed, the external that was the secondary now alone and primary).
        Steps 3 and 4 only find the widget a sensible place. Whether that screen
        is its home, which a save may write into the anchor, is for
        _on_anchor_monitor to say, and a guess is not enough for it (review of
        #18).
        """
        mons = [(d, tuple(m)) for d, m in _enum_monitors()]
        if not mons:
            return None
        mid = a.get('id')
        if mid:
            same = [mon for d, mon in mons if _monitor_id(d) == mid]
            if len(same) == 1:
                return same[0]
        dev = a.get('device')
        bounds = tuple(a.get('mon') or ())
        if bounds:
            for device, mon in mons:
                if mon == bounds and device == dev:
                    return mon
            for _device, mon in mons:
                if mon == bounds:
                    return mon
        primary = _primary_bounds()
        if bounds and primary:
            was_primary = bounds[:2] == (0, 0)
            if was_primary:
                return primary
            others = [mon for _d, mon in mons if mon != primary]
            if len(others) == 1:
                return others[0]
        if dev:
            for device, mon in mons:
                if device == dev:
                    return mon
        return None

    def _resolve_anchor(self, w, h):
        """Turn a saved anchor into an (x, y) on a currently-connected monitor,
        or None when there is no anchor or the anchor monitor is gone (then the
        raw saved coords + _place_on_screen take over)."""
        a = self.cfg.get('anchor')
        if not isinstance(a, dict):
            return None
        mon = self._find_anchor_monitor(a)
        if not mon:
            return None
        ml, mt, mr, mb = mon
        corner = a.get('corner', 'bl')
        dx = int(a.get('dx', 0))
        dy = int(a.get('dy', 0))
        top = corner[:1] == 't'
        left = corner[1:2] == 'l'
        x = (ml + dx) if left else (mr - dx - w)
        y = (mt + dy) if top else (mb - dy - h)
        return int(x), int(y)

    # ── Shared dialog / popup helpers ───────────────

    def _virtual_bounds(self):
        """Return (x, y, w, h) of the full virtual desktop (all monitors).

        winfo_screenwidth() only reports the primary monitor; a widget on a
        secondary display would otherwise be clamped back to primary. vroot*
        gives the full multi-monitor bounding box so popups stay with the
        widget.
        """
        return (
            self.root.winfo_vrootx(),
            self.root.winfo_vrooty(),
            self.root.winfo_vrootwidth(),
            self.root.winfo_vrootheight(),
        )

    def _widget_monitor_area(self):
        """Full bounds (l, t, r, b) of the monitor the widget currently sits on,
        falling back to the virtual desktop when it cannot be resolved.

        Full bounds, not the work area: the widget is meant to be parked on the
        taskbar, which sits outside the work area. Measuring against the work
        area would treat the widget as below the screen and push every popup up
        by the taskbar's height, leaving a large fixed gap above the widget.
        (_place_on_screen uses full bounds for the same reason.)
        """
        info = _monitor_of(self.root.winfo_x(), self.root.winfo_y(),
                           max(1, self.root.winfo_width()),
                           max(1, self.root.winfo_height()),
                           _MONITOR_DEFAULTTONEAREST)
        if info:
            return info[1]      # rcMonitor: taskbar area included
        vx, vy, vw, vh = self._virtual_bounds()
        return (vx, vy, vx + vw, vy + vh)

    def _place_popup(self, dw, dh, prefer='above'):
        """Position a popup next to the widget, preferring above it.

        Clamped to the work area of the monitor the widget is on, not to the
        virtual desktop: that bounding box spans every screen, so clamping to
        it let a popup straddle two monitors instead of staying whole on one.
        """
        ml, mt, mr, mb = self._widget_monitor_area()
        wx = self.root.winfo_x() + (self.root.winfo_width() - dw) // 2
        widget_top = self.root.winfo_y()
        widget_bottom = widget_top + self.root.winfo_height()
        if prefer == 'above':
            wy = widget_top - dh - SCREEN_MARGIN
            if wy < mt + SCREEN_MARGIN:
                wy = widget_bottom + SCREEN_MARGIN
        else:
            wy = widget_bottom + SCREEN_MARGIN
            if wy + dh > mb - TASKBAR_GAP:
                wy = widget_top - dh - SCREEN_MARGIN
        wx = max(ml + SCREEN_MARGIN, min(wx, mr - dw - SCREEN_MARGIN))
        wy = max(mt + SCREEN_MARGIN, min(wy, mb - dh - TASKBAR_GAP))
        return wx, wy

    def _place_submenu(self, dw, dh):
        """Right-aligned submenu anchored to the widget, virtual-desktop safe."""
        vx, vy, vw, vh = self._virtual_bounds()
        wx = self.root.winfo_rootx() + self.root.winfo_width() - dw
        widget_bottom = self.root.winfo_rooty() + self.root.winfo_height()
        if widget_bottom + dh > vy + vh - TASKBAR_GAP:
            # Not enough room below: open upward, flush above the widget top.
            wy = self.root.winfo_rooty() - dh - 2
        else:
            # Open downward, flush to the widget's actual bottom edge. (Was
            # widget_top + TITLE_H, which assumed a title bar and so misaligned
            # in essential mode, where there is none.)
            wy = widget_bottom + 2
        wx = max(vx + SCREEN_MARGIN, min(wx, vx + vw - dw - SCREEN_MARGIN))
        wy = max(vy + SCREEN_MARGIN, min(wy, vy + vh - dh - TASKBAR_GAP))
        return wx, wy

    def _build_titlebar(self, dlg, title):
        """Standard draggable title bar with close button. Same look everywhere."""
        tb = tk.Frame(dlg, bg=BG_TITLE, height=DLG_TB_HEIGHT)
        tb.pack(fill='x')
        tb.pack_propagate(False)
        title_lbl = tk.Label(tb, text=title, font=FT_DLG_TITLE, fg=FG,
                             bg=BG_TITLE, padx=12)
        title_lbl.pack(side='left')
        close_btn = tk.Label(tb, text='\u2715', font=('Segoe UI', 10),
                             fg=DIM, bg=BG_TITLE, cursor='hand2', padx=12, pady=4)
        close_btn.pack(side='right')
        close_btn.bind('<Button-1>', lambda e: self._close_dialog(dlg))
        close_btn.bind('<Enter>', lambda e: close_btn.config(fg=FG, bg=CLOSE_HV))
        close_btn.bind('<Leave>', lambda e: close_btn.config(fg=DIM, bg=BG_TITLE))

        def drag_s(e): dlg._dx, dlg._dy = e.x, e.y

        def drag_m(e):
            # Only with the button really held, as the widget (_drag_move).
            if self._primary_down():
                dlg.geometry(f'+{dlg.winfo_x()+e.x-dlg._dx}+{dlg.winfo_y()+e.y-dlg._dy}')
        for w in (tb, title_lbl):
            w.bind('<Button-1>', drag_s)
            w.bind('<B1-Motion>', drag_m)
        return tb

    def dp(self, x):
        """Scale a 96-DPI baseline pixel value to the current display DPI."""
        return int(round(x * self.dpi_scale))

    def _dlg_size(self, w, h):
        """Scale a 96-DPI dialog size to the display DPI and clamp it to the
        widget's monitor, so a dialog never renders wider or taller than the
        screen. Fonts (points) and pill paddings (dp) already grow with DPI;
        the frame must grow with them or its content clips at 125%+ scaling."""
        ml, mt, mr, mb = self._widget_monitor_area()
        return (min(self.dp(w), (mr - ml) - 2 * SCREEN_MARGIN),
                min(self.dp(h), (mb - mt) - 2 * SCREEN_MARGIN))

    def _primary_pill(self, parent, text, cmd, enabled=True):
        """Primary pill button (Claude orange). Padding scales with DPI so
        the pill keeps proportional whitespace around the (point-scaled)
        text at any Windows DPI setting."""
        px = self.dp(PILL_PAD_PRIMARY_X)
        py = self.dp(PILL_PAD_PRIMARY_Y)
        if enabled:
            return make_pill_button(
                parent, text=text, font=FT_DLG_BTN_B,
                fg='#FFFFFF', bg=CLAUDE, hover_bg=PRIMARY_HV, cmd=cmd,
                padx=px, pady=py)
        return make_pill_button(
            parent, text=text, font=FT_DLG_BTN_B,
            fg=DIM, bg=BAR_BG, hover_bg=BAR_BG, cmd=lambda: None,
            padx=px, pady=py)

    def _chosen_pill(self, parent, text, cmd):
        """The selected option among small pills: same size, Claude fill."""
        return make_pill_button(
            parent, text=text, font=FT_DLG_HINT, fg='#ffffff', bg=CLAUDE,
            hover_bg=CLAUDE, cmd=cmd,
            padx=self.dp(12), pady=self.dp(5))

    def _pill_flow(self, parent, items, width):
        """Lay small pills left to right, wrapping to a new line when the next
        one would not fit. Label lengths differ by half between languages, so a
        single row is a guess that only holds in the language it was tried in.
        """
        rows = [tk.Frame(parent, bg=parent.cget('bg'))]
        rows[0].pack(fill='x')
        used = 0
        for label, cmd, chosen in items:
            maker = self._chosen_pill if chosen else self._small_pill
            pill = maker(rows[-1], label, cmd)
            pill.update_idletasks()
            need = pill.winfo_reqwidth() + self.dp(6)
            if used and used + need > width:
                pill.destroy()
                rows.append(tk.Frame(parent, bg=parent.cget('bg')))
                rows[-1].pack(fill='x', pady=(6, 0))
                used = 0
                pill = maker(rows[-1], label, cmd)
                pill.update_idletasks()
                need = pill.winfo_reqwidth() + self.dp(6)
            pill.pack(side='left', padx=(0, self.dp(6)))
            used += need
        return rows

    def _small_pill(self, parent, text, cmd):
        """Compact secondary pill, for rows that hold several actions."""
        return make_pill_button(
            parent, text=text, font=FT_DLG_HINT, fg=FG, bg=SOFT_BG,
            hover_bg=SOFT_BG_HV, cmd=cmd,
            padx=self.dp(12), pady=self.dp(5))

    def _outline_pill(self, parent, text, cmd, icon=None):
        """Secondary pill drawn as an outline in Claude orange.

        Used for the one action in a dialog that leaves the widget: it reads
        as a link rather than a command, without competing with the filled
        buttons next to it."""
        # The icon is an arrow glyph, so it takes the geometry font: the emoji
        # family draws it boxed, and the Japanese family draws it full-width.
        # The border scales with the display like the padding does, or it would
        # thin out to a hairline at 200% and above.
        return make_pill_button(
            parent, text=text, font=FT_DLG_BTN, fg=FG, bg=BG, hover_bg=SOFT_BG,
            cmd=cmd, outline=CLAUDE, outline_w=self.dp(1),
            icon=icon, icon_font=FT_DOT if icon else None,
            padx=self.dp(PILL_PAD_SECONDARY_X),
            pady=self.dp(PILL_PAD_SECONDARY_Y))

    def _secondary_pill(self, parent, text, cmd, icon=None):
        """Secondary pill button (soft surface). Padding scales with DPI."""
        return make_pill_button(
            parent, text=text, font=FT_DLG_BTN,
            fg=FG, bg=SOFT_BG, hover_bg=SOFT_BG_HV, cmd=cmd,
            icon=icon, icon_font=FT_EMOJI_11 if icon else None,
            padx=self.dp(PILL_PAD_SECONDARY_X),
            pady=self.dp(PILL_PAD_SECONDARY_Y))

    def _close_dialog(self, dlg):
        """Close a dialog from its X or from Escape, unless it asks to stay.

        A dialog sets `hold_open` to a callable while it is writing something
        that must not be abandoned halfway (a switch of the Claude Code
        account): closing it then would lose the result the user is waiting
        for, while the write went on regardless.
        """
        hold = getattr(dlg, 'hold_open', None)
        try:
            if hold is not None and hold():
                return
            dlg.destroy()
        except tk.TclError:
            pass

    # ── Showing windows whole (see "Showing a window whole" at the top) ──

    def _prepare(self, win, rounded=True):
        """Map a new toplevel off every screen and cloak it, its corners
        already rounded: from here on it is built, placed and painted where
        it belongs with nothing of it showing, until _present. Call it once
        overrideredirect is set. A window DWM will not cloak shows as it is
        placed, as every window used to."""
        win._revealed = False       # the user has seen it at least once
        win._rounded = rounded
        win._cloaked = False
        try:
            win.geometry(f'+{_PARK}+{_PARK}')
            win.update_idletasks()      # mapped out there: its frame exists now
            if rounded:
                dwm_round(win)
            win._cloaked = _set_cloak(_frame_of(win), True)
        except tk.TclError:
            return
        if not win._cloaked and not getattr(Widget, '_cloak_warned', False):
            Widget._cloak_warned = True
            wlog('SHOW   windows cannot be cloaked here: they show as they are placed')

    def _present(self, win, place, then=None, gone=None):
        """Show a prepared window, or one held still, once it is whole.

        `place` puts the window where it belongs and returns its geometry. It
        is called again until it no longer changes what it did last time,
        whoever called it then: a <Configure> handler can still change what
        the window needs (a row cutting its text to its column), and the
        height has to be the last one. After each placement the paint
        messages it caused are delivered at once (_paint_now), so that Tk
        draws the window once for the move and the paint together rather
        than once for each: measured, the account page was drawn three times
        on the way out. When nothing moves and nothing waits to be painted,
        the window is uncloaked in one go. `then` runs right after it shows;
        `gone` if it is destroyed before. A window still settling after half
        a second is shown as it is, and the log says so.

        The steps run on the main window's clock, not the popup's: a popup
        destroyed with a step pending would leave Tk a callback to nowhere.
        """
        raw = getattr(place, '_raw', place)

        def placed():
            geo = raw()
            win._geo = geo
            return geo

        placed._raw = raw
        win._place = placed
        run = getattr(win, '_presenting', None)
        if run is not None:
            # A run is under way: it takes this change in, and its callbacks.
            if then:
                run['then'].append(then)
            if gone:
                run['gone'].append(gone)
            return
        run = {'then': [then] if then else [], 'gone': [gone] if gone else [],
               'rounds': 0, 'until': time.monotonic() + 0.5}
        win._presenting = run

        def alive():
            try:
                return bool(win.winfo_exists())
            except tk.TclError:
                return False

        def late():
            return time.monotonic() > run['until']

        def finish(callbacks):
            win._presenting = None
            for fn in callbacks:
                try:
                    fn()
                except Exception as e:
                    wlog(f'SHOW   after showing a window: {type(e).__name__}: '
                         f'{_redact(str(e))}')

        def settle():
            if not alive():
                return finish(run['gone'])
            try:
                before = getattr(win, '_geo', None)
                geo = win._place()
                win.update_idletasks()
            except tk.TclError:
                return finish(run['gone'])
            _paint_now(win)
            if geo != before and run['rounds'] < 8 and not late():
                run['rounds'] += 1
                self.root.after(0, settle)
                return
            # A timer, queued behind the Expose events those paint messages
            # became: they are handled first, and show() draws what they asked
            # for before anything is uncloaked. Not an idle callback: every
            # update_idletasks runs those, and a change made meanwhile (a pill
            # button measures itself with one) ran show() in its middle and
            # uncloaked a list rebuilt halfway (review of 2026-09-27).
            self.root.after(0, show)

        def show():
            if not alive():
                return finish(run['gone'])
            try:
                win.update_idletasks()
                before = getattr(win, '_geo', None)
                geo = win._place()
                win.update_idletasks()
            except tk.TclError:
                return finish(run['gone'])
            if not late():
                if geo != before:
                    self.root.after(0, settle)
                    return
                if _unpainted(win):
                    _paint_now(win)
                    self.root.after(0, show)
                    return
            else:
                wlog('SHOW   a window was still settling after 500 ms: shown as it was')
            win._revealed = True
            if getattr(win, '_cloaked', False):
                try:
                    if getattr(win, '_rounded', True):
                        # Again, cheap: Windows has been seen to drop it on a move.
                        dwm_round(win)
                    _gdi_flush()
                    _set_cloak(_frame_of(win), False)
                except tk.TclError:
                    pass
                win._cloaked = False
            finish(run['then'])

        self.root.after(0, settle)

    def _hold(self, win):
        """Keep what the user sees of a window on show still while it changes.

        A still picture of it (_Still) takes its place and the real one is
        cloaked behind it; _present brings it back, and takes the picture
        away, once it is whole again. Call it BEFORE the change: what Tk has
        painted, the user has seen. Nothing to do for a window not on show
        yet, or one already held; without a picture (the window is on no
        screen, or Windows refused) the change shows as it always did."""
        if (not getattr(win, '_revealed', False) or getattr(win, '_still', None) is not None
                or getattr(win, '_presenting', None) is not None):
            return
        try:
            hwnd = _frame_of(win)
            still = _Still(hwnd, getattr(win, '_rounded', True))
        except Exception:
            return
        if not _set_cloak(hwnd, True):
            still.close()
            return
        win._cloaked = True
        win._still = still
        if not getattr(win, '_still_watch', False):
            # Closed while held (Save, Cancel, a window of its kind taking its
            # place): the picture goes with it at once, not at the next step.
            win._still_watch = True
            win.bind('<Destroy>',
                     lambda e: self._drop_still(win) if e.widget is win else None,
                     add='+')
        self.root.after_idle(lambda: self._present(
            win, win._place, then=lambda: self._drop_still(win),
            gone=lambda: self._drop_still(win)))

    @staticmethod
    def _drop_still(win):
        still = getattr(win, '_still', None)
        win._still = None
        if still is not None:
            still.close()

    def _take_still(self, win):
        """A still picture of a window on show, handed to whoever will stand
        in its place: its own, if it is held, or a new one. None when there
        is nothing on show to picture."""
        own = getattr(win, '_still', None)
        if own is not None:
            win._still = None
            return own
        if not getattr(win, '_revealed', False) or getattr(win, '_cloaked', False):
            return None
        try:
            return _Still(_frame_of(win), getattr(win, '_rounded', True))
        except Exception:
            return None

    def _build_dialog_frame(self, title, dw, dh, key=None):
        """Create a Toplevel with the standard chrome. Returns (dlg, body).

        `key` names the kind of window. Opening one while another of the same
        kind is still up closes the old one first: the same menu entry clicked
        twice used to stack two Accounts windows, and nothing is gained by
        having two of anything here. The new one is built from scratch rather
        than the old one raised, so it shows the current state. The old one
        still goes at once, as it always did, but a still picture of it stays
        on screen until the new one shows, and the new one opens where the old
        one was: a page drawn again after a gesture no longer blinks out and
        back.

        Same title bar, padding, rounded corners and screen-clamped placement
        for every dialog. `dh` is a minimum: the dialog is cloaked from its
        first map (_prepare), and once the caller has populated `body` it is
        measured and placed until its height stops changing, then shown whole
        (_present). Measured once, it came out short: rows that cut their text
        to their column, among others, settle only after the first layout.

        Layout contract for callers: pack the bottom controls (the button row,
        and anything else that must never disappear) BEFORE the content that
        fills the middle. Tk allocates space in packing order, so whenever a
        dialog is shorter than its content, the widgets packed last are the
        ones squeezed out.
        """
        stand_in, anchor = None, None
        if key is not None:
            old = self._dialogs.get(key)
            try:
                live = old is not None and bool(old.winfo_exists())
            except tk.TclError:
                live = False
            if live:
                if getattr(old, '_revealed', False):
                    stand_in = self._take_still(old)
                    anchor = (old.winfo_x(), old.winfo_y(),
                              old.winfo_y() + old.winfo_height())
                else:
                    # Still being built out of sight: whatever stood in for the
                    # window before it stands in for this one.
                    stand_in, old._stand_in = getattr(old, '_stand_in', None), None
                    anchor = getattr(old, '_anchor', None)
                try:
                    old.destroy()
                except tk.TclError:
                    pass
        dlg = tk.Toplevel(self.root)
        if key is not None:
            self._dialogs[key] = dlg
        self._open_dialogs.append(dlg)
        dlg.title(title)
        dlg.configure(bg=BG)
        dlg.overrideredirect(True)
        dlg.attributes('-topmost', True)
        dlg.resizable(False, False)
        dlg.geometry(f'{dw}x{dh}')
        self._prepare(dlg)
        dlg._stand_in = stand_in
        dlg._anchor = anchor
        dlg._place_args = (dw, dh)
        dlg._place = lambda: self._place_dialog(dlg, *dlg._place_args)

        self._build_titlebar(dlg, title)

        body = tk.Frame(dlg, bg=BG)
        body.pack(fill='both', expand=True,
                  padx=DLG_PAD_X, pady=(DLG_PAD_TOP, DLG_PAD_BTM))
        dlg.bind('<Escape>', lambda e: self._close_dialog(dlg))

        def drop_stand_in():
            still, dlg._stand_in = getattr(dlg, '_stand_in', None), None
            if still is not None:
                still.close()

        # Once the caller has built it. The picture of the window it replaces
        # goes the moment it shows, or when it is closed before.
        self.root.after_idle(lambda: self._present(
            dlg, dlg._place, then=drop_stand_in, gone=drop_stand_in))
        return dlg, body

    def _keep_clear(self, x, top, w, h, lo, hi):
        """Where a dialog on show goes when it changes (_place_dialog).

        Where it is, while it is on its screen (its top between lo and hi) and
        clear of the widget. Otherwise the nearest place that is both: just
        above the widget, just below it, or back on the screen, SCREEN_MARGIN
        away from the widget; when no side has room for the margin, as far
        from the widget as the screen allows, touching it at worst, as
        _place_popup put a dialog below it (fourth review of 2026-09-27: held
        to the margin alone, a dialog with room below for itself but not for
        the margin stayed over the widget). Where it is, back on its screen,
        when no place is: its buttons stay reachable, over the widget if they
        must, as they always did.

        🔴 No memory of which side of the widget a dialog was on, and no exact
        comparison of edges: the second and third reviews of 2026-09-27 found
        a remembered side going stale in six ways (the widget dragged, grown by
        one pixel less during its animation, the dialog nudged, the side with
        no room left while the other had). What counts is where the two are.
        Touching the widget, or closer to it than SCREEN_MARGIN, is still clear:
        only a dialog that has to move is given the margin."""
        rx, ry, rw, rh = self._widget_rect()
        hi = max(lo, hi)

        def clear(t, gap=0):
            return not (x < rx + rw and rx < x + w and t < ry + rh + gap
                        and ry - gap < t + h)

        if lo <= top <= hi and clear(top):
            return top
        here = min(max(top, lo), hi)
        above, below = ry - SCREEN_MARGIN - h, ry + rh + SCREEN_MARGIN
        places = [t for t in (here, above, below)
                  if lo <= t <= hi and clear(t, SCREEN_MARGIN)]
        if not places:
            places = [t for t in (here, min(max(above, lo), hi),
                                  min(max(below, lo), hi))
                      if clear(t)]
        if places:
            return min(places, key=lambda t: abs(t - top))
        return here

    def _dialog_seat(self, x, top, w, h):
        """How a dialog at (x, top, w, h) sits against the widget now: 'above'
        or 'below' it and clear of it, or None (beside it, or over it)."""
        rx, ry, rw, rh = self._widget_rect()
        if not (x < rx + rw and rx < x + w):
            return None
        if top + h <= ry:
            return 'above'
        if top >= ry + rh:
            return 'below'
        return None

    def _widget_rect(self):
        return (self.root.winfo_x(), self.root.winfo_y(),
                self.root.winfo_width(), self.root.winfo_height())

    def _place_dialog(self, dlg, dw, dh_floor=0):
        """Give a dialog the height its content asks for, and its place.

        Until it first shows, the place comes from that height, as it always
        did: above the widget and clear of it, below when there is no room. A
        dialog with a part that can open later (dlg._reserve: the account
        page's advanced options, the key form behind the login way) is placed
        where its whole height fits clear of the widget, above or below, so
        that the part unfolds downward; when no side has room for all of it,
        it is placed for its own height and lifted by what the screen allows.
        A dialog opened in the place of one of its kind opens where that one
        was (dlg._anchor).

        🔴 Once it has shown, its top edge stays where the user saw it or
        dragged it: the dialog grows and shrinks downward, and moves only when
        it would leave its screen or cover the widget, to the nearest place
        that does neither (_keep_clear). It used to be placed afresh above the
        widget on every change, so every change moved its top edge and
        everything in it. A dialog on show is held still while it changes
        (_hold).

        dh_floor sets a minimum height (for dialogs that look better with some
        breathing room than shrink-wrapped); the content still wins when
        larger, and the screen caps both. Returns the geometry applied.

        A dialog whose middle scrolls (dlg._scrolls, _scroll_area) is held to
        its screen's work area instead, the taskbar left out: the whole of it
        is then always in reach, and the middle scrolls."""
        shown = getattr(dlg, '_revealed', False)
        if shown:
            self._hold(dlg)
        dlg._place_args = (dw, dh_floor)
        dlg.update_idletasks()
        anchor = getattr(dlg, '_anchor', None)
        scrolls = getattr(dlg, '_scrolls', False)
        work = None
        if shown or anchor:
            if shown:
                x, top = dlg.winfo_x(), dlg.winfo_y()
                seen_bottom = top + dlg.winfo_height()
            else:
                x, top, seen_bottom = anchor
            info = _monitor_of(x, top, dw, max(1, seen_bottom - top),
                               _MONITOR_DEFAULTTONEAREST)
            ml, mt, mr, mb = info[1] if info else self._widget_monitor_area()
            if scrolls and info:
                work = info[2]
            room = ((work[3] - work[1]) - SCREEN_MARGIN if work
                    else (mb - mt) - 2 * SCREEN_MARGIN)
            need = min(max(dh_floor, dlg.winfo_reqheight()), room)
            x = max(ml + SCREEN_MARGIN, min(x, mr - dw - SCREEN_MARGIN))
            if work:
                # Down to the taskbar's edge, not under it, and clear of
                # the widget: a margin of its own above the edge moved the
                # top of a page growing downward (test_showing 3e), and a
                # clamp after the search for a clear place could put the
                # page back over the widget (review of the fixes after 2.11).
                top = self._keep_clear(x, top, dw, need, work[1] + SCREEN_MARGIN,
                                       work[3] - need)
            else:
                top = self._keep_clear(x, top, dw, need, mt + SCREEN_MARGIN,
                                       mb - TASKBAR_GAP - need)
        else:
            ml, mt, mr, mb = self._widget_monitor_area()
            if scrolls:
                info = _monitor_of(self.root.winfo_x(), self.root.winfo_y(),
                                   max(1, self.root.winfo_width()),
                                   max(1, self.root.winfo_height()),
                                   _MONITOR_DEFAULTTONEAREST)
                work = info[2] if info else None
            room = ((work[3] - work[1]) - SCREEN_MARGIN if work
                    else (mb - mt) - 2 * SCREEN_MARGIN)
            need = min(max(dh_floor, dlg.winfo_reqheight()), room)
            reserve = getattr(dlg, '_reserve', 0)
            whole = min(room, need + reserve)
            x, top = self._place_popup(dw, whole)
            if not (reserve and self._dialog_seat(x, top, dw, whole)):
                # No side of the widget has room for the whole of it (review
                # of 2026-09-27: placed for the two heights anyway, the page
                # was clamped onto the widget). Its own height, as before,
                # and above the widget as much of the rest as the screen has.
                x, top = self._place_popup(dw, need)
                if reserve and self._dialog_seat(x, top, dw, need) == 'above':
                    top = max(mt + SCREEN_MARGIN, top - reserve)
            if work:
                # The place found, held to the work area and still clear
                # of the widget (_keep_clear), as in the branch above.
                top = self._keep_clear(x, top, dw, need, work[1] + SCREEN_MARGIN,
                                       work[3] - need)
        dlg.geometry(f'{dw}x{need}+{x}+{top}')
        # What _present compares the next placement with, whoever asked
        # for this one.
        dlg._geo = (dw, need, x, top)
        return dlg._geo

    def _scroll_area(self, dlg, parent, start=0.0):
        """The middle of a dialog, in a frame that scrolls when the dialog is
        held to its screen (dlg._scrolls, _place_dialog). Returns the frame to
        build the middle in; what was packed in `parent` before (the bottom
        row, first by the layout contract of _build_dialog_frame) stays where
        it is, always in view. `start`: where it was scrolled to, for a page
        drawn again in the place of one that scrolled (dlg._scroll_canvas).

        The account page with a limit reset, an outcome above it and its
        advanced options open ran past a 1080p screen at 150% (measured on
        2026-10-18: 1064 px for 1032), its buttons under the taskbar. The bar
        sits in the dialog's right margin, so the content keeps its width
        whether it shows or not; the wheel scrolls from anywhere on the page,
        and the bar can be dragged."""
        dlg._scrolls = True
        area = tk.Frame(parent, bg=BG)
        area.pack(fill='both', expand=True)
        # Height 1, not Tk's default of about 270: the dialog is measured from
        # what the canvas asks for, which is the content's height.
        canvas = tk.Canvas(area, bg=BG, highlightthickness=0, bd=0, height=1,
                           yscrollincrement=self.dp(20))
        canvas.pack(fill='both', expand=True)
        inner = tk.Frame(canvas, bg=BG)
        item = canvas.create_window(0, 0, window=inner, anchor='nw')
        dlg._scroll_canvas = canvas
        bar = tk.Canvas(dlg, bg=BG, highlightthickness=0, bd=0, width=self.dp(6))
        state = {'shown': False, 'drag': None, 'start': start or None, 'drawing': False,
                 'wheel': 0}

        def draw_bar(*_view):
            # Also the canvas's yscrollcommand: every change of its view comes
            # here, one made by code too, not only the wheel and the bar. Not
            # again from inside itself (the yview_moveto calls below).
            if state['drawing']:
                return
            state['drawing'] = True
            try:
                if state['start'] is not None and getattr(dlg, '_revealed', False):
                    state['start'] = None       # on show: the user scrolls now
                total = max(1, inner.winfo_reqheight())
                seen = canvas.winfo_height()
                if seen <= 1 or total <= seen + 1:
                    if state['shown']:
                        bar.place_forget()
                        state['shown'] = False
                    canvas.yview_moveto(0)
                    return
                if state['start'] is not None:
                    # Drawn again (reopen): the line just used stays in view,
                    # where it was, not at the top; held until the page shows,
                    # as it is built, measured and placed: dropped the first
                    # time the half-built content fitted, it came back at the
                    # top (review of the fixes after 2.11).
                    canvas.yview_moveto(state['start'])
                if not state['shown']:
                    bar.place(in_=canvas, relx=1.0, x=(DLG_PAD_X - self.dp(6)) // 2,
                              rely=0, relheight=1.0, width=self.dp(6))
                    state['shown'] = True
                top, bottom = canvas.yview()
                # The canvas's height, which the bar always has (relheight=1.0):
                # the bar's own was the one before the placer had resized it, and
                # the first thumb of a page came out a third of its length.
                h = max(1, seen)
                y0 = int(top * h)
                y1 = max(y0 + self.dp(24), int(bottom * h))
                r = self.dp(3)
                bar.delete('all')
                bar.create_rectangle(0, y0 + r, self.dp(6), y1 - r, fill=DIM, outline='')
                bar.create_oval(0, y0, self.dp(6), y0 + 2 * r, fill=DIM, outline='')
                bar.create_oval(0, y1 - 2 * r, self.dp(6), y1, fill=DIM, outline='')
            finally:
                state['drawing'] = False

        def on_inner(_e=None):
            # The canvas asks for the whole content: the dialog takes it when
            # the screen has room, and the rest scrolls when it does not.
            canvas.configure(scrollregion=(0, 0, inner.winfo_reqwidth(),
                                           inner.winfo_reqheight()),
                             height=inner.winfo_reqheight())
            draw_bar()

        def on_canvas(e):
            canvas.itemconfigure(item, width=e.width)
            draw_bar()

        def on_wheel(e):
            # A mouse notch (120) scrolls 3 units, and the small deltas of a
            # precision touchpad add up to the same distance: divided one by
            # one, they rounded every scroll away; taken by their sign, each
            # scrolled a whole notch and the page ran from end to end at the
            # slightest swipe (review of the fixes after 2.11).
            if not state['shown'] or not e.delta:
                return
            state['wheel'] += e.delta
            units = int(state['wheel'] / 40)
            if units:
                state['wheel'] -= units * 40
                canvas.yview_scroll(-units, 'units')
                draw_bar()

        def drag_start(e):
            state['drag'] = (e.y, canvas.yview()[0])

        def drag_move(e):
            if state['drag'] is None:
                return
            y, top = state['drag']
            canvas.yview_moveto(top + (e.y - y) / max(1, bar.winfo_height()))
            draw_bar()

        canvas.configure(yscrollcommand=draw_bar)
        inner.bind('<Configure>', on_inner)
        canvas.bind('<Configure>', on_canvas)
        dlg.bind('<MouseWheel>', on_wheel, add='+')
        bar.bind('<Button-1>', drag_start)
        bar.bind('<B1-Motion>', drag_move)
        bar.bind('<ButtonRelease-1>', lambda e: state.update(drag=None))
        return inner

    # ── W11 Styled Menu ─────────────────────────────

    def _prewarm_menu(self):
        """Create and discard a dummy Toplevel + emoji Label off-screen.

        Tk Toplevel creation is slow the first time (OS-level window class
        init) and Segoe UI Emoji glyph loading is similarly lazy. Doing both
        once at startup means the real first menu open is snappy instead
        of stalling for several seconds.
        """
        try:
            dummy = tk.Toplevel(self.root)
            dummy.overrideredirect(True)
            dummy.geometry('1x1+-20000+-20000')
            # Touch the emoji font so Windows caches the glyph metrics.
            lbl = tk.Label(dummy, text='\U0001F30D', font=FT_EMOJI)
            lbl.pack()
            dummy.update_idletasks()
            dummy.destroy()
        except Exception as e:
            wlog(f'PREWARM  failed: {e}')

    def _show_menu(self, e=None):
        wlog('MENU   _show_menu called')
        self._hide_tooltips()   # the menu opens over the same surface
        if self._menu_win and self._menu_win.winfo_exists():
            wlog('MENU   toggle: closing existing menu')
            self._close_menu()
            return 'break'

        # Dismiss the update banner so it can't compete with the menu for
        # Z-order / focus. User can re-trigger via Check for updates.
        self._dismiss_update_banner()

        m = tk.Toplevel(self.root)
        self._menu_win = m
        m.overrideredirect(True)
        m.attributes('-topmost', True)
        m.configure(bg=MENU_BG)
        # Cloaked from its first map (_prepare) and shown whole (_present).
        # Built off-screen, as it was, it came onto the screen before Windows
        # had painted any of it, and was painted there under the user's eyes.
        self._prepare(m)
        wlog('MENU   toplevel created')

        mode_label = (t('menu_mode_normal')
                      if self._essential or (self._rings and self._rings_strip)
                      else t('menu_mode_essential'))

        # Quick actions at the top, then one row per category. Each category
        # opens a side flyout with its settings (Adobe-style cascading menu),
        # keeping this main column short and scannable.
        self._menu_row(m, t('menu_refresh'), lambda: self._menu_do(self._refresh_by_hand),
                       icon=ICON_REFRESH, icon_ft=FT_MDL2_MENU)
        self._menu_row(m, mode_label, lambda: self._menu_do(self._toggle_essential),
                       icon='\u21F5\uFE0E', icon_ft=FT_EMOJI_11)
        self._menu_row(m, t('menu_layout_bars' if self._rings else 'menu_layout_rings'),
                       lambda: self._menu_do(self._toggle_rings),
                       icon='\u25CB' if not self._rings else '\u2630', icon_ft=FT_EMOJI_11)
        self._menu_sep(m)
        def category(key, icon, icon_ft, label):
            row = self._menu_row(m, label, None, icon=icon, icon_ft=icon_ft,
                                 trailing='\u203A')
            self._bind_subtree(row, '<Button-1>',
                               lambda e, k=key, rr=row: self._open_flyout(k, rr))

        # \uD83D\uDD34 Laid out again in 2.13, on the user's word that the menu had grown
        # complex and confusing, with things in places that made no sense.
        # One page per question: whose numbers (Accounts), what is on the
        # widget (What to show), how it looks (Appearance), when it reads and
        # what it says (Refresh & alerts), the rest (General).
        # Accounts is a destination, not a category: its flyout held the
        # accounts dialog and a single link, and the link now sits inside that
        # dialog. One row, one click, one window.
        self._menu_row(m, t('menu_accounts'),
                       lambda: self._menu_do(self._accounts_dialog),
                       icon=ICON_KEY, icon_ft=FT_MDL2_MENU)
        # Which accounts and which bars: one page whatever the number of
        # accounts. With one, the bars were under Display; with several, on
        # a page of their own: the same choice in two places.
        category('show', '\u2611\uFE0E', FT_EMOJI, t('menu_cat_show'))
        category('display', '\U0001F3A8\uFE0E', FT_EMOJI, t('menu_cat_display'))
        category('data', '\U0001F514\uFE0E', FT_EMOJI, t('menu_cat_data'))
        category('general', '\u2699\uFE0E', FT_EMOJI, t('menu_cat_general'))
        self._menu_sep(m)
        self._menu_row(m, t('menu_quit'), lambda: self._menu_do(self._quit),
                       icon='\u2715', icon_ft=FT_EMOJI)
        tk.Label(m, text=f'v{APP_VERSION}', font=FT_DLG_HINT, fg=DIM, bg=MENU_BG,
                 anchor='w', padx=14, pady=4).pack(fill='x')

        def place():
            m.update_idletasks()
            mw = max(m.winfo_reqwidth(), 220)
            mh = m.winfo_reqheight() + 4  # small bottom breathing room
            bx, by = self._place_submenu(mw, mh)
            m.geometry(f'{mw}x{mh}+{bx}+{by}')
            return (mw, mh, bx, by)

        mw, mh, bx, by = place()
        wlog(f'MENU   size={mw}x{mh} pos=({bx},{by})')
        self._present(m, place, then=lambda: self._lift_menu(m))
        m.bind('<Escape>', lambda e: self._close_menu())
        self._bind_menu_autoclose(m)
        m.focus_set()
        # Stop the click from propagating to ancestor widgets that also bind
        # <Button-1> or <Button-3> to _show_menu (in essential mode several
        # children share the same binding, which would fire _show_menu twice
        # and toggle the menu shut).
        return 'break'

    # ── Menu building blocks ─────────────────────────

    @staticmethod
    def _bind_subtree(w, seq, fn):
        w.bind(seq, fn)
        for c in w.winfo_children():
            Widget._bind_subtree(c, seq, fn)

    def _menu_sep(self, parent):
        tk.Frame(parent, bg=BAR_BG, height=1).pack(fill='x', padx=12, pady=4)

    def _menu_section(self, parent, text):
        """A quiet heading. It takes the surface it sits on: the same label is
        used inside dialogs, where the menu's own shade drew a visible band."""
        try:
            surface = parent.cget('bg')
        except tk.TclError:
            surface = MENU_BG
        tk.Label(parent, text=text, font=FT_DLG_HINT, fg=DIM, bg=surface,
                 anchor='w', padx=14, pady=2).pack(fill='x', pady=(6, 0))

    def _menu_do(self, fn):
        """Terminal menu action: close the whole menu, then run the command."""
        self._close_menu()
        fn()

    def _menu_row(self, parent, text, command=None, *, icon=None, icon_ft=None,
                  marker=None, marker_fg=None, trailing=None, text_ft=None,
                  tip=None, buttons=()):
        """One menu / flyout row. `icon` is a glyph (with icon_ft) or a
        PhotoImage; `marker` is a leading radio/check glyph; `trailing` is a
        right-aligned glyph (category arrow / state); `text_ft` overrides the
        row font for labels the menu font cannot render; `tip` shows an
        explanatory tooltip on hover; `buttons`, (glyph, action or None)
        pairs at the right end, each a click of its own (None: shown dim, as
        the arrow that cannot move an account further). Binds hover, and
        click to `command`."""
        row = tk.Frame(parent, bg=MENU_BG, cursor='hand2' if command else 'arrow')
        row.pack(fill='x')
        cells = [row]
        if marker is not None:
            mk = tk.Label(row, text=marker, font=FT_MARK, width=2, padx=2, pady=5,
                          fg=(marker_fg or CLAUDE), bg=MENU_BG)
            mk.pack(side='left')
            cells.append(mk)
        if icon is not None:
            cell = tk.Frame(row, bg=MENU_BG, width=ICON_CELL_W, height=ICON_CELL_H)
            cell.pack(side='left', pady=2)
            cell.pack_propagate(False)
            # Anything that is not a glyph is an image. Testing for
            # tk.PhotoImage missed the tinted one, which is an
            # ImageTk.PhotoImage and not a subclass of it: the row then drew
            # the image's internal name as text.
            if icon_ft is None and not isinstance(icon, str):
                il = tk.Label(cell, image=icon, bg=MENU_BG, bd=0, highlightthickness=0)
            else:
                il = tk.Label(cell, text=icon, font=icon_ft, fg=FG, bg=MENU_BG)
            il.pack(expand=True)
            cells += [cell, il]
        lead = 0 if (marker is not None or icon is not None) else 14
        tl = tk.Label(row, text=text, font=(text_ft or FT_MENU), fg=FG, bg=MENU_BG,
                      anchor='w', pady=5)
        tl.pack(side='left', fill='x', expand=True, padx=(lead, 12))
        cells.append(tl)
        if trailing is not None:
            tr = tk.Label(row, text=trailing, font=FT_MARK, fg=DIM, bg=MENU_BG, pady=5)
            tr.pack(side='right', padx=(0, 12))
            cells.append(tr)
        extras = []
        for k, (glyph, action) in enumerate(reversed(list(buttons))):
            b = tk.Label(row, text=glyph, font=FT_MARK, bg=MENU_BG, pady=5, padx=3,
                         fg=FG if action else BAR_BG,
                         cursor='hand2' if action else 'arrow')
            b.pack(side='right', padx=(0, 9 if k == 0 else 0))
            if action:
                b.bind('<Button-1>', lambda e, a=action: (a(), 'break')[1])
            extras.append(b)

        def paint(bg):
            for c in cells + extras:
                try:
                    c.config(bg=bg)
                except tk.TclError:
                    pass
        for c in cells + extras:
            c.bind('<Enter>', lambda e: paint(HOVER_BG), add='+')
            c.bind('<Leave>', lambda e: paint(MENU_BG), add='+')
        for c in cells:
            if command:
                c.bind('<Button-1>', lambda e, cm=command: cm())
            if tip:
                self._tooltip(c, tip, delay=500)
        return row

    # ── Category side flyouts ────────────────────────

    def _open_flyout(self, cat, anchor):
        """Open (or toggle) the side flyout for a category next to its row."""
        if (self._flyout_cat == cat and self._flyout_win
                and self._flyout_win.winfo_exists()):
            self._close_flyout()
            return
        self._close_flyout()
        self._flyout_cat = cat
        self._flyout_anchor = anchor
        m = tk.Toplevel(self.root)
        self._flyout_win = m
        m.overrideredirect(True)
        m.attributes('-topmost', True)
        m.configure(bg=MENU_BG)
        # Cloaked from its first map and shown whole, as the menu (_prepare).
        self._prepare(m)
        self._populate_flyout(cat, m)

        def place():
            # Level with the row it belongs to, whatever it holds now: a
            # rebuild keeps its top edge.
            m.update_idletasks()
            mw = max(m.winfo_reqwidth(), 200)
            mh = m.winfo_reqheight() + 6
            fx, fy = self._place_flyout(mw, mh, anchor)
            m.geometry(f'{mw}x{mh}+{fx}+{fy}')
            return (mw, mh, fx, fy)

        place()
        self._present(m, place, then=lambda: self._lift_menu(m))
        # Autoclose on the flyout too: a widget click must dismiss the menu even
        # when focus currently sits in the flyout (e.g. after a bar toggle).
        self._bind_focus_autoclose(m)

    def _close_flyout(self):
        m = self._flyout_win
        if m and m.winfo_exists():
            m.destroy()
        self._flyout_win = None
        self._flyout_cat = None

    def _rebuild_flyout(self):
        """Repopulate the open flyout in place after a stateful toggle.

        Held still meanwhile (_hold): destroyed and filled again in view, its
        rows used to come back one by one."""
        m = self._flyout_win
        cat = self._flyout_cat
        if not m or not m.winfo_exists() or not cat:
            return
        self._hold(m)
        for c in m.winfo_children():
            c.destroy()
        self._populate_flyout(cat, m)
        getattr(m, '_place', lambda: None)()
        self._lift_menu(m)

    def _flyout_set(self, fn):
        """Apply a stateful change from a flyout, then refresh it so the new
        state (radio dot / ON-OFF label) shows without closing the flyout.

        A toggle can resize the widget, which briefly bounces focus and would
        otherwise trip the autoclose. Reset the grace period on the menu and
        flyout first so that focus bounce is ignored; a later widget click
        (past the grace window) still closes the menu normally."""
        now = time.monotonic()
        for win in (self._menu_win, self._flyout_win):
            if win is not None:
                win._opened_at = now
        fn()
        self._rebuild_flyout()

    def _place_flyout(self, fw, fh, anchor):
        """Place a flyout beside the MAIN menu, aligned to its right edge with a
        small gap (or its left edge if there is no room on the right), and
        vertically level with the clicked category row. Clamped into the work
        area."""
        GAP = 2
        menu = self._menu_win
        try:
            ay = anchor.winfo_rooty()
        except Exception:
            ay = 100
        try:
            mlx = menu.winfo_rootx()
            mrx = mlx + menu.winfo_width()
        except Exception:
            mlx, mrx = 100, 300
        info = _monitor_of(mlx, ay, max(1, mrx - mlx), fh, _MONITOR_DEFAULTTONEAREST)
        wl, wt, wr, wb = info[2] if info else (0, 0, 1920, 1080)
        x = mrx + GAP                    # sit just to the right of the menu
        if x + fw > wr:                  # no room on the right -> left of the menu
            x = mlx - fw - GAP
        x = max(wl, min(x, wr - fw))
        y = max(wt, min(ay - 4, wb - fh))
        return int(x), int(y)

    def _populate_flyout(self, cat, m):
        # One page per question (2.13, _show_menu). What the widget looks like
        # here; what is on it under What to show.
        if cat == 'display':
            dyn = self.cfg.get('bar_dynamic', False)
            self._menu_row(m, (t('menu_colors_dynamic') if dyn else t('menu_colors_fixed')),
                           lambda: self._flyout_set(lambda: self._toggle_bar_dynamic(close=False)),
                           icon='\U0001F3A8︎', icon_ft=FT_EMOJI, tip=t('tip_colors'))
            # How many equal parts the weekly bar is shown in.
            #
            # 🔴 One row that opens a window, not one row per number:
            # measured on 2026-09-21, eight more rows took this flyout to
            # 1092px at 150% scaling against 1020px of usable height on a
            # 1080p screen, and a menu does not scroll.
            split = int(self.cfg.get('weekly_split', 0) or 0)
            self._menu_row(m, t('menu_split') + ': ' + (
                t('split_parts').format(n=split) if split in SPLIT_CHOICES
                else t('split_none')),
                lambda: self._menu_do(self._split_dialog),
                icon='\U0001F4C5\ufe0e', icon_ft=FT_EMOJI, tip=t('tip_split'))
            sync_on = self.cfg.get('show_sync_time', True)
            self._menu_row(m, (t('menu_sync_on') if sync_on else t('menu_sync_off')),
                           lambda: self._flyout_set(lambda: self._toggle_sync_time(close=False)),
                           icon='\U0001F552︎', icon_ft=FT_EMOJI, tip=t('tip_sync'))
            self._menu_sep(m)
            self._menu_section(m, t('menu_reset_label'))
            r_time = self.cfg.get('show_reset_time', True)
            self._menu_row(m, (t('menu_reset_time_on') if r_time else t('menu_reset_time_off')),
                           lambda: self._flyout_set(lambda: self._toggle_reset_part('time', close=False)),
                           icon='\U0001F553︎', icon_ft=FT_EMOJI, tip=t('tip_reset_time'))
            r_left = self.cfg.get('show_reset_left', True)
            self._menu_row(m, (t('menu_reset_left_on') if r_left else t('menu_reset_left_off')),
                           lambda: self._flyout_set(lambda: self._toggle_reset_part('left', close=False)),
                           icon='\u23F3︎', icon_ft=FT_EMOJI, tip=t('tip_reset_left'))
            self._menu_sep(m)
            cd = self.cfg.get('countdown_display', 'dot')
            self._menu_section(m, t('menu_countdown'))
            self._menu_row(m, t('countdown_dot'),
                           lambda: self._flyout_set(lambda: self._set_countdown_mode('dot', close=False)),
                           marker=('●' if cd == 'dot' else '○'), tip=t('tip_countdown_dot'))
            self._menu_row(m, t('countdown_full'),
                           lambda: self._flyout_set(lambda: self._set_countdown_mode('full', close=False)),
                           marker=('●' if cd == 'full' else '○'), tip=t('tip_countdown_full'))
            self._menu_sep(m)
            self._menu_section(m, t('menu_theme'))
            theme = self.cfg.get('theme', 'dark')
            for value, label in (('dark', t('theme_dark')), ('light', t('theme_light'))):
                # Another theme restarts the widget at once (_set_theme).
                self._menu_row(m, label,
                               lambda v=value: self._menu_do(lambda: self._set_theme(v)),
                               marker=('\u25cf' if theme == value else '\u25cb'))
        elif cat == 'show':
            if len([a for a in self.cfg.get('accounts', []) if a.get('id')]) < 2:
                # One account: its bars. They were under Display, and with
                # several accounts on a page of their own: one place now.
                self._menu_section(m, t('menu_essential_bars'))
                for code, name in self._bar_labels().items():
                    self._ess_bar_row(m, code, name, locked=False)
                return
            accounts = [a for a in self.cfg.get('accounts', []) if a.get('id')]
            on_show = active_account(self.cfg)
            self._menu_section(m, t('menu_accounts_shown'))
            # In the order the widget draws them, which the arrows change
            # (2.13): the first on the left of a strip, on top elsewhere.
            last = len(accounts) - 1
            for k, a in enumerate(accounts):
                self._menu_row(
                    m, self._account_label(a, 28),
                    lambda i=a['id']: self._flyout_set(
                        lambda: self._toggle_account_shown(i)),
                    marker=('' if a.get('hidden') else '\u2713'),
                    buttons=(('\u25B2', (lambda i=a['id']: self._flyout_set(
                                 lambda: self._move_account(i, -1))) if k else None),
                             ('\u25BC', (lambda i=a['id']: self._flyout_set(
                                 lambda: self._move_account(i, 1))) if k < last else None)))
            first = self.cfg.get('active_first', True)
            self._menu_row(m, t('menu_active_first'),
                           lambda: self._flyout_set(self._toggle_active_first),
                           marker=('\u2713' if first else ''), tip=t('tip_active_first'))
            self._menu_sep(m)
            self._menu_section(m, t('menu_essential_bars'))
            for a in accounts:
                if a.get('hidden'):
                    continue
                # Under each account's name, the limits it has, by the names
                # they go by on the widget.
                tk.Label(m, text=self._account_label(a, 30), font=FT_MENU, fg=DIM,
                         bg=MENU_BG, anchor='w', padx=14, pady=2).pack(fill='x', pady=(4, 0))
                labels = (self._bar_labels() if a is on_show else self._labels_of(
                    a, (self._others.get(a['id']) or {}).get('data')))
                for code, name in labels.items():
                    self._ess_bar_row(m, code, name, locked=False, acc=a)
        elif cat == 'data':
            cur = self._effective_refresh_ms() // 1000
            self._menu_row(m, f"{t('menu_refresh_interval')} ({_every_text(cur)})",
                           lambda: self._menu_do(self._show_interval_dialog),
                           icon='⏳︎', icon_ft=FT_EMOJI)
            self._menu_sep(m)
            notif = self.cfg.get('notifications_enabled', True)
            self._menu_row(m, (t('menu_notifications_on') if notif else t('menu_notifications_off')),
                           lambda: self._flyout_set(self._toggle_notifications),
                           icon='\U0001F514︎', icon_ft=FT_EMOJI, tip=t('tip_notifications'))
            self._menu_sep(m)
            # Whether the widget can reach claude.ai: a question about reading,
            # beside how often it reads (2.13; it was under General).
            self._menu_row(m, t('menu_selftest'),
                           lambda: self._menu_do(self._selftest_dialog),
                           icon='\U0001F50D︎', icon_ft=FT_EMOJI,
                           tip=t('selftest_hint'))
        elif cat == 'general':
            self._menu_section(m, t('menu_language'))
            for code, name, ft in (('en', 'English', None), ('it', 'Italiano', None),
                                   ('ja', '日本語', FT_MENU_JP),
                                   ('pt-BR', 'Português (Brasil)', None)):
                self._menu_row(m, name,
                               lambda c=code: self._menu_do(lambda: self._set_language(c)),
                               marker=('●' if code == _current_lang else '○'),
                               text_ft=ft)
            self._menu_sep(m)
            auto = self._autostart_enabled()
            self._menu_row(m, (t('menu_autostart_on') if auto else t('menu_autostart_off')),
                           lambda: self._flyout_set(self._toggle_autostart),
                           icon='\U0001F680︎', icon_ft=FT_EMOJI, tip=t('tip_autostart'))
            # Whether the widget has a taskbar button: how it sits in Windows,
            # beside starting with it (2.13; it was under Display).
            tb = self.cfg.get('show_in_taskbar', False)
            self._menu_row(m, (t('menu_taskbar_on') if tb else t('menu_taskbar_off')),
                           lambda: self._flyout_set(self._toggle_taskbar),
                           icon='\U0001F4CC︎', icon_ft=FT_EMOJI, tip=t('tip_taskbar'))
            self._menu_sep(m)
            self._menu_row(m, t('menu_check_updates'),
                           lambda: self._menu_do(self._check_updates_manual),
                           icon='⬆︎', icon_ft=FT_EMOJI)
            self._menu_row(m, t('menu_open_config'),
                           lambda: self._menu_do(self._open_config),
                           icon='{ }', icon_ft=FT_EMOJI)
            gh_icon, gh_font = ((self._gh_icon, None) if self._gh_icon
                                else ('\U0001F4BB︎', FT_EMOJI))
            self._menu_row(m, t('menu_open_repo'),
                           lambda: self._menu_do(self._open_repo),
                           icon=gh_icon, icon_ft=gh_font)

    def _bind_focus_autoclose(self, win):
        """Bind FocusOut on a menu/flyout window so losing focus schedules a
        close. Both the main menu AND the side flyout get this, so a click on
        the widget closes the menu even when focus currently sits in the
        flyout. A short grace period after `_opened_at` ignores transient focus
        bounces during setup and during a settings toggle that resizes the
        widget (which briefly steals focus but must not close the menu)."""
        win._opened_at = time.monotonic()

        def on_focus_out(_e=None):
            if time.monotonic() - win._opened_at < 0.2:
                return
            self.root.after(150, self._close_if_unfocused)

        win.bind('<FocusOut>', on_focus_out)

    def _bind_menu_autoclose(self, m):
        """Close the menu when it loses focus (click-outside, Alt-tab, etc.).

        _show_menu dismisses the update banner before creating the menu, so
        we no longer have a competing topmost window stealing focus - the
        FocusOut pattern that worked up to v2.7.5 is safe again.
        """
        self._bind_focus_autoclose(m)

        # NOACTIVATE means Tk never sees focus move to another application, so
        # FocusOut only fires for clicks on our own window. Poll the global
        # mouse state to also dismiss the menu when the user clicks a different
        # app (the reported bug: the menu stayed open on outside-app clicks).
        if self._menu_click_job is None:
            self._menu_btn_down = self._any_mouse_down()
            self._menu_click_job = self.root.after(40, self._watch_menu_click)

    @staticmethod
    def _any_mouse_down():
        u = ctypes.windll.user32
        return bool(u.GetAsyncKeyState(0x01) & 0x8000 or
                    u.GetAsyncKeyState(0x02) & 0x8000)

    def _watch_menu_click(self):
        """While a menu is open, close it on a mouse click outside BOTH the menu
        and the widget (i.e. on another application). Clicks on the widget or
        inside the menu are left to Tk's own handlers, so the hamburger / right
        click toggle never races with this watcher."""
        m = self._menu_win
        if not m or not m.winfo_exists():
            self._menu_click_job = None
            self._menu_btn_down = False
            return
        try:
            down = self._any_mouse_down()
            if down and not self._menu_btn_down:
                pt = _POINT()
                ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
                if not (self._point_in_widget(m, pt.x, pt.y) or
                        self._point_in_widget(self._flyout_win, pt.x, pt.y) or
                        self._point_in_widget(self.root, pt.x, pt.y)):
                    self._menu_btn_down = down
                    self._close_menu()
                    return
            self._menu_btn_down = down
        except Exception:
            pass
        self._menu_click_job = self.root.after(40, self._watch_menu_click)

    @staticmethod
    def _point_in_widget(w, x, y):
        try:
            wx, wy = w.winfo_rootx(), w.winfo_rooty()
            return (wx <= x < wx + w.winfo_width() and
                    wy <= y < wy + w.winfo_height())
        except Exception:
            return False

    def _close_if_unfocused(self):
        """Close the menu only if focus hasn't returned to it in the meantime.
        Focus inside the side flyout counts as inside the menu, so toggling a
        setting there (which can resize the widget and bounce focus) keeps the
        menu open."""
        m = self._menu_win
        if not m or not m.winfo_exists():
            return
        try:
            focused = m.focus_displayof()
            if focused is None:
                self._close_menu()
                return
            # focus_displayof may return a child of the menu or flyout - walk
            # up to see if the focused widget is inside either Toplevel.
            keep = (m, self._flyout_win)
            t = focused
            while t is not None:
                if t in keep:
                    return  # still inside the menu/flyout - keep open
                t = t.master
            self._close_menu()
        except Exception:
            self._close_menu()

    def _lift_menu(self, m):
        """Force menu Toplevel above everything including the main widget."""
        try:
            hwnd = ctypes.windll.user32.GetParent(m.winfo_id())
            if not hwnd:
                hwnd = m.winfo_id()
            # HWND_TOPMOST=-1, SWP_NOMOVE=2, SWP_NOSIZE=1, SWP_NOACTIVATE=0x10
            ctypes.windll.user32.SetWindowPos(
                hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
        except Exception:
            pass

    def _menu_open(self):
        """Whether the menu, or its flyout, is on screen."""
        for win in (getattr(self, '_menu_win', None), getattr(self, '_flyout_win', None)):
            try:
                if win is not None and win.winfo_exists():
                    return True
            except tk.TclError:
                pass
        return False

    def _close_menu(self):
        self._close_flyout()
        m = self._menu_win
        if m and m.winfo_exists():
            m.destroy()
            wlog('MENU   closed')
        self._menu_win = None
        if getattr(self, '_relayout_after_menu', False):
            # The bars a reading changed while the menu was open (_on_data).
            self._relayout_after_menu = False
            self.root.after(0, self._apply_bar_selection)
        if self._menu_click_job is not None:
            try:
                self.root.after_cancel(self._menu_click_job)
            except Exception:
                pass
            self._menu_click_job = None

    def _set_language(self, code):
        """Apply new language, save to config, retranslate visible UI."""
        set_lang(code)
        # Retarget the named fonts before the labels below get their new text,
        # so a switch to Japanese repaints once instead of flashing the old
        # family under the new strings.
        apply_font_lang(code)
        self.cfg['language'] = code
        save_cfg(self.cfg)
        self._close_menu()
        # Retranslate section labels
        self._relabel_bars()
        self._refresh_others()
        # And the line under each bar, which carries a weekday and the word for
        # 'reset'. Waiting for the refresh below was enough only when it
        # succeeds: on an expired key or offline it never lands, and the old
        # language stayed under a fully translated UI.
        for sec in self._every_section():
            sec.redraw_reset()
        # A translated label is a different width, so the room it needs has to
        # be recomputed with it. Leaving that to the refresh below meant the new
        # text sat under the essential controls for the length of the request,
        # and for good when there is no key to refresh with.
        self._update_minsize()
        self._sync_ess_reset_mode()
        # Refresh to update reset text + any visible messages
        if has_credentials(self.cfg):
            self.refresh()

    def _set_countdown_mode(self, mode, close=True):
        """Apply a countdown display mode, persist it, re-render immediately."""
        self.cfg['countdown_display'] = mode
        save_cfg(self.cfg)
        wlog(f'CDOWN  countdown_display -> {mode}')
        # The numeric form is wider than the dot, and the strip's minimum
        # width accounts for whichever is in use (see _bar_content_w), so the
        # floor has to be recomputed here as it is for the sync-time toggle.
        self._update_minsize()
        if close:
            self._close_menu()
        # Re-render the countdown / dot right away under the new mode without
        # waiting for the next tick: a countdown that runs, with its time
        # left (_retick_countdown; fourth review of 2.13: it showed the next
        # step early, and started one under an error).
        self._set_pulse(False)
        self._apply_dot_phase('off')
        self._retick_countdown()

    def _toggle_sync_time(self, close=True):
        """Show/hide the last-sync time on the bars. The strip's minimum width
        depends on this (the time needs room beside the dot), so re-layout."""
        new = not self.cfg.get('show_sync_time', True)
        self.cfg['show_sync_time'] = new
        save_cfg(self.cfg)
        wlog(f'SYNC   show_sync_time -> {new}')
        if close:
            self._close_menu()
        if self._essential and not self._expanded:
            self._enter_ess_collapsed()
            self._update_minsize()
            self._auto_height()
        self._set_pulse(False)
        self._apply_dot_phase('off')
        self._retick_countdown()

    def _bar_ft(self, code):
        """(fill, track) for a bar: the user's saved colour or the default,
        with the track derived from the fill."""
        fill = self.cfg.get('bar_colors', {}).get(code) or BAR_DEFAULT_FILL[code]
        return fill, derive_track(fill)

    def _set_bar_color(self, code, fill_hex):
        """Persist a per-bar fill colour and apply it live to that bar's normal
        and essential-strip Sections (track derived), and to the other
        accounts' bars and rings, which take their colours from the same
        choice when they are drawn (review of 2.13: they kept the old colour
        until their next reading)."""
        self.cfg.setdefault('bar_colors', {})[code] = fill_hex
        save_cfg(self.cfg)
        fill, track = self._bar_ft(code)
        normal = {'session': self.s_session, 'weekly': self.s_weekly,
                  'sonnet': self.s_sonnet}[code]
        normal.set_colors(fill, track)
        self.ess_bars[code].set_colors(fill, track)
        self._refresh_others()

    def _open_bar_color_picker(self, code):
        self._close_menu()
        self._color_picker_dialog(t('dlg_bar_color'), self._bar_ft(code)[0],
                                  lambda hexv: self._set_bar_color(code, hexv))

    def _avatar_dialog(self, acc, state, on_done):
        """Pick what the account's bubble shows, and in which two colours.

        Works on a draft: the account is written by the details window when it
        is saved, so leaving here with Cancel has to change nothing.
        """
        dw, dh = self._dlg_size(330, 300)
        dlg, body = self._build_dialog_frame(t('dlg_avatar_title'), dw, dh, key='avatar')
        draft = {'color': state['color'],
                 'avatar': dict(state.get('avatar') or {})}
        draft['avatar'].setdefault('kind', 'initials')
        draft['avatar'].setdefault('fg', '#ffffff')
        text_var = tk.StringVar(value=(draft['avatar'].get('text') or ''))

        # Bottom-up first: Tk gives space in packing order, so the controls
        # that must never disappear are packed before the content that grows.
        btns = tk.Frame(body, bg=BG)
        btns.pack(fill='x', side='bottom', pady=(14, 0))
        colors = tk.Frame(body, bg=BG)
        colors.pack(fill='x', side='bottom', pady=(12, 0))

        def confirm():
            av = dict(draft['avatar'])
            av['text'] = (text_var.get() or '').strip()[:3]
            # An empty custom text would show an empty bubble: fall back to
            # the initials rather than to nothing.
            if av['kind'] == 'text' and not av['text']:
                av['kind'] = 'initials'
            if av['kind'] == 'icon' and not av.get('icon'):
                av['kind'] = 'initials'
            on_done(draft['color'], av)
            dlg.destroy()

        self._primary_pill(btns, t('dlg_save'), confirm).pack(side='right')
        self._secondary_pill(btns, t('dlg_cancel'), dlg.destroy).pack(
            side='right', padx=(0, 8))

        # ── what it will look like ──
        preview_host = tk.Frame(body, bg=BG)
        preview_host.pack(pady=(0, 12))

        def preview_acc():
            av = dict(draft['avatar'])
            av['text'] = (text_var.get() or '').strip()[:3]
            return dict(acc, color=draft['color'], avatar=av)

        def draw_preview():
            # Drawn again on the same canvas (_paint_bubble): made anew, the
            # preview blinked with every letter typed.
            shown = preview_host.winfo_children()
            if shown:
                self._paint_bubble(shown[0], preview_acc(), 64)
            else:
                self._account_bubble(preview_host, preview_acc(), size=64).pack()

        # ── initials, a text of your own, or a glyph ──
        kinds = tk.Frame(body, bg=BG)
        kinds.pack(fill='x', pady=(0, 10))
        area = tk.Frame(body, bg=BG)
        area.pack(fill='x')

        def set_kind(kind):
            self._hold(dlg)
            draft['avatar']['kind'] = kind
            render_kinds()
            render_area()
            draw_preview()

        def render_kinds():
            for w in kinds.winfo_children():
                w.destroy()
            cur = draft['avatar'].get('kind')
            self._pill_flow(kinds, [
                (t('avatar_kind_initials'), lambda: set_kind('initials'),
                 cur == 'initials'),
                (t('avatar_kind_text'), lambda: set_kind('text'), cur == 'text'),
                (t('avatar_kind_icon'), lambda: set_kind('icon'), cur == 'icon'),
            ], dw - self.dp(44))

        def pick_icon(glyph):
            self._hold(dlg)
            draft['avatar']['icon'] = glyph
            render_area()
            draw_preview()

        def render_area():
            for w in area.winfo_children():
                w.destroy()
            kind = draft['avatar'].get('kind')
            if kind == 'text':
                wrap = tk.Frame(area, bg=BAR_BG)
                wrap.pack(fill='x')
                ent = tk.Entry(wrap, textvariable=text_var, font=FT_DLG_BODY,
                               bg=BAR_BG, fg=FG, insertbackground=FG, bd=0,
                               relief='flat', highlightthickness=0,
                               justify='center')
                ent.pack(fill='x', ipady=7, ipadx=10)
                ent.bind('<FocusIn>', lambda e: wrap.configure(bg=FOCUS_RING))
                ent.bind('<FocusOut>', lambda e: wrap.configure(bg=BAR_BG))
                ent.bind('<KeyRelease>', lambda e: draw_preview())
                tk.Label(area, text=t('avatar_text_hint'), font=FT_DLG_HINT,
                         fg=DIM, bg=BG, anchor='w').pack(fill='x', pady=(6, 0))
                ent.focus_set()
            elif kind == 'icon':
                grid = tk.Frame(area, bg=BG)
                grid.pack()
                chosen = draft['avatar'].get('icon')
                cw, ch = self.dp(36), self.dp(30)
                for i, glyph in enumerate(AVATAR_ICONS):
                    on = glyph == chosen
                    cell = tk.Canvas(grid, width=cw, height=ch,
                                     bg=CLAUDE if on else SOFT_BG,
                                     highlightthickness=0, bd=0, cursor='hand2')
                    cell.create_text(cw / 2, ch / 2, text=glyph,
                                     fill='#ffffff' if on else FG,
                                     font=('Segoe MDL2 Assets', 13))
                    cell.grid(row=i // 6, column=i % 6, padx=2, pady=2)
                    cell.bind('<Button-1>', lambda e, g=glyph: pick_icon(g))
                    if not on:
                        cell.bind('<Enter>',
                                  lambda e, c=cell: c.configure(bg=SOFT_BG_HV))
                        cell.bind('<Leave>',
                                  lambda e, c=cell: c.configure(bg=SOFT_BG))
            else:
                tk.Label(area, text=account_initials(acc.get('name')),
                         font=FT_DLG_HINT, fg=DIM, bg=BG, anchor='w').pack(
                             fill='x')
            # The window was measured for the section it opened on; the glyph
            # grid is three times taller than a text field, so it is measured
            # again every time the section changes.
            self._place_dialog(dlg, dw, dh_floor=dh)

        # ── the two colours ──
        def swatch_row(label, presets, current, on_set):
            tk.Label(colors, text=label, font=FT_DLG_HINT, fg=DIM, bg=BG,
                     anchor='w').pack(fill='x', pady=(0, 4))
            row = tk.Frame(colors, bg=BG)
            row.pack(fill='x', pady=(0, 8))
            for hexv in presets:
                c = tk.Canvas(row, width=26, height=26, bg=BG,
                              highlightthickness=0, bd=0, cursor='hand2')
                if hexv.lower() == (current or '').lower():
                    c._ring = _dot_image(26, FG)
                    c.create_image(13, 13, image=c._ring, anchor='center')
                c._img = _dot_image(18, hexv)
                c.create_image(13, 13, image=c._img, anchor='center')
                c.pack(side='left', padx=(0, 6))
                c.bind('<Button-1>', lambda e, hv=hexv: on_set(hv))
            self._small_pill(row, t('dlg_custom'),
                             lambda: self._color_picker_dialog(
                                 label, current, on_set)).pack(side='left')

        def set_bg(hexv):
            self._hold(dlg)
            draft['color'] = hexv
            render_colors()
            draw_preview()

        def set_fg(hexv):
            self._hold(dlg)
            draft['avatar']['fg'] = hexv
            render_colors()
            draw_preview()

        def render_colors():
            for w in colors.winfo_children():
                w.destroy()
            swatch_row(t('avatar_bg'), _BUBBLE_COLORS, draft['color'], set_bg)
            swatch_row(t('avatar_fg'), AVATAR_FG_PRESETS,
                       draft['avatar'].get('fg'), set_fg)

        render_kinds()
        render_colors()
        render_area()
        draw_preview()
        self._place_dialog(dlg, dw, dh_floor=dh)

    def _color_picker_dialog(self, title, initial, on_pick):
        """In-tool HSV colour picker: preset swatches + a saturation/value
        square, a hue strip and a hex field, all kept in sync."""
        dw, dh = self._dlg_size(300, 320)
        dlg, body = self._build_dialog_frame(title, dw, dh, key='color_picker')
        SVW, SVH, HUEH = dw - 40, self.dp(140), self.dp(14)
        st = {'h': 0.0, 's': 1.0, 'v': 1.0, 'sv': None, 'hue': None}
        r, g, b = [c / 255 for c in _hex_to_rgb(initial)]
        st['h'], st['s'], st['v'] = colorsys.rgb_to_hsv(r, g, b)

        def cur_hex():
            rr, gg, bb = colorsys.hsv_to_rgb(st['h'], st['s'], st['v'])
            return _rgb_to_hex((rr * 255, gg * 255, bb * 255))

        prow = tk.Frame(body, bg=BG)
        prow.pack(fill='x', pady=(0, 10))
        tk.Label(prow, text=t('dlg_presets'), font=FT_DLG_HINT, fg=DIM,
                 bg=BG).pack(side='left', padx=(0, 8))
        for hexv in BAR_PRESETS:
            c = tk.Canvas(prow, width=22, height=22, bg=BG, highlightthickness=0,
                          bd=0, cursor='hand2')
            c._img = _dot_image(18, hexv)
            c.create_image(11, 11, image=c._img, anchor='center')
            c.pack(side='left', padx=(0, 6))
            c.bind('<Button-1>', lambda e, hv=hexv: set_hex(hv))

        sv = tk.Canvas(body, width=SVW, height=SVH, highlightthickness=0,
                       bd=0, cursor='crosshair')
        sv.pack()
        hue = tk.Canvas(body, width=SVW, height=HUEH, highlightthickness=0,
                        bd=0, cursor='crosshair')
        hue.pack(pady=(8, 0))

        prow2 = tk.Frame(body, bg=BG)
        prow2.pack(fill='x', pady=(10, 0))
        preview = tk.Canvas(prow2, width=26, height=26, bg=BG,
                            highlightthickness=0, bd=0)
        preview.pack(side='left')
        hexvar = tk.StringVar()
        hexwrap = tk.Frame(prow2, bg=BAR_BG, padx=1, pady=1)
        hexwrap.pack(side='left', padx=(10, 0))
        hexentry = tk.Entry(hexwrap, textvariable=hexvar, font=FT_DLG_BODY,
                            bg=BAR_BG, fg=FG, insertbackground=FG, bd=0,
                            highlightthickness=0, relief='flat', width=9)
        hexentry.pack(ipady=5, ipadx=8)

        def render_sv():
            img = Image.new('RGB', (SVW, SVH))
            px = img.load()
            h = st['h']
            for yy in range(SVH):
                vv = 1 - yy / (SVH - 1)
                for xx in range(SVW):
                    rr, gg, bb = colorsys.hsv_to_rgb(h, xx / (SVW - 1), vv)
                    px[xx, yy] = (int(rr * 255), int(gg * 255), int(bb * 255))
            st['sv'] = ImageTk.PhotoImage(img)
            sv.delete('all')
            sv.create_image(0, 0, image=st['sv'], anchor='nw')
            mx, my = st['s'] * (SVW - 1), (1 - st['v']) * (SVH - 1)
            ring = '#000000' if st['v'] > 0.55 else '#ffffff'
            sv.create_oval(mx - 5, my - 5, mx + 5, my + 5, outline=ring, width=2)

        def render_hue():
            img = Image.new('RGB', (SVW, HUEH))
            px = img.load()
            for xx in range(SVW):
                rr, gg, bb = colorsys.hsv_to_rgb(xx / (SVW - 1), 1, 1)
                col = (int(rr * 255), int(gg * 255), int(bb * 255))
                for yy in range(HUEH):
                    px[xx, yy] = col
            st['hue'] = ImageTk.PhotoImage(img)
            hue.delete('all')
            hue.create_image(0, 0, image=st['hue'], anchor='nw')
            hx = st['h'] * (SVW - 1)
            hue.create_rectangle(hx - 2, 0, hx + 2, HUEH, outline='#ffffff', width=2)

        def render_preview():
            preview.delete('all')
            preview._img = _dot_image(24, cur_hex())
            preview.create_image(13, 13, image=preview._img, anchor='center')
            hexvar.set(cur_hex())

        def set_hex(hv):
            try:
                rr, gg, bb = [c / 255 for c in _hex_to_rgb(hv)]
            except Exception:
                return
            st['h'], st['s'], st['v'] = colorsys.rgb_to_hsv(rr, gg, bb)
            render_sv()
            render_hue()
            render_preview()

        def on_sv(e):
            st['s'] = min(1.0, max(0.0, e.x / (SVW - 1)))
            st['v'] = min(1.0, max(0.0, 1 - e.y / (SVH - 1)))
            render_sv()
            render_preview()

        def on_hue(e):
            st['h'] = min(1.0, max(0.0, e.x / (SVW - 1)))
            render_sv()
            render_hue()
            render_preview()

        sv.bind('<Button-1>', on_sv)
        sv.bind('<B1-Motion>', on_sv)
        hue.bind('<Button-1>', on_hue)
        hue.bind('<B1-Motion>', on_hue)

        def on_hex(e=None):
            v = hexvar.get().strip()
            if not v.startswith('#'):
                v = '#' + v
            if re.fullmatch(r'#[0-9a-fA-F]{6}', v):
                set_hex(v)
        hexentry.bind('<Return>', on_hex)
        hexentry.bind('<FocusOut>', on_hex)

        btns = tk.Frame(body, bg=BG)
        btns.pack(fill='x', side='bottom', pady=(14, 0))

        def confirm():
            on_pick(cur_hex())
            dlg.destroy()
        self._primary_pill(btns, t('dlg_save'), confirm).pack(side='right')
        self._secondary_pill(btns, t('dlg_cancel'), dlg.destroy).pack(
            side='right', padx=(0, 8))

        render_sv()
        render_hue()
        render_preview()
        self._place_dialog(dlg, dw)

    def _apply_split(self, parts=None):
        """Put the split on every copy of the weekly bar: the account on
        show's two, and the other accounts' in their blocks and in the strip
        (review of 2.13: the strip's were left whole until their next reading)."""
        if parts is None:
            parts = self.cfg.get('weekly_split', 0)
        for bar in (self.s_weekly, self.ess_bars['weekly']):
            bar.set_split(parts)
        for made in getattr(self, '_others_rows', {}).values():
            if 'weekly' in made['rows']:
                made['rows']['weekly'].set_split(parts)
        for made in getattr(self, '_strip_others', {}).values():
            if 'weekly' in made['bars']:
                made['bars']['weekly'].set_split(parts)

    def _set_split(self, parts, close=True):
        """Choose in how many equal parts the weekly bar is shown."""
        self.cfg['weekly_split'] = int(parts)
        save_cfg(self.cfg)
        wlog(f'SPLIT  weekly_split -> {parts}')
        self._apply_split(parts)
        if close:
            self._close_menu()

    def _split_dialog(self):
        """Choose in how many equal parts the weekly bar is shown.

        🔴 Rebuilt on 2026-09-25 from what the user found in the first
        version: a row of pills that ran past the window and cut the "7" in
        half, pills of different sizes (the chosen one was a primary pill,
        bigger by construction), an "Off" nobody could read as "remove the
        split", and a paragraph that explained nothing. One control of equal
        segments, the bar itself shown as it will look, and the way back
        named for what it does.
        """
        dw, dh = self._dlg_size(420, 220)
        dlg, body = self._build_dialog_frame(t('menu_split'), dw, dh, key='split')
        # The body's own width: its padding is not scaled, so a scaled guess
        # left the selector short of the bar under it, by 8 px at 100% and by
        # 56 at 200% (review of 2026-09-26).
        inner_w = dw - 2 * DLG_PAD_X

        # Bottom controls first (see the layout contract in _build_dialog_frame).
        bottom = tk.Frame(body, bg=BG)
        bottom.pack(fill='x', side='bottom')
        tk.Frame(bottom, bg=BAR_BG, height=1).pack(fill='x', pady=(14, 12))
        buttons = tk.Frame(bottom, bg=BG)
        buttons.pack(fill='x')
        self._secondary_pill(buttons, t('cc_ui_close'), dlg.destroy).pack(side='right')
        remove_host = tk.Frame(buttons, bg=BG)
        remove_host.pack(side='left')

        tk.Label(body, text=t('split_intro'), font=FT_DLG_HINT, fg=DIM, bg=BG,
                 anchor='w', justify='left',
                 wraplength=inner_w).pack(fill='x', pady=(0, 12))
        seg_host = tk.Frame(body, bg=BG)
        seg_host.pack(fill='x')

        # The weekly bar as it will look, with the user's own number when there
        # is one. The bar on the widget may not even be on show - the strip can
        # hold the session bar alone - and a choice whose effect cannot be seen
        # is a choice made blind.
        src = self.s_weekly
        prev = Section(body, src.lbl.cget('text'), src._fill, src._track)
        prev.frame.pack_configure(padx=0, pady=(16, 0))
        prev._dynamic = src._dynamic
        if src._state == 'ok':
            prev.update(src._pct, src._resets_at)
        else:
            # No reading yet: the divisions on an empty bar and no number. It
            # used to show 30%, and any number here reads as the user's own
            # (review of 2026-09-26).
            prev._no_number = True
            prev.update(0, None)
            prev.lbl_sub.config(text='')

        def chosen():
            v = int(self.cfg.get('weekly_split', 0) or 0)
            return v if v in SPLIT_CHOICES else 0

        def render():
            for w_ in seg_host.winfo_children():
                w_.destroy()
            for w_ in remove_host.winfo_children():
                w_.destroy()
            now = chosen()
            self._segmented(seg_host, [(v, str(v)) for v in SPLIT_CHOICES],
                            now, pick, inner_w).pack(anchor='w')
            if now:
                self._secondary_pill(remove_host, t('split_remove'),
                                     lambda: pick(0)).pack(side='left')
            prev.set_split(now)

        def pick(value):
            self._set_split(value, close=False)
            if seg_host.winfo_exists():
                self._hold(dlg)
                render()

        render()
        self._place_dialog(dlg, dw, dh_floor=dh)

    def _segmented(self, parent, options, selected, on_pick, width):
        """A row of equal segments, one of them chosen.

        One control rather than a row of pills: a pill sizes itself to its
        text and to its style, so no row of them comes out even, and a row
        that does not fit simply runs off the edge of the window.
        """
        n = len(options)
        width, h = int(width), self.dp(32)
        seg = width / n
        cv = tk.Canvas(parent, width=width, height=h, bg=BG,
                       highlightthickness=0, bd=0, cursor='hand2')
        state = {'hover': None}

        def paint():
            # 🔴 Images, not Tk ovals: the ovals are drawn without
            # antialiasing, so at this size the curves came out as steps and
            # the chosen pill had a one-pixel bump under each rounded end,
            # where the oval reached lower than the rectangle between them.
            # The same 4x-rendered pills the buttons use.
            cv.delete('all')
            cv.create_image(0, 0, image=_render_pill_image(width, h, SOFT_BG),
                            anchor='nw')
            for i, (value, label) in enumerate(options):
                x0, x1 = round(i * seg), round((i + 1) * seg)
                on = value == selected
                if on or state['hover'] == i:
                    colour = CLAUDE if on else SOFT_BG_HV
                    # The inset scales with the rest, or at 150-200% the
                    # chosen pill all but filled its track.
                    inset = self.dp(3)
                    cv.create_image(x0 + inset, inset, anchor='nw',
                                    image=_render_pill_image(x1 - x0 - 2 * inset,
                                                             h - 2 * inset, colour))
                cv.create_text((x0 + x1) / 2, h / 2, text=label,
                               font=FT_DLG_BTN_B if on else FT_DLG_BTN,
                               fill='#FFFFFF' if on else FG)

        def at(x):
            return max(0, min(n - 1, int(x // seg)))

        def hover(e):
            state['hover'] = at(e.x)
            paint()

        def leave(_e):
            state['hover'] = None
            paint()

        cv.bind('<Button-1>', lambda e: on_pick(options[at(e.x)][0]))
        cv.bind('<Motion>', hover)
        cv.bind('<Leave>', leave)
        paint()
        return cv

    def _toggle_bar_dynamic(self, close=True):
        """Switch the whole widget between the fixed per-bar palette and the
        percentage-driven one (all bars then share the usage-level colours)."""
        new = not self.cfg.get('bar_dynamic', False)
        self.cfg['bar_dynamic'] = new
        save_cfg(self.cfg)
        wlog(f'PALETTE bar_dynamic -> {new}')
        for sec in self._every_section():
            sec.set_dynamic(new)
        # The rings too, drawn from the choice when they are drawn (review of
        # 2.13: they kept the old palette until the next reading).
        if self._rings:
            self._refresh_rings()
        if close:
            self._close_menu()

    def _ess_bar_row(self, m, code, name, locked, acc=None):
        """One bar of "Bars to show": the account on show's, or `acc`'s."""
        mine = acc is None or acc.get('id') == self.cfg.get('active_account')
        selected = code in (self._chosen_bar_ids() if acc is None
                            else self._bar_ids_of(acc))
        row = tk.Frame(m, bg=MENU_BG, cursor='arrow' if locked else 'hand2')
        row.pack(fill='x')
        marker = tk.Label(row, text=('✓' if selected else ''),
                          font=FT_MARK, fg=(DIM if locked else CLAUDE), bg=MENU_BG,
                          width=2, padx=4, pady=6)
        marker.pack(side='left')
        txt = tk.Label(row, text=name,
                       font=FT_MENU_B if selected else FT_MENU,
                       fg=(DIM if locked else FG), bg=MENU_BG, anchor='w', padx=2, pady=6)
        txt.pack(side='left', fill='x', expand=True)
        # Colour swatch on the right: opens the picker for this bar. Works even
        # for the locked session bar (its colour is still user-choosable).
        cells = [row, marker, txt]
        sw = None
        if mine:
            # The colour is the bar's, whichever account is on it: the swatch
            # goes with the bars of the account on show, once.
            sw = tk.Canvas(row, width=18, height=18, bg=MENU_BG,
                           highlightthickness=0, bd=0, cursor='hand2')
            sw._img = _dot_image(16, self._bar_ft(code)[0])
            sw.create_image(9, 9, image=sw._img, anchor='center')
            sw.pack(side='right', padx=(0, 10))
            sw.bind('<Button-1>',
                    lambda e, c=code: (self._open_bar_color_picker(c), 'break')[1])
            self._tooltip(sw, t('dlg_bar_color'), delay=500)
            cells.append(sw)
        for w in cells:
            w.bind('<Enter>', lambda e: [c.config(bg=HOVER_BG) for c in cells])
            w.bind('<Leave>', lambda e: [c.config(bg=MENU_BG) for c in cells])
            if not locked and w is not sw:
                if acc is None:
                    w.bind('<Button-1>', lambda e, c=code: self._flyout_set(
                        lambda: self._toggle_essential_bar(c)))
                else:
                    w.bind('<Button-1>', lambda e, c=code, i=acc['id']: self._flyout_set(
                        lambda: self._toggle_bar_of(i, c)))

    def _toggle_essential_bar(self, code):
        """Toggle a bar in/out of the shown set; re-apply layout live. Any bar
        can be hidden, but the last remaining one cannot (keep at least one).
        Called via _flyout_set, which rebuilds the flyout so its checkmarks
        refresh and it stays open (the layout resize below would otherwise
        drop the menu's focus and close it)."""
        # The choice, not the bars drawn: one with no number now is still
        # chosen, and stays so (2.13).
        ids = self._chosen_bar_ids()
        if code in ids:
            if len(ids) == 1:
                return  # can't hide the only visible bar
            ids = [b for b in ids if b != code]
        else:
            ids.append(code)
        ids = [b for b in ('session', 'weekly', 'sonnet') if b in ids]
        acc = active_account(self.cfg)
        if acc is not None and (len(self.cfg.get('accounts', [])) > 1 or acc.get('bars')):
            # Among several accounts the choice is this account's own: a
            # limit of one service is not the same limit on another's. And
            # one that has a choice of its own keeps it with one account left:
            # written to the widget's, it changed nothing (review of #22).
            acc['bars'] = ids
        else:
            self.cfg['essential_bars'] = ids
        save_cfg(self.cfg)
        wlog(f'ESSBARS essential_bars -> {ids}')
        self._apply_bar_selection()

    def _toggle_bar_of(self, acc_id, code):
        """The same choice for any account on the widget: the one on the bars
        goes the usual way, another one changes its block or its rings."""
        if acc_id == self.cfg.get('active_account'):
            self._toggle_essential_bar(code)
            return
        acc = next((a for a in self.cfg.get('accounts', []) if a.get('id') == acc_id), None)
        if acc is None:
            return
        ids = self._bar_ids_of(acc)
        if code in ids:
            if len(ids) == 1:
                return
            ids = [b for b in ids if b != code]
        else:
            ids = [b for b in ('session', 'weekly', 'sonnet') if b in ids + [code]]
        acc['bars'] = ids
        save_cfg(self.cfg)
        self._refresh_others()

    def _apply_bar_selection(self):
        """Lay the widget out again for the bars now chosen for the account
        on show: after the choice changed, or the account did."""
        if self._rings:
            self._refresh_rings()
            return
        # Live re-apply to whichever view is showing the bars.
        if self._essential and not self._expanded:
            self._enter_ess_collapsed()
            self._update_minsize()
            # Restore the saved width for this bar count, or shrink back to the
            # minimum when the user has no saved preference for it.
            self._restore_ess_width()
        else:
            # Stacked view: essential-expanded shows all bars, normal mode
            # shows the selected ones.
            self._pack_stacked(all_bars=(self._essential and self._expanded))
            if self._essential:
                for sec in (self.s_session, self.s_weekly, self.s_sonnet):
                    self._bind_drag_section(sec)
            self._update_minsize()
            self._resize_bottom_anchored()
        # Re-tick so countdown text + dot phase recompute for the new bar set
        # immediately (otherwise an added bar stays dot-less for up to one
        # cadence step while the others already show it). Only a countdown
        # that runs: none is started under an error (third review of 2.13).
        self._set_pulse(False)
        self._apply_dot_phase('off')
        self._retick_countdown()

    def _rings_time_idle(self):
        """What the rings' line says when no countdown draws it: the marker of
        a reading on its way, nothing under an error (_error), else the time
        the numbers were read, when that is shown. A change of layout wrote
        the last time back over both (fifth review of 2.13)."""
        if getattr(self, '_refreshing', False):
            return '\u2022\u2022\u2022'
        if self._last_error:
            return ''
        return self._last_time if self.cfg.get('show_sync_time', True) else ''

    def _retick_countdown(self):
        """Draw a running countdown again now, for a new set of bars, without
        moving it. The seconds kept are those of the next tick: ticking at
        once showed them early, and every redraw put the countdown further
        ahead (third review of 2.13). Nothing when no countdown runs."""
        if not self._countdown_job:
            if getattr(self, '_refreshing', False):
                # A reading on its way, an error's retry too: its marker on
                # the bars that carry the countdown now, or on the rings'
                # line (fifth review of 2.13).
                for tgt in self._countdown_targets():
                    tgt.set_countdown('\u2022\u2022\u2022')
                if self._rings:
                    self.rings_time.config(text='\u2022\u2022\u2022')
            return
        # Drawn again as it stands, to the part of a second: rounded to whole
        # seconds it moved by up to half of one at every change of layout,
        # and ended that much before the reading (14/12).
        due = getattr(self, '_countdown_due', None)
        left = self._countdown_secs + (max(0.0, due - time.monotonic())
                                       if due is not None else 0.0)
        self._countdown_to(left)

    # ── Refresh interval dialog ──────────────────────

    def _show_interval_dialog(self):
        """Defer to run after close_menu completes."""
        self.root.after(10, self._show_interval_dialog_now)

    def _show_interval_dialog_now(self):
        accounts = [a for a in self.cfg.get('accounts', []) if isinstance(a, dict)]
        dw, dh = self._dlg_size(460, 320)
        dlg, body = self._build_dialog_frame(t('dlg_interval_title'), dw, dh, key='interval')

        # Bottom controls first (see the layout contract in _build_dialog_frame).
        btn_frame = tk.Frame(body, bg=BG)
        btn_frame.pack(fill='x', side='bottom', pady=(12, 0))

        # Two intervals, each with its own floor (2.12, on the user's request):
        # the session key's, which claude.ai does not ration, and the Claude
        # Code login's, which its server gives about once every CC_MIN_GAP_S.
        # One number for both said 10 seconds where the login could not go
        # under two minutes, and the real floors could not be told.
        def field(label, secs, gap):
            tk.Label(body, text=label, font=FT_DLG_H, fg=FG, bg=BG, anchor='w',
                     justify='left', wraplength=dw - 40).pack(fill='x', pady=(gap, 0))
            wrap = tk.Frame(body, bg=BAR_BG, padx=1, pady=1)
            wrap.pack(fill='x', pady=(8, 0))
            # A variable rather than key events: the rows below follow any
            # change of the number, a paste with the mouse included.
            var = tk.StringVar(dlg, value=str(secs))
            entry = tk.Entry(wrap, font=FT_DLG_BODY, bg=BAR_BG, fg=FG,
                             insertbackground=FG, bd=0, textvariable=var,
                             highlightthickness=0, relief='flat')
            entry.pack(fill='x', ipady=7, ipadx=10)
            entry.bind('<FocusIn>', lambda e: wrap.configure(bg=FOCUS_RING))
            entry.bind('<FocusOut>', lambda e: wrap.configure(bg=BAR_BG))
            return var, entry

        key_var, key_entry = field(t('dlg_interval_key_label').format(n=REFRESH_MIN_S),
                                   self.cfg.get('refresh_ms', REFRESH) // 1000, 0)
        login_var, login_entry = field(t('dlg_interval_login_label').format(n=CC_MIN_GAP_S),
                                       login_refresh_ms(self.cfg) // 1000, 12)
        key_entry.select_range(0, 'end')
        key_entry.focus_set()

        status_lbl = tk.Label(body, text='', font=FT_DLG_HINT, fg=RED, bg=BG,
                              anchor='w', justify='left', wraplength=dw - 40)
        status_lbl.pack(fill='x', pady=(8, 0))
        tk.Label(body, text=t('dlg_interval_which'), font=FT_DLG_HINT, fg=DIM, bg=BG,
                 anchor='w', justify='left', wraplength=dw - 40).pack(fill='x')

        # How often each account is really read, at the numbers being typed.
        tk.Label(body, text=t('dlg_interval_accounts'), font=FT_DLG_HINT, fg=DIM,
                 bg=BG, anchor='w').pack(fill='x', pady=(10, 2))
        rows = []
        for a in accounts:
            lbl = tk.Label(body, text='', font=FT_DLG_HINT, fg=FG, bg=BG, anchor='w',
                           justify='left', wraplength=dw - 40)
            lbl.pack(fill='x')
            rows.append((a, lbl))

        def number(var, low):
            """The number in a field, or None when it is none, or out of its
            bounds."""
            try:
                n = int(var.get().strip())
            except ValueError:
                return None
            return n if low <= n <= REFRESH_MAX_S else None

        # show_rows and save_interval read the variables: these closures are
        # what keep them alive. Left to the entries alone, Python frees them
        # when this method returns, and their traces go with them.
        def show_rows(*_):
            key_s = number(key_var, REFRESH_MIN_S)
            login_s = number(login_var, CC_MIN_GAP_S)
            for a, lbl in rows:
                name = a.get('name') or a.get('email') or '?'
                if not account_methods(a):
                    lbl.config(text=t('dlg_interval_row_none').format(name=name), fg=DIM)
                    continue
                way = self._likely_way(a)
                if is_login_way(way):
                    secs, row = login_s, 'dlg_interval_row_cc'
                elif way == AUTH_AGY:
                    secs = None if key_s is None else max(key_s, agy_accounts.USAGE_GAP_S)
                    row = 'dlg_interval_row_agy'
                else:
                    secs, row = key_s, 'dlg_interval_row_key'
                lbl.config(text=t(row).format(
                    name=name, every='?' if secs is None else _every_text(secs)), fg=FG)

        show_rows()
        key_var.trace_add('write', show_rows)
        login_var.trace_add('write', show_rows)

        def save_interval():
            key_s = number(key_var, REFRESH_MIN_S)
            login_s = number(login_var, CC_MIN_GAP_S)
            if key_s is None:
                status_lbl.config(text=t('dlg_interval_invalid_key').format(
                    lo=REFRESH_MIN_S, hi=REFRESH_MAX_S))
                key_entry.focus_set()
                return
            if login_s is None:
                status_lbl.config(text=t('dlg_interval_invalid_login').format(
                    lo=CC_MIN_GAP_S, hi=REFRESH_MAX_S))
                login_entry.focus_set()
                return
            self.cfg['refresh_ms'] = key_s * 1000
            self.cfg['refresh_login_ms'] = login_s * 1000
            save_cfg(self.cfg)
            if self._countdown_job:
                # From the new interval, as the next refresh is; none is
                # started where none ran, as under an error (fourth review).
                self.root.after_cancel(self._countdown_job)
                self._countdown_job = None
                self._countdown_secs = self._effective_refresh_ms() // 1000
                self._tick_countdown()
            if self._job:
                self.root.after_cancel(self._job)
            self._schedule()
            dlg.destroy()

        self._primary_pill(btn_frame, t('dlg_save'), save_interval).pack(side='right')
        self._secondary_pill(btn_frame, t('dlg_cancel'), dlg.destroy).pack(
            side='right', padx=(0, 8))
        # The account on show, read through the Claude Code login for want of
        # a session key: the way to the first interval sits beside Save.
        acc = active_account(self.cfg)
        if (acc is not None and self._reads_by_login(acc)
                and AUTH_KEY not in account_methods(acc)):
            def add_key():
                dlg.destroy()
                self._edit_account_key(acc, lambda: None)
            self._secondary_pill(btn_frame, t('dlg_interval_add_key'), add_key).pack(side='left')
        key_entry.bind('<Return>', lambda e: save_interval())
        login_entry.bind('<Return>', lambda e: save_interval())

    # ── Auto-update ──────────────────────────────────

    def _schedule_update_check(self):
        """Schedule the update check shortly after startup.

        Normally throttled to once every `UPDATE_CHECK_INTERVAL_S` seconds
        (24h) to be polite to the GitHub API. Can be overridden by setting
        `always_check_updates: true` in config.json - useful during development
        on the maintainer's machine where every launch should re-check.
        """
        if not self.cfg.get('update_check_enabled', True):
            return
        if not self.cfg.get('always_check_updates', False):
            last = self.cfg.get('last_update_check', 0)
            now_ts = int(datetime.now().timestamp())
            if now_ts - last < UPDATE_CHECK_INTERVAL_S:
                return
        self.root.after(UPDATE_STARTUP_DELAY_MS, self._auto_check_updates)

    def _auto_check_updates(self):
        """Run a non-blocking update check; show banner only if newer + not skipped."""
        # Only persist the timestamp when we're respecting the throttle, so the
        # dev override doesn't clutter the config with a stale marker.
        if not self.cfg.get('always_check_updates', False):
            self.cfg['last_update_check'] = int(datetime.now().timestamp())
            save_cfg(self.cfg)
        threading.Thread(target=self._do_check_auto, daemon=True).start()

    def _do_check_auto(self):
        info = check_latest_release()
        if not info:
            return
        if not is_newer_version(info['version']):
            return
        if self.cfg.get('skip_version') == info['version']:
            wlog(f"UPDATE  v{info['version']} skipped by user preference")
            return
        self.root.after(0, self._show_update_banner, info)

    def _check_updates_manual(self):
        """Menu entry: always runs a fresh check and shows a result either way."""
        threading.Thread(target=self._do_check_manual, daemon=True).start()

    def _do_check_manual(self):
        info = check_latest_release()
        if info is None:
            self.root.after(0, self._show_info_toast, t('update_check_failed'))
            return
        if not is_newer_version(info['version']):
            self.root.after(
                0,
                self._show_info_toast,
                t('update_check_uptodate').format(version=APP_VERSION),
            )
            return
        if not info.get('asset_url'):
            self.root.after(0, self._show_info_toast, t('update_check_no_asset'))
            return
        self.root.after(0, self._show_update_dialog, info)

    def _show_update_banner(self, info):
        """Two-row notification floating above the widget.

        Row 1: icon + message centered.  Row 2: action pills centered.
        The banner has a fixed width so both rows truly sit in the middle -
        without it, pack(side='left') clusters everything to the left and
        the layout looks lopsided.
        """
        self._dismiss_update_banner()
        bar = tk.Toplevel(self.root)
        self._update_banner = bar
        bar.overrideredirect(True)
        bar.attributes('-topmost', True)
        bar.configure(bg=ORANGE)
        self._prepare(bar)      # cloaked until it is whole (_present)

        # Tight wrap - just enough padding to keep text off the rounded edges.
        wrap = tk.Frame(bar, bg=ORANGE, padx=10, pady=8)
        wrap.pack()

        # Row 1 - icon + message.
        top = tk.Frame(wrap, bg=ORANGE)
        top.pack()
        tk.Label(top, text='\u2B06', font=FT_EMOJI_11,
                 fg='#1e1e1c', bg=ORANGE).pack(side='left', padx=(0, 8))
        msg = t('update_banner_available').format(version=info['version'])
        tk.Label(top, text=msg, font=FT_DLG_H,
                 fg='#1e1e1c', bg=ORANGE).pack(side='left')

        # Row 2 - compact pill actions.
        actions = tk.Frame(wrap, bg=ORANGE)
        actions.pack(pady=(8, 0))

        def banner_pill(parent, text, cmd, primary=False):
            if primary:
                return make_pill_button(
                    parent, text=text, font=FT_DLG_BTN_B,
                    fg='#FFFFFF', bg='#2c2c2a', hover_bg='#3c3c3a',
                    cmd=cmd, padx=12, pady=4, parent_bg=ORANGE)
            return make_pill_button(
                parent, text=text, font=FT_DLG_BTN,
                fg='#1e1e1c', bg='#D89018', hover_bg='#C88008',
                cmd=cmd, padx=10, pady=4, parent_bg=ORANGE)

        banner_pill(actions, t('update_banner_update'),
                    lambda: self._show_update_dialog(info),
                    primary=True).pack(side='left', padx=3)
        banner_pill(actions, t('update_banner_later'),
                    self._dismiss_update_banner).pack(side='left', padx=3)
        banner_pill(actions, t('update_banner_skip'),
                    lambda: self._skip_update(info)).pack(side='left', padx=3)

        # Let the banner auto-size to its natural content; no forced minimum.
        bar.update_idletasks()
        bw = bar.winfo_reqwidth()
        bh = bar.winfo_reqheight()
        self._banner_size = (bw, bh)
        self._reposition_banner(bw, bh)
        self._present(bar, lambda: self._reposition_banner(bw, bh))
        bar.bind('<Escape>', lambda e: self._dismiss_update_banner())

        self._banner_follow_id = self.root.bind(
            '<Configure>',
            lambda e: self.root.after_idle(self._on_banner_follow),
            add='+')

    def _reposition_banner(self, bw, bh):
        """Recompute banner position, clamped to the virtual desktop so it
        stays on the same monitor as the widget."""
        bar = getattr(self, '_update_banner', None)
        if not bar or not bar.winfo_exists():
            return
        vx, vy, vw, vh = self._virtual_bounds()
        wx = self.root.winfo_x() + (self.root.winfo_width() - bw) // 2
        wy = self.root.winfo_y() - bh - 8
        if wy < vy + SCREEN_MARGIN:
            wy = self.root.winfo_y() + self.root.winfo_height() + 8
        wx = max(vx + SCREEN_MARGIN, min(wx, vx + vw - bw - SCREEN_MARGIN))
        wy = max(vy + SCREEN_MARGIN, min(wy, vy + vh - bh - TASKBAR_GAP))
        bar.geometry(f'{bw}x{bh}+{wx}+{wy}')
        return (bw, bh, wx, wy)

    def _on_banner_follow(self):
        # Not while the widget changes behind its picture (_reshape, the widget
        # cloaked): the banner went to the widget's new place 50 to 110 ms
        # before the widget showed there. It follows when the widget comes out
        # (done). A widget reshaped in view (a taskbar button, no picture) is
        # followed at once, as before (second review of 2026-09-28).
        if self._reshaping and getattr(self.root, '_cloaked', False):
            return
        bw, bh = getattr(self, '_banner_size', (0, 0))
        if bw and bh:
            self._reposition_banner(bw, bh)

    def _dismiss_update_banner(self):
        bar = getattr(self, '_update_banner', None)
        if bar:
            try:
                bar.destroy()
            except Exception:
                pass
            self._update_banner = None
        follow_id = getattr(self, '_banner_follow_id', None)
        if follow_id:
            try:
                self.root.unbind('<Configure>', follow_id)
            except Exception:
                pass
            self._banner_follow_id = None

    def _skip_update(self, info):
        self.cfg['skip_version'] = info['version']
        save_cfg(self.cfg)
        wlog(f"UPDATE  v{info['version']} marked as skipped")
        self._dismiss_update_banner()

    def _show_info_toast(self, message):
        """Transient feedback toast aligned to the widget - used for manual checks."""
        dlg = tk.Toplevel(self.root)
        dlg.overrideredirect(True)
        dlg.attributes('-topmost', True)
        dlg.configure(bg=MENU_BG)
        tk.Label(dlg, text=message, font=FT_DLG_BODY, fg=FG, bg=MENU_BG,
                 padx=16, pady=10, wraplength=self.dp(340), justify='left').pack()
        self._prepare(dlg)      # cloaked until it is whole (_present)

        def place():
            dlg.update_idletasks()
            dw, dh = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
            wx, wy = self._place_popup(dw, dh, prefer='below')
            dlg.geometry(f'{dw}x{dh}+{wx}+{wy}')
            return (dw, dh, wx, wy)

        place()
        self._present(dlg, place)
        dlg.after(3500, dlg.destroy)

    def _show_update_dialog(self, info):
        """Full update dialog: shows changelog + download button + progress."""
        self._dismiss_update_banner()
        # Scale + clamp to the monitor: at a fixed 520x440 the content outgrew
        # the box on scaled displays and the bottom row could not fit.
        dw, dh = self._dlg_size(520, 440)
        # Raised, not rebuilt: this window may be downloading the installer
        # on a worker thread that reports back to it, and closing it then
        # would leave the installer downloaded and never started.
        live = self._dialogs.get('update')
        try:
            if live is not None and live.winfo_exists():
                live.lift()
                live.focus_force()
                return
        except tk.TclError:
            pass
        dlg, body = self._build_dialog_frame(t('update_dlg_title'), dw, dh, key='update')

        subtitle = t('update_dlg_subtitle').format(
            version=info['version'], current=APP_VERSION)
        tk.Label(body, text=subtitle, font=FT_DLG_H, fg=CLAUDE_TEXT, bg=BG,
                 anchor='w').pack(fill='x')

        tk.Label(body, text=t('update_dlg_changelog'), font=FT_DLG_BODY, fg=FG,
                 bg=BG, anchor='w').pack(fill='x', pady=(10, 4))

        raw_changelog = info.get('body') or ''
        raw_changelog = strip_boilerplate_sections(raw_changelog)
        changelog = raw_changelog or t('update_dlg_no_changelog')
        if len(changelog) > UPDATE_CHANGELOG_MAX_CHARS:
            changelog = changelog[:UPDATE_CHANGELOG_MAX_CHARS].rstrip() + '\u2026'

        # Bottom controls first (see the layout contract in _build_dialog_frame):
        # any height shortage compresses the changelog, never the buttons.
        btn_frame = tk.Frame(body, bg=BG)
        btn_frame.pack(fill='x', side='bottom', pady=(12, 0))

        progress_cv = tk.Canvas(body, height=6, bg=BG, bd=0, highlightthickness=0)
        progress_cv.pack(fill='x', pady=(4, 0), side='bottom')
        progress_cv.pack_forget()

        status_lbl = tk.Label(body, text='', font=FT_DLG_HINT, fg=DIM, bg=BG,
                              anchor='w', wraplength=dw - 40)
        status_lbl.pack(fill='x', pady=(10, 0), side='bottom')

        txt_frame = tk.Frame(body, bg=BAR_BG, bd=0, highlightthickness=0)
        txt_frame.pack(fill='both', expand=True)
        txt = tk.Text(txt_frame, font=FT_DLG_BODY, fg=DIM, bg=BAR_BG, bd=0,
                      highlightthickness=0, wrap='word',
                      padx=12, pady=10, height=9, relief='flat',
                      cursor='arrow', spacing1=2, spacing3=2)
        render_markdown_into(txt, changelog,
                             base_font=FT_DLG_BODY, fg=DIM, header_fg=FG)
        txt.pack(fill='both', expand=True)

        install_state = {'btn': None, 'enabled': True}

        def fmt_size(n):
            for unit in ('B', 'KB', 'MB'):
                if n < 1024 or unit == 'MB':
                    return f'{n:.1f} {unit}' if unit != 'B' else f'{n} {unit}'
                n /= 1024
            return f'{n:.1f} GB'

        def draw_progress(pct):
            w = progress_cv.winfo_width()
            progress_cv.delete('all')
            pill(progress_cv, 0, 0, w, 6, BAR_BG)
            if pct > 0:
                fw = max(6, w * pct / 100)
                pill(progress_cv, 0, 0, fw, 6, CLAUDE)

        def on_progress(done, total):
            pct = int(done * 100 / total) if total else 0
            status_lbl.config(
                text=t('update_dlg_downloading').format(
                    percent=pct, done=fmt_size(done),
                    total=fmt_size(total) if total else '?'),
                fg=DIM)
            draw_progress(pct)

        def start_download():
            if not info.get('asset_url'):
                webbrowser.open(info['html_url'])
                dlg.destroy()
                return
            self._hold(dlg)
            build_install_btn(enabled=False)
            # Re-insert right after btn_frame in the packing order so the
            # bottom stack stays: buttons, progress above them, status above.
            progress_cv.pack(fill='x', pady=(4, 0), side='bottom',
                             after=btn_frame)
            status_lbl.config(text=t('update_dlg_downloading').format(
                percent=0, done='0',
                total=fmt_size(info.get('asset_size') or 0)), fg=DIM)
            dest = os.path.join(tempfile.gettempdir(),
                                f'ClaudeUsage-Setup-{info["version"]}.exe')

            def worker():
                try:
                    download_installer(
                        info['asset_url'], dest,
                        on_progress=lambda d, tot: dlg.after(0, on_progress, d, tot))
                    dlg.after(0, lambda: status_lbl.config(
                        text=t('update_dlg_launching'), fg=BLUE))
                    dlg.after(300, lambda: self._launch_installer(dest))
                except Exception as e:
                    wlog(f'UPDATE  download failed: {e}')
                    # Bind the message as a default arg (see detect() above):
                    # a bare `e` in this deferred callback would NameError.
                    dlg.after(0, lambda msg=str(e): status_lbl.config(
                        text=t('update_dlg_failed').format(error=msg), fg=RED))
                    dlg.after(0, lambda: build_install_btn(enabled=True))

            threading.Thread(target=worker, daemon=True).start()

        def build_install_btn(enabled=True):
            self._hold(dlg)
            if install_state['btn'] is not None:
                install_state['btn'].destroy()
            b = self._primary_pill(btn_frame, t('update_dlg_install'),
                                   start_download if enabled else (lambda: None),
                                   enabled=enabled)
            b.pack(side='right')
            install_state['btn'] = b

        # Secondary actions (left-aligned on the left, right-aligned next to primary)
        self._secondary_pill(btn_frame, t('update_dlg_open_page'),
                             lambda: webbrowser.open(info['html_url'])).pack(
            side='left')
        self._secondary_pill(btn_frame, t('update_dlg_cancel'),
                             dlg.destroy).pack(side='right', padx=(0, 8))
        build_install_btn(enabled=True)
        # Double-pass measurement, same as every other dialog: the single
        # idle-time pass in _build_dialog_frame under-reports the height on
        # scaled displays (the button row is not yet accounted for), which
        # fixed the dialog too short.
        self._place_dialog(dlg, dw, dh_floor=dh)

    def _launch_installer(self, path):
        """Start the installer once nothing holds the renewal lock.

        🔴 The installer closes this process by force (CloseApplications=force:
        the Restart Manager ends it within about 30 s), whatever the quit that
        follows would have waited for. Started while a renewal was out, it cut
        the renewal between the server's answer and the write of it, and the
        saved login was lost (review of 2026-09-30, third iteration). So the
        gate closes first (nothing new starts; a Verify or a Switch pressed
        now answers "busy"), and the installer starts when what is under way
        has finished. The widget stays on screen meanwhile: the elevation
        prompt wants a process with the focus.

        The command line the scripts run is closed by the installer too: the
        lock is tried in every process, and a mark in the store keeps any
        process from starting one (cc_accounts.mark_install). One install at a
        time: a second download while one waits only changes the file it
        runs; two waits ran two installers over each other (review of
        2026-09-30, fourth iteration).
        """
        self._install_path = path
        if getattr(self, '_install_waiting', None) is not None:
            return          # a wait is under way: it runs this file
        self._install_waiting = time.monotonic()
        cc_accounts.close_renewals()
        cc_accounts.mark_install()
        self._install_when_free()

    def _install_when_free(self):
        """_launch_installer's wait: the installer once no process holds the
        renewal lock, or QUIT_RENEWAL_WAIT_S at the latest."""
        busy = cc_accounts.renewal_busy()
        if busy and time.monotonic() - self._install_waiting < QUIT_RENEWAL_WAIT_S:
            if not getattr(self, '_install_logged', False):
                self._install_logged = True
                wlog('UPDATE  waiting for a renewal to be kept before installing')
            self.root.after(200, self._install_when_free)
            return
        if busy:
            wlog('UPDATE  a renewal is still at work: installing anyway')
        # Reset either way: a retry after a failed start waits again.
        self._install_waiting = None
        self._install_logged = False
        self._launch_installer_now(self._install_path)

    def _launch_installer_now(self, path):
        """Run the downloaded installer silently and exit so it can replace files.

        /VERYSILENT hides the wizard entirely (no language picker, no Next/Finish)
        and /NORESTART prevents the rare reboot request. The ISS [Run] section
        auto-relaunches the widget after install, so the whole cycle is: click
        Install -> brief pause while files are swapped -> new version is up.

        The silent run can fail, and its failure used to be invisible AND
        destructive: [InstallDelete] has already removed the old _internal by
        the time a file turns out to be locked, /SUPPRESSMSGBOXES answers the
        "file in use" box with its default of Abort, Setup rolls back, and the
        user is left with a widget that cannot start and nothing to read
        (measured on 2026-08-17: a foreign process had one of our DLLs loaded).
        Dropping /SUPPRESSMSGBOXES is not the answer either: under /VERYSILENT
        there is no window to show that box, so it would wait behind whatever
        the user is looking at, forever, holding a half-written folder.

        So the silent run keeps its suppressed boxes, and a run that failed
        PART WAY THROUGH is followed by the SAME installer with its wizard
        visible: the second run can say what is wrong and offer Retry, and its
        file-in-use prompt has a window to belong to. cmd is what does the
        chaining, since we must exit immediately for the files to be
        replaceable at all. The Inno log goes next to ours so the next failure
        can be read rather than guessed.

        The retry is gated on exit code 3 or above, which is Inno for "this got
        as far as preparing or installing and then went wrong" (3 and 4 fatal
        errors, 5 an aborted or cancelled install: the destructive case), and on
        codes below zero, which is how a process killed by the system reads:
        0xC0000005 and its family. That case matters most of all, because
        nothing rolls back when Setup dies outright, so the folder is left
        exactly as [InstallDelete] and the failed copy left it. Codes 1 and 2
        are deliberately excluded. 2 in particular is what Setup returns when
        the user declines the elevation prompt, and re-launching would ask for
        the same elevation again, for an update they just refused, with the
        widget already gone from the screen and nothing to explain the second
        prompt. A refusal is a decision, and a second run cannot improve it.
        """
        log = os.path.join(DIR, 'install.log')
        # A second file, because /LOG overwrites: sharing one name would mean a
        # successful retry erased the log of the failure that called it.
        run = f'"{path}" /NORESTART "/LOG={os.path.join(DIR, "install-retry.log")}"'
        # cmd needs the whole chain wrapped in one more pair of quotes when it
        # starts with a quoted path, and the exe is quoted separately because
        # both %ProgramFiles% and our own folder have spaces in them.
        # `if errorlevel N` means "N or above" and compares SIGNED, which is why
        # the negative case is tested first and separately: `not errorlevel 0`
        # is true only for a code below zero, i.e. an abnormal termination.
        # The two branches are exclusive, so the installer runs at most twice.
        chain = (f'""{path}" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART "/LOG={log}"'
                 f' & if not errorlevel 0 ({run}) else if errorlevel 3 ({run})"')
        try:
            proc = subprocess.Popen(
                f'cmd /c {chain}',
                creationflags=(subprocess.DETACHED_PROCESS
                               | subprocess.CREATE_NEW_PROCESS_GROUP
                               | subprocess.CREATE_NO_WINDOW),
                close_fds=True)
        except Exception as e:
            wlog(f'UPDATE  launch failed: {e}')
            # The widget stays: renewals may start again (_launch_installer).
            cc_accounts.clear_install_mark()
            cc_accounts.reopen_renewals()
            return
        # The mark now lasts as long as the installer's chain runs, however
        # long its elevation prompt waits: counted from the click it lapsed
        # under a prompt left waiting (review of 2026-09-30, fifth
        # iteration). Outside the try: the installer has started either way.
        cc_accounts.mark_install(pid=getattr(proc, 'pid', None))
        wlog('UPDATE  installer launched (/VERYSILENT), exiting widget')
        self._save_geometry()
        # Give the OS a beat to start the installer before we vanish - the
        # UAC prompt needs to appear while our process still has focus.
        self.root.after(400, self._quit)

    # ── Connection self-test ─────────────────────────

    def _selftest_dialog(self):
        """Run the connection checks and show each result as it lands.

        The checks run on a worker thread: they make real network calls and
        would otherwise freeze the widget for several seconds.
        """
        dw, dh = self._dlg_size(520, 460)
        dlg, body = self._build_dialog_frame(t('selftest_title'), dw, dh, key='selftest')
        state = {'steps': [], 'running': False}
        actions = {'copy': None, 'rerun': None}

        # Bottom controls first (see the layout contract in _build_dialog_frame).
        btn_frame = tk.Frame(body, bg=BG)
        btn_frame.pack(fill='x', side='bottom', pady=(12, 0))
        status_lbl = tk.Label(body, text=t('selftest_running'), font=FT_DLG_HINT,
                              fg=DIM, bg=BG, anchor='w', justify='left',
                              wraplength=dw - 2 * DLG_PAD_X)
        status_lbl.pack(fill='x', pady=(10, 0), side='bottom')

        tk.Label(body, text=t('selftest_hint'), font=FT_DLG_BODY, fg=DIM, bg=BG,
                 anchor='w', justify='left',
                 wraplength=dw - 2 * DLG_PAD_X).pack(fill='x', pady=(0, 10))

        txt_frame = tk.Frame(body, bg=BAR_BG)
        txt_frame.pack(fill='both', expand=True)
        txt = tk.Text(txt_frame, font=FT_DLG_BODY, fg=DIM, bg=BAR_BG, bd=0,
                      highlightthickness=0, wrap='word', padx=12, pady=10,
                      height=12, relief='flat', cursor='arrow',
                      spacing3=4, state='disabled')
        # The status marks are geometry, not text: pinned to FT_DOT so the
        # Japanese family does not redraw them full-width.
        for status, colour in (('ok', DOT_GREEN), ('warn', ORANGE),
                               ('fail', RED), ('skip', DIM)):
            txt.tag_configure(status, foreground=colour, font=FT_DOT)
        txt.tag_configure('label', foreground=FG)
        txt.tag_configure('detail', foreground=DIM, lmargin1=18, lmargin2=18)
        # The list can outgrow the box on a short screen, and a read-only Text
        # has no wheel binding of its own. One line per event whatever the
        # delta: a precision touchpad sends deltas well under a notch, and
        # dividing them would round away every scroll in one direction.
        txt.bind('<MouseWheel>',
                 lambda e: (txt.yview_scroll(-1 if e.delta > 0 else 1, 'units'), 'break')[1])
        txt.pack(fill='both', expand=True)

        marks = {'ok': '✓', 'warn': '!', 'fail': '✕', 'skip': '–'}
        colours = {'ok': DOT_GREEN, 'warn': ORANGE, 'fail': RED, 'partial': BLUE}

        def render(step):
            txt.config(state='normal')
            txt.insert('end', marks.get(step['status'], '?') + '  ', step['status'])
            txt.insert('end', step['label'] + '\n', 'label')
            if step['detail']:
                txt.insert('end', step['detail'] + '\n', 'detail')
            txt.see('end')
            txt.config(state='disabled')

        def copy_report():
            self.root.clipboard_clear()
            self.root.clipboard_append(selftest_report(state['steps']))
            status_lbl.config(text=t('selftest_copied'), fg=DOT_GREEN)

        def build_actions():
            """Rebuild the button row. The pills are images, so enabling or
            disabling one means recreating it. While the checks run there is
            nothing to copy and nothing to re-run, and a pill that looks
            clickable but ignores clicks is worse than no pill at all."""
            self._hold(dlg)
            ready = not state['running']
            for key in actions:
                if actions[key] is not None:
                    actions[key].destroy()
                actions[key] = None
            actions['copy'] = self._primary_pill(
                btn_frame, t('selftest_copy'),
                copy_report if ready else (lambda: None), enabled=ready)
            actions['copy'].pack(side='right')
            if ready:
                actions['rerun'] = self._secondary_pill(
                    btn_frame, t('selftest_rerun'), run)
                actions['rerun'].pack(side='right', padx=(0, 8))

        def finish(steps):
            self._hold(dlg)
            state['steps'] = steps
            state['running'] = False
            # Back to the top: the list follows along while the checks run, but
            # what matters once they are done is the first failing line.
            txt.yview_moveto(0)
            worst = selftest_verdict(steps)
            status_lbl.config(text=t('selftest_summary_' + worst), fg=colours[worst])
            build_actions()

        def post(fn, *args):
            """Hand a result back to the UI thread.

            The checks keep running for a few seconds after the dialog is
            closed, so both ends are guarded: scheduling raises once the
            interpreter is gone, and the callback itself must not touch
            widgets that no longer exist.
            """
            def apply():
                try:
                    if dlg.winfo_exists():
                        fn(*args)
                except tk.TclError:
                    pass
            try:
                dlg.after(0, apply)
            except (tk.TclError, RuntimeError):
                pass

        def worker():
            steps = run_connection_selftest(self.cfg,
                                            on_step=lambda s: post(render, s))
            post(finish, steps)

        def run():
            if state['running']:
                return
            self._hold(dlg)
            state['running'] = True
            state['steps'] = []
            txt.config(state='normal')
            txt.delete('1.0', 'end')
            txt.config(state='disabled')
            status_lbl.config(text=t('selftest_running'), fg=DIM)
            build_actions()
            threading.Thread(target=worker, daemon=True).start()

        self._secondary_pill(btn_frame, t('selftest_close'), dlg.destroy).pack(side='left')
        run()
        self._place_dialog(dlg, dw, dh_floor=dh)

    # ── Open config ──────────────────────────────────

    def _open_config(self):
        try:
            subprocess.Popen(['notepad.exe', CFG])
        except Exception:
            try:
                os.startfile(CFG)
            except Exception:
                pass

    # ── Open Claude Usage page ────────────────────────

    def _open_claude_usage(self):
        """Open the Claude.ai usage settings page in the default browser."""
        webbrowser.open('https://claude.ai/settings/usage')

    def _open_repo(self):
        """Open the project's GitHub repo in the default browser."""
        webbrowser.open(f'https://github.com/{UPDATE_REPO}')

    AUTOSTART_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
    # Where Task Manager (Startup apps) keeps its switch for each entry: a
    # value of the same name, whose first byte is odd when disabled.
    AUTOSTART_APPROVED = (r'Software\Microsoft\Windows\CurrentVersion\Explorer'
                          r'\StartupApproved\Run')
    AUTOSTART_NAME = 'ClaudeUsageWidget'

    @staticmethod
    def _autostart_command():
        """Command line Windows runs at sign-in: the installed exe, or
        pythonw + this script when running from source."""
        if getattr(sys, 'frozen', False):
            return f'"{sys.executable}"'
        exe = sys.executable
        pyw = os.path.join(os.path.dirname(exe), 'pythonw.exe')
        if os.path.exists(pyw):
            exe = pyw
        return f'"{exe}" "{os.path.abspath(__file__)}"'

    def _autostart_enabled(self):
        """True when Windows will start this copy at sign-in: the HKCU Run
        entry holds this copy's command, and Task Manager has not disabled
        it. The registry is the source of truth, so the menu stays right if
        the entry is changed elsewhere. An entry Task Manager disabled, or
        one that starts another copy or a path that is gone, reads as off,
        and a click puts this copy's back: read as on, the menu said ON
        while nothing started, and could never turn it back on (review of
        #17)."""
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.AUTOSTART_KEY) as k:
                command = winreg.QueryValueEx(k, self.AUTOSTART_NAME)[0]
        except OSError:
            return False
        if str(command).strip().lower() != self._autostart_command().lower():
            return False
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.AUTOSTART_APPROVED) as k:
                flag = winreg.QueryValueEx(k, self.AUTOSTART_NAME)[0]
        except OSError:
            return True
        return not (isinstance(flag, (bytes, bytearray)) and flag and flag[0] & 1)

    def _toggle_autostart(self):
        """Add or remove the widget from the current user's Windows startup."""
        enable = not self._autostart_enabled()
        try:
            if enable:
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.AUTOSTART_KEY) as k:
                    winreg.SetValueEx(k, self.AUTOSTART_NAME, 0, winreg.REG_SZ,
                                      self._autostart_command())
            else:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.AUTOSTART_KEY,
                                    0, winreg.KEY_SET_VALUE) as k:
                    winreg.DeleteValue(k, self.AUTOSTART_NAME)
            # Task Manager's switch for the entry goes with it: left set to
            # disabled, turning the option on again changed nothing at
            # sign-in. The menu's choice is the latest one, and it wins.
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.AUTOSTART_APPROVED,
                                    0, winreg.KEY_SET_VALUE) as k:
                    winreg.DeleteValue(k, self.AUTOSTART_NAME)
            except OSError:
                pass
            wlog(f'AUTOSTART start_with_windows -> {enable}')
        except OSError as e:
            wlog(f'AUTOSTART toggle failed: {e}')

    def _toggle_notifications(self):
        """Toggle Windows toast notifications for session-usage thresholds."""
        new_value = not self.cfg.get('notifications_enabled', True)
        self.cfg['notifications_enabled'] = new_value
        save_cfg(self.cfg)
        wlog(f'TOAST  notifications_enabled -> {new_value}')

    def _toggle_taskbar(self):
        """Toggle whether the widget shows in the Windows taskbar.

        Off (default) keeps the widget as a pure floating tool window
        (WS_EX_TOOLWINDOW). On flips it to WS_EX_APPWINDOW so Windows
        gives it a real taskbar icon - which is also a prerequisite for
        the ITaskbarList3 progress overlay (set in _push_taskbar_state).
        """
        new_value = not self.cfg.get('show_in_taskbar', False)
        self.cfg['show_in_taskbar'] = new_value
        save_cfg(self.cfg)
        wlog(f'TASKBAR show_in_taskbar -> {new_value}')
        self._apply_taskbar_visibility()
        # Push the latest cached usage onto the new taskbar icon (if any),
        # otherwise the bar appears empty until the next refresh tick.
        self._push_taskbar_state()

    # ── Session renewal ──────────────────────────────

    def _renew_session(self):
        # The account and its org are fixed as the dialog opens: the dialog
        # stays open while a key is copied, and the account on show can
        # change meanwhile (review of 2.11, first iteration).
        acc = active_account(self.cfg) or {}
        self._session_key_dialog(t('dlg_renew_title'), keep_org=acc.get('org_id'),
                                 target_id=acc.get('id'))

    # ── Open session key guide ────────────────────────

    def _open_guide(self):
        """Open session key guide HTML in default browser with current language."""
        guide = os.path.join(EXE_DIR, 'guide', 'session-key-guide.html')
        if not os.path.exists(guide):
            guide = os.path.join(os.path.dirname(EXE_DIR), 'guide', 'session-key-guide.html')
        if os.path.exists(guide):
            # Pass current widget language via URL hash
            webbrowser.open(f'file:///{guide}#lang={_current_lang}')
        else:
            webbrowser.open('https://claude.ai')

    # ── Session key dialog (shared by setup + renew) ──

    def _session_key_dialog(self, title, is_setup=False, on_success=None,
                            prefill=None, show_name=False, name_prefill='',
                            on_done=None, offer_cc=True, start_cc=False,
                            keep_org=None, target_id=None):
        """Key entry dialog, shared by setup / renew / add / edit-key.

        on_success(key, info, name): when given, called with the verified key,
        its account info (org_id, email, name, plan) and the account name from
        the optional name field, instead of the default behaviour of writing
        the active account. prefill seeds the key entry; without it the dialog
        shows the active key (legacy renew flow). show_name adds an account
        name field (add / edit), so the key and name are set together.
        keep_org: the org of the account whose key this is (renew, edit-key);
        a login that reads several orgs keeps that one instead of asking.
        target_id: the account the default behaviour writes (renew), fixed
        when the dialog opens; without it, the active account.
        """
        # The Claude Code shortcut is offered on setup / renew (writes the
        # active account) and on add (on_done rebuilds the list); not on
        # edit-key, which targets a specific account this dialog cannot see.
        show_cc = (offer_cc and os.path.exists(cc_accounts.cred_file())
                   and (on_success is None or bool(on_done)))
        dh = 392 if show_name else 320
        if show_cc:
            dh += 56  # one more pill row above the key entry
        dw, dh = self._dlg_size(460, dh)
        # The height for the whole key form, kept for when the login way gives
        # up and the form is asked for; the login way alone needs a short one.
        dh_full = dh
        if start_cc:
            dh = self._dlg_size(460, 190)[1]
        dlg, body = self._build_dialog_frame(title, dw, dh, key='session_key')
        if start_cc:
            # Room for the whole key form, should the login fail and the
            # form be asked for: it unfolds downward (_place_dialog).
            dlg._reserve = max(0, dh_full - dh)

        # Bottom controls first (see the layout contract in _build_dialog_frame).
        btn_frame = tk.Frame(body, bg=BG)
        btn_frame.pack(fill='x', side='bottom', pady=(12, 0))
        connect_state = {'btn': None}
        # 'login': the user chose the Claude Code login on the screen before,
        # so only that way is on show until it fails and they ask for a key.
        mode = {'login': bool(start_cc), 'hidden': [], 'extra': [], 'head': None,
                'busy': False}

        if is_setup:
            tk.Label(body, text=t('dlg_welcome_hint'), font=FT_DLG_BODY, fg=DIM,
                     bg=BG, anchor='w', justify='left',
                     wraplength=dw - 40).pack(fill='x', pady=(0, 14))

        # Step 1 - guide
        tk.Label(body, text=t('dlg_step_guide'), font=FT_DLG_H, fg=FG, bg=BG,
                 anchor='w').pack(fill='x')
        self._secondary_pill(body, t('dlg_open_guide'), self._open_guide,
                             icon='\U0001F4D6').pack(anchor='w', pady=(8, 16))

        # Shortcut past the key entirely when Claude Code is signed in on this
        # machine: its token refreshes itself, so there is nothing to renew.
        if show_cc:
            self._secondary_pill(body, t('cc_use_login'),
                                 lambda: use_claude_code(),
                                 icon='\u26A1').pack(anchor='w', pady=(0, 16))

        # Step 2 - paste
        tk.Label(body, text=t('dlg_step_paste'), font=FT_DLG_H, fg=FG, bg=BG,
                 anchor='w').pack(fill='x')

        entry_wrap = tk.Frame(body, bg=BAR_BG, padx=1, pady=1)
        entry_wrap.pack(fill='x', pady=(8, 0))
        entry = tk.Entry(entry_wrap, font=FT_DLG_BODY, bg=BAR_BG, fg=FG,
                         insertbackground=FG, bd=0,
                         highlightthickness=0, relief='flat')
        entry.pack(fill='x', ipady=7, ipadx=10)
        def on_focus_in(e):
            entry_wrap.configure(bg=FOCUS_RING)
            # Select the whole key so pasting a new one replaces it outright.
            # after_idle is required: the click that grants focus is processed
            # after this handler and would drop the selection to place the
            # caret. Once focused, a further click positions the caret as usual.
            entry.after_idle(lambda: (entry.select_range(0, 'end'),
                                      entry.icursor('end')))

        entry.bind('<FocusIn>',  on_focus_in)
        entry.bind('<FocusOut>', lambda e: entry_wrap.configure(bg=BAR_BG))

        if prefill is not None:
            entry.insert(0, prefill)
        elif on_success is None and self.cfg.get('session_key'):
            entry.insert(0, self.cfg['session_key'])
        entry.focus_set()

        # Optional account name field (add / edit): set the key and the name in
        # one place instead of renaming as a separate step afterwards.
        name_entry = None
        if show_name:
            tk.Label(body, text=t('dlg_account_name'), font=FT_DLG_H, fg=FG,
                     bg=BG, anchor='w').pack(fill='x', pady=(14, 0))
            name_wrap = tk.Frame(body, bg=BAR_BG, padx=1, pady=1)
            name_wrap.pack(fill='x', pady=(8, 0))
            name_entry = tk.Entry(name_wrap, font=FT_DLG_BODY, bg=BAR_BG, fg=FG,
                                  insertbackground=FG, bd=0,
                                  highlightthickness=0, relief='flat')
            name_entry.pack(fill='x', ipady=7, ipadx=10)
            name_entry.insert(0, name_prefill or '')
            name_entry.bind('<FocusIn>', lambda e: name_wrap.configure(bg=FOCUS_RING))
            name_entry.bind('<FocusOut>', lambda e: name_wrap.configure(bg=BAR_BG))

        status_lbl = tk.Label(body, text='', font=FT_DLG_HINT, fg=DIM, bg=BG,
                              anchor='w', justify='left', wraplength=dw - 40)
        status_lbl.pack(fill='x', pady=(8, 0))

        cancel_pill = self._secondary_pill(btn_frame, t('dlg_cancel'), dlg.destroy)

        def place_main(btn, keep_cancel=True):
            # The main action on the right edge and Cancel beside it, as in
            # every other window: Cancel used to be packed first, so it took
            # the edge and the main action landed on its left, touching it.
            cancel_pill.pack_forget()
            btn.pack(side='right')
            if keep_cancel:
                cancel_pill.pack(side='right', padx=(0, 8))

        def build_connect(enabled=True):
            self._hold(dlg)   # the pill is an image: changed, it is built again
            if connect_state['btn'] is not None:
                connect_state['btn'].destroy()
            b = self._primary_pill(btn_frame, t('dlg_connect'),
                                   save_key if enabled else (lambda: None),
                                   enabled=enabled)
            place_main(b)
            connect_state['btn'] = b

        cancel_pill.pack(side='right', padx=(0, 8))

        def pinned():
            """The account the default behaviour writes, by the key or by the
            Claude Code login: the one the renewal was opened for (target_id),
            or the one on show when there is none; None once removed."""
            if target_id is not None:
                return next((x for x in self.cfg.get('accounts', [])
                             if x.get('id') == target_id), None)
            return active_account(self.cfg)

        def renewal_gone():
            """Whether the account the renewal was opened for was removed while
            the dialog was open. Its login is not a new account: written as
            one, the removed account came back as the account on show, by the
            key (review of 2.11, second iteration) and by the Claude Code login
            (after the third)."""
            return on_success is None and target_id is not None and pinned() is None

        def save_key():
            self._hold(dlg)
            key = entry.get().strip().strip('"').strip("'")
            if not key:
                status_lbl.config(text=t('dlg_paste_empty'), fg=RED)
                return
            if not key.startswith('sk-ant-'):
                status_lbl.config(text=t('dlg_invalid_prefix'), fg=RED)
                return
            build_connect(enabled=False)
            status_lbl.config(text=t('dlg_verifying'), fg=BLUE)
            dlg.update_idletasks()
            def detect():
                try:
                    info = fetch_account_info(key)
                except Exception as e:
                    # Bind the message as a default arg: Python clears the
                    # except variable when the block exits, so a bare `e`
                    # inside a deferred callback raises NameError instead of
                    # showing the error (leaving Connect stuck disabled).
                    dlg.after(0, lambda msg=str(e): on_err(msg))
                    return
                dlg.after(0, lambda: resolve(info))
            def resolve(info):
                # A login that reads several orgs (a personal and a team one,
                # #16): an account that already tracks one of them keeps it,
                # since a new key is not a new account; otherwise the user
                # picks, the browser's last-active org preselected. Taking
                # that default silently gave a team account the personal
                # org's numbers on a key renewal, and never let the second
                # org be added at all.
                choices = info.get('org_choices') or []
                if len(choices) > 1:
                    kept = next((c for c in choices if keep_org and c['id'] == keep_org), None)
                    nm = name_entry.get().strip() if name_entry else ''
                    def chosen(org_id, tier):
                        info['org_id'] = org_id
                        info['plan'] = plan_label(tier)
                        info['org_name'] = next(
                            (c['name'] for c in choices if c['id'] == org_id), '')
                        commit(info, nm)
                    if kept is not None:
                        chosen(kept['id'], kept['tier'])
                        return
                    def pick_cancel():
                        self._hold(dlg)
                        build_connect(enabled=True)
                        status_lbl.config(text='')
                    tracked = {a.get('org_id') for a in self.cfg.get('accounts', [])
                               if a.get('org_id')}
                    self._org_picker_dialog(choices, chosen, on_cancel=pick_cancel,
                                            preselect=info.get('org_id'), tracked=tracked)
                    return
                commit(info, name_entry.get().strip() if name_entry else '')
            def commit(info, name):
                if renewal_gone():
                    # Past the one door of a switch, too: written as a new
                    # account, it became the account on show directly.
                    wlog('RENEW  the account was removed meanwhile: nothing written')
                    try:
                        self._hold(dlg)
                        status_lbl.config(text=t('dlg_renew_gone'), fg=RED)
                        build_connect(enabled=False)
                    except tk.TclError:
                        pass
                    return
                # Close the dialog first (guarded: the org-picker path may have
                # let it go already) so the account write below always runs.
                try:
                    dlg.destroy()
                except tk.TclError:
                    pass
                if on_success is not None:
                    on_success(key, info, name)
                    return
                # Default: write the account the renewal was opened for, not
                # the one on show now (keep_org is that account's org), or
                # the active one; the first account on initial setup.
                a = pinned()
                org_before = (a or {}).get('org_id')
                if a is None:
                    a = {'id': _new_id(),
                         'name': org_account_name(info) or info.get('name') or 'Account 1',
                         'session_key': key, 'org_id': info['org_id'],
                         'email': info.get('email', ''), 'plan': info.get('plan', '')}
                    self.cfg.setdefault('accounts', []).append(a)
                    self.cfg['active_account'] = a['id']
                else:
                    a['session_key'] = key
                    a['org_id'] = info['org_id']
                    # A key puts the account back on the session-key path:
                    # leaving auth set would keep every fetch on the Claude
                    # Code token and quietly ignore the key just entered.
                    a.pop('auth', None)
                    # What the old key did is no longer said (review of 2.12,
                    # second iteration: this door was missed by the first).
                    self._forget_way(a.get('id'))
                    if info.get('email'):
                        a['email'] = info['email']
                    if info.get('plan'):
                        a['plan'] = info['plan']
                on_show = a.get('id') == self.cfg.get('active_account')
                if org_before and org_before != a.get('org_id') and on_show:
                    # Another organization behind the account on show: its
                    # numbers are another account's, so they go.
                    self._set_active_account(a['id'], force=True)
                else:
                    # A renewal whose account is no longer the one on show
                    # (another was chosen while the dialog was open) only
                    # writes its key: it switched back to it, and cleared the
                    # error of the account on show (review of 2.11, second
                    # iteration).
                    mirror_active(self.cfg)
                    save_cfg(self.cfg)
                    if on_show:
                        self._clear_error()
                        self.refresh()
                if is_setup:
                    self._schedule()
            def on_err(msg):
                self._hold(dlg)
                status_lbl.config(text=f"{t('dlg_error_prefix')}: {msg}", fg=RED)
                build_connect(enabled=True)
            threading.Thread(target=detect, daemon=True).start()

        def use_claude_code():
            if mode['busy']:
                # A check is already running: a second click started a second
                # one, and each of them added the account (review of 2026-09-26).
                return
            self._hold(dlg)
            mode['busy'] = True
            if mode['login']:
                clear_extra()
                if mode['head'] is not None:
                    mode['head'].config(text=t('cc_linking'))
            else:
                build_connect(enabled=False)
            status_lbl.config(text=t('dlg_verifying'), fg=BLUE)
            # Read before anything can close the dialog: an Entry outlives its
            # window as a Python object, and reading it afterwards raises.
            nm = name_entry.get().strip() if name_entry else ''

            def fail(msg, kind='retry'):
                mode['busy'] = False
                if not dlg.winfo_exists():
                    wlog('CC     the login check ended after its window was closed')
                    return
                self._hold(dlg)
                status_lbl.config(text=f"{t('dlg_error_prefix')}: {msg}", fg=RED)
                if mode['login']:
                    login_failed(kind)
                else:
                    build_connect(enabled=True)

            def verify():
                """Whose login this is, and nothing more.

                🔴 The usage used to be read here too, and a 429 on
                THAT reading failed everything: on 25 September the user found
                the "paste the session key" window saying the login was fine,
                and the account had not been added. Whoever adds an account
                wants it linked; the numbers come with the first refresh.
                """
                try:
                    prof = fetch_claude_code_profile(force=True)
                except RateLimited:
                    # The identity is also in the credentials file: the
                    # server is not needed to know whose login is already
                    # on this computer.
                    live = cc_accounts.active()
                    if not live.get('org'):
                        dlg.after(0, lambda: fail(t('cc_rate_limited'), 'wait'))
                        return
                    # Only the organization is known here. The e-mail comes
                    # from the identity cache, which lags behind a switch for
                    # hours: it is used only when the cache is describing this
                    # very organization, and the identity is marked partial so
                    # that nothing already known about the account is replaced
                    # with less (review of 2026-09-26).
                    same = live.get('org_cache') == live['org']
                    prof = {'org_id': live['org'],
                            'email': (live.get('email') or '') if same else '',
                            'plan': plan_label(live.get('tier')), 'name': '',
                            '_partial': True}
                except Exception as e:
                    dlg.after(0, lambda msg=str(e): fail(msg))
                    return
                # Renewing the account on show: a login of ANOTHER account is
                # said as such before its plan is read, as decide() says it.
                # Read first, that account's lapsed plan came out as advice to
                # remove this one (review of 2026-09-27).
                if on_success is None:
                    # The account the renewal was opened for: the one on show
                    # changes while the dialog is open (decide() says it when
                    # that account is gone).
                    target = pinned()
                    if (target is not None and target.get('org_id') and prof.get('org_id')
                            and target['org_id'] != prof['org_id']):
                        dlg.after(0, lambda: fail(t('dlg_login_other_account')))
                        return
                try:
                    fetch_usage_claude_code(expect_org=prof.get('org_id'))
                except NoActivePlan as e:
                    # The account itself has nothing to read: trying again
                    # cannot help, and a key would add the same lapsed account.
                    # "Add it again" only where it was being added: the renew
                    # window works on an account that is in the list (review
                    # of 2026-09-26, third iteration).
                    after = ('plan_inactive_add' if is_setup or on_success is not None
                             else 'plan_inactive_next')
                    dlg.after(0, lambda msg=str(e): fail(msg + ' ' + t(after), 'final'))
                    return
                except Exception as e:
                    # The login is proven by the answer above. A 429, or any
                    # other trouble reading the numbers right now, is no
                    # reason to refuse the account: they come with the first
                    # refresh (review of 2026-09-26).
                    wlog(f'CC     usage not read while adding the account: '
                         f'{_redact(str(e))}')
                dlg.after(0, lambda: decide(prof))

            def close():
                try:
                    dlg.destroy()
                except tk.TclError:
                    pass

            def decide(prof):
                mode['busy'] = False
                if not dlg.winfo_exists():
                    # Cancelled while the check ran (Cancel, the X, Escape, or
                    # another window of the same kind): the answer still came
                    # back, and it added the account the user had just
                    # declined (review of 2026-09-26).
                    wlog('CC     the login check ended after its window was '
                         'closed: nothing added')
                    return
                if renewal_gone():
                    wlog('RENEW  the account was removed meanwhile: nothing linked')
                    fail(t('dlg_renew_gone'), 'final')
                    if not mode['login']:
                        build_connect(enabled=False)
                    return
                # The identity decides where this login belongs: on the account
                # that already is this account, or on a new one. Two rows for
                # one Claude account would count the same usage twice and put
                # the user in front of a choice that has no right answer.
                target = pinned() if on_success is None else None
                # By organization only when that is all that is proven: the
                # e-mail fallback matched the account the cache still named,
                # and its organization was then replaced with this one.
                if prof.get('_partial'):
                    existing = find_account_by_org(self.cfg, prof.get('org_id'))
                else:
                    existing = find_account_by_identity(self.cfg, prof.get('org_id'),
                                                        prof.get('email'))
                if (existing is not None and existing.get('org_id')
                        and prof.get('org_id') and existing['org_id'] != prof['org_id']):
                    # Same e-mail, another organization: another account (a
                    # personal and a team organization share one address).
                    existing = None
                if (target is not None and target.get('org_id') and prof.get('org_id')
                        and target['org_id'] != prof['org_id']):
                    # Linking the login to the account on show while Claude
                    # Code is signed in as a different one used to give this
                    # account the other one's organization: every number
                    # after that was the other account's. Said here, while
                    # the window is still open to say it.
                    fail(t('dlg_login_other_account'))
                    return
                if existing is not None and existing is not target:
                    close()
                    self._confirm_dialog(
                        t('dlg_account_exists_title'),
                        t('dlg_account_exists').format(
                            name=existing.get('name') or '-'),
                        lambda: attach(existing, prof), label=t('dlg_update'))
                    return
                close()
                attach(target, prof)

            def attach(acc, prof):
                # Never another organization on top of the one the account
                # counts its usage against: refused before anything is
                # touched. decide() has already said why on screen; this is
                # the last line, not the message.
                if (acc is not None and acc.get('org_id') and prof.get('org_id')
                        and acc['org_id'] != prof['org_id']):
                    wlog('ACCT   refused to give an account another organisation')
                    return
                if acc is None:
                    acc = {'id': _new_id(), 'name': '', 'session_key': '',
                           'org_id': '', 'email': '', 'plan': ''}
                    self.cfg.setdefault('accounts', []).append(acc)
                acc['cc_linked'] = True
                # A new way in: only the next reading can tell which is read.
                self._forget_way(acc['id'], key_changed=False)
                # The identity comes from the profile. A session key already on
                # the account is left alone: the two credentials cover for each
                # other now, and throwing one away to add the other would undo
                # the only protection against an expired token. And a partial
                # identity (the server did not answer) never replaces what the
                # account knew.
                for field, value in (('org_id', prof.get('org_id')),
                                     ('email', prof.get('email')),
                                     ('plan', prof.get('plan'))):
                    if value:
                        acc[field] = value
                if not prof.get('_partial'):
                    acc['profile'] = {k: v for k, v in prof.items()
                                      if k not in ('org_id', 'email', 'plan')}
                if nm:
                    acc['name'] = nm
                elif not acc.get('name'):
                    acc['name'] = prof.get('name') or t('cc_account_name')
                if (on_success is None and target_id is not None
                        and acc.get('id') == target_id
                        and target_id != self.cfg.get('active_account')):
                    # A renewal whose account is no longer the one on show
                    # links its login without switching back to it, as the
                    # key does (review of 2.11, after the third iteration).
                    save_cfg(self.cfg)
                else:
                    self._set_active_account(acc['id'], force=True)
                if is_setup:
                    self._schedule()
                if on_done:
                    on_done()

            threading.Thread(target=verify, daemon=True).start()


        build_connect(enabled=True)
        # Not in the login way: its key field is hidden there, and Enter put
        # "paste the session key in the field above" in the place of the
        # reason the login failed (review of 2026-09-26, third iteration).
        entry.bind('<Return>', lambda e: None if mode['login'] else save_key())
        def clear_extra():
            for w_ in mode['extra']:
                try:
                    w_.destroy()
                except tk.TclError:
                    pass
            mode['extra'] = []
            if not cancel_pill.winfo_manager():
                cancel_pill.pack(side='right', padx=(0, 8))

        def enter_login_mode():
            """Show only what the chosen way needs.

            🔴 From the user, 2026-09-25: "I chose the Claude Code
            login, and got the page that asks me to paste the session key".
            The login way used to run inside the key form, so a login that
            failed left them facing a field they had not asked for, with an
            error about something else above it.
            """
            self._hold(dlg)
            for w_ in body.winfo_children():
                if w_ in (status_lbl, btn_frame) or w_.winfo_manager() != 'pack':
                    continue
                mode['hidden'].append((w_, w_.pack_info()))
                w_.pack_forget()
            if connect_state['btn'] is not None:
                connect_state['btn'].destroy()
                connect_state['btn'] = None
            mode['head'] = tk.Label(body, text=t('cc_linking'), font=FT_DLG_H,
                                    fg=FG, bg=BG, anchor='w', justify='left',
                                    wraplength=dw - 40)
            mode['head'].pack(fill='x', before=status_lbl)
            # The hidden key field kept the keyboard: what was typed went into
            # it, and came back under "Use a session key".
            body.focus_set()

        def login_failed(kind='retry'):
            """What can be done next, by what went wrong.

            'retry': the same login again, or a key instead. 'wait': Claude
            asked to slow down, so closing is the thing to do now and trying
            again stays second. 'final': the account itself cannot be read (no
            plan), so there is only Close: a retry cannot help, and a key would
            add the same lapsed account (review of 2026-09-26). The heading
            says the account was not added, and the window grows to show the
            whole reason.
            """
            self._hold(dlg)
            clear_extra()
            if mode['head'] is not None:
                mode['head'].config(text=t('cc_link_failed'))
            if kind == 'retry':
                main = self._primary_pill(btn_frame, t('dlg_retry'), use_claude_code)
                other = self._secondary_pill(btn_frame, t('dlg_use_key_instead'),
                                             leave_login_mode)
                place_main(main)
            else:
                main = self._primary_pill(btn_frame, t('cc_ui_close'), dlg.destroy)
                other = (self._secondary_pill(btn_frame, t('dlg_retry'), use_claude_code)
                         if kind == 'wait' else None)
                place_main(main, keep_cancel=False)
            mode['extra'] = [main]
            if other is not None:
                other.pack(side='left')
                mode['extra'].append(other)
            self._place_dialog(dlg, dw, dh_floor=dh)

        def leave_login_mode():
            self._hold(dlg)
            clear_extra()
            mode['login'] = False
            if mode['head'] is not None:
                mode['head'].destroy()
                mode['head'] = None
            for w_, info in mode['hidden']:
                info = dict(info)
                info.pop('in', None)
                w_.pack(before=status_lbl, **info)
            mode['hidden'] = []
            status_lbl.config(text='')
            build_connect(enabled=True)
            entry.focus_set()
            self._place_dialog(dlg, dw, dh_floor=dh_full)

        if start_cc:
            # The user already chose the login on the previous screen: this
            # window is about that login, not about a key.
            enter_login_mode()
            dlg.after(60, use_claude_code)

    def _setup_dialog(self):
        self._session_key_dialog(t('dlg_setup_title'), is_setup=True)

    def _org_picker_dialog(self, choices, on_choose, on_cancel=None,
                           preselect=None, tracked=()):
        """Pick which org to track, for a login that reads several.

        `choices` is [{'id', 'name', 'tier'}] (best first); on_choose(org_id,
        tier) runs with the selected org, on_cancel() if the user backs out.
        `preselect` starts on that org (the browser's last-active one);
        `tracked` marks the orgs an account in the list already follows, so
        the user can add the other one (#16).
        """
        dw, dh = self._dlg_size(420, 200)
        dlg, body = self._build_dialog_frame(t('dlg_pick_org_title'), dw, dh, key='org_picker')

        ids = [c['id'] for c in choices]
        start = preselect if preselect in ids else choices[0]['id']
        untracked = [i for i in ids if i not in tracked]
        if start in tracked and untracked:
            start = untracked[0]        # the one not in the list yet is the likely aim
        choice = tk.StringVar(value=start)
        cancelled = {'v': True}

        def use():
            sel = choice.get()
            tier = next((c['tier'] for c in choices if c['id'] == sel), '')
            cancelled['v'] = False
            dlg.destroy()
            on_choose(sel, tier)

        # Bottom controls first (see the layout contract in _build_dialog_frame).
        btn_frame = tk.Frame(body, bg=BG)
        btn_frame.pack(fill='x', side='bottom', pady=(12, 0))
        self._primary_pill(btn_frame, t('dlg_pick_org_use'), use).pack(side='right')
        self._secondary_pill(btn_frame, t('dlg_cancel'), dlg.destroy).pack(
            side='right', padx=(0, 8))

        tk.Label(body, text=t('dlg_pick_org_hint'), font=FT_DLG_BODY, fg=FG,
                 bg=BG, anchor='w', justify='left',
                 wraplength=dw - 2 * DLG_PAD_X).pack(fill='x')

        list_frame = tk.Frame(body, bg=BG)
        list_frame.pack(fill='x', pady=(12, 0))
        for c in choices:
            label = c['name']
            pl = plan_label(c.get('tier'))
            if pl:
                label = f'{label}  ({pl})'
            if c['id'] in tracked:
                label = f"{label}  · {t('dlg_pick_org_added')}"
            # Wrapped: a long team name ran past the edge, and what it cut was
            # the "already in the list" mark (review of 2.11, first iteration).
            tk.Radiobutton(
                list_frame, text=label, value=c['id'], variable=choice,
                font=FT_DLG_BODY, fg=FG, bg=BG, selectcolor=BAR_BG,
                activebackground=BG, activeforeground=FG,
                highlightthickness=0, bd=0, anchor='w', justify='left',
                wraplength=dw - 2 * DLG_PAD_X - self.dp(32)).pack(fill='x', pady=2)

        # Fire on_cancel on any close path (Cancel pill, title-bar X, Escape)
        # except an explicit choice, so the session dialog behind can re-enable
        # its Connect button. <Destroy> bubbles from children; guard on dlg.
        def on_close(e):
            if e.widget is dlg and cancelled['v'] and on_cancel:
                on_cancel()
        dlg.bind('<Destroy>', on_close, add='+')

        self._place_dialog(dlg, dw, dh_floor=dh)

    # ── Accounts ─────────────────────────────────────

    def _tooltip(self, widget, text, delay=0, persistent=False):
        """Hover tooltip for icon-only controls. Sits above the control (below
        it when there is no room), clamped to the widget's monitor. Bound with
        add='+' so it composes with the control's own hover handlers. delay=0
        shows it immediately so the icon meaning is instant.

        `text` may be a callable, read each time the tooltip is shown, for
        controls that outlive what they describe: the UI language can change
        under a permanent control, and the active account can change under a
        bar. Returning an empty string shows nothing."""
        state = {'win': None, 'job': None}

        def cancel():
            if state['job']:
                try:
                    widget.after_cancel(state['job'])
                except Exception:
                    pass
                state['job'] = None

        def hide(e=None):
            cancel()
            if state['win'] is not None:
                self._shown_tips.discard(state['win'])
                try:
                    state['win'].destroy()
                except Exception:
                    pass
                state['win'] = None

        def show():
            state['job'] = None
            if state['win'] is not None or not widget.winfo_exists():
                return
            label = text() if callable(text) else text
            if not label:
                return
            tw = tk.Toplevel(widget)
            tw.overrideredirect(True)
            tw.attributes('-topmost', True)
            # Wrapped: a long reason (an error, a hint) used to run off in one
            # line wider than the screen (review of 2026-09-26).
            tk.Label(tw, text=label, font=FT_DLG_HINT, fg=FG, bg=MENU_BG,
                     wraplength=self.dp(320), padx=8, pady=4,
                     justify='left').pack()
            # Cloaked from its first map and shown whole (_prepare): it used to
            # be mapped before its place was set, and moved there afterwards.
            self._prepare(tw, rounded=False)
            tw.update_idletasks()
            tipw, tiph = tw.winfo_reqwidth(), tw.winfo_reqheight()
            x = widget.winfo_rootx() + widget.winfo_width() // 2 - tipw // 2
            # A tip anchored inside the main window has to clear the WHOLE
            # window, not just its control: the widget re-asserts HWND_TOPMOST
            # every 10ms, so anywhere the two overlap the window is drawn in
            # front and the tip is simply invisible. Making the tip owned by
            # the window does not survive that either (measured). Menus and
            # dialogs keep the tighter placement: they are their own windows.
            host = widget.winfo_toplevel()
            if host is self.root:
                above_y = host.winfo_rooty() - tiph - 6
                below_y = host.winfo_rooty() + host.winfo_height() + 6
            else:
                above_y = widget.winfo_rooty() - tiph - 6
                below_y = widget.winfo_rooty() + widget.winfo_height() + 6
            y = above_y
            ml, mt, mr, mb = self._widget_monitor_area()
            x = max(ml + 4, min(x, mr - tipw - 4))
            if y < mt + 4:      # no room above: drop below instead
                y = below_y
            spot = f'+{int(x)}+{int(y)}'

            def place():
                tw.geometry(spot)
                return spot

            place()
            state['win'] = tw
            self._shown_tips.add(tw)
            self._present(tw, place)

        def enter(e):
            # Coming back from one of its own children is not coming in: the
            # tip is shown, or on its way.
            if state['win'] is None and not state['job']:
                state['job'] = widget.after(delay, show)

        def leave(e):
            # Into one of its own children is not out of it, though Tk tells
            # the control <Leave> all the same. A tip bound on a ring and on
            # the picture inside it opened twice over, a little apart, and
            # the one behind showed a sliver of its text past the edge of the
            # other: "a strange sign after the percentage" (2.13). One tip,
            # bound on the outer control, open while the pointer is over any
            # part of it.
            if not self._pointer_over(widget, e.x_root, e.y_root):
                hide()
        widget.bind('<Enter>', enter, add='+')
        widget.bind('<Leave>', leave, add='+')
        widget.bind('<Button-1>', hide, add='+')
        widget.bind('<Destroy>', hide, add='+')
        # The Button-1 binding above is not enough on the widget's own surface:
        # _bind_drag rebinds Button-1 without add='+' when the strip is
        # (re)built, which drops it, so a gesture has to close these by hand.
        # Only the permanent ones register: menu rows are rebuilt on every
        # open, and registering those would grow the list without bound.
        if persistent:
            self._tooltip_hides.append(hide)
        return hide

    @staticmethod
    def _pointer_over(w, x, y):
        """Whether the point of the screen is over `w` or a child of it in
        its own window. Not over its tip: the tip is a window made as a child
        of the control, and a pointer that jumped onto it counted as still
        over the control, which then never closed it (review of 2.13)."""
        try:
            under = w.winfo_containing(x, y)
            if under is None or under.winfo_toplevel() is not w.winfo_toplevel():
                return False
        except (tk.TclError, KeyError):
            return False
        while under is not None:
            if under is w:
                return True
            under = under.master
        return False

    def _account_bubble(self, parent, acc, size=34):
        base = parent.cget('bg')
        cv = tk.Canvas(parent, width=size, height=size, bg=base,
                       highlightthickness=0, bd=0, cursor='hand2')
        self._paint_bubble(cv, acc, size)
        return cv

    def _paint_bubble(self, cv, acc, size):
        """Draw an account's picture on its canvas, again if it is there.

        A canvas drawn again changes in one repaint. Destroyed and made anew
        for every letter typed in the name, the picture blinked out and back:
        the old one went at once, the new one came at the next paint."""
        cv.delete('all')
        # Anti-aliased disc (Canvas ovals are jagged): render smooth via the
        # shared 4x-downscaled circle image, then overlay the initials.
        img = _dot_image(size, account_color(acc))
        cv._bubble_img = img
        cv.create_image(size / 2, size / 2, image=img, anchor='center')
        mark, kind, fg = account_avatar(acc)
        if kind == 'icon':
            # MDL2 glyphs are centred in their em box, so they need no optical
            # nudge; text does.
            cv.create_text(size / 2, size / 2, text=mark, fill=fg,
                           font=('Segoe MDL2 Assets', max(8, int(size * 0.38))))
        else:
            # Three characters have to fit the disc that two were drawn for.
            scale = 0.40 if len(mark) < 3 else 0.30
            cv.create_text(size / 2, size / 2 + 1, text=mark, fill=fg,
                           font=(FT_DLG_BTN_B.cget('family'),
                                 max(7, int(size * scale)), 'bold'))

    def _link_claude_code(self, acc, on_done, status=None):
        """Attach the Claude Code login on this machine to `acc`.

        The login is only attached when it belongs to this account. Attaching
        somebody else's would make the widget show one account's numbers under
        another account's name, which is the whole reason the identity is
        checked at all.
        """
        def work():
            try:
                prof = fetch_claude_code_profile(force=True)
            except Exception as e:
                self.root.after(0, lambda msg=str(e): done(None, msg))
                return
            self.root.after(0, lambda: done(prof, None))

        def done(prof, err):
            # The page that asked may be gone, closed or replaced by another
            # account's page. The link is still made when it is right, but
            # nothing is written on a dead label and nothing reopens: reopening
            # replaced whatever page was open by then (review of 2026-09-26).
            page_open = status is None or status.winfo_exists()
            if err:
                if page_open and status is not None:
                    status.config(text=err, fg=RED)
                return
            org = acc.get('org_id')
            if org and prof.get('org_id') and prof['org_id'] != org:
                if page_open and status is not None:
                    status.config(text=t('cc_other_account').format(
                        email=prof.get('email') or '?'), fg=RED)
                return
            acc['cc_linked'] = True
            # A new way in: only the next reading can tell which is read.
            self._forget_way(acc.get('id'), key_changed=False)
            # An account created from the login had no identity of its own
            # until now: fill it in, so the list stops showing a nameless row.
            for key, value in (('org_id', prof.get('org_id')),
                               ('email', prof.get('email')),
                               ('plan', prof.get('plan'))):
                if value and not acc.get(key):
                    acc[key] = value
                    acc['profile'] = {k: v for k, v in prof.items()
                                      if k not in ('org_id', 'email', 'plan')}
            if not acc.get('name') and prof.get('name'):
                acc['name'] = prof['name']
            mirror_active(self.cfg)
            save_cfg(self.cfg)
            self._clear_error()
            self.refresh()
            if page_open:
                on_done()
            else:
                wlog('CC     linked while its page was closed: not reopened')

        if status is not None:
            status.config(text=t('dlg_verifying'), fg=BLUE)
        threading.Thread(target=work, daemon=True).start()

    def _info_row(self, parent, label, value):
        """One `label   value` line, aligned, for the details window."""
        row = tk.Frame(parent, bg=BG)
        row.pack(fill='x', pady=1)
        tk.Label(row, text=label, font=FT_DLG_HINT, fg=DIM, bg=BG, anchor='w',
                 width=18).pack(side='left')
        tk.Label(row, text=value, font=FT_DLG_HINT, fg=FG, bg=BG, anchor='w',
                 justify='left').pack(side='left', fill='x', expand=True)
        return row

    def _reset_card(self, parent, acc, inner_w, dlg, dw, dh):
        """The account's limit resets on its page (#14): what claude.ai grants
        it, until when, and the button to use one, after a confirmation.

        claude.ai is asked off the main thread as the page opens; an answer
        under a minute old is shown at once instead (pages are drawn again
        after many gestures). The card is filled where it is, held still and
        measured again like any other change on the page.

        A status is shown, kept and acted on only while it is about the
        account as it stands: read after the last use of a reset ended, with
        the org the account tracks now and its key (or the key claude.ai
        rotated into it). One read before was shown again when the use
        ended, with its button, and one about another org reached the card
        of the new one, with that org's grant (review of 2.11, second
        iteration)."""
        cache = self.__dict__.setdefault('_reset_status', {})
        # The use of a reset, by account and outside any card: the page can be
        # drawn again, or closed and opened, while the request is out, and the
        # card then on screen must neither offer it again nor lose its outcome
        # (review of 2.11, first iteration). {'busy', 'note', 'at', 'org'}
        claims = self.__dict__.setdefault('_reset_claims', {})
        # The card on screen for each account: an answer goes to it, whichever
        # card asked.
        cards = self.__dict__.setdefault('_reset_cards', {})
        # One more each time a use of a reset ends: a read that went out
        # before may be about the resets of before, and is dropped.
        gens = self.__dict__.setdefault('_reset_gen', {})
        acc_id = acc.get('id')
        # A bench's credentials are fakes: nothing of theirs goes to claude.ai
        # (as with cc_post), and a card that changed after the page showed
        # moved every page a bench measures. A bench that wants the card at
        # work sets _reset_bench_net and replaces fetch_resets/claim_reset.
        quiet = cc_accounts.on_bench() and not getattr(self, '_reset_bench_net', False)
        box = tk.Frame(parent, bg=BAR_BG)
        box.pack(fill='x', pady=(0, self.dp(8)))
        inner = tk.Frame(box, bg=BAR_BG)
        inner.pack(fill='x', padx=self.dp(14), pady=self.dp(12))
        top = tk.Frame(inner, bg=BAR_BG)
        top.pack(fill='x')
        tk.Label(top, text=t('reset_title'), font=FT_DLG_BTN_B, fg=FG, bg=BAR_BG,
                 anchor='w').pack(side='left')
        chip = tk.Label(top, text='', font=FT_DLG_HINT, fg=DIM, bg=BAR_BG, anchor='e')
        chip.pack(side='right')
        # What the card says, built again on every answer: a block for the
        # full reset and one for the 5-hour reset, each with its sentence and
        # its button right under it. One row of buttons under all the
        # sentences left the reader to pair them (2026-10-15).
        content = tk.Frame(inner, bg=BAR_BG)
        content.pack(fill='x')
        # 'read': what the status shown is about, (uses ended, org, key
        # print); 'asked': the same for this card's last request.
        state = {'status': None, 'error': None, 'read': None, 'asked': None}

        def say(parent_, text, gap, tip=''):
            label = tk.Label(parent_, text=text, font=FT_DLG_HINT, fg=DIM, bg=BAR_BG,
                             anchor='w', justify='left',
                             wraplength=inner_w - self.dp(28))
            label.pack(fill='x', pady=(gap, 0))
            if tip:
                self._tooltip(label, tip)

        def block(lines, action, gap, tip='', title=None):
            # `tip`: the server's own words for the block's grants, on hover
            # (in English, as claude.ai sends them). `title`: the kind of
            # reset, above what it does (2.12).
            frame = tk.Frame(content, bg=BAR_BG)
            frame.pack(fill='x')
            if title:
                head = tk.Label(frame, text=title, font=FT_B, fg=FG, bg=BAR_BG,
                                anchor='w', justify='left',
                                wraplength=inner_w - self.dp(28))
                head.pack(fill='x', pady=(gap, 0))
                if tip:
                    self._tooltip(head, tip)
                gap = 0
            for i, line in enumerate(lines):
                say(frame, line, gap if i == 0 else 0, tip)
            if action:
                row = tk.Frame(frame, bg=BAR_BG)
                row.pack(fill='x', pady=(self.dp(6), 0))
                pill = self._small_pill(row, action[0], action[1])
                pill.pack(side='left')
                if tip:
                    self._tooltip(pill, tip)

        say(content, t('reset_checking'), 6)

        def alive():
            try:
                return bool(dlg.winfo_exists())
            except tk.TclError:
                return False

        def holder():
            """The account as the config holds it now; None once removed."""
            if acc_id is None:
                return acc
            return next((a for a in self.cfg.get('accounts', [])
                         if a.get('id') == acc_id), None)

        def want():
            """What a status has to be about to be shown, kept or used: (uses
            ended, org, key print) of the account now; None once removed."""
            a = holder()
            if a is None:
                return None
            return (gens.get(acc_id, 0), a.get('org_id'),
                    cc_accounts.fingerprint(a.get('session_key')))

        def same(tag, now):
            """Whether a read with `tag` is about the account as `now` says:
            the same uses ended and org, and the key it holds or one it held
            before claude.ai rotated it, which is the same login's
            (_apply_rotated_key)."""
            if tag is None or now is None or tag[:2] != now[:2]:
                return False
            moves = self.__dict__.get('_rotated_prints') or {}
            kprint, seen = tag[2], set()
            while kprint != now[2]:
                if kprint in seen or kprint not in moves:
                    return False
                seen.add(kprint)
                kprint = moves[kprint]
            return True

        def claim():
            """This account's use of a reset: under way, and the outcome of the
            last one while it is recent and about the org the account tracks
            now (a note about another org stayed on the new org's card)."""
            c = dict(claims.get(acc_id) or {})
            a = holder()
            if c.get('note') and (time.monotonic() - c.get('at', 0) > RESET_NOTE_S
                                  or a is None or c.get('org') != a.get('org_id')):
                c['note'] = ''
            return c

        def show(status, error=None, tag=None):
            if not alive():
                return
            state['status'], state['error'], state['read'] = status, error, tag
            self._hold(dlg)
            for w_ in content.winfo_children():
                w_.destroy()
            c = claim()
            using = bool(c.get('busy'))
            note = t('reset_using') if using else c.get('note') or ''
            if not same(tag, want()):
                # Read before the last use ended, or about another org or
                # key: neither said nor offered (see the docstring).
                status, error = None, None
            usable = False
            first = 6           # the gap under the title, then between blocks
            if note:
                block([note], None, first)
                first = self.dp(8)
            if error:
                block([t('reset_failed_check').format(why=error)], None, first)
            elif status is not None:
                grants = status['grants']
                # A block for each kind of reset, with what it refills, its
                # own button and its own confirmation: the user chooses which
                # to use. Until 2.12 every grant was said as a reset of the
                # 5-hour and weekly limits, under one button for the server's
                # next grant (see RESET_KINDS).
                offers = reset_offers(status)
                for offer in offers:
                    g = offer['target'] or offer['grants'][0]
                    # How many are left, as Claude Code says it: a total of
                    # the grants claude.ai still sends dropped the spent ones
                    # ("2 of 2" after one of three; third iteration).
                    lines = [t('reset_kind_left').format(
                        left=offer['left'], when=reset_when(g.get('ends_at')) or '?'),
                        reset_refills_text(g)]
                    if g.get('gives_back'):
                        lines.append(t('reset_gives_back'))
                        if reset_fable_unused(g):
                            lines.append(t('reset_fable_nothing'))
                    action = None
                    if offer['target'] is not None:
                        # Being used: no button, and nothing that says it
                        # cannot be (review of 2.11, first iteration).
                        if not using:
                            usable = True
                            # A limit still far from full: better kept.
                            early = reset_advice(g, card=True)
                            if early:
                                lines.append(t('reset_early_hint').format(
                                    pct=early[1], limit=reset_limit_name(early[0])))
                            action = (t('reset_use'),
                                      lambda g=g, tg=tag: ask(RESET_PROGRAM_FULL, g, tg))
                    else:
                        # Once: blocked at the week, a Fable reset's reason is
                        # the "nothing to give back" already said above it.
                        why = reset_reason_text(g)
                        if why not in lines:
                            lines.append(why)
                    tip = '\n'.join(dict.fromkeys(x['label'] for x in offer['grants']
                                                  if x.get('label')))
                    block(lines, action, first, tip, title=t('reset_kind_' + offer['kind']))
                    first = self.dp(8)
                session = status['session']
                said_session = False
                if session and session['available']:
                    said_session = True
                    usable = usable or not using
                    block([t('reset_session_ready').format(n=session['per_week'])],
                          None if using else
                          (t('reset_session_use'),
                           lambda tg=tag: ask(RESET_PROGRAM_SESSION, None, tg)),
                          first)
                    first = self.dp(8)
                elif session and reset_when(session['next_at']):
                    said_session = True
                    block([t('reset_session_next').format(when=reset_when(session['next_at']))],
                          None, first)
                    first = self.dp(8)
                # Under an outcome, "none available" would only repeat it;
                # under "the account changed" it is the news (review of 2.11,
                # third iteration).
                if not offers and not said_session and (not note or c.get('changed')):
                    # Granted but paused: there is one, not none (review of
                    # 2.12, third iteration).
                    paused = any(g.get('paused') for g in grants)
                    block([t('reset_paused' if paused else 'reset_none')], None, first)
            elif not using:
                # Under an outcome too: the status of after the use is on
                # its way.
                block([t('reset_checking')], None, first)
            chip.config(text=('● ' + t('reset_available')) if usable else '', fg=DOT_GREEN)
            self._place_dialog(dlg, dw, dh_floor=dh)

        def fetch():
            if quiet:
                return
            a = holder()
            if a is None:
                return
            key, org = a.get('session_key'), a.get('org_id')
            tag = (gens.get(acc_id, 0), org, cc_accounts.fingerprint(key))
            state['asked'] = tag

            def work():
                try:
                    status, error = fetch_resets(key, org), None
                except Exception as e:
                    status, error = None, str(e)
                    wlog(f'RESET  status not read: {_redact(error)}')
                try:
                    self.root.after(0, lambda: take(tag, status, error))
                except (tk.TclError, RuntimeError):
                    pass
            threading.Thread(target=work, daemon=True).start()

        def take(tag, status, error):
            """An answer, on the main thread. Kept, with what it is about, and
            shown on the card on screen, whichever card asked: only while it
            is about the account as it stands."""
            now = want()
            if now is None or tag[0] != now[0]:
                # A use of a reset ended since it went out, and asked again.
                return
            current = cards.get(acc_id)
            if not same(tag, now):
                # About an org or a key the account no longer holds: the card
                # on screen asks for its own.
                if current is not None and current['alive']():
                    current['ensure']()
                return
            # Under the key the account holds now, should it have rotated.
            if status is not None:
                cache[acc_id] = (time.monotonic(), status, now[1], now[2])
            if current is not None and current['alive']():
                current['show'](status, error, now)

        def ensure():
            """Ask for the account as it stands, unless this card shows it or
            has asked for it already."""
            now = want()
            if now is None or same(state['read'], now) or same(state['asked'], now):
                return
            fetch()

        def changed(tag):
            """Whether the account changed since the resets the card offered
            were read (its org or key, or a use that ended): then nothing is
            used, the card says so and asks again. The page stays open while
            a renewal moves the account to another org, and its button sent
            the old org's grant with the new org (review of 2.11, second
            iteration)."""
            if same(tag, want()):
                return False
            wlog('RESET  not used: the account changed since its resets were read')
            a = holder()
            if a is not None and not (claims.get(acc_id) or {}).get('busy'):
                claims[acc_id] = {'busy': False, 'note': t('reset_r_changed'),
                                  'at': time.monotonic(), 'org': a.get('org_id'),
                                  'changed': True}
                redraw_current()
                current = cards.get(acc_id)
                if current is not None and current['alive']():
                    current['ensure']()
            return True

        def ask(program, grant=None, tag=None):
            if changed(tag):
                return
            name = (holder() or acc).get('name') or '-'
            if program == RESET_PROGRAM_FULL:
                week = reset_when((state['status'] or {}).get('weekly_resets_at')) or '?'
                msg = reset_confirm_text(grant, name, week)
            else:
                msg = t('reset_confirm_session').format(name=name)
            self._confirm_dialog(t('reset_confirm_title'), msg,
                                 lambda: use(program, grant, tag),
                                 label=t('reset_use') if program == RESET_PROGRAM_FULL
                                 else t('reset_session_use'))

        def redraw_current():
            current = cards.get(acc_id)
            if current is not None and current['alive']():
                st = current['state']
                current['show'](st['status'], st['error'], st['read'])

        def use(program, grant=None, tag=None):
            if (claims.get(acc_id) or {}).get('busy') or quiet:
                return
            # Checked again at the confirmation: it stays open as long as
            # the user wants.
            if changed(tag):
                return
            a = holder()
            key, org = a.get('session_key'), a.get('org_id')
            claims[acc_id] = {'busy': True, 'note': '', 'at': time.monotonic(), 'org': org}
            redraw_current()
            wlog(f'RESET  using a {reset_kind(grant) if grant else "weekly 5-hour"} reset')

            def work():
                try:
                    answer = claim_reset(key, org, program, (grant or {}).get('id'))
                except Exception as e:
                    wlog(f'RESET  no answer: {_redact(str(e))}')
                    answer = {'result': 'no_answer'}
                try:
                    self.root.after(0, lambda: done(answer, org, program, grant))
                except (tk.TclError, RuntimeError):
                    pass
            threading.Thread(target=work, daemon=True).start()

        def done(answer, org, program=None, grant=None):
            result = answer.get('result')
            # Every status read until now may be about the resets of before
            # this use: none of them is shown, kept or used any more (take,
            # show), and the one in the cache goes.
            gens[acc_id] = gens.get(acc_id, 0) + 1
            cache.pop(acc_id, None)
            if result == 'reset':
                wlog('RESET  used: cleared ' + (','.join(answer.get('cleared') or []) or '-'))
                # What this reset did: the weekly 5-hour one, the 5-hour limit.
                note = reset_done_text(grant if program == RESET_PROGRAM_FULL
                                       else {'clears': ['five_hour']})
                if acc_id == self.cfg.get('active_account'):
                    # The numbers of after the reset: the login's answer of
                    # before, reused, kept the bars where they were until the
                    # next refresh (review of 2.12, fourth iteration).
                    cc_cache_forget(org)
                    self.refresh()
            else:
                wlog(f'RESET  not used: {result} ({answer.get("reason") or "-"})')
                note = t(RESET_OUTCOME_KEYS.get(result, 'reset_r_no_answer'))
            claims[acc_id] = {'busy': False, 'note': note, 'at': time.monotonic(), 'org': org}
            # The card on screen now, whichever card asked: it shows the
            # outcome, without the status of before, and asks claude.ai again.
            redraw_current()
            current = cards.get(acc_id)
            if current is not None and current['alive']():
                current['fetch']()

        cards[acc_id] = {'show': show, 'fetch': fetch, 'ensure': ensure,
                         'state': state, 'alive': alive}
        now = want()
        entry = cache.get(acc_id)
        # An entry in the cache is always of after the last use (done() takes
        # it out, take() puts in only what is about the account as it stands):
        # its org and key are what is left to compare.
        if (now is not None and entry and len(entry) == 4
                and time.monotonic() - entry[0] < RESET_STATUS_REUSE_S
                and same((now[0],) + tuple(entry[2:4]), now)):
            show(entry[1], None, now)
        else:
            if claim().get('busy') or claim().get('note'):
                # A use under way, or its outcome, said before claude.ai
                # answers: a page opened then said only "Checking".
                show(None)
            fetch()

    def _account_details_dialog(self, acc, rebuild, advanced=False, scroll=0.0):
        """One account, in the order a person looks for it.

        🔴 Rebuilt on 2026-09-26 from the user's verdict, "too
        confusing": two cards about Claude Code nobody could tell apart (the
        login the widget reads with, and the saved copy a switch moves onto),
        technical facts in plain view (the live token's expiry shown on every
        linked account, a fingerprint, a snapshot date), one verdict written
        twice, a page taller than a laptop screen, and a bottom button called
        "Save name and appearance" because several gestures on the page wrote
        different things. Now: who it is, what its plan says, one card per way
        in with its state in plain words, the rest folded under Advanced
        options, and a bottom button that saves only what is edited at the
        top, so it can simply say Save. Every other gesture acts at once and
        says so.
        """
        st = {'color': account_color(acc), 'avatar': dict(acc.get('avatar') or {}),
              'advanced': False}
        dw, dh = self._dlg_size(470, 300)
        dlg, body = self._build_dialog_frame(t('dlg_account_details'), dw, dh,
                                             key='account_details')
        inner_w = dw - 2 * DLG_PAD_X

        def close_and(fn=None):
            try:
                dlg.destroy()
            except tk.TclError:
                pass
            rebuild()
            if fn:
                fn()

        def reopen(**kw):
            # Drawn again where it is and as it was: the new page takes this
            # one's place through its key, a picture of this one standing
            # until it shows (_build_dialog_frame). Closed first, the page left
            # the screen empty for as long as the new one took to build; and it
            # came back with the advanced options folded, under the finger of
            # someone who had just used one of them.
            kw.setdefault('advanced', st['advanced'])
            # And scrolled as it was, when its middle scrolls (_scroll_area).
            try:
                kw.setdefault('scroll', dlg._scroll_canvas.yview()[0])
            except (AttributeError, tk.TclError):
                pass
            rebuild()
            self._account_details_dialog(acc, rebuild, **kw)

        # Bottom controls first: the layout contract in _build_dialog_frame.
        bottom = tk.Frame(body, bg=BG)
        bottom.pack(fill='x', side='bottom')
        tk.Frame(bottom, bg=BAR_BG, height=1).pack(fill='x', pady=(14, 12))
        row_btn = tk.Frame(bottom, bg=BG)
        row_btn.pack(fill='x')

        def save_and_close():
            name = name_entry.get().strip()
            if name:
                acc['name'] = name
            acc['color'] = st['color']
            if st['avatar']:
                acc['avatar'] = st['avatar']
            mirror_active(self.cfg)
            save_cfg(self.cfg)
            close_and()

        # It saves what is edited at the top of the page - the name and the
        # picture - and nothing else: every gesture further down acts at once.
        self._primary_pill(row_btn, t('dlg_save'), save_and_close).pack(side='right')
        self._outline_pill(row_btn, t('dlg_remove_account'),
                           lambda: close_and(
                               lambda: self._remove_account(acc, rebuild))).pack(side='left')

        # Everything above the bottom row scrolls when the page is taller than
        # its screen's work area (_scroll_area): from here on, `body` is that
        # middle.
        body = self._scroll_area(dlg, body, start=scroll)

        # ── who it is: the picture with its pencil, the name you can edit ──
        head = tk.Frame(body, bg=BG)
        head.pack(fill='x')
        size, badge = self.dp(48), self.dp(22)
        half = badge // 2
        bub_host = tk.Frame(head, bg=BG, width=size + half, height=size + half)
        bub_host.pack(side='left', anchor='n', padx=(0, self.dp(14)))
        bub_host.pack_propagate(False)

        def pick_avatar(_e=None):
            def on_done(hexval, avatar):
                st['color'], st['avatar'] = hexval, avatar
                draw_bubble()
            self._avatar_dialog(acc, st, on_done)

        bubble = {'cv': None}

        def draw_bubble():
            # The picker can outlive the page (a page closed or drawn again
            # while it was open): nothing left to draw on.
            if not bub_host.winfo_exists():
                return
            try:
                typed = name_entry.get().strip()
            except NameError:
                typed = ''
            # The name being typed feeds the initials, so the picture is a
            # preview of a change that has not been saved yet.
            shown = dict(acc, color=st['color'], avatar=st['avatar'],
                         name=typed or acc.get('name'))
            if bubble['cv'] is not None and bubble['cv'].winfo_exists():
                # Drawn again on its own canvas (_paint_bubble): made anew, the
                # picture blinked with every letter typed in the name.
                self._paint_bubble(bubble['cv'], shown, size)
                return
            b = self._account_bubble(bub_host, shown, size=size)
            bubble['cv'] = b
            b.place(x=half, y=half)
            b.bind('<Button-1>', pick_avatar)
            # The pencil says the picture can be changed: a disc of its own,
            # outside the circle at the top left, ringed in the page colour so
            # it reads as a separate control rather than a smudge on the
            # picture, and in the colour of the cards so that it shows at all
            # (the hover grey of the first try all but vanished on the page).
            pen = tk.Canvas(bub_host, width=badge, height=badge, bg=BG,
                            highlightthickness=0, bd=0, cursor='hand2')
            pen._ring = _dot_image(badge, BG)
            pen._disc = _dot_image(badge - self.dp(4), BAR_BG)
            pen.create_image(badge / 2, badge / 2, image=pen._ring)
            pen.create_image(badge / 2, badge / 2, image=pen._disc)
            pen.create_text(badge / 2, badge / 2, text=ICON_EDIT, fill=FG,
                            font=('Segoe MDL2 Assets', 8))
            pen.place(x=0, y=0)
            pen.bind('<Button-1>', pick_avatar)
            for w_ in (b, pen):
                self._tooltip(w_, t('dlg_avatar_title'))

        fields = tk.Frame(head, bg=BG)
        fields.pack(side='left', fill='x', expand=True, pady=(half, 0))
        # The name reads as a title that can be edited: no grey band, a line
        # under it that lights up on hover and takes the focus colour.
        name_entry = tk.Entry(fields, font=FT_DLG_H, bg=BG, fg=FG,
                              insertbackground=FG, relief='flat', bd=0,
                              highlightthickness=0)
        name_entry.pack(fill='x', ipady=2)
        name_line = tk.Frame(fields, bg=BAR_BG, height=1)
        name_line.pack(fill='x')
        name_entry.insert(0, acc.get('name') or '')

        def underline(colour, thick):
            name_line.configure(bg=colour, height=thick)

        def hover(on):
            if dlg.focus_get() is not name_entry:
                underline(SOFT_BG_HV if on else BAR_BG, 1)

        name_entry.bind('<Enter>', lambda e: hover(True))
        name_entry.bind('<Leave>', lambda e: hover(False))
        name_entry.bind('<FocusIn>', lambda e: underline(FOCUS_RING, 2))
        name_entry.bind('<FocusOut>', lambda e: underline(BAR_BG, 1))
        name_entry.bind('<KeyRelease>', lambda e: draw_bubble())
        tk.Label(fields, text=acc.get('email') or t('dlg_account_unknown'),
                 font=FT_DLG_HINT, fg=DIM, bg=BG, anchor='w').pack(fill='x', pady=(6, 0))
        draw_bubble()

        # ── what the plan says ──
        prof = acc.get('profile') or {}
        info = tk.Frame(body, bg=BG)
        info.pack(fill='x', pady=(self.dp(14), 4))
        plan = acc.get('plan') or ''
        sub = prof.get('sub_status')
        if sub:
            known = {'active': t('sub_active'), 'canceled': t('sub_canceled'),
                     'cancelled': t('sub_canceled'), 'past_due': t('sub_past_due')}
            plan = ' · '.join(x for x in (plan, known.get(sub, sub)) if x)
        if plan:
            self._info_row(info, t('info_plan'), plan)
        # The windows that do renew, for the account actually being shown.
        if acc.get('id') == self.cfg.get('active_account') and self._last_data:
            rows = (('five_hour', t('info_session_reset')),
                    ('seven_day', t('info_week_reset')))
            if account_provider(acc) == PROVIDER_AGY:
                # Named as the bars are: the first one is not always a session.
                names = self._bar_labels()
                rows = (('five_hour', names['session']), ('seven_day', names['weekly']))
            for key, label in rows:
                when = pretty_date((self._last_data.get(key) or {}).get('resets_at'),
                                   with_time=True)
                if when:
                    self._info_row(info, label, when)
        if prof:
            self._info_row(info, t('info_extra'),
                           t('info_on') if prof.get('extra_usage') else t('info_off'))
        # The organization only when it has a name of its own: for a personal
        # plan it is called "<email>'s Organization", which says nothing new.
        org_name = prof.get('org_name') or ''
        if org_name and (acc.get('email') or '\x00') not in org_name:
            self._info_row(info, t('info_org'), org_name)

        # Packed only when it has something to say, and the window grows to
        # make room for it: a message packed into a window of fixed height
        # used to be drawn below its bottom edge.
        status_lbl = tk.Label(body, text='', font=FT_DLG_HINT, fg=RED, bg=BG,
                              anchor='w', wraplength=inner_w, justify='left')
        _orig_status_config = status_lbl.config

        def status_config(**kw):
            if kw.get('text'):
                # Held still while the message goes in (_hold), and measured
                # again for it every time: a longer message than the last one
                # used to run under the cards below it.
                self._hold(dlg)
            _orig_status_config(**kw)
            if kw.get('text'):
                if not status_lbl.winfo_manager():
                    status_lbl.pack(fill='x', pady=(4, 6), after=info)
                self._place_dialog(dlg, dw, dh_floor=dh)

        status_lbl.config = status_config

        if acc.get('cc_dir'):
            # One way in, as an Antigravity account has: the login kept in
            # its folder. No session key, no saved login, no switch. What
            # the card says is read from the file alone.
            login = cc_dir_login(acc['cc_dir'])
            chip, chip_fg = (
                (t('acct_agy_none_chip'), RED) if login is None
                else (t('acct_cc_dir_expired_chip'), ORANGE)
                if login['expires'] is not None and login['expires'] <= time.time()
                else (t('acct_cc_dir_ok'), DOT_GREEN))
            box = tk.Frame(body, bg=BAR_BG)
            box.pack(fill='x', pady=(0, self.dp(8)))
            inner = tk.Frame(box, bg=BAR_BG)
            inner.pack(fill='x', padx=self.dp(14), pady=self.dp(12))
            top = tk.Frame(inner, bg=BAR_BG)
            top.pack(fill='x')
            tk.Label(top, text=t('auth_cc_dir'), font=FT_DLG_BTN_B, fg=FG, bg=BAR_BG,
                     anchor='w').pack(side='left')
            tk.Label(top, text=chip, font=FT_DLG_HINT, fg=chip_fg, bg=BAR_BG,
                     anchor='e').pack(side='right')
            tk.Label(inner, text=t('acct_cc_dir_reads').format(
                         folder=cc_dir_show(acc['cc_dir'])),
                     font=FT_DLG_HINT, fg=DIM, bg=BAR_BG, anchor='w', justify='left',
                     wraplength=inner_w - self.dp(28)).pack(fill='x', pady=(6, 0))
            self._place_dialog(dlg, dw, dh_floor=dh)
            return

        if account_provider(acc) == PROVIDER_AGY:
            # One way in, and nothing of Claude's: no session key, no saved
            # login to switch to, no limit reset, no advanced options. What
            # the card says is read from this computer alone; the CLI is
            # asked by the refresh, not by opening a page.
            try:
                # The stored login, or the CLI's own word at its last run:
                # the CLI of December 2026 keeps no address in the first.
                cli_email = (agy_accounts.read_login().get('email')
                             or agy_accounts.last_email() or '')
                mine = (not acc.get('email') or not cli_email
                        or cli_email.lower() == acc['email'].lower())
                state = 'here' if mine else 'elsewhere'
            except agy_accounts.AgyError:
                cli_email, state = '', 'none'
            except Exception as e:
                wlog(f'ACCT   the antigravity login could not be looked at: '
                     f'{_redact(str(e))}')
                cli_email, state = '', 'none'
            chip, chip_fg, words = {
                'here': (t('acct_agy_here'), DOT_GREEN, t('acct_agy_reads')),
                'elsewhere': (t('acct_agy_elsewhere_chip'), ORANGE,
                              t('acct_agy_elsewhere').format(email=cli_email or '?')),
                'none': (t('acct_agy_none_chip'), RED, t('acct_agy_none')),
            }[state]
            box = tk.Frame(body, bg=BAR_BG)
            box.pack(fill='x', pady=(0, self.dp(8)))
            inner = tk.Frame(box, bg=BAR_BG)
            inner.pack(fill='x', padx=self.dp(14), pady=self.dp(12))
            top = tk.Frame(inner, bg=BAR_BG)
            top.pack(fill='x')
            tk.Label(top, text=t('auth_agy'), font=FT_DLG_BTN_B, fg=FG, bg=BAR_BG,
                     anchor='w').pack(side='left')
            if state == 'here':
                tk.Label(top, text=t('acct_source'), font=FT_DLG_HINT, fg=BLUE,
                         bg=BAR_BG).pack(side='left', padx=(self.dp(8), 0))
            tk.Label(top, text=chip, font=FT_DLG_HINT, fg=chip_fg, bg=BAR_BG,
                     anchor='e').pack(side='right')
            tk.Label(inner, text=words, font=FT_DLG_HINT, fg=DIM, bg=BAR_BG,
                     anchor='w', justify='left',
                     wraplength=inner_w - self.dp(28)).pack(fill='x', pady=(6, 0))
            self._place_dialog(dlg, dw, dh_floor=dh)
            return

        # ── the ways in: one card each, its state in plain words ──
        methods = account_methods(acc)
        cc_st = self._cc_state()
        profile = self._cc_profile_for(acc, cc_st)
        live = (cc_st or {}).get('live') or {}
        live_org = live.get('org')
        # Not by an organization left in a file with no login (2026-09-30):
        # nothing is in use then.
        here = bool(live_org and live_org == acc.get('org_id') and cc_accounts.holds_login(live))
        # Where the numbers really come from, by the same rule as every other
        # view (_likely_way; review of 2.12, third iteration): the mark follows
        # what is really read (review of 2026-09-26).
        source = self._likely_way(acc, cc_st)
        cc_known = (bool(live_org) or cc_accounts.holds_no_login(live) or any(
            p.get('active') and p.get('certainty') == 'certain'
            for p in (cc_st or {}).get('profiles') or []))
        dead = bool(profile and not here and profile.get('verdict') == cc_accounts.BAD)
        # A login nobody has named yet: the file carries no organization after
        # a sign-in, and the server is asked as the page opens. Drawn from the
        # disk alone, the page offered neither Link nor "Save this login" and
        # pointed at a button that never came (review of 2026-09-26, third
        # iteration). It is drawn again only if it is still the page open and
        # the answer names the login: an answer that names nobody does not
        # start another check.
        unidentified = bool(live.get('read') and live.get('access_print') and not live_org)

        def page_busy():
            # Whether something on the page is in the user's hands: a name
            # being typed, a picture or colour chosen, the picker open, a
            # message on screen (Link or a save at work). A redraw threw those
            # away (review of 2026-09-27). None once the page is gone.
            try:
                picker = self._dialogs.get('avatar')
                return (name_entry.get().strip() != (acc.get('name') or '')
                        or st['color'] != account_color(acc)
                        or st['avatar'] != dict(acc.get('avatar') or {})
                        or bool(status_lbl.cget('text'))
                        or bool(picker is not None and picker.winfo_exists()))
            except tk.TclError:
                return None

        if unidentified:
            def identified():
                try:
                    if not dlg.winfo_exists():
                        return
                except tk.TclError:
                    return
                if not ((getattr(self, '_cc_saved', None) or {}).get('live') or {}).get('org'):
                    return
                # Drawn again only if nothing on the page is in the user's
                # hands (page_busy); the next opening shows the login
                # recognised anyway. The Advanced section stays as it was.
                if page_busy() is False:
                    reopen(advanced=st['advanced'])
            self._cc_sync_login(after=identified)

        def card(title, chip, chip_fg, text, actions, is_source, status=None):
            box = tk.Frame(body, bg=BAR_BG)
            box.pack(fill='x', pady=(0, self.dp(8)))
            inner = tk.Frame(box, bg=BAR_BG)
            inner.pack(fill='x', padx=self.dp(14), pady=self.dp(12))
            top = tk.Frame(inner, bg=BAR_BG)
            top.pack(fill='x')
            tk.Label(top, text=title, font=FT_DLG_BTN_B, fg=FG, bg=BAR_BG,
                     anchor='w').pack(side='left')
            if is_source:
                # Which way the numbers on the widget come from, on the card
                # itself instead of in a separate "Read with" line.
                tk.Label(top, text=t('acct_source'), font=FT_DLG_HINT, fg=BLUE,
                         bg=BAR_BG).pack(side='left', padx=(self.dp(8), 0))
            tk.Label(top, text=chip, font=FT_DLG_HINT, fg=chip_fg, bg=BAR_BG,
                     anchor='e').pack(side='right')
            if text:
                tk.Label(inner, text=text, font=FT_DLG_HINT, fg=DIM, bg=BAR_BG,
                         anchor='w', justify='left',
                         wraplength=inner_w - self.dp(28)).pack(fill='x', pady=(6, 0))
            if status:
                # The state of the saved login, as its row in the list says it:
                # a dot of its colour, then the words.
                colour, words, tip = status[:3]
                line = tk.Frame(inner, bg=BAR_BG)
                line.pack(fill='x', pady=(self.dp(6), 0))
                dot = tk.Label(line, image=_dot_image(self.dp(7), colour), bg=BAR_BG)
                dot.pack(side='left', anchor='n',
                         pady=(max(0, (FT_DLG_HINT.metrics('linespace') - self.dp(7)) // 2), 0))
                said = tk.Label(line, text=words, font=FT_DLG_HINT,
                                fg=DIM if colour in (DIM, BLUE, DOT_GREEN) else colour,
                                bg=BAR_BG, anchor='w', justify='left',
                                wraplength=inner_w - self.dp(48))
                said.pack(side='left', fill='x', padx=(self.dp(4), 0))
                tip_now = {'text': tip}
                self._tooltip(said, lambda: tip_now['text'])

                def set_status(colour_, words_, tip_, _more=''):
                    # The same line brought up to date where it is, for an
                    # answer that arrives while the page is in the user's
                    # hands (_cc_views_after_check); held still and measured
                    # again as for every other change on the page: a longer
                    # answer ran the bottom of the page out of the window
                    # (review of 2026-09-30, third iteration).
                    self._hold(dlg)
                    dot.config(image=_dot_image(self.dp(7), colour_))
                    said.config(text=words_,
                                fg=DIM if colour_ in (DIM, BLUE, DOT_GREEN) else colour_)
                    tip_now['text'] = tip_
                    self._place_dialog(dlg, dw, dh_floor=dh)

                dlg._cc_set_status = set_status
            if actions:
                row = tk.Frame(inner, bg=BAR_BG)
                row.pack(fill='x', pady=(self.dp(10), 0))
                for label, cmd in actions:
                    self._small_pill(row, label, cmd).pack(side='left',
                                                           padx=(0, self.dp(6)))

        def unlink():
            if AUTH_KEY not in methods:
                self._confirm_dialog(t('dlg_last_credential_title'),
                                     t('dlg_last_credential'), do_unlink)
                return
            do_unlink()

        def do_unlink():
            acc.pop('cc_linked', None)
            self._forget_way(acc.get('id'), key_changed=False)
            if acc.get('id') == self.cfg.get('active_account'):
                # Read with the key from now: the login's interval goes with
                # the login (review of 2.12, second iteration).
                self._rearm_on_show()
            mirror_active(self.cfg)
            save_cfg(self.cfg)
            reopen()

        def save_login():
            self._cc_save_snapshot(self._cc_profile_name_for_account(acc), reopen,
                                   status_lbl, acc_id=acc.get('id'))

        linked = bool(acc.get('cc_linked'))
        cc_actions = []

        def verify_login():
            # The list is drawn again as the check starts and when it ends, and
            # this page too, while it is still this login's and idle
            # (_cc_views_after_check): an answer that took long no longer
            # replaced another account's page or brought back a closed one
            # (review of 2026-09-30).
            self._cc_verify(profile['name'], rebuild)

        def show_check():
            # The page drawn again with the login's new state when nothing on
            # it is in the user's hands; otherwise only the login's own line,
            # where it is. Skipping the page then left a Verify pressed after
            # "Save this login" showing nothing at all, and a page opened
            # during a check on "Checking..." for good (review of 2026-09-30,
            # second iteration).
            try:
                if not dlg.winfo_exists():
                    return
            except tk.TclError:
                return
            busy = page_busy()
            if busy is None:
                return
            if not busy:
                reopen(advanced=st['advanced'])
                return
            setter = getattr(dlg, '_cc_set_status', None)
            fresh = self._cc_state()
            prof = self._cc_profile_for(acc, fresh)
            if setter is None or prof is None:
                return
            lv = (fresh or {}).get('live') or {}
            now_here = bool(lv.get('org') and lv.get('org') == acc.get('org_id')
                            and cc_accounts.holds_login(lv))
            try:
                setter(*self._cc_status(prof, now_here, lv.get('refresh_print')))
            except tk.TclError:
                pass

        dlg._cc_profile_name = profile['name'] if profile else None
        dlg._cc_redraw_if_idle = show_check

        if here:
            chip, chip_fg = '● ' + t('acct_cc_here'), DOT_GREEN
            # "Reads this account through this login" only when it does: the
            # user may have chosen the key (review of 2026-09-26).
            text = (t('acct_cc_reads') if linked and source == AUTH_CC
                    else t('acct_cc_in_use'))
            if not linked:
                cc_actions.append((t('cc_link'), lambda: self._link_claude_code(
                    acc, reopen, status_lbl)))
            if profile is None:
                # The first saved login of an account is normally taken by the
                # widget on its own; this is the way to take it now.
                cc_actions.append((t('acct_save_login'), save_login))
        elif dead:
            chip, chip_fg = t('acct_cc_dead'), RED
            text = t('acct_cc_dead_how')
        elif profile:
            chip, chip_fg = t('acct_cc_saved'), DIM
            if cc_known:
                # With no login in Claude Code's file nothing is in use: not
                # "another account" (review of 2026-09-30, second iteration).
                text = t('acct_cc_no_login' if cc_accounts.holds_no_login(live)
                         else 'acct_cc_elsewhere')
                cc_actions.append((t('acct_switch_here'),
                                   lambda n=profile['name']: close_and(
                                       lambda: self._cc_switch_dialog(n, rebuild))))
            else:
                text = t('acct_cc_unknown')
        elif unidentified:
            chip, chip_fg = t('acct_cc_none'), DIM
            text = t('acct_cc_unknown')
        else:
            chip, chip_fg = t('acct_cc_none'), DIM
            # The login is saved by itself only for someone who uses the
            # switch (a linked account, or saved logins already on disk); to
            # anyone else the page promised what never happened (review of
            # 2026-09-26).
            text = (t('acct_cc_how') if linked or cc_accounts.profile_names()
                    else t('acct_cc_how_manual'))
        if unidentified and not linked:
            # As in 2.9.1, whenever Claude Code has a login here: Link asks
            # the server itself, and refuses another account's login.
            cc_actions.append((t('cc_link'), lambda: self._link_claude_code(
                acc, reopen, status_lbl)))
        cc_status = None
        if profile is not None:
            # Beside Switch: the one way to know the saved login still works.
            cc_actions.insert(1 if cc_actions and not here else 0,
                              (t('cc_ui_verify'), verify_login))
            cc_status = self._cc_status(profile, here, live.get('refresh_print'))
        if linked:
            cc_actions.append((t('cc_unlink'), unlink))
        # How often the login can read is said on its card, whatever the
        # account reads with: the floor is the server's (2.12).
        card(t('auth_claude_code'), chip, chip_fg,
             '\n'.join(x for x in (text, t('acct_cc_freq')) if x), cc_actions,
             source == AUTH_CC, cc_status)

        def drop_key():
            if not acc.get('cc_linked'):
                self._confirm_dialog(t('dlg_last_credential_title'),
                                     t('dlg_last_credential'), do_drop_key)
                return
            do_drop_key()

        def do_drop_key():
            acc['session_key'] = ''
            self._forget_way(acc.get('id'))
            if acc.get('id') == self.cfg.get('active_account'):
                # Read through the login from now, at its own interval.
                self._rearm_on_show()
            mirror_active(self.cfg)
            save_cfg(self.cfg)
            reopen()

        has_key = AUTH_KEY in methods
        key_actions = [(t('dlg_update_key') if has_key else t('key_add'),
                        lambda: close_and(lambda: self._edit_account_key(acc, rebuild)))]
        if has_key:
            key_actions.append((t('key_remove'), drop_key))
        trouble = self._key_trouble.get(acc.get('id')) if has_key else None
        if trouble:
            # The login stands in, every two minutes, and only the user can
            # renew the key: said on its card, in red (2.12).
            key_chip, key_fg = t('key_state_expired' if trouble == 'expired'
                                 else 'key_state_failing'), RED
            if AUTH_CC in methods:
                key_text = t('key_expired_via_login' if trouble == 'expired'
                             else 'key_failing_via_login')
            else:
                # The login unlinked since: nothing stands in for the key.
                key_text = t('key_expired_alone' if trouble == 'expired'
                             else 'key_failing_alone')
        elif has_key:
            key_chip, key_fg, key_text = t('key_state_present'), CLAUDE_TEXT, t('acct_key_freq')
        else:
            key_chip, key_fg, key_text = t('key_state_absent'), DIM, t('acct_key_why')
        card(t('auth_key'), key_chip, key_fg, key_text, key_actions, source == AUTH_KEY)

        # Limit resets (#14): claude.ai lets only the session key use one,
        # so the card is for an account that has it.
        if has_key and acc.get('org_id'):
            self._reset_card(body, acc, inner_w, dlg, dw, dh)

        # ── advanced: folded away, for the few who need it ──
        adv_head = tk.Label(body, text='', font=FT_DLG_HINT, fg=DIM, bg=BG,
                            anchor='w', cursor='hand2')
        adv_head.pack(fill='x', pady=(self.dp(4), 0))
        adv = tk.Frame(body, bg=BG)

        def set_pref(value):
            acc['auth_pref'] = value
            # The source mark follows the choice at once, not the reading of
            # before (review of 2.12, first iteration).
            self._forget_way(acc.get('id'), key_changed=False)
            mirror_active(self.cfg)
            save_cfg(self.cfg)
            self.refresh()
            reopen()

        tk.Label(adv, text=t('acct_read_with'), font=FT_DLG_HINT, fg=DIM, bg=BG,
                 anchor='w').pack(fill='x', pady=(self.dp(8), self.dp(4)))
        current = acc.get('auth_pref', AUTH_AUTO)
        pref_box = tk.Frame(adv, bg=BG)
        pref_box.pack(fill='x')
        self._pill_flow(pref_box, [
            (t('pref_auto'), lambda: set_pref(AUTH_AUTO), current == AUTH_AUTO),
            (t('auth_claude_code'), lambda: set_pref(AUTH_CC), current == AUTH_CC),
            (t('auth_key'), lambda: set_pref(AUTH_KEY), current == AUTH_KEY),
        ], inner_w)
        tk.Label(adv, text=t('acct_pref_hint'), font=FT_DLG_HINT, fg=DIM, bg=BG,
                 anchor='w', justify='left',
                 wraplength=inner_w).pack(fill='x', pady=(self.dp(4), 0))
        if profile:
            facts = []
            if profile.get('refresh_expires'):
                facts.append(t('acct_saved_login').format(when=pretty_date(
                    profile['refresh_expires'].isoformat(), True)))
            if profile.get('saved_at'):
                facts.append(t('acct_saved_copy').format(when=pretty_date(
                    datetime.fromtimestamp(profile['saved_at']).isoformat(), True)))
            if facts:
                tk.Label(adv, text=' · '.join(facts), font=FT_DLG_HINT, fg=DIM,
                         bg=BG, anchor='w', justify='left',
                         wraplength=inner_w).pack(fill='x', pady=(self.dp(10), 0))
            if here:
                # Normally kept in step by the widget itself after every
                # renewal; this is the same thing, now.
                refresh_row = tk.Frame(adv, bg=BG)
                refresh_row.pack(fill='x', pady=(self.dp(6), 0))
                self._small_pill(refresh_row, t('acct_refresh_copy'),
                                 lambda n=profile['name']: self._cc_save_snapshot(
                                     n, reopen, status_lbl, acc_id=acc.get('id'))
                                 ).pack(side='left')

        def toggle_advanced(_e=None):
            self._hold(dlg)
            st['advanced'] = not st['advanced']
            adv_head.config(text=('▾ ' if st['advanced'] else '▸ ')
                            + t('acct_advanced'))
            if st['advanced']:
                adv.pack(fill='x', after=adv_head)
            else:
                adv.pack_forget()
            self._place_dialog(dlg, dw, dh_floor=dh)

        adv_head.config(text='▸ ' + t('acct_advanced'))
        adv_head.bind('<Button-1>', toggle_advanced)
        if advanced:
            toggle_advanced()

        # A message left by a gesture that had to reopen this window to show
        # its result: shown once, and only on the page of the account it is
        # about. A message kept for "whichever page opens next" told the user
        # about another account (review of 2026-09-26).
        flash = getattr(self, '_cc_flash', None)
        self._cc_flash = None
        if flash and (len(flash) < 3 or flash[2] == acc.get('id')):
            status_lbl.config(text=flash[0], fg=flash[1])

        if not st['advanced']:
            # The room the advanced options take is kept below the page while
            # they are folded (_place_dialog): opening them unfolds the page
            # downward, and the line just clicked stays under the mouse. The
            # page is still out of sight here, so trying them on shows nothing.
            adv.pack(fill='x', after=adv_head)
            dlg.update_idletasks()
            open_h = dlg.winfo_reqheight()
            adv.pack_forget()
            dlg.update_idletasks()
            dlg._reserve = max(0, open_h - dlg.winfo_reqheight())

        self._place_dialog(dlg, dw, dh_floor=dh)

    def _cc_profile_name_for_account(self, acc):
        """The folder name a widget account's saved login goes under.

        Its own name, as far as a folder can carry it; if a folder of that name
        already holds ANOTHER account's login, a number is added. A folder that
        holds this account's is reused, which is what keeps one saved login per
        account instead of a new one every time.
        """
        # Never from the e-mail: the folder name reaches the log, and an
        # account named in Japanese turned 'taro.yamada@gmail.com' into a
        # folder 'taro.yamada gmail.com' (review of 2026-09-26).
        base = (cc_accounts.profile_name_for(acc.get('name'))
                or 'account')[:36].rstrip()
        taken = {n.casefold(): n for n in cc_accounts.profile_names()}
        cand, i = base, 2
        while cand.casefold() in taken:
            data, failure = cc_accounts.read_profile(taken[cand.casefold()])
            if not failure and data.get('organizationUuid') == acc.get('org_id'):
                return taken[cand.casefold()]
            cand, i = f'{base} {i}', i + 1
        return cand


    # ── Claude Code accounts: the saved OAuth profiles ─────────────────────
    def _cc_state(self):
        """The saved profiles and the live login, from one read of the disk.

        Carries over what the server last said about the live login while it
        is still the same login (see cc_accounts.state), so a redraw does not
        undo the identity the login check has just established.

        Never raises: a store that is not there, or a file somebody has been
        editing, is one of the answers this window has to be able to show.
        """
        known = (getattr(self, '_cc_saved', None) or {}).get('live')
        try:
            return cc_accounts.state(known=known)
        except Exception as e:
            wlog(f'CC     could not read the profiles: {_redact(str(e))}')
            return None

    def _cc_sync_login(self, after=None):
        """Find out whose login is live, and bring its own snapshot in step.

        🔴 Signing in again mints a new renewal token AND leaves the
        organization out of the live file. Until the profile of that same
        account catches up, nothing here recognises the account: no badge, a
        "switch" button on the row of the account already in use, and a switch
        that writes a months-old token over a login made a minute earlier -
        which is what happened on 2026-09-21. It used to be a button the user
        had to know about and press. It happens by itself now.

        Off the main thread: it is one network call, and the window has to
        paint before it. One at a time: a second request made while one is
        running waits for it, and is answered by it.

        It says nothing on screen when it brings a snapshot in step: that is
        housekeeping, it follows every renewal of the login and not only a new
        sign-in, and announcing it on whichever account page opened next told
        the user about a sign-in they had not made (review of 2026-09-26). The
        log keeps it.
        """
        waiting = self.__dict__.setdefault('_cc_sync_after', [])
        if after:
            waiting.append(after)
        if getattr(self, '_cc_sync_busy', False):
            return
        self._cc_sync_busy = True

        def work():
            done, fresh = None, None
            try:
                done = cc_accounts.sync_live_into_profile(call=cc_http)
                fresh = cc_accounts.state(call=cc_http, confirm=True)
            except Exception as e:
                wlog(f'CC     login watch failed: {_redact(str(e))}')
            try:
                first = self._cc_first_snapshot(fresh)
            except (ValueError, OSError) as e:
                first = None
                wlog(f'CC     first saved login not taken: {_redact(str(e))}')
            if first:
                wlog(f'CC     first saved login of this account taken, as {first}')
                try:
                    fresh = cc_accounts.state(known=(fresh or {}).get('live'))
                except Exception as e:
                    wlog(f'CC     could not read the profiles: {_redact(str(e))}')
            if (done or {}).get('updated'):
                wlog(f"CC     saved login of {done['updated']} brought in step "
                     f"with the one Claude Code is using")
            elif (done or {}).get('pending'):
                wlog(f"CC     whose login this is cannot be settled yet "
                     f"({done['pending']}), looking again later")

            def apply():
                self._cc_sync_busy = False
                # Not settled is not forgotten: asked again in five minutes
                # when the server did not answer, at once when the file moved
                # under the read, and at the next rewrite of the file when the
                # short token had expired (Claude Code renews it at its next
                # command, and that rewrite is what brings this back).
                pending = (done or {}).get('pending')
                self._cc_sync_retry_at = (
                    time.time() + 300 if pending == 'unproven'
                    else time.time() if pending == 'changed' else None)
                if fresh is not None:
                    self._cc_saved = fresh
                calls, self._cc_sync_after = self._cc_sync_after, []
                for fn in calls:
                    try:
                        fn()
                    except (tk.TclError, RuntimeError) as e:
                        wlog(f'CC     could not redraw after the login check: '
                             f'{_redact(str(e))}')
            try:
                self.root.after(0, apply)
            except (tk.TclError, RuntimeError):
                # The window, or the interpreter, has gone while we were away.
                pass
        threading.Thread(target=work, daemon=True).start()

    def _cc_first_snapshot(self, fresh):
        """Take the first saved login of a widget account, when Claude Code is
        proven to be signed in as it and it has none yet. Returns the profile
        name written, or None.

        The account page promises it ("the widget saves the login by
        itself"), and without it the switch never appears at all: there is
        nothing to switch onto, and there was no way to make that first copy
        (review of 2026-09-26). Only on the server's word for the tokens in the
        file at this moment, and only for someone who uses the switch: an
        account linked to Claude Code, or saved logins already on disk. Runs
        on the login check's worker thread.
        """
        live = (fresh or {}).get('live') or {}
        org = live.get('org')
        if not org or live.get('org_source') != 'server':
            return None
        if cc_accounts.find_profile_for_org(org, (fresh or {}).get('profiles') or []):
            return None
        acc = find_account_by_org(self.cfg, org)
        if acc is None or not (acc.get('cc_linked') or cc_accounts.profile_names()):
            return None
        data, failure = cc_accounts.read_json(cc_accounts.cred_file())
        if failure or cc_accounts.fingerprint(
                (data.get('claudeAiOauth') or {}).get('refreshToken')) != live.get('refresh_print'):
            return None
        name = self._cc_profile_name_for_account(acc)
        cc_accounts.save_profile(name, data, expect_org=acc.get('org_id'),
                                 proven={'org': org, 'email': live.get('server_email'),
                                         'note': 'server'})
        return name

    def _cc_watch_login(self):
        """Notice a new sign-in the way the disk shows one: the file changed.

        Cheap enough for every refresh tick - one `stat` - and it costs a
        network call only when the file has actually been rewritten, or when
        an earlier look could not settle whose login it is (see
        _cc_sync_login).
        """
        # Whoever has saved logins, linked or not: the saved login of the
        # account in use kept a renewal token Claude Code had rotated away,
        # and a later switch put it live (review of 2026-09-26).
        if not (any(a.get('cc_linked') for a in self.cfg.get('accounts', []))
                or cc_accounts.profile_names()):
            return
        try:
            stamp = os.path.getmtime(cc_accounts.cred_file())
        except OSError:
            return
        retry_at = getattr(self, '_cc_sync_retry_at', None)
        due = retry_at is not None and time.time() >= retry_at
        if stamp == getattr(self, '_cc_cred_stamp', None) and not due:
            return
        self._cc_cred_stamp = stamp
        self._cc_sync_retry_at = None
        # Logged even when nothing comes of it: the next person diagnosing
        # "the widget did not notice my new login" needs to see whether this
        # ever ran, which is the lesson of every silent guard before it.
        wlog('CC     looking again at whose login is live' if due else
             'CC     credentials file changed, checking whose login it is')
        self._cc_sync_login()

    def _cc_plan_alive(self, org):
        """Whether that organization still has a plan. None when unknown.

        🔴 Measured on 2026-09-21 against a real lapsed account: the
        usage endpoint answers 200 with EVERY limit null and `limits` an empty
        list. Nothing in the OAuth credentials shows this - their dates stay in
        the future - so a switch onto such an account succeeded and Claude Code
        answered the next command with "OAuth session expired and could not be
        refreshed". A stale key answers 401 and a fault answers nothing: only
        the empty answer is turned into a NO, everything else stays unknown,
        because refusing a switch on a guess would block work that is fine.
        """
        acc = next((a for a in self.cfg.get('accounts', [])
                    if a.get('org_id') == org and a.get('session_key')), None)
        if acc is None:
            return None
        try:
            data, rotation = _fetch_usage_key(acc)
        except NoActivePlan as e:
            if e.rotation:
                try:
                    self.root.after(0, self._apply_rotated_key, *e.rotation)
                except (tk.TclError, RuntimeError):
                    pass
            # 🔴 The answer this function exists for. _fetch_usage_key turns
            # the lapsed shape into this exception, and the generic handler
            # below used to swallow it as "could not read": the guard on the
            # switch could never say no (review of 2026-09-26).
            return False
        except Exception as e:
            wlog(f'CC     could not read the plan: {_redact(str(e))}')
            return None
        if rotation:
            # Claude.ai rotated the key on this read: keep the new one, on the
            # main thread, on the account it was issued for.
            try:
                self.root.after(0, self._apply_rotated_key, *rotation)
            except (tk.TclError, RuntimeError):
                pass
        return None if not isinstance(data, dict) else not no_active_plan(data)

    def _cc_profile_for(self, acc, st=None):
        """The saved profile of a widget account, matched by ORGANIZATION.

        Not by name: names are chosen by hand on two sides that do not know
        about each other, and a map of names ages on its own.
        """
        if st is None:
            st = self._cc_state()
        if not st or not acc.get('org_id'):
            return None
        return cc_accounts.find_profile_for_org(acc['org_id'], st['profiles'])

    def _cc_verdict_text(self, profile):
        """The one-word verdict, and the sentence under it."""
        words = {cc_accounts.GOOD: t('cc_ui_verdict_good'),
                 cc_accounts.BAD: t('cc_ui_verdict_bad'),
                 cc_accounts.UNKNOWN: t('cc_ui_verdict_unknown')}
        colours = {cc_accounts.GOOD: DOT_GREEN, cc_accounts.BAD: RED,
                   cc_accounts.UNKNOWN: ORANGE}
        worst = profile.get('verdict', cc_accounts.UNKNOWN)
        # The judgement worth reading is the one that decided the verdict; a
        # warning beside a good verdict still deserves its line.
        speak = [j for j in profile.get('judgements', [])
                 if j['kind'] == worst] or profile.get('judgements', [])
        return words.get(worst, ''), colours.get(worst, DIM), speak[0] if speak else None

    def _cc_account_label(self, profile_name):
        """What to call a saved profile on screen: the widget's own name for
        its account when there is one, the folder name otherwise. A profile
        parked as `auto-20260921-121440` is an account the user knows by name."""
        try:
            data, failure = cc_accounts.read_profile(profile_name)
            org = None if failure else data.get('organizationUuid')
        except Exception:
            org = None
        acc = find_account_by_org(self.cfg, org) if org else None
        return (acc or {}).get('name') or profile_name

    def _cc_switch_dialog(self, name, rebuild=None):
        """Move Claude Code onto a saved profile, saying what is happening.

        The order is the one the whole design turns on: check first, refuse a
        profile that cannot work BEFORE anything is written, ask about one that
        cannot be checked instead of refusing it, and only then swap. The
        button goes quiet while it works, because a window that sits still for
        four seconds reads as "nothing happened".

        A switch that has started is not cancelled: there is no safe halfway
        point in a write of the credentials, so while it runs the window
        offers no Cancel and ignores its X and Escape. And the result reaches
        the widget even if the window is gone by then: the display follows
        the account that became signed in, and the list is redrawn (review of
        2026-09-26: Cancel used to close the window while the switch went on,
        and the result was dropped).
        """
        if getattr(self, '_cc_switch_busy', False):
            running = self._dialogs.get('cc_switch')
            try:
                if running is not None and running.winfo_exists():
                    running.lift()
            except tk.TclError:
                pass
            return
        label = self._cc_account_label(name)
        dw, dh = self._dlg_size(470, 250)
        dlg, body = self._build_dialog_frame(
            t('cc_ui_switch_to').format(name=label), dw, dh, key='cc_switch')
        st = {'busy': False, 'knowingly': False, 'done': False}
        dlg.hold_open = lambda: st['busy']

        bottom = tk.Frame(body, bg=BG)
        bottom.pack(fill='x', side='bottom')
        tk.Frame(bottom, bg=BAR_BG, height=1).pack(fill='x', pady=(14, 12))
        buttons = tk.Frame(bottom, bg=BG)
        buttons.pack(fill='x')

        head = tk.Label(body, text=t('cc_ui_checking'), font=FT_DLG_BTN_B,
                        fg=FG, bg=BG, anchor='w', justify='left',
                        wraplength=dw - self.dp(48))
        head.pack(fill='x')
        detail = tk.Label(body, text='', font=FT_DLG_HINT, fg=DIM, bg=BG,
                          anchor='w', justify='left',
                          wraplength=dw - self.dp(48))
        detail.pack(fill='x', pady=(8, 0))
        extra = tk.Label(body, text='', font=FT_DLG_HINT, fg=DIM, bg=BG,
                         anchor='w', justify='left',
                         wraplength=dw - self.dp(48))

        def show(title, title_fg, note='', more=''):
            if not dlg.winfo_exists():
                return
            # Held still (_hold) until this and the buttons that follow it
            # are in place.
            self._hold(dlg)
            head.config(text=title, fg=title_fg)
            detail.config(text=note)
            if more:
                extra.config(text=more)
                extra.pack(fill='x', pady=(10, 0))
            else:
                extra.pack_forget()
            self._place_dialog(dlg, dw, dh_floor=dh)

        def on_destroy(e):
            # Every way of closing redraws the list once: the X, Escape, Close,
            # or another window of this kind taking its place. While a switch
            # runs the redraw waits for its result instead.
            if e.widget is dlg and not st['busy'] and rebuild:
                rebuild()

        dlg.bind('<Destroy>', on_destroy, add='+')

        def close():
            try:
                dlg.destroy()
            except tk.TclError:
                pass

        def render_buttons(primary_label=None, primary_cmd=None, closing=False):
            self._hold(dlg)
            for w in buttons.winfo_children():
                w.destroy()
            if st['busy']:
                return
            # The main action on the right edge and Cancel beside it; alone,
            # Close on the right edge too, as in every other window (review of
            # 2026-09-26).
            if primary_label:
                self._primary_pill(buttons, primary_label, primary_cmd).pack(side='right')
            self._secondary_pill(
                buttons, t('cc_ui_close') if closing else t('dlg_cancel'),
                close).pack(side='right', padx=(0, 8) if primary_label else 0)

        def work():
            try:
                result = cc_accounts.switch(
                    name, knowingly=st['knowingly'], call=cc_http, post=cc_post,
                    plan_check=self._cc_plan_alive,
                    name_for_org=lambda org: (find_account_by_org(self.cfg, org)
                                              or {}).get('name'))
            except Exception as e:
                wlog(f'CC     switch raised: {_redact(str(e))}')
                result = {'done': False, 'asks': False,
                          'judgement': cc_accounts.verdict(
                              cc_accounts.BAD, 'cc_j_file_unreadable',
                              {'path': cc_accounts.cred_file(), 'why': str(e)},
                              'cc_r_try_again')}
            try:
                self.root.after(0, lambda: finish(result))
            except (tk.TclError, RuntimeError) as e:
                # The window or the interpreter has gone while we were away.
                # Logged rather than passed over in silence: a hop back to the
                # interface that is dropped leaves a dialog frozen on
                # "checking", and without this line there is nothing to find.
                wlog(f'CC     could not report back: {_redact(str(e))}')

        def finish(result):
            st['busy'] = False
            self._cc_switch_busy = False
            done = bool(result.get('done'))
            # The widget follows the account that is now signed in whether or
            # not anybody is still looking at this window.
            moved = self._cc_adopt_display(name) if done else None
            if done:
                wlog(f"CC     switched Claude Code to {name}"
                     + (f" (outgoing saved as {result.get('saved_out')})"
                        if result.get('saved_out') else ''))
            if not dlg.winfo_exists():
                if rebuild:
                    rebuild()
                return
            judgement = dict(result.get('judgement') or {})
            if (judgement.get('data') or {}).get('name') == name:
                # Named on screen as the widget names the account.
                judgement['data'] = dict(judgement['data'], name=label)
            note = cc_say(judgement)
            remedy = cc_say(judgement, 'remedy')

            if done:
                st['done'] = True
                lines = []
                if moved:
                    lines.append(t('cc_ui_now_widget').format(
                        name=moved.get('name') or label))
                # Said only when it is true: the check is made when the
                # profile still carries a short token that has not expired.
                # A check that could not be made is not news to the user.
                verified = (result.get('checked') or {}).get('judgement') or {}
                if verified.get('kind') == cc_accounts.GOOD:
                    lines.append(cc_say(verified))
                show(note or t('cc_j_switched').format(name=label), DOT_GREEN,
                     '\n'.join(lines), t('cc_r_applies_at_once'))
                render_buttons(closing=True)
                return

            if result.get('asks'):
                # Not refused: it could not be checked, which is a different
                # thing, and the user is the one who decides. What deciding
                # means is said: a login written unchecked may be dead.
                checked = result.get('checked') or {}
                if checked and not checked.get('renewed'):
                    remedy = '\n'.join(x for x in (remedy, t('cc_ui_unverified_risk')) if x)
                show(note, ORANGE, remedy)

                def proceed():
                    st['knowingly'] = True
                    start()

                render_buttons(t('cc_ui_proceed'), proceed)
                return

            # A refusal is red; "not now" (the login cannot be identified, the
            # file was moving) is not a fault, and is not painted as one.
            bad = judgement.get('kind') == cc_accounts.BAD
            show(note, RED if bad else ORANGE, remedy)
            render_buttons(closing=True)

        def start():
            st['busy'] = True
            self._cc_switch_busy = True
            # The saved login is renewed first (cc_accounts.switch), and that
            # is the step that takes time.
            show(t('cc_ui_switching'), FG, t('cc_ui_renewing'))
            render_buttons()
            threading.Thread(target=work, daemon=True).start()

        start()
        self._place_dialog(dlg, dw, dh_floor=dh)

    def _cc_adopt_display(self, profile_name):
        """Show the account that has just become the signed-in one.

        Whoever changes the account in Claude Code almost always wants to watch
        that account's usage next. It is done openly and named in the panel,
        because the silent version of this is exactly the confusion issue #11
        was filed about.
        """
        try:
            data, failure = cc_accounts.read_profile(profile_name)
            org = None if failure else data.get('organizationUuid')
        except Exception:
            org = None
        acc = find_account_by_org(self.cfg, org) if org else None
        if acc and acc.get('id') != self.cfg.get('active_account'):
            self._switch_account(acc.get('id'))
        elif acc:
            # Already on show: nothing read it again, and an error saying
            # "switch Claude Code back to it" stayed up for a whole interval
            # after the switch had done exactly that (review of 2026-09-26).
            self._clear_error()
            self.refresh()
        return acc

    def _cc_save_snapshot(self, name, on_done=None, status=None, acc_id=None):
        """Save the login signed in now, under `name`.

        It has to SAY it worked. The first version reopened the page and left
        it at that: the login really was saved, the file on disk really did
        change, and the user reported that nothing was being saved, because
        the only visible difference was a date and sixteen hex digits nobody
        compares. A gesture with no answer reads as a gesture that failed.

        The answer goes to the page that asked, and only while it is open: a
        message kept for "whichever page opens next" described one account on
        another account's page (review of 2026-09-26).
        """
        acc = next((a for a in self.cfg.get('accounts', [])
                    if acc_id and a.get('id') == acc_id), None)
        # The account the page is about: a page opened before Claude Code
        # moved to another account saved that account's login under this
        # one's name (review of 2026-09-26).
        expect = (acc or {}).get('org_id') or None

        def work():
            try:
                prof = cc_accounts.save_profile(name, call=cc_http, expect_org=expect)
                err, when = None, prof.get('savedAt')
            except Exception as e:
                why = str(e)
                # The module refuses with a message key, said through cc_say so
                # that a sentence needing a value gets one ('{path}' was shown
                # as it is); anything else is an error from the system, shown
                # with no secret in it.
                err = (cc_say({'key': why, 'data': {'path': cc_accounts.cred_file(),
                                                    'why': ''}})
                       if why.startswith('cc_') else _redact(why))
                when = None

            def apply():
                if status is not None and not status.winfo_exists():
                    # The page was closed meanwhile: nothing to reopen, and no
                    # message left behind for some other page to show.
                    wlog(f'CC     saving the login as {name}: '
                         f'{"refused" if err else "done"}, the page was closed')
                    return
                if err:
                    if status is not None:
                        status.config(text=err, fg=RED)
                    return
                # Carried across the reopen: the label showing it is about to
                # be destroyed with the window it lives in.
                self._cc_flash = (t('cc_ui_snapshot_saved').format(
                    when=pretty_date(when, True) or ''), DOT_GREEN, acc_id)
                if on_done:
                    on_done()
            try:
                self.root.after(0, apply)
            except (tk.TclError, RuntimeError) as e:
                wlog(f'CC     could not report the snapshot: {_redact(str(e))}')

        if status is not None:
            status.config(text=t('dlg_verifying'), fg=BLUE)
        threading.Thread(target=work, daemon=True).start()

    def _cc_verify(self, name, done=None):
        """Check a saved login with the server, off the main thread
        (cc_accounts.verify): renewed and kept renewed, or, for the login in
        use, asked about with its short token. `done` redraws the list (or
        whatever started it), once now (for "Checking...") and once with the
        answer; an open account page showing this login is drawn again too,
        when nothing on it is in the user's hands (_cc_views_after_check).

        A switch at work holds the renewal lock, and the check waits for it
        (cc_accounts.renewal_lock): dropped while a switch ran, it answered
        nothing at all (review of 2026-09-30).
        """
        busy = self.__dict__.setdefault('_cc_verifying', set())
        if name in busy:
            return
        busy.add(name)

        def refresh():
            if done:
                try:
                    done()
                except tk.TclError:
                    pass
            self._cc_views_after_check(name)

        def work():
            try:
                res = cc_accounts.verify(name, call=cc_http, post=cc_post)
            except Exception as e:
                wlog(f'CC     verify raised: {_redact(str(e))}')
                res = {'judgement': cc_accounts.verdict(
                    cc_accounts.UNKNOWN, 'cc_j_no_answer', {}, 'cc_r_check_connection')}
            # What the answer is about: the token verify looked at, under the
            # renewal lock, the saved login's or, for a check of the login in
            # use, the live one's. Once that changes (a sign-in, a switch,
            # Claude Code renewing), the answer says nothing any more
            # (_cc_status), as the verdict kept on disk (last_check). Keyed by
            # name alone, "refused, sign in again" outlived the sign-in it
            # asked for; read after the check, an answer that had waited for a
            # switch was pinned to the token the switch left (review of
            # 2026-09-30, both iterations).
            if res.get('in_use'):
                about = (None, res.get('about_live') or '')
            elif res.get('about') is not None:
                # "Cannot tell" and "the live login is refused" are about the
                # live login too: they stop meaning anything once it changes
                # (a sign-in, as their remedy asks).
                about = (res['about'], res.get('about_live'))
            else:
                # Nothing looked at (another switch or check held the lock):
                # about the saved login as it stands.
                try:
                    data, _failure = cc_accounts.read_profile(name)
                    about = (cc_accounts.fingerprint(((data or {}).get('claudeAiOauth') or {})
                                                     .get('refreshToken')), None)
                except Exception:
                    about = ('', None)      # about nothing known: never shown

            def apply():
                busy.discard(name)
                j = res.get('judgement') or {}
                wlog(f"CC     checked the saved login {name}: {j.get('kind')} ({j.get('key')})")
                self.__dict__.setdefault('_cc_verify_results', {})[name] = (
                    j, datetime.now()) + about
                refresh()
            try:
                self.root.after(0, apply)
            except (tk.TclError, RuntimeError) as e:
                wlog(f'CC     could not report the check: {_redact(str(e))}')

        threading.Thread(target=work, daemon=True).start()
        refresh()

    def _cc_views_after_check(self, name):
        """Draw again the account page showing this saved login, if it is open,
        and only through the page's own guard (_cc_redraw_if_idle): a name
        being typed, a colour chosen, a message on screen stay. The list is
        its caller's (`done`)."""
        page = self._dialogs.get('account_details')
        try:
            if page is None or not page.winfo_exists():
                return
        except tk.TclError:
            return
        if getattr(page, '_cc_profile_name', None) != name:
            return
        redraw = getattr(page, '_cc_redraw_if_idle', None)
        if redraw is not None:
            redraw()

    def _cc_status(self, profile, signed_in_here, live_print=None):
        """(colour, text, tooltip, more) of an account's Claude Code login,
        for its row and its page: in use here, saved and good until, verified
        when, refused, or not usable and why. `more` is what the tooltip of a
        line cut to fit adds after the whole line: the remedy, when the line
        does not already say it. Joined to the whole tooltip instead, the
        reason came twice (review of 2026-09-30, second and third iterations).
        `live_print`: the fingerprint of the renewal token in Claude Code's
        file now."""
        name = (profile or {}).get('name')
        if name and name in getattr(self, '_cc_verifying', set()):
            return BLUE, t('cc_ui_verifying'), '', ''
        check = (profile or {}).get('check')
        until = (profile or {}).get('refresh_expires')
        until_txt = cc_day(until)
        said = getattr(self, '_cc_verify_results', {}).get(name) if name else None
        # An answer of this session is about the tokens it was given for (see
        # _cc_verify): once the saved login, or for a check of the login in
        # use the live one, holds another, it says nothing any more.
        if said and ((said[2] is not None and said[2] != (profile or {}).get('refresh_print'))
                     or (said[3] is not None and said[3] != live_print)):
            said = None
        # A good answer about a saved login is kept in the login itself, with
        # its time: only the others need remembering here.
        session = None if said and said[0].get('kind') == cc_accounts.GOOD else said
        tip = ''
        if session:
            tip = '\n'.join(x for x in (cc_say(session[0]), cc_say(session[0], 'remedy')) if x)
        if signed_in_here:
            # The latest word on the login in use, whatever it was: the check
            # kept in its saved login, or the one made in this session, which
            # is not kept there when the saved login lags behind the live one
            # (cc_accounts.verify checks the live one all the same).
            # A refusal of our own rule keeps its own remedy, and is then said
            # as what it is, not "refused by the server" (review of 2.11,
            # first iteration).
            remedy = ''
            if check and check['kind'] == cc_accounts.BAD:
                remedy = ('cc_r_resave_while_active'
                          if check.get('key') in cc_accounts.OWN_REFUSALS
                          else 'cc_r_login_again')
            words = [(check['at'], check['kind'],
                      cc_accounts.verdict(check['kind'], check.get('key') or '', {'name': name},
                                          remedy))
                     ] if check else []
            if said:
                words.append((said[1], said[0].get('kind'), said[0]))
            if not words:
                return BLUE, t('cc_ui_st_in_use'), '', ''
            at, kind, j = max(words, key=lambda x: x[0])
            tip = '\n'.join(x for x in (cc_say(j), cc_say(j, 'remedy')) if x)
            if kind == cc_accounts.GOOD:
                return BLUE, t('cc_ui_st_in_use_ok').format(when=cc_when(at)), '', ''
            if kind == cc_accounts.BAD:
                if (j or {}).get('remedy') == 'cc_r_login_again':
                    # A refusal: the line itself says "sign in again".
                    return RED, t('cc_ui_st_refused').format(when=cc_when(at)), tip, ''
                # Not a refusal (another account's credentials, an earlier
                # token of this sign-in): said as what it is, with its own
                # remedy (review of 2026-09-30, fourth iteration).
                return (RED, t('cc_ui_st_bad').format(why=cc_say(j)), tip,
                        cc_say(j, 'remedy'))
            return (ORANGE, t('cc_ui_st_unverified').format(when=cc_when(at), why=cc_say(j)),
                    tip, cc_say(j, 'remedy'))
        if (profile.get('active') and said and said[0].get('key') == 'cc_j_verified_in_use'
                and (not check or said[1] > check['at'])):
            # Checked as the login in use, on the server's word, where the
            # disk alone could only say "likely" (right after a sign-in).
            return BLUE, t('cc_ui_st_in_use_ok').format(when=cc_when(said[1])), '', ''
        if profile.get('verdict') == cc_accounts.BAD:
            # A refusal kept by our own rule (an earlier token of the login in
            # use) is not the server's: it falls through to its own words.
            if (check and check['kind'] == cc_accounts.BAD
                    and check.get('key') not in cc_accounts.OWN_REFUSALS):
                j = next((x for x in profile.get('judgements') or []
                          if x.get('key') == 'cc_j_renew_refused_before'), None)
                return RED, t('cc_ui_st_refused').format(when=cc_when(check['at'])), \
                    '\n'.join(x for x in (cc_say(j), cc_say(j, 'remedy')) if x) if j else '', ''
            bad = next((x for x in profile.get('judgements') or []
                        if x.get('kind') == cc_accounts.BAD), None)
            return RED, t('cc_ui_st_bad').format(why=cc_say(bad) if bad else ''), \
                '\n'.join(x for x in (cc_say(bad), cc_say(bad, 'remedy')) if x) if bad else '', \
                cc_say(bad, 'remedy') if bad else ''
        if session and (not check or session[1] > check['at']):
            return ORANGE, t('cc_ui_st_unverified').format(
                when=cc_when(session[1]), why=cc_say(session[0])), tip, \
                cc_say(session[0], 'remedy')
        if check and check['kind'] == cc_accounts.GOOD:
            if not until:
                # A login saved without its date: nothing to tell, rather than
                # "good until ?".
                return DOT_GREEN, t('cc_ui_st_verified_no_date').format(
                    when=cc_when(check['at'])), tip, ''
            return DOT_GREEN, t('cc_ui_st_verified').format(
                when=cc_when(check['at']), until=until_txt), tip, ''
        if not until:
            return DIM, t('cc_ui_st_saved_no_date'), tip, ''
        return DIM, t('cc_ui_st_saved').format(until=until_txt), tip, ''

    def _account_row(self, parent, acc, rebuild, cc_state=None, width=None):
        """One account in the list.

        Two different things can be true of a row and they are shown apart: the
        account the widget is displaying, and the account Claude Code is signed
        in as on this computer right now. They are often not the same, and
        reading one as the other is exactly the confusion issue #11 was about.
        """
        active = acc.get('id') == self.cfg.get('active_account')
        base = BG
        accent = account_color(acc)
        row = tk.Frame(parent, bg=base, cursor='hand2')
        row.pack(fill='x', pady=1)
        cells = [row]

        stripe = tk.Frame(row, bg=(accent if active else base), width=3)
        stripe.pack(side='left', fill='y')

        bubble = self._account_bubble(row, acc)
        bubble.pack(side='left', padx=(8, 10), pady=8)
        cells.append(bubble)

        # One clear control instead of three small icons: everything about the
        # account lives on its own page now.
        # Controls carry their own command; cells carry the row's. Keeping the
        # two lists apart is what stops a button from being quietly rebound to
        # something else.
        controls = []
        btn = self._secondary_pill(row, t('dlg_account_manage'),
                                   lambda: self._account_details_dialog(acc, rebuild))
        btn.pack(side='right', padx=(6, 8))
        controls.append(btn)

        # Beside it, the one gesture worth reaching without opening the page:
        # move Claude Code onto this account. It appears only when there is
        # something to move onto, and not on the account already signed in,
        # where it would do nothing.
        st_cc = cc_state or getattr(self, '_cc_saved', None) or {}
        # (Nor has the login of another folder: the main login never moves
        # onto it, and none of the saved ones is its own.)
        agy = account_provider(acc) == PROVIDER_AGY or bool(acc.get('cc_dir'))
        # An Antigravity account has nothing to do with Claude Code's logins:
        # no saved one is its own, and no switch leads to it.
        profile = None if agy else self._cc_profile_for(acc, st_cc or None)
        # 🔴 One decision, two things drawn from it: this button and the
        # badge below. The module elects ONE profile as the account in use;
        # when each profile answered for itself, two of them could say yes at
        # once and the badge went to whichever name sorted first - and right
        # after a sign-in none of them said yes, so every row offered a switch
        # onto the account the user was already on.
        # The badge says a fact, so it needs a proof: a guess from the identity
        # cache, which lags behind a sign-in, is not one (the account page
        # already refused it; the list did not, and put the badge on the
        # account the user had just left).
        live_cc = st_cc.get('live') or {}
        if profile is not None:
            signed_in_here = bool(profile.get('active')
                                  and profile.get('certainty') == 'certain')
        else:
            # No saved login to carry the mark: the server's word for the live
            # login is proof enough. 2.9.1 showed the badge from it, and the
            # account page says "in use here" from the same reading (review of
            # 2026-09-26).
            signed_in_here = bool(not agy and live_cc.get('org_source') == 'server'
                                  and live_cc.get('org') == acc.get('org_id'))
        # And a switch is offered only when it is known whose login is live.
        # When nobody can say, the module refuses the switch anyway, and a
        # button that can only answer "not now" is a button that should not
        # be there.
        # With no login in Claude Code's file at all, nothing is in use and
        # a switch has nothing to protect (cc_accounts.switch): it is offered.
        cc_known = (bool(live_cc.get('org')) or cc_accounts.holds_no_login(live_cc) or any(
            p.get('active') and p.get('certainty') == 'certain'
            for p in st_cc.get('profiles') or []))
        # Nor onto a saved login that is dead: the switch could only refuse it,
        # while the account page says "sign in again" (review of 2026-09-26).
        if (profile and not profile.get('active') and cc_known
                and profile.get('verdict') != cc_accounts.BAD):
            switch_btn = self._secondary_pill(
                row, t('cc_ui_switch'),
                lambda n=profile['name']: self._cc_switch_dialog(n, rebuild))
            switch_btn.pack(side='right', padx=(0, 0))
            # 🔴 NOT added to `cells`. Every cell gets the row's own click
            # binding below, and binding <Button-1> on a pill REPLACES the
            # handler the pill was built with: the button then silently did
            # the row's job instead of its own, which from outside looks like
            # a button that does nothing at all.
            controls.append(switch_btn)
            word, colour, judgement = self._cc_verdict_text(profile)
            self._tooltip(switch_btn, '\n'.join(
                x for x in (t('cc_ui_switch_to').format(
                                name=acc.get('name') or profile['name']),
                            cc_say(judgement) if judgement else '') if x))

        txt = tk.Frame(row, bg=base)
        txt.pack(side='left', fill='x', expand=True)
        cells.append(txt)

        head = tk.Frame(txt, bg=base)
        head.pack(fill='x')
        cells.append(head)
        # What is left once the stripe, the bubble and the buttons on the
        # right have taken theirs. Measured from the widgets themselves, so a
        # translation that makes a button wider narrows the text instead of
        # pushing the row out of the window.
        room = (width or self.dp(540)) - self.dp(58)
        for c in controls:
            room -= c.winfo_reqwidth() + self.dp(8)
        room = max(self.dp(80), room)

        name_lbl = tk.Label(head, text=elide(acc.get('name') or '-', FT_DLG_BTN_B,
                                             room - self.dp(96)),
                            font=FT_DLG_BTN_B, fg=FG, bg=base, anchor='w')
        name_lbl.pack(side='left')
        cells.append(name_lbl)

        def badge(text_, color):
            b = tk.Label(head, text=text_, font=FT_DLG_HINT, fg=color, bg=base,
                         padx=6)
            b.pack(side='left', padx=(6, 0))
            cells.append(b)

        if active:
            badge(t('dlg_active'), accent)
        # Whose login Claude Code has here is said on the row's own line for
        # its login (below), with the state of that login, instead of by a
        # second badge beside the name.

        methods = account_methods(acc)
        # The way of its last reading while it still has it, as on its page:
        # with the key first, an expired key read through the login still
        # said "Session key" here (review of 2.12, first iteration).
        first = self._likely_way(acc)
        how = (t('auth_agy') if first == AUTH_AGY
               else f"{t('auth_cc_dir')} ({cc_dir_show(acc.get('cc_dir') or '')})"
               if first == AUTH_CC_DIR
               else t('auth_claude_code') if first == AUTH_CC
               else t('auth_key') if methods else t('dlg_account_no_method'))
        sub_txt = ' \u00b7 '.join([x for x in (acc.get('email'), acc.get('plan'), how) if x])
        shown = elide(sub_txt, FT_DLG_HINT, room)
        sub_lbl = tk.Label(txt, text=shown, font=FT_DLG_HINT, fg=DIM,
                           bg=base, anchor='w')
        sub_lbl.pack(fill='x')
        if shown != sub_txt:
            self._tooltip(sub_lbl, sub_txt)
        cells.append(sub_lbl)

        # The Claude Code login of this account, on a line of its own: whose
        # it is on this computer, whether the server still accepts the saved
        # one and since when, and the Verify beside the fact it verifies. The
        # row had room for two buttons on the right, not three (the user,
        # 2026-09-30: "the Verify button would not fit, review the UI").
        st_line = None
        st_cut = {'on': False}
        if profile is not None or signed_in_here:
            colour, st_text, st_tip, st_more = self._cc_status(
                profile, signed_in_here, live_cc.get('refresh_print'))
            st_line = tk.Frame(txt, bg=base)
            st_line.pack(fill='x', pady=(self.dp(2), 0))
            cells.append(st_line)
            # Drawn, not a glyph: the Japanese font's circle is twice the
            # Latin one's.
            dot = tk.Label(st_line, image=_dot_image(self.dp(7), colour), bg=base)
            dot.pack(side='left')
            cells.append(dot)
            st_lbl = tk.Label(st_line, text=st_text, font=FT_DLG_HINT,
                              fg=DIM if colour in (DIM, BLUE, DOT_GREEN) else colour,
                              bg=base, anchor='w')
            st_lbl.pack(side='left', padx=(self.dp(4), 0))
            cells.append(st_lbl)
            # One tooltip: the words the row had to cut (fit), then why, if
            # there is a why. Cut with no tooltip, the time of a check or the
            # date a login is good until could not be read at all (review of
            # 2026-09-30).
            def st_tip_now():
                if not st_cut['on']:
                    return st_tip
                # The whole line, then only what it does not already say (the
                # remedy, _cc_status): the reason twice read as a stutter
                # (review of 2026-09-30, second and third iterations).
                return '\n'.join(x for x in (st_text, st_more) if x)

            self._tooltip(st_lbl, st_tip_now)
            if profile is not None:
                # A switch at work does not grey it: the check waits for the
                # switch (_cc_verify).
                busy = profile['name'] in getattr(self, '_cc_verifying', set())
                link = tk.Label(st_line, text=t('cc_ui_verify'), font=FT_DLG_HINT,
                                fg=DIM if busy else BLUE, bg=base,
                                cursor='arrow' if busy else 'hand2')
                link.pack(side='left', padx=(self.dp(10), 0))
                if not busy:
                    link.bind('<Button-1>', lambda e, n=profile['name']:
                              self._cc_verify(n, rebuild))
                    link.bind('<Enter>', lambda e: link.config(
                        font=FT_DLG_HINT_LINK))
                    link.bind('<Leave>', lambda e: link.config(font=FT_DLG_HINT))
                    self._tooltip(link, t('cc_ui_verify_tip'))
                # A control, not a cell: the row's click would replace its own.
                controls.append(link)
            st_full = st_text

        def switch(_e=None):
            self._switch_account(acc.get('id'), rebuild)

        for c in cells:
            if c not in controls:
                c.bind('<Button-1>', switch)

        # The estimate above is only a first guess, made before anything is
        # laid out: at 100% it gave the text about 35 pixels that did not
        # exist, the name ran under Switch and nothing was cut, so no tooltip
        # either (review of 2026-09-26). Once the row is laid out, the text is
        # cut to the width its column really got, badges measured, not guessed.
        full_name = acc.get('name') or '-'
        badges = [b for b in head.winfo_children() if b is not name_lbl]
        tip_state = {'on': shown != sub_txt, 'name': False}

        def inner(lbl):
            # What a label adds around its text: padding and border, both sides.
            try:
                return 2 * sum(int(float(lbl.cget(o)))
                               for o in ('padx', 'bd', 'highlightthickness'))
            except (tk.TclError, ValueError):
                return self.dp(6)

        def fit(_e=None):
            avail = txt.winfo_width()
            if avail <= 1:
                return
            taken = sum(b.winfo_reqwidth() + self.dp(6) for b in badges)
            # The text is cut to what is left once the label's own padding and
            # border are paid for: cut to the whole column, the last letters
            # and the ellipsis went under the edge by those few pixels.
            name_now = elide(full_name, FT_DLG_BTN_B,
                             max(self.dp(40), avail - taken - inner(name_lbl)))
            name_lbl.config(text=name_now)
            if name_now != full_name and not tip_state['name']:
                self._tooltip(name_lbl, full_name)
                tip_state['name'] = True
            now = elide(sub_txt, FT_DLG_HINT, avail - inner(sub_lbl))
            sub_lbl.config(text=now)
            if now != sub_txt and not tip_state['on']:
                self._tooltip(sub_lbl, sub_txt)
                tip_state['on'] = True
            if st_line is not None:
                # What the dot and the Verify leave to the words between them.
                others = sum(c.winfo_reqwidth() + self.dp(10)
                             for c in st_line.winfo_children() if c is not st_lbl)
                now = elide(st_full, FT_DLG_HINT,
                            max(self.dp(40), avail - others - inner(st_lbl)))
                st_lbl.config(text=now)
                st_cut['on'] = now != st_full

        txt.bind('<Configure>', fit, add='+')


    def _accounts_dialog(self):
        # Wider than it was: each row carries two controls, and in Italian and
        # Japanese the labels beside them need the room. The rows cut their own
        # text to whatever is left, so this is comfort, not correctness.
        dw, dh = self._dlg_size(580, 150)
        # dh is just a floor; the dialog is resized to fit the list on every
        # rebuild (fit) so the height grows with the account count and the Add
        # button below the list stays visible without a cap or scrolling.
        dlg, body = self._build_dialog_frame(t('dlg_accounts_title'), dw, dh, key='accounts')

        # Bottom controls first (see the layout contract in _build_dialog_frame):
        # a long account list must eat into the list, never into these.
        add_host = tk.Frame(body, bg=BG)
        add_host.pack(fill='x', side='bottom')
        tk.Frame(add_host, bg=BAR_BG, height=1).pack(fill='x', pady=(12, 12))
        buttons = tk.Frame(add_host, bg=BG)
        buttons.pack(fill='x')
        self._secondary_pill(buttons, t('dlg_add_account'),
                             lambda: self._add_account(rebuild)).pack(side='left')
        def open_usage_page():
            # Close first: this dialog is topmost and frameless, so it would
            # otherwise float over the page the user just asked to read, with
            # no taskbar button to send it behind.
            dlg.destroy()
            self._open_claude_usage()

        # Bare U+2197, no text-presentation selector: the icon is drawn in
        # Segoe UI, which has no emoji form to suppress, and Tk would measure
        # the selector as an extra blank advance that pushes the arrow away
        # from its caption.
        self._outline_pill(buttons, t('menu_open_claude'),
                           open_usage_page, icon='↗').pack(side='right')

        # Which account Claude Code is signed in as on this machine. It is a
        # fact about the computer, not about the widget, so it sits above the
        # list rather than on any single row.
        cc_lbl = tk.Label(body, text='', font=FT_DLG_HINT, fg=DIM, bg=BG,
                          anchor='w', justify='left', wraplength=dw - 2 * DLG_PAD_X)
        cc_lbl.pack(fill='x', pady=(0, 10))
        # On hover, why no row carries the "in use here" mark when none does:
        # the module works it out on every read, and it used to be worked out
        # for nobody (review of 2026-09-26).
        cc_tip = {'text': ''}
        self._tooltip(cc_lbl, lambda: cc_tip['text'])

        list_frame = tk.Frame(body, bg=BG)
        list_frame.pack(fill='x')

        def rebuild():
            # The list changed (added, removed, renamed): so do the blocks
            # under the bars, whether or not this window is still open.
            self._refresh_others()
            # An account page outlives the list it was opened from when the
            # list is opened again from the menu, and calls back into it on
            # save: by then this list is gone.
            if not list_frame.winfo_exists():
                return
            # Held still while its rows are destroyed and built again (_hold):
            # in view, they came back one by one.
            self._hold(dlg)
            # One read of the profiles for the whole list, not one per row: two
            # rows built from two reads could describe two different instants.
            self._cc_saved = self._cc_state()
            # The badge saying which account Claude Code is signed in as comes
            # from the SAME read that decides whether the row offers a switch.
            # It used to come from a network probe made once when the window
            # opened, so after a switch the button moved and the badge stayed
            # where it was until the window was closed and opened again.
            st_read = self._cc_saved or {}
            cc_lbl.config(text=self._cc_here_text(st_read))
            unrecognised = st_read.get('unrecognised')
            cc_tip['text'] = '\n'.join(x for x in (cc_say(unrecognised),
                                                   cc_say(unrecognised, 'remedy'))
                                       if x) if unrecognised else ''
            for w in list_frame.winfo_children():
                w.destroy()
            accounts = self.cfg.get('accounts', [])
            if not accounts:
                tk.Label(list_frame, text=t('dlg_no_accounts'), font=FT_DLG_BODY,
                         fg=DIM, bg=BG, anchor='w').pack(fill='x', padx=8, pady=10)
            for acc in accounts:
                self._account_row(list_frame, acc, rebuild, st_read, width=dw)
            self._place_dialog(dlg, dw)

        rebuild()
        # The live file may hold a sign-in nothing here has caught up with yet.
        # Asking the server whose it is, and bringing that profile back in
        # step, happens off the main thread; the list is drawn again after.
        self._cc_sync_login(after=rebuild)
        # Said again now that the check is under way: a login that names no
        # organization reads "checking" until the answer draws the list again.
        cc_lbl.config(text=self._cc_here_text(self._cc_saved))

    def _cc_here_text(self, state):
        """The line above the account list: whose login Claude Code has on
        this computer, from the same reading as the rows below it.

        It used to wait for a probe that only started when the file named an
        organization (so after a sign-in it said "Checking..." for as long as
        the window stayed open), and to call any failure of that probe "no
        login", a rate limit included (review of 2026-09-26). Each state now
        says what it is, and the e-mail comes from the server's answer, the
        widget's own account for that organization, or its saved login.
        """
        live = (state or {}).get('live') or {}
        if not live.get('read') or not live.get('access_print'):
            return t('cc_here_none')
        org = live.get('org')
        if not org:
            return (t('cc_here_checking') if getattr(self, '_cc_sync_busy', False)
                    else t('cc_here_unknown'))
        acc = find_account_by_org(self.cfg, org) or {}
        who = live.get('server_email') or acc.get('email')
        if not who:
            prof = cc_accounts.find_profile_for_org(org, (state or {}).get('profiles') or [])
            # An account in the list is named even when it has no e-mail yet:
            # "an account not in this list" would be false of it.
            who = (prof or {}).get('email') or acc.get('name')
        text = t('cc_here').format(email=who) if who else t('cc_here_unlisted')
        try:
            expired = int(live.get('access_expires') or 0) / 1000
        except (TypeError, ValueError):
            expired = 0
        if expired and expired <= time.time():
            text += ' ' + t('cc_here_renews')
        return text

    def _backfill_identity(self):
        """One-time identity fill for the active account. A config migrated
        from the pre-multi-account format has no email/plan and a placeholder
        name; fetch them in the background so the account list shows the real
        identity without the user re-entering the key."""
        a = active_account(self.cfg)
        if not a or a.get('email') or not a.get('session_key'):
            return
        key, acc_id = a['session_key'], a.get('id')

        def work():
            try:
                info = fetch_account_info(key)
            except Exception as e:
                wlog(f'ACCT   identity backfill failed: {e}')
                return

            def apply():
                acc = active_account(self.cfg)
                if not acc or acc.get('id') != acc_id:
                    return
                if info.get('email'):
                    acc['email'] = info['email']
                # The plan of the account's own org: for a login that reads
                # several, info['plan'] is the browser's last-active one (#16).
                own = next((c for c in info.get('org_choices') or []
                            if c['id'] == acc.get('org_id')), None)
                plan = plan_label(own['tier']) if own else info.get('plan')
                if plan:
                    acc['plan'] = plan
                # Replace only an auto-generated placeholder name.
                if info.get('name') and re.match(r'^Account \d+$', acc.get('name', '')):
                    acc['name'] = info['name']
                save_cfg(self.cfg)
            self.root.after(0, apply)
        threading.Thread(target=work, daemon=True).start()

    def _set_active_account(self, acc_id, force=False):
        """Make `acc_id` the account on show, and forget the previous one.

        🔴 Every change of the account on show comes through here.
        Only the switch in the list used to empty the bars: adding an account,
        adopting one, linking a login and removing one each changed it their
        own way, and a fetch already on its way painted the previous account's
        numbers under the new name (review of 2026-09-26, five findings about
        the same fault). The fetch generation moves on, so answers still in
        flight are dropped; the bars, the last data, the taskbar overlay and
        the countdown start again. `force` does all of it even when the id
        stays the same, for an account whose identity just changed under it.
        Returns whether anything changed.
        """
        if not force and self.cfg.get('active_account') == acc_id:
            return False
        # A reading on its way for the account leaving is dropped: its dot
        # stops with it (_show_refreshing).
        if getattr(self, '_main_reading_id', None):
            self._reading_ended(self._main_reading_id)
            self._main_reading_id = None
        bars_before = self._essential_bar_ids()
        self.cfg['active_account'] = acc_id
        # Put on the bars, it is drawn whatever the list says
        # (_display_accounts), and the list keeps saying it: an account the
        # user took off What to show, put on the bars from the accounts
        # window, stayed on the widget after another one took the bars
        # (2.13).
        mirror_active(self.cfg)
        save_cfg(self.cfg)
        self._fetch_gen += 1
        self._soft_note = None
        self._clear_error()
        for sec in self._all_sections():
            sec.clear()
        self._has_usage = False
        self._last_data = None
        self._last_session_pct = None
        self._resets_at = []
        # The labels are the account's too: another service calls its bars
        # by other names, and what one account's windows were says nothing
        # of the next one's.
        self._agy_seen = {}
        if self._relabel_bars():
            self._update_minsize()
            self._sync_ess_reset_mode()
        if bars_before != self._essential_bar_ids():
            # Each account has its own choice of bars: the layout follows.
            self._apply_bar_selection()
        # The account that left the bars takes a block under them, and the
        # one that came up leaves its own.
        self._refresh_others()
        self._push_taskbar_state()
        # Reset the countdown / dot so they restart for the new account.
        self._set_pulse(False)
        self._apply_dot_phase('off')
        if self._countdown_job:
            self.root.after_cancel(self._countdown_job)
            self._countdown_job = None
        if acc_id:
            self.refresh()
            # The periodic refresh starts here too. It used to start only at
            # launch with an account already there, or from the setup window:
            # a first account added from Accounts > Add account was read once
            # and never again, and no sign-in to Claude Code was noticed
            # (review of 2026-09-26, third iteration). Always set again: the
            # account shown before kept its own interval, and with two
            # intervals a key's 30 s countdown ran out while the next refresh
            # waited for the login's 10 minutes (review of 2.12, first
            # iteration). _schedule drops the timer there was.
            self._schedule()
        return True

    def _switch_account(self, acc_id, rebuild=None):
        if self._set_active_account(acc_id) and rebuild:
            rebuild()

    def _can_switch_to(self, acc_id):
        """Whether a click on this account's name, in the blocks or the
        rows of rings, puts it on show: another account the user shows. One
        taken off What to show is in a view the expand dot opened to be
        read only: put on show from there, it stayed on the strip when the
        view folded, since the account on show is always drawn (the user,
        14/12)."""
        acc = next((a for a in self.cfg.get('accounts', [])
                    if isinstance(a, dict) and a.get('id') == acc_id), None)
        return (acc is not None and not acc.get('hidden')
                and acc_id != self.cfg.get('active_account'))

    def _switch_shown(self, acc_id):
        """A click on another account's name (_can_switch_to)."""
        if self._can_switch_to(acc_id):
            self._switch_account(acc_id)

    def _add_account(self, rebuild):
        """Pick a way in, then run it. Both ways end on the same account model,
        and both check whether that account is already in the list."""
        def on_success(key, info, name):
            existing = find_account_by_identity(self.cfg, info.get('org_id'),
                                                info.get('email'))
            if (existing is not None and existing.get('org_id')
                    and info.get('org_id') and existing['org_id'] != info['org_id']):
                # Same e-mail, another organization: another account, not an
                # update of this one (a personal and a team organization share
                # one address, and adopting gave the account the other's).
                existing = None
            if existing is not None:
                # Not a second account: the same one, reached with another
                # credential. Offer to bring it up to date instead of leaving
                # two rows counting the same usage.
                self._confirm_dialog(
                    t('dlg_account_exists_title'),
                    t('dlg_account_exists').format(name=existing.get('name') or '-'),
                    lambda: adopt(existing, key, info, name), label=t('dlg_update'))
                return
            n = len(self.cfg.get('accounts', [])) + 1
            acc = {'id': _new_id(),
                   'name': name or org_account_name(info) or info.get('name') or f'Account {n}',
                   'session_key': key, 'org_id': info['org_id'],
                   'email': info.get('email', ''), 'plan': info.get('plan', '')}
            self.cfg.setdefault('accounts', []).append(acc)
            self._set_active_account(acc['id'])
            finish()

        def adopt(acc, key, info, name):
            acc['session_key'] = key
            self._forget_way(acc['id'])
            acc['org_id'] = info.get('org_id') or acc.get('org_id')
            if name:
                acc['name'] = name
            for field in ('email', 'plan'):
                if info.get(field):
                    acc[field] = info[field]
            self._set_active_account(acc['id'], force=True)
            finish()

        def finish():
            save_cfg(self.cfg)
            rebuild()

        def with_key():
            close()
            self._session_key_dialog(t('dlg_add_account'), on_success=on_success,
                                     prefill='', show_name=True, on_done=rebuild,
                                     offer_cc=False)

        def with_login():
            close()
            self._session_key_dialog(t('dlg_add_account'), on_success=on_success,
                                     prefill='', show_name=True, on_done=rebuild,
                                     start_cc=True)

        def close():
            try:
                dlg.destroy()
            except tk.TclError:
                pass

        agy_busy = {'on': False}

        def say(text, colour):
            # In the window itself, which grows for it: the reading takes a
            # few seconds, and its outcome belongs where the click was.
            try:
                if not dlg.winfo_exists():
                    return
                self._hold(dlg)
                note.config(text=text, fg=colour)
                if not note.winfo_manager():
                    note.pack(fill='x', pady=(0, 8), before=buttons)
                self._place_dialog(dlg, dw, dh_floor=dh)
            except tk.TclError:
                pass

        def with_agy():
            # The login is read where it is and nothing is asked of the
            # user: the answer says whose it is, and that is the account.
            if agy_busy['on']:
                return
            agy_busy['on'] = True
            say(t('agy_linking'), DIM)

            def work():
                try:
                    got, err = agy_accounts.usage(agy_run, fresh=True, scratch=DATA_DIR,
                                                  timeout=agy_accounts.ADD_TIMEOUT_S), None
                except agy_accounts.AgyError as e:
                    # Out of time here is often the CLI updating itself, on
                    # the first run in a while (2026-12-12).
                    got, err = None, (t('agy_add_timeout') if e.key == 'agy_cli_timeout'
                                      else agy_say(e))
                except Exception as e:
                    got, err = None, _redact(str(e))
                try:
                    self.root.after(0, lambda: agy_done(got, err))
                except (tk.TclError, RuntimeError):
                    pass

            threading.Thread(target=work, daemon=True).start()

        def agy_done(got, err):
            agy_busy['on'] = False
            if err:
                say(err, RED)
                return
            email = got.get('email') or ''
            if not email:
                # An account is whoever signed in to the CLI: with no address
                # to tell, the next login would be read under this name (2.13).
                say(t('agy_login_unreadable'), RED)
                return
            existing = find_agy_account(self.cfg, email)
            if existing is not None:
                say(t('agy_already_added').format(name=existing.get('name') or '-'), DIM)
                return
            acc = {'id': _new_id(), 'name': t('agy_account_name'),
                   'provider': PROVIDER_AGY, 'agy_linked': True,
                   'session_key': '', 'org_id': '',
                   'email': email, 'plan': ''}
            self.cfg.setdefault('accounts', []).append(acc)
            close()
            self._set_active_account(acc['id'])
            finish()

        dw, dh = self._dlg_size(460, 330)
        dlg, body = self._build_dialog_frame(t('dlg_add_account'), dw, dh, key='add_account')
        tk.Label(body, text=t('dlg_add_how'), font=FT_DLG_H, fg=FG, bg=BG,
                 anchor='w').pack(fill='x', pady=(0, 12))

        def option(title, detail, cmd, enabled=True):
            card = tk.Frame(body, bg=BAR_BG, cursor='hand2' if enabled else 'arrow')
            card.pack(fill='x', pady=(0, 10), ipady=10)
            inner = tk.Frame(card, bg=BAR_BG)
            inner.pack(fill='x', padx=14)
            tk.Label(inner, text=title, font=FT_DLG_BTN_B,
                     fg=FG if enabled else DIM, bg=BAR_BG, anchor='w').pack(fill='x')
            tk.Label(inner, text=detail, font=FT_DLG_HINT, fg=DIM, bg=BAR_BG,
                     anchor='w', wraplength=dw - 70, justify='left').pack(fill='x')
            if enabled:
                for w in (card, inner, *inner.winfo_children()):
                    w.bind('<Button-1>', lambda e: cmd())
                    w.bind('<Enter>', lambda e, c=card: c.configure(bg=SOFT_BG_HV))
                    w.bind('<Leave>', lambda e, c=card: c.configure(bg=BAR_BG))
            return card

        cc_there = os.path.exists(cc_accounts.cred_file())
        option(t('auth_claude_code'),
               t('dlg_add_cc_detail') if cc_there else t('cc_state_absent'),
               with_login, enabled=cc_there)
        option(t('auth_key'), t('dlg_add_key_detail'), with_key)
        try:
            agy_there = agy_accounts.login_present()
        except Exception:
            agy_there = False
        option(t('auth_agy'),
               t('dlg_add_agy_detail') if agy_there else t('agy_state_absent'),
               with_agy, enabled=agy_there)

        warned = set()

        def with_dir(folder):
            # The account is the folder: nothing is asked of the server to
            # add it, and the first refresh reads it.
            login, shown = cc_dir_login(folder), cc_dir_show(folder)
            if login is None:
                say(t('cc_dir_none').format(folder=shown), RED)
                return
            main = cc_dir_login(os.path.dirname(cc_accounts.cred_file()))
            if (main and login['account'] and main['account'] == login['account']
                    and folder not in warned):
                # Said once, and the second click is the answer: the user
                # may be about to sign in there as the other account.
                warned.add(folder)
                say(t('cc_dir_same_account').format(folder=shown), ORANGE)
                return
            name = os.path.basename(os.path.normpath(folder))
            if name.lower().startswith('.claude-'):
                name = name[len('.claude-'):]
            acc = {'id': _new_id(), 'name': name or shown, 'cc_dir': folder,
                   'session_key': '', 'org_id': login['org'], 'email': '', 'plan': ''}
            self.cfg.setdefault('accounts', []).append(acc)
            close()
            finish()
            self._refresh_others()
            self.refresh()

        # At most three: a card each, and the window has an end.
        for folder in cc_dir_candidates(self.cfg)[:3]:
            option(t('auth_cc_dir'),
                   t('dlg_add_cc_dir_detail').format(folder=cc_dir_show(folder)),
                   lambda f=folder: with_dir(f))

        note = tk.Label(body, text='', font=FT_DLG_HINT, fg=DIM, bg=BG, anchor='w',
                        wraplength=dw - 2 * DLG_PAD_X, justify='left')
        buttons = tk.Frame(body, bg=BG)
        buttons.pack(fill='x', pady=(4, 0))
        self._outline_pill(buttons, t('dlg_cancel'), close).pack(side='right')
        self._place_dialog(dlg, dw, dh_floor=dh)


    def _edit_account_key(self, acc, rebuild):
        def on_success(key, info, name):
            org_before = acc.get('org_id')
            acc['session_key'] = key
            acc['org_id'] = info['org_id']
            # A key puts the account back on the session-key path: leaving
            # auth set would keep every fetch on the Claude Code token and
            # quietly ignore the key just entered.
            acc.pop('auth', None)
            # A new key: whatever the old one did is no longer said.
            self._forget_way(acc.get('id'))
            if name:
                acc['name'] = name
            if info.get('email'):
                acc['email'] = info['email']
            if info.get('plan'):
                acc['plan'] = info['plan']
            is_active = acc.get('id') == self.cfg.get('active_account')
            if is_active and org_before and org_before != acc.get('org_id'):
                # The key belongs to another organization: what is on the bars
                # is the old one's, and goes.
                self._set_active_account(acc['id'], force=True)
            else:
                if is_active:
                    mirror_active(self.cfg)
                save_cfg(self.cfg)
                if is_active:
                    # Only the account on show has its error on show: cleared
                    # for another account's key, it was gone until the next
                    # refresh (review of 2.11, second iteration).
                    self._clear_error()
                    self.refresh()
            rebuild()
        self._session_key_dialog(t('dlg_update_key'), on_success=on_success,
                                 prefill=acc.get('session_key', ''),
                                 show_name=True, name_prefill=acc.get('name', ''),
                                 keep_org=acc.get('org_id'))

    def _rename_account(self, acc, rebuild):
        def on_ok(name):
            name = name.strip()
            if name:
                acc['name'] = name
                save_cfg(self.cfg)
                rebuild()
        self._name_prompt(t('dlg_rename'), acc.get('name', ''), on_ok)

    def _remove_account(self, acc, rebuild):
        def on_yes():
            self.cfg['accounts'] = [a for a in self.cfg.get('accounts', [])
                                    if a.get('id') != acc.get('id')]
            if self.cfg.get('active_account') == acc.get('id'):
                accounts = self.cfg['accounts']
                # Through the one door: the removed account's numbers must not
                # stay on the bars under the next account's name.
                self._set_active_account(accounts[0]['id'] if accounts else None,
                                         force=True)
                if not accounts:
                    # Nothing active left to mirror: clear it, or the key the
                    # user just removed would stay in the config and in the
                    # backup that sync_backup refreshes below.
                    self.cfg['session_key'] = ''
                    self.cfg['org_id'] = ''
                    self._error(t('setup_required'),
                                action_label=t('action_setup_now'),
                                action_cmd=self._setup_dialog)
            save_cfg(self.cfg)
            # Removing an account means removing its key, backup included.
            sync_backup()
            rebuild()
        self._confirm_dialog(t('dlg_remove'), t('dlg_remove_confirm'), on_yes)

    def _name_prompt(self, title, initial, on_ok):
        """Small single-field text prompt (account rename)."""
        dw, dh = self._dlg_size(380, 170)
        dlg, body = self._build_dialog_frame(title, dw, dh, key='name_prompt')
        tk.Label(body, text=t('dlg_account_name'), font=FT_DLG_H, fg=FG,
                 bg=BG, anchor='w').pack(fill='x')
        wrap = tk.Frame(body, bg=BAR_BG, padx=1, pady=1)
        wrap.pack(fill='x', pady=(8, 0))
        entry = tk.Entry(wrap, font=FT_DLG_BODY, bg=BAR_BG, fg=FG,
                         insertbackground=FG, bd=0, highlightthickness=0, relief='flat')
        entry.pack(fill='x', ipady=7, ipadx=10)
        entry.insert(0, initial or '')
        entry.bind('<FocusIn>', lambda e: (wrap.configure(bg=FOCUS_RING),
                   entry.after_idle(lambda: entry.select_range(0, 'end'))))
        entry.bind('<FocusOut>', lambda e: wrap.configure(bg=BAR_BG))
        entry.focus_set()

        btns = tk.Frame(body, bg=BG)
        btns.pack(fill='x', side='bottom', pady=(12, 0))

        def confirm():
            on_ok(entry.get())
            dlg.destroy()
        self._primary_pill(btns, t('dlg_save'), confirm).pack(side='right')
        self._secondary_pill(btns, t('dlg_cancel'), dlg.destroy).pack(
            side='right', padx=(0, 8))
        entry.bind('<Return>', lambda e: confirm())
        self._place_dialog(dlg, dw)

    def _confirm_dialog(self, title, msg, on_yes, label=None):
        """Small yes/no confirmation. The button says what it will do: it
        said "Remove" on the question that offers to UPDATE an account."""
        dw, dh = self._dlg_size(380, 180)
        dlg, body = self._build_dialog_frame(title, dw, dh, key='confirm')
        tk.Label(body, text=msg, font=FT_DLG_BODY, fg=FG, bg=BG, anchor='w',
                 justify='left', wraplength=dw - 40).pack(fill='x')
        btns = tk.Frame(body, bg=BG)
        btns.pack(fill='x', side='bottom', pady=(16, 0))

        def confirm():
            on_yes()
            dlg.destroy()
        self._primary_pill(btns, label or t('dlg_remove'), confirm).pack(side='right')
        self._secondary_pill(btns, t('dlg_cancel'), dlg.destroy).pack(
            side='right', padx=(0, 8))
        self._place_dialog(dlg, dw)

    # ── Quit ─────────────────────────────────────────

    # ── Win32 toolwindow style ─────────────────────

    def _make_wintab_visible(self):
        """Cache the widget's HWND and apply the initial taskbar style."""
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            if not hwnd:
                hwnd = self.root.winfo_id()
            self._hwnd = hwnd
            self._apply_taskbar_visibility()
        except Exception:
            pass

    def _apply_taskbar_visibility(self):
        """Set or clear the taskbar icon based on the show_in_taskbar config.

        Off (default): WS_EX_TOOLWINDOW + WS_EX_NOACTIVATE - widget is a
        pure floating tool, no taskbar icon, no Win+Tab entry, never
        activates on click (which avoids the click-the-taskbar focus-
        transfer flash).

        On: WS_EX_APPWINDOW - widget gets a real taskbar icon, which is
        also a prerequisite for ITaskbarList3 progress drawing. Keep
        NOACTIVATE so the click-into-widget UX stays the same.
        """
        hwnd = getattr(self, '_hwnd', None)
        if not hwnd:
            return
        try:
            GWL_EXSTYLE      = -20
            WS_EX_APPWINDOW  = 0x00040000
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_NOACTIVATE = 0x08000000
            SWP_FRAMECHANGED = 0x0020
            SWP_NOMOVE       = 0x0002
            SWP_NOSIZE       = 0x0001
            SWP_NOZORDER     = 0x0004
            SWP_NOACTIVATE   = 0x0010
            SW_HIDE          = 0
            SW_SHOWNOACTIVATE = 4

            show = bool(self.cfg.get('show_in_taskbar', False))
            exstyle = ctypes.windll.user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
            if show:
                # Real taskbar icon: drop NOACTIVATE so clicking the icon
                # can raise the widget like any other app. Trade-off: the
                # widget can flash briefly when the user clicks back into
                # the taskbar, since focus transfer is no longer
                # suppressed. That's the cost of having a real icon.
                exstyle = ((exstyle | WS_EX_APPWINDOW)
                           & ~WS_EX_TOOLWINDOW & ~WS_EX_NOACTIVATE)
            else:
                # Pure floating tool window: NOACTIVATE on, no taskbar
                # icon, no foreground transitions, no flash.
                exstyle = ((exstyle | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
                           & ~WS_EX_APPWINDOW)

            # The taskbar/Win+Tab style change only takes effect once the
            # window has been hidden and shown again. Hide+show without
            # activation so the user's focus / topmost ordering doesn't
            # flicker.
            ctypes.windll.user32.ShowWindow(hwnd, SW_HIDE)
            ctypes.windll.user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, exstyle)
            ctypes.windll.user32.SetWindowPos(
                hwnd, 0, 0, 0, 0, 0,
                SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE
                | SWP_NOZORDER | SWP_NOACTIVATE)
            ctypes.windll.user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
            wlog(f'TASKBAR show_in_taskbar={show} exstyle={exstyle:#x}')
        except Exception as e:
            wlog(f'TASKBAR apply visibility failed: {e}')

    def _push_taskbar_state(self):
        """Push the cached usage % to the taskbar progress overlay.

        Colour mapping. ITaskbarList3 only exposes three coloured
        states (NORMAL / PAUSED / ERROR), so the bands collapse to:

            0-54   -> NORMAL  (Win11 accent colour, defaults to blue;
                                grey on the user's silver-themed setup)
            55-79  -> PAUSED  (yellow, warning)
            >=80   -> ERROR   (red, danger - same state at 100 %)

        The bar fill width tracks the actual percentage so even at low
        usage the wedge position gives a rough read in addition to the
        colour band.
        """
        tp = getattr(self, '_taskbar', None)
        hwnd = getattr(self, '_hwnd', None)
        if not tp or not hwnd:
            return
        if not self.cfg.get('show_in_taskbar', False):
            tp.set_state(hwnd, TaskbarProgress.NOPROGRESS)
            return
        pct = getattr(self, '_last_session_pct', None)
        if pct is None:
            tp.set_state(hwnd, TaskbarProgress.NOPROGRESS)
            return
        if pct >= 80:
            state = TaskbarProgress.ERROR     # red (incl. 100 %)
            label = 'ERROR/red'
        elif pct >= 55:
            state = TaskbarProgress.PAUSED    # yellow
            label = 'PAUSED/yellow'
        else:
            state = TaskbarProgress.NORMAL    # accent
            label = 'NORMAL/accent'
        # MSDN samples set the state BEFORE the value: SetProgressValue
        # is documented to "force the state to TBPF_NORMAL" the first
        # time it's called on a window that has no state, and the second
        # call (our SetProgressState) would then override that to the
        # right colour - which is fine, but doing state-then-value also
        # guarantees the colour is locked in.
        tp.set_state(hwnd, state)
        # Floor the rendered fill at 2 % so a freshly-reset session
        # (pct = 0) doesn't visually disappear. Windows renders
        # SetProgressValue(0, 100) as a 0-pixel fill - technically a
        # bar in NORMAL state, visually nothing - and the user reads
        # that as "the bar is gone" (reported after the session reset
        # from 100 % back to 0 %). A couple of pixels of accent colour
        # are enough to confirm the icon is still tracking.
        fill = max(2, min(100, int(pct)))
        tp.set_progress(hwnd, fill, 100)
        wlog(f'TASKBAR push pct={pct} state={label} hwnd={hwnd:#x}')

    # ── Keep topmost (above taskbar) ────────────────

    def _force_topmost(self):
        """Re-assert topmost for the widget (and for any open menu).

        Earlier versions skipped this step while a menu was open so the menu
        wouldn't be pushed under the widget. That was brittle: if the menu
        was never closed (user didn't click or press Escape), the widget
        stopped being re-raised and would eventually slip behind the taskbar.
        Now we raise the widget first and then the menu on top of it - both
        stay topmost and the menu keeps visual priority.
        """
        try:
            hwnd = getattr(self, '_hwnd', None)
            if not hwnd:
                hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
                if not hwnd:
                    hwnd = self.root.winfo_id()
                self._hwnd = hwnd
            # While the widget changes behind its picture (_reshape) it is
            # cloaked, and raising it changes nothing on screen. The picture
            # is not moved here: it stays where it was put, directly above the
            # widget as it was, under the widget's own popups (Windows keeps
            # a window's popups above it) and over what was under the widget.
            ctypes.windll.user32.SetWindowPos(
                hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
            self.root.attributes('-topmost', True)
            self._raise_covered_dialogs()
            # Keep the menu above the widget when it's open, and its flyout
            # with it: a re-raised page covered the flyout (third iteration).
            for m in (self._menu_win, self._flyout_win):
                if m and m.winfo_exists():
                    self._raise_window(m)
        except Exception:
            pass

    def _keep_topmost(self):
        """Re-assert topmost every 10ms to stay above taskbar.

        10ms is below the 16ms frame budget at 60Hz, so any taskbar-overlap
        flash is recovered within a single frame and stays imperceptible.
        SetWindowPos with NOMOVE/NOSIZE/NOACTIVATE is a cheap no-op when
        the window is already topmost, so the high cadence doesn't show
        up in CPU usage. Going lower (e.g. after(0)) would starve the Tk
        mainloop of drag/refresh/click events.
        """
        self._force_topmost()
        self._topmost_job = self.root.after(10, self._keep_topmost)

    @staticmethod
    def _raise_window(win):
        """To the top of the topmost band, without moving, resizing or
        activating it. A still picture standing in for it (_hold, and the one
        of the window it replaces) goes back above it: raised alone, the
        hidden window went over its own picture and the widget over both."""
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        ctypes.windll.user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
        for still in (getattr(win, '_stand_in', None), getattr(win, '_still', None)):
            if still is not None:
                still.lift()

    def _raise_covered_dialogs(self):
        """Put back above the widget the windows it covers.

        The widget raises itself every 10 ms, and a tall window that found no
        room above or below it had part of itself covered for good: at 150% on
        a 1080p screen, the account page with its advanced options open lost
        "Save" and "Remove account" under a widget parked at the bottom
        (photographs of 2026-09-26). In the order they opened, so a
        confirmation stays above the page that asked for it.

        From the first window the widget covers onwards, every window opened
        after it is raised too, whether it touches the widget or not: a
        confirmation or a picture picker opened from a covered page is placed
        clear of the widget, and raising the page alone put it back under the
        page within 10 ms, the click on it apparently dead (third iteration).
        Then the tooltips on show, the update banner and the menu's flyout,
        which belong above all of them. Windows opened before the first
        covered one keep their order.
        """
        alive = []
        raising = False
        # The widget, and the picture standing in for it while it changes
        # (_reshape): the picture has the size it had.
        widget = [(self.root.winfo_rootx(), self.root.winfo_rooty(),
                   self.root.winfo_width(), self.root.winfo_height())]
        still = getattr(self.root, '_still', None)
        if still is not None and still.hwnd:
            widget.append(still.rect)
        for dlg in self._open_dialogs:
            try:
                if not dlg.winfo_exists():
                    continue
                alive.append(dlg)
                if not dlg.winfo_ismapped():
                    continue
                if not raising:
                    # The window, and the picture standing in for it: a page
                    # built out of sight in place of another is not yet where
                    # its picture is, and the widget went over the picture for
                    # a tick (review of 2026-09-27).
                    rects = [(dlg.winfo_rootx(), dlg.winfo_rooty(),
                              dlg.winfo_width(), dlg.winfo_height())]
                    for still in (getattr(dlg, '_stand_in', None),
                                  getattr(dlg, '_still', None)):
                        if still is not None and still.hwnd:
                            rects.append(still.rect)
                    raising = any(dx < wx + ww and wx < dx + dw_ and dy < wy + wh
                                  and wy < dy + dh_ for dx, dy, dw_, dh_ in rects
                                  for wx, wy, ww, wh in widget)
                if raising:
                    self._raise_window(dlg)
            except tk.TclError:
                continue
        self._open_dialogs = alive
        if not raising:
            return
        tips = set()
        for tip in self._shown_tips:
            try:
                if tip.winfo_exists():
                    tips.add(tip)
            except tk.TclError:
                continue
        self._shown_tips = tips
        for win in [*tips, self._update_banner, self._flyout_win]:
            try:
                if win is not None and win.winfo_exists() and win.winfo_ismapped():
                    self._raise_window(win)
            except tk.TclError:
                continue

    def _signal_quit(self, signum, frame):
        wlog(f'SIGNAL received {signum} -> saving and exiting')
        self._save_geometry()
        sys.exit(0)

    def _quit_hide(self):
        """Out of sight while the quit waits for a renewal: the widget, every
        window of its, and the timers that would fetch, notify and save
        meanwhile. Only the widget was hidden, and a Switch or a Verify could
        still be pressed on a dialog left open (review of 2026-09-30, second
        iteration)."""
        try:
            self._close_menu()
            self._save_geometry()
            self._quit_geometry_saved = True
        except tk.TclError:
            pass
        for job in ('_job', '_countdown_job', '_topmost_job', '_pulse_job',
                    '_sync_dots_job', '_open_watch_job'):
            jid = getattr(self, job, None)
            if jid:
                try:
                    self.root.after_cancel(jid)
                except (tk.TclError, ValueError):
                    pass
                setattr(self, job, None)
        for win in list(self._dialogs.values()):
            try:
                win.destroy()
            except (tk.TclError, AttributeError):
                pass
        # Not in _dialogs, and its Update led to the installer (review of
        # 2026-09-30, third iteration).
        self._dismiss_update_banner()
        self._hide_tooltips()
        try:
            self.root.withdraw()
        except tk.TclError:
            pass

    def _quit(self):
        # 🔴 A renewal between its request and the write of its answer holds
        # the only copy of a login: the server retires the old token as it
        # answers. Quitting then (the menu, an update, a restart) lost it. So
        # the quit first closes the gate, and nothing new starts (a check
        # queued behind another, a switch, a Verify pressed now); then it
        # waits, out of sight, while anything holds the renewal lock. Checked
        # once and capped at 30 s, a renewal starting behind the check, or one
        # slower than the cap, was still lost (review of 2026-09-30, both
        # iterations).
        cc_accounts.close_renewals()
        if cc_accounts.renewal_in_flight():
            now = time.monotonic()
            if getattr(self, '_quit_waiting', None) is None:
                self._quit_waiting = now
                wlog('QUIT   waiting for a renewal to be kept')
                self._quit_hide()
            if now - self._quit_waiting < QUIT_RENEWAL_WAIT_S:
                if getattr(self, '_quit_poll', None) is None:
                    def again():
                        self._quit_poll = None
                        self._quit()
                    self._quit_poll = self.root.after(100, again)
                return
            wlog('QUIT   a renewal is still at work: quitting anyway')
        if getattr(self, '_install_waiting', None) is not None:
            # Quit while an update waited for the lock: its installer never
            # started, and the mark would have held every script off for
            # nothing (review of 2026-09-30, fifth iteration).
            cc_accounts.clear_install_mark()
        wlog('QUIT   _quit() called')
        self._close_menu()
        if not getattr(self, '_quit_geometry_saved', False):
            self._save_geometry()
        if self._job:
            self.root.after_cancel(self._job)
        if self._countdown_job:
            self.root.after_cancel(self._countdown_job)
        if self._topmost_job:
            self.root.after_cancel(self._topmost_job)
        if self._pulse_job:
            self.root.after_cancel(self._pulse_job)
        # Clear any progress overlay before tearing the COM wrapper down.
        try:
            tp = getattr(self, '_taskbar', None)
            hwnd = getattr(self, '_hwnd', None)
            if tp and hwnd:
                tp.set_state(hwnd, TaskbarProgress.NOPROGRESS)
            if tp:
                tp.close()
        except Exception:
            pass
        self.root.destroy()


# ═══════════════════════════════════════════════════════
# Main
# ═══════════════════════════════════════════════════════

def _single_instance():
    """Ensure only one widget instance runs. Returns mutex handle or exits.

    Reads the last error via a use_last_error DLL binding so the
    ERROR_ALREADY_EXISTS check cannot be defeated by an intervening ctypes
    call resetting the thread's last error (which would let a second instance
    launch). The named mutex is released by the OS on process exit, so a crash
    can never leave a stale lock that wedges the next launch."""
    try:
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        mutex = kernel32.CreateMutexW(None, True, 'ClaudeUsageWidget_SingleInstance')
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            # Another instance is running - bring it to front and exit
            hwnd = ctypes.windll.user32.FindWindowW(None, 'Claude Usage')
            if hwnd:
                ctypes.windll.user32.SetForegroundWindow(hwnd)
            sys.exit(0)
        return mutex
    except Exception:
        return None


if __name__ == '__main__':
    # The saved Claude Code logins from the command line: the scripts that
    # switch accounts carry out every change through here, on these rules and
    # no others (2026-09-26). Before the single instance is claimed, because
    # the widget is normally running when a script asks, and with no window:
    # it answers and exits.
    if len(sys.argv) > 1 and sys.argv[1] == '--cc':
        # Whatever fails here, the answer is 1, "unknown": the scripts then
        # look at the credentials file themselves. Never 3, which says that
        # nothing was written, and on which claude-switch-to.ps1 drops its
        # way back without looking.
        try:
            import cc_cli
            _code = cc_cli.main(sys.argv[2:], sys.modules[__name__])
        except Exception:
            import traceback
            wlog('CLI    failed: ' + _redact(traceback.format_exc()))
            _code = 1
        sys.exit(_code)
    # The Antigravity CLI connector checked from the command line, step by
    # step: `--agy doctor`, with `--out FILE` for the packaged widget, which
    # has no console to print to. The report names buckets and windows, and
    # no whole address (agy_accounts.doctor).
    if len(sys.argv) > 1 and sys.argv[1] == '--agy':
        try:
            _args = sys.argv[2:]
            if _args[:1] != ['doctor']:
                _lines, _code = ['usage: --agy doctor [--out FILE]'], 2
            else:
                _steps = agy_accounts.doctor(agy_run, scratch=DATA_DIR)
                _lines = [f'{_state:<5} {_step:<13} {_redact(str(_detail))}'
                          for _step, _state, _detail in _steps]
                _code = 1 if any(_s[1] == 'fail' for _s in _steps) else 0
            _text = '\n'.join(_lines) + '\n'
            if '--out' in _args and _args.index('--out') + 1 < len(_args):
                with open(_args[_args.index('--out') + 1], 'w', encoding='utf-8') as _f:
                    _f.write(_text)
            elif sys.stdout is not None:
                sys.stdout.write(_text)
        except Exception:
            import traceback
            wlog('CLI    failed: ' + _redact(traceback.format_exc()))
            _code = 1
        sys.exit(_code)
    _mutex = None if os.environ.get('CLAUDE_USAGE_DEV') == '1' else _single_instance()
    # Started again: the mark of an update (mark_install) goes once that
    # update is over or never happened, not while its installer still runs
    # (a widget started again under a waiting elevation prompt).
    if _mutex is not None:
        cc_accounts.clear_lapsed_install_mark()

    # Catch unhandled exceptions globally (including tkinter callbacks)
    def _excepthook(exc_type, exc_value, exc_tb):
        import traceback
        tb = ''.join(traceback.format_exception(exc_type, exc_value, exc_tb))
        wlog(f'UNHANDLED  {tb}')
        write_crash('UNHANDLED', tb)
    sys.excepthook = _excepthook

    wlog('INIT   process started')
    # The Antigravity CLI's run logs carry the account's address: any a run
    # stopped half way left behind go now (agy_accounts.sweep_logs).
    try:
        agy_accounts.sweep_logs(DATA_DIR)
    except Exception:
        pass
    try:
        Widget()
    except Exception:
        import traceback
        tb = traceback.format_exc()
        wlog(f'CRASH  {tb}')
        write_crash('CRASH', tb)
        # Startup failed before any window appeared. Without this the process
        # would just vanish with no feedback; show a native message box so the
        # user knows it crashed and where the log is.
        try:
            ctypes.windll.user32.MessageBoxW(
                None,
                'Claude Usage failed to start.\n\n'
                f'Details were written to:\n{CRASH_LOG_FILE}',
                'Claude Usage', 0x10)  # MB_ICONERROR
        except Exception:
            pass
