"""Initial BorderPay schema with append-only and ledger balance enforcement.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-11
"""

from alembic import op
from sqlalchemy import text

from app.models import Base

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)

    dialect = bind.dialect.name
    if dialect == "postgresql":
        # Append-only audit_log and ledger_entries
        op.execute(
            text("""
            CREATE OR REPLACE FUNCTION prevent_append_only_mutation()
            RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'Table % is append-only; UPDATE and DELETE are prohibited', TG_TABLE_NAME;
            END;
            $$ LANGUAGE plpgsql;
            """)
        )
        op.execute(
            text("""
            CREATE TRIGGER trg_audit_log_append_only
            BEFORE UPDATE OR DELETE ON audit_log
            FOR EACH ROW EXECUTE FUNCTION prevent_append_only_mutation();
            """)
        )
        op.execute(
            text("""
            CREATE TRIGGER trg_ledger_entries_append_only
            BEFORE UPDATE OR DELETE ON ledger_entries
            FOR EACH ROW EXECUTE FUNCTION prevent_append_only_mutation();
            """)
        )
        # Deferred constraint trigger ensuring every ledger transaction balances per currency
        op.execute(
            text("""
            CREATE OR REPLACE FUNCTION verify_ledger_transaction_balanced()
            RETURNS trigger AS $$
            DECLARE
                unbalanced_count integer;
            BEGIN
                SELECT COUNT(*) INTO unbalanced_count
                FROM (
                    SELECT currency,
                           SUM(CASE WHEN direction = 'debit' THEN amount_minor ELSE -amount_minor END) AS net
                    FROM ledger_entries
                    WHERE transaction_id = COALESCE(NEW.transaction_id, OLD.transaction_id)
                    GROUP BY currency
                    HAVING SUM(CASE WHEN direction = 'debit' THEN amount_minor ELSE -amount_minor END) != 0
                ) AS diff;
                IF unbalanced_count > 0 THEN
                    RAISE EXCEPTION 'Ledger transaction % does not balance', COALESCE(NEW.transaction_id, OLD.transaction_id);
                END IF;
                RETURN NULL;
            END;
            $$ LANGUAGE plpgsql;
            """)
        )
        op.execute(
            text("""
            CREATE CONSTRAINT TRIGGER trg_ledger_entries_balanced
            AFTER INSERT OR UPDATE OR DELETE ON ledger_entries
            DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION verify_ledger_transaction_balanced();
            """)
        )
    elif dialect == "sqlite":
        op.execute(
            text("""
            CREATE TRIGGER IF NOT EXISTS trg_audit_log_no_update
            BEFORE UPDATE ON audit_log
            BEGIN
                SELECT RAISE(ABORT, 'audit_log is append-only');
            END;
            """)
        )
        op.execute(
            text("""
            CREATE TRIGGER IF NOT EXISTS trg_audit_log_no_delete
            BEFORE DELETE ON audit_log
            BEGIN
                SELECT RAISE(ABORT, 'audit_log is append-only');
            END;
            """)
        )
        op.execute(
            text("""
            CREATE TRIGGER IF NOT EXISTS trg_ledger_entries_no_update
            BEFORE UPDATE ON ledger_entries
            BEGIN
                SELECT RAISE(ABORT, 'ledger_entries is append-only');
            END;
            """)
        )
        op.execute(
            text("""
            CREATE TRIGGER IF NOT EXISTS trg_ledger_entries_no_delete
            BEFORE DELETE ON ledger_entries
            BEGIN
                SELECT RAISE(ABORT, 'ledger_entries is append-only');
            END;
            """)
        )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    if dialect == "postgresql":
        op.execute(text("DROP TRIGGER IF EXISTS trg_ledger_entries_balanced ON ledger_entries;"))
        op.execute(text("DROP FUNCTION IF EXISTS verify_ledger_transaction_balanced();"))
        op.execute(text("DROP TRIGGER IF EXISTS trg_ledger_entries_append_only ON ledger_entries;"))
        op.execute(text("DROP TRIGGER IF EXISTS trg_audit_log_append_only ON audit_log;"))
        op.execute(text("DROP FUNCTION IF EXISTS prevent_append_only_mutation();"))
    Base.metadata.drop_all(bind=bind)
