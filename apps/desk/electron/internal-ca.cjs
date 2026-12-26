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
const net = require("node:net");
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
const DNS_LABEL_RE = /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/;

function isInFleetIpv4(a, b, c, d) {
  if (a < 0 || a > 255 || b < 0 || b > 255 || c < 0 || c > 255 || d < 0 || d > 255) {
    return false;
  }
  if (a === 127) return true; // 127.0.0.0/8 loopback
  if (a === 10) return true; // 10.0.0.0/8 RFC 1918
  if (a === 192 && b === 168) return true; // 192.168.0.0/16 RFC 1918
  if (a === 172 && b >= 16 && b <= 31) return true; // 172.16.0.0/12 RFC 1918
  if (a === 100 && b >= 64 && b <= 127) return true; // 100.64.0.0/10 RFC 6598 CGNAT / Tailscale
  if (a === 169 && b === 254) return true; // 169.254.0.0/16 link-local
  return false;
}

/**
 * Expand a valid RFC 4291 IPv6 literal (already verified by net.isIPv6) into
 * 8 uint16 hextets, handling `::` compression and embedded dotted-decimal IPv4.
 */
function expandIpv6Hextets(addr) {
  let s = addr;
  const lastColon = s.lastIndexOf(":");
  if (lastColon !== -1 && s.slice(lastColon + 1).includes(".")) {
    const octets = s.slice(lastColon + 1).split(".").map(Number);
    if (octets.length !== 4 || octets.some((n) => !Number.isInteger(n) || n < 0 || n > 255)) {
      return null;
    }
    const hi = ((octets[0] << 8) | octets[1]).toString(16);
    const lo = ((octets[2] << 8) | octets[3]).toString(16);
    s = `${s.slice(0, lastColon + 1)}${hi}:${lo}`;
  }
  const halves = s.split("::");
  if (halves.length > 2) return null;
  const left = halves[0] ? halves[0].split(":") : [];
  const right = halves.length === 2 && halves[1] ? halves[1].split(":") : [];
  const missing = halves.length === 2 ? 8 - (left.length + right.length) : 0;
  if (missing < 0 || (halves.length === 1 && left.length !== 8)) return null;
  const groups = [...left, ...Array(missing).fill("0"), ...right];
  if (groups.length !== 8) return null;
  return groups.map((g) => parseInt(g, 16));
}

function isInFleetHost(hostname) {
  let host = String(hostname || "").trim().toLowerCase();
  if (!host) return false;
  // Strip paired IPv6 brackets only
  if (host.startsWith("[") && host.endsWith("]")) {
    host = host.slice(1, -1);
    if (!host) return false;
  } else if (host.includes("[") || host.includes("]")) {
    return false;
  }
  // IPv6: strip %zone ONLY for IPv6, validate strictly via net.isIPv6, classify by 8 hextets
  if (host.includes(":")) {
    const pct = host.indexOf("%");
    if (pct !== -1) {
      if (pct === host.length - 1) return false;
      host = host.slice(0, pct);
    }
    if (!net.isIPv6(host)) return false;
    const h = expandIpv6Hextets(host);
    if (!h) return false;
    // Loopback ::1 (0:0:0:0:0:0:0:1)
    if (
      h[0] === 0 && h[1] === 0 && h[2] === 0 && h[3] === 0
      && h[4] === 0 && h[5] === 0 && h[6] === 0 && h[7] === 1
    ) {
      return true;
    }
    // IPv4-mapped ::ffff:0:0/96
    if (
      h[0] === 0 && h[1] === 0 && h[2] === 0 && h[3] === 0
      && h[4] === 0 && h[5] === 0xffff
    ) {
      return isInFleetIpv4((h[6] >> 8) & 255, h[6] & 255, (h[7] >> 8) & 255, h[7] & 255);
    }
    // Link-local fe80::/10
    if ((h[0] & 0xffc0) === 0xfe80) return true;
    // Unique local address fc00::/7
    if ((h[0] & 0xfe00) === 0xfc00) return true;
    return false;
  }
  // Reject '%' in non-IPv6 hostnames (prevents localhost%2e.evil.com truncation bypass)
  if (host.includes("%")) return false;
  // Strip at most ONE trailing DNS root dot; reject empty, leading/trailing dots, or '..'
  if (host.endsWith(".")) host = host.slice(0, -1);
  if (!host || host.startsWith(".") || host.endsWith(".") || host.includes("..")) {
    return false;
  }
  // IPv4: loopback, RFC 1918, RFC 6598 CGNAT/Tailscale, link-local
  if (net.isIPv4(host)) {
    const [a, b, c, d] = host.split(".").map(Number);
    return isInFleetIpv4(a, b, c, d);
  }
  const labels = host.split(".");
  if (labels.some((lbl) => !DNS_LABEL_RE.test(lbl))) {
    return false;
  }
  if (host === "localhost" || host.endsWith(".localhost")) return true;
  // Single-label hostnames (no dot, e.g. aitheros-pulse, spark on the fleet network)
  if (labels.length === 1) return true;
  if (
    host.endsWith(".local")
    || host.endsWith(".internal")
    || host.endsWith(".lan")
    || host.endsWith(".fleet")
  ) {
    return true;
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
