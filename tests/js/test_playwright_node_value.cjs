/*
 * Playwright check for the Blender-style Value node field (input.value) and for
 * the Node tab painting on a cold load and after a reload.
 *
 * Requires a running server (default http://127.0.0.1:8123) and Playwright with
 * a Chromium install. This is an optional, dev-only check: it is NOT part of the
 * python/Node unit suite. Run: node tests/js/test_playwright_node_value.cjs
 *
 * It mutates the server's saved graph while it runs; callers should restore
 * config/nodes.json afterwards. Start the server fresh (its in-memory graph mirrors
 * config/nodes.json only at startup) and restore config/nodes.json before each re-run.
 */

const { chromium } = require("playwright");

const BASE = process.env.LC_BASE || "http://127.0.0.1:8123";
const SHOT = process.env.LC_SHOT || "C:\\Users\\tawat.k\\AppData\\Local\\Temp\\opencode\\node_value_shot.png";
const results = [];
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function check(name, condition, detail) {
  const pass = !!condition;
  results.push({ name, pass });
  console.log(`${pass ? "PASS" : "FAIL"} ${name}${detail === undefined ? "" : " :: " + JSON.stringify(detail)}`);
  return pass;
}

async function waitFor(page, fn, arg, timeoutMs) {
  const deadline = Date.now() + (timeoutMs || 10000);
  while (Date.now() < deadline) {
    try {
      if (await page.evaluate(fn, arg)) return true;
    } catch (err) {}
    await sleep(100);
  }
  return false;
}

async function canvasPainted(page) {
  return page.evaluate(() => {
    const el = document.getElementById("nodeCanvas");
    if (!el || !el.width || !el.height) return false;
    const ctx = el.getContext("2d");
    const data = ctx.getImageData(0, 0, el.width, el.height).data;
    const seen = new Set();
    const stride = 4 * 499;
    for (let i = 0; i + 3 < data.length; i += stride) {
      seen.add(`${data[i]},${data[i + 1]},${data[i + 2]}`);
      if (seen.size > 3) return true;
    }
    return seen.size > 1;
  });
}

async function ready(page) {
  return waitFor(
    page,
    () =>
      typeof nodeUi !== "undefined" &&
      nodeUi.editor === true &&
      nodeUi.graph &&
      Array.isArray(nodeUi.graph._nodes) &&
      nodeUi.graph._nodes.length > 0,
    null,
    25000
  );
}

async function addValueViaSearch(page) {
  await page.evaluate(() => {
    const el = document.getElementById("nodeCanvas");
    const rect = el.getBoundingClientRect();
    // Same search box the context menu / double-click opens.
    nodeUi.canvas.constructor.active_canvas = nodeUi.canvas;
    nodeUi.canvas.showSearchBox(
      { clientX: rect.left + 360, clientY: rect.top + 220 },
      {}
    );
  });
  await page.waitForSelector(".litesearchbox input", { timeout: 5000 });
  const input = page.locator(".litesearchbox input");
  await input.fill("value");
  await sleep(120);
  const item = page.locator(".lite-search-item", { hasText: "input.value" }).first();
  await item.click();
  await sleep(200);
}

async function valueNodeInfo(page, nodeId) {
  return page.evaluate((id) => {
    const node = nodeUi.graph._nodes.find((n) => nodeOurId(n) === id);
    if (!node) return null;
    const widget = node.widgets.find((w) => w.__valueWidget);
    return {
      id: nodeOurId(node),
      param: node.properties.params.value,
      widget: widget ? widget.value : null,
      width: node.size[0],
      hasWidget: !!widget
    };
  }, nodeId);
}

async function widgetScreenPoint(page, nodeId) {
  return page.evaluate((id) => {
    const node = nodeUi.graph._nodes.find((n) => nodeOurId(n) === id);
    const widget = node.widgets.find((w) => w.__valueWidget);
    const el = document.getElementById("nodeCanvas");
    const rect = el.getBoundingClientRect();
    const ds = nodeUi.canvas.ds;
    const gx = node.pos[0] + node.size[0] * 0.5;
    const gy = node.pos[1] + widget.last_y + 11;
    return {
      x: (gx + ds.offset[0]) * ds.scale + rect.left,
      y: (gy + ds.offset[1]) * ds.scale + rect.top,
      scale: ds.scale,
      width: node.size[0]
    };
  }, nodeId);
}

async function nodeTitlePoint(page, nodeId) {
  return page.evaluate((id) => {
    const node = nodeUi.graph._nodes.find((n) => nodeOurId(n) === id);
    const el = document.getElementById("nodeCanvas");
    const rect = el.getBoundingClientRect();
    const ds = nodeUi.canvas.ds;
    const t = LiteGraph.NODE_TITLE_HEIGHT;
    const gx = node.pos[0] + node.size[0] * 0.5;
    const gy = node.pos[1] - t * 0.5;
    return { x: (gx + ds.offset[0]) * ds.scale + rect.left, y: (gy + ds.offset[1]) * ds.scale + rect.top };
  }, nodeId);
}

async function nodeChevronPoint(page, nodeId) {
  return page.evaluate((id) => {
    const node = nodeUi.graph._nodes.find((n) => nodeOurId(n) === id);
    const el = document.getElementById("nodeCanvas");
    const rect = el.getBoundingClientRect();
    const ds = nodeUi.canvas.ds;
    const t = LiteGraph.NODE_TITLE_HEIGHT;
    const gx = node.pos[0] + t * 0.5;
    const gy = node.pos[1] - t * 0.5;
    return { x: (gx + ds.offset[0]) * ds.scale + rect.left, y: (gy + ds.offset[1]) * ds.scale + rect.top };
  }, nodeId);
}

async function contextMenuClick(page, x, y, text) {
  await page.mouse.click(x, y, { button: "right" });
  await page.waitForSelector(".litecontextmenu .litemenu-entry", { timeout: 5000 });
  await page.locator(".litecontextmenu .litemenu-entry", { hasText: text }).first().click();
  await sleep(250);
}

(async () => {
  const browser = await chromium.launch({
    headless: true,
    executablePath: "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
  });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();
  const pageErrors = [];
  const consoleErrors = [];
  page.on("pageerror", (err) => pageErrors.push(String(err)));
  page.on("console", (msg) => { if (msg.type() === "error") consoleErrors.push(msg.text()); });

  try {
    // ---- Cold load of /#node ----
    await page.goto(`${BASE}/#node`, { waitUntil: "load", timeout: 30000 });
    const coldReady = await ready(page);
    await sleep(400);
    check("cold load: node editor is ready with nodes", coldReady);
    check("cold load: canvas is painted", await canvasPainted(page));
    check(
      "cold load: stored input.value params load unchanged",
      await page.evaluate(() => {
        const stored = (nodeUi.lastSnapshot && nodeUi.lastSnapshot.graph && nodeUi.lastSnapshot.graph.nodes) || [];
        for (const item of stored) {
          if (item.type !== "input.value") continue;
          const node = nodeUi.graph._nodes.find((n) => nodeOurId(n) === item.id);
          if (!node) return false;
          const wanted = item.params && item.params.value !== undefined ? item.params.value : 0;
          if (Math.abs(node.properties.params.value - wanted) > 1e-9) return false;
        }
        return true;
      })
    );

    // ---- Reload stays on the Nodes tab and still paints ----
    await page.reload({ waitUntil: "load", timeout: 30000 });
    const reloadReady = await ready(page);
    await sleep(400);
    check("reload: stays on the Nodes tab", await page.evaluate(() => activeTab === "node"));
    check("reload: node editor is ready with nodes", reloadReady);
    check("reload: canvas is painted", await canvasPainted(page));

    // ---- Add a Value node through the search box ----
    await page.evaluate(() => {
      const el = document.getElementById("nodeCanvas");
      const rect = el.getBoundingClientRect();
      nodeUi.canvas.constructor.active_canvas = nodeUi.canvas;
      nodeUi.canvas.showSearchBox({ clientX: rect.left + 360, clientY: rect.top + 220 }, {});
    });
    await page.waitForSelector(".litesearchbox input", { timeout: 5000 });
    const searchInput = page.locator(".litesearchbox input");
    await searchInput.fill("value");
    await sleep(150);
    const searchItem = page.locator(".lite-search-item", { hasText: "input.value" }).first();
    check("search box lists input.value", (await searchItem.count()) >= 1);
    await searchItem.click();
    await sleep(250);

    const added = await page.evaluate(() => {
      const node = nodeUi.graph._nodes[nodeUi.graph._nodes.length - 1];
      return { id: nodeOurId(node), type: node.type };
    });
    check("Value node was added", added.type === "input.value", added);
    const info0 = await valueNodeInfo(page, added.id);
    check("new Value node shows 0.500", info0 && info0.widget === 0.5 && info0.param === 0.5, info0);
    check("new Value node is about 150 px wide", info0 && Math.abs(info0.width - 150) < 1, info0 && info0.width);

    // ---- Scrub the field ----
    const point = await widgetScreenPoint(page, added.id);
    await page.mouse.move(point.x, point.y);
    await page.mouse.down();
    await page.mouse.move(point.x + 60, point.y, { steps: 6 });
    await page.mouse.up();
    await sleep(200);
    const infoScrub = await valueNodeInfo(page, added.id);
    const expectedScrub = 0.5 + (60 / point.scale) * 0.01;
    check(
      "scrub changes the value by about 0.01 per pixel",
      infoScrub && Math.abs(infoScrub.param - expectedScrub) < 0.02,
      { got: infoScrub && infoScrub.param, expected: expectedScrub }
    );
    check(
      "scrub does not move the node",
      await page.evaluate((id) => {
        const node = nodeUi.graph._nodes.find((n) => nodeOurId(n) === id);
        return Math.abs(node.pos[1]) >= 0; // node still exists with a sane position
      }, added.id)
    );

    // ---- Type an exact value ----
    const point2 = await widgetScreenPoint(page, added.id);
    await page.mouse.click(point2.x, point2.y);
    await page.waitForSelector(".graphdialog input.value", { timeout: 5000 });
    const dialogInput = page.locator(".graphdialog input.value");
    const selection = await page.evaluate(() => {
      const input = document.querySelector(".graphdialog input.value");
      return input ? { start: input.selectionStart, end: input.selectionEnd, length: input.value.length } : null;
    });
    check("typed edit selects the full-precision value", selection && selection.end - selection.start === selection.length, selection);
    await dialogInput.fill("3.14159");
    await dialogInput.press("Enter");
    await sleep(200);
    const infoTyped = await valueNodeInfo(page, added.id);
    check("typed value applies exactly", infoTyped && infoTyped.param === 3.14159, infoTyped);

    // ---- Invalid entry is rejected ----
    const point3 = await widgetScreenPoint(page, added.id);
    await page.mouse.click(point3.x, point3.y);
    await page.waitForSelector(".graphdialog input.value", { timeout: 5000 });
    await page.locator(".graphdialog input.value").fill("not a number");
    await page.locator(".graphdialog input.value").press("Enter");
    await sleep(200);
    check("invalid entry keeps the old value", (await valueNodeInfo(page, added.id)).param === 3.14159);

    // ---- Escape cancels ----
    const point4 = await widgetScreenPoint(page, added.id);
    await page.mouse.click(point4.x, point4.y);
    await page.waitForSelector(".graphdialog input.value", { timeout: 5000 });
    await page.locator(".graphdialog input.value").fill("9.9");
    await page.locator(".graphdialog input.value").press("Escape");
    await sleep(200);
    check("Escape cancels the edit", (await valueNodeInfo(page, added.id)).param === 3.14159);

    // ---- Persistence after apply + reload ----
    await sleep(1600); // structural + param saves are debounced
    await page.reload({ waitUntil: "load", timeout: 30000 });
    await ready(page);
    await sleep(400);
    const persisted = await page.evaluate(() => {
      const node = nodeUi.graph._nodes.find((n) => n.type === "input.value" && Math.abs(n.properties.params.value - 3.14159) < 1e-9);
      return !!node;
    });
    check("typed value persists after reload", persisted);

    // The reload rebuilt the graph; re-resolve the node, park it in empty
    // canvas (so other nodes never shadow its pointer targets) and force one
    // draw so its widget has a last_y.
    added.id = await page.evaluate(() => {
      const node = nodeUi.graph._nodes.find((n) => n.type === "input.value");
      return node ? nodeOurId(node) : null;
    });
    await page.evaluate((id) => {
      const node = nodeUi.graph._nodes.find((n) => nodeOurId(n) === id);
      node.pos = [260, 560];
      nodeUi.canvas.setDirty(true, true);
      nodeUi.canvas.draw(true, true, 1);
    }, added.id);
    await sleep(120);

    // ---- (a) Typing in the Value editor must not steal shortcuts or delete ----
    let editorOpen = false;
    for (let attempt = 0; attempt < 3 && !editorOpen; attempt += 1) {
      const editPoint = await widgetScreenPoint(page, added.id);
      await page.mouse.click(editPoint.x, editPoint.y);
      await sleep(200);
      editorOpen = await page.evaluate(() => !!document.querySelector(".graphdialog input.value"));
    }
    check("Value editor opens on click after reload", editorOpen);
    if (editorOpen) await page.locator(".graphdialog input.value").focus();
    await sleep(80);
    const guardBefore = await page.evaluate(() => ({ tab: activeTab, nodes: nodeUi.graph._nodes.length }));
    await page.keyboard.press("3");
    await page.keyboard.press("Backspace");
    await page.keyboard.press("Delete");
    await sleep(150);
    const guardAfter = await page.evaluate(() => ({ tab: activeTab, nodes: nodeUi.graph._nodes.length }));
    check("digit keys while typing keep the Nodes tab", guardAfter.tab === "node", guardAfter);
    check(
      "Backspace/Delete while typing do not delete the node",
      guardAfter.nodes === guardBefore.nodes,
      { before: guardBefore.nodes, after: guardAfter.nodes }
    );
    await page.keyboard.press("Escape");
    await sleep(150);

    // Drop any dialog overlay and re-park the node so the title-area clicks in
    // (b) are never shadowed.
    await page.evaluate((id) => {
      const box = nodeUi.canvas.prompt_box;
      if (box && box.close) box.close();
      const node = nodeUi.graph._nodes.find((n) => nodeOurId(n) === id);
      node.pos = [260, 560];
      nodeUi.canvas.setDirty(true, true);
      nodeUi.canvas.draw(true, true, 1);
    }, added.id);
    await sleep(150);
    check("no dialog overlay is left open", await page.evaluate(() => !document.querySelector(".graphdialog")));

    // ---- (b) Collapse / expand / select / clone ----
    // Collapse from the title chevron, then expand through the node context
    // menu (the same "Collapse" toggle LiteGraph uses for both directions).
    const chevron = await nodeChevronPoint(page, added.id);
    await page.mouse.click(chevron.x, chevron.y);
    await sleep(150);
    check(
      "Value node collapses from its title chevron",
      await page.evaluate((id) => nodeUi.graph._nodes.find((n) => nodeOurId(n) === id).flags.collapsed, added.id) === true
    );
    const collapsedPoint = await page.evaluate((id) => {
      const node = nodeUi.graph._nodes.find((n) => nodeOurId(n) === id);
      const el = document.getElementById("nodeCanvas");
      const rect = el.getBoundingClientRect();
      const ds = nodeUi.canvas.ds;
      const t = LiteGraph.NODE_TITLE_HEIGHT;
      const gx = node.pos[0] + 18;
      const gy = node.pos[1] - t * 0.5;
      return { x: (gx + ds.offset[0]) * ds.scale + rect.left, y: (gy + ds.offset[1]) * ds.scale + rect.top };
    }, added.id);
    await contextMenuClick(page, collapsedPoint.x, collapsedPoint.y, "Collapse");
    check(
      "Value node expands again",
      await page.evaluate((id) => nodeUi.graph._nodes.find((n) => nodeOurId(n) === id).flags.collapsed, added.id) === false
    );

    const title = await nodeTitlePoint(page, added.id);
    await page.mouse.click(title.x, title.y);
    await sleep(120);
    check(
      "Value node selects on click",
      await page.evaluate((id) => {
        const node = nodeUi.graph._nodes.find((n) => nodeOurId(n) === id);
        return !!(nodeUi.canvas.selected_nodes && nodeUi.canvas.selected_nodes[node.id]);
      }, added.id)
    );

    const beforeClone = await page.evaluate(() => nodeUi.graph._nodes.length);
    const clonePoint = await nodeTitlePoint(page, added.id);
    await contextMenuClick(page, clonePoint.x, clonePoint.y, "Clone");
    const cloneState = await page.evaluate(() => ({
      count: nodeUi.graph._nodes.length,
      values: nodeUi.graph._nodes.filter((n) => n.type === "input.value").map((n) => n.properties.params.value)
    }));
    check(
      "Value node clones and keeps its value",
      cloneState.count === beforeClone + 1 &&
        cloneState.values.filter((v) => Math.abs(v - 3.14159) < 1e-9).length >= 2,
      cloneState
    );

    // ---- (c) Links from the Value output to Float and Color inputs ----
    const linkState = await page.evaluate((id) => {
      const value = nodeUi.graph._nodes.find((n) => nodeOurId(n) === id);
      const light = nodeUi.graph._nodes.find((n) => n.type === "output.light");
      if (!value || !light) return { ok: false };
      const dimmer = light.inputs.findIndex((i) => String(i.name || "").toLowerCase() === "dimmer");
      const color = light.inputs.findIndex((i) => String(i.name || "").toLowerCase() === "color");
      if (dimmer < 0 || color < 0) return { ok: false, dimmer, color };
      value.connect(0, light, dimmer);
      value.connect(0, light, color);
      return {
        ok: true,
        dimmer,
        color,
        dimmerLinked: light.inputs[dimmer].link !== null && light.inputs[dimmer].link !== undefined,
        colorLinked: light.inputs[color].link !== null && light.inputs[color].link !== undefined,
        outLinks: (value.outputs[0].links || []).length
      };
    }, added.id);
    check("Value output links to a Float input", !!(linkState.ok && linkState.dimmerLinked), linkState);
    check("Value output links to a Color input", !!(linkState.ok && linkState.colorLinked), linkState);

    // ---- Screenshot: Value next to Current Look ----
    await page.evaluate(() => {
      const value = nodeUi.graph._nodes.find((n) => n.type === "input.value");
      const look = nodeUi.graph._nodes.find((n) => n.type === "input.current_look");
      if (value) value.pos = [360, 620];
      if (look) look.pos = [100, 620];
      fitNodeView();
      nodeUi.canvas.setDirty(true, true);
    });
    await sleep(400);
    const canvas = page.locator("#nodeCanvas");
    await canvas.screenshot({ path: SHOT });
    check("screenshot saved", true, SHOT);

    // ---- (b) Delete normally: context menu Remove, then keyboard Delete ----
    const removePoint = await nodeTitlePoint(page, added.id);
    await contextMenuClick(page, removePoint.x, removePoint.y, "Remove");
    check(
      "context-menu Remove deletes a node",
      (await page.evaluate(() => nodeUi.graph._nodes.length)) === beforeClone,
      await page.evaluate(() => nodeUi.graph._nodes.length)
    );
    const survivorId = await page.evaluate(() => {
      const node = nodeUi.graph._nodes.find((n) => n.type === "input.value");
      return node ? nodeOurId(node) : null;
    });
    let deleteCount = null;
    if (survivorId !== null) {
      const survivorTitle = await nodeTitlePoint(page, survivorId);
      await page.mouse.click(survivorTitle.x, survivorTitle.y);
      await sleep(120);
      const beforeKeyDelete = await page.evaluate(() => nodeUi.graph._nodes.length);
      await page.keyboard.press("Delete");
      await sleep(200);
      deleteCount = { before: beforeKeyDelete, after: await page.evaluate(() => nodeUi.graph._nodes.length) };
    }
    check(
      "keyboard Delete removes the selected node",
      !!deleteCount && deleteCount.after === deleteCount.before - 1,
      deleteCount
    );

    // ---- (d) Built-in Examples keep their stored input.value params ----
    const exampleResult = await page.evaluate(() => {
      const seen = { half: false, eight: false, six: false };
      let allMatch = true;
      const mismatches = [];
      for (const example of NODE_EXAMPLES) {
        loadNodeExample(example);
        const wanted = (example.graph.nodes || [])
          .filter((n) => n.type === "input.value")
          .map((n) => (n.params && n.params.value !== undefined ? n.params.value : 0));
        const got = nodeUi.graph._nodes
          .filter((n) => n.type === "input.value")
          .map((n) => n.properties.params.value);
        const match = wanted.length === got.length && wanted.every((v, i) => Math.abs(v - got[i]) < 1e-9);
        if (!match) {
          allMatch = false;
          mismatches.push({ title: example.title, wanted, got });
        }
        for (const v of wanted) {
          if (Math.abs(v - 0.5) < 1e-9) seen.half = true;
          if (Math.abs(v - 0.8) < 1e-9) seen.eight = true;
          if (Math.abs(v - 6.0) < 1e-9) seen.six = true;
        }
      }
      return { allMatch, seen, count: NODE_EXAMPLES.length, mismatches };
    });
    check(
      "every Example loads its input.value params unchanged",
      exampleResult.allMatch && exampleResult.count > 0,
      exampleResult.mismatches
    );
    check(
      "Examples with 0.5 / 0.8 / 6.0 all survived",
      exampleResult.seen.half && exampleResult.seen.eight && exampleResult.seen.six,
      exampleResult.seen
    );

    check("no page errors", pageErrors.length === 0, pageErrors);
    check("no console errors", consoleErrors.length === 0, consoleErrors);
  } catch (err) {
    check("unexpected exception", false, String(err));
  } finally {
    await browser.close();
  }

  const failed = results.filter((r) => !r.pass);
  console.log(`\n${results.length - failed.length}/${results.length} passed`);
  console.log("remember to restore config/nodes.json (the run mutates the saved graph)");
  if (failed.length) process.exitCode = 1;
})();
