"use strict";

/**
 * browser-edge-import.cjs -- bring the owner's Microsoft Edge data into the Aither Browser.
 *
 * Bookmarks come from each profile's Bookmarks JSON. History comes from a COPY of
 * the profile's History SQLite file, because Edge holds a lock on it while it runs;
 * the copy lives in a temp dir we create and is removed by that exact path.
 *
 * Passwords are never read from Edge's own database: it is encrypted with DPAPI
 * and app-bound keys, and breaking that would be the wrong kind of clever. The
 * owner exports a CSV at edge://settings/passwords and we read that instead.
 * Password values are never logged and never leave the vault call.
 *
 * Everything here takes its fs, sqlite, library and vault as arguments, so the
 * tests need neither Electron nor a real Edge.
 */

const nodeCrypto = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

/** Microseconds between 1601-01-01 and 1970-01-01, the Chromium time epoch offset. */
const CHROMIUM_EPOCH_OFFSET_MS = 11644473600000;
const MAX_TITLE = 200;

function webUrl(url) {
  try {
    const u = new URL(String(url || ""));
    if (u.protocol !== "http:" && u.protocol !== "https:") return null;
    if (u.username || u.password) return null;
    return u;
  } catch {
    return null;
  }
}

function cleanTitle(title, url) {
  const t = String(title || "").trim().slice(0, MAX_TITLE);
  return t || url;
}

/**
 * Convert a Chromium timestamp (microseconds since 1601-01-01 UTC) to ms since the Unix epoch.
 * @param {number|bigint} micros
 * @returns {number} 0 when the input is empty or invalid.
 */
function chromiumTimeToMs(micros) {
  const n = typeof micros === "bigint" ? Number(micros / 1000n) : Math.floor(Number(micros) / 1000);
  if (!Number.isFinite(n) || n <= 0) return 0;
  return n - CHROMIUM_EPOCH_OFFSET_MS;
}

/**
 * Every Edge profile that holds bookmarks or history.
 * @param {{localAppData?: string, fsImpl?: typeof fs}} [opts]
 * @returns {{name: string, dir: string}[]}
 */
function edgeProfileDirs({ localAppData = process.env.LOCALAPPDATA, fsImpl = fs } = {}) {
  if (!localAppData) return [];
  const userData = path.join(localAppData, "Microsoft", "Edge", "User Data");
  let names;
  try {
    const state = JSON.parse(fsImpl.readFileSync(path.join(userData, "Local State"), "utf8"));
    names = (state && state.profile && state.profile.info_cache) || {};
  } catch {
    names = {};
  }
  let entries;
  try {
    entries = fsImpl.readdirSync(userData, { withFileTypes: true });
  } catch {
    return [];
  }
  const out = [];
  for (const e of entries) {
    if (!e.isDirectory()) continue;
    if (e.name !== "Default" && !/^Profile \d+$/.test(e.name)) continue;
    const dir = path.join(userData, e.name);
    const has = (f) => {
      try {
        return fsImpl.existsSync(path.join(dir, f));
      } catch {
        return false;
      }
    };
    if (!has("Bookmarks") && !has("History")) continue;
    const display = names[e.name] && typeof names[e.name].name === "string" && names[e.name].name.trim();
    out.push({ name: display || e.name, dir });
  }
  const rank = (d) => (path.basename(d) === "Default" ? -1 : Number(path.basename(d).replace(/\D/g, "")) || 0);
  return out.sort((a, b) => rank(a.dir) - rank(b.dir));
}

/**
 * Flatten a Chromium Bookmarks file into a list. Folder names are joined with "/".
 * @param {string|object} json the file text or its parsed object
 * @returns {{url: string, title: string, folder: string}[]}
 */
function parseBookmarks(json) {
  let data = json;
  if (typeof json === "string") {
    try {
      data = JSON.parse(json);
    } catch {
      return [];
    }
  }
  const roots = (data && data.roots) || {};
  const out = [];
  function walk(node, folder) {
    if (!node || typeof node !== "object") return;
    if (node.type === "url") {
      const u = webUrl(node.url);
      if (u) out.push({ url: u.href, title: cleanTitle(node.name, u.href), folder });
      return;
    }
    if (Array.isArray(node.children)) {
      for (const child of node.children) {
        const sub = child && child.type === "folder" ? (folder ? `${folder}/${child.name || ""}` : String(child.name || "")) : folder;
        walk(child, sub);
      }
    }
  }
  for (const key of ["bookmark_bar", "other", "synced"]) {
    const root = roots[key];
    if (root) walk(root, String(root.name || key));
  }
  return out;
}

/**
 * Read Edge history from a copy of the locked History file.
 * @param {string} historyPath
 * @param {{limit?: number, sqlite?: {DatabaseSync: Function}, tmpRoot?: string}} [opts]
 * @returns {{ok: boolean, entries: {url: string, title: string, at: number, count: number}[], error?: string}}
 */
function readHistory(historyPath, { limit = 2000, sqlite, tmpRoot = os.tmpdir() } = {}) {
  let lib = sqlite;
  if (!lib) {
    try {
      lib = require("node:sqlite");
    } catch (err) {
      return { ok: false, entries: [], error: `node:sqlite unavailable: ${err.message}` };
    }
  }
  if (!lib || typeof lib.DatabaseSync !== "function") return { ok: false, entries: [], error: "node:sqlite unavailable" };
  if (!historyPath || !fs.existsSync(historyPath)) return { ok: false, entries: [], error: "History file not found" };

  let tmpDir = null;
  let db = null;
  try {
    tmpDir = fs.mkdtempSync(path.join(tmpRoot, "aither-edge-history-"));
    const copy = path.join(tmpDir, "History");
    fs.copyFileSync(historyPath, copy);
    for (const side of ["-wal", "-journal"]) {
      if (fs.existsSync(historyPath + side)) fs.copyFileSync(historyPath + side, copy + side);
    }
    // A copied WAL needs a writable open to be replayed; the copy is ours alone.
    const hasWal = fs.existsSync(copy + "-wal");
    db = new lib.DatabaseSync(copy, { readOnly: !hasWal });
    const n = Math.max(1, Math.min(Number(limit) || 2000, 100000));
    // Over-fetch so skipped non-web rows do not shrink the result below the limit.
    const stmt = db.prepare("SELECT url, title, visit_count, last_visit_time FROM urls WHERE hidden = 0 ORDER BY last_visit_time DESC LIMIT ?");
    // Chromium times (~1.3e16) exceed Number.MAX_SAFE_INTEGER; read them as BigInt.
    stmt.setReadBigInts(true);
    const rows = stmt.all(n * 2);
    const entries = [];
    for (const r of rows) {
      const u = webUrl(r.url);
      if (!u) continue;
      entries.push({ url: u.href, title: cleanTitle(r.title, u.href), at: chromiumTimeToMs(r.last_visit_time), count: Number(r.visit_count) || 1 });
      if (entries.length >= n) break;
    }
    return { ok: true, entries };
  } catch (err) {
    return { ok: false, entries: [], error: err.message };
  } finally {
    try {
      if (db) db.close();
    } catch {
      /* already closed */
    }
    if (tmpDir) {
      try {
        fs.rmSync(tmpDir, { recursive: true, force: true });
      } catch {
        /* temp dir is ours; the OS reclaims it */
      }
    }
  }
}

/** RFC 4180 CSV: quoted fields, embedded commas and newlines, doubled quotes, CRLF, BOM. */
function parseCsv(text) {
  let s = String(text || "");
  if (s.charCodeAt(0) === 0xfeff) s = s.slice(1);
  const rows = [];
  let row = [];
  let field = "";
  let quoted = false;
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (quoted) {
      if (c === '"') {
        if (s[i + 1] === '"') {
          field += '"';
          i++;
        } else {
          quoted = false;
        }
      } else {
        field += c;
      }
    } else if (c === '"') {
      quoted = true;
    } else if (c === ",") {
      row.push(field);
      field = "";
    } else if (c === "\r" || c === "\n") {
      if (c === "\r" && s[i + 1] === "\n") i++;
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else {
      field += c;
    }
  }
  if (field !== "" || row.length) {
    row.push(field);
    rows.push(row);
  }
  return rows.filter((r) => !(r.length === 1 && r[0] === ""));
}

/**
 * Parse a password CSV exported from Edge (or Chrome). Columns are found by header name.
 * Rows without a valid http(s) URL or without a password are skipped. Values are never logged.
 * @param {string} text
 * @returns {{origin: string, url: string, username: string, password: string, note: string}[]}
 */
function parsePasswordCsv(text) {
  const rows = parseCsv(text);
  if (!rows.length) return [];
  const header = rows[0].map((h) => h.trim().toLowerCase());
  const col = (...names) => names.map((n) => header.indexOf(n)).find((i) => i >= 0);
  const iUrl = col("url", "origin", "website");
  const iUser = col("username", "login", "user");
  const iPass = col("password");
  const iNote = col("note", "notes");
  if (iUrl === undefined || iPass === undefined) return [];
  const out = [];
  for (const r of rows.slice(1)) {
    const u = webUrl((r[iUrl] || "").trim());
    const password = r[iPass] || "";
    if (!u || !password) continue;
    out.push({
      origin: u.origin,
      url: u.href,
      username: iUser === undefined ? "" : r[iUser] || "",
      password,
      note: iNote === undefined ? "" : r[iNote] || "",
    });
  }
  return out;
}

/**
 * Put every row of an exported password CSV into the vault.
 * @param {{text: string, vault: {add: (e: {origin: string, username: string, password: string}) => any}}} opts
 * @returns {Promise<{ok: boolean, added: number, skipped: number, error?: string}>}
 */
async function importPasswordCsv({ text, vault } = {}) {
  if (!vault || typeof vault.add !== "function") return { ok: false, added: 0, skipped: 0, error: "no vault" };
  const total = parseCsv(text).length;
  const rows = parsePasswordCsv(text);
  let added = 0;
  let skipped = Math.max(0, total - 1 - rows.length);
  for (const r of rows) {
    try {
      const res = await vault.add({ origin: r.origin, username: r.username, password: r.password });
      if (res === false || (res && res.ok === false)) skipped++;
      else added++;
    } catch {
      skipped++;
    }
  }
  return { ok: true, added, skipped };
}

/**
 * Import one Edge profile's bookmarks and history into the browser library,
 * and, when a CSV is given, its passwords into the vault.
 * @param {{profileDir: string, library: {importEntries: Function}, passwords?: {text: string, vault: object}, sqlite?: object, historyLimit?: number}} opts
 * @returns {Promise<{ok: boolean, bookmarks: number, history: number, passwords?: number, errors: string[]}>}
 */
async function importFromEdge({ profileDir, library, passwords, sqlite, historyLimit } = {}) {
  const errors = [];
  if (!profileDir) return { ok: false, bookmarks: 0, history: 0, errors: ["no Edge profile"] };
  if (!library || typeof library.importEntries !== "function") return { ok: false, bookmarks: 0, history: 0, errors: ["no library"] };

  let bookmarks = [];
  const bmFile = path.join(profileDir, "Bookmarks");
  if (fs.existsSync(bmFile)) {
    try {
      bookmarks = parseBookmarks(fs.readFileSync(bmFile, "utf8")).map((b) => ({ url: b.url, title: b.title, folder: b.folder }));
    } catch (err) {
      errors.push(`bookmarks: ${err.message}`);
    }
  }

  let history = [];
  const histFile = path.join(profileDir, "History");
  if (fs.existsSync(histFile)) {
    const res = readHistory(histFile, { sqlite, limit: historyLimit });
    if (res.ok) history = res.entries;
    else errors.push(`history: ${res.error}`);
  }

  const out = { ok: false, bookmarks: 0, history: 0, errors };
  try {
    const counts = (await library.importEntries({ bookmarks, history })) || {};
    out.bookmarks = Number(counts.bookmarks) || 0;
    out.history = Number(counts.history) || 0;
  } catch (err) {
    errors.push(`library: ${err.message}`);
  }

  if (passwords && passwords.text) {
    const res = await importPasswordCsv({ text: passwords.text, vault: passwords.vault });
    out.passwords = res.added;
    if (!res.ok) errors.push(`passwords: ${res.error}`);
  }
  out.ok = errors.length === 0;
  return out;
}

/**
 * Discover Chromium, Google Chrome, and Brave profiles across Linux, macOS, and Windows.
 * @param {{home?: string, localAppData?: string, platform?: string, fsImpl?: typeof fs}} [opts]
 * @returns {{browser: string, name: string, dir: string}[]}
 */
function chromiumProfileDirs({
  home = os.homedir(),
  localAppData = process.env.LOCALAPPDATA,
  platform = process.platform,
  fsImpl = fs,
} = {}) {
  const roots = [];
  if (platform === "linux") {
    const cfg = process.env.XDG_CONFIG_HOME || path.join(home, ".config");
    roots.push(
      { browser: "Chromium", userData: path.join(cfg, "chromium") },
      { browser: "Chrome", userData: path.join(cfg, "google-chrome") },
      { browser: "Brave", userData: path.join(cfg, "BraveSoftware", "Brave-Browser") },
    );
  } else if (platform === "darwin") {
    const base = path.join(home, "Library", "Application Support");
    roots.push(
      { browser: "Chromium", userData: path.join(base, "Chromium") },
      { browser: "Chrome", userData: path.join(base, "Google", "Chrome") },
      { browser: "Brave", userData: path.join(base, "BraveSoftware", "Brave-Browser") },
    );
  } else if (localAppData) {
    roots.push(
      { browser: "Chrome", userData: path.join(localAppData, "Google", "Chrome", "User Data") },
      { browser: "Chromium", userData: path.join(localAppData, "Chromium", "User Data") },
      { browser: "Brave", userData: path.join(localAppData, "BraveSoftware", "Brave-Browser", "User Data") },
    );
  }
  const out = [];
  for (const { browser, userData } of roots) {
    let names = {};
    try {
      const state = JSON.parse(fsImpl.readFileSync(path.join(userData, "Local State"), "utf8"));
      names = (state && state.profile && state.profile.info_cache) || {};
    } catch { /* no Local State */ }
    let entries;
    try {
      entries = fsImpl.readdirSync(userData, { withFileTypes: true });
    } catch {
      continue;
    }
    for (const e of entries) {
      if (!e.isDirectory()) continue;
      if (e.name !== "Default" && !/^Profile \d+$/.test(e.name)) continue;
      const dir = path.join(userData, e.name);
      const hasAny = ["Bookmarks", "History", "Cookies", "Login Data"].some((f) => {
        try { return fsImpl.existsSync(path.join(dir, f)); } catch { return false; }
      });
      if (!hasAny) continue;
      const display = names[e.name] && typeof names[e.name].name === "string" && names[e.name].name.trim();
      out.push({ browser, name: `${browser} · ${display || e.name}`, dir });
    }
  }
  return out;
}

const LINUX_V10_KEY = nodeCrypto.pbkdf2Sync("peanuts", "saltysalt", 1, 16, "sha1");
const LINUX_V10_IV = Buffer.alloc(16, 0x20); // 16 ASCII spaces

/**
 * Decrypt a Chromium Linux `v10` AES-128-CBC value in memory (zero logging).
 * Strips Chromium >=130's 32-byte SHA-256(host_key) cookie prefix when present.
 * @param {Buffer|Uint8Array|string} raw
 * @param {{hostKey?: string, key?: Buffer}} [opts]
 * @returns {string|null}
 */
function decryptLinuxV10Value(raw, { hostKey = "", key = LINUX_V10_KEY } = {}) {
  if (raw == null) return null;
  const buf = Buffer.isBuffer(raw) ? raw : raw instanceof Uint8Array ? Buffer.from(raw) : Buffer.from(String(raw), "utf8");
  if (!buf.length) return "";
  if (buf.length < 3) return buf.toString("utf8");
  const prefix = buf.subarray(0, 3).toString("ascii");
  if (prefix !== "v10") {
    // Plain unencrypted or unsupported OS keyring (e.g. v11/DPAPI)
    if (prefix === "v11" || prefix === "v20") return null;
    return buf.toString("utf8");
  }
  try {
    const decipher = nodeCrypto.createDecipheriv("aes-128-cbc", key, LINUX_V10_IV);
    let plain = Buffer.concat([decipher.update(buf.subarray(3)), decipher.final()]);
    if (hostKey && plain.length >= 32) {
      const expectedHash = nodeCrypto.createHash("sha256").update(String(hostKey), "utf8").digest();
      if (plain.subarray(0, 32).equals(expectedHash)) {
        plain = plain.subarray(32);
      }
    }
    return plain.toString("utf8");
  } catch {
    return null;
  }
}

const CHROMIUM_SAMESITE = Object.freeze({
  [-1]: "no_restriction",
  0: "no_restriction",
  1: "lax",
  2: "strict",
});

/**
 * Read and decrypt Linux `v10` cookies from a copy of Chromium's locked Cookies SQLite DB.
 * Values are held strictly in memory and never logged.
 */
function readChromiumCookies(cookiesPath, { limit = 5000, domainFilter = "", sqlite, tmpRoot = os.tmpdir() } = {}) {
  let lib = sqlite;
  if (!lib) {
    try { lib = require("node:sqlite"); } catch (err) {
      return { ok: false, cookies: [], error: `node:sqlite unavailable: ${err.message}` };
    }
  }
  if (!lib || typeof lib.DatabaseSync !== "function") return { ok: false, cookies: [], error: "node:sqlite unavailable" };
  if (!cookiesPath || !fs.existsSync(cookiesPath)) return { ok: false, cookies: [], error: "Cookies file not found" };

  let tmpDir = null;
  let db = null;
  try {
    tmpDir = fs.mkdtempSync(path.join(tmpRoot, "aither-chromium-cookies-"));
    const copy = path.join(tmpDir, "Cookies");
    fs.copyFileSync(cookiesPath, copy);
    for (const side of ["-wal", "-journal"]) {
      if (fs.existsSync(cookiesPath + side)) fs.copyFileSync(cookiesPath + side, copy + side);
    }
    const hasWal = fs.existsSync(copy + "-wal");
    db = new lib.DatabaseSync(copy, { readOnly: !hasWal });
    const n = Math.max(1, Math.min(Number(limit) || 5000, 50000));
    const stmt = db.prepare(
      "SELECT host_key, name, value, encrypted_value, path, expires_utc, is_secure, is_httponly, samesite "
      + "FROM cookies ORDER BY last_access_utc DESC LIMIT ?",
    );
    stmt.setReadBigInts(true);
    const rows = stmt.all(n);
    const filter = String(domainFilter || "").trim().toLowerCase().replace(/^\.+/, "");
    const nowSec = Math.floor(Date.now() / 1000);
    const cookies = [];
    for (const r of rows) {
      const hostKey = String(r.host_key || "").trim();
      const name = String(r.name || "").trim();
      if (!hostKey || !name) continue;
      const bareHost = hostKey.replace(/^\.+/, "").toLowerCase();
      if (filter && bareHost !== filter && !bareHost.endsWith(`.${filter}`)) continue;
      let val = typeof r.value === "string" && r.value.length ? r.value : null;
      if (val == null && r.encrypted_value && r.encrypted_value.length) {
        val = decryptLinuxV10Value(r.encrypted_value, { hostKey });
      }
      if (val == null) continue;
      const expMs = chromiumTimeToMs(r.expires_utc);
      const expSec = expMs > 0 ? Math.floor(expMs / 1000) : 0;
      if (expSec > 0 && expSec < nowSec) continue; // skip already-expired cookies
      const secure = Number(r.is_secure) === 1;
      const httpOnly = Number(r.is_httponly) === 1;
      const sameSite = CHROMIUM_SAMESITE[Number(r.samesite)] || "lax";
      const scheme = secure ? "https" : "http";
      const cookiePath = String(r.path || "/") || "/";
      const isHostPrefix = name.startsWith("__Host-");
      const entry = {
        url: `${scheme}://${bareHost}${cookiePath.startsWith("/") ? cookiePath : `/${cookiePath}`}`,
        name,
        value: val,
        path: isHostPrefix ? "/" : cookiePath,
        secure: isHostPrefix || name.startsWith("__Secure-") ? true : secure,
        httpOnly,
        sameSite: sameSite === "no_restriction" && !secure ? "lax" : sameSite,
        hostKey,
      };
      // __Host- cookies MUST omit domain; domain cookies keep leading dot.
      if (!isHostPrefix && hostKey.startsWith(".")) entry.domain = hostKey;
      if (expSec > 0) entry.expirationDate = expSec;
      cookies.push(entry);
    }
    return { ok: true, cookies };
  } catch (err) {
    return { ok: false, cookies: [], error: err.message };
  } finally {
    try { if (db) db.close(); } catch { /* closed */ }
    if (tmpDir) {
      try { fs.rmSync(tmpDir, { recursive: true, force: true }); } catch { /* reclaimed */ }
    }
  }
}

/**
 * Read and decrypt Linux `v10` saved logins from a copy of Chromium's Login Data SQLite DB.
 * Passwords stay strictly in memory and are never logged.
 */
function readChromiumLogins(loginDataPath, { limit = 500, sqlite, tmpRoot = os.tmpdir() } = {}) {
  let lib = sqlite;
  if (!lib) {
    try { lib = require("node:sqlite"); } catch (err) {
      return { ok: false, logins: [], error: `node:sqlite unavailable: ${err.message}` };
    }
  }
  if (!lib || typeof lib.DatabaseSync !== "function") return { ok: false, logins: [], error: "node:sqlite unavailable" };
  if (!loginDataPath || !fs.existsSync(loginDataPath)) return { ok: false, logins: [], error: "Login Data file not found" };

  let tmpDir = null;
  let db = null;
  try {
    tmpDir = fs.mkdtempSync(path.join(tmpRoot, "aither-chromium-logins-"));
    const copy = path.join(tmpDir, "Login Data");
    fs.copyFileSync(loginDataPath, copy);
    for (const side of ["-wal", "-journal"]) {
      if (fs.existsSync(loginDataPath + side)) fs.copyFileSync(loginDataPath + side, copy + side);
    }
    const hasWal = fs.existsSync(copy + "-wal");
    db = new lib.DatabaseSync(copy, { readOnly: !hasWal });
    const n = Math.max(1, Math.min(Number(limit) || 500, 10000));
    const stmt = db.prepare(
      "SELECT origin_url, username_value, password_value FROM logins WHERE blacklisted_by_user = 0 LIMIT ?",
    );
    const rows = stmt.all(n);
    const logins = [];
    for (const r of rows) {
      const u = webUrl(r.origin_url);
      if (!u) continue;
      if (!r.password_value || !r.password_value.length) continue;
      const password = decryptLinuxV10Value(r.password_value);
      if (!password) continue;
      logins.push({
        origin: u.origin,
        url: u.href,
        username: String(r.username_value || ""),
        password,
      });
    }
    return { ok: true, logins };
  } catch (err) {
    return { ok: false, logins: [], error: err.message };
  } finally {
    try { if (db) db.close(); } catch { /* closed */ }
    if (tmpDir) {
      try { fs.rmSync(tmpDir, { recursive: true, force: true }); } catch { /* reclaimed */ }
    }
  }
}

/**
 * Full zero-relogin migration from Chromium/Chrome/Brave into AitherBrowser:
 * Bookmarks + History + live decrypted Cookies + saved Passwords (into encrypted vault)
 * + optional Obscura session sync. Never prints secrets.
 */
async function importFromChromium({
  profileDir,
  library,
  electronSession = null,
  vault = null,
  obscuraBridge = null,
  importCookies = true,
  importPasswords = true,
  syncObscura = false,
  domainFilter = "",
  sqlite,
  historyLimit = 5000,
  cookieLimit = 5000,
} = {}) {
  const resolvedDir = profileDir || ((chromiumProfileDirs()[0] || {}).dir || "");
  const errors = [];
  const out = {
    ok: false,
    profileDir: resolvedDir,
    bookmarks: 0,
    history: 0,
    cookiesFound: 0,
    cookiesImported: 0,
    cookiesSkipped: 0,
    domains: 0,
    passwordsFound: 0,
    passwordsImported: 0,
    passwordsSkipped: 0,
    obscuraSynced: false,
    errors,
  };
  if (!resolvedDir) {
    errors.push("no Chromium profile found");
    return out;
  }

  // 1. Bookmarks + History
  if (library && typeof library.importEntries === "function") {
    const base = await importFromEdge({ profileDir: resolvedDir, library, sqlite, historyLimit });
    out.bookmarks = base.bookmarks;
    out.history = base.history;
    if (Array.isArray(base.errors)) errors.push(...base.errors);
  }

  // 2. Cookies -> live Electron session (+ optional Obscura stealth sync)
  let decryptedCookies = [];
  if (importCookies) {
    const ckPath = path.join(resolvedDir, "Cookies");
    if (fs.existsSync(ckPath)) {
      const ckRes = readChromiumCookies(ckPath, { limit: cookieLimit, domainFilter, sqlite });
      if (!ckRes.ok) {
        errors.push(`cookies: ${ckRes.error}`);
      } else {
        decryptedCookies = ckRes.cookies;
        out.cookiesFound = decryptedCookies.length;
        const doms = new Set();
        if (electronSession && electronSession.cookies && typeof electronSession.cookies.set === "function") {
          for (const c of decryptedCookies) {
            const payload = {
              url: c.url,
              name: c.name,
              value: c.value,
              path: c.path,
              secure: c.secure,
              httpOnly: c.httpOnly,
              sameSite: c.sameSite,
            };
            if (c.domain) payload.domain = c.domain;
            if (c.expirationDate) payload.expirationDate = c.expirationDate;
            try {
              await electronSession.cookies.set(payload);
              out.cookiesImported++;
              doms.add(c.hostKey.replace(/^\.+/, ""));
            } catch {
              out.cookiesSkipped++;
            }
          }
          if (typeof electronSession.cookies.flushStore === "function") {
            try { await electronSession.cookies.flushStore(); } catch { /* best-effort flush */ }
          }
        }
        out.domains = doms.size;
      }
    }
  }

  // 3. Saved Logins -> AitherBrowser's encrypted safeStorage password vault
  if (importPasswords && vault && typeof vault.add === "function") {
    const ldPath = path.join(resolvedDir, "Login Data");
    if (fs.existsSync(ldPath)) {
      const ldRes = readChromiumLogins(ldPath, { sqlite });
      if (!ldRes.ok) {
        errors.push(`passwords: ${ldRes.error}`);
      } else {
        out.passwordsFound = ldRes.logins.length;
        const existing = new Set(
          (typeof vault.list === "function" ? vault.list() : [])
            .map((e) => `${String(e.origin || "").toLowerCase()}|${String(e.username || "").toLowerCase()}`),
        );
        for (const r of ldRes.logins) {
          const key = `${r.origin.toLowerCase()}|${r.username.toLowerCase()}`;
          if (existing.has(key)) { out.passwordsSkipped++; continue; }
          try {
            const res = await vault.add({ origin: r.origin, username: r.username, password: r.password });
            if (res === false || (res && res.ok === false)) out.passwordsSkipped++;
            else { out.passwordsImported++; existing.add(key); }
          } catch {
            out.passwordsSkipped++;
          }
        }
      }
    }
  }

  // 4. Optional Obscura sync so stealth agent runs inherit signed-in sessions too
  if (syncObscura && obscuraBridge && typeof obscuraBridge.syncSession === "function" && decryptedCookies.length) {
    try {
      const obscuraCookies = decryptedCookies.map((c) => ({
        name: c.name,
        value: c.value,
        domain: c.domain || c.hostKey,
        path: c.path,
        secure: c.secure,
        http_only: c.httpOnly,
        same_site: c.sameSite === "strict" ? "Strict" : c.sameSite === "no_restriction" ? "None" : "Lax",
        expires: c.expirationDate || null,
      }));
      const syncRes = await obscuraBridge.syncSession({ cookies: obscuraCookies, origins: [] }, { domainFilter, persistLocal: true });
      out.obscuraSynced = Boolean(syncRes && syncRes.ok !== false);
    } catch (err) {
      errors.push(`obscura: ${err.message}`);
    }
  }

  out.ok = errors.length === 0;
  return out;
}

module.exports = {
  CHROMIUM_EPOCH_OFFSET_MS,
  chromiumTimeToMs,
  edgeProfileDirs,
  chromiumProfileDirs,
  decryptLinuxV10Value,
  parseBookmarks,
  readHistory,
  readChromiumCookies,
  readChromiumLogins,
  parseCsv,
  parsePasswordCsv,
  importPasswordCsv,
  importFromEdge,
  importFromChromium,
};
