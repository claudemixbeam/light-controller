// Exercise the workspace without a browser, audio, DMX or a live connection.
const fs=require("fs"), path=require("path"), assert=require("node:assert/strict");
const html=fs.readFileSync(path.join(__dirname,"../../static/index.html"),"utf8");
const start=html.indexOf("    const labPages =");
const end=html.indexOf("    function showOpen(page)",start);
assert.ok(end>start && start>0);
const sent=[], elements=new Map();
const showEl=id=>{
  if (!elements.has(id)) elements.set(id,{open:true,innerHTML:"",textContent:"",value:"",
    add(){},replaceChildren(...values){this.options=values;this.value=values[0]?.value??"";}});
  return elements.get(id);
};
const source=html.slice(start,end);
const api=new Function("sendMsg","showEl","state","window","Option", `
  const showDesk={page:"lab"},tl={show:{name:"Test",length_ms:2000,bpm:120},boot:"test",rev:7};
  const looksEsc=text=>String(text).replaceAll("<","&lt;"),tlTimeText=String;
  const fixtureProfile=()=>({roles:{r:0,g:1,b:2}}),getChannelFootprint=()=>3;
  const showIssues=()=>[],patchWarnings=()=>[];
  function tlSources(){return [];}
  ${source}
  return {lab,labSeek,labReply,renderLab,stopLab};
`)(msg=>{sent.push(msg);return true;},showEl,{fixtures:[{mode:"RGB",label:"<head>",universe:2,start_addr:4}]},
  {addEventListener(){}},class {constructor(label,value){this.value=value;}});
api.renderLab();
assert.equal(sent[0].action,"frame");
api.labSeek(430);
assert.equal(sent.length,1);
api.labReply({...sent[0],ms:0,values:{516:45}});
assert.equal(sent[1].ms,430);
api.labReply({...sent[1],values:{516:128}});
assert.match(showEl("labFixtures").innerHTML,/&lt;head>/);
assert.match(showEl("labReport").textContent,/U2 \/ 4  128/);
assert.ok(sent.every(m=>m.type==="production" && m.action==="frame"));
api.lab.page="patch";
api.renderLab();
api.labReply({...sent.at(-1),changes:[{label:"Lamp",old:1,new:8,universe:2,width:4}]});
assert.match(showEl("labReport").textContent,/1 → 8/);
assert.equal(showEl("applyPlan").disabled,false);
api.lab.page="history";
api.renderLab();
api.labReply({...sent.at(-1),keys:["1771000000000000000"]});
assert.equal(sent.at(-1).action,"list_version");
api.labReply({...sent.at(-1),names:["Old show"]});
assert.equal(showEl("labSavedShow").value,"Old show");
api.lab.page="report";
api.renderLab();
api.labReply({...sent.at(-1),issues:["Missing Look"],count:1,clips:2});
assert.match(showEl("labReport").textContent,/Missing Look/);
api.stopLab();
assert.ok(sent.every(m=>!["patch","limits","restore"].includes(m.action)));
console.log("Production workspace passed");
