/*
 * Smart maker: the messages it sends and how it shows the engine's answer.
 * Runs the real client functions from static/index.html under Node.
 *
 * Run: node tests/js/test_client_smart.js
 */
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const html = fs.readFileSync(path.join(__dirname, "..", "..", "static", "index.html"), "utf8");
const start = html.indexOf("    // --- Smart maker (smart.py");
const end = html.indexOf("    // --- Built-in Looks (looks.py");
assert(start > 0 && end > start);

const els = {};
const document = { getElementById: (id) => (els[id] = els[id] || { value: "", innerHTML: "", classList: { toggle(_c, on) { els[id].err = on; } } }) };
const sent = [];
const looksEsc = (t) => String(t).replace(/</g, "&lt;");
const { smartMake, smartSet, smartOnResult } = new Function("document", "sendMsg", "looksEsc",
  html.slice(start, end) + "; return { smartMake, smartSet, smartOnResult };")(document, (m) => sent.push(m), looksEsc);
const input = document.getElementById("smartText");
const out = document.getElementById("smartMsg");

smartMake(true);
assert.equal(sent.length, 0);
assert.equal(out.err, true);
input.value = " blue back ";
smartMake(true);
assert.deepEqual(sent.pop(), { type: "smart_make", text: "blue back", go: true });
document.getElementById("smartMood").value = "party";
smartSet();
assert.deepEqual(sent.pop(), { type: "smart_set", mood: "party" });

// An answer for text that has changed since is ignored.
out.innerHTML = "";
smartOnResult({ action: "smart_check", ok: true, text: "blue", kind: "look", understood: ["x"] });
assert.equal(out.innerHTML, "");
smartOnResult({ action: "smart_check", ok: true, text: "blue back", kind: "look", understood: ["3 lights: blue"], notes: ["n"], unknown: ["<b>"] });
assert.match(out.innerHTML, /Look: 3 lights: blue/);
assert.match(out.innerHTML, /Not understood: &lt;b>/);
assert.equal(input.value, " blue back ");
smartOnResult({ action: "smart_make", ok: true, text: "blue back", kind: "chaser", name: "A", started: false, moves: true, understood: ["x"] });
assert.match(out.innerHTML, /Saved Chaser "A"/);
assert.match(out.innerHTML, /not started by themselves/);
assert.equal(input.value, "");
smartOnResult({ action: "smart_set", ok: true, made: ["Party full"], known: 2, full: 0 });
assert.match(out.innerHTML, /Made 1: Party full/);
console.log("Smart maker passed");
