"""RNG evidence tests.

The point of these tests is not that the tests return a particular number. It is that
the detector can detect: when a genuine edge is injected into a series, the verdict
says so. Only then does "no edge detected" on a random series carry information,
rather than being a module that always answers no.
"""

import random
import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.markets import rng


def random_walk(seed: int, n: int = 4000) -> list[float]:
    generator = random.Random(seed)
    return [generator.gauss(0.0, 1.0) for _ in range(n)]


def alternating(n: int = 4000) -> list[float]:
    return [1.0 if index % 2 == 0 else -1.0 for index in range(n)]


def trending(seed: int, n: int = 4000) -> list[float]:
    """Strong positive serial dependence: each return is mostly the previous one."""
    generator = random.Random(seed)
    out = [generator.gauss(0.0, 1.0)]
    for _ in range(n - 1):
        out.append(0.9 * out[-1] + generator.gauss(0.0, 0.4))
    return out


class DetectorCanDetectTests(unittest.TestCase):
    def test_a_reverting_series_is_reported_as_an_edge(self) -> None:
        assessment = rng.assess_edge(alternating())
        self.assertIs(assessment.verdict, rng.EdgeVerdict.EDGE_DETECTED)
        self.assertTrue(assessment.exploitable)

    def test_a_trending_series_is_reported_as_an_edge(self) -> None:
        assessment = rng.assess_edge(trending(11))
        self.assertIs(assessment.verdict, rng.EdgeVerdict.EDGE_DETECTED)

    def test_biased_digits_are_reported_as_an_edge(self) -> None:
        generator = random.Random(3)
        digits = [0] * 1500 + [generator.randint(1, 9) for _ in range(2500)]
        generator.shuffle(digits)
        assessment = rng.assess_edge(random_walk(3), digits=digits)
        self.assertIs(assessment.verdict, rng.EdgeVerdict.EDGE_DETECTED)
        names = {test.name for test in assessment.tests}
        self.assertIn("digit_uniformity", names)


class RandomWalkTests(unittest.TestCase):
    def test_a_random_walk_reports_no_edge(self) -> None:
        assessment = rng.assess_edge(random_walk(2026))
        self.assertIs(assessment.verdict, rng.EdgeVerdict.NO_EDGE_DETECTED)
        self.assertFalse(assessment.exploitable)

    def test_every_test_survives_a_random_walk(self) -> None:
        for seed in (1, 2, 3):
            assessment = rng.assess_edge(random_walk(seed))
            self.assertIs(assessment.verdict, rng.EdgeVerdict.NO_EDGE_DETECTED, f"seed {seed}")

    def test_uniform_digits_are_not_flagged(self) -> None:
        generator = random.Random(9)
        digits = [generator.randint(0, 9) for _ in range(4000)]
        result = rng.digit_uniformity(digits)
        self.assertGreater(result.p_value, 0.001)

    def test_the_assessment_is_deterministic(self) -> None:
        series = random_walk(77)
        first = rng.assess_edge(series).as_dict()
        second = rng.assess_edge(series).as_dict()
        self.assertEqual(first, second)


class SampleSizeTests(unittest.TestCase):
    def test_a_small_sample_is_insufficient_not_a_yes(self) -> None:
        assessment = rng.assess_edge(random_walk(5, n=120))
        self.assertIs(assessment.verdict, rng.EdgeVerdict.INSUFFICIENT_EVIDENCE)
        self.assertFalse(assessment.exploitable)
        self.assertIn("below the", assessment.reasons[0])

    def test_the_threshold_is_checked(self) -> None:
        with self.assertRaises(ValueError):
            rng.assess_edge([0.0] * 10, min_observations=0)
        with self.assertRaises(ValueError):
            rng.assess_edge([0.0] * 10, alpha=1.5)

    def test_a_flat_series_does_not_crash(self) -> None:
        assessment = rng.assess_edge([0.0] * 600)
        self.assertIsNotNone(assessment.verdict)


class SyntheticPolicyTests(unittest.TestCase):
    def test_deriv_synthetics_are_not_edge_eligible(self) -> None:
        policy = rng.deriv_synthetic_policy()
        self.assertFalse(policy.edge_eligible)
        self.assertTrue(any("martingale" in use for use in policy.forbidden_uses))
        self.assertTrue(any("refusal" in use for use in policy.permitted_uses))

    def test_the_policy_serialises(self) -> None:
        payload = rng.deriv_synthetic_policy().as_dict()
        self.assertIs(payload["edge_eligible"], False)
        self.assertIsInstance(payload["forbidden_uses"], list)


class RunCountTests(unittest.TestCase):
    def test_alternation_produces_the_maximum_runs(self) -> None:
        signs = alternating(100)
        result = rng.runs_test(signs)
        self.assertLess(result.p_value, 0.001)
        self.assertIn("100 runs", result.detail)

    def test_a_short_series_is_not_tested(self) -> None:
        self.assertEqual(rng.runs_test([1.0, -1.0] * 5).p_value, 1.0)


if __name__ == "__main__":
    unittest.main()
