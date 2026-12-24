# Show-safe engine (24 December 2026)

**Why.** An audit on a copy of the 57-light rig found that a crash of the
engine turned a blackout back into light, that a frozen engine was never
restarted, and that the ML music analysis took most of a CPU core inside the
engine and delayed frames.

**Goal.** A crash or freeze costs a few seconds of output, never the state of
the show. Work that is not lighting must not delay lighting.

**Not goals.** Redundant output from a second PC, restoring Auto DJ or the
Nodes switch (both must be armed by hand), and a show after the app was closed.

| Step | Design | Rejected |
| --- | --- | --- |
| 1. Safe restart | `run.py` names a temp file (`LC_SHOW_STATE`) and deletes it on exit. The engine keeps blackout, audio, master, All White, desk faders, Look, chaser, timeline, Aim, tap tempo, limits and slider settings there (`show_state.py`). Blackout is written before it is confirmed. A timeline continues where it would have been. Three restores in a minute bring back everything except what was playing. | A file in `config/`: it would revive yesterday's show and be mirrored by the exe. |
| 2. Freeze watchdog | `run.py` asks `/api/alive` twice a second. After 3 s without a good answer the engine is replaced. The answer is only good while the DMX loop makes frames; waiting for QLC+ counts as good, because a new engine would wait for the same QLC+. `web.py` tells the page when telemetry stops for 2 s. | Process exit codes only (today). |
| 3. ML process | `ml_process.py` runs `audio_ml.MusicAnalyzer` in a child at low priority. Audio goes in over a pipe, beats and tags come back. The engine keeps the beat clock, scenes and status, so callers do not change. If the child dies the built-in kick detector carries on. | Running ML less often: it still shares the interpreter lock. |
| 4. Smaller fixes | Saves go to one disk thread. 1 ms Windows timer and above-normal priority for the engine. | A separate DMX thread: every message handler would need locks. |

Each step has tests in `tests/`, and the audit measurements are repeated at
the end.
