"""Extracting one symbol from a multi-symbol parquet file, and refusing the rest."""

from __future__ import annotations

import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow as pa
import pyarrow.parquet as pq

import support  # noqa: F401  (must be imported before app modules)

from app.data.multisymbol import SymbolExtractError, extract_symbol


def _write_multi(path: Path) -> None:
    table = pa.table(
        {
            "datetime": [
                datetime(2024, 1, 2),
                datetime(2024, 1, 3),
                datetime(2024, 1, 2),
                datetime(2024, 1, 3),
            ],
            "symbol": ["AAPL", "AAPL", "MSFT", "MSFT"],
            "open": [100.0, 101.0, 300.0, 301.0],
            "high": [102.0, 103.0, 302.0, 303.0],
            "low": [99.0, 100.0, 299.0, 300.0],
            "close": [101.0, 102.0, 301.0, 302.0],
            "volume": [10.0, 20.0, 30.0, 40.0],
        }
    )
    pq.write_table(table, path)


class ExtractTests(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = TemporaryDirectory()
        self.root = Path(self._dir.name)
        self.source = self.root / "multi.parquet"
        _write_multi(self.source)

    def tearDown(self) -> None:
        self._dir.cleanup()

    def test_one_symbol_is_written_with_standard_columns(self) -> None:
        report = extract_symbol(self.source, self.root / "aapl.parquet", symbol="AAPL")
        self.assertEqual(report.rows_written, 2)
        self.assertEqual(report.rows_in_file, 4)
        self.assertEqual(report.symbols_in_file, 2)
        table = pq.read_table(report.output_path)
        self.assertEqual(table.column_names, ["time", "open", "high", "low", "close", "volume"])
        self.assertEqual(table["close"].to_pylist(), [101.0, 102.0])

    def test_the_other_symbol_is_not_included(self) -> None:
        report = extract_symbol(self.source, self.root / "aapl.parquet", symbol="AAPL")
        closes = pq.read_table(report.output_path)["close"].to_pylist()
        self.assertNotIn(301.0, closes)

    def test_rows_are_sorted_by_time_even_if_the_file_is_not(self) -> None:
        shuffled = pa.table(
            {
                "datetime": [datetime(2024, 1, 4), datetime(2024, 1, 2), datetime(2024, 1, 3)],
                "symbol": ["X", "X", "X"],
                "open": [3.0, 1.0, 2.0],
                "high": [4.0, 2.0, 3.0],
                "low": [2.0, 0.5, 1.5],
                "close": [3.5, 1.5, 2.5],
                "volume": [1.0, 1.0, 1.0],
            }
        )
        path = self.root / "shuffled.parquet"
        pq.write_table(shuffled, path)
        report = extract_symbol(path, self.root / "x.parquet", symbol="X")
        self.assertEqual(pq.read_table(report.output_path)["close"].to_pylist(), [1.5, 2.5, 3.5])

    def test_the_report_carries_a_hash_of_what_was_written(self) -> None:
        report = extract_symbol(self.source, self.root / "aapl.parquet", symbol="AAPL")
        self.assertEqual(len(report.sha256), 64)

    def test_an_unknown_symbol_names_the_symbols_that_exist(self) -> None:
        with self.assertRaises(SymbolExtractError) as caught:
            extract_symbol(self.source, self.root / "x.parquet", symbol="TSLA")
        self.assertIn("AAPL", str(caught.exception))

    def test_a_file_without_a_symbol_column_is_refused(self) -> None:
        path = self.root / "single.parquet"
        pq.write_table(pa.table({"time": [1], "open": [1.0]}), path)
        with self.assertRaises(SymbolExtractError) as caught:
            extract_symbol(path, self.root / "x.parquet", symbol="AAPL")
        self.assertIn("symbol", str(caught.exception))

    def test_a_missing_column_is_named(self) -> None:
        path = self.root / "noclose.parquet"
        pq.write_table(
            pa.table({"datetime": [datetime(2024, 1, 2)], "symbol": ["A"], "open": [1.0]}),
            path,
        )
        with self.assertRaises(SymbolExtractError) as caught:
            extract_symbol(path, self.root / "x.parquet", symbol="A")
        self.assertIn("close", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
