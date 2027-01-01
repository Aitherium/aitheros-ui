"""Universal gesture & touch-action audit tests for HomeOS / Hearth & AitherOS (hearth-web).

Exercises the REAL hearth.js and hpc.js inside a lightweight zero-dependency Node.js
DOM/CustomEvent harness (plus static CSS/JS hygiene & gesture-trap audits):
  1. Verifies exact shared gesture protocol interoperability:
     - CustomEvent('hearth:cmd', { detail: { cmd: 'gesture', arg: '', action, scale, dir } })
     - CustomEvent('uprize:gesture', { detail: { action, scale, dir } })
     - CustomEvent('hearth:gesture', { detail: { action, scale, dir } })
  2. Verifies all 8 canonical actions across ALL 22 in-OS windows (15 HomeOS + 6 AitherOS + 1 cross-shell):
     - 3f_down (overlays/modals/drawers priority -> unmaximize -> minimize -> collapse card)
     - 3f_up (maximize floating -> restore most-recently-minimized window MRU -> expand card)
     - close (dismiss overlay/modal/drawer -> close topmost window -> collapse card)
     - snap_left / snap_right (unmaximize + half-viewport snap + data-win-snap attribute)
     - cycle_next / cycle_prev (cycle focus across multiple open windows)
     - pinch_scale (smooth viewport-clamped resize + auto-unmaximize on pinch-in)
  3. Verifies hpc.js gesture support (topology cycling, pinch node scaling, modal dismiss).
  4. Audits hearth.css, hpc.css, hearth.js, hpc.js for zero gesture-blocking touch-action:none
     traps on resting windows/headers/cards, multi-touch pointer guards, and clean hygiene.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
HEARTH_WEB_DIR = LINUX_DIR / "hearth-web"
HEARTH_JS = HEARTH_WEB_DIR / "hearth.js"
HEARTH_CSS = HEARTH_WEB_DIR / "hearth.css"
HEARTH_HTML = HEARTH_WEB_DIR / "index.html"
HPC_JS = HEARTH_WEB_DIR / "hpc.js"
HPC_CSS = HEARTH_WEB_DIR / "hpc.css"
HPC_HTML = HEARTH_WEB_DIR / "hpc.html"


def _require_node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node binary not installed")
    return node


def _run_node(script: str, *, timeout: float = 20.0) -> dict:
    node = _require_node()
    proc = subprocess.run(
        [node, "-e", script],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    assert proc.returncode == 0, f"Node harness failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert lines, f"Node harness produced no JSON output.\nSTDERR:\n{proc.stderr}"
    return json.loads(lines[-1])


# Lightweight stdlib-only DOM/Event harness shared by hearth.js and hpc.js runtime tests.
_NODE_DOM_PREAMBLE = r"""
const fs = require("fs");
const vm = require("vm");

function makeClassList(el) {
  const set = new Set();
  return {
    add: (...cls) => cls.filter(Boolean).forEach((c) => set.add(c)),
    remove: (...cls) => cls.filter(Boolean).forEach((c) => set.delete(c)),
    toggle: (c, force) => {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return Boolean(force);
    },
    contains: (c) => set.has(c),
    toArray: () => Array.from(set),
  };
}

function makeEl(tag, id, htmlIdsMap, allEls) {
  const attrs = new Map();
  const listeners = new Map();
  const children = [];
  const styleProps = {};
  const style = new Proxy(styleProps, {
    get(target, prop) {
      if (prop === "setProperty") return (k, v) => { target[k] = String(v); };
      if (prop === "removeProperty") return (k) => { delete target[k]; };
      return target[prop] || "";
    },
    set(target, prop, val) {
      target[prop] = String(val);
      return true;
    },
  });
  const el = {
    tagName: String(tag || "DIV").toUpperCase(),
    id: id || "",
    hidden: false,
    value: "",
    textContent: "",
    _innerHTML: "",
    children,
    parentNode: null,
    style,
    dataset: {},
    classList: makeClassList(),
    get className() { return this.classList.toArray().join(" "); },
    set className(v) {
      this.classList.toArray().forEach((c) => this.classList.remove(c));
      String(v || "").split(/\s+/).filter(Boolean).forEach((c) => this.classList.add(c));
    },
    get innerHTML() { return this._innerHTML; },
    set innerHTML(v) {
      this._innerHTML = String(v || "");
      this.children.length = 0;
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
      if (k === "hidden") this.hidden = true;
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        this.dataset[camel] = String(v);
      }
    },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    removeAttribute(k) {
      attrs.delete(k);
      if (k === "hidden") this.hidden = false;
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        delete this.dataset[camel];
      }
    },
    appendChild(child) {
      if (child.parentNode && child.parentNode.children) {
        const idx = child.parentNode.children.indexOf(child);
        if (idx >= 0) child.parentNode.children.splice(idx, 1);
      }
      child.parentNode = this;
      this.children.push(child);
      return child;
    },
    remove() {
      if (this.parentNode && this.parentNode.children) {
        const idx = this.parentNode.children.indexOf(this);
        if (idx >= 0) this.parentNode.children.splice(idx, 1);
      }
      this.parentNode = null;
      const gi = allEls.indexOf(this);
      if (gi >= 0) allEls.splice(gi, 1);
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    removeEventListener(type, fn) {
      const arr = listeners.get(type);
      if (!arr) return;
      const idx = arr.indexOf(fn);
      if (idx >= 0) arr.splice(idx, 1);
    },
    dispatchEvent(ev) {
      const arr = (listeners.get(ev.type) || []).slice();
      arr.forEach((fn) => fn(ev));
      return true;
    },
    click() {
      this.dispatchEvent({ type: "click", target: this, preventDefault() {}, stopPropagation() {} });
    },
    focus() {},
    blur() {},
    scrollIntoView() {},
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentNode;
      }
      return false;
    },
    closest() { return null; },
    getBoundingClientRect() {
      if (this.id === "in-os-wm-windows") {
        return { left: 16, top: 48, width: 1200, height: 700, right: 1216, bottom: 748 };
      }
      return { left: 0, top: 0, width: 1200, height: 700, right: 1200, bottom: 700 };
    },
    getContext() {
      return new Proxy({}, { get: () => () => ({ addColorStop() {} }) });
    },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    querySelectorAll(sel) {
      const out = [];
      const walk = (node) => {
        for (const ch of node.children || []) {
          if (matchesSelector(ch, sel)) out.push(ch);
          walk(ch);
        }
      };
      walk(this);
      return out;
    },
  };
  if (id) {
    el.setAttribute("id", id);
    htmlIdsMap.set(id, el);
  }
  allEls.push(el);
  return el;
}

function matchesSelector(el, sel) {
  const s = String(sel || "").trim();
  if (!s) return false;
  if (s.includes(",")) return s.split(",").some((part) => matchesSelector(el, part));
  const attrEq = s.match(/^\[([a-zA-Z0-9_-]+)="([^"]+)"\]$/);
  if (attrEq) return el.getAttribute(attrEq[1]) === attrEq[2];
  const attrPresence = s.match(/^\[([a-zA-Z0-9_-]+)\]$/);
  if (attrPresence) return el.getAttribute(attrPresence[1]) !== null;
  if (s === '[role="dialog"]:not([hidden])') {
    return el.getAttribute("role") === "dialog" && !el.hidden;
  }
  if (s.startsWith(".")) {
    const cls = s.slice(1).split(":")[0];
    return el.classList.contains(cls);
  }
  if (s.startsWith("#")) return el.id === s.slice(1);
  return false;
}
"""


def test_hearth_js_and_hpc_js_pass_node_syntax_check() -> None:
    node = _require_node()
    for p in (HEARTH_JS, HPC_JS):
        proc = subprocess.run([node, "--check", str(p)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"node --check failed on {p}:\n{proc.stderr}"


def test_hearth_web_universal_gesture_protocol_all_actions_overlays_and_22_windows() -> None:
    script = (
        _NODE_DOM_PREAMBLE
        + f"""
const htmlSrc = fs.readFileSync({json.dumps(str(HEARTH_HTML))}, "utf8");
const jsSrc = fs.readFileSync({json.dumps(str(HEARTH_JS))}, "utf8");

const idsMap = new Map();
const allEls = [];
const body = makeEl("BODY", "", idsMap, allEls);
const docEl = makeEl("HTML", "", idsMap, allEls);

// Seed every id="..." declared in index.html (preserving hidden attribute)
const tagRe = /<([a-z0-9-]+)([^>]*?\\bid="([^"]+)"[^>]*)>/gi;
let m;
while ((m = tagRe.exec(htmlSrc)) !== null) {{
  const [, tag, attrsStr, id] = m;
  if (!idsMap.has(id)) {{
    const el = makeEl(tag, id, idsMap, allEls);
    if (/\\bhidden\\b/i.test(attrsStr)) el.hidden = true;
    body.appendChild(el);
  }}
}}

const winListeners = new Map();
const docListeners = new Map();
class CustomEvent {{
  constructor(type, init) {{
    this.type = type;
    this.detail = (init && init.detail) || null;
  }}
}}
const storage = new Map();
const windowObj = {{
  innerWidth: 1280,
  innerHeight: 800,
  devicePixelRatio: 1,
  location: {{ href: "http://127.0.0.1:47942/", origin: "http://127.0.0.1:47942", hostname: "127.0.0.1", port: "47942", protocol: "http:", search: "", hash: "" }},
  self: null,
  top: null,
  CustomEvent,
  CSS: {{ escape: (s) => String(s) }},
  localStorage: {{
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
  }},
  matchMedia: () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }}),
  requestAnimationFrame: () => 1,
  cancelAnimationFrame: () => {{}},
  setInterval: () => 1,
  clearInterval: () => {{}},
  setTimeout: () => 1,
  clearTimeout: () => {{}},
  addEventListener(type, fn) {{
    if (!winListeners.has(type)) winListeners.set(type, []);
    winListeners.get(type).push(fn);
  }},
  removeEventListener(type, fn) {{
    const arr = winListeners.get(type);
    if (!arr) return;
    const idx = arr.indexOf(fn);
    if (idx >= 0) arr.splice(idx, 1);
  }},
  dispatchEvent(ev) {{
    const arr = (winListeners.get(ev.type) || []).slice();
    arr.forEach((fn) => fn(ev));
    return true;
  }},
  fetch: async () => ({{ ok: false, status: 503, json: async () => ({{}}), text: async () => "" }}),
}};
windowObj.self = windowObj;
windowObj.top = windowObj;

const documentObj = {{
  body,
  documentElement: docEl,
  hidden: false,
  elementFromPoint: () => body,
  getElementById: (id) => idsMap.get(id) || null,
  createElement: (tag) => makeEl(tag, "", idsMap, allEls),
  querySelector: (sel) => {{
    for (const el of allEls) {{
      if (matchesSelector(el, sel)) return el;
    }}
    return null;
  }},
  querySelectorAll: (sel) => allEls.filter((el) => matchesSelector(el, sel)),
  addEventListener(type, fn) {{
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  }},
  removeEventListener() {{}},
}};

const ctx = vm.createContext({{
  window: windowObj,
  document: documentObj,
  navigator: {{ clipboard: {{ writeText: async () => {{}} }} }},
  CustomEvent,
  CSS: windowObj.CSS,
  localStorage: windowObj.localStorage,
  URL,
  URLSearchParams,
  fetch: windowObj.fetch,
  requestAnimationFrame: windowObj.requestAnimationFrame,
  cancelAnimationFrame: windowObj.cancelAnimationFrame,
  setInterval: windowObj.setInterval,
  clearInterval: windowObj.clearInterval,
  setTimeout: windowObj.setTimeout,
  clearTimeout: windowObj.clearTimeout,
  performance: {{ now: () => 1000 }},
  console,
}});

vm.runInContext(jsSrc, ctx, {{ filename: "hearth.js" }});

const api = windowObj.__hearthGestureBridge;
if (!api) throw new Error("__hearthGestureBridge missing");

const sendHearthCmdGesture = (payload) => {{
  windowObj.dispatchEvent(new CustomEvent("hearth:cmd", {{
    detail: Object.assign({{ cmd: "gesture", arg: "" }}, payload),
  }}));
}};

(async () => {{
  const report = {{}};
  const allWindowIds = api.listWindowIds();
  report.windowCount = allWindowIds.length;
  report.windowIds = allWindowIds;

  // 1. Open 2 HomeOS floating windows and verify 3f_up (maximize) -> 3f_down (unmaximize) -> 3f_down (minimize) -> 3f_up (MRU restore)
  api.setShell("hearth");
  await api.openWindow("family-hearth");
  await api.openWindow("files-homestead");
  let st = api.getState();
  if (st.activeId !== "files-homestead") throw new Error("Expected files-homestead active, got " + st.activeId);

  // 3f_up maximizes floating active window
  sendHearthCmdGesture({{ action: "3f_up" }});
  st = api.getState();
  if (!st.maximized["files-homestead"]) throw new Error("3f_up did not maximize files-homestead");

  // 3f_down unmaximizes maximized window (does NOT minimize yet)
  sendHearthCmdGesture({{ action: "3f_down" }});
  st = api.getState();
  if (st.maximized["files-homestead"] || st.minimized["files-homestead"]) {{
    throw new Error("First 3f_down on maximized window should unmaximize only: " + JSON.stringify(st));
  }}

  // snap_left & snap_right clamp cleanly to left / right half of 1200x700 stage
  sendHearthCmdGesture({{ action: "snap_left" }});
  st = api.getState();
  if (st.snapped["files-homestead"] !== "left" || st.bounds["files-homestead"].left !== 0 || st.bounds["files-homestead"].width > 600) {{
    throw new Error("snap_left bounds wrong: " + JSON.stringify(st.bounds["files-homestead"]));
  }}
  const wmStage = documentObj.getElementById("in-os-wm-windows");
  const fhEl = wmStage.querySelector('[data-hearth-window="files-homestead"]');
  if (!fhEl || fhEl.getAttribute("data-win-snap") !== "left") throw new Error("Missing data-win-snap=left");

  sendHearthCmdGesture({{ action: "snap_right" }});
  st = api.getState();
  if (st.snapped["files-homestead"] !== "right" || st.bounds["files-homestead"].left < 590) {{
    throw new Error("snap_right bounds wrong: " + JSON.stringify(st.bounds["files-homestead"]));
  }}

  // pinch_scale scales floating window cleanly within viewport bounds (also works via uprize:gesture)
  const beforeW = st.bounds["files-homestead"].width;
  const beforeH = st.bounds["files-homestead"].height;
  windowObj.dispatchEvent(new CustomEvent("uprize:gesture", {{ detail: {{ action: "pinch_scale", scale: 0.75 }} }}));
  st = api.getState();
  const scaled = st.bounds["files-homestead"];
  if (scaled.width >= beforeW || scaled.height >= beforeH || scaled.width < 320 || scaled.height < 220) {{
    throw new Error("pinch_scale shrink failed: " + JSON.stringify(scaled));
  }}
  // Extreme pinch-out clamps within stage (1200x700)
  sendHearthCmdGesture({{ action: "pinch_scale", scale: 5.0 }});
  st = api.getState();
  if (st.bounds["files-homestead"].width > 1200 || st.bounds["files-homestead"].height > 700) {{
    throw new Error("pinch_scale did not clamp to viewport: " + JSON.stringify(st.bounds["files-homestead"]));
  }}

  // cycle_next / cycle_prev switches focus cleanly between open HomeOS windows
  sendHearthCmdGesture({{ action: "cycle_next" }});
  st = api.getState();
  if (st.activeId !== "family-hearth") throw new Error("cycle_next expected family-hearth, got " + st.activeId);
  sendHearthCmdGesture({{ action: "cycle_prev" }});
  st = api.getState();
  if (st.activeId !== "files-homestead") throw new Error("cycle_prev expected files-homestead, got " + st.activeId);

  // Overlay priority: stack compatible overlays (brain-drawer -> hearth-modal -> control-center -> spotlight)
  // and also verify extensions-drawer, adaptive-popover, homeos-panel, local-popover, context-menu, awnix-modal!
  const overlayChecks = [];
  const expectDismiss = (expTarget) => {{
    const res = api.handle({{ action: "3f_down" }});
    overlayChecks.push(res.target);
    if (!res.handled || res.target !== expTarget) {{
      throw new Error("Expected 3f_down to dismiss " + expTarget + ", got " + JSON.stringify(res));
    }}
  }};

  // 1. Stacked layers: brain-drawer + hearth-modal + control-center + adaptive-popover
  api.openBrain("search");
  api.openModal({{ title: "Settings" }});
  api.toggleControlCenter(true);
  documentObj.getElementById("adaptive-bar-popover").hidden = false;
  expectDismiss("control-center");
  expectDismiss("adaptive-popover");
  expectDismiss("hearth-modal");
  expectDismiss("brain-drawer");

  // 2. Standalone overlays (spotlight, extensions-drawer, homeos-panel, local-popover, context-menu, awnix-modal)
  api.openSpotlight();
  expectDismiss("spotlight");

  api.openExtensions("packs");
  expectDismiss("extensions-drawer");

  documentObj.getElementById("homeos-openaw-panel").hidden = false;
  expectDismiss("homeos-panel");

  api.togglePopover(true);
  expectDismiss("local-popover");

  windowObj.__hearthOpenCtxMenu(100, 100);
  expectDismiss("context-menu");

  const awnixModal = makeEl("DIV", "awnix-modal", idsMap, allEls);
  awnixModal.style.display = "flex";
  body.appendChild(awnixModal);
  expectDismiss("awnix-modal");

  report.dismissedOverlays = overlayChecks;
  // Active window must still be unminimized after dismissing all 10 overlay layers!
  if (api.getState().minimized["files-homestead"]) throw new Error("Overlay dismiss prematurely minimized window");

  // Minimize both windows via 3f_down, then verify 3f_up restores MOST RECENTLY MINIMIZED (MRU) window!
  sendHearthCmdGesture({{ action: "3f_down" }}); // minimizes files-homestead
  sendHearthCmdGesture({{ action: "3f_down" }}); // minimizes family-hearth (now MRU!)
  st = api.getState();
  if (st.activeId !== "" || !st.minimized["files-homestead"] || !st.minimized["family-hearth"]) {{
    throw new Error("Expected both minimized: " + JSON.stringify(st));
  }}
  sendHearthCmdGesture({{ action: "3f_up" }});
  st = api.getState();
  if (st.activeId !== "family-hearth" || st.minimized["family-hearth"]) {{
    throw new Error("3f_up did not restore MRU minimized window family-hearth: " + JSON.stringify(st));
  }}

  // close gesture closes topmost window cleanly, leaving next or empty
  sendHearthCmdGesture({{ action: "close" }});
  st = api.getState();
  if (st.openOrder.includes("family-hearth")) throw new Error("close gesture did not close family-hearth");

  // Close remaining window after restoring it
  sendHearthCmdGesture({{ action: "3f_up" }});
  sendHearthCmdGesture({{ action: "close" }});

  // Expanded seed card collapses on 3f_down when no windows/overlays are open
  api.expandCard("card_recipe");
  if (api.getState().expandedCardId !== "card_recipe") throw new Error("expandCard failed");
  sendHearthCmdGesture({{ action: "3f_down" }});
  if (api.getState().expandedCardId !== null) throw new Error("3f_down did not collapse expanded seed card");

  // 2. Verify ALL 22 windows across BOTH HomeOS ("hearth") and AitherOS ("aitheros") respond to gestures!
  const verifiedWindows = [];
  for (const wid of allWindowIds) {{
    const isDev = ["opencopilot", "terminal", "mcp-portal", "router", "microsec", "build-app"].includes(wid);
    api.setShell(isDev ? "aitheros" : "hearth");
    await api.openWindow(wid);
    sendHearthCmdGesture({{ action: "3f_up" }});
    if (!api.getState().maximized[wid]) throw new Error("3f_up failed on window " + wid);
    sendHearthCmdGesture({{ action: "snap_left" }});
    if (api.getState().snapped[wid] !== "left") throw new Error("snap_left failed on window " + wid);
    sendHearthCmdGesture({{ action: "close" }});
    if (api.getState().openOrder.includes(wid)) throw new Error("close failed on window " + wid);
    verifiedWindows.push(wid);
  }}
  report.verifiedWindowsCount = verifiedWindows.length;
  console.log(JSON.stringify(report));
}})().catch((err) => {{
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
}});
"""
    )
    res = _run_node(script)
    assert res["windowCount"] >= 22
    assert res["verifiedWindowsCount"] == res["windowCount"]
    assert res["dismissedOverlays"] == [
        "control-center",
        "adaptive-popover",
        "hearth-modal",
        "brain-drawer",
        "spotlight",
        "extensions-drawer",
        "homeos-panel",
        "local-popover",
        "context-menu",
        "awnix-modal",
    ]
    for required in (
        "family-hearth",
        "files-homestead",
        "browser",
        "opencopilot",
        "terminal",
        "mcp-portal",
        "router",
        "microsec",
        "build-app",
        "connect-workspace",
    ):
        assert required in res["windowIds"]


def test_hpc_js_gesture_handling_runtime() -> None:
    script = (
        _NODE_DOM_PREAMBLE
        + f"""
const htmlSrc = fs.readFileSync({json.dumps(str(HPC_HTML))}, "utf8");
const jsSrc = fs.readFileSync({json.dumps(str(HPC_JS))}, "utf8");

const idsMap = new Map();
const allEls = [];
const body = makeEl("BODY", "", idsMap, allEls);
const tagRe = /<([a-z0-9-]+)([^>]*?\\bid="([^"]+)"[^>]*)>/gi;
let m;
while ((m = tagRe.exec(htmlSrc)) !== null) {{
  const [, tag, , id] = m;
  if (!idsMap.has(id)) body.appendChild(makeEl(tag, id, idsMap, allEls));
}}
// Add topology buttons matching hpc.html
for (const key of ["supernode", "h100", "mesh", "selfextend"]) {{
  const b = makeEl("BUTTON", "", idsMap, allEls);
  b.setAttribute("data-topo", key);
  body.appendChild(b);
}}
const modal = makeEl("DIV", "awnix-modal", idsMap, allEls);
modal.style.display = "flex";
body.appendChild(modal);

const winListeners = new Map();
class CustomEvent {{
  constructor(type, init) {{ this.type = type; this.detail = (init && init.detail) || null; }}
}}
const scrolled = [];
const windowObj = {{
  innerHeight: 900,
  hearthNative: true,
  location: {{ href: "http://127.0.0.1:47942/hpc" }},
  CustomEvent,
  scrollBy: (o) => scrolled.push(["by", o]),
  scrollTo: (o) => scrolled.push(["to", o]),
  addEventListener(type, fn) {{
    if (!winListeners.has(type)) winListeners.set(type, []);
    winListeners.get(type).push(fn);
  }},
  dispatchEvent(ev) {{
    (winListeners.get(ev.type) || []).forEach((fn) => fn(ev));
    return true;
  }},
}};
const documentObj = {{
  body,
  getElementById: (id) => idsMap.get(id) || null,
  createElement: (tag) => makeEl(tag, "", idsMap, allEls),
  querySelector: (sel) => allEls.find((el) => matchesSelector(el, sel)) || null,
  querySelectorAll: (sel) => allEls.filter((el) => matchesSelector(el, sel)),
  addEventListener() {{}},
}};

const ctx = vm.createContext({{
  window: windowObj,
  document: documentObj,
  navigator: {{}},
  CustomEvent,
  fetch: async () => ({{ ok: false, status: 503 }}),
  setTimeout: () => 1,
  console,
}});
vm.runInContext(jsSrc, ctx, {{ filename: "hpc.js" }});

// 1. cycle_next / cycle_prev cycles topologies via hearth:cmd
windowObj.dispatchEvent(new CustomEvent("hearth:cmd", {{ detail: {{ cmd: "gesture", arg: "", action: "cycle_next" }} }}));
const afterNext = documentObj.getElementById("topo-title").textContent;
windowObj.dispatchEvent(new CustomEvent("hearth:cmd", {{ detail: {{ cmd: "gesture", arg: "", action: "cycle_prev" }} }}));
const afterPrev = documentObj.getElementById("topo-title").textContent;

// 2. 3f_down dismisses open modal first
windowObj.dispatchEvent(new CustomEvent("hearth:cmd", {{ detail: {{ cmd: "gesture", arg: "", action: "3f_down" }} }}));
const modalHidden = modal.style.display === "none";

// 3. pinch_scale updates estimator node count
const pinchRes = windowObj.__hpcHandleGesture({{ action: "pinch_scale", scale: 2.0 }});

// 4. close with no modal navigates back to ./desktop in native mode
windowObj.dispatchEvent(new CustomEvent("hearth:cmd", {{ detail: {{ cmd: "gesture", arg: "", action: "close" }} }}));

console.log(JSON.stringify({{
  afterNext,
  afterPrev,
  modalHidden,
  pinchNodes: pinchRes.nodes,
  finalHref: windowObj.location.href,
}}));
"""
    )
    res = _run_node(script)
    assert "H100" in res["afterNext"]
    assert "Supernode" in res["afterPrev"]
    assert res["modalHidden"] is True
    assert res["pinchNodes"] == 8
    assert res["finalHref"] == "./desktop"


def test_hearth_web_css_and_js_gesture_blocking_audit_and_hygiene() -> None:
    css = HEARTH_CSS.read_text(encoding="utf-8")
    hpc_css = HPC_CSS.read_text(encoding="utf-8")
    js = HEARTH_JS.read_text(encoding="utf-8")
    hpc_js = HPC_JS.read_text(encoding="utf-8")

    # 1. Resting .in-os-win-head and .in-os-win-resize MUST NOT unconditionally set touch-action: none
    head_block = re.search(r"(?m)^\.in-os-win-head\s*\{([^}]*)\}", css)
    assert head_block is not None
    assert "touch-action: none" not in head_block.group(1), ".in-os-win-head must not block gestures at rest"
    assert "touch-action: manipulation" in head_block.group(1)

    resize_block = re.search(r"(?m)^\.in-os-win-resize\s*\{([^}]*)\}", css)
    assert resize_block is not None
    assert "touch-action: none" not in resize_block.group(1), ".in-os-win-resize must not block gestures at rest"

    # Active drag/resize states may lock touch-action cleanly
    assert ".in-os-win.is-dragging .in-os-win-head" in css
    assert ".in-os-win.is-resizing .in-os-win-resize" in css

    # hpc.css has zero touch-action: none traps
    assert "touch-action: none" not in hpc_css

    # 2. hearth.js has zero non-passive wheel/touchstart/touchmove preventDefault traps
    assert not re.search(r"addEventListener\(\s*['\"](wheel|touchstart|touchmove)['\"]", js)
    assert not re.search(r"addEventListener\(\s*['\"](wheel|touchstart|touchmove)['\"]", hpc_js)

    # Multi-touch guard present on drag/resize pointerdown handlers
    assert js.count('pointerType === "touch" && !') >= 3

    # 3. Protocol handlers wired for hearth:cmd (cmd === "gesture") and uprize:gesture
    assert 'if (cmd === "gesture")' in js
    assert 'addEventListener("uprize:gesture"' in js
    assert 'addEventListener("uprize:gesture"' in hpc_js

    # 4. Hygiene: LF-only, zero hardcoded owner paths, zero private tailnet IPs
    owner_home = "/" + "home" + "/" + "wz" + "ns"
    for p in (HEARTH_JS, HEARTH_CSS, HPC_JS, HPC_CSS, Path(__file__).resolve()):
        raw = p.read_bytes()
        assert b"\r" not in raw, f"CRLF detected in {p}"
        txt = raw.decode("utf-8")
        assert owner_home not in txt, f"Hardcoded owner path leaked in {p}"
        assert not re.search(r"100\.64\.0\.[1-9]\b", txt), f"Private tailnet IP leaked in {p}"
