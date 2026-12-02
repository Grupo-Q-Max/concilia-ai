"""
Online Users Presence (in-memory, zero DB overhead) + Admin Activity Audit Logs.
"""

from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException, Query

from app.auth import get_current_user
from app.database import get_connection

router = APIRouter(prefix="/api/activity", tags=["Activity & Presence"])

_ONLINE_LOCK = threading.Lock()
_ONLINE_USERS: Dict[str, Dict[str, Any]] = {}
_ONLINE_TTL_SEC = 180.0  # 3 minutes


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def touch_online_user(
    user: Dict[str, Any],
    current_module: Optional[str] = None,
) -> None:
    """Marks a user as currently active online in memory."""
    uid = str(user.get("id") or "").strip()
    if not uid:
        return
    now_ts = time.time()
    with _ONLINE_LOCK:
        prev = _ONLINE_USERS.get(uid) or {}
        _ONLINE_USERS[uid] = {
            "id": uid,
            "name": user.get("name") or prev.get("name") or "",
            "email": user.get("email") or prev.get("email") or "",
            "role": user.get("role") or prev.get("role") or "ANALYST",
            "current_module": current_module or prev.get("current_module") or "Painel",
            "last_seen_ts": now_ts,
            "last_seen_iso": _utc_now_iso(),
        }


def get_online_users_snapshot() -> List[Dict[str, Any]]:
    now_ts = time.time()
    out: List[Dict[str, Any]] = []
    with _ONLINE_LOCK:
        expired = [uid for uid, info in _ONLINE_USERS.items() if (now_ts - info["last_seen_ts"]) > _ONLINE_TTL_SEC]
        for uid in expired:
            _ONLINE_USERS.pop(uid, None)
        for info in _ONLINE_USERS.values():
            ago = max(0, int(now_ts - info["last_seen_ts"]))
            out.append(
                {
                    "id": info["id"],
                    "name": info["name"],
                    "email": info["email"],
                    "role": info["role"],
                    "current_module": info["current_module"],
                    "last_seen_iso": info["last_seen_iso"],
                    "seconds_ago": ago,
                }
            )
    out.sort(key=lambda x: x["seconds_ago"])
    return out


def _write_activity_sync(
    user_id: str,
    user_name: str,
    user_email: str,
    action: str,
    module: str,
    details: str,
) -> None:
    conn = None
    try:
        conn = get_connection()
        with conn:
            conn.execute(
                """
                INSERT INTO user_activity_logs (
                    id, user_id, user_name, user_email, action, module, details, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"act_{uuid.uuid4().hex[:12]}",
                    user_id,
                    user_name[:255],
                    user_email[:255],
                    action[:100],
                    module[:64],
                    details[:1000],
                    _utc_now_iso(),
                ),
            )
    except Exception:
        pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def record_user_activity_async(
    user: Dict[str, Any],
    action: str,
    module: str,
    details: str = "",
) -> None:
    """Persists a user activity log entry in a daemon thread so HTTP latency is unaffected."""
    uid = str(user.get("id") or "").strip()
    if not uid:
        return
    threading.Thread(
        target=_write_activity_sync,
        args=(
            uid,
            str(user.get("name") or ""),
            str(user.get("email") or ""),
            action,
            module,
            details,
        ),
        daemon=True,
    ).start()


def describe_api_action(method: str, path: str) -> Optional[tuple]:
    """Maps an authenticated mutating API route to (action_code, module, human_label)."""
    p = path.lower().rstrip("/")
    m = method.upper()
    if m not in ("POST", "PUT", "PATCH", "DELETE"):
        return None
    if p.startswith("/api/activity/heartbeat"):
        return None
    if p == "/api/upload":
        return ("UPLOAD_RAZAO", "RAZAO", "Importou arquivo de Razão Contábil")
    if "/jobs/" in p and p.endswith("/extend"):
        return ("PRORROGAR_RAZAO", "RAZAO", "Prorrogou prazo de retenção do Razão (+3 dias)")
    if p.startswith("/api/jobs") and m == "DELETE":
        return ("EXCLUIR_RAZAO", "RAZAO", "Excluiu documento(s) do Razão")
    if "/manual-match" in p:
        return ("CONCILIACAO_MANUAL", "RAZAO", "Realizou conciliação manual no Razão")
    if "/undo" in p:
        return ("DESFAZER_CONCILIACAO", "RAZAO", "Desfez conciliação no Razão")
    if "/bank/companies/condominio/process" in p:
        return ("CONDOMINIO_PROCESSAR", "EMPRESAS", "Processou conciliação de Condomínio (Consolidado × Extratos)")
    if "/bank/companies/condominio/export-excel" in p:
        return ("CONDOMINIO_EXPORTAR", "EMPRESAS", "Exportou planilha Excel de Condomínio (aba Lançamento)")
    if "/bank/companies/maria-do-bolo/process" in p:
        return ("MARIA_DO_BOLO_PROCESSAR", "EMPRESAS", "Converteu/conferiu PDF da Maria do Bolo")
    if "/bank/companies/maria-do-bolo/export-excel" in p:
        return ("MARIA_DO_BOLO_EXPORTAR", "EMPRESAS", "Exportou Excel da Maria do Bolo")
    if "/bank/companies/elyon/process" in p:
        return ("ELYON_PROCESSAR", "EMPRESAS", "Processou rotina bancária ELYON")
    if "/bank/companies/elyon/export-excel" in p:
        return ("ELYON_EXPORTAR", "EMPRESAS", "Exportou Excel da ELYON")
    if "/bank/companies/associacoes/process" in p:
        return ("ASSOCIACOES_PROCESSAR", "EMPRESAS", "Consolidou/transformou extratos de Associações")
    if "/bank/companies/associacoes/export-excel" in p:
        return ("ASSOCIACOES_EXPORTAR", "EMPRESAS", "Exportou Excel de Associações")
    if "/bank/companies/runs" in p and p.endswith("/extend"):
        return ("PRORROGAR_SESSAO", "EMPRESAS", "Prorrogou prazo de sessão salva (+3 dias)")
    if "/bank/companies/mapping-rules" in p and m == "POST":
        return ("CRIAR_REGRA_DEPARA", "EMPRESAS", "Cadastrou regra De-Para de conta contábil")
    if "/bank/reconcile" in p:
        return ("CONCILIACAO_BANCARIA", "BANCO", "Executou Conciliação Bancária (Extrato × Razão)")
    if "/bank/reconciliations/" in p and p.endswith("/extend"):
        return ("PRORROGAR_BANCO", "BANCO", "Prorrogou prazo de Conciliação Bancária (+3 dias)")
    if "/bank/reconciliations/" in p and m == "DELETE":
        return ("EXCLUIR_BANCO", "BANCO", "Excluiu Conciliação Bancária salva")
    if "/bank/convert-pdf" in p:
        return ("CONVERTER_PDF", "BANCO", "Converteu extrato bancário PDF para Excel")
    if "/balance-sheet/maps" in p and p.endswith("/extend"):
        return ("PRORROGAR_MAPA", "MAPA", "Prorrogou prazo do Mapa de Conciliação (+3 dias)")
    if "/balance-sheet/maps" in p and m == "DELETE":
        return ("EXCLUIR_MAPA", "MAPA", "Excluiu Mapa de Conciliação")
    if "/balance-sheet/maps" in p and m == "POST":
        return ("SALVAR_MAPA", "MAPA", "Salvou/atualizou Mapa de Conciliação")
    if "/balance-sheet/upload" in p:
        return ("UPLOAD_BALANCETE", "MAPA", "Importou Balancete no Mapa de Conciliação")
    if "/auth/users" in p:
        return ("GERENCIAR_USUARIOS", "SISTEMA", "Criou ou atualizou usuário do sistema")
    return None


@router.post("/heartbeat")
def heartbeat_endpoint(
    body: Optional[Dict[str, Any]] = None,
    authorization: Optional[str] = Header(None),
):
    """Atualiza presença online do usuário autenticado e retorna lista de usuários ativos."""
    user = get_current_user(authorization)
    mod = str((body or {}).get("module") or "Painel").strip()[:60]
    touch_online_user(user, current_module=mod)
    online = get_online_users_snapshot()
    return {
        "ok": True,
        "online_count": len(online),
        "online_users": online,
    }


@router.get("/online")
def list_online_users_endpoint(authorization: Optional[str] = Header(None)):
    """Lista usuários ativos nos últimos 3 minutos."""
    user = get_current_user(authorization)
    touch_online_user(user)
    online = get_online_users_snapshot()
    return {
        "online_count": len(online),
        "online_users": online,
    }


@router.get("/logs")
def list_activity_logs_endpoint(
    user_id: Optional[str] = Query(None),
    module: Optional[str] = Query(None),
    limit: int = Query(150, ge=1, le=500),
    authorization: Optional[str] = Header(None),
):
    """Retorna o histórico completo de atividades da equipe (apenas para perfil ADMIN)."""
    current = get_current_user(authorization)
    if current.get("role") != "ADMIN":
        raise HTTPException(403, "Acesso restrito ao Administrador.")

    conn = get_connection()
    try:
        clauses: List[str] = []
        params: List[Any] = []
        if user_id and user_id != "ALL":
            clauses.append("user_id = ?")
            params.append(user_id)
        if module and module != "ALL":
            clauses.append("module = ?")
            params.append(module.upper())

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"""
            SELECT id, user_id, user_name, user_email, action, module, details, created_at
            FROM user_activity_logs
            {where_sql}
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (*params, limit),
        ).fetchall()

        today_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        today_counts_rows = conn.execute(
            """
            SELECT user_id, user_name, user_email, COUNT(*) as actions_today, MAX(created_at) as last_action_at
            FROM user_activity_logs
            WHERE created_at LIKE ?
            GROUP BY user_id, user_name, user_email
            ORDER BY actions_today DESC
            """,
            (f"{today_prefix}%",),
        ).fetchall()

        users_rows = conn.execute(
            "SELECT id, name, email, role, is_active FROM users ORDER BY name ASC"
        ).fetchall()

        return {
            "online_users": get_online_users_snapshot(),
            "today_summary": [dict(r) for r in today_counts_rows],
            "users": [dict(u) for u in users_rows],
            "logs": [dict(r) for r in rows],
        }
    finally:
        conn.close()
