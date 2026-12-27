"use strict";

/**
 * Put the Windows voice-output listener in place WITHOUT Visual Studio.
 *
 * Why: the avatar's lip-sync (the original core of Desk) needs
 * native/bin/win32/desk-audio-listener.exe, and `npm run native:build` needs
 * Visual Studio Build Tools to produce it. On a box without them the app boots,
 * draws, answers /health and reports `listener.available: false` — and the
 * character never speaks. The published installer carries a built copy, so this
 * pulls it out of the latest `desk-v*` release instead of compiling.
 *
 * Refuses (exit 1) when the helper source is newer than the release it would
 * copy from — a stale binary that "works" is worse than a missing one.
 *
 *   node scripts/fetch-native-helper.cjs                # latest desk-v* release
 *   node scripts/fetch-native-helper.cjs desk-v0.1.50
 *
 * Uses `gh` when installed and authenticated, or falls back to the public
 * GitHub REST API (unauthenticated HTTPS; honors optional GITHUB_TOKEN/GH_TOKEN).
 * Requires 7-Zip on Windows to extract from the NSIS installer.
 */

const { execFileSync, spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const REPO = "Aitherium/aitheros-ui";
const TAG_PREFIX = "desk-v";
const ASSET_RE = /^[A-Za-z0-9][A-Za-z0-9._-]*windows-x64-setup\.exe$/i;
const DNS_LABEL_RE = /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/;
const ALLOWED_DOWNLOAD_HOSTS = Object.freeze([
  "github.com",
  "api.github.com",
  "objects.githubusercontent.com",
  "release-assets.githubusercontent.com",
]);
const AUTH_HOSTS = new Set(["github.com", "api.github.com"]);
const PROJECT_ROOT = path.join(__dirname, "..");
const HELPER_SRC = path.join("native", "windows", "DeskAudioListener.cpp");
const TARGET = path.join(PROJECT_ROOT, "native", "bin", "win32", "desk-audio-listener.exe");
const SEVEN_ZIP = [
  "7z",
  path.join(process.env.ProgramFiles || "C:\\Program Files", "7-Zip", "7z.exe"),
];

function sh(cmd, args, opts = {}) {
  return execFileSync(cmd, args, { encoding: "utf8", windowsHide: true, ...opts }).trim();
}

function find7z() {
  for (const candidate of SEVEN_ZIP) {
    const probe = spawnSync(candidate, ["i"], { windowsHide: true });
    if (!probe.error && probe.status === 0) return candidate;
  }
  return null;
}

function normalizeRelease(raw) {
  if (!raw || typeof raw !== "object") return null;
  const tag = String(raw.tag_name || raw.tagName || "").trim();
  const publishedAt = String(raw.published_at || raw.publishedAt || raw.created_at || "").trim();
  const draft = Boolean(raw.draft || raw.isDraft);
  const assets = Array.isArray(raw.assets)
    ? raw.assets.map((a) => ({
      name: String((a && a.name) || ""),
      url: String((a && (a.browser_download_url || a.url)) || ""),
    })).filter((a) => a.name)
    : [];
  return { tag, publishedAt, draft, assets };
}

function isSafeAssetName(name) {
  const s = String(name || "");
  if (!s || s.includes("..") || s.includes("/") || s.includes("\\")) return false;
  for (let i = 0; i < s.length; i += 1) {
    if (s.charCodeAt(i) <= 0x1f) return false;
  }
  return ASSET_RE.test(s);
}

function isAllowedDownloadHost(hostname) {
  const raw = String(hostname || "").trim().toLowerCase();
  const h = raw.endsWith(".") ? raw.slice(0, -1) : raw;
  if (!h || h.startsWith(".") || h.endsWith(".") || h.includes("..")) return false;
  if (ALLOWED_DOWNLOAD_HOSTS.includes(h)) return true;
  const suffix = ".githubusercontent.com";
  if (h.endsWith(suffix)) {
    const sub = h.slice(0, -suffix.length);
    if (!sub) return false;
    return sub.split(".").every((lbl) => DNS_LABEL_RE.test(lbl));
  }
  return false;
}

function findInstallerAsset(release) {
  const assets = (release && release.assets) || [];
  return assets.find((a) => isSafeAssetName(a && a.name)) || null;
}

/**
 * Pick the target `desk-v*` release from a list of GitHub releases.
 * Skips drafts and non-`desk-v*` tags when no explicit tag is requested.
 */
function selectDeskRelease(releases, explicitTag = "") {
  const list = (Array.isArray(releases) ? releases : [])
    .map(normalizeRelease)
    .filter((r) => r && r.tag && !r.draft);
  if (explicitTag) {
    return list.find((r) => r.tag === explicitTag) || null;
  }
  const deskReleases = list.filter((r) => r.tag.startsWith(TAG_PREFIX));
  if (!deskReleases.length) return null;
  return deskReleases.find((r) => Boolean(findInstallerAsset(r))) || deskReleases[0];
}

function isSourceNewer(lastSourceChange, publishedAt) {
  if (!lastSourceChange || !publishedAt) return false;
  const srcMs = Date.parse(lastSourceChange);
  const pubMs = Date.parse(publishedAt);
  if (!Number.isFinite(srcMs) || !Number.isFinite(pubMs)) return false;
  return srcMs > pubMs;
}

function githubHeaders(env = process.env) {
  const headers = {
    Accept: "application/vnd.github+json",
    "User-Agent": "aitheros-desk-fetch-native-helper",
  };
  const token = String(env.GITHUB_TOKEN || env.GH_TOKEN || "").trim();
  if (token) headers.Authorization = `Bearer ${token}`;
  return headers;
}

function tryGhReleaseMeta({ repo = REPO, tag = "", runGh = sh } = {}) {
  try {
    if (tag) {
      const raw = runGh("gh", ["release", "view", tag, "-R", repo, "--json", "tagName,publishedAt,isDraft,assets"]);
      return normalizeRelease(JSON.parse(raw));
    }
    const listRaw = runGh("gh", ["release", "list", "-R", repo, "--limit", "30", "--json", "tagName,isDraft,publishedAt"]);
    const candidates = JSON.parse(listRaw);
    const deskReleases = (Array.isArray(candidates) ? candidates : [])
      .map(normalizeRelease)
      .filter((r) => r && r.tag && !r.draft && r.tag.startsWith(TAG_PREFIX));
    for (const candidate of deskReleases) {
      try {
        const raw = runGh("gh", ["release", "view", candidate.tag, "-R", repo, "--json", "tagName,publishedAt,isDraft,assets"]);
        const viewed = normalizeRelease(JSON.parse(raw));
        if (viewed && findInstallerAsset(viewed)) return viewed;
      } catch {
        // try next desk-v* release
      }
    }
    return null;
  } catch {
    return null;
  }
}

async function fetchReleaseMeta({ repo = REPO, tag = "", fetchImpl = globalThis.fetch, runGh = sh, env = process.env } = {}) {
  if (runGh) {
    const viaGh = tryGhReleaseMeta({ repo, tag, runGh });
    if (viaGh && viaGh.tag) return { release: viaGh, via: "gh" };
  }
  if (typeof fetchImpl !== "function") {
    throw new Error("no gh CLI and no fetch implementation available");
  }
  const url = tag
    ? `https://api.github.com/repos/${repo}/releases/tags/${encodeURIComponent(tag)}`
    : `https://api.github.com/repos/${repo}/releases?per_page=30`;
  const res = await fetchImpl(url, { headers: githubHeaders(env) });
  if (!res.ok) {
    throw new Error(`GitHub API ${url} returned HTTP ${res.status}`);
  }
  const payload = await res.json();
  const release = tag ? normalizeRelease(payload) : selectDeskRelease(payload);
  return { release, via: "rest" };
}

async function downloadFile(url, destPath, { fetchImpl = globalThis.fetch, env = process.env, maxRedirects = 5 } = {}) {
  const token = String((env && (env.GITHUB_TOKEN || env.GH_TOKEN)) || "").trim();
  let currentUrl = String(url || "");
  for (let hop = 0; hop <= maxRedirects; hop += 1) {
    let parsed;
    try {
      parsed = new URL(currentUrl);
    } catch {
      throw new Error(`refusing non-HTTPS asset URL: ${currentUrl}`);
    }
    if (parsed.protocol !== "https:") {
      throw new Error(`refusing non-HTTPS asset URL: ${currentUrl}`);
    }
    if (parsed.username || parsed.password) {
      throw new Error(`refusing asset URL with embedded credentials: ${currentUrl}`);
    }
    if (parsed.port && parsed.port !== "443") {
      throw new Error(`refusing non-standard HTTPS port (${parsed.port}) in asset URL: ${currentUrl}`);
    }
    const host = parsed.hostname.toLowerCase();
    if (!isAllowedDownloadHost(host)) {
      throw new Error(`refusing untrusted download host: ${host}`);
    }
    const headers = { "User-Agent": "aitheros-desk-fetch-native-helper" };
    if (token && AUTH_HOSTS.has(host)) {
      headers.Authorization = `Bearer ${token}`;
    }
    const res = await fetchImpl(currentUrl, { headers, redirect: "manual" });
    if (res && res.status >= 300 && res.status < 400) {
      const loc = res.headers && typeof res.headers.get === "function" ? res.headers.get("location") : (res.headers && res.headers.location);
      if (!loc) {
        throw new Error(`asset download redirect (${res.status}) missing Location header`);
      }
      currentUrl = new URL(loc, currentUrl).toString();
      continue;
    }
    if (res && res.url) {
      let finalParsed;
      try {
        finalParsed = new URL(res.url);
      } catch {
        throw new Error(`refusing non-HTTPS redirect target: ${res.url}`);
      }
      if (finalParsed.protocol !== "https:") {
        throw new Error(`refusing non-HTTPS redirect target: ${res.url}`);
      }
      if (finalParsed.username || finalParsed.password) {
        throw new Error(`refusing redirect target with embedded credentials: ${res.url}`);
      }
      if (finalParsed.port && finalParsed.port !== "443") {
        throw new Error(`refusing non-standard HTTPS port (${finalParsed.port}) in redirect target: ${res.url}`);
      }
      if (!isAllowedDownloadHost(finalParsed.hostname)) {
        throw new Error(`refusing untrusted redirect host: ${finalParsed.hostname}`);
      }
    }
    if (!res || !res.ok) {
      throw new Error(`asset download failed: HTTP ${res ? res.status : "unknown"}`);
    }
    const buf = Buffer.from(await res.arrayBuffer());
    fs.writeFileSync(destPath, buf);
    return destPath;
  }
  throw new Error(`asset download exceeded ${maxRedirects} redirects`);
}

async function main({
  argv = process.argv.slice(2),
  platform = process.platform,
  repo = REPO,
  fetchImpl = globalThis.fetch,
  runGh = sh,
  runGit = sh,
  findSevenZip = find7z,
  env = process.env,
} = {}) {
  if (platform !== "win32") {
    console.error("fetch-native-helper: only the Windows helper is fetched this way.");
    return 1;
  }
  const sevenZip = findSevenZip();
  if (!sevenZip) {
    console.error("fetch-native-helper: 7-Zip not found (7z on PATH or C:\\Program Files\\7-Zip).");
    return 1;
  }
  const explicitTag = argv[0] || "";
  let meta;
  try {
    meta = await fetchReleaseMeta({ repo, tag: explicitTag, fetchImpl, runGh, env });
  } catch (err) {
    console.error(`fetch-native-helper: failed to query ${repo} releases: ${err && err.message ? err.message : err}`);
    return 1;
  }
  const release = meta && meta.release;
  if (!release || !release.tag) {
    console.error(`fetch-native-helper: ${repo} has no matching ${TAG_PREFIX}* releases.`);
    return 1;
  }
  // The helper source must not be newer than the release: a binary built
  // before the last source change is a silently wrong listener.
  let lastSourceChange = "";
  try {
    lastSourceChange = runGit("git", ["log", "-1", "--format=%cI", "--", HELPER_SRC], { cwd: PROJECT_ROOT });
  } catch { /* not a git checkout */ }
  if (isSourceNewer(lastSourceChange, release.publishedAt)) {
    console.error(
      `fetch-native-helper: ${HELPER_SRC} changed ${lastSourceChange}, after release ${release.tag} ` +
        `(${release.publishedAt}) — build it (npm run native:build) or cut a release first.`,
    );
    return 1;
  }
  const asset = findInstallerAsset(release);
  if (!asset) {
    console.error(`fetch-native-helper: release ${release.tag} has no windows-x64-setup.exe asset.`);
    return 1;
  }
  const work = fs.mkdtempSync(path.join(os.tmpdir(), "desk-helper-"));
  try {
    console.log(`fetch-native-helper: ${release.tag} -> ${asset.name} (via ${meta.via})`);
    if (!isSafeAssetName(asset.name)) {
      throw new Error(`refusing unsafe asset name: ${asset.name}`);
    }
    const resolvedWork = path.resolve(work);
    const installerPath = path.resolve(resolvedWork, asset.name);
    if (!installerPath.startsWith(resolvedWork + path.sep)) {
      throw new Error(`refusing path traversal asset name: ${asset.name}`);
    }
    let downloaded = false;
    if (meta.via === "gh" && runGh) {
      try {
        runGh("gh", ["release", "download", release.tag, "-R", repo, "-p", asset.name, "-D", work, "--clobber"]);
        downloaded = fs.existsSync(installerPath);
      } catch {
        downloaded = false;
      }
    }
    if (!downloaded) {
      await downloadFile(asset.url, installerPath, { fetchImpl, env });
    }
    sh(sevenZip, ["e", "-y", `-o${work}`, installerPath, "$PLUGINSDIR/app-64.7z"]);
    sh(sevenZip, [
      "e", "-y", `-o${work}`, path.join(work, "app-64.7z"),
      "resources/native/win32/desk-audio-listener.exe",
    ]);
    const extracted = path.join(work, "desk-audio-listener.exe");
    if (!fs.existsSync(extracted)) {
      console.error("fetch-native-helper: the installer did not contain the helper.");
      return 1;
    }
    fs.mkdirSync(path.dirname(TARGET), { recursive: true });
    fs.copyFileSync(extracted, TARGET);
  } finally {
    fs.rmSync(work, { recursive: true, force: true });
  }
  // Re-assert: the helper must answer as itself, not merely exist.
  const probe = spawnSync(TARGET, [], { encoding: "utf8", windowsHide: true, timeout: 5000 });
  const answered = /--pid/.test(`${probe.stdout}${probe.stderr}`);
  if (!answered) {
    console.error(`fetch-native-helper: ${TARGET} does not answer like the listener.`);
    return 1;
  }
  console.log(`fetch-native-helper: OK ${TARGET} (${fs.statSync(TARGET).size} bytes)`);
  return 0;
}

if (require.main === module) {
  main().then((code) => {
    process.exitCode = code;
  }).catch((err) => {
    console.error(`fetch-native-helper: ${err && err.message ? err.message : err}`);
    process.exitCode = 1;
  });
}

module.exports = {
  REPO,
  TAG_PREFIX,
  ASSET_RE,
  ALLOWED_DOWNLOAD_HOSTS,
  AUTH_HOSTS,
  TARGET,
  isSafeAssetName,
  isAllowedDownloadHost,
  normalizeRelease,
  findInstallerAsset,
  selectDeskRelease,
  isSourceNewer,
  fetchReleaseMeta,
  downloadFile,
  main,
};
