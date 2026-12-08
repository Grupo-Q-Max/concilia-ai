"""
Modular API routes for Company Routine Saved Runs (3-day retention + extend)
and Accounting De-Para Mapping Rules (keyword -> Debit/Credit account).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException, Query

from app.auth import get_current_user
from app.database import get_connection

router = APIRouter(prefix="/api/bank/companies", tags=["Companies Extras"])

DEFAULT_TTL_DAYS = 3


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _fmt_utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc_iso(val: str) -> datetime:
    raw = str(val or "").strip()
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(raw[:26], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return _utc_now()


def _serialize_run(row: Any, now_dt: datetime) -> Dict[str, Any]:
    r = dict(row)
    exp_dt = _parse_utc_iso(r.get("expires_at", ""))
    rem_sec = max(0.0, (exp_dt - now_dt).total_seconds())
    return {
        "id": r["id"],
        "company_key": r["company_key"],
        "title": r["title"],
        "summary_text": r.get("summary_text") or "",
        "created_at": r.get("created_at") or "",
        "updated_at": r.get("updated_at") or "",
        "expires_at": r.get("expires_at") or "",
        "extensions_count": int(r.get("extensions_count") or 0),
        "hours_remaining": round(rem_sec / 3600.0, 1),
        "days_remaining": int(rem_sec // 86400),
    }


# ==================== SAVED COMPANY ROUTINE RUNS (3-DAY RETENTION) ====================

@router.get("/runs")
def list_company_runs(
    company_key: Optional[str] = Query(None),
    authorization: Optional[str] = Header(None),
):
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()
    now_iso = _fmt_utc_iso(now_dt)
    conn = get_connection()
    try:
        try:
            has_exp = conn.execute(
                "SELECT 1 FROM company_routine_runs WHERE expires_at <= ? LIMIT 1",
                (now_iso,),
            ).fetchone()
            if has_exp:
                with conn:
                    conn.execute("DELETE FROM company_routine_runs WHERE expires_at <= ?", (now_iso,))
        except Exception:
            pass

        if company_key:
            rows = conn.execute(
                """
                SELECT id, user_id, company_key, title, summary_text,
                       created_at, updated_at, expires_at, extensions_count
                FROM company_routine_runs
                WHERE user_id = ? AND company_key = ? AND expires_at > ?
                ORDER BY updated_at DESC
                LIMIT 30
                """,
                (auth_u["id"], company_key.upper(), now_iso),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, user_id, company_key, title, summary_text,
                       created_at, updated_at, expires_at, extensions_count
                FROM company_routine_runs
                WHERE user_id = ? AND expires_at > ?
                ORDER BY updated_at DESC
                LIMIT 50
                """,
                (auth_u["id"], now_iso),
            ).fetchall()
        return [_serialize_run(r, now_dt) for r in rows]
    finally:
        conn.close()


@router.get("/runs/{run_id}")
def get_company_run(run_id: str, authorization: Optional[str] = Header(None)):
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM company_routine_runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Sessão salva não encontrada ou já expirada.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado.")
        payload = json.loads(row["payload_json"])
        if row["company_key"] == "CONDOMINIO":
            from app.engine.condominio_processor import label_condominio_histories

            label_condominio_histories(payload)
        return {**_serialize_run(row, now_dt), "payload": payload}
    finally:
        conn.close()


@router.post("/runs")
def save_company_run(body: Dict[str, Any], authorization: Optional[str] = Header(None)):
    auth_u = get_current_user(authorization)
    company_key = str(body.get("company_key") or "").strip().upper()
    title = str(body.get("title") or "").strip()[:255]
    summary_text = str(body.get("summary_text") or "").strip()
    payload = body.get("payload")
    run_id = str(body.get("id") or "").strip() or f"crun_{uuid.uuid4().hex[:12]}"

    if not company_key or not title or payload is None:
        raise HTTPException(400, "company_key, title e payload são obrigatórios.")

    now_dt = _utc_now()
    now_iso = _fmt_utc_iso(now_dt)
    exp_iso = _fmt_utc_iso(now_dt + timedelta(days=DEFAULT_TTL_DAYS))
    payload_str = json.dumps(payload, default=str, ensure_ascii=False)

    conn = get_connection()
    try:
        existing = conn.execute(
            "SELECT id, user_id, expires_at, extensions_count FROM company_routine_runs WHERE id = ?",
            (run_id,),
        ).fetchone()
        with conn:
            if existing and existing["user_id"] == auth_u["id"]:
                conn.execute(
                    """
                    UPDATE company_routine_runs
                    SET title = ?, summary_text = ?, payload_json = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (title, summary_text, payload_str, now_iso, run_id, auth_u["id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO company_routine_runs (
                        id, user_id, company_key, title, summary_text, payload_json,
                        created_at, updated_at, expires_at, extensions_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (run_id, auth_u["id"], company_key, title, summary_text, payload_str, now_iso, now_iso, exp_iso),
                )
        saved = conn.execute(
            """
            SELECT id, user_id, company_key, title, summary_text,
                   created_at, updated_at, expires_at, extensions_count
            FROM company_routine_runs WHERE id = ?
            """,
            (run_id,),
        ).fetchone()
        return _serialize_run(saved, now_dt)
    finally:
        conn.close()


@router.post("/runs/{run_id}/extend")
def extend_company_run(
    run_id: str,
    body: Optional[Dict[str, Any]] = None,
    authorization: Optional[str] = Header(None),
):
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()
    now_iso = _fmt_utc_iso(now_dt)
    req_days = DEFAULT_TTL_DAYS
    if body and body.get("days") is not None:
        try:
            req_days = max(1, min(30, int(body.get("days"))))
        except (ValueError, TypeError):
            req_days = DEFAULT_TTL_DAYS

    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM company_routine_runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Sessão salva não encontrada ou já expirada.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado.")
        cur_exp = _parse_utc_iso(row["expires_at"])
        base_dt = cur_exp if cur_exp > now_dt else now_dt
        new_exp_iso = _fmt_utc_iso(base_dt + timedelta(days=req_days))
        new_ext = int(row["extensions_count"] or 0) + 1
        with conn:
            conn.execute(
                """
                UPDATE company_routine_runs
                SET expires_at = ?, extensions_count = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (new_exp_iso, new_ext, now_iso, run_id, auth_u["id"]),
            )
        updated = conn.execute(
            """
            SELECT id, user_id, company_key, title, summary_text,
                   created_at, updated_at, expires_at, extensions_count
            FROM company_routine_runs WHERE id = ?
            """,
            (run_id,),
        ).fetchone()
        return {**_serialize_run(updated, now_dt), "extended_days": req_days}
    finally:
        conn.close()


@router.delete("/runs/{run_id}")
def delete_company_run(run_id: str, authorization: Optional[str] = Header(None)):
    auth_u = get_current_user(authorization)
    conn = get_connection()
    try:
        row = conn.execute("SELECT id, user_id FROM company_routine_runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Sessão salva não encontrada.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado.")
        with conn:
            conn.execute("DELETE FROM company_routine_runs WHERE id = ? AND user_id = ?", (run_id, auth_u["id"]))
        return {"success": True, "deleted_id": run_id}
    finally:
        conn.close()


# ==================== ACCOUNTING DE-PARA MAPPING RULES ====================

@router.get("/mapping-rules")
def list_mapping_rules(
    company_key: Optional[str] = Query(None),
    authorization: Optional[str] = Header(None),
):
    auth_u = get_current_user(authorization)
    conn = get_connection()
    try:
        if company_key:
            rows = conn.execute(
                """
                SELECT id, company_key, keyword, debit_account, credit_account, standard_history, created_at
                FROM accounting_mapping_rules
                WHERE user_id = ? AND company_key = ?
                ORDER BY keyword ASC
                """,
                (auth_u["id"], company_key.upper()),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, company_key, keyword, debit_account, credit_account, standard_history, created_at
                FROM accounting_mapping_rules
                WHERE user_id = ?
                ORDER BY company_key ASC, keyword ASC
                """,
                (auth_u["id"],),
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@router.post("/mapping-rules")
def create_mapping_rule(body: Dict[str, Any], authorization: Optional[str] = Header(None)):
    auth_u = get_current_user(authorization)
    company_key = str(body.get("company_key") or "CONDOMINIO").strip().upper()
    keyword = str(body.get("keyword") or "").strip()[:255]
    debit_account = str(body.get("debit_account") or "").strip()[:100]
    credit_account = str(body.get("credit_account") or "").strip()[:100]
    standard_history = str(body.get("standard_history") or "").strip()[:255]

    if not keyword:
        raise HTTPException(400, "Informe a palavra-chave para a regra De-Para.")

    rid = f"rule_{uuid.uuid4().hex[:12]}"
    now_iso = _fmt_utc_iso(_utc_now())
    conn = get_connection()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO accounting_mapping_rules (
                    id, user_id, company_key, keyword, debit_account, credit_account, standard_history, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (rid, auth_u["id"], company_key, keyword, debit_account, credit_account, standard_history, now_iso),
            )
        return {
            "id": rid,
            "company_key": company_key,
            "keyword": keyword,
            "debit_account": debit_account,
            "credit_account": credit_account,
            "standard_history": standard_history,
            "created_at": now_iso,
        }
    finally:
        conn.close()


@router.delete("/mapping-rules/{rule_id}")
def delete_mapping_rule(rule_id: str, authorization: Optional[str] = Header(None)):
    auth_u = get_current_user(authorization)
    conn = get_connection()
    try:
        row = conn.execute("SELECT id, user_id FROM accounting_mapping_rules WHERE id = ?", (rule_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Regra não encontrada.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado.")
        with conn:
            conn.execute("DELETE FROM accounting_mapping_rules WHERE id = ? AND user_id = ?", (rule_id, auth_u["id"]))
        return {"success": True, "deleted_id": rule_id}
    finally:
        conn.close()
