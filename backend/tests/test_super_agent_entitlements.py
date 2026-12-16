"""Entitlement tests: token levels, limits, ownership and the financial boundary."""

import unittest
from datetime import UTC, datetime, timedelta

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.models import Bot, SuperAgentEntitlement, User
from app.security import hash_password
from app.super_agent.catalog import AgentMode
from app.super_agent.entitlements import (
    SuperAgentDenied,
    access_for,
    enforce_objective_budget,
    enforce_review_budget,
    objectives_used_today,
    permitted_modes,
    require_access,
    require_bot,
    require_mode,
)
from app.super_agent.objectives import create_objective

NOW = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)


class EntitlementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()

    def setUp(self) -> None:
        self.db = SessionLocal()
        self.user = self.make_user("owner@example.com")
        self.other = self.make_user("other@example.com")
        self.db.commit()

    def tearDown(self) -> None:
        self.db.close()
        support.fresh_database()

    def make_user(self, email: str) -> User:
        user = User(email=email, password_hash=hash_password("password1234"))
        self.db.add(user)
        self.db.flush()
        return user

    def grant(self, **kwargs: object) -> SuperAgentEntitlement:
        row = SuperAgentEntitlement(
            user_id=int(kwargs.get("user_id", self.user.id)),
            token_level=int(kwargs.get("token_level", 1)),
            opt_in_modes=list(kwargs.get("opt_in_modes", [])),
            bot_ids=list(kwargs.get("bot_ids", [])),
            max_objectives_per_day=int(kwargs.get("max_objectives_per_day", 5)),
            max_bot_reviews_per_hour=int(kwargs.get("max_bot_reviews_per_hour", 20)),
            created_at=NOW,
            expires_at=kwargs.get("expires_at"),  # type: ignore[arg-type]
            revoked_at=kwargs.get("revoked_at"),  # type: ignore[arg-type]
        )
        self.db.add(row)
        self.db.commit()
        return row

    # -- levels ---------------------------------------------------------

    def test_level_one_gets_only_the_standard_mode(self):
        row = self.grant(token_level=1)
        self.assertEqual(permitted_modes(row), frozenset({AgentMode.STANDARD}))

    def test_level_two_adds_the_market_agent(self):
        row = self.grant(token_level=2)
        self.assertEqual(permitted_modes(row), frozenset({AgentMode.STANDARD, AgentMode.MARKET_X100}))

    def test_level_three_adds_super_agent_but_not_the_trader_by_default(self):
        row = self.grant(token_level=3)
        modes = permitted_modes(row)
        self.assertIn(AgentMode.SUPER_AGENT, modes)
        self.assertNotIn(AgentMode.SUPER_AGENT_TRADER, modes)

    def test_the_trader_mode_needs_an_explicit_opt_in(self):
        row = self.grant(token_level=3, opt_in_modes=["super_agent_trader"])
        self.assertIn(AgentMode.SUPER_AGENT_TRADER, permitted_modes(row))

    def test_an_unknown_opt_in_is_ignored_rather_than_trusted(self):
        row = self.grant(token_level=3, opt_in_modes=["root", "trade.live"])
        modes = permitted_modes(row)
        self.assertNotIn("trade.live", {mode.value for mode in modes})
        self.assertNotIn(AgentMode.SUPER_AGENT_TRADER, modes)

    def test_opt_in_below_level_three_is_ignored(self):
        row = self.grant(token_level=2, opt_in_modes=["super_agent_trader"])
        self.assertNotIn(AgentMode.SUPER_AGENT_TRADER, permitted_modes(row))

    # -- lifecycle ------------------------------------------------------

    def test_no_entitlement_is_a_stable_denial(self):
        with self.assertRaises(SuperAgentDenied) as caught:
            require_access(self.db, self.other.id, now=NOW)
        self.assertEqual(caught.exception.code, "no_entitlement")

    def test_expired_entitlement_is_denied_with_its_own_code(self):
        self.grant(token_level=3, expires_at=NOW - timedelta(minutes=1))
        with self.assertRaises(SuperAgentDenied) as caught:
            require_access(self.db, self.user.id, now=NOW)
        self.assertEqual(caught.exception.code, "entitlement_expired")
        self.assertIsNone(access_for(self.db, self.user.id, now=NOW))

    def test_revoked_entitlement_is_denied(self):
        self.grant(token_level=3, revoked_at=NOW)
        with self.assertRaises(SuperAgentDenied) as caught:
            require_access(self.db, self.user.id, now=NOW)
        self.assertEqual(caught.exception.code, "entitlement_revoked")

    def test_a_mode_outside_the_level_is_refused(self):
        self.grant(token_level=1)
        access = require_access(self.db, self.user.id, now=NOW)
        with self.assertRaises(SuperAgentDenied) as caught:
            require_mode(access, AgentMode.SUPER_AGENT)
        self.assertEqual(caught.exception.code, "mode_not_permitted")

    # -- bots -----------------------------------------------------------

    def make_bot(self, owner: User, name: str) -> Bot:
        bot = Bot(user_id=owner.id, name=name, division="crypto", status="paused", config={})
        self.db.add(bot)
        self.db.commit()
        return bot

    def test_a_user_cannot_review_another_users_bot(self):
        self.grant(token_level=3)
        foreign = self.make_bot(self.other, "foreign-bot")
        access = require_access(self.db, self.user.id, now=NOW)
        with self.assertRaises(SuperAgentDenied) as caught:
            require_bot(access, self.db, foreign.id)
        self.assertEqual(caught.exception.code, "bot_not_found")

    def test_delegation_narrows_ownership(self):
        bot = self.make_bot(self.user, "mine")
        self.make_bot(self.user, "not-delegated")
        self.grant(token_level=3, bot_ids=[bot.id])
        access = require_access(self.db, self.user.id, now=NOW)
        self.assertEqual(require_bot(access, self.db, bot.id).id, bot.id)
        with self.assertRaises(SuperAgentDenied) as caught:
            require_bot(access, self.db, bot.id + 1)
        self.assertEqual(caught.exception.code, "bot_not_delegated")

    def test_an_empty_delegation_covers_every_bot_the_user_owns(self):
        bot = self.make_bot(self.user, "mine")
        self.grant(token_level=3, bot_ids=[])
        access = require_access(self.db, self.user.id, now=NOW)
        self.assertEqual(require_bot(access, self.db, bot.id).id, bot.id)

    # -- limits ---------------------------------------------------------

    def test_objective_budget_is_enforced_from_the_recorded_rows(self):
        self.grant(token_level=3, max_objectives_per_day=1)
        access = require_access(self.db, self.user.id, now=NOW)
        create_objective(
            self.db,
            user_id=self.user.id,
            mode="super_agent",
            goal="research the funding regime",
            now=NOW,
        )
        self.db.commit()
        self.assertEqual(objectives_used_today(self.db, self.user.id, now=NOW), 1)
        with self.assertRaises(SuperAgentDenied) as caught:
            enforce_objective_budget(self.db, access, now=NOW)
        self.assertEqual(caught.exception.code, "objective_limit_reached")

    def test_review_budget_counts_recorded_reviews(self):
        from app.security.audit import record_audit

        self.grant(token_level=2, max_bot_reviews_per_hour=1)
        access = require_access(self.db, self.user.id, now=NOW)
        enforce_review_budget(self.db, access, now=datetime.now(UTC))
        record_audit(
            action="super_agent.bot_review",
            actor_user_id=self.user.id,
            resource_type="bot",
            resource_id=1,
        )
        with self.assertRaises(SuperAgentDenied) as caught:
            enforce_review_budget(self.db, access, now=datetime.now(UTC))
        self.assertEqual(caught.exception.code, "review_limit_reached")

    # -- the financial boundary ----------------------------------------

    def test_an_entitlement_cannot_carry_a_financial_permission(self):
        row = self.grant(token_level=3, opt_in_modes=["super_agent_trader"])
        self.assertIn(AgentMode.SUPER_AGENT_TRADER, permitted_modes(row))
        # The row has no column that could hold a trade permission: the boundary
        # is structural, not a validation rule that could be relaxed later.
        columns = set(SuperAgentEntitlement.__table__.columns.keys())
        self.assertFalse({"trade_write", "trade_live", "permissions", "scopes"} & columns)
        self.assertEqual(
            {mode.value for mode in permitted_modes(row)}
            - {"standard", "market_x100", "super_agent", "super_agent_trader"},
            set(),
        )
