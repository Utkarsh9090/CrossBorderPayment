import time
import uuid
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text

from app.core.config import get_settings
from app.core.database import Base, SessionLocal, engine
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, correlation_id_ctx, get_logger
from app.core.metrics import HTTP_REQUEST_LATENCY, HTTP_REQUESTS_TOTAL
from app.modules.approvals import router as approvals_router
from app.modules.audit import router as audit_router
from app.modules.auth import router as auth_router
from app.modules.compliance import router as compliance_router
from app.modules.dashboard import router as dashboard_router
from app.modules.fx import router as fx_router
from app.modules.invoices import router as invoices_router
from app.modules.ledger import router as ledger_router
from app.modules.payments import router as payments_router
from app.modules.reconciliation import router as reconciliation_router
from app.modules.vendors import router as vendors_router
from app.modules.webhooks import router as webhooks_router
from app.seed import seed_demo_data

settings = get_settings()
configure_logging(debug=settings.DEBUG)
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.is_sqlite or settings.APP_ENV == "development":
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_demo_data(db)
        finally:
            db.close()
    logger.info("borderpay_api_started", env=settings.APP_ENV, base_currency=settings.ORG_DEFAULT_BASE_CURRENCY)
    yield


app = FastAPI(
    title="BorderPay API",
    version="0.1.0",
    description="B2B Cross-Border Payments Automation Platform",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def observability_and_security_headers(request: Request, call_next) -> Response:
    req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    token = correlation_id_ctx.set(req_id)
    start = time.perf_counter()
    try:
        response: Response = await call_next(request)
    finally:
        elapsed = time.perf_counter() - start
        correlation_id_ctx.reset(token)

    route_path = request.url.path
    HTTP_REQUESTS_TOTAL.labels(
        method=request.method,
        path=route_path,
        status=str(response.status_code),
    ).inc()
    HTTP_REQUEST_LATENCY.labels(method=request.method, path=route_path).observe(elapsed)

    response.headers["X-Request-ID"] = req_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


register_exception_handlers(app)


@app.get("/health", tags=["system"])
def health_check() -> dict[str, str]:
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
    finally:
        db.close()
    return {"status": "ok", "service": "borderpay-api"}


@app.get("/metrics", tags=["system"])
def prometheus_metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


api_v1 = APIRouter(prefix=settings.API_V1_PREFIX)
api_v1.include_router(auth_router)
api_v1.include_router(vendors_router)
api_v1.include_router(invoices_router)
api_v1.include_router(compliance_router)
api_v1.include_router(fx_router)
api_v1.include_router(approvals_router)
api_v1.include_router(payments_router)
api_v1.include_router(webhooks_router)
api_v1.include_router(ledger_router)
api_v1.include_router(reconciliation_router)
api_v1.include_router(dashboard_router)
api_v1.include_router(audit_router)

app.include_router(api_v1)
