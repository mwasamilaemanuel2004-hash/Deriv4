"""Taught claims: they enter unvalidated, and only evidence moves them forward.

The fixture series is generated in the test. It is not market data; it is a shape that
makes a trend rule profitable and a reversion rule lose, so both branches of the verdict
can be exercised deterministically.
"""

import math
import random
import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.research.backtest import CostModel
from app.research.claims import (
    COMMON_CLAIMS,
    Claim,
    ClaimError,
    ClaimState,
    activate,
    claim,
    validate_all,
    validate_claim,
)
from app.research.series import PriceSeries


def _fixture(kind: str = "trend", bars: int = 3_000, seed: int = 7) -> PriceSeries:
    rng = random.Random(seed)
    prices = [100.0]
    for index in range(1, bars):
        if kind == "trend":
            step = 0.0008 + rng.gauss(0, 0.003)
        else:
            step = 0.0015 * math.cos(2 * math.pi * index / 200) + rng.gauss(0, 0.002)
        prices.append(max(1.0, prices[-1] * (1 + step)))
    return PriceSeries(
        symbol="FIXTURE",
        division="crypto",
        source="fixture:generated-in-test",
        prices=tuple(prices),
        timestamps=tuple(1_600_000_000.0 + 3_600.0 * index for index in range(bars)),
    )


class ClaimCompilationTests(unittest.TestCase):
    def test_a_claim_compiles_into_the_engine_specification(self) -> None:
        entry = claim("taught.ma-cross-9-21")
        assert entry is not None
        spec = entry.spec()
        self.assertEqual(spec.family, "trend")
        self.assertEqual(spec.params["fast"], 9)
        self.assertEqual(spec.key, "taught.ma-cross-9-21")

    def test_a_claim_must_name_where_it_was_taught(self) -> None:
        with self.assertRaises(ClaimError):
            Claim(claim_id="x", name="rule", taught_by="  ", market="any", family="trend")

    def test_an_unknown_family_is_refused(self) -> None:
        with self.assertRaises(ClaimError):
            Claim(claim_id="x", name="rule", taught_by="a course", market="any", family="magic")

    def test_unknown_parameters_are_refused_at_compilation(self) -> None:
        bad = Claim(
            claim_id="x",
            name="rule",
            taught_by="a course",
            market="any",
            family="trend",
            params={"nonsense": 3},
        )
        with self.assertRaises(ClaimError):
            bad.spec()

    def test_the_catalogue_is_all_compilable(self) -> None:
        for entry in COMMON_CLAIMS:
            spec = entry.spec()
            self.assertEqual(spec.key, entry.claim_id)


class VerdictTests(unittest.TestCase):
    def test_a_trend_rule_survives_on_a_trending_fixture(self) -> None:
        verdict = validate_claim(claim("taught.ma-cross-9-21"), _fixture("trend"), costs=CostModel())
        self.assertEqual(verdict.state, ClaimState.VALIDATED)
        self.assertTrue(verdict.activatable)
        self.assertIsNotNone(activate(verdict))

    def test_a_reversion_rule_is_rejected_on_a_trending_fixture(self) -> None:
        verdict = validate_claim(claim("taught.mean-reversion-20"), _fixture("trend"), costs=CostModel())
        self.assertEqual(verdict.state, ClaimState.REJECTED)
        self.assertFalse(verdict.activatable)
        self.assertTrue(verdict.reasons)

    def test_a_rejected_claim_cannot_be_activated_and_says_why(self) -> None:
        verdict = validate_claim(claim("taught.mean-reversion-20"), _fixture("trend"), costs=CostModel())
        with self.assertRaises(ClaimError) as caught:
            activate(verdict)
        message = str(caught.exception)
        self.assertIn("cannot be activated", message)
        self.assertIn("REJECTED", message)

    def test_every_verdict_carries_the_out_of_sample_numbers(self) -> None:
        verdict = validate_claim(claim("taught.momentum-12"), _fixture("trend"), costs=CostModel())
        self.assertIn("net_profit", verdict.out_of_sample)
        self.assertIn("profit_factor", verdict.out_of_sample)
        self.assertGreater(verdict.sample_size, 0)

    def test_validate_all_keeps_one_verdict_per_claim(self) -> None:
        verdicts = validate_all(_fixture("trend"), costs=CostModel())
        self.assertEqual(len(verdicts), len(COMMON_CLAIMS))
        self.assertEqual([v.claim.claim_id for v in verdicts], [c.claim_id for c in COMMON_CLAIMS])
        self.assertTrue(any(v.state is ClaimState.VALIDATED for v in verdicts))
        self.assertTrue(any(v.state is ClaimState.REJECTED for v in verdicts))

    def test_a_verdict_serialises_without_the_full_report(self) -> None:
        verdict = validate_claim(claim("taught.momentum-12"), _fixture("trend"), costs=CostModel())
        payload = verdict.as_dict()
        self.assertNotIn("report", payload)
        self.assertEqual(payload["claim"]["claim_id"], "taught.momentum-12")
        self.assertIn(payload["state"], {"VALIDATED", "REJECTED"})


if __name__ == "__main__":
    unittest.main()
