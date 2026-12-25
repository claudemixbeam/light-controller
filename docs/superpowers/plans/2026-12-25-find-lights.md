# Find lights Implementation Plan

**Goal:** Find an unknown light's address and channel jobs by asking the person what they see.

**Architecture:** `finder.py` is a pure state machine (no I/O): answers in, channel targets out.
`app.py` lays its values over the finished frame and relays `finder` messages. The page draws the
status it is sent. Types are ordinary `fixture_profiles.Profile`s kept in `config/light_types.json`.

**Spec:** docs/superpowers/specs/2026-12-25-find-lights-design.md

## Global Constraints

- Nothing under `static/vendor/`; `config/fixtures/` read-only; no `eval`/`exec` in `app.py`.
- Saves during a show go through `save_json`. New runtime state goes in `show_state`.

## Review Focus

- Double tap on an answer: the second must not answer the next question (`seq`).
- A light that needs dimmer and colour, or that sits across a block edge, is still found.
- Page closed, Blackout or a show started mid-search: every channel returns to 0.
- Engine killed mid-search: the next engine turns those channels off.
- Shared show file with a hostile or broken type: refused, nothing replaced.

## Tasks (test first in each)

- [x] 1. Types: `fixture_profiles.normalize_types(raw) -> list[Profile]`, `types_to_json(list)`;
      `showfiles.FILES` and `show_validation.library` know `light_types.json`.
      Tests: `tests/test_fixture_profiles.py`, `tests/test_showfiles.py`.
- [x] 2. `finder.Finder`: `start`, `act(action, msg, used)`, `frame(now)`, `stop`, `kill`,
      `darken`, `status`. Tests: `tests/test_finder.py` with simulated lights that answer truthfully.
- [x] 3. Engine: `finder_blocker`, `finder_frame`, `handle_finder_message`, blackout, disconnect,
      snapshot, `show_state`. Tests: `tests/test_finder_engine.py`.
- [x] 4. Page: Find pane, stage click to place. Tests: `tests/js/test_client_finder.js`,
      then a real browser run against a simulated light.
- [x] 5. README, AGENTS.md, .gitignore; full suites.
