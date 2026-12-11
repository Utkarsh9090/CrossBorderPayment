import uuid
from typing import Literal

import jwt
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import ConflictError, UnauthorizedError
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.models.org_user import Organization, User
from app.modules.audit import record_audit
from app.modules.auth.dependencies import CurrentUser, get_client_ip, get_current_user, require_roles

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    email: str
    full_name: str
    role: str
    is_active: bool


class OrganizationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    base_currency: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserOut
    organization: OrganizationOut


class CreateUserRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    role: Literal["maker", "checker", "admin", "auditor"]


@router.post("/login", response_model=TokenResponse)
def login(
    body: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> TokenResponse:
    user = db.execute(
        select(User).where(User.email == body.email.lower(), User.is_active.is_(True))
    ).scalar_one_or_none()
    if user is None or not verify_password(body.password, user.password_hash):
        raise UnauthorizedError("Invalid email or password")

    org = db.execute(select(Organization).where(Organization.id == user.org_id)).scalar_one()
    access = create_access_token(user_id=user.id, org_id=user.org_id, role=user.role, email=user.email)
    refresh = create_refresh_token(user_id=user.id, org_id=user.org_id)

    record_audit(
        db,
        org_id=user.org_id,
        actor_id=user.id,
        action="auth.login",
        entity_type="user",
        entity_id=user.id,
        after_json={"email": user.email, "role": user.role},
        ip=get_client_ip(request),
    )
    db.commit()

    return TokenResponse(
        access_token=access,
        refresh_token=refresh,
        user=UserOut.model_validate(user),
        organization=OrganizationOut.model_validate(org),
    )


@router.post("/refresh", response_model=TokenResponse)
def refresh_token(
    body: RefreshRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    try:
        payload = decode_token(body.refresh_token)
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Invalid or expired refresh token") from exc

    if payload.get("type") != "refresh":
        raise UnauthorizedError("Invalid token type")

    try:
        user_id = uuid.UUID(str(payload["sub"]))
        org_id = uuid.UUID(str(payload["org_id"]))
    except (KeyError, ValueError) as exc:
        raise UnauthorizedError("Malformed refresh token") from exc

    user = db.execute(
        select(User).where(
            User.id == user_id,
            User.org_id == org_id,
            User.is_active.is_(True),
        )
    ).scalar_one_or_none()
    if user is None:
        raise UnauthorizedError("User not found or inactive")

    org = db.execute(select(Organization).where(Organization.id == user.org_id)).scalar_one()
    access = create_access_token(user_id=user.id, org_id=user.org_id, role=user.role, email=user.email)
    new_refresh = create_refresh_token(user_id=user.id, org_id=user.org_id)
    return TokenResponse(
        access_token=access,
        refresh_token=new_refresh,
        user=UserOut.model_validate(user),
        organization=OrganizationOut.model_validate(org),
    )


@router.get("/me", response_model=UserOut)
def get_me(
    current_user: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> User:
    return db.execute(select(User).where(User.id == current_user.id)).scalar_one()


@router.get("/users", response_model=list[UserOut])
def list_org_users(
    current_user: CurrentUser = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> list[User]:
    return list(db.execute(select(User).where(User.org_id == current_user.org_id)).scalars().all())


@router.post("/users", response_model=UserOut, status_code=201)
def create_org_user(
    body: CreateUserRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> User:
    existing = db.execute(
        select(User).where(
            User.org_id == current_user.org_id,
            User.email == body.email.lower(),
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("User with this email already exists in organization")

    user = User(
        org_id=current_user.org_id,
        email=body.email.lower(),
        full_name=body.full_name,
        password_hash=hash_password(body.password),
        role=body.role,
        is_active=True,
    )
    db.add(user)
    db.flush()

    record_audit(
        db,
        org_id=current_user.org_id,
        actor_id=current_user.id,
        action="user.created",
        entity_type="user",
        entity_id=user.id,
        after_json={"email": user.email, "role": user.role},
        ip=get_client_ip(request),
    )
    db.commit()
    db.refresh(user)
    return user
