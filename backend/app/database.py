"""
CONCILIA AI - Database Module
Supports MySQL, PostgreSQL and SQLite (local default).
Automatic schema creation, Decimal precision & user isolation.
"""
import sys
import os
import sqlite3
import json
from decimal import Decimal
from typing import List, Dict, Any, Optional
from urllib.parse import urlparse, unquote
from app.config import (
    DB_PATH,
    DATABASE_URL,
    DB_TYPE,
    DB_HOST,
    DB_PORT,
    DB_USER,
    DB_PASSWORD,
    DB_NAME
)

import threading

_schema_initialized = False
_schema_lock = threading.Lock()

def ensure_schema(conn, force: bool = False):
    global _schema_initialized
    if _schema_initialized and not force:
        return
    with _schema_lock:
        if _schema_initialized and not force:
            return
        _ensure_schema_unlocked(conn)
        _schema_initialized = True


def _ensure_schema_unlocked(conn):

    # 1. Users table
    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id VARCHAR(255) PRIMARY KEY,
            name VARCHAR(255) NOT NULL,
            email VARCHAR(255) UNIQUE NOT NULL,
            password_hash VARCHAR(255) NOT NULL,
            role VARCHAR(50) NOT NULL DEFAULT 'ANALYST',
            is_active INT NOT NULL DEFAULT 1,
            created_at VARCHAR(100) NOT NULL
        )
    """)

    # 2. Jobs table
    conn.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id VARCHAR(255) PRIMARY KEY,
            filename VARCHAR(255) NOT NULL,
            file_path TEXT NOT NULL,
            created_at VARCHAR(100) NOT NULL,
            company_name VARCHAR(255),
            cnpj VARCHAR(50),
            period VARCHAR(100),
            account_code VARCHAR(100),
            initial_balance VARCHAR(50) DEFAULT '0.00',
            final_reported_balance VARCHAR(50) DEFAULT '0.00',
            total_credits VARCHAR(50) DEFAULT '0.00',
            total_debits VARCHAR(50) DEFAULT '0.00',
            period_net_movement VARCHAR(50) DEFAULT '0.00',
            status VARCHAR(50) NOT NULL DEFAULT 'PENDING',
            account_type VARCHAR(50) DEFAULT 'PAYABLE',
            math_validation_status VARCHAR(50) DEFAULT 'VALID',
            math_explanation TEXT,
            metadata_json TEXT,
            user_id VARCHAR(255),
            expires_at VARCHAR(100),
            extensions_count INT NOT NULL DEFAULT 0
        )
    """)

    # 3. Transactions table
    conn.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id VARCHAR(255) PRIMARY KEY,
            job_id VARCHAR(255) NOT NULL,
            row_index INT NOT NULL,
            trans_date VARCHAR(50) NOT NULL,
            history TEXT NOT NULL,
            trans_type VARCHAR(50) NOT NULL,
            amount VARCHAR(50) NOT NULL,
            reported_balance VARCHAR(50),
            extracted_nf VARCHAR(100),
            extracted_supplier VARCHAR(255),
            cleaned_supplier VARCHAR(255),
            category VARCHAR(100),
            status VARCHAR(50) NOT NULL DEFAULT 'EM_ABERTO',
            matched_amount VARCHAR(50) DEFAULT '0.00',
            remaining_amount VARCHAR(50) NOT NULL,
            is_reversal INT DEFAULT 0,
            is_duplicate INT DEFAULT 0,
            FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
        )
    """)

    # 4. Reconciliations table
    conn.execute("""
        CREATE TABLE IF NOT EXISTS reconciliations (
            id VARCHAR(255) PRIMARY KEY,
            job_id VARCHAR(255) NOT NULL,
            match_type VARCHAR(50) NOT NULL,
            invoice_trans_id VARCHAR(255),
            payment_trans_id VARCHAR(255),
            nf VARCHAR(100),
            supplier VARCHAR(255),
            invoice_amount VARCHAR(50),
            payment_amount VARCHAR(50),
            reconciled_amount VARCHAR(50) NOT NULL,
            difference VARCHAR(50) DEFAULT '0.00',
            confidence_score REAL DEFAULT 1.0,
            status VARCHAR(50) NOT NULL DEFAULT 'CONFIRMED',
            match_notes TEXT,
            created_at VARCHAR(100) NOT NULL,
            FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE,
            FOREIGN KEY (invoice_trans_id) REFERENCES transactions(id) ON DELETE SET NULL,
            FOREIGN KEY (payment_trans_id) REFERENCES transactions(id) ON DELETE SET NULL
        )
    """)

    # 5. Opening compositions
    conn.execute("""
        CREATE TABLE IF NOT EXISTS opening_compositions (
            job_id VARCHAR(255) PRIMARY KEY,
            payload TEXT NOT NULL,
            FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
        )
    """)

    # 6. Audit logs
    conn.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id VARCHAR(255) PRIMARY KEY,
            job_id VARCHAR(255) NOT NULL,
            action VARCHAR(100) NOT NULL,
            details TEXT,
            timestamp VARCHAR(100) NOT NULL,
            FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
        )
    """)

    # 7. Bank reconciliations
    conn.execute("""
        CREATE TABLE IF NOT EXISTS bank_reconciliations (
            id VARCHAR(255) PRIMARY KEY,
            job_id VARCHAR(255),
            user_id VARCHAR(255),
            company_name VARCHAR(255),
            bank_name VARCHAR(255),
            account_code VARCHAR(100),
            period VARCHAR(100),
            statement_filename VARCHAR(255),
            statement_file_path TEXT,
            ledger_filename VARCHAR(255),
            ledger_file_path TEXT,
            status VARCHAR(50) NOT NULL DEFAULT 'CONCILIADO',
            result_json TEXT NOT NULL,
            created_at VARCHAR(100) NOT NULL,
            expires_at VARCHAR(100),
            extensions_count INT NOT NULL DEFAULT 0
        )
    """)

    # 8. Balance sheet reconciliation maps (3-day retention + extendable deadline)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS balance_sheet_maps (
            id VARCHAR(255) PRIMARY KEY,
            user_id VARCHAR(255),
            company_name VARCHAR(255),
            cnpj VARCHAR(50),
            period VARCHAR(100),
            filename VARCHAR(255),
            source_mode VARCHAR(50) NOT NULL DEFAULT 'STANDARD',
            accounts_count INT NOT NULL DEFAULT 0,
            fichas_count INT NOT NULL DEFAULT 0,
            reconciled_count INT NOT NULL DEFAULT 0,
            payload_json TEXT NOT NULL,
            created_at VARCHAR(100) NOT NULL,
            updated_at VARCHAR(100) NOT NULL,
            expires_at VARCHAR(100) NOT NULL,
            extensions_count INT NOT NULL DEFAULT 0
        )
    """)

    # 9. Company routine saved runs (3-day retention + extendable for ELYON/Associações/Condomínio/Maria do Bolo)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS company_routine_runs (
            id VARCHAR(255) PRIMARY KEY,
            user_id VARCHAR(255) NOT NULL,
            company_key VARCHAR(64) NOT NULL,
            title VARCHAR(255) NOT NULL,
            summary_text TEXT,
            payload_json TEXT NOT NULL,
            created_at VARCHAR(100) NOT NULL,
            updated_at VARCHAR(100) NOT NULL,
            expires_at VARCHAR(100) NOT NULL,
            extensions_count INT NOT NULL DEFAULT 0
        )
    """)

    # 10. Accounting De-Para mapping rules per company routine
    conn.execute("""
        CREATE TABLE IF NOT EXISTS accounting_mapping_rules (
            id VARCHAR(255) PRIMARY KEY,
            user_id VARCHAR(255) NOT NULL,
            company_key VARCHAR(64) NOT NULL,
            keyword VARCHAR(255) NOT NULL,
            debit_account VARCHAR(100),
            credit_account VARCHAR(100),
            standard_history VARCHAR(255),
            created_at VARCHAR(100) NOT NULL
        )
    """)

    # 11. User activity logs (Admin audit trail)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_activity_logs (
            id VARCHAR(255) PRIMARY KEY,
            user_id VARCHAR(255) NOT NULL,
            user_name VARCHAR(255),
            user_email VARCHAR(255),
            action VARCHAR(100) NOT NULL,
            module VARCHAR(64) NOT NULL,
            details TEXT,
            created_at VARCHAR(100) NOT NULL
        )
    """)

    # 12. Opening matches v5
    try:
        from app.engine.opening_storage_v5 import ensure_opening_storage
        ensure_opening_storage(conn)
    except Exception:
        pass

    is_mysql_conn = conn.__class__.__name__ == "MySQLConnection"
    audit_text = "LONGTEXT" if is_mysql_conn else "TEXT"
    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS audit_document_runs (
            id VARCHAR(36) PRIMARY KEY,
            user_id VARCHAR(255) NOT NULL,
            filename VARCHAR(255) NOT NULL,
            chart_filename VARCHAR(255),
            created_at VARCHAR(20) NOT NULL,
            expires_at VARCHAR(20) NOT NULL,
            reports_json {audit_text} NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)

    if is_mysql_conn:
        # Fast, lock-free schema introspection on MySQL so we NEVER run redundant ALTER TABLE
        existing_cols = {}
        try:
            for r in conn.execute(
                "SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = DATABASE()"
            ).fetchall():
                tname = str(r["TABLE_NAME"] if isinstance(r, dict) else r[0]).lower()
                cname = str(r["COLUMN_NAME"] if isinstance(r, dict) else r[1]).lower()
                dtype = str(r["DATA_TYPE"] if isinstance(r, dict) else r[2]).lower()
                existing_cols[(tname, cname)] = dtype
        except Exception:
            existing_cols = {}

        # Safe column additions only when actually missing
        mysql_add_cols = [
            ("jobs", "account_type", "ALTER TABLE jobs ADD COLUMN account_type VARCHAR(50) DEFAULT 'PAYABLE'"),
            ("jobs", "user_id", "ALTER TABLE jobs ADD COLUMN user_id VARCHAR(255)"),
            ("jobs", "expires_at", "ALTER TABLE jobs ADD COLUMN expires_at VARCHAR(100)"),
            ("jobs", "extensions_count", "ALTER TABLE jobs ADD COLUMN extensions_count INT NOT NULL DEFAULT 0"),
            ("bank_reconciliations", "user_id", "ALTER TABLE bank_reconciliations ADD COLUMN user_id VARCHAR(255)"),
            ("bank_reconciliations", "expires_at", "ALTER TABLE bank_reconciliations ADD COLUMN expires_at VARCHAR(100)"),
            ("bank_reconciliations", "extensions_count", "ALTER TABLE bank_reconciliations ADD COLUMN extensions_count INT NOT NULL DEFAULT 0"),
        ]
        for tname, cname, sql in mysql_add_cols:
            if (tname, cname) not in existing_cols:
                try:
                    conn.execute(sql)
                except Exception:
                    pass

        # Upgrade ONLY small metadata/JSON columns when not already longtext
        # (never run ALTER TABLE MODIFY on large transactions/reconciliations tables — routes.py truncates safely)
        mysql_modify_cols = [
            ("jobs", "metadata_json", ("longtext",), "ALTER TABLE jobs MODIFY COLUMN metadata_json LONGTEXT"),
            ("opening_compositions", "payload", ("longtext",), "ALTER TABLE opening_compositions MODIFY COLUMN payload LONGTEXT NOT NULL"),
            ("bank_reconciliations", "result_json", ("longtext",), "ALTER TABLE bank_reconciliations MODIFY COLUMN result_json LONGTEXT NOT NULL"),
            ("balance_sheet_maps", "payload_json", ("longtext",), "ALTER TABLE balance_sheet_maps MODIFY COLUMN payload_json LONGTEXT NOT NULL"),
            ("company_routine_runs", "payload_json", ("longtext",), "ALTER TABLE company_routine_runs MODIFY COLUMN payload_json LONGTEXT NOT NULL"),
        ]
        for tname, cname, ok_types, sql in mysql_modify_cols:
            cur_type = existing_cols.get((tname, cname))
            if cur_type and cur_type not in ok_types:
                try:
                    conn.execute(sql)
                except Exception:
                    pass

        existing_indexes = set()
        try:
            for r in conn.execute(
                "SELECT INDEX_NAME FROM INFORMATION_SCHEMA.STATISTICS WHERE TABLE_SCHEMA = DATABASE()"
            ).fetchall():
                existing_indexes.add(str(r["INDEX_NAME"] if isinstance(r, dict) else r[0]).lower())
        except Exception:
            existing_indexes = set()

        for idx_name, idx_sql in [
            ("idx_jobs_user_created", "CREATE INDEX idx_jobs_user_created ON jobs(user_id, created_at)"),
            ("idx_bank_rec_user", "CREATE INDEX idx_bank_rec_user ON bank_reconciliations(user_id, created_at)"),
            ("idx_bs_maps_user_expires", "CREATE INDEX idx_bs_maps_user_expires ON balance_sheet_maps(user_id, expires_at)"),
            ("idx_audit_runs_user_created", "CREATE INDEX idx_audit_runs_user_created ON audit_document_runs(user_id, created_at)"),
            ("idx_audit_runs_expires", "CREATE INDEX idx_audit_runs_expires ON audit_document_runs(expires_at)"),
            ("idx_trans_job_status", "CREATE INDEX idx_trans_job_status ON transactions(job_id, status)"),
            ("idx_trans_job_date", "CREATE INDEX idx_trans_job_date ON transactions(job_id, trans_date)"),
            ("idx_trans_job_type_status", "CREATE INDEX idx_trans_job_type_status ON transactions(job_id, trans_type, status)"),
            ("idx_trans_job_row", "CREATE INDEX idx_trans_job_row ON transactions(job_id, row_index)"),
            ("idx_rec_job_status", "CREATE INDEX idx_rec_job_status ON reconciliations(job_id, status)"),
            ("idx_company_runs_user_key", "CREATE INDEX idx_company_runs_user_key ON company_routine_runs(user_id, company_key, updated_at)"),
            ("idx_mapping_rules_user_key", "CREATE INDEX idx_mapping_rules_user_key ON accounting_mapping_rules(user_id, company_key)"),
            ("idx_activity_created", "CREATE INDEX idx_activity_created ON user_activity_logs(created_at)"),
            ("idx_activity_user_created", "CREATE INDEX idx_activity_user_created ON user_activity_logs(user_id, created_at)"),
        ]:
            if idx_name not in existing_indexes:
                try:
                    conn.execute(idx_sql)
                except Exception:
                    pass
    else:
        # SQLite / PostgreSQL safe migrations
        for migration in [
            "ALTER TABLE jobs ADD COLUMN account_type VARCHAR(50) DEFAULT 'PAYABLE'",
            "ALTER TABLE jobs ADD COLUMN user_id VARCHAR(255)",
            "ALTER TABLE jobs ADD COLUMN expires_at VARCHAR(100)",
            "ALTER TABLE jobs ADD COLUMN extensions_count INT NOT NULL DEFAULT 0",
            "ALTER TABLE bank_reconciliations ADD COLUMN user_id VARCHAR(255)",
            "ALTER TABLE bank_reconciliations ADD COLUMN expires_at VARCHAR(100)",
            "ALTER TABLE bank_reconciliations ADD COLUMN extensions_count INT NOT NULL DEFAULT 0"
        ]:
            try:
                conn.execute(migration)
            except Exception:
                pass

        for idx_sql in [
            "CREATE INDEX idx_jobs_user_created ON jobs(user_id, created_at)",
            "CREATE INDEX idx_bank_rec_user ON bank_reconciliations(user_id, created_at)",
            "CREATE INDEX idx_bs_maps_user_expires ON balance_sheet_maps(user_id, expires_at)",
            "CREATE INDEX idx_audit_runs_user_created ON audit_document_runs(user_id, created_at)",
            "CREATE INDEX idx_audit_runs_expires ON audit_document_runs(expires_at)",
            "CREATE INDEX idx_trans_job_status ON transactions(job_id, status)",
            "CREATE INDEX idx_trans_job_date ON transactions(job_id, trans_date)",
            "CREATE INDEX idx_trans_job_type_status ON transactions(job_id, trans_type, status)",
            "CREATE INDEX idx_trans_job_row ON transactions(job_id, row_index)",
            "CREATE INDEX idx_rec_job_status ON reconciliations(job_id, status)",
            "CREATE INDEX idx_company_runs_user_key ON company_routine_runs(user_id, company_key, updated_at)",
            "CREATE INDEX idx_mapping_rules_user_key ON accounting_mapping_rules(user_id, company_key)",
            "CREATE INDEX idx_activity_created ON user_activity_logs(created_at)",
            "CREATE INDEX idx_activity_user_created ON user_activity_logs(user_id, created_at)"
        ]:
            try:
                conn.execute(idx_sql)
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


_mysql_pool = None
_pool_lock = threading.Lock()

def _get_mysql_pool(connect_kwargs):
    global _mysql_pool
    if _mysql_pool is None:
        with _pool_lock:
            if _mysql_pool is None:
                import pymysql
                from app.mysql_adapter import MySQLPool
                def make_conn():
                    return pymysql.connect(**connect_kwargs)
                _mysql_pool = MySQLPool(make_conn, max_size=10)
    return _mysql_pool


def get_connection():
    # 1. MySQL (via DB_HOST / DB_USER or mysql:// URL)
    is_mysql = (
        DB_TYPE == "mysql" or
        bool(DB_HOST and DB_USER and DB_NAME) or
        (DATABASE_URL and (DATABASE_URL.startswith("mysql://") or DATABASE_URL.startswith("mysql+pymysql://")))
    )
    if is_mysql:
        import pymysql
        from app.mysql_adapter import MySQLConnection
        
        if DB_HOST and DB_USER and DB_NAME:
            host = DB_HOST
            port = DB_PORT
            user = DB_USER
            password = DB_PASSWORD
            db = DB_NAME
        else:
            url = urlparse(DATABASE_URL)
            host = url.hostname or "localhost"
            port = url.port or 3306
            user = unquote(url.username or "")
            password = unquote(url.password or "")
            db = url.path.lstrip("/")

        connect_kwargs = {
            "host": str(host).strip().strip("'\""),
            "port": int(port),
            "user": str(user).strip().strip("'\""),
            "password": str(password).strip().strip("'\""),
            "database": str(db).strip().strip("'\""),
            "charset": "utf8mb4",
            "autocommit": True,
            "connect_timeout": 10,
            "read_timeout": 20,
            "write_timeout": 20
        }
        if "azure.com" in host.lower() or os.getenv("DB_SSL", "").lower() in ("true", "1", "required"):
            connect_kwargs["ssl"] = {"ssl_mode": "REQUIRED"}

        try:
            pool = _get_mysql_pool(connect_kwargs)
            raw_conn = pool.get()
            conn = MySQLConnection(raw_conn, pool=pool)
            ensure_schema(conn)
            return conn
        except Exception as e:
            # Fallback to SQLite in test runners / sandboxed offline execution
            if os.getenv("ENVIRONMENT") == "test" or any("test" in arg.lower() for arg in sys.argv):
                conn = sqlite3.connect(str(DB_PATH))
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys = ON")
                ensure_schema(conn)
                return conn
            raise

    # 2. PostgreSQL (via postgresql:// URL)
    elif DATABASE_URL and (DATABASE_URL.startswith("postgresql://") or DATABASE_URL.startswith("postgres://")):
        import psycopg2
        from app.pg_adapter import PostgresConnection
        raw_conn = psycopg2.connect(DATABASE_URL)
        conn = PostgresConnection(raw_conn)
        ensure_schema(conn)
        return conn

    # 3. Default: Local SQLite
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
