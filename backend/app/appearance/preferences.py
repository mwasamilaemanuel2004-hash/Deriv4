"""Appearance preferences: defaults, validation, persistence, resolution.

A preference row is a rendering choice, not a permission. Saving one changes
what the operator sees; it cannot change a position, a risk limit or a decision.

Invalid choices are rejected rather than stored and ignored: a theme that fails
contrast is refused with the failing pairs named, because a stored preference
that the frontend must silently override is a lie about what was saved.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.appearance.tokens import (
    ColorMode,
    DesignStyle,
    SemanticToken,
    Theme,
    default_theme,
    style_catalog,
    theme_for,
    validate_overrides,
)
from app.models import AppearancePreference, User


class Density(StrEnum):
    COMFORTABLE = "comfortable"
    COMPACT = "compact"


class Contrast(StrEnum):
    NORMAL = "normal"
    HIGH = "high"


class MotionIntensity(StrEnum):
    OFF = "off"
    SUBTLE = "subtle"
    FULL = "full"


class AppearanceRejected(ValueError):
    def __init__(self, problems: tuple[str, ...]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Choice:
    style: DesignStyle = DesignStyle.MINIMAL
    mode: ColorMode = ColorMode.DARK
    density: Density = Density.COMFORTABLE
    contrast: Contrast = Contrast.NORMAL
    motion_enabled: bool = True
    motion_intensity: MotionIntensity = MotionIntensity.SUBTLE
    reduced_motion: bool = False
    colors: dict[SemanticToken, str] = field(default_factory=dict)

    def theme(self) -> Theme:
        base = theme_for(self.style, self.mode)
        if not self.colors:
            return base
        return Theme(
            style=base.style,
            mode=base.mode,
            tokens={**base.tokens, **self.colors},
            surface_treatment=base.surface_treatment,
            motion=base.motion,
            description=base.description,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "style": self.style.value,
            "mode": self.mode.value,
            "density": self.density.value,
            "contrast": self.contrast.value,
            "motion_enabled": self.motion_enabled,
            "motion_intensity": self.motion_intensity.value,
            "reduced_motion": self.reduced_motion,
            "colors": {token.value: value for token, value in self.colors.items()},
        }


DEFAULT_CHOICE = Choice()


def _parse_colors(raw: dict[str, str]) -> dict[SemanticToken, str]:
    parsed: dict[SemanticToken, str] = {}
    for name, value in raw.items():
        try:
            parsed[SemanticToken(name)] = value
        except ValueError as error:
            raise AppearanceRejected((f"{name} is not a semantic token",)) from error
    return parsed


def _validate(choice: Choice) -> None:
    problems: list[str] = []
    if choice.motion_intensity is MotionIntensity.OFF and choice.motion_enabled:
        problems.append("motion_intensity 'off' contradicts motion_enabled true")
    if choice.reduced_motion and choice.motion_intensity is MotionIntensity.FULL:
        problems.append("reduced_motion true cannot be combined with motion_intensity 'full'")
    if problems:
        raise AppearanceRejected(tuple(problems))
    if choice.colors:
        validation = validate_overrides(theme_for(choice.style, choice.mode), choice.colors)
        if not validation.ok:
            raise AppearanceRejected(validation.problems)


def load(session: Session, user: User) -> Choice | None:
    row = session.execute(
        select(AppearancePreference).where(AppearancePreference.user_id == user.id)
    ).scalar_one_or_none()
    if row is None:
        return None
    return Choice(
        style=DesignStyle(row.style),
        mode=ColorMode(row.mode),
        density=Density(row.density),
        contrast=Contrast(row.contrast),
        motion_enabled=row.motion_enabled,
        motion_intensity=MotionIntensity(row.motion_intensity),
        reduced_motion=row.reduced_motion,
        colors=_parse_colors(dict(row.colors or {})),
    )


def save(session: Session, user: User, choice: Choice) -> Choice:
    _validate(choice)
    row = session.execute(
        select(AppearancePreference).where(AppearancePreference.user_id == user.id)
    ).scalar_one_or_none()
    payload = {
        "style": choice.style.value,
        "mode": choice.mode.value,
        "density": choice.density.value,
        "contrast": choice.contrast.value,
        "motion_enabled": choice.motion_enabled,
        "motion_intensity": choice.motion_intensity.value,
        "reduced_motion": choice.reduced_motion,
        "colors": {token.value: value for token, value in choice.colors.items()},
        "updated_at": datetime.now(UTC),
    }
    if row is None:
        session.add(AppearancePreference(user_id=user.id, **payload))
    else:
        for key, value in payload.items():
            setattr(row, key, value)
    session.commit()
    return choice


def reset(session: Session, user: User) -> None:
    row = session.execute(
        select(AppearancePreference).where(AppearancePreference.user_id == user.id)
    ).scalar_one_or_none()
    if row is not None:
        session.delete(row)
        session.commit()


def resolve(session: Session, user: User) -> dict[str, object]:
    """The choice in force, the theme it produces, and its measured contrast."""

    choice = load(session, user) or DEFAULT_CHOICE
    theme = choice.theme()
    return {
        "choice": choice.as_dict(),
        "theme": theme.as_dict(),
        "contrast": theme.contrast_report().as_dict(),
        "source": "stored" if load(session, user) else "default",
        "available_styles": [style.value for style in DesignStyle],
        "available_tokens": [token.value for token in SemanticToken],
        "defaults": DEFAULT_CHOICE.as_dict(),
        "default_theme": default_theme().as_dict(),
        "note": "Appearance only. No theme changes market data, risk values or financial calculations.",
    }


def catalog() -> list[dict[str, object]]:
    return [{**theme.as_dict(), "contrast": theme.contrast_report().as_dict()} for theme in style_catalog()]
