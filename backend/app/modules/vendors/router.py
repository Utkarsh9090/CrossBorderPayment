import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.database import get_db
from app.core.errors import NotFoundError, ValidationDomainError
from app.core.security import encrypt_sensitive, mask_account
from app.models.base import utc_now
from app.models.vendor import Vendor, VendorBankAccount
from app.modules.audit import record_audit
from app.modules.auth.dependencies import CurrentUser, get_client_ip, get_current_user, require_roles
from app.modules.vendors.validation import normalize_account, validate_bank_details_for_country

router = APIRouter(prefix="/vendors", tags=["vendors"])


class BankAccountInput(BaseModel):
    iban_or_account: str = Field(min_length=6, max_length=64)
    swift_bic: str = Field(min_length=8, max_length=11)
    bank_name: str = Field(min_length=2, max_length=255)
    currency: str = Field(min_length=3, max_length=3)


class VendorCreate(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    country: str = Field(min_length=2, max_length=2)
    tax_id: str | None = Field(default=None, max_length=128)
    default_currency: str = Field(min_length=3, max_length=3)
    bank_account: BankAccountInput | None = None


class VendorUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=255)
    country: str | None = Field(default=None, min_length=2, max_length=2)
    tax_id: str | None = Field(default=None, max_length=128)
    default_currency: str | None = Field(default=None, min_length=3, max_length=3)
    status: str | None = Field(default=None, max_length=32)
    bank_account: BankAccountInput | None = None


class VendorBankAccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    masked_account: str
    account_last4: str
    swift_bic: str
    bank_name: str
    currency: str
    verified_at: datetime | None
    is_active: bool


class VendorOut(BaseModel):
    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    country: str
    tax_id: str | None
    default_currency: str
    status: str
    created_at: datetime
    bank_accounts: list[VendorBankAccountOut]


def _to_vendor_out(vendor: Vendor) -> VendorOut:
    accounts = [
        VendorBankAccountOut(
            id=ba.id,
            masked_account=f"••••{ba.account_last4}" if ba.account_last4 else "••••",
            account_last4=ba.account_last4,
            swift_bic=ba.swift_bic,
            bank_name=ba.bank_name,
            currency=ba.currency,
            verified_at=ba.verified_at,
            is_active=ba.is_active,
        )
        for ba in vendor.bank_accounts
    ]
    return VendorOut(
        id=vendor.id,
        org_id=vendor.org_id,
        name=vendor.name,
        country=vendor.country,
        tax_id=vendor.tax_id,
        default_currency=vendor.default_currency,
        status=vendor.status,
        created_at=vendor.created_at,
        bank_accounts=accounts,
    )


def match_vendor(
    db: Session,
    *,
    org_id: uuid.UUID,
    vendor_name: str | None,
    tax_id: str | None = None,
) -> Vendor | None:
    if tax_id:
        by_tax = db.execute(
            select(Vendor)
            .options(selectinload(Vendor.bank_accounts))
            .where(Vendor.org_id == org_id, Vendor.tax_id == tax_id.strip())
        ).scalar_one_or_none()
        if by_tax is not None:
            return by_tax
    if not vendor_name:
        return None
    target = vendor_name.strip().lower()
    vendors = (
        db.execute(select(Vendor).options(selectinload(Vendor.bank_accounts)).where(Vendor.org_id == org_id))
        .scalars()
        .all()
    )
    for vendor in vendors:
        if vendor.name.strip().lower() == target:
            return vendor
    for vendor in vendors:
        vname = vendor.name.strip().lower()
        if target in vname or vname in target:
            return vendor
    return None


@router.get("", response_model=list[VendorOut])
def list_vendors(
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[VendorOut]:
    vendors = (
        db.execute(
            select(Vendor)
            .options(selectinload(Vendor.bank_accounts))
            .where(Vendor.org_id == current_user.org_id)
            .order_by(Vendor.created_at.desc())
        )
        .scalars()
        .all()
    )
    return [_to_vendor_out(v) for v in vendors]


@router.post("", response_model=VendorOut, status_code=201)
def create_vendor(
    body: VendorCreate,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("maker", "admin")),
    db: Session = Depends(get_db),
) -> VendorOut:
    country = body.country.upper()
    default_currency = body.default_currency.upper()

    vendor = Vendor(
        org_id=current_user.org_id,
        name=body.name.strip(),
        country=country,
        tax_id=body.tax_id.strip() if body.tax_id else None,
        default_currency=default_currency,
        status="active",
    )
    db.add(vendor)
    db.flush()

    if body.bank_account is not None:
        cleaned_acct = normalize_account(body.bank_account.iban_or_account)
        cleaned_swift = normalize_account(body.bank_account.swift_bic)
        ok, msg = validate_bank_details_for_country(
            country=country,
            iban_or_account=cleaned_acct,
            swift_bic=cleaned_swift,
        )
        if not ok:
            raise ValidationDomainError(msg, code="INVALID_BANK_DETAILS")

        bank_acct = VendorBankAccount(
            org_id=current_user.org_id,
            vendor_id=vendor.id,
            iban_or_account_encrypted=encrypt_sensitive(cleaned_acct),
            account_last4=cleaned_acct[-4:],
            swift_bic=cleaned_swift,
            bank_name=body.bank_account.bank_name.strip(),
            currency=body.bank_account.currency.upper(),
            verified_at=utc_now(),
            is_active=True,
        )
        db.add(bank_acct)

    record_audit(
        db,
        org_id=current_user.org_id,
        actor_id=current_user.id,
        action="vendor.created",
        entity_type="vendor",
        entity_id=vendor.id,
        after_json={
            "name": vendor.name,
            "country": vendor.country,
            "default_currency": vendor.default_currency,
            "masked_account": mask_account(body.bank_account.iban_or_account) if body.bank_account else None,
        },
        ip=get_client_ip(request),
    )
    db.commit()
    db.refresh(vendor)
    vendor = db.execute(
        select(Vendor).options(selectinload(Vendor.bank_accounts)).where(Vendor.id == vendor.id)
    ).scalar_one()
    return _to_vendor_out(vendor)


@router.get("/{vendor_id}", response_model=VendorOut)
def get_vendor(
    vendor_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> VendorOut:
    vendor = db.execute(
        select(Vendor)
        .options(selectinload(Vendor.bank_accounts))
        .where(Vendor.id == vendor_id, Vendor.org_id == current_user.org_id)
    ).scalar_one_or_none()
    if vendor is None:
        raise NotFoundError("Vendor not found")
    return _to_vendor_out(vendor)


@router.patch("/{vendor_id}", response_model=VendorOut)
def update_vendor(
    vendor_id: uuid.UUID,
    body: VendorUpdate,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("maker", "admin")),
    db: Session = Depends(get_db),
) -> VendorOut:
    vendor = db.execute(
        select(Vendor)
        .options(selectinload(Vendor.bank_accounts))
        .where(Vendor.id == vendor_id, Vendor.org_id == current_user.org_id)
    ).scalar_one_or_none()
    if vendor is None:
        raise NotFoundError("Vendor not found")

    before = {
        "name": vendor.name,
        "country": vendor.country,
        "default_currency": vendor.default_currency,
        "status": vendor.status,
    }
    if body.name is not None:
        vendor.name = body.name.strip()
    if body.country is not None:
        vendor.country = body.country.upper()
    if body.tax_id is not None:
        vendor.tax_id = body.tax_id.strip()
    if body.default_currency is not None:
        vendor.default_currency = body.default_currency.upper()
    if body.status is not None:
        vendor.status = body.status

    if body.bank_account is not None:
        cleaned_acct = normalize_account(body.bank_account.iban_or_account)
        cleaned_swift = normalize_account(body.bank_account.swift_bic)
        ok, msg = validate_bank_details_for_country(
            country=vendor.country,
            iban_or_account=cleaned_acct,
            swift_bic=cleaned_swift,
        )
        if not ok:
            raise ValidationDomainError(msg, code="INVALID_BANK_DETAILS")

        for existing_ba in vendor.bank_accounts:
            existing_ba.is_active = False

        new_ba = VendorBankAccount(
            org_id=current_user.org_id,
            vendor_id=vendor.id,
            iban_or_account_encrypted=encrypt_sensitive(cleaned_acct),
            account_last4=cleaned_acct[-4:],
            swift_bic=cleaned_swift,
            bank_name=body.bank_account.bank_name.strip(),
            currency=body.bank_account.currency.upper(),
            verified_at=utc_now(),
            is_active=True,
        )
        db.add(new_ba)

    record_audit(
        db,
        org_id=current_user.org_id,
        actor_id=current_user.id,
        action="vendor.updated",
        entity_type="vendor",
        entity_id=vendor.id,
        before_json=before,
        after_json={
            "name": vendor.name,
            "country": vendor.country,
            "default_currency": vendor.default_currency,
            "status": vendor.status,
            "bank_account_updated": body.bank_account is not None,
        },
        ip=get_client_ip(request),
    )
    db.commit()
    vendor = db.execute(
        select(Vendor).options(selectinload(Vendor.bank_accounts)).where(Vendor.id == vendor.id)
    ).scalar_one()
    return _to_vendor_out(vendor)
