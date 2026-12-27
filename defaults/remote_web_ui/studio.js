"use strict";
const $ = id => document.getElementById(id);
const main = document.querySelector("main");
let recording = false, busy = false, lastFiles = "";
function node(parent, tag, text, click) {
  const el = document.createElement(tag);
  if (text) el.textContent = text;
  if (click) el.onclick = click;
  parent.append(el);
  return el;
}
function lock() {
  main.hidden = true;
  $("pair").hidden = false;
  $("items").replaceChildren();
  $("files").replaceChildren();
  lastFiles = "";
  $("link").textContent = "未授权";
}
async function api(action, args = {}) {
  const response = await fetch("/api/studio", {
    method: "POST", headers: {"Content-Type":"application/json","X-XClip":"1"},
    body: JSON.stringify({action,...args}), signal: AbortSignal.timeout(20000)
  });
  if (response.status === 401 || response.status === 403) {
    lock();
    throw Error(action === "pair" ? "授权码无效或已过期" : "请重新授权");
  }
  const result = await response.json();
  if (!response.ok) throw Error(result.error || "操作失败");
  return result;
}
function videos(files) {
  const signature = JSON.stringify(files);
  if (lastFiles === signature) return;
  lastFiles = signature;
  $("files").textContent = files.length ? "" : "还没有录像";
  files.forEach(({name,size}, i) => {
    const card = node($("files"), "article");
    const url = "/api/studio/" + encodeURIComponent(name);
    node(card,"small",name.slice(6,21).replace("_"," · ")+" / "+(size/1048576).toFixed(1)+" MB");
    const row = node(card,"div");
    row.className = "row";
    function preview() {
      if (card.querySelector("video")) return;
      const v = node(card,"video");
      v.controls = v.playsInline = true;
      v.preload = "metadata";
      v.src = url;
      card.insertBefore(v,row);
    }
    if (!i) preview(); else node(row,"button","预览",preview);
    const download = node(row,"a",name.endsWith(".webm") ? "下载 WebM" : "下载 MP4");
    download.href = url+"?download=1";
    download.download = name;
    download.className = "download";
    node(row,"button","删除",()=>confirm("永久删除这段录像？") && sync("remove",{id:name}));
  });
}
async function sync(action="status", args={}) {
  if (busy && action==="status") return;
  busy = true;
  $("record").disabled = true;
  try {
    const state = await api(action,args);
    $("pair").hidden = true;
    main.hidden = false;
    recording = state.recording;
    $("link").textContent = recording ? (state.ready ? "● 录制中" : "等待画面") : "已连接";
    $("clock").textContent = [Math.floor(state.elapsed/60),state.elapsed%60].map(n=>String(n).padStart(2,"0")).join(":");
    $("record").textContent = recording ? "■ 停止并保存" : "● 开始录制";
    $("fps").disabled = recording;
    updateAudio();
    $("problem").textContent = state.error;
    videos(state.files);
    if (action !== "status") $("error").textContent = "";
  } catch (e) {
    $("error").textContent = e.message;
    if (!main.hidden) $("link").textContent = "请检查连接";
  } finally {
    busy = false;
    $("record").disabled = false;
  }
}
$("pair").onsubmit = async e => {
  e.preventDefault();
  try {
    await api("pair",{code:$("code").value});
    $("code").value = $("error").textContent = "";
    tab(false);
    await sync();
  } catch (e) { $("error").textContent = e.message; }
};
function updateAudio() {
  const demo = $("fps").value === "10";
  if (demo) $("audio").checked = false;
  $("audio").disabled = recording || demo;
}
$("fps").onchange = updateAudio;
updateAudio();
$("record").onclick = () => sync(recording ? "stop":"start",{fps:Number($("fps").value),audio:$("audio").checked});
function copy(text,button) {
  const area = node(document.body,"textarea");
  area.value = text;
  area.select();
  try { button.textContent = document.execCommand("copy") ? "已复制" : "请长按文本复制"; }
  finally { area.remove(); }
}
async function historyList(action="history",id="") {
  try {
    const result = await api(action,{id});
    $("pause").textContent = result.paused ? "恢复记录":"暂停记录";
    $("pause").onclick = () => historyList(result.paused ? "resume":"pause");
    $("items").textContent = result.items.length ? "" : "暂无记录";
    for (const item of result.items) {
      const card = node($("items"),"article");
      node(card,"small",(item.pin ? "★ ":"")+item.source);
      node(card,"pre",item.text);
      const row = node(card,"div");
      row.className = "row";
      node(row,"button","复制",e=>copy(item.text,e.target));
      node(row,"button",item.pin ? "取消置顶":"置顶",()=>historyList("pin",item.id));
      node(row,"button","删除",()=>historyList("delete",item.id));
    }
  } catch (e) { $("error").textContent = e.message; }
}
function tab(history) {
  $("capture").hidden = history;
  $("history").hidden = !history;
  $("captureTab").classList.toggle("active",!history);
  $("historyTab").classList.toggle("active",history);
  if (history) historyList();
}
$("captureTab").onclick = () => tab(false);
$("historyTab").onclick = () => tab(true);
$("refresh").onclick = () => historyList();
$("clear").onclick = () => confirm("清空全部历史，包括置顶内容？") && historyList("clear");
sync();
setInterval(()=>{if(!main.hidden && !document.hidden) sync();},2000);
