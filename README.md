# Light Controller

A Python stage-lighting controller with a browser UI. A FastAPI server (`app.py`)
serves a single-page web UI (`static/index.html`) and drives DMX fixtures.
By default it sends through **QLC+ 5's WebSocket API**; it can also send
Art-Net or sACN straight to a node (set `output.backend` in `config/config.json`
to `qlc`, `artnet` or `sacn`).

Features include audio-reactive looks (system audio loopback), manual faders,
presets, moving-head aiming, and a node graph editor.

## Requirements

- Python 3.13 or newer (developed on 3.14)
- [QLC+ 5](https://www.qlcplus.org/) running with its web interface enabled
  (start it with `qlcplus -w`, which listens on `ws://127.0.0.1:9999/qlcplusWS`)
- For audio-reactive mode: Windows (WASAPI loopback via the `soundcard` package).
  The app still runs without audio.

## Setup

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

python -m pip install -r requirements.txt
```

## Run

1. Start QLC+ with the web interface enabled (`qlcplus -w`).
2. From the repo root:

   ```bash
   python app.py
   ```

3. The UI opens at <http://127.0.0.1:8000>. Host, port and auto-open live under
   `server` in `config/config.json`.

Extra logging: `python app.py --verbose [LEVEL]` (or `-v`, or set `APP_VERBOSE`).

## Configuration

All runtime data lives in `config/`:

| File | What it holds |
| --- | --- |
| `config/config.json` | Server, QLC+ WebSocket URL, DMX output backend, audio settings, trusses and fixtures (universe, start address, mode) |
| `config/presets.json` | Saved looks |
| `config/nodes.json` | Saved node graph (written by the app when you edit the Node tab) |

Fixture modes: `RGB` (3 ch), `DRGBW` (5 ch), `MOVING` (7 ch). Universes 1 to 4.

## Tests

Python unit tests live in `tests/` (standard `unittest`). Run them from the repo root:

```bash
python -m unittest
```

Note: `tests/test_aim.py` regenerates `tests/test_vectors_aim.json` each run, so
that file may show a small diff afterwards. Revert it if you did not mean to change it.

Client-side tests in `tests/js/` run the real UI functions under Node:

```bash
node tests/js/test_client_aim.js
node tests/js/test_client_all_white.js
node tests/js/test_client_node_value.js
node tests/js/test_client_protected_channels.js
```

`tests/js/test_playwright_node_value.cjs` is an optional browser check that needs a
running server and Playwright.

## Project layout

```
light-controller/
├── app.py              FastAPI server, QLC+ bridge, DMX loop, audio capture (entry point)
├── aim.py              Moving-head aiming maths
├── nodegraph.py        Node graph engine
├── spectrum.py         Audio spectrum analysis
├── dmx_output.py       Direct Art-Net / sACN output backends
├── requirements.txt    Runtime dependencies
├── README.md           This file
├── AGENTS.md           Rules for AI coding agents working in this repo
├── config/             Runtime data: config.json, presets.json, nodes.json
├── static/             Web UI (index.html, sw.js); static/vendor/ is third-party, do not edit
├── tests/              Python unit tests and test vectors
│   └── js/             Node client tests and the optional Playwright check
├── tools/              One-off repro and diagnostic scripts
└── docs/
    └── specs/          Feature specs written for phased implementation
```

The Python modules stay at the root so `python app.py` and the flat imports
(`import aim`, `import nodegraph`) keep working without packaging.

### tools/

Developer scripts kept for debugging. Run them from the repo root, for example
`python tools/aim_follow_repro.py`. Each script's header says what it does.
The Playwright ones (`desk_fader_repro.py`, `topbar_layout_check.py`,
`node_tab_probe.py`) need `pip install playwright`.
