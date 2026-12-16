"""Semantic design tokens, seven real styles, and measured contrast.

A style is a set of token values plus the surface treatment the frontend applies
(soft dual shadows, clay depth, spatial perspective, bevels, flat rules,
translucency, or a measured mix). Changing a style changes tokens and treatment;
it never changes trading logic, market data or risk values.

Contrast is computed, not asserted: WCAG 2.1 relative luminance, text pairs at
4.5:1 and non-text pairs at 3:1.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class DesignStyle(StrEnum):
    NEUMORPHISM = "neumorphism"
    CLAYMORPHISM = "claymorphism"
    SPATIAL = "spatial"
    SKEUOMORPHISM = "skeuomorphism"
    MINIMAL = "minimal"
    GLASS = "glassmorphism"
    HYBRID_ADAPTIVE = "hybrid_adaptive"


class ColorMode(StrEnum):
    LIGHT = "light"
    DARK = "dark"
    SYSTEM = "system"


class SemanticToken(StrEnum):
    PRIMARY = "primary"
    SECONDARY = "secondary"
    ACCENT = "accent"
    BACKGROUND = "background"
    SURFACE = "surface"
    ELEVATED_SURFACE = "elevated_surface"
    TEXT_PRIMARY = "text_primary"
    TEXT_SECONDARY = "text_secondary"
    BORDER = "border"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"
    NEUTRAL = "neutral"
    BUY = "buy"
    SELL = "sell"
    PROFIT = "profit"
    LOSS = "loss"
    RISK = "risk"
    INFO = "info"
    FOCUS = "focus"
    ON_ACCENT = "on_accent"


#: Pairs that carry text, and must reach 4.5:1.
TEXT_PAIRS: tuple[tuple[SemanticToken, SemanticToken], ...] = (
    (SemanticToken.TEXT_PRIMARY, SemanticToken.BACKGROUND),
    (SemanticToken.TEXT_PRIMARY, SemanticToken.SURFACE),
    (SemanticToken.TEXT_SECONDARY, SemanticToken.BACKGROUND),
    (SemanticToken.TEXT_SECONDARY, SemanticToken.SURFACE),
    (SemanticToken.ON_ACCENT, SemanticToken.ACCENT),
)

#: Pairs used for accents, badges and state colours, and must reach 3:1.
NON_TEXT_PAIRS: tuple[tuple[SemanticToken, SemanticToken], ...] = (
    (SemanticToken.PRIMARY, SemanticToken.BACKGROUND),
    (SemanticToken.ACCENT, SemanticToken.BACKGROUND),
    (SemanticToken.SUCCESS, SemanticToken.SURFACE),
    (SemanticToken.WARNING, SemanticToken.SURFACE),
    (SemanticToken.ERROR, SemanticToken.SURFACE),
    (SemanticToken.BUY, SemanticToken.SURFACE),
    (SemanticToken.SELL, SemanticToken.SURFACE),
    (SemanticToken.PROFIT, SemanticToken.SURFACE),
    (SemanticToken.LOSS, SemanticToken.SURFACE),
    (SemanticToken.RISK, SemanticToken.SURFACE),
    (SemanticToken.INFO, SemanticToken.SURFACE),
    (SemanticToken.FOCUS, SemanticToken.BACKGROUND),
    (SemanticToken.FOCUS, SemanticToken.SURFACE),
)

#: Dividers are decoration, not the boundary that identifies a control, so WCAG
#: 1.4.11 (3:1) does not apply to them. They are still measured and reported, at
#: a floor that keeps a hairline visible on the surface it separates.
ADVISORY_PAIRS: tuple[tuple[SemanticToken, SemanticToken], ...] = (
    (SemanticToken.BORDER, SemanticToken.SURFACE),
)

TEXT_MIN_RATIO = 4.5
NON_TEXT_MIN_RATIO = 3.0
ADVISORY_MIN_RATIO = 1.25


def _channel(value: int) -> float:
    srgb = value / 255
    return srgb / 12.92 if srgb <= 0.04045 else ((srgb + 0.055) / 1.055) ** 2.4


def relative_luminance(hex_color: str) -> float:
    value = hex_color.lstrip("#")
    if len(value) != 6:
        raise ValueError(f"expected #rrggbb, got {hex_color!r}")
    try:
        red, green, blue = (int(value[index : index + 2], 16) for index in (0, 2, 4))
    except ValueError as error:
        raise ValueError(f"expected #rrggbb, got {hex_color!r}") from error
    return 0.2126 * _channel(red) + 0.7152 * _channel(green) + 0.0722 * _channel(blue)


def contrast_ratio(foreground: str, background: str) -> float:
    lighter, darker = sorted((relative_luminance(foreground), relative_luminance(background)), reverse=True)
    return round((lighter + 0.05) / (darker + 0.05), 2)


@dataclass(frozen=True)
class ContrastCheck:
    foreground: str
    background: str
    ratio: float
    minimum: float
    kind: str
    passes: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "foreground": self.foreground,
            "background": self.background,
            "ratio": self.ratio,
            "minimum": self.minimum,
            "kind": self.kind,
            "passes": self.passes,
        }


@dataclass(frozen=True)
class ContrastReport:
    style: DesignStyle
    mode: ColorMode
    checks: tuple[ContrastCheck, ...]

    @property
    def failures(self) -> tuple[ContrastCheck, ...]:
        return tuple(check for check in self.checks if not check.passes and check.kind != "advisory")

    @property
    def passes(self) -> bool:
        return not self.failures

    def as_dict(self) -> dict[str, object]:
        return {
            "style": self.style.value,
            "mode": self.mode.value,
            "passes": self.passes,
            "checks": [check.as_dict() for check in self.checks],
            "failures": [check.as_dict() for check in self.failures],
        }


@dataclass(frozen=True)
class Theme:
    style: DesignStyle
    mode: ColorMode
    tokens: dict[SemanticToken, str]
    #: What the frontend must actually do to render this style.
    surface_treatment: str
    motion: str
    description: str

    def as_dict(self) -> dict[str, object]:
        return {
            "style": self.style.value,
            "mode": self.mode.value,
            "tokens": {token.value: value for token, value in self.tokens.items()},
            "surface_treatment": self.surface_treatment,
            "motion": self.motion,
            "description": self.description,
        }

    def contrast_report(self) -> ContrastReport:
        checks: list[ContrastCheck] = []
        for kind, pairs, minimum in (
            ("text", TEXT_PAIRS, TEXT_MIN_RATIO),
            ("non_text", NON_TEXT_PAIRS, NON_TEXT_MIN_RATIO),
            ("advisory", ADVISORY_PAIRS, ADVISORY_MIN_RATIO),
        ):
            for foreground, background in pairs:
                ratio = contrast_ratio(self.tokens[foreground], self.tokens[background])
                checks.append(
                    ContrastCheck(
                        foreground=foreground.value,
                        background=background.value,
                        ratio=ratio,
                        minimum=minimum,
                        kind=kind,
                        passes=ratio >= minimum,
                    )
                )
        return ContrastReport(style=self.style, mode=self.mode, checks=tuple(checks))


_PALETTES: dict[tuple[DesignStyle, ColorMode], dict[SemanticToken, str]] = {}


def _palette(
    *,
    style: DesignStyle,
    mode: ColorMode,
    primary: str,
    secondary: str,
    accent: str,
    background: str,
    surface: str,
    elevated: str,
    text_primary: str,
    text_secondary: str,
    border: str,
) -> None:
    _PALETTES[(style, mode)] = {
        SemanticToken.PRIMARY: primary,
        SemanticToken.SECONDARY: secondary,
        SemanticToken.ACCENT: accent,
        SemanticToken.BACKGROUND: background,
        SemanticToken.SURFACE: surface,
        SemanticToken.ELEVATED_SURFACE: elevated,
        SemanticToken.TEXT_PRIMARY: text_primary,
        SemanticToken.TEXT_SECONDARY: text_secondary,
        SemanticToken.BORDER: border,
        SemanticToken.SUCCESS: "#1f9d6b" if mode is ColorMode.LIGHT else "#4ade9b",
        SemanticToken.WARNING: "#9a6300" if mode is ColorMode.LIGHT else "#f5c04a",
        SemanticToken.ERROR: "#b3261e" if mode is ColorMode.LIGHT else "#ff8a80",
        SemanticToken.NEUTRAL: "#5f6b73" if mode is ColorMode.LIGHT else "#9fb0ba",
        SemanticToken.BUY: "#0b6b4f" if mode is ColorMode.LIGHT else "#3ddc97",
        SemanticToken.SELL: "#9a3412" if mode is ColorMode.LIGHT else "#ff9a76",
        SemanticToken.PROFIT: "#0f7a45" if mode is ColorMode.LIGHT else "#5ce1a0",
        SemanticToken.LOSS: "#a61b1b" if mode is ColorMode.LIGHT else "#ff8080",
        SemanticToken.RISK: "#8a4b00" if mode is ColorMode.LIGHT else "#ffb35c",
        SemanticToken.INFO: "#0b5c8a" if mode is ColorMode.LIGHT else "#6fc3f0",
        SemanticToken.FOCUS: accent,
        SemanticToken.ON_ACCENT: "#101820" if mode is ColorMode.DARK else "#ffffff",
    }


_palette(
    style=DesignStyle.NEUMORPHISM,
    mode=ColorMode.DARK,
    primary="#8fb8ff",
    secondary="#b6c2d1",
    accent="#c8f169",
    background="#1c2126",
    surface="#22282e",
    elevated="#282f36",
    text_primary="#eef2f5",
    text_secondary="#b3bfc8",
    border="#39424b",
)
_palette(
    style=DesignStyle.NEUMORPHISM,
    mode=ColorMode.LIGHT,
    primary="#1f5fd0",
    secondary="#4a5866",
    accent="#3f6b00",
    background="#e8ecf1",
    surface="#eef2f7",
    elevated="#f6f9fc",
    text_primary="#161b20",
    text_secondary="#44505b",
    border="#c3ccd6",
)
_palette(
    style=DesignStyle.CLAYMORPHISM,
    mode=ColorMode.DARK,
    primary="#9d8cff",
    secondary="#ffc2e2",
    accent="#8ef0c8",
    background="#211c2b",
    surface="#2a2436",
    elevated="#332c41",
    text_primary="#f4effa",
    text_secondary="#c5b9d6",
    border="#453b56",
)
_palette(
    style=DesignStyle.CLAYMORPHISM,
    mode=ColorMode.LIGHT,
    primary="#4b3fb5",
    secondary="#a3325f",
    accent="#0c6b52",
    background="#f4eefc",
    surface="#fbf7ff",
    elevated="#ffffff",
    text_primary="#241d33",
    text_secondary="#524669",
    border="#d8cdeb",
)
_palette(
    style=DesignStyle.SPATIAL,
    mode=ColorMode.DARK,
    primary="#6ea8ff",
    secondary="#8fd3ff",
    accent="#f0b45a",
    background="#0d1520",
    surface="#141f2c",
    elevated="#1b2938",
    text_primary="#eaf1f8",
    text_secondary="#a9bacb",
    border="#26384a",
)
_palette(
    style=DesignStyle.SPATIAL,
    mode=ColorMode.LIGHT,
    primary="#124f9c",
    secondary="#0b6b7a",
    accent="#8a5200",
    background="#eef3f9",
    surface="#f7fafd",
    elevated="#ffffff",
    text_primary="#0f1a26",
    text_secondary="#405060",
    border="#c9d6e3",
)
_palette(
    style=DesignStyle.SKEUOMORPHISM,
    mode=ColorMode.DARK,
    primary="#a8c7ff",
    secondary="#d9c7a3",
    accent="#e8c86a",
    background="#1a1712",
    surface="#241f18",
    elevated="#2d271e",
    text_primary="#f5efe2",
    text_secondary="#c6b9a1",
    border="#463c2c",
)
_palette(
    style=DesignStyle.SKEUOMORPHISM,
    mode=ColorMode.LIGHT,
    primary="#1d4ed8",
    secondary="#5b4a2f",
    accent="#7a4b00",
    background="#efe9dd",
    surface="#f8f4ea",
    elevated="#fffdf7",
    text_primary="#1c1a16",
    text_secondary="#4f473a",
    border="#cfc3ac",
)
_palette(
    style=DesignStyle.MINIMAL,
    mode=ColorMode.DARK,
    primary="#d8e3ec",
    secondary="#93a4b1",
    accent="#c8f169",
    background="#0f1216",
    surface="#151a20",
    elevated="#1b222a",
    text_primary="#f2f5f7",
    text_secondary="#a6b3bd",
    border="#2b343d",
)
_palette(
    style=DesignStyle.MINIMAL,
    mode=ColorMode.LIGHT,
    primary="#12181d",
    secondary="#4d5a66",
    accent="#3d6b00",
    background="#ffffff",
    surface="#f6f7f9",
    elevated="#ffffff",
    text_primary="#0d1116",
    text_secondary="#48545f",
    border="#d5dbe1",
)
_palette(
    style=DesignStyle.GLASS,
    mode=ColorMode.DARK,
    primary="#9fd0ff",
    secondary="#c3b6ff",
    accent="#a8f0c6",
    background="#0b1420",
    surface="#16222f",
    elevated="#1d2b3a",
    text_primary="#f0f6fb",
    text_secondary="#b6c6d4",
    border="#33465a",
)
_palette(
    style=DesignStyle.GLASS,
    mode=ColorMode.LIGHT,
    primary="#14509e",
    secondary="#4b2fa8",
    accent="#0b6b4f",
    background="#eef4fb",
    surface="#ffffff",
    elevated="#ffffff",
    text_primary="#0c1622",
    text_secondary="#3d4c5c",
    border="#c7d5e4",
)
_palette(
    style=DesignStyle.HYBRID_ADAPTIVE,
    mode=ColorMode.DARK,
    primary="#7fc4ff",
    secondary="#b9a6ff",
    accent="#c8f169",
    background="#111820",
    surface="#18222c",
    elevated="#1f2c38",
    text_primary="#edf3f8",
    text_secondary="#adbcc7",
    border="#2c3d4c",
)
_palette(
    style=DesignStyle.HYBRID_ADAPTIVE,
    mode=ColorMode.LIGHT,
    primary="#15529c",
    secondary="#4a3ab0",
    accent="#3d6b00",
    background="#f2f5f8",
    surface="#ffffff",
    elevated="#ffffff",
    text_primary="#0e1620",
    text_secondary="#44525f",
    border="#cbd6e0",
)

#: The treatment each style actually applies, so the frontend cannot claim a
#: style it does not render.
_TREATMENTS: dict[DesignStyle, tuple[str, str, str]] = {
    DesignStyle.NEUMORPHISM: (
        "dual directional shadows on raised and recessed surfaces, 14-20px radius, no borders on cards",
        "short 120-180ms ease-out on press and hover only",
        "Soft monochrome depth: surfaces share the background hue and are separated by light and shadow, "
        "so contrast comes from the palette rather than from borders.",
    ),
    DesignStyle.CLAYMORPHISM: (
        "2px inner highlight, 10px soft outer shadow, 22px radius, tactile pressed state",
        "160-220ms spring on press, no continuous motion",
        "Dimensional but restrained: large radii and one shadow layer, never inflated blobs.",
    ),
    DesignStyle.SPATIAL: (
        "stacked z-layers with a 1px light edge, 8px perspective offset, floating panels",
        "180-240ms translate and opacity, respects reduced motion",
        "Depth carries hierarchy: panels sit on planes, and navigation lifts the active plane.",
    ),
    DesignStyle.SKEUOMORPHISM: (
        "bevelled edges, inset grooves on inputs, 6px radius, engraved labels",
        "80-140ms mechanical snap",
        "Instrument-panel metaphors: real-world affordances on switches and controls, no decorative realism.",
    ),
    DesignStyle.MINIMAL: (
        "flat surfaces, 1px hairline rules, 6px radius, no shadows",
        "0-120ms opacity only",
        "Information first: strong type hierarchy, dense tables, no ornament.",
    ),
    DesignStyle.GLASS: (
        "translucent surfaces with 12px backdrop blur behind panels only, 1px light border",
        "200-260ms opacity and blur ramp",
        "Translucency is bounded: never behind text-heavy tables, and disabled under reduced motion.",
    ),
    DesignStyle.HYBRID_ADAPTIVE: (
        "flat base with one soft shadow on elevated panels, 12px radius, measured blur on overlays",
        "140-200ms, reduced on low-end devices",
        "A measured mix: minimal structure, one depth cue, one accent.",
    ),
}


def style_catalog() -> tuple[Theme, ...]:
    themes: list[Theme] = []
    for (style, mode), tokens in _PALETTES.items():
        treatment, motion, description = _TREATMENTS[style]
        themes.append(
            Theme(
                style=style,
                mode=mode,
                tokens=dict(tokens),
                surface_treatment=treatment,
                motion=motion,
                description=description,
            )
        )
    return tuple(themes)


def theme_for(style: DesignStyle, mode: ColorMode) -> Theme:
    resolved = ColorMode.DARK if mode is ColorMode.SYSTEM else mode
    for theme in style_catalog():
        if theme.style is style and theme.mode is resolved:
            return theme
    raise KeyError(f"no theme for {style}/{mode}")


def default_theme() -> Theme:
    return theme_for(DesignStyle.MINIMAL, ColorMode.DARK)


@dataclass(frozen=True)
class ThemeValidation:
    ok: bool
    problems: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    contrast: ContrastReport | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "problems": list(self.problems),
            "warnings": list(self.warnings),
            "contrast": None if self.contrast is None else self.contrast.as_dict(),
        }


def validate_overrides(theme: Theme, overrides: dict[SemanticToken, str]) -> ThemeValidation:
    """Judge a user's colour choices against the same thresholds as the catalog."""

    problems: list[str] = []
    for token, value in overrides.items():
        try:
            relative_luminance(value)
        except ValueError:
            problems.append(f"{token.value}: {value!r} is not #rrggbb")
    if problems:
        return ThemeValidation(ok=False, problems=tuple(problems))

    merged = Theme(
        style=theme.style,
        mode=theme.mode,
        tokens={
            **theme.tokens,
            **{token: value for token, value in overrides.items() if token in theme.tokens},
        },
        surface_treatment=theme.surface_treatment,
        motion=theme.motion,
        description=theme.description,
    )
    report = merged.contrast_report()
    for failure in report.failures:
        problems.append(
            f"{failure.foreground} on {failure.background} is {failure.ratio}:1, needs {failure.minimum}:1"
        )
    return ThemeValidation(ok=not problems, problems=tuple(problems), contrast=report)
