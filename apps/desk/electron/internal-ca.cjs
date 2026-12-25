"use strict";

/** internal-ca — the ONE resolver for the AitherNet CA chain awdesk trusts.
 *
 *  Three modules (safety-gate, relay-feed, surfaces) each carried their own copy of this
 *  lookup, and every copy had the same two defects, measured 2026-09-19:
 *
 *  1. The env branch was DEAD. It joined `AITHEROS_ROOT/Library/Data/tls`, but the chain
 *     lives under the monorepo's `AitherOS/` subtree (`lib/security/TLSConfig.py` ->
 *     `AitherOS/Library/Data/tls/ca-chain.pem`), so with AITHEROS_ROOT set to the checkout
 *     root the candidate never existed and the literal fallbacks below did all the work.
 *  2. Those fallbacks were the operator's own drive paths, hard-coded. They ship through the
 *     public lane (Aitherium/awdesk mirrors this tree), where they resolve to nothing and
 *     name the operator's layout out loud. The boundary guard greps for hosts and debt ids,
 *     not for `C:\...`, so nothing caught it.
 *
 *  Resolution order, first readable file wins:
 *    DESK_INTERNAL_CA                      an explicit file (the override)
 *    AITHEROS_ROOT/AitherOS/Library/Data/tls/ca-chain.pem   the monorepo layout
 *    AITHEROS_ROOT/Library/Data/tls/ca-chain.pem            a flattened deploy
 *    AITHER_LIBRARY/Data/tls/ca-chain.pem                   the Library root the fleet uses
 *    AITHEROS_DATA/tls/ca-chain.pem                         the data root the python side uses
 *    ~/.aither/ca-chain.pem                                 a per-user copy
 *
 *  No candidate is a literal drive path: a machine that is not the operator's has to say
 *  where its chain is, and a machine that has none gets `undefined`, which every caller
 *  already treats as "use the system store".
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const CHAIN = path.join("Library", "Data", "tls", "ca-chain.pem");

function candidates(env = process.env, home = os.homedir()) {
  const out = [];
  if (env.DESK_INTERNAL_CA) out.push(env.DESK_INTERNAL_CA);
  if (env.AITHEROS_ROOT) {
    out.push(path.join(env.AITHEROS_ROOT, "AitherOS", CHAIN));
    out.push(path.join(env.AITHEROS_ROOT, CHAIN));
  }
  // AITHER_LIBRARY names the Library root itself (…/Library), so the chain sits under Data/.
  // Measured 2026-11-17: AITHEROS_DATA named a retired drive while AITHER_LIBRARY was right.
  if (env.AITHER_LIBRARY) out.push(path.join(env.AITHER_LIBRARY, "Data", "tls", "ca-chain.pem"));
  if (env.AITHEROS_DATA) out.push(path.join(env.AITHEROS_DATA, "tls", "ca-chain.pem"));
  if (home) out.push(path.join(home, ".aither", "ca-chain.pem"));
  return out;
}

/** The CA chain as a Buffer, or undefined when no candidate is readable. */
function internalCaBuffer(env = process.env, home = os.homedir()) {
  for (const p of candidates(env, home)) {
    try {
      if (fs.existsSync(p)) return fs.readFileSync(p);
    } catch {
      // an unreadable candidate is simply not the CA — try the next
    }
  }
  return undefined;
}

/** `{ ca }` for spreading into https options, or `{}` when there is no chain. */
function internalCaOptions(env = process.env, home = os.homedir()) {
  const ca = internalCaBuffer(env, home);
  return ca ? { ca } : {};
}

/**
 * True when `hostname` is an in-fleet, loopback, private LAN, or AitherMesh/Tailscale
 * CGNAT host where the internal AitherNet CA applies. Public hostnames (e.g.
 * `relay.aitherium.com`, `api.github.com`) return false so Node.js verifies them
 * against the system/Mozilla root CAs instead of replacing the trust store with
 * ONLY the internal CA.
 */
function isInFleetHost(hostname) {
  let host = String(hostname || "").trim().toLowerCase().replace(/^\[|\]$/g, "");
  // Strip IPv6 zone ID (e.g. fe80::1%eth0) and DNS root trailing dot (e.g. localhost.)
  const pct = host.indexOf("%");
  if (pct !== -1) host = host.slice(0, pct);
  host = host.replace(/\.+$/, "");
  if (!host) return false;
  if (host === "localhost" || host.endsWith(".localhost")) return true;
  if (
    host.endsWith(".local")
    || host.endsWith(".internal")
    || host.endsWith(".lan")
    || host.endsWith(".fleet")
  ) {
    return true;
  }
  // IPv6: loopback (::1, expanded 0:0:0:0:0:0:0:1), IPv4-mapped (::ffff:*), link-local (fe80::/10), ULA (fc00::/7)
  if (host.includes(":")) {
    if (host === "::1" || /^(?:0{1,4}:){7}0{0,3}1$/.test(host) || /^::0*1$/.test(host)) {
      return true;
    }
    const mappedDot = /^(?:::|(?:0{1,4}:){5})ffff:(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})$/i.exec(host);
    if (mappedDot) {
      return isInFleetHost(mappedDot[1]);
    }
    const mappedHex = /^(?:::|(?:0{1,4}:){5})ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/i.exec(host);
    if (mappedHex) {
      const hi = parseInt(mappedHex[1], 16);
      const lo = parseInt(mappedHex[2], 16);
      return isInFleetHost(`${(hi >> 8) & 255}.${hi & 255}.${(lo >> 8) & 255}.${lo & 255}`);
    }
    return /^fe[89ab][0-9a-f]:/i.test(host) || /^f[cd][0-9a-f]{2}:/i.test(host);
  }
  // Single-label hostnames (no dot, e.g. aitheros-pulse, spark on the fleet network)
  if (!host.includes(".")) return true;
  // IPv4: loopback (127.0.0.0/8), RFC 1918 private, RFC 6598 CGNAT / Tailscale (100.64.0.0/10)
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
  if (m) {
    const a = Number(m[1]);
    const b = Number(m[2]);
    const c = Number(m[3]);
    const d = Number(m[4]);
    if (a <= 255 && b <= 255 && c <= 255 && d <= 255) {
      if (a === 127) return true;
      if (a === 10) return true;
      if (a === 192 && b === 168) return true;
      if (a === 172 && b >= 16 && b <= 31) return true;
      if (a === 100 && b >= 64 && b <= 127) return true;
    }
  }
  return false;
}

/**
 * Host-scoped `{ ca }` for https.request options: returns `{ ca }` only for
 * in-fleet/loopback/mesh hosts, and `{}` for public HTTPS hosts so Mozilla/system
 * root CAs remain intact.
 */
function internalCaOptionsForHost(hostname, envOrOpts = process.env, home = os.homedir()) {
  if (!isInFleetHost(hostname)) return {};
  if (
    envOrOpts
    && envOrOpts !== process.env
    && typeof envOrOpts === "object"
    && (Object.prototype.hasOwnProperty.call(envOrOpts, "env") || Object.prototype.hasOwnProperty.call(envOrOpts, "home"))
  ) {
    return internalCaOptions(envOrOpts.env ?? process.env, envOrOpts.home ?? os.homedir());
  }
  return internalCaOptions(envOrOpts, home);
}

module.exports = {
  candidates,
  internalCaBuffer,
  internalCaOptions,
  isInFleetHost,
  internalCaOptionsForHost,
};
