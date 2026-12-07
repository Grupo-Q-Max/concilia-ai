"""Balance sheet maps and retained snapshots."""

import json
import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from app.auth import require_authenticated_user
from app.config import EXPORT_DIR
from app.database import get_connection
from app.operations_security_v5 import validate_uploaded_file_v5
from app.retention import (
    RETENTION_DAYS as DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS,
    describe_retention as _enrich_retention_fields, format_expiration as _fmt_utc_iso,
    is_expired, parse_expiration, utc_now as _utc_now,
)


router = APIRouter()

# ==============================================================================
# MÓDULO MAPA DE CONCILIAÇÃO CONTÁBIL (BALANCETE Q-MAX)
# ==============================================================================

@router.post("/balance-sheet/upload", dependencies=[Depends(require_authenticated_user)])
def balance_sheet_upload_endpoint(
    file: UploadFile = File(...)
):
    """
    Realiza o upload e parsing automático do balancete contábil Q-MAX:
    - Extrai metadados (Empresa em B1, CNPJ em B2, Período em B3)
    - Lê tabela de contas a partir da linha 8
    - Identifica contas analíticas de Ativo (1) e Passivo/PL (2)
    - Retorna a lista de contas para geração automática das fichas de conciliação
    """
    from app.engine.balance_sheet_parser import parse_qmax_balance_sheet
    import tempfile

    suffix = validate_uploaded_file_v5(file, allowed={".xlsx", ".xls", ".xlsm", ".csv", ".xml"})["suffix"]
    if suffix not in (".xlsx", ".xls", ".xlsm", ".csv", ".xml"):
        raise HTTPException(400, "Formato do balancete não suportado. Envie um arquivo Excel (.xlsx, .xls, .xlsm), XML (.xml) ou CSV.")

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp_f:
        shutil.copyfileobj(file.file, tmp_f)
        tmp_path = tmp_f.name

    try:
        parsed = parse_qmax_balance_sheet(tmp_path)
        return parsed
    except Exception as exc:
        raise HTTPException(400, f"Falha ao ler o balancete: {str(exc)}")
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


@router.post("/balance-sheet/upload-dywidag", dependencies=[Depends(require_authenticated_user)])
def balance_sheet_upload_dywidag_endpoint(
    completo_file: UploadFile = File(...),
    analitico_file: UploadFile = File(...),
):
    """
    Realiza o upload e parsing do Mapa de Conciliação no modo DYWIDAG (2 arquivos):
    - `completo_file`: Balancete Completo com todas as contas (popula a aba Balancete)
    - `analitico_file`: Balancete Analítico com as contas que receberão Fichas de Conciliação
      (usando 'Saldo atual' / 'Saldo base' nos grupos 1 e 2)
    Aceita XML SpreadsheetML (Protheus), .xlsx, .xls, .xlsm e .csv.
    """
    from app.engine.balance_sheet_parser import parse_dywidag_balance_sheets
    import tempfile

    allowed_exts = (".xml", ".xlsx", ".xls", ".xlsm", ".csv")
    comp_suffix = validate_uploaded_file_v5(completo_file, allowed_exts)["suffix"]
    ana_suffix = validate_uploaded_file_v5(analitico_file, allowed_exts)["suffix"]

    if comp_suffix not in allowed_exts:
        raise HTTPException(400, "Formato do arquivo COMPLETO não suportado. Envie .xml, .xlsx, .xls, .xlsm ou .csv.")
    if ana_suffix not in allowed_exts:
        raise HTTPException(400, "Formato do arquivo ANALÍTICO não suportado. Envie .xml, .xlsx, .xls, .xlsm ou .csv.")

    tmp_comp = ""
    tmp_ana = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=comp_suffix) as f1:
            shutil.copyfileobj(completo_file.file, f1)
            tmp_comp = f1.name
        with tempfile.NamedTemporaryFile(delete=False, suffix=ana_suffix) as f2:
            shutil.copyfileobj(analitico_file.file, f2)
            tmp_ana = f2.name

        parsed = parse_dywidag_balance_sheets(tmp_comp, tmp_ana)
        return parsed
    except Exception as exc:
        raise HTTPException(400, f"Falha ao ler os arquivos DYWIDAG: {str(exc)}")
    finally:
        for p in (tmp_comp, tmp_ana):
            if p:
                try:
                    os.remove(p)
                except OSError:
                    pass


@router.post("/balance-sheet/export-excel", dependencies=[Depends(require_authenticated_user)])
def balance_sheet_export_excel_endpoint(
    project_data: Dict[str, Any]
):
    """
    Gera a planilha completa em Excel com:
    - Aba Capa & Informações Gerais
    - Aba Índice / Painel de Fichas
    - Aba Balancete com colunas VERIFICAR e DOCS
    - Uma aba para cada Ficha de Conciliação com fórmulas vivas do Excel
    """
    from app.engine.balance_sheet_exporter import export_balance_sheet_map_to_excel

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    meta = project_data.get("metadata", {})
    comp = meta.get("company_name", "Empresa")[:30]
    safe_comp = re.sub(r"[^A-Za-z0-9_-]", "_", comp)
    out_filename = f"Mapa_Conciliacao_{safe_comp}_{uuid.uuid4().hex[:6]}.xlsx"
    out_path = EXPORT_DIR / f"{uuid.uuid4().hex}_{out_filename}"

    try:
        export_balance_sheet_map_to_excel(project_data, str(out_path))
        return FileResponse(
            path=str(out_path),
            background=BackgroundTask(out_path.unlink, missing_ok=True),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
    except Exception as exc:
        raise HTTPException(500, f"Erro ao gerar planilha do Mapa de Conciliação: {str(exc)}")


@router.post("/balance-sheet/export-zip", dependencies=[Depends(require_authenticated_user)])
def balance_sheet_export_zip_endpoint(
    project_data: Dict[str, Any]
):
    """
    Gera um pacote .ZIP contendo:
    - O arquivo Excel (.xlsx) completo com todas as fichas e fórmulas
    - Pasta 'documentos_suporte/' organizada com os comprovantes anexados
    """
    import zipfile
    from app.engine.balance_sheet_exporter import export_balance_sheet_map_to_excel
    import base64

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    meta = project_data.get("metadata", {})
    comp = meta.get("company_name", "Empresa")[:30]
    safe_comp = re.sub(r"[^A-Za-z0-9_-]", "_", comp)
    zip_filename = f"Mapa_Conciliacao_{safe_comp}_{uuid.uuid4().hex[:6]}.zip"
    zip_path = EXPORT_DIR / f"{uuid.uuid4().hex}_{zip_filename}"

    xlsx_path = EXPORT_DIR / f"temp_{uuid.uuid4().hex}.xlsx"

    try:
        export_balance_sheet_map_to_excel(project_data, str(xlsx_path))

        with zipfile.ZipFile(str(zip_path), "w", zipfile.ZIP_DEFLATED) as zf:
            # 1. Adiciona o Excel
            zf.write(str(xlsx_path), arcname=f"Mapa_Conciliacao_{safe_comp}.xlsx")

            # 2. Adiciona os documentos suporte
            fichas = project_data.get("fichas", [])
            for f in fichas:
                c_code = f.get("code", "")
                c_class = f.get("classification", "")
                folder = f"documentos_suporte/{c_code}_{re.sub(r'[^A-Za-z0-9_.-]', '_', c_class)}"

                for d in f.get("documents", []):
                    d_name = d.get("name", "documento.pdf")
                    d_b64 = d.get("base64", "")
                    if d_b64:
                        try:
                            # Remove header se houver
                            if "," in d_b64:
                                d_b64 = d_b64.split(",", 1)[1]
                            b_data = base64.b64decode(d_b64)
                            zf.writestr(f"{folder}/{d_name}", b_data)
                        except Exception:
                            pass

        return FileResponse(
            path=str(zip_path),
            background=BackgroundTask(zip_path.unlink, missing_ok=True),
            filename=zip_filename,
            media_type="application/zip"
        )
    except Exception as exc:
        raise HTTPException(500, f"Erro ao gerar pacote ZIP: {str(exc)}")
    finally:
        try:
            if xlsx_path.exists():
                os.remove(str(xlsx_path))
        except OSError:
            pass


# ==============================================================================
# PERSISTÊNCIA DE MAPAS DE CONCILIAÇÃO (RETENÇÃO DE 3 DIAS + PRORROGAÇÃO)
# ==============================================================================

def _parse_utc_iso(ts: str) -> datetime:
    try:
        return parse_expiration(ts)
    except ValueError:
        return _utc_now()


def _serialize_bs_map_summary(row: Any, now_dt: datetime) -> Dict[str, Any]:
    r = dict(row)
    exp_dt = _parse_utc_iso(r.get("expires_at", ""))
    rem_sec = max(0.0, (exp_dt - now_dt).total_seconds())
    return {
        "id": r["id"],
        "company_name": r.get("company_name") or "",
        "cnpj": r.get("cnpj") or "",
        "period": r.get("period") or "",
        "filename": r.get("filename") or "",
        "source_mode": r.get("source_mode") or "STANDARD",
        "accounts_count": int(r.get("accounts_count") or 0),
        "fichas_count": int(r.get("fichas_count") or 0),
        "reconciled_count": int(r.get("reconciled_count") or 0),
        "created_at": r.get("created_at") or "",
        "updated_at": r.get("updated_at") or "",
        "expires_at": r.get("expires_at") or "",
        "extensions_count": int(r.get("extensions_count") or 0),
        "hours_remaining": round(rem_sec / 3600.0, 1),
        "days_remaining": int(rem_sec // 86400),
    }


def _compute_bs_map_stats(accounts: List[Dict[str, Any]], fichas: Dict[str, Any]) -> Tuple[int, int, int]:
    ana_accounts = [
        a for a in accounts
        if a.get("is_analytical")
        and int(a.get("group") or 0) in (1, 2)
        and round(float(a.get("final_balance") or 0.0), 2) != 0
    ]
    reconciled = 0
    for acc in ana_accounts:
        code = str(acc.get("code") or "")
        f = fichas.get(code) if isinstance(fichas, dict) else None
        if not f:
            continue
        items = f.get("items") or []
        sum_d = sum(float(it.get("debit") or 0.0) for it in items)
        sum_c = sum(float(it.get("credit") or 0.0) for it in items)
        ficha_bal = sum_d - sum_c
        bs_bal = float(acc.get("final_balance") or 0.0)
        is_bal = abs(ficha_bal - bs_bal) < 0.01
        has_support = bool(f.get("documents")) or bool(str(f.get("support_doc_note") or "").strip()) or bool(str(f.get("observations") or "").strip())
        if is_bal and has_support:
            reconciled += 1
    return len(accounts), len(ana_accounts), reconciled


@router.get("/balance-sheet/maps")
def list_balance_sheet_maps_endpoint(authorization: Optional[str] = Header(None)):
    """Lista os Mapas de Conciliação salvos do usuário (retidos por 3 dias, prorrogáveis)."""
    from app.auth import get_current_user
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()
    now_iso = _fmt_utc_iso(now_dt)

    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT id, user_id, company_name, cnpj, period, filename, source_mode,
                   accounts_count, fichas_count, reconciled_count,
                   created_at, updated_at, expires_at, extensions_count
            FROM balance_sheet_maps
            WHERE user_id = ? AND expires_at > ?
            ORDER BY updated_at DESC
            LIMIT 50
            """,
            (auth_u["id"], now_iso),
        ).fetchall()
        return [_serialize_bs_map_summary(r, now_dt) for r in rows]
    finally:
        conn.close()


@router.get("/balance-sheet/maps/{map_id}")
def get_balance_sheet_map_endpoint(map_id: str, authorization: Optional[str] = Header(None)):
    """Carrega um Mapa de Conciliação salvo completo pelo ID."""
    from app.auth import get_current_user
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()
    now_iso = _fmt_utc_iso(now_dt)

    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM balance_sheet_maps WHERE id = ?",
            (map_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Mapa de conciliação não encontrado ou já expirado.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado: este mapa pertence a outro usuário.")
        summary = _serialize_bs_map_summary(row, now_dt)
        try:
            payload = json.loads(row["payload_json"])
        except Exception:
            payload = {}
        return {**summary, "payload": payload}
    finally:
        conn.close()


@router.post("/balance-sheet/maps")
def save_balance_sheet_map_endpoint(
    body: Dict[str, Any],
    authorization: Optional[str] = Header(None),
):
    """
    Salva (cria ou atualiza) um Mapa de Conciliação do usuário.
    Novos mapas ficam salvos por 3 dias; atualizações preservam o prazo vigente.
    """
    from app.auth import get_current_user
    from datetime import timedelta
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()
    now_iso = _fmt_utc_iso(now_dt)

    map_id = str(body.get("id") or "").strip()
    metadata = body.get("metadata") or {}
    accounts = body.get("accounts") or []
    fichas = body.get("fichas") or {}
    filename = str(body.get("filename") or body.get("uploadedFilename") or "").strip()
    selected_code = str(body.get("selectedAccountCode") or "").strip()

    company_name = str(metadata.get("company_name") or "").strip() or "EMPRESA CONTÁBIL"
    cnpj = str(metadata.get("cnpj") or "").strip()
    period = str(metadata.get("period") or "").strip()
    source_mode = str(metadata.get("source_mode") or "STANDARD").strip().upper()
    if source_mode not in ("STANDARD", "DYWIDAG"):
        source_mode = "STANDARD"

    accounts_count, fichas_count, reconciled_count = _compute_bs_map_stats(accounts, fichas)
    payload_obj = {
        "metadata": metadata,
        "accounts": accounts,
        "fichas": fichas,
        "selectedAccountCode": selected_code,
        "uploadedFilename": filename,
    }
    payload_json = json.dumps(payload_obj, ensure_ascii=False)

    conn = get_connection()
    try:
        existing = None
        if map_id:
            existing = conn.execute(
                "SELECT * FROM balance_sheet_maps WHERE id = ?",
                (map_id,),
            ).fetchone()
            if existing and existing["user_id"] != auth_u["id"]:
                raise HTTPException(403, "Acesso negado: este mapa pertence a outro usuário.")

        if existing:
            with conn:
                conn.execute(
                    """
                    UPDATE balance_sheet_maps
                    SET company_name = ?, cnpj = ?, period = ?, filename = ?, source_mode = ?,
                        accounts_count = ?, fichas_count = ?, reconciled_count = ?,
                        payload_json = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        company_name,
                        cnpj,
                        period,
                        filename,
                        source_mode,
                        accounts_count,
                        fichas_count,
                        reconciled_count,
                        payload_json,
                        now_iso,
                        map_id,
                        auth_u["id"],
                    ),
                )
            row = conn.execute("SELECT * FROM balance_sheet_maps WHERE id = ?", (map_id,)).fetchone()
            return _serialize_bs_map_summary(row, now_dt)
        else:
            new_id = f"bsmap_{uuid.uuid4().hex[:12]}"
            expires_iso = _fmt_utc_iso(now_dt + timedelta(days=DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS))
            with conn:
                conn.execute(
                    """
                    INSERT INTO balance_sheet_maps (
                        id, user_id, company_name, cnpj, period, filename, source_mode,
                        accounts_count, fichas_count, reconciled_count, payload_json,
                        created_at, updated_at, expires_at, extensions_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        new_id,
                        auth_u["id"],
                        company_name,
                        cnpj,
                        period,
                        filename,
                        source_mode,
                        accounts_count,
                        fichas_count,
                        reconciled_count,
                        payload_json,
                        now_iso,
                        now_iso,
                        expires_iso,
                    ),
                )
            row = conn.execute("SELECT * FROM balance_sheet_maps WHERE id = ?", (new_id,)).fetchone()
            return _serialize_bs_map_summary(row, now_dt)
    finally:
        conn.close()


@router.post("/balance-sheet/maps/{map_id}/extend")
def extend_balance_sheet_map_endpoint(
    map_id: str,
    body: Optional[Dict[str, Any]] = None,
    authorization: Optional[str] = Header(None),
):
    """Prorroga o prazo de retenção de um Mapa de Conciliação salvo (padrão +3 dias)."""
    from app.auth import get_current_user
    from datetime import timedelta
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()
    now_iso = _fmt_utc_iso(now_dt)

    req_days = DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS
    if body and body.get("days") is not None:
        try:
            req_days = max(1, min(30, int(body.get("days"))))
        except (ValueError, TypeError):
            req_days = DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS

    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM balance_sheet_maps WHERE id = ?", (map_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Mapa de conciliação não encontrado ou já expirado.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado: este mapa pertence a outro usuário.")

        cur_exp = _parse_utc_iso(row["expires_at"])
        base_dt = cur_exp if cur_exp > now_dt else now_dt
        new_exp_dt = base_dt + timedelta(days=req_days)
        new_exp_iso = _fmt_utc_iso(new_exp_dt)
        new_ext_count = int(row["extensions_count"] or 0) + 1

        with conn:
            conn.execute(
                """
                UPDATE balance_sheet_maps
                SET expires_at = ?, extensions_count = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (new_exp_iso, new_ext_count, now_iso, map_id, auth_u["id"]),
            )
        updated = conn.execute("SELECT * FROM balance_sheet_maps WHERE id = ?", (map_id,)).fetchone()
        return {
            **_serialize_bs_map_summary(updated, now_dt),
            "extended_days": req_days,
        }
    finally:
        conn.close()


@router.delete("/balance-sheet/maps/{map_id}")
def delete_balance_sheet_map_endpoint(map_id: str, authorization: Optional[str] = Header(None)):
    """Remove um Mapa de Conciliação salvo do usuário."""
    from app.auth import get_current_user
    auth_u = get_current_user(authorization)

    conn = get_connection()
    try:
        row = conn.execute("SELECT id, user_id FROM balance_sheet_maps WHERE id = ?", (map_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Mapa de conciliação não encontrado.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado: este mapa pertence a outro usuário.")
        with conn:
            conn.execute("DELETE FROM balance_sheet_maps WHERE id = ? AND user_id = ?", (map_id, auth_u["id"]))
        return {"success": True, "deleted_id": map_id}
    finally:
        conn.close()
