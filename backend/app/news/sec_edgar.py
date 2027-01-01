"""Read-only adapter for SEC EDGAR company submissions.

Only the fixed data.sec.gov host is contacted. The CIK and descriptive User-Agent
are operator configuration, never caller-controlled. Responses are bounded and
validated before becoming existing RawItem records.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.news.contracts import ConfirmationStatus, RawItem, SourceTier

MAX_RESPONSE_BYTES = 2_000_000
MAX_FILINGS = 100
_CIK = re.compile(r"^\d{10}$")


class SecEdgarError(RuntimeError):
    """A safe, classified SEC adapter failure."""


def fetch_company_submissions(
    *,
    cik: str,
    user_agent: str,
    timeout_seconds: float = 8.0,
    opener=urlopen,
    now: datetime | None = None,
) -> list[RawItem]:
    """Fetch recent SEC filings for one configured company."""
    normalized_cik = cik.strip().zfill(10)
    if not _CIK.fullmatch(normalized_cik):
        raise ValueError("SEC CIK must contain 1–10 digits")
    if not user_agent.strip() or len(user_agent) > 200 or "\n" in user_agent or "\r" in user_agent:
        raise ValueError("SEC_USER_AGENT must be a non-empty single-line contact identifier")
    if not 0.5 <= timeout_seconds <= 20:
        raise ValueError("SEC timeout must be between 0.5 and 20 seconds")

    url = f"https://data.sec.gov/submissions/CIK{normalized_cik}.json"
    request = Request(url, headers={"User-Agent": user_agent.strip(), "Accept": "application/json"})
    try:
        with opener(request, timeout=timeout_seconds) as response:
            headers = getattr(response, "headers", None)
            if headers is not None:
                content_type = str(headers.get("Content-Type", "")).split(";", 1)[0].strip().lower()
                if content_type != "application/json":
                    raise SecEdgarError("SEC_UNEXPECTED_CONTENT_TYPE")
            payload = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        raise SecEdgarError(f"SEC_HTTP_{exc.code}") from exc
    except (TimeoutError, URLError, OSError) as exc:
        raise SecEdgarError("SEC_NETWORK_ERROR") from exc

    if len(payload) > MAX_RESPONSE_BYTES:
        raise SecEdgarError("SEC_RESPONSE_TOO_LARGE")
    try:
        document = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SecEdgarError("SEC_INVALID_JSON") from exc
    if not isinstance(document, dict) or not isinstance(document.get("filings"), dict):
        raise SecEdgarError("SEC_INVALID_SCHEMA")
    recent = document["filings"].get("recent")
    if not isinstance(recent, dict):
        raise SecEdgarError("SEC_RECENT_FILINGS_MISSING")

    fields = ("accessionNumber", "primaryDocument", "form", "filingDate")
    if any(not isinstance(recent.get(field), list) for field in fields):
        raise SecEdgarError("SEC_INVALID_SCHEMA")
    count = min(len(recent[field]) for field in fields)
    retrieved = now or datetime.now(UTC)
    retrieved = retrieved.replace(tzinfo=UTC) if retrieved.tzinfo is None else retrieved.astimezone(UTC)
    tickers = document.get("tickers", [])
    symbols = (
        tuple(str(t).upper() for t in tickers[:10] if isinstance(t, str)) if isinstance(tickers, list) else ()
    )
    items: list[RawItem] = []
    for index in range(min(count, MAX_FILINGS)):
        accession = str(recent["accessionNumber"][index])
        primary = str(recent["primaryDocument"][index])
        form = str(recent["form"][index])
        filing_date = str(recent["filingDate"][index])
        if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
            continue
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,180}", primary) or primary in {".", ".."}:
            continue
        if not re.fullmatch(r"[A-Za-z0-9/-]{1,20}", form):
            continue
        try:
            published = datetime.strptime(filing_date, "%Y-%m-%d").replace(tzinfo=UTC)
        except ValueError:
            continue
        if published > retrieved + timedelta(days=1):
            continue
        accession_path = accession.replace("-", "")
        filing_url = (
            f"https://www.sec.gov/Archives/edgar/data/{int(normalized_cik)}/{accession_path}/{primary}"
        )
        items.append(
            RawItem(
                source="sec_edgar",
                headline=f"SEC filing {form} ({accession}) submitted for CIK {normalized_cik}",
                body=f"Official SEC filing form {form}; primary document {primary}.",
                url=filing_url,
                published_at=published,
                retrieved_at=retrieved,
                tier=SourceTier.OFFICIAL,
                confirmation=ConfirmationStatus.OFFICIAL,
                symbols=symbols,
                divisions=("stocks",),
            )
        )
    return items
