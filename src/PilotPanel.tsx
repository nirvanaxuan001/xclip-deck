import FeatureButton, {Menu} from "./FeatureButton";
import {useEffect, useRef, useState} from "react";
import {QRCodeCanvas} from "qrcode.react";
import {pilotVisible} from "./pilotUI";
import {useQuickAccessVisible as legacyVisibility, PanelSectionRow, ButtonItem} from "@decky/ui";
import {callable, useQuickAccessVisible} from "@decky/api";

type Status = {
  mode: "off" | "read" | "control";
  port: number;
  seconds: number | null;
  gamescope_socket: boolean;
  gamescopectl: boolean;
  xdotool: boolean;
  token?: string;
  message?: string;
  error?: string;
  last: string;
  pin?: string;
  remote?: {network:string;phase:string;login?:string;url?:string;error?:string};
  history?: string[];
  plan?: {plan:string;before:string;index:number;app_id:number;button:string;target:string;approved:boolean};
};
const usePanelVisibility = useQuickAccessVisible ?? legacyVisibility;
const pilot = callable<[string], Status>("pilot_control");

export default function PilotPanel({menu}:{menu:Menu}) {
  const [state, set] = useState<Status | null>(null);
  const open = menu.active === "pilot";
  useEffect(()=>{if(!open){reveal("");confirm("");select("");warn("");}},[open]);
  const [pending, confirm] = useState("");
  const [token, reveal] = useState("");
  const [error, warn] = useState("");
  const visible = usePanelVisibility();
  const [network, select] = useState("");
  useEffect(() => {
    pilotVisible(visible);
    if (!visible) { reveal(""); select(""); confirm(""); }
    return () => pilotVisible(undefined);
  }, [visible]);
  const serial = useRef(0);
  async function run(action: string) {
    const number = ++serial.current;
    try {
      const {token: secret, pin, ...info} = await pilot(action);
      if (number !== serial.current) return;
      set(info);
      if (action !== "status") warn(info.error || info.message || "");
      if (info.mode === "off" || action === "stop") reveal("");
      if (action === "reveal" && secret) reveal(secret);
      if (action === "pin" && pin) reveal(pin);
    } catch {
      if (number === serial.current) warn("无法读取 MCP 状态，请检查插件日志");
    }
  }
  useEffect(() => { void run("status"); }, []);
  useEffect(() => {
    if (!state || state.mode === "off") return;
    const id = setInterval(() => void run("status"), 3000);
    return () => clearInterval(id);
  }, [state?.mode]);
  useEffect(() => {
    if (!token) return;
    const id = setTimeout(() => reveal(""), 20000);
    return () => clearTimeout(id);
  }, [token]);
  function button(label: string, action: () => void) {
    return <PanelSectionRow><ButtonItem layout="below" onClick={action}>{label}</ButtonItem></PanelSectionRow>;
  }
  const on = state && state.mode !== "off";
  const remote = state?.remote;
  const qr = remote?.login || remote?.url;
  const plan = state?.plan;
  return <>
    <FeatureButton menu={menu} id="pilot" label="DeckPilot · MCP" status={on ? (remote?.phase === "paired" ? "已配对" : "运行中") : undefined}/>
    {on && state && <>
      <div>{state.mode === "control" ? "允许导航" : "只读"} · 持续至手动停止</div>
      {button("立即停止并撤销", () => { reveal(""); void run("stop"); })}
    </>}
    {error && <div>{error}</div>}
    {open && state && <>
      <small>游戏模式套接字 {state.gamescope_socket ? "已检测" : "未检测"} · gamescopectl {state.gamescopectl ? "有" : "缺失"} · xdotool {state.xdotool ? "有" : "缺失"}</small>
      {on ? <>
        {plan && <>
          <div>手柄方案 · 游戏 {plan.app_id} · 动作集 {plan.index} · {plan.button} 从 {plan.before} 改为 {plan.target}</div>
          {!plan.approved && button("批准本次绑定修改", () => run("approve:"+plan.plan))}
          {button("取消方案", () => run("reject"))}
        </>}
        {remote?.network ? <>
          <div>{remote.network} · {({starting:"正在连接",login:"扫码登录 Tailscale",ready:"等待 AI 或 OAuth 配对",paired:"已配对",error:"连接失败"} as Record<string,string>)[remote.phase]}</div>
          {remote.error && <small>请检查 Tailscale 登录、MagicDNS、HTTPS 与 Funnel 权限。阶段 {remote.error}</small>}
          {qr && visible && <div data-pilot-private="yes" style={{overflowWrap:"anywhere"}}>
            <QRCodeCanvas value={qr} size={156} includeMargin={true}/>
            <div>{remote.url || "仅用自己的手机扫码，不要分享登录二维码"}</div>
          </div>}
          {remote.phase==="ready" && button("显示远程配对码 20 秒",()=>run("pin"))}
          {button("断开远程连接",()=>{reveal("");void run("disconnect");})}
        </> : network ? <>
          <small>{network==="public"?"Funnel 会将授权入口发布到公网，域名将出现在证书透明度日志。":"仅限 Tailscale 私网，需启用 HTTPS。"}仅转发已配对的 MCP，会保存本机 Tailscale 登录状态。</small>
          {button("确认连接",()=>{void run(network);select("");})}
          {button("取消",()=>select(""))}
        </> : <>
          {button("连接 Tailscale 私网",()=>select("private"))}
          {button("连接公网 Funnel",()=>select("public"))}
        </>}
        <div>http://127.0.0.1:{state.port}/mcp</div>
        <small>最近请求 {state.history?.slice(-3).join(" · ") || "无"} · 显示令牌后 25 秒暂停截图和输入。勿将令牌发到聊天。</small>
        {button(token ? "隐藏令牌" : "显示令牌 20 秒", () => token ? reveal("") : void run("reveal"))}
        {token && visible && <div data-pilot-private="yes" style={{overflowWrap:"anywhere",fontFamily:"monospace"}}>{token}</div>}
      </> : pending ? <>
        <div>允许读取状态、界面文字、控制器元数据和完整屏幕，截图不屏蔽侧边栏、锁屏或敏感页面。{pending === "control" && "还允许点击和按键，可能触发设置修改或确认操作。"}授权持续至手动撤销或服务退出。仅在可信环境开启。</div>
        {button("确认开启 · 不自动到期", () => { void run(pending); confirm(""); })}
        {button("取消", () => confirm(""))}
      </> : <>
        <small>默认仅本机。开启后可单独连接 Tailscale。</small>
        {button("测试截图并丢弃", () => run("test"))}
        {button("只读 · 状态与截图", () => confirm("read"))}
        {button("控制 · 另允许导航键", () => confirm("control"))}
      </>}
    </>}
  </>;
}
