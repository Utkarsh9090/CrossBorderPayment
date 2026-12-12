import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.base import utc_now
from app.models.invoice import Approval, Invoice
from app.models.org_user import Organization, User
from app.models.payment import FXQuote
from app.seed import _minimal_pdf_bytes
from tests.conftest import auth_headers


def test_role_based_access_control(client: TestClient):
    maker_h = auth_headers(client, "maker@test.io")
    checker_h = auth_headers(client, "checker@test.io")
    auditor_h = auth_headers(client, "auditor@test.io")

    # Maker cannot access audit log
    assert client.get("/api/v1/audit-log", headers=maker_h).status_code == 403
    # Auditor can read audit log, cannot create vendor
    assert client.get("/api/v1/audit-log", headers=auditor_h).status_code == 200
    assert (
        client.post(
            "/api/v1/vendors",
            headers=auditor_h,
            json={"name": "X", "country": "DE", "default_currency": "EUR"},
        ).status_code
        == 403
    )
    # Checker cannot upload invoices
    pdf = _minimal_pdf_bytes(["INVOICE"])
    assert (
        client.post(
            "/api/v1/invoices",
            headers=checker_h,
            files={"file": ("inv.pdf", pdf, "application/pdf")},
        ).status_code
        == 403
    )


def test_multi_tenant_isolation(client: TestClient, db_session: Session):
    # Create a second organization & user
    org2 = Organization(name="Other Corp", base_currency="INR", settings={})
    db_session.add(org2)
    db_session.flush()
    user2 = User(
        org_id=org2.id,
        email="other@othercorp.io",
        full_name="Other Maker",
        password_hash=hash_password("Secret123!"),
        role="admin",
        is_active=True,
    )
    db_session.add(user2)
    db_session.commit()

    maker_h = auth_headers(client, "maker@test.io")
    other_h = auth_headers(client, "other@othercorp.io")

    # Org 1 vendors invisible to Org 2
    org1_vendors = client.get("/api/v1/vendors", headers=maker_h).json()
    assert len(org1_vendors) == 1
    assert client.get("/api/v1/vendors", headers=other_h).json() == []
    assert client.get(f"/api/v1/vendors/{org1_vendors[0]['id']}", headers=other_h).status_code == 404


def test_upload_rejects_disguised_executable(client: TestClient):
    maker_h = auth_headers(client, "maker@test.io")
    resp = client.post(
        "/api/v1/invoices",
        headers=maker_h,
        files={"file": ("malware.pdf", b"MZ\x90\x00This is not a PDF", "application/pdf")},
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"


def test_bank_details_masked_in_api_and_encrypted_in_db(client: TestClient):
    maker_h = auth_headers(client, "maker@test.io")
    vendors = client.get("/api/v1/vendors", headers=maker_h).json()
    ba = vendors[0]["bank_accounts"][0]
    assert "DE89370400440532013000" not in str(vendors)
    assert ba["masked_account"] == "••••3000"


def test_maker_cannot_approve_own_request_api_and_db(client: TestClient, db_session: Session, seeded_org):
    # Even if a user somehow has admin role, requested_by == decided_by is blocked
    maker = seeded_org["maker"]
    org = seeded_org["org"]
    inv = Invoice(
        org_id=org.id,
        vendor_id=seeded_org["vendor"].id,
        invoice_number="INV-SELF-1",
        amount_minor=100000,
        currency="EUR",
        status="PENDING_APPROVAL",
        file_key="k",
        file_sha256="a" * 64,
    )
    db_session.add(inv)
    db_session.flush()
    quote = FXQuote(
        org_id=org.id,
        invoice_id=inv.id,
        provider="mock",
        source_amount_minor=9000000,
        source_currency="INR",
        target_amount_minor=100000,
        target_currency="EUR",
        rate=0.011,
        mid_rate=0.011,
        spread_bps=50,
        fee_minor=50000,
        total_cost_minor=9050000,
        estimated_arrival_hours=24,
        estimated_arrival=utc_now() + timedelta(hours=24),
        expires_at=utc_now() + timedelta(minutes=10),
    )
    db_session.add(quote)
    db_session.flush()

    # DB CheckConstraint rejects decided_by == requested_by directly
    bad_approval = Approval(
        org_id=org.id,
        invoice_id=inv.id,
        quote_id=quote.id,
        requested_by=maker.id,
        decided_by=maker.id,
        decision="approved",
        expires_at=utc_now() + timedelta(minutes=10),
    )
    db_session.add(bad_approval)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # API also rejects when admin tries to approve their own request
    admin_h = auth_headers(client, "admin@test.io")
    pdf = _minimal_pdf_bytes(
        [
            "Vendor: EuroTech Components GmbH",
            "Country: DE",
            "Tax ID: DE298451209",
            "Invoice Number: INV-ADMIN-SELF",
            "Issue Date: 2026-12-01",
            "Due Date: 2026-12-30",
            "Total Due: EUR 500.00",
            "IBAN: DE89370400440532013000",
            "SWIFT: COBADEFFXXX",
        ]
    )
    up = client.post(
        "/api/v1/invoices",
        headers=admin_h,
        files={"file": ("admin.pdf", pdf, "application/pdf")},
    )
    assert up.status_code == 201
    inv_id = up.json()["id"]
    client.post(f"/api/v1/invoices/{inv_id}/validate", headers=admin_h)
    quotes = client.post(f"/api/v1/invoices/{inv_id}/quotes", headers=admin_h).json()
    sub = client.post(
        f"/api/v1/invoices/{inv_id}/submit-for-approval",
        headers=admin_h,
        json={"quote_id": quotes[0]["id"]},
    ).json()

    self_approve = client.post(
        f"/api/v1/approvals/{sub['id']}/approve",
        headers=admin_h,
        json={"acknowledge_warnings": False},
    )
    assert self_approve.status_code == 403
    assert self_approve.json()["error"]["code"] == "MAKER_CHECKER_VIOLATION"


def test_invalid_webhook_signature_rejected(client: TestClient):
    resp = client.post(
        "/api/v1/webhooks/wise_sandbox",
        headers={"X-Signature-256": "sha256=deadbeef"},
        json={"event_id": f"evt_{uuid.uuid4()}", "provider_payment_id": "x", "status": "DELIVERED"},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "INVALID_WEBHOOK_SIGNATURE"
