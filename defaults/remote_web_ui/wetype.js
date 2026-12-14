/* WeType clipboard pairing/sync page (vanilla JS, no build step). */
(function () {
  "use strict";

  var API = "/api/wetype";

  var els = {
    daemonStatus: document.getElementById("daemon-status"),
    pairStatus: document.getElementById("pair-status"),
    lastSync: document.getElementById("last-sync"),
    backend: document.getElementById("backend"),
    pollInterval: document.getElementById("poll-interval"),
    errorLine: document.getElementById("error-line"),
    disabledCard: document.getElementById("disabled-card"),
    enableBtn: document.getElementById("enable-btn"),
    enableError: document.getElementById("enable-error"),
    pairCard: document.getElementById("pair-card"),
    pairCode: document.getElementById("pair-code"),
    pairBtn: document.getElementById("pair-btn"),
    pairState: document.getElementById("pair-state"),
    devicesCard: document.getElementById("devices-card"),
    deviceList: document.getElementById("device-list"),
    syncCard: document.getElementById("sync-card"),
    syncBtn: document.getElementById("sync-btn"),
    syncState: document.getElementById("sync-state")
  };

  var state = {
    snapshot: null,
    busy: false,
    pairing: false,
    pollTimer: null
  };

  var params = new URLSearchParams(window.location.search);
  if (params.get("embed") === "1") {
    document.body.classList.add("embed");
  }

  function show(el, visible) {
    if (!el) return;
    el.classList.toggle("hidden", !visible);
  }

  function text(el, value) {
    if (el) el.textContent = value == null ? "" : String(value);
  }

  function request(path, options) {
    var init = options || {};
    init.cache = "no-store";
    return fetch(API + path, init).then(function (response) {
      return response.json().catch(function () {
        return { status: "error", message: "HTTP " + response.status };
      });
    });
  }

  function post(path, payload) {
    return request(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {})
    });
  }

  function formatTime(ts) {
    if (!ts) return "尚未同步";
    try {
      return new Date(ts * 1000).toLocaleString();
    } catch (error) {
      return "-";
    }
  }

  function statusLabel(snapshot) {
    if (!snapshot) return "加载中…";
    if (snapshot.available === false) return "同步组件未安装";
    if (!snapshot.enabled) return "未启用";
    if (snapshot.daemon === "running") return "运行中";
    if (snapshot.daemon === "starting") return "启动中…";
    return "异常";
  }

  function renderDevices(devices) {
    if (!els.deviceList) return;
    els.deviceList.innerHTML = "";
    if (!devices || devices.length === 0) {
      var empty = document.createElement("li");
      empty.className = "empty";
      empty.textContent = "暂无绑定设备";
      els.deviceList.appendChild(empty);
      return;
    }
    devices.forEach(function (device) {
      var item = document.createElement("li");
      var label = document.createElement("div");
      label.className = "device-name";
      var dot = document.createElement("i");
      dot.className = "dot";
      var name = document.createElement("span");
      name.textContent = device.name || ("设备 " + device.uin);
      label.appendChild(dot);
      label.appendChild(name);
      var button = document.createElement("button");
      button.className = "danger";
      button.type = "button";
      button.textContent = "解绑";
      button.addEventListener("click", function () {
        if (!window.confirm("确定解绑「" + (device.name || device.uin) + "」？")) return;
        button.disabled = true;
        post("/unbind", { uin: device.uin })
          .then(function (result) {
            if (result.status !== "success") {
              window.alert(result.message || "解绑失败");
            }
            return refresh();
          })
          .catch(function (error) {
            window.alert(String(error));
          })
          .finally(function () {
            button.disabled = false;
          });
      });
      item.appendChild(label);
      item.appendChild(button);
      els.deviceList.appendChild(item);
    });
  }

  function render(snapshot) {
    state.snapshot = snapshot;
    if (!snapshot) return;

    var enabled = Boolean(snapshot.enabled);
    var paired = Boolean(snapshot.paired);
    var available = snapshot.available !== false;

    text(els.daemonStatus, statusLabel(snapshot));
    text(els.pairStatus, paired ? (snapshot.devices || []).length + " 台设备" : "未绑定");
    text(els.lastSync, formatTime(snapshot.last_sync_at));
    text(els.backend, snapshot.backend || (available ? "未检测到" : "-"));
    text(els.pollInterval, (snapshot.poll_interval || "-") + " 秒");

    if (snapshot.last_error) {
      text(els.errorLine, snapshot.last_error);
      show(els.errorLine, true);
    } else if (!available) {
      text(els.errorLine, "缺少 bin/wxclipd：请先在 Deck 上安装带二进制的新版本插件。");
      show(els.errorLine, true);
    } else {
      show(els.errorLine, false);
    }

    show(els.disabledCard, !enabled || !available);
    show(els.pairCard, enabled && available && !paired);
    show(els.devicesCard, enabled && available && paired);
    show(els.syncCard, enabled && available && paired);

    renderDevices(snapshot.devices || []);

    var pairingState = (snapshot.pairing || {}).state || "idle";
    if (pairingState === "pending") {
      state.pairing = true;
      text(els.pairState, "已提交配对码，等待手机确认…");
      show(els.pairState, true);
      els.pairBtn.disabled = true;
    } else {
      if (state.pairing && pairingState === "success") {
        text(els.pairState, "绑定成功");
        show(els.pairState, true);
      } else if (pairingState === "error") {
        text(els.pairState, (snapshot.pairing || {}).error || "配对失败");
        show(els.pairState, true);
      } else if (!state.pairing) {
        show(els.pairState, false);
      }
      state.pairing = false;
      els.pairBtn.disabled = state.busy || (els.pairCode.value || "").length !== 6;
    }
  }

  function refresh() {
    return request("/status")
      .then(function (snapshot) {
        render(snapshot);
        return snapshot;
      })
      .catch(function (error) {
        text(els.daemonStatus, "无法连接 Deck");
        text(els.errorLine, String(error));
        show(els.errorLine, true);
        return null;
      });
  }

  function schedulePoll() {
    if (state.pollTimer) window.clearTimeout(state.pollTimer);
    var delay = document.visibilityState === "hidden" ? 10000 : state.pairing ? 1500 : 3000;
    state.pollTimer = window.setTimeout(function () {
      refresh().finally(schedulePoll);
    }, delay);
  }

  function setBusy(value) {
    state.busy = value;
    if (els.enableBtn) els.enableBtn.disabled = value;
    if (els.syncBtn) els.syncBtn.disabled = value;
    if (els.pairBtn) {
      els.pairBtn.disabled = value || (els.pairCode.value || "").length !== 6;
    }
  }

  els.enableBtn.addEventListener("click", function () {
    setBusy(true);
    show(els.enableError, false);
    post("/enabled", { enabled: true })
      .then(function (result) {
        render(result);
        if (result.status === "error") {
          text(els.enableError, result.message || "启用失败");
          show(els.enableError, true);
        }
      })
      .catch(function (error) {
        text(els.enableError, String(error));
        show(els.enableError, true);
      })
      .finally(function () {
        setBusy(false);
      });
  });

  els.pairCode.addEventListener("input", function () {
    var digits = (els.pairCode.value || "").replace(/[^0-9]/g, "").slice(0, 6);
    els.pairCode.value = digits;
    els.pairBtn.disabled = state.busy || digits.length !== 6;
  });

  els.pairBtn.addEventListener("click", function () {
    var code = (els.pairCode.value || "").replace(/[^0-9]/g, "");
    if (code.length !== 6) {
      text(els.pairState, "请输入 6 位配对码");
      show(els.pairState, true);
      return;
    }
    setBusy(true);
    text(els.pairState, "已提交，等待手机确认…");
    show(els.pairState, true);
    post("/pair", { code: code })
      .then(function (result) {
        if (result.status === "error") {
          text(els.pairState, result.message || "配对失败");
          show(els.pairState, true);
          return null;
        }
        state.pairing = true;
        return refresh();
      })
      .catch(function (error) {
        text(els.pairState, String(error));
        show(els.pairState, true);
      })
      .finally(function () {
        setBusy(false);
        schedulePoll();
      });
  });

  els.syncBtn.addEventListener("click", function () {
    setBusy(true);
    text(els.syncState, "同步中…");
    show(els.syncState, true);
    post("/sync")
      .then(function (result) {
        if (result.status === "success") {
          text(els.syncState, result.changed ? "已拉取最新内容" : "服务端暂无新内容");
        } else {
          text(els.syncState, result.message || "同步失败");
        }
        show(els.syncState, true);
        return refresh();
      })
      .catch(function (error) {
        text(els.syncState, String(error));
        show(els.syncState, true);
      })
      .finally(function () {
        setBusy(false);
      });
  });

  document.addEventListener("visibilitychange", function () {
    refresh().finally(schedulePoll);
  });

  refresh().finally(schedulePoll);
})();
