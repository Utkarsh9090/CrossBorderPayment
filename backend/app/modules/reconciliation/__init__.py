import uuid
from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.invoice import Invoice
from app.models.ledger_audit import Reconciliation
from app.models.payment import Payment
from app.modules.audit import record_audit
from app.modules.auth.dependencies import CurrentUser, get_current_user
from app.modules.invoices.state_machine import validate_invoice_transition

router = APIRouter(prefix="/reconciliation", tags=["reconciliation"])


def reconcile_delivered_payment(db: Session, payment: Payment) -> Reconciliation:
    invoice = db.execute(select(Invoice).where(Invoice.id == payment.invoice_id)).scalar_one()
    existing = db.execute(
        select(Reconciliation).where(Reconciliation.invoice_id == invoice.id)
    ).scalar_one_or_none()

    inv_amt = invoice.amount_minor or 0
    inv_ccy = invoice.currency or ""
    diff = payment.target_amount_minor - inv_amt

    if payment.target_currency != inv_ccy:
        rec_status = "exception"
        note = f"Currency mismatch: invoice {inv_ccy} vs payment {payment.target_currency}"
    elif diff != 0:
        rec_status = "exception"
        note = f"Amount mismatch of {diff} minor units"
    else:
        rec_status = "matched"
        note = "Delivered payment matched invoice amount and currency"
        if invoice.status != "PAID":
            validate_invoice_transition(invoice.status, "PAID")
            invoice.status = "PAID"
            invoice.version += 1

    if existing is not None:
        existing.payment_id = payment.id
        existing.status = rec_status
        existing.difference_minor = diff
        existing.note = note
        rec = existing
    else:
        rec = Reconciliation(
            org_id=payment.org_id,
            invoice_id=invoice.id,
            payment_id=payment.id,
            status=rec_status,
            difference_minor=diff,
            note=note,
        )
        db.add(rec)

    db.flush()
    record_audit(
        db,
        org_id=payment.org_id,
        actor_id=None,
        action=f"reconciliation.{rec_status}",
        entity_type="reconciliation",
        entity_id=rec.id,
        after_json={
            "invoice_id": str(invoice.id),
            "payment_id": str(payment.id),
            "status": rec_status,
            "difference_minor": diff,
            "note": note,
        },
    )
    return rec


class ReconciliationItemOut(BaseModel):
    invoice_id: uuid.UUID
    invoice_number: str | None
    invoice_status: str
    invoice_amount_minor: int | None
    invoice_currency: str | None
    payment_id: uuid.UUID | None
    payment_status: str | None
    provider: str | None
    status: str
    difference_minor: int
    note: str | None
    updated_at: datetime


class ReconciliationSummaryOut(BaseModel):
    matched: list[ReconciliationItemOut]
    unmatched: list[ReconciliationItemOut]
    exceptions: list[ReconciliationItemOut]


@router.get("", response_model=ReconciliationSummaryOut)
def get_reconciliation_view(
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReconciliationSummaryOut:
    recs = (
        db.execute(
            select(Reconciliation)
            .where(Reconciliation.org_id == current_user.org_id)
            .order_by(desc(Reconciliation.updated_at))
        )
        .scalars()
        .all()
    )
    rec_by_invoice = {r.invoice_id: r for r in recs}

    invoices = (
        db.execute(select(Invoice).where(Invoice.org_id == current_user.org_id).order_by(desc(Invoice.updated_at)))
        .scalars()
        .all()
    )
    payments_by_id = {
        p.id: p for p in db.execute(select(Payment).where(Payment.org_id == current_user.org_id)).scalars()
    }
    latest_payment_by_invoice: dict[uuid.UUID, Payment] = {}
    for p in payments_by_id.values():
        latest_payment_by_invoice[p.invoice_id] = p

    matched: list[ReconciliationItemOut] = []
    unmatched: list[ReconciliationItemOut] = []
    exceptions: list[ReconciliationItemOut] = []

    for inv in invoices:
        rec = rec_by_invoice.get(inv.id)
        pay = (
            payments_by_id.get(rec.payment_id)
            if (rec and rec.payment_id)
            else latest_payment_by_invoice.get(inv.id)
        )
        if rec is not None:
            item = ReconciliationItemOut(
                invoice_id=inv.id,
                invoice_number=inv.invoice_number,
                invoice_status=inv.status,
                invoice_amount_minor=inv.amount_minor,
                invoice_currency=inv.currency,
                payment_id=pay.id if pay else None,
                payment_status=pay.status if pay else None,
                provider=pay.provider if pay else None,
                status=rec.status,
                difference_minor=rec.difference_minor,
                note=rec.note,
                updated_at=rec.updated_at,
            )
            if rec.status == "matched":
                matched.append(item)
            elif rec.status == "exception":
                exceptions.append(item)
            else:
                unmatched.append(item)
        elif inv.status in ("APPROVED", "PAYMENT_IN_PROGRESS", "PAYMENT_FAILED"):
            note = (
                "Payment failed — requires retry or correction"
                if inv.status == "PAYMENT_FAILED"
                else "Awaiting payment delivery"
            )
            item = ReconciliationItemOut(
                invoice_id=inv.id,
                invoice_number=inv.invoice_number,
                invoice_status=inv.status,
                invoice_amount_minor=inv.amount_minor,
                invoice_currency=inv.currency,
                payment_id=pay.id if pay else None,
                payment_status=pay.status if pay else None,
                provider=pay.provider if pay else None,
                status="unmatched",
                difference_minor=inv.amount_minor or 0,
                note=note,
                updated_at=inv.updated_at,
            )
            if inv.status == "PAYMENT_FAILED":
                exceptions.append(item)
            else:
                unmatched.append(item)

    return ReconciliationSummaryOut(
        matched=matched,
        unmatched=unmatched,
        exceptions=exceptions,
    )
