from app.core.errors import StateTransitionError

TERMINAL_PAYMENT_STATUSES = {"DELIVERED", "FAILED", "RETURNED", "CANCELLED"}

PAYMENT_TRANSITIONS: dict[str, set[str]] = {
    "CREATED": {"SUBMITTED", "PROCESSING", "SENT", "DELIVERED", "FAILED", "CANCELLED"},
    "SUBMITTED": {"PROCESSING", "SENT", "DELIVERED", "FAILED", "RETURNED", "CANCELLED"},
    "PROCESSING": {"SENT", "DELIVERED", "FAILED", "RETURNED", "CANCELLED"},
    "SENT": {"DELIVERED", "FAILED", "RETURNED"},
    "DELIVERED": {"RETURNED"},
    "FAILED": set(),
    "RETURNED": set(),
    "CANCELLED": set(),
}

FORWARD_ORDER: dict[str, int] = {
    "CREATED": 0,
    "SUBMITTED": 1,
    "PROCESSING": 2,
    "SENT": 3,
    "DELIVERED": 4,
}


def validate_payment_transition(
    current_status: str,
    target_status: str,
    *,
    allow_out_of_order_noop: bool = False,
) -> bool:
    """Validate payment state transition.

    Returns True if status should advance, False if event is an out-of-order stale
    forward status that should be recorded in payment_events without regressing state.
    Raises StateTransitionError for invalid transitions.
    """
    if current_status == target_status:
        return False

    if (
        allow_out_of_order_noop
        and current_status in FORWARD_ORDER
        and target_status in FORWARD_ORDER
        and FORWARD_ORDER[target_status] < FORWARD_ORDER[current_status]
    ):
        return False

    if allow_out_of_order_noop and current_status in TERMINAL_PAYMENT_STATUSES and target_status in FORWARD_ORDER:
        return False

    allowed = PAYMENT_TRANSITIONS.get(current_status, set())
    if target_status not in allowed:
        raise StateTransitionError(f"Cannot transition payment from {current_status} to {target_status}")
    return True
