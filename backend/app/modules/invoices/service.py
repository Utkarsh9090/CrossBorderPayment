import json
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import decrypt_sensitive, encrypt_sensitive, mask_account
from app.core.storage import get_storage
from app.models.invoice import Invoice
from app.models.vendor import Vendor
from app.modules.audit import record_audit
from app.modules.invoices.extractor import (
    extract_invoice_fields,
    parse_decimal_to_minor,
    parse_iso_date,
)
from app.modules.invoices.schemas import InvoiceOut, ValidationResultOut
from app.modules.invoices.state_machine import validate_invoice_transition
from app.modules.vendors import match_vendor

logger = get_logger(__name__)


def detect_file_type(data: bytes) -> str | None:
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def mask_extracted_bank_details(encrypted_blob: str | None) -> dict[str, str | None] | None:
    if not encrypted_blob:
        return None
    try:
        raw = json.loads(decrypt_sensitive(encrypted_blob))
    except Exception:
        return None
    return {
        "iban_or_account_masked": mask_account(raw.get("iban_or_account")),
        "swift_bic": raw.get("swift_bic"),
        "bank_name": raw.get("bank_name"),
    }


def get_decrypted_invoice_bank_details(invoice: Invoice) -> dict[str, str | None]:
    if not invoice.extracted_bank_details_encrypted:
        return {}
    try:
        data = json.loads(decrypt_sensitive(invoice.extracted_bank_details_encrypted))
        return dict(data)
    except Exception:
        return {}


def serialize_invoice(db: Session, invoice: Invoice, validations: list | None = None) -> InvoiceOut:
    vendor_name = None
    if invoice.vendor_id:
        vendor = db.execute(select(Vendor).where(Vendor.id == invoice.vendor_id)).scalar_one_or_none()
        vendor_name = vendor.name if vendor else None

    val_items: list[ValidationResultOut] = []
    if validations is not None:
        val_items = [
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
        ]

    # Mask any raw bank numbers inside extraction_json before sending to API clients
    safe_extraction = dict(invoice.extraction_json) if invoice.extraction_json else None
    raw_bd = safe_extraction.get("bank_details") if safe_extraction else None
    if safe_extraction is not None and isinstance(raw_bd, dict):
        bd = dict(raw_bd)
        if bd.get("iban_or_account"):
            bd["iban_or_account"] = mask_account(str(bd["iban_or_account"]))
        safe_extraction["bank_details"] = bd

    return InvoiceOut(
        id=invoice.id,
        org_id=invoice.org_id,
        vendor_id=invoice.vendor_id,
        vendor_name=vendor_name,
        invoice_number=invoice.invoice_number,
        issue_date=invoice.issue_date,
        due_date=invoice.due_date,
        amount_minor=invoice.amount_minor,
        currency=invoice.currency,
        status=invoice.status,
        file_name=invoice.file_name,
        content_type=invoice.content_type,
        file_sha256=invoice.file_sha256,
        extracted_vendor_name=invoice.extracted_vendor_name,
        extracted_bank_masked=mask_extracted_bank_details(invoice.extracted_bank_details_encrypted),
        extraction_json=safe_extraction,
        confidence_json=invoice.confidence_json,
        selected_quote_id=invoice.selected_quote_id,
        version=invoice.version,
        created_at=invoice.created_at,
        updated_at=invoice.updated_at,
        validation_results=val_items,
    )


def run_invoice_extraction(db: Session, invoice_id: uuid.UUID) -> Invoice:
    settings = get_settings()
    invoice = db.execute(select(Invoice).where(Invoice.id == invoice_id)).scalar_one()

    if invoice.status == "UPLOADED":
        validate_invoice_transition(invoice.status, "EXTRACTING")
        invoice.status = "EXTRACTING"
        db.flush()

    storage = get_storage()
    data = storage.get_bytes(invoice.file_key)
    extracted = extract_invoice_fields(data, invoice.content_type, invoice.file_name)

    invoice.extracted_vendor_name = extracted.vendor_name
    invoice.invoice_number = extracted.invoice_number or invoice.invoice_number
    invoice.issue_date = parse_iso_date(extracted.issue_date) or invoice.issue_date
    invoice.due_date = parse_iso_date(extracted.due_date) or invoice.due_date
    parsed_amt = parse_decimal_to_minor(extracted.total_amount_decimal)
    if parsed_amt is not None:
        invoice.amount_minor = parsed_amt
    if extracted.currency:
        invoice.currency = extracted.currency.upper()

    bank_dict = {
        "iban_or_account": extracted.bank_details.iban_or_account,
        "swift_bic": extracted.bank_details.swift_bic,
        "bank_name": extracted.bank_details.bank_name,
    }
    invoice.extracted_bank_details_encrypted = encrypt_sensitive(json.dumps(bank_dict))
    invoice.extraction_json = extracted.model_dump()
    invoice.confidence_json = extracted.confidence

    matched = match_vendor(
        db,
        org_id=invoice.org_id,
        vendor_name=extracted.vendor_name,
        tax_id=extracted.vendor_tax_id,
    )
    duplicate_detected = False
    if matched is not None:
        existing_dup = None
        if invoice.invoice_number and invoice.amount_minor is not None:
            existing_dup = db.execute(
                select(Invoice.id).where(
                    Invoice.org_id == invoice.org_id,
                    Invoice.vendor_id == matched.id,
                    Invoice.invoice_number == invoice.invoice_number,
                    Invoice.amount_minor == invoice.amount_minor,
                    Invoice.id != invoice.id,
                )
            ).first()
        if existing_dup is not None:
            duplicate_detected = True
        else:
            invoice.vendor_id = matched.id

    threshold = settings.EXTRACTION_CONFIDENCE_THRESHOLD
    low_conf = any(score < threshold for score in extracted.confidence.values())
    missing_core = any(
        val is None
        for val in (
            invoice.vendor_id,
            invoice.invoice_number,
            invoice.amount_minor,
            invoice.currency,
        )
    )

    next_status = "NEEDS_REVIEW" if (low_conf or missing_core or duplicate_detected) else "VALIDATED"
    validate_invoice_transition(invoice.status, next_status)
    invoice.status = next_status
    invoice.version += 1

    record_audit(
        db,
        org_id=invoice.org_id,
        actor_id=None,
        action="invoice.extracted",
        entity_type="invoice",
        entity_id=invoice.id,
        after_json={
            "status": invoice.status,
            "invoice_number": invoice.invoice_number,
            "amount_minor": invoice.amount_minor,
            "currency": invoice.currency,
            "vendor_id": str(invoice.vendor_id) if invoice.vendor_id else None,
        },
    )
    db.commit()
    db.refresh(invoice)
    return invoice
