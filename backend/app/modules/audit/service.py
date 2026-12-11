import hashlib
import json
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.security import mask_account
from app.models.base import utc_now
from app.models.ledger_audit import AuditLog


def _sanitize_payload(data: dict[str, Any] | None) -> dict[str, Any] | None:
    if data is None:
        return None
    sanitized: dict[str, Any] = {}
    for k, v in data.items():
        lk = k.lower()
        if any(tok in lk for tok in ("iban", "account_number", "iban_or_account")):
            sanitized[k] = mask_account(str(v)) if v else v
        elif any(tok in lk for tok in ("password", "secret", "encrypted")):
            sanitized[k] = "[REDACTED]"
        elif isinstance(v, dict):
            sanitized[k] = _sanitize_payload(v)
        else:
            sanitized[k] = v
    return sanitized


def _compute_entry_hash(
    *,
    prev_hash: str | None,
    org_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: str,
    before_json: dict[str, Any] | None,
    after_json: dict[str, Any] | None,
    created_at: datetime,
) -> str:
    canonical = json.dumps(
        {
            "prev_hash": prev_hash or "GENESIS",
            "org_id": str(org_id),
            "actor_id": str(actor_id) if actor_id else None,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "before_json": before_json,
            "after_json": after_json,
            "created_at": created_at.isoformat(),
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record_audit(
    db: Session,
    *,
    org_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: str | uuid.UUID,
    before_json: dict[str, Any] | None = None,
    after_json: dict[str, Any] | None = None,
    ip: str | None = None,
) -> AuditLog:
    now = utc_now()
    clean_before = _sanitize_payload(before_json)
    clean_after = _sanitize_payload(after_json)
    last_row = db.execute(
        select(AuditLog.hash)
        .where(AuditLog.org_id == org_id)
        .order_by(desc(AuditLog.created_at), desc(AuditLog.id))
        .limit(1)
    ).scalar_one_or_none()

    entry_id_str = str(entity_id)
    entry_hash = _compute_entry_hash(
        prev_hash=last_row,
        org_id=org_id,
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=entry_id_str,
        before_json=clean_before,
        after_json=clean_after,
        created_at=now,
    )

    row = AuditLog(
        org_id=org_id,
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=entry_id_str,
        before_json=clean_before,
        after_json=clean_after,
        ip=ip,
        prev_hash=last_row,
        hash=entry_hash,
        created_at=now,
    )
    db.add(row)
    db.flush()
    return row
