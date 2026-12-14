# Light Controller

A Python stage-lighting controller with a browser UI. A FastAPI server (`app.py`)
serves a single-page web UI (`static/index.html`) and drives DMX fixtures
through **QLC+ 5's WebSocket API**. It does not talk to DMX hardware directly:
QLC+ owns the output, this app tells it what to send.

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
   `server` in `config.json`.

Extra logging: `python app.py --verbose [LEVEL]` (or `-v`, or set `APP_VERBOSE`).

## Configuration

| File | What it holds |
| --- | --- |
| `config.json` | Server, QLC+ WebSocket URL, audio settings, trusses and fixtures (universe, start address, mode) |
| `presets.json` | Saved looks |
| `nodes.json` | Saved node graph (written by the app when you edit the Node tab) |

Fixture modes: `RGB` (3 ch), `DRGBW` (5 ch), `MOVING` (7 ch). Universes 1 to 4.

## Tests

Python unit tests (standard `unittest`, run from the repo root):

```bash
python -m unittest
```

Note: `test_aim.py` regenerates `test_vectors_aim.json` each run, so that file
may show a small diff afterwards. Revert it if you did not mean to change it.

Client-side tests run the real UI functions under Node:

```bash
node test_client_aim.js
node test_client_all_white.js
node test_client_node_value.js
node test_client_protected_channels.js
```

`test_playwright_node_value.cjs` is an optional browser check that needs a
running server and Playwright.

## Project layout

| Path | Contents |
| --- | --- |
| `app.py` | FastAPI server, QLC+ bridge, DMX loop, audio capture |
| `aim.py`, `nodegraph.py`, `spectrum.py` | Aiming maths, node graph engine, audio spectrum analysis |
| `static/` | Web UI (`static/vendor/` is third-party code, do not edit) |
| `test_*.py`, `test_client_*.js` | Tests |
| `tools/` | One-off repro and diagnostic scripts (see below) |
| `*_SPEC.md` | Feature specs written for phased implementation |

### tools/

Developer scripts kept for debugging. Run them from the repo root, for example
`python tools/aim_follow_repro.py`. Each script's header says what it does.
The Playwright ones (`desk_fader_repro.py`, `topbar_layout_check.py`,
`node_tab_probe.py`) need `pip install playwright`.
