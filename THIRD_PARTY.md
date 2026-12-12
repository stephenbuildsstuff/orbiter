# Third-party software

Orbiter's own code is GPL-3.0-or-later. It uses the following, none of which is copied into this repository.

| What | Licence | How Orbiter gets it |
|---|---|---|
| [sxm-client](https://github.com/vandrare/sxm-client) by vandrare (the `sxm` package: `client`, `http`, `models`) | MIT | `tools/fetch-sxm.sh` downloads commit `42abefd` and checks each file's hash; `install.sh` runs it |
| [pygame](https://www.pygame.org) | LGPL-2.1 | apt (`python3-pygame`), or pip if the system has none |
| [python-xlib](https://github.com/python-xlib/python-xlib) | LGPL-2.1-or-later | pip (`requirements.txt`) |
| [mpv](https://mpv.io) | GPL-2.0-or-later | apt; runs as its own program |
| [aiohttp](https://github.com/aio-libs/aiohttp) | Apache-2.0 and MIT | apt (`python3-aiohttp`) |
| [httpx](https://github.com/encode/httpx) | BSD-3-Clause | apt (`python3-httpx`) |
| [pydantic](https://github.com/pydantic/pydantic) | MIT | apt (`python3-pydantic`) |
| [tenacity](https://github.com/jd/tenacity) | Apache-2.0 | apt (`python3-tenacity`) |
| [fake-useragent](https://github.com/fake-useragent/fake-useragent) | Apache-2.0 | pip (`requirements.txt`) |
| [make-it-sync](https://github.com/gordonwatts/make-it-sync) | MIT | pip (`requirements.txt`) |
| [ua-parser](https://github.com/ua-parser/uap-python) | Apache-2.0 | pip (`requirements.txt`) |
| DejaVu Sans Mono | DejaVu Fonts licence (free, based on the Bitstream Vera licence) | apt (`fonts-dejavu-core`); read from the system |

The tests also use sxm-client's sample channel list (`tests/sample_data/xm_channels.json` in that repository),
fetched by `tools/fetch-sxm.sh --tests`, plus Xvfb, xdotool and ffmpeg.
