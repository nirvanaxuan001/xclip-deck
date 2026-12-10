/* Injects a floating entry point for the WeType clipboard page into the
 * Flutter remote UI. The Flutter bundle cannot be rebuilt in this repo, so the
 * panel lives in a separate same-origin page and is shown in an iframe overlay.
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

  function isWetypePage() {
    var path = String(window.location.pathname || "");
    return /\/wetype(\.html)?\/?$/i.test(path);
  }

  function ensureStyles() {
    if (document.getElementById(STYLE_ID)) return;
    var style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = [
      "#" + FAB_ID + "{",
      "position:fixed;right:16px;bottom:96px;width:52px;height:52px;",
      "border-radius:50%;border:0;padding:0;cursor:pointer;",
      "background:linear-gradient(135deg,#07c160,#0a9f56);color:#04231a;",
      "font-size:15px;font-weight:700;letter-spacing:0;",
      "display:flex;align-items:center;justify-content:center;",
      "box-shadow:0 8px 20px rgba(0,0,0,.45);",
      "z-index:2147483000;touch-action:manipulation;",
      "-webkit-tap-highlight-color:transparent;",
      "}",
      "#" + FAB_ID + ":active{transform:scale(.96);}",
      "#" + FAB_ID + " .xcd-dot{",
      "position:absolute;top:5px;right:5px;width:10px;height:10px;border-radius:50%;",
      "background:#ffb74d;border:2px solid #0d1116;display:none;",
      "}",
      "#" + FAB_ID + ".xcd-unpaired .xcd-dot{display:block;}",
      "#" + OVERLAY_ID + "{",
      "position:fixed;inset:0;background:rgba(7,10,14,.78);",
      "display:flex;align-items:center;justify-content:center;padding:14px;",
      "z-index:2147483200;",
      "}",
      "#" + OVERLAY_ID + " .xcd-wetype-panel{",
      "position:relative;width:min(560px,100%);height:min(86vh,760px);",
      "background:#0d1116;border:1px solid #2f3b4b;border-radius:18px;",
      "overflow:hidden;box-shadow:0 20px 50px rgba(0,0,0,.55);",
      "}",
      "#" + OVERLAY_ID + " iframe{width:100%;height:100%;border:0;background:#0d1116;}",
      "#" + OVERLAY_ID + " .xcd-wetype-close{",
      "position:absolute;top:8px;right:8px;width:36px;height:36px;",
      "border-radius:50%;border:1px solid #4d5a6d;",
      "background:rgba(23,34,49,.92);color:#e8eef7;font-size:20px;line-height:1;",
      "cursor:pointer;z-index:2;",
      "}"
    ].join("");
    document.head.appendChild(style);
  }

  function buildFab() {
    var fab = document.createElement("button");
    fab.id = FAB_ID;
    fab.type = "button";
    fab.title = "微信输入法剪贴板";
    fab.setAttribute("aria-label", "微信输入法剪贴板同步");
    fab.textContent = "微";
    var dot = document.createElement("span");
    dot.className = "xcd-dot";
    fab.appendChild(dot);
    fab.addEventListener("click", function (event) {
      event.preventDefault();
      event.stopPropagation();
      openOverlay();
    });
    // Keep the Flutter drag bridge from treating taps as a drag start.
    fab.addEventListener("pointerdown", function (event) {
      event.stopPropagation();
    }, true);
    return fab;
  }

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
    panel.className = "xcd-wetype-panel";

    var close = document.createElement("button");
    close.type = "button";
    close.className = "xcd-wetype-close";
    close.setAttribute("aria-label", "关闭");
    close.textContent = "×";
    close.addEventListener("click", function (event) {
      event.preventDefault();
      closeOverlay();
    });

    var frame = document.createElement("iframe");
    frame.title = "微信输入法剪贴板同步";
    frame.src = PAGE_URL;
    frame.setAttribute("allow", "clipboard-read; clipboard-write");

    panel.appendChild(close);
    panel.appendChild(frame);
    overlay.appendChild(panel);
    overlay.addEventListener("click", function (event) {
      if (event.target === overlay) closeOverlay();
    });

    document.body.appendChild(overlay);
    document.addEventListener("keydown", onKeyDown, true);
  }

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
          !snapshot.paired;
        fab.classList.toggle("xcd-unpaired", Boolean(needsAttention));
      })
      .catch(function () {
        /* status is optional decoration */
      });
  }

  function ensureFab() {
    if (!document.body) return;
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
