import { createSignal } from "solid-js";
import type {
  ColorMode,
  DarkGlassThemeConfig,
  TenantId,
  ThemePresetId,
} from "~/api/types";

export const DARKGLASS_STORAGE_KEY = "awkit-darkglass-override";

export interface ThemePresetDefinition {
  id: ThemePresetId;
  label: string;
  accent: string;
  accentSecondary: string;
  bgDeep: string;
  bgBase: string;
  bgSurface: string;
  bgElevated: string;
  border: string;
}

export const DARKGLASS_PRESETS: readonly ThemePresetDefinition[] = [
  {
    id: "obsidian",
    label: "Obsidian",
    accent: "#22d3ee",
    accentSecondary: "#a78bfa",
    bgDeep: "#06080E",
    bgBase: "#090b10",
    bgSurface: "#0C0E13",
    bgElevated: "#141925",
    border: "#1e2433",
  },
  {
    id: "aitherium-obsidian",
    label: "Aitherium Obsidian",
    accent: "#00E5FF",
    accentSecondary: "#b8c6db",
    bgDeep: "#07080B",
    bgBase: "#090B10",
    bgSurface: "#0E1118",
    bgElevated: "#141925",
    border: "#1e2433",
  },
  {
    id: "uprizeos",
    label: "UprizeOS",
    accent: "#10b981",
    accentSecondary: "#f97316",
    bgDeep: "#080A0C",
    bgBase: "#0e1115",
    bgSurface: "#141920",
    bgElevated: "#1d2530",
    border: "#1f2937",
  },
  {
    id: "gargbot",
    label: "GargBot",
    accent: "#f4b740",
    accentSecondary: "#3b82f6",
    bgDeep: "#0D1117",
    bgBase: "#161b22",
    bgSurface: "#1C2230",
    bgElevated: "#262d3d",
    border: "#262d3d",
  },
  {
    id: "aither-gold",
    label: "Aither Gold",
    accent: "#f59e0b",
    accentSecondary: "#fbbf24",
    bgDeep: "#080705",
    bgBase: "#0e0c08",
    bgSurface: "#12100B",
    bgElevated: "#1d1a11",
    border: "#2b2518",
  },
  {
    id: "emerald-ops",
    label: "Emerald Ops",
    accent: "#10b981",
    accentSecondary: "#34d399",
    bgDeep: "#050A08",
    bgBase: "#08100d",
    bgSurface: "#0B1410",
    bgElevated: "#12211b",
    border: "#1a3028",
  },
  {
    id: "crimson-ops",
    label: "Crimson Ops",
    accent: "#f43f5e",
    accentSecondary: "#fb7185",
    bgDeep: "#0A0507",
    bgBase: "#10080b",
    bgSurface: "#140B0E",
    bgElevated: "#211217",
    border: "#301920",
  },
  {
    id: "deep-violet",
    label: "Deep Violet",
    accent: "#a855f7",
    accentSecondary: "#c084fc",
    bgDeep: "#08060E",
    bgBase: "#0d0917",
    bgSurface: "#110C1B",
    bgElevated: "#1b132b",
    border: "#291d40",
  },
  {
    id: "arctic-glass",
    label: "Arctic Glass",
    accent: "#38bdf8",
    accentSecondary: "#818cf8",
    bgDeep: "#060911",
    bgBase: "#0a0f1c",
    bgSurface: "#0D1320",
    bgElevated: "#151e33",
    border: "#1e2b47",
  },
] as const;

export function presetById(id: string): ThemePresetDefinition {
  return (
    DARKGLASS_PRESETS.find((p) => p.id === id) ??
    DARKGLASS_PRESETS.find((p) => p.id === "aitherium-obsidian")!
  );
}

export function buildThemeConfig(
  presetId: string = "aitherium-obsidian",
  mode: ColorMode = "dark",
  overrides?: Partial<DarkGlassThemeConfig>,
): DarkGlassThemeConfig {
  const p = presetById(presetId);
  const accent = overrides?.accent ?? overrides?.accent_primary ?? p.accent;
  const accentAlt =
    overrides?.accent_alt ?? overrides?.accent_secondary ?? p.accentSecondary;
  return {
    preset: p.id,
    mode,
    accent,
    accent_alt: accentAlt,
    accent_primary: accent,
    accent_secondary: accentAlt,
    bg_deep: overrides?.bg_deep ?? p.bgDeep,
    bg_base: overrides?.bg_base ?? p.bgBase,
    bg_surface: overrides?.bg_surface ?? p.bgSurface,
    bg_elevated: overrides?.bg_elevated ?? p.bgElevated,
    border: overrides?.border ?? p.border,
    updated_at: overrides?.updated_at ?? Math.floor(Date.now() / 1000),
  };
}

export function tenantDefaultPreset(tenantId: TenantId): ThemePresetId {
  switch (tenantId) {
    case "tnt_garg":
      return "gargbot";
    case "tnt_uprize":
      return "uprizeos";
    case "tnt_aitherium":
    default:
      return "aitherium-obsidian";
  }
}

const [activeTheme, setActiveTheme] = createSignal<DarkGlassThemeConfig>(
  buildThemeConfig("aitherium-obsidian", "dark"),
);

export function getActiveTheme(): DarkGlassThemeConfig {
  return activeTheme();
}

export function loadSavedDarkGlassOverride(): Partial<DarkGlassThemeConfig> | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(DARKGLASS_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object"
      ? (parsed as Partial<DarkGlassThemeConfig>)
      : null;
  } catch {
    return null;
  }
}

export function saveDarkGlassOverride(
  theme: DarkGlassThemeConfig | null,
): void {
  if (typeof window === "undefined") return;
  try {
    if (!theme) {
      window.localStorage.removeItem(DARKGLASS_STORAGE_KEY);
    } else {
      window.localStorage.setItem(DARKGLASS_STORAGE_KEY, JSON.stringify(theme));
    }
  } catch {
    /* ignore storage quota / private mode */
  }
}

export function applyDarkGlassTheme(
  config: DarkGlassThemeConfig,
  persistLocal = true,
): void {
  setActiveTheme(config);
  if (persistLocal) {
    saveDarkGlassOverride(config);
  }
  if (typeof document === "undefined") return;

  const root = document.documentElement;
  root.setAttribute("data-theme", config.mode);
  root.setAttribute("data-darkglass-theme", config.preset);

  if (config.mode === "light") {
    // Let obsidian-tokens.css [data-theme="light"] control surface/contrast inversion,
    // while keeping brand accent identity if customized.
    root.style.removeProperty("--bg-deep");
    root.style.removeProperty("--bg-base");
    root.style.removeProperty("--bg-surface");
    root.style.removeProperty("--bg-elevated");
    root.style.setProperty("--accent-primary", config.accent_primary);
    root.style.setProperty("--accent-secondary", config.accent_secondary);
    root.style.setProperty("--color-primary", config.accent_primary);
    root.style.setProperty("--color-accent", config.accent_primary);
    return;
  }

  root.style.setProperty("--bg-deep", config.bg_deep);
  root.style.setProperty("--bg-base", config.bg_base);
  root.style.setProperty("--bg-surface", config.bg_surface);
  root.style.setProperty("--bg-elevated", config.bg_elevated);
  root.style.setProperty("--accent-primary", config.accent_primary);
  root.style.setProperty("--accent-secondary", config.accent_secondary);
  root.style.setProperty("--accent-alt", config.accent_alt);
  root.style.setProperty("--color-primary", config.accent_primary);
  root.style.setProperty("--color-accent", config.accent_primary);
  root.style.setProperty("--color-secondary", config.accent_secondary);
  root.style.setProperty("--color-base-100", config.bg_surface);
  root.style.setProperty("--color-base-200", config.bg_base);
  root.style.setProperty("--color-base-300", config.bg_elevated);
}
