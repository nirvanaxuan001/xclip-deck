"use strict";
const el = id => document.getElementById(id);
const channel = /^[a-f0-9]{64}$/;
const fragment = location.hash.slice(1);
if (channel.test(fragment)) el("code").value = fragment;
if (location.hash) history.replaceState(null, "", location.pathname);

async function read(url, options = {}) {
  const response = await fetch(url, {
    ...options, credentials:"omit", referrerPolicy:"no-referrer",
    cache:"no-store", redirect:"error", signal:AbortSignal.timeout(12000)
  });
  if (!response.ok) throw Error("HTTP " + response.status);
  return response.text();
}
async function health() {
  const data = JSON.parse(await read("/api/health"));
  return data.status === "ok" && data.plugin === "xclip-deck";
}
async function init() {
  try {
    if (!await health()) throw Error();
    el("local").textContent = "已连接 XClip Deck";
    el("send").disabled = false;
  } catch {
    el("local").textContent = "未确认 XClip Deck，请检查文件服务后刷新。";
  }
}
el("send").onclick = async () => {
  const code = el("code").value.trim();
  if (!channel.test(code)) {
    el("status").textContent = "请填入完整的 64 位通道码。";
    return;
  }
  el("send").disabled = el("code").disabled = true;
  const post = (url,body) => fetch(url, {
    method:"POST",headers:{"X-XClip":"1","Content-Type":"application/json"},
    body,redirect:"error",signal:AbortSignal.timeout(27000)
  });
  try {
    const pin = el("pair").value.trim();
    if (pin) {
      const auth = await post("/api/studio", JSON.stringify({action:"pair",code:pin}));
      if (!auth.ok) throw Error("授权码无效或已过期，请重新生成。");
      el("pair").value = "";
    }
    el("request").textContent = "正在联系中转…";
    const result = await post("/api/studio/bridge",JSON.stringify(code));
    if (result.status === 401) throw Error("请先填写 Decky 面板生成的手机授权码。");
    const data = await result.json();
    if (!result.ok) throw Error(data.error || "未完成检测");
    el("request").textContent = "已收到只读请求";
    el("check").textContent = data.healthy ? "Deck 复检通过" : "Deck 复检失败";
    el("reply").textContent = "中转已接收，请回到当前对话回复「已发送」。";
  } catch (e) {
    el("request").textContent = "检测未完成";
    el("status").textContent = e.message;
    el("send").disabled = el("code").disabled = false;
  }
};
init();
