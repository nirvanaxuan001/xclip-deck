import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import ts from 'typescript';
const src=readFileSync(new URL('../src/pilotBindings.ts',import.meta.url),'utf8');
const {outputText}=ts.transpileModule(src,{compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.ESNext}});
const {controller}=await import('data:text/javascript;base64,'+Buffer.from(outputText).toString('base64'));
const bindings=[{type:7,gamepad_button:{button:3}}];
const input={key:57,activators:[{bindings}]};
const group={modeid:11,inputs:[input]};
const store={
 EditingConfigurationAppId:42, EditingConfigurationControllerIndex:0,
 EditingConfiguration:{sets:[{key:'base',source_bindings:[{key:5,active_group:group}]}]},
 FindInputBinding:()=>bindings[0],
 SetControllerInputBinding(id,req) {
   assert.equal(id,42);assert.equal(req.input_key,57);assert.equal(req.new_binding.type,7);
   bindings[0]=req.new_binding;
 }
};
const plan={app_id:42,button:'L4',target:'B'};
const ctx=await controller(store,'controller_preview',plan);
assert.equal(ctx.before,'A');
const apply=(patch={})=>controller(store,'controller_apply',{...plan,...ctx,approved:true,...patch});
assert.ok((await apply({approved:false})).error);
assert.ok((await apply({app_id:12})).error);
assert.ok((await apply({stamp:'stale'})).error);
assert.equal((await apply()).verified_in_editor,true);
assert.equal((await controller(store,'controller_read',plan)).bindings.L4,'B');
assert.ok((await apply()).error);
input.activators.push({bindings});
assert.ok((await controller(store,'controller_preview',plan)).error);
console.log('controller preview, approval, stale edit, readback and multi-binding tests passed');
