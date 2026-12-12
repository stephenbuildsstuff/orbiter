# Orbiter

A retro-futurist SiriusXM receiver for the ClockworkPi uConsole. It plays your own subscription live, on a
glowing receiver panel you drive with the D-pad, with no browser involved.

![Orbiter tuned to channel 45: big seven-segment channel number, dot-matrix channel name, what's on air and a segment level meter](docs/images/playing.png)

Orbiter signs in with your SiriusXM account and lists every channel your subscription includes. It plays the one
you pick through mpv. It shows what's on air and sorts channels into bands (Pop, Rock, Sports Talk and so on). It
keeps your favorites and gets itself back on the air when the network drops. It was made for the uConsole's
1280x720 screen and keypad, and it runs on any Linux desktop with X11.

**Live listening only.** Orbiter has no record, download or export feature, and it never writes audio to disk.

## Screenshots

| Browsing while a channel plays | The band menu (Y) |
|---|---|
| ![Channel 47 selected while 45 keeps playing; its name and description show on the right](docs/images/browsing.png) | ![The Select Band menu over the dimmed receiver: All Channels, Favorites and the categories with channel counts](docs/images/bands.png) |
| **Sign-in: you type your own login** | **Signal lost: it reconnects by itself** |
| ![The sign-in panel with username and password fields over a starfield and a neon grid](docs/images/sign-in.png) | ![The receiver with a red NO SIG light and a retry countdown while it reconnects](docs/images/signal-lost.png) |

The screenshots come from the test stand-in (`tests/mock_sxmd.py`). Its channel list is sxm-client's sample data,
and the track names are made up.

## What you need

- A SiriusXM subscription that includes streaming (US or Canada).
- Kali Linux, or Debian testing or unstable, with Python 3.13 or newer, X11, and sound through PipeWire or
  PulseAudio. The uConsole's stock Kali image works.

## Install

```sh
git clone https://github.com/stephenbuildsstuff/orbiter
cd orbiter
sudo ./install.sh
```

The installer:

1. installs mpv and the Python packages it can get from apt (pygame, aiohttp, httpx, pydantic, tenacity), after
   apt shows you its plan;
2. copies Orbiter into `/opt/orbiter`;
3. downloads the SiriusXM client Orbiter talks through, [sxm-client](https://github.com/vandrare/sxm-client) by
   vandrare (MIT licence), at the exact commit Orbiter was tested with, and checks every file it uses against a
   hash. **This repository does not include that client;**
4. makes a Python environment in `/opt/orbiter/venv` that adds four small pure-Python packages
   (`requirements.txt`);
5. adds the `orbiter` command and a menu entry under Audio & Video.

To update, run `git pull` and then `sudo ./install.sh` again. To remove it, run `sudo ./install.sh --uninstall`.
`--yes` skips apt's question, and `--no-apt` leaves the packages to you. In Kali's Xfce menu you can right-click
Orbiter and choose **Add to Favorites**.

## Use

Open Orbiter, type your SiriusXM username (or email) and password, and press **A**. The channel list takes a few
seconds the first time.

| uConsole | Keyboard | What it does |
|---|---|---|
| D-pad up / down | arrows, Page Up / Down, Home / End | browse channels |
| A | Enter | tune in, or try again after the signal is lost |
| B | Esc | stop |
| D-pad left / right | arrows | volume |
| Y | Tab | band menu: all channels, favorites, each category, sign out, quit |
| | 0-9 | type a channel number; it tunes in after a moment |
| | S | add or remove a favorite (kept on this computer) |
| | Q | quit |
| | F11 | switch between full screen and a window |

`orbiter --windowed` starts it in a window. Settings are in `~/.config/orbiter/settings.json`:

- `region`: `US` or `CA`;
- `quality`: `64`, `128` or `256` kbit/s;
- `autoplay`: go back to the channel you were listening to when Orbiter starts (unless you had stopped it);
- `scanlines`: the CRT lines across the panel.

## Your login

- You type it into Orbiter's own screen. Once SiriusXM accepts it, it is saved in `~/.config/orbiter/login`,
  which only you can read (file mode 0600 in a 0700 folder). A rejected login is not saved.
- Orbiter hands it to its helper process through a pipe. It never goes on the command line or into the
  environment, where other programs could see it, and nothing logs it.
- The helper talks only to SiriusXM. It serves the stream to Orbiter on 127.0.0.1, never on the network.
- **Y → SIGN OUT** erases the saved login.

## How it works

Orbiter runs as three processes:

- **`app/orbiter.py`, the screen and the keypad.** It uses pygame, and everything is drawn in code: the
  seven-segment digits, a 5x7 dot-matrix name, the glow, the scanlines and the level meter. On a 16-bit screen
  like the uConsole's, it draws on a 32-bit canvas and sends the screen only the parts that changed.
- **`app/sxmd.py`, a private helper.** It runs sxm-client's local proxy, which handles the sign-in, the channel
  list, what's on air and the live HLS stream, all on 127.0.0.1.
- **mpv.** It plays the stream and reports the sound level that drives the meter.

The keypad's A, B and Y keys send key codes that SDL drops, so Orbiter also listens for them on its own X window
(python-xlib).

## Tests

`tests/README.md` explains how to run them. A stand-in for the helper serves the sample channel list and an
encrypted test tone. A script drives the real app on a virtual screen with the keypad's key codes, takes
screenshots, and checks that the password never reaches a log, the command line or the environment.

## Licence

Orbiter is GPL-3.0-or-later (see `LICENSE`). The SiriusXM client it downloads is MIT. `THIRD_PARTY.md` lists the
rest.

## Not affiliated

Orbiter is a personal project by stephenbuildsstuff. Sirius XM Radio Inc. did not make it and does not endorse or
support it, and SiriusXM is their trademark. Orbiter reaches SiriusXM through an unofficial client with your own
account. SiriusXM's terms may not allow unofficial players, so using it is your decision and at your own risk.
