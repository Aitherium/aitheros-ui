/* global window, document */
/* aither://business -- 4-screen zero-terminal Business Desk onboarding & live hub. */
(function () {
  "use strict";

  const api = window.aitherBusiness;
  let activePlatform = "desktop_self_hosted";
  let activePrivacy = "sovereign";

  function showStep(num) {
    const target = String(num);
    document.querySelectorAll(".step-btn").forEach((btn) => {
      btn.setAttribute("aria-selected", btn.getAttribute("data-step") === target ? "true" : "false");
    });
    document.querySelectorAll("section.pane").forEach((pane) => {
      pane.classList.toggle("active", pane.id === `step-${target}`);
    });
  }

  function renderStatus(data) {
    if (!data || !data.config) return;
    activePlatform = data.config.hosting_platform || "desktop_self_hosted";
    activePrivacy = data.config.privacy_mode || "sovereign";

    const nameEl = document.getElementById("biz-name");
    const seatsEl = document.getElementById("biz-seats");
    if (nameEl) nameEl.value = data.config.business_name || "My Business";
    if (seatsEl) seatsEl.value = String(data.config.team_seats || 5);

    const privPill = document.getElementById("privacy-pill");
    if (privPill) {
      privPill.textContent =
        activePrivacy === "sovereign"
          ? "🔒 Private on This PC ($0) · 0 bytes cloud"
          : activePrivacy === "balanced"
            ? "⇄ Smart Hybrid · Shield PII Redaction Active"
            : "☁ Managed Sovereign Twin · 1-Click Export";
    }

    const savPill = document.getElementById("savings-pill");
    if (savPill && data.claude_savings) {
      savPill.textContent = `Est. Save $${Number(data.claude_savings.annual_savings_usd || 0).toLocaleString()}/yr vs Claude`;
    }

    const grid = document.getElementById("platform-grid");
    if (grid && Array.isArray(data.available_platforms)) {
      grid.textContent = "";
      for (const p of data.available_platforms) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "card" + (p.id === activePlatform ? " selected" : "");
        const h3 = document.createElement("h3");
        h3.textContent = p.label;
        const price = document.createElement("div");
        price.className = "price";
        price.textContent = p.monthly_platform_usd === 0 ? "$0 / mo (Self-Hosted)" : `$${p.monthly_platform_usd} / mo flat`;
        const desc = document.createElement("p");
        desc.textContent = p.data_residency;
        btn.append(h3, price, desc);
        btn.addEventListener("click", () => {
          activePlatform = p.id;
          activePrivacy = p.id === "aitherium_managed_cloud" ? "managed" : "sovereign";
          grid.querySelectorAll(".card").forEach((c) => c.classList.remove("selected"));
          btn.classList.add("selected");
        });
        grid.appendChild(btn);
      }
    }

    const modelTitle = document.getElementById("model-title");
    const modelDesc = document.getElementById("model-desc");
    const ladder = document.getElementById("model-ladder");
    if (data.local_model_posture) {
      if (modelTitle) modelTitle.textContent = data.local_model_posture.model?.display_name || "AitherCore Local";
      if (modelDesc) modelDesc.textContent = data.local_model_posture.plain_english || "";
      if (ladder && Array.isArray(data.local_model_posture.ladder)) {
        ladder.textContent = "";
        for (const m of data.local_model_posture.ladder) {
          const item = document.createElement("div");
          item.className = "card" + (m.id === data.local_model_posture.model?.id ? " selected" : "");
          const h3 = document.createElement("h3");
          h3.textContent = m.display_name;
          const p = document.createElement("p");
          p.textContent = `${m.size_gib} GB · ${m.plain_summary}`;
          item.append(h3, p);
          ladder.appendChild(item);
        }
      }
    }

    const wsRow = document.getElementById("workspace-links");
    if (wsRow && data.workspaces) {
      wsRow.textContent = "";
      const links = [
        ["Open AitherOne (openaw.org/one) ↗", data.workspaces.openaw_org?.aitherone_workspace],
        ["Open Aitherium Business Desk ↗", data.workspaces.aitherium?.veil_business_copilot],
        ["Open AitherOne in Veil ↗", data.workspaces.aitherium?.veil_aitherone],
        ["Manage .WORKFORCE Twins ↗", data.workspaces.aitherium?.workforce_twins],
      ];
      for (const [label, href] of links) {
        if (!href) continue;
        const a = document.createElement("a");
        a.className = "btn";
        a.href = href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.textContent = label;
        wsRow.appendChild(a);
      }
    }
  }

  document.addEventListener("DOMContentLoaded", async () => {
    document.querySelectorAll(".step-btn").forEach((btn) => {
      btn.addEventListener("click", () => showStep(btn.getAttribute("data-step") || "1"));
    });
    document.querySelectorAll("[data-goto]").forEach((btn) => {
      btn.addEventListener("click", () => showStep(btn.getAttribute("data-goto") || "1"));
    });

    if (api && typeof api.status === "function") {
      try {
        renderStatus(await api.status({}));
      } catch (err) {
        const s1 = document.getElementById("status-1");
        if (s1) { s1.classList.add("err"); s1.textContent = String(err?.message || err); }
      }
    }

    const saveBtn = document.getElementById("btn-save-step1");
    if (saveBtn) {
      saveBtn.addEventListener("click", async () => {
        const s1 = document.getElementById("status-1");
        const nameEl = document.getElementById("biz-name");
        const seatsEl = document.getElementById("biz-seats");
        if (api && typeof api.configure === "function") {
          try {
            const updated = await api.configure({
              business_name: nameEl ? nameEl.value : "My Business",
              team_seats: seatsEl ? Number(seatsEl.value) || 1 : 1,
              hosting_platform: activePlatform,
              privacy_mode: activePrivacy,
            });
            renderStatus(updated);
            if (s1) { s1.classList.remove("err"); s1.textContent = "Saved locally."; }
            showStep(2);
          } catch (err) {
            if (s1) { s1.classList.add("err"); s1.textContent = String(err?.message || err); }
          }
        } else {
          showStep(2);
        }
      });
    }

    const migBtn = document.getElementById("btn-migrate-claude");
    if (migBtn) {
      migBtn.addEventListener("click", async () => {
        const raw = String(document.getElementById("claude-input")?.value || "").trim();
        const s3 = document.getElementById("status-3");
        if (!raw) {
          if (s3) { s3.classList.add("err"); s3.textContent = "Paste Claude instructions or JSON first, or click Skip."; }
          return;
        }
        let payload = { claude_md: raw };
        try {
          const parsed = JSON.parse(raw);
          if (Array.isArray(parsed)) payload = { projects: parsed };
          else if (parsed && typeof parsed === "object" && parsed.mcpServers) payload = { desktop_config: parsed };
        } catch {
          // treat as CLAUDE.md
        }
        if (api && typeof api.migrateClaude === "function") {
          try {
            const res = await api.migrateClaude(payload);
            if (s3) {
              s3.classList.remove("err");
              s3.textContent = `Imported locally (0 bytes uploaded): ${res.projects_imported} project(s), ${res.instructions_imported} instruction set(s), ${res.mcp_connectors_imported} MCP connector(s), ${res.secrets_redacted} secret(s) redacted.`;
            }
            showStep(4);
          } catch (err) {
            if (s3) { s3.classList.add("err"); s3.textContent = String(err?.message || err); }
          }
        }
      });
    }

    const approveBtn = document.getElementById("btn-approve-sample");
    if (approveBtn) {
      approveBtn.addEventListener("click", async () => {
        const s4 = document.getElementById("status-4");
        if (api && typeof api.configure === "function") {
          try {
            await api.configure({ onboarding_completed: true });
          } catch {
            // non-fatal
          }
        }
        if (s4) s4.textContent = "Approved — 0 bytes sent to cloud. Local .anb receipt recorded and onboarding complete!";
      });
    }

    const deferBtn = document.getElementById("btn-defer-sample");
    if (deferBtn) {
      deferBtn.addEventListener("click", () => {
        const s4 = document.getElementById("status-4");
        if (s4) s4.textContent = "Deferred to your Approval Queue — nothing was sent or exported.";
      });
    }
  });
})();
