from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.database import Base, get_db
from app.core.security import encrypt_sensitive, hash_password
from app.models.base import utc_now
from app.models.org_user import Organization, User
from app.models.vendor import Vendor, VendorBankAccount
from app.modules.ledger import ensure_org_ledger_accounts


@pytest.fixture(scope="function")
def test_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_borderpay.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("DATABASE_URL", f"sqlite+pysqlite:///{db_file}")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("USE_CELERY", "false")
    monkeypatch.setenv("APP_ENV", "test")
    get_settings.cache_clear()

    test_engine = create_engine(
        f"sqlite+pysqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(test_engine, "connect")
    def _set_pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=10000")
        cur.close()

    Base.metadata.create_all(bind=test_engine)

    # Create SQLite append-only triggers just like Alembic migration 0001
    with test_engine.begin() as conn:
        conn.exec_driver_sql(
            """
            CREATE TRIGGER IF NOT EXISTS trg_audit_log_no_update
            BEFORE UPDATE ON audit_log
            BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
            """
        )
        conn.exec_driver_sql(
            """
            CREATE TRIGGER IF NOT EXISTS trg_audit_log_no_delete
            BEFORE DELETE ON audit_log
            BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
            """
        )
        conn.exec_driver_sql(
            """
            CREATE TRIGGER IF NOT EXISTS trg_ledger_entries_no_update
            BEFORE UPDATE ON ledger_entries
            BEGIN SELECT RAISE(ABORT, 'ledger_entries is append-only'); END;
            """
        )
        conn.exec_driver_sql(
            """
            CREATE TRIGGER IF NOT EXISTS trg_ledger_entries_no_delete
            BEFORE DELETE ON ledger_entries
            BEGIN SELECT RAISE(ABORT, 'ledger_entries is append-only'); END;
            """
        )

    TestingSessionLocal = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False)

    # Patch SessionLocal used in background tasks / main
    import sys

    import app.core.database as db_mod
    import app.main as main_mod

    monkeypatch.setattr(db_mod, "engine", test_engine)
    monkeypatch.setattr(db_mod, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(main_mod, "SessionLocal", TestingSessionLocal)
    if "app.modules.invoices.router" in sys.modules:
        monkeypatch.setattr(sys.modules["app.modules.invoices.router"], "SessionLocal", TestingSessionLocal)

    yield test_engine, TestingSessionLocal
    test_engine.dispose()
    get_settings.cache_clear()


@pytest.fixture
def db_session(test_env) -> Generator[Session, None, None]:
    _engine, SessionCls = test_env
    session = SessionCls()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def seeded_org(db_session: Session) -> dict[str, object]:
    org = Organization(name="Test Org INR", base_currency="INR", settings={})
    db_session.add(org)
    db_session.flush()

    maker = User(
        org_id=org.id,
        email="maker@test.io",
        full_name="Test Maker",
        password_hash=hash_password("Secret123!"),
        role="maker",
        is_active=True,
    )
    checker = User(
        org_id=org.id,
        email="checker@test.io",
        full_name="Test Checker",
        password_hash=hash_password("Secret123!"),
        role="checker",
        is_active=True,
    )
    admin = User(
        org_id=org.id,
        email="admin@test.io",
        full_name="Test Admin",
        password_hash=hash_password("Secret123!"),
        role="admin",
        is_active=True,
    )
    auditor = User(
        org_id=org.id,
        email="auditor@test.io",
        full_name="Test Auditor",
        password_hash=hash_password("Secret123!"),
        role="auditor",
        is_active=True,
    )
    db_session.add_all([maker, checker, admin, auditor])
    ensure_org_ledger_accounts(db_session, org.id, "INR")

    vendor = Vendor(
        org_id=org.id,
        name="EuroTech Components GmbH",
        country="DE",
        tax_id="DE298451209",
        default_currency="EUR",
        status="active",
    )
    db_session.add(vendor)
    db_session.flush()
    db_session.add(
        VendorBankAccount(
            org_id=org.id,
            vendor_id=vendor.id,
            iban_or_account_encrypted=encrypt_sensitive("DE89370400440532013000"),
            account_last4="3000",
            swift_bic="COBADEFFXXX",
            bank_name="Commerzbank AG",
            currency="EUR",
            verified_at=utc_now(),
            is_active=True,
        )
    )
    db_session.commit()
    return {
        "org": org,
        "maker": maker,
        "checker": checker,
        "admin": admin,
        "auditor": auditor,
        "vendor": vendor,
    }


@pytest.fixture
def client(test_env, seeded_org) -> Generator[TestClient, None, None]:
    _engine, SessionCls = test_env
    from app.main import app

    def _override_get_db():
        db = SessionCls()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


def auth_headers(client: TestClient, email: str, password: str = "Secret123!") -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
