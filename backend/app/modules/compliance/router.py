import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import NotFoundError
from app.core.security import decrypt_sensitive
from app.models.base import utc_now
from app.models.invoice import Invoice, ValidationResult
from app.models.vendor import Vendor
from app.modules.audit import record_audit
from app.modules.auth.dependencies import CurrentUser, get_client_ip, require_roles
from app.modules.compliance.sanctions import get_sanctions_provider
from app.modules.invoices.schemas import InvoiceOut
from app.modules.invoices.service import get_decrypted_invoice_bank_details, serialize_invoice
from app.modules.invoices.state_machine import validate_invoice_transition
from app.modules.vendors.validation import normalize_account, validate_bank_details_for_country

router = APIRouter(prefix="/invoices", tags=["compliance"])


def run_compliance_checks(
    db: Session,
    *,
    invoice: Invoice,
    actor_id: uuid.UUID | None,
    ip: str | None = None,
) -> list[ValidationResult]:
    settings = get_settings()
    now = utc_now()

    # Clear prior validation results for this invoice before re-running
    db.execute(delete(ValidationResult).where(ValidationResult.invoice_id == invoice.id))
    db.flush()

    results: list[ValidationResult] = []
    vendor: Vendor | None = None
    if invoice.vendor_id:
        vendor = db.execute(
            select(Vendor)
            .options(selectinload(Vendor.bank_accounts))
            .where(Vendor.id == invoice.vendor_id, Vendor.org_id == invoice.org_id)
        ).scalar_one_or_none()

    # 1. Required fields & supported payout currency
    missing: list[str] = []
    if vendor is None:
        missing.append("vendor")
    if not invoice.invoice_number:
        missing.append("invoice_number")
    if not invoice.amount_minor or invoice.amount_minor <= 0:
        missing.append("amount")
    if not invoice.currency:
        missing.append("currency")

    if missing:
        results.append(
            ValidationResult(
                org_id=invoice.org_id,
                invoice_id=invoice.id,
                check_type="required_fields",
                result="fail",
                reason=f"Missing required invoice fields: {', '.join(missing)}",
                checked_at=now,
            )
        )
    elif invoice.currency not in settings.SUPPORTED_PAYOUT_CURRENCIES:
        supported = ", ".join(settings.SUPPORTED_PAYOUT_CURRENCIES)
        results.append(
            ValidationResult(
                org_id=invoice.org_id,
                invoice_id=invoice.id,
                check_type="required_fields",
                result="fail",
                reason=f"Unsupported payout currency '{invoice.currency}'; supported: {supported}",
                checked_at=now,
            )
        )
    else:
        results.append(
            ValidationResult(
                org_id=invoice.org_id,
                invoice_id=invoice.id,
                check_type="required_fields",
                result="pass",
                reason="All required invoice fields and payout currency are valid",
                checked_at=now,
            )
        )

    # 2. Duplicate invoice check (by file_sha256 OR vendor + invoice_number + amount_minor)
    dup_by_hash = db.execute(
        select(Invoice.id).where(
            Invoice.org_id == invoice.org_id,
            Invoice.file_sha256 == invoice.file_sha256,
            Invoice.id != invoice.id,
        )
    ).first()

    dup_by_meta = None
    if invoice.vendor_id and invoice.invoice_number and invoice.amount_minor is not None:
        dup_by_meta = db.execute(
            select(Invoice.id).where(
                Invoice.org_id == invoice.org_id,
                Invoice.vendor_id == invoice.vendor_id,
                Invoice.invoice_number == invoice.invoice_number,
                Invoice.amount_minor == invoice.amount_minor,
                Invoice.id != invoice.id,
            )
        ).first()

    if dup_by_hash or dup_by_meta:
        reason = (
            "Duplicate invoice file hash detected"
            if dup_by_hash
            else "Duplicate invoice detected for same vendor, invoice number, and amount"
        )
        results.append(
            ValidationResult(
                org_id=invoice.org_id,
                invoice_id=invoice.id,
                check_type="duplicate_invoice",
                result="fail",
                reason=reason,
                checked_at=now,
            )
        )
    else:
        results.append(
            ValidationResult(
                org_id=invoice.org_id,
                invoice_id=invoice.id,
                check_type="duplicate_invoice",
                result="pass",
                reason="No duplicate invoice found by file hash or metadata",
                checked_at=now,
            )
        )

    # 3. Bank detail format & IBAN/SWIFT validation
    active_bank = None
    if vendor is not None:
        active_bank = next((ba for ba in vendor.bank_accounts if ba.is_active), None)

    extracted_bank = get_decrypted_invoice_bank_details(invoice)
    ext_acct = normalize_account(extracted_bank.get("iban_or_account") or "")
    ext_swift = normalize_account(extracted_bank.get("swift_bic") or "")

    if vendor is None or active_bank is None:
        results.append(
            ValidationResult(
                org_id=invoice.org_id,
                invoice_id=invoice.id,
                check_type="bank_details_format",
                result="fail",
                reason="Matched vendor has no active verified bank account on file",
                checked_at=now,
            )
        )
    else:
        vendor_acct = normalize_account(decrypt_sensitive(active_bank.iban_or_account_encrypted))
        ok, msg = validate_bank_details_for_country(
            country=vendor.country,
            iban_or_account=vendor_acct,
            swift_bic=active_bank.swift_bic,
        )
        results.append(
            ValidationResult(
                org_id=invoice.org_id,
                invoice_id=invoice.id,
                check_type="bank_details_format",
                result="pass" if ok else "fail",
                reason=msg,
                checked_at=now,
            )
        )

        # 4. Changed bank details fraud check (VEN-3)
        if ext_acct and ext_acct != vendor_acct:
            results.append(
                ValidationResult(
                    org_id=invoice.org_id,
                    invoice_id=invoice.id,
                    check_type="vendor_bank_mismatch",
                    result="warn",
                    reason=(
                        "Invoice bank account/IBAN differs from the vendor's verified bank account "
                        "on file (potential invoice fraud). Explicit checker acknowledgement required."
                    ),
                    checked_at=now,
                )
            )
        elif ext_swift and ext_swift != normalize_account(active_bank.swift_bic):
            results.append(
                ValidationResult(
                    org_id=invoice.org_id,
                    invoice_id=invoice.id,
                    check_type="vendor_bank_mismatch",
                    result="warn",
                    reason=(
                        "Invoice SWIFT/BIC differs from vendor's bank account on file. "
                        "Explicit checker acknowledgement required."
                    ),
                    checked_at=now,
                )
            )
        else:
            results.append(
                ValidationResult(
                    org_id=invoice.org_id,
                    invoice_id=invoice.id,
                    check_type="vendor_bank_mismatch",
                    result="pass",
                    reason="Invoice bank details match verified vendor bank account on file",
                    checked_at=now,
                )
            )

    # 5. Sanctions screening (CMP-2)
    sanctions_provider = get_sanctions_provider()
    screen_name = vendor.name if vendor else (invoice.extracted_vendor_name or "Unknown")
    screen_country = vendor.country if vendor else "XX"
    s_result, s_reason = sanctions_provider.screen(screen_name, screen_country)
    results.append(
        ValidationResult(
            org_id=invoice.org_id,
            invoice_id=invoice.id,
            check_type="sanctions_screening",
            result=s_result,
            reason=s_reason,
            checked_at=now,
        )
    )

    for row in results:
        db.add(row)

    has_fail = any(r.result == "fail" for r in results)
    target_status = "NEEDS_REVIEW" if has_fail else "VALIDATED"
    if invoice.status != target_status:
        validate_invoice_transition(invoice.status, target_status)
        invoice.status = target_status
    invoice.version += 1

    record_audit(
        db,
        org_id=invoice.org_id,
        actor_id=actor_id,
        action="invoice.validated",
        entity_type="invoice",
        entity_id=invoice.id,
        after_json={
            "status": invoice.status,
            "checks": [{"type": r.check_type, "result": r.result} for r in results],
        },
        ip=ip,
    )
    db.flush()
    return results


@router.post("/{invoice_id}/validate", response_model=InvoiceOut)
def validate_invoice_endpoint(
    invoice_id: uuid.UUID,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("maker", "admin")),
    db: Session = Depends(get_db),
) -> InvoiceOut:
    invoice = db.execute(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.org_id == current_user.org_id)
    ).scalar_one_or_none()
    if invoice is None:
        raise NotFoundError("Invoice not found")

    results = run_compliance_checks(
        db,
        invoice=invoice,
        actor_id=current_user.id,
        ip=get_client_ip(request),
    )
    db.commit()
    db.refresh(invoice)
    return serialize_invoice(db, invoice, results)
