"""News and event intelligence.

Deterministic classification, materiality and scenario generation for market
events. The engine never fetches data (adapters own that), never invents a
direction, and can only hold or dampen a Mother Brain decision.
"""

from app.news.contracts import (
    ConfirmationStatus,
    Direction,
    EventCategory,
    EventRecord,
    ImpactScenario,
    RawItem,
    SourceState,
    SourceTier,
)
from app.news.pipeline import EventPipeline, NewsAssessment, neutral_assessment

__all__ = [
    "ConfirmationStatus",
    "Direction",
    "EventCategory",
    "EventPipeline",
    "EventRecord",
    "ImpactScenario",
    "NewsAssessment",
    "RawItem",
    "SourceState",
    "SourceTier",
    "neutral_assessment",
]
