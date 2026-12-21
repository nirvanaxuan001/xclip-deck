/* Injects a floating entry point for the WeType clipboard page into the
 * Flutter remote UI. The Flutter bundle cannot be rebuilt in this repo, so the
 * panel lives in a separate same-origin page and is shown in an iframe overlay.
 *
 * Also enforces the app title: the compiled Flutter app sets document.title
 * from its own bundled constant, which may still be an old name.
 *
 * Idempotent: fixed element ids, remove-before-create, and a MutationObserver
 * that only repairs a removed button.
 */
(function () {
  "use strict";

  var FAB_ID = "xcd-wetype-fab";
  var OVERLAY_ID = "xcd-wetype-overlay";
  var STYLE_ID = "xcd-wetype-style";
  var PAGE_URL = "/wetype.html?embed=1";
  var APP_TITLE = "XClip Deck";

  function isWetypePage() {
    var path = String(window.location.pathname || "");
    return /\/wetype(\.html)?\/?$/i.test(path);
  }

  /* ---------------------------------------------------------------- title */
  function enforceTitle() {
    if (isWetypePage()) return;
    if (document.title !== APP_TITLE) {
      document.title = APP_TITLE;
    }
  }

  function watchTitle() {
    enforceTitle();
    try {
      var titleEl = document.querySelector("title");
      if (titleEl) {
        new MutationObserver(enforceTitle).observe(titleEl, {
          childList: true,
          characterData: true,
          subtree: true
        });
      }
    } catch (_error) {
      /* ignore */
    }
    window.setInterval(enforceTitle, 3000);
  }

  /* ---------------------------------------------------------------- style */
  function ensureStyles() {
    if (document.getElementById(STYLE_ID)) return;
    var style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = [
      "#" + FAB_ID + "{",
      "position:fixed;right:16px;bottom:96px;width:48px;height:48px;",
      "border-radius:12px;border:1px solid rgba(102,192,244,.35);padding:0;",
      "background:linear-gradient(180deg,rgba(27,40,56,.96),rgba(15,23,32,.96));",
      "color:#66c0f4;display:flex;align-items:center;justify-content:center;",
      "box-shadow:0 8px 20px rgba(0,0,0,.45);cursor:pointer;",
      "z-index:2147483000;touch-action:manipulation;",
      "-webkit-tap-highlight-color:transparent;",
      "backdrop-filter:blur(6px);-webkit-backdrop-filter:blur(6px);",
      "transition:transform .12s ease,border-color .12s ease,background .12s ease;",
      "}",
      "#" + FAB_ID + ":hover{border-color:#66c0f4;background:linear-gradient(180deg,rgba(42,71,94,.98),rgba(23,34,46,.98));}",
      "#" + FAB_ID + ":active{transform:scale(.95);}",
      "#" + FAB_ID + " svg{width:22px;height:22px;display:block;}",
      "#" + FAB_ID + " .xcd-dot{",
      "position:absolute;top:6px;right:6px;width:8px;height:8px;border-radius:50%;",
      "background:#e5a13a;box-shadow:0 0 8px rgba(229,161,58,.8);display:none;",
      "}",
      "#" + FAB_ID + ".xcd-unpaired .xcd-dot{display:block;}",
      "#" + OVERLAY_ID + "{",
      "position:fixed;inset:0;background:rgba(6,10,14,.78);",
      "display:flex;align-items:center;justify-content:center;padding:14px;",
      "z-index:2147483200;backdrop-filter:blur(4px);-webkit-backdrop-filter:blur(4px);",
      "}",
      "#" + OVERLAY_ID + " .xcd-panel{",
      "position:relative;width:min(560px,100%);height:min(88vh,780px);",
      "background:#0f1720;border:1px solid #2a475e;border-radius:12px;",
      "overflow:hidden;box-shadow:0 24px 60px rgba(0,0,0,.6);",
      "display:flex;flex-direction:column;",
      "}",
      "#" + OVERLAY_ID + " .xcd-bar{",
      "display:flex;align-items:center;justify-content:space-between;gap:10px;",
      "padding:10px 12px;background:linear-gradient(180deg,#1b2838,#16202d);",
      "border-bottom:1px solid #2a475e;color:#c7d5e0;font-size:13px;font-weight:600;",
      "}",
      "#" + OVERLAY_ID + " .xcd-bar .xcd-actions{display:flex;align-items:center;gap:8px;}",
      "#" + OVERLAY_ID + " .xcd-bar a,#" + OVERLAY_ID + " .xcd-bar button{",
      "background:transparent;border:1px solid #2a475e;color:#66c0f4;",
      "font-size:12px;padding:5px 10px;border-radius:6px;cursor:pointer;",
      "text-decoration:none;line-height:1.2;",
      "}",
      "#" + OVERLAY_ID + " .xcd-bar a:hover,#" + OVERLAY_ID + " .xcd-bar button:hover{",
      "border-color:#66c0f4;background:rgba(102,192,244,.08);",
      "}",
      "#" + OVERLAY_ID + " .xcd-body{position:relative;flex:1;min-height:0;}",
      "#" + OVERLAY_ID + " iframe{width:100%;height:100%;border:0;background:#0f1720;}",
      "#" + OVERLAY_ID + " .xcd-loading{",
      "position:absolute;inset:0;display:flex;align-items:center;justify-content:center;",
      "color:#8f9fae;font-size:13px;background:#0f1720;",
      "}",
      "#" + OVERLAY_ID + " .xcd-loading.is-hidden{display:none;}"
    ].join("");
    document.head.appendChild(style);
  }

  /* -------------------------------------------------------------- button */
  function buildFab() {
    var fab = document.createElement("button");
    fab.id = FAB_ID;
    fab.type = "button";
    fab.title = "微信输入法剪贴板";
    fab.setAttribute("aria-label", "微信输入法剪贴板同步");
    fab.innerHTML =
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" ' +
      'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<rect x="8" y="3.5" width="8" height="3.5" rx="1.2"/>' +
      '<path d="M16 5.2h1.6A1.4 1.4 0 0 1 19 6.6v13A1.4 1.4 0 0 1 17.6 21H6.4A1.4 1.4 0 0 1 5 19.6v-13A1.4 1.4 0 0 1 6.4 5.2H8"/>' +
      '<path d="M8.5 11h7M8.5 14.5h7M8.5 18h4"/>' +
      "</svg>" +
      '<span class="xcd-dot"></span>';
    fab.addEventListener("click", function (event) {
      event.preventDefault();
      event.stopPropagation();
      openOverlay();
    });
    fab.addEventListener("pointerdown", function (event) {
      event.stopPropagation();
    }, true);
    return fab;
  }

  /* ------------------------------------------------------------- overlay */
  function closeOverlay() {
    var overlay = document.getElementById(OVERLAY_ID);
    if (overlay && overlay.parentNode) {
      overlay.parentNode.removeChild(overlay);
    }
    document.removeEventListener("keydown", onKeyDown, true);
  }

  function onKeyDown(event) {
    if (event.key === "Escape") {
      event.preventDefault();
      closeOverlay();
    }
  }

  function openOverlay() {
    if (document.getElementById(OVERLAY_ID)) return;

    var overlay = document.createElement("div");
    overlay.id = OVERLAY_ID;
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");

    var panel = document.createElement("div");
    panel.className = "xcd-panel";

    var bar = document.createElement("div");
    bar.className = "xcd-bar";
    var label = document.createElement("span");
    label.textContent = "微信输入法剪贴板";
    var actions = document.createElement("div");
    actions.className = "xcd-actions";
    var openTab = document.createElement("a");
    openTab.href = "/wetype.html";
    openTab.target = "_blank";
    openTab.rel = "noopener";
    openTab.textContent = "新标签打开";
    var close = document.createElement("button");
    close.type = "button";
    close.setAttribute("aria-label", "关闭");
    close.textContent = "关闭";
    close.addEventListener("click", function (event) {
      event.preventDefault();
      closeOverlay();
    });
    actions.appendChild(openTab);
    actions.appendChild(close);
    bar.appendChild(label);
    bar.appendChild(actions);

    var body = document.createElement("div");
    body.className = "xcd-body";
    var loading = document.createElement("div");
    loading.className = "xcd-loading";
    loading.textContent = "正在加载…";
    var frame = document.createElement("iframe");
    frame.title = "微信输入法剪贴板同步";
    frame.addEventListener("load", function () {
      loading.classList.add("is-hidden");
    });
    frame.src = PAGE_URL;
    body.appendChild(frame);
    body.appendChild(loading);

    panel.appendChild(bar);
    panel.appendChild(body);
    overlay.appendChild(panel);
    overlay.addEventListener("click", function (event) {
      if (event.target === overlay) closeOverlay();
    });

    document.body.appendChild(overlay);
    document.addEventListener("keydown", onKeyDown, true);
  }

  /* --------------------------------------------------------------- badge */
  function updateBadge() {
    var fab = document.getElementById(FAB_ID);
    if (!fab) return;
    fetch("/api/wetype/status", { cache: "no-store" })
      .then(function (response) {
        return response.json();
      })
      .then(function (snapshot) {
        var needsAttention =
          snapshot &&
          snapshot.available !== false &&
          snapshot.enabled &&
          snapshot.paired === false &&
          snapshot.daemon === "running";
        fab.classList.toggle("xcd-unpaired", Boolean(needsAttention));
      })
      .catch(function () {
        /* decoration only */
      });
  }

  function ensureFab() {
    if (!document.body) return;
    if (!document.getElementById("xcd-studio")) {
      var studio = document.createElement("a");
      studio.id = "xcd-studio";
      studio.href = "/studio.html";
      studio.textContent = "录屏";
      studio.title = "录屏与剪贴板历史";
      studio.style.cssText = "position:fixed;right:16px;bottom:154px;border:1px solid #4788a8;border-radius:50%;display:grid;place-items:center;width:46px;height:46px;background:#192e41;color:white;font:600 14px sans-serif;text-decoration:none;z-index:2147483640";
      document.body.appendChild(studio);
    }
    if (!document.getElementById(FAB_ID)) {
      document.body.appendChild(buildFab());
      updateBadge();
      window.setTimeout(updateBadge, 4000);
    }
  }

  function init() {
    if (isWetypePage()) return;
    ensureStyles();
    ensureFab();
    watchTitle();

    var repairTimer = null;
    var observer = new MutationObserver(function () {
      if (repairTimer) return;
      repairTimer = window.setTimeout(function () {
        repairTimer = null;
        ensureFab();
      }, 250);
    });
    try {
      observer.observe(document.body, { childList: true });
    } catch (error) {
      /* body should exist; ignore */
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init, { once: true });
  } else {
    init();
  }
})();
