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

    // ── Step 5: AitherRelay AOL Messenger + Forums + DMs + AitherChat ──────
    let aimMode = "channel"; // "channel" | "dm" | "forum" | "aitherchat"
    let aimTarget = "#general";
    let aimThreadId = "";
    const aitherChatHistory = [];

    function setRelayStatus(msg, isErr) {
      const s5 = document.getElementById("status-5");
      if (!s5) return;
      s5.classList.toggle("err", Boolean(isErr));
      s5.textContent = msg || "";
    }

    function renderFeedRows(rows, emptyText) {
      const feed = document.getElementById("aim-feed");
      if (!feed) return;
      feed.textContent = "";
      if (!rows || rows.length === 0) {
        const empty = document.createElement("div");
        empty.className = "aim-msg";
        empty.textContent = emptyText || "Nothing here yet.";
        feed.appendChild(empty);
        return;
      }
      for (const r of rows) {
        const div = document.createElement("div");
        div.className = "aim-msg";
        if (r.tag) {
          const tag = document.createElement("span");
          tag.className = "aim-tag";
          tag.textContent = r.tag;
          div.appendChild(tag);
        }
        const who = document.createElement("strong");
        who.textContent = `${r.who}: `;
        div.appendChild(who);
        div.appendChild(document.createTextNode(r.body || ""));
        if (typeof r.onClick === "function") {
          div.style.cursor = "pointer";
          div.addEventListener("click", r.onClick);
        }
        feed.appendChild(div);
      }
    }

    async function loadActiveAimView() {
      const titleEl = document.getElementById("aim-active-title");
      const toggleBtn = document.getElementById("btn-mode-toggle");
      if (aimMode === "channel") {
        if (titleEl) titleEl.textContent = `Room ${aimTarget}`;
        if (toggleBtn) { toggleBtn.style.display = "inline-flex"; toggleBtn.textContent = "Switch to Forum Board"; }
        if (!api || typeof api.relayMessages !== "function") return;
        const res = await api.relayMessages({ channel: aimTarget });
        renderFeedRows(
          (res?.messages || []).map((m) => ({
            tag: m.is_agent || m.agent ? "AI" : "Human",
            who: m.nick || m.author || "member",
            body: m.content || m.text || "",
          })),
          res?.ok ? `No messages in ${aimTarget} yet.` : (res?.error || "AitherRelay offline"),
        );
      } else if (aimMode === "dm") {
        if (titleEl) titleEl.textContent = `Direct Message @${aimTarget}`;
        if (toggleBtn) toggleBtn.style.display = "none";
        if (!api || typeof api.relayDms !== "function") return;
        const res = await api.relayDms({ partner: aimTarget });
        renderFeedRows(
          (res?.messages || []).map((m) => ({
            tag: m.is_agent || m.agent ? "AI" : "DM",
            who: m.from_nick || m.nick || "member",
            body: m.content || m.text || "",
          })),
          res?.ok ? `Start a 1:1 DM with @${aimTarget}.` : (res?.error || "DMs unavailable"),
        );
      } else if (aimMode === "forum") {
        if (toggleBtn) { toggleBtn.style.display = "inline-flex"; toggleBtn.textContent = "Take to Room Chat"; }
        if (aimThreadId && api && typeof api.relayForumRead === "function") {
          const res = await api.relayForumRead({ thread_id: aimThreadId });
          if (titleEl) titleEl.textContent = `Forum [${aimTarget}] · ${res?.thread?.title || aimThreadId}`;
          renderFeedRows(
            (res?.posts || []).map((p) => ({
              tag: p.is_agent ? "AI" : "Post",
              who: p.author || "member",
              body: p.content || "",
            })),
            "No replies yet. Type below to reply.",
          );
        } else if (api && typeof api.relayForumThreads === "function") {
          if (titleEl) titleEl.textContent = `Forum Board · ${aimTarget}`;
          const res = await api.relayForumThreads({ category_id: aimTarget });
          renderFeedRows(
            (res?.threads || []).map((t) => ({
              tag: `${Number(t.replies || 0)} replies`,
              who: t.title || t.id,
              body: `by ${t.author || "member"} (click to read)`,
              onClick: () => {
                aimThreadId = String(t.id || "");
                loadActiveAimView();
              },
            })),
            "No threads yet. Type 'Title | Body' below to start one.",
          );
        }
      } else if (aimMode === "aitherchat") {
        if (titleEl) titleEl.textContent = "✦ AitherChat (Local-First AI)";
        if (toggleBtn) toggleBtn.style.display = "none";
        renderFeedRows(
          aitherChatHistory.map((m) => ({
            tag: m.role === "user" ? "You" : "Aither",
            who: m.role === "user" ? "You" : "AitherChat",
            body: m.content,
          })),
          "Ask AitherChat anything — runs local-first on your AitherCore models.",
        );
      }
    }

    async function loadBuddyList() {
      const box = document.getElementById("aim-buddy-list");
      if (!box) return;
      let snap = {
        online: false,
        aim_status: "online",
        away_message: "",
        channels: [{ name: "#company" }, { name: "#general" }, { name: "#agents" }],
        people: [],
        agents: [],
        forum_categories: [
          { id: "general", name: "General" },
          { id: "ideas", name: "Ideas" },
          { id: "support", name: "Support" },
          { id: "agents", name: "Agents" },
        ],
      };
      if (api && typeof api.relayBuddies === "function") {
        try {
          const live = await api.relayBuddies();
          if (live) snap = live;
        } catch (err) {
          setRelayStatus(String(err?.message || err), true);
        }
      }
      const sel = document.getElementById("aim-status-select");
      const awayEl = document.getElementById("aim-away-input");
      if (sel && snap.aim_status) sel.value = snap.aim_status;
      if (awayEl && typeof snap.away_message === "string") awayEl.value = snap.away_message;

      box.textContent = "";
      const addSection = (title, items) => {
        const hdr = document.createElement("div");
        hdr.className = "aim-sec";
        hdr.textContent = title;
        box.appendChild(hdr);
        for (const it of items) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "aim-item" + (it.mode === aimMode && it.key === aimTarget ? " active" : "");
          const dot = document.createElement("span");
          dot.className = `dot ${it.status || "online"}`;
          btn.appendChild(dot);
          btn.appendChild(document.createTextNode(it.label));
          btn.addEventListener("click", () => {
            aimMode = it.mode;
            aimTarget = it.key;
            aimThreadId = "";
            loadBuddyList();
            loadActiveAimView();
          });
          box.appendChild(btn);
        }
      };

      addSection("AitherChat", [{ mode: "aitherchat", key: "aitherchat", label: "✦ AitherChat Assistant", status: "online" }]);
      const chs = Array.isArray(snap.channels) && snap.channels.length ? snap.channels : [{ name: "#company" }, { name: "#general" }, { name: "#agents" }];
      addSection("Rooms & Channels", chs.map((c) => ({ mode: "channel", key: c.name, label: c.name, status: "online" })));
      if (Array.isArray(snap.people) && snap.people.length) {
        addSection("People (Humans)", snap.people.map((p) => ({ mode: "dm", key: p.nick, label: `@${p.nick}`, status: p.status || (p.online ? "online" : "offline") })));
      }
      if (Array.isArray(snap.agents) && snap.agents.length) {
        addSection("AI Staff (Agents)", snap.agents.map((a) => ({ mode: "dm", key: a.nick, label: `@${a.nick} [AI]`, status: a.status || (a.online ? "online" : "offline") })));
      }
      addSection("Forum Boards", (snap.forum_categories || []).map((c) => ({ mode: "forum", key: c.id, label: c.name || c.id, status: "online" })));
      setRelayStatus(snap.online ? `Connected to AitherRelay as ${snap.nick}` : (snap.error || "AitherRelay offline — showing local roster"), !snap.online);
    }

    const refreshRelayBtn = document.getElementById("btn-relay-refresh");
    if (refreshRelayBtn) refreshRelayBtn.addEventListener("click", () => { loadBuddyList(); loadActiveAimView(); });

    const aimStatusSel = document.getElementById("aim-status-select");
    if (aimStatusSel) {
      aimStatusSel.addEventListener("change", async () => {
        if (!api || typeof api.relayPresence !== "function") return;
        const awayEl = document.getElementById("aim-away-input");
        await api.relayPresence({ status: aimStatusSel.value, away_message: awayEl ? awayEl.value : "" });
        setRelayStatus(`Presence set to ${aimStatusSel.value.toUpperCase()}`, false);
      });
    }

    const modeToggleBtn = document.getElementById("btn-mode-toggle");
    if (modeToggleBtn) {
      modeToggleBtn.addEventListener("click", () => {
        if (aimMode === "channel") {
          aimMode = "forum";
          aimTarget = aimTarget.replace(/^[#@]+/, "").replace(/-forum$/, "").toLowerCase() || "general";
          aimThreadId = "";
        } else if (aimMode === "forum") {
          aimMode = "channel";
          aimTarget = `#${aimTarget}`;
          aimThreadId = "";
        }
        loadActiveAimView();
      });
    }

    const sendAimBtn = document.getElementById("btn-aim-send");
    if (sendAimBtn) {
      sendAimBtn.addEventListener("click", async () => {
        const input = document.getElementById("aim-compose-input");
        const text = String(input?.value || "").trim();
        if (!text) return;
        if (input) input.value = "";
        try {
          if (aimMode === "channel" && api?.relaySendMessage) {
            const res = await api.relaySendMessage({ channel: aimTarget, content: text });
            setRelayStatus(res?.ok ? `Sent to ${aimTarget}` : (res?.error || "Send failed"), !res?.ok);
          } else if (aimMode === "dm" && api?.relaySendDm) {
            const res = await api.relaySendDm({ partner: aimTarget, content: text });
            setRelayStatus(res?.ok ? `DM sent to @${aimTarget}` : (res?.error || "DM failed"), !res?.ok);
          } else if (aimMode === "forum") {
            if (aimThreadId && api?.relayForumReply) {
              const res = await api.relayForumReply({ thread_id: aimThreadId, content: text });
              setRelayStatus(res?.ok ? "Reply posted" : (res?.error || "Reply failed"), !res?.ok);
            } else if (api?.relayForumCreate) {
              const parts = text.includes("|") ? text.split("|") : [text.slice(0, 80), text];
              const res = await api.relayForumCreate({
                category_id: aimTarget,
                title: String(parts[0] || "").trim(),
                content: String(parts.slice(1).join("|") || parts[0] || "").trim(),
              });
              setRelayStatus(res?.ok ? "Forum thread created" : (res?.error || "Thread failed"), !res?.ok);
            }
          } else if (aimMode === "aitherchat" && api?.aitherChat) {
            aitherChatHistory.push({ role: "user", content: text });
            const res = await api.aitherChat({ prompt: text, history: aitherChatHistory.slice(0, -1) });
            if (res?.ok && res.reply) {
              aitherChatHistory.push({ role: "assistant", content: res.reply });
              setRelayStatus(`AitherChat replied (${res.source})`, false);
            } else {
              setRelayStatus(res?.error || "AitherChat unavailable", true);
            }
          }
          await loadActiveAimView();
        } catch (err) {
          setRelayStatus(String(err?.message || err), true);
        }
      });
    }

    document.querySelectorAll('.step-btn[data-step="5"]').forEach((btn) => {
      btn.addEventListener("click", () => {
        loadBuddyList();
        loadActiveAimView();
      });
    });
  });
})();
