import uuid
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, selectinload

from app.core.database import get_db
from app.core.errors import ValidationDomainError
from app.models.base import utc_now
from app.models.ledger_audit import LedgerAccount, LedgerEntry, LedgerTransaction
from app.models.payment import FXQuote, Payment
from app.modules.auth.dependencies import CurrentUser, get_current_user

router = APIRouter(prefix="/ledger", tags=["ledger"])

DEFAULT_ACCOUNTS = [
    ("1000", "Cash Operating Account", "asset", "INR"),
    ("1100", "Payment Clearing Account", "asset", "INR"),
    ("2000", "Accounts Payable", "liability", "INR"),
    ("5000", "Payment Provider Fees", "expense", "INR"),
    ("5100", "FX Spread & Gain/Loss", "expense", "INR"),
]


def ensure_org_ledger_accounts(
    db: Session, org_id: uuid.UUID, base_currency: str = "INR"
) -> dict[str, LedgerAccount]:
    existing = db.execute(select(LedgerAccount).where(LedgerAccount.org_id == org_id)).scalars().all()
    by_code = {acc.code: acc for acc in existing}
    for code, name, acc_type, ccy in DEFAULT_ACCOUNTS:
        if code not in by_code:
            acc = LedgerAccount(
                org_id=org_id,
                code=code,
                name=name,
                type=acc_type,
                currency=base_currency if ccy == "INR" else ccy,
            )
            db.add(acc)
            db.flush()
            by_code[code] = acc
    return by_code


def post_ledger_transaction(
    db: Session,
    *,
    org_id: uuid.UUID,
    reference_type: str,
    reference_id: uuid.UUID,
    description: str,
    lines: list[tuple[str, str, int, str]],  # (account_code, direction, amount_minor, currency)
) -> LedgerTransaction:
    if not lines:
        raise ValidationDomainError("Ledger transaction must contain entries", code="EMPTY_LEDGER_TX")

    # Enforce integer minor units > 0 and debit == credit per currency in service layer
    balance_by_ccy: dict[str, int] = {}
    for _code, direction, amount_minor, currency in lines:
        if not isinstance(amount_minor, int) or isinstance(amount_minor, bool) or amount_minor <= 0:
            raise ValidationDomainError(
                "Ledger entry amount_minor must be a positive integer",
                code="INVALID_LEDGER_AMOUNT",
            )
        if direction not in ("debit", "credit"):
            raise ValidationDomainError("Invalid ledger direction", code="INVALID_LEDGER_DIRECTION")
        signed = amount_minor if direction == "debit" else -amount_minor
        balance_by_ccy[currency] = balance_by_ccy.get(currency, 0) + signed

    for ccy, net in balance_by_ccy.items():
        if net != 0:
            raise ValidationDomainError(
                f"Unbalanced ledger transaction for {ccy}: net={net}",
                code="UNBALANCED_LEDGER_TRANSACTION",
            )

    accounts = ensure_org_ledger_accounts(db, org_id)
    tx = LedgerTransaction(
        org_id=org_id,
        reference_type=reference_type,
        reference_id=reference_id,
        description=description,
        posted_at=utc_now(),
    )
    db.add(tx)
    db.flush()

    for code, direction, amount_minor, currency in lines:
        acc = accounts[code]
        entry = LedgerEntry(
            org_id=org_id,
            transaction_id=tx.id,
            account_id=acc.id,
            direction=direction,
            amount_minor=amount_minor,
            currency=currency,
        )
        db.add(entry)

    db.flush()
    return tx


def post_payment_settlement_ledger(db: Session, payment: Payment) -> LedgerTransaction | None:
    # Idempotency guard: do not post duplicate settlement ledger entries for the same payment
    existing = db.execute(
        select(LedgerTransaction).where(
            LedgerTransaction.org_id == payment.org_id,
            LedgerTransaction.reference_type == "payment_settlement",
            LedgerTransaction.reference_id == payment.id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    quote = db.execute(select(FXQuote).where(FXQuote.id == payment.quote_id)).scalar_one()
    mid_inr_per_target = (Decimal("1") / quote.mid_rate) if quote.mid_rate else Decimal("85")
    mid_source_minor = int(
        (Decimal(quote.target_amount_minor) * mid_inr_per_target).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )
    spread_minor = max(0, quote.source_amount_minor - mid_source_minor)
    principal_minor = quote.source_amount_minor - spread_minor

    lines: list[tuple[str, str, int, str]] = [
        ("2000", "debit", principal_minor, quote.source_currency),
    ]
    if spread_minor > 0:
        lines.append(("5100", "debit", spread_minor, quote.source_currency))
    if quote.fee_minor > 0:
        lines.append(("5000", "debit", quote.fee_minor, quote.source_currency))
    lines.append(("1000", "credit", quote.total_cost_minor, quote.source_currency))

    return post_ledger_transaction(
        db,
        org_id=payment.org_id,
        reference_type="payment_settlement",
        reference_id=payment.id,
        description=f"Cross-border settlement via {payment.provider} ({payment.target_currency})",
        lines=lines,
    )


def post_payment_reversal_ledger(db: Session, payment: Payment) -> LedgerTransaction | None:
    settlement = db.execute(
        select(LedgerTransaction)
        .options(selectinload(LedgerTransaction.entries))
        .where(
            LedgerTransaction.org_id == payment.org_id,
            LedgerTransaction.reference_type == "payment_settlement",
            LedgerTransaction.reference_id == payment.id,
        )
    ).scalar_one_or_none()
    if settlement is None:
        return None

    existing_rev = db.execute(
        select(LedgerTransaction).where(
            LedgerTransaction.org_id == payment.org_id,
            LedgerTransaction.reference_type == "payment_reversal",
            LedgerTransaction.reference_id == payment.id,
        )
    ).scalar_one_or_none()
    if existing_rev is not None:
        return existing_rev

    accounts_by_id = {
        acc.id: acc.code
        for acc in db.execute(select(LedgerAccount).where(LedgerAccount.org_id == payment.org_id)).scalars()
    }
    rev_lines = [
        (
            accounts_by_id[e.account_id],
            "credit" if e.direction == "debit" else "debit",
            e.amount_minor,
            e.currency,
        )
        for e in settlement.entries
    ]
    return post_ledger_transaction(
        db,
        org_id=payment.org_id,
        reference_type="payment_reversal",
        reference_id=payment.id,
        description=f"Reversal for returned payment {payment.id}",
        lines=rev_lines,
    )


class LedgerEntryOut(BaseModel):
    id: uuid.UUID
    account_id: uuid.UUID
    account_code: str
    account_name: str
    direction: str
    amount_minor: int
    currency: str


class LedgerTransactionOut(BaseModel):
    id: uuid.UUID
    reference_type: str
    reference_id: uuid.UUID
    description: str
    posted_at: datetime
    entries: list[LedgerEntryOut]


class TrialBalanceRow(BaseModel):
    account_code: str
    account_name: str
    account_type: str
    currency: str
    debit_minor: int
    credit_minor: int
    net_minor: int


@router.get("/transactions", response_model=list[LedgerTransactionOut])
def list_ledger_transactions(
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[LedgerTransactionOut]:
    ensure_org_ledger_accounts(db, current_user.org_id)
    accounts = {
        a.id: a
        for a in db.execute(select(LedgerAccount).where(LedgerAccount.org_id == current_user.org_id)).scalars()
    }
    txs = (
        db.execute(
            select(LedgerTransaction)
            .options(selectinload(LedgerTransaction.entries))
            .where(LedgerTransaction.org_id == current_user.org_id)
            .order_by(desc(LedgerTransaction.posted_at))
        )
        .scalars()
        .all()
    )
    return [
        LedgerTransactionOut(
            id=tx.id,
            reference_type=tx.reference_type,
            reference_id=tx.reference_id,
            description=tx.description,
            posted_at=tx.posted_at,
            entries=[
                LedgerEntryOut(
                    id=e.id,
                    account_id=e.account_id,
                    account_code=accounts[e.account_id].code,
                    account_name=accounts[e.account_id].name,
                    direction=e.direction,
                    amount_minor=e.amount_minor,
                    currency=e.currency,
                )
                for e in tx.entries
            ],
        )
        for tx in txs
    ]


@router.get("/trial-balance", response_model=list[TrialBalanceRow])
def get_trial_balance(
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TrialBalanceRow]:
    accounts = ensure_org_ledger_accounts(db, current_user.org_id)
    entries = db.execute(select(LedgerEntry).where(LedgerEntry.org_id == current_user.org_id)).scalars().all()
    totals: dict[uuid.UUID, tuple[int, int]] = {}
    for e in entries:
        d, c = totals.get(e.account_id, (0, 0))
        if e.direction == "debit":
            d += e.amount_minor
        else:
            c += e.amount_minor
        totals[e.account_id] = (d, c)

    rows: list[TrialBalanceRow] = []
    for acc in sorted(accounts.values(), key=lambda a: a.code):
        d, c = totals.get(acc.id, (0, 0))
        rows.append(
            TrialBalanceRow(
                account_code=acc.code,
                account_name=acc.name,
                account_type=acc.type,
                currency=acc.currency,
                debit_minor=d,
                credit_minor=c,
                net_minor=d - c,
            )
        )
    return rows
