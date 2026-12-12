import threading
import time
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol


@dataclass(frozen=True)
class QuoteResult:
    provider: str
    provider_quote_id: str
    source_amount_minor: int
    source_currency: str
    target_amount_minor: int
    target_currency: str
    rate: Decimal
    mid_rate: Decimal
    spread_bps: int
    fee_minor: int
    total_cost_minor: int
    estimated_arrival_hours: int
    estimated_arrival: datetime
    expires_at: datetime
    raw_response: dict[str, Any]


@dataclass(frozen=True)
class PaymentSubmissionResult:
    provider_payment_id: str
    status: str
    raw_response: dict[str, Any]


@dataclass(frozen=True)
class ProviderStatusResult:
    provider_payment_id: str
    status: str
    raw_response: dict[str, Any]


@dataclass(frozen=True)
class ParsedWebhookEvent:
    event_id: str
    provider_payment_id: str
    status: str
    occurred_at: datetime
    payload: dict[str, Any]


class PaymentProviderAdapter(Protocol):
    name: str

    def get_quote(
        self,
        *,
        source_currency: str,
        target_currency: str,
        target_amount_minor: int,
    ) -> QuoteResult: ...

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
    ) -> PaymentSubmissionResult: ...

    def get_status(self, provider_payment_id: str) -> ProviderStatusResult: ...

    def cancel(self, provider_payment_id: str) -> bool: ...

    def verify_webhook_signature(self, headers: dict[str, str], body: bytes) -> bool: ...

    def parse_webhook(self, body: bytes) -> ParsedWebhookEvent: ...


class CircuitOpenError(RuntimeError):
    """Raised when a provider circuit breaker is open."""


class CircuitBreaker:
    def __init__(self, failure_threshold: int = 3, recovery_seconds: float = 30.0) -> None:
        self.failure_threshold = failure_threshold
        self.recovery_seconds = recovery_seconds
        self._lock = threading.Lock()
        self._failures = 0
        self._opened_at: float | None = None

    def before_call(self) -> None:
        with self._lock:
            if self._opened_at is not None:
                if (time.monotonic() - self._opened_at) < self.recovery_seconds:
                    raise CircuitOpenError("Provider circuit breaker is open")
                # Half-open trial
                self._opened_at = None
                self._failures = 0

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_at = None

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= self.failure_threshold:
                self._opened_at = time.monotonic()
