import logging
import re
from contextvars import ContextVar

import structlog

correlation_id_ctx: ContextVar[str] = ContextVar("correlation_id", default="-")

IBAN_LIKE_PATTERN = re.compile(r"\b([A-Z]{2}\d{2}[A-Z0-9]{10,30})\b")


def mask_sensitive_strings(_logger: object, _method_name: str, event_dict: dict[str, object]) -> dict[str, object]:
    """Ensure full IBANs or raw bank account fields never appear in logs."""
    event_dict["correlation_id"] = correlation_id_ctx.get("-")
    for key in list(event_dict.keys()):
        lower_k = key.lower()
        if any(tok in lower_k for tok in ("iban", "account_number", "password", "token", "secret")):
            val = event_dict[key]
            if isinstance(val, str) and len(val) > 6:
                event_dict[key] = f"{val[:4]}••••{val[-4:]}"
            elif isinstance(val, str):
                event_dict[key] = "••••"
        elif isinstance(event_dict[key], str):
            raw_val = str(event_dict[key])
            event_dict[key] = IBAN_LIKE_PATTERN.sub(
                lambda m: f"{m.group(1)[:4]}••••{m.group(1)[-4:]}",
                raw_val,
            )
    return event_dict


def configure_logging(debug: bool = False) -> None:
    logging.basicConfig(
        format="%(message)s",
        level=logging.DEBUG if debug else logging.INFO,
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            mask_sensitive_strings,  # type: ignore[list-item]
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.DEBUG if debug else logging.INFO),
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)
