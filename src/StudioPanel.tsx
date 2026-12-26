import FeatureButton, {Menu} from "./FeatureButton";
import { useEffect, useState } from "react";
import { ButtonItem, PanelSectionRow } from "@decky/ui";
import { callable } from "@decky/api";

type Status = { recording: boolean, paired: boolean, code: string, error: string };
type History = { paused: boolean, items: { id: string, text: string, pin: boolean }[] };
const control = callable<[string], Status>("studio_control");
const history = callable<[string, string], History>("studio_history");

export default function StudioPanel({copy,menu}: {menu:Menu;copy: (text: string) => Promise<void>}) {
  const [state, set] = useState<Status | undefined>(undefined);
  const [list, show] = useState<History | undefined>(undefined);
  const [notice, warn] = useState("");
  const [confirm, ask] = useState(false);
  async function run(action: string) {
    try { set(await control(action)); warn(""); }
    catch { warn("无法连接录屏服务"); }
  }
  async function update(action: string, key = "") {
    try { show(await history(action, key)); ask(false); warn(""); }
    catch { warn("无法更新历史"); }
  }
  useEffect(() => {
    void run("status");
    const timer = setInterval(() => void run("status"), 4000);
    return () => clearInterval(timer);
  }, []);
  function button(label: string, click: () => void) {
    return <PanelSectionRow><ButtonItem layout="below" onClick={click}>{label}</ButtonItem></PanelSectionRow>;
  }
  useEffect(()=>{
    ask(false); warn(""); show(undefined);
    if(menu.active === "history") void update("history");
    if(menu.active === "studio") void run("status");
  },[menu.active]);
  return <>
    <FeatureButton menu={menu} id="studio" label="手机录屏" status={state?.recording ? "● 录制中" : state?.paired ? "已配对" : undefined}/>
    {state?.recording && button("● 停止录屏", () => run("stop"))}
    {menu.active === "studio" && <>
    {state?.error && <div>{state.error}</div>}
    {notice && <div>{notice}</div>}
    {state?.code && <div>手机授权码 {state.code}（2 分钟内有效）</div>}
    {button("生成手机授权码", () => run("pair"))}
    <small>请先在「文件传输服务」中开启服务，手机扫码进入录屏页。仅在可信网络使用。授权后手机可录制屏幕、查看录像与文本历史。</small>
    {(state?.paired || state?.code) && button("撤销授权", () => run("revoke"))}
    </>}
    <FeatureButton menu={menu} id="history" label="剪贴板历史"/>
    {menu.active === "history" && notice && <div>{notice}</div>}
    {menu.active === "history" && list && <>
      {button(list.paused ? "恢复记录" : "暂停记录", () => update(list.paused ? "resume" : "pause"))}
      {!list.paused && button("保存当前剪贴板", async () => {
        try { await update("save", await navigator.clipboard.readText()); }
        catch { warn("此环境不允许读取剪贴板"); }
      })}
      {button("刷新历史", () => update("history"))}
      {list.items.map(item => <div key={item.id}>
        {button((item.pin ? "★ " : "") + item.text.slice(0, 40), () => copy(item.text))}
        {button(item.pin ? "取消置顶" : "置顶", () => update("pin", item.id))}
        {button("删除", () => update("delete", item.id))}
      </div>)}
      {button(confirm ? "确认清空全部历史" : "清空历史", () => confirm ? update("clear") : ask(true))}
    </>}
  </>;
}
