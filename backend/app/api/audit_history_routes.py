"""Keep completed document audits available to their owner for a limited time."""

import json
import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder

from app.auth import get_current_user
from app.database import get_connection

router = APIRouter(prefix="/audit/history", tags=["Auditoria"])
_LOG = logging.getLogger(__name__)
_RETENTION = timedelta(days=3)
_FIELDS = "id, filename, chart_filename, created_at, expires_at"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def record_audit(user_id: str, filename: str, chart_filename: str | None, result: dict) -> dict:
    now = _now()
    entry = {
        "id": str(uuid4()),
        "filename": filename,
        "chart_filename": chart_filename,
        "created_at": _stamp(now),
        "expires_at": _stamp(now + _RETENTION),
    }
    try:
        payload = json.dumps(jsonable_encoder(result["reports"]), ensure_ascii=False, separators=(",", ":"))
        conn = get_connection()
        try:
            with conn:
                conn.execute(
                    """INSERT INTO audit_document_runs
                       (id, user_id, filename, chart_filename, created_at, expires_at, reports_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (entry["id"], user_id, filename, chart_filename, entry["created_at"], entry["expires_at"], payload),
                )
        finally:
            conn.close()
    except Exception as error:
        _LOG.warning("Could not save an audit to history (%s).", type(error).__name__)
        return {**result, "history_error": "Falha ao salvar no histórico. O resultado está disponível nesta página."}
    return {**result, "saved": entry}


def purge_audit_history() -> None:
    conn = get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM audit_document_runs WHERE expires_at <= ?", (_stamp(_now()),))
    finally:
        conn.close()


@router.get("")
def list_audits(user: dict = Depends(get_current_user)):
    conn = get_connection()
    try:
        rows = conn.execute(
            f"""SELECT {_FIELDS} FROM audit_document_runs
                WHERE user_id = ? AND expires_at > ? ORDER BY created_at DESC, id DESC""",
            (user["id"], _stamp(_now())),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def _active_audit(conn, audit_id: UUID, user_id: str, *, include_reports: bool = False):
    fields = _FIELDS + ", reports_json" if include_reports else _FIELDS
    row = conn.execute(
        f"SELECT {fields} FROM audit_document_runs WHERE id = ? AND user_id = ? AND expires_at > ?",
        (str(audit_id), user_id, _stamp(_now())),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Auditoria salva não encontrada ou prazo expirado.")
    return dict(row)


@router.get("/{audit_id}")
def get_audit(audit_id: UUID, user: dict = Depends(get_current_user)):
    conn = get_connection()
    try:
        entry = _active_audit(conn, audit_id, user["id"], include_reports=True)
        reports = json.loads(entry.pop("reports_json"))
        return {**entry, "reports": reports}
    finally:
        conn.close()


@router.post("/{audit_id}/extend")
def extend_audit(audit_id: UUID, user: dict = Depends(get_current_user)):
    conn = get_connection()
    try:
        for _ in range(3):
            with conn:
                entry = _active_audit(conn, audit_id, user["id"])
                previous = entry["expires_at"]
                expires = datetime.fromisoformat(previous.replace("Z", "+00:00"))
                updated = _stamp(expires + _RETENTION)
                cursor = conn.execute(
                    """UPDATE audit_document_runs SET expires_at = ?
                       WHERE id = ? AND user_id = ? AND expires_at = ? AND expires_at > ?""",
                    (updated, str(audit_id), user["id"], previous, _stamp(_now())),
                )
            if cursor.rowcount:
                return {**entry, "expires_at": updated}
        raise HTTPException(409, "O prazo foi alterado em outra sessão. Tente novamente.")
    finally:
        conn.close()


@router.delete("/{audit_id}")
def delete_audit(audit_id: UUID, user: dict = Depends(get_current_user)):
    conn = get_connection()
    try:
        with conn:
            cursor = conn.execute(
                "DELETE FROM audit_document_runs WHERE id = ? AND user_id = ? AND expires_at > ?",
                (str(audit_id), user["id"], _stamp(_now())),
            )
        if not cursor.rowcount:
            raise HTTPException(404, "Auditoria salva não encontrada ou prazo expirado.")
        return {"success": True}
    finally:
        conn.close()
