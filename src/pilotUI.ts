import {controller} from "./pilotBindings";
import {Navigation, Router, findSP} from "@decky/ui";
import {addEventListener, callable, removeEventListener} from "@decky/api";

type Message = {id:string; expires:number; action:string; args:Record<string,any>};
const reply = callable<[string, object], void>("pilot_reply");
const keys:Record<string,number> = {confirm:40, back:41, right:79, left:80, down:81, up:82};
let panel: boolean | undefined;
function host():Window {return findSP?.() || window;}
export function pilotVisible(value:boolean | undefined) {panel = value;}
const nodes = new Map<string,{el:HTMLElement;label:string;until:number}>();
const sensitive = /password|passcode|payment|checkout|accountsecurity|login|steamguard|密码|付款|结账|令牌|配对码/i;
function visible(el:HTMLElement) {
  const r = el.getBoundingClientRect();
  const style = getComputedStyle(el);
  return r.width>0 && r.height>0 && r.bottom>0 && r.right>0 && r.top<innerHeight &&
    r.left<innerWidth && style.visibility==="visible" && style.opacity!=="0" &&
    !el.closest('[aria-hidden="true"],[hidden],[data-pilot-private]');
}
// Read Steam's live menu state even when Decky has unmounted the plugin panel.
// IsSideMenuVisible includes Steam's extended visibility during transitions.
function blocked(): string {
  const sp = host();
  const store = (window as any).SteamUIStore ?? (sp as any).SteamUIStore;
  const windows = store?.WindowStore ?? store?.m_WindowStore;
  const main = windows?.GamepadUIMainWindowInstance ?? windows?.MainWindowInstance;
  const menu = main?.MenuStore ?? store?.ActiveWindowInstance?.MenuStore;
  const quick = menu?.IsSideMenuVisible?.(2);
  if (quick === true || menu?.GetOpenSideMenu?.() === 2) return "Steam 快捷菜单仍可见";
  if (quick !== false && panel !== false) return "无法确认快捷菜单已关闭";
  if (store?.GetShowingLockScreen?.() || store?.m_bShowingLockScreen || Router?.m_bShowingLockScreen)
    return "Steam 正处于锁屏状态";
  if (sensitive.test(sp.location.pathname)) return "当前为敏感页面";
  if (Array.from(sp.document.querySelectorAll<HTMLElement>('input[type=password],input[autocomplete=one-time-code]')).some(visible))
    return "检测到可见的密码或验证码输入框";
  return "";
}
function label(el:HTMLElement) {
  return (el.getAttribute("aria-label") || el.innerText || el.title || "").trim().slice(0,100);
}
function tree() {
  nodes.clear();
  const controls=[];
  for(const el of Array.from(host().document.querySelectorAll<HTMLElement>(
    'button,[role=button],[role=menuitem],[role=tab],[role=switch],[tabindex]'))) {
    if(controls.length>=60) break;
    if(!visible(el) || el.matches('input,textarea,[contenteditable],:disabled,[aria-disabled=true]')) continue;
    const text=label(el);
    if(!text || sensitive.test(text)) continue;
    const node = Array.from(crypto.getRandomValues(new Uint8Array(8)), b=>b.toString(16).padStart(2,"0")).join("");
    nodes.set(node,{el,label:text,until:Date.now()+15000});
    controls.push({node,text,focused:el===el.ownerDocument.activeElement,role:el.getAttribute("role") || el.tagName});
  }
  return {controls, app_id: Router?.MainRunningAppID || null};
}
async function handle({action,args,expires}:Message):Promise<object> {
  if(Date.now()>expires) return {error:"界面请求已过期"};
  const reason = blocked();
  if(reason) return {error:reason};
  const steam=(window as any).SteamClient;
  switch(action) {
    case "guard": return {safe:true};
    case "deck_ui_tree": return tree();
    case "deck_click": {
      const entry=nodes.get(args.node);
      nodes.clear();
      if(!entry || entry.until<Date.now() || !entry.el.isConnected || !visible(entry.el) ||
         label(entry.el)!==entry.label) return {error:"控件已变化，请重新读取"};
      const r=entry.el.getBoundingClientRect();
      if(!entry.el.contains(entry.el.ownerDocument.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))
        return {error:"控件被遮挡"};
      entry.el.click();
      return {dispatched:true};
    }
    case "deck_navigate":
      nodes.clear();
      switch(args.page) {
        case "home": Router.CloseSideMenus();Router.Navigate("/");break;
        case "library": Navigation.NavigateToLibraryTab();break;
        case "settings": Router.CloseSideMenus();Router.Navigate("/settings");break;
        case "steam": Navigation.OpenMainMenu();break;
        case "qam": Navigation.OpenQuickAccessMenu();break;
        case "close": Router.CloseSideMenus();break;
        default:return {error:"不支持该页面"};
      }
      return {dispatched:args.page};
    case "press": {
      const key=keys[args.key];
      if(!key || !steam?.Input?.ControllerKeyboardSetKeyState) return {sent:false};
      try {
        steam.Input.ControllerKeyboardSetKeyState(key,true);
        await new Promise(resolve=>setTimeout(resolve,60));
      } finally {steam.Input.ControllerKeyboardSetKeyState(key,false);}
      return {sent:true};
    }
    case "controller_open":
      steam.Apps.ShowControllerConfigurator(args.app_id);
      return {requested_editor:true,app:args.app_id};
    case "controller_read":
    case "controller_preview":
    case "controller_apply":
      return controller((host() as any).controllerConfiguratorStore,action,args);
    default:return {error:"未知操作"};
  }
}
export function bindPilot() {
  const listener=addEventListener<[Message]>("deckpilot_ui",async ([msg])=>{
    try {await reply(msg.id,await handle(msg));}
    catch {await reply(msg.id,{error:"Steam UI 接口不可用，请检查客户端版本和窗口"});}
  });
  return ()=>{nodes.clear();removeEventListener("deckpilot_ui",listener);};
}
