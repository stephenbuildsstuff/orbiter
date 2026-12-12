# Tests

`tests/shots.sh` runs the real app on a virtual 1280x720 screen against `tests/mock_sxmd.py`, a stand-in for
`app/sxmd.py` that speaks the same protocol without SiriusXM. The stand-in serves sxm-client's sample channel list,
made-up track names and a live, AES-128-encrypted HLS test tone; its key is a made-up test value. The script
presses the uConsole keypad's real key codes with xdotool (A = XF86Open, B = Cancel, Y = SunProps), takes 16
screenshots into `shots/`, and then checks:

- a wrong password is rejected and not saved, and the right one is saved in a 0600 file in a 0700 folder;
- tuning, browsing, volume, the band menu, a favorite, stop, sign-out, a dropped link coming back by itself, and Q
  quitting with nothing left running;
- the password is not in any log or state file, and the helper got it on standard input only, never in its
  command line or environment.

## Setting up

You need Xvfb, xdotool, ffmpeg and mpv (`apt install xvfb xdotool ffmpeg mpv`). Then, from the repository:

```sh
python3 -m venv venv
venv/bin/pip install pygame python-xlib aiohttp httpx pydantic tenacity fake-useragent make-it-sync ua-parser
tools/fetch-sxm.sh --tests vendor
tests/shots.sh                # DEPTH=16 tests/shots.sh imitates the uConsole's 16-bit screen
```

`PYTHON=/path/to/python tests/shots.sh` uses another interpreter. `ORBITER_PERF=1` (set by the script) logs the
time each frame takes to `~/.local/state/orbiter/orbiter.log` in the test's own home folder.
