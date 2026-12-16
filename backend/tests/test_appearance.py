"""Appearance: tokens, contrast, styles, and per-user preferences."""

from __future__ import annotations

import unittest

import support  # noqa: F401

from fastapi.testclient import TestClient

from app.appearance import preferences
from app.appearance.tokens import (
    TEXT_PAIRS,
    ColorMode,
    DesignStyle,
    SemanticToken,
    contrast_ratio,
    default_theme,
    relative_luminance,
    style_catalog,
    theme_for,
    validate_overrides,
)
from app.database import SessionLocal
from app.main import app
from app.models import User


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class ContrastMathTests(unittest.TestCase):
    def test_black_on_white_is_the_known_maximum(self) -> None:
        self.assertEqual(contrast_ratio("#000000", "#ffffff"), 21.0)

    def test_a_colour_against_itself_is_one(self) -> None:
        self.assertEqual(contrast_ratio("#336699", "#336699"), 1.0)

    def test_ratio_is_symmetric(self) -> None:
        self.assertEqual(contrast_ratio("#123456", "#abcdef"), contrast_ratio("#abcdef", "#123456"))

    def test_luminance_orders_light_above_dark(self) -> None:
        self.assertGreater(relative_luminance("#ffffff"), relative_luminance("#000000"))

    def test_a_bad_hex_is_refused(self) -> None:
        for value in ("#fff", "blue", "#12345g"):
            with self.assertRaises(ValueError):
                relative_luminance(value)


class CatalogTests(unittest.TestCase):
    def test_all_seven_styles_exist_in_both_modes(self) -> None:
        themes = style_catalog()
        self.assertEqual(len(themes), 14)
        self.assertEqual({theme.style for theme in themes}, set(DesignStyle))
        for style in DesignStyle:
            self.assertTrue(theme_for(style, ColorMode.LIGHT))
            self.assertTrue(theme_for(style, ColorMode.DARK))

    def test_every_theme_passes_its_own_measured_contrast(self) -> None:
        for theme in style_catalog():
            report = theme.contrast_report()
            self.assertTrue(report.passes, (theme.style, theme.mode, [f.as_dict() for f in report.failures]))
            text_checks = [check for check in report.checks if check.kind == "text"]
            self.assertEqual(len(text_checks), len(TEXT_PAIRS))
            for check in text_checks:
                self.assertGreaterEqual(check.ratio, 4.5, (theme.style, theme.mode, check.as_dict()))

    def test_every_theme_defines_every_semantic_token(self) -> None:
        for theme in style_catalog():
            self.assertEqual(set(theme.tokens), set(SemanticToken), theme.style)

    def test_styles_differ_in_their_brand_and_surface_tokens(self) -> None:
        brand = (
            SemanticToken.PRIMARY,
            SemanticToken.SECONDARY,
            SemanticToken.ACCENT,
            SemanticToken.BACKGROUND,
            SemanticToken.SURFACE,
            SemanticToken.ELEVATED_SURFACE,
            SemanticToken.TEXT_PRIMARY,
            SemanticToken.TEXT_SECONDARY,
            SemanticToken.BORDER,
        )
        dark = [theme for theme in style_catalog() if theme.mode is ColorMode.DARK]
        for index, first in enumerate(dark):
            for second in dark[index + 1 :]:
                shared = sum(1 for token in brand if first.tokens[token] == second.tokens[token])
                self.assertLess(shared, len(brand) // 2, (first.style, second.style))
                self.assertNotEqual(first.surface_treatment, second.surface_treatment)

    def test_state_colours_are_shared_across_styles_on_purpose(self) -> None:
        # Buy, sell, profit, loss and risk must mean the same thing in every
        # theme; a style that recoloured them would change meaning, not looks.
        for token in (
            SemanticToken.BUY,
            SemanticToken.SELL,
            SemanticToken.PROFIT,
            SemanticToken.LOSS,
            SemanticToken.RISK,
        ):
            values = {theme.tokens[token] for theme in style_catalog() if theme.mode is ColorMode.DARK}
            self.assertEqual(len(values), 1, token)

    def test_system_mode_resolves_to_dark(self) -> None:
        self.assertIs(theme_for(DesignStyle.MINIMAL, ColorMode.SYSTEM).mode, ColorMode.DARK)

    def test_the_default_theme_is_light_on_dark_minimal(self) -> None:
        theme = default_theme()
        self.assertIs(theme.style, DesignStyle.MINIMAL)
        self.assertIs(theme.mode, ColorMode.DARK)

    def test_trading_colours_are_semantically_distinct(self) -> None:
        theme = default_theme()
        self.assertNotEqual(theme.tokens[SemanticToken.BUY], theme.tokens[SemanticToken.SELL])
        self.assertNotEqual(theme.tokens[SemanticToken.PROFIT], theme.tokens[SemanticToken.LOSS])


class OverrideValidationTests(unittest.TestCase):
    def test_a_contrast_safe_override_is_accepted(self) -> None:
        theme = default_theme()
        result = validate_overrides(theme, {SemanticToken.ACCENT: "#e0ff8a"})
        self.assertTrue(result.ok, result.problems)

    def test_an_unreadable_override_is_refused_with_the_ratio(self) -> None:
        theme = default_theme()
        result = validate_overrides(theme, {SemanticToken.TEXT_PRIMARY: "#111418"})
        self.assertFalse(result.ok)
        self.assertTrue(any("needs 4.5:1" in problem for problem in result.problems))

    def test_a_non_hex_override_is_refused(self) -> None:
        result = validate_overrides(default_theme(), {SemanticToken.PRIMARY: "lime"})
        self.assertFalse(result.ok)
        self.assertIn("is not #rrggbb", result.problems[0])


class PreferenceRuleTests(unittest.TestCase):
    def test_off_intensity_contradicting_enabled_motion_is_refused(self) -> None:
        choice = preferences.Choice(motion_intensity=preferences.MotionIntensity.OFF, motion_enabled=True)
        with self.assertRaises(preferences.AppearanceRejected):
            preferences._validate(choice)

    def test_reduced_motion_with_full_intensity_is_refused(self) -> None:
        choice = preferences.Choice(motion_intensity=preferences.MotionIntensity.FULL, reduced_motion=True)
        with self.assertRaises(preferences.AppearanceRejected):
            preferences._validate(choice)

    def test_a_valid_choice_passes(self) -> None:
        preferences._validate(preferences.DEFAULT_CHOICE)


class AppearanceApiTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.client = TestClient(app)
        response = self.client.post(
            "/api/auth/register", json={"email": "look@example.com", "password": "password1234"}
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.token = str(response.json()["access_token"])

    def test_every_route_requires_authentication(self) -> None:
        self.assertEqual(self.client.get("/api/appearance/styles").status_code, 401)
        self.assertEqual(self.client.get("/api/appearance/preferences").status_code, 401)
        self.assertEqual(self.client.put("/api/appearance/preferences", json={}).status_code, 401)
        self.assertEqual(self.client.delete("/api/appearance/preferences").status_code, 401)

    def test_the_catalog_returns_fourteen_themes_with_measured_contrast(self) -> None:
        body = self.client.get("/api/appearance/styles", headers=auth(self.token)).json()
        self.assertEqual(len(body["styles"]), 14)
        for style in body["styles"]:
            self.assertTrue(style["contrast"]["passes"], style["style"])
            self.assertIn("surface_treatment", style)

    def test_a_new_user_gets_the_defaults_and_no_stored_row(self) -> None:
        body = self.client.get("/api/appearance/preferences", headers=auth(self.token)).json()
        self.assertEqual(body["source"], "default")
        self.assertEqual(body["choice"]["style"], "minimal")
        self.assertIn("No theme changes", body["note"])

    def test_a_saved_choice_is_returned_and_persisted(self) -> None:
        payload = {
            "style": "spatial",
            "mode": "light",
            "density": "compact",
            "contrast": "high",
            "motion_enabled": True,
            "motion_intensity": "subtle",
            "reduced_motion": False,
            "colors": {"accent": "#8a5200"},
        }
        saved = self.client.put("/api/appearance/preferences", json=payload, headers=auth(self.token))
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["source"], "stored")
        self.assertEqual(saved.json()["choice"]["style"], "spatial")

        reread = self.client.get("/api/appearance/preferences", headers=auth(self.token)).json()
        self.assertEqual(reread["choice"]["density"], "compact")
        self.assertEqual(reread["choice"]["colors"], {"accent": "#8a5200"})
        self.assertEqual(reread["theme"]["style"], "spatial")

        with SessionLocal() as db:
            user = db.query(User).filter(User.email == "look@example.com").one()
            stored = preferences.load(db, user)
        self.assertIsNotNone(stored)
        self.assertIs(stored.density, preferences.Density.COMPACT)

    def test_an_unreadable_theme_is_rejected_not_stored(self) -> None:
        payload = {"style": "minimal", "mode": "dark", "colors": {"text_primary": "#111418"}}
        response = self.client.put("/api/appearance/preferences", json=payload, headers=auth(self.token))
        self.assertEqual(response.status_code, 422, response.text)
        self.assertTrue(any("needs 4.5:1" in problem for problem in response.json()["detail"]))
        reread = self.client.get("/api/appearance/preferences", headers=auth(self.token)).json()
        self.assertEqual(reread["source"], "default")

    def test_an_unknown_token_is_rejected(self) -> None:
        payload = {"colors": {"brandish": "#ffffff"}}
        response = self.client.put("/api/appearance/preferences", json=payload, headers=auth(self.token))
        self.assertEqual(response.status_code, 422)

    def test_contradictory_motion_settings_are_rejected(self) -> None:
        payload = {"motion_enabled": True, "motion_intensity": "off"}
        response = self.client.put("/api/appearance/preferences", json=payload, headers=auth(self.token))
        self.assertEqual(response.status_code, 422)

    def test_reset_restores_the_defaults(self) -> None:
        self.client.put(
            "/api/appearance/preferences",
            json={"style": "glassmorphism", "mode": "light"},
            headers=auth(self.token),
        )
        reset = self.client.delete("/api/appearance/preferences", headers=auth(self.token))
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertEqual(reset.json()["source"], "default")
        self.assertEqual(reset.json()["choice"]["style"], "minimal")

    def test_one_users_choice_does_not_leak_into_anothers(self) -> None:
        other = self.client.post(
            "/api/auth/register", json={"email": "other@example.com", "password": "password1234"}
        ).json()
        self.client.put(
            "/api/appearance/preferences",
            json={"style": "claymorphism"},
            headers=auth(self.token),
        )
        theirs = self.client.get(
            "/api/appearance/preferences", headers=auth(str(other["access_token"]))
        ).json()
        self.assertEqual(theirs["source"], "default")
        self.assertEqual(theirs["choice"]["style"], "minimal")


if __name__ == "__main__":
    unittest.main()
