from prometheus_client import Counter, Histogram

HTTP_REQUESTS_TOTAL = Counter(
    "borderpay_http_requests_total",
    "Total HTTP requests",
    ["method", "path", "status"],
)

HTTP_REQUEST_LATENCY = Histogram(
    "borderpay_http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "path"],
)

PAYMENTS_CREATED_TOTAL = Counter(
    "borderpay_payments_created_total",
    "Total payments created",
    ["provider", "currency"],
)

WEBHOOKS_PROCESSED_TOTAL = Counter(
    "borderpay_webhooks_processed_total",
    "Total webhooks processed",
    ["provider", "status"],
)
