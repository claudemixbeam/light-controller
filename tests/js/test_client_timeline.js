/*
 * Timeline tab: time text, grid, snapping, fitting clips, and the edit/undo flow.
 * Runs the real client functions from static/index.html under Node.
 *
 * Run: node tests/js/test_client_timeline.js
 */

const fs = require("fs");
const path = require("path");

const html = fs.readFileSync(path.join(__dirname, "..", "..", "static", "index.html"), "utf8").replace(/\r\n/g, "\n");
const start = html.indexOf("    // TIMELINE-UI-START\n");
const end = html.indexOf("    // TIMELINE-UI-END\n");
if (start < 0 || end < start) throw new Error("timeline block not found");

let failures = 0;
function check(name, condition, detail) {
  if (condition) console.log(`PASS ${name}`);
  else { failures++; console.log(`FAIL ${name} ${detail === undefined ? "" : JSON.stringify(detail)}`); }
}
const same = (name, got, want) => check(name, JSON.stringify(got) === JSON.stringify(want), { got, want });

// The whole block runs with no page: it draws nothing while another tab is open.
const sent = [];
const storage = new Map();
const healthBox = {};
let online = true;
let clock = 0;
const api = new Function("sendMsg", "storageGet", "storageSet", "document", "window", "performance", "state", "activeTab", "MODE_LOCKED",
  `${html.slice(start, end)}
   const liveConnected = true, looksEsc = text => String(text).replaceAll("<","&lt;");
   return { tl, showQuarter, showIssues, tlTimeText, tlParseTime, tlTicks, tlSnapTime, tlFit, tlResized, tlNotches, tlOnPayload, tlOnConnect, tlOnStatus, tlPos,
     tlCommit, tlUndo, tlRedo, tlSetTrackOn, rememberPlayback, savedPosition, showDesk, renderHealth, patchWarnings };`)(
  (m) => { if (online) sent.push(JSON.parse(JSON.stringify(m))); return online; },
  key => storage.get(key), (key,value) => storage.set(key,value), { getElementById: id => id==="engineHealth" ? healthBox : null, querySelector: () => null, querySelectorAll: () => [] },
  { addEventListener() {} }, { now: () => clock }, { looks: [], chasers: [] }, "stage", false);
const { tl } = api;
const patch = [{id:"A",start_addr:1},{id:"B",start_addr:3},{id:"C",start_addr:1,universe:2},{id:"D",start_addr:511}];
const warnings = api.patchWarnings(patch,[{universe:1,output:{running:true,plugin:"qlc"}}],()=>4);
same("overlap, unpatched universe, address past 512",warnings.length,3);
check("identifies conflict location",warnings[0].includes("1/3"));
const clip = (id, start_ms, length_ms, extra = {}) => ({ id, kind: "look", ref: "R", start_ms, length_ms, fade_in_ms: 0, fade_out_ms: 0, colour: "#ffffff", ...extra });

// Time text, as in the ruler, and what can be typed
same("time text", [8800, 0, 68805, 3600000].map(api.tlTimeText), ["00m08s80", "00m00s00", "01m08s81", "60m00s00"]);
same("typed times", ["00m08s80", "8.8", "8,8", "1:08.8", "2m5s", "9s5", "x", "", "-1"].map(api.tlParseTime),
  [8800, 8800, 8800, 68800, 125000, 9500, null, null, null]);
check("text and back", [0, 10, 99990, 754320].every((ms) => api.tlParseTime(api.tlTimeText(ms)) === ms));

// Grid
let grid = api.tlTicks(0, 40000, 1930, "time", 120);
same("labels every 2 s, lines every 0.4 s", [grid.minor, grid.ticks.filter((t) => t.major).slice(0, 3).map((t) => t.label)], [400, ["00m00s00", "00m02s00", "00m04s00"]]);
grid = api.tlTicks(0, 16000, 1000, "beats", 120);
same("bars at 120 BPM", grid.ticks.filter((t) => t.major).slice(0, 3).map((t) => [t.t, t.label]), [[0, "1"], [2000, "2"], [4000, "3"]]);
same("one beat between lines", grid.minor, 500);
same("beats when zoomed in", api.tlTicks(0, 2000, 1000, "beats", 120).ticks.filter((t) => t.major).map((t) => t.label), ["1", "1.2", "1.3", "1.4", "2"]);
check("never floods the page", [1, 1e3, 1e5, 1.5e7].every((b) => api.tlTicks(0, b, 1500, "time", 120).ticks.length < 400));

// Snap: a near edge beats the grid
same("snap", [api.tlSnapTime(1040, [1100], 80, 500), api.tlSnapTime(1040, [1300], 80, 500), api.tlSnapTime(-300, [], 80, 500)], [1100, 1000, 0]);

// Fit
const track = [clip("a", 1000, 1000), clip("b", 3000, 1000)];
same("fits where wanted", api.tlFit(track, 2000, 1000, null), 2000);
same("moves to the nearest gap", [api.tlFit(track, 2200, 1000, null), api.tlFit(track, 3400, 1500, null), api.tlFit(track, 100, 1000, null)], [2000, 4000, 0]);
same("ignores itself", api.tlFit(track, 1100, 1000, "a"), 1100);

// Resize
let r = api.tlResized(track, track[1], "left", 100);
same("left end stops at the clip before", [r.start_ms, r.length_ms], [2000, 2000]);
r = api.tlResized(track, clip("a", 1000, 1000), "right", 9999);
same("right end stops at the next clip", [r.start_ms, r.length_ms], [1000, 2000]);
r = api.tlResized([], clip("a", 1000, 1000, { fade_in_ms: 600, fade_out_ms: 400 }), "right", 1500);
same("fades shrink with the clip", [r.length_ms, r.fade_in_ms, r.fade_out_ms], [500, 500, 0]);
same("shortest clip", api.tlResized([], clip("a", 0, 1000), "right", 5).length_ms, 100);

// Notches
const run = { steps: [1, 2, 3, 4], beats: 1, order: "loop", sync: "music", bpm: 60 };
same("a lap is 2 s at the show's 120 BPM", api.tlNotches(run, 8000, 120), [25, 50, 75]);
same("fixed BPM keeps its own", api.tlNotches({ ...run, sync: "bpm" }, 8000, 120), [50]);
same("bounce", api.tlNotches({ ...run, order: "bounce" }, 6000, 120), [50]);
same("once ends once", api.tlNotches({ ...run, order: "once" }, 8000, 120), [25]);
same("no steps", api.tlNotches({ ...run, steps: [] }, 8000, 120), []);

// Edits, undo and echoes
const show = (level = 1, clips = []) => ({ name: "S", length_ms: 10000, loop: false, bpm: 120, tracks: [{ id: "t1", name: "Track 1", enabled: true, locked: false, level, clips }] });
const status = (state = "stopped", pos_ms = 0, mode = "edit") => ({ state, mode, pos_ms });
const payload = (rev, s, boot = "A") => ({ rev, boot, shows: ["S"], show: s, status: status() });
api.tlOnPayload(payload(5, show()));
const add = (id, at) => api.tlCommit((s) => { s.tracks[0].clips.push(clip(id, at, 500)); });
check("edit", add("x", 0) && add("y", 1000));
same("each edit names the one before", sent.map((m) => [m.type, m.rev, m.show.tracks[0].clips.length]), [["timeline_edit", 5, 1], ["timeline_edit", 6, 2]]);
api.tlOnPayload(payload(6, show(1, [clip("x", 0, 500)])));
same("the echo of the first edit does not undo the second", tl.show.tracks[0].clips.length, 2);
api.tlOnPayload(payload(7, show(0.5, [clip("x", 0, 500), clip("y", 1000, 500)])));
same("own echo keeps undo", tl.undo.length, 2);
api.tlUndo();
same("undo", [tl.show.tracks[0].clips.length, tl.rev], [1, 8]);
same("undo leaves the mixer alone", tl.show.tracks[0].level, 0.5);
api.tlRedo();
same("redo", tl.show.tracks[0].clips.length, 2);
api.tlOnPayload(payload(20, show()));
same("a change from another window clears undo", [tl.undo.length, tl.redo.length], [0, 0]);
online = false;
check("offline edits are refused", !add("z", 0) && tl.show.tracks[0].clips.length === 0 && tl.rev === 20);
online = true;
api.tlOnConnect();
api.tlOnPayload(payload(3, show(1, [clip("q", 0, 500)])));
same("after a reconnect the engine's copy wins", [tl.rev, tl.show.tracks[0].clips.length], [3, 1]);
api.tlOnStatus(status("stopped", 0, "live"));
sent.length = 0;
check("live refuses edits", !add("z", 5000) && sent.length === 0);
api.tlSetTrackOn("t1");
same("but tracks can be hidden", sent[0], { type: "timeline_track", show: "S", track: "t1", enabled: false });

// Playhead between telemetry messages
clock = 1000; api.tlOnStatus(status("playing", 4000));
clock = 1020;
same("runs on between messages", api.tlPos(), 4020);
api.tlOnStatus(status("playing", 4010));
check("a late message only steers it", Math.abs(api.tlPos() - 4019) < 0.01, api.tlPos());
api.tlOnStatus(status("playing", 9000));
same("a real jump is followed", api.tlPos(), 9000);

const parts = [];
api.tlOnPayload(payload(30,show(),"restart"));
api.rememberPlayback(status("playing",100));
api.rememberPlayback(status("playing",200));
same("position writes throttled",api.savedPosition()?.pos,100);
clock += 2100;
api.rememberPlayback(status("playing",2300));
same("current position persisted",api.savedPosition()?.pos,2300);
api.showDesk.recording = null;
api.rememberPlayback(status());
same("engine reconnect preserves interrupted position",api.savedPosition()?.pos,2300);
tl.show.length_ms++;
same("ignore position for a different length",api.savedPosition(),null);
tl.show.length_ms--;
api.rememberPlayback(status("paused",2500));
api.rememberPlayback(status());
same("normal stop clears position",api.savedPosition(),null);
storage.set("lc.position.S","broken");
same("malformed saved data ignored",api.savedPosition(),null);
api.showDesk.health = {audio_enabled:true,audio_available:true,master:0,loop_hz:44,
  health:{audio_age_ms:1200,frame:{p95:2,peak:4,late:2,budget:22},
    routes:[{universe:1,output:{plugin:"usb",running:true,error:"<port>"},input:{plugin:"artnet",live:false}}]}};
api.renderHealth();
for (const label of ["Audio samples missing","Master is at zero","no signal","2 late frames","&lt;port>","4 ms"]) {
  check("health displays "+label,healthBox.innerHTML.includes(label));
}
const decode = nibbles => nibbles.map((v,i)=>api.showQuarter(parts,16*i+v)).at(-1);
same("25 fps with 2 frames compensation", decode([0,0,5,0,0,0,0,2]), 5080);
same("30 drop at minute ten", decode([0,0,0,0,10,0,0,4]), (18000-18+2)*1001/30);
same("incomplete MTC", api.showQuarter([],0x71), null);
same("bad MTC", decode([0,0,0,4,0,0,0,2]), null);
const broken = {length_ms:500,tracks:[{name:"A",clips:[clip("x",0,600)]}],cues:[{ref:"Missing"}]};
same("check missing sources and past end",api.showIssues(broken,[]).length,3);
if (failures) { console.log(`${failures} failed`); process.exit(1); }
console.log("All timeline client tests passed");
