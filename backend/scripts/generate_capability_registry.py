"""Regenerate the generated sections of docs/quant/CAPABILITY_REGISTRY.md.

    cd backend
    PYTHONPATH=. ../.venv/bin/python scripts/generate_capability_registry.py
    PYTHONPATH=. ../.venv/bin/python scripts/generate_capability_registry.py --check

``--check`` writes nothing and exits 1 when the document is out of date, which is
what the registry test uses to keep the two in step.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/deriv4-registry-doc.db")
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("JWT_SECRET", "doc-run-" + "x" * 40)
os.environ.setdefault("TOKEN_ENCRYPTION_KEY", "lDZ4l4Y6lUq2f7jV0jK0m0Xbq3hK5oQ8m0Yb6r9W1uE=")
os.environ.setdefault("LIVE_TRADING_ENABLED", "false")

from app.quant import registry_doc  # noqa: E402

DOCUMENT = Path(__file__).resolve().parents[2] / "docs" / "quant" / "CAPABILITY_REGISTRY.md"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail instead of writing")
    args = parser.parse_args()

    current = DOCUMENT.read_text()
    rendered = registry_doc.render(current)
    if rendered == current:
        print(f"{DOCUMENT} is up to date")
        return 0
    if args.check:
        print(f"{DOCUMENT} is out of date; run this script without --check")
        return 1
    DOCUMENT.write_text(rendered)
    print(f"wrote {DOCUMENT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
