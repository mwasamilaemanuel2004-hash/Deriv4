"""51Ultron MCP automation endpoint.

Phase 1 defines the contract only. This adapter never opens a connection, never
sends a token, and never schedules work. Health reports ``unavailable`` when the
integration is disabled and ``unverified`` when an operator has configured it,
because nothing has been probed or agreed with the remote service yet.
"""

from datetime import UTC, datetime

from app.config import settings
from app.enums import CapabilityState, ConnectionState
from app.health import AdapterHealth
from app.integrations.contracts import AdapterDescriptor, IntegrationAdapter, ProbeNotSupported

ALLOWED_JOB_KINDS = (
    "system_health_check",
    "data_quality_monitor",
    "research_schedule",
    "backtest_schedule",
    "model_monitor",
    "failure_analysis",
    "daily_report",
    "security_monitor",
    "github_quality_check",
    "recovery_supervision",
)


class UltronMcpAdapter(IntegrationAdapter):
    provider = "ultron_mcp"

    def descriptor(self) -> AdapterDescriptor:
        return AdapterDescriptor(
            provider=self.provider,
            display_name="51Ultron MCP",
            kind="automation",
            divisions=(),
            docs_url="https://automations.51ultron.com/mcp",
            credential_requirements=("ULTRON_MCP_TOKEN", "ULTRON_ENABLED=true"),
            capabilities={
                "job_scheduling": CapabilityState.UNVERIFIED,
                "job_execution": CapabilityState.UNAVAILABLE,
                "result_ingestion": CapabilityState.UNAVAILABLE,
            },
            probe_supported=False,
            notes=(
                "Contract only in Phase 1. Allowed job kinds: "
                + ", ".join(ALLOWED_JOB_KINDS)
                + ". No autonomous action is enabled."
            ),
        )

    async def health(self) -> AdapterHealth:
        configured = settings.ultron_enabled and bool(settings.ultron_token)
        return AdapterHealth(
            provider=self.provider,
            state=ConnectionState.UNVERIFIED if configured else ConnectionState.UNAVAILABLE,
            authenticated=None,
            permissions=(),
            data_freshness_seconds=None,
            last_error=None,
            rate_limit="unknown until a connection agreement exists",
            retry_policy="not applicable",
            checked_at=datetime.now(UTC),
            detail={
                "endpoint": settings.ultron_mcp_url,
                "configured": configured,
                "probe_allowed": False,
                "allowed_job_kinds": list(ALLOWED_JOB_KINDS),
                "reason": (
                    "Configured but never verified; probing is disabled in Phase 1."
                    if configured
                    else "Integration disabled; no credentials configured."
                ),
            },
        )

    async def probe(self) -> AdapterHealth:
        raise ProbeNotSupported("51Ultron probing is disabled in Phase 1.")
