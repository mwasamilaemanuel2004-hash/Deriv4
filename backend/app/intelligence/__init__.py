"""Autonomous research intelligence: direction, evaluation and drift."""

from app.intelligence.champion import (
    CandidateEvaluation,
    Gate,
    evaluate_candidate,
    promote_if_eligible,
    record_evaluation,
)
from app.intelligence.director import ResearchDirector, TaskIntent
from app.intelligence.drift import evaluate_drift, observe_drift

__all__ = [
    "CandidateEvaluation",
    "Gate",
    "ResearchDirector",
    "TaskIntent",
    "evaluate_candidate",
    "evaluate_drift",
    "observe_drift",
    "promote_if_eligible",
    "record_evaluation",
]
