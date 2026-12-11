import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field


class InvoicePatchRequest(BaseModel):
    vendor_id: uuid.UUID | None = None
    vendor_name: str | None = Field(default=None, max_length=255)
    invoice_number: str | None = Field(default=None, max_length=128)
    issue_date: date | None = None
    due_date: date | None = None
    amount_minor: int | None = Field(default=None, gt=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    iban_or_account: str | None = Field(default=None, max_length=64)
    swift_bic: str | None = Field(default=None, max_length=32)
    bank_name: str | None = Field(default=None, max_length=255)
    version: int | None = None


class ValidationResultOut(BaseModel):
    id: uuid.UUID
    check_type: str
    result: str
    reason: str
    acknowledged_by: uuid.UUID | None
    acknowledged_at: datetime | None
    checked_at: datetime


class InvoiceOut(BaseModel):
    id: uuid.UUID
    org_id: uuid.UUID
    vendor_id: uuid.UUID | None
    vendor_name: str | None
    invoice_number: str | None
    issue_date: date | None
    due_date: date | None
    amount_minor: int | None
    currency: str | None
    status: str
    file_name: str
    content_type: str
    file_sha256: str
    extracted_vendor_name: str | None
    extracted_bank_masked: dict[str, str | None] | None
    extraction_json: dict[str, Any] | None
    confidence_json: dict[str, float] | None
    selected_quote_id: uuid.UUID | None
    version: int
    created_at: datetime
    updated_at: datetime
    validation_results: list[ValidationResultOut] = Field(default_factory=list)
