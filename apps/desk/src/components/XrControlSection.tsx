import { useCallback, useEffect, useState } from 'react';

import { openDeskUrl } from '../deck/session-context';

export interface XrCameraDevice {
  index?: number;
  device: string;
  name?: string;
}

export interface XrCamState {
  running?: boolean;
  device?: string;
  mirror_x?: boolean;
  pose?: string;
  fps?: number;
  frames?: number;
  events_dispatched?: number;
  last_action?: string;
  last_error?: string;
  cameras?: XrCameraDevice[];
  native_vision_ready?: boolean;
  phone_cam_cmd?: string;
}

export interface XrSnapshotData {
  ok: boolean;
  online?: boolean;
  error?: string;
  base?: string;
  glasses_mode?: boolean;
  status?: {
    hostname?: string;
    virtual_pointer?: { ok?: boolean; backend?: string };
    hardware?: { connected?: boolean };
  } | null;
  cam?: XrCamState | null;
  hud?: {
    spirit_state?: string;
    open_decisions_count?: number;
    whispers?: Array<{ id?: string; agent?: string; text?: string }>;
  } | null;
}

export interface XrBridge {
  snapshot?: () => Promise<XrSnapshotData>;
  camToggle?: (args?: { device?: string; mirror_x?: boolean }) => Promise<{ ok?: boolean; running?: boolean; error?: string }>;
  camConfig?: (args?: { device?: string; mirror_x?: boolean }) => Promise<{ ok?: boolean; error?: string }>;
  displayMode?: (mode: 'apply' | 'restore' | 'virtual-add' | 'virtual-remove') => Promise<{ ok?: boolean; glasses_mode?: boolean; error?: string }>;
  gesture?: (action: string, extra?: Record<string, unknown>) => Promise<{ ok?: boolean; error?: string }>;
  macro?: (id: string) => Promise<{ ok?: boolean; error?: string }>;
  whisper?: (text: string, opts?: { speak?: boolean; agent?: string }) => Promise<{ ok?: boolean; error?: string }>;
  glance?: (prompt?: string) => Promise<{ ok?: boolean; error?: string }>;
  pairInfo?: () => Promise<{ ok?: boolean; pair_uri?: string; error?: string }>;
  adbBridge?: (serial?: string) => Promise<{ ok?: boolean; error?: string }>;
}

function xrBridge(): XrBridge | null {
  if (typeof window === 'undefined') return null;
  const bridge = (window as unknown as { deskBridge?: { xr?: XrBridge } }).deskBridge;
  return bridge?.xr ?? null;
}

function XrGlassesIcon() {
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="2" y="7" width="8" height="7" rx="2" />
      <rect x="14" y="7" width="8" height="7" rx="2" />
      <path d="M10 10h4M2 10H1M23 10h-1" />
    </svg>
  );
}

const QUICK_MACROS: readonly { id: string; label: string }[] = [
  { id: 'glasses-focus-code', label: '⌘ Focus Code' },
  { id: 'glasses-spatial-desktop', label: '✦ 3D Spatial' },
  { id: 'glasses-agent-fix-screen', label: '⚡ Fix Screen' },
  { id: 'glasses-voice-dictate', label: '🎙 Dictate' },
  { id: 'glasses-privacy-zen', label: '◎ Zen Glass' },
];

export function XrControlView({
  snap,
  busy,
  note,
  whisperText,
  onWhisperTextChange,
  onRefresh,
  onCamToggle,
  onSelectDevice,
  onToggleMirror,
  onToggleGlass,
  onVirtualMonitor,
  onMacro,
  onSendWhisper,
  onRequestGlance,
  onCopyPair,
  onCopyPhoneCmd,
  onAdbBridge,
  onOpenUrl,
}: {
  snap: XrSnapshotData | null;
  busy: boolean;
  note: string;
  whisperText: string;
  onWhisperTextChange: (val: string) => void;
  onRefresh: () => void;
  onCamToggle: () => void;
  onSelectDevice: (device: string) => void;
  onToggleMirror: () => void;
  onToggleGlass: () => void;
  onVirtualMonitor: (add: boolean) => void;
  onMacro: (id: string) => void;
  onSendWhisper: () => void;
  onRequestGlance: () => void;
  onCopyPair: () => void;
  onCopyPhoneCmd: () => void;
  onAdbBridge: () => void;
  onOpenUrl: (url: string) => void;
}) {
  const online = Boolean(snap?.ok && snap?.online);
  const cam = snap?.cam ?? null;
  const camRunning = Boolean(cam?.running);
  const glassOn = Boolean(snap?.glasses_mode);
  const mirrorOn = cam?.mirror_x !== false;
  const devices = cam?.cameras ?? [];
  const activeDevice = cam?.device || 'default-camera';
  const isLinuxHost = typeof navigator !== 'undefined' && /linux/i.test(String(navigator.platform || navigator.userAgent || ''));
  const hudUrl = `${snap?.base || 'http://127.0.0.1:9455'}/`;

  return (
    <section className="deck-section" aria-label="XR and Hand Gestures">
      <h2 className="deck-section-head">
        <span className="deck-section-icon"><XrGlassesIcon /></span>
        XR &amp; Hand Gestures
        {camRunning ? <span className="deck-section-count" title="Webcam Hand Cam LIVE">✋</span> : null}
        {glassOn ? <span className="deck-section-count" title="XREAL OLED Glass Mode ON">🥽</span> : null}
        <button
          type="button"
          className="deck-chip deck-head-chip"
          onClick={onRefresh}
          disabled={busy}
          title="Refresh awxr :9455 status"
        >
          {busy ? '…' : 'Refresh'}
        </button>
      </h2>

      {snap === null ? <p className="deck-empty">Checking awxr :9455…</p> : null}

      {snap && !online ? (
        <div className="deck-row deck-row-static">
          <span className="deck-row-label">
            awxr offline ({snap.error || '127.0.0.1:9455'}) — run <code>awxr serve</code>
            {isLinuxHost ? <> or <code>systemctl --user start awnix-xr</code></> : null}
          </span>
        </div>
      ) : null}

      {online ? (
        <>
          <div className="deck-chips">
            <span className="deck-chip" title="Local awxr daemon">
              <strong>● awxr</strong> {snap?.status?.hostname || ':9455'}
            </span>
            <span className="deck-chip" title="Hand tracking state">
              <strong>Hand Cam</strong> {camRunning ? `LIVE · ${Math.round(cam?.fps ?? 0)} fps · ${cam?.pose || 'point'}` : 'OFF'}
            </span>
            <span className="deck-chip" title="XREAL Optical-See-Through OLED mode">
              <strong>OLED Glass</strong> {glassOn ? 'ON (#000000)' : 'OFF'}
            </span>
            <span className="deck-chip" title="Wayland virtual pointer">
              <strong>Pointer</strong> {snap?.status?.virtual_pointer?.ok ? 'LIVE' : 'fallback'}
            </span>
          </div>

          <div className="deck-chips" style={{ marginTop: 6 }}>
            <button
              type="button"
              className={`deck-btn ${camRunning ? 'deck-btn-record' : ''}`}
              disabled={busy}
              onClick={onCamToggle}
            >
              {camRunning ? `⏹ Stop Hand Cam (${activeDevice})` : `✋ Start Hand Cam (${activeDevice})`}
            </button>
            <button
              type="button"
              className="deck-btn"
              disabled={busy}
              onClick={onToggleGlass}
            >
              {glassOn ? '🥽 OLED Glass: ON' : '🥽 OLED Glass: OFF'}
            </button>
            <button
              type="button"
              className="deck-btn"
              disabled={busy}
              onClick={onToggleMirror}
            >
              {mirrorOn ? '⇄ Mirror: ON' : '⇄ Mirror: OFF'}
            </button>
          </div>

          {devices.length > 0 ? (
            <div className="deck-chips" style={{ marginTop: 6 }}>
              {devices.slice(0, 4).map((d) => (
                <button
                  key={d.device}
                  type="button"
                  className="deck-chip"
                  disabled={busy}
                  onClick={() => onSelectDevice(d.device)}
                  title={d.name || d.device}
                >
                  {d.device === activeDevice ? '● ' : '○ '}
                  {d.device}
                  {d.name ? ` · ${d.name.slice(0, 22)}` : ''}
                </button>
              ))}
              <button type="button" className="deck-chip" onClick={onCopyPhoneCmd} title="Copy USB-C scrcpy phone-cam V4L2 command">
                📱 Copy Phone-Cam Cmd
              </button>
            </div>
          ) : null}

          <div className="deck-chips" style={{ marginTop: 6 }}>
            <button type="button" className="deck-chip" onClick={() => onOpenUrl(hudUrl)}>
              🌐 Open Spatial HUD (:9455)
            </button>
            <button type="button" className="deck-chip" onClick={() => onOpenUrl('https://uprize.aitherium.com/?xr=1')}>
              ✦ Open UprizeOS XR
            </button>
            <button type="button" className="deck-chip" onClick={onCopyPair}>
              🔗 Copy aither://xr Pair URI
            </button>
            <button type="button" className="deck-chip" onClick={onAdbBridge} disabled={busy}>
              🔌 USB-C Bridge Puck
            </button>
            <button type="button" className="deck-chip" onClick={() => onVirtualMonitor(true)} disabled={busy}>
              + Virtual XR Monitor
            </button>
            <button type="button" className="deck-chip" onClick={onRequestGlance} disabled={busy}>
              👁 Request Glance
            </button>
          </div>

          <div className="deck-chips" style={{ marginTop: 6 }}>
            {QUICK_MACROS.map((m) => (
              <button key={m.id} type="button" className="deck-chip" disabled={busy} onClick={() => onMacro(m.id)}>
                {m.label}
              </button>
            ))}
          </div>

          <form
            className="deck-row"
            style={{ marginTop: 6, gap: 6 }}
            onSubmit={(e) => {
              e.preventDefault();
              onSendWhisper();
            }}
          >
            <input
              type="text"
              className="deck-input"
              aria-label="Project Spirit Whisper to XR glasses"
              placeholder="Project Spirit Whisper onto XREAL glasses HUD…"
              value={whisperText}
              onChange={(e) => onWhisperTextChange(e.target.value)}
            />
            <button type="submit" className="deck-btn" disabled={busy || !whisperText.trim()}>
              ◈ Whisper
            </button>
          </form>

          {cam?.last_error ? (
            <p className="deck-empty" style={{ marginTop: 4 }}>⚠ {cam.last_error}</p>
          ) : null}
          {note ? <p className="deck-empty" style={{ marginTop: 4 }}>{note}</p> : null}
        </>
      ) : null}
    </section>
  );
}

export function XrControlSection() {
  const [snap, setSnap] = useState<XrSnapshotData | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const [whisperText, setWhisperText] = useState('');

  const refresh = useCallback(async () => {
    const xr = xrBridge();
    if (!xr?.snapshot) {
      setSnap({ ok: false, online: false, error: 'XR bridge unavailable' });
      return;
    }
    setBusy(true);
    try {
      const next = await xr.snapshot();
      setSnap(next);
    } catch (err) {
      setSnap({ ok: false, online: false, error: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => {
      void refresh();
    }, 6000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const run = async (
    fn: (xr: XrBridge) => Promise<{ ok?: boolean; error?: string } | undefined> | undefined,
    okMsg: string,
  ) => {
    const xr = xrBridge();
    if (!xr) return;
    setBusy(true);
    try {
      const res = await fn(xr);
      setNote(res?.ok === false ? `✕ ${res.error || 'failed'}` : okMsg);
    } catch (err) {
      setNote(`✕ ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setBusy(false);
      void refresh();
    }
  };

  return (
    <XrControlView
      snap={snap}
      busy={busy}
      note={note}
      whisperText={whisperText}
      onWhisperTextChange={setWhisperText}
      onRefresh={() => void refresh()}
      onCamToggle={() =>
        void run(
          (xr) => xr.camToggle?.({ device: snap?.cam?.device, mirror_x: snap?.cam?.mirror_x }),
          snap?.cam?.running ? 'Hand Cam stopped' : 'Hand Cam started (CPU, 0 VRAM)',
        )
      }
      onSelectDevice={(device) =>
        void run((xr) => xr.camConfig?.({ device }), `Camera set to ${device}`)
      }
      onToggleMirror={() =>
        void run(
          (xr) => xr.camConfig?.({ mirror_x: snap?.cam?.mirror_x === false }),
          `Mirror ${snap?.cam?.mirror_x === false ? 'ON' : 'OFF'}`,
        )
      }
      onToggleGlass={() =>
        void run(
          (xr) => xr.displayMode?.(snap?.glasses_mode ? 'restore' : 'apply'),
          snap?.glasses_mode ? 'Desktop restored' : 'XREAL OLED Glass Mode ON',
        )
      }
      onVirtualMonitor={(add) =>
        void run(
          (xr) => xr.displayMode?.(add ? 'virtual-add' : 'virtual-remove'),
          add ? 'Added Virtual XR Monitor (XREAL-V1)' : 'Removed Virtual XR Monitor',
        )
      }
      onMacro={(id) => void run((xr) => xr.macro?.(id), `Macro ${id} dispatched`)}
      onSendWhisper={() => {
        const clean = whisperText.trim();
        if (!clean) return;
        setWhisperText('');
        void run((xr) => xr.whisper?.(clean, { speak: true }), `Projected whisper: ${clean.slice(0, 48)}`);
      }}
      onRequestGlance={() =>
        void run((xr) => xr.glance?.('What am I looking at? Describe concisely.'), '👁 Opt-in Glance consent sent to glasses')
      }
      onCopyPair={() => {
        const xr = xrBridge();
        if (!xr?.pairInfo) return;
        void xr.pairInfo().then(async (info) => {
          if (info?.pair_uri && navigator.clipboard?.writeText) {
            await navigator.clipboard.writeText(info.pair_uri);
            setNote('✓ Copied aither://xr pairing URI to clipboard');
          } else {
            setNote(info?.error ? `✕ ${info.error}` : 'Pair URI unavailable');
          }
        });
      }}
      onCopyPhoneCmd={() => {
        const isLinux = typeof navigator !== 'undefined' && /linux/i.test(String(navigator.platform || navigator.userAgent || ''));
        const defaultCmd = isLinux
          ? 'scrcpy --video-source=camera --camera-facing=front --camera-size=640x480 --camera-fps=60 --no-audio --v4l2-sink=/dev/video2'
          : 'scrcpy --video-source=camera --camera-facing=front --camera-size=640x480 --camera-fps=60 --no-audio';
        const cmd = snap?.cam?.phone_cam_cmd || defaultCmd;
        if (navigator.clipboard?.writeText) {
          void navigator.clipboard.writeText(cmd).then(() => setNote('✓ Copied Phone-Cam scrcpy command'));
        }
      }}
      onAdbBridge={() => void run((xr) => xr.adbBridge?.(), '🔌 USB-C ADB reverse :9455 configured')}
      onOpenUrl={(url) => void openDeskUrl(url)}
    />
  );
}
