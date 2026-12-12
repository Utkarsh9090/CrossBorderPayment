import uuid

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.base import utc_now
from app.models.payment import OutboxEvent
from app.modules.invoices.service import run_invoice_extraction
from app.modules.payments.service import process_outbox_event
from app.workers.celery_app import celery_app


@celery_app.task(bind=True, max_retries=3, default_retry_delay=5)
def extract_invoice_task(self, invoice_id: str) -> None:
    db = SessionLocal()
    try:
        run_invoice_extraction(db, uuid.UUID(invoice_id))
    except Exception as exc:
        raise self.retry(exc=exc) from exc
    finally:
        db.close()


@celery_app.task(bind=True, max_retries=5)
def process_outbox_event_task(self, outbox_id: str) -> None:
    db = SessionLocal()
    try:
        ok = process_outbox_event(db, uuid.UUID(outbox_id))
        if not ok:
            raise self.retry(countdown=5)
    finally:
        db.close()


@celery_app.task
def sweep_pending_outbox_task() -> int:
    db = SessionLocal()
    processed = 0
    try:
        now = utc_now()
        due_events = (
            db.execute(
                select(OutboxEvent.id)
                .where(
                    OutboxEvent.status == "pending",
                    OutboxEvent.next_attempt_at <= now,
                )
                .limit(50)
            )
            .scalars()
            .all()
        )
        for oid in due_events:
            if process_outbox_event(db, oid):
                processed += 1
        return processed
    finally:
        db.close()
