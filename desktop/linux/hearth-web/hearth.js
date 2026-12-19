/* Aither Hearth — Living Seed Canvas & Interactive Spaces Engine */
(() => {
  "use strict";

  const PALETTE = {
    amber: "#f4a261",
    terracotta: "#e07a5f",
    gold: "#ffcf5c",
    clay: "#c9956b",
    slate: "#7da7c7",
    cream: "#fffaf5",
  };

  const STUDY_COLORS = {
    0: "rgba(255, 245, 235, 0.045)",
    1: "rgba(244, 162, 97, 0.88)",
    2: "rgba(224, 122, 95, 0.88)",
    3: "rgba(255, 207, 92, 0.88)",
    4: "rgba(125, 167, 199, 0.84)",
  };

  const state = {
    scene: "seed",
    cards: [],
    spaces: {},
    telemetry: null,
    activeTheme: "hearth",
    focusedCardId: null,
    busyGrowing: false,
    headlineOverride: null,
    headlineTimer: null,
    swarmBoostUntil: 0,
  };

  const dom = {
    body: document.body,
    canvas: document.getElementById("hearth-canvas"),
    headline: document.getElementById("hearth-headline"),
    subhead: document.getElementById("hearth-subhead"),
    leftRail: document.getElementById("left-rail"),
    rightRail: document.getElementById("right-rail"),
    leafList: document.getElementById("leaf-list"),
    devicesList: document.getElementById("devices-list"),
    cardsStage: document.getElementById("cards-stage"),
    meshStage: document.getElementById("mesh-stage"),
    meshSeedSummary: document.getElementById("mesh-seed-summary"),
    meshStatusText: document.getElementById("mesh-status-text"),
    modelFamilyGrid: document.getElementById("model-family-grid"),
    meshNodeBadges: document.getElementById("mesh-node-badges"),
    meshConstellationSpacer: document.getElementById("mesh-constellation-spacer"),
    servicePills: document.getElementById("service-pills"),
    btnBackSeed: document.getElementById("btn-back-seed"),
    btnMeshControl: document.getElementById("btn-mesh-control"),
    btnLocalMenu: document.getElementById("btn-local-menu"),
    localPopover: document.getElementById("local-popover"),
    localBadgeText: document.getElementById("local-badge-text"),
    promptForm: document.getElementById("prompt-form"),
    promptInput: document.getElementById("prompt-input"),
    promptSend: document.getElementById("prompt-send"),
    privacyCaption: document.getElementById("privacy-caption"),
  };

  // Animation & canvas state
  const anim = {
    w: window.innerWidth,
    h: window.innerHeight,
    dpr: Math.min(window.devicePixelRatio || 1, 2),
    t: 0,
    lastTs: performance.now(),
    dotCache: null,
    stemGrow: 0,
    stemTarget: 0,
    firefly: {
      x: window.innerWidth * 0.62,
      y: window.innerHeight * 0.42,
      trail: [],
      mode: "drift", // "drift" | "planting" | "departing"
      startX: 0,
      startY: 0,
      prog: 0,
    },
    shockwaves: [],
    constructions: [], // { cardId, rect, startedAt, duration, motes: [...] }
    swarmMotes: [],
    cardRects: new Map(), // cardId -> {x, y, w, h} in viewport coords
    tetherPulses: [],
  };

  const ctx = dom.canvas.getContext("2d", { alpha: false });

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function easeOutCubic(t) {
    return 1 - Math.pow(1 - clamp(t, 0, 1), 3);
  }

  function easeInOutQuad(t) {
    t = clamp(t, 0, 1);
    return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
  }

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const data = await res.json().catch(() => ({ ok: false }));
    if (!res.ok && data.ok !== false) {
      return { ok: false, status: res.status, ...data };
    }
    return data;
  }

  function invokeNativeAction(action, payload = {}) {
    if (window.hearthNative && typeof window.hearthNative.invoke === "function") {
      if (window.hearthNative.invoke(action, payload)) {
        return Promise.resolve({ ok: true });
      }
    }
    return api("/api/action", {
      method: "POST",
      body: JSON.stringify({ action, payload }),
    });
  }

  function setTemporaryHeadline(text, durationMs = 3600) {
    state.headlineOverride = text;
    if (state.headlineTimer) {
      clearTimeout(state.headlineTimer);
      state.headlineTimer = null;
    }
    updateHeadline();
    if (durationMs > 0) {
      state.headlineTimer = setTimeout(() => {
        state.headlineOverride = null;
        state.headlineTimer = null;
        updateHeadline();
      }, durationMs);
    }
  }

  function effectiveScene() {
    if (state.scene === "mesh") return "mesh";
    if (state.cards.length > 0) return "cards";
    return "seed";
  }

  function updateHeadline() {
    const sc = effectiveScene();
    let title = "An empty canvas. Nothing here until you ask.";
    let sub = "";

    if (state.headlineOverride) {
      title = state.headlineOverride;
    } else if (sc === "mesh") {
      title = "The Aither family. From your PC to the mesh.";
      sub = "Underneath it all: AitherMesh. Keep it 100% local for free — or reach into the mesh.";
    } else if (sc === "cards") {
      const n = state.cards.length;
      if (n <= 2) {
        title = "No apps inside. Agents build what you ask for.";
      } else if (n <= 4) {
        title = "The more you ask, the more it grows.";
      } else {
        title = "One spine. Everything grows from your seed.";
      }
    }

    if (dom.headline.textContent !== title) {
      dom.headline.classList.add("fading");
      setTimeout(() => {
        dom.headline.textContent = title;
        dom.headline.classList.remove("fading");
      }, 110);
    }
    if (sub) {
      dom.subhead.textContent = sub;
      dom.subhead.hidden = false;
    } else {
      dom.subhead.hidden = true;
    }
  }

  // --- Offscreen OLED Radial Background + Fading Dot Grid Cache ---
  function rebuildDotCache() {
    const off = document.createElement("canvas");
    off.width = Math.max(1, Math.round(anim.w * anim.dpr));
    off.height = Math.max(1, Math.round(anim.h * anim.dpr));
    const octx = off.getContext("2d", { alpha: false });
    octx.scale(anim.dpr, anim.dpr);

    const w = anim.w;
    const h = anim.h;
    const cx = w * 0.5;
    const cy = h * 0.48;
    const rad = Math.max(w, h) * 0.66;

    const bg = octx.createRadialGradient(cx, cy, 16, cx, cy, rad);
    bg.addColorStop(0.0, "#130b07");
    bg.addColorStop(0.30, "#0a0605");
    bg.addColorStop(0.68, "#050403");
    bg.addColorStop(1.0, "#040303");
    octx.fillStyle = bg;
    octx.fillRect(0, 0, w, h);

    // Subtle radial-fading micro dot grid
    const step = 34;
    const maxD = Math.max(1, Math.hypot(cx, cy));
    for (let gx = 17; gx < w; gx += step) {
      const dx = gx - cx;
      for (let gy = 17; gy < h; gy += step) {
        const dist = Math.hypot(dx, gy - cy) / maxD;
        const alpha = Math.max(0.012, 0.095 * Math.pow(1 - Math.min(1, dist), 1.65));
        octx.fillStyle = `rgba(244, 178, 114, ${alpha.toFixed(4)})`;
        octx.beginPath();
        octx.arc(gx, gy, 0.95, 0, Math.PI * 2);
        octx.fill();
      }
    }
    anim.dotCache = off;
  }

  function resizeCanvas() {
    anim.w = window.innerWidth;
    anim.h = window.innerHeight;
    anim.dpr = Math.min(window.devicePixelRatio || 1, 2);
    dom.canvas.width = Math.max(1, Math.round(anim.w * anim.dpr));
    dom.canvas.height = Math.max(1, Math.round(anim.h * anim.dpr));
    rebuildDotCache();
    layoutCardsInStage();
  }

  // --- Ambient Swarm Motes Initialization ---
  function initSwarmMotes(count = 48) {
    anim.swarmMotes = [];
    const colors = [PALETTE.gold, PALETTE.amber, PALETTE.terracotta, "#ffe9be"];
    for (let i = 0; i < count; i++) {
      anim.swarmMotes.push({
        x: Math.random() * anim.w,
        y: Math.random() * anim.h,
        vx: (Math.random() - 0.5) * 0.55,
        vy: (Math.random() - 0.5) * 0.45,
        r: 1.5 + Math.random() * 1.9,
        phase: Math.random() * Math.PI * 2,
        color: colors[i % colors.length],
        targetIdx: i % 6,
      });
    }
  }

  function seedSoilPos() {
    return { x: 52, y: anim.h - 116 };
  }

  // --- Firefly Planting Trigger ---
  function triggerFireflyPlanting() {
    const ff = anim.firefly;
    ff.mode = "planting";
    ff.startX = ff.x;
    ff.startY = ff.y;
    ff.prog = 0;
  }

  function spawnShockwave(x, y, maxR = 128, color = PALETTE.gold) {
    anim.shockwaves.push({
      x,
      y,
      r: 6,
      maxR,
      color,
      alpha: 0.9,
    });
  }

  function triggerSwarmBuildForCard(cardId, delayMs = 0) {
    const soil = seedSoilPos();
    const startAt = performance.now() + delayMs;
    const motes = [];
    const colors = [PALETTE.gold, PALETTE.amber, PALETTE.terracotta, "#fff3d6"];
    for (let i = 0; i < 12; i++) {
      motes.push({
        sx: soil.x + (Math.random() - 0.5) * 24,
        sy: soil.y - Math.random() * 48,
        angle: (i / 12) * Math.PI * 2,
        edgePos: i / 12,
        color: colors[i % colors.length],
        size: 2.0 + (i % 3) * 0.8,
      });
    }
    anim.constructions.push({
      cardId,
      startedAt: startAt,
      duration: 860,
      motes,
      revealed: false,
    });
  }

  function triggerSwarmPulse() {
    anim.swarmBoostUntil = performance.now() + 4500;
    setTemporaryHeadline("48 agents. One swarm.", 4500);
    const soil = seedSoilPos();
    spawnShockwave(soil.x, soil.y, 150, PALETTE.amber);
  }

  // --- Auto-Layout & Drag Coordinates for Interactive Cards ---
  function computeAutoRect(index, total, stageW, stageH) {
    const count = Math.max(1, Math.min(9, total));
    const cols = count === 1 ? 1 : count === 2 ? 2 : count === 4 ? 2 : 3;
    const rows = Math.ceil(count / cols);
    const gapX = 20;
    const gapY = 18;

    const maxCardW = count === 1 ? 430 : cols === 2 ? 390 : 356;
    const maxCardH = rows === 1 ? 300 : rows === 2 ? 276 : 232;

    const availW = Math.max(260, stageW - gapX * (cols - 1) - 16);
    const availH = Math.max(190, stageH - gapY * (rows - 1) - 16);

    const cw = Math.min(maxCardW, Math.floor(availW / cols));
    const ch = Math.min(maxCardH, Math.floor(availH / rows));

    const row = Math.floor(index / cols);
    const col = index % cols;
    const itemsInRow = row === rows - 1 ? count - row * cols : cols;

    const rowW = itemsInRow * cw + (itemsInRow - 1) * gapX;
    const totalH = rows * ch + (rows - 1) * gapY;

    const startX = Math.max(8, Math.round((stageW - rowW) / 2));
    const startY = Math.max(6, Math.round((stageH - totalH) / 2));

    return {
      x: startX + col * (cw + gapX),
      y: startY + row * (ch + gapY),
      w: cw,
      h: ch,
    };
  }

  function layoutCardsInStage() {
    const stageRect = dom.cardsStage.getBoundingClientRect();
    if (stageRect.width < 40 || stageRect.height < 40) return;

    const cards = state.cards;
    anim.cardRects.clear();

    cards.forEach((card, idx) => {
      const el = dom.cardsStage.querySelector(`.hearth-card[data-card-id="${CSS.escape(card.id)}"]`);
      if (!el) return;
      const auto = computeAutoRect(idx, cards.length, stageRect.width, stageRect.height);
      let left = auto.x;
      let top = auto.y;
      if (card.pos && typeof card.pos.nx === "number" && typeof card.pos.ny === "number") {
        left = Math.round(clamp(card.pos.nx * stageRect.width, 4, Math.max(4, stageRect.width - auto.w - 4)));
        top = Math.round(clamp(card.pos.ny * stageRect.height, 4, Math.max(4, stageRect.height - auto.h - 4)));
      }
      el.style.left = `${left}px`;
      el.style.top = `${top}px`;
      el.style.width = `${auto.w}px`;
      el.style.height = `${auto.h}px`;

      anim.cardRects.set(card.id, {
        x: stageRect.left + left,
        y: stageRect.top + top,
        w: auto.w,
        h: auto.h,
      });
    });
  }

  function updateSingleCardViewportRect(cardId, el) {
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0) {
      anim.cardRects.set(cardId, { x: r.left, y: r.top, w: r.width, h: r.height });
    }
  }

  // --- Persistence Helpers for Space Widgets ---
  const saveTimers = new Map();
  function persistSpaceData(cardId, extraPatch = {}) {
    const data = state.spaces[cardId] || {};
    if (saveTimers.has(cardId)) {
      clearTimeout(saveTimers.get(cardId));
    }
    const timer = setTimeout(() => {
      saveTimers.delete(cardId);
      api(`/api/spaces/${encodeURIComponent(cardId)}`, {
        method: "PATCH",
        body: JSON.stringify({ data, ...extraPatch }),
      }).catch(() => {});
    }, 120);
    saveTimers.set(cardId, timer);
  }

  function persistCardPosition(cardId, nx, ny) {
    const card = state.cards.find((c) => c.id === cardId);
    if (card) {
      card.pos = { nx: Number(nx.toFixed(4)), ny: Number(ny.toFixed(4)) };
    }
    api(`/api/spaces/${encodeURIComponent(cardId)}`, {
      method: "PATCH",
      body: JSON.stringify({ pos: { nx: Number(nx.toFixed(4)), ny: Number(ny.toFixed(4)) } }),
    }).catch(() => {});
  }

  // --- Interactive Card Widget Renderers ---
  function renderCardBody(card, bodyEl, badgeEl) {
    const data = state.spaces[card.id] || {};
    const kind = String(card.kind || "lines");
    bodyEl.innerHTML = "";

    if (kind === "tiles" || card.id === "recipes") {
      renderRecipesWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "bars" || card.id === "invoices") {
      renderInvoicesWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "calendar" || card.id === "study-planner") {
      renderStudyPlannerWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "progress" || card.id === "budget") {
      renderBudgetWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "heatmap" || card.id === "workouts") {
      renderWorkoutsWidget(card, data, bodyEl, badgeEl);
    } else if (card.id === "journal" || (Array.isArray(data.entries) && !Array.isArray(data.items))) {
      renderJournalWidget(card, data, bodyEl, badgeEl);
    } else {
      renderCustomChecklistWidget(card, data, bodyEl, badgeEl);
    }
  }

  function renderRecipesWidget(card, data, bodyEl, badgeEl) {
    if (!Array.isArray(data.items)) data.items = [];
    const remaining = data.items.filter((i) => !i.done).length;
    badgeEl.textContent = `${data.items.length} saved`;
    badgeEl.hidden = false;

    const list = document.createElement("div");
    list.className = "card-scroll";
    const swatches = [PALETTE.terracotta, PALETTE.amber, PALETTE.gold, PALETTE.clay];

    data.items.forEach((item, idx) => {
      const row = document.createElement("div");
      row.className = `recipe-row${item.done ? " done" : ""}`;
      const swColor = item.color || swatches[idx % swatches.length];
      const ingrText = Array.isArray(item.ingredients) && item.ingredients.length
        ? item.ingredients.slice(0, 3).join(" · ")
        : (item.meta || "Family favorite");
      row.innerHTML = `
        <div class="recipe-swatch" style="background:${escapeHtml(swColor)}">${item.done ? "✓" : ""}</div>
        <div class="recipe-info">
          <div class="recipe-name">${escapeHtml(item.title || item.text || "Recipe")}</div>
          <div class="recipe-sub">${escapeHtml(ingrText)}</div>
        </div>
        <button type="button" class="recipe-del" title="Remove">×</button>
      `;
      row.addEventListener("click", (e) => {
        if (e.target.closest(".recipe-del")) return;
        item.done = !item.done;
        state.spaces[card.id] = data;
        renderRecipesWidget(card, data, bodyEl, badgeEl);
        persistSpaceData(card.id);
      });
      row.querySelector(".recipe-del").addEventListener("click", (e) => {
        e.stopPropagation();
        data.items.splice(idx, 1);
        state.spaces[card.id] = data;
        renderRecipesWidget(card, data, bodyEl, badgeEl);
        persistSpaceData(card.id);
      });
      list.appendChild(row);
    });
    bodyEl.appendChild(list);

    const form = document.createElement("form");
    form.className = "inline-add-form";
    form.innerHTML = `
      <input class="inline-input" type="text" placeholder="Add recipe or ingredient…" maxlength="80" />
      <button type="submit" class="inline-add-btn">+ Add</button>
    `;
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const inp = form.querySelector("input");
      const val = inp.value.trim();
      if (!val) return;
      data.items.unshift({
        id: `r_${Date.now()}`,
        title: val,
        meta: "Added locally",
        color: swatches[data.items.length % swatches.length],
        done: false,
        ingredients: ["Fresh local note"],
      });
      inp.value = "";
      state.spaces[card.id] = data;
      renderRecipesWidget(card, data, bodyEl, badgeEl);
      persistSpaceData(card.id);
    });
    bodyEl.appendChild(form);
    if (remaining === 0 && data.items.length > 0) {
      badgeEl.textContent = "All prepped";
    }
  }

  function renderInvoicesWidget(card, data, bodyEl, badgeEl) {
    if (!Array.isArray(data.bills)) data.bills = [];
    const total = data.bills.reduce((acc, b) => acc + Number(b.amount || 0), 0);
    const unpaid = data.bills.filter((b) => !b.paid).reduce((acc, b) => acc + Number(b.amount || 0), 0);
    badgeEl.textContent = unpaid > 0 ? `$${unpaid.toFixed(0)} due` : "All paid";
    badgeEl.hidden = false;

    const list = document.createElement("div");
    list.className = "card-scroll";
    data.bills.forEach((bill) => {
      const row = document.createElement("div");
      row.className = `invoice-row${bill.paid ? " paid" : ""}`;
      row.innerHTML = `
        <span class="invoice-dot ${bill.paid ? "paid" : "unpaid"}"></span>
        <span class="invoice-label">${escapeHtml(bill.label)}</span>
        <span class="invoice-amt">$${Number(bill.amount || 0).toFixed(0)}</span>
      `;
      row.title = bill.paid ? "Click to mark unpaid" : "Click to mark paid";
      row.addEventListener("click", () => {
        bill.paid = !bill.paid;
        state.spaces[card.id] = data;
        renderInvoicesWidget(card, data, bodyEl, badgeEl);
        persistSpaceData(card.id);
      });
      list.appendChild(row);
    });
    bodyEl.appendChild(list);

    // Live SVG Bar Chart
    const series = [...(Array.isArray(data.history) ? data.history.slice(-5) : [240, 310, 280, 360, 330]), Math.max(40, total)];
    const maxV = Math.max(100, ...series);
    const barW = 14;
    const gap = 8;
    const svgW = series.length * (barW + gap);
    const barsSvg = series
      .map((val, i) => {
        const bh = Math.max(6, Math.round((val / maxV) * 38));
        const x = i * (barW + gap);
        const y = 42 - bh;
        const fill = i === series.length - 1 ? PALETTE.gold : PALETTE.amber;
        const op = i === series.length - 1 ? "0.98" : "0.68";
        return `<rect x="${x}" y="${y}" width="${barW}" height="${bh}" rx="3" fill="${fill}" fill-opacity="${op}" />`;
      })
      .join("");

    const chartWrap = document.createElement("div");
    chartWrap.className = "invoice-chart-wrap";
    chartWrap.innerHTML = `
      <svg class="invoice-svg" viewBox="0 0 ${svgW} 44" preserveAspectRatio="xMinYMax meet">${barsSvg}</svg>
      <div class="invoice-totals">
        <div class="invoice-total-val">$${total.toFixed(0)}</div>
        <div class="invoice-total-sub">${data.bills.filter((b) => b.paid).length}/${data.bills.length} paid</div>
      </div>
    `;
    bodyEl.appendChild(chartWrap);

    const form = document.createElement("form");
    form.className = "inline-add-form";
    form.innerHTML = `
      <input class="inline-input" data-f="label" type="text" placeholder="Add bill…" maxlength="42" />
      <input class="inline-input inline-input-num" data-f="amt" type="number" min="1" step="1" placeholder="$" />
      <button type="submit" class="inline-add-btn">+</button>
    `;
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const lbl = form.querySelector('[data-f="label"]').value.trim();
      const amt = parseFloat(form.querySelector('[data-f="amt"]').value || "0");
      if (!lbl) return;
      data.bills.unshift({
        id: `b_${Date.now()}`,
        label: lbl,
        amount: Number.isFinite(amt) && amt > 0 ? amt : 45,
        due: "This month",
        paid: false,
      });
      state.spaces[card.id] = data;
      renderInvoicesWidget(card, data, bodyEl, badgeEl);
      persistSpaceData(card.id);
    });
    bodyEl.appendChild(form);
  }

  function renderStudyPlannerWidget(card, data, bodyEl, badgeEl) {
    const days = Array.isArray(data.days) && data.days.length === 7 ? data.days : ["M", "T", "W", "T", "F", "S", "S"];
    const slots = Array.isArray(data.slots) && data.slots.length === 3 ? data.slots : ["AM", "PM", "Eve"];
    if (!Array.isArray(data.grid) || data.grid.length !== 3) {
      data.grid = [
        [1, 0, 2, 1, 0, 3, 0],
        [0, 3, 1, 0, 2, 0, 4],
        [2, 1, 0, 4, 3, 2, 1],
      ];
    }
    if (!Array.isArray(data.legend) || !data.legend.length) {
      data.legend = [
        { code: 1, label: "Math", color: PALETTE.amber },
        { code: 2, label: "Reading", color: PALETTE.terracotta },
        { code: 3, label: "Science", color: PALETTE.gold },
        { code: 4, label: "Music", color: PALETTE.slate },
      ];
    }

    const activeCount = data.grid.flat().filter((v) => v > 0).length;
    badgeEl.textContent = `${activeCount} blocks`;
    badgeEl.hidden = false;

    const dayRow = document.createElement("div");
    dayRow.className = "study-days";
    dayRow.innerHTML = `<span></span>` + days.map((d) => `<span class="study-day-lbl">${escapeHtml(d.slice(0, 3))}</span>`).join("");
    bodyEl.appendChild(dayRow);

    const gridEl = document.createElement("div");
    gridEl.className = "study-grid";

    data.grid.forEach((rowArr, rIdx) => {
      const rEl = document.createElement("div");
      rEl.className = "study-row";
      const sLbl = document.createElement("span");
      sLbl.className = "study-slot-lbl";
      sLbl.textContent = slots[rIdx] || `S${rIdx + 1}`;
      rEl.appendChild(sLbl);

      rowArr.forEach((val, cIdx) => {
        const cell = document.createElement("button");
        cell.type = "button";
        cell.className = "study-cell";
        const leg = data.legend.find((l) => l.code === val);
        cell.style.background = leg ? leg.color : STUDY_COLORS[val] || STUDY_COLORS[0];
        cell.title = `${days[cIdx]} ${slots[rIdx]}: ${leg ? leg.label : "Open"} (click to cycle)`;
        cell.addEventListener("click", () => {
          const nextVal = (Number(val || 0) + 1) % (data.legend.length + 1);
          data.grid[rIdx][cIdx] = nextVal;
          state.spaces[card.id] = data;
          renderStudyPlannerWidget(card, data, bodyEl, badgeEl);
          persistSpaceData(card.id);
        });
        rEl.appendChild(cell);
      });
      gridEl.appendChild(rEl);
    });
    bodyEl.appendChild(gridEl);

    const legendEl = document.createElement("div");
    legendEl.className = "study-legend";
    data.legend.forEach((item) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "study-leg-chip";
      chip.title = "Click to rename subject";
      chip.innerHTML = `<span class="study-leg-dot" style="background:${escapeHtml(item.color)}"></span><span>${escapeHtml(item.label)}</span>`;
      chip.addEventListener("click", () => {
        const renamed = window.prompt("Rename study block label:", item.label);
        if (renamed && renamed.trim()) {
          item.label = renamed.trim().slice(0, 18);
          state.spaces[card.id] = data;
          renderStudyPlannerWidget(card, data, bodyEl, badgeEl);
          persistSpaceData(card.id);
        }
      });
      legendEl.appendChild(chip);
    });
    bodyEl.appendChild(legendEl);
  }

  function renderBudgetWidget(card, data, bodyEl, badgeEl) {
    if (!Array.isArray(data.categories)) data.categories = [];
    const totalSpent = data.categories.reduce((a, c) => a + Number(c.spent || 0), 0);
    const totalLimit = data.categories.reduce((a, c) => a + Math.max(1, Number(c.limit || 100)), 0);
    const pct = totalLimit > 0 ? Math.round((totalSpent / totalLimit) * 100) : 0;
    badgeEl.textContent = `$${totalSpent} / $${totalLimit} (${pct}%)`;
    badgeEl.hidden = false;

    const list = document.createElement("div");
    list.className = "card-scroll";
    const colors = [PALETTE.amber, PALETTE.gold, PALETTE.terracotta, PALETTE.clay];

    data.categories.forEach((cat, idx) => {
      const lim = Math.max(1, Number(cat.limit || 100));
      const sp = Math.max(0, Number(cat.spent || 0));
      const wPct = Math.min(100, Math.round((sp / lim) * 100));
      const col = cat.color || colors[idx % colors.length];

      const row = document.createElement("div");
      row.className = "budget-row";
      row.innerHTML = `
        <div class="budget-top">
          <span class="budget-name">${escapeHtml(cat.name)}</span>
          <div class="budget-nums">
            <button type="button" class="budget-step" data-d="-25" title="-$25">−</button>
            <span>$${sp}/$${lim}</span>
            <button type="button" class="budget-step" data-d="25" title="+$25">+</button>
          </div>
        </div>
        <div class="budget-track">
          <div class="budget-fill" style="width:${wPct}%;background:${escapeHtml(sp > lim ? PALETTE.terracotta : col)}"></div>
        </div>
      `;
      row.querySelectorAll(".budget-step").forEach((btn) => {
        btn.addEventListener("click", () => {
          const delta = Number(btn.dataset.d || 0);
          cat.spent = Math.max(0, sp + delta);
          state.spaces[card.id] = data;
          renderBudgetWidget(card, data, bodyEl, badgeEl);
          persistSpaceData(card.id);
        });
      });
      list.appendChild(row);
    });
    bodyEl.appendChild(list);

    const form = document.createElement("form");
    form.className = "inline-add-form";
    form.innerHTML = `
      <input class="inline-input" data-f="name" type="text" placeholder="Category…" maxlength="32" />
      <input class="inline-input inline-input-num" data-f="limit" type="number" min="25" step="25" placeholder="Limit" />
      <button type="submit" class="inline-add-btn">+</button>
    `;
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const nm = form.querySelector('[data-f="name"]').value.trim();
      const lim = parseInt(form.querySelector('[data-f="limit"]').value || "200", 10);
      if (!nm) return;
      data.categories.push({
        id: `c_${Date.now()}`,
        name: nm,
        spent: 0,
        limit: Number.isFinite(lim) && lim > 0 ? lim : 200,
        color: colors[data.categories.length % colors.length],
      });
      state.spaces[card.id] = data;
      renderBudgetWidget(card, data, bodyEl, badgeEl);
      persistSpaceData(card.id);
    });
    bodyEl.appendChild(form);
  }

  function renderJournalWidget(card, data, bodyEl, badgeEl) {
    if (!Array.isArray(data.entries)) data.entries = [];
    badgeEl.textContent = `${data.entries.length} notes`;
    badgeEl.hidden = false;

    const list = document.createElement("div");
    list.className = "card-scroll";
    const dots = [PALETTE.gold, PALETTE.amber, PALETTE.terracotta];

    data.entries.forEach((entry, idx) => {
      const row = document.createElement("div");
      row.className = "journal-row";
      row.innerHTML = `
        <span class="journal-dot" style="background:${escapeHtml(entry.accent || dots[idx % dots.length])}"></span>
        <div class="journal-body">
          <div class="journal-text">${escapeHtml(entry.text)}</div>
          <div class="journal-ts">${escapeHtml(entry.ts || "Saved locally")}</div>
        </div>
        <button type="button" class="recipe-del" title="Delete note">×</button>
      `;
      row.querySelector(".recipe-del").addEventListener("click", () => {
        data.entries.splice(idx, 1);
        state.spaces[card.id] = data;
        renderJournalWidget(card, data, bodyEl, badgeEl);
        persistSpaceData(card.id);
      });
      list.appendChild(row);
    });
    bodyEl.appendChild(list);

    const form = document.createElement("form");
    form.className = "inline-add-form";
    form.innerHTML = `
      <input class="inline-input" type="text" placeholder="Write a moment…" maxlength="140" />
      <button type="submit" class="inline-add-btn">Save</button>
    `;
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const inp = form.querySelector("input");
      const txt = inp.value.trim();
      if (!txt) return;
      const now = new Date();
      const ts = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      data.entries.unshift({
        id: `j_${Date.now()}`,
        ts: `Today · ${ts}`,
        text: txt,
        accent: dots[data.entries.length % dots.length],
      });
      inp.value = "";
      state.spaces[card.id] = data;
      renderJournalWidget(card, data, bodyEl, badgeEl);
      persistSpaceData(card.id);
    });
    bodyEl.appendChild(form);
  }

  function computeWorkoutStreak(cells) {
    const flat = cells.flat();
    let streak = 0;
    for (let i = flat.length - 1; i >= 0; i--) {
      if (flat[i] > 0) streak += 1;
      else if (streak > 0) break;
    }
    return streak;
  }

  function renderWorkoutsWidget(card, data, bodyEl, badgeEl) {
    const days = Array.isArray(data.days) && data.days.length === 7 ? data.days : ["M", "T", "W", "T", "F", "S", "S"];
    if (!Array.isArray(data.cells) || data.cells.length !== 3) {
      data.cells = [
        [2, 3, 1, 2, 0, 3, 2],
        [1, 2, 3, 2, 2, 1, 0],
        [3, 2, 2, 3, 3, 0, 0],
      ];
    }
    const streak = computeWorkoutStreak(data.cells);
    const activeDays = data.cells.flat().filter((v) => v > 0).length;
    badgeEl.textContent = `${streak}d streak`;
    badgeEl.hidden = false;

    const topBar = document.createElement("div");
    topBar.className = "workout-head-bar";
    topBar.innerHTML = `<span>${escapeHtml(data.goal || "Movement streak")}</span><span class="workout-streak">${activeDays}/21 days</span>`;
    bodyEl.appendChild(topBar);

    const grid = document.createElement("div");
    grid.className = "workout-grid";
    days.forEach((d) => {
      const h = document.createElement("div");
      h.className = "workout-day-hdr";
      h.textContent = d;
      grid.appendChild(h);
    });

    data.cells.forEach((rowArr, rIdx) => {
      rowArr.forEach((lvl, cIdx) => {
        const tile = document.createElement("button");
        tile.type = "button";
        tile.className = `workout-tile lvl-${clamp(Number(lvl || 0), 0, 3)}`;
        tile.title = "Click to cycle workout intensity";
        tile.addEventListener("click", () => {
          data.cells[rIdx][cIdx] = (Number(lvl || 0) + 1) % 4;
          state.spaces[card.id] = data;
          renderWorkoutsWidget(card, data, bodyEl, badgeEl);
          persistSpaceData(card.id);
        });
        grid.appendChild(tile);
      });
    });
    bodyEl.appendChild(grid);

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "workout-checkin-btn";
    btn.textContent = "✦ Check in today";
    btn.addEventListener("click", () => {
      const lastRow = data.cells[data.cells.length - 1];
      let targetIdx = lastRow.findIndex((v) => v === 0);
      if (targetIdx < 0) targetIdx = lastRow.length - 1;
      lastRow[targetIdx] = Math.min(3, (lastRow[targetIdx] || 0) + 1 || 3);
      state.spaces[card.id] = data;
      renderWorkoutsWidget(card, data, bodyEl, badgeEl);
      persistSpaceData(card.id);
    });
    bodyEl.appendChild(btn);
  }

  function renderCustomChecklistWidget(card, data, bodyEl, badgeEl) {
    if (!Array.isArray(data.items)) {
      data.items = [
        { id: "i1", text: card.summary || `Start ${card.title}`, tag: "LOCAL", done: false },
        { id: "i2", text: "Add items or pop out full AI app with ↗", tag: "TIP", done: false },
      ];
    }
    const openCnt = data.items.filter((x) => !x.done).length;
    badgeEl.textContent = Array.isArray(data.metrics) && data.metrics[0]
      ? `${data.metrics[0].label}: ${data.metrics[0].value}`
      : `${openCnt} open`;
    badgeEl.hidden = false;

    const list = document.createElement("div");
    list.className = "card-scroll";

    data.items.forEach((it, idx) => {
      const row = document.createElement("div");
      row.className = `custom-check-row${it.done ? " done" : ""}`;
      row.innerHTML = `
        <span class="custom-box">${it.done ? "✓" : ""}</span>
        <span class="custom-text">${escapeHtml(it.text || it.title || "Item")}</span>
        ${it.tag ? `<span class="custom-tag">${escapeHtml(it.tag)}</span>` : ""}
        <button type="button" class="recipe-del" title="Remove">×</button>
      `;
      row.addEventListener("click", (e) => {
        if (e.target.closest(".recipe-del")) return;
        it.done = !it.done;
        state.spaces[card.id] = data;
        renderCustomChecklistWidget(card, data, bodyEl, badgeEl);
        persistSpaceData(card.id);
      });
      row.querySelector(".recipe-del").addEventListener("click", (e) => {
        e.stopPropagation();
        data.items.splice(idx, 1);
        state.spaces[card.id] = data;
        renderCustomChecklistWidget(card, data, bodyEl, badgeEl);
        persistSpaceData(card.id);
      });
      list.appendChild(row);
    });
    bodyEl.appendChild(list);

    const form = document.createElement("form");
    form.className = "inline-add-form";
    form.innerHTML = `
      <input class="inline-input" type="text" placeholder="Add to ${escapeHtml(card.title)}…" maxlength="100" />
      <button type="submit" class="inline-add-btn">+ Add</button>
    `;
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const inp = form.querySelector("input");
      const val = inp.value.trim();
      if (!val) return;
      data.items.unshift({ id: `it_${Date.now()}`, text: val, tag: "NEW", done: false });
      inp.value = "";
      state.spaces[card.id] = data;
      renderCustomChecklistWidget(card, data, bodyEl, badgeEl);
      persistSpaceData(card.id);
    });
    bodyEl.appendChild(form);
  }

  // --- Card Dragging ---
  function attachCardDrag(card, cardEl, handleEl) {
    let dragging = false;
    let startX = 0;
    let startY = 0;
    let origLeft = 0;
    let origTop = 0;

    handleEl.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || e.target.closest("button")) return;
      dragging = true;
      startX = e.clientX;
      startY = e.clientY;
      origLeft = parseFloat(cardEl.style.left || "0");
      origTop = parseFloat(cardEl.style.top || "0");
      cardEl.classList.add("dragging");
      handleEl.setPointerCapture(e.pointerId);
    });

    handleEl.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const stageRect = dom.cardsStage.getBoundingClientRect();
      const cw = cardEl.offsetWidth;
      const ch = cardEl.offsetHeight;
      const nl = clamp(origLeft + (e.clientX - startX), 4, Math.max(4, stageRect.width - cw - 4));
      const nt = clamp(origTop + (e.clientY - startY), 4, Math.max(4, stageRect.height - ch - 4));
      cardEl.style.left = `${Math.round(nl)}px`;
      cardEl.style.top = `${Math.round(nt)}px`;
      updateSingleCardViewportRect(card.id, cardEl);
    });

    const endDrag = (e) => {
      if (!dragging) return;
      dragging = false;
      cardEl.classList.remove("dragging");
      try {
        handleEl.releasePointerCapture(e.pointerId);
      } catch (_) {}
      const stageRect = dom.cardsStage.getBoundingClientRect();
      const left = parseFloat(cardEl.style.left || "0");
      const top = parseFloat(cardEl.style.top || "0");
      if (stageRect.width > 0 && stageRect.height > 0) {
        persistCardPosition(card.id, left / stageRect.width, top / stageRect.height);
      }
      updateSingleCardViewportRect(card.id, cardEl);
    };

    handleEl.addEventListener("pointerup", endDrag);
    handleEl.addEventListener("pointercancel", endDrag);
  }

  // --- Full Scene DOM Render ---
  function renderScene(newlyAddedIds = []) {
    const sc = effectiveScene();
    dom.body.dataset.scene = sc;
    updateHeadline();

    const showCards = sc === "cards";
    const showMesh = sc === "mesh";

    dom.leftRail.hidden = !showCards;
    dom.cardsStage.hidden = !showCards;
    dom.meshStage.hidden = !showMesh;
    dom.rightRail.hidden = !(showCards || showMesh);

    anim.stemTarget = state.cards.length > 0 ? clamp(state.cards.length / 6, 0.28, 1.0) : 0;

    renderLeftRail();
    renderCardsStage(newlyAddedIds);
    renderDevicesRail();
    if (showMesh) {
      renderMeshStage();
    }
  }

  function renderLeftRail() {
    dom.leafList.innerHTML = "";
    const ordered = [...state.cards].reverse();
    ordered.forEach((card) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `leaf-item${state.focusedCardId === card.id ? " active" : ""}`;
      btn.innerHTML = `
        <span class="leaf-dot" style="background:${escapeHtml(card.accent || PALETTE.gold)}"></span>
        <span class="leaf-name">${escapeHtml(card.title)}</span>
      `;
      btn.title = `Focus ${card.title} (double-click to open full app window)`;
      btn.addEventListener("click", () => {
        state.focusedCardId = card.id;
        renderLeftRail();
        const el = dom.cardsStage.querySelector(`.hearth-card[data-card-id="${CSS.escape(card.id)}"]`);
        if (el) {
          dom.cardsStage.querySelectorAll(".hearth-card.focused").forEach((x) => x.classList.remove("focused"));
          el.classList.add("focused");
          const r = el.getBoundingClientRect();
          spawnShockwave(r.left + r.width / 2, r.top + r.height / 2, 95, card.accent || PALETTE.gold);
        }
      });
      btn.addEventListener("dblclick", () => {
        invokeNativeAction("a2ui.spawn", { prompt: card.prompt || card.title });
      });
      dom.leafList.appendChild(btn);
    });
  }

  function renderCardsStage(newlyAddedIds = []) {
    const newSet = new Set(newlyAddedIds);
    dom.cardsStage.innerHTML = "";

    state.cards.forEach((card) => {
      const cardEl = document.createElement("article");
      cardEl.className = "hearth-card";
      cardEl.dataset.cardId = card.id;
      if (newSet.has(card.id)) {
        cardEl.classList.add("constructing");
      }

      const head = document.createElement("div");
      head.className = "card-head";
      head.innerHTML = `
        <span class="card-accent-pip" style="background:${escapeHtml(card.accent || PALETTE.amber)}"></span>
        <span class="card-title">${escapeHtml(card.title)}</span>
        <span class="card-metric-badge" hidden></span>
        <div class="card-actions">
          <button type="button" class="card-act-btn" data-act="popout" title="Open full dynamic app window">↗</button>
          <button type="button" class="card-act-btn" data-act="prune" title="Remove ${escapeHtml(card.title)}">×</button>
        </div>
      `;

      const badgeEl = head.querySelector(".card-metric-badge");
      head.querySelector('[data-act="popout"]').addEventListener("click", (e) => {
        e.stopPropagation();
        invokeNativeAction("a2ui.spawn", { prompt: card.prompt || card.title });
      });
      head.querySelector('[data-act="prune"]').addEventListener("click", (e) => {
        e.stopPropagation();
        pruneCard(card.id, cardEl);
      });

      const bodyEl = document.createElement("div");
      bodyEl.className = "card-body";

      cardEl.appendChild(head);
      cardEl.appendChild(bodyEl);
      dom.cardsStage.appendChild(cardEl);

      renderCardBody(card, bodyEl, badgeEl);
      attachCardDrag(card, cardEl, head);
    });

    layoutCardsInStage();

    // Launch swarm particle construction for any newly added cards
    newlyAddedIds.forEach((cid, i) => {
      triggerSwarmBuildForCard(cid, i * 160);
    });
  }

  function deviceIconSvg(kind) {
    switch (String(kind || "pc").toLowerCase()) {
      case "phone":
        return '<svg viewBox="0 0 24 24"><rect x="7" y="2.5" width="10" height="19" rx="2.5"/><line x1="11" y1="18" x2="13" y2="18"/></svg>';
      case "tablet":
        return '<svg viewBox="0 0 24 24"><rect x="4" y="3" width="16" height="18" rx="2.5"/><line x1="11" y1="17.5" x2="13" y2="17.5"/></svg>';
      case "laptop":
        return '<svg viewBox="0 0 24 24"><rect x="4" y="4.5" width="16" height="11" rx="2"/><path d="M2 18.5h20"/></svg>';
      case "dgx":
        return '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="6" rx="1.5"/><rect x="3" y="14" width="18" height="6" rx="1.5"/><circle cx="7" cy="7" r="0.8"/><circle cx="7" cy="17" r="0.8"/></svg>';
      default:
        return '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></svg>';
    }
  }

  function renderDevicesRail() {
    dom.devicesList.innerHTML = "";
    const tel = state.telemetry || {};
    const devices = Array.isArray(tel.devices) && tel.devices.length
      ? tel.devices
      : [{ id: "self", name: "This PC", kind: "pc", online: true, self: true, ip: "127.0.0.1" }];

    devices.slice(0, 6).forEach((dev) => {
      const online = Boolean(dev.online);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "device-card";
      const subTxt = online
        ? (dev.latency_ms ? `connected · ${Math.round(dev.latency_ms)}ms` : "connected")
        : "standby";
      btn.title = `${dev.name}${dev.ip ? " (" + dev.ip + ")" : ""}${dev.os ? " · " + dev.os : ""}`;
      btn.innerHTML = `
        <div class="device-ico">${deviceIconSvg(dev.kind)}</div>
        <div class="device-meta">
          <div class="device-name">${escapeHtml(dev.name || "Device")}</div>
          <div class="device-state ${online ? "online" : "offline"}">
            <span class="device-dot"></span>
            <span>${escapeHtml(subTxt)}</span>
          </div>
        </div>
      `;
      btn.addEventListener("click", () => {
        if (effectiveScene() !== "mesh") {
          setScene("mesh");
        } else {
          invokeNativeAction("control-center", {});
        }
      });
      dom.devicesList.appendChild(btn);
    });
  }

  function renderMeshStage() {
    const tel = state.telemetry || {};
    const mesh = tel.mesh || {};
    const connected = Boolean(mesh.connected);
    const onlinePeers = Number(mesh.online_peers ?? tel.online_peers ?? 0);
    const totalPeers = Number(mesh.total_peers ?? 0);
    const nSpaces = state.cards.length;

    dom.meshSeedSummary.textContent = nSpaces > 0
      ? `Your seed · ${nSpaces} space${nSpaces === 1 ? "" : "s"} · On this PC`
      : "Your seed · On this PC — no account";

    if (connected) {
      dom.meshStatusText.textContent = `AitherMesh connected · ${onlinePeers}/${Math.max(onlinePeers, totalPeers)} peers`;
    } else {
      const bState = mesh.backend_state ? ` (${mesh.backend_state})` : "";
      dom.meshStatusText.textContent = `100% local · Tailnet standby${bState}`;
    }
    if (mesh.health_note) {
      dom.meshStatusText.title = String(mesh.health_note);
    }
    const activeAgents = Number(tel.active_agents || 0);
    const decisionsOpen = Number(tel.decisions_open || 0);
    if (activeAgents > 0 || decisionsOpen > 0) {
      const bits = [];
      if (activeAgents > 0) bits.push(`${activeAgents} active agent${activeAgents === 1 ? "" : "s"}`);
      if (decisionsOpen > 0) bits.push(`${decisionsOpen} decision${decisionsOpen === 1 ? "" : "s"}`);
      dom.meshSeedSummary.textContent += ` · ${bits.join(" · ")}`;
    }

    // 4 Aither Family Model Tiers
    const models = Array.isArray(tel.models) && tel.models.length
      ? tel.models
      : [
          { id: "aitherbits", name: "AitherBits", params: "4B", tier: "phone · laptop", ready: false, status: "Local / Mesh" },
          { id: "aitherzeal", name: "AitherZeal", params: "35B", tier: "your own GPU", ready: false, status: "Local / Mesh" },
          { id: "aithergale", name: "AitherGale", params: "422B", tier: "on the mesh", ready: false, status: "On AitherMesh" },
          { id: "aitherapex", name: "AitherApex", params: "552B", tier: "on the mesh", ready: false, status: "On AitherMesh" },
        ];

    dom.modelFamilyGrid.innerHTML = "";
    models.forEach((m, idx) => {
      const ready = Boolean(m.ready || m.available);
      const card = document.createElement("div");
      card.className = `model-tier-card${ready ? " ready" : ""}`;
      card.dataset.modelId = m.id || `m_${idx}`;
      const litBars = ready ? Math.min(4, idx + 2) : 1;
      const barHeights = [6, 9, 12, 15];
      const barsHtml = barHeights
        .map((bh, bi) => `<span class="model-bar${bi < litBars ? " lit" : ""}" style="height:${bh}px"></span>`)
        .join("");

      const statusLabel = m.active_model
        ? `Live: ${m.active_model}`
        : (m.status || (ready ? "Ready" : "Standby"));

      card.innerHTML = `
        <div class="model-tier-head">
          <span class="model-tier-name">${escapeHtml(m.name || "Aither")}</span>
          <span class="model-bars">${barsHtml}</span>
        </div>
        <div class="model-tier-size">${escapeHtml(m.params || "")}</div>
        <div class="model-tier-place">${escapeHtml(m.tier || "")}</div>
        <div class="model-tier-status">${escapeHtml(statusLabel)}</div>
      `;
      dom.modelFamilyGrid.appendChild(card);
    });

    // Mesh Role Badges (compute, storage, models + peers)
    const nodes = Array.isArray(mesh.nodes) && mesh.nodes.length
      ? mesh.nodes
      : [
          { id: "compute", label: "compute", role: "compute", online: true },
          { id: "storage", label: "storage", role: "storage", online: true },
          { id: "models", label: "models", role: "models", online: true },
        ];
    dom.meshNodeBadges.innerHTML = "";
    nodes.slice(0, 6).forEach((nd) => {
      const pill = document.createElement("div");
      pill.className = `mesh-role-pill${nd.online ? " online" : ""}`;
      pill.innerHTML = `<span class="mesh-role-dot"></span><span>${escapeHtml(nd.label || nd.role || "node")}</span>`;
      if (nd.ip) pill.title = `${nd.label} (${nd.ip})`;
      dom.meshNodeBadges.appendChild(pill);
    });

    // Live Local Services Pills
    const svcs = tel.services || {};
    const serviceSpecs = [
      ["router", "fusion", "Router :8150"],
      ["awzeal", "awzeal", "awzeal :10000"],
      ["a2ui", "a2ui", "A2UI :9454"],
      ["awsh", "awsh", "awsh :10001"],
      ["awdesk", "awdesk", "awdesk :47931"],
      ["gateway", "gateway", "Gateway :8182"],
      ["awdive", "awdive", "awdive :9452"],
    ];
    dom.servicePills.innerHTML = "";
    serviceSpecs.forEach(([k1, k2, label]) => {
      const raw = svcs[k1] !== undefined ? svcs[k1] : svcs[k2];
      const isObj = typeof raw === "object" && raw !== null;
      const up = isObj ? Boolean(raw.online ?? raw.up) : Boolean(raw);
      const pill = document.createElement("span");
      pill.className = `svc-pill${up ? " up" : ""}`;
      pill.textContent = `${up ? "●" : "○"} ${label}`;
      if (isObj) {
        const det = [raw.detail, raw.latency_ms ? `${Math.round(raw.latency_ms)}ms` : ""].filter(Boolean).join(" · ");
        if (det) pill.title = det;
      }
      dom.servicePills.appendChild(pill);
    });
  }

  // --- Actions & State Transitions ---
  async function growFromPrompt(promptText) {
    const clean = String(promptText || "").trim();
    if (!clean || state.busyGrowing) return;
    state.busyGrowing = true;
    dom.promptSend.classList.add("busy");

    const wasEmpty = state.cards.length === 0;
    if (wasEmpty) {
      triggerFireflyPlanting();
    }
    setTemporaryHeadline("Agents build what you ask for.", 2800);

    try {
      const res = await api("/api/grow", {
        method: "POST",
        body: JSON.stringify({ prompt: clean }),
      });
      if (res && res.ok && res.state) {
        state.cards = res.state.cards || [];
        state.scene = res.state.scene || "cards";
        if (res.card && res.space) {
          state.spaces[res.card.id] = res.space;
        }
        renderScene(res.card ? [res.card.id] : []);
        dom.privacyCaption.textContent = `✿ Grew ${res.card?.title || "space"} · 100% local`;
        setTimeout(() => {
          dom.privacyCaption.textContent = "100% local · No account · Yours";
        }, 3800);
      }
    } finally {
      state.busyGrowing = false;
      dom.promptSend.classList.remove("busy");
    }
  }

  async function pruneCard(cardId, cardEl) {
    if (cardEl) {
      const r = cardEl.getBoundingClientRect();
      spawnShockwave(r.left + r.width / 2, r.top + r.height / 2, 72, PALETTE.terracotta);
      cardEl.style.opacity = "0";
      cardEl.style.transform = "scale(0.92)";
    }
    const res = await api(`/api/spaces/${encodeURIComponent(cardId)}`, { method: "DELETE" });
    if (res && res.ok && res.state) {
      delete state.spaces[cardId];
      state.cards = res.state.cards || [];
      state.scene = res.state.scene || (state.cards.length ? "cards" : "seed");
      renderScene([]);
    }
  }

  async function setScene(nextScene) {
    const sc = nextScene === "cards" && state.cards.length === 0 ? "seed" : nextScene;
    state.scene = sc;
    renderScene([]);
    await api("/api/scene", {
      method: "POST",
      body: JSON.stringify({ scene: sc }),
    }).catch(() => {});
  }

  async function plantStarters() {
    const wasEmpty = state.cards.length === 0;
    if (wasEmpty) triggerFireflyPlanting();
    setTemporaryHeadline("Agents build what you ask for.", 3200);
    const res = await api("/api/plant-starters", { method: "POST", body: "{}" });
    if (res && res.ok && res.state) {
      const prevIds = new Set(state.cards.map((c) => c.id));
      state.cards = res.state.cards || [];
      state.scene = "cards";
      state.spaces = res.spaces || state.spaces;
      const added = state.cards.map((c) => c.id).filter((id) => !prevIds.has(id));
      renderScene(added.length ? added : state.cards.map((c) => c.id));
    }
  }

  async function resetToEmptySeed() {
    const soil = seedSoilPos();
    spawnShockwave(soil.x, soil.y, 130, PALETTE.amber);
    const res = await api("/api/reset", { method: "POST", body: "{}" });
    if (res && res.ok && res.state) {
      state.cards = [];
      state.scene = "seed";
      state.focusedCardId = null;
      anim.firefly.mode = "drift";
      anim.constructions = [];
      renderScene([]);
    }
  }

  async function tidyLayout() {
    for (const card of state.cards) {
      if (card.pos) {
        delete card.pos;
        api(`/api/spaces/${encodeURIComponent(card.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ pos: null }),
        }).catch(() => {});
      }
    }
    layoutCardsInStage();
  }

  async function hydrateFromServer(animateNew = false) {
    const res = await api("/api/state");
    if (!res || !res.ok) return;
    const prevIds = new Set(state.cards.map((c) => c.id));
    state.cards = Array.isArray(res.cards) ? res.cards : [];
    state.scene = res.scene || (state.cards.length ? "cards" : "seed");
    state.spaces = res.spaces || {};
    if (res.telemetry) {
      state.telemetry = res.telemetry;
    }
    if (res.active_theme) {
      state.activeTheme = res.active_theme;
      updateThemeButtons();
    }
    const newlyAdded = animateNew
      ? state.cards.map((c) => c.id).filter((id) => !prevIds.has(id))
      : [];
    renderScene(newlyAdded);
    updateLocalBadge();
  }

  async function refreshTelemetry() {
    const res = await api("/api/telemetry");
    if (!res || !res.ok) return;
    state.telemetry = res.telemetry || res;
    renderDevicesRail();
    if (effectiveScene() === "mesh") {
      renderMeshStage();
    }
    updateLocalBadge();
  }

  function updateLocalBadge() {
    const tel = state.telemetry || {};
    const mesh = tel.mesh || {};
    const peers = Number(mesh.online_peers ?? 0);
    if (mesh.connected && peers > 0) {
      dom.localBadgeText.textContent = `On this PC · ${peers} mesh`;
    } else {
      dom.localBadgeText.textContent = "On this PC";
    }
  }

  function updateThemeButtons() {
    document.querySelectorAll(".pop-theme-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.shell === state.activeTheme);
    });
  }

  // --- Canvas Drawing Routines ---
  function drawSeedCore(cx, cy, t) {
    // Concentric hairline rings
    const rings = [
      [368, 0.045],
      [236, 0.075],
      [126, 0.125],
    ];
    for (const [rr, alpha] of rings) {
      ctx.beginPath();
      ctx.arc(cx, cy, rr + Math.sin(t * 0.6 + rr * 0.01) * 1.6, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(244, 162, 97, ${alpha})`;
      ctx.lineWidth = 1;
      ctx.stroke();
    }

    // Wide multi-pass warm specular bloom
    const pulse = 0.06 * Math.sin(t * 1.4);
    const outer = ctx.createRadialGradient(cx, cy, 4, cx, cy, 195);
    outer.addColorStop(0.0, `rgba(255, 224, 152, ${(0.38 + pulse).toFixed(3)})`);
    outer.addColorStop(0.28, "rgba(244, 162, 97, 0.19)");
    outer.addColorStop(0.64, "rgba(224, 122, 95, 0.06)");
    outer.addColorStop(1.0, "rgba(4, 3, 3, 0)");
    ctx.fillStyle = outer;
    ctx.beginPath();
    ctx.arc(cx, cy, 195, 0, Math.PI * 2);
    ctx.fill();

    // Tilted orbital ellipse + pearl
    const orbAng = t * 0.85;
    const rx = 72;
    const ry = 28;
    const tilt = -0.34;
    const pearlLocalX = Math.cos(orbAng) * rx;
    const pearlLocalY = Math.sin(orbAng) * ry;
    const pearlFront = Math.sin(orbAng) >= 0;

    const drawPearl = () => {
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(tilt);
      const pg = ctx.createRadialGradient(pearlLocalX, pearlLocalY, 0.5, pearlLocalX, pearlLocalY, 15);
      pg.addColorStop(0, "rgba(255, 250, 232, 0.98)");
      pg.addColorStop(0.38, "rgba(255, 207, 92, 0.72)");
      pg.addColorStop(1, "rgba(244, 162, 97, 0)");
      ctx.fillStyle = pg;
      ctx.beginPath();
      ctx.arc(pearlLocalX, pearlLocalY, 15, 0, Math.PI * 2);
      ctx.fill();

      ctx.fillStyle = "#fff8e2";
      ctx.beginPath();
      ctx.arc(pearlLocalX, pearlLocalY, 4.4, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    };

    if (!pearlFront) drawPearl();

    // Orbital ring
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(tilt);
    ctx.beginPath();
    ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2);
    ctx.strokeStyle = "rgba(255, 214, 140, 0.66)";
    ctx.lineWidth = 1.65;
    ctx.stroke();
    ctx.restore();

    // Hot specular Seed Core
    const core = ctx.createRadialGradient(cx - 3, cy - 3, 1, cx, cy, 27);
    core.addColorStop(0.0, "#fffef8");
    core.addColorStop(0.36, "rgba(255, 214, 118, 0.98)");
    core.addColorStop(0.75, "rgba(244, 162, 97, 0.76)");
    core.addColorStop(1.0, "rgba(224, 122, 95, 0)");
    ctx.fillStyle = core;
    ctx.beginPath();
    ctx.arc(cx, cy, 27, 0, Math.PI * 2);
    ctx.fill();

    if (pearlFront) drawPearl();
  }

  function updateAndDrawFirefly(t, dt, showInSeed) {
    const ff = anim.firefly;
    const cx = anim.w * 0.5;
    const cy = anim.h * 0.48;
    const soil = seedSoilPos();

    if (ff.mode === "planting") {
      ff.prog = Math.min(1, ff.prog + dt * 1.25);
      const p = easeInOutQuad(ff.prog);
      const ctrlX = lerp(ff.startX, soil.x, 0.45);
      const ctrlY = Math.min(ff.startY, soil.y) - 90;
      const inv = 1 - p;
      ff.x = inv * inv * ff.startX + 2 * inv * p * ctrlX + p * p * soil.x;
      ff.y = inv * inv * ff.startY + 2 * inv * p * ctrlY + p * p * (soil.y - 26);
      if (ff.prog >= 1) {
        spawnShockwave(soil.x, soil.y, 138, PALETTE.gold);
        spawnShockwave(soil.x, soil.y, 82, PALETTE.amber);
        ff.mode = "departing";
        ff.startX = ff.x;
        ff.startY = ff.y;
        ff.prog = 0;
      }
    } else if (ff.mode === "departing") {
      ff.prog = Math.min(1, ff.prog + dt * 0.9);
      const p = easeOutCubic(ff.prog);
      ff.x = lerp(ff.startX, anim.w * 0.28, p);
      ff.y = lerp(ff.startY, -40, p);
      if (ff.prog >= 1) {
        ff.mode = "idle";
      }
    } else if (showInSeed) {
      ff.mode = "drift";
      ff.x = cx + Math.cos(t * 0.52) * 195 + Math.sin(t * 1.08) * 26;
      ff.y = cy + Math.sin(t * 0.68) * 90 - 24;
    } else {
      return;
    }

    ff.trail.push({ x: ff.x, y: ff.y });
    if (ff.trail.length > 22) ff.trail.shift();

    // Dotted luminous trail
    for (let i = 0; i < ff.trail.length; i += 2) {
      const pt = ff.trail[i];
      const frac = i / ff.trail.length;
      ctx.fillStyle = `rgba(255, 218, 132, ${(frac * 0.46).toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(pt.x, pt.y, 1.35, 0, Math.PI * 2);
      ctx.fill();
    }

    // Firefly aura & fluttering wings
    const glow = ctx.createRadialGradient(ff.x, ff.y, 1, ff.x, ff.y, 26);
    glow.addColorStop(0, "rgba(255, 250, 224, 0.96)");
    glow.addColorStop(0.4, "rgba(255, 207, 92, 0.44)");
    glow.addColorStop(1, "rgba(244, 162, 97, 0)");
    ctx.fillStyle = glow;
    ctx.beginPath();
    ctx.arc(ff.x, ff.y, 26, 0, Math.PI * 2);
    ctx.fill();

    const flutter = Math.sin(t * 28) * 0.25;
    ctx.save();
    ctx.translate(ff.x, ff.y);
    ctx.fillStyle = "rgba(255, 245, 220, 0.85)";
    ctx.save();
    ctx.rotate(-0.45 + flutter);
    ctx.beginPath();
    ctx.ellipse(-6, -2, 7.5, 3.2, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
    ctx.save();
    ctx.rotate(0.45 - flutter);
    ctx.beginPath();
    ctx.ellipse(6, -2, 7.5, 3.2, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
    ctx.fillStyle = "#fff9df";
    ctx.beginPath();
    ctx.arc(0, 1.5, 3.4, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  function drawOrganicStem(t, nCards, isMesh) {
    const soil = seedSoilPos();
    const seedX = soil.x;
    const seedY = soil.y;
    const count = Math.max(1, Math.min(9, nCards || 1));
    const maxH = Math.min(anim.h * 0.56, 108 + count * 58);
    const curH = maxH * clamp(anim.stemGrow, 0.08, 1);
    const topY = Math.max(106, seedY - curH);
    const sway = Math.sin(t * 0.65) * 4.5;

    // Seed soil ambient aura
    const aura = ctx.createRadialGradient(seedX, seedY, 2, seedX, seedY, 96);
    aura.addColorStop(0, `rgba(255, 214, 118, ${(0.44 + 0.07 * Math.sin(t * 1.6)).toFixed(3)})`);
    aura.addColorStop(0.42, "rgba(244, 162, 97, 0.16)");
    aura.addColorStop(1, "rgba(4, 3, 3, 0)");
    ctx.fillStyle = aura;
    ctx.beginPath();
    ctx.arc(seedX, seedY, 96, 0, Math.PI * 2);
    ctx.fill();

    // Subtle root tendrils under the seed when in cards view
    if (!isMesh) {
      ctx.save();
      ctx.strokeStyle = "rgba(244, 162, 97, 0.24)";
      ctx.lineWidth = 1.3;
      const rootEnds = [
        [seedX - 24, seedY + 26],
        [seedX + 46, seedY + 32],
        [seedX + 110, seedY + 40],
      ];
      for (const [rx, ry] of rootEnds) {
        ctx.beginPath();
        ctx.moveTo(seedX, seedY + 4);
        ctx.quadraticCurveTo(seedX + (rx - seedX) * 0.4, seedY + 24, rx, ry);
        ctx.stroke();
      }
      ctx.restore();
    }

    // Multi-pass luminous stem
    const passes = [
      [7.0, "rgba(244, 162, 97, 0.16)"],
      [2.6, "rgba(244, 174, 104, 0.92)"],
      [1.1, "rgba(255, 244, 210, 0.92)"],
    ];
    for (const [lw, col] of passes) {
      ctx.beginPath();
      ctx.moveTo(seedX, seedY);
      ctx.bezierCurveTo(
        seedX - 9 + sway,
        seedY - curH * 0.34,
        seedX + 10 - sway,
        seedY - curH * 0.70,
        seedX + sway * 0.3,
        topY
      );
      ctx.strokeStyle = col;
      ctx.lineWidth = lw;
      ctx.lineCap = "round";
      ctx.stroke();
    }

    // Animated warm amber/gold/terracotta leaf buds along the stem
    const leafCount = nCards > 0 ? Math.min(9, nCards) : 2;
    const leafColors = [PALETTE.amber, PALETTE.gold, PALETTE.terracotta, "#f6bd78"];
    for (let i = 0; i < leafCount; i++) {
      const frac = (i + 1) / (leafCount + 1);
      if (frac > anim.stemGrow + 0.05) continue;
      const ly = seedY - curH * frac;
      const lx = seedX + Math.sin(frac * Math.PI * 1.4) * 5 + sway * frac * 0.35;
      const side = i % 2 === 0 ? 1 : -1;
      const leafScale = easeOutCubic((anim.stemGrow - frac * 0.5) * 2.2);

      ctx.save();
      ctx.translate(lx, ly);
      ctx.rotate(side * (0.52 + Math.sin(t * 0.9 + i) * 0.06));
      ctx.scale(leafScale, leafScale * 0.48);
      ctx.fillStyle = leafColors[i % leafColors.length];
      ctx.globalAlpha = 0.88;
      ctx.beginPath();
      ctx.arc(side * 14, 0, 13, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    // 5-petal golden crown bloom once >= 5 spaces are grown
    if (nCards >= 5 && anim.stemGrow > 0.78) {
      const bloomX = seedX + sway * 0.3;
      const bloomY = topY;
      for (let p = 0; p < 5; p++) {
        const ang = (p * Math.PI * 2) / 5 + t * 0.14;
        const px = bloomX + Math.cos(ang) * 10;
        const py = bloomY + Math.sin(ang) * 10;
        ctx.fillStyle = "rgba(255, 207, 92, 0.94)";
        ctx.beginPath();
        ctx.arc(px, py, 5.4, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.fillStyle = "#fffdf2";
      ctx.beginPath();
      ctx.arc(bloomX, bloomY, 4.4, 0, Math.PI * 2);
      ctx.fill();
    }

    // Radiant seed bulb at base
    ctx.fillStyle = "#ffcf5c";
    ctx.beginPath();
    ctx.arc(seedX, seedY, 8.2, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#fffdf4";
    ctx.beginPath();
    ctx.arc(seedX - 1.6, seedY - 1.6, 3.5, 0, Math.PI * 2);
    ctx.fill();
  }

  function drawCardTethers(t) {
    const soil = seedSoilPos();
    let idx = 0;
    for (const [cardId, rect] of anim.cardRects.entries()) {
      const anchorX = rect.x + 8;
      const anchorY = rect.y + rect.h * 0.5;
      const startY = soil.y - Math.min(260, 42 + idx * 38);
      const ctrl1X = soil.x + 110;
      const ctrl1Y = startY;
      const ctrl2X = anchorX - 95;
      const ctrl2Y = anchorY;

      ctx.save();
      ctx.setLineDash([3, 6]);
      ctx.strokeStyle = cardId === state.focusedCardId
        ? "rgba(255, 207, 92, 0.44)"
        : "rgba(244, 162, 97, 0.17)";
      ctx.lineWidth = cardId === state.focusedCardId ? 1.4 : 1.0;
      ctx.beginPath();
      ctx.moveTo(soil.x + 4, startY);
      ctx.bezierCurveTo(ctrl1X, ctrl1Y, ctrl2X, ctrl2Y, anchorX, anchorY);
      ctx.stroke();
      ctx.restore();

      // Travelling luminous tether mote
      const u = (t * 0.24 + idx * 0.27) % 1;
      const inv = 1 - u;
      const px =
        inv * inv * inv * (soil.x + 4) +
        3 * inv * inv * u * ctrl1X +
        3 * inv * u * u * ctrl2X +
        u * u * u * anchorX;
      const py =
        inv * inv * inv * startY +
        3 * inv * inv * u * ctrl1Y +
        3 * inv * u * u * ctrl2Y +
        u * u * u * anchorY;

      ctx.fillStyle = "rgba(255, 214, 120, 0.72)";
      ctx.beginPath();
      ctx.arc(px, py, 2.0, 0, Math.PI * 2);
      ctx.fill();

      idx++;
    }
  }

  function drawConstructions(now) {
    for (let i = anim.constructions.length - 1; i >= 0; i--) {
      const c = anim.constructions[i];
      if (now < c.startedAt) continue;
      const elapsed = now - c.startedAt;
      const p = clamp(elapsed / c.duration, 0, 1);
      const rect = anim.cardRects.get(c.cardId);
      if (!rect) {
        if (p >= 1) anim.constructions.splice(i, 1);
        continue;
      }

      const { x, y, w, h } = rect;
      const anchors = [
        [x, y],
        [x + w * 0.5, y],
        [x + w, y],
        [x + w, y + h * 0.5],
        [x + w, y + h],
        [x + w * 0.5, y + h],
        [x, y + h],
        [x, y + h * 0.5],
      ];

      // Draw wireframe trace between p=0.22..0.92
      if (p > 0.18) {
        const boxAlpha = p < 0.82 ? easeOutCubic((p - 0.18) / 0.45) : (1 - (p - 0.82) / 0.18);
        ctx.save();
        ctx.strokeStyle = `rgba(255, 207, 92, ${(boxAlpha * 0.78).toFixed(3)})`;
        ctx.lineWidth = 1.4;
        ctx.setLineDash([6, 4]);
        ctx.strokeRect(x, y, w, h);
        ctx.restore();

        // 8 Glowing corner + midpoint nodes (signature Video 1 / Video 2 motif!)
        for (const [ax, ay] of anchors) {
          const ng = ctx.createRadialGradient(ax, ay, 0.5, ax, ay, 11);
          ng.addColorStop(0, `rgba(255, 250, 232, ${(boxAlpha * 0.96).toFixed(3)})`);
          ng.addColorStop(0.45, `rgba(244, 162, 97, ${(boxAlpha * 0.55).toFixed(3)})`);
          ng.addColorStop(1, "rgba(244, 162, 97, 0)");
          ctx.fillStyle = ng;
          ctx.beginPath();
          ctx.arc(ax, ay, 11, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // Agent motes flying from seed to wireframe perimeter
      const flightP = easeOutCubic(Math.min(1, p / 0.78));
      for (let mIdx = 0; mIdx < c.motes.length; mIdx++) {
        const m = c.motes[mIdx];
        const anchor = anchors[mIdx % anchors.length];
        const mx = lerp(m.sx, anchor[0], flightP) + Math.cos(m.angle + p * 8) * (1 - flightP) * 28;
        const my = lerp(m.sy, anchor[1], flightP) + Math.sin(m.angle + p * 8) * (1 - flightP) * 22;
        const mAlpha = p < 0.85 ? 0.95 : (1 - (p - 0.85) / 0.15);

        const mg = ctx.createRadialGradient(mx, my, 0.5, mx, my, m.size * 4.5);
        mg.addColorStop(0, `rgba(255, 248, 226, ${mAlpha.toFixed(3)})`);
        mg.addColorStop(0.5, `rgba(244, 162, 97, ${(mAlpha * 0.45).toFixed(3)})`);
        mg.addColorStop(1, "rgba(244, 162, 97, 0)");
        ctx.fillStyle = mg;
        ctx.beginPath();
        ctx.arc(mx, my, m.size * 4.5, 0, Math.PI * 2);
        ctx.fill();
      }

      // Reveal card DOM cleanly at 0.76
      if (p >= 0.76 && !c.revealed) {
        c.revealed = true;
        const cardEl = dom.cardsStage.querySelector(`.hearth-card[data-card-id="${CSS.escape(c.cardId)}"]`);
        if (cardEl) {
          cardEl.classList.remove("constructing");
          cardEl.classList.add("materialized");
        }
      }

      if (p >= 1) {
        anim.constructions.splice(i, 1);
      }
    }
  }

  function drawAmbientSwarm(t, now) {
    const boosted = now < anim.swarmBoostUntil;
    const count = boosted ? anim.swarmMotes.length : 16;
    const rects = Array.from(anim.cardRects.values());
    const minX = 240;
    const maxX = Math.max(400, anim.w - 200);
    const minY = 96;
    const maxY = Math.max(260, anim.h - 108);

    for (let i = 0; i < count; i++) {
      const m = anim.swarmMotes[i];
      const speed = boosted ? 2.6 : 0.7;
      if (rects.length > 0 && boosted) {
        const target = rects[m.targetIdx % rects.length];
        const tx = target.x + target.w * 0.5 + Math.cos(t * 1.4 + m.phase) * (target.w * 0.46);
        const ty = target.y + target.h * 0.5 + Math.sin(t * 1.2 + m.phase) * (target.h * 0.44);
        m.x = lerp(m.x, tx, 0.035);
        m.y = lerp(m.y, ty, 0.035);
      } else {
        m.x += m.vx * speed + Math.cos(t * 0.5 + m.phase) * 0.25;
        m.y += m.vy * speed + Math.sin(t * 0.6 + m.phase) * 0.22;
        if (m.x < minX) m.x = maxX;
        if (m.x > maxX) m.x = minX;
        if (m.y < minY) m.y = maxY;
        if (m.y > maxY) m.y = minY;
      }

      const bright = (boosted ? 0.58 : 0.30) + 0.26 * Math.sin(t * 1.9 + m.phase);
      const glowR = m.r * (boosted ? 5.2 : 3.8);
      const g = ctx.createRadialGradient(m.x, m.y, 0.4, m.x, m.y, glowR);
      g.addColorStop(0, `rgba(255, 248, 224, ${Math.min(1, bright + 0.35).toFixed(3)})`);
      g.addColorStop(0.42, `rgba(244, 162, 97, ${(bright * 0.52).toFixed(3)})`);
      g.addColorStop(1, "rgba(224, 122, 95, 0)");
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(m.x, m.y, glowR, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  function drawMeshRootsAndConstellation(t) {
    const soil = seedSoilPos();
    const seedX = soil.x;
    const seedY = soil.y;

    const spacerRect = dom.meshConstellationSpacer.getBoundingClientRect();
    const bandTop = spacerRect.height > 40 ? spacerRect.top + 20 : anim.h * 0.58;
    const bandBot = spacerRect.height > 40 ? spacerRect.bottom - 26 : anim.h * 0.78;
    const bandLeft = Math.max(180, anim.w * 0.16);
    const bandRight = Math.min(anim.w - 230, anim.w * 0.80);

    // Constellation lattice points
    const pts = [];
    const cols = 7;
    for (let i = 0; i < cols; i++) {
      const frac = i / (cols - 1);
      const x = lerp(bandLeft, bandRight, frac);
      const y = lerp(bandTop, bandBot, i % 2 === 0 ? 0.35 : 0.72) + Math.sin(t * 0.7 + i * 1.1) * 4;
      pts.push({ x, y, major: i === 1 || i === 3 || i === 5 });
    }

    // Mesh lattice lines
    ctx.save();
    ctx.strokeStyle = "rgba(244, 162, 97, 0.18)";
    ctx.lineWidth = 1;
    for (let i = 0; i < pts.length; i++) {
      for (let j = i + 1; j < pts.length; j++) {
        if (j - i <= 2) {
          ctx.beginPath();
          ctx.moveTo(pts[i].x, pts[i].y);
          ctx.lineTo(pts[j].x, pts[j].y);
          ctx.stroke();
        }
      }
    }
    ctx.restore();

    // Luminous organic root veins flowing from seed bulb into model cards + mesh anchors
    const modelEls = dom.modelFamilyGrid.querySelectorAll(".model-tier-card");
    const rootTargets = [];
    modelEls.forEach((el) => {
      const r = el.getBoundingClientRect();
      if (r.width > 0) rootTargets.push({ x: r.left + r.width * 0.5, y: r.bottom - 2, kind: "model" });
    });
    pts.filter((p) => p.major).forEach((p) => rootTargets.push({ x: p.x, y: p.y, kind: "mesh" }));

    rootTargets.forEach((tgt, idx) => {
      const c1x = seedX + 60;
      const c1y = seedY + (tgt.kind === "mesh" ? 54 : -18);
      const c2x = tgt.x - 70;
      const c2y = tgt.y + (tgt.kind === "mesh" ? -28 : 34);

      ctx.beginPath();
      ctx.moveTo(seedX, seedY + 2);
      ctx.bezierCurveTo(c1x, c1y, c2x, c2y, tgt.x, tgt.y);
      ctx.strokeStyle = tgt.kind === "mesh"
        ? "rgba(255, 207, 92, 0.44)"
        : "rgba(244, 162, 97, 0.28)";
      ctx.lineWidth = tgt.kind === "mesh" ? 1.8 : 1.3;
      ctx.stroke();

      // Animated pulse travelling along root vein
      const u = (t * 0.34 + idx * 0.19) % 1;
      const inv = 1 - u;
      const px = inv * inv * inv * seedX + 3 * inv * inv * u * c1x + 3 * inv * u * u * c2x + u * u * u * tgt.x;
      const py = inv * inv * inv * (seedY + 2) + 3 * inv * inv * u * c1y + 3 * inv * u * u * c2y + u * u * u * tgt.y;

      const pg = ctx.createRadialGradient(px, py, 0.4, px, py, 8);
      pg.addColorStop(0, "rgba(255, 250, 224, 0.96)");
      pg.addColorStop(0.5, "rgba(255, 207, 92, 0.55)");
      pg.addColorStop(1, "rgba(244, 162, 97, 0)");
      ctx.fillStyle = pg;
      ctx.beginPath();
      ctx.arc(px, py, 8, 0, Math.PI * 2);
      ctx.fill();
    });

    // Draw mesh constellation anchor nodes
    pts.forEach((p, idx) => {
      const pulse = 0.5 + 0.28 * Math.sin(t * 1.4 + idx);
      if (p.major) {
        const g = ctx.createRadialGradient(p.x, p.y, 1, p.x, p.y, 26);
        g.addColorStop(0, `rgba(255, 214, 120, ${(0.58 * pulse).toFixed(3)})`);
        g.addColorStop(1, "rgba(244, 162, 97, 0)");
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(p.x, p.y, 26, 0, Math.PI * 2);
        ctx.fill();

        ctx.strokeStyle = "rgba(255, 207, 92, 0.90)";
        ctx.fillStyle = "rgba(18, 12, 9, 0.92)";
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.roundRect(p.x - 8, p.y - 8, 16, 16, 4);
        ctx.fill();
        ctx.stroke();
      } else {
        ctx.fillStyle = `rgba(244, 162, 97, ${(0.45 + 0.25 * pulse).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(p.x, p.y, 3.2, 0, Math.PI * 2);
        ctx.fill();
      }
    });
  }

  function drawShockwaves(dt) {
    for (let i = anim.shockwaves.length - 1; i >= 0; i--) {
      const sw = anim.shockwaves[i];
      sw.r += (sw.maxR - sw.r) * Math.min(1, dt * 4.5) + dt * 28;
      sw.alpha = Math.max(0, 1 - sw.r / sw.maxR);
      if (sw.alpha <= 0.02) {
        anim.shockwaves.splice(i, 1);
        continue;
      }
      ctx.beginPath();
      ctx.arc(sw.x, sw.y, sw.r, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(255, 207, 92, ${(sw.alpha * 0.72).toFixed(3)})`;
      ctx.lineWidth = 1.6;
      ctx.stroke();
    }
  }

  // --- Main Animation Frame ---
  function tick(now) {
    const dt = Math.min(0.05, Math.max(0.001, (now - anim.lastTs) / 1000));
    anim.lastTs = now;
    anim.t += dt;

    anim.stemGrow = lerp(anim.stemGrow, anim.stemTarget, Math.min(1, dt * 3.8));

    ctx.save();
    ctx.setTransform(anim.dpr, 0, 0, anim.dpr, 0, 0);

    // 1. Deep OLED radial void + dot grid (cached)
    if (anim.dotCache) {
      ctx.drawImage(anim.dotCache, 0, 0, anim.w, anim.h);
    } else {
      ctx.fillStyle = "#040303";
      ctx.fillRect(0, 0, anim.w, anim.h);
    }

    const sc = effectiveScene();
    if (sc === "seed") {
      drawSeedCore(anim.w * 0.5, anim.h * 0.48, anim.t);
      updateAndDrawFirefly(anim.t, dt, true);
    } else if (sc === "cards") {
      drawOrganicStem(anim.t, state.cards.length, false);
      drawCardTethers(anim.t);
      drawAmbientSwarm(anim.t, now);
      drawConstructions(now);
      if (anim.firefly.mode === "planting" || anim.firefly.mode === "departing") {
        updateAndDrawFirefly(anim.t, dt, false);
      }
    } else if (sc === "mesh") {
      anim.stemGrow = Math.max(anim.stemGrow, 0.55);
      drawOrganicStem(anim.t, Math.max(3, state.cards.length), true);
      drawMeshRootsAndConstellation(anim.t);
    }

    drawShockwaves(dt);
    ctx.restore();
    requestAnimationFrame(tick);
  }

  // --- Popover & Event Wiring ---
  function togglePopover(forceOpen) {
    const open = forceOpen !== undefined ? forceOpen : dom.localPopover.hidden;
    dom.localPopover.hidden = !open;
    dom.btnLocalMenu.setAttribute("aria-expanded", String(open));
  }

  dom.btnLocalMenu.addEventListener("click", (e) => {
    e.stopPropagation();
    togglePopover();
  });

  document.addEventListener("click", (e) => {
    if (!dom.localPopover.hidden && !e.target.closest(".local-menu-anchor")) {
      togglePopover(false);
    }
  });

  dom.localPopover.addEventListener("click", (e) => {
    const item = e.target.closest("[data-cmd]");
    if (item) {
      togglePopover(false);
      const cmd = item.dataset.cmd;
      if (cmd === "plant-starters") plantStarters();
      else if (cmd === "auto-arrange") tidyLayout();
      else if (cmd === "swarm-pulse") triggerSwarmPulse();
      else if (cmd === "reset-seed") resetToEmptySeed();
      else if (cmd === "toggle-mesh") setScene(effectiveScene() === "mesh" ? (state.cards.length ? "cards" : "seed") : "mesh");
      else if (cmd === "overlay-toggle") invokeNativeAction("overlay.toggle", {});
      else if (cmd === "overlay-web") invokeNativeAction("overlay.web", {});
      return;
    }

    const shellBtn = e.target.closest("[data-shell]");
    if (shellBtn) {
      const target = shellBtn.dataset.shell;
      togglePopover(false);
      if (target && target !== "hearth") {
        invokeNativeAction("shell.switch", { target });
      }
    }
  });

  dom.btnBackSeed.addEventListener("click", () => {
    setScene(state.cards.length ? "cards" : "seed");
  });

  dom.btnMeshControl.addEventListener("click", () => {
    invokeNativeAction("control-center", {});
  });

  dom.promptForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const val = dom.promptInput.value.trim();
    if (!val) return;
    dom.promptInput.value = "";
    growFromPrompt(val);
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !dom.localPopover.hidden) {
      togglePopover(false);
    }
  });

  // Control socket bridge events from awnix-hearth-desktop
  window.addEventListener("hearth:cmd", (ev) => {
    const detail = (ev && ev.detail) || {};
    const cmd = String(detail.cmd || "").toLowerCase();
    if (cmd === "scene" && detail.arg) {
      setScene(String(detail.arg).toLowerCase());
    } else if (cmd === "grow" && detail.arg) {
      hydrateFromServer(true);
      if (state.cards.length <= 1) triggerFireflyPlanting();
      setTemporaryHeadline("Agents build what you ask for.", 2600);
    } else if (cmd === "plant-starters") {
      hydrateFromServer(true);
      triggerFireflyPlanting();
    } else if (cmd === "reset") {
      state.cards = [];
      state.scene = "seed";
      renderScene([]);
    } else if (cmd === "focus-prompt") {
      dom.promptInput.focus();
    } else if (cmd === "reload") {
      hydrateFromServer(false);
    } else if (cmd === "telemetry" && detail.telemetry) {
      state.telemetry = detail.telemetry;
      renderDevicesRail();
      if (effectiveScene() === "mesh") renderMeshStage();
      updateLocalBadge();
    }
  });

  window.addEventListener("resize", resizeCanvas);

  // Boot
  resizeCanvas();
  initSwarmMotes(48);
  hydrateFromServer(false);
  setInterval(refreshTelemetry, 5000);
  requestAnimationFrame(tick);
})();
