import type { JSX } from "@solidjs/web";
import { Show } from "solid-js";
import { Badge } from "@pathscale/ui";
import { Orb2d } from "~/components/Orb2d";
import { shellStore } from "~/stores/shell";

/**
 * 3D VRM Avatar gate.
 *
 * Hard-gated on `runtimeCaps().supportsVrm && avatarMode() === "vrm-ondemand"`.
 * Zero `three` or `@pixiv/three-vrm` imports are present in the default/Blitz bundle.
 */
export function VrmAvatarPanel(): JSX.Element {
  const caps = shellStore.runtimeCaps;
  const mode = shellStore.avatarMode;
  const vrmActive = () => caps().supportsVrm && mode() === "vrm-ondemand";

  return (
    <div
      data-testid="vrm-avatar-panel"
      class="obs-surface p-3 flex items-center gap-3"
    >
      <Show
        when={vrmActive()}
        fallback={
          <>
            <Orb2d
              size={48}
              status={shellStore.hudSnapshot().bridgeStatus === "online" ? "online" : "offline"}
            />
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-2">
                <span class="text-xs font-semibold tracking-tight text-[var(--text-primary)]">
                  2D Fairy Orb
                </span>
                <Badge size="sm" variant="outline">
                  {caps().runtime}
                </Badge>
              </div>
              <p
                data-testid="vrm-blitz-gate-notice"
                class="mt-1 text-[11px] leading-snug text-[var(--text-muted)]"
              >
                {caps().supportsVrm
                  ? "VRM 3D stage is idle (orb2d active). Enable VRM On-Demand in Settings to load WebGL."
                  : "3D VRM requires webview-runtime or wgpu surface; running 2D Fairy Orb in Blitz."}
              </p>
            </div>
          </>
        }
      >
        <div
          data-testid="vrm-webview-stage"
          data-vrm-surface="webview-ondemand"
          class="flex items-center gap-3 w-full"
        >
          <Orb2d size={48} status="online" label="VRM Stage Host Ready" />
          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-2">
              <span class="text-xs font-semibold text-[var(--text-primary)]">
                VRM Stage (WebView On-Demand)
              </span>
              <Badge size="sm" flavor="primary">
                webview-runtime
              </Badge>
            </div>
            <p class="mt-1 text-[11px] text-[var(--text-muted)]">
              WebView GPU surface unlocked. Ready for external VRM character host mount.
            </p>
          </div>
        </div>
      </Show>
    </div>
  );
}
