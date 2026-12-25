/*
 * Client-side Audio tab tests. Runs the REAL helpers extracted from
 * static/index.html under plain Node: the wash-dimmer formula used by the
 * Output scope must match app.py's wash look, and the Response preview must
 * react to the envelope settings in the right direction.
 *
 * Run: node tests/js/test_client_audio.js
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

// eslint-disable-next-line no-new-func
const lib = new Function(
  ["audClamp", "audShapeCurve", "audWashLevel", "audSimulate"].map(extractFunction).join("\n") +
  "\nreturn { audClamp, audShapeCurve, audWashLevel, audSimulate };"
)();

// eslint-disable-next-line no-new-func
const eq = new Function(
  "const EQ_SHAPES = [\"sharp\", \"soft\", \"smooth\"];\n" +
  ["eqShapeOf", "eqShapeTiming", "eqBlur"].map(extractFunction).join("\n") +
  "\nreturn { eqShapeOf, eqShapeTiming, eqBlur };"
)();

let failures = 0;
function check(name, ok) {
  if (!ok) {
    failures++;
    console.error(`FAIL: ${name}`);
  }
}
const near = (a, b, eps = 1e-9) => Math.abs(a - b) < eps;

// Mirrors app.py fixture look: low + lift * (high - low), times presence.
const base = { min_brightness: 0.30, max_brightness: 0.72, kick_boost: 0.35, audio_mode: "full" };
check("full mode formula", near(lib.audWashLevel(0.5, 0.8, 1, base), 0.30 + Math.min(1, 0.5 * 0.45 + 0.8 * 0.35) * 0.42));
check("bass_pulse formula", near(
  lib.audWashLevel(0.5, 0.8, 1, { ...base, audio_mode: "bass_pulse" }),
  0.30 + Math.min(1, 0.8 * 0.35 * 1.6 + 0.5 * 0.25) * 0.42
));
check("presence scales output", near(lib.audWashLevel(0.5, 0.8, 0.5, base), lib.audWashLevel(0.5, 0.8, 1, base) * 0.5));
check("silence sits at base glow", near(lib.audWashLevel(0, 0, 1, base), 0.30));
check("max is at least base + 5%", near(lib.audWashLevel(1, 1, 1, { ...base, min_brightness: 0.6, max_brightness: 0.2 }), 0.6 + 0.8 * 0.05));

// Spectrum shape: sharp is raw and instant, smooth spreads more than soft.
check("unknown shape falls back to soft", eq.eqShapeOf("blobby") === "soft" && eq.eqShapeOf(null) === "soft");
check("sharp rises instantly but has a short release", eq.eqShapeTiming("sharp", false).attackTau === 0 && eq.eqShapeTiming("sharp", false).releaseTau > 0 && eq.eqShapeTiming("sharp", false).releaseTau < eq.eqShapeTiming("soft", false).releaseTau);
check("smooth falls slower than soft", eq.eqShapeTiming("smooth", false).releaseTau > eq.eqShapeTiming("soft", false).releaseTau);
{
  const spike = [0, 0, 0, 1, 0, 0, 0];
  const out = (shape) => eq.eqBlur(spike, new Array(spike.length).fill(0), shape);
  check("sharp is a light 1-4-1 blur", near(out("sharp")[3], 4 / 6) && near(out("sharp")[2], 1 / 6) && near(out("sharp")[1], 0));
  check("soft is the 1-2-1 blur", near(out("soft")[3], 0.5) && near(out("soft")[2], 0.25) && near(out("soft")[1], 0));
  check("smooth spreads two bins", near(out("smooth")[3], 6 / 16) && near(out("smooth")[1], 1 / 16));
}

// Curves match shape_envelope_curve.
check("cubic curve", near(lib.audShapeCurve(0.5, "cubic"), Math.pow(0.5, 1.85)));
check("log curve", near(lib.audShapeCurve(0.5, "log"), 1 - Math.pow(0.5, 2.2)));
check("exp curve is identity", near(lib.audShapeCurve(0.5, "exp"), 0.5));

// Response preview moves the right way.
const balanced = { ...base, attack_rate: 0.32, decay: 0.88, beat_decay: 0.84, peak_hold_ms: 90, decay_curve: "exp" };
const range = (cfg) => {
  const sim = lib.audSimulate(cfg);
  return { lo: Math.min(...sim.map(p => p.v)), hi: Math.max(...sim.map(p => p.v)), kicks: sim.filter(p => p.k).length, n: sim.length };
};
const r0 = range(balanced);
check("simulates about 2 s of blocks", r0.n > 80 && r0.n < 100);
check("four kicks at 120 BPM in 2 s", r0.kicks === 4);
check("stays inside base..max", r0.lo >= 0.30 - 1e-9 && r0.hi <= 0.72 + 1e-9);
check("more kick lift = higher peaks", range({ ...balanced, kick_boost: 0.8 }).hi > r0.hi);
check("longer decay = higher floor", range({ ...balanced, decay: 0.97 }).lo > r0.lo);
check("higher base glow = higher floor", range({ ...balanced, min_brightness: 0.5 }).lo > r0.lo);

// Input level, quiet cutoff, hit counts, band edges, tempo, song sections.
// eslint-disable-next-line no-new-func
const tab = new Function(
  ["audDb", "audFromDb", "audHitDelta", "audBandEdges", "audMoveEdge", "audTempo", "audDjRuns"].map(extractFunction).join("\n") +
  "\nreturn { audDb, audFromDb, audHitDelta, audBandEdges, audMoveEdge, audTempo, audDjRuns };"
)();
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const close = (a, b) => Math.abs(a - b) < 1e-6;
check("level to dB", close(tab.audDb(0.1), -20) && tab.audDb(0) === -72 && tab.audDb(null) === -72 && tab.audDb(3) === 0);
check("dB round trip", close(tab.audFromDb(tab.audDb(0.004)), 0.004));
check("new hits are counted", same(tab.audHitDelta([4, 2], [5, 2]), [1, 0]));
check("first message draws nothing", same(tab.audHitDelta(null, [900, 40]), [0, 0]));
check("engine restart draws nothing", same(tab.audHitDelta([900, 40], [0, 0]), [0, 0]));
check("an older engine sends no hits", same(tab.audHitDelta([4, 2], undefined), [0, 0]));
check("a long gap is capped", same(tab.audHitDelta([0, 0], [50, 0]), [3, 0]));

const bands = { bass_hz: [25, 150], mid_hz: [150, 2000], high_hz: [2000, 12000] };
check("four edges", same(tab.audBandEdges(bands), [25, 150, 2000, 12000]));
check("a middle edge moves both bands", same(tab.audMoveEdge(bands, 1, 120),
  { bass_hz: [25, 120], mid_hz: [120, 2000], high_hz: [2000, 12000] }));
check("the original is not changed", bands.bass_hz[1] === 150);
for (let i = 0; i < 4; i++) {
  for (const hz of [-5, 1, 26, 149, 151, 1999, 2600, 99999]) {
    const m = tab.audMoveEdge(bands, i, hz);
    check(`edge ${i} at ${hz} Hz stays usable`,
      [m.bass_hz, m.mid_hz, m.high_hz].every(([lo, hi]) => lo >= 20 && hi <= 20000 && hi >= lo * 1.25));
  }
}
const gap = { bass_hz: [30, 100], mid_hz: [300, 2000], high_hz: [3000, 9000] };
check("dragging closes a gap", same(tab.audMoveEdge(gap, 1, 200).mid_hz, [200, 2000]));

const tempo = (tap_bpm, bpm, beat_lock, ml) => tab.audTempo({ tap_bpm, bpm, beat_lock }, ml);
check("tapped tempo wins", same(tempo(99.6, 120, "locked", 121), { bpm: 99.6, lock: "tap", text: "Tapped" }));
check("then the locked clock", tempo(null, 120, "locked", 121).text === "Locked");
check("then the ML estimate", tempo(null, null, "", 121).bpm === 121);
check("else no tempo", tempo(null, null, "", null).bpm === null);

check("sections merge into blocks", same(
  tab.audDjRuns([[0, "Verse"], [250, "Verse"], [500, "Drop"], [750, "Drop"]].map(([t, section]) => ({ t, section }))),
  [{ section: "Verse", from: 0, to: 500 }, { section: "Drop", from: 500, to: 750 }]));
check("a pause splits a block", tab.audDjRuns([{ t: 0, section: "Verse" }, { t: 9000, section: "Verse" }]).length === 2);

// Every control the server config uses is still on the page.
for (const id of ["rngAttack", "rngDecay", "rngPeakHold", "selDecayCurve", "selAudioMode", "rngMinGlow",
  "rngMaxBright", "rngBeatDecay", "rngKickLift", "rngSens", "mlScenes", "mlBeatTracker", "mlBeatSource",
  "mlClassifier", "eqCanvas", "eqPeaks", "audScope", "audShape", "envelopePresets",
  "rngLightDelay", "selBandMode", "chkBeatWave", "selBeatWave", "rngBeatWaveMs", "tapBtn", "tapBpm", "tapClear",
  "rngNoiseGate", "audHits", "audEdge0", "audEdge3", "djHistory"]) {
  check(`#${id} present`, html.includes(`id="${id}"`));
}

if (failures) {
  console.error(`${failures} client audio test(s) failed`);
  process.exit(1);
}
console.log("all client audio tests passed");
