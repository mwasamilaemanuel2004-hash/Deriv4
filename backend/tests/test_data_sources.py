"""The registry must refuse a use the licence does not grant.

These tests are the enforcement proof: a restricted source cannot be used for a
decision even if someone asks nicely, and the refusal names the licence.
"""

import unittest

from app.data.sources import (
    REGISTRY,
    SourceNotPermitted,
    SourceStatus,
    Usage,
    registry_rows,
    require_usable,
    source,
    usable_sources,
    verify_live,
)
from app.enums import MarketDivision


class RegistryShapeTests(unittest.TestCase):
    def test_every_entry_declares_what_a_reader_needs(self) -> None:
        for entry in REGISTRY.values():
            with self.subTest(source=entry.id):
                self.assertTrue(entry.url.startswith("https://"))
                self.assertTrue(entry.licence)
                self.assertTrue(entry.licence_url)
                self.assertEqual(entry.verified_at, "2026-12-17")
                self.assertIsInstance(entry.status, SourceStatus)
                self.assertTrue(entry.notes)

    def test_a_restricted_source_says_why(self) -> None:
        for entry in REGISTRY.values():
            if entry.status is SourceStatus.LICENSE_RESTRICTED:
                with self.subTest(source=entry.id):
                    self.assertNotIn(Usage.DECISION, entry.usage)
                    self.assertIn(Usage.RESEARCH, entry.usage)

    def test_rows_serialise_for_the_api(self) -> None:
        rows = registry_rows()
        self.assertEqual(len(rows), len(REGISTRY))
        self.assertTrue(all(isinstance(row["usage"], list) for row in rows))


class LicenceEnforcementTests(unittest.TestCase):
    def test_a_research_only_source_cannot_back_a_decision(self) -> None:
        for source_id in ("hf_garyliuwen_syncster", "hf_ddzi43_tradelab", "gh_sepaulresearch"):
            with self.subTest(source=source_id):
                with self.assertRaises(SourceNotPermitted) as raised:
                    require_usable(source_id, Usage.DECISION)
                self.assertIn("does not permit decision use", str(raised.exception))

    def test_a_research_only_source_can_be_studied(self) -> None:
        entry = require_usable("hf_ddzi43_tradelab", Usage.RESEARCH)
        self.assertIs(entry.status, SourceStatus.LICENSE_RESTRICTED)

    def test_a_permissive_source_allows_every_purpose(self) -> None:
        for source_id in ("hf_yllvar_fx", "hf_twelvedata_fwm", "hf_crypto_3ltrashpanda"):
            with self.subTest(source=source_id):
                entry = require_usable(source_id, Usage.DECISION)
                self.assertTrue(entry.allows(Usage.REDISTRIBUTION))

    def test_unavailable_history_is_refused_with_its_own_reason(self) -> None:
        with self.assertRaises(SourceNotPermitted) as raised:
            require_usable("deriv_synthetic_history", Usage.RESEARCH)
        self.assertIn("no verified history", str(raised.exception))

    def test_an_unknown_source_is_refused(self) -> None:
        with self.assertRaises(SourceNotPermitted):
            source("nope")

    def test_a_division_lists_only_sources_that_may_decide(self) -> None:
        forex = {entry.id for entry in usable_sources(MarketDivision.FOREX, Usage.DECISION)}
        self.assertEqual(forex, {"hf_yllvar_fx"})
        stocks = {entry.id for entry in usable_sources(MarketDivision.STOCKS, Usage.DECISION)}
        self.assertNotIn("hf_garyliuwen_syncster", stocks)
        self.assertIn("hf_twelvedata_fwm", stocks)

    def test_the_synthetic_division_has_no_source_yet(self) -> None:
        self.assertEqual(usable_sources(MarketDivision.DERIV, Usage.RESEARCH), [])


class LiveVerificationTests(unittest.TestCase):
    def test_a_matching_provider_report_is_a_match(self) -> None:
        recorded = REGISTRY["hf_yllvar_fx"].evidence

        def fetch(url: str) -> dict[str, object]:
            self.assertIn("huggingface.co/api/datasets/Yllvar/fx-historical-data", url)
            return {
                "siblings": [{"rfilename": f"file{i}"} for i in range(recorded["files"])],
                "lastModified": recorded["last_modified"],
                "gated": False,
            }

        result = verify_live("hf_yllvar_fx", fetch)
        self.assertTrue(result["checked"])
        self.assertTrue(result["matches"])
        self.assertEqual(result["changes"], {})

    def test_a_changed_file_count_is_reported(self) -> None:
        recorded = REGISTRY["hf_yllvar_fx"].evidence

        def fetch(url: str) -> dict[str, object]:
            return {
                "siblings": [{"rfilename": "only-one"}],
                "lastModified": recorded["last_modified"],
                "gated": False,
            }

        result = verify_live("hf_yllvar_fx", fetch)
        self.assertFalse(result["matches"])
        self.assertIn("files", result["changes"])
        self.assertEqual(result["changes"]["files"]["observed"], 1)

    def test_a_github_source_compares_the_push_date(self) -> None:
        recorded = REGISTRY["gh_sepaulresearch"].evidence

        def fetch(url: str) -> dict[str, object]:
            self.assertIn("api.github.com/repos/sepaulresearch/market-datasets", url)
            return {"pushed_at": recorded["pushed"], "size": recorded["files"]}

        result = verify_live("gh_sepaulresearch", fetch)
        self.assertTrue(result["matches"])

    def test_a_non_https_provider_url_is_never_opened(self) -> None:
        from app.data.sources import _http_json

        for url in ("file:///etc/passwd", "http://example.com/x", "ftp://example.com/x"):
            with self.subTest(url=url), self.assertRaises(SourceNotPermitted):
                _http_json(url)

    def test_a_source_without_a_live_check_says_so(self) -> None:
        result = verify_live("deriv_synthetic_history", lambda url: {})
        self.assertFalse(result["checked"])
        self.assertIn("no live check", result["reason"])


if __name__ == "__main__":
    unittest.main()
