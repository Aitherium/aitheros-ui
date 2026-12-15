(() => {
  "use strict";
  try {
    const parentWin = window.parent;
    if (parentWin && parentWin !== window) {
      if (parentWin.__aitherShellHost) {
        window.aitherShell = parentWin.__aitherShellHost;
      }
      if (parentWin.__aitherRadialHost) {
        window.aitherRadial = parentWin.__aitherRadialHost;
      }
      window.addEventListener("keydown", (ev) => {
        if (ev.key === "F9" || ev.key === "F10" || ev.key === "Escape") {
          try {
            parentWin.__aitherHostKey?.(ev.key);
            if (ev.key === "F9" || ev.key === "F10") ev.preventDefault();
          } catch {}
        }
      });
    }
  } catch (err) {
    console.warn("[aither-bridge-shim] bridge attach skipped:", err);
  }
})();
