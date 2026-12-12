from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session

from app.core.errors import StateTransitionError, ValidationDomainError
from app.models.base import utc_now
from app.models.ledger_audit import AuditLog
from app.models.payment import FXQuote
from app.modules.fx.routing import rank_quotes
from app.modules.invoices.state_machine import validate_invoice_transition
from app.modules.ledger import post_ledger_transaction
from app.modules.payments.state_machine import validate_payment_transition
from app.modules.vendors.validation import (
    validate_bank_details_for_country,
    validate_iban,
    validate_swift_bic,
)


def test_iban_and_swift_validation():
    assert validate_iban("DE89370400440532013000")[0] is True
    assert validate_iban("GB29NWBK60161331926819")[0] is True
    # Tampered check digit fails mod-97
    assert validate_iban("DE88370400440532013000")[0] is False
    assert validate_swift_bic("COBADEFFXXX")[0] is True
    assert validate_swift_bic("INVALID")[0] is False
    ok, _ = validate_bank_details_for_country(
        country="DE",
        iban_or_account="DE89370400440532013000",
        swift_bic="COBADEFFXXX",
    )
    assert ok is True


def test_state_machines():
    validate_invoice_transition("UPLOADED", "EXTRACTING")
    validate_invoice_transition("APPROVED", "PAYMENT_IN_PROGRESS")
    with pytest.raises(StateTransitionError):
        validate_invoice_transition("PAID", "UPLOADED")

    assert validate_payment_transition("CREATED", "SUBMITTED") is True
    with pytest.raises(StateTransitionError):
        validate_payment_transition("DELIVERED", "CREATED")

    # Out-of-order older status is ignored without error when allow_out_of_order_noop=True
    assert validate_payment_transition("SENT", "PROCESSING", allow_out_of_order_noop=True) is False


def test_routing_strategies():
    now = utc_now()
    q_cheap = FXQuote(
        org_id=None,
        invoice_id=None,
        provider="wise_sandbox",
        source_amount_minor=100000,
        source_currency="INR",
        target_amount_minor=1000,
        target_currency="EUR",
        rate=Decimal("0.011"),
        mid_rate=Decimal("0.011"),
        spread_bps=35,
        fee_minor=2000,
        total_cost_minor=102000,
        estimated_arrival_hours=24,
        estimated_arrival=now + timedelta(hours=24),
        expires_at=now + timedelta(minutes=10),
    )
    q_fast = FXQuote(
        org_id=None,
        invoice_id=None,
        provider="mock",
        source_amount_minor=103000,
        source_currency="INR",
        target_amount_minor=1000,
        target_currency="EUR",
        rate=Decimal("0.0108"),
        mid_rate=Decimal("0.011"),
        spread_bps=65,
        fee_minor=5000,
        total_cost_minor=108000,
        estimated_arrival_hours=4,
        estimated_arrival=now + timedelta(hours=4),
        expires_at=now + timedelta(minutes=10),
    )

    assert rank_quotes([q_fast, q_cheap], "cheapest")[0][0].provider == "wise_sandbox"
    assert rank_quotes([q_fast, q_cheap], "fastest")[0][0].provider == "mock"


def test_ledger_balance_and_append_only_triggers(db_session: Session, seeded_org):
    org = seeded_org["org"]
    tx = post_ledger_transaction(
        db_session,
        org_id=org.id,
        reference_type="test",
        reference_id=org.id,
        description="Balanced test",
        lines=[
            ("2000", "debit", 10000, "INR"),
            ("5000", "debit", 500, "INR"),
            ("1000", "credit", 10500, "INR"),
        ],
    )
    db_session.commit()
    assert len(tx.entries) == 3

    # Unbalanced fails
    with pytest.raises(ValidationDomainError):
        post_ledger_transaction(
            db_session,
            org_id=org.id,
            reference_type="test",
            reference_id=org.id,
            description="Unbalanced",
            lines=[
                ("2000", "debit", 10000, "INR"),
                ("1000", "credit", 9999, "INR"),
            ],
        )

    # Append-only trigger blocks UPDATE/DELETE on audit_log and ledger_entries
    log_row = AuditLog(
        org_id=org.id,
        action="test.event",
        entity_type="org",
        entity_id=str(org.id),
    )
    db_session.add(log_row)
    db_session.commit()

    with pytest.raises(DatabaseError):
        db_session.delete(log_row)
        db_session.commit()
    db_session.rollback()
