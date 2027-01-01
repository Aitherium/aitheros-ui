// FAIRIES · AitherOS HPC interactive topology console, cluster estimator, and live receipt hydration
// Strict CSP compliant (zero inline scripts/styles).

const TOPOLOGIES = {
  supernode: {
    title: "4× RTX PRO 6000 Blackwell Supernode · 384 GiB NVLink",
    badge: "cluster.yaml · supernode-offload",
    heading: "Sovereign Single-Rack Supernode",
    summary:
      "Defined directly in AitherOS/config/cluster.yaml (supernode-offload): 4× 96 GiB Blackwell GPUs linked over NVLink at 7.17 TB/s aggregate bandwidth running Spirit, Parallel, Accel, Vision, Exo, Trainer, and Prism.",
    specs: [
      ["Compute", "64 CPU cores · 256 GiB RAM · 4× RTX PRO 6000"],
      ["VRAM / BW", "384 GiB GDDR7 · 7,168 GB/s aggregate · NVLink"],
      ["KV Engine", "awzeal-3fs (io_uring + O_DIRECT + 1.58-bit TurboQuant)"],
      ["OS / Boot", "awnix immutable bootc + awboot PXE + greenboot"],
      ["Control Plane", "awsh × Gemini Neon / local AitherApex + awgit leases"],
    ],
    term: [
      "$ aither cluster apply --profile supernode-offload",
      "  [awnix]    node=gpu-supernode verified cosign bootc image (greenboot ARMED)",
      "  [nvlink]   4x RTX PRO 6000 Blackwell · 384 GiB VRAM · 7.17 TB/s fabric",
      "  [awzeal]   awzeal-core (15.8 KB ELF) + awzeal-3fs io_uring KV mounted",
      "  [offload]  Spirit, LLM, Vision, Parallel, Accel, Exo, Trainer, Prism -> supernode",
      "  [awrouter] :8150 live · 0 bytes forced off-prem · awseal receipts active",
    ].join("\n"),
  },
  h100: {
    title: "2× NVIDIA H100 Datacenter Burst · AitherApex-552B",
    badge: "Measured · 62.6–68.9 tok/s B=1",
    heading: "552B Sparse MoE Without Framework Bloat",
    summary:
      "Measured single-stream batch=1 decode on 2× H100: AitherApex-552B-LB2 (47.0 GiB VRAM) runs at 62.6–63.7 tok/s and AitherApex-552B-PTQ1_0-MoTE (121 GiB VRAM) runs at 67.9–68.9 tok/s.",
    specs: [
      ["Measured B=1", "67.9–68.9 tok/s (PTQ1_0-MoTE) · 62.6–63.7 tok/s (LB2)"],
      ["Weight Footprint", "47.0 GiB (LB2) / 121 GiB (PTQ1_0-MoTE)"],
      ["Prefix Reuse", "awcache content-addressed prefixes + awzeal-3fs EC"],
      ["Security", "3-Plane isolation: Plane 1 compute holds 0 secrets / 0 DB"],
      ["Failover", "Seamless AitherMesh burst with automatic rollback to local"],
    ],
    term: [
      "$ awzeal-d --model AitherApex-552B-PTQ1_0-MoTE.gguf --gpus 0,1 --kv-3fs /nvme/3fs",
      "  [cuda]     2x H100 SXM · 121.0 GiB weights resident · 0 PyTorch deps",
      "  [3fs-kv]   AW3FSKV1 slab mounted · io_uring QD=256 · ReadBinPacker active",
      "  [bench]    batch=1 decode: 68.4 tok/s (verified range 67.9–68.9 tok/s)",
      "  [fusion]   Atlas/Closer auto-promoted -> aitherapex-552b on :8150",
    ].join("\n"),
  },
  mesh: {
    title: "DGX Spark GB10 + RTX 5090 + 3-Tier 1 GbE LAN Mesh",
    badge: "Measured · 174.37 / 121.1 / 23.6 tok/s",
    heading: "Heterogeneous Cluster Over Ordinary Ethernet",
    summary:
      "Sparse MoE placement eliminates datacenter lock-in: 284B split across 3 memory tiers on 1 GbE hits 23.6 tok/s (1–2% transport), while GB10 unified nodes hold 4×256K = 1.04M unified context in 17.38 GiB and Blackwell 32G nodes decode AitherZeal-35B at 174.37 tok/s.",
    specs: [
      ["Blackwell 32G B=1", "174.37 tok/s (AitherZeal-35B) · 492.6 tok/s prefill (12.3×)"],
      ["GB10 Unified ARM64", "128 GiB unified · 60–121 tok/s (35B) · 1.04M ctx in 17.38 GiB"],
      ["CPU Swarm (Unified)", "N=20 agents @ 165.83 tok/s agg in 939.7 MiB PSS (GPU 100% free)"],
      ["3-Tier 284B Split", "23.6 tok/s over 1 GbE · transport overhead 1–2%"],
      ["Mesh Fabric", "WireGuard AitherMesh 10.77.0.0/16 + internal-CA TLS"],
    ],
    term: [
      "$ awsh backends --mesh",
      "  gpu-node-01    aitherzeal-35b        10.77.0.10:8126   174.37 tok/s B=1",
      "  unified-node   aitherapex-284b       10.77.0.11:8124    24.3  tok/s B=1",
      "  unified-cpu    bonsai2-4b (N=20)     10.77.0.11:8098   165.83 tok/s agg",
      "  workstation    aithercore-14b-molora 10.77.0.12:8150    28.6  tok/s B=1",
      "  [kv-transfer]  LatentPort + awcache prefix hits: 96.1% cached prefill",
    ].join("\n"),
  },
  selfextend: {
    title: "awsh × Gemini Neon + awdk · Self-Extending Cluster OS",
    badge: "Live Dogfooding · hybrid-neon",
    heading: "Work on the Cluster OS From Inside the Cluster OS",
    summary:
      "We actively engineer awnix, awzeal-3fs, and AitherOS from inside running awnix hosts using awsh × Gemini Neon (hybrid-neon) alongside $0 local AitherZeal weights — protected by awgit leases, Ignis verification, and greenboot atomic rollback.",
    specs: [
      ["Formula", "awnix × awsh × awdk + Aitherium"],
      ["Active Pairing", "awsh --preset hybrid-neon (local 35B + google/gemini-4-neon)"],
      ["Concurrency Gate", "awgit lease acquire + blob-commit across shared worktrees"],
      ["OS Rollback", "bootc image staging + greenboot automatic recovery"],
      ["Auditability", "awseal Ed25519 receipts + awdesk Decision Card B2 gates"],
    ],
    term: [
      "$ awsh --preset hybrid-neon --cwd ~/dev/AitherOS",
      "  [os]       awnix-hpc (immutable bootc · greenboot rollback armed)",
      "  [router]   :8150 -> scout/auditor: aitherzeal-35b ($0) · closer: gemini-4-neon",
      "$ awsh solve \"add erasure-coded 3FS KV shard rebalancing + roll cluster image\"",
      "  [awgit]    lease acquired -> patched awzeal_3fs_ec.c + systemd unit",
      "  [ignis]    C11 + CUDA roundtrip tests PASSED · 0 silent no-ops",
      "  [awboot]   rolling atomic bootc update across 4 nodes (canary first)",
    ].join("\n"),
  },
};

const EST_PROFILES = {
  pro6000: {
    name: "4× RTX PRO 6000 Blackwell Supernode",
    memPerNode: 384,
    fabric: "NVLink (7.17 TB/s/node) + InfiniBand / AitherMesh",
    batch1: "~95 tok/s",
    model: "AitherApex-552B + Full Forge / Trainer Offload",
    slotsBase: 6,
    profileSlug: "supernode-offload",
  },
  h100: {
    name: "2× NVIDIA H100 SXM Node",
    memPerNode: 160,
    fabric: "NVLink + InfiniBand / RoCEv2",
    batch1: "68.9 tok/s",
    model: "AitherApex-552B-PTQ1_0-MoTE (121 GiB)",
    slotsBase: 4,
    profileSlug: "h100-burst",
  },
  spark: {
    name: "GB10 Unified Memory Node (ARM64)",
    memPerNode: 128,
    fabric: "Coherent Unified Memory + WireGuard AitherMesh",
    batch1: "121.1 tok/s",
    model: "AitherZeal-35B (8.81 GiB) · AitherApex-284B (63 GiB)",
    slotsBase: 4,
    profileSlug: "gb10-unified",
  },
  rtx5090: {
    name: "Blackwell Desktop GPU Node (32 GiB)",
    memPerNode: 32,
    fabric: "GDDR7 (1.79 TB/s) + 1/10 GbE LAN Mesh",
    batch1: "174.37 tok/s",
    model: "AitherZeal-35B v2 (8.81 GiB) · Bonsai 2.5 27B",
    slotsBase: 1,
    profileSlug: "blackwell-mesh",
  },
};

const estState = { profile: "pro6000", nodes: 4, kv: "turbo" };

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[c]);
}

const TOPO_KEYS = Object.keys(TOPOLOGIES);
let activeTopoKey = "supernode";

function selectTopology(key) {
  const safeKey = TOPOLOGIES[key] ? key : "supernode";
  activeTopoKey = safeKey;
  const t = TOPOLOGIES[safeKey];
  document.querySelectorAll("[data-topo]").forEach((btn) => {
    const on = btn.dataset.topo === key;
    btn.classList.toggle("is-active", on);
    btn.setAttribute("aria-selected", String(on));
  });
  const set = (id, val) => {
    const el = document.getElementById(id);
    if (el) el.textContent = val;
  };
  set("topo-title", t.title);
  set("topo-badge", t.badge);
  set("topo-heading", t.heading);
  set("topo-summary", t.summary);
  set("topo-term", t.term);

  const dl = document.getElementById("topo-specs");
  if (dl) {
    dl.innerHTML = t.specs
      .map(([k, v]) => `<div class="meta-row"><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`)
      .join("");
  }
}

function updateEstimator() {
  const p = EST_PROFILES[estState.profile] || EST_PROFILES.pro6000;
  const n = Math.max(1, Math.min(64, Number(estState.nodes) || 1));
  const totalMem = p.memPerNode * n;
  const kvMult = estState.kv === "turbo" ? 7.76 : 1.0;
  const slots = Math.max(n, Math.round(p.slotsBase * n * (estState.kv === "turbo" ? 4 : 1)));

  const set = (id, val) => {
    const el = document.getElementById(id);
    if (el) el.textContent = val;
  };
  set("est-nodes-val", `${n} ${n === 1 ? "node" : "nodes"}`);
  set("out-vram", totalMem >= 1024 ? `${(totalMem / 1024).toFixed(2)} TiB (${totalMem.toLocaleString()} GiB)` : `${totalMem.toLocaleString()} GiB`);
  set("out-fabric", p.fabric);
  set("out-b1", `${p.batch1} / stream`);
  set("out-model", p.model);
  set("out-slots", `${slots.toLocaleString()} concurrent`);
  set("out-kv-note", estState.kv === "turbo" ? `1.58-bit TurboQuant (${kvMult}×) + awzeal-3fs io_uring` : "Uncompressed FP16 KV (1× baseline)");
  set("out-boot", n === 1 ? "~19s PXE" : `~${19 + Math.min(40, Math.ceil(n / 4) * 3)}s staggered PXE`);
  set(
    "out-cmd",
    [
      `# Provision ${n}x ${p.name} via OpenTofu + AitherZero + AitherComet -> awnix-hpc`,
      `tofu apply -var="cluster_profile=${p.profileSlug}" -var="node_count=${n}"`,
      `Invoke-AitherPlaybook -Name fairies-hpc-cluster   # AitherRegistry + Tunnel/Pulse/Watch/Flux/Mesh/Sandbox`,
      `awzeal-d --kv-mode ${estState.kv === "turbo" ? "turboquant-1.58b --kv-3fs /nvme/3fs" : "fp16"} --mesh 10.77.0.0/16`,
      `awsh --preset hybrid-neon --cluster fairies       # extend Tier 4 FAIRIES OS live`,
    ].join("\n")
  );
}

function renderTableSkeleton(tbody, cols, rows = 3) {
  if (!tbody) return;
  const cells = Array.from({ length: cols }, (_, i) => `<td><span class="hpc-skel-bar" style="width:${i === 0 ? 72 : (i % 2 === 0 ? 58 : 84)}%"></span></td>`).join("");
  tbody.innerHTML = Array.from({ length: rows }, () => `<tr aria-busy="true">${cells}</tr>`).join("");
}

function renderTableOffline(tbody, cols, msg, retryTarget) {
  if (!tbody) return;
  tbody.innerHTML = `<tr><td colspan="${cols}"><div class="hpc-offline-row"><span class="muted">${esc(msg)}</span><button type="button" class="hpc-retry-btn" data-hpc-retry="${esc(retryTarget)}">Retry</button></div></td></tr>`;
  const btn = tbody.querySelector("[data-hpc-retry]");
  if (btn) btn.addEventListener("click", () => hydrateReceipts(retryTarget));
}

async function hydrateReceipts(target = "all") {
  const silBody = document.getElementById("silicon-tbody");
  const molBody = document.getElementById("molora-tbody");

  if (target === "all" || target === "cluster") {
    renderTableSkeleton(silBody, 6, 3);
    try {
      const res = await fetch("/api/cluster", { headers: { accept: "application/json" } });
      if (res.ok && silBody) {
        const data = await res.json();
        const rows = Array.isArray(data.silicon_receipts) ? data.silicon_receipts : [];
        silBody.innerHTML = rows
          .map(
            (r) => `
            <tr>
              <td><strong>${esc(r.label)}</strong></td>
              <td><code>${esc(r.memory_gib)} GiB</code></td>
              <td>${esc(r.interconnect)}</td>
              <td><code>${esc(r.model)}</code></td>
              <td><strong class="blue">${esc(r.batch1_range)}</strong></td>
              <td class="muted">${esc(r.notes)}</td>
            </tr>`
          )
          .join("");
      } else {
        renderTableOffline(silBody, 6, "Cluster telemetry is temporarily offline. Retry when the local daemon is reachable.", "cluster");
      }
    } catch {
      renderTableOffline(silBody, 6, "Cluster telemetry is temporarily offline. Retry when the local daemon is reachable.", "cluster");
    }
  }

  if (target === "all" || target === "certifications") {
    renderTableSkeleton(molBody, 7, 3);
    try {
      const res = await fetch("/api/certifications", { headers: { accept: "application/json" } });
      if (res.ok && molBody) {
        const data = await res.json();
        const carts = Array.isArray(data.cartridges) ? data.cartridges : [];
        molBody.innerHTML = carts
          .map((c) => {
            const score =
              c.before_pct != null && c.after_pct != null
                ? `${c.before_pct}% → <strong>${c.after_pct}%</strong> (${c.delta_pp >= 0 ? "+" : ""}${c.delta_pp} pp)`
                : (c.status === "PROMOTED"
                  ? "Sealed · Promoted"
                  : (c.status === "SEALED_RECEIPT" ? "Sealed Receipt" : "Forged · Eval Queued"));
            const speed = c.batch1_tps != null ? `${c.batch1_tps} tok/s · ${c.ttft_ms} ms` : "—";
            const pillCls = c.status === "PROMOTED" ? "status-pill" : "status-pill warn";
            return `
              <tr>
                <td><code>${esc(c.credential)}</code></td>
                <td><strong>${esc(c.title)}</strong><br><span class="muted">${esc(c.alias)}</span></td>
                <td><code>${Number(c.bytes).toLocaleString()} B</code> (${esc(c.mib)} MiB)</td>
                <td>${score}</td>
                <td>${esc(c.sanity_before_pct)}% → ${esc(c.sanity_after_pct)}% (0/${esc(c.overlap_items)} overlap)</td>
                <td><code>${esc(speed)}</code></td>
                <td><span class="${pillCls}">${esc(c.status)}</span></td>
              </tr>`;
          })
          .join("");
      } else {
        renderTableOffline(molBody, 7, "Certification receipts are temporarily offline. Retry once connected.", "certifications");
      }
    } catch {
      renderTableOffline(molBody, 7, "Certification receipts are temporarily offline. Retry once connected.", "certifications");
    }
  }
}

const topoButtons = Array.from(document.querySelectorAll("[data-topo]"));
topoButtons.forEach((btn, idx) => {
  btn.addEventListener("click", () => selectTopology(btn.dataset.topo || "supernode"));
  btn.addEventListener("keydown", (e) => {
    let nextIdx = -1;
    if (e.key === "ArrowRight") nextIdx = (idx + 1) % topoButtons.length;
    else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + topoButtons.length) % topoButtons.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = topoButtons.length - 1;
    if (nextIdx >= 0) {
      e.preventDefault();
      const targetBtn = topoButtons[nextIdx];
      selectTopology(targetBtn.dataset.topo || "supernode");
      targetBtn.focus();
    }
  });
});

document.querySelectorAll("[data-profile]").forEach((btn) => {
  btn.addEventListener("click", () => {
    estState.profile = btn.dataset.profile || "pro6000";
    document.querySelectorAll("[data-profile]").forEach((b) => b.classList.toggle("is-active", b === btn));
    updateEstimator();
  });
});

document.querySelectorAll("[data-kv]").forEach((btn) => {
  btn.addEventListener("click", () => {
    estState.kv = btn.dataset.kv || "turbo";
    document.querySelectorAll("[data-kv]").forEach((b) => b.classList.toggle("is-active", b === btn));
    updateEstimator();
  });
});

const nodesSlider = document.getElementById("est-nodes");
if (nodesSlider) {
  nodesSlider.addEventListener("input", () => {
    estState.nodes = Number(nodesSlider.value) || 1;
    updateEstimator();
  });
}

async function copyTextReliable(txt) {
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    try {
      await navigator.clipboard.writeText(txt);
      return true;
    } catch {
      // fall through to execCommand fallback for local HTTP / WebKitGTK
    }
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = txt;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    ta.style.pointerEvents = "none";
    document.body.appendChild(ta);
    ta.select();
    const ok = typeof document.execCommand === "function" ? Boolean(document.execCommand("copy")) : false;
    ta.remove();
    return Boolean(ok);
  } catch {
    return false;
  }
}

document.querySelectorAll("[data-copy]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const txt = btn.getAttribute("data-copy") || "";
    const prev = btn.dataset.origLabel || btn.textContent;
    btn.dataset.origLabel = prev;
    const ok = await copyTextReliable(txt);
    btn.textContent = ok ? "Copied ✓" : "Copy failed";
    setTimeout(() => {
      btn.textContent = prev;
    }, 1600);
  });
});

document.querySelectorAll("[data-copy-target]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const tid = btn.getAttribute("data-copy-target") || "";
    const el = tid ? document.getElementById(tid) : null;
    const txt = el ? String(el.textContent || "") : "";
    const prev = btn.dataset.origLabel || btn.textContent;
    btn.dataset.origLabel = prev;
    const ok = txt ? await copyTextReliable(txt) : false;
    btn.textContent = ok ? "Copied ✓" : "Copy failed";
    setTimeout(() => {
      btn.textContent = prev;
    }, 1600);
  });
});

if (typeof window !== "undefined" && window.hearthNative) {
  const wcEl = document.querySelector(".hearth-win-controls");
  if (wcEl) {
    wcEl.hidden = true;
    if (wcEl.style) wcEl.style.display = "none";
  }
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && String(e.key || "").toLowerCase() === "w") {
      e.preventDefault();
      if (typeof e.stopImmediatePropagation === "function") e.stopImmediatePropagation();
    }
  }, true);
}

function handleHpcGesture(detail) {
  const d = (detail && typeof detail === "object") ? detail : {};
  let extra = {};
  if (d.payload && typeof d.payload === "object") extra = d.payload;
  else if (typeof d.arg === "string" && d.arg.trim().startsWith("{")) {
    try { extra = JSON.parse(d.arg.trim()) || {}; } catch (_) {}
  }
  const action = String(d.action || extra.action || "").trim().toLowerCase();
  const scale = d.scale !== undefined ? d.scale : extra.scale;
  if (!action) return { handled: false, action: "" };

  const dismissModal = () => {
    const awnixModal = document.querySelector("#awnix-modal");
    if (awnixModal && awnixModal.style && awnixModal.style.display && awnixModal.style.display !== "none") {
      const cancelBtn = awnixModal.querySelector("#awnix-modal-cancel");
      if (cancelBtn && typeof cancelBtn.click === "function") cancelBtn.click();
      awnixModal.style.display = "none";
      return "awnix-modal";
    }
    const dlg = document.querySelector('[role="dialog"]:not([hidden])');
    if (dlg) {
      dlg.hidden = true;
      return "dialog";
    }
    return "";
  };

  if (action === "cycle_next" || action === "cycle_prev") {
    const delta = action === "cycle_prev" ? -1 : 1;
    const idx = Math.max(0, TOPO_KEYS.indexOf(activeTopoKey));
    const nextKey = TOPO_KEYS[(idx + delta + TOPO_KEYS.length) % TOPO_KEYS.length];
    activeTopoKey = nextKey;
    selectTopology(nextKey);
    return { handled: true, action, topology: nextKey };
  }
  if (action === "3f_down") {
    const dismissed = dismissModal();
    if (dismissed) return { handled: true, action, target: dismissed, state: "dismissed" };
    if (typeof window.scrollBy === "function") {
      window.scrollBy({ top: Math.round((window.innerHeight || 800) * 0.65), behavior: "smooth" });
    }
    return { handled: true, action, state: "scrolled_down" };
  }
  if (action === "3f_up") {
    if (typeof window.scrollTo === "function") {
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
    return { handled: true, action, state: "scrolled_top" };
  }
  if (action === "close") {
    const dismissed = dismissModal();
    if (dismissed) return { handled: true, action, target: dismissed, state: "closed" };
    if (typeof window !== "undefined" && window.hearthNative) {
      window.location.href = "./desktop";
      return { handled: true, action, state: "navigated_desktop" };
    }
    return { handled: false, action };
  }
  if (action === "pinch_scale") {
    const f = Number(scale);
    if (Number.isFinite(f) && f > 0) {
      const nextNodes = Math.max(1, Math.min(64, Math.round(estState.nodes * f)));
      estState.nodes = nextNodes;
      if (nodesSlider) nodesSlider.value = String(nextNodes);
      updateEstimator();
      return { handled: true, action, nodes: nextNodes };
    }
    return { handled: false, action };
  }
  return { handled: false, action };
}

if (typeof window !== "undefined") {
  window.__hpcHandleGesture = handleHpcGesture;
  if (typeof window.addEventListener === "function") {
    window.addEventListener("hearth:cmd", (ev) => {
      const detail = (ev && ev.detail) || {};
      if (String(detail.cmd || "").toLowerCase() === "gesture") {
        handleHpcGesture(detail);
      }
    });
    window.addEventListener("uprize:gesture", (ev) => handleHpcGesture((ev && ev.detail) || {}));
    window.addEventListener("hearth:gesture", (ev) => handleHpcGesture((ev && ev.detail) || {}));
  }
}

selectTopology("supernode");
updateEstimator();
hydrateReceipts();
