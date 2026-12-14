# Claude Usage Widget for Windows

> **Track your Claude.ai usage limits in real time from a tiny widget that sits in an empty spot of your Windows 11 taskbar.** Free, source available, no telemetry.

[![License: MIT + Commons Clause](https://img.shields.io/badge/License-MIT%20%2B%20Commons%20Clause-yellow.svg)](LICENSE)
[![Windows](https://img.shields.io/badge/Windows-10%2F11-blue.svg)](https://github.com/niccolo-sabato/claude-usage-widget/releases/latest)
[![Latest release](https://img.shields.io/github/v/release/niccolo-sabato/claude-usage-widget)](https://github.com/niccolo-sabato/claude-usage-widget/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/niccolo-sabato/claude-usage-widget/total.svg)](https://github.com/niccolo-sabato/claude-usage-widget/releases)

![The widget on the Windows 11 taskbar showing a single session bar](docs/images/taskbar-single.png)

![The widget on the Windows 11 taskbar showing the session and weekly bars](docs/images/taskbar-double.png)

![The widget on the Windows 11 taskbar in the ring layout, with two accounts](docs/images/taskbar-rings.png)

*A thin bar that drops into a free spot of your taskbar and shows your Claude usage at a glance, without stealing a single pixel from the windows you actually work in. Show one bar for the smallest footprint, two or three side by side, or every limit as a small ring.*

A lightweight desktop tool that shows your **Claude.ai session limit, weekly limit and Sonnet limit** as live progress bars so you never get cut off mid-conversation. It is **designed to sit on a free spot of the Windows 11 taskbar** in its compact **essential mode**: low profile, never overflows the screen, never blocks your work. The position you choose is remembered across restarts, so once you place it you never have to touch it again.

## Features at a glance

- **Lives on the taskbar** in a compact essential mode, or as a full window when you want the detail
- **Three live usage bars:** session (5h), weekly (7d) and the per-model weekly limit, each with a reset countdown
- **Pick the bars you want:** show one, two or three at once, side by side or stacked; the same choice applies to both modes
- **Multiple accounts:** save several Claude logins, switch instantly, each with its own name and colour
- **Switch Claude Code between your accounts** from the widget, with each saved login renewed and checked before it goes live
- **Bar colours your way:** a fixed colour per bar (with an in-app picker), or a dynamic palette that tracks the usage level
- **Refresh countdown** shown as a green dot that breathes for the last 3 seconds before each reading, or as a numeric value, your choice
- **Threshold toast notifications** when session usage crosses 25 / 50 / 75 / 90 / 95 / 100 %
- **Start with Windows:** one toggle in the menu (General) to launch the widget at sign-in
- **Win11 taskbar progress overlay** under the app icon, colour-coded by usage
- **Always on top, never steals focus,** position remembered across restarts and updates
- **One-click setup** with the companion browser extension, or a manual fallback
- **Auto-update** from GitHub, **four languages** (EN / IT / JA / PT-BR), **no telemetry**

## Why this widget

If you use **Claude.ai** for hours every day (developers on Claude Code, writers, researchers, students), you have probably hit the dreaded *"You've reached your usage limit"* message at the worst possible moment. Anthropic does not surface your usage anywhere while you work: you have to dig into a settings page.

This widget keeps that information one glance away:

- **Session bar (5 hours):** how much of the rolling 5-hour window you have burned
- **Weekly bar (7 days):** how much of your weekly quota you have used across all models
- **Per-model bar (7 days):** the weekly limit for the model Claude.ai scopes it to; the bar is labelled with that model's name
- **Reset countdown:** exactly when each bar refreshes (`reset 22:10 (52min)`)

Each bar has its own fixed colour so you can tell them apart at a glance, and you can change any of them from a built-in colour picker. Prefer a colour that tracks urgency instead? Switch on the **dynamic** palette and every bar is coloured by its usage level: blue when low, amber in the middle, red when high.

## Built to live on the Windows 11 taskbar

This is the feature that sets the widget apart. In **essential mode** it collapses to a single thin bar that fits right into the empty stretch of the taskbar, next to the clock or your pinned icons. You see your usage all the time, and it never gets in the way.

- **Sized for an empty spot of the taskbar.** Switch to essential mode (right-click the bar, or double-click the orange corner dot) and the widget shrinks to a low-profile strip that sits above the taskbar without spilling onto the desktop. Drag the orange dot to make it as narrow as the gap you have: a single bar goes down to 150 px, three side by side to 315 px, depending on what you keep on screen.
- **Stays out of the way of every other window.** The widget is a floating tool, hidden by default from the taskbar button list and from Win+Tab, so it never steals focus and never appears in the alt-tab rotation. It uses Win32 `WS_EX_NOACTIVATE`, so clicking the widget never moves your foreground window.
- **Always on top, even over the taskbar.** Topmost is re-asserted continuously, plus on focus and visibility events, so it never slips behind another app or the taskbar's own panel.
- **Position is always saved.** Drag it once to wherever you want it (above the taskbar, on a second monitor, in a corner) and it stays there across restarts, refreshes and updates. Auto-saved on every successful refresh as a backstop against force-kills.
- **Survives monitor changes.** If you unplug a monitor, dock, or rearrange your displays, the widget stays on screen instead of vanishing, and returns to its spot when the original monitor comes back.
- **Smooth expand / collapse.** The optional extra bars grow **upward**, never down, so the widget's bottom edge stays anchored exactly where you placed it.

## A compact display, set up your way

Essential mode is flexible. Show just the session bar for the smallest footprint, or put two or three bars **side by side on a single row** so you can watch session, weekly and Sonnet usage at the same time without ever expanding the widget.

![Essential mode with the session and weekly bars side by side](docs/images/essential-multibar.png)

- **Pick the bars you want.** **What to show** in the menu lets you choose which bars appear (any of session, weekly and the per-model bar; at least one is always shown). Bar widths adapt automatically and the window widens only as much as needed, growing to the left so the menu button stays put.
- **Hamburger menu** on the multi-bar row: a small button opens the settings menu and keeps the reset labels clear of the bottom-right controls.
- **The corner dots say what they do.** Hover the orange one and it tells you that dragging resizes the widget and a double-click switches mode; hover the white one and it says whether the click will open the full view or close it again.
- **Reset labels that shrink with the widget.** A bar reads `reset Sat 11:00 (2d 5h)` when there is room, drops the word to `Sat 11:00 (2d 5h)` as you drag the widget narrower, and shows `11:00 (2d 5h)` under each bar of the side-by-side strip, so you always know when each one refreshes even in the tightest layout.
- **Or decide what that line carries.** **Appearance > Under the bars** switches the reset time and the time left independently. Keep both, keep the one you actually read, or turn both off and let the strip come down to what the bars themselves need. Nothing is lost either way: hovering a bar shows the reset in full, along with the account the numbers belong to.
- **Refresh countdown, your way.** A green dot breathes for the last 3 seconds before each reading (default): on the bars of the account on show, on the other accounts' bars at their own time, and beside the top right of each ring. The rings and the other accounts' bars keep it through the reading, one breath at least, so a refresh you ask for is seen; the bars on show say ••• while theirs runs. An account not read yet shows its rings empty, or **Syncing…** under the bars, until its first reading comes. Switch **Countdown** to **Numeric** for the time left as a number. A **Sync time** toggle shows or hides the timestamp of the last update.

## How narrow it goes

Every part of the strip is either optional or measured against what it actually
draws, so the width you end up with is the width of what you chose to see.

| On screen | Minimum width |
|---|---|
| One bar, time left only | 150 px |
| Two bars, time left only | 242 px |
| Three bars, time left only | 315 px |

![One bar at its minimum width](docs/images/essential-time-left.png)

![Two bars at their minimum width](docs/images/essential-time-left-2bars.png)

![Three bars at their minimum width](docs/images/essential-time-left-3bars.png)

Those are with **Sync time in bar** off and **Under the bars** left with the time
until reset alone. The defaults show more and need more: 193 px for a single bar
and 418 px for three.

Up to 2.8.51 much of that width was reserved whether or not anything used it.
The reset label was always drawn in full, so the widest form set the minimum; the
word a failed refresh writes was reserved inside every bar even while nothing had
failed; and each bar was given a fixed amount of room rather than what its own
contents measure. All three are gone, which is what makes the numbers above
reachable without anything being clipped.

## A full view when you want the detail

Want a proper window? Double-click the orange corner dot (or pick **Normal mode** from the menu) and the widget becomes a standard window with a title bar, section labels and reset times. It stacks the same bars you selected, so your choice carries across both modes.

![Standard mode with the usage bars stacked](docs/images/normal-expanded.png)

Switch back to essential mode the same way. Whichever mode you choose is remembered, and the window always grows upward so it never jumps away from its taskbar spot.

## Download

[**Download latest release**](https://github.com/niccolo-sabato/claude-usage-widget/releases/latest) - one-click installer (~15 MB)

| | |
|---|---|
| **Platform** | Windows 10 (1809+) and Windows 11, x64 |
| **Install size** | ~50 MB on disk |
| **Auto-update** | Yes, in-app via GitHub Releases |
| **Telemetry** | None |
| **Source** | All public ([widget.pyw](src/widget.pyw)) |

## Setup in under a minute

1. **Install** `ClaudeUsage-Setup.exe` and launch the widget.
2. **Install the [Claude Session Key](https://chromewebstore.google.com/detail/claude-session-key/ppofmhjkjfinjpidlidepeonimpjmadj) extension** (Chrome / Edge / Brave / any Chromium browser).
3. Open Claude.ai and click the extension icon, then **Copy to Clipboard**. On Chrome it opens in the side panel, so it stays put while you paste.
4. Paste the key into the widget's setup dialog. Done.

The widget connects to Claude.ai using the same browser session you are already logged into. No API key, no password, no OAuth.

> **Don't want to install the extension?** The setup guide built into the widget shows how to grab the session key manually from your browser settings or DevTools. Two extra clicks.

## Features

### Live monitoring
- Three usage bars with reset times and a live countdown to the next refresh
- Auto refresh every 3 minutes by default, with two intervals: one for accounts read with a session key, from 10 seconds to 1 hour, and one for accounts read through the Claude Code login, from 2 minutes to 1 hour (Anthropic's server gives that login a reading about once every 2 minutes, shared with Claude Code itself)
- Instant refresh when a reset time is reached, no waiting for the next tick
- **The reset time keeps counting** between refreshes, and a bar glides to a new reading instead of jumping (when Windows animations are on)
- **Threshold notifications**: native Windows toast when session usage crosses 25 / 50 / 75 / 90 / 95 / 100 %, so you know you are approaching the limit even when focused on another window. Toggle on/off from the menu.
- **Optional Win11 taskbar progress overlay** under the app icon: fill width tracks session usage, colour escalates from accent (0-74 %) to yellow (75-89 %) to red (90 % +). The same overlay Edge or Explorer paint during a download.

### Display
- **Essential mode** for the taskbar: compact, no title bar, one or several bars side by side, all controls condensed at the bottom right
- **Standard mode** for desktop placement: full title bar, the selected bars stacked with labels and section dividers
- **What to show**: choose which bars appear, and with several accounts which accounts; the same choice drives both modes
- **Bar colours**: a fixed colour per bar chosen from an in-app picker (four presets plus a full colour wheel), or a dynamic palette that colours every bar by its usage level
- **Dark or light theme**: the light one is a full palette, not an inverted dark one. Tk builds a widget with the colour it is given, so choosing a theme restarts the widget
- **Weekly split**: the 7-day bar can be divided into 3 to 7 equal parts, for instance one for each day you work, so you can see how many days' worth of the week you have used. Off by default, under Appearance > Weekly split

- **Countdown as a green dot** that breathes for the last 3 seconds before each reading (default), or as a numeric value, your choice
- **Sync time** display toggle for the last-update timestamp
- Native Windows 11 design language: DWM rounded corners, translucent background, anti-aliased pill buttons rendered with a 4x supersample
- DPI-aware: tested at 100 %, 125 %, 150 %, 175 % and 200 % scaling; dialogs auto-size so nothing is clipped on high-DPI displays, and an account page taller than the screen scrolls, with its buttons always in view

![The widget in the light theme](docs/images/normal-light.png)

### Accounts
- **Save multiple Claude logins** and switch between them instantly; the widget refreshes to the selected account right away
- Each row shows the **name, email, plan and how that account is read**, next to an avatar of your own: its initials, a short text of up to three characters, or one of thirty monochrome icons, over a background and a symbol colour you pick
- The accounts window also says **which account Claude Code is signed in as on that machine**, which is not necessarily the account the widget is showing
- **One page per account**: open it with Manage to see the plan, the subscription status, the organisation and the extra-usage state, rename it, pick its colour, and manage both credentials in one place
- **Limit resets**: when Anthropic grants an account usage-limit resets, its page shows them by kind (5-hour, weekly, Fable, full), each with what it refills on that account, how many are left and until when, and its own button and confirmation, so you choose which one to use. A Fable reset also gives back to the weekly limit what Fable used. When a limit a reset refills is still far from full, the page suggests keeping it for later. Resets can only be redeemed from claude.ai, so this needs the account's session key
- Adding an account that is **already in the list** updates it instead of creating a duplicate: the organisation decides, with the email as a fallback, so the same account is recognised however it was added
- A login that belongs to **more than one organization**, such as a personal and a team one, can be added once for each: the widget asks which organization to track and marks the ones already in the list

![The accounts window](docs/images/accounts.png)

The account page, behind **Manage**, and the avatar picker behind the circle:

![The account page](docs/images/account-page.png)
![Choosing an account avatar](docs/images/account-avatar.png)


### Signing in with Claude Code

- The widget can read your usage through the **OAuth token Claude Code already keeps on your machine**, instead of a pasted session key. Nothing to copy, and it renews itself every time the CLI runs
- Works with **Claude Code from the terminal and from the VS Code extension**, which share the same login. It does **not** work with the Claude Desktop app, which keeps its credentials elsewhere
- An account can hold **both credentials at once**. The session key comes first: claude.ai sets no limit on how often it is read, while Anthropic's server rations the usage the Claude Code login reads (shared with Claude Code itself), so that way gives at most one reading every 2 minutes. If the key expires, the widget reads through the login and says so on the account's page until you renew it. You can also pin an account to one of the two
- The token is tied to whoever signed in last. The widget checks that it belongs to the account it is about to display, so switching Claude Code accounts never shows one account's numbers under another account's name
- Tokens last hours, not weeks. When one expires and there is no key to fall back on, the widget says to run `claude` once
- **Switch Claude Code between accounts** from the account list or an account's page. The widget keeps a saved login for each account and puts it back when you switch; the switch applies at once, in every Claude Code session already open
- Before a saved login goes live, the widget renews it with the request Claude Code itself uses, so a login the server no longer accepts is refused with the reason instead of being written, and Claude Code is not left signed out. Each account row shows the state of its saved login, and **Verify** checks it on demand: a saved login is renewed and kept, the login in use is only asked about, never renewed
- Saved logins live in `%USERPROFILE%\.claude-accounts\`, readable only by your Windows user. Before it writes Claude Code's credentials file (on a switch, or to add the organization a fresh sign-in leaves out) the widget keeps a copy of it, and it never saves a login under an account's name without first making sure the login belongs to that account
- **From a script**, on the same rules: `"Claude Usage.exe" --cc list | save NAME | switch NAME [--force] | verify NAME | resolve NAME | sync | doctor`. `NAME` is a saved login or the name of an account in the widget; `--quiet` answers in one line (doctor always answers in full), `--out FILE` writes the answer to a file (the widget has no console). Exit codes: 0 done, 2 refused with nothing written, 3 stopped before switching the login, 4 written but not read back as expected, 1 an unexpected error, possibly after a write: check the credentials file (`doctor` says whose the login in use is). `verify` answers 0 when the login works, 2 when the server refused it, 3 when nothing could be learned

### Every account at once

- With more than one account in the list, the widget shows them all: the account on the bars as always, and each of the others in a block under them, with its name and the same bars as above (those chosen in **What to show**), drawn the same size, with the reset under each
- The title bar then names the account on the bars (*Work · Claude*), and a click on a block's name puts that account on the bars instead
- The accounts that are not on the bars are read in a round of their own, each at the interval of the way it is read (the refresh interval window lists them), and only while they are on the widget. **Refresh** reads at once those read with a session key; a login keeps its own gap. One that cannot be read says why in its own block, and the others are not affected
- The blocks show in standard mode and in the expanded essential view, which shows every account in the list, those taken off **Accounts to show** too, for a look: a click anywhere outside the widget folds it back into the strip, and the name of an account taken off is not a switch there. In the collapsed essential strip the other accounts follow the bars on show, each after a thin rule, with the bars chosen for it: hovering one says whose it is, which limit and the reset in full, and a click on it puts that account on the bars
- The menu page **What to show** then lists, under **Bars to show**, every account on the widget with its limits, by the names they go by, and each account has its own choice: one may show its session alone while another shows all three. The blocks under the bars and the rings follow it; an account that has made no choice of its own keeps the widget's
- **What to show → Accounts to show** chooses which of them are on the widget. An account taken off is neither drawn nor read; the last one on show stays, and the account on the bars, taken off, hands them to the next one that is shown. An account taken off and put on the bars from the accounts window is drawn while it is there, and goes again when another account takes the bars
- The arrows beside each account in **Accounts to show** set the order the widget draws them in: left to right in the strips, top to bottom in the other views, and the same order in the menu and the accounts window. **Active account always first** (on by default) keeps the account on the bars first and the others in that order; switched off, every account stays at its place

### A second Claude Code login, in another folder

Some people keep two Claude Code logins on one computer, the second in a folder of its own: a command such as `claude-work` that sets `CLAUDE_CONFIG_DIR` to `~/.claude-work`. The widget reads such a login where it is.

- **Accounts → Add account** offers the folders `~/.claude-…` that hold a login (*Claude Code login in another folder*), up to three, in alphabetical order. A click adds it as an account, named after the folder. Nothing is pasted and nothing is asked of the server to add it
- The account is the folder: whoever Claude Code is signed in as there is whose usage it shows. Two seats of one team share an organization and have limits of their own, so the organization does not tell them apart; the folder does
- It is read at the Claude Code login's interval, like the main login. The login is **read, never renewed or changed**. Renewing it from outside would rotate it under the Claude Code that uses the folder and sign that one out. So it can be read for some hours after Claude Code last ran with that folder; after that the account says *the login has expired, run Claude Code with that folder once*, and reads again as soon as you do
- If the folder is signed in as the same account as the main login, the widget says so before adding it: it would show the same usage twice

### Ring layout

- **Menu → Ring layout** swaps the bars for rings: one row per account, one ring per limit, drawn around the mark of the service (Claude, or the family of models of an Antigravity group), with the percentage under it and then the window and the time of the reset (`5h · 14:04`). **Bar layout** brings the bars back
- The rings take the colours chosen for the bars, or the usage palette when the bars use it
- There is no title bar in this layout: a slim line at the top keeps the time the numbers were read (with the countdown, when it is shown), refresh and the menu, and the widget is dragged from anywhere on it
- Each row is under the name of its account: the one on show on the top line, the others above their rings, where a click puts that account on show
- Hovering a ring says at once whose account it is, which limit, and the reset in full. Another account that cannot be read says why in its row; the account on show says it in the panel under the rings, with the button that deals with it
- **Essential mode** (the menu, or a click on the orange corner dot) folds the ring layout to one line for the taskbar: every account side by side, a small ring per limit with its percentage beside it, a rule between accounts, then the menu, with the refresh button over the orange dot. About 36 px high at 100 % scaling, as wide as its line and no wider. Whose ring it is, which limit and when it resets are on hover; an account that cannot be read is named in red, says why on hover, and a click on its name leads to the error or puts that account on show
- The white corner dot opens the strip to every account's rows, with every limit, and folds it back; so does a click anywhere outside the widget. Opened, it shows every account in the list, those taken off **Accounts to show** too (their names are not a switch there), in smaller rings, with the time left under each reset. The ring layout is as wide as its rings, so the orange dot does not resize it there: a click switches between the strip and the rows
- The mode goes along when the layout changes: a strip of bars becomes the strip of rings, and back

### Antigravity CLI accounts

- An account can belong to a second service: **Google's Antigravity CLI** (`agy`). **Accounts → Add account → Antigravity CLI login** shows the quota of the account that CLI is signed in as on the computer; there is nothing to paste
- The widget **asks the CLI itself**: it runs `agy usage --json`, the command Google gives for this, at most once every five minutes (and again when you press Refresh), and draws what it answers. The widget holds no Google credential and sends nothing to Google on its own
- The first bar takes the tightest window the account has (the **5-hour** one when the plan has it, otherwise the **weekly** one), the second the next, and the third the most used of the other limits, such as *Claude and GPT models (5h)*. Each bar is labelled with what it really shows, by group of models when the account counts more than one, and the title bar carries the account's name instead of *Claude Usage*
- The quota belongs to whoever signed in to `agy` last. The widget reads that address, and only the address, from the CLI's entry in the Windows Credential Manager (`gemini:antigravity`, never written) or, when the entry holds none, as recent versions of the CLI do, from the log of the run, which it deletes right after. When it is another Google account than the one in the list, or neither names an account, it says so instead of drawing those numbers under this account's name
- Needs the Antigravity CLI installed where its installer puts it (`%LOCALAPPDATA%\agy\bin\agy.exe`) and signed in, in a version that has `agy usage` (checked with 1.5.9)
- `"Claude Usage.exe" --agy doctor [--out FILE]` checks the connector step by step (CLI, login, usage, bars) and prints no whole address. From source, `python scripts/test-agy-live.py --raw` also shows the CLI's answer

### Authentication and setup
- Companion **[Claude Session Key](https://chromewebstore.google.com/detail/claude-session-key/ppofmhjkjfinjpidlidepeonimpjmadj) extension** copies your session key with one click; it opens in **Chrome's side panel**, and as a popup on Brave and on any browser without one
- Built-in setup guide with manual fallback (browser settings or DevTools) if you would rather not install the extension
- **Multiple accounts**: save more than one Claude login and switch between them in a click; each keeps its own credentials, name, email and plan
- **Two ways in**: a session key from the browser, or the Claude Code login already on the machine. Adding an account starts by choosing between them
- **Multi-organization support**: if a login belongs to more than one Claude org (personal + team), the widget asks which one to track, with the one Claude.ai used last preselected. Renewing an account's key keeps its organization

### Localization
- Four languages: **English, Italian (Italiano), Japanese (日本語), Brazilian Portuguese (Português do Brasil)**
- The installer auto-selects the language matching your Windows system language

### Updates and maintenance
- Auto-update from GitHub releases with a single click: the new installer is downloaded, run silently, and the widget relaunches itself
- Single-instance enforcement: launching the executable twice just brings the running widget to the front
- Crash-resilient: structured logs in `%LOCALAPPDATA%\Claude Usage\widget.log`, separate `crash.log` capped at 256 KB, geometry auto-saved every refresh

### Privacy
- For a Claude account, your data goes **only** to Anthropic: `claude.ai/api/organizations/*/usage` with a session key, the exact endpoint Claude.ai itself uses (and `.../reset_rate_limits` when you use a limit reset), `api.anthropic.com` with a Claude Code token, and `platform.claude.com` to renew a saved login before a switch or on Verify. The only other request is the update check to GitHub, which carries no credential and nothing about you (`"update_check_enabled": false` turns it off)
- For an Antigravity account, if you add one, the widget sends nothing itself: it runs the Antigravity CLI installed on the computer (`agy usage --json`), and that CLI talks to Google as it does whenever you use it
- No analytics, no telemetry, no third-party services, no phoning home
- Session key stored locally in `%LOCALAPPDATA%\Claude Usage\config.json`; saved Claude Code logins in `%USERPROFILE%\.claude-accounts\`. The details are in [PRIVACY.md](PRIVACY.md)
- All the source is public: every line of code can be checked

## Controls

### Title bar (standard mode)
| Element | Action |
|---|---|
| Claude icon + "Claude Usage" | Drag to move |
| Current time | System clock (HH:MM) |
| ↻ | Force immediate refresh |
| ≡ | Settings menu |
| ✕ | Quit (saves geometry) |

### Corner dots and hamburger
| Control | Gesture | Action |
|---|---|---|
| White dot (left, essential mode) | Click | Expand the compact row into the full stacked view (in the ring layout: every account's rows); a click outside the widget folds it back |
| Orange dot (right) | Drag horizontal | Resize widget width (bar layout) |
| Orange dot (right) | Double-click | Toggle essential / standard mode (in the ring layout a single click does it) |
| ☰ (essential mode) | Click | Open the settings menu |
| Either dot | Hover | A tooltip says what the gesture does |
| A bar, or the line under it | Hover | At once: the reset in full, and which account the numbers are for |
| Another account's bar in the strip | Click | Put that account on the bars |

### Settings menu

Open it with **≡**, the **☰** button, or by right-clicking the bar in essential mode. Quick actions sit at the top, then the categories, which open in a side panel.

![The settings menu](docs/images/menu.png)

- **Refresh**, the **Normal / Essential** mode toggle and the **Ring / Bar layout** toggle (top level)
- **Accounts**: opens the accounts window directly (add, switch, rename, remove, update each session key), with a link to the Claude.ai usage page
- **What to show**: which bars appear (each with a colour swatch); with several accounts, which accounts are on the widget and which bars each one shows
- **Appearance**: fixed or dynamic bar colours, the weekly split, the sync-time timestamp on/off, what the line **under the bars** carries (the reset time, the time left, both or neither), the countdown as a pulsing dot or a numeric value, and the dark or light theme, which restarts the widget to apply it. Hover any option for a short explanation.
- **Refresh & alerts**: the two refresh intervals (session key: 10 to 3600 s; Claude Code login: 120 to 3600 s; the window shows how often each account is really updated), threshold notifications, and the connection self-test
- **General**: language (EN / IT / JA / PT-BR), start with Windows, the taskbar icon and its Win11 progress overlay, check for updates, open `config.json`, open the GitHub repo
- **Quit** (top level)

## Configuration

The widget manages its own config at `%LOCALAPPDATA%\Claude Usage\config.json`. Most users never need to edit it. Notable options:

```jsonc
{
  "accounts": [ /* one entry per account: name, credentials, colour and
                   avatar, managed from the Accounts window */ ],
  "active_account": "…",                 // id of the selected account
  "language": "en",                      // "en" | "it" | "ja" | "pt-BR"
  "theme": "dark",                       // "dark" | "light", applied at start-up
  "refresh_ms": 180000,                  // auto-refresh cadence, accounts read with a session key
  "refresh_login_ms": 180000,            // the same, accounts read through the Claude Code login (min 120000)
  "countdown_display": "dot",            // "dot" (green dot, last 3 s) | "full" (numeric)
  "show_sync_time": true,                // show the last-update timestamp
  "show_reset_time": true,               // the reset clock on the line under the bars
  "show_reset_left": true,               // the time left on that same line
  "essential_bars": ["session"],         // bars to show, in both modes
  "bar_dynamic": false,                  // colour bars by usage level instead of per bar
  "bar_colors": {},                      // per-bar colour overrides from the picker
  "weekly_split": 0,                     // 3-7: the weekly bar in that many equal parts; 0 off
  "update_check_enabled": true,          // false: never ask GitHub for updates
  "always_check_updates": false,         // skip the 24h update-check throttle
  "debug_tk_scaling": null               // simulate higher DPI for layout testing
}
```

## Build from source

Requirements: Python 3.11+, [PyInstaller](https://pyinstaller.org/), [Inno Setup 6+](https://jrsoftware.org/isdl.php), [Pillow](https://python-pillow.org/). Curl ships with Windows 10/11.

```powershell
.\scripts\build.ps1
```

Output: `releases/ClaudeUsage-Setup.exe`. The script handles PyInstaller, copies the guide, runs Inno Setup, and zips the Chrome extension.

The widget is a single-file Python source (`src/widget.pyw`) using tkinter for the UI, Pillow for the anti-aliased dot and pill rendering, plus Win32 ctypes calls for taskbar integration (`ITaskbarList3` for the progress overlay, `DwmSetWindowAttribute` for rounded corners, `Shell_NotifyIcon` for toast notifications).

## Known behaviors

- **Windows 10:** square corners (DWM rounded corners require Windows 11)
- **Session expiry:** Claude.ai session keys typically last about 30 days or until you log out. The widget shows a clear notice when this happens; update the key from **≡ > Accounts**
- **TLS via curl:** the widget calls the `curl` found on `PATH` instead of Python's `urllib`, because Cloudflare in front of claude.ai fingerprints the TLS handshake (JA3) and blocks Python's OpenSSL stack. Windows ships a schannel build, which uses the Windows certificate store; the connection self-test says so when a different one comes first

## Troubleshooting

### The widget cannot reach claude.ai

Open **≡ > Refresh & alerts > Connection self-test**. It follows the path a request actually takes: curl and its TLS backend, name resolution, the TLS handshake with and without the certificate revocation check, any proxy in the way, curl's own configuration file, and finally the usage endpoint with your key. The first failing line is the cause. **Copy report** puts the result on the clipboard ready to paste into an issue; it contains no session key, organization id or email address.

| What the report shows | What it means |
|---|---|
| The handshake fails over a blocked revocation lookup, and succeeds without it | A VPN, firewall or security suite is blocking the certificate authority's revocation endpoint (OCSP/CRL). The certificate itself is valid, and the widget's own requests retry without that lookup whenever they hit it. If the first failure was something else, the self-test says so instead. |
| The handshake fails both ways, with `SEC_E_UNTRUSTED_ROOT` or `unable to get local issuer certificate` | Something is inspecting HTTPS traffic and re-signing it: a corporate proxy, or an antivirus with HTTPS scanning. Its root certificate has to be trusted by Windows. |
| A warning on `curl and TLS backend` | A curl that does not use the Windows certificate store comes first in `PATH` (MSYS2, conda, or a tool that ships its own). Those builds validate against their own CA bundle, so they can reject certificates the browser accepts. |
| The usage API reports the key was rejected | The session key expired. Renew it from **≡ > Accounts**. |

### Where the logs are

`%LOCALAPPDATA%\Claude Usage\` holds `widget.log` (rolling activity, including every self-test run) and `crash.log` if the widget ever fails to start. Neither contains your session key.

## Contributing

This is a personal project shared because it might be useful to others. Bugs, feature requests and pull requests are welcome via [GitHub Issues](https://github.com/niccolo-sabato/claude-usage-widget/issues).

If the widget saves you a frustrating mid-conversation cut-off, a star on the repo is the best thank-you.

## Disclaimer

This widget reads usage data from `claude.ai/api/organizations/{id}/usage`, the same internal endpoint Claude.ai uses to render the usage page in your browser. The endpoint may change without notice. The project is not affiliated with or endorsed by Anthropic.

## License

MIT License with the Commons Clause © 2026 Niccolò Sabato: free to use, change and share, at work too, but not to sell. See [LICENSE](LICENSE). Versions up to 2.12.0 were released under the MIT License alone.

---

**Keywords:** Claude usage widget Windows, Claude usage bar, Claude usage toolbar, Claude.ai usage tracker Windows, Claude limits monitor, Claude desktop widget, Claude session limit tracker, Claude weekly limit, always-on-top Claude widget, Windows 11 taskbar Claude tool, Claude Code usage monitor, Anthropic Claude usage bar Windows.
