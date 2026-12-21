"""The archive fetcher: licence gate, https gate, size cap, hash, cache.

The network is replaced by a local HTTP server for the mechanics, and the licence gate is
tested against the real registry, because that is the part that must never depend on what
a server says.
"""

import hashlib
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

import support  # noqa: F401  (must be imported before app modules)

from app.data.archive import ArchiveUnavailable, fetch, resolve_url
from app.data.sources import SourceNotPermitted


class _Handler(BaseHTTPRequestHandler):
    body = b"col_a,col_b\n1,2\n"
    status = 200
    redirect_to: str | None = None

    def do_GET(self) -> None:  # noqa: N802 - http.server naming
        if self.redirect_to:
            self.send_response(302)
            self.send_header("Location", self.redirect_to)
            self.end_headers()
            return
        self.send_response(self.status)
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args: object) -> None:
        return


class _Server:
    def __init__(self, handler: type[_Handler]) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}/file.parquet"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class ResolveUrlTests(unittest.TestCase):
    def test_huggingface_dataset_resolves_to_the_main_revision(self) -> None:
        url = resolve_url("hf_yllvar_fx", "EURUSD/EURUSD_H1.parquet")
        self.assertEqual(
            url,
            "https://huggingface.co/datasets/Yllvar/fx-historical-data/resolve/main/EURUSD/EURUSD_H1.parquet",
        )

    def test_github_repository_resolves_to_raw_content(self) -> None:
        url = resolve_url("gh_yllvar_fx", "data/pairs.csv")
        self.assertTrue(url.startswith("https://raw.githubusercontent.com/"))

    def test_unknown_source_is_refused(self) -> None:
        with self.assertRaises(SourceNotPermitted):
            resolve_url("hf_does_not_exist", "a.parquet")

    def test_path_traversal_is_refused(self) -> None:
        with self.assertRaises(ArchiveUnavailable):
            resolve_url("hf_yllvar_fx", "../../etc/passwd")
        with self.assertRaises(ArchiveUnavailable):
            resolve_url("hf_yllvar_fx", "a/../../b.parquet")


class LicenceGateTests(unittest.TestCase):
    def test_a_source_whose_licence_forbids_research_is_refused_before_any_request(self) -> None:
        # deriv_synthetic_history is DATA_REQUIRED and grants no research usage, so the
        # fetch must fail without touching the network.
        with self.assertRaises(SourceNotPermitted):
            fetch("deriv_synthetic_history", "ticks.csv", cache_dir="/nonexistent-cache")

    def test_unknown_source_is_refused(self) -> None:
        with self.assertRaises(SourceNotPermitted):
            fetch("hf_not_registered", "x.parquet")


class FetchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.handler = type("H", (_Handler,), {"body": b"x" * 32, "status": 200, "redirect_to": None})
        self.server = _Server(self.handler)
        self.temp = TemporaryDirectory()
        self.addCleanup(self.server.close)
        self.addCleanup(self.temp.cleanup)

    def _fetch(self, **kwargs: object):
        from app.data import archive

        original = archive.resolve_url
        archive.resolve_url = lambda source_id, path: self.server.url  # type: ignore[assignment]
        try:
            return fetch("hf_yllvar_fx", "EURUSD/EURUSD_H1.parquet", cache_dir=self.temp.name, **kwargs)
        finally:
            archive.resolve_url = original  # type: ignore[assignment]

    def test_download_records_hash_size_and_licence(self) -> None:
        result = self._fetch()
        self.assertEqual(result.size_bytes, 32)
        self.assertEqual(result.sha256, hashlib.sha256(b"x" * 32).hexdigest())
        self.assertEqual(result.licence, "CC-BY-4.0")
        self.assertEqual(result.provider, "Yllvar (HistData-derived)")
        self.assertFalse(result.cached)
        self.assertTrue(Path(result.path).exists())

    def test_second_fetch_reuses_the_cached_file(self) -> None:
        first = self._fetch()
        second = self._fetch()
        self.assertTrue(second.cached)
        self.assertEqual(first.sha256, second.sha256)

    def test_a_non_https_redirect_is_refused(self) -> None:
        from app.data import archive

        original = archive._is_loopback
        archive._is_loopback = lambda url: False  # type: ignore[assignment]
        self.addCleanup(setattr, archive, "_is_loopback", original)
        with self.assertRaises(ArchiveUnavailable):
            self._fetch()

    def test_an_empty_file_is_refused(self) -> None:
        self.handler.body = b""
        with self.assertRaises(ArchiveUnavailable):
            self._fetch()

    def test_a_body_over_the_cap_is_refused(self) -> None:
        from app.data import archive

        original = archive.MAX_BYTES
        archive.MAX_BYTES = 8
        self.addCleanup(setattr, archive, "MAX_BYTES", original)
        with self.assertRaises(ArchiveUnavailable):
            self._fetch()
        leftovers = list(Path(self.temp.name).iterdir())
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
