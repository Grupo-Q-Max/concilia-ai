"""
CONCILIA AI - Database Module
Supports both SQLite (local default) and PostgreSQL (via DATABASE_URL in .env).
Automatic schema creation, Decimal precision & user isolation.
"""
import sqlite3
import json
from decimal import Decimal
from typing import List, Dict, Any, Optional
from app.config import DB_PATH, DATABASE_URL

_schema_initialized = False

def ensure_schema(conn, force: bool = False):
    global _schema_initialized
    if _schema_initialized and not force:
        return

    # 1. Users table
    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'ANALYST',
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        )
    """)

    # 2. Jobs table
    conn.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            file_path TEXT NOT NULL,
            created_at TEXT NOT NULL,
            company_name TEXT,
            cnpj TEXT,
            period TEXT,
            account_code TEXT,
            initial_balance TEXT DEFAULT '0.00',
            final_reported_balance TEXT DEFAULT '0.00',
            total_credits TEXT DEFAULT '0.00',
            total_debits TEXT DEFAULT '0.00',
            period_net_movement TEXT DEFAULT '0.00',
            status TEXT NOT NULL DEFAULT 'PENDING',
            account_type TEXT DEFAULT 'PAYABLE',
            math_validation_status TEXT DEFAULT 'VALID',
            math_explanation TEXT,
            metadata_json TEXT,
            user_id TEXT
        )
    """)

    # 3. Transactions table
    conn.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id TEXT PRIMARY KEY,
            job_id TEXT NOT NULL,
            row_index INTEGER NOT NULL,
            trans_date TEXT NOT NULL,
            history TEXT NOT NULL,
            trans_type TEXT NOT NULL,
            amount TEXT NOT NULL,
            reported_balance TEXT,
            extracted_nf TEXT,
            extracted_supplier TEXT,
            cleaned_supplier TEXT,
            category TEXT,
            status TEXT NOT NULL DEFAULT 'EM_ABERTO',
            matched_amount TEXT DEFAULT '0.00',
            remaining_amount TEXT NOT NULL,
            is_reversal INTEGER DEFAULT 0,
            is_duplicate INTEGER DEFAULT 0,
            FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
        )
    """)

    # 4. Reconciliations table
    conn.execute("""
        CREATE TABLE IF NOT EXISTS reconciliations (
            id TEXT PRIMARY KEY,
            job_id TEXT NOT NULL,
            match_type TEXT NOT NULL,
            invoice_trans_id TEXT,
            payment_trans_id TEXT,
            nf TEXT,
            supplier TEXT,
            invoice_amount TEXT,
            payment_amount TEXT,
            reconciled_amount TEXT NOT NULL,
            difference TEXT DEFAULT '0.00',
            confidence_score REAL DEFAULT 1.0,
            status TEXT NOT NULL DEFAULT 'CONFIRMED',
            match_notes TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE,
            FOREIGN KEY (invoice_trans_id) REFERENCES transactions(id) ON DELETE SET NULL,
            FOREIGN KEY (payment_trans_id) REFERENCES transactions(id) ON DELETE SET NULL
        )
    """)

    # 5. Opening compositions
    conn.execute("""
        CREATE TABLE IF NOT EXISTS opening_compositions (
            job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
            payload TEXT NOT NULL
        )
    """)

    # 6. Audit logs
    conn.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id TEXT PRIMARY KEY,
            job_id TEXT NOT NULL,
            action TEXT NOT NULL,
            details TEXT,
            timestamp TEXT NOT NULL,
            FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
        )
    """)

    # 7. Bank reconciliations
    conn.execute("""
        CREATE TABLE IF NOT EXISTS bank_reconciliations (
            id TEXT PRIMARY KEY,
            job_id TEXT,
            user_id TEXT,
            company_name TEXT,
            bank_name TEXT,
            account_code TEXT,
            period TEXT,
            statement_filename TEXT,
            statement_file_path TEXT,
            ledger_filename TEXT,
            ledger_file_path TEXT,
            status TEXT NOT NULL DEFAULT 'CONCILIADO',
            result_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)

    # 8. Opening matches v5
    try:
        from app.engine.opening_storage_v5 import ensure_opening_storage
        ensure_opening_storage(conn)
    except Exception:
        pass

    # Safe migration for existing DB
    for migration in [
        "ALTER TABLE jobs ADD COLUMN account_type TEXT DEFAULT 'PAYABLE'",
        "ALTER TABLE jobs ADD COLUMN user_id TEXT",
        "ALTER TABLE bank_reconciliations ADD COLUMN user_id TEXT"
    ]:
        try:
            conn.execute(migration)
        except Exception:
            pass

    # Ensure default admin accounts exist
    try:
        from app.auth import seed_default_users
        seed_default_users(conn)
    except Exception:
        pass

    if hasattr(conn, "commit"):
        try:
            conn.commit()
        except Exception:
            pass

    _schema_initialized = True


def get_connection():
    if DATABASE_URL and (DATABASE_URL.startswith("postgresql://") or DATABASE_URL.startswith("postgres://")):
        import psycopg2
        from app.pg_adapter import PostgresConnection
        raw_conn = psycopg2.connect(DATABASE_URL)
        conn = PostgresConnection(raw_conn)
        ensure_schema(conn)
        return conn
    else:
        conn = sqlite3.connect(str(DB_PATH))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        ensure_schema(conn)
        return conn


def init_db():
    conn = get_connection()
    try:
        ensure_schema(conn, force=True)
        if hasattr(conn, "commit"):
            conn.commit()
    finally:
        conn.close()
