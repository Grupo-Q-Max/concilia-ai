"""Expiration and file cleanup for accounting records and generated exports."""

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import EXPORT_DIR, UPLOAD_DIR

RETENTION_DAYS = 3
MAINTENANCE_INTERVAL_SECONDS = 15 * 60
_LOG = logging.getLogger(__name__)
_UPLOAD_NAME = re.compile(r"[a-f0-9-]{36}_.+", re.IGNORECASE)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_expiration(timestamp: datetime) -> str:
    return timestamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_expiration(value: str) -> datetime:
    value = str(value).replace("Z", "+00:00")
    stamp = datetime.fromisoformat(value)
    return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp


def is_expired(value: str | None, now: datetime | None = None) -> bool:
    if not value:
        return False
    try:
        return parse_expiration(value) <= (now or utc_now())
    except ValueError:
        _LOG.warning("Invalid expiration found in an accounting record.")
        return True


def describe_retention(row: dict, now: datetime) -> dict:
    raw = row.get("expires_at") or ""
    try:
        expires = parse_expiration(raw) if raw else now + timedelta(days=RETENTION_DAYS)
    except ValueError:
        expires = now
    hours = max(0.0, (expires - now).total_seconds() / 3600)
    return {
        **row, "expires_at": raw or format_expiration(expires),
        "extensions_count": int(row.get("extensions_count") or 0),
        "hours_remaining": round(hours, 1), "days_remaining": round(hours / 24, 2),
    }


def delete_jobs(conn, *, owner_id: str | None = None, job_id: str | None = None,
                expired_before: str | None = None) -> int:
    """Delete jobs with cascades and queue deletion of their stored uploads."""
    if owner_id is None and expired_before is None:
        raise ValueError("A deletion scope is required.")
    filters, params = [], []
    if owner_id is not None:
        filters.append("user_id = ?")
        params.append(owner_id)
    if job_id is not None:
        filters.append("id = ?")
        params.append(job_id)
    if expired_before is not None:
        filters.append("expires_at <> '' AND expires_at <= ?")
        params.append(expired_before)
    where = " AND ".join(filters)
    count = 0
    with conn:
        rows = conn.execute(f"SELECT id, file_path, metadata_json FROM jobs WHERE {where}", tuple(params)).fetchall()
        for row in rows:
            identifier = row["id"]
            deleted = conn.execute(f"DELETE FROM jobs WHERE id = ? AND {where}", (identifier, *params))
            if deleted.rowcount:
                conn.execute(
                    "INSERT INTO pending_job_file_cleanup (job_id, files_json) VALUES (?, ?)",
                    (identifier, json.dumps(_source_names(row))),
                )
                count += 1
    return count


def _source_names(row) -> list[str]:
    sources = [row["file_path"]]
    try:
        metadata = json.loads(row["metadata_json"] or "{}")
        for key in ("consolidation_sources", "continuation_sources"):
            sources.extend(source["file_path"] for source in metadata.get(key, []))
    except (TypeError, ValueError, KeyError, AttributeError):
        _LOG.warning("Could not read the list of origins for a deleted job.")
    return [
        name for path in sources if path
        and _UPLOAD_NAME.fullmatch(name := str(path).replace(chr(92), "/").rsplit("/", 1)[-1])
    ]


def remove_pending_uploads(conn, upload_dir: Path = UPLOAD_DIR) -> None:
    rows = conn.execute("SELECT job_id, files_json FROM pending_job_file_cleanup").fetchall()
    for row in rows:
        job_id = row["job_id"]
        try:
            for name in json.loads(row["files_json"]):
                if _UPLOAD_NAME.fullmatch(name) and not conn.execute(
                    "SELECT 1 FROM jobs WHERE file_path = ? OR file_path = ? LIMIT 1",
                    (str(upload_dir / name), name),
                ).fetchone():
                    (upload_dir / name).unlink(missing_ok=True)
            if _UPLOAD_NAME.fullmatch(f"{job_id}_file"):
                for path in upload_dir.glob(f"{job_id}_*"):
                    path.unlink(missing_ok=True)
        except OSError:
            _LOG.exception("Could not remove uploaded files for an expired job.")
            continue
        with conn:
            conn.execute("DELETE FROM pending_job_file_cleanup WHERE job_id = ?", (job_id,))


def initialize_legacy_expirations(conn, now: datetime) -> None:
    """Give pre-retention records a single window to be reviewed or exported."""
    deadline = format_expiration(now + timedelta(days=RETENTION_DAYS))
    with conn:
        for table in ("jobs", "bank_reconciliations"):
            conn.execute(f"UPDATE {table} SET expires_at = ? WHERE expires_at IS NULL OR expires_at = ''", (deadline,))


def run_maintenance() -> None:
    from app.database import get_connection

    now = utc_now()
    cutoff = format_expiration(now)
    conn = get_connection()
    try:
        delete_jobs(conn, expired_before=cutoff)
        with conn:
            for table in ("bank_reconciliations", "balance_sheet_maps", "company_routine_runs", "audit_document_runs"):
                conn.execute(f"DELETE FROM {table} WHERE expires_at <> '' AND expires_at <= ?", (cutoff,))
        remove_pending_uploads(conn)
    finally:
        conn.close()

    oldest = (now - timedelta(days=RETENTION_DAYS)).timestamp()
    for path in EXPORT_DIR.iterdir():
        try:
            if path.is_file() and path.stat().st_mtime <= oldest:
                path.unlink(missing_ok=True)
        except FileNotFoundError:
            continue
        except OSError:
            _LOG.exception("Could not remove an expired export.")
