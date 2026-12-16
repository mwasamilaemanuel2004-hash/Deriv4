"""Delivery policy.

Which channels see an alert, how often the same condition may re-notify, and how
many attempts are allowed before a delivery is called failed. The numbers are
defaults an operator can override; nothing here is a guarantee about an external
endpoint.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from app.alerts.contracts import Alert, AlertSeverity


@dataclass(frozen=True)
class AlertPolicy:
    #: The same dedupe key does not notify again inside this window.
    cooldown: timedelta = timedelta(minutes=30)
    #: Wait between attempts for a channel that returned an error.
    retry_delay: timedelta = timedelta(minutes=10)
    #: Attempts after which a delivery is called failed rather than pending.
    max_attempts: int = 3
    #: Below this severity the webhook is not used; the local sink always is.
    webhook_min_severity: AlertSeverity = AlertSeverity.WARNING
    #: Set false to keep every severity on the local sink.
    webhook_enabled: bool = True

    def channels_for(self, alert: Alert) -> tuple[str, ...]:
        names = ["local"]
        if self.webhook_enabled and alert.severity.rank >= self.webhook_min_severity.rank:
            names.append("webhook")
        return tuple(names)
