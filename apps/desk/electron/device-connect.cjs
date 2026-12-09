"use strict";

/**
 * The "Connect this computer" window (device-connect.html):
 *   - Primary path: RFC 8628 Device Flow (desk-oidc.cjs -> https://aitherium.com/auth/device)
 *     writing the session to ~/.aither/auth.json (no manual code typing required).
 *   - Skips first-run auto-open whenever this computer is already enrolled OR already has
 *     valid credentials/identity in ~/.aither/auth.json or ~/.aither/node_auth.json.
 *   - Collapsed legacy fallback: manual 8-char Family fleet pairing code (runtime.enrollCode).
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const PAGE = "https://app.aitherium.com/family/device";
const DEVICE_AUTH_PAGE = "https://aitherium.com/auth/device";
const CODE = /^[A-Z0-9]{6,16}$/;

function readJsonQuiet(filePath, fsImpl = fs) {
  try {
    if (!fsImpl.existsSync(filePath)) return null;
    const parsed = JSON.parse(fsImpl.readFileSync(filePath, "utf8"));
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

/**
 * Detect whether this machine is already signed in or provisioned via
 * ~/.aither/auth.json or ~/.aither/node_auth.json (optionally paired with device.json).
 * Never returns secret token values — only non-secret identity metadata.
 */
function readProvisionedIdentity({ homeDir = os.homedir(), fsImpl = fs } = {}) {
  const aitherDir = path.join(homeDir, ".aither");
  const authPath = path.join(aitherDir, "auth.json");
  try {
    if (fsImpl.existsSync(authPath)) {
      const raw = fsImpl.readFileSync(authPath, "utf8");
      try {
        const deskSession = require("./desk-session.cjs");
        const picked = deskSession.pickAuthStoreToken?.(raw);
        if (picked && picked.token) {
          return {
            provisioned: true,
            source: "auth.json",
            deviceId: picked.username || picked.profile || "signed-in",
          };
        }
      } catch { /* fallback to direct JSON check */ }
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") {
        const topTok = String(parsed.access_token || parsed.token || "").trim();
        if (topTok) {
          return {
            provisioned: true,
            source: "auth.json",
            deviceId: String(parsed.username || parsed.user?.username || "signed-in"),
          };
        }
        const profiles = parsed.profiles && typeof parsed.profiles === "object" ? parsed.profiles : {};
        for (const [name, p] of Object.entries(profiles)) {
          if (p && typeof p === "object" && String(p.access_token || p.token || "").trim()) {
            return {
              provisioned: true,
              source: "auth.json",
              deviceId: String(p.user?.username || name || "signed-in"),
            };
          }
        }
      }
    }
  } catch { /* ignore */ }

  const nodeAuth = readJsonQuiet(path.join(aitherDir, "node_auth.json"), fsImpl);
  if (nodeAuth) {
    const hasCred = Boolean(
      String(
        nodeAuth.access_token || nodeAuth.token || nodeAuth.node_token
        || nodeAuth.api_key || nodeAuth.jwt || nodeAuth.bearer
        || nodeAuth.device_id || nodeAuth.node_id || ""
      ).trim(),
    );
    if (hasCred) {
      const deviceInfo = readJsonQuiet(path.join(aitherDir, "device.json"), fsImpl);
      const id = String(
        deviceInfo?.device_id || deviceInfo?.node_id || deviceInfo?.hostname
        || nodeAuth.device_id || nodeAuth.node_id || nodeAuth.hostname || os.hostname() || "provisioned"
      ).trim();
      return { provisioned: true, source: "node_auth.json", deviceId: id };
    }
  }

  return null;
}

function createDeviceConnect({ BrowserWindow, ipcMain, shell, runtime, dataDir, homeDir = os.homedir() }) {
  let win = null;
  let flowInFlight = false;
  const shownFlag = path.join(dataDir, "device", "connect-shown");

  ipcMain.handle("device-connect:enroll", async (event, code) => {
    if (!win || event.sender !== win.webContents) return { ok: false };
    const c = String(code || "").trim().toUpperCase();
    if (!CODE.test(c)) return { ok: false, status: 400 };
    return runtime.enrollCode(c);
  });

  ipcMain.handle("device-connect:open-page", (event, kind) => {
    if (win && event.sender === win.webContents) {
      void shell.openExternal(kind === "family" ? PAGE : DEVICE_AUTH_PAGE);
    }
  });

  ipcMain.handle("device-connect:state", (event) => {
    if (!win || event.sender !== win.webContents) return null;
    const st = runtime?.identity?.enrolled?.();
    if (st) return { deviceId: st.deviceId, source: "enrolled", provisioned: true };
    return readProvisionedIdentity({ homeDir });
  });

  ipcMain.handle("device-connect:start-device-flow", async (event) => {
    if (!win || event.sender !== win.webContents) return { ok: false, error: "unauthorized" };
    if (flowInFlight) return { ok: false, error: "Sign-in is already in progress." };
    flowInFlight = true;
    try {
      const oidc = require("./desk-oidc.cjs");
      const deskSession = require("./desk-session.cjs");
      const challenge = await oidc.deviceStart({
        clientName: `AitherOS desk (${os.hostname() || "this PC"})`,
      });
      const verifyUrl = challenge.verification_uri_complete || challenge.verification_uri || DEVICE_AUTH_PAGE;
      try {
        if (win && !win.isDestroyed()) {
          win.webContents.send("device-connect:flow-code", {
            userCode: String(challenge.user_code || ""),
            verificationUri: String(challenge.verification_uri || DEVICE_AUTH_PAGE),
          });
        }
      } catch { /* ignore */ }
      await shell.openExternal(verifyUrl);
      const tokenBody = await oidc.devicePoll({ challenge });
      deskSession.writeAuthStore(tokenBody, { homeDir });
      const user = tokenBody && tokenBody.user && typeof tokenBody.user === "object" ? tokenBody.user : {};
      return {
        ok: true,
        source: "device-flow",
        deviceId: String(user.username || user.email || os.hostname() || "signed-in"),
      };
    } catch (err) {
      return {
        ok: false,
        error: String((err && err.message) || "Device sign-in could not complete."),
      };
    } finally {
      flowInFlight = false;
    }
  });

  function open() {
    if (win && !win.isDestroyed()) {
      win.show();
      win.focus();
      return win;
    }
    win = new BrowserWindow({
      width: 520,
      height: 460,
      resizable: false,
      title: "Connect this computer",
      backgroundColor: "#0C0E13",
      autoHideMenuBar: true,
      webPreferences: {
        preload: path.join(__dirname, "device-connect-preload.cjs"),
        contextIsolation: true,
        sandbox: true,
        nodeIntegration: false,
      },
    });
    win.on("closed", () => { win = null; });
    win.loadFile(path.join(__dirname, "device-connect.html"));
    return win;
  }

  /** On first run of an unconnected computer, once. Never nags provisioned/signed-in machines. */
  function maybeOpenFirstRun() {
    if (runtime?.identity?.enrolled?.() || readProvisionedIdentity({ homeDir }) || fs.existsSync(shownFlag)) {
      return false;
    }
    try {
      fs.mkdirSync(path.dirname(shownFlag), { recursive: true });
      fs.writeFileSync(shownFlag, String(Date.now()));
    } catch { /* shown again next time: harmless */ }
    open();
    return true;
  }

  return { open, maybeOpenFirstRun };
}

module.exports = { CODE, PAGE, DEVICE_AUTH_PAGE, readProvisionedIdentity, createDeviceConnect };
