"""The probe reports absence and failure instead of crashing or guessing."""

from __future__ import annotations

import support  # noqa: F401  (must be imported before app modules)

import pytest

from app.environment import probe


def test_an_unknown_tool_name_is_a_programming_error() -> None:
    with pytest.raises(KeyError):
        probe.probe_tool("not_a_real_tool")


def test_a_missing_executable_is_absent_not_present(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(probe.PROBES, "ghost", ("mwasa-no-such-binary", ("--version",)))
    result = probe.probe_tool("ghost")
    assert result.status == "absent"
    assert result.executable is None
    assert "not on PATH" in result.detail


def test_a_failing_executable_is_broken_not_present(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(probe.PROBES, "false_tool", ("false", ()))
    result = probe.probe_tool("false_tool")
    assert result.status == "broken"
    assert "exit 1" in result.detail


def test_empty_output_does_not_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(probe.PROBES, "silent", ("true", ()))
    result = probe.probe_tool("silent")
    assert result.status == "present"
    assert result.version == "unknown"


def test_the_summary_counts_only_what_was_probed() -> None:
    counts = probe.summary({"tools": [{"status": "present"}, {"status": "absent"}]})
    assert counts == {"present": 1, "absent": 1}


def test_the_inventory_serialises_to_json() -> None:
    import json

    payload = json.loads(probe.dumps(probe.probe_all(timeout=5)))
    assert "tools" in payload
    assert "docker_daemon" in payload
    assert payload["platform"]
