"""Bank statements, reconciliation and company-specific processing."""

import json
import os
import re
import shutil
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from app.auth import require_authenticated_user
from app.config import EXPORT_DIR
from app.database import get_connection
from app.operations_security_v5 import validate_upload_batch, validate_uploaded_file_v5
from app.retention import (
    RETENTION_DAYS as DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS,
    describe_retention as _enrich_retention_fields, format_expiration as _fmt_utc_iso,
    is_expired, parse_expiration, utc_now as _utc_now,
)


router = APIRouter()

# ==============================================================================
# CONCILIA_AI - CONCILIAÇÃO BANCÁRIA & CONVERSÃO DE EXTRATO BANCÁRIO
# ==============================================================================

BANK_STATEMENT_EXTENSIONS = {".pdf", ".xls", ".xlsx", ".xlsm", ".csv", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}


def _parse_bank_upload(upload, *, require_scan_review=False, scan_review=None):
    from tempfile import TemporaryDirectory

    from app.engine.bank_extractor import parse_bank_statement_file

    metadata = validate_uploaded_file_v5(upload, allowed=BANK_STATEMENT_EXTENSIONS)
    with TemporaryDirectory(prefix="concilia-extrato-") as directory:
        path = Path(directory) / f"extrato{metadata['suffix']}"
        with path.open("wb") as target:
            shutil.copyfileobj(upload.file, target)
        return parse_bank_statement_file(
            str(path), require_review=require_scan_review, scan_review=scan_review,
        )


@router.post("/bank/convert-pdf-to-excel-batch", dependencies=[Depends(require_authenticated_user)])
def convert_bank_pdfs_batch_to_excel_endpoint(
    files: List[UploadFile] = File(...)
):
    """
    Converte múltiplos extratos bancários (PDF, Excel ou CSV) de uma vez em um único Excel
    com aba 'Resumo' + 1 aba estruturada por arquivo.
    """
    from app.engine.bank_extractor import (
        parse_bank_statement_file,
        convert_multiple_bank_statements_to_excel,
    )
    import tempfile

    parsed_items = []
    out_path = None
    try:
        valid_files = [file for file in files if file and file.filename]
        if not valid_files:
            raise HTTPException(400, "Envie ao menos um extrato para converter.")
        metadata = validate_upload_batch(valid_files, allowed={".pdf", ".xls", ".xlsx", ".csv"})
        with tempfile.TemporaryDirectory(prefix="concilia-extratos-") as directory:
            for index, (upload, entry) in enumerate(zip(valid_files, metadata)):
                path = Path(directory) / f"{index}{entry['suffix']}"
                with path.open("wb") as target:
                    shutil.copyfileobj(upload.file, target)
                parsed_items.append((entry["filename"], parse_bank_statement_file(str(path))))

        out_filename = f"Extratos_Convertidos_Lote_{len(parsed_items)}_arquivos.xlsx"
        EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        out_path = EXPORT_DIR / f"{uuid.uuid4()}_{out_filename}"
        convert_multiple_bank_statements_to_excel(parsed_items, str(out_path))

        return FileResponse(
            path=str(out_path),
            background=BackgroundTask(out_path.unlink, missing_ok=True),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao converter extratos em lote: {str(exc)}")


@router.post("/bank/convert-pdf-to-excel", dependencies=[Depends(require_authenticated_user)])
def convert_bank_pdf_to_excel_endpoint(
    file: UploadFile = File(...)
):
    """
    Converte um extrato bancário em PDF ou Excel para a planilha estruturada:
    Data | Lançamento | Razão Social | CNPJ/CPF | Valor (R$) | Saldo (R$)
    """
    from app.engine.bank_extractor import parse_bank_statement_file, convert_bank_statement_to_excel
    import tempfile

    suffix = validate_uploaded_file_v5(file, allowed={".pdf", ".xls", ".xlsx", ".csv"})["suffix"]
    if suffix not in (".pdf", ".xls", ".xlsx", ".csv"):
        raise HTTPException(400, "Formato não suportado. Envie um extrato em PDF, Excel (.xlsx, .xls) ou CSV.")

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp_in:
        shutil.copyfileobj(file.file, tmp_in)
        tmp_in_path = tmp_in.name

    try:
        parsed = parse_bank_statement_file(tmp_in_path)
        base_name = Path(file.filename or "extrato").stem
        safe_base = re.sub(r"[^A-Za-z0-9_-]", "_", base_name)[:50]
        out_filename = f"Extrato_{safe_base}_Estruturado.xlsx"
        out_path = EXPORT_DIR / f"{uuid.uuid4()}_{out_filename}"

        EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        convert_bank_statement_to_excel(parsed, str(out_path))

        return FileResponse(
            path=str(out_path),
            background=BackgroundTask(out_path.unlink, missing_ok=True),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao processar extrato bancário: {str(exc)}")
    finally:
        try:
            os.remove(tmp_in_path)
        except OSError:
            pass


@router.post("/bank/reconcile")
def bank_reconcile_endpoint(
    statement_file: UploadFile = File(...),
    ledger_file: Optional[UploadFile] = File(None),
    job_id: Optional[str] = Form(None),
    account_code: Optional[str] = Form("1.1.1.02.000003 – Banco"),
    company_name: Optional[str] = Form(None),
    group_ledger_entries: bool = Form(True),
    scan_review: Optional[str] = Form(None),
    authorization: Optional[str] = Header(None)
):
    """
    Realiza a conferência do extrato bancário com o razão contábil da conta bancária:
    1. Conferência dos saldos (Inicial, Final, Diferença)
    2. Conferência das movimentações (1:1, N:1, 1:N)
    3. Pontos de atenção contábil e recomendações
    4. Posição final e laudo de conciliação
    """
    from app.auth import get_current_user, assert_job_owner
    auth_u = get_current_user(authorization)
    b_user_id = auth_u["id"]
    if bool(job_id) == bool(ledger_file and ledger_file.filename):
        raise HTTPException(422, "Selecione um Razão do histórico ou envie um arquivo de Razão.")

    from app.engine.document_ocr import DocumentOcrError, ReviewRequired
    from app.engine.bank_reconciler import run_bank_reconciliation
    import tempfile

    conn = None
    try:
        # 1. Process Bank Statement
        parsed_statement = _parse_bank_upload(
            statement_file, require_scan_review=True, scan_review=scan_review,
        )

        # 2. Process or Load Ledger
        conn = get_connection()
        ledger_txs = []
        led_init = Decimal("0.00")
        led_final = Decimal("0.00")
        comp_name = company_name or parsed_statement.get("company_name") or "EMPRESA"
        acc_code = account_code or "1.1.1.02.000003"
        led_filename = ""
        ledger_has_declared_balances = False

        if job_id:
            assert_job_owner(conn, job_id, auth_u)
            job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not job:
                raise HTTPException(404, "Razão contábil informado não encontrado.")
            led_init = Decimal(str(job["initial_balance"] or "0.00"))
            led_final = Decimal(str(job["final_reported_balance"] or "0.00"))
            comp_name = company_name or job["company_name"] or comp_name
            acc_code = account_code or job["account_code"] or acc_code
            led_filename = job["filename"]
            ledger_metadata = json.loads(job["metadata_json"] or "{}")
            if ledger_metadata.get("consolidation_mode") == "branches":
                raise HTTPException(409, "Selecione o Razão individual da filial para comparar com o extrato.")
            ledger_has_declared_balances = bool(ledger_metadata.get("reported_balances_verified"))

            tx_rows = conn.execute("SELECT * FROM transactions WHERE job_id = ? ORDER BY row_index", (job_id,)).fetchall()
            for r in tx_rows:
                ledger_txs.append({
                    "id": r["id"],
                    "trans_date": r["trans_date"],
                    "history": r["history"],
                    "trans_type": r["trans_type"],
                    "amount": Decimal(str(r["amount"])),
                    "extracted_supplier": r["extracted_supplier"],
                    "extracted_nf": r["extracted_nf"]
                })
        elif ledger_file and ledger_file.filename:
            led_suffix = validate_uploaded_file_v5(ledger_file)["suffix"]
            with tempfile.NamedTemporaryFile(delete=False, suffix=led_suffix) as tmp_led:
                shutil.copyfileobj(ledger_file.file, tmp_led)
                tmp_led_path = tmp_led.name

            try:
                from app.engine.parser import parse_accounting_ledger
                parsed_ledger = parse_accounting_ledger(tmp_led_path)
                meta = parsed_ledger["metadata"]
                comp_name = company_name or meta.get("company_name") or comp_name
                acc_code = account_code or meta.get("account_code") or acc_code
                led_init = Decimal(str(meta.get("initial_balance") or "0.00"))
                led_final = Decimal(str(meta.get("final_reported_balance") or "0.00"))
                ledger_txs = parsed_ledger["transactions"]
                led_filename = ledger_file.filename
                ledger_has_declared_balances = bool(
                    meta.get("has_explicit_initial_balance") and ledger_txs and ledger_txs[-1].get("reported_balance") is not None
                )
            finally:
                try:
                    os.remove(tmp_led_path)
                except OSError:
                    pass
        # 3. Run Bank Reconciliation Engine
        result = run_bank_reconciliation(
            bank_statement=parsed_statement,
            ledger_transactions=ledger_txs,
            ledger_initial_balance=led_init,
            ledger_final_balance=led_final,
            account_code=acc_code,
            company_name=comp_name,
            group_ledger_entries=group_ledger_entries,
            ledger_has_declared_balances=ledger_has_declared_balances,
        )

        # 4. Save into Database
        reconcile_id = result["id"]
        now_iso = datetime.now().isoformat()
        status_str = (
            result.get("final_position", {}).get("status")
            or result.get("posicao_final", {}).get("status")
            or "PENDENTE"
        )

        from datetime import timedelta as _td
        bank_expires_iso = _fmt_utc_iso(_utc_now() + _td(days=DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS))

        with conn:
            conn.execute("""
                INSERT INTO bank_reconciliations (
                    id, job_id, user_id, company_name, bank_name, account_code, period,
                    statement_filename, ledger_filename, status, result_json, created_at,
                    expires_at, extensions_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                reconcile_id,
                job_id,
                b_user_id,
                result.get("company_name", comp_name),
                result.get("bank_name", "Banco"),
                result.get("account_code", acc_code),
                result.get("period", ""),
                statement_file.filename or "extrato.pdf",
                led_filename or "razao.xlsx",
                status_str,
                json.dumps(result, default=str, ensure_ascii=False),
                now_iso,
                bank_expires_iso,
                0
            ))

        return result
    except ReviewRequired as exc:
        raise HTTPException(409, detail=exc.detail()) from exc
    except DocumentOcrError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Falha no processamento da conciliação bancária: {str(exc)}"
        )
    finally:
        if conn is not None:
            conn.close()


@router.get("/bank/reconciliations")
def list_bank_reconciliations(authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()
    now_iso = _fmt_utc_iso(now_dt)
    conn = get_connection()
    try:
        rows = conn.execute("""
            SELECT id, job_id, user_id, company_name, bank_name, account_code, period,
                   statement_filename, ledger_filename, status, created_at,
                   expires_at, extensions_count
            FROM bank_reconciliations
            WHERE user_id = ? AND (expires_at IS NULL OR expires_at = '' OR expires_at > ?)
            ORDER BY created_at DESC
            LIMIT 50
        """, (auth_u["id"], now_iso)).fetchall()
        return [_enrich_retention_fields(dict(r), now_dt) for r in rows]
    finally:
        conn.close()


@router.post("/bank/reconciliations/{reconcile_id}/extend")
def extend_bank_reconciliation_endpoint(
    reconcile_id: str,
    body: Optional[Dict[str, Any]] = None,
    authorization: Optional[str] = Header(None),
):
    """Prorroga o prazo de retenção de uma Conciliação Bancária salva (padrão +3 dias)."""
    from app.auth import get_current_user
    from datetime import timedelta as _td
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()

    req_days = DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS
    if body and body.get("days") is not None:
        try:
            req_days = max(1, min(30, int(body.get("days"))))
        except (ValueError, TypeError):
            req_days = DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS

    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM bank_reconciliations WHERE id = ?", (reconcile_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Conciliação bancária não encontrada ou já expirada.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado: esta conciliação pertence a outro usuário.")
        cur_exp_raw = row["expires_at"] if "expires_at" in row.keys() else None
        cur_exp = parse_expiration(cur_exp_raw) if cur_exp_raw else now_dt
        base_dt = cur_exp if cur_exp > now_dt else now_dt
        new_exp_iso = _fmt_utc_iso(base_dt + _td(days=req_days))
        cur_ext = int(row["extensions_count"] or 0) if "extensions_count" in row.keys() else 0
        new_ext = cur_ext + 1

        with conn:
            conn.execute(
                "UPDATE bank_reconciliations SET expires_at = ?, extensions_count = ? WHERE id = ? AND user_id = ?",
                (new_exp_iso, new_ext, reconcile_id, auth_u["id"]),
            )
        updated = conn.execute(
            """
            SELECT id, job_id, user_id, company_name, bank_name, account_code, period,
                   statement_filename, ledger_filename, status, created_at,
                   expires_at, extensions_count
            FROM bank_reconciliations WHERE id = ?
            """,
            (reconcile_id,),
        ).fetchone()
        return {
            **_enrich_retention_fields(dict(updated), now_dt),
            "extended_days": req_days,
        }
    finally:
        conn.close()


@router.delete("/bank/reconciliations/{reconcile_id}")
def delete_bank_reconciliation_endpoint(
    reconcile_id: str,
    authorization: Optional[str] = Header(None),
):
    """Remove uma Conciliação Bancária salva do usuário."""
    from app.auth import get_current_user
    auth_u = get_current_user(authorization)
    conn = get_connection()
    try:
        row = conn.execute("SELECT id, user_id FROM bank_reconciliations WHERE id = ?", (reconcile_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Conciliação bancária não encontrada.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado: esta conciliação pertence a outro usuário.")
        with conn:
            conn.execute("DELETE FROM bank_reconciliations WHERE id = ? AND user_id = ?", (reconcile_id, auth_u["id"]))
        return {"success": True, "deleted_id": reconcile_id}
    finally:
        conn.close()


@router.get("/bank/reconcile/{reconcile_id}")
def get_bank_reconciliation(reconcile_id: str, authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user
    auth_u = get_current_user(authorization)
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM bank_reconciliations WHERE id = ?", (reconcile_id,)).fetchone()
        if not row or is_expired(row["expires_at"]):
            raise HTTPException(404, "Conciliação bancária não encontrada.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado: esta conciliação pertence a outro usuário.")
        return json.loads(row["result_json"])
    finally:
        conn.close()


@router.get("/bank/export-excel/{reconcile_id}")
def export_bank_reconciliation_excel_endpoint(
    reconcile_id: str,
    authorization: Optional[str] = Header(None)
):
    from app.auth import get_current_user
    auth_u = get_current_user(authorization)
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM bank_reconciliations WHERE id = ?", (reconcile_id,)).fetchone()
        if not row or is_expired(row["expires_at"]):
            raise HTTPException(404, "Conciliação bancária não encontrada.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado: esta conciliação pertence a outro usuário.")
        result_json_str = row["result_json"]
    finally:
        conn.close()

    from app.engine.bank_reconciler import export_bank_reconciliation_to_excel
    data = json.loads(result_json_str)
    out_filename = f"Conciliacao_Bancaria_{data.get('company_name', 'Empresa')[:30]}_{reconcile_id[:8]}.xlsx"
    out_filename = re.sub(r"[^A-Za-z0-9_.-]", "_", out_filename)
    out_path = EXPORT_DIR / f"{uuid.uuid4().hex}_{out_filename}"

    export_bank_reconciliation_to_excel(data, str(out_path))

    return FileResponse(
        path=str(out_path),
        background=BackgroundTask(out_path.unlink, missing_ok=True),
        filename=out_filename,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


# ==============================================================================
# EMPRESAS ESPECÍFICAS — CONCILIAÇÃO BANCÁRIA (EX.: ELYON)
# ==============================================================================

@router.post("/bank/companies/elyon/process", dependencies=[Depends(require_authenticated_user)])
def bank_company_elyon_process_endpoint(
    workbook_file: Optional[UploadFile] = File(None),
    pagos_file: Optional[UploadFile] = File(None),
    recebidos_file: Optional[UploadFile] = File(None),
    extrato_file: Optional[UploadFile] = File(None),
    extrato_files: Optional[List[UploadFile]] = File(None),
    bank_filter: Optional[str] = Form(None),
):
    """
    Executa a regra específica da ELYON (equivalente à macro RelatorioConferenciaUnificado):
    - Modo 1 arquivo: recebe `workbook_file` (.xlsm/.xlsx/.xls) com abas Pagos, Recebidos e Extrato.
    - Modo 3 arquivos: recebe `pagos_file`, `recebidos_file` e (opcional) `extrato_file`.
    - `bank_filter` (opcional): nome do banco da coluna N ('Banco') para filtrar Pagos e Recebidos
      ou 'ALL' para consolidar todos os bancos. Quando há mais de 1 banco e nenhum foi escolhido,
      retorna `needs_bank_selection=True` junto com `available_banks`.
    """
    import tempfile
    from app.engine.elyon_processor import process_elyon_workbook, process_elyon_separate_files

    tmp_paths: List[str] = []

    def save_temp(uf: Optional[UploadFile]) -> Optional[str]:
        if uf is None or not uf.filename:
            return None
        suf = validate_uploaded_file_v5(uf, allowed={".xls", ".xlsx", ".xlsm", ".csv", ".pdf", ".html", ".htm", ".xml"})["suffix"]
        with tempfile.NamedTemporaryFile(delete=False, suffix=suf) as tf:
            shutil.copyfileobj(uf.file, tf)
            tmp_paths.append(tf.name)
            return tf.name

    try:
        if workbook_file is not None and workbook_file.filename:
            wb_path = save_temp(workbook_file)
            if not wb_path:
                raise HTTPException(400, "Selecione a planilha ELYON (.xlsm, .xlsx ou .xls).")
            return process_elyon_workbook(wb_path, bank_filter=bank_filter)

        p_path = save_temp(pagos_file)
        r_path = save_temp(recebidos_file)
        e_paths: List[str] = []
        if extrato_file is not None and extrato_file.filename:
            ep = save_temp(extrato_file)
            if ep:
                e_paths.append(ep)
        if extrato_files:
            for ef in extrato_files:
                if ef is not None and ef.filename:
                    ep = save_temp(ef)
                    if ep:
                        e_paths.append(ep)

        if not any((p_path, r_path, e_paths)):
            raise HTTPException(
                400,
                "Envie a planilha unificada (.xlsm/.xlsx) ou os arquivos separados (Pagos, Recebidos e Extrato)."
            )
        return process_elyon_separate_files(
            pagos_path=p_path,
            recebidos_path=r_path,
            extrato_paths=e_paths or None,
            bank_filter=bank_filter,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao processar arquivos ELYON: {str(exc)}")
    finally:
        for tp in tmp_paths:
            try:
                os.remove(tp)
            except OSError:
                pass


@router.post("/bank/companies/elyon/export-excel", dependencies=[Depends(require_authenticated_user)])
def bank_company_elyon_export_excel_endpoint(
    payload: Dict[str, Any]
):
    """Exporta o resultado processado da ELYON (abas Conferencia e Relatório) em Excel (.xlsx)."""
    from app.engine.elyon_processor import export_elyon_to_excel, export_divergences_only_excel

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    sel_bank = str(payload.get("selected_bank") or "").strip()
    bank_slug = ""
    if sel_bank and sel_bank.upper() != "ALL":
        bank_slug = "_" + re.sub(r"[^A-Za-z0-9_-]+", "_", sel_bank).strip("_")[:35]
    only_div = bool(payload.get("only_divergences"))
    out_filename = (
        f"ELYON{bank_slug}_Divergencias_{uuid.uuid4().hex[:6]}.xlsx"
        if only_div
        else f"ELYON{bank_slug}_Relatorio_Conferencia_{uuid.uuid4().hex[:6]}.xlsx"
    )
    out_path = EXPORT_DIR / f"{uuid.uuid4().hex}_{out_filename}"

    try:
        if only_div:
            export_divergences_only_excel(payload, str(out_path), right_label="Relatório")
        else:
            export_elyon_to_excel(payload, str(out_path))
        return FileResponse(
            path=str(out_path),
            background=BackgroundTask(out_path.unlink, missing_ok=True),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except Exception as exc:
        raise HTTPException(500, f"Erro ao exportar planilha ELYON: {str(exc)}")


@router.post("/bank/companies/associacoes/process", dependencies=[Depends(require_authenticated_user)])
def bank_company_associacoes_process_endpoint(
    files: List[UploadFile] = File(...),
    extrato_file: Optional[UploadFile] = File(None),
    extrato_files: Optional[List[UploadFile]] = File(None),
):
    """
    Executa a rotina específica de ASSOCIAÇÕES E CONDOMÍNIO (equivalente às macros
    ConsolidarMultiplosArquivos + TransformarConsolidado):
    - Consolida múltiplos arquivos Excel/CSV (todas as abas) em `Consolidado`
    - Transforma em `Transformado` (`DATA`, `HISTÓRICO`, `VALOR`), prefixando
      `PAGAMENTO ` (crédito -> negativo) e `RECEBIMENTO ` (débito -> positivo).
    - Opcionalmente confere os totais diários contra um ou mais extratos (`extrato_files` / `extrato_file`).
    """
    import tempfile
    from app.engine.associacoes_processor import process_associacoes_files

    allowed_exts = (".xlsx", ".xls", ".xlsm", ".csv")
    allowed_extrato_exts = (".xlsx", ".xls", ".xlsm", ".csv", ".pdf")
    validate_upload_batch([upload for upload in files if upload and upload.filename], allowed_exts)
    incoming_extratos: List[UploadFile] = []
    if extrato_file and extrato_file.filename:
        incoming_extratos.append(extrato_file)
    if extrato_files:
        for ef in extrato_files:
            if ef and ef.filename:
                incoming_extratos.append(ef)
    if incoming_extratos:
        validate_upload_batch(incoming_extratos, allowed_extrato_exts)

    tmp_specs: List[Tuple[str, str]] = []
    tmp_extratos: List[str] = []
    try:
        for uf in files:
            if not uf or not uf.filename:
                continue
            suf = Path(uf.filename).suffix.lower()
            if suf not in allowed_exts:
                raise HTTPException(
                    400,
                    f"Arquivo '{uf.filename}' com formato não suportado. Envie planilhas Excel (.xlsx, .xls, .xlsm) ou CSV."
                )
            with tempfile.NamedTemporaryFile(delete=False, suffix=suf) as tf:
                shutil.copyfileobj(uf.file, tf)
                tmp_specs.append((tf.name, uf.filename))

        if not tmp_specs:
            raise HTTPException(400, "Envie ao menos um arquivo de extrato para consolidar e transformar.")

        for ef in incoming_extratos:
            ext_suf = validate_uploaded_file_v5(ef, allowed_extrato_exts)["suffix"]
            if ext_suf not in allowed_extrato_exts:
                raise HTTPException(
                    400,
                    f"Extrato '{ef.filename}' com formato não suportado. Envie PDF, Excel (.xlsx, .xls, .xlsm) ou CSV."
                )
            with tempfile.NamedTemporaryFile(delete=False, suffix=ext_suf) as tf_ext:
                shutil.copyfileobj(ef.file, tf_ext)
                tmp_extratos.append(tf_ext.name)

        return process_associacoes_files(tmp_specs, extrato_paths=tmp_extratos or None)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao processar arquivos de Associações e Condomínio: {str(exc)}")
    finally:
        for tp, _ in tmp_specs:
            try:
                os.remove(tp)
            except OSError:
                pass
        for ep in tmp_extratos:
            try:
                os.remove(ep)
            except OSError:
                pass


@router.post("/bank/companies/associacoes/export-excel", dependencies=[Depends(require_authenticated_user)])
def bank_company_associacoes_export_excel_endpoint(
    payload: Dict[str, Any]
):
    """Exporta o resultado consolidado e transformado de Associações e Condomínio (.xlsx)."""
    from app.engine.associacoes_processor import export_associacoes_to_excel
    from app.engine.elyon_processor import export_divergences_only_excel

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    only_div = bool(payload.get("only_divergences"))
    out_filename = (
        f"Associacoes_Divergencias_{uuid.uuid4().hex[:6]}.xlsx"
        if only_div
        else f"Associacoes_Condominio_Transformado_{uuid.uuid4().hex[:6]}.xlsx"
    )
    out_path = EXPORT_DIR / f"{uuid.uuid4().hex}_{out_filename}"

    try:
        if only_div:
            export_divergences_only_excel(payload, str(out_path), right_label="Transformado")
        else:
            export_associacoes_to_excel(payload, str(out_path))
        return FileResponse(
            path=str(out_path),
            background=BackgroundTask(out_path.unlink, missing_ok=True),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except Exception as exc:
        raise HTTPException(500, f"Erro ao exportar planilha de Associações e Condomínio: {str(exc)}")


@router.post("/bank/companies/condominio/process", dependencies=[Depends(require_authenticated_user)])
def bank_company_condominio_process_endpoint(
    consolidated_file: UploadFile = File(...),
    extrato_files: List[UploadFile] = File(...),
    condo_names: Optional[str] = Form(None),
):
    """
    Executa a rotina CONDOMÍNIO:
    - Recebe 1 Relatório Consolidado (.xls, .xlsx, .xlsm, .csv)
    - Recebe múltiplos extratos individuais (1 por condomínio: .pdf, .xlsx, .xls, .xlsm, .csv)
    - Procura cada movimentação de cada extrato no relatório consolidado,
      separando por condomínio (aba) o que foi encontrado e apontando o que consta
      no extrato mas não foi encontrado no consolidado.
    """
    import json
    import tempfile
    from app.engine.condominio_processor import process_condominio_reconciliation

    allowed_cons_exts = (".xlsx", ".xls", ".xlsm", ".csv")
    allowed_ext_exts = (".xlsx", ".xls", ".xlsm", ".csv", ".pdf")

    parsed_names: List[Optional[str]] = []
    if condo_names:
        try:
            raw = json.loads(condo_names)
            if isinstance(raw, list):
                parsed_names = [str(x).strip() if x is not None else None for x in raw]
        except Exception:
            parsed_names = []

    validate_upload_batch([upload for upload in extrato_files if upload and upload.filename], allowed_ext_exts)
    tmp_cons: Optional[str] = None
    tmp_extratos: List[Tuple[str, str, Optional[str]]] = []
    try:
        if not consolidated_file or not consolidated_file.filename:
            raise HTTPException(400, "Envie o arquivo de Relatório Consolidado.")
        cons_suf = validate_uploaded_file_v5(consolidated_file, allowed_cons_exts)["suffix"]
        if cons_suf not in allowed_cons_exts:
            raise HTTPException(
                400,
                f"Relatório Consolidado '{consolidated_file.filename}' com formato não suportado. "
                "Envie Excel (.xlsx, .xls, .xlsm) ou CSV."
            )
        with tempfile.NamedTemporaryFile(delete=False, suffix=cons_suf) as tf_cons:
            shutil.copyfileobj(consolidated_file.file, tf_cons)
            tmp_cons = tf_cons.name

        for idx, uf in enumerate(extrato_files):
            if not uf or not uf.filename:
                continue
            ext_suf = Path(uf.filename).suffix.lower()
            if ext_suf not in allowed_ext_exts:
                raise HTTPException(
                    400,
                    f"Extrato '{uf.filename}' com formato não suportado. Envie PDF, Excel (.xlsx, .xls, .xlsm) ou CSV."
                )
            with tempfile.NamedTemporaryFile(delete=False, suffix=ext_suf) as tf_ext:
                shutil.copyfileobj(uf.file, tf_ext)
                cname = parsed_names[idx] if idx < len(parsed_names) else None
                tmp_extratos.append((tf_ext.name, uf.filename, cname))

        if not tmp_extratos:
            raise HTTPException(400, "Anexe ao menos um extrato bancário de condomínio.")

        return process_condominio_reconciliation(
            tmp_cons,
            consolidated_file.filename,
            tmp_extratos,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao processar conciliação de Condomínio: {str(exc)}")
    finally:
        if tmp_cons:
            try:
                os.remove(tmp_cons)
            except OSError:
                pass
        for tp, _, _ in tmp_extratos:
            try:
                os.remove(tp)
            except OSError:
                pass


@router.post("/bank/companies/condominio/export-excel", dependencies=[Depends(require_authenticated_user)])
def bank_company_condominio_export_excel_endpoint(
    payload: Dict[str, Any]
):
    """Exporta o resultado da conciliação de Condomínio em Excel com abas separadas por condomínio (.xlsx)."""
    from app.engine.condominio_processor import export_condominio_to_excel

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    out_filename = f"Condominios_Conciliacao_{uuid.uuid4().hex[:6]}.xlsx"
    out_path = EXPORT_DIR / f"{uuid.uuid4().hex}_{out_filename}"

    try:
        export_condominio_to_excel(payload, str(out_path))
        return FileResponse(
            path=str(out_path),
            background=BackgroundTask(out_path.unlink, missing_ok=True),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except Exception as exc:
        raise HTTPException(500, f"Erro ao exportar planilha de Condomínio: {str(exc)}")


@router.post("/bank/companies/maria-do-bolo/process", dependencies=[Depends(require_authenticated_user)])
def bank_company_maria_do_bolo_process_endpoint(
    pdf_file: UploadFile = File(...),
    extrato_file: Optional[UploadFile] = File(None),
):
    """
    Executa a rotina MARIA DO BOLO:
    - Recebe o PDF 'Extrato de Movimentação - Sintético' (DTM)
    - Converte em DATA | HISTÓRICO (PAGAMENTO/RECEBIMENTO + Descrição + Observação) | VALOR | SALDO
    - Opcionalmente confere os totais diários contra um extrato bancário (.pdf, .xlsx, .xls, .xlsm, .csv).
    """
    import tempfile
    from app.engine.maria_do_bolo_processor import process_maria_do_bolo

    allowed_ext_exts = (".pdf", ".xlsx", ".xls", ".xlsm", ".csv")
    tmp_pdf: Optional[str] = None
    tmp_ext: Optional[str] = None
    try:
        if not pdf_file or not pdf_file.filename:
            raise HTTPException(400, "Envie o arquivo PDF do Extrato de Movimentação (Maria do Bolo).")
        pdf_suf = validate_uploaded_file_v5(pdf_file, allowed={".pdf"})["suffix"]
        if pdf_suf != ".pdf":
            raise HTTPException(400, "O relatório da Maria do Bolo deve ser enviado em formato PDF (.pdf).")
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tf_pdf:
            shutil.copyfileobj(pdf_file.file, tf_pdf)
            tmp_pdf = tf_pdf.name

        ext_filename: Optional[str] = None
        if extrato_file and extrato_file.filename:
            ext_suf = validate_uploaded_file_v5(extrato_file, allowed_ext_exts)["suffix"]
            if ext_suf not in allowed_ext_exts:
                raise HTTPException(
                    400,
                    f"Extrato '{extrato_file.filename}' com formato não suportado. Envie PDF, Excel (.xlsx, .xls, .xlsm) ou CSV."
                )
            with tempfile.NamedTemporaryFile(delete=False, suffix=ext_suf) as tf_ext:
                shutil.copyfileobj(extrato_file.file, tf_ext)
                tmp_ext = tf_ext.name
                ext_filename = extrato_file.filename

        return process_maria_do_bolo(
            tmp_pdf,
            pdf_file.filename,
            extrato_path=tmp_ext,
            extrato_filename=ext_filename,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao processar PDF da Maria do Bolo: {str(exc)}")
    finally:
        if tmp_pdf:
            try:
                os.remove(tmp_pdf)
            except OSError:
                pass
        if tmp_ext:
            try:
                os.remove(tmp_ext)
            except OSError:
                pass


@router.post("/bank/companies/maria-do-bolo/export-excel", dependencies=[Depends(require_authenticated_user)])
def bank_company_maria_do_bolo_export_excel_endpoint(
    payload: Dict[str, Any]
):
    """Exporta o resultado convertido (e conferência opcional) da Maria do Bolo para Excel (.xlsx)."""
    from app.engine.maria_do_bolo_processor import export_maria_do_bolo_to_excel

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    out_filename = f"Maria_do_Bolo_Movimentacao_{uuid.uuid4().hex[:6]}.xlsx"
    out_path = EXPORT_DIR / f"{uuid.uuid4().hex}_{out_filename}"

    try:
        export_maria_do_bolo_to_excel(payload, str(out_path))
        return FileResponse(
            path=str(out_path),
            background=BackgroundTask(out_path.unlink, missing_ok=True),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except Exception as exc:
        raise HTTPException(500, f"Erro ao exportar planilha da Maria do Bolo: {str(exc)}")


# ==============================================================================
# COMPARATIVO ENTRE DOCUMENTOS (CONCILIADOR CONTÁBIL)
# ==============================================================================

@router.post("/reconciliation/compare-documents", dependencies=[Depends(require_authenticated_user)])
def reconciliation_compare_documents_endpoint(
    file_a: UploadFile = File(...),
    file_b: UploadFile = File(...),
    preset: str = Form("folha_x_razao_salarios"),
):
    """Compara e concilia dois documentos contábeis distintos (ex.: Folha Líquidos × Razão Salários)."""
    import tempfile
    from app.engine.doc_compare_processor import compare_folha_vs_razao_salarios

    allowed = (".xls", ".xlsx", ".xlsm", ".csv")
    validate_upload_batch([file_a, file_b], allowed)
    tmp_a = None
    tmp_b = None
    try:
        suf_a = validate_uploaded_file_v5(file_a, allowed)["suffix"]
        suf_b = validate_uploaded_file_v5(file_b, allowed)["suffix"]
        with tempfile.NamedTemporaryFile(delete=False, suffix=suf_a) as tfa:
            shutil.copyfileobj(file_a.file, tfa)
            tmp_a = tfa.name
        with tempfile.NamedTemporaryFile(delete=False, suffix=suf_b) as tfb:
            shutil.copyfileobj(file_b.file, tfb)
            tmp_b = tfb.name

        return compare_folha_vs_razao_salarios(
            tmp_a,
            file_a.filename or "documento_a",
            tmp_b,
            file_b.filename or "documento_b",
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao comparar documentos: {str(exc)}")
    finally:
        for tp in (tmp_a, tmp_b):
            if tp:
                try:
                    os.remove(tp)
                except OSError:
                    pass


@router.post("/reconciliation/compare-documents/export-excel", dependencies=[Depends(require_authenticated_user)])
def reconciliation_compare_documents_export_excel_endpoint(payload: Dict[str, Any]):
    """Exporta o comparativo entre documentos para Excel (.xlsx)."""
    from app.engine.doc_compare_processor import export_doc_compare_to_excel

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    out_filename = f"Comparativo_Documentos_{uuid.uuid4().hex[:6]}.xlsx"
    out_path = EXPORT_DIR / f"{uuid.uuid4().hex}_{out_filename}"
    try:
        export_doc_compare_to_excel(payload, str(out_path))
        return FileResponse(
            path=str(out_path),
            background=BackgroundTask(out_path.unlink, missing_ok=True),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except Exception as exc:
        raise HTTPException(500, f"Erro ao exportar comparativo: {str(exc)}")


# ==============================================================================
# MÓDULO AUDITORIA
# ==============================================================================
