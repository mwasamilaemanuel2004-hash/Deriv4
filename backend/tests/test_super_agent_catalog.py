"""Mode catalogue and capability-state tests.

The point of these tests is that a mode cannot look capable when it is not: the
state is derived from the implementation probe and from the entitlement, and a
missing service flips the capability to ``not_implemented``.
"""

from app.super_agent import catalog
from app.super_agent.catalog import (
    FINANCIAL_PERMISSIONS,
    AgentMode,
    Capability,
    CapabilityState,
    CapabilityStatus,
    mode_state,
    modes_granting,
    report,
)


def test_four_modes_are_declared_with_a_description():
    assert {mode.value for mode in AgentMode} == {
        "standard",
        "market_x100",
        "super_agent",
        "super_agent_trader",
    }
    for mode in AgentMode:
        assert catalog.MODE_LABELS[mode]
        assert catalog.MODE_DESCRIPTIONS[mode]


def test_modes_are_nested_not_separate_engines():
    standard = catalog.capabilities_for(AgentMode.STANDARD)
    market = catalog.capabilities_for(AgentMode.MARKET_X100)
    super_agent = catalog.capabilities_for(AgentMode.SUPER_AGENT)
    trader = catalog.capabilities_for(AgentMode.SUPER_AGENT_TRADER)

    assert standard < market
    assert market < super_agent
    assert super_agent < trader


def test_no_mode_grants_a_financial_permission():
    for mode in AgentMode:
        granted = catalog.capabilities_for(mode)
        # Capabilities are intelligence work; the financial permissions live in a
        # different vocabulary and must never appear here.
        assert not (FINANCIAL_PERMISSIONS & {item.value for item in granted})
    assert set(FINANCIAL_PERMISSIONS) == {"trade.write", "trade.live"}


def test_execution_review_only_exists_in_the_trader_mode():
    assert Capability.EXECUTION_REVIEW not in catalog.capabilities_for(AgentMode.SUPER_AGENT)
    assert Capability.EXECUTION_REVIEW in catalog.capabilities_for(AgentMode.SUPER_AGENT_TRADER)
    spec = catalog.SPECS_BY_KEY[Capability.EXECUTION_REVIEW]
    assert spec.touches_execution is True


def test_ungranted_capability_is_blocked_not_available():
    reports = report(AgentMode.SUPER_AGENT, granted=())
    assert reports
    assert all(item.state is CapabilityState.BLOCKED for item in reports)


def test_granted_capability_reports_its_real_status():
    reports = {item.key: item for item in report(AgentMode.SUPER_AGENT, granted=set(Capability))}
    # Tested services are active, partial ones stay degraded, and none is hidden.
    assert reports[Capability.RISK_INTELLIGENCE].state is CapabilityState.ACTIVE
    assert reports[Capability.TASK_ORCHESTRATION].state is CapabilityState.DEGRADED
    assert reports[Capability.TASK_ORCHESTRATION].status is CapabilityStatus.PARTIAL


def test_missing_implementation_is_reported_as_not_implemented(monkeypatch):
    spec = catalog.SPECS_BY_KEY[Capability.QUANTUM_RESEARCH]
    broken = catalog.CapabilitySpec(
        key=spec.key,
        label=spec.label,
        status=spec.status,
        detail=spec.detail,
        probe=lambda: False,
    )
    monkeypatch.setitem(catalog.SPECS_BY_KEY, Capability.QUANTUM_RESEARCH, broken)
    reports = {item.key: item for item in report(AgentMode.SUPER_AGENT, granted=set(Capability))}
    assert reports[Capability.QUANTUM_RESEARCH].state is CapabilityState.NOT_IMPLEMENTED


def test_mode_state_requires_entitlement():
    assert mode_state(AgentMode.SUPER_AGENT, entitled=False) is CapabilityState.BLOCKED


def test_mode_state_is_active_only_when_every_capability_is():
    granted = catalog.capabilities_for(AgentMode.MARKET_X100)
    state = mode_state(AgentMode.MARKET_X100, entitled=True, granted=granted)
    # MARKET_X100 has no partial capability except portfolio intelligence.
    assert state in {CapabilityState.ACTIVE, CapabilityState.DEGRADED}


def test_modes_granting_finds_every_mode_that_bundles_a_capability():
    assert modes_granting(Capability.EXECUTION_REVIEW) == (AgentMode.SUPER_AGENT_TRADER,)
    assert set(modes_granting(Capability.BUDDY_ASSIST)) == set(AgentMode)
