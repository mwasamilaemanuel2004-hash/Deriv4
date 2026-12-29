"""Funding: capabilities, the funding permission axis, and official handoffs.

Why this module is mostly refusals:

None of the providers in the catalogue publishes a funding API that a third-party app may call on a user's
behalf. Deposits and withdrawals happen in the provider's own cashier, behind its own KYC and 2FA. A
connector that "deposits" by calling something would either be lying or moving money through a channel the
provider never authorised. So the honest product is:

* a precise capability per provider (`api_supported`, `handoff_url`, `reason`),
* funding permissions kept on a **separate axis** from trading permissions, so a trading key can never be
  read as permission to move money,
* an explicit, transaction-level confirmation before anything that could move money,
* a handoff to the provider's own page, which is the only place a deposit can actually be completed.

Rules this module keeps:
  * Granting DEPOSIT / WITHDRAWAL / TRANSFER is refused unless the provider capability says the API exists.
  * No endpoint here can return "deposited" or "withdrawn". The strongest answer available is "not supported
    through this API; use the official page".
  * Trading permission never implies a funding permission, in either direction.
"""

from dataclasses import dataclass

from fastapi import HTTPException

from app.providers import provider_by_id

ACCOUNT_READ = "ACCOUNT_READ"
TRADING = "TRADING"
DEPOSIT = "DEPOSIT"
WITHDRAWAL = "WITHDRAWAL"
TRANSFER = "TRANSFER"

FUNDING_PERMISSIONS = (DEPOSIT, WITHDRAWAL, TRANSFER)
ALL_PERMISSIONS = (ACCOUNT_READ, TRADING, *FUNDING_PERMISSIONS)
# A permission that moves money needs a confirmation naming the exact action.
CONFIRMATION_REQUIRED = {WITHDRAWAL, TRANSFER}

SUPPORTED = "SUPPORTED"
NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
HANDOFF_ONLY = "HANDOFF_ONLY"
UNSUPPORTED = "UNSUPPORTED"


@dataclass(frozen=True)
class FundingCapability:
    provider_id: str
    status: str
    api_supported: bool
    deposit: bool
    withdrawal: bool
    transfer: bool
    handoff_url: str
    reason: str
    docs: str = ""

    def supports(self, permission: str) -> bool:
        return {
            DEPOSIT: self.deposit,
            WITHDRAWAL: self.withdrawal,
            TRANSFER: self.transfer,
        }.get(permission, False)

    def as_dict(self) -> dict:
        return {
            "provider_id": self.provider_id,
            "status": self.status,
            "api_supported": self.api_supported,
            "deposit": self.deposit,
            "withdrawal": self.withdrawal,
            "transfer": self.transfer,
            "handoff_url": self.handoff_url,
            "reason": self.reason,
            "docs": self.docs,
        }


# Every row is a statement we can defend: the URL is the provider's own funding page, and `api_supported`
# is false because no documented third-party funding API exists for it.
_CAPABILITIES: dict[str, FundingCapability] = {
    "deriv": FundingCapability(
        provider_id="deriv",
        status=HANDOFF_ONLY,
        api_supported=False,
        deposit=False,
        withdrawal=False,
        transfer=False,
        handoff_url="https://app.deriv.com/cashier/deposit",
        reason="Deriv funding runs in its own cashier with KYC and 2FA; no third-party funding API.",
        docs="https://deriv.com/payment-methods",
    ),
    "binance": FundingCapability(
        provider_id="binance",
        status=NOT_IMPLEMENTED,
        api_supported=False,
        deposit=False,
        withdrawal=False,
        transfer=False,
        handoff_url="https://www.binance.com/en/my/wallet/account/main",
        reason=(
            "Binance documents deposit-address and withdraw endpoints, but they are not implemented here and "
            "must not be switched on without a reviewed change: a wrong address or chain is irreversible."
        ),
        docs="https://developers.binance.com/docs/wallet",
    ),
    "bybit": FundingCapability(
        provider_id="bybit",
        status=NOT_IMPLEMENTED,
        api_supported=False,
        deposit=False,
        withdrawal=False,
        transfer=False,
        handoff_url="https://www.bybit.com/user/assets/home/overview",
        reason="Bybit asset endpoints are not implemented here; deposits and withdrawals stay on Bybit.",
        docs="https://bybit-exchange.github.io/docs/v5/asset/",
    ),
    "okx": FundingCapability(
        provider_id="okx",
        status=NOT_IMPLEMENTED,
        api_supported=False,
        deposit=False,
        withdrawal=False,
        transfer=False,
        handoff_url="https://www.okx.com/balance/deposit",
        reason="OKX funding endpoints are not implemented here; use the OKX app or website.",
        docs="https://www.okx.com/docs-v5/en/#funding-account-rest-api",
    ),
    "kraken": FundingCapability(
        provider_id="kraken",
        status=NOT_IMPLEMENTED,
        api_supported=False,
        deposit=False,
        withdrawal=False,
        transfer=False,
        handoff_url="https://pro.kraken.com/app/portfolio",
        reason="Kraken funding endpoints are not implemented here.",
        docs="https://docs.kraken.com/api/docs/rest-api/get-status-of-a-deposit",
    ),
    "oanda": FundingCapability(
        provider_id="oanda",
        status=HANDOFF_ONLY,
        api_supported=False,
        deposit=False,
        withdrawal=False,
        transfer=False,
        handoff_url="https://www.oanda.com/account/login",
        reason="OANDA v20 exposes transfers between its own accounts only; funding is broker-side.",
        docs="https://developer.oanda.com/rest-live-v20/transaction-ep/",
    ),
    "mt5_exness": FundingCapability(
        provider_id="mt5_exness",
        status=HANDOFF_ONLY,
        api_supported=False,
        deposit=False,
        withdrawal=False,
        transfer=False,
        handoff_url="https://my.exness.com/pa/transactions",
        reason="Funding a broker account is the broker's cashier, not a terminal operation.",
        docs="",
    ),
}


def capability(provider_id: str) -> FundingCapability:
    row = provider_by_id(provider_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Unknown provider {provider_id}.")
    known = _CAPABILITIES.get(provider_id)
    if known is not None:
        return known
    return FundingCapability(
        provider_id=provider_id,
        status=UNSUPPORTED,
        api_supported=False,
        deposit=False,
        withdrawal=False,
        transfer=False,
        handoff_url=row.official_url,
        reason=(
            "No funding integration is catalogued for this provider. Open its own site to fund the account; "
            "nothing here can move money."
        ),
    )


def capabilities() -> list[dict]:
    from app.providers import all_providers

    return [capability(row.id).as_dict() for row in all_providers()]


def require_supported(provider_id: str, permission: str) -> FundingCapability:
    """Refuse a money-moving permission the provider does not actually support through its API."""
    if permission not in FUNDING_PERMISSIONS:
        raise HTTPException(
            status_code=422, detail=f"{permission} is not a funding permission ({FUNDING_PERMISSIONS})."
        )
    row = capability(provider_id)
    if not row.supports(permission):
        raise HTTPException(
            status_code=409,
            detail=(
                f"{provider_id} cannot {permission.lower()} through an API. {row.reason} "
                f"Official page: {row.handoff_url}"
            ),
        )
    return row


def handoff(provider_id: str, action: str) -> dict:
    """The only honest answer for a deposit/withdrawal request we cannot execute."""
    row = capability(provider_id)
    return {
        "provider_id": provider_id,
        "action": action,
        "status": "NOT_SUPPORTED_THROUGH_API",
        "executed": False,
        "transaction_id": None,
        "reason": row.reason,
        "handoff_url": row.handoff_url,
        "docs": row.docs,
    }
