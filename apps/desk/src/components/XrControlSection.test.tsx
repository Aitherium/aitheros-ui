import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { XrControlView, type XrSnapshotData } from './XrControlSection';

const noop = () => {};

describe('XrControlView', () => {
  it('renders live Hand Cam, OLED Glass, cameras, and embodied whisper controls when online', () => {
    const snap: XrSnapshotData = {
      ok: true,
      online: true,
      base: 'http://127.0.0.1:9455',
      glasses_mode: true,
      status: { hostname: 'awnix0', virtual_pointer: { ok: true }, hardware: { connected: true } },
      cam: {
        running: true,
        device: '/dev/video0',
        mirror_x: true,
        pose: 'point',
        fps: 29.5,
        cameras: [
          { index: 0, device: '/dev/video0', name: 'Laptop Webcam' },
          { index: 2, device: '/dev/video2', name: 'Android Phone Cam' },
        ],
      },
    };
    const html = renderToStaticMarkup(
      <XrControlView
        snap={snap}
        busy={false}
        note=""
        whisperText=""
        onWhisperTextChange={noop}
        onRefresh={noop}
        onCamToggle={noop}
        onSelectDevice={noop}
        onToggleMirror={noop}
        onToggleGlass={noop}
        onVirtualMonitor={noop}
        onMacro={noop}
        onSendWhisper={noop}
        onRequestGlance={noop}
        onCopyPair={noop}
        onCopyPhoneCmd={noop}
        onAdbBridge={noop}
        onOpenUrl={noop}
      />,
    );
    expect(html).toContain('XR &amp; Hand Gestures');
    expect(html).toContain('Stop Hand Cam (/dev/video0)');
    expect(html).toContain('OLED Glass: ON');
    expect(html).toContain('/dev/video2');
    expect(html).toContain('Copy Phone-Cam Cmd');
    expect(html).toContain('Open Spatial HUD (:9455)');
    expect(html).toContain('Request Glance');
  });

  it('renders offline recovery hint cleanly when awxr is stopped', () => {
    const html = renderToStaticMarkup(
      <XrControlView
        snap={{ ok: false, online: false, error: 'ECONNREFUSED' }}
        busy={false}
        note=""
        whisperText=""
        onWhisperTextChange={noop}
        onRefresh={noop}
        onCamToggle={noop}
        onSelectDevice={noop}
        onToggleMirror={noop}
        onToggleGlass={noop}
        onVirtualMonitor={noop}
        onMacro={noop}
        onSendWhisper={noop}
        onRequestGlance={noop}
        onCopyPair={noop}
        onCopyPhoneCmd={noop}
        onAdbBridge={noop}
        onOpenUrl={noop}
      />,
    );
    expect(html).toContain('awxr offline');
    expect(html).toContain('ECONNREFUSED');
    expect(html).toContain('awxr serve');
  });
});
