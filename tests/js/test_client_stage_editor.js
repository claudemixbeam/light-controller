/*
 * Stage editor client tests: rotation in the Aim math, rotating a fixed
 * light around its throw, and the live-view floor inverse.
 *
 * Run: node test_client_stage_editor.js
 */

const fs = require("fs");
const path = require("path");
const assert = require("assert");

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

// A static rig needs no repeated upload. Colour changes update the texture,
// while a wider lens must also invalidate the spatial light list.
{
  let uploads = 0, builds = 0;
  const stage = { cfg:{lamp:1}, box:{}, shared:{
    data:new Float32Array(16), lightRow:new Float32Array(16),
    tex:{set needsUpdate(value){if(value)uploads++;}},
    gridKey:"{}", grid:{nx:1,ny:1,nz:1}, cellCache:new Map(),
    cellTex:{},cellData:new Uint8Array(4)
  }};
  const upload = new Function("stage3d","stage3dReal","stage3dLightCells",
    "STAGE3D_MAX_LIGHTS","STAGE3D_CELL_LIGHTS",
    extractFunction("stage3dUpdateCells")+extractFunction("stage3dUploadLights")+";return stage3dUploadLights;")(
      stage,()=>false,()=>{builds++;return [0];},1,4);
  const vector = {x:.1,y:1,z:0};
  const lamp = {id:"a",o:vector,d:vector,ax:vector,k:.25,r0:.1,r:1,g:0,b:0,cd:10,soft:.7,cell:-1};
  upload([lamp]);
  upload([lamp]);
  assert.deepStrictEqual([uploads,builds],[1,1]);
  lamp.g=.6;
  upload([lamp]);
  assert.deepStrictEqual([uploads,builds],[2,1]);
  lamp.r0=.2;
  upload([lamp]);
  assert.deepStrictEqual([uploads,builds],[3,2]);
  upload([]);
  assert.strictEqual(stage.shared.cellData[0],255);
  for (let i=0;i<100;i++) upload([{...lamp,id:String(i)}]);
  assert.ok(stage.shared.cellCache.size <= 2);
  assert.strictEqual(stage.shared.cellData[0],0);
}

// No GPU required. The mixer must see cleared textures for empty beam passes.
{
  const calls = [];
  const uniform = {value:{set(){}}};
  const stage = {
    renderer:{setRenderTarget(){},setClearColor(){},render(scene){calls.push(scene);},clear(){calls.push("clear");}},
    camera:{updateMatrixWorld(){},getWorldDirection(){}},
    shared:{u:{uEye:uniform,uNearFar:uniform,uPixel:uniform}},
    beamRT:{width:4,height:4},washRT:{width:2,height:2},picRT:{},
    scene:"room",beamScene:"heads",washScene:"wash",
    beams:{children:[{visible:true}]},washes:{children:[{visible:false}]},
    mix:{material:{uniforms:{uEncode:{}}},render(){}}
  };
  const draw = new Function("stage3d","stage3dReal","stage3dFinish","STAGE3D_CLEAR",
    extractFunction("stage3dRender")+";return stage3dRender;")(stage,()=>false,()=>{},0);
  draw();
  assert.deepStrictEqual(calls, ["room","heads","clear"]);
  calls.length=0;
  draw();
  assert.deepStrictEqual(calls, ["room","heads"]);
  calls.length=0;
  stage.beams.children.length=0;
  stage.washes.children[0].visible=true;
  draw();
  assert.deepStrictEqual(calls, ["room","clear","wash"]);
}

// 3D and 2D both contribute to the displayed rolling frame rate.
{
  for (const renderer of ["drawStageFrame", "stage3dDraw"]) {
    assert.ok(extractFunction(renderer).includes("recordStageDraw(now,"),renderer);
  }
  const measure = new Function(`
    let stageDrawMs=0,stageDrawMsSum=0,stageDrawMsN=0,stageDrawMsMax=0;
    const stageDrawTimes=[],PERF_MODE=false;
    ${extractFunction("recordStageDraw")}
    ${extractFunction("computeAchievedFps")}
    for(let i=0;i<=60;i++) recordStageDraw(i*1000/30,2);
    return [Math.round(computeAchievedFps(2000)),stageDrawMsN,stageDrawMsSum,stageDrawMsMax];
  `);
  assert.deepStrictEqual(measure(),[30,61,122,2]);
}

function extractConst(name) {
  const start = html.indexOf(`const ${name} = {`);
  if (start < 0) throw new Error(`const ${name} not found`);
  const open = html.indexOf("{", start);
  let depth = 0;
  for (let i = open; i < html.length; i++) {
    if (html[i] === "{") depth++;
    else if (html[i] === "}") {
      depth--;
      if (depth === 0) return html.slice(start, i + 1) + ";";
    }
  }
  throw new Error(`unbalanced braces in ${name}`);
}

const names = [
  "aimClamp", "aimNumber", "aimOptionalHeight", "aimHallCfg", "aimStageDims", "aimTargetBounds",
  "aimPodiumUv", "aimOnStage", "aimFloorZ", "aimCalFor", "aimWrapDeg", "aimTrussFor", "aimTrussPlanV",
  "aimPlanFor", "aimInheritedHeight", "aimHeadHeight", "aimBytesRaw", "aimFloorPoint",
  "seWrap", "seUvToM", "seMToUv", "seClampLand", "seLandFor", "seAngleTo", "seFacing", "seSnapAngle",
  "seRotatedLand", "seSetRotation", "seDefaultLand", "fixtureFocus", "getFixtureYNorm",
  "stageFloorPoint", "stageFloorInverse", "hallFloorPoint",
  "stageToScale", "stageBarX", "stageBarU", "getTrussLeftMargin", "getTrussSpanX", "getFixtureScreenX",
  "stageFixedAim", "stageLensHalo", "stageFloorFade", "aimNearPodium", "hallPodium",
  "seFxM", "seIsFree", "seSnapX", "seNextFreeAddr", "seAddrClashes", "seNextLabel", "seOrderLR",
  "stage3dPoint", "stage3dHallFloorY", "stage3dMoverDir", "stage3dPodium", "stage3dDeckRect", "seRoom", "stage3dRoomBox", "stage3dHit", "stage3dBeam", "stage3dLight", "stage3dProfile", "stage3dLitAt", "stage3dMeter", "stage3dBeamExtras", "stage3dCellGrid", "stage3dLightCells", "stage3dBeamReach", "stage3dFlyMix", "stage3dGoodView", "stage3dClusterSpots", "stage3dProbeRange", "stage3dFrameInterval", "stage3dAdaptScale"
];
const src = [
  extractConst("AIM_HALL_DEFAULTS"), extractConst("AIM_CONFIG_DEFAULTS"), extractConst("AIM_CAL_DEFAULTS"), extractConst("STAGE3D_ADAPT"),
  "const AIM_PLAN_U_MIN = -6; const AIM_PLAN_U_MAX = 7; const AIM_PLAN_V_MAX = 40;",
  "function isDimmerMode(mode) { return mode === 'DIMMER'; }",
  "function getChannelFootprint(mode) { return mode === 'LEDPAR' ? 8 : mode === 'MOVING' ? 7 : 1; }",
  "const STAGE_VH = 600; const stageFixedAngles = new Map(); const STAGE3D_BEAM_HALF_DEG = 2.5; const STAGE3D_MAX_FPS = 60; const STAGE3D_IDLE_FPS = 12; const STAGE3D_WALL_H = 9; const STAGE3D_SPOT_CD = 22; const STAGE3D_BEAM_REACH = 40;",
  ...names.map(extractFunction)
].join("\n");

const state = {
  trusses: [{ id: "back", label: "Back", y: 0.1, depth_m: 0.8 }, { id: "foh", label: "FOH", y: 0.5, depth_m: 9 }],
  fixtures: []
};
const stageEdit = { pick: null };
let stageBackdrop = "plain";
function isMoverMode(mode) { return mode === "MOVING"; }

const env = new Function("state", "stageEdit", "isMoverMode", "getStageBackdrop", `
  let stageBackdrop = getStageBackdrop();
  ${src}
  const aimUi = { cfg: { ...AIM_CONFIG_DEFAULTS, hall: { ...AIM_HALL_DEFAULTS, enabled: true } } };
  return { aimUi, ${names.join(", ")}, setBackdrop(v) { stageBackdrop = v; } };
`)(state, stageEdit, isMoverMode, () => stageBackdrop);

let passed = 0;
function test(name, fn) {
  fn();
  passed++;
  console.log(`ok - ${name}`);
}
const near = (a, b, eps, msg) => assert.ok(Math.abs(a - b) <= eps, `${msg}: ${a} vs ${b}`);

const mover = (extra = {}) => ({ id: "m", label: "Beam", mode: "MOVING", truss_id: "back", x: 0.3, ...extra });
const par = (extra = {}) => ({ id: "p", label: "Par", mode: "LEDPAR", truss_id: "foh", x: 0.4, ...extra });

test("rotation 0 keeps the old pan", () => {
  const a = env.aimBytesRaw(mover(), { u: 0.7, v: 0.8 }, 0);
  const b = env.aimBytesRaw(mover({ rotation_deg: 0 }), { u: 0.7, v: 0.8 }, 0);
  assert.deepStrictEqual(a, b);
});

test("rotation shifts pan by its angle", () => {
  const a = env.aimBytesRaw(mover(), { u: 0.7, v: 0.8 }, 0);
  const b = env.aimBytesRaw(mover({ rotation_deg: 30 }), { u: 0.7, v: 0.8 }, 0);
  near(a.pan - b.pan, 30 / (540 / 255), 1e-9, "pan offset");
  near(a.tilt, b.tilt, 1e-9, "tilt");
});

test("rotated head round-trips through aimFloorPoint", () => {
  for (const rot of [-150, -45, 0, 60, 179]) {
    const fx = mover({ rotation_deg: rot });
    const raw = env.aimBytesRaw(fx, { u: 0.55, v: 0.7 }, 0);
    const hit = env.aimFloorPoint(fx, raw.pan, raw.tilt);
    near(hit.u, 0.55, 0.01, `u at ${rot}`);
    near(hit.v, 0.7, 0.01, `v at ${rot}`);
  }
});

test("turning a fixed light keeps its throw", () => {
  const fx = par({ land: { u: 0.4, v: 1.2 } });
  const head = env.seUvToM(env.aimPlanFor(fx).u, env.aimPlanFor(fx).v);
  const before = env.seUvToM(fx.land.u, fx.land.v);
  const dist = Math.hypot(before.xm - head.xm, before.zm - head.zm);
  env.seSetRotation(fx, env.seFacing(fx) + 45);
  const after = env.seUvToM(fx.land.u, fx.land.v);
  near(Math.hypot(after.xm - head.xm, after.zm - head.zm), dist, 0.01, "throw");
  near(env.seFacing(fx), fx.rotation_deg, 0.2, "facing follows land");
});

test("turning a mover changes its mount, not its landing", () => {
  const fx = mover({ land: { u: 0.5, v: 0.5 } });
  env.seSetRotation(fx, 200);
  assert.strictEqual(fx.rotation_deg, -160);
  assert.deepStrictEqual(fx.land, { u: 0.5, v: 0.5 });
});

test("live view click maps back to the floor point", () => {
  for (const backdrop of ["plain", "hall"]) {
    env.setBackdrop(backdrop);
    for (const [u, v] of [[0.2, 0.3], [0.5, 0.9], [0.8, 1.4], [-0.3, 2.0]]) {
      const p = env.stageFloorPoint(u, v, 1200, 600);
      const back = env.stageFloorInverse(p.x, p.y, 1200, 600);
      const again = env.stageFloorPoint(back.u, back.v, 1200, 600);
      near(again.x, p.x, 1.5, `${backdrop} x`);
      near(again.y, p.y, 1.5, `${backdrop} y`);
    }
  }
});

test("hall view to scale: fixed lights lean the same way as in the plan", () => {
  env.setBackdrop("hall");
  const W = 1200;
  const H = 600;
  const truss = state.trusses[1];
  state.fixtures = [];
  const cases = [
    par({ id: "a", x: 0.2, land: { u: -0.3, v: 1.4 } }),   // far left, like a podium light
    par({ id: "b", x: 0.5, land: { u: 0.5, v: 1.0 } }),    // straight back to the stage
    par({ id: "c", x: 0.8, land: { u: 1.1, v: 1.6 } }),    // right
    par({ id: "d", x: 0.7 })                               // default landing
  ];
  state.fixtures = cases;
  for (const fx of cases) {
    const head = env.seUvToM(env.aimPlanFor(fx).u, env.aimPlanFor(fx).v);
    const land = env.seLandFor(fx, false) || env.seDefaultLand(fx);
    const to = env.seUvToM(land.u, land.v);
    const planDx = to.xm - head.xm;
    const cx = env.getFixtureScreenX(fx, W);
    const aim = env.stageFixedAim(fx, cx, truss.y * H, W, H);
    if (Math.abs(planDx) < 0.05) near(aim.angle, 0, 0.03, `${fx.id} straight`);
    else assert.strictEqual(Math.sign(aim.angle), Math.sign(planDx), `${fx.id} leans ${planDx}`);
  }
  // Lights sit at their plan u on the bar, and dragging maps back.
  for (const fx of cases) {
    const x = env.getFixtureScreenX(fx, W);
    near(env.stageBarU(truss, x, W), fx.x, 1e-9, `${fx.id} u round-trip`);
  }
  state.fixtures = [];
  env.setBackdrop("plain");
});

test("3D beams land where the plan says", () => {
  // Moving head: the 3D ray meets the floor at aimFloorPoint's spot.
  for (const rot of [0, 45, -120]) {
    const fx = mover({ rotation_deg: rot });
    const raw = env.aimBytesRaw(fx, { u: 0.65, v: 0.7 }, 0);
    const beam = env.stage3dBeam(fx, raw.pan, raw.tilt);
    const spot = env.aimFloorPoint(fx, raw.pan, raw.tilt);
    const want = env.stage3dPoint(spot.u, spot.v, 0);
    assert.ok(beam.floor, "mover hits the floor");
    near(beam.end.x, want.x, 0.05, `mover x at ${rot}`);
    near(beam.end.z, want.z, 0.05, `mover z at ${rot}`);
    near(beam.end.y, 0, 1e-6, "on the deck");
  }
  // Fixed light: aimed at its stage editor landing, on the hall floor.
  const fx = par({ land: { u: 0.3, v: 1.3 } });
  const beam = env.stage3dBeam(fx, 0, 0);
  const want = env.stage3dPoint(0.3, 1.3, -1);
  near(beam.end.x, want.x, 1e-6, "par x");
  near(beam.end.z, want.z, 1e-6, "par z");
  near(beam.end.y, -1, 1e-6, "hall floor below the deck");
  // Tilted up into the air: no floor, beam still drawn.
  const up = env.stage3dHit({ x: 0, y: 4, z: 3 }, { x: 0, y: 0.5, z: Math.sqrt(0.75) });
  assert.strictEqual(up.floor, false);
});

test("3D beams land on the podium, the deck and the hall floor", () => {
  // Default hall: deck 8 x 6 m, 1 m high; podium 1.4 m at x -5.5, z 7.5.
  const pod = env.stage3dPodium();
  near(pod.top, 0.4, 1e-9, "podium top 0.4 m above the deck");
  // Straight down onto the podium top: lands there, not on the floor below.
  const onPod = env.stage3dHit({ x: pod.x, y: 6, z: pod.z }, { x: 0, y: -1, z: 0 });
  assert.strictEqual(onPod.surface, "podium");
  near(onPod.end.y, 0.4, 1e-9, "on the podium top");
  // A fixed light aimed at the podium ends on it.
  const pu = env.aimPodiumUv();
  const fx = par({ land: { u: pu.u, v: pu.v } });
  const beam = env.stage3dBeam(fx, 0, 0);
  assert.strictEqual(beam.surface, "podium");
  near(beam.end.y, 0.4, 1e-6, "podium aim lands on top");
  const mid = env.stage3dHit({ x: 0, y: 6, z: 3 }, { x: 0, y: -1, z: 0 });
  assert.strictEqual(mid.surface, "deck");
  // Past the edge altogether: on the hall floor.
  const off = env.stage3dHit({ x: 0, y: 6, z: 7 }, { x: 0, y: -1, z: 0 });
  assert.strictEqual(off.surface, "floor");
});

test("3D beams stop at the side walls", () => {
  const box = env.stage3dRoomBox();
  assert.ok(box.walls);
  near(box.x1, 8, 1e-9, "16 m hall");
  const s = Math.SQRT1_2;
  for (const side of [-1, 1]) {
    // 45 degrees outwards from 4 m above the deck, 3 m from the wall.
    const o = { x: side * 5, y: 4, z: 8 };
    const d = { x: side * s, y: -s, z: 0 };
    const hit = env.stage3dHit(o, d);
    assert.strictEqual(hit.surface, "wall");
    assert.strictEqual(hit.floor, false);
    near(hit.end.x, side * 8, 1e-9, "ends on the wall");
    near(hit.end.y, 1, 1e-9, "3 m down");
    // The floor landing it would have had, behind the wall.
    assert.strictEqual(hit.land.surface, "floor");
    near(hit.land.end.y, -1, 1e-9, "hall floor");
    near(hit.land.end.x, side * 10, 1e-9, "behind the wall");
  }
  // Aimed up: the ceiling stops it, 9 m above the hall floor.
  const up = env.stage3dHit({ x: 0, y: 4, z: 3 }, { x: 0, y: 1, z: 0 });
  assert.strictEqual(up.surface, "ceiling");
  near(up.end.y, 8, 1e-9, "ceiling height");
  // Hall off: no side walls, the beam goes on to the floor.
  env.aimUi.cfg.hall.enabled = false;
  const open = env.stage3dHit({ x: 5, y: 9, z: 3 }, { x: s, y: -s, z: 0 });
  assert.strictEqual(open.surface, "deck");
  near(open.end.x, 14, 1e-9, "past where the wall was");
  env.aimUi.cfg.hall.enabled = true;
});

const white = { r: 255, g: 255, b: 255 };
const lamp = (o, d, half = 14, extra) => env.stage3dLight({ o, d, half }, white, extra);
const UP = { x: 0, y: 1, z: 0 };
const DOWN = { x: 0, y: -1, z: 0 };

test("3D light falls off, stays in its cone and is blocked by the deck", () => {
  const deck = env.stage3dDeckRect();
  const l = lamp({ x: 0, y: 4, z: 3 }, DOWN);
  const at = (p, n = UP) => env.stage3dLitAt(p, n, [l], deck, null);
  const centre = at({ x: 0, y: 0, z: 3 });
  assert.ok(centre > 0);
  near(at({ x: 0, y: 2, z: 3 }) / centre, 4, 1e-6, "half the distance, four times the light");
  assert.strictEqual(at({ x: 3, y: 0, z: 3 }), 0, "outside the cone");
  assert.strictEqual(at({ x: 0, y: 0, z: 3 }, DOWN), 0, "a face turned away");
  assert.strictEqual(at({ x: 0, y: -1, z: 3 }), 0, "under the deck");
  // Past the front edge (z 6) the same cone reaches the hall floor.
  const edge = lamp({ x: 0, y: 4, z: 5.8 }, DOWN);
  assert.ok(env.stage3dLitAt({ x: 0, y: -1, z: 6.6 }, UP, [edge], deck, null) > 0, "floor in front of the stage");
  assert.strictEqual(env.stage3dLitAt({ x: 0, y: -1, z: 5.5 }, UP, [edge], deck, null), 0, "not the floor under it");
});

test("3D light meter tells an even stage from a patchy one", () => {
  const grid = [];
  for (let x = -3; x <= 3; x += 1.5) for (let z = 0.5; z <= 5.5; z += 1.25) grid.push(lamp({ x, y: 5, z }, DOWN, 25));
  const even = env.stage3dMeter(grid);
  const patchy = env.stage3dMeter([lamp({ x: 0, y: 5, z: 3 }, DOWN, 10)]);
  assert.ok(even.even > 0.5, `even stage reads ${even.even}`);
  assert.ok(patchy.even < 0.05, `one spot reads ${patchy.even}`);
  assert.ok(even.faces < 0.25, `top light leaves faces dim: ${even.faces}`);
  const s = Math.SQRT1_2;
  const front = env.stage3dMeter([...grid, lamp({ x: 0, y: 6, z: 8 }, { x: 0, y: -s, z: -s }, 25)]);
  assert.ok(front.faces > even.faces * 1.5, `a front light lifts them: ${front.faces}`);
  const dark = env.stage3dMeter([]);
  assert.strictEqual(dark.avg, 0);
  assert.ok(dark.top > 0 && Number.isFinite(dark.faces));
});

test("3D light lists never miss a light that reaches a cell", () => {
  const box = env.stage3dRoomBox();
  const g = env.stage3dCellGrid(box);
  near(g.nx * g.sx, box.x1 - box.x0, 1e-9, "covers the width");
  const s = Math.SQRT1_2;
  for (const l of [lamp({ x: 0, y: 5, z: 3 }, DOWN), lamp({ x: 3, y: 5, z: 9 }, { x: -s, y: -s, z: 0 }, 5), lamp({ x: -2, y: 4, z: 1 }, { x: 0, y: 0, z: 1 }, 2.5)]) {
    const cells = new Set(env.stage3dLightCells(g, l));
    assert.ok(cells.size < g.nx * g.ny * g.nz * 0.6, "not simply every cell");
    let seen = 0;
    for (let i = 0; i < 20000; i++) {
      const f = (k) => ((i * k) % 1 + 1) % 1;
      const p = { x: box.x0 + f(0.7548777) * (box.x1 - box.x0), y: box.y0 + f(0.5698403) * (box.y1 - box.y0), z: box.z0 + f(0.3819661) * (box.z1 - box.z0) };
      const v = { x: p.x - l.o.x, y: p.y - l.o.y, z: p.z - l.o.z };
      const along = v.x * l.d.x + v.y * l.d.y + v.z * l.d.z;
      if (along <= 0) continue;
      const off = Math.sqrt(Math.max(0, v.x ** 2 + v.y ** 2 + v.z ** 2 - along ** 2));
      if (off >= l.r0 + l.k * along) continue;
      seen++;
      const cell = Math.floor((p.x - g.x0) / g.sx) + Math.floor((p.z - g.z0) / g.sz) * g.nx + Math.floor((p.y - g.y0) / g.sy) * g.nx * g.nz;
      assert.ok(cells.has(cell), `cell ${cell} is on the list`);
    }
    assert.ok(seen > 5, "the check met the beam");
  }
});

test("3D beams are drawn just past where they leave the room", () => {
  const box = env.stage3dRoomBox();
  const down = env.stage3dBeamReach(lamp({ x: 0, y: 5, z: 3 }, DOWN), box);
  near(down, 6.3, 0.02, "5 m above the deck, floor 1 m lower");
  const slant = lamp({ x: 0, y: 5, z: 3 }, { x: Math.SQRT1_2, y: -Math.SQRT1_2, z: 0 }, 14);
  assert.ok(env.stage3dBeamReach(slant, box) > 6 * Math.SQRT2, "a slanted cone's far rim is covered");
});

test("3D gobo, prism, frost and shutter come from the live channels", () => {
  const names = ["Colour", "Shutter", "Dimmer", "Gobo", "Prism1", "Prism Rot", "Effect", "Effect Rot", "Colour Macro", "Frost"];
  const holds = [[0, 0], [1, 255]];
  const read = (ch) => env.stage3dBeamExtras(names, holds, (i) => ch[i]);
  assert.deepStrictEqual(read({}), { cell: -1, rot: 0, soft: 0.35, widen: 1, closed: false }, "nothing known: plain open beam");
  assert.strictEqual(read({ 1: 0 }).closed, true, "shutter at 0");
  assert.strictEqual(read({ 1: 255, 3: 40 }).cell, 1, "gobo by value");
  assert.strictEqual(read({ 3: 40, 4: 200 }).cell, 9, "the same gobo through the prism");
  assert.ok(read({ 9: 255 }).soft > 0.9 && read({ 9: 255, 3: 40 }).cell === -1, "frost softens and hides the gobo");
  // A par whose shutter is open at 0 never reads as closed.
  assert.strictEqual(env.stage3dBeamExtras(["Dimmer", "Shutter"], [[1, 0]], () => 0).closed, false);
});

test("3D camera eases between views and rejects a broken saved one", () => {
  assert.deepStrictEqual(env.stage3dFlyMix([0, 0, 0], [2, 4, 6], 0), [0, 0, 0]);
  assert.deepStrictEqual(env.stage3dFlyMix([0, 0, 0], [2, 4, 6], 0.5), [1, 2, 3]);
  assert.deepStrictEqual(env.stage3dFlyMix([0, 0, 0], [2, 4, 6], 1), [2, 4, 6]);
  assert.ok(env.stage3dGoodView({ pos: [1, 2, 3], target: [0, 0, 0] }));
  for (const bad of [null, {}, { pos: [1, 2], target: [0, 0, 0] }, { pos: [1, null, 3], target: [0, 0, 0] }]) assert.ok(!env.stage3dGoodView(bad));
});

test("3D frame rate stays inside the GPU budget", () => {
  near(env.stage3dFrameInterval(30, true), 1000 / 30, 1e-9, "busy: the target");
  near(env.stage3dFrameInterval("max", true), 1000 / 60, 1e-9, "display rate capped at 60");
  near(env.stage3dFrameInterval(240, true), 1000 / 60, 1e-9, "custom high capped at 60");
  near(env.stage3dFrameInterval(30, false), 1000 / 12, 1e-9, "idle haze slows down");
  near(env.stage3dFrameInterval(5, false), 1000 / 5, 1e-9, "a lower target wins");
});

test("3D render scale settles instead of flickering", () => {
  // GPU cost grows with pixels: at full scale a frame takes costMs.
  const run = (costMs, frames = 20000) => {
    const st = { scale: 1 };
    let now = 0;
    let changes = 0;
    let last = 1;
    for (let i = 0; i < frames; i++) {
      const want = 1000 / 30;
      const gpu = costMs * st.scale * st.scale;
      const gap = Math.max(want, Math.ceil(gpu / 16.67) * 16.67);  // 60 Hz vsync
      now += gap;
      env.stage3dAdaptScale(st, now, 3, gap, want);
      if (st.scale !== last) { changes++; last = st.scale; }
    }
    return { st, changes, minutes: now / 60000 };
  };
  const fast = run(20);
  assert.strictEqual(fast.st.scale, 1, "fast GPU keeps full resolution");
  assert.strictEqual(fast.changes, 0);
  for (const cost of [40, 50, 70]) {
    const slow = run(cost);
    assert.ok(slow.st.scale < 1, `slow GPU (${cost} ms) drops resolution`);
    // The old rule flipped ~3 times a second (visible flicker).
    assert.ok(slow.changes / slow.minutes < 2, `${cost} ms: ${slow.changes} changes in ${slow.minutes.toFixed(1)} min`);
  }
});

test("Bounce lamps carry the whole rig's light", () => {
  const beam = (x, z, intensity, r = 255) => ({ end: { x, y: 0, z }, intensity, r, g: 0, b: 0 });
  const beams = [];
  for (let i = 0; i < 40; i++) beams.push(beam((i % 10) - 5, Math.floor(i / 10) * 2, 0.5 + (i % 3) * 0.2));
  beams.push(beam(0, 0, 0));  // off: ignored
  const clusters = env.stage3dClusterSpots(beams, 12);
  assert.strictEqual(clusters.length, 12);
  const total = beams.reduce((sum, b) => sum + b.intensity, 0);
  near(clusters.reduce((sum, c) => sum + c.total, 0), total, 1e-9, "light kept");
  for (const c of clusters) near(c.r, 255, 1e-9, "colour averaged");
  // Seeds spread out: no two closer than the minimum while room allows.
  const seeds = clusters.map((c) => c.seed.end);
  let minGap = Infinity;
  for (let i = 0; i < seeds.length; i++) for (let j = i + 1; j < seeds.length; j++) {
    minGap = Math.min(minGap, Math.hypot(seeds[i].x - seeds[j].x, seeds[i].z - seeds[j].z));
  }
  assert.ok(minGap >= 1.6, `seeds ${minGap} m apart`);
  assert.deepStrictEqual(env.stage3dClusterSpots([beam(0, 0, 0)], 12), []);
});

test("bounce probes refresh in slices that cover the whole grid", () => {
  const total = 240;
  const seen = new Array(total).fill(0);
  let cursor = 0;
  for (let frame = 0; frame < 15; frame++) {
    const r = env.stage3dProbeRange(cursor, total, 16);
    assert.ok(r.count > 0 && r.start + r.count <= total, "range inside the grid");
    for (let i = r.start; i < r.start + r.count; i++) seen[i]++;
    cursor = r.next;
  }
  assert.ok(seen.every((n) => n === 1), "every probe once per 15 frames");
  assert.strictEqual(cursor, 0, "wraps to the start");
  const tail = env.stage3dProbeRange(235, total, 16);
  assert.deepStrictEqual([tail.start, tail.count, tail.next], [235, 5, 0], "last slice stops at the end");
});

test("next free address fills the first gap that fits", () => {
  state.fixtures = [
    { id: "a", universe: 1, start_addr: 1, mode: "LEDPAR" },
    { id: "b", universe: 1, start_addr: 12, mode: "LEDPAR" },
    { id: "c", universe: 2, start_addr: 1, mode: "LEDPAR" }
  ];
  assert.strictEqual(env.seNextFreeAddr(1, 1), 9, "1ch fits in 9-11");
  assert.strictEqual(env.seNextFreeAddr(1, 8), 20, "8ch does not fit in 9-11");
  assert.strictEqual(env.seNextFreeAddr(1, 3, [{ universe: 1, start_addr: 9, mode: "DIMMER" }]), 20, "pending copies count");
  assert.strictEqual(env.seNextFreeAddr(3, 8), 1, "empty universe");
  state.fixtures = [];
});

test("address clashes only within a universe", () => {
  state.fixtures = [
    { id: "a", label: "A", universe: 1, start_addr: 1, mode: "LEDPAR" },
    { id: "b", label: "B", universe: 1, start_addr: 8, mode: "LEDPAR" },
    { id: "c", label: "C", universe: 1, start_addr: 16, mode: "LEDPAR" },
    { id: "d", label: "D", universe: 2, start_addr: 1, mode: "LEDPAR" }
  ];
  const clash = env.seAddrClashes();
  assert.deepStrictEqual([...clash.keys()].sort(), ["a", "b"]);
  assert.strictEqual(clash.get("a").label, "B");
  state.fixtures = [];
});

test("copied lights get the next number in their series", () => {
  assert.strictEqual(env.seNextLabel("FOH1 7", ["FOH1 1", "FOH1 7", "FOH1 18", "Back 3"]), "FOH1 19");
  assert.strictEqual(env.seNextLabel("Spot", ["Spot"]), "Spot 1");
});

test("snap finds the centre, a column and the mirror spot", () => {
  state.fixtures = [par({ id: "o", label: "Other", truss_id: "back", x: 0.75 })];
  const W = env.aimStageDims().W;
  const xm = (0.75 - 0.5) * W;
  const skip = new Set(["p"]);
  near(env.seSnapX(0.05, 9, skip, 40).x, 0, 1e-9, "centre");
  near(env.seSnapX(xm + 0.08, 9, skip, 40).x, xm, 1e-9, "column");
  const m = env.seSnapX(-xm - 0.1, 9, skip, 40);
  near(m.x, -xm, 1e-9, "mirror");
  assert.ok(m.guides.some((g) => /mirror of Other/.test(g.text || "")), "mirror guide");
  near(env.seSnapX(1.234, 9, skip, 40).x, 1.2, 1e-9, "grid");
  state.fixtures = [];
});

test("lens halo follows the tilted body, not straight down", () => {
  // Straight down: halo right under the bar, at each body's lens.
  near(env.stageLensHalo("LEDPAR", 0).x, 0, 1e-9, "par x");
  near(env.stageLensHalo("LEDPAR", 0).y, 19, 1e-9, "par y");
  near(env.stageLensHalo("DIMMER", 0).y, 27, 1e-9, "dimmer y");
  near(env.stageLensHalo("MOVING", 0).y, 28, 1e-9, "mover y");
  for (const mode of ["LEDPAR", "DIMMER", "MOVING"]) {
    for (const a of [-1.0, -0.5, 0.4, 1.1]) {
      const h = env.stageLensHalo(mode, a);
      // Leans the same way as the body/beam, and stays on the lens radius.
      assert.strictEqual(Math.sign(h.x), Math.sign(a), `${mode} ${a} side`);
      const pivotY = mode === "MOVING" ? 16 : 0;
      const len = mode === "MOVING" ? 12 : mode === "DIMMER" ? 27 : 19;
      near(Math.atan2(h.x, h.y - pivotY), a, 1e-9, `${mode} ${a} on body axis`);
      near(Math.hypot(h.x, h.y - pivotY), len, 1e-9, `${mode} ${a} radius`);
    }
  }
});

test("patch order runs back bar first, left to right", () => {
  state.fixtures = [
    par({ id: "f2", truss_id: "foh", x: 0.2 }),
    par({ id: "b2", truss_id: "back", x: 0.8 }),
    par({ id: "b1", truss_id: "back", x: 0.1 })
  ];
  assert.deepStrictEqual(env.seOrderLR(state.fixtures).map((f) => f.id), ["b1", "b2", "f2"]);
  state.fixtures = [];
});

test("house light stays between 0 and 1, is kept, and 0 means dark", () => {
  const kept = {};
  const stage3d = { house: 0.15 };
  const set = new Function("stage3d", "localStorage", "requestStageDraw", "aimClamp", `
    const STAGE3D_HOUSE_KEY = "k"; ${extractFunction("stage3dSetHouse")} return stage3dSetHouse;
  `)(stage3d, { setItem: (k, v) => { kept[k] = v; } }, () => {}, env.aimClamp);
  for (const [value, want] of [["40", 0.4], [0, 0], [250, 1], [-5, 0]]) {
    set(value);
    assert.strictEqual(stage3d.house, want);
    assert.strictEqual(kept.k, String(want));
  }
});

test("the front view shows the stage from inside the hall", () => {
  const spec = new Function("seRoom", "stage3dHallFloorY", "stage3dPodium", `
    ${extractFunction("stage3dViewSpec")} return stage3dViewSpec;
  `)(env.seRoom, env.stage3dHallFloorY, env.stage3dPodium);
  const box = env.stage3dRoomBox();
  const deck = env.stage3dDeckRect();
  const { pos, target } = spec("front");
  assert.ok(pos[2] > deck.z1 && pos[2] < box.z1 && pos[1] < box.y1, "camera in the hall");
  // The front edge of the stage fits a 50 degree, 16:10 picture.
  const wide = Math.tan((25 * Math.PI) / 180) * 1.6 * Math.hypot(pos[1], pos[2] - deck.z1);
  assert.ok(wide > deck.x1, `stage edge ${deck.x1} inside ${wide}`);
  assert.ok(target[2] > deck.z0 && target[2] < deck.z1, "looks at the stage");
});

console.log(`\n${passed} passed`);
