import { beforeEach, describe, expect, it } from "vitest";
import {
  applyDarkGlassTheme,
  buildThemeConfig,
  DARKGLASS_PRESETS,
  DARKGLASS_STORAGE_KEY,
  tenantDefaultPreset,
} from "~/stores/theme";

describe("theme & DarkGlass presets", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.removeAttribute("data-theme");
    document.documentElement.removeAttribute("data-darkglass-theme");
  });

  it("exposes all 9 canonical Obsidian & DarkGlass presets", () => {
    const ids = DARKGLASS_PRESETS.map((p) => p.id);
    expect(ids).toEqual([
      "obsidian",
      "aitherium-obsidian",
      "uprizeos",
      "gargbot",
      "aither-gold",
      "emerald-ops",
      "crimson-ops",
      "deep-violet",
      "arctic-glass",
    ]);
  });

  it("maps tenant defaults accurately for tnt_aitherium, tnt_garg, tnt_uprize", () => {
    expect(tenantDefaultPreset("tnt_aitherium")).toBe("aitherium-obsidian");
    expect(tenantDefaultPreset("tnt_garg")).toBe("gargbot");
    expect(tenantDefaultPreset("tnt_uprize")).toBe("uprizeos");
  });

  it("applies preset tokens to :root, supports light mode, and persists override", () => {
    const garg = buildThemeConfig("gargbot", "dark");
    applyDarkGlassTheme(garg, true);

    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    expect(
      document.documentElement.getAttribute("data-darkglass-theme"),
    ).toBe("gargbot");
    expect(
      document.documentElement.style.getPropertyValue("--accent-primary"),
    ).toBe("#f4b740");
    expect(
      window.localStorage.getItem(DARKGLASS_STORAGE_KEY),
    ).toContain('"preset":"gargbot"');

    const light = buildThemeConfig("aitherium-obsidian", "light");
    applyDarkGlassTheme(light, false);
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  });
});
