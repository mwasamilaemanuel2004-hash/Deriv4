import { useEffect, useMemo, useState } from "react";
import { api } from "./api";
import {
  applyTheme,
  clearTheme,
  type Choice,
  type ColorMode,
  type Contrast,
  type Density,
  type DesignStyle,
  type MotionIntensity,
  type ThemePayload,
} from "./theme";

interface StylesResponse {
  styles: (ThemePayload & { contrast: { passes: boolean; failures: { foreground: string; background: string; ratio: number; minimum: number }[] } })[];
}

interface PreferencesResponse {
  choice: Choice;
  theme: ThemePayload;
  source: "stored" | "default";
  contrast: { passes: boolean; failures: { foreground: string; background: string; ratio: number; minimum: number }[] };
  note: string;
}

const COLOR_FIELDS: { token: string; label: string }[] = [
  { token: "primary", label: "Primary" },
  { token: "accent", label: "Accent" },
  { token: "background", label: "Background" },
  { token: "surface", label: "Surface" },
  { token: "text_primary", label: "Text" },
];

const STYLE_LABELS: Record<DesignStyle, string> = {
  neumorphism: "Neumorphism",
  claymorphism: "Claymorphism",
  spatial: "Spatial",
  skeuomorphism: "Skeuomorphism",
  minimal: "Minimal",
  glassmorphism: "Glassmorphism",
  hybrid_adaptive: "Hybrid adaptive",
};

const MODE_LABELS: Record<ColorMode, string> = { light: "Light", dark: "Dark", system: "Follow system" };
const DENSITY_LABELS: Record<Density, string> = { comfortable: "Comfortable", compact: "Compact" };
const CONTRAST_LABELS: Record<Contrast, string> = { normal: "Normal", high: "High" };
const INTENSITY_LABELS: Record<MotionIntensity, string> = { off: "Off", subtle: "Subtle", full: "Full" };

const DEFAULT_CHOICE: Choice = {
  style: "minimal",
  mode: "dark",
  density: "comfortable",
  contrast: "normal",
  motion_enabled: true,
  motion_intensity: "subtle",
  reduced_motion: false,
  colors: {},
};

function uniqueStyles(styles: StylesResponse["styles"]): DesignStyle[] {
  return [...new Set(styles.map((style) => style.style))];
}

export function AppearancePanel() {
  const [styles, setStyles] = useState<StylesResponse["styles"]>([]);
  const [choice, setChoice] = useState<Choice>(DEFAULT_CHOICE);
  const [source, setSource] = useState<"stored" | "default">("default");
  const [failures, setFailures] = useState<string[]>([]);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    Promise.all([api<StylesResponse>("/appearance/styles"), api<PreferencesResponse>("/appearance/preferences")])
      .then(([catalog, saved]) => {
        if (cancelled) return;
        setStyles(catalog.styles);
        setChoice(saved.choice);
        setSource(saved.source);
      })
      .catch((error: unknown) => {
        if (!cancelled) setFailures([error instanceof Error ? error.message : "Appearance settings are unavailable."]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const theme = useMemo<ThemePayload | null>(() => {
    const match = styles.find((style) => style.style === choice.style);
    if (!match) return null;
    const mode = choice.mode === "system" ? "dark" : choice.mode;
    const base = styles.find((style) => style.style === choice.style && style.mode === mode) ?? match;
    return { ...base, tokens: { ...base.tokens, ...choice.colors } };
  }, [styles, choice]);

  useEffect(() => {
    if (theme) applyTheme(theme, choice);
  }, [theme, choice]);

  useEffect(() => () => clearTheme(), []);

  const update = <K extends keyof Choice>(key: K, value: Choice[K]) =>
    setChoice((current) => ({ ...current, [key]: value }));

  const setColor = (token: string, value: string) =>
    setChoice((current) => ({ ...current, colors: { ...current.colors, [token]: value } }));

  async function save() {
    setBusy(true);
    setFailures([]);
    setNotice("");
    try {
      const saved = await api<PreferencesResponse>("/appearance/preferences", {
        method: "PUT",
        body: JSON.stringify(choice),
      });
      setChoice(saved.choice);
      setSource(saved.source);
      setNotice("Appearance saved to your account.");
    } catch (error: unknown) {
      const detail = error instanceof Error ? error.message : "Could not save appearance.";
      setFailures(detail.split("; "));
    } finally {
      setBusy(false);
    }
  }

  async function reset() {
    setBusy(true);
    setFailures([]);
    try {
      const saved = await api<PreferencesResponse>("/appearance/preferences", { method: "DELETE" });
      setChoice(saved.choice);
      setSource(saved.source);
      setNotice("Defaults restored.");
    } catch (error: unknown) {
      setFailures([error instanceof Error ? error.message : "Could not reset appearance."]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel appearance-panel">
      <div className="panel-heading">
        <div>
          <div className="eyebrow">SETTINGS · APPEARANCE</div>
          <h2>Terminal appearance</h2>
          <p>
            Seven working styles, light and dark, your own colours and motion. The preview applies immediately;
            nothing here changes market data, risk values or financial calculations.
          </p>
        </div>
      </div>

      {failures.length > 0 && (
        <div className="notice error" role="alert">
          {failures.join(" · ")}
        </div>
      )}
      {notice && <div className="notice success">{notice}</div>}

      <div className="appearance-grid">
        <label>
          Style
          <select value={choice.style} onChange={(event) => update("style", event.target.value as DesignStyle)}>
            {(styles.length > 0 ? uniqueStyles(styles) : (["minimal"] as DesignStyle[])).map((style) => (
              <option key={style} value={style}>
                {STYLE_LABELS[style]}
              </option>
            ))}
          </select>
        </label>

        <label>
          Mode
          <select value={choice.mode} onChange={(event) => update("mode", event.target.value as ColorMode)}>
            {Object.entries(MODE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>

        <label>
          Density
          <select value={choice.density} onChange={(event) => update("density", event.target.value as Density)}>
            {Object.entries(DENSITY_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>

        <label>
          Contrast
          <select value={choice.contrast} onChange={(event) => update("contrast", event.target.value as Contrast)}>
            {Object.entries(CONTRAST_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>

        <label>
          Animation intensity
          <select
            value={choice.motion_intensity}
            onChange={(event) => update("motion_intensity", event.target.value as MotionIntensity)}
          >
            {Object.entries(INTENSITY_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>

        <label className="appearance-toggle">
          <input
            type="checkbox"
            checked={choice.motion_enabled}
            onChange={(event) => update("motion_enabled", event.target.checked)}
          />
          Enable animations
        </label>

        <label className="appearance-toggle">
          <input
            type="checkbox"
            checked={choice.reduced_motion}
            onChange={(event) => update("reduced_motion", event.target.checked)}
          />
          Reduced motion
        </label>
      </div>

      <div className="appearance-colors">
        {COLOR_FIELDS.map(({ token, label }) => (
          <label key={token}>
            {label}
            <input
              type="color"
              value={choice.colors[token] ?? theme?.tokens[token] ?? "#000000"}
              onChange={(event) => setColor(token, event.target.value)}
            />
          </label>
        ))}
      </div>

      <div className="appearance-preview" aria-label="Theme preview">
        <span className="appearance-swatch" data-token="primary" />
        <span className="appearance-swatch" data-token="accent" />
        <span className="appearance-swatch" data-token="profit" />
        <span className="appearance-swatch" data-token="loss" />
        <span className="appearance-preview-text">Preview text on the current surface</span>
      </div>

      <div className="appearance-actions">
        <button className="button primary" disabled={busy || !theme} onClick={() => void save()}>
          {busy ? "Saving..." : "Save appearance"}
        </button>
        <button className="button subtle" disabled={busy} onClick={() => void reset()}>
          Restore defaults
        </button>
        <span className="appearance-source">
          {source === "stored" ? "Stored on your account" : "Using the system default"}
        </span>
      </div>
    </section>
  );
}
