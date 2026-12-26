"""Alert channels.

A channel is a transport, and it must be able to say it is not configured. The
local sink always works and writes one structured line per alert; the webhook
needs a URL and reports ``unconfigured`` until one is set, so an operator never
sees a green alert pipeline that is in fact going nowhere.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Protocol

from app.alerts.contracts import Alert, ChannelReceipt, ChannelState

logger = logging.getLogger("mwasa.alerts")

#: A transport takes the alert payload and returns (status_code, body).
Transport = Callable[[str, dict[str, object], float], tuple[int, str]]


class AlertChannel(Protocol):
    name: str

    def state(self) -> ChannelState: ...

    def deliver(self, alert: Alert) -> ChannelReceipt: ...


class LocalSink:
    """The durable-in-logs channel. Always available, never external."""

    name = "local"

    def state(self) -> ChannelState:
        return ChannelState.AVAILABLE

    def deliver(self, alert: Alert) -> ChannelReceipt:
        logger.warning(
            "alert %s %s [%s] %s",
            alert.severity.value,
            alert.kind.value,
            alert.dedupe_key,
            alert.subject,
            extra={"alert": alert.as_dict()},
        )
        return ChannelReceipt(channel=self.name, state=ChannelState.AVAILABLE, delivered=True)


def _http_post(url: str, payload: dict[str, object], timeout: float) -> tuple[int, str]:
    import urllib.error
    import urllib.request

    # The caller checks the scheme first (WebhookChannel.state); only http(s)
    # reaches this line, so file:// and custom schemes cannot be selected.
    if not url.startswith(("https://", "http://")):
        raise RuntimeError("refusing to post to a non-http(s) URL")

    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
            return response.status, response.read(512).decode(errors="replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read(512).decode(errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise RuntimeError(f"webhook transport failed: {error}") from error


class WebhookChannel:
    """Posts a JSON payload to a configured endpoint.

    A 2xx is a delivery; anything else is a failure with the status recorded.
    Without a URL the channel is ``unconfigured`` and refuses to claim success.
    """

    name = "webhook"

    def __init__(
        self,
        url: str | None,
        *,
        timeout_seconds: float = 5.0,
        transport: Transport | None = None,
    ) -> None:
        self._url = (url or "").strip()
        self._timeout = timeout_seconds
        self._transport = transport or _http_post

    def state(self) -> ChannelState:
        if not self._url:
            return ChannelState.UNCONFIGURED
        if not self._url.startswith(("https://", "http://")):
            return ChannelState.UNAVAILABLE
        return ChannelState.AVAILABLE

    def deliver(self, alert: Alert) -> ChannelReceipt:
        state = self.state()
        if state is not ChannelState.AVAILABLE:
            return ChannelReceipt(
                channel=self.name,
                state=state,
                delivered=False,
                error="ALERT_WEBHOOK_URL is not set" if state is ChannelState.UNCONFIGURED else "invalid URL",
            )
        payload: dict[str, object] = {"text": alert.subject, "alert": alert.as_dict()}
        try:
            status, body = self._transport(self._url, payload, self._timeout)
        except RuntimeError as error:
            return ChannelReceipt(channel=self.name, state=state, delivered=False, error=str(error)[:200])
        if 200 <= status < 300:
            return ChannelReceipt(
                channel=self.name, state=state, delivered=True, detail={"status_code": status}
            )
        return ChannelReceipt(
            channel=self.name,
            state=state,
            delivered=False,
            detail={"status_code": status},
            error=f"endpoint returned {status}: {body[:120]}",
        )


def default_channels(*, webhook_url: str | None, timeout_seconds: float = 5.0) -> list[AlertChannel]:
    return [LocalSink(), WebhookChannel(webhook_url, timeout_seconds=timeout_seconds)]
