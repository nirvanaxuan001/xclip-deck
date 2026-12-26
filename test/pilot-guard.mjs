import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import ts from "typescript";
import vm from "node:vm";

const src = readFileSync(new URL("../src/pilotUI.ts", import.meta.url), "utf8");
const {outputText} = ts.transpileModule(src, {compilerOptions:{
  target:ts.ScriptTarget.ES2020, module:ts.ModuleKind.CommonJS
}});
let open = false;
const menu = {IsSideMenuVisible(n) { assert.equal(n,2); return open; }};
const store = {WindowStore:{GamepadUIMainWindowInstance:{MenuStore:menu}}};
const window = {SteamUIStore:store, location:{pathname:"/home"}, document:{querySelectorAll:()=>[]}};
let listener, result;
const api = {Router:{}, findSP:()=>window, callable:()=>async (_,r)=>{result=r;},
  addEventListener:(_,cb)=>{listener=cb;}};
const mod = {};
vm.runInNewContext(outputText,{exports:mod,require:()=>api,window});
mod.bindPilot();
async function guard(){
  result=null;
  await listener([{id:"test",action:"guard",expires:Date.now()+4000,args:{}}]);
  return result;
}
mod.pilotVisible(true);
assert.equal((await guard()).safe,true);
mod.pilotVisible(undefined);
assert.equal((await guard()).safe,true);
open=true;
mod.pilotVisible(false);
assert.match((await guard()).error,/快捷菜单/);
open=false;
store.m_bShowingLockScreen=true;
assert.match((await guard()).error,/锁屏/);
store.m_bShowingLockScreen=false;
window.location.pathname="/checkout";
assert.match((await guard()).error,/敏感/);
window.location.pathname="/home";
delete store.WindowStore;
mod.pilotVisible(undefined);
assert.match((await guard()).error,/无法确认/);
console.log("Steam menu, unmount, lock, sensitive page and unknown state OK");
