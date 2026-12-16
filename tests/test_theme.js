const assert=require("node:assert/strict");
const fs=require("node:fs"),vm=require("node:vm");
const source=fs.readFileSync("web/app.js","utf8");
function boot(initial,blocked=false){
 const store=new Map(initial===undefined?[]:[["metadata-aggregator.theme",initial]]);
 const events={},windowEvents={},dataset={},theme={value:"",addEventListener:(k,v)=>events[k]=v};
 const storage={getItem:k=>{if(blocked)throw Error("denied");return store.get(k)},setItem:(k,v)=>{if(blocked)throw Error("denied");store.set(k,v)}};
 const document={hidden:true,documentElement:{dataset},getElementById:id=>id==="theme"?theme:{addEventListener(){}},querySelectorAll:()=>[],addEventListener(){}};
 vm.runInNewContext(source,{document,window:{addEventListener:(k,v)=>windowEvents[k]=v},localStorage:storage,clearTimeout(){},Intl});
 return {dataset,theme,store,choose(v){theme.value=v;events.change()},sync(v){windowEvents.storage({key:"metadata-aggregator.theme",newValue:v})}};
}
let a=boot();assert.equal(a.theme.value,"system");assert.equal(a.dataset.theme,undefined);
a.choose("dark");assert.equal(a.dataset.theme,"dark");assert.equal(a.store.get("metadata-aggregator.theme"),"dark");
a=boot("dark");assert.equal(a.dataset.theme,"dark");a.choose("light");assert.equal(a.dataset.theme,"light");a.choose("system");assert.equal(a.dataset.theme,undefined);assert.equal(a.store.get("metadata-aggregator.theme"),"system");
a.sync("dark");assert.equal(a.dataset.theme,"dark");a.sync(null);assert.equal(a.dataset.theme,undefined);
a=boot("invalid");assert.equal(a.theme.value,"system");a=boot(undefined,true);a.choose("dark");assert.equal(a.dataset.theme,"dark");a.choose("system");assert.equal(a.dataset.theme,undefined);
assert.match(fs.readFileSync("web/style.css","utf8"),/prefers-color-scheme:dark\)\{:root:not\(\[data-theme\]\)/);
console.log("Theme preference tests PASS (default, persistence, reset, tab sync, invalid and blocked storage)");
