# Desk integrations

Desk accepts small state and level messages from local voice experiences.
The character renderer never needs raw audio, transcripts, prompts, credentials,
or host-application internals.

The bundled Codex and ChatGPT integration uses native process-scoped output
listeners because those applications do not currently expose a supported
cross-process realtime voice event stream. If an official event stream becomes
available, it can map to the same contract without changing Desk's window or
animation system.

## Codex MCP server

Desk serves a Streamable HTTP MCP endpoint while the app is running. Add it
to Codex once:

```bash
codex mcp add desk --url http://127.0.0.1:47931/mcp
```

Start a new Codex session after registering the server. You can inspect the
saved connection with:

```bash
codex mcp get desk
```

Desk exposes these tools:

| Tool | Input | Effect |
| --- | --- | --- |
| `play_animation` | `animation`: `idle`, `greeting`, `talk`, `happy`, `finger-gun`, or `dance` | Shows Desk and plays an installed animation once |
| `control_window` | `action`: `show`, `hide`, or `toggle` | Controls the Desk window without quitting the app |
| `get_status` | None | Reads window visibility, voice state, and listener status |
| `list_animations` | None | Lists the clips `play_animation` accepts, including installed `FILE:<name>.vrma` motion packs |
| `list_characters` | None | Lists the installed character roster |
| `set_character` | `name`: a roster character from `list_characters` | Switches the Desk character and reloads the avatar |
| `spawn_avatar` | `slot_id`, `name` | Adds another avatar in a new slot without replacing the current one; only a body the owner assigned to someone |
| `propose_avatar` | `persona`, `character`, `why?`, `by?` | Records a proposal in the owner's avatar gallery; never changes a body (he applies it with one click) |
| `remove_avatar` | `slot_id` | Removes a spawned avatar slot (the default slot cannot be removed) |
| `swarm_roster` | `refresh?` | Every agent the owner runs, read live (Discord persona bots, Genesis fleet agents, awsh/Claude Code sessions, subagents, remote endpoints, GargBot's goblin) with colour, body, voice and form |
| `swarm_set_form` | `agent` (id or `all`), `form` (`fairy`/`avatar`), `include?` | setAgentForm: grow an agent into its avatar or shrink it back to a fairy, smoothly; `all` does the whole swarm (light mode keeps terminals small); `gargbot` summons the goblin |
| `swarm_stage` | `op` (`join`/`leave`/`lock`/`arrange`/`move`/`size`/`turn`/`state`), `agent?`, `target?`, `mode?` | Combine and split stages: an explicit group of grown avatars that moves, sizes and turns together (a locked stage never detaches by itself) |
| `swarm_perceive` | `agent?`, `view?` (`self`/`stage`/`roster`/`screen`) | What an agent standing on the desk can see: its own row, form, slot and stage, every body, the roster, the focused window |
| `swarm_act` | `agent?`, `tool`, `args?` | An agent runs one gateway tool; credential, money and destructive tool names are refused here and the gateway still decides |
| `swarm_walk_to` | `agent?`, `x`, `y`, `width?`, `height?` | A grown avatar walks to stand under a screen rectangle (screen DIPs), within the stage |
| `swarm_look_at` | `agent?`, `x?`, `y?` | A grown avatar turns toward a screen point; omit x and y to turn back |
| `swarm_speak` | `agent`, `text?` or `audio_base64?`, `volume?` | The agent speaks in its own voice from its own body; or plays pre-rendered audio on that body |
| `swarm_discuss` | `topic`, `agents?`, `rounds?` | The agents on stage discuss the topic out loud, in turn, each line streamed from the scheduler and spoken from its own body; push-to-talk pauses it |
| `swarm_visemes` | `agent`, `weights?` / `frames?`, `ttl_ms?` | Drive an agent's five VRM mouth shapes (aa ee ih oh ou); null releases |
| `set_agent` | `agent`: an agent name such as `aither` | Shows the character assigned to that agent |
| `list_agent_avatars` | None | Reads which character each agent is assigned to |
| `cast_describe` | None | Read-only view of the room cast configuration, its provenance and problems |
| `party_export` | None | Writes `party.json` from the cast and roster; content-gated characters are excluded |
| `export_to_aithershell` | None | Renders the current character into AitherShell |
| `speak` | `text`; optional `voice`, `speed` | Says a line aloud through AitherVoice with lip sync |
| `ask_owner` | `question`; optional `timeout_s` | Asks the owner aloud and waits for the spoken answer |
| `files_roots` | None | Lists the folders the owner shared with agents in the Files page on this machine (empty until they switch one on; the grant is stored in `~/.aither/desk-file-grants.json` and does not sync) |
| `files_list` | `root`; optional `path` | Lists one folder under a shared root, read-only; keys, tokens, credential stores and `.env` files are withheld, judged on the real path (short names and links do not get round it) |
| `files_read` | `root`, `path`; optional `offset`, `max_bytes` | Reads a text file under a shared root (256 KiB per call); binary files answer metadata only |
| `files_ask` | `root`, `path`, `question`; optional `max_kept_tokens` | Asks a question about one text file under a shared root; TokenGate answers with the kept evidence and a `reader_label` (experimental, not an authoritative citation) |
| `system_processes` | optional `sort` (`cpu`, `memory`, `gpu`, `name`), `limit`, `filter` | Read-only: running processes on this Windows machine with machine-share CPU %, private memory, GPU memory where known and a redacted command line. No tool ends a process; that is the owner's, in the System window |
| `system_ports` | optional `port`, `protocol` (`tcp`, `udp`) | Read-only: listening TCP ports and UDP endpoints with the owning pid and process name |
| `desk_search` | `query` | Read-only: the desk's universal search (Alt+Space) -- ranked Start-menu apps, indexed files (or a bounded walk of the Files roots), screenshots, desk commands and agents/tools/skills |
| `list_tunnels` | none | Read-only: local ports the desk has given a public awtunnel URL, live and stale |
| `stop_tunnel` | `port` | Takes one local port's public awtunnel URL away. There is no start tool: publishing a port is the owner's, in the Public URL panel |
| `system_connections` | optional `pid`, `name`, `limit` | Read-only: established TCP connections grouped by process |
| `desktop_open` | `surface`: `overlay`, `app`, or `status` | Opens an AitherOS desktop surface |
| `browser_open` | `url`: http(s) or a bare host; optional `new_tab` | Opens a page in the agent's own Aither Browser tab (other schemes refused; refused while the owner has taken over) |
| `browser_read` | None | Reads the agent's tab: url, title, visible text, links (untrusted content) |
| `browser_snapshot` | None | Lists every visible field, button, link, select and checkbox in the agent's tab with a ref (`e1`…), label, value and options; never a password value |
| `browser_screenshot` | None | A PNG of the agent's tab, scaled to 1280 px wide |
| `browser_click` | `ref` or `selector` | Clicks one element in the agent's tab and returns its label |
| `browser_type` | `ref` or `selector`, `text` | Sets a field's value, fires input/change and reads it back (does not submit) |
| `browser_select` | `ref` or `selector`, `option` | Picks a `<select>` option by value or visible text |
| `browser_check` | `ref` or `selector`, `checked` | Ticks or unticks a checkbox, radio or switch and reads it back |
| `browser_press` | `key` (Enter, Tab, Escape, arrows…; no chords) | Sends one key to the focused element in the agent's tab |
| `browser_hand_to_owner` | `reason`; optional `ref` or `selector` | Raises the window, outlines the element, shows "Your turn" and pauses the agent until the owner hands back |
| `browser_tabs` | None | Lists every tab with its owner (`you` or `agent`), title and url |
| `browser_switch_tab` | `tab` | Moves the agent to one of its OWN tabs and shows it; the owner's tabs are refused |
| `browser_close_tab` | `tab` | Closes one of the agent's own tabs; the owner's tabs are refused |
| `chrome_tabs` | None | Lists the owner's Chrome tabs through awconnect: id, title, host, approved (no page content) |
| `chrome_request_tab` | `host`, `reason` | Asks the owner (awconnect window, then Chrome's own site prompt) to allow an agent on their tab on that site; ends when the tab changes site or closes |
| `chrome_read` | `tab` | Reads an approved Chrome tab (untrusted content); refused on any other tab |
| `chrome_snapshot` | `tab` | Lists the controls of an approved Chrome tab with refs; never a password value |
| `chrome_click` | `tab`, `ref` or `selector` | Clicks in an approved Chrome tab |
| `chrome_type` | `tab`, `ref` or `selector`, `text` | Sets a field in an approved Chrome tab and reads it back |
| `chrome_select` | `tab`, `ref` or `selector`, `option` | Picks a dropdown option in an approved Chrome tab |
| `chrome_check` | `tab`, `ref` or `selector`, `checked` | Ticks or unticks a checkbox in an approved Chrome tab |
| `fleet_status` | optional `fresh` | Reads the AitherOS fleet status (cached unless `fresh`) |
| `fleet_control` | `action`: `down`, `up`, `gaming`, `resume`, `adopt`, `open_panel`, `arc-status`, `arc-start`, `arc-now`, `arc-stop` | Runs a fleet action; the same implementation as the Fleet window |
| `desk_command` | `text` | Runs a command in the Aither Command window |
| `desk_tools` | optional `query`, `limit` | Lists the Alt+Space bar's tools (every palette command plus `agent.ask`) with `effect` and argument `schema`, fuzzy-ranked |
| `desk_tool_run` | `id`, optional `args`, `confirm` | Runs one bar tool; a `write` / `send` / `spend` tool needs `confirm: true` (the owner agreed) |
| `desk_intent` | `text`, optional `run` | Plans a sentence as bar tools through MicroScheduler (local Bonsai only when the platform is down); `run` runs only the read/ui steps |
| `chrome_export_session` | `domain`, optional `url` | Exports authenticated cookies and origin storage for `domain` from the paired Chrome extension (`awcopilot`) |
| `obscura_status` | none | Reports local Obscura stealth browser bridge status and active session count |
| `obscura_call` | `action`, optional `args` | Calls a local Obscura browser automation verb (`navigate`, `snapshot`, `click`, `type`, `extract`) |
| `obscura_sync_from_chrome` | `domain`, optional `verify_url` | Exports cookies from Chrome and imports them into the local Obscura stealth session |
| `x_status` | none | Reports local X / Twitter automation session and bridge readiness |
| `x_engage_feed` | optional `max_actions`, `dry_run` | Runs local X feed engagement via `lib.social.x_automation_cli` (`dry_run: true` by default) |
| `x_compose_post` | `topic`, optional `tone`, `context` | Drafts an X post using local social automation |
| `x_post_now` | `text`, optional `dry_run` | Publishes an X post through local social automation (`dry_run: true` by default) |
| `grok_status` | none | Reports local GrokBot bridge status |
| `grok_research` | `query`, optional `depth` | Runs structured research via local GrokBot bridge |
| `grok_ask` | `prompt` | Asks a direct prompt via local GrokBot bridge |
| `grok_webhook_send` | `payload`, optional `channel` | Dispatches a JSON payload to the configured GrokBot webhook over stdin JSON |

The roster, avatar, fleet, command and voice tools register only when the running Desk provides the matching
capability (roster, fleet control, voice, and so on).

The animation names are a stable product contract rather than file paths.
Future character packs can replace the media behind those names without
changing the MCP configuration or granting filesystem access.

An MCP-triggered animation temporarily takes priority over voice-driven body
motion. Lip sync continues while the clip plays. A newer MCP animation replaces
the current one; when the one-shot clip finishes, Desk returns to the current
idle, listening, or speaking state.

The MCP endpoint uses the same port as the local HTTP API. If
`DESK_BRIDGE_PORT` changes it, update the URL registered with Codex to match.

## Automatic listeners

### Linux

Desk polls the PipeWire graph for a Codex or ChatGPT playback node. It
attaches `pw-record` to that one stream, calculates RMS amplitude in memory, and
discards every sample after calculation. The stream remains connected to its
normal output device.

### Windows

The native helper uses WASAPI application loopback with
`PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE`. Audio from other
applications is excluded. Desk supports Windows 10 build 20348 and newer.

### macOS

The native helper creates a private, unmuted Core Audio process tap and private
aggregate device for the selected voice process. Desk supports macOS 14.2
and newer and declares why it requests System Audio Recording permission.

Set `DESK_TARGET_PROCESS_PATTERN` to a case-insensitive regular expression
to target another desktop voice application:

```bash
DESK_TARGET_PROCESS_PATTERN='my-voice-app' desk
```

## Connect this device and Lend memory

`desk://enroll?c=<code>&d=<device id>&i=https://idp.aitherium.com` connects this computer to
the owner's workspace with no terminal. aitherium.com's "Connect this device" mints the code
(identity pairing, single use, 5 minutes). Desk makes an Ed25519 device key that never leaves
the machine (`device-identity.cjs`, in Desk's user-data folder) and confirms the code with it.
Links that name any identity host other than `*.aitherium.com` are refused.

"Lend memory" (tray, palette: `kvlend.toggle`) then runs the KV holder engine (`holder.js`,
shipped as `resources/kvholder/holder.js`) in a hidden window: WebGPU when available, else
CPU. It dials `wss://kv.aitherium.com/holder` outbound and signs each dial with the device
key, so nothing listens on this computer. By default it lends only on AC power, after 5
minutes idle, and never while `~/.aither/gaming.lock` exists; `kv-lend.json` in the user-data
folder holds `enabled`, `maxMb`, `onlyOnAc` and `onlyIdle`. Whether the relay takes the
memory is the owner's decision there (the household `kv_lend` switch or the relay's allow
list), and removing the device from the workspace revokes it.

## KV holder swarm

The Fleet line shows the phones lending memory to the owner's model, for example
`KV 2 phones 6.0 GB lent, 1 waiting for you`, or `KV relay off`. `kv-swarm.cjs` reads the
snapshot `adk kvholder workspace serve` writes to `~/.aither/kvholder/workspace.json`
(override with `AITHER_KVHOLDER_WORKSPACE_STATUS`) every 5 seconds: holders by device id,
the owner's grants, devices waiting for a yes, and whether identity answered. The snapshot
holds no tokens. A snapshot older than 15 seconds reads as the relay being off. Allowing or
denying a device stays an owner command: `adk kvholder workspace allow|deny <device>`.

## URL protocol

Installed packages register `desk://`.

| URL | Effect |
| --- | --- |
| `desk://show` | Show and focus Desk |
| `desk://hide` | Hide Desk without quitting |
| `desk://toggle` | Toggle visibility |
| `desk://listening` | Begin a listening state |
| `desk://thinking` | Settle the character while a response is prepared |
| `desk://speaking?level=0.3` | Begin speaking and optionally set a level |
| `desk://inactive` | End the voice state without hiding Desk |
| `desk://greeting` | Preview the greeting motion |
| `desk://happy` | Preview the happy motion |
| `desk://finger-gun` | Preview the finger-gun motion |
| `desk://dance` | Preview a dance motion |

Open these URLs with `xdg-open` on Linux, `open` on macOS, or `start` on
Windows.

## Loopback HTTP API

Desk listens on `127.0.0.1:47931` by default. Override the port with
`DESK_BRIDGE_PORT`. Native clients may omit `Origin`; browser clients are
restricted to trusted local and supported app origins. Requests with a
non-loopback `Host` are rejected.

Voice state:

```json
{
  "type": "state",
  "state": {
    "phase": "active",
    "activity": "speaking",
    "microphoneMuted": false,
    "outputMuted": false
  }
}
```

Allowed phases are `inactive`, `starting`, `active`, and `stopping`. Allowed
activities are `idle`, `listening`, and `speaking`.

Normalized level:

```json
{
  "type": "audio-level",
  "level": 0.31
}
```

Animation preview:

```json
{
  "type": "animation",
  "animation": "DANCE"
}
```

Allowed animations are `IDLE`, `GREETING`, `TALK`, `HAPPY`, `FINGER_GUN`, and
`DANCE`.

Send events:

```bash
curl -H 'Content-Type: application/json' \
  --data '{"type":"state","state":{"phase":"active","activity":"speaking","microphoneMuted":false,"outputMuted":false}}' \
  http://127.0.0.1:47931/events
```

`GET /health` reports whether Desk is running and returns the last state. It
does not expose user content.
