# Light Controller security review

Reviewed 24 December 2026 on the working tree, including the in-progress Timeline, Perform controls and show transfer. This is a defensive source and configuration review with regression tests and package inventory checks. No live rig, network peers, deployed tunnels or release binaries were tested. Priority reflects potential consequences for a show and the access needed.

## Deployment decision

Keep the controller on a dedicated, trusted workstation with LAN access off. The saved configuration reviewed here selects loopback, has no remote key and lists no network input plugins. These are file settings. Running processes and firewall rules were not inspected. Avoid public tunnels and shared venue networks until the first three items are addressed.

## Follow-up changes

The four findings below describe the pre-change review. The shared gate now
checks origins, limits network clients to phone playback and rechecks active
sessions. The relay carries the phone role to the engine. Pairing credentials
are excluded from snapshots, status and config downloads. The Windows build checks its configuration manifest against the two factory
fixture profiles. See `tests/test_access.py` for direct and supervised checks.

### Medium-priority follow-up

* Both servers now enforce request and socket budgets. The relay discards
  offline playback commands. The Desk already coalesces rapid fader edits.
* LAN listeners require TLS. One-use tickets last two minutes. Device
  sessions last eight hours, and pairing limits are per peer. No permanent
  key is delivered to phones. Sessions are kept in memory.
* Art-Net and sACN listeners bind a selected adapter, accept a configured
  sender per universe and default to loopback. IP filtering still depends
  on a trusted lighting network.
* Offline imports preflight all supplied libraries, including graph compilation
  and checks against normalized channel, chaser and timeline data. Rig uploads
  check nested settings before applying them.
* The Stage pop-out checks the dashboard origin. Headers restrict framing,
  script and resource loading, MIME sniffing and referrers. Inline code remains
  necessary for the existing UI. The local dashboard additionally allows
  dynamic script evaluation for LiteGraph. The service worker caches the
  dashboard separately and preserves HTTP denial responses.
* The Windows build uses a hash-locked dependency list. OSV returned no
  matches for the 34 versions in `packaging/windows.lock` at review time.
  GitHub Actions are pinned and only the release job can write repository
  contents. PANNs labels and Cnn14 are checked against SHA-256 pins before
  loading. The label digest was checked against the HTTPS source. The model
  pin was calculated from the local file after matching the existing published
  MD5. Optional ML environments and native drivers are outside the Windows lock.

The sections below retain the original observations for comparison.

## Highest priorities

| Priority | Control and evidence | Recommended change and acceptance test |
| --- | --- | --- |
| High, including local use | Browser request validation. The shared gate grants local requests based on peer and host checks. It checks proxy headers but has no browser Origin policy. HTTP writes and WebSocket sessions control live output. See `webstatic.py:172–204,260–275`, `web.py:129,177,198` and `app.py:4313,4436,5013`. | Validate the expected origin on both servers for browser writes and WebSocket upgrades. Use exact host parsing and separate authentication for internal relays and non-browser clients. Test intended desktop, local browser, phone and relay traffic plus rejection of unrelated origins. |
| High when sharing access | The phone UI has fewer controls, but the key authorizes the dashboard, API and shared message dispatcher. There is no separate phone role. Configuration writes, restart and access administration share this trust boundary. The raw key appears in status, snapshots and config exports. See `web.py:114–130,177–218`, `app.py:4022,4344–4354,4428–4443,5013` and `static/remote.html`. | Give phones an explicit server-side command allowlist and a minimal snapshot. Keep settings, exports, QR generation and restarts local to administrators. Preserve client identity through the relay. Verify phone sessions can perform intended playback but cannot read credentials or change settings. |
| High when rotating access | `web.py:293` reads the key on startup. The dashboard shows a restart hint in `static/index.html` under `remoteSync`. The engine sends updated settings in snapshots. A key change alone does not revoke established sockets. A previously connected client may receive the replacement key. | Remove credentials from shared responses first. Revoke sessions and disconnect remote sockets immediately on key change or LAN disable. Verify old links, cookies and existing connections are rejected in both standalone and supervised modes. Until fixed, isolate the workstation before rotation and restart the web service before reconnecting. |
| High for local release builds | `packaging/LightController.spec:40` bundles the entire config directory. `showfiles.py` stores previous settings there, including server settings. Git ignore rules do not filter a local PyInstaller build. The current config is also tracked in Git. | Build from sanitized, explicitly selected defaults and fixture profiles. Exclude backups, runtime libraries and credentials. Verify the packaged file manifest before distribution. A fresh CI checkout differs from a developer's working directory. |

## Additional controls

* **Session lifetime and transport.** LAN links use HTTP and put a six-digit key in a URL. The gate sets a one-year HttpOnly, SameSite=Strict cookie carrying that key. The failure budget is shared across remote users. Use a short-lived, single-use pairing link, redirect to a clean URL and issue a revocable session cookie over HTTPS. Keep pairing throttles separate from established operators. See `webstatic.py:230–304` and `app.py:4344–4401`.
* **Availability.** The proxy buffers complete request bodies. The pending message deque limits count and age. Application-wide byte limits, per-client command budgets and a reconnect policy for time-sensitive actions need explicit coverage. Bound reads before parsing, coalesce fader updates, discard stale playback commands and prioritize blackout. Review `web.py:177–224` and `app.py:4996–5025`. The timeline Live lock is an editing safeguard only.
* **Lighting network.** Configured Art-Net and sACN inputs bind all interfaces. The router records sender information, with no configured sender policy in the reviewed input path. The web key does not authenticate lighting packets. Keep input and passthrough disabled unless needed. Restrict lighting traffic to a dedicated network and approved senders. See `universe_io.py:439–498`.
* **Data handling.** Show import restricts filenames, preserves local connection settings, creates backups and attempts rollback. It checks container types but does not fully validate every nested record. Validate each library against its application schema before replacement. Keep exports and backups private. The offline transfer exclusions do not apply to the live configuration export. See `showfiles.py` and `app.py:1625–1654,4428–4443`.
* **Browser and desktop.** The native Stage window restricts host, path and query and JSON-encodes fixture IDs. Bind it to the active app origin including port. Add frame restrictions, a referrer policy and a tested Content Security Policy in stages because the dashboard uses inline handlers. The service worker excludes API and socket requests but stores successful navigation pages under a shared root cache key. Preserve authorization failures and separate the remote shell from the dashboard. See `appwindow.py:368–390,733–751,811–826` and `static/sw.js`.
* **Build and ML.** Python requirements and PyInstaller are unpinned. The build workflow grants repository write permission at workflow scope. Restrict write access to a tag release job, pin actions and publish a reviewed dependency lock with hashes. PANNs uses a download checksum, while model handling and optional ML packages need their own integrity inventory. See `.github/workflows/build-exe.yml:16–33`, `requirements.txt` and `audio_ml.py:639–750,844–852`.

## Dependency inventory

OSV batch queries covered the 25 installed Python distributions resolved from runtime requirements and two bundled JavaScript versions. Package matches do not establish reachability in this application. Recheck after upgrading FastAPI and its compatible dependency set in an isolated environment. The listed GitHub identifiers exclude duplicate PYSEC records.

| Installed package | Advisory matches |
| --- | --- |
| Starlette 0.38.6 | [2c2j](https://github.com/advisories/GHSA-2c2j-9gv5-cj73), [82w8](https://github.com/advisories/GHSA-82w8-qh3p-5jfq), [86qp](https://github.com/advisories/GHSA-86qp-5c8j-p5mr), [f96h](https://github.com/advisories/GHSA-f96h-pmfr-66vw), [jp82](https://github.com/advisories/GHSA-jp82-jpqv-5vv3), [wqp7](https://github.com/advisories/GHSA-wqp7-x3pw-xc5r), [x746](https://github.com/advisories/GHSA-x746-7m8f-x49c) |
| AnyIO 4.13.0 | [5p39](https://github.com/advisories/GHSA-5p39-cfhj-2xmp), [82r6](https://github.com/advisories/GHSA-82r6-8w77-94w6) |
| idna 3.11 | [65pc](https://github.com/advisories/GHSA-65pc-fj4g-8rjx) |
| three 0.187.0 and litegraph.js 0.7.18 | No OSV matches returned. All five documented vendor hashes matched either directly or after Windows line-ending normalization. |

The shared Python environment also reports eight dependency conflicts involving unrelated tools. Optional ML stacks, build-only dependencies and native drivers were outside the package query.

## Existing protections and verification

The supervised engine binds loopback. The remote gate rejects nonlocal requests when no key is configured, checks credentials with constant-time comparison and throttles wrong keys. Vendor serving uses an allowlist. Node graph size and expression complexity are bounded. Blackout, protected channel holds, flash expiry and Live source locks provide operational safeguards. These controls serve different purposes and should remain independently tested.

The Python suite passed 855 tests and all 12 Node client suites passed. Existing tests cover key gating, proxy detection, temporary lockout, remote QR behavior, blackout, graph guards, mixer preservation and import rollback. They do not establish the missing origin, role and revocation properties above.

Review references include the [OWASP WebSocket guidance](https://cheatsheetseries.owasp.org/cheatsheets/WebSocket_Security_Cheat_Sheet.html), [OWASP CSRF guidance](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html) and [pip secure installs](https://pip.pypa.io/en/stable/topics/secure-installs/).
