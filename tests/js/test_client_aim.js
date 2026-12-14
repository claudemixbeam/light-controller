/*
 * Client-side Aim root-cause tests (Phase 1, no behavior changes).
 *
 * The repo has no Playwright/browser test infrastructure, so these tests run
 * the REAL client functions extracted from static/index.html under plain Node
 * with a fake socket. They characterize the "lights ignore Aim when
 * activated" hypotheses that live in the browser:
 *
 *   H3: aimSendNow dedupe (lastSentKey) blocks a re-activation send after a
 *       reconnect/server restart because socket.onopen never resets it.
 *   H4: aimApplySnapshot overwrites a newer local target with a snapshot that
 *       was generated before the user's move, so the pending send is stale.
 *   H5: setAimMode("follow") sends the OLD target, not the pointer position.
 *
 * Run: node test_client_aim.js
 */

const fs = require("fs");
const path = require("path");

const html = fs.readFileSync(path.join(__dirname, "..", "..", "static", "index.html"), "utf8");

function extractFunction(name) {
  const start = html.indexOf(`function ${name}(`);
  if (start < 0) throw new Error(`function ${name} not found`);
  const open = html.indexOf("{", start);
  let depth = 0;
  for (let i = open; i < html.length; i++) {
    if (html[i] === "{") depth++;
    else if (html[i] === "}") {
      depth--;
      if (depth === 0) return html.slice(start, i + 1);
    }
  }
  throw new Error(`unbalanced braces in ${name}`);
}

let sent = [];
let connected = true;
function sendMsg(message) {
  if (!connected) return false;
  sent.push(message);
  return true;
}

// Minimal stand-ins for page globals the extracted functions touch.
const performance = { now: () => Date.now() };
const document = { querySelectorAll: () => [] };
function aimSyncModeButtons() {}
function aimUpdateCursor() {}
const AIM_DEBUG = false;
const AIM_SEND_INTERVAL_MS = 1000 / 30;
function aimStartLoop() {}
const aimUi = {
  cfg: {},
  mode: "off",
  u: 0.5,
  v: 0.5,
  canvas: null,
  sendTimer: null,
  pending: false,
  lastSendAt: 0,
  lastSentKey: "",
  trail: [],
  ripples: [],
  reducedMotion: { matches: true },
  placeHeads: false,
  reach: null,
};

// The functions under test: exact source from static/index.html.
eval(extractFunction("aimNumber"));
eval(extractFunction("aimClamp"));
eval(extractFunction("aimApplySnapshot"));
eval(extractFunction("aimSendNow"));
eval(extractFunction("aimQueueSend"));
eval(extractFunction("setAimMode"));
eval(extractFunction("aimSetTarget"));

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
let failures = 0;
function check(name, condition, detail) {
  if (condition) {
    console.log(`PASS ${name}`);
  } else {
    failures++;
    console.log(`FAIL ${name} ${detail === undefined ? "" : JSON.stringify(detail)}`);
  }
}

async function main() {
  // H3: dedupe blocks re-activation after reconnect/server restart.
  sent = [];
  connected = true;
  aimUi.mode = "click";
  aimUi.u = 0.5;
  aimUi.v = 0.5;
  aimUi.lastSentKey = "";
  aimSendNow();
  check("H3 first activation sends", sent.length === 1 && sent[0].u === 0.5, sent);
  // Server restarts (Aim is runtime-only -> off); socket reconnects. The
  // onopen handler must reset aimUi.lastSentKey; simulate that reset here and
  // also assert the wiring exists in connectWs (see source check below).
  aimUi.lastSentKey = "";
  aimSendNow();
  check("H3 after onopen reset the same key is sent again", sent.length === 2, sent);

  // H4: a snapshot generated before the user's move must NOT overwrite the
  // newer local target while a send is pending; the pending send carries the
  // local value.
  sent = [];
  aimUi.mode = "follow";
  aimUi.u = 0.9;
  aimUi.v = 0.5;
  aimUi.lastSentKey = "";
  aimUi.lastSendAt = performance.now(); // force the send into a ~33 ms timer
  aimUi.pending = true;
  aimQueueSend();
  aimApplySnapshot({ mode: "follow", u: 0.3, v: 0.5 });
  await sleep(60);
  const h4 = sent[sent.length - 1];
  check("H4 snapshot ignored while pending; send carries local value", h4 && h4.u === 0.9, { sent: h4 });

  // H4b: with no pending/recent send, snapshots still sync the local state.
  sent = [];
  aimUi.mode = "off";
  aimUi.u = 0.5;
  aimUi.v = 0.5;
  aimUi.lastSentKey = "";
  aimUi.lastSendAt = 0;
  aimUi.pending = false;
  aimApplySnapshot({ mode: "click", u: 0.7, v: 0.4 });
  check("H4b idle snapshot still applies", aimUi.mode === "click" && aimUi.u === 0.7 && aimUi.v === 0.4, aimUi);

  // H5: activating Follow sends the last target, not the pointer position
  // (the pointer is on the mode button, not on the canvas)...
  sent = [];
  aimUi.mode = "off";
  aimUi.u = 0.2;
  aimUi.v = 0.8;
  aimUi.lastSentKey = "";
  aimUi.hover = null;
  setAimMode("follow");
  check(
    "H5 Follow activation without hover sends the old target",
    sent.length === 1 && sent[0].mode === "follow" && sent[0].u === 0.2 && sent[0].v === 0.8,
    sent
  );

  // ...but when the pointer is over the canvas (it was there before the user
  // reached for the button), activation aims at that live position.
  sent = [];
  aimUi.mode = "off";
  aimUi.u = 0.2;
  aimUi.v = 0.8;
  aimUi.lastSentKey = "";
  aimUi.hover = { u: 0.6, v: 0.3 };
  setAimMode("follow");
  check(
    "H5b Follow activation with hover sends the pointer position",
    sent.length === 1 && sent[0].mode === "follow" && sent[0].u === 0.6 && sent[0].v === 0.3,
    sent
  );

  // Source checks: the onopen handler resets the dedupe key, and the snapshot
  // handler guards against stale snapshots.
  const onopenSource = html.slice(html.indexOf("socket.onopen"), html.indexOf("socket.onclose"));
  check("H3 source: onopen resets lastSentKey", /lastSentKey\s*=\s*""/.test(onopenSource));
  const snapshotSource = extractFunction("aimApplySnapshot");
  check(
    "H4 source: snapshot guard checks pending/recent send",
    /aimUi\.pending|aimUi\.sendTimer|lastSendAt/.test(snapshotSource),
  );

  // Fix 1: the client default glide is 0.10 s, matching aim.py.
  const defaultsSource = html.slice(
    html.indexOf("AIM_CONFIG_DEFAULTS = {"),
    html.indexOf("}", html.indexOf("AIM_CONFIG_DEFAULTS = {"))
  );
  check("fix1 source: client glide default 0.10", /glide_sec:\s*0\.10\b/.test(defaultsSource));

  if (failures) {
    console.log(`${failures} failing`);
    process.exit(1);
  }
  console.log("all client aim hypothesis tests passed");
}

main();
