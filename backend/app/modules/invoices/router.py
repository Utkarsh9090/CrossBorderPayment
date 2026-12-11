import hashlib
import json
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, File, Request, Response, UploadFile
from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import SessionLocal, get_db
from app.core.errors import ConflictError, NotFoundError, ValidationDomainError
from app.core.security import encrypt_sensitive
from app.core.storage import get_storage
from app.models.invoice import Invoice, ValidationResult
from app.models.vendor import Vendor
from app.modules.audit import record_audit
from app.modules.auth.dependencies import CurrentUser, get_client_ip, get_current_user, require_roles
from app.modules.invoices.schemas import InvoiceOut, InvoicePatchRequest
from app.modules.invoices.service import (
    detect_file_type,
    get_decrypted_invoice_bank_details,
    run_invoice_extraction,
    serialize_invoice,
)
from app.modules.invoices.state_machine import validate_invoice_transition
from app.modules.vendors.validation import normalize_account

router = APIRouter(prefix="/invoices", tags=["invoices"])

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


def _background_extract_task(invoice_id: uuid.UUID) -> None:
    db = SessionLocal()
    try:
        run_invoice_extraction(db, invoice_id)
    finally:
        db.close()


@router.post("", response_model=InvoiceOut, status_code=201)
async def upload_invoice(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    current_user: CurrentUser = Depends(require_roles("maker", "admin")),
    db: Session = Depends(get_db),
) -> InvoiceOut:
    data = await file.read()
    if not data:
        raise ValidationDomainError("Uploaded file is empty", code="EMPTY_FILE")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValidationDomainError("File exceeds 10 MB limit", code="FILE_TOO_LARGE")

    detected_type = detect_file_type(data)
    if detected_type is None:
        raise ValidationDomainError(
            "Unsupported file content; only PDF, PNG, or JPG are allowed",
            code="UNSUPPORTED_FILE_TYPE",
        )

    sha256_hex = hashlib.sha256(data).hexdigest()
    invoice_id = uuid.uuid4()
    safe_name = (file.filename or "invoice").replace("/", "_").replace("\\", "_")[:120]
    file_key = f"{current_user.org_id}/invoices/{invoice_id}/{safe_name}"

    storage = get_storage()
    storage.put_bytes(file_key, data, detected_type)

    invoice = Invoice(
        id=invoice_id,
        org_id=current_user.org_id,
        status="UPLOADED",
        file_key=file_key,
        file_name=safe_name,
        content_type=detected_type,
        file_sha256=sha256_hex,
    )
    db.add(invoice)
    db.flush()

    record_audit(
        db,
        org_id=current_user.org_id,
        actor_id=current_user.id,
        action="invoice.uploaded",
        entity_type="invoice",
        entity_id=invoice.id,
        after_json={
            "file_name": safe_name,
            "content_type": detected_type,
            "file_sha256": sha256_hex,
        },
        ip=get_client_ip(request),
    )
    db.commit()
    db.refresh(invoice)

    settings = get_settings()
    if settings.USE_CELERY:
        from app.workers.tasks import extract_invoice_task

        extract_invoice_task.delay(str(invoice.id))
    else:
        # Run immediately in-process during local dev/tests so extraction is ready cleanly
        invoice = run_invoice_extraction(db, invoice.id)

    validations = (
        db.execute(select(ValidationResult).where(ValidationResult.invoice_id == invoice.id)).scalars().all()
    )
    return serialize_invoice(db, invoice, list(validations))


@router.get("", response_model=list[InvoiceOut])
def list_invoices(
    status: str | None = None,
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[InvoiceOut]:
    stmt = select(Invoice).where(Invoice.org_id == current_user.org_id)
    if status:
        stmt = stmt.where(Invoice.status == status)
    invoices = db.execute(stmt.order_by(desc(Invoice.created_at))).scalars().all()
    return [serialize_invoice(db, inv) for inv in invoices]


@router.get("/{invoice_id}", response_model=InvoiceOut)
def get_invoice(
    invoice_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InvoiceOut:
    invoice = db.execute(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.org_id == current_user.org_id)
    ).scalar_one_or_none()
    if invoice is None:
        raise NotFoundError("Invoice not found")
    validations = (
        db.execute(
            select(ValidationResult)
            .where(ValidationResult.invoice_id == invoice.id)
            .order_by(ValidationResult.checked_at.desc())
        )
        .scalars()
        .all()
    )
    return serialize_invoice(db, invoice, list(validations))


@router.get("/{invoice_id}/file")
def get_invoice_file(
    invoice_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    invoice = db.execute(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.org_id == current_user.org_id)
    ).scalar_one_or_none()
    if invoice is None:
        raise NotFoundError("Invoice not found")
    storage = get_storage()
    data = storage.get_bytes(invoice.file_key)
    return Response(
        content=data,
        media_type=invoice.content_type,
        headers={
            "Content-Disposition": f'inline; filename="{invoice.file_name}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.patch("/{invoice_id}", response_model=InvoiceOut)
def patch_invoice(
    invoice_id: uuid.UUID,
    body: InvoicePatchRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("maker", "admin")),
    db: Session = Depends(get_db),
) -> InvoiceOut:
    invoice = db.execute(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.org_id == current_user.org_id)
    ).scalar_one_or_none()
    if invoice is None:
        raise NotFoundError("Invoice not found")

    if body.version is not None and body.version != invoice.version:
        raise ConflictError(
            f"Stale invoice version {body.version}; current version is {invoice.version}",
            code="STALE_VERSION",
        )

    before = {
        "vendor_id": str(invoice.vendor_id) if invoice.vendor_id else None,
        "invoice_number": invoice.invoice_number,
        "amount_minor": invoice.amount_minor,
        "currency": invoice.currency,
        "status": invoice.status,
    }

    if body.vendor_id is not None:
        vendor = db.execute(
            select(Vendor).where(Vendor.id == body.vendor_id, Vendor.org_id == current_user.org_id)
        ).scalar_one_or_none()
        if vendor is None:
            raise NotFoundError("Vendor not found in organization")
        invoice.vendor_id = vendor.id
    if body.vendor_name is not None:
        invoice.extracted_vendor_name = body.vendor_name.strip()
    if body.invoice_number is not None:
        invoice.invoice_number = body.invoice_number.strip()
    if body.issue_date is not None:
        invoice.issue_date = body.issue_date
    if body.due_date is not None:
        invoice.due_date = body.due_date
    if body.amount_minor is not None:
        invoice.amount_minor = body.amount_minor
    if body.currency is not None:
        invoice.currency = body.currency.upper()

    if any(x is not None for x in (body.iban_or_account, body.swift_bic, body.bank_name)):
        current_bank = get_decrypted_invoice_bank_details(invoice)
        if body.iban_or_account is not None:
            current_bank["iban_or_account"] = normalize_account(body.iban_or_account)
        if body.swift_bic is not None:
            current_bank["swift_bic"] = normalize_account(body.swift_bic)
        if body.bank_name is not None:
            current_bank["bank_name"] = body.bank_name.strip()
        invoice.extracted_bank_details_encrypted = encrypt_sensitive(json.dumps(current_bank))

    if invoice.status in ("REJECTED", "PAYMENT_FAILED", "VALIDATED", "QUOTED"):
        validate_invoice_transition(invoice.status, "NEEDS_REVIEW")
        invoice.status = "NEEDS_REVIEW"

    invoice.version += 1

    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            "Duplicate invoice detected for this vendor, invoice number, and amount",
            code="DUPLICATE_INVOICE",
        ) from exc

    record_audit(
        db,
        org_id=current_user.org_id,
        actor_id=current_user.id,
        action="invoice.updated",
        entity_type="invoice",
        entity_id=invoice.id,
        before_json=before,
        after_json={
            "vendor_id": str(invoice.vendor_id) if invoice.vendor_id else None,
            "invoice_number": invoice.invoice_number,
            "amount_minor": invoice.amount_minor,
            "currency": invoice.currency,
            "status": invoice.status,
            "version": invoice.version,
        },
        ip=get_client_ip(request),
    )
    db.commit()
    db.refresh(invoice)
    validations = (
        db.execute(select(ValidationResult).where(ValidationResult.invoice_id == invoice.id)).scalars().all()
    )
    return serialize_invoice(db, invoice, list(validations))
