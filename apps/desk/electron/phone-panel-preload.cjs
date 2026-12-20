"use strict";

/** Bridge for phone-panel.html (owned by phone-panel.cjs): state, verbs, live WebCodecs video, and touch/key input. */
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("aitherPhone", {
  state: () => ipcRenderer.invoke("phone-panel:state"),
  act: (verb, arg) => ipcRenderer.invoke("phone-panel:act", String(verb || ""), arg),
  input: (ev) => ipcRenderer.send("phone-panel:input", ev),
  pushSnapshot: (dataUrl, width, height) => ipcRenderer.send("phone-panel:snapshot", { dataUrl, width, height }),
  close: () => ipcRenderer.invoke("phone-panel:close"),
  onChange: (fn) => {
    const listener = (_event, value) => { try { fn(value); } catch { /* page bug stays in the page */ } };
    ipcRenderer.on("phone-panel:changed", listener);
    return () => ipcRenderer.removeListener("phone-panel:changed", listener);
  },
  onVideo: (fn) => {
    const listener = (_event, packet) => { try { fn(packet); } catch { /* decoder bug isolated */ } };
    ipcRenderer.on("phone-panel:video", listener);
    return () => ipcRenderer.removeListener("phone-panel:video", listener);
  },
});
