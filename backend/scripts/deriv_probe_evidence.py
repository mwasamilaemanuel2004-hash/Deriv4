"""Record one Deriv recovery probe, layer by layer.

The platform probe is `DerivAdapter.probe()`: a real unauthenticated WebSocket
request for `active_symbols`. When it fails, this script measures the layers
underneath it (DNS, TCP, TLS, HTTP) so the failure can be attributed to this
deployment, the provider's edge or the provider's origin. It changes no
provider state and writes nothing to the database.

    cd backend
    PYTHONPATH=. ../.venv/bin/python scripts/deriv_probe_evidence.py

Exit code 0 means the probe ran and its result was recorded, including a
`disconnected` result. Exit code 2 means `--require-connected` was given and the
provider is not connected.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import socket
import ssl
import time
from base64 import b64encode
from datetime import UTC, datetime
from os import urandom
from pathlib import Path
from urllib.parse import urlsplit

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/deriv4-deriv-probe.db")
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("JWT_SECRET", "evidence-run-" + "x" * 40)
os.environ.setdefault("TOKEN_ENCRYPTION_KEY", "lDZ4l4Y6lUq2f7jV0jK0m0Xbq3hK5oQ8m0Yb6r9W1uE=")
os.environ.setdefault("LIVE_TRADING_ENABLED", "false")

from app.config import settings  # noqa: E402
from app.integrations.deriv_adapter import DerivAdapter  # noqa: E402

HEADERS_OF_INTEREST = ("server", "cf-ray", "cf-cache-status", "cf-mitigated", "retry-after", "date")


def _millis(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)


def dns_lookup(host: str) -> dict[str, object]:
    started = time.perf_counter()
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "latency_ms": _millis(started)}
    addresses = sorted({info[4][0] for info in infos})
    return {"ok": True, "addresses": addresses, "latency_ms": _millis(started)}


def tcp_connect(host: str, port: int, timeout: float) -> dict[str, object]:
    started = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            peer = sock.getpeername()
    except OSError as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "latency_ms": _millis(started)}
    return {"ok": True, "peer": f"{peer[0]}:{peer[1]}", "latency_ms": _millis(started)}


def tls_handshake(host: str, port: int, timeout: float) -> dict[str, object]:
    started = time.perf_counter()
    context = ssl.create_default_context()
    try:
        with (
            socket.create_connection((host, port), timeout=timeout) as raw,
            context.wrap_socket(raw, server_hostname=host) as tls,
        ):
            cert = tls.getpeercert() or {}
            version = tls.version()
            cipher = tls.cipher()
    except (OSError, ssl.SSLError) as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "latency_ms": _millis(started)}
    subject = ", ".join("=".join(part) for rdn in cert.get("subject", ()) for part in rdn)
    issuer = ", ".join("=".join(part) for rdn in cert.get("issuer", ()) for part in rdn)
    return {
        "ok": True,
        "tls_version": version,
        "cipher": cipher[0] if cipher else None,
        "certificate_subject": subject,
        "certificate_issuer": issuer,
        "not_after": cert.get("notAfter"),
        "latency_ms": _millis(started),
    }


def http_upgrade(host: str, path: str, timeout: float) -> dict[str, object]:
    """Send the same upgrade request the client sends, then read the raw reply.

    A plain status line and headers are enough to separate "the edge answered"
    from "an application handler answered".
    """

    started = time.perf_counter()
    key = b64encode(urandom(16)).decode()
    request = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "User-Agent: deriv4-probe/1\r\n\r\n"
    )
    context = ssl.create_default_context()
    try:
        with (
            socket.create_connection((host, 443), timeout=timeout) as raw,
            context.wrap_socket(raw, server_hostname=host) as tls,
        ):
            tls.settimeout(timeout)
            tls.sendall(request.encode())
            chunks: list[bytes] = []
            while sum(len(chunk) for chunk in chunks) < 8192:
                data = tls.recv(4096)
                if not data:
                    break
                chunks.append(data)
    except (OSError, ssl.SSLError) as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "latency_ms": _millis(started)}

    raw_response = b"".join(chunks).decode("utf-8", "replace")
    head, _, body = raw_response.partition("\r\n\r\n")
    lines = head.split("\r\n")
    status_line = lines[0] if lines else ""
    headers = {}
    for line in lines[1:]:
        name, _, value = line.partition(":")
        if name.strip().lower() in HEADERS_OF_INTEREST:
            headers[name.strip().lower()] = value.strip()
    status = None
    parts = status_line.split()
    if len(parts) >= 2 and parts[1].isdigit():
        status = int(parts[1])
    cloudflare_code = None
    marker = "error code:"
    if marker in body:
        cloudflare_code = body.split(marker, 1)[1].strip().split()[0]
    return {
        "ok": True,
        "status": status,
        "status_line": status_line,
        "headers": headers,
        "cloudflare_error_code": cloudflare_code,
        "body_excerpt": body.strip()[:200] if status and status >= 400 else None,
        "latency_ms": _millis(started),
    }


def _status_from(error: object) -> int | None:
    if not isinstance(error, str):
        return None
    match = re.search(r"HTTP (\d{3})", error)
    return int(match.group(1)) if match else None


def classify(probe: dict[str, object], layers: dict[str, dict[str, object]]) -> str:
    """Name the layer that failed, preferring the status the probe itself saw.

    The platform probe is authoritative: it is the request the adapter makes. The
    raw HTTP layer only adds detail, and it can time out where the client gets a
    status back, because the edge holds the connection before answering.
    """

    if probe.get("state") == "connected":
        return "connected"
    if not layers["dns"]["ok"] or not layers["tcp"]["ok"] or not layers["tls"]["ok"]:
        return "this deployment: DNS, TCP or TLS failed"
    status = _status_from(probe.get("error")) or layers["http"].get("status")
    if isinstance(status, int) and status >= 500:
        return f"provider edge returned {status}: the origin behind the edge is failing"
    if isinstance(status, int) and 400 <= status < 500:
        return f"provider edge returned {status}: the request was rejected before the origin"
    return "undetermined: the transport worked and the probe still failed"


async def adapter_probe() -> dict[str, object]:
    health = await DerivAdapter().probe()
    return {
        "state": health.state.value,
        "authenticated": health.authenticated,
        "permissions": list(health.permissions),
        "checked_at": health.checked_at.isoformat(),
        "latency_ms": health.detail.get("latency_ms"),
        "probe_version": health.detail.get("probe_version"),
        "error": health.last_error,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("/tmp/deriv-evidence.json"))
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--require-connected", action="store_true")
    parser.add_argument(
        "--also",
        action="append",
        default=[],
        metavar="URL",
        help="additional WebSocket URL to diagnose, e.g. the legacy binaryws host",
    )
    args = parser.parse_args()

    probe = asyncio.run(adapter_probe())
    endpoints_report: dict[str, dict[str, object]] = {}
    for endpoint in [settings.deriv_ws_url, *args.also]:
        split = urlsplit(endpoint)
        host = split.hostname or ""
        path = f"{split.path}?app_id={settings.deriv_app_id}"
        layers = {
            "dns": dns_lookup(host),
            "tcp": tcp_connect(host, 443, args.timeout),
            "tls": tls_handshake(host, 443, args.timeout),
            "http": http_upgrade(host, path, args.timeout),
        }
        endpoints_report[endpoint] = {
            "host": host,
            "path": path,
            "layers": layers,
            "verdict": classify(probe, layers),
        }

    report: dict[str, object] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "provider": "deriv",
        "app_id": settings.deriv_app_id,
        "probe": probe,
        "endpoints": endpoints_report,
    }
    args.out.write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(json.dumps(report, indent=2, default=str))
    print(f"\nwritten to {args.out}")

    if args.require_connected and probe["state"] != "connected":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
