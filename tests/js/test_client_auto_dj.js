// Run the actual client controls without opening a browser.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const html = fs.readFileSync(path.join(__dirname, "../../static/index.html"), "utf8");
const src = html.split("// Auto DJ controls")[1].split("// ---- Music analysis")[0];
const sent = [];
const elements = new Map();
const document = {
  getElementById(id) {
    assert.ok(html.includes('id="'+id+'"'), "missing "+id);
    if (!elements.has(id)) elements.set(id, {
      id, matches() { return false; },
      setAttribute(k,v) { this[k]=v; },
      replaceChildren(...items) { this.items = items; }
    });
    return elements.get(id);
  }
};
class Option {
  constructor(label,value) { this.label=label; this.value=value; }
}
const stored = new Map();
const {djRender,djSend,djRemember,djRecall,djRecord,djVenueAction} = new Function("sendMsg","document","Option","storageSet","storageGet",
  src+"; return {djRender,djSend,djRemember,djRecall,djRecord,djVenueAction};")(m=>sent.push(m),document,Option,
    (k,v)=>stored.set(k,v),k=>stored.get(k));
const get = id=>document.getElementById("dj"+id);
const dj = {mode:"preview", section:"Build", reason:"rising", energy:57, limit:60,
  sensitivity:70, delay:2, fallback:"<Warm>", personality:"Festival", travel:64, adaptive:true,
  sync:true, variety:false, genre:"EDM", confidence:"High", adjustment:4, grid:true};
djRender(dj,[{name:"<Warm>"}]);
assert.equal(get("Section").textContent,"Build (estimate)");
assert.equal(get("Variety").checked,false);
assert.equal(get("Preview")["aria-pressed"],"true");
assert.equal(get("LimitText").textContent,"60%");
assert.equal(get("DelayText").textContent,"2 s");
assert.equal(get("Fallback").items[1].value,"<Warm>");
assert.equal(get("Fallback").value,"<Warm>");
assert.equal(sent.length,0);
djSend("limit",40);
djSend("mode","live");
assert.deepEqual(sent,[{type:"set_auto_dj",limit:40},{type:"set_auto_dj",mode:"live"}]);
djRender({...dj,mode:"live",blocked:true});
assert.equal(get("Live").textContent,"Live");
assert.equal(get("Section").textContent,"Waiting");
djRender({...dj,mode:"off"});
assert.equal(get("Live").textContent,"Go live");
assert.equal(get("Off")["aria-pressed"],"true");
assert.equal(get("Energy").textContent,"");
djRender({...dj,mode:"live"},null,{active:true,samples:25,max:3000});
assert.equal(get("Save").disabled,true);
assert.equal(get("Stop").disabled,false);
assert.match(get("Evidence").textContent,/EDM.*High.*Beat locked/);
djRemember();
djRecall();
assert.equal(sent.at(-1).personality,"Festival");
assert.equal(sent.at(-1).mode,undefined);
assert.equal(sent.at(-1).fallback,undefined);
get("Name").value="Test";
djRecord("stop");
assert.deepEqual(sent.at(-1),{type:"dj_record",action:"stop",name:"Test"});
djRender(dj,null,{active:false,samples:25,max:3000,notice:"Ready"});
assert.equal(get("Save").disabled,false);
get("Venue").value="Hall";
get("Genre").value="Rock";
djVenueAction("learn");
assert.deepEqual(sent.at(-1),{type:"set_auto_dj",venue:"Hall",reactions:{Rock:"Festival"}});
djVenueAction("off");
assert.equal(sent.at(-1).venue,"");
djVenueAction("load");
assert.deepEqual(sent.at(-1).reactions,{Rock:"Festival"});
console.log("Auto DJ controls passed");
