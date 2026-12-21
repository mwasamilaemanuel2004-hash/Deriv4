"""Download a file from a registered public archive, and prove where it came from.

The repository already declares which archives may be used for what
(``app.data.sources``). This module is the only place that turns one of those
declarations into bytes on disk, so the licence check and the provenance record cannot
be skipped by a caller that forgets them.

What it enforces:

* the source must exist and its licence must permit ``Usage.RESEARCH``;
* the URL must be https, and the redirect chain must stay https;
* the download is capped, so a wrong path cannot fill the disk;
* the file is hashed on arrival and the hash is returned with the licence, because a
  backtest that cannot name its input is not evidence.

Nothing here interprets the file. ``app.data.parquet_source`` does that, and it takes the
``source_id`` again so the licence is checked twice.
"""

from __future__ import annotations

import hashlib
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.data.sources import Usage, require_usable, source

MAX_BYTES = 256 * 1024 * 1024
DEFAULT_CACHE = Path(__file__).resolve().parents[3] / ".cache" / "market_data"
CHUNK = 1 << 20


class ArchiveUnavailable(RuntimeError):
    """The file cannot be fetched, or the licence does not permit the use."""


@dataclass(frozen=True)
class ArchiveFile:
    source_id: str
    provider: str
    licence: str
    licence_url: str
    url: str
    path: Path
    size_bytes: int
    sha256: str
    downloaded_at: datetime
    cached: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "source_id": self.source_id,
            "provider": self.provider,
            "licence": self.licence,
            "licence_url": self.licence_url,
            "url": self.url,
            "path": str(self.path),
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "downloaded_at": self.downloaded_at.isoformat(),
            "cached": self.cached,
        }


LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def _is_loopback(url: str) -> bool:
    return urllib.parse.urlparse(url).hostname in LOOPBACK_HOSTS


def resolve_url(source_id: str, relative_path: str) -> str:
    """Build the download URL for one file inside a registered archive."""
    entry = source(source_id)
    path = relative_path.strip("/")
    if not path or ".." in path.split("/"):
        raise ArchiveUnavailable("relative_path must be a plain path inside the archive")

    base = entry.url.rstrip("/")
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme != "https" and not _is_loopback(base):
        raise ArchiveUnavailable(f"{source_id} is not served over https")
    if parsed.hostname in {"huggingface.co", "www.huggingface.co"}:
        return f"{base}/resolve/main/{path}"
    if parsed.hostname in {"github.com", "www.github.com"}:
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) < 2:
            raise ArchiveUnavailable(f"{source_id} is not a repository url")
        return f"https://raw.githubusercontent.com/{parts[0]}/{parts[1]}/main/{path}"
    return f"{base}/{path}"


def _download(url: str, destination: Path, *, timeout: float) -> int:
    request = urllib.request.Request(url, headers={"User-Agent": "mwasa-ai-research/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310  # nosec B310 - scheme checked above, redirect re-checked below
        final = response.geturl()
        if urllib.parse.urlparse(final).scheme != "https" and not _is_loopback(final):
            raise ArchiveUnavailable("the archive redirected to a non-https url")
        declared = response.headers.get("Content-Length")
        if declared is not None and int(declared) > MAX_BYTES:
            raise ArchiveUnavailable(f"file is larger than the {MAX_BYTES} byte cap")
        written = 0
        temporary = destination.with_suffix(destination.suffix + ".part")
        with temporary.open("wb") as handle:
            while True:
                chunk = response.read(CHUNK)
                if not chunk:
                    break
                written += len(chunk)
                if written > MAX_BYTES:
                    handle.close()
                    temporary.unlink(missing_ok=True)
                    raise ArchiveUnavailable(f"file exceeded the {MAX_BYTES} byte cap")
                handle.write(chunk)
    temporary.replace(destination)
    return written


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(
    source_id: str,
    relative_path: str,
    *,
    cache_dir: Path | str | None = None,
    timeout: float = 120.0,
    now: datetime | None = None,
) -> ArchiveFile:
    """Fetch one archive file, or reuse the cached copy of the same path."""
    entry = require_usable(source_id, Usage.RESEARCH)
    url = resolve_url(source_id, relative_path)
    directory = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / Path(relative_path).name

    cached = destination.exists() and destination.stat().st_size > 0
    size = destination.stat().st_size if cached else _download(url, destination, timeout=timeout)
    if size <= 0:
        raise ArchiveUnavailable("the archive returned an empty file")

    return ArchiveFile(
        source_id=source_id,
        provider=entry.provider,
        licence=entry.licence,
        licence_url=entry.licence_url,
        url=url,
        path=destination,
        size_bytes=size,
        sha256=_hash(destination),
        downloaded_at=now or datetime.now(UTC),
        cached=cached,
    )
