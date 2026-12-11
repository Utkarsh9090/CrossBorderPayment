# BorderPay — B2B Cross-Border Payments Automation

BorderPay is a production-structured sandbox platform for automating B2B cross-border supplier payouts (`INR` base currency paying `EUR`, `GBP`, and `USD` suppliers) with invoice OCR/LLM extraction, compliance & fraud checks, maker-checker approval, multi-provider FX routing, idempotent payment execution via a transactional outbox, HMAC-verified webhooks, an append-only double-entry ledger, automatic reconciliation, and an immutable hash-chained audit trail.

> **Disclaimer:** MVP uses provider sandboxes and mock data only. No real money is moved.

## Architecture

- **Backend**: Python 3.12+, FastAPI (`/api/v1`), Pydantic v2, SQLAlchemy 2.0, Alembic, Celery + Redis, structlog, Prometheus metrics
- **Database**: PostgreSQL 16 (with SQLite dual-mode fallback for zero-dependency local dev/testing)
- **Storage**: S3-compatible MinIO (with local disk fallback)
- **Frontend**: React, TypeScript, Vite, TanStack Query, Tailwind CSS

## Quick Start (Docker Compose — Full Stack)

```bash
cp .env.example .env
docker compose up --build
```

- Frontend: http://localhost:5173
- API & OpenAPI Docs: http://localhost:8000/docs
- MinIO Console: http://localhost:9001

## Local Zero-Dependency Development (Without Docker)

### 1. Backend API

```bash
cd backend
python -m venv .venv
# Windows:
.\.venv\Scripts\activate
# macOS/Linux:
# source .venv/bin/activate

pip install -e ".[dev]"
alembic upgrade head
python -m app.seed
uvicorn app.main:app --reload --port 8000
```

### 2. Frontend UI

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173 and use the one-click role sign-in buttons (password `BorderPay!2026`):
- `maker@borderpay.demo` (Maker — uploads invoices, validates, fetches FX quotes, requests approval, executes approved payments)
- `checker@borderpay.demo` (Checker — approves/rejects payment requests with strict separation of duties)
- `admin@borderpay.demo` (CFO / Admin)
- `auditor@borderpay.demo` (Read-only Auditor — inspects hash-chained audit log)

## Running Tests & Quality Gates

```bash
cd backend
ruff check app tests
mypy app
pytest --cov=app --cov-report=term-missing
```

```bash
cd frontend
npm run build
```
