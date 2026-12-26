// Steam Input editor adapter. Refuse unfamiliar structures instead of writing VDF.
const inputs: Record<string, number> = { L4:57, R4:58, L5:55, R5:56 };
const outputs: Record<string, number> = {
  A:3, B:4, X:6, Y:5, LB:7, RB:8, L3:9, R3:10, Up:14, Down:15, Left:16, Right:17,
};
type Args = Record<string,any>;
function current(store:any, app:number) {
  if (store?.EditingConfigurationAppId !== app || store.BIsPreviewing ||
      store.ControllerConfiguratorLayerSetIndex != null || store.m_bIsUpdatingActiveConfiguration)
    return;
  const index = store.ControllerConfiguratorBaseSetIndex ?? 0;
  const set = store.EditingConfiguration?.sets?.[index];
  if (!Array.isArray(set?.source_bindings) || !Number.isInteger(store.EditingConfigurationControllerIndex))
    return;
  return {set,index};
}
function binding(store:any,app:number,button:string) {
  const info=current(store,app);
  if (!info || !Object.hasOwnProperty.call(inputs,button)) return;
  const {set,index}=info;
  const found=[];
  for(const source of set.source_bindings) {
    const group=source.active_group;
    for(const input of group?.inputs ?? []) {
      if(input.key!==inputs[button]) continue;
      const act=input.activators?.[0];
      if(input.inherited_from_parentset || input.activators?.length!==1 ||
         act?.bindings?.length!==1 || group.mode_shift_source_group) return;
      const old=act.bindings[0];
      const before=Object.keys(outputs).find(k=>outputs[k]===old?.gamepad_button?.button);
      if(!before || !Number.isInteger(old?.type) || !Number.isInteger(source.key) ||
         !Number.isInteger(group.modeid)) return;
      const path={action_set_key:set.key, source_binding_key:source.key, modeid:group.modeid,
        input_key:input.key, activator_index:0, binding_index:0, mode_shift:false};
      if(store.FindInputBinding?.(path)?.gamepad_button?.button!==outputs[before]) return;
      const stamp=JSON.stringify([app,store.EditingConfigurationControllerIndex,index,path,
        old.type,before,store.m_nEditNumber]);
      found.push({path,before,stamp,index,type:old.type});
    }
  }
  return found.length===1 ? found[0] : undefined;
}
export async function controller(store:any,action:string,args:Args) {
  const app=args.app_id;
  if(!current(store,app)) return {error:"请先打开目标游戏的 Steam 布局编辑器，选择基础动作集并退出预览"};
  if(action==="controller_read") {
    const bindings=Object.fromEntries(Object.keys(inputs).map(k=>[k,binding(store,app,k)?.before??null]));
    return {app,bindings,controller:store.EditingConfigurationControllerIndex,
      set:store.ControllerConfiguratorBaseSetIndex??0, note:"null means unavailable or complex"};
  }
  const item=binding(store,app,args.button);
  if(!item || !Object.hasOwnProperty.call(outputs,args.target))
    return {error:"仅支持单一现有手柄绑定，请检查背键、动作层及 Steam 版本"};
  if(action==="controller_preview") return {before:item.before,stamp:item.stamp,index:item.index};
  if(action!=="controller_apply" || !args.approved || args.stamp!==item.stamp ||
     args.before!==item.before || item.before===args.target) return {error:"布局已变化或无需修改，请重新预览"};
  store.SetControllerInputBinding(app,{...item.path,
    new_binding:{type:item.type,gamepad_button:{button:outputs[args.target]}}});
  for(let n=0;n<20;n++){
    await new Promise(resolve=>setTimeout(resolve,120));
    const readback=binding(store,app,args.button);
    if(readback && readback.before===args.target && readback.index===item.index)
      return {verified_in_editor:true,button:args.button,before:item.before,after:args.target,
        note:"Reopen the layout to verify persistence. Reverse with a new approved preview."};
  }
  return {error:"已提交但未能核对结果，请在编辑器检查，勿重复发送"};
}
