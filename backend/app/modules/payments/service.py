import hashlib
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import decrypt_sensitive
from app.models.base import utc_now
from app.models.invoice import Invoice
from app.models.payment import FXQuote, OutboxEvent, Payment, PaymentEvent
from app.models.vendor import Vendor
from app.modules.audit import record_audit
from app.modules.fx.adapters import get_adapter
from app.modules.invoices.state_machine import validate_invoice_transition
from app.modules.ledger import post_payment_reversal_ledger, post_payment_settlement_ledger
from app.modules.payments.state_machine import validate_payment_transition
from app.modules.reconciliation import reconcile_delivered_payment

logger = get_logger(__name__)


def compute_payment_request_hash(
    org_id: uuid.UUID,
    invoice_id: uuid.UUID,
    quote_id: uuid.UUID,
) -> str:
    raw = f"{org_id}:{invoice_id}:{quote_id}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def apply_payment_status_update(
    db: Session,
    *,
    payment: Payment,
    target_status: str,
    provider_event_id: str,
    event_payload: dict[str, object],
    occurred_at: datetime | None = None,
    allow_out_of_order: bool = False,
    actor_id: uuid.UUID | None = None,
) -> bool:
    """Single transition function: validates transition, writes payment_event and audit_log."""
    existing_event = db.execute(
        select(PaymentEvent).where(PaymentEvent.provider_event_id == provider_event_id)
    ).scalar_one_or_none()
    if existing_event is not None:
        return False

    now = occurred_at or utc_now()
    prev_status = payment.status
    should_advance = validate_payment_transition(
        prev_status,
        target_status,
        allow_out_of_order_noop=allow_out_of_order,
    )

    event = PaymentEvent(
        org_id=payment.org_id,
        payment_id=payment.id,
        event_type=target_status,
        provider_event_id=provider_event_id,
        payload=event_payload,
        occurred_at=now,
    )
    db.add(event)

    if should_advance:
        payment.status = target_status
        payment.version += 1

        record_audit(
            db,
            org_id=payment.org_id,
            actor_id=actor_id,
            action=f"payment.{target_status.lower()}",
            entity_type="payment",
            entity_id=payment.id,
            before_json={"status": prev_status},
            after_json={"status": target_status, "provider_event_id": provider_event_id},
        )

        invoice = db.execute(select(Invoice).where(Invoice.id == payment.invoice_id)).scalar_one()
        if target_status == "DELIVERED":
            post_payment_settlement_ledger(db, payment)
            reconcile_delivered_payment(db, payment)
        elif target_status in ("FAILED", "CANCELLED"):
            if invoice.status == "PAYMENT_IN_PROGRESS":
                validate_invoice_transition(invoice.status, "PAYMENT_FAILED")
                invoice.status = "PAYMENT_FAILED"
                invoice.version += 1
        elif target_status == "RETURNED":
            post_payment_reversal_ledger(db, payment)
            if invoice.status == "PAYMENT_IN_PROGRESS":
                validate_invoice_transition(invoice.status, "PAYMENT_FAILED")
                invoice.status = "PAYMENT_FAILED"
                invoice.version += 1

    db.flush()
    return True


def process_outbox_event(db: Session, outbox_id: uuid.UUID) -> bool:
    settings = get_settings()
    outbox = db.execute(select(OutboxEvent).where(OutboxEvent.id == outbox_id)).scalar_one_or_none()
    if outbox is None or outbox.status == "processed":
        return True

    payment = db.execute(select(Payment).where(Payment.id == outbox.aggregate_id)).scalar_one()
    quote = db.execute(select(FXQuote).where(FXQuote.id == payment.quote_id)).scalar_one()
    invoice = db.execute(select(Invoice).where(Invoice.id == payment.invoice_id)).scalar_one()

    recipient: dict[str, str] = {"name": invoice.extracted_vendor_name or "Supplier"}
    if invoice.vendor_id:
        vendor = db.execute(
            select(Vendor).options(selectinload(Vendor.bank_accounts)).where(Vendor.id == invoice.vendor_id)
        ).scalar_one_or_none()
        if vendor:
            recipient["name"] = vendor.name
            recipient["country"] = vendor.country
            active_ba = next((ba for ba in vendor.bank_accounts if ba.is_active), None)
            if active_ba:
                recipient["account"] = decrypt_sensitive(active_ba.iban_or_account_encrypted)
                recipient["swift_bic"] = active_ba.swift_bic
                recipient["bank_name"] = active_ba.bank_name

    adapter = get_adapter(payment.provider)
    outbox.attempts += 1
    outbox.status = "processing"
    db.flush()

    try:
        res = adapter.create_payment(
            provider_quote_id=quote.provider_quote_id,
            source_currency=payment.currency,
            target_currency=payment.target_currency,
            source_amount_minor=payment.amount_minor,
            target_amount_minor=payment.target_amount_minor,
            recipient=recipient,
            idempotency_key=payment.idempotency_key,
        )
        payment.provider_payment_id = res.provider_payment_id
        apply_payment_status_update(
            db,
            payment=payment,
            target_status="SUBMITTED",
            provider_event_id=f"submit_{payment.id}_{res.provider_payment_id}",
            event_payload=res.raw_response,
            allow_out_of_order=True,
        )
        outbox.status = "processed"
        outbox.last_error = None
        db.commit()
        return True
    except Exception as exc:
        logger.error(
            "outbox_submission_failed",
            outbox_id=str(outbox.id),
            payment_id=str(payment.id),
            attempt=outbox.attempts,
            error=str(exc),
        )
        outbox.last_error = str(exc)
        if outbox.attempts >= settings.MAX_OUTBOX_ATTEMPTS:
            outbox.status = "failed"
            apply_payment_status_update(
                db,
                payment=payment,
                target_status="FAILED",
                provider_event_id=f"outbox_failed_{payment.id}",
                event_payload={"error": str(exc), "attempts": outbox.attempts},
                allow_out_of_order=True,
            )
        else:
            backoff_seconds = 2**outbox.attempts
            outbox.status = "pending"
            outbox.next_attempt_at = utc_now() + timedelta(seconds=backoff_seconds)
        db.commit()
        return False
