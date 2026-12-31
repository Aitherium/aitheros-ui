/* global window, module */
(function (root, factory) {
  "use strict";
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root && typeof root === "object") {
    root.AwkitWindowClassifier = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : this), function () {
  "use strict";

  const REGULAR_BROWSER_PROCESSES = new Set([
    "chrome",
    "chrome.exe",
    "chromium",
    "chromium.exe",
    "chromium-browser",
    "google-chrome",
    "msedge",
    "msedge.exe",
    "firefox",
    "firefox.exe",
    "brave",
    "brave.exe",
    "brave-browser",
    "vivaldi",
    "vivaldi.exe",
    "opera",
    "opera.exe",
    "zen",
    "zen-browser",
    "librewolf",
    "floorp",
    "waterfox",
    "thorium",
  ]);

  const BROWSER_TITLE_SUFFIX_RE = /\s*[-—·]\s*(Google Chrome|Chromium|Microsoft.{0,2}Edge|Mozilla Firefox|Brave|Vivaldi|Opera|Zen Browser|LibreWolf|Floorp)\b.*$/i;

  function norm(v) {
    return String(v || "").trim();
  }

  function isRegularBrowser(win) {
    const cls = norm(win?.className || win?.class || win?.process || win?.processName).toLowerCase();
    const title = norm(win?.title);
    const tl = title.toLowerCase();
    // Explicit Electron/Chromium --app local AitherOS surfaces are native apps, not general web browsers
    if (
      cls.startsWith("chrome-127.0.0.1__")
      || cls.startsWith("chrome-localhost__")
      || cls.startsWith("chrome-app.aitherium.com__")
    ) {
      return false;
    }
    if (REGULAR_BROWSER_PROCESSES.has(cls)) {
      return true;
    }
    // Windows fallback when processName is absent: browser title suffix distinguishes Chrome/Edge tabs from native Antigravity
    if (!cls && BROWSER_TITLE_SUFFIX_RE.test(title)) {
      return true;
    }
    if (!cls && /\b(google chrome|chromium|microsoft\s+edge|mozilla firefox)\b/i.test(tl) && !/antigravity\.exe/.test(cls)) {
      return true;
    }
    return false;
  }

  function isNativeAntigravity(win) {
    if (isRegularBrowser(win)) return false;
    const cls = norm(win?.className || win?.class || win?.process || win?.processName).toLowerCase();
    const tl = norm(win?.title).toLowerCase();
    if (cls.includes("antigravity")) return true;
    if (!cls && /\bantigravity\b/.test(tl) && !BROWSER_TITLE_SUFFIX_RE.test(norm(win?.title))) return true;
    return false;
  }

  function classifyWindow(win) {
    const title = norm(win?.title);
    const cls = norm(win?.className || win?.class || win?.process || win?.processName);
    const cl = cls.toLowerCase();
    const tl = title.toLowerCase();
    const hay = `${cl} ${tl}`;

    // 1. Regular Web Browsers FIRST — NEVER impersonate standalone native AGY app!
    if (isRegularBrowser(win)) {
      let label = "Browser";
      let icon = "globe";
      let color = "#60A5FA";
      if (tl.includes("antigravity")) {
        label = "Web·AGY";
      } else if (tl.includes("youtube")) {
        label = "YouTube";
        icon = "music";
        color = "#F87171";
      } else if (tl.includes("github")) {
        label = "GitHub";
        icon = "code";
        color = "#E2E8F0";
      } else if (tl.includes("kaggle")) {
        label = "Kaggle";
      } else if (tl.includes("linkedin")) {
        label = "LinkedIn";
      } else if (tl.includes("openaw")) {
        label = "openAW";
      } else if (tl.includes("discord")) {
        label = "Discord";
        icon = "chat";
        color = "#818CF8";
      } else if (tl.includes("gmail") || tl.includes("mail")) {
        label = "Mail";
        icon = "mail";
        color = "#38BDF8";
      } else {
        const clean = title.replace(BROWSER_TITLE_SUFFIX_RE, "").trim();
        if (clean && !/^(new tab|chromium|google chrome|microsoft edge)$/i.test(clean) && !clean.startsWith("chrome-extension://")) {
          label = clean.slice(0, 9).trim();
        }
      }
      return { kind: "browser", label, stripLabel: label === "Web·AGY" ? "Web · AGY" : label, icon, color };
    }

    // 2. Native Standalone Antigravity App
    if (isNativeAntigravity(win)) {
      const cleaned = title
        .replace(/\s*[-—·]\s*(Google\s+Antigravity|Antigravity)\b.*$/i, "")
        .replace(/^Google\s+Antigravity\s*[-—·]\s*/i, "")
        .trim();
      const stripLabel = cleaned && !/^(antigravity|google antigravity)$/i.test(cleaned)
        ? `AGY · ${cleaned.slice(0, 14)}`
        : "AGY";
      return { kind: "agy", label: "AGY", stripLabel, icon: "zap", color: "#FACC15" };
    }

    // 3. Native AitherOS Surfaces (distinct icons & colors — zero identical gray globes)
    if (hay.includes("aitherone")) {
      return { kind: "aither", label: "AitherOne", stripLabel: "AitherOne", icon: "layers", color: "#38BDF8" };
    }
    if (hay.includes("fusion")) {
      return { kind: "aither", label: "Fusion", stripLabel: "Fusion", icon: "share", color: "#A78BFA" };
    }
    if (hay.includes("dreams") || hay.includes("daydream") || hay.includes("slumber")) {
      return { kind: "aither", label: "Dreams", stripLabel: "Dreams", icon: "brain", color: "#C084FC" };
    }
    if (hay.includes("six pillars") || hay.includes("6-pillars") || hay.includes("flamegraph") || cl.includes("__brain")) {
      return { kind: "aither", label: "6-Pillars", stripLabel: "6-Pillars", icon: "brain", color: "#34D399" };
    }
    if (hay.includes("command center") || hay.includes("mission control") || cl === "chrome-127.0.0.1__-default") {
      return { kind: "aither", label: "CmdCtr", stripLabel: "CmdCtr", icon: "compass", color: "#6EA8FE" };
    }
    if (hay.includes("control center")) {
      return { kind: "aither", label: "CtrlCtr", stripLabel: "CtrlCtr", icon: "grid", color: "#94A3B8" };
    }
    if (hay.includes("strata") || cl.includes("thunar") || cl === "explorer" || tl.includes("file explorer")) {
      return { kind: "files", label: hay.includes("strata") ? "Strata" : "Files", stripLabel: hay.includes("strata") ? "Strata" : "Files", icon: "folder", color: "#38BDF8" };
    }
    if (hay.includes("iris") || hay.includes("mediadirector") || hay.includes("media director")) {
      return { kind: "aither", label: "Iris", stripLabel: "Iris", icon: "image", color: "#F472B6" };
    }
    if (hay.includes("eusyra")) {
      return { kind: "aither", label: "Eusyra", stripLabel: "Eusyra", icon: "sparkles", color: "#A855F7" };
    }
    if (hay.includes("artcraft")) {
      return { kind: "aither", label: "ArtCraft", stripLabel: "ArtCraft", icon: "sparkles", color: "#EC4899" };
    }
    if (hay.includes("fairies") || hay.includes("beadspace")) {
      return { kind: "aither", label: "Fairies", stripLabel: "Fairies", icon: "sparkles", color: "#34D399" };
    }
    if (hay.includes("uprize")) {
      return { kind: "aither", label: "UprizeOS", stripLabel: "UprizeOS", icon: "compass", color: "#34D399" };
    }
    if (hay.includes("hearth") || hay.includes("homeos")) {
      return { kind: "aither", label: "Hearth", stripLabel: "Hearth", icon: "home", color: "#F5A642" };
    }
    if (hay.includes("darkmatter")) {
      return { kind: "aither", label: "DarkMatter", stripLabel: "DarkMatter", icon: "layers", color: "#A78BFA" };
    }
    if (hay.includes("capture studio") || cl.includes("__capture-studio") || cl.includes("awnix-capture")) {
      return { kind: "media", label: "Capture", stripLabel: "Capture", icon: "image", color: "#38BDF8" };
    }
    if (hay.includes("awcopilot") || hay.includes("awconnect") || cl.includes("sidepanel")) {
      return { kind: "aither", label: "Copilot", stripLabel: "Copilot", icon: "chat", color: "#22D3EE" };
    }
    if (hay.includes("discord")) {
      return { kind: "comms", label: "Discord", stripLabel: "Discord", icon: "chat", color: "#818CF8" };
    }
    if (cl.includes("awsh") || hay.includes("aithershell")) {
      return { kind: "term", label: hay.includes("aithershell") ? "AitherShell" : "awsh", stripLabel: hay.includes("aithershell") ? "AitherShell" : "awsh", icon: "term", color: "#22D3EE" };
    }
    if (
      cl.includes("foot") || cl.includes("windowsterminal") || cl.includes("wt")
      || cl.includes("powershell") || cl.includes("pwsh") || cl.includes("cmd")
      || cl.includes("kitty") || cl.includes("ghostty") || cl.includes("alacritty")
      || cl.includes("wezterm") || cl.includes("konsole") || tl.includes("terminal")
    ) {
      return { kind: "term", label: "Terminal", stripLabel: title ? title.slice(0, 16) : "Terminal", icon: "term", color: "#4ADE80" };
    }
    if (cl.includes("code") || cl.includes("cursor") || cl.includes("nvim") || cl.includes("zed") || cl.includes("windsurf") || tl.includes("visual studio")) {
      return { kind: "code", label: "Code", stripLabel: title ? title.slice(0, 16) : "Code", icon: "code", color: "#818CF8" };
    }
    if (cl.includes("awnix-settings") || tl === "settings" || tl.includes("aither settings")) {
      return { kind: "settings", label: "Settings", stripLabel: "Settings", icon: "grid", color: "#94A3B8" };
    }
    if (cl.includes("pavucontrol") || tl.includes("volume") || tl.includes("audio")) {
      return { kind: "app", label: "Audio", stripLabel: "Audio", icon: "volume", color: "#34D399" };
    }

    const fallback = (title.split(/\s+/)[0] || cls || "Window").slice(0, 9);
    return { kind: "app", label: fallback, stripLabel: title ? title.slice(0, 18) : fallback, icon: "grid", color: "#CBD5E1" };
  }

  /**
   * Infer semantic surface sizing class ("app" | "dialog" | "popover" | "utility" | "terminal" | "media" | "pip")
   * matching desktop/linux/awnix_wm.py::infer_surface_kind for cross-OS sizing parity.
   */
  function classifySurfaceKind(winOrKind) {
    if (typeof winOrKind === "string") {
      const k = winOrKind.trim().toLowerCase();
      if (k === "modal") return "dialog";
      if (["app", "dialog", "popover", "utility", "terminal", "media", "pip"].includes(k)) return k;
      return "app";
    }
    if (!winOrKind || typeof winOrKind !== "object") return "app";
    if (winOrKind.modal) return "dialog";
    if (winOrKind.pinned) return "pip";
    const cls = norm(winOrKind.className || winOrKind.class || winOrKind.process || winOrKind.processName).toLowerCase();
    const title = norm(winOrKind.title).toLowerCase();
    const hay = `${cls} ${title}`;
    if (
      cls.startsWith("xdg-desktop-portal") || cls.startsWith("org.freedesktop.impl.portal.")
      || cls.startsWith("pinentry") || cls.startsWith("polkit-")
      || cls === "zenity" || cls === "kdialog" || cls === "hyprpolkitagent"
    ) {
      return "dialog";
    }
    if (/popover|quick menu|picker|tooltip|drawer/.test(hay)) return "popover";
    if (/pavucontrol|volume|calculator|assistant panel|inspector/.test(hay)) return "utility";
    if (/aithershell|terminal|foot|kitty|ghostty|alacritty|wezterm|awsh/.test(hay)) return "terminal";
    if (/capture|iris|media|mpv|vlc|loupe/.test(hay)) return "media";
    if (/settings|preferences|confirm|dialog|open file|save as/.test(hay)) return "dialog";
    return "app";
  }

  /**
   * Clamp { x, y, width, height } strictly inside workArea so zero windows ever spawn off-screen.
   */
  function clampWindowBounds(rect, workArea, opts = {}) {
    const wa = workArea || {};
    const wx = Number.isFinite(Number(wa.x)) ? Math.round(Number(wa.x)) : 0;
    const wy = Number.isFinite(Number(wa.y)) ? Math.round(Number(wa.y)) : 0;
    const ww = Math.max(160, Math.round(Number(wa.width ?? wa.w ?? 1440) || 1440));
    const wh = Math.max(120, Math.round(Number(wa.height ?? wa.h ?? 900) || 900));
    const pad = Math.max(0, Math.round(Number(opts.margin ?? 0) || 0));
    const availW = Math.max(160, ww - pad * 2);
    const availH = Math.max(120, wh - pad * 2);
    const minW = Math.min(Math.max(120, Math.round(Number(opts.minWidth ?? 240) || 240)), availW);
    const minH = Math.min(Math.max(96, Math.round(Number(opts.minHeight ?? 160) || 160)), availH);

    const rw = Math.round(Number(rect?.width ?? rect?.w ?? minW) || minW);
    const rh = Math.round(Number(rect?.height ?? rect?.h ?? minH) || minH);
    const width = Math.max(minW, Math.min(availW, rw));
    const height = Math.max(minH, Math.min(availH, rh));

    const rx = Math.round(Number(rect?.x ?? wx + pad) || 0);
    const ry = Math.round(Number(rect?.y ?? wy + pad) || 0);
    let minX = wx + pad;
    let maxX = Math.max(minX, wx + ww - pad - width);
    let minY = wy + pad;
    let maxY = Math.max(minY, wy + wh - pad - height);
    if (opts.allowPartial) {
      const minVisX = Math.min(160, Math.max(80, Math.floor(width / 2)));
      const minVisY = Math.min(100, Math.max(64, Math.floor(height / 2)));
      minX = wx - Math.max(0, Math.floor(width * 0.4));
      maxX = wx + ww - minVisX;
      if (maxX < minX) { minX = wx + pad; maxX = wx + pad; }
      minY = wy;
      maxY = Math.max(wy, wy + wh - minVisY);
    }

    return {
      x: Math.max(minX, Math.min(maxX, rx)),
      y: Math.max(minY, Math.min(maxY, ry)),
      width,
      height,
    };
  }

  /**
   * Compute smart optically-centered, strictly on-screen default bounds for any window surface kind.
   */
  function computeDefaultWindowBounds(winOrKind, workArea, opts = {}) {
    const wa = workArea || { x: 0, y: 0, width: 1440, height: 900 };
    const wx = Number.isFinite(Number(wa.x)) ? Math.round(Number(wa.x)) : 0;
    const wy = Number.isFinite(Number(wa.y)) ? Math.round(Number(wa.y)) : 0;
    const ww = Math.max(320, Math.round(Number(wa.width ?? wa.w ?? 1440) || 1440));
    const wh = Math.max(240, Math.round(Number(wa.height ?? wa.h ?? 900) || 900));
    const kind = classifySurfaceKind(winOrKind);

    const profiles = {
      app: { wr: 0.78, hr: 0.82, minW: 720, maxW: 1440, minH: 480, maxH: 920, yBias: 0 },
      dialog: { wr: 0.42, hr: 0.50, minW: 420, maxW: 680, minH: 280, maxH: 560, yBias: -0.03 },
      popover: { wr: 0.28, hr: 0.44, minW: 340, maxW: 460, minH: 260, maxH: 520, yBias: -0.02 },
      utility: { wr: 0.36, hr: 0.72, minW: 420, maxW: 640, minH: 440, maxH: 840, yBias: 0 },
      terminal: { wr: 0.64, hr: 0.68, minW: 640, maxW: 1120, minH: 400, maxH: 720, yBias: 0 },
      media: { wr: 0.74, hr: 0.78, minW: 680, maxW: 1360, minH: 460, maxH: 880, yBias: 0 },
      pip: { wr: 0.34, hr: 0.36, minW: 360, maxW: 640, minH: 220, maxH: 400, yBias: 0 },
    };
    const p = profiles[kind] || profiles.app;
    const margin = (kind === "popover" || kind === "dialog" || kind === "pip") ? 12 : 8;

    let tw = opts.preferredWidth ? Math.round(Number(opts.preferredWidth)) : Math.max(p.minW, Math.min(p.maxW, Math.round(ww * p.wr)));
    let th = opts.preferredHeight ? Math.round(Number(opts.preferredHeight)) : Math.max(p.minH, Math.min(p.maxH, Math.round(wh * p.hr)));
    tw = Math.min(tw, Math.max(160, ww - margin * 2));
    th = Math.min(th, Math.max(120, wh - margin * 2));

    let tx;
    let ty;
    if (kind === "pip") {
      tx = wx + ww - tw - 16;
      ty = wy + 12;
    } else if (opts.parentRect && (kind === "dialog" || kind === "popover")) {
      const pr = opts.parentRect;
      const px = Math.round(Number(pr.x || 0));
      const py = Math.round(Number(pr.y || 0));
      const pw = Math.round(Number(pr.width ?? pr.w ?? tw));
      const ph = Math.round(Number(pr.height ?? pr.h ?? th));
      tx = px + Math.floor((pw - tw) / 2);
      ty = py + Math.floor((ph - th) / 2) + Math.round(ph * p.yBias);
    } else {
      tx = wx + Math.floor((ww - tw) / 2);
      ty = wy + Math.floor((wh - th) / 2) + Math.round(wh * p.yBias);
    }

    const step = Math.max(0, Math.round(Number(opts.cascadeIndex || 0) || 0));
    if (step > 0 && kind !== "dialog" && kind !== "popover" && kind !== "pip") {
      tx += (step % 6) * 28;
      ty += (step % 6) * 24;
    }

    return clampWindowBounds(
      { x: tx, y: ty, width: tw, height: th },
      { x: wx, y: wy, width: ww, height: wh },
      { minWidth: Math.min(p.minW, tw), minHeight: Math.min(p.minH, th), margin },
    );
  }

  /**
   * Compute crisp Aitherium snap/tile bounds for a layout key within workArea.
   */
  function computeSnapBounds(layout, workArea, opts = {}) {
    const wa = workArea || { x: 0, y: 0, width: 1440, height: 900 };
    const wx = Number.isFinite(Number(wa.x)) ? Math.round(Number(wa.x)) : 0;
    const wy = Number.isFinite(Number(wa.y)) ? Math.round(Number(wa.y)) : 0;
    const ww = Math.max(320, Math.round(Number(wa.width ?? wa.w ?? 1440) || 1440));
    const wh = Math.max(240, Math.round(Number(wa.height ?? wa.h ?? 900) || 900));
    const g = Math.max(0, Math.round(Number(opts.gap ?? 8) || 0));
    const key = String(layout || "center").trim().toLowerCase();
    const halfW = Math.max(160, Math.floor((ww - g) / 2));
    const halfH = Math.max(120, Math.floor((wh - g) / 2));
    let rect;
    if (key === "left") rect = { x: wx, y: wy, width: halfW, height: wh };
    else if (key === "right") rect = { x: wx + ww - halfW, y: wy, width: halfW, height: wh };
    else if (key === "top") rect = { x: wx, y: wy, width: ww, height: halfH };
    else if (key === "bottom") rect = { x: wx, y: wy + wh - halfH, width: ww, height: halfH };
    else if (key === "left-wide") rect = { x: wx, y: wy, width: Math.max(240, Math.round((ww - g) * 0.65)), height: wh };
    else if (key === "right-narrow") {
      const wWide = Math.max(240, Math.round((ww - g) * 0.65));
      const wNar = Math.max(200, ww - g - wWide);
      rect = { x: wx + ww - wNar, y: wy, width: wNar, height: wh };
    } else if (key === "top-left") rect = { x: wx, y: wy, width: halfW, height: halfH };
    else if (key === "top-right") rect = { x: wx + ww - halfW, y: wy, width: halfW, height: halfH };
    else if (key === "bottom-left") rect = { x: wx, y: wy + wh - halfH, width: halfW, height: halfH };
    else if (key === "bottom-right") rect = { x: wx + ww - halfW, y: wy + wh - halfH, width: halfW, height: halfH };
    else if (key === "max") rect = { x: wx, y: wy, width: ww, height: wh };
    else {
      const cw = Math.max(480, Math.min(ww, Math.round(ww * 0.80)));
      const ch = Math.max(320, Math.min(wh, Math.round(wh * 0.86)));
      rect = { x: wx + Math.floor((ww - cw) / 2), y: wy + Math.floor((wh - ch) / 2), width: cw, height: ch };
    }
    return clampWindowBounds(rect, { x: wx, y: wy, width: ww, height: wh }, { minWidth: 160, minHeight: 120, margin: 0 });
  }

  function isMinimized(win) {
    if (!win) return false;
    if (win.minimized || win.docked) return true;
    const wsId = Number(win.workspace ?? win.ws_id ?? 1);
    return Number.isFinite(wsId) && wsId < 0;
  }

  /**
   * Sort DOCK windows: minimized/docked windows FIRST (zero guessing when you
   * minimize via gesture!), then open windows by workspace / original order.
   */
  function sortDockWindows(windows) {
    const arr = Array.isArray(windows) ? windows.filter((w) => w && (w.hwnd || w.address)) : [];
    const docked = [];
    const open = [];
    for (const w of arr) {
      if (isMinimized(w)) docked.push(w);
      else open.push(w);
    }
    open.sort((a, b) => {
      const wa = Number(a.workspace ?? a.ws_id ?? 1) || 1;
      const wb = Number(b.workspace ?? b.ws_id ?? 1) || 1;
      return wa - wb;
    });
    return [...docked, ...open];
  }

  /**
   * Format a slice of DOCK windows with unique labels (#1/#2 disambiguation),
   * minimized `↓` prefix, other-workspace `2·` prefix, colors, and rich tooltips.
   */
  function formatDockSlots(windows, { activeWorkspace = 1 } = {}) {
    const sorted = sortDockWindows(windows);
    const classified = sorted.map((w) => ({ w, meta: classifyWindow(w) }));
    const counts = Object.create(null);
    for (const item of classified) {
      counts[item.meta.label] = (counts[item.meta.label] || 0) + 1;
    }
    const seen = Object.create(null);
    return classified.map(({ w, meta }, i) => {
      const hwnd = String(w.hwnd || w.address || "");
      const docked = isMinimized(w);
      const focused = Boolean(w.active || w.focused) && !docked;
      const wsId = Number(w.workspace ?? w.ws_id ?? activeWorkspace) || activeWorkspace;
      let base = meta.label;
      if (counts[base] > 1) {
        seen[base] = (seen[base] || 0) + 1;
        base = `${base.slice(0, 7).trim()}#${seen[base]}`;
      }
      let displayLabel = base;
      let stateClass = "running";
      let color = meta.color;
      let stateHeader = wsId > 0 ? `○ OPEN (Desktop ${wsId})` : "○ OPEN";
      let actionHint = `Click or F${(i % 10) + 1} to focus · Right-click to close`;

      if (docked) {
        displayLabel = `↓${base}`;
        stateClass = "docked";
        color = "#FACC15";
        stateHeader = "⬇ MINIMIZED (Docked)";
        actionHint = `Click or F${(i % 10) + 1} to restore · Right-click to close`;
      } else if (focused) {
        stateClass = "focused-win";
        color = "#6EA8FE";
        stateHeader = wsId > 0 ? `● ACTIVE (Desktop ${wsId})` : "● ACTIVE";
        actionHint = "Click to minimize to dock · Right-click to close";
      } else if (wsId > 0 && activeWorkspace > 0 && wsId !== activeWorkspace) {
        displayLabel = `${wsId}·${base}`;
      }

      const fullTitle = norm(w.title) || norm(w.className || w.class || w.process) || "Window";
      return {
        hwnd,
        k: `F${(i % 10) + 1}`,
        ic: meta.icon,
        lb: displayLabel,
        baseLabel: meta.label,
        color,
        stateClass,
        docked,
        focused,
        workspace: wsId,
        title: `${stateHeader} · ${meta.label}\n${fullTitle}\n${actionHint}`,
        raw: w,
      };
    });
  }

  return {
    REGULAR_BROWSER_PROCESSES,
    isRegularBrowser,
    isNativeAntigravity,
    classifyWindow,
    classifySurfaceKind,
    clampWindowBounds,
    computeDefaultWindowBounds,
    computeSnapBounds,
    isMinimized,
    sortDockWindows,
    formatDockSlots,
  };
});
