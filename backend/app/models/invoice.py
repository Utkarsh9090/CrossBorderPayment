import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, JSONVariant, OrgScopedMixin, utc_now


class Invoice(Base, OrgScopedMixin):
    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint(
            "org_id",
            "vendor_id",
            "invoice_number",
            "amount_minor",
            name="uq_invoice_org_vendor_num_amt",
        ),
    )

    vendor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("vendors.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    invoice_number: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    issue_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    amount_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="UPLOADED", index=True)

    file_key: Mapped[str] = mapped_column(String(512), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False, default="invoice")
    content_type: Mapped[str] = mapped_column(String(128), nullable=False, default="application/pdf")
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    extracted_vendor_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    extracted_bank_details_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    extraction_json: Mapped[dict[str, object] | None] = mapped_column(JSONVariant, nullable=True)
    confidence_json: Mapped[dict[str, float] | None] = mapped_column(JSONVariant, nullable=True)

    selected_quote_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class ValidationResult(Base, OrgScopedMixin):
    __tablename__ = "validation_results"

    invoice_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("invoices.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    check_type: Mapped[str] = mapped_column(String(64), nullable=False)
    result: Mapped[str] = mapped_column(String(16), nullable=False)  # pass, warn, fail
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class Approval(Base, OrgScopedMixin):
    __tablename__ = "approvals"
    __table_args__ = (
        CheckConstraint(
            "decided_by IS NULL OR decided_by != requested_by",
            name="ck_approvals_maker_not_checker",
        ),
    )

    invoice_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("invoices.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    quote_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("fx_quotes.id", ondelete="RESTRICT"),
        nullable=False,
    )
    requested_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    decision: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending"
    )  # pending, approved, rejected, expired
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
