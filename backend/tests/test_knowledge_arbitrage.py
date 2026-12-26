"""Local embeddings, retrieval, routing and net-edge arithmetic."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

import support  # noqa: F401  (must be imported before app modules)

from app.knowledge import rag
from app.knowledge.embeddings import EmbeddingError, HashingEmbedder, Vector, cosine
from app.knowledge.router import ModelSpec, NoModelAvailable, Router, TaskKind
from app.quant.arbitrage import ArbitrageError, Book, Reject, evaluate, paper_fill, triangular

NOW = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)


class TestEmbeddings:
    def test_the_same_text_embeds_identically(self) -> None:
        embedder = HashingEmbedder()
        assert embedder.embed("risk gate") == embedder.embed("risk gate")

    def test_related_text_scores_higher_than_unrelated(self) -> None:
        embedder = HashingEmbedder()
        query = embedder.embed("daily loss limit")
        close = embedder.embed("the daily loss limit blocks new orders")
        far = embedder.embed("the harbour tide table for march")
        assert cosine(query, close) > cosine(query, far)

    def test_empty_text_is_a_zero_vector_not_an_error(self) -> None:
        vector = HashingEmbedder().embed("   ")
        assert vector.norm() == 0.0

    def test_dimension_mismatch_is_refused(self) -> None:
        with pytest.raises(EmbeddingError):
            cosine(Vector((1.0, 2.0), 2), Vector((1.0, 2.0, 3.0), 3))

    def test_a_tiny_dimension_is_refused(self) -> None:
        with pytest.raises(EmbeddingError):
            HashingEmbedder(dimensions=4)


class TestRag:
    def index(self) -> rag.Index:
        index = rag.Index()
        index.add(
            rag.Document(
                "risk",
                "Hard risk gate",
                "The hard risk gate rejects an order above the daily loss limit. "
                "Exposure and position caps are enforced before submission.",
                "docs/risk.md",
                updated_at=NOW - timedelta(days=5),
            )
        )
        index.add(
            rag.Document(
                "streams",
                "Streaming",
                "WebSocket streams reconnect with bounded backoff and detect gaps in trade prints.",
                "docs/streaming.md",
                updated_at=NOW - timedelta(days=400),
            )
        )
        return index

    def test_a_question_cites_the_document_it_came_from(self) -> None:
        answer = self.index().answer("what blocks an order above the daily loss limit", now=NOW)
        assert answer["status"] == "answered"
        assert answer["citations"][0]["doc_id"] == "risk"
        assert answer["citations"][0]["source"] == "docs/risk.md"

    def test_no_matching_document_returns_insufficient_evidence(self) -> None:
        answer = self.index().answer("how is espresso extracted from a bean", now=NOW)
        assert answer["status"] == "insufficient_evidence"
        assert answer["passages"] == []

    def test_an_old_source_is_flagged_but_still_used(self) -> None:
        answer = self.index().answer("websocket reconnect backoff", now=NOW)
        assert answer["status"] == "answered"
        assert answer["stale_citations"], "a 400-day-old document must be flagged"

    def test_reingesting_a_document_replaces_its_chunks(self) -> None:
        index = self.index()
        before = len(index.chunks)
        index.add(rag.Document("risk", "Hard risk gate", "Replaced text.", "docs/risk.md"))
        assert len(index.chunks) == before
        assert "Replaced text." in " ".join(chunk.text for chunk in index.chunks)

    def test_chunking_splits_long_text_and_honours_the_limit(self) -> None:
        pieces = rag.chunk_text("word " * 400, max_chars=200, overlap=20)
        assert len(pieces) > 1
        assert all(len(piece) <= 200 for piece in pieces)

    def test_evaluation_reports_hit_rate(self) -> None:
        result = rag.evaluate(
            self.index(),
            [
                {"query": "daily loss limit", "expect_doc": "risk"},
                {"query": "websocket reconnect", "expect_doc": "streams"},
            ],
            now=NOW,
        )
        assert result["hit_rate"] == 1.0
        assert result["mrr"] == 1.0

    def test_stats_are_counted_not_guessed(self) -> None:
        stats = self.index().stats(now=NOW)
        assert stats["documents"] == 2
        assert stats["chunks"] == 2
        assert stats["oldest_days"] == 400


class TestRouter:
    def models(self) -> tuple[ModelSpec, ...]:
        return (
            ModelSpec("cheap", "fake", frozenset({TaskKind.CODING}), 8_000, 0.0, 0.0),
            ModelSpec(
                "strong", "fake", frozenset({TaskKind.CODING, TaskKind.REASONING}), 200_000, 0.01, 0.02
            ),
            ModelSpec(
                "unconfigured",
                "fake",
                frozenset({TaskKind.REASONING}),
                200_000,
                0.0,
                0.0,
                "SOME_KEY_THAT_IS_NOT_SET",
            ),
        )

    def test_the_cheapest_capable_model_is_chosen(self) -> None:
        assert Router(self.models()).select(TaskKind.CODING).name == "cheap"

    def test_context_and_cost_constraints_are_respected(self) -> None:
        router = Router(self.models())
        assert router.select(TaskKind.CODING, needs_context=50_000).name == "strong"
        with pytest.raises(NoModelAvailable):
            router.select(TaskKind.CODING, max_cost_per_1k=0.0, needs_context=50_000)

    def test_an_unconfigured_model_is_never_selected(self) -> None:
        only_unconfigured = (
            ModelSpec(
                "unconfigured",
                "fake",
                frozenset({TaskKind.VISION}),
                8_000,
                0.0,
                0.0,
                "SOME_KEY_THAT_IS_NOT_SET",
            ),
        )
        with pytest.raises(NoModelAvailable) as caught:
            Router(only_unconfigured).select(TaskKind.VISION)
        assert "SOME_KEY_THAT_IS_NOT_SET" in str(caught.value)

    def test_a_model_degraded_by_failures_is_skipped(self) -> None:
        router = Router(self.models())
        health = router.health_for("cheap")
        health.failures, health.successes = 4, 1
        assert router.select(TaskKind.CODING).name == "strong"

    def test_calls_record_health_and_reraises_failures(self) -> None:
        router = Router(self.models())

        def broken(model: ModelSpec, prompt: str) -> str:
            raise TimeoutError("provider timeout")

        with pytest.raises(TimeoutError):
            router.call(TaskKind.CODING, "hi", invoke=broken)
        assert router.health_for("cheap").failures == 1

    def test_a_successful_call_reports_the_model_that_answered(self) -> None:
        router = Router(self.models())
        result = router.call(TaskKind.CODING, "hi", invoke=lambda model, prompt: "ok")
        assert result["model"] == "cheap"
        assert result["output"] == "ok"
        assert router.health_for("cheap").successes == 1

    def test_declared_models_report_verified_false(self) -> None:
        assert all(entry["verified"] is False for entry in Router(self.models()).registry())


class TestArbitrage:
    def books(self, **overrides: object) -> tuple[Book, Book]:
        buy = Book(
            "binance",
            "BTCUSDT",
            Decimal("100"),
            Decimal("100.1"),
            Decimal("10"),
            Decimal("10"),
            Decimal("1"),
            lot_size=Decimal("0.1"),
        )
        sell = Book(
            "okx",
            "BTCUSDT",
            Decimal("101"),
            Decimal("101.1"),
            Decimal("10"),
            Decimal("10"),
            Decimal("1"),
            lot_size=Decimal("0.1"),
        )
        for key, value in overrides.items():
            if key in {"buy_fee", "buy_depth", "buy_age"}:
                buy = Book(
                    buy.venue,
                    buy.symbol,
                    buy.bid,
                    buy.ask,
                    Decimal(str(value)) if key == "buy_fee" else buy.fee_bps,
                    Decimal(str(value)) if key == "buy_depth" else buy.depth_base,
                    Decimal(str(value)) if key == "buy_age" else buy.age_seconds,
                    buy.min_size,
                    buy.lot_size,
                )
            elif key in {"sell_fee", "sell_age"}:
                sell = Book(
                    sell.venue,
                    sell.symbol,
                    sell.bid,
                    sell.ask,
                    Decimal(str(value)) if key == "sell_fee" else sell.fee_bps,
                    sell.depth_base,
                    Decimal(str(value)) if key == "sell_age" else sell.age_seconds,
                    sell.min_size,
                    sell.lot_size,
                )
        return buy, sell

    def test_a_wide_spread_survives_fees_and_is_executable(self) -> None:
        result = evaluate(*self.books(), Decimal("1"), max_age_seconds=Decimal("5"))
        assert result["executable"] is True
        assert Decimal(result["net"]) > 0
        assert result["paper"] is True

    def test_a_one_percent_spread_is_killed_by_costs(self) -> None:
        buy = Book(
            "binance", "BTCUSDT", Decimal("100"), Decimal("100.9"), Decimal("10"), Decimal("10"), Decimal("1")
        )
        sell = Book(
            "okx", "BTCUSDT", Decimal("101.1"), Decimal("101.2"), Decimal("10"), Decimal("10"), Decimal("1")
        )
        result = evaluate(buy, sell, Decimal("1"), slippage_bps_max=Decimal("50"))
        assert result["executable"] is False
        assert Reject.NEGATIVE_NET.value in result["rejections"]

    def test_a_stale_quote_is_rejected(self) -> None:
        buy, sell = self.books()
        stale = Book(
            sell.venue, sell.symbol, sell.bid, sell.ask, sell.fee_bps, sell.depth_base, Decimal("60")
        )
        result = evaluate(buy, stale, Decimal("1"), max_age_seconds=Decimal("5"))
        assert result["executable"] is False
        assert any(entry.startswith(Reject.STALE_QUOTE.value) for entry in result["rejections"])

    def test_insufficient_depth_is_rejected(self) -> None:
        buy = Book(
            "binance", "BTCUSDT", Decimal("100"), Decimal("100.1"), Decimal("10"), Decimal("2"), Decimal("1")
        )
        sell = Book(
            "okx", "BTCUSDT", Decimal("101"), Decimal("101.1"), Decimal("10"), Decimal("10"), Decimal("1")
        )
        result = evaluate(buy, sell, Decimal("5"))
        assert any(entry.startswith(Reject.INSUFFICIENT_DEPTH.value) for entry in result["rejections"])

    def test_a_lot_mismatch_is_rejected(self) -> None:
        buy, sell = self.books()
        result = evaluate(buy, sell, Decimal("1.05"))
        assert any(entry.startswith(Reject.LOT_MISMATCH.value) for entry in result["rejections"])

    def test_the_same_venue_twice_is_not_an_arbitrage(self) -> None:
        buy, _ = self.books()
        result = evaluate(buy, buy, Decimal("1"))
        assert Reject.SAME_VENUE.value in result["rejections"]

    def test_a_crossed_book_is_refused_at_construction(self) -> None:
        with pytest.raises(ArbitrageError):
            Book("x", "BTCUSDT", Decimal("101"), Decimal("100"), Decimal("10"), Decimal("1"), Decimal("0"))

    def test_a_paper_fill_is_always_labelled_paper(self) -> None:
        fill = paper_fill(*self.books(), Decimal("1"), slippage_bps=Decimal("5"))
        assert fill["paper"] is True
        assert fill["live"] is False
        assert "simulation" in fill["note"]

    def test_a_triangular_cycle_includes_fees_on_every_leg(self) -> None:
        result = triangular(
            (
                ("USD", "BTC", Decimal("0.00002"), Decimal("0.0000201")),
                ("BTC", "EUR", Decimal("50000"), Decimal("50010")),
                ("EUR", "USD", Decimal("1.10"), Decimal("1.101")),
            ),
            fee_bps=Decimal("10"),
        )
        assert result["gross_rate"] != result["net_rate"]
        assert result["paper"] is True
