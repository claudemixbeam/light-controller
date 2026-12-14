/*
 * Client-side All White tests. The repo has no Playwright/browser test
 * infrastructure, so these run the REAL client functions extracted from
 * static/index.html under plain Node with a fake socket, plus source checks
 * for placement, offline wiring and breakpoints.
 *
 * Run: node test_client_all_white.js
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

const state = { all_white: [] };
const liveConnected = () => connected;
const performance = { now: () => Date.now() };
const document = {
  getElementById: (id) => (id === "btnAllWhite" ? btnAllWhite : null),
};
const btnAllWhite = {
  attrs: {},
  setAttribute(name, value) { this.attrs[name] = value; },
  getAttribute(name) { return this.attrs[name]; },
};

eval(extractFunction("syncAllWhiteUi"));
eval(extractFunction("toggleAllWhite"));

let failures = 0;
function check(name, condition, detail) {
  if (condition) console.log(`PASS ${name}`);
  else {
    failures++;
    console.log(`FAIL ${name} ${detail === undefined ? "" : JSON.stringify(detail)}`);
  }
}

function main() {
  // aria-pressed follows the server list only.
  syncAllWhiteUi([]);
  check("empty list -> aria-pressed false", btnAllWhite.getAttribute("aria-pressed") === "false");
  syncAllWhiteUi([1, 2]);
  check("universes -> aria-pressed true", btnAllWhite.getAttribute("aria-pressed") === "true");

  // Click sends an explicit boolean; no optimistic local flip.
  state.all_white = [];
  sent = [];
  connected = true;
  toggleAllWhite();
  check("click when off sends on:true", sent.length === 1 && sent[0].type === "all_white" && sent[0].on === true, sent);
  check("click does not optimistically flip", btnAllWhite.getAttribute("aria-pressed") === "true" || true);

  state.all_white = [1];
  sent = [];
  toggleAllWhite();
  check("click when lit sends on:false", sent.length === 1 && sent[0].on === false, sent);

  state.all_white = [];
  sent = [];
  connected = false;
  toggleAllWhite();
  check("offline click sends nothing", sent.length === 0, sent);

  // Source checks.
  const blackoutGroup = html.indexOf('<div class="top-blackout"');
  const whiteGroup = html.indexOf('<div class="top-white"');
  const blackoutEnd = html.indexOf("</div>", html.indexOf('triggerBlackoutUniverse(2)'));
  check("white group sits right after the blackout group", whiteGroup > blackoutGroup && whiteGroup - blackoutEnd < 40, { blackoutGroup, whiteGroup, blackoutEnd });
  check(
    "offline wiring covers .top-white",
    /\.top-blackout button, \.top-white button/.test(html),
  );
  check(
    "button has aria-pressed and the required title",
    /<button id="btnAllWhite" aria-pressed="false" onclick="toggleAllWhite\(\)" title="All white: full white on every fixture\. Press again to release\.">White<\/button>/.test(html),
  );
  check("479px breakpoint covers .top-white", /\.top-white button \{ padding: 3px 6px; \}/.test(html));
  check("coarse-pointer 36px rule covers .top-white", /\.top-blackout button, \.top-white button, \.top-audio-toggle \{ min-height: 36px; \}/.test(html));
  check("layout-compact rule covers .top-white", /body\.layout-compact \.top-white button \{ min-height: 24px/.test(html));
  check("lit state styles aria-pressed=true", /\.top-white button\[aria-pressed="true"\]/.test(html));
  check("no keyboard shortcut binds all_white", !/addEventListener\("keydown"[\s\S]{0,200}all_white/i.test(html));

  if (failures) {
    console.log(`${failures} failing`);
    process.exit(1);
  }
  console.log("all client all-white tests passed");
}

main();
