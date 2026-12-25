# Audio tab redesign

Approved in conversation on 2026-12-24.

## Why

Show why the lights do what they do, and make it quick to fix. The old tab
stacked reaction tuning and Auto DJ on one page. At 1440x860 the spectrum was
squeezed to nothing and the Output and Response graphs were drawn over it.

## Goals

- Beat strip, always visible: state, source, large BPM, four-beat counter, lock,
  tap tempo. The first beat is marked only when the ML beat tracker knows it.
- Two views, remembered per browser: **Reaction** and **Auto DJ**.
- Reaction: spectrum with draggable band edges; input level with a draggable
  quiet cutoff; a hits lane (kicks heard, snares ignored) on the same time axis
  as Output; settings grouped as Feel, Brightness, Kick, Advanced, with the
  response preview next to the sliders it explains.
- Auto DJ: large Off / Preview / Go live, energy history with song sections,
  settings, then venue and recording tools folded away. Music analysis and Auto
  scenes sit beside it.
- Phone: one column with the beat strip pinned on top.

## Non-goals

- No change to how lights react at the default settings.
- No new colours or theme. No existing control, id or shortcut is removed.

## Approaches

1. **Two views under one beat strip (picked).** Each job gets the full height.
2. One long scrolling page: everything together, but the graphs move away from
   the sliders that change them, which is the current problem.
3. Movable panels: flexible, but far more code and easy to break mid-show.

## Engine

- `update_audio_config` takes `bands` (`bass_hz`, `mid_hz`, `high_hz`; 20 Hz to
  20 kHz, each at least 1.25 times wide, otherwise the edit is ignored) and
  clamps `noise_gate` to 0..0.1. Both are saved with the config and survive an
  engine restart.
- A band edit only resets the band filters: the kick detector, the beat lock and
  the envelopes keep running.
- Telemetry adds `input_level` (RMS, 0..1) and `hits` (running kick and snare
  counts, after Light delay) while an Audio tab is open.

## Tasks

1. Engine: bands, cutoff, input level, hit counts (`tests/test_audio_tab_engine.py`).
2. Page: markup, styles, script (`tests/js/test_client_audio.js`).
3. Check in a browser at desktop, laptop, tablet, phone and compact sizes.
4. README, full test run.

## Things to watch

- Band edges dragged past each other; bands in the config with gaps between them.
- An engine older than the page: no `hits` or `input_level` in telemetry.
- Audio off, no device, blackout, or a stalled capture: no stale level shown.
- Engine restart: hit counts go back to 0 and must not draw a burst of hits.
- Slider being dragged while a snapshot arrives.
