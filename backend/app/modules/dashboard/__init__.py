import uuid
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.invoice import Approval, Invoice
from app.models.ledger_audit import AuditLog
from app.models.org_user import Organization
from app.models.payment import FXQuote, Payment
from app.modules.auth.dependencies import CurrentUser, get_current_user

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


class ActivityItemOut(BaseModel):
    id: uuid.UUID
    action: str
    entity_type: str
    entity_id: str
    actor_id: uuid.UUID | None
    created_at: datetime


class DashboardSummaryOut(BaseModel):
    base_currency: str
    pending_approvals_count: int
    in_flight_payments_count: int
    failed_payments_count: int
    delivered_payments_count: int
    needs_review_invoices_count: int
    total_settled_base_minor: int
    total_fees_base_minor: int
    total_fx_spread_base_minor: int
    recent_activity: list[ActivityItemOut]


@router.get("/summary", response_model=DashboardSummaryOut)
def get_dashboard_summary(
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DashboardSummaryOut:
    org = db.execute(select(Organization).where(Organization.id == current_user.org_id)).scalar_one()

    pending_approvals = (
        db.execute(
            select(Approval).where(
                Approval.org_id == current_user.org_id,
                Approval.decision == "pending",
            )
        )
        .scalars()
        .all()
    )

    payments = db.execute(select(Payment).where(Payment.org_id == current_user.org_id)).scalars().all()
    in_flight = [p for p in payments if p.status in ("CREATED", "SUBMITTED", "PROCESSING", "SENT")]
    failed = [p for p in payments if p.status in ("FAILED", "RETURNED")]
    delivered = [p for p in payments if p.status == "DELIVERED"]

    needs_review = (
        db.execute(
            select(Invoice.id).where(
                Invoice.org_id == current_user.org_id,
                Invoice.status == "NEEDS_REVIEW",
            )
        )
        .scalars()
        .all()
    )

    quotes_by_id = {
        q.id: q for q in db.execute(select(FXQuote).where(FXQuote.org_id == current_user.org_id)).scalars()
    }

    total_settled = sum(p.amount_minor for p in delivered)
    total_fees = 0
    total_spread = 0
    for p in delivered:
        q = quotes_by_id.get(p.quote_id)
        if q:
            total_fees += q.fee_minor
            mid_inr = (Decimal("1") / q.mid_rate) if q.mid_rate else Decimal("85")
            mid_src = int(
                (Decimal(q.target_amount_minor) * mid_inr).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            )
            total_spread += max(0, q.source_amount_minor - mid_src)

    recent_logs = (
        db.execute(
            select(AuditLog)
            .where(AuditLog.org_id == current_user.org_id)
            .order_by(desc(AuditLog.created_at))
            .limit(15)
        )
        .scalars()
        .all()
    )

    return DashboardSummaryOut(
        base_currency=org.base_currency,
        pending_approvals_count=len(pending_approvals),
        in_flight_payments_count=len(in_flight),
        failed_payments_count=len(failed),
        delivered_payments_count=len(delivered),
        needs_review_invoices_count=len(needs_review),
        total_settled_base_minor=total_settled,
        total_fees_base_minor=total_fees,
        total_fx_spread_base_minor=total_spread,
        recent_activity=[
            ActivityItemOut(
                id=a.id,
                action=a.action,
                entity_type=a.entity_type,
                entity_id=a.entity_id,
                actor_id=a.actor_id,
                created_at=a.created_at,
            )
            for a in recent_logs
        ],
    )
