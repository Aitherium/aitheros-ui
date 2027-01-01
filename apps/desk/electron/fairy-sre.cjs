"use strict";

/**
 * fairy-sre.cjs — Local Sovereign SRE Observability & Self-Maintenance bridge for Fairies & awdesk.
 *
 * Polls the local harness SRE Ops Lane (`http://127.0.0.1:8362/ops/sre/status`),
 * translates real local anomalies (awsvc crash-loops/OOM, awcert expiring certs,
 * awstorage low disk headroom, awlog error spikes, awdrift critical drift,
 * pwsh 7 / AitherZero readiness) into structured, deduplicated Fairy health pills
 * with actionable "Self-Heal (Dry-Run)" and "Inspect in SRE Console" actions.
 *
 * Safety & anti-spam invariants:
 *   - Loopback-only target URL (127.0.0.1 / localhost / [::1]); refuses remote URLs.
 *   - Silent degradation when offline (no popups, no exceptions, no speech spam).
 *   - Deduplicated anomaly signatures & cooldowns so repeated polls never re-alert.
 *   - Dry-run by default on self-heal (`apply: false, dry_run: true`).
 *   - Fail-closed `awdecide` prod guard: refuses live prod mutations unless
 *     `include_prod === true`, `prod_approved === true`, AND `approval_card_id` is non-empty.
 *
 * Zero Electron imports — 100% testable under `node --test`.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const DEFAULT_SRE_BASE_URL = "http://127.0.0.1:8362";
const DEFAULT_CONSOLE_URL = "http://127.0.0.1:9446/?view=sre";
const DEFAULT_TIMEOUT_MS = 2500;
const DEFAULT_POLL_INTERVAL_MS = 30_000;
const DEFAULT_COOLDOWN_MS = 10 * 60_000;
const DEFAULT_CERT_WARN_DAYS = 14;
const DEFAULT_ERROR_SPIKE_THRESHOLD = 10;

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);
const PROD_TOKENS = new Set(["prod", "production"]);
const SEVERITY_RANK = Object.freeze({
  critical: 4,
  high: 3,
  medium: 2,
  low: 1,
  info: 0,
});

function sanitizeLoopbackBaseUrl(raw, fallback = DEFAULT_SRE_BASE_URL) {
  const candidate = String(raw || fallback).trim().replace(/\/+$/, "");
  let parsed;
  try {
    parsed = new URL(candidate);
  } catch {
    throw new Error(`fairy-sre: invalid SRE base URL "${candidate}"`);
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error(`fairy-sre: unsupported protocol "${parsed.protocol}"`);
  }
  const host = parsed.hostname.toLowerCase();
  if (!LOOPBACK_HOSTS.has(host)) {
    throw new Error(`fairy-sre: refusing non-loopback SRE host "${host}"`);
  }
  return `${parsed.protocol}//${parsed.host}`;
}

function readDefaultHarnessToken({ env = process.env, home = os.homedir() } = {}) {
  const fromEnv = String((env && env.AITHER_HARNESS_TOKEN) || "").trim();
  if (fromEnv) return fromEnv;
  try {
    const value = fs.readFileSync(path.join(home, ".aither", "harness_token"), "utf8").trim();
    return value || null;
  } catch {
    return null;
  }
}

function isProdTarget(value) {
  const text = String(value == null ? "" : value).trim().toLowerCase();
  if (!text) return false;
  if (PROD_TOKENS.has(text)) return true;
  const tokens = text.split(/[:\-_./\s]+/).filter(Boolean);
  return tokens.some((tok) => PROD_TOKENS.has(tok));
}

/**
 * Enforce the `awdecide` prod guard locally before forwarding any mutating self-heal.
 * Dry-run requests (`apply !== true`) are always allowed to preview.
 */
function checkSelfHealProdGuard(opts = {}) {
  const req = opts && typeof opts === "object" ? opts : {};
  const apply = req.apply === true || req.dry_run === false;
  const targets = Array.isArray(req.targets)
    ? req.targets.map((t) => String(t || "").trim()).filter(Boolean)
    : (req.target ? [String(req.target).trim()] : []);
  const envName = String(req.environment || req.env || "").trim().toLowerCase();
  const includeProd = Boolean(req.include_prod);
  const prodApproved = Boolean(req.prod_approved);
  const cardId = String(req.approval_card_id || "").trim();

  const prodRequested = includeProd || isProdTarget(envName) || targets.some(isProdTarget);

  if (!apply) {
    return {
      allowed: true,
      dry_run: true,
      prod_requested: prodRequested,
      approval_required: prodRequested,
      status: "dry_run_allowed",
    };
  }

  if (!prodRequested) {
    return {
      allowed: true,
      dry_run: false,
      prod_requested: false,
      approval_required: false,
      status: "non_prod_allowed",
    };
  }

  if (includeProd && prodApproved && cardId) {
    return {
      allowed: true,
      dry_run: false,
      prod_requested: true,
      approval_required: true,
      prod_approved: true,
      approval_card_id: cardId,
      status: "prod_approved",
    };
  }

  const missing = [];
  if (!includeProd) missing.push("include_prod=true");
  if (!prodApproved) missing.push("prod_approved=true");
  if (!cardId) missing.push("approval_card_id=<awdecide-card-id>");

  return {
    allowed: false,
    dry_run: false,
    prod_requested: true,
    approval_required: true,
    prod_approved: prodApproved,
    approval_card_id: cardId,
    status: "awaiting_prod_approval",
    reason: `prod self-heal requires explicit awdecide approval (${missing.join(", ")})`,
  };
}

function badgeForSeverity(sev) {
  switch (sev) {
    case "critical": return "CRIT";
    case "high": return "HIGH";
    case "medium": return "WARN";
    case "low": return "LOW";
    default: return "INFO";
  }
}

const SELF_HEAL_ACTION_ALIASES = Object.freeze({
  service_restart: "awsvc_restart",
  cert_sync: "awcert_sync",
  storage_sweep: "auto",
  triage_logs: "auto",
  drift_converge: "awpatch_apply",
  aitherzero_preflight: "aitherzero_script",
});

function normalizeSelfHealAction(raw) {
  const clean = String(raw || "").trim();
  return SELF_HEAL_ACTION_ALIASES[clean] || clean;
}

function buildPillActions({
  action,
  target = "",
  service = "",
  scriptNumber = "",
  params = undefined,
  consoleUrl = DEFAULT_CONSOLE_URL,
  includeSelfHeal = true,
  requiresProdApproval = false,
}) {
  const actions = [];
  if (includeSelfHeal && action) {
    const canonicalAction = normalizeSelfHealAction(action);
    actions.push({
      id: "self-heal-dry-run",
      label: "Self-Heal (Dry-Run)",
      kind: "bridge",
      method: "POST",
      endpoint: "/sre/self-heal",
      payload: {
        action: canonicalAction,
        ...(target ? { target } : {}),
        ...(service ? { service } : {}),
        ...(scriptNumber ? { script_number: scriptNumber } : {}),
        ...(params && typeof params === "object" ? { params } : {}),
        apply: false,
        dry_run: true,
      },
      requiresProdApproval: Boolean(requiresProdApproval),
    });
  }
  actions.push({
    id: "inspect-sre-console",
    label: "Inspect in SRE Console",
    kind: "app",
    command: "app.sre",
    target: "sre",
    url: consoleUrl,
  });
  return actions;
}

/** Extract a brick sub-section from flat or nested `/ops/sre/status` payloads. */
function pickSection(payload, ...names) {
  if (!payload || typeof payload !== "object") return null;
  const containers = [
    payload,
    payload.bricks && typeof payload.bricks === "object" ? payload.bricks : null,
    payload.checks && typeof payload.checks === "object" ? payload.checks : null,
    payload.components && typeof payload.components === "object" ? payload.components : null,
    payload.subsystems && typeof payload.subsystems === "object" ? payload.subsystems : null,
    payload.domains && typeof payload.domains === "object" ? payload.domains : null,
  ].filter(Boolean);
  for (const box of containers) {
    for (const key of names) {
      if (box[key] && typeof box[key] === "object") return box[key];
    }
  }
  return null;
}

/**
 * Translate a raw `/ops/sre/status` JSON snapshot into sorted, structured Fairy health pills.
 * Pure function — no side effects, no network, deterministic output.
 */
function translateSreStatusToPills(payload, {
  consoleUrl = DEFAULT_CONSOLE_URL,
  certWarnDays = DEFAULT_CERT_WARN_DAYS,
  errorSpikeThreshold = DEFAULT_ERROR_SPIKE_THRESHOLD,
} = {}) {
  const pills = [];
  if (!payload || typeof payload !== "object") {
    return { pills, anomalies: [], readiness: null, overall: "offline" };
  }

  // 1. awsvc — crash-loops, cgroup OOMs, failed units/containers
  const svc = pickSection(payload, "awsvc", "services", "svc");
  if (svc) {
    const crashLoops = Array.isArray(svc.crash_loops)
      ? svc.crash_loops
      : (Array.isArray(svc.services) ? svc.services.filter((s) => s && s.crash_loop) : []);
    const oomCgroups = Array.isArray(svc.oom_cgroups)
      ? svc.oom_cgroups
      : (Array.isArray(svc.cgroups) ? svc.cgroups.filter((c) => c && (c.oom_killed || Number(c.oom_events || 0) > 0)) : []);
    const failedServices = Array.isArray(svc.failed_services)
      ? svc.failed_services
      : (Array.isArray(svc.failed_units) ? svc.failed_units : []);

    for (const item of crashLoops) {
      const name = String((typeof item === "string" ? item : (item?.name || item?.service || item?.unit)) || "service");
      const restarts = Number(item?.restart_count ?? item?.restarts ?? 0);
      const reason = String(item?.crash_loop_reason || item?.reason || (restarts > 0 ? `${restarts} restarts` : "crash-looping"));
      pills.push({
        id: `sre:awsvc:crash-loop:${name}`,
        dedupeKey: `awsvc:crash-loop:${name}`,
        domain: "awsvc",
        kind: "crash_loop",
        severity: "critical",
        badge: badgeForSeverity("critical"),
        title: `Crash-loop: ${name}`,
        detail: reason,
        target: name,
        actions: buildPillActions({
          action: "awsvc_restart",
          target: name,
          service: name,
          consoleUrl,
          requiresProdApproval: isProdTarget(name),
        }),
      });
    }

    const oomCount = oomCgroups.length || Number(svc.oom_count || 0);
    if (oomCount > 0) {
      const first = oomCgroups[0];
      const cgName = String((typeof first === "string" ? first : (first?.name || first?.path || first?.cgroup)) || "cgroup");
      pills.push({
        id: `sre:awsvc:oom:${cgName}`,
        dedupeKey: `awsvc:oom:${cgName}:${oomCount}`,
        domain: "awsvc",
        kind: "cgroup_oom",
        severity: "critical",
        badge: badgeForSeverity("critical"),
        title: oomCount === 1 ? `Cgroup OOM: ${cgName}` : `${oomCount} cgroup OOM events`,
        detail: `OOM kill detected (${cgName})`,
        target: cgName,
        actions: buildPillActions({
          action: "awsvc_restart",
          target: cgName,
          service: cgName,
          consoleUrl,
          requiresProdApproval: isProdTarget(cgName),
        }),
      });
    }

    for (const unit of failedServices) {
      const name = String((typeof unit === "string" ? unit : (unit?.name || unit?.unit)) || "unit");
      if (pills.some((p) => p.domain === "awsvc" && p.target === name)) continue;
      pills.push({
        id: `sre:awsvc:failed:${name}`,
        dedupeKey: `awsvc:failed:${name}`,
        domain: "awsvc",
        kind: "service_failed",
        severity: "high",
        badge: badgeForSeverity("high"),
        title: `Service down: ${name}`,
        detail: String(unit?.sub_state || unit?.state || "failed"),
        target: name,
        actions: buildPillActions({
          action: "awsvc_restart",
          target: name,
          service: name,
          consoleUrl,
          requiresProdApproval: isProdTarget(name),
        }),
      });
    }
  }

  // 2. awcert — expired or expiring certificates
  const cert = pickSection(payload, "awcert", "certs", "certificates");
  if (cert) {
    const entries = [
      ...(Array.isArray(cert.expired) ? cert.expired : []),
      ...(Array.isArray(cert.expiring) ? cert.expiring : []),
      ...(Array.isArray(cert.expiring_soon) ? cert.expiring_soon : []),
      ...(Array.isArray(cert.entries) ? cert.entries : []),
    ];
    const seenCert = new Set();
    for (const entry of entries) {
      if (!entry || typeof entry !== "object") continue;
      const target = String(entry.target || entry.host || entry.path || entry.common_name || entry.subject || "certificate");
      if (seenCert.has(target)) continue;
      const status = String(entry.status || "").toLowerCase();
      const days = entry.days_to_expiry != null ? Number(entry.days_to_expiry) : null;
      const isExpired = status === "expired" || (days !== null && Number.isFinite(days) && days <= 0);
      const isExpiring = status === "expiring" || status === "warning" || status === "warn"
        || (days !== null && Number.isFinite(days) && days <= certWarnDays);
      if (!isExpired && !isExpiring) continue;
      seenCert.add(target);
      const sev = isExpired || (days !== null && days <= 3) ? "critical" : "high";
      const detail = isExpired
        ? "Certificate expired"
        : (days !== null ? `Expires in ${Math.max(0, Math.round(days))}d` : "Certificate expiring soon");
      pills.push({
        id: `sre:awcert:${target}`,
        dedupeKey: `awcert:${target}:${isExpired ? "expired" : "expiring"}`,
        domain: "awcert",
        kind: isExpired ? "cert_expired" : "cert_expiring",
        severity: sev,
        badge: badgeForSeverity(sev),
        title: `Cert ${isExpired ? "expired" : "expiring"}: ${target}`,
        detail,
        target,
        actions: buildPillActions({
          action: "awcert_sync",
          target,
          consoleUrl,
          requiresProdApproval: isProdTarget(target),
        }),
      });
    }
    const counts = cert.counts && typeof cert.counts === "object" ? cert.counts : null;
    const expiringSoonCount = typeof cert.expiring_soon === "number" ? Number(cert.expiring_soon) : 0;
    if (seenCert.size === 0 && (counts || expiringSoonCount > 0)) {
      const exp = Number((counts && counts.expired) || 0);
      const warn = Number((counts && (counts.expiring || counts.warning)) || expiringSoonCount || 0);
      if (exp > 0 || warn > 0) {
        const sev = exp > 0 ? "critical" : "high";
        pills.push({
          id: "sre:awcert:summary",
          dedupeKey: `awcert:summary:${exp}:${warn}`,
          domain: "awcert",
          kind: exp > 0 ? "cert_expired" : "cert_expiring",
          severity: sev,
          badge: badgeForSeverity(sev),
          title: exp > 0 ? `${exp} expired cert(s)` : `${warn} expiring cert(s)`,
          detail: `expired=${exp}, expiring=${warn}`,
          target: "certs",
          actions: buildPillActions({ action: "awcert_sync", target: "certs", consoleUrl }),
        });
      }
    }
  }

  // 3. awstorage — low disk headroom / under floor (supports nested `disk` from /ops/sre/status)
  const storage = pickSection(payload, "awstorage", "storage", "disk");
  if (storage) {
    const diskObj = storage.disk && typeof storage.disk === "object" ? storage.disk : null;
    const lowVolumes = [];
    if (Array.isArray(storage.low_volumes)) lowVolumes.push(...storage.low_volumes);
    if (Array.isArray(storage.alerts)) lowVolumes.push(...storage.alerts);
    if (Array.isArray(storage.volumes)) {
      for (const v of storage.volumes) {
        if (!v || typeof v !== "object") continue;
        const pct = v.free_percent != null ? Number(v.free_percent) : null;
        if (v.ok === false || v.under_floor === true || v.low_headroom === true || (pct !== null && pct < 10)) {
          lowVolumes.push(v);
        }
      }
    }
    if (lowVolumes.length > 0) {
      const seenVol = new Set();
      for (const vol of lowVolumes) {
        const mount = String((typeof vol === "string" ? vol : (vol?.mount || vol?.drive || vol?.path)) || "/");
        if (seenVol.has(mount)) continue;
        seenVol.add(mount);
        const pct = vol?.free_percent != null ? Number(vol.free_percent) : null;
        const sev = (pct !== null && pct < 5) || vol?.severity === "critical" ? "critical" : "high";
        const detail = String(
          vol?.reason || vol?.why || vol?.message
          || (pct !== null ? `${pct.toFixed(1)}% free` : "Disk headroom below floor"),
        );
        pills.push({
          id: `sre:awstorage:${mount}`,
          dedupeKey: `awstorage:${mount}:${sev}`,
          domain: "awstorage",
          kind: "low_disk_headroom",
          severity: sev,
          badge: badgeForSeverity(sev),
          title: `Low disk headroom: ${mount}`,
          detail,
          target: mount,
          actions: buildPillActions({ action: "auto", target: mount, consoleUrl }),
        });
      }
    } else if (
      storage.ok === false
      || storage.low_headroom === true
      || storage.under_floor === true
      || (diskObj && diskObj.ok === false)
    ) {
      const src = diskObj || storage;
      const mount = String(src.path || src.mount || storage.path || storage.mount || "/");
      const pct = src.free_percent != null ? Number(src.free_percent) : null;
      const sev = pct !== null && pct < 5 ? "critical" : "high";
      pills.push({
        id: `sre:awstorage:${mount}`,
        dedupeKey: `awstorage:${mount}:${sev}`,
        domain: "awstorage",
        kind: "low_disk_headroom",
        severity: sev,
        badge: badgeForSeverity(sev),
        title: `Low disk headroom: ${mount}`,
        detail: pct !== null ? `${pct.toFixed(1)}% free remaining` : "Below configured free-space floor",
        target: mount,
        actions: buildPillActions({ action: "auto", target: mount, consoleUrl }),
      });
    }
  }

  // 4. awlog — error spikes / regressions / clusters
  const log = pickSection(payload, "awlog", "logs", "log");
  if (log) {
    const errCount = Number(log.error_count ?? log.errors_count ?? 0);
    const regressed = Boolean(log.regressed || log.spike_detected || log.error_spike);
    const status = String(log.status || "").toLowerCase();
    const clusters = Array.isArray(log.top_clusters) ? log.top_clusters : [];
    if (regressed || status === "critical" || status === "degraded" || errCount >= errorSpikeThreshold) {
      const top = clusters[0];
      const topSig = String((top && (top.signature || top.template || top.message)) || log.summary || `${errCount} recent errors`);
      const sev = (status === "critical" || regressed) ? "high" : "medium";
      pills.push({
        id: "sre:awlog:error-spike",
        dedupeKey: `awlog:spike:${sev}:${topSig.slice(0, 48)}`,
        domain: "awlog",
        kind: "error_spike",
        severity: sev,
        badge: badgeForSeverity(sev),
        title: errCount > 0 ? `Log error spike (${errCount})` : "Log error regression",
        detail: topSig.slice(0, 140),
        target: String((top && (top.unit || top.source)) || "local-logs"),
        actions: buildPillActions({ action: "triage_logs", target: "local-logs", consoleUrl }),
      });
    }
  }

  // 5. awdrift — critical / high host posture drift
  const drift = pickSection(payload, "awdrift", "drift", "posture");
  if (drift) {
    const critCount = Number(drift.critical_count ?? drift.counts?.critical ?? 0);
    const highCount = Number(drift.high_count ?? drift.counts?.high ?? 0);
    const driftScore = Number(drift.drift_score ?? 0);
    const items = Array.isArray(drift.items) ? drift.items : (Array.isArray(drift.drifts) ? drift.drifts : []);
    const critItems = items.filter((i) => String(i?.severity || "").toLowerCase() === "critical");
    const highItems = items.filter((i) => String(i?.severity || "").toLowerCase() === "high");
    const totalCrit = critCount || critItems.length;
    const totalHigh = highCount || highItems.length;
    const driftStatus = String(drift.status || "").toLowerCase();
    if (totalCrit > 0 || totalHigh > 0 || drift.reimage_recommended === true || driftScore > 0 || driftStatus === "degraded" || driftStatus === "critical") {
      const sev = (totalCrit > 0 || drift.reimage_recommended || driftStatus === "critical" || driftScore >= 50) ? "critical" : "high";
      const lead = critItems[0] || highItems[0];
      const target = String(lead?.target || lead?.path || "host-posture");
      pills.push({
        id: `sre:awdrift:${sev}`,
        dedupeKey: `awdrift:${sev}:${totalCrit}:${totalHigh}:${driftScore}`,
        domain: "awdrift",
        kind: "config_drift",
        severity: sev,
        badge: badgeForSeverity(sev),
        title: totalCrit > 0
          ? `Critical config drift (${totalCrit})`
          : (totalHigh > 0 ? `Config drift (${totalHigh} high)` : `Host posture drift (score ${driftScore})`),
        detail: drift.reimage_recommended
          ? "Drift exceeds threshold — awboot reimage recommended"
          : String(lead?.message || lead?.detail || drift.summary || `Target: ${target}`),
        target,
        actions: buildPillActions({
          action: "awpatch_apply",
          target,
          consoleUrl,
          requiresProdApproval: isProdTarget(target),
        }),
      });
    }
  }

  // 6. awnetdiag — network / DNS / TLS reachability degradation
  const net = pickSection(payload, "awnetdiag", "network", "netdiag");
  if (net) {
    const status = String(net.status || "").toLowerCase();
    if (net.ok === false || status === "unhealthy" || status === "degraded") {
      const sev = status === "unhealthy" ? "high" : "medium";
      const finding = Array.isArray(net.findings) && net.findings[0]
        ? String(typeof net.findings[0] === "string" ? net.findings[0] : (net.findings[0].message || net.findings[0].summary || "Network fault"))
        : "DNS/TLS/mesh reachability degraded";
      pills.push({
        id: "sre:awnetdiag:reachability",
        dedupeKey: `awnetdiag:${status || "degraded"}`,
        domain: "awnetdiag",
        kind: "net_degraded",
        severity: sev,
        badge: badgeForSeverity(sev),
        title: `Network ${status || "degraded"}`,
        detail: finding.slice(0, 140),
        target: String(net.target || "local-net"),
        actions: buildPillActions({ action: "net_diagnose", target: "local-net", consoleUrl, includeSelfHeal: false }),
      });
    }
  }

  // 7. pwsh 7 & AitherZero readiness (`bricks.aitherzero_pwsh` on /ops/sre/status)
  const az = pickSection(payload, "aitherzero_pwsh", "aitherzero", "pwsh", "pwsh7", "automation");
  let readiness = null;
  if (az) {
    const pwshAvail = Boolean(az.pwsh7_available ?? az.pwsh_available ?? az.pwsh_ok ?? az.available);
    const pwshVersion = String(az.pwsh_version || az.version || "");
    const scriptCount = Number(az.script_count ?? az.scripts_count ?? (Array.isArray(az.scripts) ? az.scripts.length : 0));
    const playbookCount = Number(az.playbook_count ?? (Array.isArray(az.playbooks) ? az.playbooks.length : 0));
    const azRoot = String(az.aitherzero_root || "");
    const azReady = Boolean(
      az.ready ?? (pwshAvail && (az.aitherzero_available !== false) && String(az.status || "").toLowerCase() !== "degraded"),
    );
    readiness = {
      pwsh_available: pwshAvail,
      pwsh_version: pwshVersion,
      aitherzero_ready: azReady,
      aitherzero_root: azRoot,
      scripts_count: scriptCount,
      script_count: scriptCount,
      playbook_count: playbookCount,
    };
    if (!pwshAvail || !azReady) {
      pills.push({
        id: "sre:aitherzero:readiness",
        dedupeKey: `aitherzero:not-ready:${pwshAvail ? "az" : "pwsh"}`,
        domain: "aitherzero",
        kind: "automation_readiness",
        severity: "low",
        badge: badgeForSeverity("low"),
        title: !pwshAvail ? "pwsh 7 not detected" : "AitherZero playbooks not ready",
        detail: !pwshAvail
          ? "Install PowerShell 7+ to enable AitherZero self-maintenance playbooks"
          : String(az.summary || `pwsh ${pwshVersion || "7+"} found; AitherZero root unconfigured`),
        target: "aitherzero",
        actions: buildPillActions({
          action: "aitherzero_script",
          target: "aitherzero",
          consoleUrl,
          includeSelfHeal: false,
        }),
      });
    } else {
      pills.push({
        id: "sre:aitherzero:ready",
        dedupeKey: `aitherzero:ready:${pwshVersion}:${scriptCount}:${playbookCount}`,
        domain: "aitherzero",
        kind: "automation_readiness",
        severity: "info",
        badge: "OK",
        title: `AitherZero ready (pwsh ${pwshVersion || "7+"})`,
        detail: `${scriptCount} script(s)${playbookCount ? `, ${playbookCount} playbook(s)` : ""} available for dry-run preflight`,
        target: "aitherzero",
        actions: buildPillActions({
          action: "auto",
          target: "local",
          consoleUrl,
          includeSelfHeal: true,
        }),
      });
    }
  }

  // 8. Top-level /ops/sre/status anomalies array (ingest any not already represented by a brick pill)
  if (Array.isArray(payload.anomalies)) {
    const representedDomains = new Set(pills.filter((p) => (SEVERITY_RANK[p.severity] ?? 0) >= SEVERITY_RANK.medium).map((p) => p.domain));
    for (const rawAnom of payload.anomalies) {
      if (!rawAnom || typeof rawAnom !== "object") continue;
      const src = String(rawAnom.source || rawAnom.domain || "sre").trim().toLowerCase();
      if (representedDomains.has(src)) continue;
      const rawSev = String(rawAnom.severity || "warning").trim().toLowerCase();
      const sev = rawSev === "critical" ? "critical" : (rawSev === "high" ? "high" : (rawSev === "warning" ? "medium" : "low"));
      const aid = String(rawAnom.id || `${src}:${String(rawAnom.title || "anomaly").slice(0, 32)}`);
      const recAction = normalizeSelfHealAction(rawAnom.recommended_action || "auto");
      pills.push({
        id: `sre:anomaly:${aid}`,
        dedupeKey: `anomaly:${aid}:${sev}`,
        domain: src,
        kind: "sre_anomaly",
        severity: sev,
        badge: badgeForSeverity(sev),
        title: String(rawAnom.title || `SRE ${sev}: ${src}`),
        detail: String(rawAnom.detail || ""),
        target: String(rawAnom.target || "local"),
        actions: buildPillActions({
          action: recAction || "auto",
          target: String(rawAnom.target || "local"),
          consoleUrl,
          requiresProdApproval: isProdTarget(rawAnom.target || ""),
        }),
      });
    }
  }

  // Sort highest severity first, deterministic tie-break by id
  pills.sort((a, b) => {
    const diff = (SEVERITY_RANK[b.severity] ?? 0) - (SEVERITY_RANK[a.severity] ?? 0);
    return diff !== 0 ? diff : a.id.localeCompare(b.id);
  });

  const anomalies = pills.filter((p) => (SEVERITY_RANK[p.severity] ?? 0) >= SEVERITY_RANK.medium);
  let overall = "healthy";
  if (anomalies.some((a) => a.severity === "critical")) overall = "critical";
  else if (anomalies.some((a) => a.severity === "high")) overall = "degraded";
  else if (anomalies.length > 0) overall = "attention";

  return { pills, anomalies, readiness, overall };
}

function signatureOf(anomalies) {
  return (Array.isArray(anomalies) ? anomalies : [])
    .map((a) => `${a.dedupeKey || a.id}:${a.severity}`)
    .sort()
    .join("|");
}

/**
 * Create a stateful, deduplicated local SRE poller & self-heal client for Fairies & awdesk.
 */
function createFairySre({
  baseUrl = undefined,
  consoleUrl = DEFAULT_CONSOLE_URL,
  fetchImpl = null,
  readToken = null,
  env = process.env,
  now = () => Date.now(),
  timeoutMs = DEFAULT_TIMEOUT_MS,
  pollIntervalMs = DEFAULT_POLL_INTERVAL_MS,
  cooldownMs = DEFAULT_COOLDOWN_MS,
  certWarnDays = DEFAULT_CERT_WARN_DAYS,
  errorSpikeThreshold = DEFAULT_ERROR_SPIKE_THRESHOLD,
  onStateChange = null,
} = {}) {
  const resolvedBase = sanitizeLoopbackBaseUrl(
    baseUrl || (env && (env.AITHER_SRE_URL || env.AITHER_AWSH_URL)) || DEFAULT_SRE_BASE_URL,
  );
  const fetcher = typeof fetchImpl === "function" ? fetchImpl : globalThis.fetch;
  const tokenReader = typeof readToken === "function"
    ? readToken
    : () => readDefaultHarnessToken({ env });

  // Deduplication memory: dedupeKey -> { severity, firstSeenAt, lastNotifiedAt }
  const seenAnomalies = new Map();
  let lastSnapshot = null;
  let lastSignature = "";
  let timer = null;
  let inFlight = null;

  async function requestLocalJson(endpointPath, { method = "GET", body = undefined } = {}) {
    if (typeof fetcher !== "function") {
      return { ok: false, reachable: false, httpStatus: 0, error: "fetch unavailable" };
    }
    const url = `${resolvedBase}${endpointPath}`;
    const tok = tokenReader();
    const ctl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const abortTimer = ctl ? setTimeout(() => ctl.abort(), Math.max(100, Number(timeoutMs) || DEFAULT_TIMEOUT_MS)) : null;
    const t0 = now();
    try {
      const headers = {
        Accept: "application/json",
        ...(tok ? { Authorization: `Bearer ${tok}` } : {}),
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      };
      const res = await fetcher(url, {
        method,
        headers,
        ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
        ...(ctl ? { signal: ctl.signal } : {}),
      });
      const latencyMs = Math.max(0, now() - t0);
      let data = null;
      if (res && typeof res.json === "function") {
        data = await res.json().catch(() => null);
      } else if (res && typeof res.text === "function") {
        const raw = await res.text().catch(() => "");
        try { data = raw ? JSON.parse(raw) : null; } catch { data = { raw }; }
      }
      if (!res || !res.ok) {
        return {
          ok: false,
          reachable: true,
          httpStatus: Number(res?.status || 0),
          latency_ms: latencyMs,
          data,
          error: (data && (data.error || data.detail)) || `HTTP ${res?.status || 0}`,
        };
      }
      return {
        ok: true,
        reachable: true,
        httpStatus: Number(res.status || 200),
        latency_ms: latencyMs,
        data: data || {},
      };
    } catch (err) {
      return {
        ok: false,
        reachable: false,
        httpStatus: 0,
        latency_ms: Math.max(0, now() - t0),
        error: String((err && err.message) || err || "offline"),
      };
    } finally {
      if (abortTimer) clearTimeout(abortTimer);
    }
  }

  function buildOfflineSnapshot(reason) {
    const ts = now();
    return {
      ok: false,
      reachable: false,
      status: "offline",
      overall: "offline",
      checked_at: new Date(ts).toISOString(),
      source: `${resolvedBase}/ops/sre/status`,
      summary: "Local SRE observability daemon offline",
      pills: [],
      anomalies: [],
      newly_raised: [],
      readiness: null,
      signature: "",
      // Never popup or speak when offline — silent degradation
      notify: false,
      speak: false,
      error: String(reason || "offline"),
    };
  }

  async function poll({ fresh = false } = {}) {
    if (!fresh && inFlight) return inFlight;
    const run = (async () => {
      const res = await requestLocalJson("/ops/sre/status", { method: "GET" });
      const ts = now();
      if (!res.ok) {
        const snap = buildOfflineSnapshot(res.error);
        lastSnapshot = snap;
        return snap;
      }

      const translated = translateSreStatusToPills(res.data, {
        consoleUrl,
        certWarnDays,
        errorSpikeThreshold,
      });

      // Deduplicate active anomalies & prune resolved ones
      const activeKeys = new Set();
      const newlyRaised = [];
      for (const anom of translated.anomalies) {
        const key = anom.dedupeKey || anom.id;
        activeKeys.add(key);
        const prev = seenAnomalies.get(key);
        const prevRank = prev ? (SEVERITY_RANK[prev.severity] ?? 0) : -1;
        const currRank = SEVERITY_RANK[anom.severity] ?? 0;
        const cooldownExpired = prev && (ts - prev.lastNotifiedAt >= cooldownMs) && currRank >= SEVERITY_RANK.critical;
        if (!prev || currRank > prevRank || cooldownExpired) {
          const entry = {
            severity: anom.severity,
            firstSeenAt: prev ? prev.firstSeenAt : ts,
            lastNotifiedAt: ts,
          };
          seenAnomalies.set(key, entry);
          anom.firstSeenAt = entry.firstSeenAt;
          newlyRaised.push(anom);
        } else {
          anom.firstSeenAt = prev.firstSeenAt;
        }
      }
      for (const oldKey of [...seenAnomalies.keys()]) {
        if (!activeKeys.has(oldKey)) seenAnomalies.delete(oldKey);
      }

      const sig = signatureOf(translated.anomalies);
      const changed = sig !== lastSignature;
      lastSignature = sig;

      const highOrCritNew = newlyRaised.filter(
        (a) => (SEVERITY_RANK[a.severity] ?? 0) >= SEVERITY_RANK.high,
      );
      const summary = translated.anomalies.length === 0
        ? "All local SRE checks healthy"
        : `${translated.anomalies.length} local SRE issue(s): ${translated.anomalies[0].title}`;

      const snapshot = {
        ok: true,
        reachable: true,
        status: translated.overall,
        overall: translated.overall,
        checked_at: new Date(ts).toISOString(),
        latency_ms: res.latency_ms,
        source: `${resolvedBase}/ops/sre/status`,
        summary,
        pills: translated.pills,
        anomalies: translated.anomalies,
        newly_raised: newlyRaised,
        readiness: translated.readiness,
        signature: sig,
        // Deduplicated: notify only on genuinely new high/critical anomalies; never auto-speak spam
        notify: highOrCritNew.length > 0,
        speak: false,
        raw: res.data,
      };
      lastSnapshot = snapshot;
      if (changed && typeof onStateChange === "function") {
        try { onStateChange(snapshot); } catch { /* listener errors must not break polling */ }
      }
      return snapshot;
    })();
    inFlight = run;
    try {
      return await run;
    } finally {
      if (inFlight === run) inFlight = null;
    }
  }

  async function getStatus({ fresh = false } = {}) {
    if (!fresh && lastSnapshot) return lastSnapshot;
    return poll({ fresh: true });
  }

  async function runSelfHeal(opts = {}) {
    const req = opts && typeof opts === "object" ? opts : {};
    const action = String(req.action || "").trim();
    if (!action) {
      return {
        ok: false,
        status: "invalid_request",
        error: "self-heal requires a non-empty 'action'",
      };
    }

    const apply = req.apply === true || req.dry_run === false;
    const guard = checkSelfHealProdGuard({ ...req, apply });
    if (!guard.allowed) {
      return {
        ok: false,
        status: "awaiting_prod_approval",
        approval_required: true,
        prod_guard: guard,
        error: guard.reason,
      };
    }

    const forwardBody = {
      action: normalizeSelfHealAction(action),
      ...(req.target != null ? { target: String(req.target) } : {}),
      ...(Array.isArray(req.targets) ? { targets: req.targets.map((t) => String(t)) } : {}),
      ...(req.service != null ? { service: String(req.service) } : {}),
      ...(req.script_number != null ? { script_number: String(req.script_number) } : {}),
      ...(req.patch_driver != null ? { patch_driver: String(req.patch_driver) } : {}),
      ...(req.patch_spec && typeof req.patch_spec === "object" ? { patch_spec: req.patch_spec } : {}),
      ...(req.params && typeof req.params === "object" ? { params: req.params } : {}),
      apply,
      dry_run: !apply,
      include_prod: Boolean(req.include_prod),
      prod_approved: Boolean(req.prod_approved),
      approval_card_id: String(req.approval_card_id || "").trim(),
      via: "awdesk-fairy",
    };

    const res = await requestLocalJson("/ops/sre/self-heal", {
      method: "POST",
      body: forwardBody,
    });
    if (!res.reachable) {
      return {
        ok: false,
        reachable: false,
        status: "offline",
        dry_run: !apply,
        prod_guard: guard,
        error: `Local SRE daemon offline (${res.error})`,
      };
    }
    if (!res.ok) {
      return {
        ok: false,
        reachable: true,
        status: (res.data && res.data.status) || "self_heal_failed",
        httpStatus: res.httpStatus,
        dry_run: !apply,
        prod_guard: guard,
        result: res.data,
        error: res.error,
      };
    }
    return {
      ok: res.data && typeof res.data.ok === "boolean" ? res.data.ok : true,
      reachable: true,
      status: (res.data && res.data.status) || (apply ? "applied" : "dry_run"),
      dry_run: !apply,
      prod_guard: guard,
      result: res.data,
    };
  }

  function start() {
    if (timer) return;
    const interval = Math.max(1000, Number(pollIntervalMs) || DEFAULT_POLL_INTERVAL_MS);
    timer = setInterval(() => {
      poll({ fresh: true }).catch(() => {});
    }, interval);
    if (typeof timer.unref === "function") timer.unref();
  }

  function stop() {
    if (timer) {
      clearInterval(timer);
      timer = null;
    }
  }

  return {
    poll,
    getStatus,
    runSelfHeal,
    getCached: () => lastSnapshot,
    start,
    stop,
    baseUrl: resolvedBase,
  };
}

module.exports = {
  DEFAULT_SRE_BASE_URL,
  DEFAULT_CONSOLE_URL,
  DEFAULT_TIMEOUT_MS,
  DEFAULT_POLL_INTERVAL_MS,
  DEFAULT_COOLDOWN_MS,
  sanitizeLoopbackBaseUrl,
  isProdTarget,
  checkSelfHealProdGuard,
  translateSreStatusToPills,
  createFairySre,
};
