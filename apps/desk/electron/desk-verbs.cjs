"use strict";

/**
 * desk-verbs.cjs -- the Alt+Space VERBS (owner 2026-11-07: make the drawing and
 * pinning tools "better integrated into Alt+Space"). A verb is the first word:
 *
 *   draw [through|board|snip|clear]   screen ink (ink-window.cjs)
 *   ink ...                            same as draw
 *   gif <words>                        inline GIF results; Enter pins the top one
 *   gifs                               the GIF picker
 *   pin <url | this tab | app name>    a desktop pin (pin-item.cjs pinItemFromUrl)
 *   youtube <words | url>  (yt)        a URL pins the video; words search YouTube
 *   board | whiteboard | canvas        a new whiteboard / the canvas
 *   pins                               the pins on the desk, to show or close
 *
 * A bare verb that is also an ordinary word ("draw", "board", "canvas", "pins")
 * keeps the normal search underneath its verb rows: an app called "Draw..." still
 * shows. A verb with an argument answers with its own rows only.
 *
 * parseDeskVerb() and verbRows() are pure, so desk-verbs.test.cjs asserts every
 * verb under `node --test`; launcher-window.cjs runs the actions.
 */

const { pinItemFromUrl, youtubeId } = require("./pin-item.cjs");
const { launchPin } = require("./pins-core.cjs");

/** "example.com/x" -> "https://example.com/x"; anything with a scheme is left alone. */
function withScheme(text) {
  const t = String(text == null ? "" : text).trim();
  if (/^[a-z][a-z0-9+.-]*:/i.test(t)) return t;
  return /^(localhost|[\w-]+(\.[\w-]+)+)(:\d+)?([/?#]|$)/i.test(t) ? `https://${t}` : t;
}

const ALIASES = Object.freeze({
  draw: "draw", ink: "draw",
  gif: "gif", gifs: "gif",
  pin: "pin",
  youtube: "youtube", yt: "youtube",
  board: "board", whiteboard: "board",
  canvas: "canvas",
  pins: "pins",
  screen: "screen", see: "screen",
  region: "region",
  talk: "voice", voice: "voice", mic: "voice",
  fairy: "fairy", fairies: "fairy",
});
const DRAW_MODES = Object.freeze(["through", "board", "snip", "clear", "laser", "spotlight"]);
const VOICE_MODES = Object.freeze(["talk", "listen", "mute", "unmute", "mute-all", "voices", "cast"]);
const FAIRY_MODES = Object.freeze(["ring", "show", "hide", "gather", "scatter", "dock", "orb"]);
const TAB_WORDS = /^(this\s+tab|tab|current\s+tab|this\s+page|page)$/i;
const MAX_ARG = 300;

/**
 * The verb in a launcher query, or null when the text is an ordinary search.
 * @param {string} text
 * @returns {null | {verb: string, arg: string, bare: boolean, target?: string, value?: string, mode?: string}}
 */
function parseDeskVerb(text) {
  const raw = String(text == null ? "" : text).trim();
  if (!raw || /^[>?@!]/.test(raw)) return null;
  const m = /^(\S+)(?:\s+([\s\S]*))?$/.exec(raw);
  if (!m) return null;
  const verb = ALIASES[m[1].toLowerCase()];
  if (!verb) return null;
  const arg = String(m[2] || "").replace(/\s+/g, " ").trim().slice(0, MAX_ARG);
  const out = { verb, arg, bare: !arg };
  if (verb === "draw") {
    const mode = arg.toLowerCase();
    if (arg && !DRAW_MODES.includes(mode)) return null; // "draw.io", "draw something": an ordinary search
    out.mode = mode || "toggle";
    // "gifs" with nothing after it opens the picker.
  } else if (verb === "gif" && !arg) {
    out.target = "picker";
  } else if (verb === "pin") {
    if (!arg) out.target = "help";
    else if (TAB_WORDS.test(arg)) out.target = "tab";
    else if (pinItemFromUrl(withScheme(arg))) { out.target = "url"; out.value = withScheme(arg); }
    else { out.target = "app"; out.value = arg; }
  } else if (verb === "youtube") {
    if (!arg) out.target = "help";
    else if (youtubeId(withScheme(arg))) { out.target = "video"; out.value = withScheme(arg); }
    else { out.target = "search"; out.value = arg; }
  } else if ((verb === "board" || verb === "canvas" || verb === "pins" || verb === "screen" || verb === "region") && arg) {
    // "board games", "canvas print", "screen recorder", "region settings": an ordinary search.
    return null;
  } else if (verb === "voice") {
    const mode = arg.toLowerCase();
    if (arg && !VOICE_MODES.includes(mode)) return null;
    out.mode = mode || "talk";
  } else if (verb === "fairy") {
    const lower = arg.toLowerCase();
    if (!arg) out.mode = "open";
    else if (FAIRY_MODES.includes(lower)) out.mode = lower;
    else if (/^[a-z0-9_-]{2,24}$/.test(lower)) { out.mode = "agent"; out.value = lower; }
    else return null;
  }
  return out;
}

function row(key, title, subtitle, action, kind = "verb") {
  return { key: `verb:${key}`, kind, title, subtitle, action };
}

/**
 * The launcher rows a verb answers with. Actions are plain data the launcher runs:
 *   {type: "command", id, arg?}     a command-registry row (runCommand)
 *   {type: "pin", card}             pins-window addPin
 *   {type: "pin-tab"}               the active browser tab
 *   {type: "gif-pin", id}           a GIF result id (gif-search lookup)
 *   {type: "gif-picker", query}
 *   {type: "browse", url}           an Aither browser tab
 *   {type: "pin-show", id} / {type: "pin-close", id}
 *
 * @param {ReturnType<typeof parseDeskVerb>} v
 * @param {{gifs?: object, apps?: object[], pins?: object[], hasCanvas?: boolean}} [ctx]
 *   gifs  a gif-search answer for v.arg ({ok, results} | {ok:false, reason, needsKey})
 *   apps  ranked universal-search app items ({title, subtitle, target}) for `pin <app>`
 *   pins  pins-window listPins()
 * @returns {{rows: object[], status: string}}
 */
function verbRows(v, { gifs = null, apps = [], pins = [], hasCanvas = false } = {}) {
  if (!v) return { rows: [], status: "" };
  if (v.verb === "draw") {
    const modes = {
      toggle: row("draw", "Draw on screen", "Ink over every display · Ctrl+Alt+D", { type: "command", id: "ink.toggle" }),
      through: row("draw-through", "Draw, clicks go through", "Ink stays, your apps keep the mouse · Ctrl+Alt+K", { type: "command", id: "ink.passthrough" }),
      board: row("draw-board", "Save the drawing to a board", "Your marks become an editable whiteboard", { type: "command", id: "ink.board" }),
      snip: row("draw-snip", "Snip with ink", "Cut a region, annotations included", { type: "command", id: "ink.snip" }),
      clear: row("draw-clear", "Clear drawings", "Every display · undoable · Ctrl+Alt+C", { type: "command", id: "ink.clear" }),
      laser: row("draw-laser", "Laser pointer", "Ctrl+Alt+L", { type: "command", id: "ink.laser" }),
      spotlight: row("draw-spot", "Spotlight", "Ctrl+Alt+S", { type: "command", id: "ink.spotlight" }),
    };
    const first = modes[v.mode] || modes.toggle;
    const rest = v.mode === "toggle" ? [modes.through, modes.board, modes.snip, modes.clear] : [];
    return { rows: [first, ...rest], status: "Enter runs it" };
  }
  if (v.verb === "gif") {
    if (v.target === "picker") {
      return { rows: [row("gif-picker", "Open the GIF picker", "Search, then click to pin · Ctrl+Alt+I", { type: "gif-picker", query: "" })],
        status: "Type gif <word> to search here" };
    }
    const picker = row("gif-picker", `Browse GIFs for “${v.arg}”`, "The picker: Shift+click puts one on your board",
      { type: "gif-picker", query: v.arg });
    if (!gifs) return { rows: [picker], status: "Searching GIFs…" };
    if (!gifs.ok) {
      return { rows: [picker], status: gifs.needsKey ? "0 GIF sources answered — the web search is offline; a GIF key (TENOR_API_KEY) also works"
        : `1 GIF source down — ${gifs.reason || "no answer"}` };
    }
    const rows = gifs.results.map((g) => row(`gif:${g.id}`, g.title || "GIF",
      `${g.width}×${g.height} · ${g.provider} · Enter pins it to the desktop`, { type: "gif-pin", id: g.id }, "gif"));
    const via = gifs.provider === "web" ? " · from the web (a GIF key gives better results)" : "";
    return { rows: [...rows, picker], status: rows.length ? `${rows.length} GIFs · Enter pins the top one${via}` : `0 GIFs for “${v.arg}”` };
  }
  if (v.verb === "pin") {
    if (v.target === "help") {
      return { rows: [
        row("pin-tab", "Pin this browser tab to the desktop", "The page you are on in the Aither browser", { type: "pin-tab" }),
      ], status: "pin <address>, pin this tab, or pin <app name>" };
    }
    if (v.target === "tab") {
      return { rows: [row("pin-tab", "Pin this browser tab to the desktop", "The page you are on in the Aither browser", { type: "pin-tab" })],
        status: "Enter pins it" };
    }
    if (v.target === "url") {
      const card = pinItemFromUrl(v.value);
      const what = { youtube: "YouTube video", gif: "GIF", image: "image", url: "web page", app: "app" }[card.kind] || card.kind;
      return { rows: [row(`pin-url`, `Pin this ${what} to the desktop`, card.src, { type: "pin", card })], status: "Enter pins it" };
    }
    const rows = (Array.isArray(apps) ? apps : []).slice(0, 8).map((a, i) => {
      // A native app's launch tile (pins-core launchPin): only a Start-menu shortcut or
      // an AppsFolder id qualifies -- "cmd.exe" would otherwise read as a host name.
      const card = launchPin(String(a.target || ""), a.title);
      return card ? row(`pin-app-${i}`, `Pin ${a.title} to the desktop`, `${a.subtitle || "App"} · a tile that launches it`,
        { type: "pin", card }) : null;
    }).filter(Boolean);
    return { rows, status: rows.length ? "Enter pins the app as a launch tile" : `0 apps match “${v.value}” — pin takes an address, “this tab” or an app name` };
  }
  if (v.verb === "youtube") {
    if (v.target === "video") {
      const card = pinItemFromUrl(v.value);
      return { rows: [
        row("yt-pin", "Pin this video to the desktop", card.src, { type: "pin", card }),
        row("yt-open", "Open it in the Aither browser", card.src, { type: "browse", url: card.src }),
      ], status: "Enter pins it" };
    }
    if (v.target === "help") return { rows: [], status: "youtube <a link to pin> or youtube <words to search>" };
    const url = `https://www.youtube.com/results?search_query=${encodeURIComponent(v.value)}`;
    return { rows: [row("yt-search", `Search YouTube for “${v.value}”`, "Opens in the Aither browser — then “pin this tab”", { type: "browse", url })],
      status: "Enter searches YouTube" };
  }
  if (v.verb === "board") {
    return { rows: [
      row("board-new", "New whiteboard", "Ctrl+Alt+B", { type: "command", id: "board.new" }),
      row("boards", "Boards…", "Every open board and note", { type: "command", id: "boards.open" }),
    ], status: "Enter opens it" };
  }
  if (v.verb === "canvas") {
    const rows = [];
    if (hasCanvas) rows.push(row("canvas", "Open the canvas", "aither://canvas", { type: "command", id: "canvas.open" }));
    rows.push(row("board-new", "New whiteboard", "Ctrl+Alt+B", { type: "command", id: "board.new" }));
    return { rows, status: "Enter opens it" };
  }
  if (v.verb === "pins") {
    const sorted = [...(Array.isArray(pins) ? pins : [])].sort((a, b) => (b.z || 0) - (a.z || 0));
    const rows = sorted.map((p) => row(`pin-show:${p.id}`, `${p.title}`,
      `${p.kind}${p.hidden ? " · hidden" : ""}${p.locked ? " · locked" : ""} · Enter shows it`, { type: "pin-show", id: p.id }, "pin"));
    for (const p of sorted) {
      rows.push(row(`pin-close:${p.id}`, `Close pin: ${p.title}`, p.kind, { type: "pin-close", id: p.id }, "pin"));
    }
    rows.push(row("gif-picker", "Pin a GIF…", "The GIF picker · Ctrl+Alt+I", { type: "gif-picker", query: "" }));
    return { rows, status: sorted.length ? `${sorted.length} pin${sorted.length === 1 ? "" : "s"} on the desk` : "0 pins — pin <address> or gif <word>" };
  }
  if (v.verb === "screen") {
    return {
      rows: [
        row("screen-ask", "Ask Aither about my screen", "Captures current display and answers in the fairy bubble · Alt+1", { type: "command", id: "orb.ask-screen" }),
        row("screen-region", "Explain a screen region", "Select a region to analyze in the fairy bubble · Alt+2", { type: "orb", verb: "ask-region" }),
        row("screen-bubble", "Open Ask Aither bubble", "Type, speak, or pick a fairy", { type: "orb", verb: "open" }),
      ],
      status: "Enter asks Aither what is on your screen",
    };
  }
  if (v.verb === "region") {
    return {
      rows: [
        row("region-ask", "Explain a screen region", "Drag a box and ask Aither about it · Alt+2", { type: "orb", verb: "ask-region" }),
        row("region-snip", "Snip a region", "Save or copy a region capture · PrintScreen", { type: "command", id: "snip.region" }),
      ],
      status: "Enter starts a region capture for Aither",
    };
  }
  if (v.verb === "voice") {
    const modes = {
      talk: row("voice-talk", "Talk to Aither (Push-to-Talk / Open mic)", "Start or stop listening · Ctrl+Shift+Space", { type: "command", id: "voice.talk" }),
      listen: row("voice-listen", "Talk to Aither (Push-to-Talk / Open mic)", "Start or stop listening · Ctrl+Shift+Space", { type: "command", id: "voice.talk" }),
      mute: row("voice-mute", "Mute / unmute microphone", "Toggle desktop mic · Ctrl+Shift+M", { type: "command", id: "voice.mute" }),
      unmute: row("voice-unmute", "Mute / unmute microphone", "Toggle desktop mic · Ctrl+Shift+M", { type: "command", id: "voice.mute" }),
      "mute-all": row("voice-mute-all", "Mute / unmute all voices", "Silence or restore all agent speech · Ctrl+Alt+M", { type: "command", id: "voice.mute-all" }),
      voices: row("voice-cast", "Cast & voices…", "Pick voices, talk mode, and audio devices", { type: "command", id: "cast.open" }),
      cast: row("voice-cast", "Cast & voices…", "Pick voices, talk mode, and audio devices", { type: "command", id: "cast.open" }),
    };
    const first = modes[v.mode] || modes.talk;
    const rest = v.bare ? [modes.mute, modes["mute-all"], modes.cast] : [];
    return { rows: [first, ...rest], status: "Enter toggles voice · hold Alt+Space in hold-to-talk mode" };
  }
  if (v.verb === "fairy") {
    if (v.mode === "agent") {
      const name = v.value.charAt(0).toUpperCase() + v.value.slice(1);
      return {
        rows: [
          row(`fairy-agent:${v.value}`, `Talk to ${name} in the fairy bubble`, `Targets ${name} for text & voice`, { type: "orb", verb: "open", arg: v.value }),
          row("fairy-ring", "Open Fairy Ring", "Radial fairy menu · hold Alt+Space", { type: "command", id: "fairy.menu" }),
        ],
        status: `Enter opens the Ask bubble targeted at ${name}`,
      };
    }
    const modes = {
      open: row("fairy-open", "Open Ask Aither bubble", "Screen, region, voice, and active fairies", { type: "orb", verb: "open" }),
      ring: row("fairy-ring", "Open Fairy Ring", "Radial fairy menu · hold Alt+Space", { type: "command", id: "fairy.menu" }),
      show: row("fairy-show", "Show companion fairies", "Bring back the orbiting agent fairies", { type: "command", id: "companions.show" }),
      hide: row("fairy-hide", "Hide companion fairies", "Keep the desktop clear", { type: "command", id: "companions.hide" }),
      gather: row("fairy-gather", "Fairies: Gather in a ring", "Orbit tightly around Aither", { type: "orb-view", mode: "gather" }),
      scatter: row("fairy-scatter", "Fairies: Scatter loosely", "Wide loose spread around Aither", { type: "orb-view", mode: "scatter" }),
      dock: row("fairy-dock", "Fairies: Dock along screen edge", "Tidy line along the taskbar", { type: "orb-view", mode: "dock" }),
      orb: row("fairy-orb", "Fairies: Fold into one orb", "Collapse companion fairies into Aither", { type: "orb-view", mode: "orb" }),
    };
    const first = modes[v.mode] || modes.open;
    const rest = v.bare ? [modes.ring, modes.gather, modes.dock, modes.orb] : [];
    return { rows: [first, ...rest], status: "Enter runs it · fairy <agent> targets that fairy" };
  }
  return { rows: [], status: "" };
}

/** The verb rows as ONE launcher group (the page renders it like any other). */
function verbGroup(v, rows) {
  if (!rows || !rows.length) return null;
  const label = { draw: "Draw", gif: "GIFs", pin: "Pin to desktop", youtube: "YouTube", board: "Boards",
    canvas: "Canvas", pins: "Pins", screen: "Screen Vision", region: "Region Vision", voice: "Voice", fairy: "Fairies" }[v.verb] || "Desk";
  return { id: "verbs", label, total: rows.length, items: rows.map((r) => ({ key: r.key, kind: r.kind, title: r.title, subtitle: r.subtitle })) };
}

module.exports = { ALIASES, DRAW_MODES, VOICE_MODES, FAIRY_MODES, parseDeskVerb, verbRows, verbGroup };
