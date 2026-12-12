import uuid
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AppError, NotFoundError, ValidationDomainError
from app.core.logging import get_logger
from app.models.invoice import Invoice, ValidationResult
from app.models.org_user import Organization
from app.models.payment import FXQuote
from app.modules.audit import record_audit
from app.modules.auth.dependencies import CurrentUser, get_client_ip, require_roles
from app.modules.fx.adapters import get_all_adapters
from app.modules.fx.routing import RoutingStrategy, rank_quotes
from app.modules.invoices.state_machine import validate_invoice_transition

logger = get_logger(__name__)
router = APIRouter(prefix="/invoices", tags=["fx"])

# Baseline traditional bank FX markup (3.5% = 350 bps + INR 1,500 wire fee) for savings display
BASELINE_BANK_SPREAD_FACTOR = Decimal("1.035")
BASELINE_BANK_FEE_MINOR = 150000


class FXQuoteOut(BaseModel):
    id: uuid.UUID
    invoice_id: uuid.UUID
    provider: str
    provider_quote_id: str | None
    source_amount_minor: int
    source_currency: str
    target_amount_minor: int
    target_currency: str
    rate: Decimal
    mid_rate: Decimal
    spread_bps: int
    fee_minor: int
    total_cost_minor: int
    baseline_bank_cost_minor: int
    savings_vs_bank_minor: int
    estimated_arrival_hours: int
    estimated_arrival: datetime
    expires_at: datetime
    recommended: bool
    recommendation_reason: str


@router.post("/{invoice_id}/quotes", response_model=list[FXQuoteOut])
def fetch_invoice_quotes(
    invoice_id: uuid.UUID,
    request: Request,
    strategy: RoutingStrategy = Query(default="balanced"),
    current_user: CurrentUser = Depends(require_roles("maker", "admin")),
    db: Session = Depends(get_db),
) -> list[FXQuoteOut]:
    invoice = db.execute(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.org_id == current_user.org_id)
    ).scalar_one_or_none()
    if invoice is None:
        raise NotFoundError("Invoice not found")

    if invoice.status not in ("VALIDATED", "QUOTED", "REJECTED"):
        raise ValidationDomainError(
            f"Invoice must be VALIDATED before fetching quotes (current: {invoice.status})"
        )

    if not invoice.amount_minor or not invoice.currency:
        raise ValidationDomainError("Invoice amount and currency are required before quoting")

    validations = (
        db.execute(select(ValidationResult).where(ValidationResult.invoice_id == invoice.id)).scalars().all()
    )
    if any(v.result == "fail" for v in validations):
        raise ValidationDomainError(
            "Cannot fetch FX quotes while invoice has failed compliance checks",
            code="COMPLIANCE_FAILED",
        )

    org = db.execute(select(Organization).where(Organization.id == current_user.org_id)).scalar_one()
    source_currency = org.base_currency

    created_quotes: list[FXQuote] = []
    for adapter in get_all_adapters():
        try:
            q = adapter.get_quote(
                source_currency=source_currency,
                target_currency=invoice.currency,
                target_amount_minor=invoice.amount_minor,
            )
            row = FXQuote(
                org_id=current_user.org_id,
                invoice_id=invoice.id,
                provider=q.provider,
                provider_quote_id=q.provider_quote_id,
                source_amount_minor=q.source_amount_minor,
                source_currency=q.source_currency,
                target_amount_minor=q.target_amount_minor,
                target_currency=q.target_currency,
                rate=q.rate,
                mid_rate=q.mid_rate,
                spread_bps=q.spread_bps,
                fee_minor=q.fee_minor,
                total_cost_minor=q.total_cost_minor,
                estimated_arrival_hours=q.estimated_arrival_hours,
                estimated_arrival=q.estimated_arrival,
                expires_at=q.expires_at,
                raw_response=q.raw_response,
            )
            db.add(row)
            created_quotes.append(row)
        except Exception as exc:
            logger.warning("provider_quote_failed", provider=adapter.name, error=str(exc))

    if not created_quotes:
        raise AppError("ALL_PROVIDERS_UNAVAILABLE", "No FX providers returned a quote", status_code=503)

    db.flush()
    if invoice.status != "QUOTED":
        validate_invoice_transition(invoice.status, "QUOTED")
        invoice.status = "QUOTED"
        invoice.version += 1

    ranked = rank_quotes(created_quotes, strategy=strategy)
    record_audit(
        db,
        org_id=current_user.org_id,
        actor_id=current_user.id,
        action="fx.quotes_fetched",
        entity_type="invoice",
        entity_id=invoice.id,
        after_json={
            "strategy": strategy,
            "providers": [q.provider for q, _ in ranked],
            "recommended": ranked[0][0].provider,
        },
        ip=get_client_ip(request),
    )
    db.commit()

    out: list[FXQuoteOut] = []
    for idx, (quote_row, reason) in enumerate(ranked):
        # Baseline bank cost using mid_rate + 3.5% spread + INR 1,500 wire fee
        mid_inr_per_target = (Decimal("1") / quote_row.mid_rate) if quote_row.mid_rate else Decimal("85")
        baseline_source = int(
            (Decimal(quote_row.target_amount_minor) * mid_inr_per_target * BASELINE_BANK_SPREAD_FACTOR).quantize(
                Decimal("1")
            )
        )
        baseline_total = baseline_source + BASELINE_BANK_FEE_MINOR
        out.append(
            FXQuoteOut(
                id=quote_row.id,
                invoice_id=quote_row.invoice_id,
                provider=quote_row.provider,
                provider_quote_id=quote_row.provider_quote_id,
                source_amount_minor=quote_row.source_amount_minor,
                source_currency=quote_row.source_currency,
                target_amount_minor=quote_row.target_amount_minor,
                target_currency=quote_row.target_currency,
                rate=quote_row.rate,
                mid_rate=quote_row.mid_rate,
                spread_bps=quote_row.spread_bps,
                fee_minor=quote_row.fee_minor,
                total_cost_minor=quote_row.total_cost_minor,
                baseline_bank_cost_minor=baseline_total,
                savings_vs_bank_minor=max(0, baseline_total - quote_row.total_cost_minor),
                estimated_arrival_hours=quote_row.estimated_arrival_hours,
                estimated_arrival=quote_row.estimated_arrival,
                expires_at=quote_row.expires_at,
                recommended=(idx == 0),
                recommendation_reason=reason,
            )
        )
    return out
