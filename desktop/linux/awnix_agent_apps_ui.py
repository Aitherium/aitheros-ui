"""DarkGlass UI renderers for AitherOS Flagship Agentic, Studio, Engine, Game & AitherNet Apps.

All client-side fetches use relative `api/...` paths so every app works identically
both directly on `http://127.0.0.1:9446/apps/<id>/` and hosted inside `awnix-host`
under `http://127.0.0.1:<ephemeral>/ext/<id>/` with guaranteed-unique Wayland app_ids
and live `/api/aither/os-sdk.js` DarkGlass tokens + OS bridge capabilities.
"""
from __future__ import annotations

import html as _html
import json
from typing import Any, Dict


def _shared_css(accent: str, accent_alt: str) -> str:
    return f"""
  :root {{
    --bg-deep: #111214;
    --bg-base: #131518;
    --bg-surface: #16181c;
    --bg-elevated: #1f2228;
    --fg: #e6e8ec;
    --fg-dim: #b8bec9;
    --muted: #8b919d;
    --accent: #6ea8fe;
    --accent-alt: #79c0ff;
    --spirit-accent: {accent};
    --spirit-alt: {accent_alt};
    --good: #3fb950;
    --warn: #d29922;
    --urgent: #f85149;
    --border: rgba(255,255,255,.08);
    --border-strong: rgba(255,255,255,.14);
    --radius: 10px;
  }}
  * {{ box-sizing: border-box; scrollbar-width: thin; scrollbar-color: rgba(139,145,157,.28) #111214; }}
  html, body {{ margin:0; padding:0; height:100%; background:var(--bg-deep); color:var(--fg); font:13px/1.5 Inter,system-ui,-apple-system,sans-serif; }}
  .app-shell {{ display:grid; grid-template-rows:auto 1fr; height:100vh; overflow:hidden; }}
  .topbar {{ display:flex; align-items:center; justify-content:space-between; gap:12px; padding:9px 14px; background:var(--bg-surface); border-bottom:1px solid var(--border); }}
  .brand-wrap {{ display:flex; align-items:center; gap:10px; min-width:0; }}
  .badge-icon {{ width:28px; height:28px; border-radius:7px; display:flex; align-items:center; justify-content:center; font-size:15px; background:var(--bg-elevated); border:1px solid var(--border); position:relative; flex-shrink:0; }}
  .badge-icon::after {{ content:""; position:absolute; right:-2px; bottom:-2px; width:7px; height:7px; border-radius:50%; background:var(--spirit-accent); border:1.5px solid var(--bg-surface); }}
  .brand-title {{ font-size:13.5px; font-weight:600; letter-spacing:.005em; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; color:var(--fg); }}
  .brand-sub {{ font:500 11px/1.2 "JetBrains Mono",ui-monospace,monospace; color:var(--muted); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
  .top-actions {{ display:flex; align-items:center; gap:7px; flex-wrap:wrap; }}
  .pill-stat {{ display:inline-flex; align-items:center; gap:6px; padding:4px 9px; border-radius:999px; font:500 10.5px/1 "JetBrains Mono",monospace; background:var(--bg-deep); border:1px solid var(--border); color:var(--fg-dim); }}
  .dot {{ width:6px; height:6px; border-radius:50%; background:var(--muted); display:inline-block; }}
  .dot.ok {{ background:var(--good); }}
  .dot.warn {{ background:var(--warn); }}
  .dot.err {{ background:var(--urgent); }}
  .workspace {{ display:grid; grid-template-columns:1fr 370px; min-height:0; overflow:hidden; }}
  @media (max-width: 1020px) {{ .workspace {{ grid-template-columns:1fr; grid-template-rows:1fr 340px; }} }}
  .main-pane {{ overflow-y:auto; padding:14px 16px 28px; min-height:0; background:var(--bg-deep); }}
  .chat-pane {{ display:flex; flex-direction:column; border-left:1px solid var(--border); background:var(--bg-surface); min-height:0; }}
  .chat-head {{ padding:10px 14px; border-bottom:1px solid var(--border); display:flex; align-items:center; justify-content:space-between; }}
  .chat-log {{ flex:1; overflow-y:auto; padding:12px 14px; display:flex; flex-direction:column; gap:8px; }}
  .msg {{ padding:8px 11px; border-radius:8px; font-size:12.5px; line-height:1.48; white-space:pre-wrap; word-break:break-word; }}
  .msg.user {{ background:rgba(110,168,254,.14); border:1px solid rgba(110,168,254,.34); align-self:flex-end; max-width:92%; }}
  .msg.assistant {{ background:var(--bg-deep); border:1px solid var(--border); align-self:flex-start; max-width:96%; }}
  .msg-meta {{ font:600 10px/1 "JetBrains Mono",monospace; color:var(--muted); margin-bottom:4px; text-transform:uppercase; letter-spacing:.06em; }}
  .chat-prompts {{ display:flex; gap:5px; flex-wrap:wrap; padding:8px 12px 0; }}
  .prompt-chip {{ background:var(--bg-deep); color:var(--fg-dim); border:1px solid var(--border); border-radius:7px; padding:4px 9px; font-size:11px; cursor:pointer; text-align:left; }}
  .prompt-chip:hover {{ border-color:var(--border-strong); background:var(--bg-elevated); color:var(--fg); }}
  .chat-form {{ padding:10px 12px 12px; border-top:1px solid var(--border); display:flex; gap:8px; }}
  .chat-form textarea {{ flex:1; resize:none; height:42px; margin:0; }}
  .tabs {{ display:flex; gap:5px; flex-wrap:wrap; margin-bottom:12px; border-bottom:1px solid var(--border); padding-bottom:9px; }}
  .tab {{ background:var(--bg-surface); color:var(--muted); border:1px solid var(--border); border-radius:7px; padding:6px 11px; cursor:pointer; font:500 11.5px/1 Inter,system-ui,sans-serif; }}
  .tab:hover {{ color:var(--fg); border-color:var(--border-strong); }}
  .tab.active {{ color:#b7d4ff; border-color:rgba(110,168,254,.45); background:rgba(110,168,254,.14); }}
  .cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:8px; margin-bottom:12px; }}
  .card {{ background:var(--bg-surface); border:1px solid var(--border); border-radius:var(--radius); padding:12px 13px; }}
  .k {{ font:600 10px/1 "JetBrains Mono",monospace; letter-spacing:.09em; text-transform:uppercase; color:var(--muted); margin-bottom:6px; }}
  .v {{ font-size:16px; font-weight:600; color:var(--fg); }}
  .ok {{ color:var(--good); }} .warn {{ color:var(--warn); }} .err {{ color:var(--urgent); }}
  .grid-2 {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(300px,1fr)); gap:10px; }}
  .split-2 {{ display:grid; grid-template-columns:340px 1fr; gap:10px; }}
  @media (max-width: 820px) {{ .split-2 {{ grid-template-columns:1fr; }} }}
  .btn {{ background:var(--bg-elevated); color:#d6dae2; border:1px solid var(--border); border-radius:7px; padding:6px 11px; cursor:pointer; font:500 11.5px/1 Inter,system-ui,sans-serif; text-decoration:none; display:inline-flex; align-items:center; gap:6px; }}
  .btn:hover {{ border-color:var(--border-strong); background:#272b33; color:var(--fg); }}
  .btn.primary {{ background:rgba(110,168,254,.18); color:#b7d4ff; border-color:rgba(110,168,254,.45); font-weight:600; }}
  .btn.primary:hover {{ background:rgba(110,168,254,.28); color:#ffffff; }}
  .btn.alt {{ background:var(--bg-elevated); border-color:var(--border-strong); color:var(--fg); }}
  input, select, textarea {{ width:100%; background:var(--bg-deep); color:var(--fg); border:1px solid var(--border-strong); border-radius:7px; padding:7px 10px; font:12.5px/1.45 Inter,sans-serif; margin-bottom:8px; outline:none; }}
  input:focus, select:focus, textarea:focus {{ border-color:var(--accent); }}
  pre, code {{ font-family:"JetBrains Mono",ui-monospace,monospace; }}
  pre.box {{ background:var(--bg-deep); border:1px solid var(--border); border-radius:8px; padding:10px; overflow:auto; max-height:320px; font-size:11.5px; color:var(--fg-dim); margin:0; white-space:pre-wrap; }}
  .list {{ display:flex; flex-direction:column; gap:7px; }}
  .row-item {{ background:var(--bg-deep); border:1px solid var(--border); border-radius:8px; padding:8px 11px; display:flex; justify-content:space-between; align-items:center; gap:10px; }}
  .row-item.clickable {{ cursor:pointer; }}
  .row-item.clickable:hover {{ border-color:var(--border-strong); background:var(--bg-elevated); }}
  .status-line {{ font:11.5px/1.4 "JetBrains Mono",monospace; color:var(--accent); margin-top:6px; white-space:pre-wrap; }}
  .stage-box {{ min-height:260px; border:1px solid var(--border); border-radius:9px; background:var(--bg-deep); display:flex; flex-direction:column; align-items:center; justify-content:center; padding:12px; gap:10px; }}
  .stage-box img {{ max-width:100%; max-height:420px; border-radius:7px; }}
  .embed-frame {{ width:100%; height:640px; border:1px solid var(--border); border-radius:9px; background:var(--bg-deep); }}
  .gallery-grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(140px,1fr)); gap:9px; }}
  .gal-card {{ background:var(--bg-deep); border:1px solid var(--border); border-radius:8px; overflow:hidden; display:flex; flex-direction:column; }}
  .gal-card img {{ width:100%; height:112px; object-fit:cover; display:block; }}
  .gal-meta {{ padding:6px 8px; font-size:11px; display:flex; flex-direction:column; gap:4px; }}
  .md-preview {{ background:var(--bg-deep); border:1px solid var(--border); border-radius:8px; padding:14px 16px; min-height:360px; overflow-y:auto; line-height:1.6; }}
  .md-preview h1, .md-preview h2, .md-preview h3 {{ color:var(--fg); margin-top:12px; }}
  .pill-row {{ display:flex; flex-wrap:wrap; gap:6px; margin-bottom:10px; }}
  .pill-btn {{ background:var(--bg-deep); color:var(--fg-dim); border:1px solid var(--border); border-radius:7px; padding:5px 9px; cursor:pointer; font:500 11px/1 "JetBrains Mono",monospace; }}
  .pill-btn.active {{ color:#b7d4ff; border-color:rgba(110,168,254,.45); background:rgba(110,168,254,.14); }}
  .app-toast {{ position:fixed; bottom:16px; right:16px; background:var(--bg-elevated); border:1px solid var(--border-strong); color:var(--fg); padding:8px 13px; border-radius:8px; font-size:12px; display:none; z-index:99; }}
  .win-controls {{ display:inline-flex; align-items:center; gap:2px; margin-left:4px; padding-left:6px; border-left:1px solid var(--border); }}
  .win-btn {{ width:26px; height:24px; border-radius:6px; border:1px solid transparent; background:transparent; color:var(--muted); font-size:12px; cursor:pointer; display:inline-flex; align-items:center; justify-content:center; }}
  .win-btn:hover {{ background:var(--bg-elevated); color:var(--fg); border-color:var(--border); }}
  .win-btn.win-close:hover {{ background:rgba(248,81,73,.16); color:#ffa198; border-color:rgba(248,81,73,.4); }}
"""


def _app_body_markup(app_id: str) -> str:
    if app_id == "atlas":
        return """
        <div id="kpi-cards" class="cards"></div>
        <div class="tabs">
          <button class="tab active" data-tab="board" onclick="switchTab('board')">Expeditions &amp; Decisions</button>
          <button class="tab" data-tab="fleet" onclick="switchTab('fleet')">Fleet &amp; Mesh Nodes</button>
          <button class="tab" data-tab="schedules" onclick="switchTab('schedules')">awrise Autonomy</button>
        </div>
        <div id="tab-board" class="grid-2">
          <div class="card">
            <div class="k">Pending Decision Cards (:47931 / local store)</div>
            <div id="atlas-decisions" class="list"></div>
          </div>
          <div class="card">
            <div class="k">Work &amp; Expeditions Queue</div>
            <div id="atlas-work" class="list"></div>
            <div style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap;">
              <button class="btn primary" onclick="atlasSpawn('atlas')">Spawn awsh Atlas</button>
              <button class="btn" onclick="atlasSpawn('aither')">Spawn awsh Aither</button>
              <a class="btn alt" href="http://127.0.0.1:9446/" target="_blank" rel="noreferrer">Mission Control ↗</a>
            </div>
          </div>
        </div>
        <div id="tab-fleet" class="card" style="display:none;">
          <div class="k">Live AitherMesh Peers</div>
          <div id="atlas-peers" class="list"></div>
        </div>
        <div id="tab-schedules" class="card" style="display:none;">
          <div class="k">Scheduled awrise Wakes</div>
          <div id="atlas-jobs" class="list"></div>
        </div>
        """

    if app_id == "iris":
        return """
        <div id="kpi-cards" class="cards"></div>
        <div class="tabs">
          <button class="tab active" data-tab="gen" onclick="switchTab('gen')">Generate (ComfyUI · Sana · NB3)</button>
          <button class="tab" data-tab="vid" onclick="switchTab('vid')">Video Workflows (WAN 2.2 · FLF2V)</button>
          <button class="tab" data-tab="cast" onclick="switchTab('cast')">Character Forge</button>
          <button class="tab" data-tab="gallery" onclick="switchTab('gallery')">Local Gallery &amp; Canvas Pin</button>
        </div>
        <div id="tab-gen" class="split-2">
          <div class="card">
            <div class="k">Image Engine</div>
            <div class="pill-row">
              <button class="pill-btn active" data-eng="comfyui" onclick="setIrisEngine('comfyui')">Iris ComfyUI ($0)</button>
              <button class="pill-btn" data-eng="sana" onclick="setIrisEngine('sana')">Sana 1.6B TRT ($0)</button>
              <button class="pill-btn" data-eng="nanobanana3" onclick="setIrisEngine('nanobanana3')">Nano Banana 3</button>
            </div>
            <div class="k">Visual Prompt</div>
            <textarea id="iris-prompt" rows="4" placeholder="Describe character, lighting, camera framing, style…"></textarea>
            <div id="iris-nb3-opts" style="display:none;">
              <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
                <select id="iris-nb3-aspect"><option value="3:4">3:4 Portrait</option><option value="16:9">16:9 Wide</option><option value="1:1">1:1 Square</option></select>
                <select id="iris-nb3-res"><option value="1K">1K ($0.034)</option><option value="2K">2K ($0.050)</option></select>
              </div>
              <label style="display:flex;align-items:center;gap:6px;font-size:11.5px;color:var(--fg-dim);margin-bottom:8px;">
                <input type="checkbox" id="iris-nb3-confirm" style="width:auto;margin:0;" /> Confirm Gemini API spend
              </label>
            </div>
            <button class="btn primary" style="width:100%;justify-content:center;" onclick="runIrisGen()">Generate Visual</button>
            <div id="iris-gen-status" class="status-line"></div>
          </div>
          <div class="card">
            <div class="k">Render Stage</div>
            <div id="iris-stage" class="stage-box"><span style="color:var(--muted)">Select an engine and click Generate Visual.</span></div>
          </div>
        </div>
        <div id="tab-vid" class="split-2" style="display:none;">
          <div class="card">
            <div class="k">Video Operation</div>
            <div class="pill-row">
              <button class="pill-btn active" data-vop="animate" onclick="setIrisVidOp('animate')">WAN 2.2 i2v</button>
              <button class="pill-btn" data-vop="flf2v" onclick="setIrisVidOp('flf2v')">First-Last Frame</button>
              <button class="pill-btn" data-vop="direct_clip" onclick="setIrisVidOp('direct_clip')">Director Auto-Clip</button>
            </div>
            <div class="k">Start Gallery Media ID</div>
            <input id="iris-vid-start" placeholder="e.g. 411" />
            <div id="iris-vid-end-wrap" style="display:none;"><div class="k">End Gallery Media ID</div><input id="iris-vid-end" placeholder="e.g. 412" /></div>
            <div class="k">Motion Direction</div>
            <textarea id="iris-vid-prompt" rows="3">smooth cinematic dolly-in, subtle breathing, atmospheric cyber glow</textarea>
            <button class="btn primary" style="width:100%;justify-content:center;" onclick="runIrisVid()">Launch Video Job</button>
            <div id="iris-vid-status" class="status-line"></div>
          </div>
          <div class="card"><div class="k">Job Response</div><pre id="iris-vid-raw" class="box">Ready.</pre></div>
        </div>
        <div id="tab-cast" class="card" style="display:none;">
          <div class="k">Agents of Aitherium · Canonical Visual Prompts (click to load into Generate)</div>
          <div id="iris-roster-pills" class="pill-row"></div>
          <div id="iris-cast-preview" class="status-line"></div>
        </div>
        <div id="tab-gallery" class="card" style="display:none;">
          <div class="k">Local Media Gallery (Aither-Media / Screenshots / Pictures)</div>
          <div id="iris-gallery" class="gallery-grid"></div>
        </div>
        """

    if app_id == "saga":
        return """
        <div id="kpi-cards" class="cards"></div>
        <div class="tabs">
          <button class="tab active" data-tab="world" onclick="switchTab('world')">World &amp; Chapters</button>
          <button class="tab" data-tab="codex" onclick="switchTab('codex')">Atlas &amp; Lore Codex</button>
          <button class="tab" data-tab="stage" onclick="switchTab('stage')">Iris + DarkMatter 3D Stage</button>
        </div>
        <div id="tab-world" class="split-2">
          <div class="card">
            <div class="k">Local Worlds (~/.aither/saga/projects)</div>
            <div id="saga-projects" class="list" style="margin-bottom:10px;"></div>
            <div class="k">New World</div>
            <input id="saga-new-title" placeholder="World title…" />
            <input id="saga-new-genre" placeholder="Genre (e.g. Cyberpunk LitRPG)" />
            <button class="btn primary" style="width:100%;justify-content:center;" onclick="sagaCreateProject()">Create World</button>
          </div>
          <div class="card">
            <div class="k">Active World Editor</div>
            <input id="saga-title" placeholder="World title" />
            <input id="saga-genre" placeholder="Genre" />
            <textarea id="saga-premise" rows="2" placeholder="Premise…"></textarea>
            <div class="k">Chapter Title &amp; Narrative Scene</div>
            <input id="saga-chap-title" placeholder="Chapter title" />
            <textarea id="saga-chap-body" rows="8" placeholder="Write scene prose, choices, and world beats…"></textarea>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
              <button class="btn primary" onclick="sagaSaveProject()">Save World</button>
              <button class="btn alt" onclick="sagaIllustrateBeat()">Illustrate Beat (Iris)</button>
              <button class="btn" onclick="sagaStage3d()">Stage Beat in DarkMatter 3D</button>
            </div>
            <div id="saga-status" class="status-line"></div>
          </div>
        </div>
        <div id="tab-codex" class="grid-2" style="display:none;">
          <div class="card">
            <div class="k">World Atlas Locations</div>
            <div id="saga-atlas-list" class="list" style="margin-bottom:10px;"></div>
            <input id="saga-loc-name" placeholder="Location name" />
            <input id="saga-loc-notes" placeholder="Region / description" />
            <button class="btn" onclick="sagaAddLocation()">Add Location</button>
          </div>
          <div class="card">
            <div class="k">Lore Codex Entries</div>
            <div id="saga-codex-list" class="list" style="margin-bottom:10px;"></div>
            <input id="saga-codex-term" placeholder="Codex term" />
            <input id="saga-codex-sum" placeholder="Summary / canon rule" />
            <button class="btn" onclick="sagaAddCodex()">Add Codex Entry</button>
          </div>
        </div>
        <div id="tab-stage" class="card" style="display:none;">
          <div class="k">Scene Art &amp; DarkMatter 3D Handoff</div>
          <div id="saga-stage-box" class="stage-box"><span style="color:var(--muted)">Click "Illustrate Beat" or "Stage Beat in DarkMatter 3D" from the World Editor.</span></div>
        </div>
        """

    if app_id == "demi":
        return """
        <div id="kpi-cards" class="cards"></div>
        <div class="tabs">
          <button class="tab active" data-tab="repos" onclick="switchTab('repos')">Repositories &amp; Worktrees</button>
          <button class="tab" data-tab="harnesses" onclick="switchTab('harnesses')">awsh Coding Harnesses (:8362)</button>
        </div>
        <div id="tab-repos" class="split-2">
          <div class="card">
            <div class="k">Local Git Repositories</div>
            <div id="demi-repos" class="list"></div>
          </div>
          <div class="card">
            <div class="k">Repository Inspector</div>
            <div id="demi-repo-title" style="font-weight:700;margin-bottom:8px;">Select a repository on the left</div>
            <div class="k">Status &amp; Diff Stat</div>
            <pre id="demi-repo-status" class="box">Ready.</pre>
            <div class="k" style="margin-top:10px;">Recent Commits</div>
            <pre id="demi-repo-log" class="box">—</pre>
            <div class="k" style="margin-top:10px;">Worktrees</div>
            <pre id="demi-repo-wt" class="box">—</pre>
          </div>
        </div>
        <div id="tab-harnesses" class="card" style="display:none;">
          <div class="k">Live awsh Sessions &amp; Launchers</div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px;">
            <button class="btn primary" onclick="demiSpawn('demiurge')">+ Spawn Demiurge Harness</button>
            <button class="btn" onclick="demiSpawn('awsh')">+ Spawn awsh Terminal</button>
            <button class="btn" onclick="demiSpawn('aither')">+ Spawn Aither Agent</button>
            <a class="btn alt" href="http://127.0.0.1:9446/fusion" target="_blank" rel="noreferrer">Fusion Router ↗</a>
          </div>
          <div id="demi-sessions" class="list"></div>
        </div>
        """

    if app_id == "vera":
        return """
        <div id="kpi-cards" class="cards"></div>
        <div class="split-2">
          <div class="card">
            <div class="k">Articles &amp; Specs (~/.aither/vera/articles)</div>
            <div id="vera-articles" class="list" style="margin-bottom:12px;"></div>
            <button class="btn primary" style="width:100%;justify-content:center;margin-bottom:12px;" onclick="veraNewArticle()">+ New Draft</button>
            <div class="k">Local Briefings &amp; Markdown Docs</div>
            <div id="vera-docs" class="list"></div>
          </div>
          <div class="card">
            <div style="display:grid;grid-template-columns:1fr 180px;gap:8px;">
              <input id="vera-title" placeholder="Headline / Specification Title" />
              <select id="vera-kind">
                <option value="technical-article">Technical Article</option>
                <option value="spec">Engineering Spec</option>
                <option value="journal">Journal Entry</option>
                <option value="briefing">Executive Briefing</option>
              </select>
            </div>
            <div class="grid-2">
              <div>
                <div class="k">Markdown Source (<span id="vera-words">0 words</span>)</div>
                <textarea id="vera-body" rows="18" oninput="veraRenderPreview()" placeholder="# Title\n\nWrite grounded technical prose…"></textarea>
              </div>
              <div>
                <div class="k">Live Editorial Preview</div>
                <div id="vera-preview" class="md-preview"></div>
              </div>
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px;">
              <button class="btn primary" onclick="veraSave()">Save Draft</button>
              <button class="btn alt" onclick="veraExport()">Export to ~/Briefings</button>
              <button class="btn" onclick="veraCopyMd()">Copy Markdown</button>
              <a class="btn" href="http://127.0.0.1:8224/#publish" target="_blank" rel="noreferrer">AitherOne Blogs ↗</a>
            </div>
            <div id="vera-status" class="status-line"></div>
          </div>
        </div>
        """

    if app_id == "hera":
        return """
        <div id="kpi-cards" class="cards"></div>
        <div class="tabs">
          <button class="tab active" data-tab="wire" onclick="switchTab('wire')">The Wire (Live Broadcast Feed)</button>
          <button class="tab" data-tab="composer" onclick="switchTab('composer')">Launch Comms &amp; Decision Gate</button>
        </div>
        <div id="tab-wire" class="card">
          <div class="k">Live Platform Broadcast Stream (api.aitherium.com/api/live-activity)</div>
          <div id="hera-wire-status" class="status-line" style="margin-bottom:10px;"></div>
          <div id="hera-events" class="list"></div>
        </div>
        <div id="tab-composer" class="split-2" style="display:none;">
          <div class="card">
            <div class="k">Saved Broadcast Packets</div>
            <div id="hera-broadcasts" class="list"></div>
          </div>
          <div class="card">
            <div class="k">Multi-Channel Broadcast Composer (Human-Gated)</div>
            <input id="hera-title" placeholder="Broadcast headline / campaign name" />
            <input id="hera-channels" value="discord, wesyn, substack" placeholder="Channels (comma-separated)" />
            <textarea id="hera-body" rows="8" placeholder="Draft release notes, newsroom brief, or community announcement…"></textarea>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
              <button class="btn" onclick="heraSave(false)">Save Draft</button>
              <button class="btn primary" onclick="heraSave(true)">Queue for Decision Card Sign-Off</button>
            </div>
            <div id="hera-status" class="status-line"></div>
          </div>
        </div>
        """

    if app_id == "eusyra-studio":
        return """
        <div id="kpi-cards" class="cards"></div>
        <div class="tabs">
          <button class="tab active" data-tab="film" onclick="switchTab('film')">Film &amp; Image Director</button>
          <button class="tab" data-tab="sound" onclick="switchTab('sound')">Eusyra Sound DAW (:4195)</button>
          <button class="tab" data-tab="cast" onclick="switchTab('cast')">Agents Cast &amp; Voice Theatre</button>
          <button class="tab" data-tab="space" onclick="switchTab('space')">Creator Space &amp; Packs</button>
        </div>
        <div id="tab-film" class="split-2">
          <div class="card">
            <div class="k">Eusyra Keyframe &amp; Video Engine</div>
            <div class="pill-row">
              <button class="pill-btn active" data-eng="comfyui" onclick="setIrisEngine('comfyui')">Iris ComfyUI ($0)</button>
              <button class="pill-btn" data-eng="sana" onclick="setIrisEngine('sana')">Sana 1.6B TRT ($0)</button>
              <button class="pill-btn" data-eng="nanobanana3" onclick="setIrisEngine('nanobanana3')">Nano Banana 3</button>
            </div>
            <textarea id="iris-prompt" rows="3" placeholder="Shot framing, character, lighting, style…"></textarea>
            <div id="iris-nb3-opts" style="display:none;">
              <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
                <select id="iris-nb3-aspect"><option value="16:9">16:9 Cinema</option><option value="3:4">3:4 Portrait</option><option value="1:1">1:1 Square</option></select>
                <select id="iris-nb3-res"><option value="1K">1K ($0.034)</option><option value="2K">2K ($0.050)</option></select>
              </div>
              <label style="display:flex;align-items:center;gap:6px;font-size:11.5px;color:var(--fg-dim);margin-bottom:8px;">
                <input type="checkbox" id="iris-nb3-confirm" style="width:auto;margin:0;" /> Confirm Gemini API spend
              </label>
            </div>
            <button class="btn primary" style="width:100%;justify-content:center;margin-bottom:10px;" onclick="runIrisGen()">Render Keyframe</button>
            <div class="k">WAN 2.2 / FLF2V Video Dispatch</div>
            <input id="iris-vid-start" placeholder="Start Gallery Media ID" />
            <input id="iris-vid-prompt" value="cinematic camera dolly-in, subtle breathing, dramatic rim light" />
            <button class="btn alt" style="width:100%;justify-content:center;" onclick="runIrisVid()">Queue WAN 2.2 Clip</button>
            <div id="iris-gen-status" class="status-line"></div>
            <div id="iris-vid-status" class="status-line"></div>
          </div>
          <div class="card">
            <div class="k">Director Monitor</div>
            <div id="iris-stage" class="stage-box"><span style="color:var(--muted)">Render a keyframe or switch to Sound DAW / Cast Theatre.</span></div>
            <pre id="iris-vid-raw" class="box" style="margin-top:10px;">Ready.</pre>
          </div>
        </div>
        <div id="tab-sound" class="card" style="display:none;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
            <div>
              <div class="k" style="margin:0;">Eusyra Sound · Beat Sequencer, Vocal Studio &amp; WAV Master DAW</div>
              <div id="eusyra-sound-note" class="status-line" style="margin-top:4px;">Checking local :4195…</div>
            </div>
            <div style="display:flex;gap:8px;">
              <button class="btn primary" onclick="eusyraStartService('sound')">Start Local Sound DAW (:4195)</button>
              <a class="btn" href="http://127.0.0.1:4195/" target="_blank" rel="noreferrer">Open Local :4195 ↗</a>
              <a class="btn alt" href="https://app.aitherium.com/studio/sound" target="_blank" rel="noreferrer">Cloud Sound DAW ↗</a>
            </div>
          </div>
          <iframe id="eusyra-sound-frame" class="embed-frame" src="about:blank" title="Eusyra Sound DAW"></iframe>
        </div>
        <div id="tab-cast" class="split-2" style="display:none;">
          <div class="card">
            <div class="k">Agents of Aitherium Cast (Select 1–4)</div>
            <div id="eusyra-roster-pills" class="pill-row"></div>
            <select id="eusyra-speaker"></select>
            <textarea id="eusyra-line" rows="3">All creative pipelines nominal — lights up on Eusyra Stage.</textarea>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
              <button class="btn primary" onclick="eusyraSpeak()">Synthesize Chatterbox Voice</button>
              <button class="btn alt" onclick="eusyraAct3d()">Act in DarkMatter 3D</button>
            </div>
            <div id="eusyra-cast-status" class="status-line"></div>
          </div>
          <div class="card">
            <div class="k">Stage Preview</div>
            <div id="eusyra-stage-cast" class="stage-box"></div>
          </div>
        </div>
        <div id="tab-space" class="card" style="display:none;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:12px;">
            <div class="k" style="margin:0;">Creator Studio (Space → Studio → World :4190) &amp; Local Asset Packs</div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
              <button class="btn primary" onclick="eusyraStartService('creator-studio')">Start Local Creator Studio (:4190)</button>
              <a class="btn" href="http://127.0.0.1:4190/" target="_blank" rel="noreferrer">Local :4190 ↗</a>
              <a class="btn alt" href="https://studio.aitherium.com/" target="_blank" rel="noreferrer">studio.aitherium.com ↗</a>
            </div>
          </div>
          <div id="eusyra-space-status" class="status-line" style="margin-bottom:10px;"></div>
          <div id="iris-gallery" class="gallery-grid"></div>
        </div>
        """

    if app_id == "darkmatter-engine":
        return """
        <div id="kpi-cards" class="cards"></div>
        <div class="card" style="margin-bottom:12px;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
            <div>
              <div class="k" style="margin:0;">DarkMatter Core · Deterministic Multi-Physics, Bob 3D CAD &amp; Streamable MCP</div>
              <div id="dm-engine-status" class="status-line" style="margin-top:4px;">Probing http://127.0.0.1:8480/healthz…</div>
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
              <button class="btn primary" onclick="dmEngineStart()">Start Local Engine (:8480)</button>
              <a id="dm-engine-open" class="btn alt" href="http://127.0.0.1:8480/" target="_blank" rel="noreferrer">Open Full 3D Lab ↗</a>
              <button class="btn" onclick="copyText((STATE && STATE.darkmatter_engine && STATE.darkmatter_engine.mcp_url) || 'http://127.0.0.1:8480/mcp')">Copy MCP URL</button>
            </div>
          </div>
        </div>
        <iframe id="dm-engine-frame" class="embed-frame" src="about:blank" title="DarkMatter Engine 3D Physics Lab"></iframe>
        <div class="grid-2" style="margin-top:12px;">
          <div class="card"><div class="k">Physics Scenarios (/api/scenarios)</div><pre id="dm-scenarios" class="box">—</pre></div>
          <div class="card"><div class="k">Exposed MCP / Agent Tools (/api/tools)</div><pre id="dm-tools" class="box">—</pre></div>
        </div>
        """

    if app_id == "dark-matters":
        return """
        <div id="kpi-cards" class="cards"></div>
        <div class="card" style="margin-bottom:12px;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
            <div>
              <div class="k" style="margin:0;">Dark Matters · The Lattice Realm Surface Switcher</div>
              <div id="dm-game-status" class="status-line" style="margin-top:4px;">Probing local :8799 / Town :8797 / Fleet…</div>
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
              <button class="btn primary" onclick="dmGameStart()">Start Local Engine (:8799)</button>
              <button class="btn" onclick="dmGameView('local')">Local :8799</button>
              <button class="btn alt" onclick="dmGameView('fleet')">Fleet Realm</button>
              <button class="btn" onclick="dmGameView('town')">Town World</button>
              <button class="btn" onclick="dmGameView('watch')">Triad Watch</button>
            </div>
          </div>
        </div>
        <iframe id="dm-game-frame" class="embed-frame" src="about:blank" title="Dark Matters Game"></iframe>
        """

    # aithernet (formerly ShadowBroker)
    return """
    <div id="kpi-cards" class="cards"></div>
    <div class="tabs">
      <button class="tab active" data-tab="board" onclick="switchTab('board')">AitherNet OSINT Board</button>
      <button class="tab" data-tab="threats" onclick="switchTab('threats')">MicroSec ThreatFeed (:8240)</button>
      <button class="tab" data-tab="mesh" onclick="switchTab('mesh')">AitherMesh Nodes</button>
    </div>
    <div id="tab-board" class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
        <div>
          <div class="k" style="margin:0;">AitherNet · Global OSINT &amp; Spatial Intelligence Board</div>
          <div id="an-board-status" class="status-line" style="margin-top:4px;">Checking local :3100 standby stack…</div>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button class="btn primary" onclick="anControl('start')">Start Local OSINT Stack (:3100)</button>
          <button class="btn" onclick="anControl('stop')">Stop Local Stack</button>
          <a class="btn alt" href="http://127.0.0.1:3100/" target="_blank" rel="noreferrer">Open Local :3100 ↗</a>
          <a class="btn" href="https://arc.aitherium.com/" target="_blank" rel="noreferrer">AitherNet Universe ↗</a>
        </div>
      </div>
      <iframe id="an-board-frame" class="embed-frame" src="about:blank" title="AitherNet OSINT Board"></iframe>
    </div>
    <div id="tab-threats" class="card" style="display:none;">
      <div class="k">Live Local ThreatFeed (:8240/api/threats)</div>
      <div id="an-threats" class="list"></div>
    </div>
    <div id="tab-mesh" class="card" style="display:none;">
      <div class="k">Live AitherMesh Peers</div>
      <div id="an-peers" class="list"></div>
    </div>
    """


def render_flagship_app_html(app_id: str, spec: Dict[str, Any]) -> str:
    title = _html.escape(str(spec.get("title") or app_id))
    subtitle = _html.escape(str(spec.get("subtitle") or ""))
    icon = _html.escape(str(spec.get("icon") or "◈"))
    name = _html.escape(str(spec.get("name") or app_id))
    cloud_url = _html.escape(str(spec.get("cloud_url") or "https://app.aitherium.com/"))
    cloud_label = _html.escape(str(spec.get("cloud_label") or "Open Cloud"))
    accent = str(spec.get("accent") or "#6ea8fe")
    accent_alt = str(spec.get("accent_alt") or "#79c0ff")
    prompts_json = json.dumps(spec.get("quick_prompts") or [])
    spec_json = json.dumps(spec)
    body_markup = _app_body_markup(app_id)
    css = _shared_css(accent, accent_alt)

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>{title} · AitherOS</title>
<script src="/api/aither/os-sdk.js"></script>
<style>{css}</style>
</head>
<body data-aither-app="{_html.escape(app_id)}" data-aither-marker="aitheros-flagship-app-v2-calm">
<div class="app-shell">
  <header class="topbar" data-awnix-drag="1">
    <div class="brand-wrap">
      <div class="badge-icon">{icon}</div>
      <div style="min-width:0;">
        <div class="brand-title">{title}</div>
        <div class="brand-sub">{subtitle}</div>
      </div>
    </div>
    <div class="top-actions">
      <span class="pill-stat" id="pill-agent"><span class="dot" id="dot-agent"></span><span id="txt-agent">agent :10001</span></span>
      <span class="pill-stat" id="pill-awsh"><span class="dot" id="dot-awsh"></span><span id="txt-awsh">awsh :8362</span></span>
      <button class="btn" onclick="refreshState()">Refresh</button>
      <a class="btn alt" href="{cloud_url}" target="_blank" rel="noreferrer">{cloud_label} ↗</a>
      <div class="win-controls" aria-label="Window controls">
        <button class="win-btn" type="button" title="Minimize" onclick="winCtl('minimize')">─</button>
        <button class="win-btn" type="button" title="Maximize" onclick="winCtl('fullscreen')">□</button>
        <button class="win-btn win-close" type="button" title="Close" onclick="winCtl('close')">✕</button>
      </div>
    </div>
  </header>

  <div class="workspace">
    <main class="main-pane">{body_markup}</main>
    <aside class="chat-pane">
      <div class="chat-head">
        <div>
          <div style="font-weight:700;font-size:13px;">{name} Agentic Desk</div>
          <div style="font:500 10.5px/1.2 'JetBrains Mono',monospace;color:var(--muted);">Direct local awsh-agent (:10001)</div>
        </div>
        <button class="btn" style="padding:4px 8px;font-size:10.5px;" onclick="refreshState()">Sync</button>
      </div>
      <div id="chat-log" class="chat-log"></div>
      <div id="chat-prompts" class="chat-prompts"></div>
      <form class="chat-form" onsubmit="sendChat(event)">
        <textarea id="chat-input" placeholder="Direct {name} — enter instruction or question…"></textarea>
        <button class="btn primary" type="submit" id="chat-send-btn">Send</button>
      </form>
    </aside>
  </div>
</div>
<div id="app-toast" class="app-toast" role="status"></div>

<script>
function showAppToast(msg) {{
  const t = document.getElementById('app-toast');
  if (!t) return;
  t.textContent = msg;
  t.style.display = 'block';
  clearTimeout(showAppToast._t);
  showAppToast._t = setTimeout(() => {{ t.style.display = 'none'; }}, 2800);
}}
function winCtl(act) {{
  fetch('/api/win/' + act, {{ method: 'POST', headers: {{ 'Content-Type': 'application/json' }}, body: '{{}}' }}).catch(() => {{}});
  if (act === 'close') {{ try {{ window.close(); }} catch (_) {{}} }}
}}
const APP_SPEC = {spec_json};
const APP_ID = APP_SPEC.id;
const QUICK_PROMPTS = {prompts_json};
let STATE = null;
let IRIS_ENGINE = 'comfyui';
let IRIS_VID_OP = 'animate';
let EUSYRA_CAST = ['aither', 'iris'];
let SAGA_ACTIVE = null;
let VERA_ACTIVE = null;

function esc(s) {{
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}

function switchTab(id) {{
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab === id));
  document.querySelectorAll('[id^="tab-"]').forEach(el => {{
    el.style.display = el.id === 'tab-' + id ? '' : 'none';
  }});
}}

async function copyText(txt) {{
  if (window.AitherOS && window.AitherOS.copyText) {{
    await window.AitherOS.copyText(txt);
    if (window.AitherOS.notify) window.AitherOS.notify(APP_SPEC.name, 'Copied to clipboard');
    return;
  }}
  if (navigator.clipboard) await navigator.clipboard.writeText(txt).catch(() => {{}});
}}

async function pinToCanvas(path, title) {{
  if (window.AitherOS && window.AitherOS.pinCanvas) {{
    const r = await window.AitherOS.pinCanvas(path, {{ title: title || APP_SPEC.name }});
    if (window.AitherOS.notify) window.AitherOS.notify(APP_SPEC.name, r.ok ? 'Pinned to Desktop Canvas' : (r.error || 'Pin failed'));
    return;
  }}
  showAppToast('Pin to Desktop Canvas requires awnix-host OS bridge.');
}}

function renderKpis(rows) {{
  const el = document.getElementById('kpi-cards');
  if (!el) return;
  el.innerHTML = rows.map(([k, v, cls]) => `<div class="card"><div class="k">${{esc(k)}}</div><div class="v ${{cls || ''}}">${{esc(v)}}</div></div>`).join('');
}}

function renderChat(history) {{
  const log = document.getElementById('chat-log');
  if (!history || !history.length) {{
    log.innerHTML = `<div class="msg assistant"><div class="msg-meta">${{esc(APP_SPEC.name)}} · ready</div>${{esc(APP_SPEC.subtitle)}}</div>`;
  }} else {{
    log.innerHTML = history.map(m => {{
      const role = m.role === 'user' ? 'user' : 'assistant';
      const meta = role === 'user' ? 'you' : `${{m.agent || APP_SPEC.agent_id}}${{m.model ? ' · ' + m.model : ''}}${{m.elapsed_ms ? ' · ' + m.elapsed_ms + 'ms' : ''}}`;
      return `<div class="msg ${{role}}"><div class="msg-meta">${{esc(meta)}}</div>${{esc(m.text)}}</div>`;
    }}).join('');
  }}
  log.scrollTop = log.scrollHeight;
}}

function renderQuickPrompts() {{
  const box = document.getElementById('chat-prompts');
  box.innerHTML = QUICK_PROMPTS.map((p, i) => `<button type="button" class="prompt-chip" onclick="usePrompt(${{i}})">${{esc(p.slice(0, 56))}}${{p.length > 56 ? '…' : ''}}</button>`).join('');
}}

function usePrompt(idx) {{
  const inp = document.getElementById('chat-input');
  inp.value = QUICK_PROMPTS[idx] || '';
  inp.focus();
}}

function currentAppContext() {{
  if (APP_ID === 'vera') {{
    const t = document.getElementById('vera-title')?.value || '';
    const b = (document.getElementById('vera-body')?.value || '').slice(0, 1200);
    return `Active Draft: ${{t}}\\n${{b}}`;
  }}
  if (APP_ID === 'saga' && SAGA_ACTIVE) {{
    return `Active World: ${{SAGA_ACTIVE.title}} (${{SAGA_ACTIVE.genre}})\\nPremise: ${{SAGA_ACTIVE.premise}}`;
  }}
  return '';
}}

async function sendChat(ev) {{
  if (ev) ev.preventDefault();
  const inp = document.getElementById('chat-input');
  const btn = document.getElementById('chat-send-btn');
  const msg = inp.value.trim();
  if (!msg) return;
  inp.value = '';
  btn.disabled = true;
  const log = document.getElementById('chat-log');
  log.innerHTML += `<div class="msg user"><div class="msg-meta">you</div>${{esc(msg)}}</div>`;
  log.innerHTML += `<div class="msg assistant" id="pending-msg"><div class="msg-meta">${{esc(APP_SPEC.name)}} · thinking</div>Routing to local awsh-agent (:10001)…</div>`;
  log.scrollTop = log.scrollHeight;
  try {{
    const r = await fetch('api/chat', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ message: msg, context: currentAppContext() }}),
    }});
    const d = await r.json();
    const pend = document.getElementById('pending-msg');
    if (pend) pend.remove();
    if (!r.ok || !d.ok) {{
      log.innerHTML += `<div class="msg assistant"><div class="msg-meta">error</div>${{esc(d.error || ('HTTP ' + r.status))}}</div>`;
    }} else {{
      renderChat(d.history);
    }}
  }} catch (e) {{
    const pend = document.getElementById('pending-msg');
    if (pend) pend.textContent = 'Error: ' + e;
  }} finally {{
    btn.disabled = false;
  }}
}}

async function refreshState() {{
  try {{
    const r = await fetch('api/state', {{ cache: 'no-store' }});
    const d = await r.json();
    STATE = d;
    const rt = d.runtime || {{}};
    document.getElementById('dot-agent').className = 'dot ' + (rt.agent_online ? 'ok' : 'err');
    document.getElementById('txt-agent').textContent = rt.agent_online ? `agent :10001 (${{rt.agent_model || 'live'}})` : 'agent :10001 offline';
    document.getElementById('dot-awsh').className = 'dot ' + (rt.awsh_online ? 'ok' : 'warn');
    document.getElementById('txt-awsh').textContent = rt.awsh_online ? `awsh :8362 (${{rt.awsh_sessions || 0}})` : 'awsh offline';
    renderChat(d.chat_history || []);
    hydrateApp(d);
  }} catch (e) {{
    console.error(e);
  }}
}}

function hydrateApp(d) {{
  if (APP_ID === 'atlas' && d.atlas) {{
    const a = d.atlas;
    const peersOnline = (a.mesh_peers || []).filter(p => p.online).length;
    renderKpis([
      ['Decision Cards', (a.decisions || []).length, (a.decisions || []).length ? 'warn' : 'ok'],
      ['Mesh Peers Online', `${{peersOnline}} / ${{(a.mesh_peers || []).length}}`, peersOnline ? 'ok' : 'warn'],
      ['awrise Wakes', (a.awrise_jobs || []).length, 'ok'],
      ['awsh Sessions', (d.runtime && d.runtime.awsh_sessions) || 0, 'ok'],
    ]);
    document.getElementById('atlas-decisions').innerHTML = (a.decisions || []).length
      ? a.decisions.map(c => `<div class="row-item"><div><strong>${{esc(c.title || c.id)}}</strong><div style="font-size:11.5px;color:var(--muted)">${{esc((c.summary || '').slice(0, 120))}}</div></div><span class="pill-stat">${{esc(c.status || 'pending')}}</span></div>`).join('')
      : '<div class="row-item"><span style="color:var(--muted)">No pending decision cards.</span></div>';
    const items = (a.work && (a.work.items || a.work.tasks || a.work.expeditions)) || [];
    document.getElementById('atlas-work').innerHTML = items.length
      ? items.slice(0, 12).map(w => `<div class="row-item"><div><strong>${{esc(w.title || w.name || w.id)}}</strong><div style="font-size:11px;color:var(--muted)">${{esc(w.status || w.kind || '')}}</div></div></div>`).join('')
      : '<div class="row-item"><span style="color:var(--muted)">No queued local work items — use Atlas chat to plan an expedition.</span></div>';
    document.getElementById('atlas-peers').innerHTML = (a.mesh_peers || []).map(p => `<div class="row-item"><div><strong>${{esc(p.name)}}</strong> <span style="color:var(--muted);font-family:monospace">${{esc(p.ip)}}</span></div><span class="${{p.online ? 'ok' : 'warn'}}">${{p.online ? 'ONLINE' : 'OFFLINE'}}</span></div>`).join('') || '<div class="row-item">No mesh peers reported.</div>';
    document.getElementById('atlas-jobs').innerHTML = (a.awrise_jobs || []).map(j => `<div class="row-item"><div><strong>${{esc(j.name)}}</strong><div style="font-size:11px;color:var(--muted)">${{esc(j.schedule || 'manual')}}</div></div><span class="pill-stat">${{esc(j.last_state)}}</span></div>`).join('') || '<div class="row-item">No awrise jobs found.</div>';
  }}

  if (APP_ID === 'iris' && d.iris) {{
    const ir = d.iris;
    renderKpis([
      ['Local Iris (:8786)', ir.iris_8786 ? 'LIVE' : 'OFFLINE', ir.iris_8786 ? 'ok' : 'warn'],
      ['ComfyUI (:8188)', ir.comfyui_8188 ? 'WARM' : 'ON-DEMAND', ir.comfyui_8188 ? 'ok' : 'warn'],
      ['Sana 1.6B TRT', ir.sana && ir.sana.ready ? 'READY ($0)' : 'OFFLINE', ir.sana && ir.sana.ready ? 'ok' : 'warn'],
      ['Local Gallery', (ir.gallery || []).length + ' assets', 'ok'],
    ]);
    document.getElementById('iris-roster-pills').innerHTML = (ir.roster || []).map(a => `<button class="pill-btn" onclick="loadIrisPrompt('${{esc(a.id)}}')">${{esc(a.name)}} · ${{esc(a.role)}}</button>`).join('');
    renderGalleryGrid('iris-gallery', ir.gallery || []);
  }}

  if (APP_ID === 'saga' && d.saga) {{
    const sg = d.saga;
    renderKpis([
      ['Local Worlds', (sg.projects || []).length, 'ok'],
      ['DarkMatter Town (:8797)', sg.darkmatter_town_8797 ? 'LIVE' : 'OFFLINE', sg.darkmatter_town_8797 ? 'ok' : 'warn'],
      ['Iris Studio (:8786)', sg.iris_8786 ? 'LIVE' : 'OFFLINE', sg.iris_8786 ? 'ok' : 'warn'],
      ['Cloud Parity', 'app.aitherium.com/saga', 'ok'],
    ]);
    document.getElementById('saga-projects').innerHTML = (sg.projects || []).map(p => `<div class="row-item clickable" onclick="sagaSelect('${{esc(p.id)}}')"><div><strong>${{esc(p.title)}}</strong><div style="font-size:11px;color:var(--muted)">${{esc(p.genre)}}</div></div></div>`).join('');
    if (!SAGA_ACTIVE && sg.projects && sg.projects.length) sagaSelect(sg.projects[0].id);
  }}

  if (APP_ID === 'demi' && d.demi) {{
    const dm = d.demi;
    renderKpis([
      ['Local Repos', (dm.repos || []).length, 'ok'],
      ['awsh Sessions', (dm.awsh_sessions || []).length, 'ok'],
      ['Fusion Router (:8150)', dm.fusion_8150 ? 'LIVE' : 'OFFLINE', dm.fusion_8150 ? 'ok' : 'warn'],
      ['Installed Harnesses', (dm.awsh_harnesses || []).length, 'ok'],
    ]);
    document.getElementById('demi-repos').innerHTML = (dm.repos || []).map(r => `<div class="row-item clickable" onclick="demiInspect('${{esc(r.path)}}','${{esc(r.name)}}')"><div><strong>${{esc(r.name)}}</strong><div style="font-size:11px;color:var(--muted)">${{esc(r.branch)}} · ${{esc(r.head)}}</div></div><span class="${{r.dirty ? 'warn' : 'ok'}}">${{r.dirty ? r.dirty + ' dirty' : 'clean'}}</span></div>`).join('') || '<div class="row-item">No git repositories discovered.</div>';
    document.getElementById('demi-sessions').innerHTML = (dm.awsh_sessions || []).map(s => `<div class="row-item"><div><strong>${{esc(s.id || s.name || 'session')}}</strong><div style="font-size:11px;color:var(--muted)">${{esc(s.harness || s.backend || '')}} · ${{esc(s.cwd || '')}}</div></div><span class="pill-stat">${{esc(s.status || s.state || 'active')}}</span></div>`).join('') || '<div class="row-item">No active awsh sessions.</div>';
  }}

  if (APP_ID === 'vera' && d.vera) {{
    const vr = d.vera;
    renderKpis([
      ['Saved Drafts', (vr.articles || []).length, 'ok'],
      ['Workspace Docs', (vr.workspace_docs || []).length, 'ok'],
      ['AitherOne (:8224)', vr.aitherone_8224 ? 'LIVE' : 'OFFLINE', vr.aitherone_8224 ? 'ok' : 'warn'],
    ]);
    document.getElementById('vera-articles').innerHTML = (vr.articles || []).map(a => `<div class="row-item clickable" onclick="veraSelect('${{esc(a.id)}}')"><div><strong>${{esc(a.title)}}</strong><div style="font-size:11px;color:var(--muted)">${{esc(a.kind)}} · ${{esc(a.status)}}</div></div></div>`).join('');
    document.getElementById('vera-docs').innerHTML = (vr.workspace_docs || []).map(doc => `<div class="row-item"><span style="font-size:11.5px;overflow:hidden;text-overflow:ellipsis;">${{esc(doc.name)}}</span></div>`).join('') || '<div class="row-item">No ~/Briefings docs yet.</div>';
    if (!VERA_ACTIVE && vr.articles && vr.articles.length) veraSelect(vr.articles[0].id);
  }}

  if (APP_ID === 'hera' && d.hera) {{
    const hr = d.hera;
    const w = hr.wire || {{}};
    renderKpis([
      ['The Wire', hr.wire_online ? 'ON AIR' : 'OFFLINE', hr.wire_online ? 'ok' : 'warn'],
      ['Active Visitors', hr.wire_online ? (w.activeVisitors ?? 0) : '—', 'ok'],
      ['Events / Min', hr.wire_online ? (w.eventsPerMinute ?? 0) : '—', 'ok'],
      ['Queued Broadcasts', (hr.broadcasts || []).length, 'ok'],
    ]);
    document.getElementById('hera-wire-status').textContent = hr.wire_online
      ? `Live telemetry connected · Genesis ${{w.genesisOnline ? 'ONLINE' : 'STANDBY'}} · LLM slots ${{w.llmActive ?? 0}}/${{w.llmTotalSlots ?? 0}}`
      : `Wire unreachable (${{hr.wire_error || 'offline'}}) — showing honest offline state.`;
    const evs = (w.recentEvents || []);
    document.getElementById('hera-events').innerHTML = evs.length
      ? evs.slice(0, 20).map(e => `<div class="row-item"><span>${{esc(typeof e === 'string' ? e : (e.text || e.message || e.title || JSON.stringify(e)))}}</span></div>`).join('')
      : '<div class="row-item"><span style="color:var(--muted)">No live wire events right now.</span></div>';
    document.getElementById('hera-broadcasts').innerHTML = (hr.broadcasts || []).map(b => `<div class="row-item"><div><strong>${{esc(b.title)}}</strong><div style="font-size:11px;color:var(--muted)">${{esc((b.channels || []).join(', '))}}</div></div><span class="pill-stat">${{esc(b.status)}}</span></div>`).join('') || '<div class="row-item">No saved broadcasts yet.</div>';
  }}

  if (APP_ID === 'eusyra-studio' && d.eusyra) {{
    const eu = d.eusyra;
    renderKpis([
      ['Eusyra Sound (:4195)', eu.sound_4195 ? 'LIVE DAW' : 'READY TO START', eu.sound_4195 ? 'ok' : 'warn'],
      ['Creator Studio (:4190)', eu.creator_studio_4190 ? 'LIVE' : 'READY TO START', eu.creator_studio_4190 ? 'ok' : 'warn'],
      ['Sana 1.6B TRT', eu.sana && eu.sana.ready ? 'READY ($0)' : 'OFFLINE', eu.sana && eu.sana.ready ? 'ok' : 'warn'],
      ['Voice Cloner (:8768)', eu.voice_cloner_8768 ? 'LIVE' : 'STANDBY', eu.voice_cloner_8768 ? 'ok' : 'warn'],
    ]);
    const sf = document.getElementById('eusyra-sound-frame');
    const sn = document.getElementById('eusyra-sound-note');
    if (eu.sound_4195) {{
      sn.textContent = 'Local Eusyra Sound DAW is LIVE on http://127.0.0.1:4195/';
      if (sf && sf.src === 'about:blank') sf.src = 'http://127.0.0.1:4195/';
    }} else {{
      sn.textContent = eu.sound_local_available
        ? 'Local Eusyra Sound DAW is installed and ready — click "Start Local Sound DAW (:4195)" or use Cloud Sound DAW.'
        : 'Using Cloud Sound DAW (https://app.aitherium.com/studio/sound).';
    }}
    renderEusyraCast(eu.roster || []);
    renderGalleryGrid('iris-gallery', eu.gallery || []);
  }}

  if (APP_ID === 'darkmatter-engine' && d.darkmatter_engine) {{
    const de = d.darkmatter_engine;
    renderKpis([
      ['Engine HTTP (:8480)', de.online ? 'LIVE' : 'STOPPED', de.online ? 'ok' : 'warn'],
      ['Checkout', de.repo_found ? 'FOUND' : 'MISSING', de.repo_found ? 'ok' : 'err'],
      ['Scenarios', Array.isArray(de.scenarios) ? de.scenarios.length : (de.scenarios && de.scenarios.scenarios ? de.scenarios.scenarios.length : 0), 'ok'],
      ['MCP Endpoint', de.online ? '/mcp READY' : 'OFFLINE', de.online ? 'ok' : 'warn'],
    ]);
    document.getElementById('dm-engine-status').textContent = de.online
      ? `LIVE at ${{de.url}} · MCP at ${{de.mcp_url}}`
      : (de.repo_found ? `Engine stopped (${{de.repo_path}}) — click Start Local Engine (:8480).` : 'darkmatter-core repo not found.');
    const openA = document.getElementById('dm-engine-open');
    if (openA && de.url) openA.href = de.url;
    const fr = document.getElementById('dm-engine-frame');
    if (de.online && fr && fr.src === 'about:blank') fr.src = de.url;
    document.getElementById('dm-scenarios').textContent = JSON.stringify(de.scenarios || [], null, 2);
    document.getElementById('dm-tools').textContent = JSON.stringify(de.tools || [], null, 2);
  }}

  if (APP_ID === 'dark-matters' && d.dark_matters) {{
    const gm = d.dark_matters;
    renderKpis([
      ['Local Engine (:8799)', gm.local_8799 ? 'LIVE' : 'STOPPED', gm.local_8799 ? 'ok' : 'warn'],
      ['Town World (:8797)', gm.town_8797 ? 'LIVE' : 'STOPPED', gm.town_8797 ? 'ok' : 'warn'],
      ['Local Checkout', gm.repo_found ? 'FOUND' : 'MISSING', gm.repo_found ? 'ok' : 'warn'],
      ['Fleet Realm', 'aitherium.com', 'ok'],
    ]);
    document.getElementById('dm-game-status').textContent = gm.local_8799
      ? `Local 3D RPG engine LIVE at ${{gm.local_url}}`
      : `Local :8799 stopped (${{gm.repo_path || 'not found'}}) — start local engine or launch Fleet Realm.`;
    const fr = document.getElementById('dm-game-frame');
    if (fr && fr.src === 'about:blank') {{
      fr.src = gm.local_8799 ? gm.local_url : gm.fleet_url;
    }}
  }}

  if (APP_ID === 'aithernet' && d.aithernet) {{
    const an = d.aithernet;
    const peersOnline = (an.mesh_peers || []).filter(p => p.online).length;
    renderKpis([
      ['OSINT Frontend (:3100)', an.frontend_3100 ? 'LIVE' : 'STANDBY', an.frontend_3100 ? 'ok' : 'warn'],
      ['MicroSec Feed (:8240)', an.microsec_8240 ? 'LIVE' : 'STANDBY', an.microsec_8240 ? 'ok' : 'warn'],
      ['Threat Markers', (an.threats || []).length, 'ok'],
      ['AitherMesh Peers', `${{peersOnline}} / ${{(an.mesh_peers || []).length}}`, peersOnline ? 'ok' : 'warn'],
    ]);
    document.getElementById('an-board-status').textContent = an.frontend_3100
      ? 'Local AitherNet OSINT board LIVE at http://127.0.0.1:3100/'
      : 'Local AitherNet OSINT standby stack is sleeping — click "Start Local OSINT Stack (:3100)" or browse AitherNet Universe.';
    const fr = document.getElementById('an-board-frame');
    if (fr && fr.src === 'about:blank') {{
      fr.src = an.frontend_3100 ? an.frontend_url : an.universe_url;
    }}
    document.getElementById('an-threats').innerHTML = (an.threats || []).length
      ? an.threats.map(t => `<div class="row-item"><div><strong>${{esc(t.label || t.title || t.id || 'threat')}}</strong><div style="font-size:11px;color:var(--muted)">${{esc(t.summary || t.description || '')}}</div></div><span class="pill-stat">${{esc(t.severity || t.level || 'info')}}</span></div>`).join('')
      : '<div class="row-item"><span style="color:var(--muted)">No live :8240 threat alerts reported.</span></div>';
    document.getElementById('an-peers').innerHTML = (an.mesh_peers || []).map(p => `<div class="row-item"><div><strong>${{esc(p.name)}}</strong> <span style="color:var(--muted);font-family:monospace">${{esc(p.ip)}}</span></div><span class="${{p.online ? 'ok' : 'warn'}}">${{p.online ? 'ONLINE' : 'OFFLINE'}}</span></div>`).join('') || '<div class="row-item">No mesh peers reported.</div>';
  }}
}}

function renderGalleryGrid(elId, items) {{
  const el = document.getElementById(elId);
  if (!el) return;
  if (!items.length) {{
    el.innerHTML = '<div style="color:var(--muted)">No local images found in ~/Aither-Media, ~/Screenshots, or ~/Pictures.</div>';
    return;
  }}
  el.innerHTML = items.map(it => {{
    const url = 'api/media?path=' + encodeURIComponent(it.path);
    return `<div class="gal-card"><img src="${{url}}" loading="lazy" alt="${{esc(it.name)}}" /><div class="gal-meta"><div style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;" title="${{esc(it.name)}}">${{esc(it.name)}}</div><button class="btn" style="padding:4px 6px;font-size:10px;justify-content:center;" onclick="pinToCanvas('${{esc(it.path)}}','${{esc(it.name)}}')">Pin Canvas</button></div></div>`;
  }}).join('');
}}

// Atlas actions
async function atlasSpawn(agent) {{
  await fetch('api/spawn', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ agent }}) }});
}}

// Iris + Eusyra actions
function setIrisEngine(e) {{
  IRIS_ENGINE = e;
  document.querySelectorAll('[data-eng]').forEach(b => b.classList.toggle('active', b.dataset.eng === e));
  const nb3 = document.getElementById('iris-nb3-opts');
  if (nb3) nb3.style.display = e === 'nanobanana3' ? 'block' : 'none';
}}
function setIrisVidOp(op) {{
  IRIS_VID_OP = op;
  document.querySelectorAll('[data-vop]').forEach(b => b.classList.toggle('active', b.dataset.vop === op));
  const w = document.getElementById('iris-vid-end-wrap');
  if (w) w.style.display = op === 'flf2v' ? 'block' : 'none';
}}
function loadIrisPrompt(id) {{
  const roster = (STATE && ((STATE.iris && STATE.iris.roster) || (STATE.eusyra && STATE.eusyra.roster))) || [];
  const a = roster.find(x => x.id === id);
  if (!a) return;
  document.getElementById('iris-prompt').value = 'Cinematic cyberpunk obsidian portrait of ' + a.prompt + ', dramatic rim lighting, masterpiece';
  const prev = document.getElementById('iris-cast-preview');
  if (prev) prev.textContent = 'Loaded ' + a.name + ' visual lock into Generate tab.';
  switchTab('gen');
}}
async function runIrisGen() {{
  const prompt = (document.getElementById('iris-prompt')?.value || '').trim();
  const st = document.getElementById('iris-gen-status');
  if (!prompt) return;
  st.textContent = 'Generating via ' + IRIS_ENGINE + '…';
  const body = {{ engine: IRIS_ENGINE, prompt }};
  if (IRIS_ENGINE === 'nanobanana3') {{
    body.aspect_ratio = document.getElementById('iris-nb3-aspect')?.value || '3:4';
    body.resolution = document.getElementById('iris-nb3-res')?.value || '1K';
    body.confirm_spend = !!document.getElementById('iris-nb3-confirm')?.checked;
  }}
  const r = await fetch('api/generate', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify(body) }});
  const d = await r.json();
  if (!r.ok || d.ok === false) {{ st.textContent = 'Error: ' + (d.error || d.detail || r.status); return; }}
  const item = (d.items && d.items[0]) || d;
  const src = item.data_url || item.url || (item.b64_json ? 'data:image/png;base64,' + item.b64_json : '');
  st.textContent = 'Render complete ✓';
  if (src) document.getElementById('iris-stage').innerHTML = `<img src="${{src}}" />`;
}}
async function runIrisVid() {{
  const mid = Number(document.getElementById('iris-vid-start')?.value || 0);
  const prompt = (document.getElementById('iris-vid-prompt')?.value || '').trim();
  const st = document.getElementById('iris-vid-status');
  st.textContent = 'Queuing ' + IRIS_VID_OP + '…';
  const body = IRIS_VID_OP === 'flf2v'
    ? {{ op:'flf2v', image:mid, end_image:Number(document.getElementById('iris-vid-end')?.value || 0), prompt, seconds:2, fps:8 }}
    : {{ op:IRIS_VID_OP, image:mid, ref:mid, brief:prompt, prompt, seconds:2, fps:8 }};
  const r = await fetch('api/animate', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify(body) }});
  const d = await r.json();
  const raw = document.getElementById('iris-vid-raw');
  if (raw) raw.textContent = JSON.stringify(d, null, 2);
  st.textContent = r.ok ? 'Video job queued ✓' : ('Error: ' + (d.error || r.status));
}}

// Eusyra Studio actions
async function eusyraStartService(svc) {{
  const el = document.getElementById(svc === 'sound' ? 'eusyra-sound-note' : 'eusyra-space-status');
  if (el) el.textContent = 'Starting local ' + svc + ' service…';
  const r = await fetch('api/service', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ service: svc }}) }});
  const d = await r.json();
  if (el) el.textContent = d.ok ? `LIVE at ${{d.url}}` : ('Error: ' + (d.error || r.status));
  if (d.ok && svc === 'sound') {{
    const sf = document.getElementById('eusyra-sound-frame');
    if (sf) sf.src = d.url;
  }}
  refreshState();
}}
function renderEusyraCast(roster) {{
  const pills = document.getElementById('eusyra-roster-pills');
  if (!pills) return;
  pills.innerHTML = roster.slice(0, 24).map(a => `<button class="pill-btn ${{EUSYRA_CAST.includes(a.id)?'active':''}}" onclick="toggleEusyraCast('${{esc(a.id)}}')">${{esc(a.name)}}</button>`).join('');
  const active = roster.filter(a => EUSYRA_CAST.includes(a.id));
  const sel = document.getElementById('eusyra-speaker');
  if (sel) sel.innerHTML = active.map(a => `<option value="${{esc(a.id)}}">${{esc(a.name)}} (${{esc(a.voice)}})</option>`).join('');
  const stg = document.getElementById('eusyra-stage-cast');
  if (stg) stg.innerHTML = active.map(a => `<div style="border:1px solid ${{esc(a.accent)}}66;border-radius:9px;padding:10px 14px;background:var(--bg-surface);"><strong style="color:${{esc(a.accent)}}">${{esc(a.name)}}</strong><div style="font:11px monospace;color:var(--muted)">${{esc(a.role)}} · ${{esc(a.voice)}}</div></div>`).join('');
}}
function toggleEusyraCast(id) {{
  if (EUSYRA_CAST.includes(id)) {{ if (EUSYRA_CAST.length > 1) EUSYRA_CAST = EUSYRA_CAST.filter(x => x !== id); }}
  else {{ EUSYRA_CAST = EUSYRA_CAST.length >= 4 ? [...EUSYRA_CAST.slice(1), id] : [...EUSYRA_CAST, id]; }}
  renderEusyraCast((STATE && STATE.eusyra && STATE.eusyra.roster) || []);
}}
async function eusyraSpeak() {{
  const sid = document.getElementById('eusyra-speaker')?.value || 'aither';
  const text = document.getElementById('eusyra-line')?.value || '';
  const st = document.getElementById('eusyra-cast-status');
  st.textContent = 'Synthesizing voice…';
  const r = await fetch('api/voice', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ text, voice: 'chatterbox:' + sid }}) }});
  const d = await r.json();
  st.textContent = r.ok ? 'Voice synthesized ✓' : ('Voice error: ' + (d.error || r.status));
}}
async function eusyraAct3d() {{
  const sid = document.getElementById('eusyra-speaker')?.value || 'aither';
  const text = document.getElementById('eusyra-line')?.value || '';
  const st = document.getElementById('eusyra-cast-status');
  st.textContent = 'Dispatching to DarkMatter 3D…';
  const r = await fetch('api/darkmatter', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ agent_id: sid, text, voice: 'chatterbox:' + sid }}) }});
  const d = await r.json();
  st.textContent = r.ok ? 'Dispatched to DarkMatter 3D ✓' : ('DarkMatter bridge: ' + (d.error || r.status));
}}

// Saga actions
function sagaSelect(id) {{
  const list = (STATE && STATE.saga && STATE.saga.projects) || [];
  const p = list.find(x => x.id === id);
  if (!p) return;
  SAGA_ACTIVE = JSON.parse(JSON.stringify(p));
  document.getElementById('saga-title').value = p.title || '';
  document.getElementById('saga-genre').value = p.genre || '';
  document.getElementById('saga-premise').value = p.premise || '';
  const ch = (p.chapters && p.chapters[0]) || {{ title: 'Chapter 1', body: '' }};
  document.getElementById('saga-chap-title').value = ch.title || '';
  document.getElementById('saga-chap-body').value = ch.body || '';
  renderSagaCodex();
}}
function renderSagaCodex() {{
  if (!SAGA_ACTIVE) return;
  document.getElementById('saga-atlas-list').innerHTML = (SAGA_ACTIVE.world_atlas || []).map(l => `<div class="row-item"><div><strong>${{esc(l.name)}}</strong><div style="font-size:11px;color:var(--muted)">${{esc(l.notes || l.region || '')}}</div></div></div>`).join('') || '<div class="row-item">No atlas locations yet.</div>';
  document.getElementById('saga-codex-list').innerHTML = (SAGA_ACTIVE.codex || []).map(c => `<div class="row-item"><div><strong>${{esc(c.term)}}</strong><div style="font-size:11px;color:var(--muted)">${{esc(c.summary || '')}}</div></div></div>`).join('') || '<div class="row-item">No codex entries yet.</div>';
}}
async function sagaCreateProject() {{
  const title = (document.getElementById('saga-new-title')?.value || '').trim();
  if (!title) return;
  const genre = (document.getElementById('saga-new-genre')?.value || 'Interactive World').trim();
  const r = await fetch('api/projects', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ title, genre, premise: '', chapters: [{{ title:'Chapter 1', body:'' }}] }}) }});
  const d = await r.json();
  if (d.ok) {{ SAGA_ACTIVE = d.project; document.getElementById('saga-new-title').value = ''; await refreshState(); sagaSelect(d.project.id); }}
}}
async function sagaSaveProject() {{
  if (!SAGA_ACTIVE) return;
  SAGA_ACTIVE.title = document.getElementById('saga-title').value.trim() || SAGA_ACTIVE.title;
  SAGA_ACTIVE.genre = document.getElementById('saga-genre').value.trim();
  SAGA_ACTIVE.premise = document.getElementById('saga-premise').value.trim();
  SAGA_ACTIVE.chapters = [{{ title: document.getElementById('saga-chap-title').value.trim() || 'Chapter 1', body: document.getElementById('saga-chap-body').value }}];
  const r = await fetch('api/projects', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify(SAGA_ACTIVE) }});
  const d = await r.json();
  document.getElementById('saga-status').textContent = d.ok ? 'World saved locally ✓' : ('Error: ' + (d.error || r.status));
  await refreshState();
}}
function sagaAddLocation() {{
  if (!SAGA_ACTIVE) return;
  const name = document.getElementById('saga-loc-name').value.trim();
  if (!name) return;
  SAGA_ACTIVE.world_atlas = [...(SAGA_ACTIVE.world_atlas || []), {{ name, notes: document.getElementById('saga-loc-notes').value.trim() }}];
  document.getElementById('saga-loc-name').value = '';
  document.getElementById('saga-loc-notes').value = '';
  renderSagaCodex();
  sagaSaveProject();
}}
function sagaAddCodex() {{
  if (!SAGA_ACTIVE) return;
  const term = document.getElementById('saga-codex-term').value.trim();
  if (!term) return;
  SAGA_ACTIVE.codex = [...(SAGA_ACTIVE.codex || []), {{ term, summary: document.getElementById('saga-codex-sum').value.trim() }}];
  document.getElementById('saga-codex-term').value = '';
  document.getElementById('saga-codex-sum').value = '';
  renderSagaCodex();
  sagaSaveProject();
}}
async function sagaIllustrateBeat() {{
  const beat = (document.getElementById('saga-chap-body')?.value || '').slice(0, 300);
  document.getElementById('saga-status').textContent = 'Requesting scene art via Iris…';
  switchTab('stage');
  const r = await fetch('api/generate', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ engine:'sana', prompt:'Cinematic world keyframe: ' + beat }}) }});
  const d = await r.json();
  const item = (d.items && d.items[0]) || d;
  const src = item.data_url || item.url || (item.b64_json ? 'data:image/png;base64,' + item.b64_json : '');
  document.getElementById('saga-stage-box').innerHTML = src ? `<img src="${{src}}" />` : `<pre class="box">${{esc(JSON.stringify(d, null, 2))}}</pre>`;
}}
async function sagaStage3d() {{
  const beat = (document.getElementById('saga-chap-body')?.value || '').slice(0, 220);
  switchTab('stage');
  const r = await fetch('api/darkmatter', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ agent_id:'saga', text: beat || 'Saga scene cue' }}) }});
  const d = await r.json();
  document.getElementById('saga-stage-box').innerHTML = `<pre class="box">${{esc(JSON.stringify(d, null, 2))}}</pre>`;
}}

// Demi actions
async function demiInspect(path, name) {{
  document.getElementById('demi-repo-title').textContent = `${{name}} (${{path}})`;
  const r = await fetch('api/repo-inspect', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ path }}) }});
  const d = await r.json();
  document.getElementById('demi-repo-status').textContent = d.ok ? `${{d.status}}\\n\\n${{d.diff_stat}}` : (d.error || 'error');
  document.getElementById('demi-repo-log').textContent = d.log || '—';
  document.getElementById('demi-repo-wt').textContent = d.worktrees || '—';
}}
async function demiSpawn(agent) {{
  await fetch('api/spawn', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ agent }}) }});
}}

// Vera actions
function veraSelect(id) {{
  const list = (STATE && STATE.vera && STATE.vera.articles) || [];
  const a = list.find(x => x.id === id);
  if (!a) return;
  VERA_ACTIVE = a;
  document.getElementById('vera-title').value = a.title || '';
  document.getElementById('vera-kind').value = a.kind || 'technical-article';
  document.getElementById('vera-body').value = a.body || '';
  veraRenderPreview();
}}
function veraNewArticle() {{
  VERA_ACTIVE = {{ id: '', title: '', kind: 'technical-article', status: 'draft', body: '# New Draft\\n\\n' }};
  document.getElementById('vera-title').value = '';
  document.getElementById('vera-body').value = VERA_ACTIVE.body;
  veraRenderPreview();
}}
function veraRenderPreview() {{
  const raw = document.getElementById('vera-body')?.value || '';
  const words = raw.trim() ? raw.trim().split(/\\s+/).length : 0;
  const wc = document.getElementById('vera-words');
  if (wc) wc.textContent = `${{words}} words · ~${{Math.max(1, Math.round(words / 220))}} min read`;
  const html = esc(raw)
    .replace(/^### (.+)$/gm, '<h3>$1</h3>')
    .replace(/^## (.+)$/gm, '<h2>$1</h2>')
    .replace(/^# (.+)$/gm, '<h1>$1</h1>')
    .replace(/\\*\\*(.+?)\\*\\*/g, '<strong>$1</strong>')
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\\n/g, '<br/>');
  const pv = document.getElementById('vera-preview');
  if (pv) pv.innerHTML = html;
}}
async function veraSave() {{
  const title = document.getElementById('vera-title').value.trim() || 'Untitled Draft';
  const kind = document.getElementById('vera-kind').value;
  const body = document.getElementById('vera-body').value;
  const id = (VERA_ACTIVE && VERA_ACTIVE.id) || '';
  const r = await fetch('api/articles', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ id, title, kind, body }}) }});
  const d = await r.json();
  document.getElementById('vera-status').textContent = d.ok ? 'Saved to ~/.aither/vera/articles ✓' : (d.error || 'save failed');
  if (d.ok) {{ VERA_ACTIVE = d.article; await refreshState(); }}
}}
async function veraExport() {{
  const title = document.getElementById('vera-title').value.trim() || 'draft';
  const body = document.getElementById('vera-body').value;
  const id = (VERA_ACTIVE && VERA_ACTIVE.id) || '';
  const r = await fetch('api/export', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ id, title, body }}) }});
  const d = await r.json();
  document.getElementById('vera-status').textContent = d.ok ? `Exported -> ${{d.path}} (${{d.bytes}} B) ✓` : (d.error || 'export failed');
}}
function veraCopyMd() {{
  copyText(document.getElementById('vera-body')?.value || '');
}}

// Hera actions
async function heraSave(gate) {{
  const title = document.getElementById('hera-title').value.trim() || 'Broadcast Update';
  const channels = document.getElementById('hera-channels').value.split(',').map(x => x.trim()).filter(Boolean);
  const body = document.getElementById('hera-body').value;
  const r = await fetch('api/broadcasts', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ title, channels, body, gate_decision: gate }}) }});
  const d = await r.json();
  document.getElementById('hera-status').textContent = d.ok
    ? (gate ? `Queued Decision Card ${{d.broadcast.decision_id}} for human sign-off ✓` : 'Draft saved locally ✓')
    : (d.error || 'error');
  await refreshState();
}}

// DarkMatter Engine & Game actions
async function dmEngineStart() {{
  document.getElementById('dm-engine-status').textContent = 'Starting local darkmatter-core (:8480)…';
  const r = await fetch('api/control', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ action:'start' }}) }});
  const d = await r.json();
  document.getElementById('dm-engine-status').textContent = d.ok ? `Engine LIVE at ${{d.url}} ✓` : ('Error: ' + (d.error || r.status));
  if (d.ok) {{
    const fr = document.getElementById('dm-engine-frame');
    if (fr) fr.src = d.url;
  }}
  await refreshState();
}}
async function dmGameStart() {{
  document.getElementById('dm-game-status').textContent = 'Launching local Dark Matters engine (:8799)…';
  const r = await fetch('api/control', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ action:'start' }}) }});
  const d = await r.json();
  document.getElementById('dm-game-status').textContent = d.ok ? (d.note || `Local engine LIVE at ${{d.url}} ✓`) : ('Error: ' + (d.error || r.status));
  if (d.ok && !d.starting) dmGameView('local');
  await refreshState();
}}
function dmGameView(mode) {{
  const gm = (STATE && STATE.dark_matters) || {{}};
  const fr = document.getElementById('dm-game-frame');
  if (!fr) return;
  if (mode === 'local') fr.src = gm.local_url || 'http://127.0.0.1:8799/';
  else if (mode === 'town') fr.src = gm.town_8797 ? gm.town_local_url : (gm.town_cloud_url || 'https://aitherium.com/town/');
  else if (mode === 'watch') fr.src = gm.watch_url || 'https://aitherium.com/?app=darkmatters&mode=watch';
  else fr.src = gm.fleet_url || 'https://aitherium.com/?app=darkmatters';
}}

// AitherNet (formerly ShadowBroker) actions
async function anControl(action) {{
  document.getElementById('an-board-status').textContent = `${{action}}ing local AitherNet OSINT stack…`;
  const r = await fetch('api/control', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ action }}) }});
  const d = await r.json();
  document.getElementById('an-board-status').textContent = d.ok ? `Stack ${{action}} complete ✓` : ('Error: ' + (d.error || r.status));
  if (d.ok && action === 'start') {{
    const fr = document.getElementById('an-board-frame');
    if (fr) fr.src = 'http://127.0.0.1:3100/';
  }}
  await refreshState();
}}

renderQuickPrompts();
refreshState();
</script>
</body>
</html>"""
