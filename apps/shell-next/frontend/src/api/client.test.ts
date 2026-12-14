import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  hasNativeDesktopRuntime,
  hasTauriRuntime,
  listenShellEvent,
  shellApi,
} from "~/api/client";

vi.mock("@tauri-apps/api/core", () => ({
  invoke: vi.fn(async (cmd: string) => ({ mockedTauri: cmd })),
}));

vi.mock("@tauri-apps/api/event", () => ({
  listen: vi.fn(async () => () => {}),
}));

describe("shellApi IPC transport routing", () => {
  beforeEach(() => {
    window.localStorage.clear();
    delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__;
    delete (window as unknown as Record<string, unknown>).__IZUMO__;
  });

  afterEach(() => {
    delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__;
    delete (window as unknown as Record<string, unknown>).__IZUMO__;
    vi.clearAllMocks();
  });

  it("falls back to browser localStorage mock when neither __TAURI_INTERNALS__ nor __IZUMO__ is defined", async () => {
    expect(hasTauriRuntime()).toBe(false);
    expect(hasNativeDesktopRuntime()).toBe(false);

    const caps = await shellApi.getRuntimeCapabilities();
    expect(caps).toEqual({
      runtime: "browser",
      supportsVrm: false,
      supportsControl: true,
      isDesktop: false,
    });

    const unlisten = await listenShellEvent("deck_updated", () => {});
    expect(typeof unlisten).toBe("function");
    unlisten();
  });

  it("routes invoke and listen through window.__IZUMO__ when running inside izumo blitz-runtime", async () => {
    const unlistenSpy = vi.fn();
    let capturedCallback: ((ev: unknown) => void) | null = null;

    const izumoInvoke = vi.fn(async (cmd: string, args?: Record<string, unknown>) => {
      if (cmd === "get_runtime_capabilities") {
        return {
          runtime: "blitz",
          supportsVrm: false,
          supportsControl: true,
          isDesktop: true,
        };
      }
      if (cmd === "get_deck_state") {
        return {
          decisions: [
            {
              id: "d-izumo-1",
              title: "Live Blitz card",
              summary: "From Rust ShellBackend",
              urgency: "high",
              created_at: 1700000000,
              default_key: "ok",
              options: [{ key: "ok", label: "Approve", recommended: true }],
              tab: "Ops",
              cwd: "/tmp",
              agent: "aither",
            },
          ],
          openCount: 1,
          agent: "aither",
        };
      }
      if (cmd === "answer_decision") {
        return { ok: true, id: String(args?.id), detail: "Answered via izumo" };
      }
      return { ok: true };
    });

    const izumoListen = vi.fn(
      async (_event: string, cb: (ev: unknown) => void) => {
        capturedCallback = cb;
        return unlistenSpy;
      },
    );

    (window as unknown as Record<string, unknown>).__IZUMO__ = {
      invoke: izumoInvoke,
      listen: izumoListen,
    };

    expect(hasTauriRuntime()).toBe(true);
    expect(hasNativeDesktopRuntime()).toBe(true);

    const caps = await shellApi.getRuntimeCapabilities();
    expect(izumoInvoke).toHaveBeenCalledWith("get_runtime_capabilities", {});
    expect(caps.runtime).toBe("blitz");
    expect(caps.isDesktop).toBe(true);
    expect(caps.supportsVrm).toBe(false);

    const deck = await shellApi.getDeckState();
    expect(izumoInvoke).toHaveBeenCalledWith("get_deck_state", {});
    expect(deck.decisions[0].id).toBe("d-izumo-1");
    expect(deck.decisions[0].createdAt).toBe(1700000000);
    expect(deck.decisions[0].defaultKey).toBe("ok");

    const ans = await shellApi.answerDecision({
      id: "d-izumo-1",
      optionKey: "ok",
      note: "ship it",
    });
    expect(izumoInvoke).toHaveBeenCalledWith("answer_decision", {
      id: "d-izumo-1",
      optionKey: "ok",
      note: "ship it",
    });
    expect(ans.detail).toBe("Answered via izumo");

    const received: unknown[] = [];
    const unlisten = await listenShellEvent("deck_updated", (payload) => {
      received.push(payload);
    });
    expect(izumoListen).toHaveBeenCalledTimes(1);

    // izumo::ipc emits { event, id, payload }
    capturedCallback!({ event: "deck_updated", id: 1, payload: { openCount: 3 } });
    // Also support direct payload emission
    capturedCallback!({ openCount: 4 });
    expect(received).toEqual([{ openCount: 3 }, { openCount: 4 }]);

    unlisten();
    expect(unlistenSpy).toHaveBeenCalledTimes(1);
  });

  it("prefers __TAURI_INTERNALS__ when present (webview-runtime / tauri-compat)", async () => {
    const { invoke } = await import("@tauri-apps/api/core");
    const izumoInvoke = vi.fn();

    (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {};
    (window as unknown as Record<string, unknown>).__IZUMO__ = {
      invoke: izumoInvoke,
    };

    expect(hasTauriRuntime()).toBe(true);
    const res = await shellApi.getRuntimeCapabilities();
    expect(invoke).toHaveBeenCalledWith("get_runtime_capabilities", undefined);
    expect(res).toEqual({ mockedTauri: "get_runtime_capabilities" });
    expect(izumoInvoke).not.toHaveBeenCalled();
  });
});
