/*
 * Client-side tests for the Blender-style Value node field (input.value).
 *
 * The repo has no Playwright/browser test infrastructure, so these tests run the
 * REAL pure helpers extracted from the Node widget script under plain Node. They
 * cover the formatting (exactly 3 decimals, never "-0.000", compact extremes),
 * the typed-edit parser (empty/invalid rejected) and the scrub step rules.
 *
 * Run: node test_client_node_value.js
 */

const fs = require("fs");
const path = require("path");

const html = ["index.html", "ui/node-widgets.js"].map(file =>
  fs.readFileSync(path.join(__dirname, "..", "..", "static", file), "utf8")).join("\n");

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

// Use the same functions as the editor.
eval(extractFunction("nodeCompactValue"));
eval(extractFunction("nodeFormatValue"));
eval(extractFunction("nodeParseValue"));
eval(extractFunction("nodeValueScrubStep"));
eval(extractFunction("nodeValueScrubValue"));

let failures = 0;
function check(name, condition, detail) {
  if (condition) {
    console.log(`PASS ${name}`);
  } else {
    failures++;
    console.log(`FAIL ${name} ${detail === undefined ? "" : JSON.stringify(detail)}`);
  }
}

function formatEquals(value, expected) {
  check(`format ${JSON.stringify(value)} -> ${expected}`, nodeFormatValue(value) === expected, nodeFormatValue(value));
}

// Exactly three decimals in the normal range.
formatEquals(0, "0.000");
formatEquals(-0, "0.000");
formatEquals(1.5, "1.500");
formatEquals(-2.25, "-2.250");
formatEquals(0.125, "0.125");
formatEquals(1234.5678, "1234.568");
formatEquals(0.001, "0.001");
formatEquals(99999.999, "99999.999");

// Never show negative zero.
for (const value of [0, -0, -0.0004, -0.4, -0.0001, -1e-9]) {
  check(`never -0.000 for ${JSON.stringify(value)}`, nodeFormatValue(value) !== "-0.000", nodeFormatValue(value));
}

// Very large / very small values fall back to a compact form that fits.
check("large value is compact", /e\+?\d/.test(nodeFormatValue(1e6)), nodeFormatValue(1e6));
check("small non-zero value is compact", /e-?\d/.test(nodeFormatValue(0.0005)), nodeFormatValue(0.0005));
check("compact value stays short", nodeFormatValue(1e6).length <= 8 && nodeFormatValue(0.0005).length <= 8);

// Parse: empty and invalid are rejected (null); zero is a real value.
check("parse empty is null", nodeParseValue("") === null);
check("parse whitespace is null", nodeParseValue("   ") === null);
check("parse undefined is null", nodeParseValue(undefined) === null);
check("parse text is null", nodeParseValue("abc") === null);
check("parse Infinity is null", nodeParseValue("Infinity") === null);
check("parse zero is 0", nodeParseValue("0") === 0);
check("parse decimal", nodeParseValue("1.25") === 1.25);
check("parse negative", nodeParseValue("-3") === -3);
check("parse exponent", nodeParseValue("1e3") === 1000);
check("parse trimmed", nodeParseValue(" 2.5 ") === 2.5);

// Scrub steps: 0.01 per pixel, Shift fine, Ctrl coarse + snap to 0.1.
check("step default", nodeValueScrubStep(false, false) === 0.01);
check("step shift fine", nodeValueScrubStep(true, false) === 0.001);
check("step ctrl coarse", nodeValueScrubStep(false, true) === 0.1);
check("step ctrl wins over shift", nodeValueScrubStep(true, true) === 0.1);
check("scrub default", nodeValueScrubValue(0.5, 10, false, false) === 0.6);
check("scrub shift", Math.abs(nodeValueScrubValue(0.5, 10, true, false) - 0.51) < 1e-9);
check("scrub ctrl snaps to 0.1", nodeValueScrubValue(0.53, 1, false, true) === 0.6);

// Source wiring: the custom widget is used for input.value, it is ~150 px wide,
// the mouse path writes through nodeSetParam, and the edit uses canvas.prompt.
check(
  "input.value uses the ui_value widget",
  /entry\.type === "input\.value" && key === "value"/.test(html) && /__valueWidget = true/.test(html)
);
check("value node width constant exists", /valueNodeWidth:\s*150/.test(html));
const mouseSource = extractFunction("nodeValueWidgetMouse");
check("drag writes through nodeSetParam", /nodeSetParam\(node, "value"/.test(mouseSource));
check("drag captures the pointer (returns true)", /return true;/.test(mouseSource));
check("click under 3px opens the typed editor", /< 3/.test(mouseSource) && /nodeOpenValueEditor/.test(mouseSource));
const editorSource = extractFunction("nodeOpenValueEditor");
check("typed editor uses canvas.prompt", /nodeUi\.canvas\.prompt\("Value"/.test(editorSource));
check("invalid entry keeps the old value", /if \(parsed === null\) return;/.test(editorSource));

if (failures) {
  console.log(`${failures} failing`);
  process.exit(1);
}
console.log("all client node value tests passed");
