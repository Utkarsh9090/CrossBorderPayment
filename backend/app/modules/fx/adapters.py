import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.base import utc_now
from app.modules.fx.base import (
    CircuitBreaker,
    ParsedWebhookEvent,
    PaymentProviderAdapter,
    PaymentSubmissionResult,
    ProviderStatusResult,
    QuoteResult,
)

logger = get_logger(__name__)

# Mid-market rates: 1 unit of target currency in INR (Decimal only, never float)
INR_PER_UNIT_MID: dict[str, Decimal] = {
    "EUR": Decimal("91.20000000"),
    "GBP": Decimal("108.40000000"),
    "USD": Decimal("85.10000000"),
    "INR": Decimal("1.00000000"),
}


def _compute_quote_math(
    *,
    provider: str,
    provider_quote_id: str,
    source_currency: str,
    target_currency: str,
    target_amount_minor: int,
    spread_bps: int,
    fee_minor: int,
    eta_hours: int,
    expiry_minutes: int,
    raw_response: dict[str, object],
) -> QuoteResult:
    mid_inr_per_target = INR_PER_UNIT_MID.get(target_currency, Decimal("85.00000000"))
    spread_factor = Decimal("1") + (Decimal(spread_bps) / Decimal("10000"))
    effective_inr_per_target = (mid_inr_per_target * spread_factor).quantize(
        Decimal("0.00000001"), rounding=ROUND_HALF_UP
    )
    # Rate expressed as target per 1 source (INR -> target)
    mid_rate = (Decimal("1") / mid_inr_per_target).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)
    rate = (Decimal("1") / effective_inr_per_target).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)

    source_amount_minor = int(
        (Decimal(target_amount_minor) * effective_inr_per_target).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )
    total_cost_minor = source_amount_minor + fee_minor
    now = utc_now()
    return QuoteResult(
        provider=provider,
        provider_quote_id=provider_quote_id,
        source_amount_minor=source_amount_minor,
        source_currency=source_currency,
        target_amount_minor=target_amount_minor,
        target_currency=target_currency,
        rate=rate,
        mid_rate=mid_rate,
        spread_bps=spread_bps,
        fee_minor=fee_minor,
        total_cost_minor=total_cost_minor,
        estimated_arrival_hours=eta_hours,
        estimated_arrival=now + timedelta(hours=eta_hours),
        expires_at=now + timedelta(minutes=expiry_minutes),
        raw_response=raw_response,
    )


def _verify_hmac_sha256(secret: str, header_sig: str | None, body: bytes) -> bool:
    if not secret or not header_sig:
        return False
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    cleaned = header_sig.removeprefix("sha256=").strip()
    return hmac.compare_digest(expected, cleaned)


class MockProviderAdapter:
    name = "mock"

    def __init__(self) -> None:
        self._breaker = CircuitBreaker()

    def get_quote(
        self,
        *,
        source_currency: str,
        target_currency: str,
        target_amount_minor: int,
    ) -> QuoteResult:
        settings = get_settings()
        self._breaker.before_call()
        try:
            # Mock SWIFT rail: moderate spread (65 bps) + flat INR 650 fee, faster for USD
            eta_hours = 8 if target_currency == "USD" else 24
            fee_minor = 65000  # INR 650.00 in paise
            quote = _compute_quote_math(
                provider=self.name,
                provider_quote_id=f"mq_{uuid.uuid4().hex[:12]}",
                source_currency=source_currency,
                target_currency=target_currency,
                target_amount_minor=target_amount_minor,
                spread_bps=65,
                fee_minor=fee_minor,
                eta_hours=eta_hours,
                expiry_minutes=settings.QUOTE_EXPIRY_MINUTES,
                raw_response={"mode": "mock_swift_rail", "rail": "SWIFT_CORRIDOR"},
            )
            self._breaker.record_success()
            return quote
        except Exception:
            self._breaker.record_failure()
            raise

    def create_payment(
        self,
        *,
        provider_quote_id: str | None,
        source_currency: str,
        target_currency: str,
        source_amount_minor: int,
        target_amount_minor: int,
        recipient: dict[str, str],
        idempotency_key: str,
    ) -> PaymentSubmissionResult:
        self._breaker.before_call()
        try:
            pid = f"mock_pay_{hashlib.sha256(idempotency_key.encode()).hexdigest()[:14]}"
            self._breaker.record_success()
            return PaymentSubmissionResult(
                provider_payment_id=pid,
                status="SUBMITTED",
                raw_response={
                    "provider": self.name,
                    "provider_payment_id": pid,
                    "quote_id": provider_quote_id,
                    "accepted": True,
                },
            )
        except Exception:
            self._breaker.record_failure()
            raise

    def get_status(self, provider_payment_id: str) -> ProviderStatusResult:
        return ProviderStatusResult(
            provider_payment_id=provider_payment_id,
            status="PROCESSING",
            raw_response={"provider": self.name, "status": "PROCESSING"},
        )

    def cancel(self, provider_payment_id: str) -> bool:
        return True

    def verify_webhook_signature(self, headers: dict[str, str], body: bytes) -> bool:
        settings = get_settings()
        lower_headers = {k.lower(): v for k, v in headers.items()}
        sig = lower_headers.get("x-signature-256") or lower_headers.get("x-mock-signature")
        return _verify_hmac_sha256(settings.MOCK_WEBHOOK_SECRET, sig, body)

    def parse_webhook(self, body: bytes) -> ParsedWebhookEvent:
        data = json.loads(body.decode("utf-8"))
        occurred_raw = data.get("occurred_at")
        occurred_at = (
            datetime.fromisoformat(occurred_raw.replace("Z", "+00:00"))
            if isinstance(occurred_raw, str)
            else utc_now()
        )
        if occurred_at.tzinfo is None:
            occurred_at = occurred_at.replace(tzinfo=UTC)
        return ParsedWebhookEvent(
            event_id=str(data["event_id"]),
            provider_payment_id=str(data["provider_payment_id"]),
            status=str(data["status"]).upper(),
            occurred_at=occurred_at,
            payload=data,
        )


class WiseSandboxAdapter:
    name = "wise_sandbox"

    def __init__(self) -> None:
        self._breaker = CircuitBreaker()

    def _has_live_credentials(self) -> bool:
        settings = get_settings()
        return bool(settings.WISE_API_TOKEN and settings.WISE_PROFILE_ID)

    def get_quote(
        self,
        *,
        source_currency: str,
        target_currency: str,
        target_amount_minor: int,
    ) -> QuoteResult:
        settings = get_settings()
        self._breaker.before_call()
        if self._has_live_credentials():
            try:
                target_major = str((Decimal(target_amount_minor) / Decimal("100")).quantize(Decimal("0.01")))
                with httpx.Client(timeout=10.0) as client:
                    resp = client.post(
                        f"{settings.WISE_BASE_URL}/v3/profiles/{settings.WISE_PROFILE_ID}/quotes",
                        headers={
                            "Authorization": f"Bearer {settings.WISE_API_TOKEN}",
                            "Content-Type": "application/json",
                        },
                        json={
                            "sourceCurrency": source_currency,
                            "targetCurrency": target_currency,
                            "targetAmount": float(target_major),
                            "payOut": "BANK_TRANSFER",
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    rate = Decimal(str(data["rate"]))
                    mid_inr = INR_PER_UNIT_MID.get(target_currency, Decimal("85.00"))
                    mid_rate = (Decimal("1") / mid_inr).quantize(Decimal("0.00000001"))
                    pay_opt = (data.get("paymentOptions") or [{}])[0]
                    src_amt = int(
                        (Decimal(str(pay_opt.get("sourceAmount", "0"))) * Decimal("100")).quantize(Decimal("1"))
                    )
                    fee_val = pay_opt.get("fee", {}).get("total", "0")
                    fee_minor = int((Decimal(str(fee_val)) * Decimal("100")).quantize(Decimal("1")))
                    now = utc_now()
                    self._breaker.record_success()
                    return QuoteResult(
                        provider=self.name,
                        provider_quote_id=str(data["id"]),
                        source_amount_minor=src_amt,
                        source_currency=source_currency,
                        target_amount_minor=target_amount_minor,
                        target_currency=target_currency,
                        rate=rate,
                        mid_rate=mid_rate,
                        spread_bps=35,
                        fee_minor=fee_minor,
                        total_cost_minor=src_amt + fee_minor,
                        estimated_arrival_hours=6,
                        estimated_arrival=now + timedelta(hours=6),
                        expires_at=now + timedelta(minutes=settings.QUOTE_EXPIRY_MINUTES),
                        raw_response=data,
                    )
            except Exception as exc:
                self._breaker.record_failure()
                logger.warning("wise_sandbox_quote_failed_using_sim", error=str(exc))

        # Local sandbox simulation when WISE_API_TOKEN is not configured
        try:
            eta_hours = 4 if target_currency in ("EUR", "GBP") else 18
            fee_minor = 42000  # INR 420.00 in paise
            quote = _compute_quote_math(
                provider=self.name,
                provider_quote_id=f"wise_q_{uuid.uuid4().hex[:12]}",
                source_currency=source_currency,
                target_currency=target_currency,
                target_amount_minor=target_amount_minor,
                spread_bps=35,
                fee_minor=fee_minor,
                eta_hours=eta_hours,
                expiry_minutes=settings.QUOTE_EXPIRY_MINUTES,
                raw_response={
                    "mode": "wise_sandbox_simulated",
                    "rail": "LOCAL_CLEARING" if target_currency in ("EUR", "GBP") else "ACH_WIRE",
                },
            )
            self._breaker.record_success()
            return quote
        except Exception:
            self._breaker.record_failure()
            raise

    def create_payment(
        self,
        *,
        provider_quote_id: str | None,
        source_currency: str,
        target_currency: str,
        source_amount_minor: int,
        target_amount_minor: int,
        recipient: dict[str, str],
        idempotency_key: str,
    ) -> PaymentSubmissionResult:
        settings = get_settings()
        self._breaker.before_call()
        if self._has_live_credentials() and provider_quote_id:
            try:
                with httpx.Client(timeout=15.0) as client:
                    resp = client.post(
                        f"{settings.WISE_BASE_URL}/v1/transfers",
                        headers={
                            "Authorization": f"Bearer {settings.WISE_API_TOKEN}",
                            "Content-Type": "application/json",
                        },
                        json={
                            "quoteUuid": provider_quote_id,
                            "customerTransactionId": idempotency_key,
                            "details": {"reference": f"BorderPay {idempotency_key[:16]}"},
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    self._breaker.record_success()
                    return PaymentSubmissionResult(
                        provider_payment_id=str(data["id"]),
                        status="SUBMITTED",
                        raw_response=data,
                    )
            except Exception as exc:
                self._breaker.record_failure()
                logger.warning("wise_sandbox_transfer_failed", error=str(exc))
                raise

        pid = f"wise_tx_{hashlib.sha256(idempotency_key.encode()).hexdigest()[:14]}"
        self._breaker.record_success()
        return PaymentSubmissionResult(
            provider_payment_id=pid,
            status="SUBMITTED",
            raw_response={
                "provider": self.name,
                "mode": "wise_sandbox_simulated",
                "provider_payment_id": pid,
                "quote_id": provider_quote_id,
            },
        )

    def get_status(self, provider_payment_id: str) -> ProviderStatusResult:
        return ProviderStatusResult(
            provider_payment_id=provider_payment_id,
            status="PROCESSING",
            raw_response={"provider": self.name, "status": "PROCESSING"},
        )

    def cancel(self, provider_payment_id: str) -> bool:
        return True

    def verify_webhook_signature(self, headers: dict[str, str], body: bytes) -> bool:
        settings = get_settings()
        lower_headers = {k.lower(): v for k, v in headers.items()}
        sig = lower_headers.get("x-signature-sha256") or lower_headers.get("x-signature-256")
        return _verify_hmac_sha256(settings.WISE_WEBHOOK_SECRET, sig, body)

    def parse_webhook(self, body: bytes) -> ParsedWebhookEvent:
        data = json.loads(body.decode("utf-8"))
        # Support both simplified sandbox payload and Wise event envelope
        if "data" in data and isinstance(data["data"], dict) and "resource" in data["data"]:
            resource = data["data"]["resource"]
            state_map = {
                "incoming_payment_waiting": "SUBMITTED",
                "processing": "PROCESSING",
                "funds_converted": "PROCESSING",
                "outgoing_payment_sent": "SENT",
                "bounced_back": "RETURNED",
                "funds_refunded": "RETURNED",
                "cancelled": "CANCELLED",
                "completed": "DELIVERED",
            }
            raw_state = str(data["data"].get("current_state", "")).lower()
            mapped = state_map.get(raw_state, raw_state.upper() or "PROCESSING")
            event_id = str(data.get("event_id") or data["data"].get("occurred_at") or uuid.uuid4())
            occurred_raw = data["data"].get("occurred_at")
            occurred_at = (
                datetime.fromisoformat(occurred_raw.replace("Z", "+00:00"))
                if isinstance(occurred_raw, str)
                else utc_now()
            )
            return ParsedWebhookEvent(
                event_id=event_id,
                provider_payment_id=str(resource["id"]),
                status=mapped,
                occurred_at=occurred_at,
                payload=data,
            )

        occurred_raw = data.get("occurred_at")
        occurred_at = (
            datetime.fromisoformat(occurred_raw.replace("Z", "+00:00"))
            if isinstance(occurred_raw, str)
            else utc_now()
        )
        if occurred_at.tzinfo is None:
            occurred_at = occurred_at.replace(tzinfo=UTC)
        return ParsedWebhookEvent(
            event_id=str(data["event_id"]),
            provider_payment_id=str(data["provider_payment_id"]),
            status=str(data["status"]).upper(),
            occurred_at=occurred_at,
            payload=data,
        )


_ADAPTERS: dict[str, PaymentProviderAdapter] = {
    "wise_sandbox": WiseSandboxAdapter(),
    "mock": MockProviderAdapter(),
}


def get_all_adapters() -> list[PaymentProviderAdapter]:
    return list(_ADAPTERS.values())


def get_adapter(provider: str) -> PaymentProviderAdapter:
    if provider not in _ADAPTERS:
        raise KeyError(f"Unknown payment provider: {provider}")
    return _ADAPTERS[provider]
