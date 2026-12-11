"use strict";

/**
 * vision-client — the desk's eyes: awvision/aithervision over the shared
 * gateway-mcp transport (owner 2026-08-25: "finish integrating
 * awvision/aithervision"). The aw* registry brick is
 * AitherOS/packages/awvision ("ask a question about an image and get an
 * answer"); the desk speaks to it through the gateway's vision tools:
 *
 *   - get_vision_status    — is the hosted vision service up
 *   - analyze_image_content — structured description of an image
 *   - ask_about_image      — one question, one answer
 *   - compare_images       — consistency check between two images
 *
 * Same degradation contract as system-client/voice-client: fail soft, a
 * dead gateway yields ok:true with ERROR notes, never a half-truth
 * (security-review-patterns #5). The analysis functions are exported for
 * the IPC bridge; the self-test is read-only (status only) because real
 * analysis spends GPU time and needs an image to point at.
 */

const { callTool, parseMaybeJson } = require("./gateway-mcp.cjs");

async function visionStatus(call = callTool) {
  const text = await call("get_vision_status", {});
  return parseMaybeJson(text) ?? { note: text.slice(0, 300) };
}

/** Structured description of an image. `imagePath` is a HOST path. */
async function analyzeImage(imagePath, prompt, call = callTool) {
  const args = { image_path: imagePath };
  if (prompt) args.prompt = prompt;
  const out = await call("analyze_image_content", args);
  return parseMaybeJson(out) ?? { note: out.slice(0, 300) };
}

/** One question, one answer (visual question answering). */
async function askImage(imagePath, question, call = callTool) {
  const out = await call("ask_about_image", { image_path: imagePath, question });
  return parseMaybeJson(out) ?? { note: out.slice(0, 300) };
}

/** Consistency check between two images (e.g. is this still the same
 *  avatar the session claims). */
async function compareImages(pathA, pathB, call = callTool) {
  const out = await call("compare_images", { image_path1: pathA, image_path2: pathB });
  return parseMaybeJson(out) ?? { note: out.slice(0, 300) };
}

/** One read-only awareness call for the deck section. */
const _httpProbe = require("node:http");
function _awnixPort(name, def) {
  const n = Number(process.env[name]);
  return Number.isInteger(n) && n > 0 ? n : def;
}
function _awnixHttpGetJson(urlStr, timeoutMs = 1500) {
  return new Promise((resolve) => {
    let req;
    try {
      const u = new URL(urlStr);
      req = _httpProbe.request(
        { hostname: u.hostname, port: Number(u.port) || 80, path: u.pathname + u.search, method: "GET", timeout: timeoutMs },
        (res) => {
          let body = "";
          res.setEncoding("utf8");
          res.on("data", (c) => { body += c; });
          res.on("end", () => {
            const ok = Number(res.statusCode) >= 200 && Number(res.statusCode) < 400;
            let json = null;
            try { json = JSON.parse(body); } catch { /* ignore invalid JSON */ }
            resolve({ ok, status: res.statusCode, json, body });
          });
        },
      );
      req.on("timeout", () => { try { req.destroy(); } catch { /* ignore */ } resolve({ ok: false }); });
      req.on("error", () => resolve({ ok: false }));
      req.end();
    } catch { resolve({ ok: false }); }
  });
}

async function visionSnapshot(call = callTool) {
  try {
    const text = await call("get_vision_status", {}).catch(
      (error) => `ERROR: ${error.message}`,
    );
    if (call === callTool && String(text).startsWith("ERROR:")) {
      const modelPort = _awnixPort("AWNIX_MODEL_PORT", 10000);
      const agentPort = _awnixPort("AWNIX_AGENT_PORT", 10001);
      const [mRes, aRes] = await Promise.all([
        _awnixHttpGetJson(`http://127.0.0.1:${modelPort}/health`),
        _awnixHttpGetJson(`http://127.0.0.1:${agentPort}/health`),
      ]);
      const mVision = Boolean(
        mRes.ok && mRes.json && (mRes.json.vision === true || Boolean(mRes.json.mmproj)),
      );
      if (mVision) {
        return {
          ok: true,
          status: {
            status: "healthy",
            vision: true,
            mmproj: mRes.json.mmproj || true,
            port: modelPort,
            note: `up — awzeal vision (--mmproj) on :${modelPort}`,
          },
          at: Math.floor(Date.now() / 1000),
        };
      }
      if (mRes.ok) {
        return {
          ok: true,
          status: {
            status: "unavailable",
            vision: false,
            port: modelPort,
            error: `model server on :${modelPort} is text-only (no --mmproj loaded)`,
            note: `ERROR: model server on :${modelPort} is text-only (no --mmproj loaded)`,
          },
          at: Math.floor(Date.now() / 1000),
        };
      }
      if (aRes.ok) {
        return {
          ok: true,
          status: {
            status: "healthy",
            port: agentPort,
            note: `up — agent vision on :${agentPort}`,
          },
          at: Math.floor(Date.now() / 1000),
        };
      }
    }
    return {
      ok: true,
      status: parseMaybeJson(text) ?? { note: text.slice(0, 300) },
      at: Math.floor(Date.now() / 1000),
    };
  } catch (error) {
    return { ok: false, reason: String(error?.message || error).slice(0, 300) };
  }
}

module.exports = { visionStatus, analyzeImage, askImage, compareImages, visionSnapshot };

if (require.main === module) {
  // Self-test: read-only. Exit 0 = service up, 1 = service down/unreachable
  // (the status envelope reports its own error), 2 = module broken.
  (async () => {
    try {
      const snap = await visionSnapshot();
      if (!snap.ok) {
        console.error(`VISION UNAVAILABLE: ${snap.reason}`);
        process.exit(1);
      }
      if (snap.status?.error) {
        console.error(`VISION UNAVAILABLE: ${snap.status.error}`);
        process.exit(1);
      }
      if (snap.status?.note?.startsWith("ERROR:")) {
        console.error(`VISION UNAVAILABLE: ${snap.status.note}`);
        process.exit(1);
      }
      const keys = typeof snap.status === "object" ? Object.keys(snap.status).length : "?";
      console.log(`VISION OK: ${keys} status key(s)`);
      process.exit(0);
    } catch (error) {
      console.error(`MODULE BROKEN: ${error && error.stack ? error.stack : error}`);
      process.exit(2);
    }
  })();
}
