# Light Controller

A Python stage-lighting controller with a browser UI. A FastAPI server (`app.py`)
serves a single-page web UI (`static/index.html`) and drives DMX fixtures.
By default it sends through **QLC+ 5's WebSocket API**. It can also output DMX
itself over Art-Net, sACN or a USB DMX dongle, with no QLC+ needed (see
[DMX output](#dmx-output)).

Features include audio-reactive looks (system audio loopback), manual faders,
presets, saved Looks, beat-synced chasers (Scenes tab: pick lights, a pattern
and colours, then Make and go), a multi-track [timeline](#timeline), moving-head
aiming, and a node graph editor.

## Dashboard and phone access

Open the dashboard on the controller at `http://127.0.0.1:8000` (or your
configured port). Only direct loopback clients get administrative access.
Browser writes and WebSocket connections require a matching Origin, including
the port. Local automation must supply that header too.

### Phone access over HTTPS

With no certificate the listener stays on loopback, even if an older
configuration enabled the LAN. To enable phones, install a trusted server
certificate whose subject alternative names cover 127.0.0.1 and the
controller's LAN IP. Both the PC and phones must trust its issuer. Keep
the PEM private key outside the project and restrict access to the user
running the controller. Set these variables before starting either launcher.

```powershell
$env:LC_TLS_CERT = 'C:\lighting-certs\controller-chain.pem'
$env:LC_TLS_KEY = 'C:\lighting-certs\controller-key.pem'
.\.venv\Scripts\python.exe run.py --window
```

The dashboard now uses HTTPS. Enable **Settings > Connection > Phone remote**
and restart the web listener when prompted. Each QR link pairs one phone and
expires after two minutes. Use **Refresh pairing** for another device.
The browser gets a separate eight-hour Secure, HttpOnly cookie. Restarting
the public listener ends all sessions. **Revoke all devices** invalidates
links and active sessions without a restart. Pair only on a trusted network.
Server settings survive rig imports and the exported config omits the key.

### Lighting network inputs

In **Input/Output**, set the local interface IPv4 and the approved sender IPv4
for each Art-Net or sACN input. Both default to 127.0.0.1, including for old
patches. Configure these before relying on external input or passthrough.
All inputs of a protocol use the same adapter. Prefer unicast to that adapter.
Broadcast and multicast reception depend on the OS and network. A sender IP
filter does not authenticate packets. Keep lighting traffic on a dedicated
network with inbound firewall rules for the intended sources.

### Resource limits

HTTP writes accept up to 4 MiB. Socket messages allow 4 MiB plus 64 KiB for
the envelope. Each socket allows 150 commands/s with a burst of 250, with
a separate blackout budget. Excess bursts close the socket so the client
can resynchronize. Only spectrum subscriptions are retained during engine
restarts. Offline show files are limited to 32 MiB. Import validates all
included libraries before replacing any file.

## Requirements

- Python 3.13 or newer (developed on 3.14)
- One DMX output:
  - [QLC+ 5](https://www.qlcplus.org/) running with its web interface enabled
    (start it with `qlcplus -w`, which listens on `ws://127.0.0.1:9999/qlcplusWS`), or
  - an Art-Net or sACN node on your network, or
  - a USB DMX dongle (ENTTEC DMX USB Pro or compatible, or ENTTEC Open DMX /
    FTDI RS-485 cable)
- For audio-reactive mode: Windows (WASAPI loopback via the `soundcard` package).
  The app still runs without audio.

## Download (Windows, no Python needed)

GitHub builds `LightController.exe` from the latest code on every push:
**Actions** tab > latest **Build exe** run > **LightController-exe** artifact.
Tagged versions are also on the **Releases** page. See
[packaging/README.md](packaging/README.md) for what the exe does and how to
build it yourself.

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

1. If you use the default QLC+ output, start QLC+ with the web interface
   enabled (`qlcplus -w`).
2. From the repo root:

   ```bash
   python run.py
   ```

3. The UI opens at <http://127.0.0.1:8000>. Host, port and auto-open live under
   `server` in `config/config.json`.

`run.py` starts two processes and restarts whichever one stops:

| Process | Does | Port |
| --- | --- | --- |
| `app.py --engine` (DMX engine) | Audio capture, the show, QLC+ or direct DMX output | `server.engine_port` (8001, local only) |
| `web.py` (web server) | Serves the UI and relays it to the engine | `server.port` (8000) |

Restarting the web server never stops the lights. Restarting the engine (for
example after changing the output) keeps the page open; it shows "DMX engine
restarting" and reconnects. Settings > Connection has a button for each.
Ctrl+C stops both.

`python app.py` still runs everything in one process, as before (no restart
buttons in that mode).

### Own app window

To get the UI in its own window instead of a browser tab (no tabs or address
bar, more screen for the rig):

```bash
python -m pip install pywebview   # once
python run.py --window            # or -w
```

On Windows you can double-click `Light Controller.bat` instead: it starts the
same thing with the console minimized (it uses `.venv` if there is one).
The window has no Windows title bar: minimize, maximize and close sit at the
right end of the app's top bar, drag the top bar to move it (double-click to
maximize) and drag an edge to resize. The taskbar shows the app icon.
It opens on a loading screen, which stays until the DMX engine has sent the
rig (at most 12 s once the page is up, then the UI shows with its offline
banner).
The Stage **pop-out** button opens a second frameless window with its own
title bar. The Simple Desk **Faders** page uses all of the window it already
has; it does not resize or maximize the window.
Closing the window stops the engine and web server. The window uses the
Microsoft WebView2 runtime that ships with Windows 10/11. If pywebview or
WebView2 is missing (some debloated Windows installs remove WebView2), it
opens your default browser instead and says why in the console; get WebView2
from <https://developer.microsoft.com/microsoft-edge/webview2/>.

Extra logging: `python run.py --verbose [LEVEL]` (or `-v`, or set `APP_VERBOSE`).

## Configuration

All runtime data lives in `config/`:

| File | What it holds |
| --- | --- |
| `config/config.json` | Server, QLC+ WebSocket URL, DMX output backend, audio settings, trusses and fixtures (universe, start address, mode) |
| `config/presets.json` | Saved looks |
| `config/looks.json`, `config/chasers.json` | Built-in Looks and Chasers (created on first save, git-ignored) |
| `config/timelines.json` | Timeline shows (created on first edit, git-ignored) |
| `config/light_types.json` | Light types made with Find lights (created on first save, git-ignored) |
| `config/nodes.json` | Saved node graph (written by the app when you edit the Node tab) |

Fixture modes: `RGB` (3 ch), `DRGBW` (5 ch), `MOVING` (7 ch), `DIMMER` (1 ch on a
dimmer pack, e.g. a halogen can or profile; previews warm). Universes 1 to 4.

Real fixtures come from Avolites-style `.R20` personality files in
`config/fixtures/` (the format KingKong desks use). Each file adds a mode named
after its `DEVICE` line: `BEAMSD` (SANDY Beam 300W, 18 ch, 16-bit pan/tilt,
colour wheel) and `LEDPAR` (SANDY LED par, 8 ch RGBW) ship with the repo. The
engine drives dimmer, red/green/blue/white and pan/tilt (+ fine) channels and
holds every other channel at the file's ON value (shutter open, wheels home,
lamp and reset idle). Drop another `.R20` in that folder and restart the engine
to add a mode.

### Find lights

For a light with an unknown address or no manual, open **Stage > Find**. DMX
only goes one way, so the app cannot see the light: it brings channels up and
you say what you see.

1. **Find**: answer Yes or No until the light's channels are found.
2. **Identify**: one channel moves at a time; tap what it does (Dimmer, Red,
   Pan, Shutter...). Tap a channel later to correct it.
3. **Place**: name the type, then click where the light hangs. The type is
   added to the fixture modes.
4. **Repeat**: the app tries the next addresses for lights of the same type.

Press **Save** next to Layout afterwards to keep the lights in the rig. Before
starting, turn Audio Reactive off and stop any Look, chaser or timeline. Patched
lights, protected channels and channels raised on the Desk are left alone.

Unknown lights may flash, move or go to full, and a reset or lamp channel
cannot be recognised beforehand. Keep people clear, and list relays and
anything else that must not switch under **Never touch**. Stop, Blackout,
closing the page or ten minutes without an answer turns the channels off.

## Timeline

The Timeline tab plays a whole show from a clock: drag your saved Looks and
Chasers from the bar at the bottom onto tracks. It works on every output, and
the engine keeps the time, so a show goes on if the page is closed.

### Studio workspace

The **Studio** layout puts a simulated 3D stage between the source library
and timing inspector. Drag the dividers to resize the panels. Choose
**Inspector left** to swap the side panels or **Tracks only** to hide the
preview. The layout and sizes persist in this browser.

The preview samples the timeline at the playhead, including in Blind, at
up to 15 frames per second. It excludes other output layers, physical
fixture behaviour and master controls. Use Blind to program without
sending timeline frames to fixtures.

Drag **Rainbow**, **Pulse**, **Sweep**, **Orbit** or **Figure eight** onto a
track. Each drop saves a reusable Chaser in Scenes. Motion effects need
moving heads and control position only. Layer them over a lit Look.
Undo removes the clip and keeps the saved Chaser.

In **Audio & sync**, attach a local file, select sources for quiet and
loud sections and set the phrase length. **Generate track** uses the
recording's peak envelope and estimated beat grid, falling back to the show
tempo. It skips near-silent sections and adds a hidden track. Enable it
with the eye in Blind to review. Generation leaves the show BPM unchanged.

**Locate** accepts HH:MM:SS:FF at 24, 25, 29.97 drop-frame or 30 fps. Pause
to step by individual frames. For incoming MIDI timecode, adjust the offset
and drift tolerance separately. **Set next** in the cue stack and the
selector in Perform change the next cue without firing it. Press GO to recall.

**Project** downloads the current libraries and configuration. Import a trusted
bundle up to 4 MiB while stopped outside Live. The next full launch with
`python run.py` replaces matching files after backing them up in
`config/backups`. A watchdog restart does not apply an import. To cancel
before launching, remove `config/pending-project.json`. Use the offline
`showfiles.py` workflow for larger projects up to 32 MiB. Server, output
and QLC connection settings stay local. Transfer reference audio and
installed fixture personalities separately.

### Editing

- **Clips**: drag to move (also to another track), drag an end to change the
  length, drag the white dots for fade in and out. Notches mark where a chaser
  starts over. Double-click opens the exact times.
- **Select clips** with Ctrl-click (Cmd-click on Mac), Shift-click for a
  range, or drag a box from an empty lane. Drag the group or use the arrow
  keys. Ctrl+C/X/V, Ctrl+D and Delete work on the selection. Ctrl+Z undoes
  a group edit in one step. Duplicate skips ahead to free space.
- **Group clips** with Ctrl+G. Clicking a member selects its group across
  tracks. Ctrl+Shift+G unlinks the selection. Copies get independent groups.
  Dragging snaps the grabbed clip's nearer end to other clips, markers or
  the grid. Beats mode also snaps to nearby estimated waveform beats.
  Hold Alt to reverse snapping for one drag.
- **Clip templates** live in this browser. Right-click a selection, enter a
  name and save it. Right-click a lane to insert a template at that point.
  The first track lands on the chosen lane. Other tracks keep their spacing.
  The destination needs enough unlocked tracks and matching sources. The
  browser keeps up to 24 templates within one million JSON characters.
- **Undo across workspaces** uses Ctrl+Z and Ctrl+Shift+Z or Ctrl+Y for the
  latest Stage or Timeline edit, including cues, groups and palettes. The
  toolbar buttons stay local. Text fields, dialogs and Nodes keep their own
  keys. Live, playback controls and mixer changes are outside shared undo.
- **Right-click** a clip to change its display name or colour. Split at the
  playhead with Shift+K between the fades, at least 100 ms from each end.
  Right-click an empty lane to paste there.
- **Keyframes** in the clip menu set DMX values at percentages of clip length.
  Set two points for a linear change, for example dimmer 0 at 0% and 255 at
  100%. Drag white points to move them. Select an easing preset and drag
  the gold Bézier handles vertically to adjust the shape. Each clip can
  have 32 channel curves with 64 points each. A curve
  only affects a patched dimmer, RGBW or movement channel already driven by
  the source at that moment. Review channel assignments after repatching.
  **Reverse time** mirrors the curve including its handles. **Invert values**
  maps each DMX value to 255 minus that value.
- **Minimap** shows the full arrangement and playhead. Click outside the
  highlighted window to centre the view, drag it to pan or drag an end to zoom.
  Gold lines mark show markers. Double-click to fit the selection or, with
  nothing selected, the entire show.
- **Find** (Ctrl+K) searches clips, tracks, tools and workspaces. Use the
  arrows and Enter to open a result, or Alt+P to pin it. The last five
  searches you opened are stored locally and can be cleared from Find.
- **Tracks**: where two tracks use the same channels, the upper one wins. The
  eye hides a track (its clips stop playing), the padlock protects it.
- **EDIT / blind / LIVE**: Edit shows changes on the lights while the timeline
  plays or is paused. Blind moves the timeline on screen only. Live locks
  editing, including Looks and Chasers referenced by the current show.
  The Mixer and playback controls still work.
- **Play, Stop**: Pause holds the lights. Stop gives them back to the show
  (audio, nodes); Stop again goes to the start. Recalling a Look, starting a
  chaser or Blackout also stops the timeline. Desk faders, Master, Flash and
  White work on top of it.
- **BPM and Grid**: BPM sets the beat grid and the speed of chasers that follow
  the music, so a show plays the same every time. It does not follow the
  detected beat.
- **Fades** move brightness. Shutters and wheels jump at the start of a clip;
  pan, tilt and colour glide only when something was already using them, so a
  dark light is in place before it comes up.

### Programming a show

1. Save Looks in Scenes. In Timeline, choose **Blind** to edit without
   sending timeline frames. Master, Blackout and independent Desk controls
   still control the rig.
2. **Audio & sync** reads a local audio file for this browser session
   (1 second to 4 hours, up to 100 MB). Match the end marker to the file,
   select the Beats grid and set the BPM. For a steady tempo, gold waveform
   marks show estimated beats. **Align** applies the estimated BPM and moves
   selected clip starts (all unlocked clips if nothing is selected). Check
   the estimate first. Clip lengths stay fixed and overlaps cancel the edit.
   Monitoring is optional. If audio
   loopback is enabled it can pick up monitored sound. The audio file stays
   on this device. Reattach it after reopening the page or changing shows.
3. Use **+ Marker** at the playhead. Drag clips to snap to a marker, or
   jump with the marker list. Remove markers under Audio & sync.
4. **Cue stack & groups** saves named selections of fixtures. Capture colour,
   position or beam channels from current output on selected fixtures.
   Palette channels use the current patch. Review them after repatching.
   Add Looks with an optional linked palette. Recapturing the same name
   updates every linked cue in this show.
   Quick selection picks all fixtures, a horizontal third of the stage or a
   fixture mode. Set **Fade** in seconds to override the saved Look fade.
   Leave **Follow** blank for manual advance. Zero advances at fade completion.
   A positive value adds a wait in seconds after the fade.
5. **Check show** lists missing sources, empty steps and clips past the
   end. Click the engine status or search for diagnostics with Ctrl+K.
   The panel samples frame processing time, audio age and route status
   once a second. The toolbar counts late frames since engine start.
   A running network sender cannot confirm physical delivery.
   During playback the browser saves the position about every two seconds
   when local storage is available. A normal stop clears it. After a
   disconnect, check the show name, duration and timestamp before choosing
   **Restore position in Blind**. This only moves the stopped playhead.
   A different show with the same name and duration can match.
6. Open **Perform** for playback. **Enter Live fullscreen** requests browser
   fullscreen and locks timeline editing. Leave Blind first. Closing Perform
   leaves Live selected. GO recalls the selected cue and Back recalls the
   previous cue. Pause freezes both the fade and follow countdown. Resume
   continues them. Reset stack changes the next manual selection only.
   **Timed follows keep running in the engine when the page closes.** Release
   the desk to end the stack. Blackout, switching to another playback source,
   entering Blind, changing the show revision or an engine restart disarms
   automatic advance. Group
   levels write Desk overrides. On RGB-only lights the fader sets all colour
   channels equally. Release the group to hand those channels back.
   Arrange pads moves a pad or section to the front. Layout is browser-local.
   Ctrl+K finds fixtures, scenes and workspaces.

In Scenes, **Save only** builds a reusable chaser without starting it.
Flowing gradient needs at least two colours. Circle, figure eight, spiral
and pendulum save 32 pan/tilt steps around the current focus of each
moving head, falling back to pan 128 and tilt 140. Size is measured in DMX
units. Phase spreads the heads across a cycle in the selected direction.
Check the patch, travel and speed before pressing Go. Regenerate the steps
after changing the patch or focus.

Under Settings > MIDI, learn GO or map continuous controllers to track
positions 1–8. For external sync, enable Follow MTC in Audio & sync on one
computer, enter the starting timecode in seconds and press Play. Forward
MIDI quarter frames correct drift above 80 ms within the show. Missing or
out-of-range timecode leaves the internal clock running. Reconnection
disarms sync. Reverse and full-frame locate messages are unsupported.

### Backups and show transfer

The app keeps up to 20 previous versions per JSON file in
`config/backups/`. To restore, close the controller, copy the desired
backup over the matching file in `config/` and restart. Treat backups as
private because a config backup can contain the LAN key.

The saver also takes a project snapshot after a successful background save
when both configuration and timelines exist, at most once every 15 minutes.
**Timeline → Project** shows the last ten snapshots. Choose a timestamp and
**Restore on next launch** while stopped outside Live. The next full launch
replaces matching files. Local server, output and QLC settings stay in place.
Reference audio and browser-local templates are separate.

With Python installed and the controller closed, use a new export filename.

```bash
python showfiles.py export concert.show
python showfiles.py import concert.show --replace
```

Import only trusted files. This replaces included JSON files individually,
including the patch, presets, nodes and show libraries. Missing files stay
as they are. Server, QLC+ and output settings remain local. Transfer custom
fixture profiles separately. Verify the patch in Blind before going live.

See the [lighting console workflow comparison](docs/console-workflows.md).

## Beat timing

Kick flashes run on a beat clock, the way lighting consoles and DJ lighting
tools sync to a BPM master instead of reacting to each hit (`beatclock.py`).
Kick onsets set the tempo (88-176 BPM) and nudge the phase;
once five of the last eight beats land on the grid, every flash fires on the
predicted beat, so each one has the same timing. The Kick section of the Audio
tab shows `124 BPM locked` while that is on.

- Off-beat bass notes and fills do not flash: they are not on the grid, and
  they are weaker than the kicks the grid was placed on.
- One missed kick (a breakdown starting) and the next grid beat waits for a
  real kick. Through a breakdown the grid is kept for up to 16 s (`hold`), so
  the first two kicks after it lock it again.
- Before the clock locks (song start, no steady beat), kicks flash as they
  are detected, like before.
- Only kick drums count. A hit whose 2-8 kHz "crack" is strong next to its
  bass is a snare or clap; it counts only if its sub bass (below 100 Hz) gets
  as strong as recent clean kicks', or it lands on a running kick grid
  (kick + clap on 2 and 4). A new bass note over a sounding one (808 lines)
  does not count either (`audio_bands.KickDetector`).
- **Light delay** below 0 fires locked beats early, to make up for slow
  fixtures or a slow output path. Above 0 it holds everything back to match a
  speaker or Bluetooth delay.

`python tools/beat_timing_sim.py` runs the real audio loop on a synthetic
track (uneven kicks, off-beat bass, a breakdown; `--pattern clap` adds claps
on 2 and 4, `--pattern halftime` has snares alone on 2 and 4) and prints how
far flashes land from the kicks, and how many land on snares. Direct output (Art-Net, sACN, USB) adds the least extra
jitter; through QLC+ each frame also waits for QLC+'s own 50 Hz timer.

## Describe a light

At the top of **Scenes**, type what you want in English, for example
`slow blue wave on the back, warm front, beams on the podium`. The line below
shows how it was understood before anything is made.

- Without movement it becomes a Look, with movement a Chaser. Both can be
  edited, renamed and put on the Timeline like any other.
- It knows colours and styles (red, warm white, sunset, party), your own bar
  names, front / back / left / right, percent, speed and BPM, and wave, chase,
  fill, sparkle, pulse, strobe, circle, figure 8 and sweep.
- **Matching set** makes several Looks and Chasers in one style for your lights.
- Chasers that move heads are saved but not started: check their travel first.

It works offline with fixed rules, so the same words always give the same light.

## Audio tab

The strip at the top always shows the input, the tempo, a four-beat counter and
whether the beat is locked, with tap tempo beside it. The counter only knows the
real first beat of the bar when music analysis is installed; it is then outlined.
Below the strip are two views, **Reaction** and **Auto DJ**.

**Reaction** follows the sound to the lights, top to bottom:

* **Spectrum**: drag an edge to choose what counts as bass, mid and high. The
  lights change when you let go. The same edges can be typed under **Advanced**.
* **Input**: how loud the sound coming in is. Drag the white line to set the
  quiet cutoff; anything under it counts as silence.
* **Kick / Snare**: kicks that were heard, and snares that were heard and ignored.
* **Output**: brightness of the wash lights on the same time axis.

Band edges and the quiet cutoff are kept like the other audio sliders: they
survive an engine restart, but are only written to `config/config.json` when the
app next saves its config (for example when output settings are applied).

## Auto DJ

Open **Audio → Auto DJ**. Each engine session starts with Auto DJ off.
Use **Preview** to watch the estimated section, energy and reason while
the existing show continues. Preview does not mute existing outputs.
**Go live** takes over the standard audio look on audio-synced fixtures.
Enable audio first and turn Nodes off. Preview or Off returns control to
the normal audio layer. Use Blackout to stop output.

* Sensitivity changes how readily rising energy or a bass return triggers
  a change. The engine compares short and long averages of the existing
  bass, mid and high bands. A drop needs a recent build and has a cooldown.
  Motion follows tempo when available. Colours and movement ease between
  sections. Intro, verse, chorus and breakdown are estimates from dynamics.
  Loud verses can register as choruses. Speech requires fresh, dominant
  speech tags from an optional classifier.
* The intensity cap starts at 70% and respects the lower audio maximum.
  It applies only to Auto DJ. Aim, chasers, timeline, Looks, desk controls
  and protected channels keep their existing priority.
* After music has started, silence below the noise gate fades to dark or
  the selected Look after the delay. Only brightness and colour are read
  from that Look. A stalled stream suppresses the silence Look.
* Live pauses Auto scenes. Blackout, audio off, capture device loss,
  enabling Nodes or loading a manual preset returns Live to Preview.
  Other controls and saved shows remain independent.
* Choose Subtle, Balanced, Energetic or Festival to set intensity, beat
  emphasis and movement. Movement scales travel and limits travel speed.
  Fresh music tags select EDM, Rock or Acoustic accents. Neutral works
  without a classifier. Confidence describes how stable a section estimate
  has been. It cannot verify the actual song structure.
* Adaptive sensitivity adjusts the detection setting by up to 15 points
  based on a rolling energy average. Change on beat waits for the next
  valid clock beat after a sustained section change. Drops, speech,
  silence and new signals can take effect immediately after detection.
* Remember settings saves a preference on this browser. Recall settings
  applies it to the shared engine. Neither action stores the playback
  mode or silence Look.

**Varied colours and moves** gives each part of the song two colours across the
lights and its own moving-head shape. Turn it off for one colour and a plain sweep.

### Record an Auto DJ take

In Live, choose **Record**, then **Stop recording**. The engine samples
the generated lighting at 10 Hz before Aim, desk, timeline, other overrides
and master. Audio is never included. This is a sampled version of the
effect, so brief flashes may be missed. A patch change or leaving Live
ends capture. Save before restarting the engine.

Stop timeline playback, leave timeline Live mode, enter a new name and
choose **Save timeline**. The open show is preserved. Open the new show in
Timeline to edit the clips and section markers. Its fixed-tempo chasers
can also be edited in Scenes. One chaser stores up to 25.6 seconds.
Recording stops at five minutes, 300,000 channel samples or the available
chaser capacity, whichever comes first. Review fixture addresses before
playing a take after a repatch. The engine prepares files in a worker.
If the library changes during a save, retry after reviewing the edit.

**Check show** now lists patch overlaps and missing routes. It charts the
last 30 peak processing samples and reports peak output time and frame
lock wait separately. The Perform view puts the playhead, active sources
and master level beside the playback controls.

## Music analysis (optional ML)

`audio_ml.py` adds model-based analysis next to the built-in onset detector. All
of it is optional: install what you want from `requirements-ml.txt`, and
anything missing shows as "Not installed" in the Audio tab's **Music analysis**
card while the app keeps working as before.

First-time setup, once, from the repo root:

```bash
python setup_ml.py --install   # pip install requirements-ml.txt, then fetch model weights
python setup_ml.py             # only check packages and fetch/resume the weights
```

It shows a progress bar with speed and time left, so the 327 MB PANNs download
happens up front instead of in the background on the first start. If you skip it,
the app still downloads the weights itself the first time the sound tagger starts,
and the Audio tab shows the progress.

| Part | Backends | What it does |
| --- | --- | --- |
| Beat tracker | BeatNet (causal particle filter, streamed every 20 ms) or madmom (RNN + DBN downbeat tracker on a sliding window) | Beats, downbeats, tempo. Both feed a predictive beat clock, so pulses land on the beat rather than when the tracker reports it. With Kick from set to `Every beat (ML)` it drives the Kick envelope and the node graph's beat hits |
| Sound tagger | PANNs (Cnn14) or YAMNet | AudioSet tags such as "Techno", "Rock music" or "Speech", every 2 s |
| Auto scenes | Rule based, in the spirit of Oculizer | Picks a look from the tags, tempo and energy |

Settings live under `audio.ml` in `config/config.json` (defaults shown):

```json
"ml": {
  "beat_tracker": "auto",
  "beat_source": "auto",
  "classifier": "auto",
  "device": "cpu",
  "cpu_threads": 1,
  "scenes": { "enabled": false, "min_hold_sec": 20, "confirm_sec": 4, "rules": [ ... ] }
}
```

- `beat_tracker`: `auto` (BeatNet, then madmom), `beatnet`, `madmom` or `off`.
- `beat_source`: what triggers kick flashes. `auto` and `onset` use the kick
  detector (real kick hits only). `ml` pulses on every beat the ML tracker
  finds, snare beats and empty beats included, so it suits music with no
  clear kick.
- `classifier`: `auto` (PANNs, then YAMNet), `panns`, `yamnet` or `off`.
- `device`: `cpu` or `cuda`.
- `cpu_threads`: CPU threads for torch/TensorFlow (1 to 16). Keep it at 1;
  more threads mostly spin, and can push CPU use to 100%.

Each scene rule names a look. A rule can use `look`, with the same keys as a
preset (`audio_mode`, `kick_boost`, `decay`, `beat_decay`, `min_brightness`,
`max_brightness` and so on), or `preset`, the name of a saved preset. A scene
uses only the preset's look settings and never its trusses or fixtures.
Conditions are optional:

```json
{ "name": "Club", "labels_any": ["Techno", "House music"], "min_score": 0.12,
  "bpm_min": 110, "energy_min": 0.4, "look": { "audio_mode": "bass_pulse", "kick_boost": 0.6 } }
```

The first matching rule wins. A new scene must keep winning for `confirm_sec`,
and the current one must have run for `min_hold_sec` before the look changes.
Loading a preset by hand also holds off automatic scenes for `min_hold_sec`.
Tick **Auto scenes** in the Audio tab to turn them on. The default rules cover
speech, club, rock, hip hop, calm and high-energy music.

Unlike Oculizer, which clusters EfficientAT embeddings, the scenes here are
picked by readable rules over AudioSet tags. That way they work without
training data.

Install notes:

- madmom is installed from GitHub and needs Cython and a C compiler. If its
  build fails, run `python -m pip install cython numpy`, then retry with
  `--no-build-isolation`.
- If pip refuses BeatNet's old pins (`numba==0.54.1`), use
  `python -m pip install --no-deps BeatNet`. pyaudio, which BeatNet imports, is
  not needed: the app supplies a stand-in when it is missing.
- Model files go in `models/` in the project folder (git-ignored): PANNs in
  `models/panns/`, the YAMNet cache in `models/tfhub/` (unless `TFHUB_CACHE_DIR`
  is set). Files an older version left in `~/panns_data` are copied over once,
  so nothing is downloaded again; you can delete that folder afterwards.
- PANNs needs 327 MB of weights in `models/panns/`. `setup_ml.py` (or the app on
  first start) fetches them from a Hugging Face mirror first, because the official
  host (Zenodo) is often throttled to well under 1 MB/s, and falls back to Zenodo.
  Either way the file is checked against the MD5 published on the Zenodo record,
  so a bad or altered file is deleted, not loaded. Downloads resume after drops and
  restarts. You can also download `Cnn14_mAP=0.431.pth` yourself and put it in
  that folder.

Measured on a synthetic 120 BPM loop, pulses land within about 10 ms of the
beat with madmom and about 30 ms with BeatNet, which locks after about 2 s
(madmom after about 6 s).

## DMX output

Patch outputs on the **Input/Output** tab, which works like QLC+'s: one row
per universe (input, universe, output) plus the Global Audio row. Click a row,
then click a device in the right-hand list (or drag it onto the row). The
wrench lists USB dongles with their serial numbers, the eye opens a DMX
monitor, and **P** turns on passthrough. Saving restarts only the DMX engine
when started with `run.py`.

Each universe gets its own output, so two dongles can drive two universes, or
universe 1 can go to USB and universe 2 to an Art-Net node. The patch is saved
as `output.universes` in `config/config.json`:

```json
"universes": [
  { "universe": 1, "name": "FOH",  "output": { "plugin": "dmx_usb", "port": "COM3", "mode": "open" } },
  { "universe": 2, "name": "Back", "output": { "plugin": "artnet", "ip": "2.0.0.10", "universe": 1 },
    "input": { "plugin": "sacn", "universe": 2 }, "passthrough": true }
]
```

- Output plugins: `none`, `qlc` (QLC+ 5 bridge; QLC+ patches its own outputs, so
  it can't be mixed with direct outputs), `artnet` (`ip`, Art-Net `universe`
  from 0), `sacn` (`ip` empty = multicast, `universe` from 1, `priority`),
  `dmx_usb` (`port` empty = auto-detect, `mode` `open` = Open TX for Open DMX /
  FTDI cables (the default), `pro` = Pro TX for DMX USB Pro). `enabled: false` turns an
  output off without unpatching it.
- Input plugins: `none`, `artnet`, `sacn` (DMX from a desk or another
  controller). With `passthrough` the input is merged into the output, highest
  value wins; without it the input only shows in the DMX monitor.
- `audio.device` picks the speaker whose sound Global Audio captures (empty =
  Windows default).

Configs without `output.universes` still use the single `output.backend`
below, sent to every universe (USB: only `usb.universe`).

| `backend` | Sends to | Settings |
| --- | --- | --- |
| `qlc` (default) | QLC+ 5 over its WebSocket | `qlc.ws_url` |
| `artnet` | Art-Net node, UDP 6454 | `output.artnet.target_ip` (broadcast by default; a node IP is better), `universe_offset` |
| `sacn` | sACN / E1.31 receiver, UDP 5568 | `output.sacn.unicast_ip` (empty = multicast), `universe_offset`, `priority`, `bind_ip` |
| `enttec_pro` | ENTTEC DMX USB Pro or compatible | `output.usb.port`, `output.usb.universe` |
| `open_dmx` | ENTTEC Open DMX or a plain FTDI USB-to-RS-485 cable | `output.usb.port`, `output.usb.universe` |

`output.refresh_hz` (default 40, max 44) sets how often frames are sent.

Example for a USB dongle:

```json
"output": {
  "backend": "enttec_pro",
  "usb": { "port": "COM3", "universe": 1 }
}
```

Notes for USB dongles:

- They need `pyserial` (included in `requirements.txt`).
- `port` is `COM3` style on Windows (see Device Manager, Ports) and
  `/dev/ttyUSB0` style on Linux. Leave it empty to use the first FTDI
  (ENTTEC) device found.
- One dongle drives one DMX line, so only the universe in `usb.universe` goes
  out. The app prints the fixtures on other universes at start-up.
- If the dongle is unplugged, the app keeps running and reconnects every 2 s.
- `open_dmx` generates the DMX timing from the PC, so it can flicker on a busy
  machine. Use `enttec_pro` if your dongle supports it.
- QLC+ and this app cannot both open the same dongle. Close QLC+ first.

With a direct backend the app does not connect to QLC+, so QLC+ read-back
(picking up edits made in QLC+'s Simple Desk) is off.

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
node tests/js/test_client_help_tips.js
```

`tests/js/test_playwright_node_value.cjs` is an optional browser check that needs a
running server and Playwright.

### Check performance

Open the FPS control on Stage or the preview section of Settings to see
engine CPU (100% means one logical core), process memory, DMX loop rate,
processing time at the 95th percentile, late frames and preview statistics.
The engine checks for changes 30 times per second. Identical frames are
skipped between heartbeats, so an idle connection may show **Adaptive**.
The DMX loop runs independently.
**Timeline → Check show** graphs CPU, memory, loop rate and peak processing
time over the latest 300 engine samples. Hover over a bar for its value.

On Windows, `python tools/startup_probe.py` times an isolated WebView2 launch
with output disabled. A direct launch loads the dashboard in the first
navigation. A slower web server gets a standalone loading page first.

### Watch a stress test in the browser

Run these commands in separate terminals from the project root. Use a new
run name in both commands each time. The first starts a 15-minute test
with simulated audio features, 512 fixtures and all hardware outputs off.
The second serves a read-only dashboard at <http://127.0.0.1:8765/> on
the same computer. Neither command needs a running controller.

```powershell
python tools/overnight_soak.py --hours 0.25 --focus 512 --steady --name stress-01
python tools/soak_monitor.py stress-01
```

The countdown pauses if the monitor loses contact or the report goes stale.
The runner records the final result in `build/stress-01/status.json`.
After the first minute the report tracks memory change and peak memory
per fixture count. Use a fixed count for a long run to check for growth.
To finish early, create an empty `STOP` file in that directory.
The dashboard closes automatically about 30 minutes after the test ends.

## Project layout

```
light-controller/
├── run.py              Starts the DMX engine and web server, restarts either if it stops (entry point; --window for an app window)
├── Light Controller.bat  Windows double-click launcher for `run.py --window`
├── app.py              DMX engine: QLC+ bridge, DMX loop, audio capture (also runs alone)
├── web.py              Web server: serves the UI and relays it to the engine
├── webstatic.py        Static UI file serving shared by app.py and web.py
├── aim.py              Moving-head aiming maths
├── nodegraph.py        Node graph engine
├── finder.py           Find lights: address and channels of an unknown light, by questions
├── spectrum.py         Audio spectrum analysis
├── audio_ml.py         Optional ML beat tracking, sound tagging and auto scenes
├── audio_bands.py      Low-latency bass/mid/high analysis and the Light delay line
├── beatclock.py        Beat clock: locks tempo and phase so kick flashes land on the beat
├── setup_ml.py         One-time setup for the optional ML (packages, model weights)
├── dmx_output.py       Direct Art-Net, sACN and USB DMX output backends
├── requirements.txt    Runtime dependencies
├── requirements-ml.txt Optional ML packages (BeatNet, madmom, PANNs, YAMNet)
├── README.md           This file
├── AGENTS.md           Rules for AI coding agents working in this repo
├── config/             Runtime data: config.json, presets.json, nodes.json
├── models/             Downloaded ML model files (created on demand, git-ignored)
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
