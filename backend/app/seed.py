import hashlib
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import Base, SessionLocal, engine
from app.core.security import encrypt_sensitive, hash_password
from app.core.storage import get_storage
from app.models.base import utc_now
from app.models.invoice import Invoice
from app.models.org_user import Organization, User
from app.models.vendor import Vendor, VendorBankAccount
from app.modules.compliance import run_compliance_checks
from app.modules.invoices.service import run_invoice_extraction
from app.modules.ledger import ensure_org_ledger_accounts

DEMO_ORG_NAME = "Apex Precision Manufacturing Pvt Ltd"
DEMO_PASSWORD = "BorderPay!2026"


def _minimal_pdf_bytes(text_lines: list[str]) -> bytes:
    """Create a valid minimal single-page PDF containing readable text for extraction."""
    escaped = [line.replace("(", "\\(").replace(")", "\\)") for line in text_lines]
    y = 750
    text_ops = ["BT", "/F1 11 Tf"]
    for line in escaped:
        text_ops.append(f"1 0 0 1 50 {y} Tm ({line}) Tj")
        y -= 18
    text_ops.append("ET")
    stream_bytes = "\n".join(text_ops).encode("latin-1", errors="replace")

    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        f"4 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode() + stream_bytes + b"\nendstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_start = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode())
    out.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_start}\n%%EOF\n".encode())
    return bytes(out)


def seed_demo_data(db: Session | None = None) -> None:
    close_after = False
    if db is None:
        db = SessionLocal()
        close_after = True

    try:
        existing_org = db.execute(
            select(Organization).where(Organization.name == DEMO_ORG_NAME)
        ).scalar_one_or_none()
        if existing_org is not None:
            return

        settings = get_settings()
        org = Organization(
            name=DEMO_ORG_NAME,
            base_currency=settings.ORG_DEFAULT_BASE_CURRENCY,
            settings={"routing_strategy_default": "balanced"},
        )
        db.add(org)
        db.flush()

        users = [
            ("maker@borderpay.demo", "Aarav Sharma (Maker)", "maker"),
            ("checker@borderpay.demo", "Priya Nair (Checker)", "checker"),
            ("admin@borderpay.demo", "Vikram Mehta (CFO / Admin)", "admin"),
            ("auditor@borderpay.demo", "Rohan Kulkarni (Auditor)", "auditor"),
        ]
        for email, name, role in users:
            db.add(
                User(
                    org_id=org.id,
                    email=email,
                    full_name=name,
                    password_hash=hash_password(DEMO_PASSWORD),
                    role=role,
                    is_active=True,
                )
            )

        ensure_org_ledger_accounts(db, org.id, org.base_currency)

        vendors_data = [
            {
                "name": "EuroTech Components GmbH",
                "country": "DE",
                "tax_id": "DE298451209",
                "currency": "EUR",
                "iban": "DE89370400440532013000",
                "last4": "3000",
                "swift": "COBADEFFXXX",
                "bank": "Commerzbank AG",
            },
            {
                "name": "Thames Industrial Logistics Ltd",
                "country": "GB",
                "tax_id": "GB847291034",
                "currency": "GBP",
                "iban": "GB29NWBK60161331926819",
                "last4": "6819",
                "swift": "NWBKGB2LXXX",
                "bank": "NatWest Bank Plc",
            },
            {
                "name": "Pacific Cloud Robotics Inc",
                "country": "US",
                "tax_id": "US-94-3829102",
                "currency": "USD",
                "iban": "41008293019283",
                "last4": "9283",
                "swift": "CHASUS33XXX",
                "bank": "JPMorgan Chase Bank N.A.",
            },
        ]

        for v in vendors_data:
            vendor = Vendor(
                org_id=org.id,
                name=v["name"],
                country=v["country"],
                tax_id=v["tax_id"],
                default_currency=v["currency"],
                status="active",
            )
            db.add(vendor)
            db.flush()
            db.add(
                VendorBankAccount(
                    org_id=org.id,
                    vendor_id=vendor.id,
                    iban_or_account_encrypted=encrypt_sensitive(v["iban"]),
                    account_last4=v["last4"],
                    swift_bic=v["swift"],
                    bank_name=v["bank"],
                    currency=v["currency"],
                    verified_at=utc_now(),
                    is_active=True,
                )
            )

        db.commit()

        # Seed two sample PDF invoices so the UI has immediate demo data
        storage = get_storage()
        sample_pdfs = [
            (
                "EuroTech_INV-2026-101.pdf",
                [
                    "INVOICE",
                    "Vendor: EuroTech Components GmbH",
                    "Country: DE",
                    "Tax ID: DE298451209",
                    "Invoice Number: INV-2026-101",
                    "Issue Date: 2026-12-01",
                    "Due Date: 2026-12-30",
                    "Total Due: EUR 2450.00",
                    "IBAN: DE89370400440532013000",
                    "SWIFT: COBADEFFXXX",
                    "Bank Name: Commerzbank AG",
                ],
            ),
            (
                "Thames_INV-2026-202.pdf",
                [
                    "INVOICE",
                    "Vendor: Thames Industrial Logistics Ltd",
                    "Country: GB",
                    "Tax ID: GB847291034",
                    "Invoice Number: INV-2026-202",
                    "Issue Date: 2026-12-03",
                    "Due Date: 2026-12-28",
                    "Total Due: GBP 1800.00",
                    "IBAN: GB29NWBK60161331926819",
                    "SWIFT: NWBKGB2LXXX",
                    "Bank Name: NatWest Bank Plc",
                ],
            ),
        ]

        for filename, lines in sample_pdfs:
            pdf_bytes = _minimal_pdf_bytes(lines)
            inv_id = uuid.uuid4()
            file_key = f"{org.id}/invoices/{inv_id}/{filename}"
            storage.put_bytes(file_key, pdf_bytes, "application/pdf")
            inv = Invoice(
                id=inv_id,
                org_id=org.id,
                status="UPLOADED",
                file_key=file_key,
                file_name=filename,
                content_type="application/pdf",
                file_sha256=hashlib.sha256(pdf_bytes).hexdigest(),
            )
            db.add(inv)
            db.commit()
            inv = run_invoice_extraction(db, inv.id)
            run_compliance_checks(db, invoice=inv, actor_id=None)
            db.commit()
    finally:
        if close_after:
            db.close()


if __name__ == "__main__":
    Base.metadata.create_all(bind=engine)
    seed_demo_data()
    print("BorderPay demo data seeded.")
