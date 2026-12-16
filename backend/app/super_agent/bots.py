"""Super Agent supervision of existing bots.

The bot registry already exists. This module reads a bot's configuration and the
evidence already recorded about its strategy, then produces findings and
proposals. It does not create a second bot engine, it does not write to the bot,
and it cannot promote a strategy: ``apply_change`` in every plan belongs to a
human.

The central honesty rule: with no recorded evidence, the review says so. It never
infers performance from a bot's name, its status or its configuration.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Bot, Order, Signal, StrategyDefinition, StrategyEvaluation, StrategyVersion

#: Below this many recorded evaluations a bot's performance is not measurable.
MIN_EVALUATIONS = 1
#: Below this many signals the activity level is not measurable.
MIN_SIGNALS = 5


class FindingSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


@dataclass(frozen=True)
class Finding:
    code: str
    severity: FindingSeverity
    message: str

    def as_dict(self) -> dict[str, object]:
        return {"code": self.code, "severity": self.severity.value, "message": self.message}


@dataclass(frozen=True)
class Proposal:
    """A change Super Agent recommends. It is never applied automatically."""

    key: str
    change: str
    evidence: str
    requires_authorization: bool = True

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "change": self.change,
            "evidence": self.evidence,
            "requires_authorization": self.requires_authorization,
        }


@dataclass(frozen=True)
class BotReview:
    bot_id: int
    name: str
    division: str
    status: str
    live_enabled: bool
    evidence: dict[str, object]
    findings: tuple[Finding, ...]
    proposals: tuple[Proposal, ...]
    verdict: str

    def as_dict(self) -> dict[str, object]:
        return {
            "bot_id": self.bot_id,
            "name": self.name,
            "division": self.division,
            "status": self.status,
            "live_enabled": self.live_enabled,
            "evidence": dict(self.evidence),
            "findings": [finding.as_dict() for finding in self.findings],
            "proposals": [proposal.as_dict() for proposal in self.proposals],
            "verdict": self.verdict,
        }


def review_bot(session: Session, bot: Bot) -> BotReview:
    strategy_key: str | None = None
    fingerprint: str | None = None
    if bot.strategy_version_id is not None:
        version = session.get(StrategyVersion, bot.strategy_version_id)
        if version is not None:
            definition = session.get(StrategyDefinition, version.strategy_id)
            if definition is not None:
                strategy_key = definition.key
            fingerprint = hashlib.sha256(
                json.dumps(version.parameters, sort_keys=True, default=str).encode()
            ).hexdigest()[:32]

    evaluations: list[StrategyEvaluation] = []
    if strategy_key:
        query = (
            select(StrategyEvaluation)
            .where(
                StrategyEvaluation.division == bot.division,
                StrategyEvaluation.strategy_key == strategy_key,
            )
            .order_by(StrategyEvaluation.created_at.desc())
            .limit(5)
        )
        evaluations = list(session.scalars(query))

    signal_count = int(session.scalar(select(func.count(Signal.id)).where(Signal.bot_id == bot.id)) or 0)
    order_count = 0
    if strategy_key:
        order_count = int(
            session.scalar(
                select(func.count(Order.id)).where(
                    Order.division == bot.division, Order.strategy_key == strategy_key
                )
            )
            or 0
        )

    findings: list[Finding] = []
    proposals: list[Proposal] = []

    if strategy_key is None:
        findings.append(
            Finding(
                "no_strategy_version",
                FindingSeverity.CRITICAL,
                "The bot has no strategy version attached, so its behaviour cannot be evaluated.",
            )
        )

    if len(evaluations) < MIN_EVALUATIONS:
        findings.append(
            Finding(
                "insufficient_history",
                FindingSeverity.WARNING,
                "No strategy evaluation is recorded for this bot's division and strategy. "
                "Performance cannot be claimed until one exists.",
            )
        )
    if signal_count < MIN_SIGNALS:
        findings.append(
            Finding(
                "low_activity",
                FindingSeverity.INFO,
                f"Only {signal_count} signal(s) are recorded; activity is not yet measurable.",
            )
        )

    if bot.live_enabled:
        findings.append(
            Finding(
                "live_flag_set",
                FindingSeverity.CRITICAL,
                "This bot has live_enabled set. Super Agent has no authority over live trading and "
                "reports it unchanged.",
            )
        )

    if bot.status not in {"running", "active"} and bot.live_enabled:
        findings.append(
            Finding(
                "paused_but_live",
                FindingSeverity.CRITICAL,
                f"The bot is '{bot.status}' while live_enabled is set; that combination needs an operator.",
            )
        )

    rejected = [item for item in evaluations if item.status != "validated"]
    validated = [item for item in evaluations if item.status == "validated"]

    if rejected and not validated:
        latest = rejected[0]
        findings.append(
            Finding(
                "proof_gate_rejected",
                FindingSeverity.WARNING,
                f"The latest evaluation was rejected; failed gates: {_failed_gates(latest)}.",
            )
        )
        proposals.append(
            Proposal(
                key="review_gate_failures",
                change="Address the failed proof gates before changing parameters.",
                evidence=f"evaluation {latest.id} status={latest.status}",
            )
        )

    if validated:
        best = max(validated, key=lambda item: item.out_of_sample_return or 0.0)
        findings.append(
            Finding(
                "validated_evidence",
                FindingSeverity.INFO,
                f"{len(validated)} validated evaluation(s); best out-of-sample return "
                f"{best.out_of_sample_return}.",
            )
        )

    config = bot.config or {}
    if "risk_fraction" in config:
        try:
            risk_fraction = float(config["risk_fraction"])  # type: ignore[arg-type]
        except (TypeError, ValueError):
            findings.append(
                Finding(
                    "invalid_risk_fraction",
                    FindingSeverity.WARNING,
                    "The configured risk_fraction is not a number.",
                )
            )
        else:
            if risk_fraction > 0.02:
                findings.append(
                    Finding(
                        "risk_fraction_high",
                        FindingSeverity.WARNING,
                        f"risk_fraction {risk_fraction} is above the 2% level the risk engine treats as "
                        "aggressive for a single trade.",
                    )
                )
                proposals.append(
                    Proposal(
                        key="reduce_risk_fraction",
                        change="Reduce risk_fraction to 0.01 and re-measure before increasing it.",
                        evidence=f"configured risk_fraction={risk_fraction}",
                    )
                )
    else:
        findings.append(
            Finding(
                "no_risk_fraction",
                FindingSeverity.INFO,
                "No risk_fraction is configured, so sizing falls back to the notional cap.",
            )
        )

    verdict = "insufficient_evidence"
    if any(finding.severity is FindingSeverity.CRITICAL for finding in findings):
        verdict = "needs_operator"
    elif validated:
        verdict = "measured"
    elif evaluations:
        verdict = "rejected_evidence"

    return BotReview(
        bot_id=bot.id,
        name=bot.name,
        division=bot.division,
        status=bot.status,
        live_enabled=bot.live_enabled,
        evidence={
            "strategy_key": strategy_key,
            "fingerprint": fingerprint,
            "evaluations": len(evaluations),
            "validated": len(validated),
            "signals": signal_count,
            "orders_for_strategy": order_count,
            "config_keys": sorted(config),
        },
        findings=tuple(findings),
        proposals=tuple(proposals),
        verdict=verdict,
    )


def _failed_gates(evaluation: StrategyEvaluation) -> str:
    reasons = evaluation.reasons or {}
    failed = reasons.get("failed_gates")
    if isinstance(failed, list) and failed:
        return ", ".join(str(item) for item in failed)
    return "not recorded"


@dataclass(frozen=True)
class Comparison:
    champion_return: float | None
    challenger_return: float | None
    challenger_passed_gates: bool
    verdict: str
    reason: str

    def as_dict(self) -> dict[str, object]:
        return {
            "champion_return": self.champion_return,
            "challenger_return": self.challenger_return,
            "challenger_passed_gates": self.challenger_passed_gates,
            "verdict": self.verdict,
            "reason": self.reason,
        }


#: A challenger must beat the champion by this much out of sample, not merely match it.
CHALLENGER_MARGIN = 0.02


def compare_candidate(
    *,
    champion_return: float | None,
    challenger_return: float | None,
    challenger_passed_gates: bool,
    challenger_trades: int,
    min_trades: int = 20,
) -> Comparison:
    """Whether a challenger may replace a champion. Refusal is the default."""

    if challenger_return is None:
        return Comparison(
            champion_return,
            challenger_return,
            challenger_passed_gates,
            "not_measurable",
            "The challenger has no out-of-sample return, so it cannot be compared.",
        )
    if not challenger_passed_gates:
        return Comparison(
            champion_return,
            challenger_return,
            challenger_passed_gates,
            "rejected",
            "The challenger did not pass every proof gate.",
        )
    if challenger_trades < min_trades:
        return Comparison(
            champion_return,
            challenger_return,
            challenger_passed_gates,
            "rejected",
            f"{challenger_trades} out-of-sample trades is below the {min_trades} required to judge it.",
        )
    if champion_return is None:
        return Comparison(
            champion_return,
            challenger_return,
            challenger_passed_gates,
            "no_champion",
            "There is no champion for this scope, so there is nothing to replace.",
        )
    if challenger_return <= champion_return + CHALLENGER_MARGIN:
        return Comparison(
            champion_return,
            challenger_return,
            challenger_passed_gates,
            "keep_champion",
            f"The challenger does not beat the champion by {CHALLENGER_MARGIN} out of sample; a "
            "marginal backtest gain is not a reason to switch.",
        )
    return Comparison(
        champion_return,
        challenger_return,
        challenger_passed_gates,
        "promotion_candidate",
        "The challenger passed every gate and beat the champion by the required margin; an operator "
        "may now consider promotion.",
    )
