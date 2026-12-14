import { fireEvent, render, screen, waitFor } from "@solidjs/testing-library";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "~/App";
import { shellApi } from "~/api/client";
import { shellStore } from "~/stores/shell";

describe("AitherOS Unified 2D Companion Shell", () => {
  beforeEach(() => {
    window.localStorage.clear();
    delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__;
    delete (window as unknown as Record<string, unknown>).__IZUMO__;
    shellStore.setActiveView("decisions");
  });

  it("renders DecisionsView with needs-you pinned first, masked credential submission, and collapsible FYI", async () => {
    const credSpy = vi.spyOn(shellApi, "submitCredential");

    render(() => <App />);

    await waitFor(() => {
      expect(screen.getByTestId("view-decisions")).toBeInTheDocument();
    });

    const cards = screen
      .getByTestId("decisions-flipper-list")
      .querySelectorAll('[id^="decision-card-"]');
    expect(cards.length).toBe(2);
    expect(cards[0].id).toBe("decision-card-d-credential-gh");

    // FYI collapsed by default
    expect(screen.queryByTestId("decisions-fyi-list")).not.toBeInTheDocument();
    await fireEvent.click(screen.getByTestId("toggle-fyi-section"));
    expect(screen.getByTestId("decisions-fyi-list")).toBeInTheDocument();

    // Masked credential input submits and scrubs local value
    const secretInput = screen.getByTestId(
      "credential-secret-input",
    ) as HTMLInputElement;
    expect(secretInput.type).toBe("password");
    await fireEvent.input(secretInput, {
      target: { value: "ghp_supersecret_token_value" },
    });
    await fireEvent.click(screen.getByTestId("credential-submit-btn"));

    await waitFor(() => {
      expect(credSpy).toHaveBeenCalledWith({
        id: "d-credential-gh",
        secretValue: "ghp_supersecret_token_value",
      });
    });

    // Secret must never appear in status toast or DOM
    expect(document.body.textContent).not.toContain("ghp_supersecret_token_value");
    credSpy.mockRestore();
  });

  it("navigates across Rolodex (v19), Workspace Switcher (tnt_garg), Settings, and Swarm HUD", async () => {
    render(() => <App />);
    await waitFor(() => {
      expect(screen.getByTestId("view-decisions")).toBeInTheDocument();
    });

    // 1. Rolodex
    await fireEvent.click(screen.getByTestId("nav-rolodex"));
    await waitFor(() => {
      expect(screen.getByTestId("view-rolodex")).toBeInTheDocument();
    });
    expect(screen.getByText("v19")).toBeInTheDocument();

    const search = screen.getByTestId("rolodex-search") as HTMLInputElement;
    await fireEvent.input(search, { target: { value: "Swarm" } });
    expect(screen.getByTestId("rolodex-item-swarm-board")).toBeInTheDocument();
    expect(screen.queryByTestId("rolodex-item-aitherone")).not.toBeInTheDocument();

    // Add custom item preserves >= 19
    await fireEvent.click(screen.getByTestId("rolodex-add-toggle"));
    await fireEvent.input(screen.getByLabelText("New Rolodex title"), {
      target: { value: "AitherBench" },
    });
    await fireEvent.input(screen.getByLabelText("New Rolodex target"), {
      target: { value: "https://agentvs.ai" },
    });
    await fireEvent.click(screen.getByTestId("rolodex-add-submit"));
    await fireEvent.input(search, { target: { value: "" } });
    await waitFor(() => {
      expect(
        screen.getByTestId("rolodex-item-custom-aitherbench"),
      ).toBeInTheDocument();
    });

    // 2. Workspace Switcher -> tnt_garg
    await fireEvent.click(screen.getByTestId("nav-workspace"));
    await waitFor(() => {
      expect(screen.getByTestId("view-workspace")).toBeInTheDocument();
    });
    await fireEvent.click(screen.getByTestId("workspace-switch-tnt_garg"));
    await waitFor(() => {
      expect(screen.getByTestId("shell-brand-name")).toHaveTextContent("GargBot");
      expect(screen.getByTestId("theme-preset-badge")).toHaveTextContent("gargbot");
    });

    // 3. Settings -> preset + light mode + VRM Blitz gate
    await fireEvent.click(screen.getByTestId("nav-settings"));
    await waitFor(() => {
      expect(screen.getByTestId("view-settings")).toBeInTheDocument();
    });
    const vrmBtn = screen.getByTestId("avatar-mode-vrm") as HTMLButtonElement;
    expect(vrmBtn.disabled).toBe(true);
    expect(screen.getByTestId("vrm-blitz-gate-notice")).toHaveTextContent(
      "running 2D Fairy Orb in Blitz",
    );

    await fireEvent.click(screen.getByTestId("preset-btn-emerald-ops"));
    await waitFor(() => {
      expect(screen.getByTestId("theme-preset-badge")).toHaveTextContent(
        "emerald-ops",
      );
    });
    await fireEvent.click(screen.getByTestId("theme-mode-toggle"));
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");

    // 4. Swarm / Chat HUD -> Six Pillars + honest offline labeling
    await fireEvent.click(screen.getByTestId("nav-hud"));
    await waitFor(() => {
      expect(screen.getByTestId("view-hud")).toBeInTheDocument();
    });
    expect(screen.getByTestId("six-pillars-drawer")).toBeInTheDocument();
    await fireEvent.input(screen.getByTestId("hud-chat-input"), {
      target: { value: "status check" },
    });
    await fireEvent.click(screen.getByTestId("hud-chat-send"));

    await waitFor(() => {
      expect(screen.getByTestId("hud-message-feed")).toHaveTextContent(
        "the awsh chat bridge is not answering (:10001)",
      );
    });
  });

  it("hard-gates VRM in blitz-runtime even if settings say vrm-ondemand, and unlocks only in webview-runtime", async () => {
    const capSpy = vi.spyOn(shellApi, "getRuntimeCapabilities").mockResolvedValue({
      runtime: "blitz",
      supportsVrm: false,
      supportsControl: true,
      isDesktop: true,
    });
    const setSpy = vi.spyOn(shellApi, "getSettings").mockResolvedValue({
      theme: {
        preset: "aitherium-obsidian",
        mode: "dark",
        accent: "#00E5FF",
        accent_alt: "#b8c6db",
        accent_primary: "#00E5FF",
        accent_secondary: "#b8c6db",
        bg_deep: "#07080B",
        bg_base: "#090B10",
        bg_surface: "#0E1118",
        bg_elevated: "#141925",
        border: "#1e2433",
        updated_at: 1,
      },
      avatarMode: "vrm-ondemand",
      blitzDiagnostics: true,
    });

    render(() => <App />);
    await waitFor(() => {
      expect(screen.getByTestId("runtime-badge")).toHaveTextContent("blitz");
    });

    await fireEvent.click(screen.getByTestId("nav-hud"));
    await waitFor(() => {
      expect(screen.getByTestId("vrm-blitz-gate-notice")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("vrm-webview-stage")).not.toBeInTheDocument();
    expect(shellStore.avatarMode()).toBe("orb2d");

    // Now simulate webview-runtime
    capSpy.mockResolvedValue({
      runtime: "webview",
      supportsVrm: true,
      supportsControl: false,
      isDesktop: true,
    });
    await shellStore.bootstrap();
    await waitFor(() => {
      expect(screen.getByTestId("vrm-webview-stage")).toBeInTheDocument();
    });

    capSpy.mockRestore();
    setSpy.mockRestore();
  });
});
