from app.core.errors import StateTransitionError

INVOICE_TRANSITIONS: dict[str, set[str]] = {
    "UPLOADED": {"EXTRACTING"},
    "EXTRACTING": {"NEEDS_REVIEW", "VALIDATED", "UPLOADED"},
    "NEEDS_REVIEW": {"VALIDATED", "NEEDS_REVIEW"},
    "VALIDATED": {"QUOTED", "NEEDS_REVIEW", "VALIDATED"},
    "QUOTED": {"PENDING_APPROVAL", "QUOTED", "NEEDS_REVIEW", "VALIDATED"},
    "PENDING_APPROVAL": {"APPROVED", "REJECTED"},
    "APPROVED": {"PAYMENT_IN_PROGRESS", "QUOTED", "NEEDS_REVIEW"},
    "REJECTED": {"NEEDS_REVIEW"},
    "PAYMENT_IN_PROGRESS": {"PAID", "PAYMENT_FAILED"},
    "PAYMENT_FAILED": {"NEEDS_REVIEW", "APPROVED"},
    "PAID": set(),
}


def validate_invoice_transition(current_status: str, target_status: str) -> None:
    allowed = INVOICE_TRANSITIONS.get(current_status, set())
    if target_status not in allowed:
        raise StateTransitionError(f"Cannot transition invoice from {current_status} to {target_status}")
