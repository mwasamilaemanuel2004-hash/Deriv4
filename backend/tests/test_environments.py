"""Demo and live are separate worlds: separate credentials, separate endpoints, separate gates."""

from __future__ import annotations

import support  # noqa: F401  (must be imported before app modules)

import pytest

from app.accounts.environments import (
    LADDER,
    Environment,
    EnvironmentMismatch,
    LiveActivation,
    activation_state,
    looks_like_demo,
    may_submit,
    resolve_credentials,
)

DEMO_URL = "https://api-demo.bybit.com"
LIVE_URL = "https://api.bybit.com"


class TestEndpointSeparation:
    def test_a_demo_host_is_recognised(self) -> None:
        assert looks_like_demo(DEMO_URL)
        assert looks_like_demo("https://testnet.binance.vision")
        assert not looks_like_demo(LIVE_URL)

    def test_demo_credentials_stay_on_the_demo_host(self) -> None:
        pair = resolve_credentials(
            Environment.DEMO, demo_url=DEMO_URL, demo_key="demo-key", live_url=LIVE_URL, live_key="live-key"
        )
        assert pair.base_url == DEMO_URL
        assert pair.api_key == "demo-key"

    def test_live_credentials_stay_on_the_live_host(self) -> None:
        pair = resolve_credentials(
            Environment.LIVE, demo_url=DEMO_URL, demo_key="demo-key", live_url=LIVE_URL, live_key="live-key"
        )
        assert pair.base_url == LIVE_URL
        assert pair.api_key == "live-key"

    def test_a_live_endpoint_that_looks_like_demo_is_refused(self) -> None:
        with pytest.raises(EnvironmentMismatch):
            resolve_credentials(
                Environment.LIVE, demo_url=DEMO_URL, demo_key="d", live_url=DEMO_URL, live_key="l"
            )

    def test_demo_and_live_sharing_one_endpoint_is_refused(self) -> None:
        with pytest.raises(EnvironmentMismatch):
            resolve_credentials(
                Environment.DEMO, demo_url=LIVE_URL, demo_key="d", live_url=LIVE_URL, live_key="l"
            )

    def test_the_same_key_for_both_environments_is_refused(self) -> None:
        with pytest.raises(EnvironmentMismatch):
            resolve_credentials(
                Environment.LIVE, demo_url=DEMO_URL, demo_key="same", live_url=LIVE_URL, live_key="same"
            )

    def test_an_unconfigured_environment_is_refused(self) -> None:
        with pytest.raises(EnvironmentMismatch):
            resolve_credentials(Environment.DEMO, demo_url="", demo_key="", live_url=LIVE_URL, live_key="l")

    def test_an_unavailable_provider_is_refused(self) -> None:
        with pytest.raises(EnvironmentMismatch):
            resolve_credentials(
                Environment.UNAVAILABLE, demo_url=DEMO_URL, demo_key="d", live_url=LIVE_URL, live_key="l"
            )


class TestActivationLadder:
    def test_no_credentials_means_disabled(self) -> None:
        state, reason = activation_state(
            configured=False, authenticated=False, read_verified=False, ready=False, owner_enabled=False
        )
        assert state is LiveActivation.LIVE_DISABLED
        assert reason

    def test_the_ladder_cannot_be_skipped(self) -> None:
        state, _ = activation_state(
            configured=True, authenticated=False, read_verified=True, ready=True, owner_enabled=True
        )
        assert state is LiveActivation.LIVE_CONFIGURED, "reads cannot precede authentication"

    def test_an_owner_gate_alone_does_not_enable_live(self) -> None:
        state, _ = activation_state(
            configured=True, authenticated=True, read_verified=False, ready=False, owner_enabled=True
        )
        assert state is LiveActivation.LIVE_AUTHENTICATED

    def test_ready_with_the_gate_closed_stops_at_ready(self) -> None:
        state, reason = activation_state(
            configured=True, authenticated=True, read_verified=True, ready=True, owner_enabled=False
        )
        assert state is LiveActivation.LIVE_READY
        assert "owner" in reason

    def test_only_a_full_ladder_with_the_gate_open_enables_live(self) -> None:
        state, _ = activation_state(
            configured=True, authenticated=True, read_verified=True, ready=True, owner_enabled=True
        )
        assert state is LiveActivation.LIVE_ENABLED

    def test_a_blocker_outranks_every_other_flag(self) -> None:
        state, reason = activation_state(
            configured=True,
            authenticated=True,
            read_verified=True,
            ready=True,
            owner_enabled=True,
            blocked_reason="account restricted by provider",
        )
        assert state is LiveActivation.LIVE_BLOCKED
        assert "restricted" in reason

    def test_degradation_is_reported_after_verification(self) -> None:
        state, _ = activation_state(
            configured=True,
            authenticated=True,
            read_verified=True,
            ready=True,
            owner_enabled=False,
            degraded=True,
        )
        assert state is LiveActivation.LIVE_DEGRADED

    def test_the_ladder_is_ordered_and_complete(self) -> None:
        assert LADDER[0] is LiveActivation.LIVE_DISABLED
        assert LADDER[-1] is LiveActivation.LIVE_READY


class TestSubmissionGate:
    def test_demo_may_submit_without_an_owner_gate(self) -> None:
        assert may_submit(LiveActivation.LIVE_DISABLED, Environment.DEMO)

    def test_live_may_not_submit_unless_enabled(self) -> None:
        for state in (
            LiveActivation.LIVE_READY,
            LiveActivation.LIVE_READ_VERIFIED,
            LiveActivation.LIVE_CONFIGURED,
        ):
            assert not may_submit(state, Environment.LIVE), state

    def test_live_may_submit_only_when_enabled(self) -> None:
        assert may_submit(LiveActivation.LIVE_ENABLED, Environment.LIVE)

    def test_an_unavailable_provider_may_never_submit(self) -> None:
        assert not may_submit(LiveActivation.LIVE_ENABLED, Environment.UNAVAILABLE)
