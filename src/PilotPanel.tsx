import {useEffect, useRef, useState} from "react";
import {PanelSection, PanelSectionRow, ButtonItem} from "@decky/ui";
import {callable} from "@decky/api";

type Status = {
  mode: "off" | "read" | "control";
  port: number;
  seconds: number;
  gamescope_socket: boolean;
  gamescopectl: boolean;
  xdotool: boolean;
  token?: string;
  message?: string;
  error?: string;
  last: string;
};
const pilot = callable<[string], Status>("pilot_control");

export default function PilotPanel() {
  const [state, set] = useState<Status | null>(null);
  const [open, expand] = useState(false);
  const [pending, confirm] = useState("");
  const [token, reveal] = useState("");
  const [error, warn] = useState("");
  const serial = useRef(0);
  async function run(action: string) {
    const number = ++serial.current;
    try {
      const {token: secret, ...info} = await pilot(action);
      if (number !== serial.current) return;
      set(info);
      if (action !== "status") warn(info.error || info.message || "");
      if (info.mode === "off" || action === "stop") reveal("");
      if (action === "reveal" && secret) reveal(secret);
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
  return <PanelSection title="DeckPilot · MCP">
    {on && state && <>
      <div>{state.mode === "control" ? "允许导航" : "只读"} · 剩余 {state.seconds} 秒</div>
      {button("立即停止并撤销", () => { reveal(""); void run("stop"); })}
    </>}
    {button(open ? "收起连接设置" : "连接设置与自检", () => {
      expand(!open); confirm(""); reveal(""); void run("status");
    })}
    {error && <div>{error}</div>}
    {open && state && <>
      <small>游戏模式套接字 {state.gamescope_socket ? "已检测" : "未检测"} · gamescopectl {state.gamescopectl ? "有" : "缺失"} · xdotool {state.xdotool ? "有" : "缺失"}</small>
      {on ? <>
        <div>http://127.0.0.1:{state.port}/mcp</div>
        <small>最近请求 {state.last || "无"} · 显示令牌后 25 秒暂停截图和输入。勿将令牌发到聊天。</small>
        {button(token ? "隐藏令牌" : "显示令牌 20 秒", () => token ? reveal("") : void run("reveal"))}
        {token && <div style={{overflowWrap:"anywhere",fontFamily:"monospace"}}>{token}</div>}
      </> : pending ? <>
        <div>允许读取状态和完整屏幕，可能包含通知和敏感内容。{pending === "control" && "还允许向当前焦点窗口发送导航键，可能触发确认操作。"}仅在可信环境开启。</div>
        {button("确认开启 10 分钟", () => { void run(pending); confirm(""); })}
        {button("取消", () => confirm(""))}
      </> : <>
        <small>仅限本机或 SSH 隧道，默认关闭。未连接公网服务。</small>
        {button("测试截图并丢弃", () => run("test"))}
        {button("只读 · 状态与截图", () => confirm("read"))}
        {button("控制 · 另允许导航键", () => confirm("control"))}
      </>}
    </>}
  </PanelSection>;
}
