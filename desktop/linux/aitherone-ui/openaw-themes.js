// openAW Universal Theme Switcher + Surface-Accumulating Snow Physics Engine
// Zero dependencies, zero inline styles, strict CSP compliant.
(function () {
  "use strict";
  if (typeof window === "undefined" || typeof document === "undefined") return;

  const THEME_KEY = "openaw.theme";
  const SEASON_OPT_KEY = "openaw.theme.season2026";
  const SNOW_KEY = "openaw.snow";
  const THEMES = [
    { id: "nixmas", label: "Nixmas", icon: "🎄", tag: "snow", snow: true },
    { id: "frost", label: "Frost", icon: "❄", tag: "snow", snow: true },
    { id: "hearth", label: "Hearth", icon: "🔥", tag: "warm", snow: false },
    { id: "dark", label: "Obsidian", icon: "◆", tag: "dark", snow: false },
    { id: "light", label: "Daylight", icon: "☀", tag: "light", snow: false },
  ];
  const VALID_THEMES = new Set(THEMES.map((t) => t.id));
  const SNOW_MODES = ["heavy", "gentle", "off"];

  function isNixmasSeason() {
    const now = new Date();
    const m = now.getUTCMonth(); // 11 = December
    const d = now.getUTCDate();
    return (m === 11 && d >= 1) || (m === 0 && d <= 5);
  }

  function resolveInitialTheme() {
    try {
      const qs = new URLSearchParams(window.location.search);
      const q = (qs.get("theme") || "").trim().toLowerCase();
      if (VALID_THEMES.has(q)) {
        try {
          localStorage.setItem(THEME_KEY, q);
          if (isNixmasSeason()) localStorage.setItem(SEASON_OPT_KEY, "1");
        } catch (_) {}
        return q;
      }
    } catch (_) {}

    const p = (window.location.pathname || "/").toLowerCase();
    const inSeason = isNixmasSeason();

    try {
      const saved = (localStorage.getItem(THEME_KEY) || "").trim().toLowerCase();
      const seasonChosen = localStorage.getItem(SEASON_OPT_KEY) === "1";
      // During Nixmas 2026 season, upgrade pre-holiday "dark"/"light" saved values to "nixmas"
      // once unless the user explicitly picked a different theme during this season.
      if (inSeason && !seasonChosen) {
        if (saved === "nixmas" || saved === "frost" || saved === "hearth") return saved;
        return "nixmas";
      }
      if (VALID_THEMES.has(saved)) return saved;
    } catch (_) {}

    if (p.startsWith("/nixmas") || inSeason) return "nixmas";
    return "dark";
  }

  function resolveInitialSnowMode() {
    try {
      const saved = (localStorage.getItem(SNOW_KEY) || "").trim().toLowerCase();
      if (SNOW_MODES.includes(saved)) return saved;
    } catch (_) {}
    return "heavy";
  }

  let currentTheme = resolveInitialTheme();
  let snowMode = resolveInitialSnowMode();
  const reducedMotion = Boolean(
    window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );

  // Apply immediately so first paint uses the chosen theme.
  document.documentElement.setAttribute("data-theme", currentTheme);

  // ── Surface-Accumulating Snow Physics Engine ──────────────────────────────
  const LEDGE_SELECTOR = [
    ".topbar",
    ".mhead",
    ".nixmas-home-hero",
    ".nixmas-home-timer",
    ".nixmas-home-drop",
    ".entry-bar",
    ".dw-home-card",
    ".countdown-card",
    ".variant-card",
    ".door-card",
    ".launch-card",
    ".featured-drop",
    ".trailer-shell",
    ".btn-primary",
    ".sbox",
    ".cta",
    ".composer",
    ".card",
    ".panel",
    ".cp-card",
    ".g-card",
    ".oaw-ev-card",
    ".stat-card",
    ".tier-card",
    ".modal-panel",
  ].join(",");

  const BIN_W = 6;
  const MAX_CARD_DEPTH = 12;
  const MAX_FLOOR_DEPTH = 16;

  class SnowEngine {
    constructor() {
      this.canvas = null;
      this.ctx = null;
      this.running = false;
      this.rafId = 0;
      this.w = 0;
      this.h = 0;
      this.dpr = 1;
      this.flakes = [];
      this.puffs = [];
      this.ledges = [];
      this.store = new WeakMap();
      this.floorBins = new Float32Array(0);
      this.lastScan = 0;
      this.windPhase = 0;
      this.seeded = false;
      this.mouseX = -9999;
      this.mouseY = -9999;
      this.lastMouseX = -9999;
      this.observer = null;
      this._onResize = () => this.resize();
      this._onScroll = () => this.scanLedges(true);
      this._onMove = (e) => this.handlePointer(e);
      this._onVis = () => {
        if (!document.hidden && this.running && !this.rafId && !reducedMotion) {
          this.rafId = requestAnimationFrame((ts) => this.tick(ts));
        }
      };
    }

    ensureCanvas() {
      if (this.canvas) return;
      const c = document.createElement("canvas");
      c.className = "oaw-snow-canvas";
      c.setAttribute("aria-hidden", "true");
      document.body.appendChild(c);
      this.canvas = c;
      try {
        this.ctx = c.getContext("2d");
      } catch (_) {
        this.ctx = null;
      }
    }

    resize() {
      if (!this.canvas || !this.ctx) return;
      this.dpr = Math.min(window.devicePixelRatio || 1, 2);
      this.w = window.innerWidth;
      this.h = window.innerHeight;
      this.canvas.width = Math.max(1, Math.floor(this.w * this.dpr));
      this.canvas.height = Math.max(1, Math.floor(this.h * this.dpr));
      this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);

      const floorCount = Math.max(8, Math.ceil(this.w / BIN_W) + 1);
      if (this.floorBins.length !== floorCount) {
        const next = new Float32Array(floorCount);
        const copyLen = Math.min(floorCount, this.floorBins.length);
        for (let i = 0; i < copyLen; i++) next[i] = this.floorBins[i];
        this.floorBins = next;
      }
      this.syncFlakeCount();
      this.scanLedges(true);
    }

    syncFlakeCount() {
      const target = snowMode === "heavy"
        ? Math.min(185, Math.max(70, Math.round(this.w / 8.5)))
        : Math.min(85, Math.max(35, Math.round(this.w / 18)));
      while (this.flakes.length < target) {
        this.flakes.push(this.spawnFlake(true));
      }
      if (this.flakes.length > target) {
        this.flakes.length = target;
      }
    }

    spawnFlake(randomY) {
      const bg = Math.random() < 0.34;
      return {
        x: Math.random() * (this.w || 1200),
        y: randomY ? Math.random() * (this.h || 800) : -8 - Math.random() * 40,
        r: bg ? 0.9 + Math.random() * 1.1 : 1.5 + Math.random() * 1.9,
        vy: bg ? 0.38 + Math.random() * 0.45 : 0.72 + Math.random() * 1.05,
        vx: (Math.random() - 0.5) * 0.35,
        phase: Math.random() * Math.PI * 2,
        amp: bg ? 0.25 + Math.random() * 0.35 : 0.4 + Math.random() * 0.7,
        alpha: bg ? 0.32 + Math.random() * 0.26 : 0.65 + Math.random() * 0.32,
        collides: !bg,
        glint: !bg && Math.random() < 0.14,
      };
    }

    scanLedges(force) {
      const now = performance.now();
      if (!force && now - this.lastScan < 240) return;
      this.lastScan = now;

      const nodes = document.querySelectorAll(LEDGE_SELECTOR);
      const out = [];
      const vh = this.h || window.innerHeight;
      const vw = this.w || window.innerWidth;

      for (let i = 0; i < nodes.length && out.length < 48; i++) {
        const el = nodes[i];
        if (!el || el.offsetParent === null) continue;
        const rect = el.getBoundingClientRect();
        if (rect.width < 56 || rect.height < 20) continue;
        if (rect.top < 14 || rect.top > vh - 12) continue;
        if (rect.right <= 0 || rect.left >= vw) continue;

        let rL = 0;
        let rR = 0;
        try {
          const cs = window.getComputedStyle(el);
          const maxR = Math.min(rect.height * 0.5, rect.width * 0.25);
          rL = Math.min(maxR, Math.max(0, parseFloat(cs.borderTopLeftRadius) || 0));
          rR = Math.min(maxR, Math.max(0, parseFloat(cs.borderTopRightRadius) || 0));
        } catch (_) {}
        const insetL = Math.max(3, Math.ceil(rL * 0.88));
        const insetR = Math.max(3, Math.ceil(rR * 0.88));
        const usableWidth = rect.width - insetL - insetR;
        if (usableWidth < 24) continue;

        const binsNeeded = Math.max(5, Math.round(usableWidth / BIN_W) + 1);
        let bins = this.store.get(el);
        if (!bins || bins.length !== binsNeeded) {
          const next = new Float32Array(binsNeeded);
          if (bins) {
            const m = Math.min(bins.length, binsNeeded);
            for (let b = 0; b < m; b++) next[b] = bins[b];
            next[0] = 0;
            next[binsNeeded - 1] = 0;
          } else if (this.seeded) {
            this.seedInitialDusting(next, 1.4, 3.8, false);
          }
          bins = next;
          this.store.set(el, bins);
        }
        bins[0] = 0;
        bins[bins.length - 1] = 0;
        out.push({
          el,
          rectLeft: rect.left,
          rectRight: rect.right,
          left: rect.left + insetL,
          right: rect.right - insetR,
          top: rect.top,
          width: usableWidth,
          bins,
          maxDepth: rect.height < 46 ? 7.5 : MAX_CARD_DEPTH,
        });
      }
      this.ledges = out;

      if (!this.seeded && (out.length > 0 || this.floorBins.length > 0)) {
        this.seeded = true;
        for (const ledge of out) {
          this.seedInitialDusting(ledge.bins, 1.6, Math.min(4.4, ledge.maxDepth * 0.45), false);
        }
        this.seedInitialDusting(this.floorBins, 2.5, 6.2, true);
      }
    }

    seedInitialDusting(bins, minH, maxH, isFloor) {
      const n = bins.length;
      if (n < 3) return;
      const phase = Math.random() * Math.PI * 2;
      for (let i = 1; i < n - 1; i++) {
        const t = i / (n - 1);
        const edgeFade = isFloor ? Math.sin(t * Math.PI) : Math.pow(Math.sin(t * Math.PI), 1.45);
        const wave = 0.55 + 0.45 * Math.sin(t * 7.2 + phase);
        bins[i] = Math.max(bins[i], edgeFade * (minH + (maxH - minH) * wave));
      }
      bins[0] = 0;
      bins[n - 1] = 0;
    }

    spawnSpill(x, y, dir, amount) {
      const count = amount > 1.0 ? 2 : 1;
      for (let k = 0; k < count && this.puffs.length < 140; k++) {
        this.puffs.push({
          x: x + dir * (1 + Math.random() * 2.5),
          y: y - Math.random() * 1.5,
          vx: dir * (0.45 + Math.random() * 0.9),
          vy: 0.35 + Math.random() * 0.85,
          r: Math.min(2.3, 1.0 + amount * 0.4 + Math.random() * 0.4),
          life: 0.95,
        });
      }
    }

    relaxBins(bins, idx, maxDepth, ledge) {
      const n = bins.length;
      if (n < 3) return;
      for (let pass = 0; pass < 2; pass++) {
        const lo = Math.max(1, idx - 4);
        const hi = Math.min(n - 2, idx + 4);
        for (let i = lo; i <= hi; i++) {
          if (bins[i] > maxDepth) bins[i] = maxDepth;
          const diffL = bins[i] - bins[i - 1];
          if (diffL > 1.25) {
            const move = (diffL - 1.25) * 0.36;
            bins[i] -= move;
            bins[i - 1] = Math.min(maxDepth, bins[i - 1] + move);
          }
          const diffR = bins[i] - bins[i + 1];
          if (diffR > 1.25) {
            const move = (diffR - 1.25) * 0.36;
            bins[i] -= move;
            bins[i + 1] = Math.min(maxDepth, bins[i + 1] + move);
          }
        }
      }
      if (ledge) {
        const lipCap = maxDepth * 0.38;
        if (n > 3 && bins[1] > lipCap) {
          const excess = (bins[1] - lipCap) * 0.5;
          bins[1] -= excess;
          bins[0] += excess;
        }
        if (n > 3 && bins[n - 2] > lipCap) {
          const excess = (bins[n - 2] - lipCap) * 0.5;
          bins[n - 2] -= excess;
          bins[n - 1] += excess;
        }
        if (bins[0] > 0.08) {
          this.spawnSpill(ledge.left, ledge.top, -1, bins[0]);
        }
        if (bins[n - 1] > 0.08) {
          this.spawnSpill(ledge.right, ledge.top, 1, bins[n - 1]);
        }
        bins[0] = 0;
        bins[n - 1] = 0;
      } else {
        bins[0] = Math.min(bins[0], 1.2);
        bins[n - 1] = Math.min(bins[n - 1], 1.2);
      }
    }

    handlePointer(e) {
      if (!this.running || reducedMotion) return;
      const mx = e.clientX;
      const my = e.clientY;
      const dx = this.lastMouseX > -9000 ? mx - this.lastMouseX : 0;
      this.mouseX = mx;
      this.mouseY = my;
      this.lastMouseX = mx;

      // Brush snow off any ledge the pointer sweeps across
      for (let i = 0; i < this.ledges.length; i++) {
        const l = this.ledges[i];
        if (mx < l.left - 12 || mx > l.right + 12) continue;
        if (Math.abs(my - l.top) > 18) continue;
        const step = l.width / Math.max(1, l.bins.length - 1);
        const center = Math.round((mx - l.left) / step);
        for (let b = Math.max(1, center - 2); b <= Math.min(l.bins.length - 2, center + 2); b++) {
          if (l.bins[b] > 0.8) {
            const scooped = Math.min(l.bins[b], 2.8);
            l.bins[b] -= scooped;
            if (this.puffs.length < 110 && Math.random() < 0.7) {
              this.puffs.push({
                x: l.left + b * step + (Math.random() - 0.5) * 5,
                y: l.top - l.bins[b] - 2,
                vx: Math.max(-3.5, Math.min(3.5, dx * 0.16 + (Math.random() - 0.5) * 1.4)),
                vy: -0.9 - Math.random() * 1.8,
                r: 1.2 + Math.random() * 1.5,
                life: 1.0,
              });
            }
          }
        }
      }
    }

    shake() {
      if (!this.running) return;
      for (const l of this.ledges) {
        const step = l.width / Math.max(1, l.bins.length - 1);
        for (let b = 0; b < l.bins.length; b++) {
          const h = l.bins[b];
          if (h > 1.0 && this.puffs.length < 180 && b % 2 === 0) {
            this.puffs.push({
              x: l.left + b * step,
              y: l.top - h,
              vx: (Math.random() - 0.5) * 3.8,
              vy: -1.4 - Math.random() * 2.8,
              r: 1.4 + Math.random() * 1.8,
              life: 1.0,
            });
          }
          l.bins[b] = 0;
        }
      }
      for (let i = 0; i < this.floorBins.length; i++) {
        this.floorBins[i] *= 0.25;
      }
      if (reducedMotion) this.renderFrame();
    }

    start() {
      this.ensureCanvas();
      if (!this.ctx) return;
      if (this.running) {
        this.syncFlakeCount();
        this.scanLedges(true);
        if (reducedMotion) this.renderFrame();
        return;
      }
      this.running = true;
      this.canvas.classList.add("is-active");
      this.resize();
      window.addEventListener("resize", this._onResize, { passive: true });
      window.addEventListener("scroll", this._onScroll, { passive: true, capture: true });
      window.addEventListener("mousemove", this._onMove, { passive: true });
      document.addEventListener("visibilitychange", this._onVis);
      if (typeof MutationObserver !== "undefined") {
        this.observer = new MutationObserver(() => this.scanLedges(false));
        this.observer.observe(document.body, { childList: true, subtree: true });
      }
      if (reducedMotion) {
        this.renderFrame();
      } else {
        this.rafId = requestAnimationFrame((ts) => this.tick(ts));
      }
    }

    stop() {
      this.running = false;
      if (this.rafId) {
        cancelAnimationFrame(this.rafId);
        this.rafId = 0;
      }
      if (this.canvas) this.canvas.classList.remove("is-active");
      if (this.ctx) this.ctx.clearRect(0, 0, this.w, this.h);
      window.removeEventListener("resize", this._onResize);
      window.removeEventListener("scroll", this._onScroll, true);
      window.removeEventListener("mousemove", this._onMove);
      document.removeEventListener("visibilitychange", this._onVis);
      if (this.observer) {
        this.observer.disconnect();
        this.observer = null;
      }
    }

    drawDrift(ctx, left, width, baseY, bins, withIcicles) {
      const n = bins.length;
      if (n < 3 || width < 8) return;
      let maxH = 0;
      for (let i = 0; i < n; i++) if (bins[i] > maxH) maxH = bins[i];
      if (maxH < 0.45) return;

      const step = width / (n - 1);
      const right = left + width;

      const grad = ctx.createLinearGradient(0, baseY - maxH - 1, 0, baseY + 1);
      if (currentTheme === "frost") {
        grad.addColorStop(0, "rgba(244, 250, 255, 0.94)");
        grad.addColorStop(1, "rgba(186, 224, 250, 0.72)");
      } else {
        grad.addColorStop(0, "rgba(255, 255, 255, 0.95)");
        grad.addColorStop(1, "rgba(218, 236, 248, 0.76)");
      }

      const traceTop = () => {
        ctx.moveTo(left, baseY - bins[0]);
        for (let i = 1; i < n - 1; i++) {
          const prevX = left + (i - 1) * step;
          const prevY = baseY - bins[i - 1];
          const x = left + i * step;
          const y = baseY - bins[i];
          ctx.quadraticCurveTo(prevX, prevY, (prevX + x) * 0.5, (prevY + y) * 0.5);
        }
        ctx.quadraticCurveTo(
          left + (n - 2) * step,
          baseY - bins[n - 2],
          right,
          baseY - bins[n - 1]
        );
      };

      ctx.beginPath();
      ctx.moveTo(left, baseY + 0.5);
      ctx.lineTo(left, baseY - bins[0]);
      for (let i = 1; i < n - 1; i++) {
        const prevX = left + (i - 1) * step;
        const prevY = baseY - bins[i - 1];
        const x = left + i * step;
        const y = baseY - bins[i];
        ctx.quadraticCurveTo(prevX, prevY, (prevX + x) * 0.5, (prevY + y) * 0.5);
      }
      ctx.quadraticCurveTo(
        left + (n - 2) * step,
        baseY - bins[n - 2],
        right,
        baseY - bins[n - 1]
      );
      ctx.lineTo(right, baseY + 0.5);
      ctx.closePath();
      ctx.fillStyle = grad;
      ctx.fill();

      // Subtle crisp rim glint along top contour only (never strokes past corners)
      ctx.beginPath();
      traceTop();
      ctx.strokeStyle = "rgba(255, 255, 255, 0.55)";
      ctx.lineWidth = 0.75;
      ctx.stroke();

      // Delicate icicles hanging under deep card snowcaps (strictly interior)
      if (withIcicles && maxH > 7.2) {
        ctx.fillStyle = "rgba(210, 238, 255, 0.48)";
        for (let i = 3; i < n - 3; i += 5) {
          if (bins[i] > 7.5) {
            const ix = left + i * step;
            const len = Math.min(7, (bins[i] - 6.5) * 1.15);
            ctx.beginPath();
            ctx.moveTo(ix - 1.4, baseY + 0.5);
            ctx.lineTo(ix + 1.4, baseY + 0.5);
            ctx.lineTo(ix, baseY + 0.5 + len);
            ctx.closePath();
            ctx.fill();
          }
        }
      }
    }

    renderFrame() {
      const ctx = this.ctx;
      if (!ctx) return;
      ctx.clearRect(0, 0, this.w, this.h);

      // Draw accumulated snow on every visible card/ledge
      for (let i = 0; i < this.ledges.length; i++) {
        const l = this.ledges[i];
        this.drawDrift(ctx, l.left, l.width, l.top + 1, l.bins, true);
      }
      // Draw gentle bottom-of-viewport snowbank
      this.drawDrift(ctx, 0, this.w, this.h, this.floorBins, false);

      // Draw falling snowflakes
      for (let i = 0; i < this.flakes.length; i++) {
        const f = this.flakes[i];
        ctx.fillStyle = `rgba(242, 249, 255, ${f.alpha.toFixed(2)})`;
        ctx.beginPath();
        ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
        ctx.fill();
        if (f.glint) {
          ctx.strokeStyle = `rgba(255, 255, 255, ${(f.alpha * 0.7).toFixed(2)})`;
          ctx.lineWidth = 0.7;
          const arm = f.r * 1.9;
          ctx.beginPath();
          ctx.moveTo(f.x - arm, f.y);
          ctx.lineTo(f.x + arm, f.y);
          ctx.moveTo(f.x, f.y - arm);
          ctx.lineTo(f.x, f.y + arm);
          ctx.stroke();
        }
      }

      // Draw interactive powder puffs & edge-spill snow drops
      for (let i = 0; i < this.puffs.length; i++) {
        const p = this.puffs[i];
        ctx.fillStyle = `rgba(255, 255, 255, ${(p.life * 0.85).toFixed(2)})`;
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    tick() {
      if (!this.running) return;
      if (document.hidden) {
        this.rafId = 0;
        return;
      }

      this.scanLedges(false);
      this.windPhase += 0.008;
      const globalWind = Math.sin(this.windPhase) * 0.35;

      for (let i = 0; i < this.flakes.length; i++) {
        const f = this.flakes[i];
        f.phase += 0.022;
        f.x += f.vx + globalWind + Math.sin(f.phase) * f.amp;
        f.y += f.vy;

        if (f.x < -10) f.x = this.w + 8;
        if (f.x > this.w + 10) f.x = -8;

        let landed = false;
        if (f.collides) {
          for (let j = 0; j < this.ledges.length; j++) {
            const l = this.ledges[j];
            if (f.x < l.rectLeft || f.x > l.rectRight) continue;
            if (f.y < l.top - l.maxDepth - 2 || f.y > l.top + 8) continue;

            // Flakes hitting the rounded corner shoulder slide right off the edge
            if (f.x < l.left) {
              if (f.y >= l.top - 1) {
                f.vx = -Math.max(0.65, Math.abs(f.vx) + 0.45);
                f.vy = Math.max(f.vy, 1.1);
              }
              continue;
            }
            if (f.x > l.right) {
              if (f.y >= l.top - 1) {
                f.vx = Math.max(0.65, Math.abs(f.vx) + 0.45);
                f.vy = Math.max(f.vy, 1.1);
              }
              continue;
            }

            const step = l.width / (l.bins.length - 1);
            const bin = Math.max(0, Math.min(l.bins.length - 1, Math.round((f.x - l.left) / step)));
            const surfaceY = l.top - l.bins[bin];
            if (f.y >= surfaceY && f.y <= l.top + 6) {
              // Lip bins never hold overhangs — snow spills off the edge
              if (bin === 0 || bin === l.bins.length - 1) {
                const dir = bin === 0 ? -1 : 1;
                this.spawnSpill(dir < 0 ? l.left : l.right, l.top, dir, 0.7);
                f.vx = dir * (0.75 + Math.random() * 0.55);
                f.vy = Math.max(f.vy, 1.15);
                break;
              }
              if (l.bins[bin] < l.maxDepth && Math.random() < 0.72) {
                l.bins[bin] = Math.min(l.maxDepth, l.bins[bin] + 0.75 + f.r * 0.25);
                this.relaxBins(l.bins, bin, l.maxDepth, l);
                landed = true;
                break;
              }
            }
          }
        }

        if (!landed && f.y >= this.h - 2) {
          const fb = Math.max(0, Math.min(this.floorBins.length - 1, Math.floor((f.x / Math.max(1, this.w)) * (this.floorBins.length - 1))));
          if (f.collides && this.floorBins[fb] < MAX_FLOOR_DEPTH) {
            this.floorBins[fb] = Math.min(MAX_FLOOR_DEPTH, this.floorBins[fb] + 0.65);
            this.relaxBins(this.floorBins, fb, MAX_FLOOR_DEPTH, null);
          }
          landed = true;
        }

        if (landed || f.y > this.h + 12) {
          this.flakes[i] = this.spawnFlake(false);
        }
      }

      // Update brushed powder puffs
      for (let i = this.puffs.length - 1; i >= 0; i--) {
        const p = this.puffs[i];
        p.x += p.vx;
        p.y += p.vy;
        p.vy += 0.085;
        p.vx *= 0.985;
        p.life -= 0.022;
        if (p.life <= 0 || p.y > this.h + 10) {
          this.puffs.splice(i, 1);
        }
      }

      this.renderFrame();
      this.rafId = requestAnimationFrame((ts) => this.tick(ts));
    }
  }

  const snow = new SnowEngine();
  let dockEl = null;
  let popoverEl = null;
  let triggerEl = null;

  function themeMeta(id) {
    return THEMES.find((t) => t.id === id) || THEMES[3];
  }

  function syncSnowState() {
    const meta = themeMeta(currentTheme);
    if (meta.snow && snowMode !== "off") {
      snow.start();
    } else {
      snow.stop();
    }
  }

  function renderDock() {
    if (!dockEl || !popoverEl || !triggerEl) return;
    const meta = themeMeta(currentTheme);
    triggerEl.textContent = `${meta.icon} ${meta.label} ▾`;

    const opts = popoverEl.querySelectorAll("[data-oaw-theme]");
    opts.forEach((btn) => {
      const id = btn.getAttribute("data-oaw-theme");
      btn.setAttribute("aria-pressed", id === currentTheme ? "true" : "false");
    });

    const snowRow = popoverEl.querySelector(".oaw-snow-row");
    const snowBtn = popoverEl.querySelector("[data-oaw-snow-cycle]");
    if (snowRow) snowRow.hidden = !meta.snow;
    if (snowBtn) {
      const label = snowMode === "heavy" ? "❄ Snow: Heavy" : snowMode === "gentle" ? "❄ Snow: Gentle" : "❄ Snow: Off";
      snowBtn.textContent = label;
    }
  }

  function setTheme(next) {
    const clean = String(next || "").trim().toLowerCase();
    if (!VALID_THEMES.has(clean)) return;
    currentTheme = clean;
    document.documentElement.setAttribute("data-theme", currentTheme);
    try {
      localStorage.setItem(THEME_KEY, currentTheme);
      if (isNixmasSeason()) localStorage.setItem(SEASON_OPT_KEY, "1");
    } catch (_) {}
    syncSnowState();
    renderDock();
    window.dispatchEvent(new CustomEvent("openaw:themechange", { detail: { theme: currentTheme } }));
  }

  function setSnowMode(next) {
    const clean = String(next || "").trim().toLowerCase();
    if (!SNOW_MODES.includes(clean)) return;
    snowMode = clean;
    try { localStorage.setItem(SNOW_KEY, snowMode); } catch (_) {}
    syncSnowState();
    renderDock();
  }

  function mountUi() {
    if (document.getElementById("oaw-theme-dock")) return;

    // Holiday twinkling fairy lights strip (shown via CSS only on data-theme="nixmas")
    const garland = document.createElement("div");
    garland.className = "oaw-garland";
    garland.setAttribute("aria-hidden", "true");
    const palette = ["c-gold", "c-emerald", "c-berry", "c-frost"];
    for (let i = 0; i < 20; i++) {
      const b = document.createElement("span");
      b.className = `oaw-bulb ${palette[i % palette.length]}`;
      garland.appendChild(b);
    }
    document.body.appendChild(garland);

    // Floating theme switcher dock
    const dock = document.createElement("div");
    dock.id = "oaw-theme-dock";
    dock.className = "oaw-theme-dock";

    const pop = document.createElement("div");
    pop.className = "oaw-theme-popover";
    pop.setAttribute("role", "dialog");
    pop.setAttribute("aria-label", "Choose theme");
    pop.hidden = true;

    const head = document.createElement("div");
    head.className = "oaw-theme-head";
    const hTitle = document.createElement("span");
    hTitle.textContent = "openAW Themes";
    const hSub = document.createElement("span");
    hSub.textContent = "Saved";
    head.appendChild(hTitle);
    head.appendChild(hSub);
    pop.appendChild(head);

    for (const t of THEMES) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "oaw-theme-opt";
      btn.setAttribute("data-oaw-theme", t.id);
      btn.setAttribute("aria-pressed", t.id === currentTheme ? "true" : "false");

      const left = document.createElement("span");
      left.className = "oaw-theme-opt-left";
      const sw = document.createElement("span");
      sw.className = `oaw-swatch s-${t.id}`;
      const txt = document.createElement("span");
      txt.textContent = `${t.icon} ${t.label}`;
      left.appendChild(sw);
      left.appendChild(txt);

      const tag = document.createElement("span");
      tag.className = "oaw-theme-tag";
      tag.textContent = t.tag;

      btn.appendChild(left);
      btn.appendChild(tag);
      btn.addEventListener("click", () => setTheme(t.id));
      pop.appendChild(btn);
    }

    const snowRow = document.createElement("div");
    snowRow.className = "oaw-snow-row";
    const cycleBtn = document.createElement("button");
    cycleBtn.type = "button";
    cycleBtn.className = "oaw-snow-btn";
    cycleBtn.setAttribute("data-oaw-snow-cycle", "1");
    cycleBtn.addEventListener("click", () => {
      const idx = SNOW_MODES.indexOf(snowMode);
      setSnowMode(SNOW_MODES[(idx + 1) % SNOW_MODES.length]);
    });

    const shakeBtn = document.createElement("button");
    shakeBtn.type = "button";
    shakeBtn.className = "oaw-snow-btn";
    shakeBtn.textContent = "💨 Shake";
    shakeBtn.title = "Shake accumulated snow off cards";
    shakeBtn.addEventListener("click", () => snow.shake());

    snowRow.appendChild(cycleBtn);
    snowRow.appendChild(shakeBtn);
    pop.appendChild(snowRow);

    const trig = document.createElement("button");
    trig.type = "button";
    trig.className = "oaw-theme-trigger";
    trig.setAttribute("aria-expanded", "false");
    trig.setAttribute("aria-label", "Switch openAW theme");
    trig.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = pop.hidden;
      pop.hidden = !willOpen;
      trig.setAttribute("aria-expanded", willOpen ? "true" : "false");
    });

    document.addEventListener("click", (e) => {
      if (!pop.hidden && !dock.contains(e.target)) {
        pop.hidden = true;
        trig.setAttribute("aria-expanded", "false");
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !pop.hidden) {
        pop.hidden = true;
        trig.setAttribute("aria-expanded", "false");
      }
    });

    dock.appendChild(pop);
    dock.appendChild(trig);
    document.body.appendChild(dock);

    dockEl = dock;
    popoverEl = pop;
    triggerEl = trig;
    renderDock();
    syncSnowState();
  }

  window.OpenAWThemes = {
    THEMES,
    getTheme: () => currentTheme,
    setTheme,
    getSnowMode: () => snowMode,
    setSnowMode,
    shakeSnow: () => snow.shake(),
    rescanSnow: () => snow.scanLedges(true),
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountUi, { once: true });
  } else {
    mountUi();
  }
})();
