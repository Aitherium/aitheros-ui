"use strict";

/**
 * proton-bridge.cjs -- sovereign Proton integration for awdesk & AitherBrowser.
 *
 * Bridges:
 *   1. Local AitherMail + Proton Mail Bridge (https://127.0.0.1:8205, IMAP :1143, SMTP :1025)
 *   2. Proton Pass CLI (`pass-cli`) for vault status & zero-log password sync into AitherBrowser
 *   3. Proton web suite URLs (Mail, Pass, Drive, Calendar, VPN, Lumo)
 *
 * Pure Node (zero Electron dependencies). Never logs passwords or secrets.
 */

const childProcess = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const https = require("node:https");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");
const { internalCaOptionsForHost } = require("./internal-ca.cjs");

const PROTON_SERVICES = Object.freeze({
  mail: "https://mail.proton.me",
  pass: "https://pass.proton.me",
  drive: "https://drive.proton.me",
  calendar: "https://calendar.proton.me",
  vpn: "https://account.proton.me/u/0/vpn",
  lumo: "https://lumo.proton.me",
});

function findPassCli({ env = process.env, home = os.homedir(), fsImpl = fs, platform = process.platform } = {}) {
  const isWin = platform === "win32";
  const accessMode = isWin ? fs.constants.F_OK : fs.constants.X_OK;
  const binNames = isWin ? ["pass-cli.exe", "pass-cli"] : ["pass-cli"];
  const candidates = [
    env.PROTON_PASS_CLI || "",
    ...binNames.map((b) => path.join(home, ".local", "bin", b)),
    ...(isWin && env.LOCALAPPDATA ? [path.join(env.LOCALAPPDATA, "Programs", "ProtonPass", "pass-cli.exe")] : []),
    "/usr/local/bin/pass-cli",
    "/usr/bin/pass-cli",
  ];
  for (const dir of String(env.PATH || "").split(path.delimiter).filter(Boolean)) {
    for (const b of binNames) candidates.push(path.join(dir, b));
  }
  for (const p of candidates) {
    if (!p) continue;
    try {
      fsImpl.accessSync(p, accessMode);
      return p;
    } catch { /* next */ }
  }
  return "";
}

function probeTcp(host, port, timeoutMs = 600) {
  return new Promise((resolve) => {
    const sock = net.createConnection({ host, port });
    let done = false;
    const finish = (ok) => {
      if (done) return;
      done = true;
      try { sock.destroy(); } catch { /* ignore */ }
      resolve(ok);
    };
    sock.setTimeout(timeoutMs, () => finish(false));
    sock.once("connect", () => finish(true));
    sock.once("error", () => finish(false));
  });
}

function probeAitherMailOnce(baseUrl, timeoutMs = 1200) {
  return new Promise((resolve) => {
    let parsed;
    try { parsed = new URL(`${String(baseUrl).replace(/\/+$/, "")}/health`); } catch {
      return resolve({ ok: false, error: "invalid AitherMail URL" });
    }
    const mod = parsed.protocol === "https:" ? https : http;
    const req = mod.request(parsed, {
      method: "GET",
      timeout: timeoutMs,
      ...(parsed.protocol === "https:" ? internalCaOptionsForHost(parsed.hostname) : {}),
    }, (res) => {
      let body = "";
      res.setEncoding("utf8");
      res.on("data", (chunk) => { if (body.length < 32768) body += chunk; });
      res.on("end", () => {
        try {
          const data = JSON.parse(body || "{}");
          resolve({
            ok: res.statusCode >= 200 && res.statusCode < 300,
            url: `${parsed.protocol}//${parsed.host}`,
            status: res.statusCode,
            service: data.service || "Mail",
            healthy: data.status === "healthy" || (res.statusCode >= 200 && res.statusCode < 300),
            uptimeSeconds: Number(data.uptime_seconds || 0),
          });
        } catch {
          resolve({ ok: res.statusCode >= 200 && res.statusCode < 300, url: `${parsed.protocol}//${parsed.host}`, status: res.statusCode });
        }
      });
    });
    req.on("timeout", () => { req.destroy(); resolve({ ok: false, error: "timeout" }); });
    req.on("error", (err) => resolve({ ok: false, error: err && err.message ? err.message : String(err) }));
    req.end();
  });
}

async function probeAitherMail(baseUrl = "https://127.0.0.1:8205", timeoutMs = 1200) {
  const first = await probeAitherMailOnce(baseUrl, timeoutMs);
  if (first.ok) return first;
  if (/^https:\/\//i.test(String(baseUrl)) && /EPROTO|WRONG_VERSION_NUMBER|ECONNRESET/i.test(String(first.error || ""))) {
    const httpFallback = await probeAitherMailOnce(String(baseUrl).replace(/^https:\/\//i, "http://"), timeoutMs);
    if (httpFallback.ok) return httpFallback;
  }
  return first;
}

function runExec(bin, args, { execFileImpl = childProcess.execFile, timeoutMs = 5000, env = process.env } = {}) {
  return new Promise((resolve) => {
    try {
      execFileImpl(bin, args, { timeout: timeoutMs, maxBuffer: 2 * 1024 * 1024, env }, (err, stdout, stderr) => {
        resolve({
          ok: !err,
          stdout: String(stdout || ""),
          stderr: String(stderr || ""),
          error: err ? err.message : "",
        });
      });
    } catch (err) {
      resolve({ ok: false, stdout: "", stderr: "", error: err && err.message ? err.message : String(err) });
    }
  });
}

function normalizeProtonServiceUrl(service) {
  const key = String(service || "mail").trim().toLowerCase();
  return PROTON_SERVICES[key] || PROTON_SERVICES.mail;
}

function extractPassCliLogins(payload) {
  const items = Array.isArray(payload)
    ? payload
    : (payload && (Array.isArray(payload.items) ? payload.items : Array.isArray(payload.data) ? payload.data : [])) || [];
  const out = [];
  for (const item of items) {
    if (!item || typeof item !== "object") continue;
    const content = item.content || item.data || item;
    const login = content.login || content.Login || content;
    const password = String(login.password || "").trim();
    const username = String(login.email || login.username || "").trim();
    const urls = Array.isArray(login.urls) ? login.urls
      : Array.isArray(login.websites) ? login.websites
        : login.url ? [login.url] : [];
    if (!password || !urls.length) continue;
    for (const rawUrl of urls) {
      let u;
      try {
        const s = /^https?:\/\//i.test(String(rawUrl)) ? String(rawUrl) : `https://${rawUrl}`;
        u = new URL(s);
      } catch {
        continue;
      }
      if (u.protocol !== "http:" && u.protocol !== "https:") continue;
      out.push({ origin: u.origin, url: u.href, username, password });
    }
  }
  return out;
}

function createProtonBridge({
  env = process.env,
  home = os.homedir(),
  fsImpl = fs,
  execFileImpl = childProcess.execFile,
  probeMailImpl = probeAitherMail,
  probeTcpImpl = probeTcp,
  mailUrl = env.AITHER_MAIL_URL || "https://127.0.0.1:8205",
} = {}) {
  async function passCliStatus() {
    const bin = findPassCli({ env, home, fsImpl });
    if (!bin) return { installed: false, binary: "", authenticated: false, version: "" };
    const [ver, info] = await Promise.all([
      runExec(bin, ["--version"], { execFileImpl, timeoutMs: 2500, env }),
      runExec(bin, ["info"], { execFileImpl, timeoutMs: 3000, env }),
    ]);
    const combined = `${info.stdout}\n${info.stderr}`;
    const needsLogin = !info.ok || /not logged in|pass-cli login|forcing logout|unauthenticated/i.test(combined);
    return {
      installed: true,
      binary: bin,
      version: (ver.stdout || ver.stderr || "").trim().split(/\r?\n/)[0] || "",
      authenticated: !needsLogin,
      needsLogin,
    };
  }

  async function status() {
    const [aitherMail, imapUp, smtpUp, passCli] = await Promise.all([
      probeMailImpl(mailUrl, 1200),
      probeTcpImpl("127.0.0.1", 1143, 500),
      probeTcpImpl("127.0.0.1", 1025, 500),
      passCliStatus(),
    ]);
    return {
      ok: true,
      aitherMail: { url: mailUrl, ...aitherMail },
      protonBridge: { imap1143: Boolean(imapUp), smtp1025: Boolean(smtpUp), online: Boolean(imapUp || smtpUp) },
      protonPass: passCli,
      services: PROTON_SERVICES,
    };
  }

  async function syncPassToVault({ vault } = {}) {
    if (!vault || typeof vault.add !== "function") {
      return { ok: false, imported: 0, skipped: 0, error: "browser password vault unavailable" };
    }
    const pstat = await passCliStatus();
    if (!pstat.installed) {
      return { ok: false, imported: 0, skipped: 0, error: "pass-cli not installed" };
    }
    if (!pstat.authenticated) {
      return {
        ok: false,
        needsLogin: true,
        command: "pass-cli login",
        imported: 0,
        skipped: 0,
        error: "Proton Pass CLI needs login — run `pass-cli login` in AitherShell first.",
      };
    }
    const res = await runExec(pstat.binary, ["item", "list", "--output", "json"], { execFileImpl, timeoutMs: 12000, env });
    if (!res.ok) {
      return { ok: false, imported: 0, skipped: 0, error: res.stderr.trim() || res.error || "pass-cli item list failed" };
    }
    let parsed;
    try {
      parsed = JSON.parse(res.stdout || "[]");
    } catch (err) {
      return { ok: false, imported: 0, skipped: 0, error: `invalid pass-cli JSON: ${err.message}` };
    }
    const rows = extractPassCliLogins(parsed);
    const existing = new Set(
      (typeof vault.list === "function" ? vault.list() : [])
        .map((e) => `${String(e.origin || "").toLowerCase()}|${String(e.username || "").toLowerCase()}`),
    );
    let imported = 0;
    let skipped = 0;
    for (const r of rows) {
      const key = `${r.origin.toLowerCase()}|${r.username.toLowerCase()}`;
      if (existing.has(key)) { skipped++; continue; }
      try {
        const added = await vault.add({ origin: r.origin, username: r.username, password: r.password });
        if (added === false || (added && added.ok === false)) skipped++;
        else { imported++; existing.add(key); }
      } catch {
        skipped++;
      }
    }
    return { ok: true, found: rows.length, imported, skipped };
  }

  return {
    status,
    syncPassToVault,
    serviceUrl: normalizeProtonServiceUrl,
    services: PROTON_SERVICES,
  };
}

module.exports = {
  PROTON_SERVICES,
  createProtonBridge,
  extractPassCliLogins,
  findPassCli,
  normalizeProtonServiceUrl,
};
