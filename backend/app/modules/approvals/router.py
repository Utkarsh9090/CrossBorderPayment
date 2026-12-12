import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationDomainError
from app.models.base import utc_now
from app.models.invoice import Approval, Invoice, ValidationResult
from app.models.payment import FXQuote
from app.models.vendor import Vendor
from app.modules.audit import record_audit
from app.modules.auth.dependencies import CurrentUser, get_client_ip, get_current_user, require_roles
from app.modules.invoices.schemas import ValidationResultOut
from app.modules.invoices.state_machine import validate_invoice_transition

router = APIRouter(tags=["approvals"])


class SubmitForApprovalRequest(BaseModel):
    quote_id: uuid.UUID


class ApproveRequest(BaseModel):
    acknowledge_warnings: bool = False
    reason: str | None = Field(default=None, max_length=500)


class RejectRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class ApprovalQuoteSummary(BaseModel):
    id: uuid.UUID
    provider: str
    source_amount_minor: int
    source_currency: str
    target_amount_minor: int
    target_currency: str
    rate: Decimal
    mid_rate: Decimal
    spread_bps: int
    fee_minor: int
    total_cost_minor: int
    estimated_arrival: datetime
    expires_at: datetime


class ApprovalDetailOut(BaseModel):
    id: uuid.UUID
    org_id: uuid.UUID
    invoice_id: uuid.UUID
    invoice_number: str | None
    invoice_status: str
    vendor_name: str | None
    vendor_country: str | None
    masked_bank_account: str | None
    swift_bic: str | None
    bank_name: str | None
    requested_by: uuid.UUID
    decided_by: uuid.UUID | None
    decision: str
    reason: str | None
    decided_at: datetime | None
    expires_at: datetime
    created_at: datetime
    quote: ApprovalQuoteSummary
    validation_results: list[ValidationResultOut]


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        from datetime import UTC

        return dt.replace(tzinfo=UTC)
    return dt


def _serialize_approval(db: Session, approval: Approval) -> ApprovalDetailOut:
    invoice = db.execute(select(Invoice).where(Invoice.id == approval.invoice_id)).scalar_one()
    quote = db.execute(select(FXQuote).where(FXQuote.id == approval.quote_id)).scalar_one()
    validations = (
        db.execute(
            select(ValidationResult)
            .where(ValidationResult.invoice_id == invoice.id)
            .order_by(ValidationResult.checked_at.desc())
        )
        .scalars()
        .all()
    )
    vendor = None
    if invoice.vendor_id:
        vendor = db.execute(
            select(Vendor).options(selectinload(Vendor.bank_accounts)).where(Vendor.id == invoice.vendor_id)
        ).scalar_one_or_none()
    active_ba = next((ba for ba in vendor.bank_accounts if ba.is_active), None) if vendor else None

    return ApprovalDetailOut(
        id=approval.id,
        org_id=approval.org_id,
        invoice_id=approval.invoice_id,
        invoice_number=invoice.invoice_number,
        invoice_status=invoice.status,
        vendor_name=vendor.name if vendor else invoice.extracted_vendor_name,
        vendor_country=vendor.country if vendor else None,
        masked_bank_account=f"••••{active_ba.account_last4}" if active_ba else None,
        swift_bic=active_ba.swift_bic if active_ba else None,
        bank_name=active_ba.bank_name if active_ba else None,
        requested_by=approval.requested_by,
        decided_by=approval.decided_by,
        decision=approval.decision,
        reason=approval.reason,
        decided_at=approval.decided_at,
        expires_at=approval.expires_at,
        created_at=approval.created_at,
        quote=ApprovalQuoteSummary(
            id=quote.id,
            provider=quote.provider,
            source_amount_minor=quote.source_amount_minor,
            source_currency=quote.source_currency,
            target_amount_minor=quote.target_amount_minor,
            target_currency=quote.target_currency,
            rate=quote.rate,
            mid_rate=quote.mid_rate,
            spread_bps=quote.spread_bps,
            fee_minor=quote.fee_minor,
            total_cost_minor=quote.total_cost_minor,
            estimated_arrival=quote.estimated_arrival,
            expires_at=quote.expires_at,
        ),
        validation_results=[
            ValidationResultOut(
                id=v.id,
                check_type=v.check_type,
                result=v.result,
                reason=v.reason,
                acknowledged_by=v.acknowledged_by,
                acknowledged_at=v.acknowledged_at,
                checked_at=v.checked_at,
            )
            for v in validations
        ],
    )


@router.post("/invoices/{invoice_id}/submit-for-approval", response_model=ApprovalDetailOut, status_code=201)
def submit_for_approval(
    invoice_id: uuid.UUID,
    body: SubmitForApprovalRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("maker", "admin")),
    db: Session = Depends(get_db),
) -> ApprovalDetailOut:
    settings = get_settings()
    invoice = db.execute(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.org_id == current_user.org_id)
    ).scalar_one_or_none()
    if invoice is None:
        raise NotFoundError("Invoice not found")

    if invoice.status not in ("VALIDATED", "QUOTED"):
        raise ValidationDomainError(
            f"Invoice must be VALIDATED or QUOTED before submitting for approval (current: {invoice.status})"
        )

    validations = (
        db.execute(select(ValidationResult).where(ValidationResult.invoice_id == invoice.id)).scalars().all()
    )
    if not validations:
        raise ValidationDomainError("Compliance validation must run before submitting for approval")
    if any(v.result == "fail" for v in validations):
        raise ValidationDomainError(
            "Cannot submit invoice with failed compliance checks", code="COMPLIANCE_FAILED"
        )

    quote = db.execute(
        select(FXQuote).where(
            FXQuote.id == body.quote_id,
            FXQuote.invoice_id == invoice.id,
            FXQuote.org_id == current_user.org_id,
        )
    ).scalar_one_or_none()
    if quote is None:
        raise NotFoundError("FX quote not found for this invoice")

    now = utc_now()
    if _ensure_utc(quote.expires_at) <= now:
        raise ValidationDomainError("Selected FX quote has expired; fetch fresh quotes", code="QUOTE_EXPIRED")

    # Expire any stale pending approvals on this invoice
    old_pending = (
        db.execute(
            select(Approval).where(
                Approval.invoice_id == invoice.id,
                Approval.decision == "pending",
            )
        )
        .scalars()
        .all()
    )
    for old in old_pending:
        old.decision = "expired"

    validate_invoice_transition(invoice.status, "PENDING_APPROVAL")
    invoice.selected_quote_id = quote.id
    invoice.status = "PENDING_APPROVAL"
    invoice.version += 1

    approval = Approval(
        org_id=current_user.org_id,
        invoice_id=invoice.id,
        quote_id=quote.id,
        requested_by=current_user.id,
        decision="pending",
        expires_at=min(
            _ensure_utc(quote.expires_at),
            now + timedelta(minutes=settings.APPROVAL_EXPIRY_MINUTES),
        ),
    )
    db.add(approval)
    db.flush()

    record_audit(
        db,
        org_id=current_user.org_id,
        actor_id=current_user.id,
        action="approval.requested",
        entity_type="approval",
        entity_id=approval.id,
        after_json={
            "invoice_id": str(invoice.id),
            "quote_id": str(quote.id),
            "provider": quote.provider,
            "total_cost_minor": quote.total_cost_minor,
        },
        ip=get_client_ip(request),
    )
    db.commit()
    db.refresh(approval)
    return _serialize_approval(db, approval)


@router.get("/approvals", response_model=list[ApprovalDetailOut])
def list_approvals(
    decision: str | None = None,
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ApprovalDetailOut]:
    stmt = select(Approval).where(Approval.org_id == current_user.org_id)
    if decision:
        stmt = stmt.where(Approval.decision == decision)
    approvals = db.execute(stmt.order_by(desc(Approval.created_at))).scalars().all()
    return [_serialize_approval(db, a) for a in approvals]


@router.post("/approvals/{approval_id}/approve", response_model=ApprovalDetailOut)
def approve_payment_request(
    approval_id: uuid.UUID,
    body: ApproveRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("checker", "admin")),
    db: Session = Depends(get_db),
) -> ApprovalDetailOut:
    approval = db.execute(
        select(Approval).where(Approval.id == approval_id, Approval.org_id == current_user.org_id)
    ).scalar_one_or_none()
    if approval is None:
        raise NotFoundError("Approval request not found")

    # Hard maker-checker separation of duties (APR-1)
    if approval.requested_by == current_user.id:
        raise ForbiddenError(
            "Maker and checker must be different users",
            code="MAKER_CHECKER_VIOLATION",
        )

    if approval.decision != "pending":
        raise ConflictError(f"Approval already decided ({approval.decision})", code="APPROVAL_ALREADY_DECIDED")

    now = utc_now()
    invoice = db.execute(select(Invoice).where(Invoice.id == approval.invoice_id)).scalar_one()
    quote = db.execute(select(FXQuote).where(FXQuote.id == approval.quote_id)).scalar_one()

    if _ensure_utc(approval.expires_at) <= now or _ensure_utc(quote.expires_at) <= now:
        approval.decision = "expired"
        validate_invoice_transition(invoice.status, "REJECTED")
        invoice.status = "REJECTED"
        invoice.version += 1
        db.commit()
        raise ValidationDomainError(
            "Approval or FX quote has expired; a new quote is required",
            code="APPROVAL_EXPIRED",
        )

    validations = (
        db.execute(select(ValidationResult).where(ValidationResult.invoice_id == invoice.id)).scalars().all()
    )
    if any(v.result == "fail" for v in validations):
        raise ValidationDomainError(
            "Cannot approve invoice with failed compliance checks", code="COMPLIANCE_FAILED"
        )

    warnings = [v for v in validations if v.result == "warn" and v.acknowledged_by is None]
    if warnings and not body.acknowledge_warnings:
        raise ValidationDomainError(
            "Compliance warnings require explicit checker acknowledgement (acknowledge_warnings=true)",
            code="WARNING_ACK_REQUIRED",
        )

    for w in warnings:
        w.acknowledged_by = current_user.id
        w.acknowledged_at = now

    approval.decision = "approved"
    approval.decided_by = current_user.id
    approval.decided_at = now
    approval.reason = body.reason

    validate_invoice_transition(invoice.status, "APPROVED")
    invoice.status = "APPROVED"
    invoice.version += 1

    record_audit(
        db,
        org_id=current_user.org_id,
        actor_id=current_user.id,
        action="approval.approved",
        entity_type="approval",
        entity_id=approval.id,
        before_json={"decision": "pending"},
        after_json={
            "decision": "approved",
            "invoice_id": str(invoice.id),
            "acknowledged_warnings": len(warnings),
        },
        ip=get_client_ip(request),
    )
    db.commit()
    db.refresh(approval)
    return _serialize_approval(db, approval)


@router.post("/approvals/{approval_id}/reject", response_model=ApprovalDetailOut)
def reject_payment_request(
    approval_id: uuid.UUID,
    body: RejectRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("checker", "admin")),
    db: Session = Depends(get_db),
) -> ApprovalDetailOut:
    approval = db.execute(
        select(Approval).where(Approval.id == approval_id, Approval.org_id == current_user.org_id)
    ).scalar_one_or_none()
    if approval is None:
        raise NotFoundError("Approval request not found")

    if approval.requested_by == current_user.id:
        raise ForbiddenError(
            "Maker and checker must be different users",
            code="MAKER_CHECKER_VIOLATION",
        )

    if approval.decision != "pending":
        raise ConflictError(f"Approval already decided ({approval.decision})", code="APPROVAL_ALREADY_DECIDED")

    now = utc_now()
    invoice = db.execute(select(Invoice).where(Invoice.id == approval.invoice_id)).scalar_one()

    approval.decision = "rejected"
    approval.decided_by = current_user.id
    approval.decided_at = now
    approval.reason = body.reason.strip()

    validate_invoice_transition(invoice.status, "REJECTED")
    invoice.status = "REJECTED"
    invoice.version += 1

    record_audit(
        db,
        org_id=current_user.org_id,
        actor_id=current_user.id,
        action="approval.rejected",
        entity_type="approval",
        entity_id=approval.id,
        before_json={"decision": "pending"},
        after_json={
            "decision": "rejected",
            "invoice_id": str(invoice.id),
            "reason": approval.reason,
        },
        ip=get_client_ip(request),
    )
    db.commit()
    db.refresh(approval)
    return _serialize_approval(db, approval)
