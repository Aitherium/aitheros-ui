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
    "opera",
  ]);

  const BROWSER_TITLE_SUFFIX_RE = /\s*[-—·]\s*(Google Chrome|Chromium|Microsoft.{0,2}Edge|Mozilla Firefox|Brave|Vivaldi|Opera)\b.*$/i;

  function norm(v) {
    return String(v || "").trim();
  }

  function isRegularBrowser(win) {
    const cls = norm(win?.className || win?.class || win?.process || win?.processName).toLowerCase();
    const title = norm(win?.title);
    const tl = title.toLowerCase();
    // Explicit Electron/Chromium --app local AitherOS surfaces are native apps, not general web browsers
    if (cls.startsWith("chrome-127.0.0.1__") || cls.startsWith("chrome-app.aitherium.com__")) {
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
      return { kind: "aither", label: "CmdCtr", stripLabel: "CmdCtr", icon: "compass", color: "#00E5FF" };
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
    if (hay.includes("awcopilot") || hay.includes("awconnect") || cl.includes("sidepanel")) {
      return { kind: "aither", label: "Copilot", stripLabel: "Copilot", icon: "chat", color: "#22D3EE" };
    }
    if (hay.includes("discord")) {
      return { kind: "comms", label: "Discord", stripLabel: "Discord", icon: "chat", color: "#818CF8" };
    }
    if (cl.includes("awsh")) {
      return { kind: "term", label: "awsh", stripLabel: "awsh", icon: "term", color: "#22D3EE" };
    }
    if (cl.includes("foot") || cl.includes("windowsterminal") || cl.includes("wt") || cl.includes("powershell") || cl.includes("pwsh") || cl.includes("cmd") || cl.includes("kitty") || tl.includes("terminal")) {
      return { kind: "term", label: "Terminal", stripLabel: title ? title.slice(0, 16) : "Terminal", icon: "term", color: "#4ADE80" };
    }
    if (cl.includes("code") || cl.includes("cursor") || cl.includes("nvim") || cl.includes("zed") || cl.includes("windsurf") || tl.includes("visual studio")) {
      return { kind: "code", label: "Code", stripLabel: title ? title.slice(0, 16) : "Code", icon: "code", color: "#818CF8" };
    }
    if (cl.includes("pavucontrol") || tl.includes("volume") || tl.includes("audio")) {
      return { kind: "app", label: "Audio", stripLabel: "Audio", icon: "volume", color: "#34D399" };
    }

    const fallback = (title.split(/\s+/)[0] || cls || "Window").slice(0, 9);
    return { kind: "app", label: fallback, stripLabel: title ? title.slice(0, 18) : fallback, icon: "grid", color: "#CBD5E1" };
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
        color = "#00E5FF";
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
    isMinimized,
    sortDockWindows,
    formatDockSlots,
  };
});
