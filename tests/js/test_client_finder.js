// Stage > Find: questions, answers, typed text and placing.
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");

const html = fs.readFileSync(path.join(__dirname, "..", "..", "static", "index.html"), "utf8");
const source = html.slice(html.indexOf("// --- FINDER-START"), html.indexOf("// --- FINDER-END"));
assert.ok(source.length > 1000);

// Every kind the engine knows has a button, and no button sends another.
const py = fs.readFileSync(path.join(__dirname, "..", "..", "finder.py"), "utf8");
const block = py.slice(py.indexOf("KINDS"), py.indexOf("BLOCK_SIZES"));

const inputs = {};
const answers = [{ disabled: true }];
const timers = [];
const elements = {
  finderBody: { innerHTML: "", querySelectorAll: (q) => (q.includes("button") ? answers : Object.values(inputs)) },
  "sidePane-find": { hidden: false },
  stageWrap: { classList: { toggle(name, on) { this[name] = on; } } }
};
const document = { getElementById: (id) => elements[id] || inputs[id] || null };
const sent = [];
const calls = [];
let connected = true;
const state = { fixtures: [], trusses: [{ id: "a", y: 0.2 }, { id: "b", y: 0.8 }] };
const stageEdit = { on: false, view: null };
const ui = new Function(
  "document", "sendMsg", "escapeHtml", "state", "stageEdit", "aimClamp", "sePushUndo", "seCommitRig",
  "syncTesterFromFixture", "seVirtualPoint", "STAGE_VH", "stageView", "stageToScale", "setTimeout",
  "aimHeadHeight", "aimInheritedHeight", "aimTrussPlanV", "stage3dPoint",
  `let selectedFixtureId = null, selectedTrussId = null, currentUniverse = 1; ${source}
   return { FINDER_KINDS, finderUi, finderAct, finderOnStatus, finderOnError, finderPlace, finderPlaceOnBar, finderStageClick, finderRoomSpot };`
)(document, (m) => { if (connected) sent.push(m); return connected; },
  (t) => String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/"/g, "&quot;"),
  state, stageEdit, (v, lo, hi) => Math.min(hi, Math.max(lo, v)), () => calls.push("undo"),
  () => calls.push("commit"), () => {}, (e) => ({ x: e.x, y: e.y }), 600, { vw: 1000 }, () => false,
  (run, ms) => timers.push({ run, ms }),
  () => 5, () => 5, (t) => t.y, (u, v, y) => ({ x: (u - 0.5) * 10, y, z: v * 10 }));
const body = elements.finderBody;

for (const [key] of ui.FINDER_KINDS) assert.ok(block.includes(`"${key}"`), `${key} is not in finder.KINDS`);
assert.equal(new Set(ui.FINDER_KINDS.map(([k]) => k)).size, (block.match(/"[a-z_]+"/g) || []).length);

ui.finderOnStatus({ phase: "off", seq: 1, note: "" });
assert.match(body.innerHTML, /Never touch/);
assert.match(body.innerHTML, /reset or lamp channel/);

// Typed text stays when an error is shown.
inputs.finderAvoid = { id: "finderAvoid", value: "17, 200-" };
ui.finderOnError("<b>bad</b>");
assert.match(body.innerHTML, /&lt;b>bad/);
assert.equal(inputs.finderAvoid.value, "17, 200-");

ui.finderOnStatus({ phase: "search", seq: 2, note: "", universe: 1, found: 0, back: false, step: "block", up: [1, 128], left: 0 });
assert.match(body.innerHTML, /anything light up/);
// Yes/No waits until the light of the question before has faded out.
const fade = Number(py.match(/FADE_SEC = ([\d.]+)/)[1]) * 1000;
assert.equal((body.innerHTML.match(/<button[^>]* disabled onclick="finderAct\('answer'/g) || []).length, 2);
assert.ok(timers.at(-1).ms >= fade + 100);
timers.at(-1).run();
assert.equal(answers[0].disabled, false);
assert.doesNotMatch(body.innerHTML, /bad/);
ui.finderAct("answer", { yes: true });
assert.deepEqual(sent.pop(), { type: "finder", action: "answer", seq: 2, yes: true });

// The same question again does not redraw (a slider being dragged stays).
body.innerHTML = "kept";
ui.finderOnStatus({ phase: "search", seq: 2, note: "", universe: 1, found: 0, back: false, step: "block", up: [1, 128], left: 0 });
assert.equal(body.innerHTML, "kept");

ui.finderOnStatus({ phase: "identify", seq: 3, note: "", universe: 1, found: 0, back: true, channel: 10, value: null,
  lit: [10, 11], first: 10, width: 1, channels: [[10, "dimmer", null], [12, "shutter", 40]] });
assert.match(body.innerHTML, /Channel 10 is moving/);
assert.match(body.innerHTML, /12 Shutter at 40/);

// Placing: nearest bar, once per light, then the engine is told.
assert.equal(ui.finderStageClick({ button: 0, x: 500, y: 100 }), false);
ui.finderUi.name = "Par";
const place = { phase: "place", seq: 4, note: "", universe: 2, found: 0, back: false, type: "PAR", start: 10, width: 7 };
ui.finderOnStatus(place);
assert.equal(elements.stageWrap.classList["finder-placing"], true);
assert.equal(ui.finderStageClick({ button: 0, x: 500, y: 460 }), true);
ui.finderStageClick({ button: 0, x: 500, y: 460 });
assert.equal(state.fixtures.length, 1);
const { id, ...fx } = state.fixtures[0];
assert.deepEqual(fx, { label: "Par 1", universe: 2, start_addr: 10, mode: "PAR", truss_id: "b", x: 0.5, y: 0.8, audio_sync: true });
assert.deepEqual(calls, ["undo", "commit"]);
assert.deepEqual(sent.splice(0), [{ type: "finder", action: "placed", seq: 4 }]);

// Another side tab open: clicks work the stage as before.
elements["sidePane-find"].hidden = true;
ui.finderOnStatus({ ...place, seq: 5, found: 1, start: 17 });
assert.equal(ui.finderStageClick({ button: 0, x: 500, y: 100 }), false);
elements["sidePane-find"].hidden = false;
ui.finderPlaceOnBar();
assert.equal(state.fixtures[1].truss_id, "b");
assert.equal(state.fixtures[1].label, "Par 2");

// 3D: looking from the hall at the front bar, with the back bar behind it.
const look = (from, to) => {
  const d = [0, 1, 2].map((i) => to[i] - from[i]);
  const n = Math.hypot(...d);
  return { origin: { x: from[0], y: from[1], z: from[2] }, direction: { x: d[0] / n, y: d[1] / n, z: d[2] / n } };
};
let spot = ui.finderRoomSpot(look([0, 2, 25], [2, 5.4, 8]));
assert.deepEqual([spot.truss.id, spot.x], ["b", 0.7]);
spot = ui.finderRoomSpot(look([0, 2, 25], [-3, 5.4, 2]));
assert.deepEqual([spot.truss.id, spot.x], ["a", 0.2]);

connected = false;
ui.finderAct("stop");
assert.match(body.innerHTML, /Not connected/);
console.log("Find lights passed");
