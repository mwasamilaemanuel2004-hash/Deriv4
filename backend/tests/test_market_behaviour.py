import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.markets import behaviour
from app.research.series import PriceSeries


def series(prices: list[float], *, timestamps: tuple[float, ...] = ()) -> PriceSeries:
    return PriceSeries(
        symbol="R_100",
        division="deriv",
        source="test.fixture",
        prices=tuple(prices),
        timestamps=timestamps,
    )


def trending(count: int = 300) -> list[float]:
    return [1000.0 * (1.001**index) for index in range(count)]


def alternating(count: int = 300) -> list[float]:
    prices = [1000.0]
    for index in range(1, count):
        prices.append(prices[-1] * (1.01 if index % 2 else 0.99))
    return prices


class BehaviourProfileTests(unittest.TestCase):
    def test_trending_series_is_identified_as_a_trend(self) -> None:
        profile = behaviour.build_profile(series(trending()))
        self.assertEqual(profile.regime, "trend_up")
        self.assertGreater(profile.trend_strength, 0.9)
        self.assertGreater(
            profile.strategy_compatibility["trend"],
            profile.strategy_compatibility["mean_reversion"],
        )

    def test_alternating_series_favours_mean_reversion(self) -> None:
        profile = behaviour.build_profile(series(alternating()))
        self.assertEqual(profile.regime, "range")
        self.assertLess(profile.features["autocorrelation_lag1"], 0.0)
        self.assertGreater(
            profile.strategy_compatibility["mean_reversion"],
            profile.strategy_compatibility["momentum"],
        )

    def test_motif_frequencies_sum_to_one(self) -> None:
        profile = behaviour.build_profile(series(alternating()))
        self.assertAlmostEqual(sum(profile.pattern_frequency.values()), 1.0, places=9)

    def test_confidence_follows_sample_size(self) -> None:
        self.assertEqual(behaviour.build_profile(series(trending(100))).confidence, "low")
        self.assertEqual(behaviour.build_profile(series(trending(300))).confidence, "medium")
        self.assertEqual(behaviour.build_profile(series(trending(1200))).confidence, "high")

    def test_session_behaviour_requires_timestamps(self) -> None:
        plain = behaviour.build_profile(series(trending(100)))
        self.assertEqual(plain.session_behaviour, {})
        stamped = behaviour.build_profile(
            series(trending(100), timestamps=tuple(float(index * 3600) for index in range(100)))
        )
        self.assertTrue(stamped.session_behaviour)
        self.assertEqual(len(stamped.session_behaviour), 24)

    def test_volatility_is_per_bar_and_labelled(self) -> None:
        profile = behaviour.build_profile(series(alternating()))
        self.assertGreater(profile.volatility, 0.0)
        self.assertIn("not annualised", str(profile.as_dict()["note"]))


class BehaviourPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_profiles_are_versioned_and_superseded(self) -> None:
        with SessionLocal() as db:
            first = behaviour.persist_profile(db, behaviour.build_profile(series(trending(200))))
            second = behaviour.persist_profile(db, behaviour.build_profile(series(trending(400))))
            db.refresh(first)
            self.assertEqual(first.version, 1)
            self.assertEqual(second.version, 2)
            self.assertIsNotNone(first.valid_to)
            self.assertIsNone(second.valid_to)
            latest = behaviour.latest_profile(db, "deriv", "R_100")
            self.assertIsNotNone(latest)
            self.assertEqual(latest.id, second.id)

    def test_profile_row_keeps_measured_detail(self) -> None:
        with SessionLocal() as db:
            row = behaviour.persist_profile(db, behaviour.build_profile(series(trending(300))))
            features = dict(row.features)
            self.assertEqual(features["source"], "test.fixture")
            self.assertIn("strategy_compatibility", features)
            self.assertEqual(row.sample_size, 300)


if __name__ == "__main__":
    unittest.main()
