(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const VALID_TABS = new Set(["notebooks", "keep", "sheets", "slides", "databases", "studio", "proposals", "graph"]);
  const urlParams = new URLSearchParams(location.search || "");
  const initialProject = (urlParams.get("project") || "aitherium").toLowerCase().replace(/[^a-z0-9-]/g, "") || "aitherium";

  const STATE = {
    project: initialProject,
    activeTab: "notebooks",
    focusMode: false,
    docDirty: false,
    sheetDirty: false,
    deckDirty: false,
    docs: [],
    activeDocId: null,
    activeDocData: null,
    docMode: "edit", // "edit" | "split" | "preview"
    keepNotes: [],
    keepScope: "",
    keepView: "active", // "active" | "archived" | "trash"
    keepQuery: "",
    keepLabel: "",
    keepOutboxPending: 0,
    keepCaptureKind: "note",
    keepCaptureColor: "obsidian",
    keepCapturePinned: false,
    keepClipOpen: false,
    keepClips: [],
    keepClipSource: "",
    keepEditingId: null,
    keepEditColor: "obsidian",
    sheets: [],
    activeSheet: null,
    activeTabIdx: 0,
    selectedCell: "A1",
    rangeAnchor: "A1",
    rangeEnd: "A1",
    undoStack: [],
    redoStack: [],
    chartOpen: false,
    chartType: "bar",
    decks: [],
    activeDeck: null,
    activeSlideIdx: 0,
    presenterOpen: false,
    presSeconds: 0,
    presPaused: false,
    presTimerId: null,
    databases: [],
    activeDbId: null,
    activeDbCols: [],
    proposals: [],
    propFilter: ""
  };

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function showToast(msg, tone = "info") {
    const el = $("one-toast");
    if (!el) return;
    el.textContent = msg;
    el.className = "one-toast" + (tone && tone !== "info" ? ` tone-${tone}` : "");
    el.hidden = false;
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => { el.hidden = true; }, 4200);
  }

  function setSaveState(kind, status) {
    const map = { doc: "doc-save-state", sheet: "sheet-save-state", deck: "deck-save-state" };
    const el = $(map[kind]);
    if (kind === "doc") STATE.docDirty = status === "dirty";
    if (kind === "sheet") STATE.sheetDirty = status === "dirty";
    if (kind === "deck") STATE.deckDirty = status === "dirty";
    if (!el) return;
    if (!status || status === "hidden") {
      el.hidden = true;
      return;
    }
    el.hidden = false;
    el.className = "one-save-state" + (status === "dirty" ? " is-dirty" : status === "saving" ? " is-saving" : "");
    el.textContent = status === "dirty" ? "● Unsaved" : status === "saving" ? "Saving…" : "✓ Saved";
  }

  function setFocusMode(on) {
    STATE.focusMode = Boolean(on);
    document.querySelectorAll(".one-grid-docs, .one-grid-sheets, .one-grid-slides").forEach((g) => {
      g.classList.toggle("one-focus-mode", STATE.focusMode);
    });
    for (const id of ["btn-doc-focus", "btn-sheet-focus", "btn-slide-focus"]) {
      const b = $(id);
      if (b) {
        b.setAttribute("aria-pressed", STATE.focusMode ? "true" : "false");
        b.textContent = STATE.focusMode ? "Exit Focus" : "Focus";
        b.classList.toggle("active", STATE.focusMode);
      }
    }
  }

  function askInputModal(opts = {}) {
    if (!opts.multiline && typeof window.showInputModal === "function") {
      return window.showInputModal(opts);
    }
    return new Promise((resolve) => {
      const existing = document.getElementById("one-inline-modal");
      if (existing) existing.remove();
      const backdrop = document.createElement("div");
      backdrop.id = "one-inline-modal";
      backdrop.className = "awnix-modal-backdrop open";
      backdrop.setAttribute("role", "dialog");
      backdrop.setAttribute("aria-modal", "true");
      backdrop.style.cssText = "position:fixed;inset:0;display:flex;align-items:center;justify-content:center;background:var(--overlay-bg,rgba(7,8,11,0.72));z-index:450;padding:16px;";

      const card = document.createElement("div");
      card.style.cssText = "width:min(440px,94vw);background:var(--surface,#0c0e13);color:var(--text,#f1f5f9);border:1px solid var(--border-strong,rgba(255,255,255,0.18));border-radius:var(--r-md,12px);padding:16px;box-shadow:var(--specular,inset 0 1px 0 rgba(255,255,255,0.08)),0 18px 48px rgba(0,0,0,0.55);display:flex;flex-direction:column;gap:10px;";

      const titleEl = document.createElement("div");
      titleEl.style.cssText = "font-size:14px;font-weight:600;color:var(--text,#f1f5f9);";
      titleEl.textContent = String(opts.title || "Input");

      const msgEl = document.createElement("div");
      msgEl.style.cssText = "font-size:12.5px;color:var(--muted,#94a3b8);";
      msgEl.textContent = String(opts.message || "");
      if (!opts.message) msgEl.style.display = "none";

      const inp = opts.multiline ? document.createElement("textarea") : document.createElement("input");
      if (!opts.multiline) inp.type = "text";
      else inp.rows = 6;
      inp.value = opts.defaultValue != null ? String(opts.defaultValue) : "";
      inp.placeholder = String(opts.placeholder || "");
      inp.style.cssText = "width:100%;box-sizing:border-box;background:var(--bg,#07080b);color:var(--text,#f1f5f9);border:1px solid var(--border-strong,rgba(255,255,255,0.18));border-radius:var(--r-sm,8px);padding:8px 10px;font:inherit;font-size:12.5px;resize:vertical;";

      const actions = document.createElement("div");
      actions.style.cssText = "display:flex;justify-content:flex-end;gap:8px;margin-top:4px;";
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "one-btn-ghost";
      cancelBtn.textContent = String(opts.cancelLabel || "Cancel");
      const okBtn = document.createElement("button");
      okBtn.type = "button";
      okBtn.className = "one-btn-primary";
      okBtn.textContent = String(opts.confirmLabel || "Confirm");

      let settled = false;
      const finish = (val) => {
        if (settled) return;
        settled = true;
        backdrop.remove();
        resolve(val);
      };
      cancelBtn.onclick = () => finish(null);
      okBtn.onclick = () => finish(inp.value);
      backdrop.onclick = (ev) => { if (ev.target === backdrop) finish(null); };
      inp.onkeydown = (ev) => {
        if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); finish(null); }
        else if (ev.key === "Enter" && !opts.multiline) { ev.preventDefault(); ev.stopPropagation(); finish(inp.value); }
      };

      actions.appendChild(cancelBtn);
      actions.appendChild(okBtn);
      card.appendChild(titleEl);
      card.appendChild(msgEl);
      card.appendChild(inp);
      card.appendChild(actions);
      backdrop.appendChild(card);
      document.body.appendChild(backdrop);
      setTimeout(() => { inp.focus(); inp.select(); }, 0);
    });
  }

  async function apiJson(url, opts = {}) {
    try {
      const res = await fetch(url, opts);
      const ct = (res.headers.get("content-type") || "").toLowerCase();
      const data = ct.includes("application/json") ? await res.json() : await res.text();
      return { ok: res.ok, status: res.status, data };
    } catch (err) {
      return { ok: false, status: 0, data: { error: { message: String(err || "Network offline") } } };
    }
  }

  // ── Client-side deterministic 30-function formula engine (ZERO eval) ────────
  function colLetters(idx) {
    let n = Number(idx);
    let out = "";
    while (n >= 0) {
      out = String.fromCharCode(65 + (n % 26)) + out;
      n = Math.floor(n / 26) - 1;
    }
    return out;
  }

  function lettersToCol(s) {
    const up = String(s || "").toUpperCase();
    let n = 0;
    for (let i = 0; i < up.length; i++) n = n * 26 + (up.charCodeAt(i) - 64);
    return n - 1;
  }

  function parseRef(ref) {
    const clean = String(ref || "").toUpperCase().replace(/\$/g, "");
    const m = /^([A-Z]{1,2})([1-9][0-9]{0,2})$/.exec(clean);
    if (!m) return null;
    return { col: lettersToCol(m[1]), row: Number(m[2]) };
  }

  function expandRangeMatrix(a, b) {
    const pa = parseRef(a);
    const pb = parseRef(b);
    if (!pa || !pb) return [];
    const c1 = Math.min(pa.col, pb.col);
    const c2 = Math.max(pa.col, pb.col);
    const r1 = Math.min(pa.row, pb.row);
    const r2 = Math.max(pa.row, pb.row);
    const rows = [];
    let count = 0;
    for (let r = r1; r <= r2 && count < 1000; r++) {
      const row = [];
      for (let c = c1; c <= c2 && count < 1000; c++) {
        row.push(`${colLetters(c)}${r}`);
        count++;
      }
      rows.push(row);
    }
    return rows;
  }

  function isFormulaErr(v) {
    return typeof v === "string" && /^#[A-Z0-9/]+[!?]?$/.test(v);
  }

  function toNumStrict(v) {
    if (typeof v === "number") return Number.isFinite(v) ? v : NaN;
    if (typeof v === "boolean") return v ? 1 : 0;
    if (v === null || v === undefined) return NaN;
    const s = String(v).trim();
    if (!s || isFormulaErr(s)) return NaN;
    const isPct = s.endsWith("%");
    const cleaned = s.replace(/[$,%\s,]/g, "");
    if (!cleaned || cleaned === "." || cleaned === "-" || cleaned === "+") return NaN;
    const n = Number(cleaned);
    if (!Number.isFinite(n)) return NaN;
    return isPct ? n / 100 : n;
  }

  function toNumOrZero(v) {
    if (v === "" || v === null || v === undefined) return 0;
    return toNumStrict(v);
  }

  function toBoolVal(v) {
    if (typeof v === "boolean") return v;
    if (typeof v === "number") return v !== 0;
    const s = String(v ?? "").trim().toUpperCase();
    if (!s || s === "FALSE" || s === "0") return false;
    if (s === "TRUE") return true;
    const n = toNumStrict(s);
    return Number.isFinite(n) ? n !== 0 : true;
  }

  function roundClean(n) {
    return Number.isFinite(n) ? Math.round(n * 1e9) / 1e9 : NaN;
  }

  function wildcardToRegex(pattern) {
    const escaped = String(pattern).replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".");
    return new RegExp(`^${escaped}$`, "i");
  }

  function matchCriteria(cellVal, criteria) {
    if (criteria === null || criteria === undefined) return cellVal === "" || cellVal === null || cellVal === undefined;
    const cs = String(criteria);
    const opMatch = /^(>=|<=|<>|!=|>|<|=)(.*)$/.exec(cs);
    if (opMatch) {
      const op = opMatch[1];
      const rhsRaw = opMatch[2].trim();
      const ln = toNumStrict(cellVal);
      const rn = toNumStrict(rhsRaw);
      const bothNum = Number.isFinite(ln) && Number.isFinite(rn);
      const a = bothNum ? ln : String(cellVal ?? "").toLowerCase();
      const b = bothNum ? rn : rhsRaw.toLowerCase();
      if (op === ">=") return a >= b;
      if (op === "<=") return a <= b;
      if (op === ">") return a > b;
      if (op === "<") return a < b;
      if (op === "=") return a === b;
      return a !== b;
    }
    if (typeof criteria === "string" && /[*?]/.test(criteria)) {
      return wildcardToRegex(criteria).test(String(cellVal ?? ""));
    }
    const ln = toNumStrict(cellVal);
    const rn = toNumStrict(criteria);
    if (Number.isFinite(ln) && Number.isFinite(rn) && String(cellVal ?? "").trim() !== "" && cs.trim() !== "") {
      return ln === rn;
    }
    return String(cellVal ?? "").trim().toLowerCase() === cs.trim().toLowerCase();
  }

  function tokenizeFormula(src) {
    const s = String(src || "");
    const tokens = [];
    let i = 0;
    while (i < s.length) {
      const ch = s[i];
      if (/\s/.test(ch)) { i++; continue; }
      if (ch === '"') {
        let str = "";
        i++;
        while (i < s.length) {
          if (s[i] === '"') {
            if (s[i + 1] === '"') { str += '"'; i += 2; }
            else { i++; break; }
          } else str += s[i++];
        }
        tokens.push({ t: "str", v: str });
        continue;
      }
      const two = s.slice(i, i + 2);
      if (two === ">=" || two === "<=" || two === "<>" || two === "!=") {
        tokens.push({ t: "op", v: two });
        i += 2;
        continue;
      }
      if ("=><&+-*/^".includes(ch)) { tokens.push({ t: "op", v: ch }); i++; continue; }
      if ("(),:".includes(ch)) { tokens.push({ t: ch, v: ch }); i++; continue; }
      if (ch === "'") {
        const m = /^'([^']*(?:''[^']*)*)'!(\$?[A-Za-z]{1,2}\$?[1-9][0-9]{0,2})(?::(\$?[A-Za-z]{1,2}\$?[1-9][0-9]{0,2}))?/.exec(s.slice(i));
        if (m) {
          const sheet = m[1].replace(/''/g, "'");
          if (m[3]) tokens.push({ t: "range", sheet, start: m[2].replace(/\$/g, "").toUpperCase(), end: m[3].replace(/\$/g, "").toUpperCase() });
          else tokens.push({ t: "cell", sheet, ref: m[2].replace(/\$/g, "").toUpperCase() });
          i += m[0].length;
          continue;
        }
        return null;
      }
      if (/[0-9]/.test(ch) || (ch === "." && /[0-9]/.test(s[i + 1] || ""))) {
        const m = /^[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?|^\.[0-9]+(?:[eE][+-]?[0-9]+)?/.exec(s.slice(i));
        if (m) { tokens.push({ t: "num", v: Number(m[0]) }); i += m[0].length; continue; }
      }
      const shRef = /^([A-Za-z_][A-Za-z0-9_ ]{0,30})!(\$?[A-Za-z]{1,2}\$?[1-9][0-9]{0,2})(?::(\$?[A-Za-z]{1,2}\$?[1-9][0-9]{0,2}))?/.exec(s.slice(i));
      if (shRef) {
        if (shRef[3]) tokens.push({ t: "range", sheet: shRef[1].trim(), start: shRef[2].replace(/\$/g, "").toUpperCase(), end: shRef[3].replace(/\$/g, "").toUpperCase() });
        else tokens.push({ t: "cell", sheet: shRef[1].trim(), ref: shRef[2].replace(/\$/g, "").toUpperCase() });
        i += shRef[0].length;
        continue;
      }
      const rng = /^(\$?[A-Za-z]{1,2}\$?[1-9][0-9]{0,2}):(\$?[A-Za-z]{1,2}\$?[1-9][0-9]{0,2})\b/.exec(s.slice(i));
      if (rng) {
        tokens.push({ t: "range", sheet: null, start: rng[1].replace(/\$/g, "").toUpperCase(), end: rng[2].replace(/\$/g, "").toUpperCase() });
        i += rng[0].length;
        continue;
      }
      const idm = /^(\$?[A-Za-z]{1,2}\$?[1-9][0-9]{0,2})\b/.exec(s.slice(i));
      if (idm && s[i + idm[0].length] !== "(") {
        tokens.push({ t: "cell", sheet: null, ref: idm[1].replace(/\$/g, "").toUpperCase() });
        i += idm[0].length;
        continue;
      }
      const fnm = /^[A-Za-z_][A-Za-z0-9_.]*/.exec(s.slice(i));
      if (fnm) { tokens.push({ t: "ident", v: fnm[0].toUpperCase() }); i += fnm[0].length; continue; }
      return null;
    }
    return tokens;
  }

  function parseFormulaAst(tokens) {
    if (!tokens || !tokens.length) return null;
    let pos = 0, depth = 0;
    const peek = () => tokens[pos] || null;
    const next = () => tokens[pos++] || null;
    const parseCmp = () => {
      let l = parseConcat();
      while (peek() && peek().t === "op" && ["=", "<>", "!=", "<", "<=", ">", ">="].includes(peek().v)) {
        l = { type: "bin", op: next().v, left: l, right: parseConcat() };
      }
      return l;
    };
    const parseConcat = () => {
      let l = parseAdd();
      while (peek() && peek().t === "op" && peek().v === "&") { next(); l = { type: "bin", op: "&", left: l, right: parseAdd() }; }
      return l;
    };
    const parseAdd = () => {
      let l = parseMul();
      while (peek() && peek().t === "op" && (peek().v === "+" || peek().v === "-")) { l = { type: "bin", op: next().v, left: l, right: parseMul() }; }
      return l;
    };
    const parseMul = () => {
      let l = parsePow();
      while (peek() && peek().t === "op" && (peek().v === "*" || peek().v === "/")) { l = { type: "bin", op: next().v, left: l, right: parsePow() }; }
      return l;
    };
    const parsePow = () => {
      const l = parseUnary();
      if (peek() && peek().t === "op" && peek().v === "^") { next(); return { type: "bin", op: "^", left: l, right: parsePow() }; }
      return l;
    };
    const parseUnary = () => {
      if (peek() && peek().t === "op" && (peek().v === "+" || peek().v === "-")) return { type: "unary", op: next().v, arg: parseUnary() };
      return parsePrimary();
    };
    const parsePrimary = () => {
      if (++depth > 48) throw new Error("deep");
      const tk = peek();
      if (!tk) throw new Error("eof");
      if (tk.t === "num") { next(); depth--; return { type: "num", value: tk.v }; }
      if (tk.t === "str") { next(); depth--; return { type: "str", value: tk.v }; }
      if (tk.t === "range") { next(); depth--; return { type: "range", sheet: tk.sheet, start: tk.start, end: tk.end }; }
      if (tk.t === "cell") { next(); depth--; return { type: "cell", sheet: tk.sheet, ref: tk.ref }; }
      if (tk.t === "ident") {
        next();
        if (peek() && peek().t === "(") {
          next();
          const args = [];
          if (peek() && peek().t !== ")") {
            while (true) {
              args.push(parseCmp());
              if (peek() && peek().t === ",") { next(); continue; }
              break;
            }
          }
          if (!peek() || peek().t !== ")") throw new Error("missing )");
          next();
          depth--;
          return { type: "call", name: tk.v, args };
        }
        depth--;
        if (tk.v === "TRUE") return { type: "bool", value: true };
        if (tk.v === "FALSE") return { type: "bool", value: false };
        return { type: "ident", name: tk.v };
      }
      if (tk.t === "(") {
        next();
        const inner = parseCmp();
        if (!peek() || peek().t !== ")") throw new Error("missing )");
        next();
        depth--;
        return inner;
      }
      throw new Error("unexpected");
    };
    const ast = parseCmp();
    if (pos !== tokens.length) throw new Error("trailing");
    return ast;
  }

  function evalAllCells(cells, extraSheets = null) {
    const normMap = (m) => {
      const out = {};
      for (const [k, v] of Object.entries(m || {})) {
        const up = String(k || "").toUpperCase().trim();
        if (/^[A-Z]{1,2}[1-9][0-9]{0,2}$/.test(up)) out[up] = String(v ?? "");
      }
      return out;
    };
    const primary = normMap(cells);
    const sheetLookup = new Map();
    if (extraSheets) {
      for (const [n, m] of Object.entries(extraSheets)) sheetLookup.set(String(n || "").trim().toLowerCase(), normMap(m));
    }
    const cache = new Map(), visiting = new Set();

    const getCell = (ref, sheetName = null) => {
      const ck = sheetName ? `${String(sheetName).trim().toLowerCase()}!${ref}` : ref;
      if (cache.has(ck)) return cache.get(ck);
      if (visiting.has(ck)) return "#CYCLE!";
      if (sheetName && !sheetLookup.has(String(sheetName).trim().toLowerCase())) return "#REF!";
      const raw = sheetName ? sheetLookup.get(String(sheetName).trim().toLowerCase())[ref] : primary[ref];
      if (raw === undefined || raw === "") { cache.set(ck, ""); return ""; }
      if (!raw.startsWith("=")) {
        const t = raw.trim();
        if (t.toUpperCase() === "TRUE") { cache.set(ck, true); return true; }
        if (t.toUpperCase() === "FALSE") { cache.set(ck, false); return false; }
        const n = Number(t);
        const v = t !== "" && Number.isFinite(n) && !/^0[0-9]/.test(t) ? n : raw;
        cache.set(ck, v);
        return v;
      }
      visiting.add(ck);
      let out;
      try {
        const toks = tokenizeFormula(raw.slice(1).trim());
        if (!toks) out = "#ERR!";
        else {
          const ast = parseFormulaAst(toks);
          out = ast ? evalNode(ast, sheetName) : "";
        }
      } catch {
        out = "#ERR!";
      }
      visiting.delete(ck);
      cache.set(ck, out);
      return out;
    };

    const evalMatrix = (node, curSh) => {
      if (!node) return null;
      if (node.type === "range") {
        const ts = node.sheet || curSh;
        if (ts && node.sheet && !sheetLookup.has(String(ts).trim().toLowerCase())) return null;
        return expandRangeMatrix(node.start, node.end).map((r) => r.map((ref) => getCell(ref, ts)));
      }
      if (node.type === "cell") return [[getCell(node.ref, node.sheet || curSh)]];
      return [[evalNode(node, curSh)]];
    };

    const collectVals = (args, curSh) => {
      const vals = [];
      for (const a of args) {
        if (a.type === "range") {
          const ts = a.sheet || curSh;
          for (const row of expandRangeMatrix(a.start, a.end)) for (const ref of row) vals.push(getCell(ref, ts));
        } else vals.push(evalNode(a, curSh));
      }
      return vals;
    };

    const collectNums = (args, curSh) => {
      const ns = [];
      for (const a of args) {
        if (a.type === "range") {
          const ts = a.sheet || curSh;
          for (const row of expandRangeMatrix(a.start, a.end)) {
            for (const ref of row) {
              const v = getCell(ref, ts);
              if (isFormulaErr(v)) return v;
              if (v !== "" && v !== null && v !== undefined && typeof v !== "boolean") {
                const n = toNumStrict(v);
                if (Number.isFinite(n)) ns.push(n);
              }
            }
          }
        } else {
          const v = evalNode(a, curSh);
          if (isFormulaErr(v)) return v;
          if (v !== "" && v !== null && v !== undefined) {
            const n = toNumStrict(v);
            if (Number.isFinite(n)) ns.push(n);
          }
        }
      }
      return ns;
    };

    const evalNode = (node, curSh) => {
      if (!node) return "";
      if (node.type === "num" || node.type === "str" || node.type === "bool") return node.value;
      if (node.type === "ident") return "#NAME?";
      if (node.type === "cell") return getCell(node.ref, node.sheet || curSh);
      if (node.type === "range") return "#VALUE!";
      if (node.type === "unary") {
        const v = evalNode(node.arg, curSh);
        if (isFormulaErr(v)) return v;
        const n = toNumOrZero(v);
        return Number.isFinite(n) ? roundClean(node.op === "-" ? -n : n) : "#VALUE!";
      }
      if (node.type === "bin") {
        const lv = evalNode(node.left, curSh);
        if (isFormulaErr(lv)) return lv;
        const rv = evalNode(node.right, curSh);
        if (isFormulaErr(rv)) return rv;
        const op = node.op;
        if (op === "&") return String(lv ?? "") + String(rv ?? "");
        if (["=", "<>", "!=", "<", "<=", ">", ">="].includes(op)) {
          const ln = toNumStrict(lv), rn = toNumStrict(rv);
          const both = Number.isFinite(ln) && Number.isFinite(rn) && String(lv ?? "").trim() !== "" && String(rv ?? "").trim() !== "";
          const a = both ? ln : String(lv ?? "").toLowerCase();
          const b = both ? rn : String(rv ?? "").toLowerCase();
          if (op === "=") return a === b;
          if (op === "<>" || op === "!=") return a !== b;
          if (op === "<") return a < b;
          if (op === "<=") return a <= b;
          if (op === ">") return a > b;
          return a >= b;
        }
        const ln = toNumOrZero(lv), rn = toNumOrZero(rv);
        if (!Number.isFinite(ln) || !Number.isFinite(rn)) return "#VALUE!";
        if (op === "+") return roundClean(ln + rn);
        if (op === "-") return roundClean(ln - rn);
        if (op === "*") return roundClean(ln * rn);
        if (op === "/") return rn === 0 ? "#DIV/0!" : roundClean(ln / rn);
        if (op === "^") { const p = Math.pow(ln, rn); return Number.isFinite(p) ? roundClean(p) : "#NUM!"; }
        return "#ERR!";
      }
      if (node.type === "call") {
        const fn = node.name, args = node.args;
        if (fn === "IF") {
          const c = evalNode(args[0], curSh);
          if (isFormulaErr(c)) return c;
          return toBoolVal(c) ? (args[1] ? evalNode(args[1], curSh) : true) : (args[2] ? evalNode(args[2], curSh) : false);
        }
        if (fn === "IFERROR") {
          const v = args[0] ? evalNode(args[0], curSh) : "";
          return isFormulaErr(v) ? (args[1] ? evalNode(args[1], curSh) : "") : v;
        }
        if (fn === "AND") {
          const vs = collectVals(args, curSh);
          if (!vs.length) return "#VALUE!";
          for (const v of vs) { if (isFormulaErr(v)) return v; if (!toBoolVal(v)) return false; }
          return true;
        }
        if (fn === "OR") {
          const vs = collectVals(args, curSh);
          if (!vs.length) return "#VALUE!";
          for (const v of vs) { if (isFormulaErr(v)) return v; if (toBoolVal(v)) return true; }
          return false;
        }
        if (fn === "NOT") {
          const v = evalNode(args[0], curSh);
          return isFormulaErr(v) ? v : !toBoolVal(v);
        }
        if (fn === "SUM") { const ns = collectNums(args, curSh); return typeof ns === "string" ? ns : roundClean(ns.reduce((a, b) => a + b, 0)); }
        if (fn === "AVERAGE" || fn === "AVG") { const ns = collectNums(args, curSh); return typeof ns === "string" ? ns : (ns.length ? roundClean(ns.reduce((a, b) => a + b, 0) / ns.length) : 0); }
        if (fn === "MIN") { const ns = collectNums(args, curSh); return typeof ns === "string" ? ns : (ns.length ? Math.min(...ns) : 0); }
        if (fn === "MAX") { const ns = collectNums(args, curSh); return typeof ns === "string" ? ns : (ns.length ? Math.max(...ns) : 0); }
        if (fn === "COUNT") { const ns = collectNums(args, curSh); return typeof ns === "string" ? ns : ns.length; }
        if (fn === "COUNTA") return collectVals(args, curSh).filter((v) => v !== "" && v !== null && v !== undefined).length;
        if (fn === "MEDIAN") {
          const ns = collectNums(args, curSh);
          if (typeof ns === "string") return ns;
          if (!ns.length) return 0;
          const s = [...ns].sort((a, b) => a - b);
          const m = Math.floor(s.length / 2);
          return s.length % 2 ? s[m] : roundClean((s[m - 1] + s[m]) / 2);
        }
        if (fn === "PRODUCT") { const ns = collectNums(args, curSh); return typeof ns === "string" ? ns : (ns.length ? roundClean(ns.reduce((a, b) => a * b, 1)) : 0); }
        if (fn === "ABS") { const v = evalNode(args[0], curSh); if (isFormulaErr(v)) return v; const n = toNumOrZero(v); return Number.isFinite(n) ? roundClean(Math.abs(n)) : "#VALUE!"; }
        if (fn === "ROUND") {
          const v = evalNode(args[0], curSh); if (isFormulaErr(v)) return v;
          const n = toNumOrZero(v);
          const dv = args[1] ? evalNode(args[1], curSh) : 0; if (isFormulaErr(dv)) return dv;
          const d = Math.max(-6, Math.min(8, Math.trunc(toNumOrZero(dv) || 0)));
          if (!Number.isFinite(n)) return "#VALUE!";
          const p = Math.pow(10, d);
          return roundClean(Math.round(n * p) / p);
        }
        if (fn === "POWER") {
          const b = evalNode(args[0], curSh), e = evalNode(args[1], curSh);
          if (isFormulaErr(b)) return b; if (isFormulaErr(e)) return e;
          const r = Math.pow(toNumOrZero(b), toNumOrZero(e));
          return Number.isFinite(r) ? roundClean(r) : "#NUM!";
        }
        if (fn === "SQRT") {
          const v = evalNode(args[0], curSh); if (isFormulaErr(v)) return v;
          const n = toNumOrZero(v);
          return !Number.isFinite(n) ? "#VALUE!" : n < 0 ? "#NUM!" : roundClean(Math.sqrt(n));
        }
        if (fn === "COUNTIF") {
          if (args.length < 2) return "#VALUE!";
          const mat = evalMatrix(args[0], curSh); if (!mat) return "#REF!";
          const crit = evalNode(args[1], curSh); if (isFormulaErr(crit)) return crit;
          return mat.flat().filter((v) => matchCriteria(v, crit)).length;
        }
        if (fn === "SUMIF") {
          if (args.length < 2) return "#VALUE!";
          const cm = evalMatrix(args[0], curSh); if (!cm) return "#REF!";
          const crit = evalNode(args[1], curSh); if (isFormulaErr(crit)) return crit;
          const sm = args[2] ? evalMatrix(args[2], curSh) : cm; if (!sm) return "#REF!";
          const cf = cm.flat(), sf = sm.flat();
          let sum = 0;
          for (let i = 0; i < cf.length; i++) {
            if (matchCriteria(cf[i], crit)) {
              if (isFormulaErr(sf[i])) return sf[i];
              const n = toNumStrict(sf[i]);
              if (Number.isFinite(n)) sum += n;
            }
          }
          return roundClean(sum);
        }
        if (fn === "CONCAT" || fn === "CONCATENATE") {
          const vs = collectVals(args, curSh);
          for (const v of vs) if (isFormulaErr(v)) return v;
          return vs.map((v) => String(v ?? "")).join("");
        }
        if (fn === "LEN") { const v = evalNode(args[0], curSh); return isFormulaErr(v) ? v : String(v ?? "").length; }
        if (fn === "UPPER") { const v = evalNode(args[0], curSh); return isFormulaErr(v) ? v : String(v ?? "").toUpperCase(); }
        if (fn === "LOWER") { const v = evalNode(args[0], curSh); return isFormulaErr(v) ? v : String(v ?? "").toLowerCase(); }
        if (fn === "TRIM") { const v = evalNode(args[0], curSh); return isFormulaErr(v) ? v : String(v ?? "").trim().replace(/\s+/g, " "); }
        if (fn === "LEFT") {
          const v = evalNode(args[0], curSh); if (isFormulaErr(v)) return v;
          const n = Math.trunc(toNumOrZero(args[1] !== undefined ? evalNode(args[1], curSh) : 1));
          return !Number.isFinite(n) || n < 0 ? "#VALUE!" : String(v ?? "").slice(0, n);
        }
        if (fn === "RIGHT") {
          const v = evalNode(args[0], curSh); if (isFormulaErr(v)) return v;
          const n = Math.trunc(toNumOrZero(args[1] !== undefined ? evalNode(args[1], curSh) : 1));
          const str = String(v ?? "");
          return !Number.isFinite(n) || n < 0 ? "#VALUE!" : n === 0 ? "" : str.slice(-n);
        }
        if (fn === "TODAY") return new Date().toISOString().slice(0, 10);
        if (fn === "VLOOKUP") {
          if (args.length < 3) return "#VALUE!";
          const key = evalNode(args[0], curSh); if (isFormulaErr(key)) return key;
          const tbl = evalMatrix(args[1], curSh); if (!tbl || !tbl.length) return "#REF!";
          const ci = Math.trunc(toNumStrict(evalNode(args[2], curSh)));
          if (!Number.isFinite(ci) || ci < 1 || ci > tbl[0].length) return "#REF!";
          const approx = args[3] !== undefined ? toBoolVal(evalNode(args[3], curSh)) : true;
          const kn = toNumStrict(key), isNum = Number.isFinite(kn) && String(key ?? "").trim() !== "";
          if (!approx) {
            for (const row of tbl) {
              if (isNum) { const fn0 = toNumStrict(row[0]); if (Number.isFinite(fn0) && fn0 === kn) return row[ci - 1] ?? ""; }
              else if (String(row[0] ?? "").trim().toLowerCase() === String(key ?? "").trim().toLowerCase()) return row[ci - 1] ?? "";
            }
            return "#N/A";
          }
          let best = null;
          for (const row of tbl) {
            if (isNum) { const fn0 = toNumStrict(row[0]); if (Number.isFinite(fn0) && fn0 <= kn) best = row[ci - 1] ?? ""; }
            else { const s0 = String(row[0] ?? "").toLowerCase(); if (s0 !== "" && s0 <= String(key ?? "").toLowerCase()) best = row[ci - 1] ?? ""; }
          }
          return best !== null ? best : "#N/A";
        }
        if (fn === "INDEX") {
          if (args.length < 2) return "#VALUE!";
          const mat = evalMatrix(args[0], curSh); if (!mat || !mat.length) return "#REF!";
          const rn = Math.trunc(toNumStrict(evalNode(args[1], curSh)));
          if (!Number.isFinite(rn)) return "#VALUE!";
          let r = rn - 1, c = 0;
          if (args[2] === undefined) { if (mat.length === 1 && mat[0].length > 1) { r = 0; c = rn - 1; } }
          else { c = Math.trunc(toNumStrict(evalNode(args[2], curSh))) - 1; if (!Number.isFinite(c)) return "#VALUE!"; }
          if (r < 0 || r >= mat.length || c < 0 || c >= mat[0].length) return "#REF!";
          return mat[r][c] ?? "";
        }
        if (fn === "MATCH") {
          if (args.length < 2) return "#VALUE!";
          const key = evalNode(args[0], curSh); if (isFormulaErr(key)) return key;
          const mat = evalMatrix(args[1], curSh); if (!mat || !mat.length || (mat.length > 1 && mat[0].length > 1)) return "#N/A";
          const vec = mat.length === 1 ? mat[0] : mat.map((r) => r[0]);
          const mt = args[2] !== undefined ? Math.trunc(toNumOrZero(evalNode(args[2], curSh))) : 1;
          const kn = toNumStrict(key), isNum = Number.isFinite(kn) && String(key ?? "").trim() !== "";
          const ks = String(key ?? "").trim();
          if (mt === 0) {
            const re = !isNum && /[*?]/.test(ks) ? wildcardToRegex(ks) : null;
            for (let i = 0; i < vec.length; i++) {
              if (isNum) { const vn = toNumStrict(vec[i]); if (Number.isFinite(vn) && vn === kn) return i + 1; }
              else if (re ? re.test(String(vec[i] ?? "")) : String(vec[i] ?? "").trim().toLowerCase() === ks.toLowerCase()) return i + 1;
            }
            return "#N/A";
          }
          let best = -1;
          for (let i = 0; i < vec.length; i++) {
            const v = vec[i];
            if (v === "" || v === null || v === undefined) continue;
            if (isNum) { const vn = toNumStrict(v); if (Number.isFinite(vn) && (mt > 0 ? vn <= kn : vn >= kn)) best = i; }
            else { const vs = String(v).toLowerCase(); if (mt > 0 ? vs <= ks.toLowerCase() : vs >= ks.toLowerCase()) best = i; }
          }
          return best >= 0 ? best + 1 : "#N/A";
        }
        return "#NAME?";
      }
      return "#ERR!";
    };

    const out = {};
    for (const k of Object.keys(primary)) out[k] = getCell(k, null);
    return out;
  }

  // ── Safe Markdown Preview Renderer (Tables, Code, Checklists, Images) ──────
  function safeUrl(raw) {
    const s = String(raw || "").trim();
    if (s.startsWith("/api/one/media/") || s.startsWith("/") || /^https?:\/\//i.test(s)) return s;
    return "#";
  }

  function renderMdPreview(md) {
    const lines = String(md || "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let ul = false;
    let inCode = false;
    let codeBuf = [];

    const inline = (s) =>
      esc(s)
        .replace(/!\[([^\]]*)\]\(([^)]+)\)/g, (_, alt, url) => `<img src="${esc(safeUrl(url))}" alt="${alt}">`)
        .replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, lbl, url) => `<a href="${esc(safeUrl(url))}" target="_blank" rel="noopener">${lbl}</a>`)
        .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
        .replace(/\*(.+?)\*/g, "<em>$1</em>")
        .replace(/`([^`]+)`/g, "<code>$1</code>");

    const closeUl = () => { if (ul) { out.push("</ul>"); ul = false; } };

    for (let i = 0; i < lines.length; i++) {
      const ln = lines[i];
      const t = ln.trim();
      if (t.startsWith("```")) {
        closeUl();
        if (inCode) {
          out.push(`<pre><code>${esc(codeBuf.join("\n"))}</code></pre>`);
          codeBuf = [];
          inCode = false;
        } else {
          inCode = true;
        }
        continue;
      }
      if (inCode) { codeBuf.push(ln); continue; }
      if (!t) { closeUl(); continue; }
      // Markdown table
      if (t.startsWith("|") && t.endsWith("|") && i + 1 < lines.length && /^\|[\s:-]+\|$/.test(lines[i + 1].trim())) {
        closeUl();
        const tblRows = [];
        while (i < lines.length && lines[i].trim().startsWith("|") && lines[i].trim().endsWith("|")) {
          tblRows.push(lines[i].trim());
          i++;
        }
        i--;
        const head = tblRows[0].slice(1, -1).split("|").map((c) => `<th>${inline(c.trim())}</th>`).join("");
        const body = tblRows.slice(2).map((r) => `<tr>${r.slice(1, -1).split("|").map((c) => `<td>${inline(c.trim())}</td>`).join("")}</tr>`).join("");
        out.push(`<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`);
        continue;
      }
      if (t.startsWith("### ")) { closeUl(); out.push(`<h3>${inline(t.slice(4))}</h3>`); }
      else if (t.startsWith("## ")) { closeUl(); out.push(`<h2>${inline(t.slice(3))}</h2>`); }
      else if (t.startsWith("# ")) { closeUl(); out.push(`<h1>${inline(t.slice(2))}</h1>`); }
      else if (t.startsWith("> ")) { closeUl(); out.push(`<blockquote>${inline(t.slice(2))}</blockquote>`); }
      else if (/^[-*]\s+\[( |x|X)\]\s+/.test(t)) {
        const checked = /^[-*]\s+\[(x|X)\]/.test(t);
        const body = t.replace(/^[-*]\s+\[( |x|X)\]\s+/, "");
        if (!ul) { out.push("<ul>"); ul = true; }
        out.push(`<li class="md-check"><span class="md-check-box">${checked ? "☑" : "☐"}</span>${inline(body)}</li>`);
      } else if (t.startsWith("- ") || t.startsWith("* ")) {
        if (!ul) { out.push("<ul>"); ul = true; }
        out.push(`<li>${inline(t.slice(2))}</li>`);
      } else {
        closeUl();
        out.push(`<p>${inline(t)}</p>`);
      }
    }
    if (inCode) out.push(`<pre><code>${esc(codeBuf.join("\n"))}</code></pre>`);
    closeUl();
    return out.join("");
  }

  // ── Pure-JS Side-by-Side Line Diff Engine (LCS) ────────────────────────────
  function computeSideBySideDiff(baseText, nextText) {
    const a = String(baseText || "").replace(/\r\n/g, "\n").split("\n").slice(0, 400);
    const b = String(nextText || "").replace(/\r\n/g, "\n").split("\n").slice(0, 400);
    const m = a.length, n = b.length;
    const dp = Array.from({ length: m + 1 }, () => new Uint16Array(n + 1));
    for (let i = m - 1; i >= 0; i--) {
      for (let j = n - 1; j >= 0; j--) {
        dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
    const left = [], right = [];
    let i = 0, j = 0, added = 0, removed = 0;
    while (i < m || j < n) {
      if (i < m && j < n && a[i] === b[j]) {
        left.push({ ln: i + 1, cls: "ctx", sig: " ", text: a[i] });
        right.push({ ln: j + 1, cls: "ctx", sig: " ", text: b[j] });
        i++; j++;
      } else if (j < n && (i >= m || dp[i][j + 1] >= dp[i + 1][j])) {
        left.push({ ln: "", cls: "empty", sig: " ", text: "" });
        right.push({ ln: j + 1, cls: "added", sig: "+", text: b[j] });
        added++; j++;
      } else {
        left.push({ ln: i + 1, cls: "removed", sig: "-", text: a[i] });
        right.push({ ln: "", cls: "empty", sig: " ", text: "" });
        removed++; i++;
      }
    }
    return { left, right, added, removed };
  }

  function renderSideBySideDiffHtml(baseLabel, nextLabel, baseText, nextText) {
    const diff = computeSideBySideDiff(baseText, nextText);
    const colHtml = (hdr, rows) =>
      `<div class="one-diff-col"><div class="one-diff-hdr">${esc(hdr)}</div>${rows
        .map((r) => `<div class="one-diff-line ${r.cls}"><span class="one-diff-ln">${esc(r.ln)}</span><span class="one-diff-sig">${esc(r.sig)}</span><span>${esc(r.text || " ")}</span></div>`)
        .join("")}</div>`;
    return {
      added: diff.added,
      removed: diff.removed,
      html: colHtml(baseLabel, diff.left) + colHtml(nextLabel, diff.right)
    };
  }

  // ── Media Upload Helper (/api/one/media?project=...) ───────────────────────
  async function uploadOneMedia(file) {
    const allowed = new Set(["image/png", "image/jpeg", "image/webp", "image/gif"]);
    if (!allowed.has(file.type)) {
      showToast("Only PNG, JPEG, WebP, or GIF images are allowed.");
      return null;
    }
    if (file.size > 750 * 1024) {
      showToast("Image exceeds 750 KB limit.");
      return null;
    }
    const fd = new FormData();
    fd.append("file", file);
    fd.append("project", STATE.project);
    const res = await apiJson(`/api/one/media?project=${encodeURIComponent(STATE.project)}`, { method: "POST", body: fd });
    if (!res.ok || !res.data || !res.data.media) {
      showToast((res.data && res.data.error && res.data.error.message) || "Sign in on openAW to upload media.");
      return null;
    }
    return res.data.media;
  }

  // ── Tabs & Navigation ───────────────────────────────────────────────────────
  function activateTab(target, updateHash = true) {
    const tab = VALID_TABS.has(target) ? target : "notebooks";
    STATE.activeTab = tab;
    document.querySelectorAll(".one-nav .one-tab").forEach((b) => {
      const on = b.dataset.tab === tab;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    document.querySelectorAll(".one-mob-item[data-tab], .one-mob-pop [data-tab]").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tab);
    });
    document.querySelectorAll(".one-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `panel-${tab}`);
    });
    if (updateHash) {
      const nextHash = tab === "notebooks" ? "" : `#${tab}`;
      const qs = STATE.project ? `?project=${encodeURIComponent(STATE.project)}` : "";
      try { history.replaceState(null, "", `${location.pathname}${qs}${nextHash}`); } catch (_) {}
    }
    if (tab === "keep") {
      loadKeepNotes();
    }
    if (tab === "studio") {
      loadStudioPanel();
    }
  }

  function syncTabFromHash() {
    const raw = (location.hash || "").replace(/^#/, "").trim().toLowerCase();
    activateTab(VALID_TABS.has(raw) ? raw : "notebooks", false);
  }

  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      if (btn.tagName === "A") ev.preventDefault();
      activateTab(btn.dataset.tab, true);
      document.querySelectorAll("details.one-mob-more[open], details.one-apps-menu[open]").forEach((d) => d.removeAttribute("open"));
    });
  });
  document.addEventListener("click", (ev) => {
    document.querySelectorAll("details.one-mob-more[open], details.one-apps-menu[open]").forEach((d) => {
      if (!d.contains(ev.target)) d.removeAttribute("open");
    });
  });
  window.addEventListener("hashchange", syncTabFromHash);

  const selProj = $("sel-project");
  if (selProj) {
    if (![...selProj.options].some((o) => o.value === STATE.project)) {
      const opt = document.createElement("option");
      opt.value = STATE.project;
      opt.textContent = `s/${STATE.project}`;
      selProj.appendChild(opt);
    }
    selProj.value = STATE.project;
  }

  // ── Master Workspace Loader ─────────────────────────────────────────────────
  async function loadWorkspace() {
    const p = encodeURIComponent(STATE.project);
    const [st, nbs, docs, sheets, slides, dbs, props] = await Promise.all([
      apiJson(`/api/one/status?project=${p}`),
      apiJson(`/api/one/notebooks?project=${p}`),
      apiJson(`/api/one/docs?project=${p}`),
      apiJson(`/api/one/sheets?project=${p}`),
      apiJson(`/api/one/slides?project=${p}`),
      apiJson(`/api/one/databases?project=${p}`),
      apiJson(`/api/one/proposals?project=${p}`)
    ]);

    if (st.ok && st.data && st.data.counts) {
      const c = st.data.counts;
      const keepTxt = typeof c.keep_notes === "number" ? ` · ${c.keep_notes} keep` : "";
      $("st-counts").textContent = `${c.docs} docs${keepTxt} · ${c.sheets} sheets · ${c.slides} decks · ${c.databases} tables · ${c.pending_proposals} proposals`;
      const tools = st.data.mcp_tools || [];
      $("one-tool-count").textContent = String(tools.length);
      $("out-one-tools").innerHTML = tools.map((t) => `<li>${esc(t)}</li>`).join("");
      if (c.blogs && $("blog-suite-pill")) {
        $("blog-suite-pill").textContent = `${c.blogs.engineering} Eng · ${c.blogs.journal} Journal`;
      }
    } else if ($("st-counts")) {
      const dN = ((docs.ok && docs.data && docs.data.docs) || []).length;
      const sN = ((sheets.ok && sheets.data && sheets.data.sheets) || []).length;
      const kN = ((slides.ok && slides.data && slides.data.decks) || []).length;
      $("st-counts").textContent = `${dN} docs · ${sN} sheets · ${kN} decks · Local Ready`;
    }

    renderNotebooks((nbs.ok && nbs.data && nbs.data.notebooks) || []);
    STATE.docs = (docs.ok && docs.data && docs.data.docs) || [];
    renderDocs(STATE.docs);
    if (STATE.docs.length && !STATE.docs.some((d) => d.id === STATE.activeDocId)) {
      await openDoc(STATE.docs[0].id);
    } else if (STATE.activeDocId && STATE.docs.some((d) => d.id === STATE.activeDocId)) {
      await openDoc(STATE.activeDocId);
    }

    STATE.sheets = (sheets.ok && sheets.data && sheets.data.sheets) || [];
    renderSheetsList();
    if (STATE.sheets.length && (!STATE.activeSheet || !STATE.sheets.some((s) => s.id === STATE.activeSheet.id))) {
      await openSheet(STATE.sheets[0].id);
    } else if (!STATE.sheets.length) {
      STATE.activeSheet = null;
      renderSheetGrid();
    }

    STATE.decks = (slides.ok && slides.data && slides.data.decks) || [];
    renderDecksList();
    if (STATE.decks.length && (!STATE.activeDeck || !STATE.decks.some((d) => d.id === STATE.activeDeck.id))) {
      await openDeck(STATE.decks[0].id);
    } else if (!STATE.decks.length) {
      STATE.activeDeck = null;
      renderSlideEditor();
    }

    STATE.databases = (dbs.ok && dbs.data && dbs.data.databases) || [];
    renderDatabases(STATE.databases);
    if (STATE.databases.length && !STATE.databases.some((d) => d.id === STATE.activeDbId)) {
      await openDatabase(STATE.databases[0].id);
    }

    STATE.proposals = (props.ok && props.data && props.data.proposals) || [];
    renderProposals();

    if ($("btn-keep-scope-ws")) {
      $("btn-keep-scope-ws").textContent = `Workspace (${STATE.project})`;
    }
    await loadKeepNotes();
  }

  // ── Notebooks & Docs (Word Parity) ─────────────────────────────────────────
  function renderNotebooks(list) {
    const el = $("out-notebooks");
    if (!list.length) {
      el.innerHTML = `<div class="one-item">No notebooks in s/${esc(STATE.project)} yet.</div>`;
      return;
    }
    el.innerHTML = list
      .map(
        (n) => `
      <div class="one-item">
        <div class="one-item-title">${esc(n.icon || "📓")} ${esc(n.title)}</div>
        <div class="one-item-meta">${esc(n.description || "Collaborative AitherOne notebook")} · by @${esc(n.owner_id)}</div>
      </div>`
      )
      .join("");
  }

  function renderDocs(list) {
    $("doc-count-label").textContent = `${list.length} doc${list.length === 1 ? "" : "s"}`;
    const el = $("out-docs");
    if (!list.length) {
      el.innerHTML = `<div class="one-item">No documents in s/${esc(STATE.project)} yet. Create one above or import .docx.</div>`;
      return;
    }
    el.innerHTML = list
      .map(
        (d) => `
      <button type="button" class="one-item clickable${d.id === STATE.activeDocId ? " selected" : ""}" data-doc-id="${esc(d.id)}">
        <div class="one-item-title">${esc(d.icon || "📄")} ${esc(d.title)}</div>
        <div class="one-item-meta"><span class="one-pill">v${esc(d.version || 1)}</span> @${esc(d.updated_by || d.created_by)} · ${esc(d.excerpt || "")}</div>
      </button>`
      )
      .join("");
    el.querySelectorAll("[data-doc-id]").forEach((btn) => {
      btn.addEventListener("click", () => openDoc(btn.dataset.docId));
    });
  }

  function updateDocWordStats() {
    const text = $("inp-edit-md").value || "";
    const chars = text.length;
    const words = text.trim() ? text.trim().split(/\s+/).length : 0;
    const mins = Math.max(1, Math.round(words / 220));
    $("doc-word-stats").textContent = `${words} words · ${chars} chars · ~${mins} min`;
    if (STATE.docMode === "split" || STATE.docMode === "preview") {
      $("doc-preview-box").innerHTML = renderMdPreview(text);
    }
  }

  function setDocMode(mode) {
    STATE.docMode = mode;
    const stage = $("doc-editor-stage");
    stage.className = `one-doc-stage mode-${mode}`;
    $("inp-edit-md").hidden = mode === "preview";
    $("doc-preview-box").hidden = mode === "edit";
    document.querySelectorAll("[data-doc-mode]").forEach((b) => b.classList.toggle("active", b.dataset.docMode === mode));
    if (mode !== "edit") $("doc-preview-box").innerHTML = renderMdPreview($("inp-edit-md").value);
  }

  document.querySelectorAll("[data-doc-mode]").forEach((btn) => {
    btn.addEventListener("click", () => setDocMode(btn.dataset.docMode));
  });

  async function applyDocFormat(fmt) {
    const ta = $("inp-edit-md");
    if (!ta || ta.disabled) return;
    const start = ta.selectionStart ?? ta.value.length;
    const end = ta.selectionEnd ?? ta.value.length;
    const sel = ta.value.slice(start, end);
    const before = ta.value.slice(0, start);
    const after = ta.value.slice(end);
    let insert = "";
    let cursorOffset = 0;

    if (fmt === "h1") { insert = `\n# ${sel || "Heading 1"}\n`; cursorOffset = insert.length; }
    else if (fmt === "h2") { insert = `\n## ${sel || "Heading 2"}\n`; cursorOffset = insert.length; }
    else if (fmt === "h3") { insert = `\n### ${sel || "Heading 3"}\n`; cursorOffset = insert.length; }
    else if (fmt === "bold") { insert = `**${sel || "bold text"}**`; cursorOffset = sel ? insert.length : 2; }
    else if (fmt === "italic") { insert = `*${sel || "italic text"}*`; cursorOffset = sel ? insert.length : 1; }
    else if (fmt === "code") {
      insert = sel.includes("\n") ? `\n\`\`\`\n${sel}\n\`\`\`\n` : `\`${sel || "code"}\``;
      cursorOffset = insert.length;
    } else if (fmt === "quote") {
      insert = `\n> ${sel || "Quoted callout text"}\n`;
      cursorOffset = insert.length;
    } else if (fmt === "ul") {
      insert = sel ? sel.split("\n").map((l) => `- ${l}`).join("\n") : `\n- List item\n- Second item\n`;
      cursorOffset = insert.length;
    } else if (fmt === "check") {
      insert = sel ? sel.split("\n").map((l) => `- [ ] ${l}`).join("\n") : `\n- [ ] Action item\n- [x] Completed item\n`;
      cursorOffset = insert.length;
    } else if (fmt === "table") {
      insert = `\n| Column A | Column B | Column C |\n| --- | --- | --- |\n| Value 1 | Value 2 | Value 3 |\n`;
      cursorOffset = insert.length;
    } else if (fmt === "link") {
      const url = await askInputModal({
        title: "Insert Link",
        message: "Enter URL (https://...):",
        defaultValue: "https://www.openaw.org",
        placeholder: "https://...",
        confirmLabel: "Insert",
      });
      if (!url || !url.trim()) return;
      insert = `[${sel || "Link text"}](${url.trim()})`;
      cursorOffset = insert.length;
    } else return;

    ta.value = before + insert + after;
    ta.focus();
    const pos = start + cursorOffset;
    ta.setSelectionRange(pos, pos);
    updateDocWordStats();
  }

  document.querySelectorAll("#doc-toolbar [data-fmt]").forEach((btn) => {
    btn.addEventListener("click", () => applyDocFormat(btn.dataset.fmt));
  });

  $("inp-edit-md").addEventListener("input", () => {
    updateDocWordStats();
    if (STATE.activeDocId) setSaveState("doc", "dirty");
  });
  $("inp-edit-title").addEventListener("input", () => {
    if (STATE.activeDocId) setSaveState("doc", "dirty");
  });
  $("inp-edit-md").addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey) {
      const k = e.key.toLowerCase();
      if (k === "b") { e.preventDefault(); applyDocFormat("bold"); }
      else if (k === "i") { e.preventDefault(); applyDocFormat("italic"); }
      else if (k === "e") { e.preventDefault(); applyDocFormat("code"); }
      else if (k === "k") { e.preventDefault(); applyDocFormat("link"); }
      else if (k === "p" && e.shiftKey) {
        e.preventDefault();
        const order = ["edit", "split", "preview"];
        setDocMode(order[(order.indexOf(STATE.docMode) + 1) % order.length]);
      }
      else if (k === "s") { e.preventDefault(); $("form-doc-save").requestSubmit(); }
    }
  });

  $("inp-doc-img").addEventListener("change", async (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = "";
    if (!file || !STATE.activeDocId) return;
    const media = await uploadOneMedia(file);
    if (!media) return;
    const ta = $("inp-edit-md");
    const pos = ta.selectionStart ?? ta.value.length;
    const alt = file.name.replace(/\.[^.]+$/, "").replace(/[\[\]]/g, "");
    const mdImg = `\n![${alt || "image"}](${media.url})\n`;
    ta.value = ta.value.slice(0, pos) + mdImg + ta.value.slice(pos);
    updateDocWordStats();
    showToast(`Uploaded ${media.filename} (${Math.round(media.byte_size / 1024)} KB) and inserted into document.`);
  });

  $("inp-doc-docx").addEventListener("change", async (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = "";
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    fd.append("project", STATE.project);
    const res = await apiJson(`/api/one/docs/import/docx?project=${encodeURIComponent(STATE.project)}`, { method: "POST", body: fd });
    if (!res.ok || !res.data || !res.data.doc) {
      showToast((res.data && res.data.error && res.data.error.message) || "Sign in on openAW to import .docx files.");
      return;
    }
    STATE.activeDocId = res.data.doc.id;
    showToast(`Imported Word document "${res.data.doc.title}" (${res.data.paragraph_count || 0} blocks).`);
    await loadWorkspace();
  });

  function openDocDiff(title, baseLabel, nextLabel, baseText, nextText) {
    const rendered = renderSideBySideDiffHtml(baseLabel, nextLabel, baseText, nextText);
    $("doc-diff-title").textContent = title;
    $("doc-diff-stats").textContent = `+${rendered.added} / -${rendered.removed}`;
    $("doc-diff-stats").className = `one-pill ${rendered.added >= rendered.removed ? "one-pill-ok" : "one-pill-warn"}`;
    $("doc-diff-body").innerHTML = rendered.html;
    $("doc-diff-panel").hidden = false;
  }

  $("btn-doc-diff-close").addEventListener("click", () => { $("doc-diff-panel").hidden = true; });

  async function openDoc(docId) {
    STATE.activeDocId = docId;
    renderDocs(STATE.docs);
    const res = await apiJson(`/api/one/docs/${encodeURIComponent(docId)}`);
    if (!res.ok || !res.data || !res.data.doc) {
      showToast("Unable to load document.");
      return;
    }
    STATE.activeDocData = res.data;
    const d = res.data.doc;
    $("editor-heading").textContent = `${d.icon || "📄"} ${d.title}`;
    $("editor-meta").textContent = `v${d.version || 1} · Updated by @${d.updated_by || d.created_by} · Synced with openAW Docs`;
    $("inp-edit-title").value = d.title || "";
    $("inp-edit-md").value = d.content_md || "";
    $("doc-diff-panel").hidden = true;

    for (const id of [
      "inp-edit-title", "inp-edit-md", "inp-edit-summary", "btn-doc-save",
      "inp-comment", "btn-comment", "btn-doc-mode-edit", "btn-doc-mode-split",
      "btn-doc-mode-preview", "btn-doc-print", "btn-promote-blog", "inp-doc-img",
      "btn-doc-vim", "btn-doc-open-vim"
    ]) {
      if ($(id)) $(id).disabled = false;
    }
    const srcPill = $("doc-source-pill");
    const pdfBox = $("doc-pdf-box");
    const pdfFrame = $("doc-pdf-frame");
    const srcPath = String(d.source_path || "").trim();
    const isPdf = srcPath.toLowerCase().endsWith(".pdf");
    if (srcPill) {
      if (srcPath) {
        srcPill.textContent = isPdf ? `PDF · ${srcPath}` : `Linked file · ${srcPath} (saves directly to disk)`;
        srcPill.hidden = false;
      } else {
        srcPill.hidden = true;
      }
    }
    if (pdfBox && pdfFrame) {
      if (isPdf) {
        pdfFrame.src = `/api/one/local/raw?path=${encodeURIComponent(srcPath)}`;
        pdfBox.hidden = false;
        $("inp-edit-md").hidden = true;
        $("doc-preview-box").hidden = true;
      } else {
        pdfBox.hidden = true;
        pdfFrame.removeAttribute("src");
      }
    }
    document.querySelectorAll("#doc-toolbar [data-fmt]").forEach((b) => { b.disabled = false; });

    $("btn-export-docx").href = `/api/one/docs/${encodeURIComponent(d.id)}/export/docx`;
    $("btn-export-docx").hidden = false;
    $("btn-export-md").href = `/api/one/docs/${encodeURIComponent(d.id)}/export/markdown`;
    $("btn-export-md").hidden = false;
    $("btn-export-doc").href = `/api/one/docs/${encodeURIComponent(d.id)}/export/doc`;
    $("btn-export-doc").hidden = false;

    setDocMode(STATE.docMode);
    updateDocWordStats();
    setSaveState("doc", "saved");

    const cmts = res.data.comments || [];
    const revs = res.data.revisions || [];
    const docProps = (res.data.proposals || []).filter((p) => p.status === "pending");

    const items = [
      ...docProps.map((p, idx) => `
        <div class="one-item">
          <div class="one-row-between" style="margin-bottom:4px">
            <div class="one-item-title"><span class="one-pill one-pill-warn">Proposal · @${esc(p.proposer)}</span> ${esc(p.summary)}</div>
            <button type="button" class="one-tb-btn" data-diff-doc-prop="${idx}">Diff Proposal</button>
          </div>
        </div>`),
      ...cmts.map((c) => `<div class="one-item"><div class="one-item-title">@${esc(c.author_login)}</div><div class="one-item-meta">${esc(c.body)}</div></div>`),
      ...revs.slice(0, 10).map((r, idx) => `
        <div class="one-item">
          <div class="one-row-between" style="margin-bottom:0">
            <div class="one-item-meta"><span class="one-pill one-pill-ok">v${esc(r.version)}</span> @${esc(r.edited_by)} · ${esc(r.summary || "Revision")}</div>
            <button type="button" class="one-tb-btn" data-diff-rev="${idx}">Diff vs ${revs[idx + 1] ? `v${esc(revs[idx + 1].version)}` : "Live"}</button>
          </div>
        </div>`)
    ];
    $("out-comments").innerHTML = items.length ? items.join("") : `<div class="one-item">No comments or revisions yet.</div>`;

    $("out-comments").querySelectorAll("[data-diff-rev]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.diffRev);
        const curRev = revs[idx];
        const prevRev = revs[idx + 1];
        if (!curRev) return;
        const baseMd = prevRev ? (prevRev.content_md || "") : "";
        const baseLbl = prevRev ? `Revision v${prevRev.version} (@${prevRev.edited_by})` : "Empty Baseline";
        openDocDiff(`Revision Diff: v${curRev.version}`, baseLbl, `Revision v${curRev.version} (@${curRev.edited_by})`, baseMd, curRev.content_md || "");
      });
    });

    $("out-comments").querySelectorAll("[data-diff-doc-prop]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.diffDocProp);
        const pr = docProps[idx];
        if (!pr) return;
        openDocDiff(`Proposal Diff (@${pr.proposer}): ${pr.summary}`, `Current Live v${d.version || 1}`, `Proposed by @${pr.proposer}`, $("inp-edit-md").value, pr.proposed_md || "");
      });
    });
  }

  $("btn-doc-print").addEventListener("click", () => {
    const title = $("inp-edit-title").value || "AitherOne Document";
    const win = window.open("", "_blank");
    if (!win) { showToast("Allow pop-ups to print/save PDF."); return; }
    win.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>${esc(title)}</title><style>body{font-family:Inter,system-ui,sans-serif;max-width:780px;margin:40px auto;color:#111;line-height:1.6}h1{border-bottom:1px solid #ddd;padding-bottom:6px}code{background:#f3f4f6;padding:2px 4px}table{border-collapse:collapse;width:100%}th,td{border:1px solid #ccc;padding:6px 8px}img{max-width:100%}</style></head><body>${renderMdPreview($("inp-edit-md").value)}</body></html>`);
    win.document.close();
    win.focus();
    win.print();
  });

  $("btn-promote-blog").addEventListener("click", async () => {
    if (!STATE.activeDocId) return;
    const track = $("sel-promote-track").value || "engineering";
    const res = await apiJson(`/api/one/docs/${encodeURIComponent(STATE.activeDocId)}/to-blog`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ track, status: "draft", title: $("inp-edit-title").value.trim() })
    });
    if (!res.ok) {
      showToast((res.data && res.data.error && res.data.error.message) || "Sign in on openAW to promote docs to Blog Studio.");
      return;
    }
    const b = res.data.blog;
    showToast(`Sent "${b.title}" to Blog Studio (${b.track_label} track). Open /blogs to schedule.`);
    await loadWorkspace();
  });

  // ── Sheets (Excel Parity: Multi-Tabs, Styles, Undo/Redo, TSV, SVG Charts, .xlsx) ──
  function ensureSheetTabs(sh) {
    if (!sh) return [];
    if (!Array.isArray(sh.tabs) || !sh.tabs.length) {
      sh.tabs = [{
        id: "tab_1",
        name: "Sheet1",
        rows: Number(sh.rows) || 14,
        cols: Number(sh.cols) || 7,
        cells: sh.cells || {},
        styles: sh.styles || {}
      }];
    }
    STATE.activeTabIdx = Math.max(0, Math.min(sh.tabs.length - 1, STATE.activeTabIdx));
    return sh.tabs;
  }

  function getActiveTab() {
    if (!STATE.activeSheet) return null;
    const tabs = ensureSheetTabs(STATE.activeSheet);
    return tabs[STATE.activeTabIdx] || tabs[0];
  }

  function mirrorPrimaryTab() {
    if (!STATE.activeSheet) return;
    const tabs = ensureSheetTabs(STATE.activeSheet);
    STATE.activeSheet.rows = tabs[0].rows;
    STATE.activeSheet.cols = tabs[0].cols;
    STATE.activeSheet.cells = tabs[0].cells;
    STATE.activeSheet.styles = tabs[0].styles;
  }

  function pushUndoSnapshot() {
    if (!STATE.activeSheet) return;
    const tabs = ensureSheetTabs(STATE.activeSheet);
    STATE.undoStack.push(JSON.stringify({ tabs, activeTabIdx: STATE.activeTabIdx }));
    if (STATE.undoStack.length > 50) STATE.undoStack.shift();
    STATE.redoStack = [];
    updateUndoButtons();
  }

  function updateUndoButtons() {
    const hasSheet = Boolean(STATE.activeSheet);
    $("btn-sh-undo").disabled = !hasSheet || STATE.undoStack.length === 0;
    $("btn-sh-redo").disabled = !hasSheet || STATE.redoStack.length === 0;
  }

  function doSheetUndo() {
    if (!STATE.activeSheet || !STATE.undoStack.length) return;
    const tabs = ensureSheetTabs(STATE.activeSheet);
    STATE.redoStack.push(JSON.stringify({ tabs, activeTabIdx: STATE.activeTabIdx }));
    const snap = JSON.parse(STATE.undoStack.pop());
    STATE.activeSheet.tabs = snap.tabs;
    STATE.activeTabIdx = snap.activeTabIdx || 0;
    mirrorPrimaryTab();
    renderSheetGrid();
    updateUndoButtons();
  }

  function doSheetRedo() {
    if (!STATE.activeSheet || !STATE.redoStack.length) return;
    const tabs = ensureSheetTabs(STATE.activeSheet);
    STATE.undoStack.push(JSON.stringify({ tabs, activeTabIdx: STATE.activeTabIdx }));
    const snap = JSON.parse(STATE.redoStack.pop());
    STATE.activeSheet.tabs = snap.tabs;
    STATE.activeTabIdx = snap.activeTabIdx || 0;
    mirrorPrimaryTab();
    renderSheetGrid();
    updateUndoButtons();
  }

  function getSelectedRangeRefs() {
    const a = parseRef(STATE.rangeAnchor || STATE.selectedCell);
    const b = parseRef(STATE.rangeEnd || STATE.selectedCell);
    if (!a || !b) return [STATE.selectedCell];
    return expandRangeMatrix(STATE.rangeAnchor || STATE.selectedCell, STATE.rangeEnd || STATE.selectedCell).flat();
  }

  function getSelectedRangeLabel() {
    const a = STATE.rangeAnchor || STATE.selectedCell;
    const b = STATE.rangeEnd || STATE.selectedCell;
    return a === b ? a : `${a}:${b}`;
  }

  function formatCellDisplay(val, style) {
    if (val === "" || val === null || val === undefined) return "";
    if (typeof val === "boolean") return val ? "TRUE" : "FALSE";
    if (typeof val === "number" && Number.isFinite(val)) {
      const fmt = style && style.fmt;
      if (fmt === "currency") {
        const sign = val < 0 ? "-" : "";
        return `${sign}$${Math.abs(val).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
      }
      if (fmt === "percent") return `${(val * 100).toFixed(1)}%`;
      if (fmt === "number") return val.toLocaleString("en-US", { maximumFractionDigits: 4 });
    }
    return String(val);
  }

  function renderSheetsList() {
    const el = $("out-sheets");
    if (!STATE.sheets.length) {
      el.innerHTML = `<div class="one-item">No spreadsheets in s/${esc(STATE.project)} yet. Create one above or import .xlsx.</div>`;
      return;
    }
    el.innerHTML = STATE.sheets
      .map(
        (s) => `
      <button type="button" class="one-item clickable${STATE.activeSheet && STATE.activeSheet.id === s.id ? " selected" : ""}" data-sheet-id="${esc(s.id)}">
        <div class="one-item-title">${esc(s.icon || "▦")} ${esc(s.title)}</div>
        <div class="one-item-meta"><span class="one-pill one-pill-ok">${esc(s.tab_count || 1)} tab${(s.tab_count || 1) === 1 ? "" : "s"}</span> ${esc(s.cell_count || 0)} cells · ${esc(s.description || "")}</div>
      </button>`
      )
      .join("");
    el.querySelectorAll("[data-sheet-id]").forEach((btn) => {
      btn.addEventListener("click", () => openSheet(btn.dataset.sheetId));
    });
  }

  async function openSheet(sheetId) {
    const res = await apiJson(`/api/one/sheets/${encodeURIComponent(sheetId)}`);
    if (!res.ok || !res.data || !res.data.sheet) {
      showToast("Unable to load spreadsheet.");
      return;
    }
    STATE.activeSheet = res.data.sheet;
    STATE.activeTabIdx = 0;
    STATE.selectedCell = "A1";
    STATE.rangeAnchor = "A1";
    STATE.rangeEnd = "A1";
    STATE.undoStack = [];
    STATE.redoStack = [];
    setSaveState("sheet", "saved");
    renderSheetsList();
    renderSheetGrid();
    updateUndoButtons();
  }

  function renderSheetChart(tab, evaluated) {
    const card = $("sheet-chart-panel");
    if (!STATE.chartOpen || !tab) { card.hidden = true; return; }
    card.hidden = false;

    // Gather series from selected range (or auto-detect first 2 columns with numeric values)
    let a = STATE.rangeAnchor || STATE.selectedCell;
    let b = STATE.rangeEnd || STATE.selectedCell;
    if (a === b) {
      // Auto-select occupied label + last numeric column rows 2..min(rows,12)
      let lastRow = 2;
      let numCol = 1;
      for (let r = 2; r <= Math.min(tab.rows, 20); r++) {
        for (let c = 1; c < Math.min(tab.cols, 12); c++) {
          const ref = `${colLetters(c)}${r}`;
          if (typeof evaluated[ref] === "number" && Number.isFinite(evaluated[ref])) {
            lastRow = Math.max(lastRow, r);
            numCol = c;
          }
        }
      }
      a = `A2`;
      b = `${colLetters(numCol)}${lastRow}`;
    }

    const mat = expandRangeMatrix(a, b);
    const points = [];
    for (const row of mat) {
      if (!row.length) continue;
      if (row.length === 1) {
        const v = evaluated[row[0]];
        const n = toNumStrict(v);
        if (Number.isFinite(n)) points.push({ label: row[0], value: n });
      } else {
        const lbl = String(evaluated[row[0]] ?? row[0]).slice(0, 18);
        // Find last numeric value in the row
        let val = NaN;
        for (let ci = row.length - 1; ci >= 1; ci--) {
          const n = toNumStrict(evaluated[row[ci]]);
          if (Number.isFinite(n)) { val = n; break; }
        }
        if (Number.isFinite(val)) points.push({ label: lbl || row[0], value: val });
      }
    }

    $("sheet-chart-range").textContent = `${a}:${b}`;
    const box = $("sheet-chart-svg");
    if (!points.length) {
      box.innerHTML = `<div class="one-muted" style="padding:12px">Select a range with labels and numbers (Shift+Click) to render an Obsidian chart.</div>`;
      return;
    }

    const W = 640, H = 220, padL = 56, padR = 18, padT = 18, padB = 40;
    const plotW = W - padL - padR, plotH = H - padT - padB;
    const vals = points.map((p) => p.value);
    const minV = Math.min(0, ...vals);
    const maxV = Math.max(1, ...vals);
    const span = maxV - minV || 1;
    const yFor = (v) => padT + plotH - ((v - minV) / span) * plotH;
    const zeroY = yFor(0);

    const cs = getComputedStyle(document.documentElement);
    const cBg = (cs.getPropertyValue("--bg") || "#07080b").trim() || "#07080b";
    const cGrid = (cs.getPropertyValue("--border") || "rgba(255,255,255,0.12)").trim() || "#202532";
    const cMuted = (cs.getPropertyValue("--muted") || "#94a3b8").trim() || "#94a3b8";
    const cAccent = (cs.getPropertyValue("--accent") || "#38bdf8").trim() || "#38bdf8";
    const cOk = (cs.getPropertyValue("--ok") || "#34d399").trim() || "#34d399";
    const cBad = (cs.getPropertyValue("--bad") || "#f87171").trim() || "#f87171";

    let gridSvg = "";
    for (let t = 0; t <= 4; t++) {
      const v = minV + (span * t) / 4;
      const y = yFor(v).toFixed(1);
      const lbl = Math.abs(v) >= 1000 ? `${(v / 1000).toFixed(1)}k` : String(Math.round(v * 10) / 10);
      gridSvg += `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="${esc(cGrid)}" stroke-width="1"/>`;
      gridSvg += `<text x="${padL - 8}" y="${Number(y) + 4}" text-anchor="end" fill="${esc(cMuted)}" font-size="10" font-family="JetBrains Mono, monospace">${esc(lbl)}</text>`;
    }

    let bodySvg = "";
    const step = plotW / points.length;
    if (STATE.chartType === "line") {
      const coords = points.map((p, i) => {
        const x = padL + step * i + step / 2;
        const y = yFor(p.value);
        return { x, y, p };
      });
      const poly = coords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ");
      bodySvg += `<polyline fill="none" stroke="${esc(cAccent)}" stroke-width="2.2" points="${poly}"/>`;
      for (const c of coords) {
        bodySvg += `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="4" fill="${esc(cOk)}" stroke="${esc(cBg)}" stroke-width="1.5"><title>${esc(c.p.label)}: ${esc(c.p.value)}</title></circle>`;
      }
    } else {
      const barW = Math.max(8, Math.min(48, step * 0.62));
      points.forEach((p, i) => {
        const x = padL + step * i + (step - barW) / 2;
        const y = yFor(Math.max(0, p.value));
        const h = Math.max(2, Math.abs(yFor(p.value) - zeroY));
        const fill = p.value >= 0 ? cAccent : cBad;
        bodySvg += `<rect x="${x.toFixed(1)}" y="${(p.value >= 0 ? y : zeroY).toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="3" fill="${esc(fill)}" fill-opacity="0.88"><title>${esc(p.label)}: ${esc(p.value)}</title></rect>`;
      });
    }

    let xLabels = "";
    points.forEach((p, i) => {
      const x = padL + step * i + step / 2;
      const shortLbl = p.label.length > 10 ? p.label.slice(0, 9) + "…" : p.label;
      xLabels += `<text x="${x.toFixed(1)}" y="${H - 12}" text-anchor="middle" fill="${esc(cMuted)}" font-size="10" font-family="JetBrains Mono, monospace">${esc(shortLbl)}</text>`;
    });

    box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Spreadsheet data chart"><rect width="${W}" height="${H}" fill="${esc(cBg)}"/>${gridSvg}${bodySvg}${xLabels}</svg>`;
  }

  function renderSheetTabsBar() {
    const sh = STATE.activeSheet;
    const listEl = $("sheet-tabs-list");
    if (!sh) {
      listEl.innerHTML = "";
      $("btn-tab-add").disabled = true;
      $("btn-tab-rename").disabled = true;
      $("btn-tab-del").disabled = true;
      return;
    }
    const tabs = ensureSheetTabs(sh);
    $("btn-tab-add").disabled = tabs.length >= 12;
    $("btn-tab-rename").disabled = false;
    $("btn-tab-del").disabled = tabs.length <= 1;
    listEl.innerHTML = tabs
      .map((t, idx) => `<button type="button" class="one-sheet-tab${idx === STATE.activeTabIdx ? " active" : ""}" data-sheet-tab="${idx}">${esc(t.name)}</button>`)
      .join("");
    listEl.querySelectorAll("[data-sheet-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        STATE.activeTabIdx = Number(btn.dataset.sheetTab);
        STATE.selectedCell = "A1";
        STATE.rangeAnchor = "A1";
        STATE.rangeEnd = "A1";
        renderSheetGrid();
      });
    });
  }

  function renderSheetGrid() {
    const sh = STATE.activeSheet;
    const enabled = Boolean(sh);
    for (const id of [
      "btn-sheet-add-row", "btn-sheet-add-col", "btn-sheet-save", "inp-formula", "btn-formula-apply",
      "btn-sh-bold", "btn-sh-curr", "btn-sh-pct", "sel-sh-fill", "btn-sh-copy", "btn-sh-paste", "btn-sh-chart"
    ]) {
      if ($(id)) $(id).disabled = !enabled;
    }
    document.querySelectorAll("[data-sh-align]").forEach((b) => { b.disabled = !enabled; });
    updateUndoButtons();
    renderSheetTabsBar();

    if (!sh) {
      $("sheet-title-heading").textContent = "Select or Create a Workbook";
      $("sheet-meta").textContent = "30 Excel-compatible formulas, multi-tabs, styles, charts, TSV copy/paste & native .xlsx.";
      $("btn-sheet-xlsx").hidden = true;
      $("btn-sheet-csv").hidden = true;
      $("btn-sheet-xls").hidden = true;
      $("sheet-chart-panel").hidden = true;
      $("out-sheet-grid").innerHTML = `<div style="padding:16px" class="one-muted">No active workbook.</div>`;
      return;
    }

    const tabs = ensureSheetTabs(sh);
    const tab = getActiveTab();
    const extraSheets = {};
    for (const t of tabs) extraSheets[String(t.name || "Sheet1").trim().toLowerCase()] = t.cells || {};
    const evaluated = evalAllCells(tab.cells || {}, extraSheets);

    $("sheet-title-heading").textContent = `${sh.icon || "▦"} ${sh.title}`;
    $("sheet-meta").textContent = `${sh.description || "AitherOne Sheets"} · Tab: ${tab.name} (${tabs.length} tabs) · Updated by @${sh.updated_by || sh.owner_id}`;
    $("btn-sheet-xlsx").href = `/api/one/sheets/${encodeURIComponent(sh.id)}/export/xlsx`;
    $("btn-sheet-xlsx").hidden = false;
    $("btn-sheet-csv").href = `/api/one/sheets/${encodeURIComponent(sh.id)}/export/csv?tab=${STATE.activeTabIdx}`;
    $("btn-sheet-csv").hidden = false;
    $("btn-sheet-xls").href = `/api/one/sheets/${encodeURIComponent(sh.id)}/export/xls?tab=${STATE.activeTabIdx}`;
    $("btn-sheet-xls").hidden = false;

    const cols = Math.max(2, Math.min(26, Number(tab.cols) || 8));
    const rows = Math.max(4, Math.min(100, Number(tab.rows) || 14));
    const rangeSet = new Set(getSelectedRangeRefs());

    let html = `<table class="one-sheet-table"><thead><tr><th class="row-hdr">#</th>`;
    for (let c = 0; c < cols; c++) html += `<th>${colLetters(c)}</th>`;
    html += `</tr></thead><tbody>`;
    for (let r = 1; r <= rows; r++) {
      html += `<tr><td class="row-num">${r}</td>`;
      for (let c = 0; c < cols; c++) {
        const ref = `${colLetters(c)}${r}`;
        const raw = (tab.cells && tab.cells[ref]) || "";
        const st = (tab.styles && tab.styles[ref]) || {};
        const val = evaluated[ref] ?? "";
        const disp = formatCellDisplay(val, st);
        const isFormula = String(raw).startsWith("=");
        const isErr = typeof val === "string" && val.startsWith("#");
        const isNum = typeof val === "number";
        const cls = [
          "sheet-cell",
          isNum ? "is-num" : "",
          isFormula ? "is-formula" : "",
          isErr ? "is-err" : "",
          st.bold ? "is-bold" : "",
          st.align ? `align-${st.align}` : "",
          st.bg ? `bg-${st.bg}` : "",
          rangeSet.size > 1 && rangeSet.has(ref) ? "in-range" : "",
          STATE.selectedCell === ref ? "selected" : ""
        ].filter(Boolean).join(" ");
        html += `<td class="${cls}" data-cell-ref="${ref}" title="${esc(raw || ref)}">${esc(disp)}</td>`;
      }
      html += `</tr>`;
    }
    html += `</tbody></table>`;
    $("out-sheet-grid").innerHTML = html;

    $("sheet-cell-ref").textContent = getSelectedRangeLabel();
    $("inp-formula").value = (tab.cells && tab.cells[STATE.selectedCell]) || "";

    // Sync style toolbar active indicators for primary selected cell
    const curStyle = (tab.styles && tab.styles[STATE.selectedCell]) || {};
    $("btn-sh-bold").classList.toggle("active", Boolean(curStyle.bold));
    $("btn-sh-curr").classList.toggle("active", curStyle.fmt === "currency");
    $("btn-sh-pct").classList.toggle("active", curStyle.fmt === "percent");
    $("sel-sh-fill").value = curStyle.bg || "";
    document.querySelectorAll("[data-sh-align]").forEach((b) => {
      b.classList.toggle("active", curStyle.align === b.dataset.shAlign);
    });

    $("out-sheet-grid").querySelectorAll("[data-cell-ref]").forEach((td) => {
      td.addEventListener("click", (ev) => {
        const ref = td.dataset.cellRef;
        if (ev.shiftKey) {
          STATE.rangeEnd = ref;
          STATE.selectedCell = ref;
        } else {
          STATE.selectedCell = ref;
          STATE.rangeAnchor = ref;
          STATE.rangeEnd = ref;
        }
        renderSheetGrid();
        $("out-sheet-grid").focus({ preventScroll: true });
      });
      td.addEventListener("dblclick", () => {
        STATE.selectedCell = td.dataset.cellRef;
        STATE.rangeAnchor = td.dataset.cellRef;
        STATE.rangeEnd = td.dataset.cellRef;
        $("inp-formula").focus();
        $("inp-formula").select();
      });
    });

    renderSheetChart(tab, evaluated);
  }

  function applyFormulaCell() {
    const tab = getActiveTab();
    if (!tab) return;
    pushUndoSnapshot();
    const ref = STATE.selectedCell;
    const val = $("inp-formula").value;
    tab.cells = tab.cells || {};
    if (val === "") delete tab.cells[ref];
    else tab.cells[ref] = val;
    mirrorPrimaryTab();
    setSaveState("sheet", "dirty");
    renderSheetGrid();
  }

  function applyStyleToSelection(mutator) {
    const tab = getActiveTab();
    if (!tab) return;
    pushUndoSnapshot();
    tab.styles = tab.styles || {};
    for (const ref of getSelectedRangeRefs()) {
      const cur = { ...(tab.styles[ref] || {}) };
      mutator(cur);
      if (Object.keys(cur).length) tab.styles[ref] = cur;
      else delete tab.styles[ref];
    }
    mirrorPrimaryTab();
    setSaveState("sheet", "dirty");
    renderSheetGrid();
  }

  $("btn-sh-undo").addEventListener("click", doSheetUndo);
  $("btn-sh-redo").addEventListener("click", doSheetRedo);
  $("btn-sh-bold").addEventListener("click", () => {
    const tab = getActiveTab();
    const cur = tab && tab.styles && tab.styles[STATE.selectedCell];
    const next = !(cur && cur.bold);
    applyStyleToSelection((s) => { if (next) s.bold = true; else delete s.bold; });
  });
  $("btn-sh-curr").addEventListener("click", () => {
    const tab = getActiveTab();
    const cur = tab && tab.styles && tab.styles[STATE.selectedCell];
    const next = cur && cur.fmt === "currency" ? "" : "currency";
    applyStyleToSelection((s) => { if (next) s.fmt = next; else delete s.fmt; });
  });
  $("btn-sh-pct").addEventListener("click", () => {
    const tab = getActiveTab();
    const cur = tab && tab.styles && tab.styles[STATE.selectedCell];
    const next = cur && cur.fmt === "percent" ? "" : "percent";
    applyStyleToSelection((s) => { if (next) s.fmt = next; else delete s.fmt; });
  });
  document.querySelectorAll("[data-sh-align]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const align = btn.dataset.shAlign;
      applyStyleToSelection((s) => { s.align = align; });
    });
  });
  $("sel-sh-fill").addEventListener("change", () => {
    const bg = $("sel-sh-fill").value;
    applyStyleToSelection((s) => { if (bg) s.bg = bg; else delete s.bg; });
  });

  // TSV Range Copy & Paste
  function buildSelectionTsv() {
    const tab = getActiveTab();
    if (!tab) return "";
    const extraSheets = {};
    for (const t of ensureSheetTabs(STATE.activeSheet)) extraSheets[String(t.name).trim().toLowerCase()] = t.cells || {};
    const evaluated = evalAllCells(tab.cells || {}, extraSheets);
    const mat = expandRangeMatrix(STATE.rangeAnchor || STATE.selectedCell, STATE.rangeEnd || STATE.selectedCell);
    return mat.map((row) => row.map((ref) => String(evaluated[ref] ?? "")).join("\t")).join("\n");
  }

  function pasteTsvAtSelection(rawText) {
    const tab = getActiveTab();
    if (!tab || !rawText) return;
    const start = parseRef(STATE.selectedCell);
    if (!start) return;
    pushUndoSnapshot();
    tab.cells = tab.cells || {};
    const lines = String(rawText).replace(/\r\n/g, "\n").replace(/\n$/, "").split("\n");
    let maxR = tab.rows, maxC = tab.cols, pasted = 0;
    lines.slice(0, 60).forEach((ln, rOff) => {
      const cols = ln.includes("\t") ? ln.split("\t") : [ln];
      cols.slice(0, 26).forEach((val, cOff) => {
        const r = start.row + rOff;
        const c = start.col + cOff;
        if (r > 100 || c >= 26) return;
        const ref = `${colLetters(c)}${r}`;
        const clean = val.trim();
        if (clean === "") delete tab.cells[ref];
        else tab.cells[ref] = clean;
        maxR = Math.max(maxR, Math.min(100, r + 1));
        maxC = Math.max(maxC, Math.min(26, c + 1));
        pasted++;
      });
    });
    tab.rows = maxR;
    tab.cols = maxC;
    mirrorPrimaryTab();
    renderSheetGrid();
    showToast(`Pasted ${pasted} cell${pasted === 1 ? "" : "s"} starting at ${STATE.selectedCell}.`);
  }

  $("btn-sh-copy").addEventListener("click", async () => {
    const tsv = buildSelectionTsv();
    if (!tsv) return;
    try {
      await navigator.clipboard.writeText(tsv);
      showToast(`Copied ${getSelectedRangeLabel()} as TSV.`);
    } catch {
      await askInputModal({
        title: "Copy TSV Range",
        message: "Clipboard access was blocked. Copy the TSV range below:",
        defaultValue: tsv,
        confirmLabel: "Done",
        multiline: true,
      });
    }
  });

  $("btn-sh-paste").addEventListener("click", async () => {
    let text = "";
    try {
      text = await navigator.clipboard.readText();
    } catch {
      text = (await askInputModal({
        title: "Paste TSV Rows",
        message: "Paste tab-separated rows from Excel/Sheets:",
        placeholder: "Col A\tCol B",
        confirmLabel: "Paste",
        multiline: true,
      })) || "";
    }
    if (text) pasteTsvAtSelection(text);
  });

  $("out-sheet-grid").addEventListener("keydown", (e) => {
    if (!STATE.activeSheet) return;
    const cur = parseRef(STATE.selectedCell);
    const tab = getActiveTab();
    if (!cur || !tab) return;
    if ((e.ctrlKey || e.metaKey) && !e.altKey) {
      const k = e.key.toLowerCase();
      if (k === "z" && !e.shiftKey) { e.preventDefault(); doSheetUndo(); return; }
      if (k === "y" || (k === "z" && e.shiftKey)) { e.preventDefault(); doSheetRedo(); return; }
      if (k === "c") {
        e.preventDefault();
        const tsv = buildSelectionTsv();
        if (navigator.clipboard && tsv) navigator.clipboard.writeText(tsv).then(() => showToast(`Copied ${getSelectedRangeLabel()} as TSV.`)).catch(() => {});
        return;
      }
      if (k === "s") { e.preventDefault(); $("btn-sheet-save").click(); return; }
    }
    let nr = cur.row, nc = cur.col;
    if (e.key === "ArrowUp") nr = Math.max(1, cur.row - 1);
    else if (e.key === "ArrowDown" || e.key === "Enter") nr = Math.min(tab.rows, cur.row + 1);
    else if (e.key === "ArrowLeft") nc = Math.max(0, cur.col - 1);
    else if (e.key === "ArrowRight" || e.key === "Tab") nc = Math.min(tab.cols - 1, cur.col + 1);
    else if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      pushUndoSnapshot();
      for (const ref of getSelectedRangeRefs()) delete tab.cells[ref];
      mirrorPrimaryTab();
      renderSheetGrid();
      return;
    } else return;

    e.preventDefault();
    const nextRef = `${colLetters(nc)}${nr}`;
    STATE.selectedCell = nextRef;
    if (e.shiftKey && e.key.startsWith("Arrow")) STATE.rangeEnd = nextRef;
    else { STATE.rangeAnchor = nextRef; STATE.rangeEnd = nextRef; }
    renderSheetGrid();
  });

  $("out-sheet-grid").addEventListener("paste", (e) => {
    if (!STATE.activeSheet) return;
    const text = (e.clipboardData || window.clipboardData)?.getData("text");
    if (text) {
      e.preventDefault();
      pasteTsvAtSelection(text);
    }
  });

  // Chart toggle & type switch
  $("btn-sh-chart").addEventListener("click", () => {
    STATE.chartOpen = !STATE.chartOpen;
    $("btn-sh-chart").classList.toggle("active", STATE.chartOpen);
    renderSheetGrid();
  });
  $("btn-chart-close").addEventListener("click", () => {
    STATE.chartOpen = false;
    $("btn-sh-chart").classList.remove("active");
    $("sheet-chart-panel").hidden = true;
  });
  document.querySelectorAll("[data-chart-type]").forEach((btn) => {
    btn.addEventListener("click", () => {
      STATE.chartType = btn.dataset.chartType || "bar";
      document.querySelectorAll("[data-chart-type]").forEach((b) => b.classList.toggle("active", b === btn));
      renderSheetGrid();
    });
  });

  // Multi-tab workbook controls
  $("btn-tab-add").addEventListener("click", () => {
    if (!STATE.activeSheet) return;
    const tabs = ensureSheetTabs(STATE.activeSheet);
    if (tabs.length >= 12) return;
    pushUndoSnapshot();
    const num = tabs.length + 1;
    tabs.push({ id: `tab_${Date.now()}`, name: `Sheet${num}`, rows: 14, cols: 7, cells: {}, styles: {} });
    STATE.activeTabIdx = tabs.length - 1;
    STATE.selectedCell = "A1";
    STATE.rangeAnchor = "A1";
    STATE.rangeEnd = "A1";
    renderSheetGrid();
  });
  $("btn-tab-rename").addEventListener("click", async () => {
    const tab = getActiveTab();
    if (!tab) return;
    const next = await askInputModal({
      title: "Rename Worksheet Tab",
      message: "Enter worksheet tab name:",
      defaultValue: tab.name,
      confirmLabel: "Rename",
    });
    if (!next || !next.trim()) return;
    pushUndoSnapshot();
    tab.name = next.replace(/[\\/?*[\]:]/g, " ").trim().slice(0, 31) || tab.name;
    renderSheetGrid();
  });
  $("btn-tab-del").addEventListener("click", () => {
    if (!STATE.activeSheet) return;
    const tabs = ensureSheetTabs(STATE.activeSheet);
    if (tabs.length <= 1) return;
    pushUndoSnapshot();
    tabs.splice(STATE.activeTabIdx, 1);
    STATE.activeTabIdx = Math.max(0, STATE.activeTabIdx - 1);
    mirrorPrimaryTab();
    renderSheetGrid();
  });

  $("btn-formula-apply").addEventListener("click", applyFormulaCell);
  $("inp-formula").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); applyFormulaCell(); }
  });
  $("btn-sheet-add-row").addEventListener("click", () => {
    const tab = getActiveTab();
    if (!tab) return;
    pushUndoSnapshot();
    tab.rows = Math.min(100, Number(tab.rows || 14) + 4);
    mirrorPrimaryTab();
    renderSheetGrid();
  });
  $("btn-sheet-add-col").addEventListener("click", () => {
    const tab = getActiveTab();
    if (!tab) return;
    pushUndoSnapshot();
    tab.cols = Math.min(26, Number(tab.cols || 7) + 2);
    mirrorPrimaryTab();
    renderSheetGrid();
  });

  $("inp-sheet-csv").addEventListener("change", async (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = "";
    const tab = getActiveTab();
    if (!file || !tab) return;
    pushUndoSnapshot();
    const text = await file.text();
    const lines = text.replace(/\r\n/g, "\n").split("\n").filter((l) => l.length > 0);
    const nextCells = {};
    let maxCols = tab.cols || 7;
    lines.slice(0, 60).forEach((ln, rIdx) => {
      const cols = ln.includes("\t") ? ln.split("\t") : ln.split(",");
      maxCols = Math.max(maxCols, Math.min(26, cols.length));
      cols.slice(0, 26).forEach((raw, cIdx) => {
        const clean = raw.trim().replace(/^"(.*)"$/, "$1").replace(/""/g, '"');
        if (clean !== "") nextCells[`${colLetters(cIdx)}${rIdx + 1}`] = clean;
      });
    });
    tab.cells = nextCells;
    tab.rows = Math.max(tab.rows || 14, Math.min(100, lines.length + 2));
    tab.cols = maxCols;
    mirrorPrimaryTab();
    renderSheetGrid();
    showToast(`Imported ${lines.length} CSV rows into "${tab.name}". Click Save Sheet to persist.`);
  });

  $("inp-sheet-xlsx").addEventListener("change", async (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = "";
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    fd.append("project", STATE.project);
    const res = await apiJson(`/api/one/sheets/import/xlsx?project=${encodeURIComponent(STATE.project)}`, { method: "POST", body: fd });
    if (!res.ok || !res.data || !res.data.sheet) {
      showToast((res.data && res.data.error && res.data.error.message) || "Sign in on openAW to import .xlsx workbooks.");
      return;
    }
    STATE.activeSheet = res.data.sheet;
    STATE.activeTabIdx = 0;
    showToast(`Imported Excel workbook "${res.data.sheet.title}" (${res.data.tab_count || 1} tabs).`);
    await loadWorkspace();
    renderSheetGrid();
  });

  $("btn-sheet-save").addEventListener("click", async () => {
    if (!STATE.activeSheet) return;
    const sh = STATE.activeSheet;
    const btn = $("btn-sheet-save");
    btn.disabled = true;
    btn.textContent = "Saving…";
    setSaveState("sheet", "saving");
    try {
      const tabs = ensureSheetTabs(sh).map(({ id, name, rows, cols, cells, styles }) => ({ id, name, rows, cols, cells, styles }));
      const res = await apiJson(`/api/one/sheets/${encodeURIComponent(sh.id)}`, {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          title: sh.title,
          description: sh.description,
          rows: tabs[0].rows,
          cols: tabs[0].cols,
          cells: tabs[0].cells,
          styles: tabs[0].styles,
          tabs
        })
      });
      if (!res.ok) {
        setSaveState("sheet", "dirty");
        showToast((res.data && res.data.error && res.data.error.message) || "Sign in on openAW to save spreadsheets.", "warn");
        return;
      }
      STATE.activeSheet = res.data.sheet;
      setSaveState("sheet", "saved");
      renderSheetsList();
      renderSheetGrid();
      showToast(`Saved workbook "${sh.title}" (${tabs.length} tab${tabs.length === 1 ? "" : "s"}).`, "ok");
    } finally {
      btn.disabled = !STATE.activeSheet;
      btn.textContent = "Save Sheet";
    }
  });

  // ── Slides (PowerPoint Parity: 6 Layouts, Media, Reorder, Presenter Timer, .pptx) ──
  function normalizeLayout(raw, idx = 0) {
    const s = String(raw || "").trim().toLowerCase();
    if (s === "two-col" || s === "two-column") return "two-column";
    if (s === "metric" || s === "metrics") return "metrics";
    if (s === "title" || s === "bullets" || s === "image-right" || s === "code") return s;
    return idx === 0 ? "title" : "bullets";
  }

  function renderDecksList() {
    const el = $("out-decks");
    if (!STATE.decks.length) {
      el.innerHTML = `<div class="one-item">No slide decks in s/${esc(STATE.project)} yet.</div>`;
      return;
    }
    el.innerHTML = STATE.decks
      .map(
        (d) => `
      <button type="button" class="one-item clickable${STATE.activeDeck && STATE.activeDeck.id === d.id ? " selected" : ""}" data-deck-id="${esc(d.id)}">
        <div class="one-item-title">▤ ${esc(d.title)}</div>
        <div class="one-item-meta"><span class="one-pill one-pill-ok">${esc(d.slide_count || 0)} slides</span> ${esc(d.theme || "obsidian")}</div>
      </button>`
      )
      .join("");
    el.querySelectorAll("[data-deck-id]").forEach((btn) => {
      btn.addEventListener("click", () => openDeck(btn.dataset.deckId));
    });
  }

  async function openDeck(deckId) {
    const res = await apiJson(`/api/one/slides/${encodeURIComponent(deckId)}`);
    if (!res.ok || !res.data || !res.data.deck) {
      showToast("Unable to load presentation.");
      return;
    }
    STATE.activeDeck = res.data.deck;
    STATE.activeSlideIdx = 0;
    setSaveState("deck", "saved");
    renderDecksList();
    renderSlideEditor();
  }

  function renderSlideMarkup(deck, slide, idx) {
    const layout = normalizeLayout(slide.layout, idx);
    const bullets = Array.isArray(slide.bullets) ? slide.bullets : [];
    let body = "";
    if (layout === "code") {
      const code = slide.code || bullets.join("\n") || "// Add code snippet below";
      body = `<pre class="one-slide-code"><code>${esc(code)}</code></pre>`;
    } else if (layout === "metrics") {
      body = `<div class="one-slide-metrics">${bullets
        .map((b) => {
          const parts = b.includes("|") ? b.split("|") : b.includes("—") ? b.split("—") : [b, ""];
          return `<div class="one-slide-metric-card"><div class="one-slide-metric-val">${esc(parts[0].trim())}</div>${parts.length > 1 ? `<div class="one-slide-metric-cap">${esc(parts.slice(1).join(" ").trim())}</div>` : ""}</div>`;
        })
        .join("")}</div>`;
    } else if (layout === "image-right") {
      const imgUrl = slide.image_url ? safeUrl(slide.image_url) : "";
      const imgEl = imgUrl && imgUrl !== "#"
        ? `<img src="${esc(imgUrl)}" alt="${esc(slide.title || "Slide image")}">`
        : `<span class="one-muted-mono">Upload image below</span>`;
      body = `<div class="one-slide-split-img"><ul class="one-slide-bullets">${bullets.map((b) => `<li>${esc(b)}</li>`).join("")}</ul><div class="one-slide-img-box">${imgEl}</div></div>`;
    } else if (layout === "two-column") {
      body = `<ul class="one-slide-bullets two-column">${bullets.map((b) => `<li>${esc(b)}</li>`).join("")}</ul>`;
    } else if (bullets.length) {
      body = `<ul class="one-slide-bullets">${bullets.map((b) => `<li>${esc(b)}</li>`).join("")}</ul>`;
    }

    return `<div class="one-slide-wrap layout-${esc(layout)}">
      <div class="one-slide-kicker">${esc(deck.title)} · Slide ${idx + 1} / ${deck.slides.length}</div>
      <div class="one-slide-title">${esc(slide.title || `Slide ${idx + 1}`)}</div>
      ${slide.subtitle ? `<div class="one-slide-sub">${esc(slide.subtitle)}</div>` : ""}
      ${body}
    </div>`;
  }

  function renderSlideEditor() {
    const deck = STATE.activeDeck;
    const enabled = Boolean(deck);
    for (const id of [
      "btn-slide-add", "sel-deck-theme", "btn-slide-present", "btn-deck-save",
      "inp-slide-title", "sel-slide-layout", "inp-slide-sub", "inp-slide-bullets",
      "inp-slide-code", "inp-slide-img", "inp-slide-img-file", "inp-slide-notes",
      "btn-slide-dup", "btn-slide-del"
    ]) {
      if ($(id)) $(id).disabled = !enabled;
    }
    if (!deck) {
      $("deck-heading").textContent = "Select or Create a Presentation";
      $("btn-deck-export").hidden = true;
      $("btn-deck-pptx").hidden = true;
      $("btn-slide-up").disabled = true;
      $("btn-slide-down").disabled = true;
      $("out-slide-thumbs").innerHTML = "";
      $("slide-stage").innerHTML = `<div class="one-muted">No active presentation deck.</div>`;
      return;
    }
    if (!Array.isArray(deck.slides) || !deck.slides.length) {
      deck.slides = [{ id: "s1", layout: "title", title: deck.title, subtitle: "", bullets: [], image_url: "", code: "", notes: "" }];
    }
    STATE.activeSlideIdx = Math.max(0, Math.min(deck.slides.length - 1, STATE.activeSlideIdx));
    const slide = deck.slides[STATE.activeSlideIdx];
    const layout = normalizeLayout(slide.layout, STATE.activeSlideIdx);
    slide.layout = layout;

    $("deck-heading").textContent = `▤ ${deck.title}`;
    $("deck-meta").textContent = `${deck.slides.length} slides · Theme: ${deck.theme} · Updated by @${deck.updated_by || deck.owner_id}`;
    $("sel-deck-theme").value = deck.theme || "obsidian";
    $("btn-deck-pptx").href = `/api/one/slides/${encodeURIComponent(deck.id)}/export/pptx`;
    $("btn-deck-pptx").hidden = false;
    $("btn-deck-export").href = `/api/one/slides/${encodeURIComponent(deck.id)}/export/html`;
    $("btn-deck-export").hidden = false;
    $("btn-slide-up").disabled = STATE.activeSlideIdx <= 0;
    $("btn-slide-down").disabled = STATE.activeSlideIdx >= deck.slides.length - 1;

    $("out-slide-thumbs").innerHTML = deck.slides
      .map(
        (s, i) => `
      <button type="button" class="one-item clickable${i === STATE.activeSlideIdx ? " selected" : ""}" data-slide-idx="${i}">
        <div class="one-item-title"><span class="one-pill">${i + 1}</span> ${esc(s.title || "Untitled")}</div>
        <div class="one-item-meta">${esc(normalizeLayout(s.layout, i))} · ${(s.bullets || []).length} pts</div>
      </button>`
      )
      .join("");
    $("out-slide-thumbs").querySelectorAll("[data-slide-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        STATE.activeSlideIdx = Number(btn.dataset.slideIdx);
        renderSlideEditor();
      });
    });

    const stage = $("slide-stage");
    stage.className = `one-slide-stage theme-${deck.theme || "obsidian"}`;
    stage.innerHTML = renderSlideMarkup(deck, slide, STATE.activeSlideIdx);

    $("inp-slide-title").value = slide.title || "";
    $("sel-slide-layout").value = layout;
    $("inp-slide-sub").value = slide.subtitle || "";
    $("inp-slide-bullets").value = (slide.bullets || []).join("\n");
    $("inp-slide-code").value = slide.code || "";
    $("inp-slide-code").hidden = layout !== "code";
    $("inp-slide-bullets").hidden = layout === "code";
    $("inp-slide-img").value = slide.image_url || "";
    $("inp-slide-notes").value = slide.notes || "";
  }

  function syncActiveSlideInputs() {
    if (!STATE.activeDeck) return;
    const s = STATE.activeDeck.slides[STATE.activeSlideIdx];
    if (!s) return;
    s.title = $("inp-slide-title").value;
    s.layout = normalizeLayout($("sel-slide-layout").value, STATE.activeSlideIdx);
    s.subtitle = $("inp-slide-sub").value;
    s.bullets = $("inp-slide-bullets").value.split("\n").map((x) => x.trim()).filter(Boolean);
    s.code = $("inp-slide-code").value;
    s.image_url = $("inp-slide-img").value.trim();
    s.notes = $("inp-slide-notes").value;
    $("inp-slide-code").hidden = s.layout !== "code";
    $("inp-slide-bullets").hidden = s.layout === "code";
    $("slide-stage").innerHTML = renderSlideMarkup(STATE.activeDeck, s, STATE.activeSlideIdx);
    setSaveState("deck", "dirty");
  }
  for (const id of ["inp-slide-title", "sel-slide-layout", "inp-slide-sub", "inp-slide-bullets", "inp-slide-code", "inp-slide-img", "inp-slide-notes"]) {
    $(id).addEventListener("input", syncActiveSlideInputs);
  }
  $("sel-slide-layout").addEventListener("change", syncActiveSlideInputs);

  $("inp-slide-img-file").addEventListener("change", async (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = "";
    if (!file || !STATE.activeDeck) return;
    const media = await uploadOneMedia(file);
    if (!media) return;
    const s = STATE.activeDeck.slides[STATE.activeSlideIdx];
    if (!s) return;
    s.image_url = media.url;
    if (s.layout !== "image-right") s.layout = "image-right";
    renderSlideEditor();
    showToast(`Attached ${media.filename} to Slide ${STATE.activeSlideIdx + 1}. Click Save Deck to persist.`);
  });

  $("sel-deck-theme").addEventListener("change", () => {
    if (!STATE.activeDeck) return;
    STATE.activeDeck.theme = $("sel-deck-theme").value;
    renderSlideEditor();
  });
  $("btn-slide-up").addEventListener("click", () => {
    if (!STATE.activeDeck || STATE.activeSlideIdx <= 0) return;
    const arr = STATE.activeDeck.slides;
    const i = STATE.activeSlideIdx;
    [arr[i - 1], arr[i]] = [arr[i], arr[i - 1]];
    STATE.activeSlideIdx = i - 1;
    renderSlideEditor();
  });
  $("btn-slide-down").addEventListener("click", () => {
    if (!STATE.activeDeck || STATE.activeSlideIdx >= STATE.activeDeck.slides.length - 1) return;
    const arr = STATE.activeDeck.slides;
    const i = STATE.activeSlideIdx;
    [arr[i], arr[i + 1]] = [arr[i + 1], arr[i]];
    STATE.activeSlideIdx = i + 1;
    renderSlideEditor();
  });
  $("btn-slide-add").addEventListener("click", () => {
    if (!STATE.activeDeck) return;
    STATE.activeDeck.slides.push({
      id: `s${Date.now()}`,
      layout: "bullets",
      title: `Slide ${STATE.activeDeck.slides.length + 1}`,
      subtitle: "",
      bullets: ["Key takeaway 1", "Key takeaway 2"],
      image_url: "",
      code: "",
      notes: ""
    });
    STATE.activeSlideIdx = STATE.activeDeck.slides.length - 1;
    renderSlideEditor();
  });
  $("btn-slide-dup").addEventListener("click", () => {
    if (!STATE.activeDeck) return;
    const cur = STATE.activeDeck.slides[STATE.activeSlideIdx];
    const copy = JSON.parse(JSON.stringify(cur));
    copy.id = `s${Date.now()}`;
    STATE.activeDeck.slides.splice(STATE.activeSlideIdx + 1, 0, copy);
    STATE.activeSlideIdx += 1;
    renderSlideEditor();
  });
  $("btn-slide-del").addEventListener("click", () => {
    if (!STATE.activeDeck || STATE.activeDeck.slides.length <= 1) return;
    STATE.activeDeck.slides.splice(STATE.activeSlideIdx, 1);
    STATE.activeSlideIdx = Math.max(0, STATE.activeSlideIdx - 1);
    renderSlideEditor();
  });
  $("btn-deck-save").addEventListener("click", async () => {
    if (!STATE.activeDeck) return;
    syncActiveSlideInputs();
    const d = STATE.activeDeck;
    const btn = $("btn-deck-save");
    btn.disabled = true;
    btn.textContent = "Saving…";
    setSaveState("deck", "saving");
    try {
      const res = await apiJson(`/api/one/slides/${encodeURIComponent(d.id)}`, {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ title: d.title, description: d.description, theme: d.theme, slides: d.slides })
      });
      if (!res.ok) {
        setSaveState("deck", "dirty");
        showToast((res.data && res.data.error && res.data.error.message) || "Sign in on openAW to save decks.", "warn");
        return;
      }
      STATE.activeDeck = res.data.deck;
      setSaveState("deck", "saved");
      renderDecksList();
      renderSlideEditor();
      showToast(`Saved presentation "${d.title}".`, "ok");
    } finally {
      btn.disabled = !STATE.activeDeck;
      btn.textContent = "Save Deck";
    }
  });

  // Presenter Mode (Elapsed Timer + Next-Slide Preview + Notes Pane)
  function formatTimer(sec) {
    const mm = String(Math.floor(sec / 60)).padStart(2, "0");
    const ss = String(sec % 60).padStart(2, "0");
    return `${mm}:${ss}`;
  }

  function startPresTimer() {
    clearInterval(STATE.presTimerId);
    $("presenter-timer").textContent = formatTimer(STATE.presSeconds);
    STATE.presTimerId = setInterval(() => {
      if (!STATE.presenterOpen || STATE.presPaused) return;
      STATE.presSeconds += 1;
      $("presenter-timer").textContent = formatTimer(STATE.presSeconds);
    }, 1000);
  }

  function stopPresTimer() {
    clearInterval(STATE.presTimerId);
    STATE.presTimerId = null;
  }

  function renderPresenter() {
    const deck = STATE.activeDeck;
    if (!deck || !STATE.presenterOpen) return;
    const slide = deck.slides[STATE.activeSlideIdx] || deck.slides[0];
    const nextSlide = deck.slides[STATE.activeSlideIdx + 1] || null;
    $("presenter-counter").textContent = `${deck.title} · Slide ${STATE.activeSlideIdx + 1} / ${deck.slides.length}`;
    const stage = $("presenter-stage");
    stage.className = `one-presenter-stage theme-${deck.theme || "obsidian"}`;
    stage.innerHTML = renderSlideMarkup(deck, slide, STATE.activeSlideIdx);
    $("presenter-next-preview").innerHTML = nextSlide
      ? renderSlideMarkup(deck, nextSlide, STATE.activeSlideIdx + 1)
      : `<div class="one-muted-mono" style="text-align:center">End of Presentation</div>`;
    $("presenter-notes").textContent = slide.notes
      ? slide.notes
      : "No speaker notes on this slide. Use ← / → or Space to navigate, Esc to exit.";
  }

  $("btn-slide-present").addEventListener("click", () => {
    if (!STATE.activeDeck) return;
    syncActiveSlideInputs();
    STATE.presenterOpen = true;
    STATE.presSeconds = 0;
    STATE.presPaused = false;
    $("btn-pres-timer-toggle").textContent = "Pause";
    $("presenter-overlay").hidden = false;
    renderPresenter();
    startPresTimer();
  });
  $("btn-pres-close").addEventListener("click", () => {
    STATE.presenterOpen = false;
    $("presenter-overlay").hidden = true;
    stopPresTimer();
  });
  $("btn-pres-timer-toggle").addEventListener("click", () => {
    STATE.presPaused = !STATE.presPaused;
    $("btn-pres-timer-toggle").textContent = STATE.presPaused ? "Resume" : "Pause";
  });
  $("btn-pres-timer-reset").addEventListener("click", () => {
    STATE.presSeconds = 0;
    $("presenter-timer").textContent = "00:00";
  });
  $("btn-pres-prev").addEventListener("click", () => {
    if (!STATE.activeDeck) return;
    STATE.activeSlideIdx = Math.max(0, STATE.activeSlideIdx - 1);
    renderPresenter();
    renderSlideEditor();
  });
  $("btn-pres-next").addEventListener("click", () => {
    if (!STATE.activeDeck) return;
    STATE.activeSlideIdx = Math.min(STATE.activeDeck.slides.length - 1, STATE.activeSlideIdx + 1);
    renderPresenter();
    renderSlideEditor();
  });
  window.addEventListener("keydown", (e) => {
    if (!STATE.presenterOpen || !STATE.activeDeck) return;
    if (e.key === "Escape") { STATE.presenterOpen = false; $("presenter-overlay").hidden = true; stopPresTimer(); }
    else if (e.key === "ArrowRight" || e.key === " ") {
      e.preventDefault();
      STATE.activeSlideIdx = Math.min(STATE.activeDeck.slides.length - 1, STATE.activeSlideIdx + 1);
      renderPresenter();
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      STATE.activeSlideIdx = Math.max(0, STATE.activeSlideIdx - 1);
      renderPresenter();
    }
  });

  // ── Structured Databases ────────────────────────────────────────────────────
  function renderDatabases(list) {
    const el = $("out-databases");
    if (!list.length) {
      el.innerHTML = `<div class="one-item">No tables in s/${esc(STATE.project)} yet. Create one above.</div>`;
      return;
    }
    el.innerHTML = list
      .map(
        (d) => `
      <button type="button" class="one-item clickable${d.id === STATE.activeDbId ? " selected" : ""}" data-db-id="${esc(d.id)}">
        <div class="one-item-title">${esc(d.icon || "📊")} ${esc(d.name)}</div>
        <div class="one-item-meta"><span class="one-pill one-pill-ok">${esc(d.row_count || 0)} rows</span> ${esc(d.description || "")}</div>
      </button>`
      )
      .join("");
    el.querySelectorAll("[data-db-id]").forEach((btn) => {
      btn.addEventListener("click", () => openDatabase(btn.dataset.dbId));
    });
  }

  async function openDatabase(dbId) {
    STATE.activeDbId = dbId;
    renderDatabases(STATE.databases);
    const res = await apiJson(`/api/one/databases/${encodeURIComponent(dbId)}/rows`);
    if (!res.ok || !res.data || !res.data.database) return;
    const db = res.data.database;
    const rows = res.data.rows || [];
    const cols = db.columns || [];
    STATE.activeDbCols = cols;
    $("db-table-title").textContent = `${db.icon || "📊"} ${db.name}`;
    $("db-table-desc").textContent = db.description || "Structured AitherOne table";
    $("db-row-badge").textContent = `${rows.length} row${rows.length === 1 ? "" : "s"}`;
    $("btn-db-csv").href = `/api/one/databases/${encodeURIComponent(db.id)}/export/csv`;
    $("btn-db-csv").hidden = false;

    const thead = `<tr>${cols.map((c) => `<th>${esc(c.label)}</th>`).join("")}</tr>`;
    const tbody = rows.length
      ? rows.map((r) => `<tr>${cols.map((c) => `<td>${esc((r.cells && r.cells[c.key]) || "")}</td>`).join("")}</tr>`).join("")
      : `<tr><td colspan="${Math.max(1, cols.length)}">No rows yet.</td></tr>`;
    $("out-db-table").innerHTML = `<table class="one-table"><thead>${thead}</thead><tbody>${tbody}</tbody></table>`;

    $("row-fields").innerHTML = cols
      .map((c) => `<input type="text" data-col-key="${esc(c.key)}" placeholder="${esc(c.label)}">`)
      .join("");
    $("btn-row-add").disabled = false;
  }

  // ── Agent Proposals (with Side-by-Side Diff Viewer) ────────────────────────
  function renderProposals() {
    const el = $("out-proposals");
    const list = STATE.propFilter
      ? STATE.proposals.filter((p) => String(p.proposer || "").toLowerCase() === STATE.propFilter)
      : STATE.proposals;
    if (!list.length) {
      el.innerHTML = `<div class="one-item">No agent proposals matching filter in s/${esc(STATE.project)}. Agents submit edits via MCP tool <code>one_propose_doc_edit</code>.</div>`;
      return;
    }
    el.innerHTML = list
      .map((p) => {
        const cls = p.status === "accepted" ? "one-pill-ok" : p.status === "rejected" ? "one-pill-bad" : "one-pill-warn";
        const diff = renderSideBySideDiffHtml(
          `Current Doc (v${p.doc_version || 1})`,
          `Proposed by @${p.proposer}`,
          p.doc_content_md || "",
          p.proposed_md || ""
        );
        const actions =
          p.status === "pending"
            ? `<div class="one-btn-group" style="margin-top:8px">
                <button type="button" class="one-btn-ok" data-prop-act="accept" data-doc-id="${esc(p.doc_id)}" data-prop-id="${esc(p.id)}">Accept &amp; Write Revision</button>
                <button type="button" class="one-btn-bad" data-prop-act="reject" data-doc-id="${esc(p.doc_id)}" data-prop-id="${esc(p.id)}">Reject</button>
               </div>`
            : `<div class="one-item-meta" style="margin-top:6px">Reviewed by @${esc(p.reviewer || "member")}</div>`;
        return `
          <div class="one-item">
            <div class="one-row-between" style="margin-bottom:4px">
              <div class="one-item-title"><span class="one-pill ${cls}">${esc(p.status)}</span> ${esc(p.summary)}</div>
              <span class="one-pill one-pill-ok">+${diff.added} / -${diff.removed}</span>
            </div>
            <div class="one-item-meta" style="margin-bottom:8px">Doc: ${esc(p.doc_title || p.doc_id)} · Proposed by @${esc(p.proposer)}</div>
            <div class="one-diff-grid">${diff.html}</div>
            ${actions}
          </div>`;
      })
      .join("");

    el.querySelectorAll("[data-prop-act]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const act = btn.dataset.propAct;
        const docId = btn.dataset.docId;
        const propId = btn.dataset.propId;
        const res = await apiJson(`/api/one/docs/${encodeURIComponent(docId)}/proposals/${encodeURIComponent(propId)}/${act}`, { method: "POST" });
        if (!res.ok) {
          showToast((res.data && res.data.error && res.data.error.message) || "Sign in to openAW to review proposals.");
          return;
        }
        showToast(act === "accept" ? `Proposal accepted (saved as v${res.data.new_version}).` : "Proposal rejected.");
        await loadWorkspace();
      });
    });
  }

  document.querySelectorAll("[data-prop-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      STATE.propFilter = btn.dataset.propFilter || "";
      document.querySelectorAll("[data-prop-filter]").forEach((b) => b.classList.toggle("active", b === btn));
      renderProposals();
    });
  });

  // ── Forms & Event Wiring ────────────────────────────────────────────────────
  $("sel-project").addEventListener("change", async (e) => {
    STATE.project = e.target.value || "aitherium";
    STATE.activeDocId = null;
    STATE.activeSheet = null;
    STATE.activeDeck = null;
    STATE.activeDbId = null;
    try { history.replaceState(null, "", `${location.pathname}?project=${encodeURIComponent(STATE.project)}${location.hash}`); } catch (_) {}
    await loadWorkspace();
  });

  $("form-nb").addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await apiJson("/api/one/notebooks", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ project: STATE.project, title: $("inp-nb-title").value.trim(), description: $("inp-nb-desc").value.trim() })
    });
    if (!res.ok) { showToast((res.data && res.data.error && res.data.error.message) || "Sign in on openAW to create notebooks."); return; }
    $("inp-nb-title").value = "";
    $("inp-nb-desc").value = "";
    showToast("Notebook created.");
    await loadWorkspace();
  });

  $("form-doc-new").addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = $("inp-doc-title").value.trim();
    const res = await apiJson("/api/one/docs", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ project: STATE.project, title, content_md: `# ${title}\n\n` })
    });
    if (!res.ok) { showToast((res.data && res.data.error && res.data.error.message) || "Sign in on openAW to create documents."); return; }
    $("inp-doc-title").value = "";
    STATE.activeDocId = res.data.doc.id;
    showToast("Document created.");
    await loadWorkspace();
  });

  $("form-doc-save").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!STATE.activeDocId) return;
    const btn = $("btn-doc-save");
    btn.disabled = true;
    btn.textContent = "Saving…";
    setSaveState("doc", "saving");
    try {
      const res = await apiJson(`/api/one/docs/${encodeURIComponent(STATE.activeDocId)}`, {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          title: $("inp-edit-title").value.trim(),
          content_md: $("inp-edit-md").value,
          summary: $("inp-edit-summary").value.trim() || "Edited in AitherOne"
        })
      });
      if (!res.ok) {
        setSaveState("doc", "dirty");
        showToast((res.data && res.data.error && res.data.error.message) || "Sign in on openAW to save revisions.", "warn");
        return;
      }
      $("inp-edit-summary").value = "";
      setSaveState("doc", "saved");
      const diskNote = res.data && res.data.disk_saved && res.data.doc && res.data.doc.source_path
        ? ` · synced to ${res.data.doc.source_path}`
        : "";
      showToast(`Saved revision v${res.data.doc.version}${diskNote}.`, "ok");
      await loadWorkspace();
    } finally {
      btn.disabled = !STATE.activeDocId;
      btn.textContent = "Save Revision (Ctrl+S)";
    }
  });

  $("form-comment").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!STATE.activeDocId) return;
    const body = $("inp-comment").value.trim();
    if (!body) return;
    const res = await apiJson(`/api/one/docs/${encodeURIComponent(STATE.activeDocId)}/comments`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ body })
    });
    if (!res.ok) { showToast((res.data && res.data.error && res.data.error.message) || "Sign in on openAW to comment."); return; }
    $("inp-comment").value = "";
    await openDoc(STATE.activeDocId);
  });

  $("form-sheet-new").addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await apiJson("/api/one/sheets", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        project: STATE.project,
        title: $("inp-sheet-title").value.trim(),
        description: $("inp-sheet-desc").value.trim(),
        cells: { A1: "Item", B1: "Value", C1: "Notes", A2: "Sample", B2: "100", A4: "Total", B4: "=SUM(B2:B3)" }
      })
    });
    if (!res.ok) { showToast((res.data && res.data.error && res.data.error.message) || "Sign in on openAW to create workbooks."); return; }
    $("inp-sheet-title").value = "";
    $("inp-sheet-desc").value = "";
    STATE.activeSheet = res.data.sheet;
    STATE.activeTabIdx = 0;
    showToast("Workbook created.");
    await loadWorkspace();
  });

  $("form-deck-new").addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await apiJson("/api/one/slides", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        project: STATE.project,
        title: $("inp-deck-title").value.trim(),
        theme: $("sel-deck-theme-new").value || "obsidian"
      })
    });
    if (!res.ok) { showToast((res.data && res.data.error && res.data.error.message) || "Sign in on openAW to create presentations."); return; }
    $("inp-deck-title").value = "";
    STATE.activeDeck = res.data.deck;
    showToast("Presentation deck created.");
    await loadWorkspace();
  });

  $("form-db-new").addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = $("inp-db-name").value.trim();
    const rawCols = $("inp-db-cols").value.trim();
    const columns = rawCols
      ? rawCols.split(",").map((s) => s.trim()).filter(Boolean).map((label) => ({ key: label.toLowerCase().replace(/[^a-z0-9]+/g, "_"), label, type: "text" }))
      : undefined;
    const res = await apiJson("/api/one/databases", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ project: STATE.project, name, columns })
    });
    if (!res.ok) { showToast((res.data && res.data.error && res.data.error.message) || "Sign in on openAW to create tables."); return; }
    $("inp-db-name").value = "";
    $("inp-db-cols").value = "";
    STATE.activeDbId = res.data.database.id;
    showToast("Table created.");
    await loadWorkspace();
  });

  $("form-row-add").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!STATE.activeDbId) return;
    const cells = {};
    $("row-fields").querySelectorAll("[data-col-key]").forEach((inp) => { cells[inp.dataset.colKey] = inp.value.trim(); });
    const res = await apiJson(`/api/one/databases/${encodeURIComponent(STATE.activeDbId)}/rows`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ cells })
    });
    if (!res.ok) { showToast((res.data && res.data.error && res.data.error.message) || "Sign in on openAW to add rows."); return; }
    $("row-fields").querySelectorAll("[data-col-key]").forEach((inp) => { inp.value = ""; });
    showToast("Row added.");
    await openDatabase(STATE.activeDbId);
  });

  // ── Aither Keep (Local-First Notes, Checklists, Sync & Mesh Clipboard KB) ──
  const KEEP_COLORS = ["obsidian", "indigo", "emerald", "amber", "rose", "slate"];

  function updateKeepSyncIndicator(statusText, cls = "one-pill-ok") {
    const el = $("keep-sync-indicator");
    if (!el) return;
    el.textContent = statusText;
    el.className = `one-pill ${cls}`;
  }

  async function loadKeepNotes() {
    if (!$("panel-keep")) return;
    const params = new URLSearchParams();
    if (STATE.keepScope) params.set("scope", STATE.keepScope);
    if (STATE.project) params.set("workspace_id", STATE.project);
    if (STATE.keepQuery) params.set("q", STATE.keepQuery);
    if (STATE.keepLabel) params.set("label", STATE.keepLabel);
    if (STATE.keepView === "archived") {
      params.set("archived", "true");
    } else if (STATE.keepView === "trash") {
      params.set("trashed", "1");
    } else {
      params.set("archived", "false");
    }
    const res = await apiJson(`/api/keep/notes?${params.toString()}`);
    if (!res.ok || !res.data || !res.data.ok) return;
    STATE.keepNotes = Array.isArray(res.data.notes) ? res.data.notes : [];
    STATE.keepOutboxPending = Number(res.data.outbox_pending || 0);
    if (STATE.keepOutboxPending > 0) {
      updateKeepSyncIndicator(`● ${STATE.keepOutboxPending} Pending Sync`, "one-pill-warn");
    } else {
      updateKeepSyncIndicator("SQLite Local · Synced", "one-pill-ok");
    }
    renderKeepBoard();
  }

  function renderKeepLabelBar() {
    const bar = $("keep-label-filters");
    if (!bar) return;
    const counts = new Map();
    for (const n of STATE.keepNotes) {
      for (const l of n.labels || []) {
        counts.set(l, (counts.get(l) || 0) + 1);
      }
    }
    if (STATE.keepLabel && !counts.has(STATE.keepLabel)) counts.set(STATE.keepLabel, 0);
    if (!counts.size) {
      bar.innerHTML = "";
      return;
    }
    const chips = [
      `<button type="button" class="keep-label-chip${!STATE.keepLabel ? " active" : ""}" data-keep-lbl="">All Labels</button>`
    ];
    for (const [lbl, cnt] of [...counts.entries()].sort((a, b) => b[1] - a[1])) {
      chips.push(
        `<button type="button" class="keep-label-chip${STATE.keepLabel === lbl ? " active" : ""}" data-keep-lbl="${esc(lbl)}">#${esc(lbl)} (${cnt})</button>`
      );
    }
    bar.innerHTML = chips.join("");
    bar.querySelectorAll("[data-keep-lbl]").forEach((btn) => {
      btn.addEventListener("click", () => {
        STATE.keepLabel = btn.dataset.keepLbl || "";
        loadKeepNotes();
      });
    });
  }

  function renderKeepCardHtml(n) {
    const color = KEEP_COLORS.includes(n.color) ? n.color : "obsidian";
    const isTrash = Boolean(n.deleted_at);
    const scopeLabel = n.scope === "workspace" ? `ws:${n.workspace_id || STATE.project}` : n.scope || "personal";
    const badges = [
      `<span class="one-pill">${esc(scopeLabel)}</span>`,
      n.kind === "checklist" ? `<span class="one-pill one-pill-ok">${esc(n.unchecked_count || 0)} left</span>` : "",
      n.source_clip_sha256 ? `<span class="one-pill one-pill-warn">CLIP</span>` : "",
      !n.synced ? `<span class="one-pill one-pill-warn" title="Pending cloud sync">Local</span>` : ""
    ].filter(Boolean).join("");

    let contentHtml = "";
    if (n.body) {
      contentHtml += `<p class="keep-card-body">${esc(n.body)}</p>`;
    }
    if (Array.isArray(n.items) && n.items.length) {
      contentHtml += `<ul class="keep-check-list">${n.items.map((it) => `
        <li class="keep-check-item${it.checked ? " checked" : ""}">
          <input type="checkbox" data-keep-toggle-note="${esc(n.note_id)}" data-keep-toggle-item="${esc(it.id)}"${it.checked ? " checked" : ""}${isTrash ? " disabled" : ""}>
          <span>${esc(it.text)}</span>
        </li>`).join("")}</ul>`;
    }
    if (n.ocr_text) {
      contentHtml += `<div class="keep-card-ocr"><strong>OCR:</strong> ${esc(n.ocr_text.slice(0, 400))}</div>`;
    }
    const labelsHtml = (n.labels || []).length
      ? `<div class="keep-card-meta">${n.labels.map((l) => `<button type="button" class="keep-label-chip" data-keep-card-lbl="${esc(l)}">#${esc(l)}</button>`).join("")}</div>`
      : "";
    const reminderHtml = n.reminder_at
      ? `<div class="one-item-meta">⏰ ${esc(n.reminder_at)}</div>`
      : "";

    const dotsHtml = isTrash
      ? ""
      : `<div class="keep-color-dots">${KEEP_COLORS.map((c) => `<button type="button" class="keep-dot keep-dot-${c}${c === color ? " active" : ""}" data-keep-set-color="${c}" data-note-id="${esc(n.note_id)}" title="${c}"></button>`).join("")}</div>`;

    const actionsHtml = isTrash
      ? `<div class="one-btn-group">
           <button type="button" class="keep-mini-btn ok" data-keep-act="restore" data-note-id="${esc(n.note_id)}">Restore</button>
           <button type="button" class="keep-mini-btn bad" data-keep-act="purge" data-note-id="${esc(n.note_id)}">Delete Forever</button>
         </div>`
      : `<div class="one-btn-group">
           <button type="button" class="keep-mini-btn" data-keep-act="edit" data-note-id="${esc(n.note_id)}">Edit</button>
           <button type="button" class="keep-mini-btn" data-keep-act="pin" data-note-id="${esc(n.note_id)}">${n.pinned ? "Unpin" : "Pin"}</button>
           <button type="button" class="keep-mini-btn" data-keep-act="archive" data-note-id="${esc(n.note_id)}">${n.archived ? "Unarchive" : "Archive"}</button>
           <button type="button" class="keep-mini-btn ok" data-keep-act="to-doc" data-note-id="${esc(n.note_id)}">Promote to Doc →</button>
           <button type="button" class="keep-mini-btn bad" data-keep-act="delete" data-note-id="${esc(n.note_id)}">Trash</button>
         </div>`;

    return `
      <article class="keep-card keep-color-${color}" data-keep-note-id="${esc(n.note_id)}">
        <div class="keep-card-hdr">
          <h3 class="keep-card-title">${n.pinned ? "📌 " : ""}${esc(n.title || (n.kind === "checklist" ? "Checklist" : "Note"))}</h3>
        </div>
        <div class="keep-card-meta">${badges}</div>
        ${contentHtml}
        ${labelsHtml}
        ${reminderHtml}
        <div class="keep-card-actions">
          ${dotsHtml}
          ${actionsHtml}
        </div>
      </article>`;
  }

  function wireKeepCardEvents(rootEl) {
    if (!rootEl) return;
    rootEl.querySelectorAll("[data-keep-toggle-item]").forEach((cb) => {
      cb.addEventListener("change", async () => {
        const nid = cb.dataset.keepToggleNote;
        const iid = cb.dataset.keepToggleItem;
        const res = await apiJson(`/api/keep/notes/${encodeURIComponent(nid)}/toggle/${encodeURIComponent(iid)}`, { method: "POST" });
        if (!res.ok) { showToast("Failed to toggle checklist item."); return; }
        await loadKeepNotes();
      });
    });
    rootEl.querySelectorAll("[data-keep-card-lbl]").forEach((btn) => {
      btn.addEventListener("click", () => {
        STATE.keepLabel = btn.dataset.keepCardLbl || "";
        loadKeepNotes();
      });
    });
    rootEl.querySelectorAll("[data-keep-set-color]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const nid = btn.dataset.noteId;
        const color = btn.dataset.keepSetColor;
        await apiJson(`/api/keep/notes/${encodeURIComponent(nid)}`, {
          method: "PATCH",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ color })
        });
        await loadKeepNotes();
      });
    });
    rootEl.querySelectorAll("[data-keep-act]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const act = btn.dataset.keepAct;
        const nid = btn.dataset.noteId;
        const note = STATE.keepNotes.find((x) => x.note_id === nid);
        if (!note) return;
        if (act === "pin") {
          await apiJson(`/api/keep/notes/${encodeURIComponent(nid)}`, {
            method: "PATCH",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ pinned: !note.pinned })
          });
          await loadKeepNotes();
        } else if (act === "archive") {
          await apiJson(`/api/keep/notes/${encodeURIComponent(nid)}`, {
            method: "PATCH",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ archived: !note.archived })
          });
          showToast(note.archived ? "Note unarchived." : "Note archived.");
          await loadKeepNotes();
        } else if (act === "delete") {
          await apiJson(`/api/keep/notes/${encodeURIComponent(nid)}`, { method: "DELETE" });
          showToast("Moved note to Trash.");
          await loadKeepNotes();
        } else if (act === "restore") {
          await apiJson(`/api/keep/notes/${encodeURIComponent(nid)}/restore`, { method: "POST" });
          showToast("Note restored from Trash.");
          await loadKeepNotes();
        } else if (act === "purge") {
          await apiJson(`/api/keep/notes/${encodeURIComponent(nid)}?permanent=1`, { method: "DELETE" });
          showToast("Note permanently deleted.");
          await loadKeepNotes();
        } else if (act === "to-doc") {
          btn.disabled = true;
          const res = await apiJson(`/api/keep/notes/${encodeURIComponent(nid)}/to-doc`, {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ project: STATE.project })
          });
          btn.disabled = false;
          if (!res.ok || !res.data || !res.data.doc) {
            showToast("Failed to promote Keep note to Doc.");
            return;
          }
          STATE.activeDocId = res.data.doc.id;
          showToast(`Promoted "${res.data.doc.title}" to AitherOne Doc.`);
          await loadWorkspace();
          activateTab("notebooks", true);
          await openDoc(res.data.doc.id);
        } else if (act === "edit") {
          openKeepEditDialog(note);
        }
      });
    });
  }

  function renderKeepBoard() {
    renderKeepLabelBar();
    const pinnedWrap = $("keep-pinned-wrap");
    const pinnedGrid = $("keep-pinned-grid");
    const othersGrid = $("keep-others-grid");
    const othersLbl = $("keep-others-label");
    if (!pinnedGrid || !othersGrid) return;

    const list = STATE.keepNotes || [];
    if (!list.length) {
      pinnedWrap.hidden = true;
      pinnedGrid.innerHTML = "";
      othersLbl.textContent = STATE.keepView === "trash" ? "Trash" : STATE.keepView === "archived" ? "Archived" : "Notes";
      othersGrid.innerHTML = `<div class="one-item">No Keep notes in this view yet. Capture a note or checklist above, or pull from Mesh Clipboard KB.</div>`;
      return;
    }

    const pinned = STATE.keepView === "active" ? list.filter((n) => n.pinned) : [];
    const others = STATE.keepView === "active" ? list.filter((n) => !n.pinned) : list;

    if (pinned.length) {
      pinnedWrap.hidden = false;
      pinnedGrid.innerHTML = pinned.map(renderKeepCardHtml).join("");
      wireKeepCardEvents(pinnedGrid);
      othersLbl.textContent = "Others";
    } else {
      pinnedWrap.hidden = true;
      pinnedGrid.innerHTML = "";
      othersLbl.textContent = STATE.keepView === "trash" ? "Trash" : STATE.keepView === "archived" ? "Archived" : "Notes";
    }

    othersGrid.innerHTML = others.length ? others.map(renderKeepCardHtml).join("") : "";
    wireKeepCardEvents(othersGrid);
  }

  function openKeepEditDialog(note) {
    STATE.keepEditingId = note.note_id;
    STATE.keepEditColor = KEEP_COLORS.includes(note.color) ? note.color : "obsidian";
    $("inp-keep-edit-title").value = note.title || "";
    if (note.kind === "checklist" && Array.isArray(note.items) && note.items.length) {
      const lines = note.items.map((it) => `${it.checked ? "[x]" : "[ ]"} ${it.text}`);
      $("inp-keep-edit-body").value = (note.body ? note.body + "\n" : "") + lines.join("\n");
    } else {
      $("inp-keep-edit-body").value = note.body || "";
    }
    $("sel-keep-edit-scope").value = note.scope || "personal";
    $("inp-keep-edit-labels").value = (note.labels || []).join(", ");
    $("inp-keep-edit-reminder").value = note.reminder_at || "";
    document.querySelectorAll("[data-keep-edit-color]").forEach((d) => {
      d.classList.toggle("active", d.dataset.keepEditColor === STATE.keepEditColor);
    });
    $("keep-edit-overlay").hidden = false;
  }

  async function syncKeepNow() {
    const btn = $("btn-keep-sync");
    if (btn) { btn.disabled = true; btn.textContent = "Syncing…"; }
    updateKeepSyncIndicator("Syncing…", "one-pill-warn");
    try {
      const res = await apiJson("/api/keep/sync", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ workspace_id: STATE.project })
      });
      const d = res.data || {};
      if (d.offline) {
        updateKeepSyncIndicator(d.auth_required ? "Offline · Sign in (`adk login`)" : "Offline · Local SQLite", "one-pill-warn");
        showToast(d.message || "Keep sync offline — notes saved locally.");
      } else if (d.ok) {
        updateKeepSyncIndicator(`Synced (↑${d.pushed || 0} ↓${d.pulled || 0})`, "one-pill-ok");
        showToast(`Keep synced: pushed ${d.pushed || 0}, pulled ${d.pulled || 0}.`);
      } else {
        updateKeepSyncIndicator("Sync Error · Local Safe", "one-pill-bad");
        showToast(d.error || "Keep sync failed.");
      }
      await loadKeepNotes();
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "↻ Sync Now"; }
    }
  }

  async function searchKeepClipboard() {
    const out = $("out-keep-clips");
    const srcEl = $("keep-clip-source");
    if (!out) return;
    out.innerHTML = `<div class="one-item">Searching Mesh Clipboard KB…</div>`;
    const res = await apiJson("/api/keep/clipboard-search", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        query: ($("inp-clip-search") && $("inp-clip-search").value.trim()) || "",
        pinned_only: Boolean($("chk-clip-pinned") && $("chk-clip-pinned").checked),
        limit: 25
      })
    });
    if (!res.ok || !res.data) {
      out.innerHTML = `<div class="one-item">Clipboard KB search unavailable.</div>`;
      return;
    }
    STATE.keepClips = Array.isArray(res.data.items) ? res.data.items : [];
    STATE.keepClipSource = res.data.source || "local-clipboard-db";
    if (srcEl) {
      srcEl.textContent = res.data.offline ? `${STATE.keepClipSource} (offline)` : STATE.keepClipSource;
      srcEl.className = `one-pill ${res.data.offline ? "one-pill-warn" : "one-pill-ok"}`;
    }
    if (!STATE.keepClips.length) {
      out.innerHTML = `<div class="one-item">No matching clipboard entries found.</div>`;
      return;
    }
    out.innerHTML = STATE.keepClips.map((c, idx) => {
      const txt = c.preview || c.text || c.ocr_text || c.content || "";
      return `
        <div class="keep-clip-item">
          <div class="one-row-between" style="margin-bottom:0">
            <div>
              <span class="one-pill">${esc(c.kind || "text")}</span>
              ${c.source_host ? `<span class="one-pill">${esc(c.source_host)}</span>` : ""}
              ${c.pinned ? `<span class="one-pill one-pill-ok">Pinned</span>` : ""}
            </div>
            <button type="button" class="keep-mini-btn ok" data-clip-promote-idx="${idx}">+ Keep Note</button>
          </div>
          <div class="keep-clip-preview">${esc(txt.slice(0, 260))}</div>
          ${c.ocr_text && c.ocr_text !== txt ? `<div class="one-item-meta">OCR: ${esc(c.ocr_text.slice(0, 140))}</div>` : ""}
        </div>`;
    }).join("");

    out.querySelectorAll("[data-clip-promote-idx]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const clip = STATE.keepClips[Number(btn.dataset.clipPromoteIdx)];
        if (!clip) return;
        btn.disabled = true;
        const scope = STATE.keepScope || ($("sel-keep-capture-scope") && $("sel-keep-capture-scope").value) || "personal";
        const res2 = await apiJson("/api/keep/from-clip", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            sha256: clip.sha256 || "",
            text: clip.text || clip.content || clip.preview || "",
            preview: clip.preview || "",
            ocr_text: clip.ocr_text || "",
            source_host: clip.source_host || "",
            scope,
            workspace_id: scope === "workspace" ? STATE.project : ""
          })
        });
        btn.disabled = false;
        if (!res2.ok) { showToast("Failed to promote clipboard item to Keep."); return; }
        showToast("Clipboard item saved to Aither Keep.");
        await loadKeepNotes();
      });
    });
  }

  // Keep UI event listeners
  document.querySelectorAll("[data-keep-scope]").forEach((btn) => {
    btn.addEventListener("click", () => {
      STATE.keepScope = btn.dataset.keepScope || "";
      document.querySelectorAll("[data-keep-scope]").forEach((b) => b.classList.toggle("active", b === btn));
      if (STATE.keepScope && $("sel-keep-capture-scope")) {
        $("sel-keep-capture-scope").value = STATE.keepScope;
      }
      loadKeepNotes();
    });
  });

  document.querySelectorAll("[data-keep-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      STATE.keepView = btn.dataset.keepView || "active";
      document.querySelectorAll("[data-keep-view]").forEach((b) => b.classList.toggle("active", b === btn));
      loadKeepNotes();
    });
  });

  if ($("inp-keep-search")) {
    let keepSearchTimer = null;
    $("inp-keep-search").addEventListener("input", () => {
      clearTimeout(keepSearchTimer);
      keepSearchTimer = setTimeout(() => {
        STATE.keepQuery = $("inp-keep-search").value.trim();
        loadKeepNotes();
      }, 180);
    });
  }

  document.querySelectorAll("[data-keep-kind]").forEach((btn) => {
    btn.addEventListener("click", () => {
      STATE.keepCaptureKind = btn.dataset.keepKind || "note";
      document.querySelectorAll("[data-keep-kind]").forEach((b) => b.classList.toggle("active", b === btn));
      const ta = $("inp-keep-body");
      if (ta) {
        ta.placeholder = STATE.keepCaptureKind === "checklist"
          ? "One checklist item per line (prefix with [x] for already checked)…"
          : "Take a note… (or paste bullet lines with - or [ ] for automatic checklist)";
      }
    });
  });

  document.querySelectorAll("[data-keep-color]").forEach((btn) => {
    btn.addEventListener("click", () => {
      STATE.keepCaptureColor = btn.dataset.keepColor || "obsidian";
      document.querySelectorAll("[data-keep-color]").forEach((b) => b.classList.toggle("active", b === btn));
    });
  });

  if ($("btn-keep-capture-pin")) {
    $("btn-keep-capture-pin").addEventListener("click", () => {
      STATE.keepCapturePinned = !STATE.keepCapturePinned;
      $("btn-keep-capture-pin").classList.toggle("active", STATE.keepCapturePinned);
    });
  }

  if ($("form-keep-capture")) {
    $("form-keep-capture").addEventListener("submit", async (e) => {
      e.preventDefault();
      const title = $("inp-keep-title").value.trim();
      const rawBody = $("inp-keep-body").value.trim();
      if (!title && !rawBody) return;
      const scope = ($("sel-keep-capture-scope") && $("sel-keep-capture-scope").value) || "personal";
      const labels = $("inp-keep-labels").value.split(",").map((x) => x.trim()).filter(Boolean);
      const reminderAt = $("inp-keep-reminder").value.trim();
      const workspaceId = scope === "workspace" ? STATE.project : "";

      let res;
      if (STATE.keepCaptureKind === "checklist") {
        const items = rawBody.split("\n").map((l) => l.trim()).filter(Boolean).map((line, idx) => {
          const checked = /^\s*(?:[-*•]\s+)?(?:\[[xX]\]|[☑✓])\s*/.test(line);
          const text = line.replace(/^\s*(?:(?:[-*•]\s+)?(?:\[[ xX]?\]|[☐☑✓])\s*|[-*•]\s+)/, "").trim();
          return { text: text || line, checked, sort_order: idx };
        });
        res = await apiJson("/api/keep/notes", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            scope, workspace_id: workspaceId, kind: "checklist", title, body: "", items,
            color: STATE.keepCaptureColor, labels, pinned: STATE.keepCapturePinned, reminder_at: reminderAt
          })
        });
      } else if (rawBody && /^\s*([-*•]|\[[ xX]?\]|[☐☑✓])\s+/m.test(rawBody)) {
        res = await apiJson("/api/keep/quick", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            text: rawBody, title, scope, workspace_id: workspaceId,
            color: STATE.keepCaptureColor, labels, pinned: STATE.keepCapturePinned, reminder_at: reminderAt
          })
        });
      } else {
        res = await apiJson("/api/keep/notes", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            scope, workspace_id: workspaceId, kind: "note", title, body: rawBody, items: [],
            color: STATE.keepCaptureColor, labels, pinned: STATE.keepCapturePinned, reminder_at: reminderAt
          })
        });
      }
      if (!res.ok) { showToast("Failed to save Keep note."); return; }
      $("inp-keep-title").value = "";
      $("inp-keep-body").value = "";
      $("inp-keep-labels").value = "";
      $("inp-keep-reminder").value = "";
      STATE.keepCapturePinned = false;
      if ($("btn-keep-capture-pin")) $("btn-keep-capture-pin").classList.remove("active");
      showToast("Saved to Aither Keep.");
      await loadKeepNotes();
    });
  }

  if ($("btn-keep-sync")) {
    $("btn-keep-sync").addEventListener("click", syncKeepNow);
  }

  if ($("btn-keep-clip-toggle")) {
    $("btn-keep-clip-toggle").addEventListener("click", () => {
      STATE.keepClipOpen = !STATE.keepClipOpen;
      $("keep-clip-drawer").hidden = !STATE.keepClipOpen;
      if (STATE.keepClipOpen) searchKeepClipboard();
    });
  }
  if ($("btn-keep-clip-close")) {
    $("btn-keep-clip-close").addEventListener("click", () => {
      STATE.keepClipOpen = false;
      $("keep-clip-drawer").hidden = true;
    });
  }
  if ($("form-keep-clip-search")) {
    $("form-keep-clip-search").addEventListener("submit", (e) => {
      e.preventDefault();
      searchKeepClipboard();
    });
  }

  document.querySelectorAll("[data-keep-edit-color]").forEach((btn) => {
    btn.addEventListener("click", () => {
      STATE.keepEditColor = btn.dataset.keepEditColor || "obsidian";
      document.querySelectorAll("[data-keep-edit-color]").forEach((b) => b.classList.toggle("active", b === btn));
    });
  });
  if ($("btn-keep-edit-close")) {
    $("btn-keep-edit-close").addEventListener("click", () => {
      $("keep-edit-overlay").hidden = true;
      STATE.keepEditingId = null;
    });
  }
  if ($("form-keep-edit")) {
    $("form-keep-edit").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!STATE.keepEditingId) return;
      const note = STATE.keepNotes.find((x) => x.note_id === STATE.keepEditingId);
      const title = $("inp-keep-edit-title").value.trim();
      const rawBody = $("inp-keep-edit-body").value.trim();
      const scope = $("sel-keep-edit-scope").value || "personal";
      const labels = $("inp-keep-edit-labels").value.split(",").map((x) => x.trim()).filter(Boolean);
      const reminderAt = $("inp-keep-edit-reminder").value.trim();
      const payload = {
        title, scope, workspace_id: scope === "workspace" ? STATE.project : "",
        labels, reminder_at: reminderAt, color: STATE.keepEditColor
      };
      if (note && note.kind === "checklist") {
        const items = [];
        const bodyLines = [];
        for (const line of rawBody.split("\n")) {
          const t = line.trim();
          if (!t) continue;
          if (/^\s*(?:(?:[-*•]\s+)?(?:\[[ xX]?\]|[☐☑✓])\s*|[-*•]\s+)/.test(t)) {
            const checked = /^\s*(?:[-*•]\s+)?(?:\[[xX]\]|[☑✓])\s*/.test(t);
            const txt = t.replace(/^\s*(?:(?:[-*•]\s+)?(?:\[[ xX]?\]|[☐☑✓])\s*|[-*•]\s+)/, "").trim();
            if (txt) items.push({ text: txt, checked, sort_order: items.length });
          } else {
            bodyLines.push(t);
          }
        }
        payload.items = items;
        payload.body = bodyLines.join("\n");
      } else {
        payload.body = rawBody;
      }
      const res = await apiJson(`/api/keep/notes/${encodeURIComponent(STATE.keepEditingId)}`, {
        method: "PATCH",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(payload)
      });
      if (!res.ok) { showToast("Failed to update Keep note."); return; }
      $("keep-edit-overlay").hidden = true;
      STATE.keepEditingId = null;
      showToast("Keep note updated.");
      await loadKeepNotes();
    });
  }

  // ── ArtCraft · Iris · Eusyra Creative Studio Tab ───────────────────────────
  let lastStudioAsset = null;

  function setStudioPill(id, label, online) {
    const el = $(id);
    if (!el) return;
    el.textContent = `${label}: ${online ? "LIVE" : "OFFLINE"}`;
    el.className = "one-pill " + (online ? "one-pill-ok" : "one-pill-warn");
  }

  async function loadStudioPanel() {
    const [stRes, galRes] = await Promise.all([
      apiJson("/api/artcraft/status"),
      apiJson(`/api/artcraft/gallery?project=${encodeURIComponent(STATE.project)}&limit=24`)
    ]);
    if (stRes.ok && stRes.data) {
      const s = stRes.data;
      const b = s.backends || {};
      setStudioPill("st-pill-bridge", "Bridge", !!s.bridge_online);
      setStudioPill("st-pill-iris", "Iris", !!(b.iris && b.iris.online));
      setStudioPill("st-pill-eusyra", "Eusyra", !!(b.eusyra_studio && b.eusyra_studio.online));
      if ($("lnk-studio-eusyra") && s.eusyra_studio_url) $("lnk-studio-eusyra").href = s.eusyra_studio_url;
      if ($("lnk-studio-iris") && s.iris_studio_url) $("lnk-studio-iris").href = s.iris_studio_url;
      if ($("btn-studio-launch-artcraft")) {
        $("btn-studio-launch-artcraft").disabled = !s.native_artcraft_installed;
        $("btn-studio-launch-artcraft").title = s.native_artcraft_installed
          ? `Launch native ${s.native_artcraft_bin}`
          : "Native ArtCraft binary not installed on this host";
      }
    }
    const galEl = $("out-studio-gallery");
    const countEl = $("studio-gallery-count");
    if (galEl && galRes.ok && galRes.data) {
      const items = Array.isArray(galRes.data.items) ? galRes.data.items : [];
      if (countEl) countEl.textContent = `${items.length} asset${items.length === 1 ? "" : "s"}`;
      if (!items.length) {
        galEl.innerHTML = '<div class="one-muted">No ArtCraft / Eusyra / AitherOne visuals yet. Generate one on the left or create inside native ArtCraft.</div>';
      } else {
        galEl.innerHTML = items.map((it, idx) => `
          <div class="one-item" data-studio-idx="${idx}">
            <div class="one-row-between" style="gap:8px;align-items:flex-start">
              <div style="display:flex;gap:10px;align-items:center;min-width:0">
                ${it.media_class === "image" && it.url ? `<img src="${esc(safeUrl(it.url))}" alt="" style="width:52px;height:52px;object-fit:cover;border-radius:4px;border:1px solid rgba(255,255,255,.1);flex-shrink:0">` : ""}
                <div style="min-width:0">
                  <div class="one-item-title">${esc(it.title || it.token)} <span class="one-pill">${esc(it.source || "artcraft")}</span></div>
                  <div class="one-item-meta">${esc(it.model || "aither_local")}${it.eusyra_media_id ? " · Eusyra synced" : ""}</div>
                </div>
              </div>
              <div class="one-btn-group" style="flex-shrink:0">
                <button type="button" class="one-tb-btn" data-st-doc="${idx}">→ Doc</button>
                <button type="button" class="one-tb-btn" data-st-slide="${idx}">→ Slide</button>
                ${it.source === "artcraft" ? `<button type="button" class="one-tb-btn" data-st-eusyra="${idx}">→ Eusyra</button>` : ""}
              </div>
            </div>
          </div>
        `).join("");
        galEl.querySelectorAll("[data-st-doc]").forEach((btn) => {
          btn.addEventListener("click", () => insertStudioAssetIntoDoc(items[Number(btn.dataset.stDoc)]));
        });
        galEl.querySelectorAll("[data-st-slide]").forEach((btn) => {
          btn.addEventListener("click", () => insertStudioAssetIntoSlide(items[Number(btn.dataset.stSlide)]));
        });
        galEl.querySelectorAll("[data-st-eusyra]").forEach((btn) => {
          btn.addEventListener("click", () => sendStudioAssetToEusyra(items[Number(btn.dataset.stEusyra)]));
        });
      }
    }
  }

  async function insertStudioAssetIntoDoc(asset) {
    if (!asset) return;
    const title = asset.title || asset.prompt || "ArtCraft Visual";
    const imgUrl = asset.url || asset.remote_url || "";
    const embed = asset.markdown_embed || (imgUrl ? `![${title.slice(0, 48)}](${imgUrl})` : "");
    const res = await apiJson(`/api/one/docs?project=${encodeURIComponent(STATE.project)}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        project: STATE.project,
        title: `Visual: ${title.slice(0, 64)}`,
        content_md: `# ${title}\n\n${embed}\n\n${asset.prompt ? `> Prompt: ${asset.prompt}` : ""}`
      })
    });
    if (res.ok) {
      showToast("Inserted ArtCraft visual into a new AitherOne Doc.");
      await loadWorkspace();
    } else {
      showToast("Failed to insert visual into Doc.");
    }
  }

  async function insertStudioAssetIntoSlide(asset) {
    if (!asset) return;
    const title = asset.title || asset.prompt || "ArtCraft Visual";
    const imgUrl = asset.url || asset.remote_url || "";
    const res = await apiJson(`/api/one/slides?project=${encodeURIComponent(STATE.project)}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        project: STATE.project,
        title: `Visual Deck: ${title.slice(0, 56)}`,
        slides: [{
          id: `s_${Date.now()}`,
          layout: "image-right",
          title: title.slice(0, 64),
          subtitle: `Generated via ${asset.source || "ArtCraft + Iris"}`,
          bullets: asset.prompt ? [asset.prompt.slice(0, 140)] : ["Synced from ArtCraft Creative Studio"],
          image_url: imgUrl,
          notes: `ArtCraft asset ${asset.media_token || asset.token || ""}`
        }]
      })
    });
    if (res.ok) {
      showToast("Created AitherOne Slide Deck with ArtCraft visual.");
      await loadWorkspace();
    } else {
      showToast("Failed to create Slide Deck.");
    }
  }

  async function sendStudioAssetToEusyra(asset) {
    const token = asset && (asset.media_token || asset.token);
    if (!token) { showToast("Asset needs an ArtCraft media token to send to Eusyra."); return; }
    const res = await apiJson("/api/artcraft/send-to-eusyra", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        media_token: token,
        prompt: asset.prompt || asset.title || "ArtCraft Shot",
        create_shot: false
      })
    });
    if (res.ok && res.data && res.data.ok) {
      showToast(`Synced to Eusyra Studio (media ${res.data.eusyra_media_id || "ok"}).`);
      loadStudioPanel();
    } else {
      showToast(`Eusyra sync failed: ${(res.data && res.data.error) || res.status}`);
    }
  }

  if ($("btn-studio-refresh")) {
    $("btn-studio-refresh").addEventListener("click", () => loadStudioPanel());
  }
  if ($("btn-studio-launch-artcraft")) {
    $("btn-studio-launch-artcraft").addEventListener("click", async () => {
      const res = await apiJson("/api/artcraft/launch", { method: "POST" });
      if (res.ok && res.data && res.data.launched) showToast("Launched native ArtCraft Studio.");
      else showToast(`Launch failed: ${(res.data && res.data.error) || res.status}`);
    });
  }
  if ($("btn-studio-enhance")) {
    $("btn-studio-enhance").addEventListener("click", async () => {
      const inp = $("inp-studio-prompt");
      if (!inp || !inp.value.trim()) return;
      const btn = $("btn-studio-enhance");
      btn.disabled = true; btn.textContent = "Enhancing…";
      try {
        const res = await apiJson("/api/artcraft/enhance-prompt", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ prompt: inp.value.trim() })
        });
        if (res.ok && res.data && res.data.enhanced) {
          inp.value = res.data.enhanced;
          showToast(`Enhanced via ${res.data.source || "Iris"}.`);
        }
      } finally {
        btn.disabled = false; btn.textContent = "Enhance with Iris";
      }
    });
  }
  if ($("form-studio-gen")) {
    $("form-studio-gen").addEventListener("submit", async (e) => {
      e.preventDefault();
      const prompt = ($("inp-studio-prompt") && $("inp-studio-prompt").value.trim()) || "";
      if (!prompt) return;
      const btn = $("btn-studio-gen");
      btn.disabled = true; btn.textContent = "Rendering via Iris…";
      try {
        const res = await apiJson("/api/artcraft/generate", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            prompt,
            model: $("sel-studio-model") ? $("sel-studio-model").value : "flux_1_dev",
            aspect_ratio: $("sel-studio-aspect") ? $("sel-studio-aspect").value : "wide_sixteen_by_nine",
            workspace_id: STATE.project,
            via: "artcraft"
          })
        });
        if (res.ok && res.data && res.data.ok) {
          lastStudioAsset = res.data;
          const box = $("studio-result-box");
          if (box) box.hidden = false;
          if ($("studio-result-title")) {
            $("studio-result-title").textContent = `Rendered (${res.data.source || "live"})${res.data.eusyra_media_id ? " · Eusyra Synced" : ""}`;
          }
          if ($("studio-result-preview")) {
            if (res.data.svg) {
              $("studio-result-preview").innerHTML = res.data.svg;
            } else if (res.data.url) {
              $("studio-result-preview").innerHTML = `<img src="${esc(safeUrl(res.data.url))}" alt="" style="max-width:100%;border-radius:6px;border:1px solid rgba(255,255,255,.1)">`;
            }
          }
          if ($("studio-result-meta")) {
            $("studio-result-meta").textContent = `source=${res.data.source || "?"} · asset=${res.data.asset_id || ""} · eusyra=${res.data.eusyra_media_id || "none"}`;
          }
          showToast(res.data.offline ? "Rendered offline Obsidian SVG fallback." : "Rendered live via Iris & synced to ArtCraft/Eusyra.");
          loadStudioPanel();
        } else {
          showToast(`Generation failed: ${(res.data && res.data.error) || res.status}`);
        }
      } finally {
        btn.disabled = false; btn.textContent = "Generate Visual";
      }
    });
  }
  if ($("btn-studio-to-doc")) {
    $("btn-studio-to-doc").addEventListener("click", () => insertStudioAssetIntoDoc(lastStudioAsset));
  }
  if ($("btn-studio-to-slide")) {
    $("btn-studio-to-slide").addEventListener("click", () => insertStudioAssetIntoSlide(lastStudioAsset));
  }
  if ($("btn-studio-to-eusyra")) {
    $("btn-studio-to-eusyra").addEventListener("click", () => sendStudioAssetToEusyra(lastStudioAsset));
  }

  function syncDesktopDetails(selector, query = "(min-width: 761px)") {
    const el = document.querySelector(selector);
    if (!el || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia(query);
    const apply = () => { if (mq.matches) el.setAttribute("open", ""); else el.removeAttribute("open"); };
    apply();
    if (typeof mq.addEventListener === "function") mq.addEventListener("change", apply);
    else if (typeof mq.addListener === "function") mq.addListener(apply);
  }

  // ── Natural Vim Modal Editor Extension + Live Local File Opening (?open=) ──
  const VIM_STORAGE_KEY = "aitherone:vim-mode:v1";
  const VIM = {
    enabled: false,
    mode: "normal", // "normal" | "insert" | "visual" | "command"
    pendingOp: "",
    yankBuf: "",
    lastSearch: "",
    visualAnchor: 0,
    undoStack: [],
    lastOpenSeq: 0,
  };

  function vimLineBounds(text, pos) {
    const start = text.lastIndexOf("\n", Math.max(0, pos - 1)) + 1;
    let end = text.indexOf("\n", pos);
    if (end === -1) end = text.length;
    return { start, end };
  }

  function updateVimBar(msg) {
    const bar = $("doc-vim-bar");
    const modeEl = $("doc-vim-mode");
    const msgEl = $("doc-vim-msg");
    const posEl = $("doc-vim-pos");
    const cmdEl = $("doc-vim-cmd");
    const btn = $("btn-doc-vim");
    if (btn) {
      btn.textContent = VIM.enabled ? "Vim: ON" : "Vim: OFF";
      btn.setAttribute("aria-pressed", VIM.enabled ? "true" : "false");
    }
    if (!bar) return;
    bar.hidden = !VIM.enabled;
    if (!VIM.enabled) return;
    if (modeEl) {
      modeEl.textContent = VIM.mode.toUpperCase();
      modeEl.className = `one-vim-mode mode-${VIM.mode}`;
    }
    if (cmdEl) cmdEl.hidden = VIM.mode !== "command";
    if (msgEl) {
      msgEl.hidden = VIM.mode === "command";
      if (msg !== undefined) msgEl.textContent = msg;
    }
    const ta = $("inp-edit-md");
    if (ta && posEl) {
      const before = (ta.value || "").slice(0, ta.selectionStart || 0);
      const lines = before.split("\n");
      posEl.textContent = `Ln ${lines.length}, Col ${lines[lines.length - 1].length + 1}`;
    }
  }

  function setVimEnabled(on) {
    VIM.enabled = Boolean(on);
    VIM.mode = "normal";
    VIM.pendingOp = "";
    try { localStorage.setItem(VIM_STORAGE_KEY, VIM.enabled ? "1" : "0"); } catch (_) {}
    updateVimBar(VIM.enabled ? "NORMAL · i insert · h/j/k/l w/b · dd/yy/p · u undo · :w save · /find" : "");
  }

  function vimPushUndo(ta) {
    VIM.undoStack.push({ val: ta.value, pos: ta.selectionStart || 0 });
    if (VIM.undoStack.length > 80) VIM.undoStack.shift();
  }

  function vimJumpSearch(ta, query) {
    if (!query) return;
    VIM.lastSearch = query;
    const text = ta.value || "";
    const from = (ta.selectionEnd || 0);
    let idx = text.toLowerCase().indexOf(query.toLowerCase(), from);
    if (idx === -1) idx = text.toLowerCase().indexOf(query.toLowerCase(), 0);
    if (idx >= 0) {
      ta.focus();
      ta.setSelectionRange(idx, idx + query.length);
      updateVimBar(`/${query} (matched at ${idx})`);
    } else {
      updateVimBar(`Pattern not found: ${query}`);
    }
  }

  function vimMoveVertical(ta, delta) {
    const text = ta.value || "";
    const pos = ta.selectionStart || 0;
    const cur = vimLineBounds(text, pos);
    const col = pos - cur.start;
    if (delta > 0) {
      if (cur.end >= text.length) return;
      const next = vimLineBounds(text, cur.end + 1);
      const target = Math.min(next.end, next.start + col);
      ta.setSelectionRange(VIM.mode === "visual" ? VIM.visualAnchor : target, target);
    } else {
      if (cur.start <= 0) return;
      const prev = vimLineBounds(text, Math.max(0, cur.start - 1));
      const target = Math.min(prev.end, prev.start + col);
      ta.setSelectionRange(VIM.mode === "visual" ? VIM.visualAnchor : target, target);
    }
  }

  if ($("btn-doc-vim")) {
    $("btn-doc-vim").addEventListener("click", () => {
      setVimEnabled(!VIM.enabled);
      if (VIM.enabled && $("inp-edit-md")) $("inp-edit-md").focus();
    });
  }

  if ($("btn-doc-open-vim")) {
    $("btn-doc-open-vim").addEventListener("click", async () => {
      if (!STATE.activeDocId) return;
      const d = (STATE.activeDocData && STATE.activeDocData.doc) || {};
      const res = await apiJson("/api/one/local/vim", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ doc_id: STATE.activeDocId, path: d.source_path || "" }),
      });
      if (res.ok && res.data && res.data.ok) {
        showToast(`Opened in classic Vim: ${res.data.path}`);
      } else {
        showToast((res.data && res.data.error && res.data.error.message) || "Could not launch Vim.");
      }
    });
  }

  if ($("doc-vim-cmd")) {
    $("doc-vim-cmd").addEventListener("keydown", (e) => {
      const inp = e.currentTarget;
      if (e.key === "Escape") {
        e.preventDefault();
        VIM.mode = "normal";
        inp.value = "";
        updateVimBar("NORMAL");
        if ($("inp-edit-md")) $("inp-edit-md").focus();
        return;
      }
      if (e.key !== "Enter") return;
      e.preventDefault();
      const raw = (inp.value || "").trim();
      inp.value = "";
      VIM.mode = "normal";
      const ta = $("inp-edit-md");
      if (raw === ":w" || raw === ":write") {
        $("form-doc-save").requestSubmit();
        updateVimBar(":w — saved");
      } else if (raw === ":wq" || raw === ":x") {
        $("form-doc-save").requestSubmit();
        updateVimBar(":wq — saved");
      } else if (raw === ":q" || raw === ":q!") {
        setVimEnabled(false);
      } else if (raw.startsWith("/")) {
        if (ta) vimJumpSearch(ta, raw.slice(1));
      } else if (/^:\d+$/.test(raw) && ta) {
        const lineNo = Math.max(1, parseInt(raw.slice(1), 10));
        const lines = (ta.value || "").split("\n");
        let off = 0;
        for (let i = 0; i < Math.min(lineNo - 1, lines.length - 1); i++) off += lines[i].length + 1;
        ta.focus();
        ta.setSelectionRange(off, off);
        updateVimBar(`Line ${lineNo}`);
      } else {
        updateVimBar(`Unknown command: ${raw}`);
      }
      if (ta) ta.focus();
    });
  }

  if ($("inp-edit-md")) {
    $("inp-edit-md").addEventListener("keyup", () => { if (VIM.enabled) updateVimBar(); });
    $("inp-edit-md").addEventListener("click", () => { if (VIM.enabled) updateVimBar(); });
    $("inp-edit-md").addEventListener("keydown", (e) => {
      if (!VIM.enabled) return;
      const ta = e.currentTarget;
      if (e.key === "Escape") {
        e.preventDefault();
        VIM.mode = "normal";
        VIM.pendingOp = "";
        const pos = ta.selectionStart || 0;
        ta.setSelectionRange(pos, pos);
        updateVimBar("-- NORMAL --");
        return;
      }
      if (VIM.mode === "insert") return;
      if (e.ctrlKey || e.metaKey || e.altKey) return;

      const text = ta.value || "";
      const pos = ta.selectionStart || 0;
      const key = e.key;

      if (key === ":" || key === "/") {
        e.preventDefault();
        VIM.mode = "command";
        VIM.pendingOp = "";
        updateVimBar();
        const cmdEl = $("doc-vim-cmd");
        if (cmdEl) {
          cmdEl.value = key;
          cmdEl.focus();
          cmdEl.setSelectionRange(1, 1);
        }
        return;
      }

      if (key.length === 1 || key === "Backspace" || key === "Enter") {
        e.preventDefault();
      } else {
        return;
      }

      const cur = vimLineBounds(text, pos);
      if (VIM.pendingOp === "g") {
        VIM.pendingOp = "";
        if (key === "g") {
          ta.setSelectionRange(0, 0);
          updateVimBar("Top");
        }
        return;
      }
      if (VIM.pendingOp === "d") {
        VIM.pendingOp = "";
        if (key === "d") {
          vimPushUndo(ta);
          const delEnd = cur.end < text.length ? cur.end + 1 : cur.end;
          const delStart = cur.end >= text.length && cur.start > 0 ? cur.start - 1 : cur.start;
          VIM.yankBuf = text.slice(cur.start, cur.end);
          ta.value = text.slice(0, delStart) + text.slice(delEnd);
          ta.setSelectionRange(cur.start, cur.start);
          updateDocWordStats();
          updateVimBar("1 line deleted");
        }
        return;
      }
      if (VIM.pendingOp === "y") {
        VIM.pendingOp = "";
        if (key === "y") {
          VIM.yankBuf = text.slice(cur.start, cur.end);
          updateVimBar("1 line yanked");
        }
        return;
      }

      if (key === "i") { VIM.mode = "insert"; updateVimBar("-- INSERT --"); return; }
      if (key === "I") { VIM.mode = "insert"; ta.setSelectionRange(cur.start, cur.start); updateVimBar("-- INSERT --"); return; }
      if (key === "a") { VIM.mode = "insert"; const np = Math.min(text.length, pos + 1); ta.setSelectionRange(np, np); updateVimBar("-- INSERT --"); return; }
      if (key === "A") { VIM.mode = "insert"; ta.setSelectionRange(cur.end, cur.end); updateVimBar("-- INSERT --"); return; }
      if (key === "o") {
        vimPushUndo(ta);
        ta.value = text.slice(0, cur.end) + "\n" + text.slice(cur.end);
        ta.setSelectionRange(cur.end + 1, cur.end + 1);
        VIM.mode = "insert";
        updateDocWordStats();
        updateVimBar("-- INSERT --");
        return;
      }
      if (key === "O") {
        vimPushUndo(ta);
        ta.value = text.slice(0, cur.start) + "\n" + text.slice(cur.start);
        ta.setSelectionRange(cur.start, cur.start);
        VIM.mode = "insert";
        updateDocWordStats();
        updateVimBar("-- INSERT --");
        return;
      }
      if (key === "v") {
        VIM.mode = VIM.mode === "visual" ? "normal" : "visual";
        VIM.visualAnchor = pos;
        updateVimBar(VIM.mode === "visual" ? "-- VISUAL --" : "-- NORMAL --");
        return;
      }
      if (key === "h") { const np = Math.max(0, pos - 1); ta.setSelectionRange(VIM.mode === "visual" ? Math.min(VIM.visualAnchor, np) : np, VIM.mode === "visual" ? Math.max(VIM.visualAnchor, np) : np); updateVimBar(); return; }
      if (key === "l") { const np = Math.min(text.length, pos + 1); ta.setSelectionRange(VIM.mode === "visual" ? Math.min(VIM.visualAnchor, np) : np, VIM.mode === "visual" ? Math.max(VIM.visualAnchor, np) : np); updateVimBar(); return; }
      if (key === "j") { vimMoveVertical(ta, 1); updateVimBar(); return; }
      if (key === "k") { vimMoveVertical(ta, -1); updateVimBar(); return; }
      if (key === "0" || key === "^") { ta.setSelectionRange(cur.start, cur.start); updateVimBar(); return; }
      if (key === "$") { ta.setSelectionRange(cur.end, cur.end); updateVimBar(); return; }
      if (key === "G") { ta.setSelectionRange(text.length, text.length); updateVimBar("Bottom"); return; }
      if (key === "w") {
        const m = text.slice(pos).match(/^\S*\s+/);
        const np = m ? Math.min(text.length, pos + m[0].length) : text.length;
        ta.setSelectionRange(np, np);
        updateVimBar();
        return;
      }
      if (key === "b") {
        const left = text.slice(0, pos).replace(/\s+$/, "");
        const idx = Math.max(left.lastIndexOf(" "), left.lastIndexOf("\n")) + 1;
        ta.setSelectionRange(idx, idx);
        updateVimBar();
        return;
      }
      if (key === "x") {
        if (pos < text.length) {
          vimPushUndo(ta);
          ta.value = text.slice(0, pos) + text.slice(pos + 1);
          ta.setSelectionRange(pos, pos);
          updateDocWordStats();
          updateVimBar();
        }
        return;
      }
      if (key === "p") {
        if (VIM.yankBuf) {
          vimPushUndo(ta);
          const ins = "\n" + VIM.yankBuf;
          ta.value = text.slice(0, cur.end) + ins + text.slice(cur.end);
          ta.setSelectionRange(cur.end + 1, cur.end + 1);
          updateDocWordStats();
          updateVimBar("Pasted");
        }
        return;
      }
      if (key === "u") {
        const prev = VIM.undoStack.pop();
        if (prev) {
          ta.value = prev.val;
          ta.setSelectionRange(prev.pos, prev.pos);
          updateDocWordStats();
          updateVimBar("Undid last change");
        } else {
          updateVimBar("Already at oldest change");
        }
        return;
      }
      if (key === "n" && VIM.lastSearch) { vimJumpSearch(ta, VIM.lastSearch); return; }
      if (key === "g" || key === "d" || key === "y") {
        VIM.pendingOp = key;
        updateVimBar(`Operator: ${key}…`);
      }
    });
  }

  async function openLocalFilePath(filePath) {
    const clean = String(filePath || "").trim();
    if (!clean) return;
    const res = await apiJson("/api/one/local/open", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ path: clean, project: STATE.project }),
    });
    if (!res.ok || !res.data || !res.data.doc) {
      showToast((res.data && res.data.error && res.data.error.message) || `Could not open ${clean}`);
      return;
    }
    activateTab("notebooks", true);
    await loadWorkspace();
    await openDoc(res.data.doc.id);
    showToast(`Opened ${res.data.doc.title}`, "ok");
  }

  async function pollPendingLocalOpen() {
    const res = await apiJson(`/api/one/local/pending?since=${VIM.lastOpenSeq}`);
    if (!res.ok || !res.data || !res.data.event) return;
    const ev = res.data.event;
    if (ev.seq && ev.seq > VIM.lastOpenSeq) {
      VIM.lastOpenSeq = ev.seq;
      if (ev.doc_id) {
        activateTab("notebooks", true);
        await loadWorkspace();
        await openDoc(ev.doc_id);
        showToast(`Opened ${ev.title || ev.path}`, "ok");
      }
    }
  }

  // Focus Mode buttons, instant Export feedback, global shortcuts & theme-aware chart refresh
  for (const id of ["btn-doc-focus", "btn-sheet-focus", "btn-slide-focus"]) {
    const b = $(id);
    if (b) b.addEventListener("click", () => setFocusMode(!STATE.focusMode));
  }
  const exportLabels = {
    "btn-export-docx": "Exporting Word (.docx)…",
    "btn-export-doc": "Exporting legacy Word (.doc)…",
    "btn-export-md": "Exporting Markdown (.md)…",
    "btn-sheet-xlsx": "Exporting Excel (.xlsx)…",
    "btn-sheet-csv": "Exporting CSV (.csv)…",
    "btn-sheet-xls": "Exporting legacy Excel (.xls)…",
    "btn-deck-pptx": "Exporting PowerPoint (.pptx)…",
    "btn-deck-export": "Exporting HTML/PDF deck…",
    "btn-db-csv": "Exporting table (.csv)…",
  };
  for (const [id, msg] of Object.entries(exportLabels)) {
    const link = $(id);
    if (link) link.addEventListener("click", () => showToast(msg, "ok"));
  }
  window.addEventListener("openaw:themechange", () => {
    if (STATE.activeSheet && STATE.chartOpen) renderSheetGrid();
  });
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if ($("keep-edit-overlay") && !$("keep-edit-overlay").hidden) {
        $("keep-edit-overlay").hidden = true;
        STATE.keepEditingId = null;
        return;
      }
      if ($("doc-diff-panel") && !$("doc-diff-panel").hidden) {
        $("doc-diff-panel").hidden = true;
        return;
      }
    }
    if (e.altKey && !e.ctrlKey && !e.metaKey && (e.key || "").toLowerCase() === "f") {
      if (["notebooks", "sheets", "slides"].includes(STATE.activeTab)) {
        e.preventDefault();
        setFocusMode(!STATE.focusMode);
        showToast(STATE.focusMode ? "Focus Mode enabled (Alt+F to exit)" : "Focus Mode off");
      }
      return;
    }
    if ((e.ctrlKey || e.metaKey) && !e.altKey && (e.key || "").toLowerCase() === "s") {
      if (STATE.activeTab === "slides" && STATE.activeDeck) {
        e.preventDefault();
        $("btn-deck-save").click();
      } else if (STATE.activeTab === "sheets" && STATE.activeSheet) {
        e.preventDefault();
        $("btn-sheet-save").click();
      } else if (STATE.activeTab === "notebooks" && STATE.activeDocId) {
        e.preventDefault();
        $("form-doc-save").requestSubmit();
      }
    }
  });

  try {
    if (localStorage.getItem(VIM_STORAGE_KEY) === "1") setVimEnabled(true);
  } catch (_) {}

  syncDesktopDetails(".one-info-wrap", "(min-width: 761px)");
  syncTabFromHash();
  (async () => {
    await loadWorkspace();
    const pendingRes = await apiJson("/api/one/local/pending?since=0");
    if (pendingRes.ok && pendingRes.data && pendingRes.data.event && pendingRes.data.event.seq) {
      VIM.lastOpenSeq = pendingRes.data.event.seq;
    }
    const openParam = urlParams.get("open");
    if (openParam) {
      await openLocalFilePath(openParam);
    }
    setInterval(pollPendingLocalOpen, 1200);
  })();
})();
