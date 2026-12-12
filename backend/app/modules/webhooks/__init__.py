import hashlib
import json

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import NotFoundError, UnauthorizedError
from app.core.metrics import WEBHOOKS_PROCESSED_TOTAL
from app.models.payment import Payment, WebhookInbox
from app.modules.fx.adapters import get_adapter
from app.modules.payments.service import apply_payment_status_update

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


def ingest_provider_webhook(
    db: Session,
    *,
    provider: str,
    headers: dict[str, str],
    raw_body: bytes,
) -> dict[str, str]:
    try:
        adapter = get_adapter(provider)
    except KeyError as exc:
        raise NotFoundError(f"Unknown webhook provider: {provider}") from exc

    body_text = raw_body.decode("utf-8", errors="replace")
    try:
        parsed_json = json.loads(body_text)
        raw_event_id = str(
            parsed_json.get("event_id") or parsed_json.get("id") or hashlib.sha256(raw_body).hexdigest()
        )
    except Exception:
        raw_event_id = hashlib.sha256(raw_body).hexdigest()

    # Check if already stored in inbox (idempotent webhook replay handling)
    existing_inbox = db.execute(
        select(WebhookInbox).where(WebhookInbox.event_id == raw_event_id)
    ).scalar_one_or_none()
    if existing_inbox is not None:
        if not existing_inbox.signature_valid:
            raise UnauthorizedError("Invalid webhook signature", code="INVALID_WEBHOOK_SIGNATURE")
        WEBHOOKS_PROCESSED_TOTAL.labels(provider=provider, status="duplicate_ignored").inc()
        return {"status": "duplicate_ignored", "event_id": raw_event_id}

    sig_valid = adapter.verify_webhook_signature(headers, raw_body)
    safe_headers = {
        k: v
        for k, v in headers.items()
        if k.lower() in ("content-type", "x-signature-256", "x-signature-sha256", "x-mock-signature")
    }

    inbox = WebhookInbox(
        provider=provider,
        event_id=raw_event_id,
        headers=safe_headers,
        body=body_text,
        signature_valid=sig_valid,
        status="received" if sig_valid else "rejected",
    )
    db.add(inbox)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        WEBHOOKS_PROCESSED_TOTAL.labels(provider=provider, status="duplicate_ignored").inc()
        return {"status": "duplicate_ignored", "event_id": raw_event_id}

    if not sig_valid:
        db.commit()
        WEBHOOKS_PROCESSED_TOTAL.labels(provider=provider, status="invalid_signature").inc()
        raise UnauthorizedError("Invalid webhook signature", code="INVALID_WEBHOOK_SIGNATURE")

    try:
        parsed = adapter.parse_webhook(raw_body)
        payment = db.execute(
            select(Payment).where(
                Payment.provider == provider,
                Payment.provider_payment_id == parsed.provider_payment_id,
            )
        ).scalar_one_or_none()
        if payment is None:
            inbox.status = "ignored"
            inbox.error = f"Payment not found for provider_payment_id={parsed.provider_payment_id}"
            db.commit()
            WEBHOOKS_PROCESSED_TOTAL.labels(provider=provider, status="ignored").inc()
            return {"status": "ignored", "event_id": raw_event_id}

        inbox.org_id = payment.org_id
        apply_payment_status_update(
            db,
            payment=payment,
            target_status=parsed.status,
            provider_event_id=parsed.event_id,
            event_payload=parsed.payload,
            occurred_at=parsed.occurred_at,
            allow_out_of_order=True,
        )
        inbox.status = "processed"
        db.commit()
        WEBHOOKS_PROCESSED_TOTAL.labels(provider=provider, status="processed").inc()
        return {"status": "processed", "event_id": parsed.event_id, "payment_status": payment.status}
    except Exception as exc:
        inbox.status = "failed"
        inbox.error = str(exc)
        db.commit()
        WEBHOOKS_PROCESSED_TOTAL.labels(provider=provider, status="failed").inc()
        raise


@router.post("/{provider}")
async def receive_webhook(
    provider: str,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    raw_body = await request.body()
    headers = dict(request.headers)
    return ingest_provider_webhook(db, provider=provider, headers=headers, raw_body=raw_body)
