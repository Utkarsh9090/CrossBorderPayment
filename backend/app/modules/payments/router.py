import hashlib
import hmac
import json
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationDomainError
from app.core.metrics import PAYMENTS_CREATED_TOTAL
from app.models.base import utc_now
from app.models.invoice import Approval, Invoice
from app.models.payment import FXQuote, OutboxEvent, Payment, PaymentEvent
from app.modules.audit import record_audit
from app.modules.auth.dependencies import CurrentUser, get_client_ip, get_current_user, require_roles
from app.modules.invoices.state_machine import validate_invoice_transition
from app.modules.payments.service import compute_payment_request_hash, process_outbox_event

router = APIRouter(prefix="/payments", tags=["payments"])


class CreatePaymentRequest(BaseModel):
    invoice_id: uuid.UUID
    quote_id: uuid.UUID | None = None
    idempotency_key: str | None = None


class PaymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    invoice_id: uuid.UUID
    quote_id: uuid.UUID
    provider: str
    provider_payment_id: str | None
    status: str
    idempotency_key: str
    amount_minor: int
    currency: str
    target_amount_minor: int
    target_currency: str
    version: int
    created_at: datetime
    updated_at: datetime


class PaymentEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    payment_id: uuid.UUID
    event_type: str
    provider_event_id: str
    payload: dict[str, object]
    occurred_at: datetime


class AdvanceSandboxRequest(BaseModel):
    status: str  # PROCESSING, SENT, DELIVERED, FAILED, RETURNED


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        from datetime import UTC

        return dt.replace(tzinfo=UTC)
    return dt


@router.post("", response_model=PaymentOut, status_code=201)
def create_payment(
    body: CreatePaymentRequest,
    request: Request,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: CurrentUser = Depends(require_roles("maker", "admin")),
    db: Session = Depends(get_db),
) -> PaymentOut:
    idem_key = (idempotency_key_header or body.idempotency_key or "").strip()
    if not idem_key:
        raise ValidationDomainError(
            "Idempotency-Key header (or idempotency_key field) is required",
            code="MISSING_IDEMPOTENCY_KEY",
        )

    invoice = db.execute(
        select(Invoice).where(Invoice.id == body.invoice_id, Invoice.org_id == current_user.org_id)
    ).scalar_one_or_none()
    if invoice is None:
        raise NotFoundError("Invoice not found")

    quote_id = body.quote_id or invoice.selected_quote_id
    if quote_id is None:
        raise ValidationDomainError("No quote selected for this invoice", code="QUOTE_REQUIRED")

    req_hash = compute_payment_request_hash(current_user.org_id, invoice.id, quote_id)

    # Check idempotency key FIRST so retries return the original payment cleanly
    existing = db.execute(select(Payment).where(Payment.idempotency_key == idem_key)).scalar_one_or_none()
    if existing is not None:
        if existing.org_id != current_user.org_id or existing.request_hash != req_hash:
            raise ConflictError(
                "Idempotency-Key already used with different payment parameters",
                code="IDEMPOTENCY_KEY_REUSED",
            )
        return PaymentOut.model_validate(existing)

    # Enforce PAY-1: only APPROVED invoice with unexpired quote and valid approval
    if invoice.status != "APPROVED":
        raise ValidationDomainError(
            f"Invoice must be APPROVED before creating payment (current: {invoice.status})",
            code="INVOICE_NOT_APPROVED",
        )

    approval = db.execute(
        select(Approval)
        .where(
            Approval.invoice_id == invoice.id,
            Approval.org_id == current_user.org_id,
            Approval.decision == "approved",
        )
        .order_by(desc(Approval.decided_at))
        .limit(1)
    ).scalar_one_or_none()
    if approval is None:
        raise ValidationDomainError("Approved checker record not found", code="APPROVAL_REQUIRED")
    if approval.decided_by == approval.requested_by:
        raise ForbiddenError("Maker and checker must be different users")

    quote = db.execute(
        select(FXQuote).where(
            FXQuote.id == quote_id,
            FXQuote.invoice_id == invoice.id,
            FXQuote.org_id == current_user.org_id,
        )
    ).scalar_one_or_none()
    if quote is None:
        raise NotFoundError("FX quote not found for this invoice")

    now = utc_now()
    if _ensure_utc(quote.expires_at) <= now:
        raise ValidationDomainError("FX quote has expired; fetch a new quote", code="QUOTE_EXPIRED")

    payment_id = uuid.uuid4()
    payment = Payment(
        id=payment_id,
        org_id=current_user.org_id,
        invoice_id=invoice.id,
        quote_id=quote.id,
        provider=quote.provider,
        status="CREATED",
        idempotency_key=idem_key,
        request_hash=req_hash,
        amount_minor=quote.total_cost_minor,
        currency=quote.source_currency,
        target_amount_minor=quote.target_amount_minor,
        target_currency=quote.target_currency,
    )
    outbox = OutboxEvent(
        org_id=current_user.org_id,
        aggregate_type="payment",
        aggregate_id=payment_id,
        event_type="payment.submit",
        payload={
            "payment_id": str(payment_id),
            "invoice_id": str(invoice.id),
            "provider": quote.provider,
        },
        status="pending",
        attempts=0,
        next_attempt_at=now,
    )
    created_event = PaymentEvent(
        org_id=current_user.org_id,
        payment_id=payment_id,
        event_type="CREATED",
        provider_event_id=f"local_created_{payment_id}",
        payload={"idempotency_key": idem_key, "provider": quote.provider},
        occurred_at=now,
    )

    validate_invoice_transition(invoice.status, "PAYMENT_IN_PROGRESS")
    invoice.status = "PAYMENT_IN_PROGRESS"
    invoice.version += 1

    db.add(payment)
    db.add(created_event)
    db.add(outbox)
    record_audit(
        db,
        org_id=current_user.org_id,
        actor_id=current_user.id,
        action="payment.created",
        entity_type="payment",
        entity_id=payment_id,
        after_json={
            "invoice_id": str(invoice.id),
            "provider": quote.provider,
            "amount_minor": quote.total_cost_minor,
            "currency": quote.source_currency,
            "target_amount_minor": quote.target_amount_minor,
            "target_currency": quote.target_currency,
            "idempotency_key": idem_key,
        },
        ip=get_client_ip(request),
    )

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        winning = db.execute(select(Payment).where(Payment.idempotency_key == idem_key)).scalar_one_or_none()
        if winning is not None and winning.org_id == current_user.org_id and winning.request_hash == req_hash:
            return PaymentOut.model_validate(winning)
        raise ConflictError(
            "Concurrent payment conflict detected",
            code="CONCURRENT_PAYMENT_CONFLICT",
        ) from None

    PAYMENTS_CREATED_TOTAL.labels(provider=quote.provider, currency=quote.target_currency).inc()

    settings = get_settings()
    if settings.USE_CELERY:
        from app.workers.tasks import process_outbox_event_task

        process_outbox_event_task.delay(str(outbox.id))
    else:
        process_outbox_event(db, outbox.id)

    db.refresh(payment)
    return PaymentOut.model_validate(payment)


@router.get("", response_model=list[PaymentOut])
def list_payments(
    status: str | None = Query(default=None),
    currency: str | None = Query(default=None),
    provider: str | None = Query(default=None),
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[PaymentOut]:
    stmt = select(Payment).where(Payment.org_id == current_user.org_id)
    if status:
        stmt = stmt.where(Payment.status == status.upper())
    if currency:
        stmt = stmt.where(Payment.target_currency == currency.upper())
    if provider:
        stmt = stmt.where(Payment.provider == provider)
    rows = db.execute(stmt.order_by(desc(Payment.created_at))).scalars().all()
    return [PaymentOut.model_validate(r) for r in rows]


@router.get("/{payment_id}", response_model=PaymentOut)
def get_payment(
    payment_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaymentOut:
    payment = db.execute(
        select(Payment).where(Payment.id == payment_id, Payment.org_id == current_user.org_id)
    ).scalar_one_or_none()
    if payment is None:
        raise NotFoundError("Payment not found")
    return PaymentOut.model_validate(payment)


@router.get("/{payment_id}/events", response_model=list[PaymentEventOut])
def get_payment_events(
    payment_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[PaymentEventOut]:
    payment = db.execute(
        select(Payment).where(Payment.id == payment_id, Payment.org_id == current_user.org_id)
    ).scalar_one_or_none()
    if payment is None:
        raise NotFoundError("Payment not found")
    events = (
        db.execute(
            select(PaymentEvent)
            .where(PaymentEvent.payment_id == payment.id)
            .order_by(PaymentEvent.occurred_at.asc(), PaymentEvent.created_at.asc())
        )
        .scalars()
        .all()
    )
    return [PaymentEventOut.model_validate(e) for e in events]


@router.post("/{payment_id}/advance-sandbox", response_model=PaymentOut)
def advance_sandbox_payment(
    payment_id: uuid.UUID,
    body: AdvanceSandboxRequest,
    current_user: CurrentUser = Depends(require_roles("maker", "checker", "admin")),
    db: Session = Depends(get_db),
) -> PaymentOut:
    """Sandbox convenience helper: builds a signed provider webhook and processes it."""
    settings = get_settings()
    if settings.APP_ENV == "production":
        raise ForbiddenError("Sandbox simulator disabled in production")

    payment = db.execute(
        select(Payment).where(Payment.id == payment_id, Payment.org_id == current_user.org_id)
    ).scalar_one_or_none()
    if payment is None:
        raise NotFoundError("Payment not found")
    if not payment.provider_payment_id:
        raise ValidationDomainError("Payment has not been submitted to provider yet")

    from app.modules.webhooks import ingest_provider_webhook

    payload = {
        "event_id": f"sim_{payment.id}_{body.status.lower()}_{uuid.uuid4().hex[:8]}",
        "provider_payment_id": payment.provider_payment_id,
        "status": body.status.upper(),
        "occurred_at": utc_now().isoformat(),
        "simulated_by": str(current_user.id),
    }
    raw_body = json.dumps(payload).encode("utf-8")
    secret = settings.WISE_WEBHOOK_SECRET if payment.provider == "wise_sandbox" else settings.MOCK_WEBHOOK_SECRET
    sig = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    ingest_provider_webhook(
        db,
        provider=payment.provider,
        headers={"x-signature-256": f"sha256={sig}"},
        raw_body=raw_body,
    )
    db.refresh(payment)
    return PaymentOut.model_validate(payment)
