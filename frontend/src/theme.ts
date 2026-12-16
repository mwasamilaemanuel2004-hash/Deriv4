/**
 * Theme application: semantic tokens become CSS variables on the root element.
 *
 * The stylesheet reads the variables, so one call re-themes every component
 * without touching a single component. Legacy variable names (--bg, --panel,
 * --lime...) are set too, because the existing sheet still uses them; that
 * aliasing is the migration path, not a second source of truth.
 */

export type DesignStyle =
  | "neumorphism"
  | "claymorphism"
  | "spatial"
  | "skeuomorphism"
  | "minimal"
  | "glassmorphism"
  | "hybrid_adaptive";

export type ColorMode = "light" | "dark" | "system";
export type Density = "comfortable" | "compact";
export type Contrast = "normal" | "high";
export type MotionIntensity = "off" | "subtle" | "full";

export interface ThemePayload {
  style: DesignStyle;
  mode: ColorMode;
  tokens: Record<string, string>;
  surface_treatment: string;
  motion: string;
  description: string;
}

export interface Choice {
  style: DesignStyle;
  mode: ColorMode;
  density: Density;
  contrast: Contrast;
  motion_enabled: boolean;
  motion_intensity: MotionIntensity;
  reduced_motion: boolean;
  colors: Record<string, string>;
}

const TOKEN_VARS: Record<string, string> = {
  primary: "--color-primary",
  secondary: "--color-secondary",
  accent: "--color-accent",
  background: "--color-background",
  surface: "--color-surface",
  elevated_surface: "--color-elevated-surface",
  text_primary: "--color-text-primary",
  text_secondary: "--color-text-secondary",
  border: "--color-border",
  success: "--color-success",
  warning: "--color-warning",
  error: "--color-error",
  neutral: "--color-neutral",
  buy: "--color-buy",
  sell: "--color-sell",
  profit: "--color-profit",
  loss: "--color-loss",
  risk: "--color-risk",
  info: "--color-info",
  focus: "--color-focus",
  on_accent: "--color-on-accent",
};

/** Names the existing stylesheet already reads. */
const LEGACY_VARS: Record<string, string> = {
  background: "--bg",
  surface: "--panel",
  elevated_surface: "--panel-soft",
  border: "--line",
  text_secondary: "--muted",
  accent: "--lime",
  error: "--red",
};

export function resolveMode(mode: ColorMode): "light" | "dark" {
  if (mode !== "system") return mode;
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return "dark";
  return window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

export function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function motionMode(choice: Choice): "reduced" | "off" | "subtle" | "full" {
  if (choice.reduced_motion || prefersReducedMotion()) return "reduced";
  if (!choice.motion_enabled || choice.motion_intensity === "off") return "off";
  return choice.motion_intensity;
}

export function applyTheme(
  theme: ThemePayload,
  choice: Choice,
  root: HTMLElement = document.documentElement,
): void {
  const tokens = { ...theme.tokens, ...choice.colors };
  for (const [token, value] of Object.entries(tokens)) {
    const variable = TOKEN_VARS[token];
    if (variable) root.style.setProperty(variable, value);
    const legacy = LEGACY_VARS[token];
    if (legacy) root.style.setProperty(legacy, value);
  }
  root.style.setProperty("--color-primary-contrast", tokens.text_primary ?? "#ffffff");
  root.dataset.style = theme.style;
  root.dataset.mode = resolveMode(choice.mode);
  root.dataset.density = choice.density;
  root.dataset.contrast = choice.contrast;
  root.dataset.motion = motionMode(choice);
}

export function clearTheme(root: HTMLElement = document.documentElement): void {
  for (const variable of [...Object.values(TOKEN_VARS), ...Object.values(LEGACY_VARS)]) {
    root.style.removeProperty(variable);
  }
  delete root.dataset.style;
  delete root.dataset.mode;
  delete root.dataset.density;
  delete root.dataset.contrast;
  delete root.dataset.motion;
}
