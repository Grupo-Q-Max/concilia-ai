"""
Condomínio — Conciliação de Extratos Individuais por Condomínio contra Relatório Consolidado.

Fluxo:
1. Recebe 1 Relatório Consolidado (.xls, .xlsx, .xlsm, .csv — inclusive HTML-em-.xls),
   processado com a mesma lógica de Associações (PAGAMENTO negativo / RECEBIMENTO positivo).
2. Recebe N extratos bancários individuais (1 por condomínio: .pdf, .xlsx, .xls, .csv),
   reutilizando os extratores universais do sistema (Itaú Mensal multi-conta, Santander,
   BB, Bradesco e OCR automático para PDFs escaneados/vetorizados).
3. Para cada condomínio:
   - Movimentações de Aplic Aut Mais e tarifas bancárias vão direto para a aba "Lançamento".
   - 1º (Automático): Vínculo exato 1:1 (mesma data + mesmo valor) ou Boleto agrupado na mesma data.
   - 2º (Propostas para Aprovação): Busca em todas as datas do consolidado por boletos agrupados,
     pares 1:1 em data diferente e combinações de vários lançamentos.
   - Demais lançamentos: apontados como NÃO ENCONTRADOS no consolidado para identificação.
4. Exporta planilha Excel formatada com:
   - Aba "Resumo"
   - Aba "Lançamento" (lista completa de Encontrados, Rendimentos do Extrato e Não Encontrados para identificação)
   - 1 aba por Condomínio
   - Aba "Não Encontrados (Todos)"
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime
from math import gcd
from typing import Any, Dict, List, Optional, Set, Tuple

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.engine.associacoes_processor import process_associacoes_files
from app.engine.bank_matching import GROUP_WORK_BUDGET, unique_group
from app.engine.elyon_processor import (
    _extract_extrato_from_pdf,
    _extract_extrato_rows,
    _read_all_sheets,
)


_BOLETO_RE = re.compile(r"boleto:\s*(\d+)", re.IGNORECASE)
_CUSTAS_RE = re.compile(r"\btar\.?\s*[/.-]?\s*custas\b|\bcustas cobranca\b")
_CUSTAS_HISTORY = "PAGAMENTO Tar/Custas Cobrança"
_DAILY_COLLECTION = re.compile(
    r"\bmov(?:imento)?(?:\.\s*|\s+)tit(?:ulos?)?(?:\.\s*|\s+)cob(?:r(?:ancas?)?)?(?:\.\s*|\s+)disp",
    re.I,
)
_GENERAL_STATEMENT_WORDS = {
    "geral", "consolidado", "consolidada", "extrato", "bancario", "bancaria",
    "conta", "corrente", "movimentacao", "cobranca", "recebimentos", "investimentos", "invest", "com",
}
_UNIT = re.compile(r"\bunidade\s*:\s*([^/]+)", re.I)
_HISTORY_METADATA = re.compile(r"\b(?:unidade|obs\.?|observaç(?:ão|ões)|pagador|competência)\s*:\s*|\bref(?:\.|erência\b)", re.I)
_HISTORY_BOLETO = re.compile(r"^(?:recebimento\s+)?boleto\s*:\s*\d+\s*/?\s*", re.I)


def _norm_text(s: str) -> str:
    """Lowercase ASCII-folded text for fuzzy condominium/history comparison."""
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", s).strip().lower()


def _history_label(history: str) -> str:
    original = re.sub(r"\s+", " ", str(history or "")).strip()
    head = _HISTORY_METADATA.split(original, maxsplit=1)[0].strip(" /-–—")
    kind = _norm_text(head)
    common_area = re.search(r"\bareas?\s+(?:comum|comuns)\b", kind)
    is_water = bool(re.search(r"\bagua\b", kind))
    is_power = bool(re.search(r"\b(?:energia eletrica|eletricidade)\b", kind))

    if common_area and is_water != is_power:
        return "Consumo de água da área comum" if is_water else "Energia elétrica da área comum"
    if not (is_water or is_power) and re.search(r"\b(?:taxa|cota)\s+(?:(?:de|do)\s+)?condomini(?:o|al)\b", kind):
        return "Taxa de condomínio"

    cleaned, boleto = _HISTORY_BOLETO.subn("", head)
    if boleto:
        last_section = re.split(r"\s+/\s+", cleaned)[-1]
        cleaned = re.split(r"\s+[\-–—]\s+", last_section, maxsplit=1)[0].strip(" /-–—")
        return cleaned or "Histórico não identificado"
    return head or original or "Histórico não identificado"


def _consolidated_components(item: dict) -> list:
    if item.get("consolidated_items"):
        return item["consolidated_items"]
    history = item.get("consolidated_history") or item.get("extrato_history", "")
    return [{
        "date_br": item.get("consolidated_date_br", ""),
        "history": history,
        "amount": item.get("amount", 0.0),
        "history_label": (_history_label(history) if (item.get("consolidated_items_count") or 1) == 1
                          else "Composição sem detalhes"),
    }]


def label_condominio_histories(result: Any) -> Any:
    """Populate the short history for newly processed and previously saved detail."""
    if not isinstance(result, dict) or not isinstance(result.get("condominios"), list):
        return result
    for condo in result["condominios"]:
        if not isinstance(condo, dict):
            continue
        for row_key, items_key in (("encontrados", "consolidated_items"), ("propostas", "proposed_items")):
            rows = condo.get(row_key)
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                if row_key == "encontrados" and not row.get(items_key):
                    row[items_key] = _consolidated_components(row)
                items = row.get(items_key)
                if isinstance(items, list):
                    for item in items:
                        if isinstance(item, dict) and not item.get("history_label"):
                            item["history_label"] = _history_label(item.get("history", ""))
    return result


def _is_tarifa_bancaria(history: str) -> bool:
    """Identifies bank fee lines (e.g. 'Tar/Custas Cobrança', 'TAR C/C SISPAG', 'TAR TED')."""
    n = _norm_text(history)
    return (
        bool(_CUSTAS_RE.search(n))
        or n.startswith("tar ")
        or n.startswith("tarifa")
        or "tarifa banc" in n
    )


def _is_rendimento_aplic(history: str) -> bool:
    """Identifies automatic bank investment yields/sweeps or bank fees carried directly to Lançamento."""
    n = _norm_text(history)
    return (
        "rend pago aplic" in n
        or "rend. pago aplic" in n
        or "rendimentos rend pago" in n
        or "rendimento aplic aut" in n
        or "res aplic aut" in n
        or "apl aplic aut" in n
        or _is_tarifa_bancaria(history)
    )


def _aplic_aut_label(history: str) -> str:
    n = _norm_text(history)
    if _is_tarifa_bancaria(history):
        return "TARIFA BANCÁRIA (EXTRATO)"
    if "res aplic aut" in n:
        return "RESGATE APLIC AUT (EXTRATO)"
    if "apl aplic aut" in n:
        return "APLICAÇÃO APLIC AUT (EXTRATO)"
    return "RENDIMENTO (EXTRATO)"


def _format_auto_extrato_history(history: str) -> str:
    h = str(history or "").strip()
    if _CUSTAS_RE.search(_norm_text(h)):
        return _CUSTAS_HISTORY
    if _is_tarifa_bancaria(h) and not h.upper().startswith("PAGAMENTO "):
        return f"PAGAMENTO {h}"
    return h


def _parse_iso_date(d: str) -> Optional[datetime]:
    try:
        return datetime.strptime(str(d)[:10], "%Y-%m-%d")
    except Exception:
        return None


def _collection_lot(transaction):
    return transaction["amount"] > 0 and _DAILY_COLLECTION.search(_norm_text(transaction["history"])) is not None


def _component_rows(indices, rows, amounts):
    return [
        {"date": rows[index]["date"], "date_br": rows[index]["date_br"],
         "history": rows[index]["history"], "amount": amounts[index]}
        for index in indices
    ]


def _found_receipts(transaction, indices, rows, amounts, label):
    components = _component_rows(indices, rows, amounts)
    first = components[0]
    return {
        "date": transaction["date"], "date_br": transaction["date_br"],
        "extrato_history": transaction["history"], "amount": transaction["amount"],
        "match_type": label, "consolidated_date": first["date"], "consolidated_date_br": first["date_br"],
        "consolidated_history": first["history"], "consolidated_items_count": len(components),
        "consolidated_items": components,
    }


def _unit_name(history):
    match = _UNIT.search(_norm_text(history))
    return match[1].strip() if match else ""


def _select_daily_collection_items(
    target: int,
    candidates: List[int],
    cons_rows: List[Dict[str, Any]],
    cons_cents: List[int],
) -> Tuple[List[int], Optional[str]]:
    """Select the unique same-day receipt composition matching `target` (in cents).

    Groups candidate rows by Boleto first so multi-boleto daily credits (e.g.
    `Mov Tít Cob Disp 08/10S` covering Boletos 1072363 + 1072364) resolve without
    combinatorial explosion or duplicate-line-amount ambiguity, falling back to
    individual-row matching when needed.
    """
    eligible = [idx for idx in candidates if cons_cents[idx] <= target]
    if not eligible:
        return [], "Nenhuma composição de recebimentos do mesmo dia confere com o crédito."

    amounts = [cons_cents[idx] for idx in eligible]
    if sum(amounts) == target:
        return eligible, None

    # 1. Try atomic Boleto-level grouping (each Boleto is paid as a whole)
    boleto_order: List[Tuple[str, str]] = []
    boleto_buckets: Dict[Tuple[str, str], List[int]] = {}
    ungrouped: List[List[int]] = []
    for idx in eligible:
        m = _BOLETO_RE.search(cons_rows[idx].get("history") or "")
        if m:
            bkey = (m.group(1), _unit_name(cons_rows[idx].get("history") or ""))
            if bkey not in boleto_buckets:
                boleto_buckets[bkey] = []
                boleto_order.append(bkey)
            boleto_buckets[bkey].append(idx)
        else:
            ungrouped.append([idx])

    units: List[Tuple[List[int], int]] = []
    for bkey in boleto_order:
        idxs = boleto_buckets[bkey]
        u_cents = sum(cons_cents[i] for i in idxs)
        if u_cents <= target:
            units.append((idxs, u_cents))
    for idxs in ungrouped:
        u_cents = cons_cents[idxs[0]]
        if u_cents <= target:
            units.append((idxs, u_cents))

    boleto_issue: Optional[str] = None
    if units and len(units) < len(eligible):
        unit_amounts = [u_cents for _, u_cents in units]
        if sum(unit_amounts) == target:
            return [i for idxs, _ in units for i in idxs], None
        exact_units = [idxs for idxs, u_cents in units if u_cents == target]
        if len(exact_units) == 1:
            return exact_units[0], None
        if len(unit_amounts) > 1:
            positions, _rem, boleto_issue = unique_group(target, unit_amounts, GROUP_WORK_BUDGET)
            if positions:
                return [i for pos in positions for i in units[pos][0]], None

    # 2. Fallback: individual-row unique combination (per-lot budget, never starved by earlier days)
    if len(amounts) > 1:
        positions, _rem, issue = unique_group(target, amounts, GROUP_WORK_BUDGET)
        if positions:
            return [eligible[pos] for pos in positions], None
        if issue:
            return [], f"Composição do mesmo dia pendente: {issue}."

    if boleto_issue:
        return [], f"Composição do mesmo dia pendente: {boleto_issue}."
    return [], "Nenhuma composição de recebimentos do mesmo dia confere com o crédito."


def _daily_candidates(indices, condo_name, rows, single_statement):
    tokens = set(_condo_tokens(condo_name))
    if single_statement and tokens and tokens <= _GENERAL_STATEMENT_WORDS:
        return indices

    named, unnamed = [], []
    for index in indices:
        history = rows[index]["history"]
        unit = _unit_name(history)
        if tokens and tokens.issubset(set(re.findall(r"\w+", unit or _norm_text(history)))):
            named.append(index)
        elif not unit:
            unnamed.append(index)
    if named:
        return named
    return unnamed if single_statement and len(unnamed) == len(indices) else []


def infer_condo_name_from_filename(filename: str) -> str:
    """Derives a clean, readable condominium name from a statement filename."""
    base = os.path.splitext(os.path.basename(filename or ""))[0]
    cleaned = re.sub(r"[_\-\.]+", " ", base)
    cleaned = re.sub(r"\b\d{1,2}\s+\d{4}\b", " ", cleaned)
    cleaned = re.sub(r"\b\d{4}\b", " ", cleaned)
    noise = (
        r"\b(extratos?|cc|c\s*c|conta|corrente|investimentos?|invest|mensal|bancario|"
        r"itau|bradesco|santander|bb|banco|do|brasil|condominio|cond|e|de|da|das|dos|"
        r"jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez|"
        r"janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\b"
    )
    cleaned = re.sub(noise, " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b\d+\b", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        cleaned = re.sub(r"[_\-]+", " ", base).strip() or "Condomínio"
    return cleaned.title()


def _extract_statement_transactions(file_path: str, filename: str) -> List[Dict[str, Any]]:
    """Extracts bank statement transactions from PDF, Excel, or CSV (including Res/Apl/Rend Aplic Aut Mais)."""
    ext = os.path.splitext(filename or file_path)[1].lower()
    if ext == ".pdf":
        rows = _extract_extrato_from_pdf(file_path, include_aplic_aut=True)
    else:
        rows = []
        sheets = _read_all_sheets(file_path)
        for _sheet_name, sheet_rows in sheets.items():
            rows.extend(_extract_extrato_rows(sheet_rows, include_aplic_aut=True))
    out: List[Dict[str, Any]] = []
    for r in rows:
        amt = round(float(r.get("amount", 0.0)), 2)
        if abs(amt) < 0.005:
            continue
        date_iso = str(r.get("date") or "")
        date_br = str(r.get("date_br") or "")
        if not date_br and len(date_iso) == 10:
            date_br = f"{date_iso[8:10]}/{date_iso[5:7]}/{date_iso[0:4]}"
        out.append(
            {
                "date": date_iso,
                "date_br": date_br,
                "history": str(r.get("history") or "").strip(),
                "amount": amt,
            }
        )
    return out


def _condo_tokens(condo_name: str) -> List[str]:
    norm = _norm_text(condo_name)
    tokens = [t for t in re.split(r"[^a-z0-9]+", norm) if len(t) >= 3]
    stop = {"condominio", "cond", "bloco", "torre", "edificio", "residencial", "parque", "park"}
    return [t for t in tokens if t not in stop] or tokens


def _history_score(cons_history: str, ext_history: str, condo_tokens: List[str]) -> int:
    """Scores how well a consolidated row matches a condominium + bank statement history."""
    c_norm = _norm_text(cons_history)
    e_norm = _norm_text(ext_history)
    score = 0
    for tok in condo_tokens:
        if tok in c_norm:
            score += 50
    e_words = {
        w
        for w in re.split(r"[^a-z0-9]+", e_norm)
        if len(w) >= 4
        and w not in {"boleto", "pago", "sispag", "transf", "mesma", "pix", "ted", "doc", "condominio"}
    }
    for w in e_words:
        if w in c_norm:
            score += 15
    return score


def _find_subset_combination(
    target_cents: int,
    candidates: List[Tuple[int, int]],  # (cons_idx, cents)
) -> Optional[List[int]]:
    """Find two or three ranked entries within one cent of the target."""
    if len(candidates) < 2:
        return None
    pool: List[Tuple[int, int]] = []
    positions_by_cents: Dict[int, List[int]] = defaultdict(list)
    for idx, cents in candidates:
        positions = positions_by_cents[cents]
        # At most three rows of the same amount can contribute to a match.
        if len(positions) < 3:
            positions.append(len(pool))
            pool.append((idx, cents))

    def matching_position(remaining: int, after: int) -> Optional[int]:
        for delta in (0, 1, -1):
            for position in positions_by_cents.get(remaining + delta, ()):
                if position > after:
                    return position
        return None

    for i, (idx1, c1) in enumerate(pool):
        j = matching_position(target_cents - c1, i)
        if j is not None:
            return [idx1, pool[j][0]]

    min_cents = min(positions_by_cents)
    max_cents = max(positions_by_cents)
    for i in range(len(pool) - 2):
        idx1, c1 = pool[i]
        remaining = target_cents - c1
        if not 2 * min_cents - 1 <= remaining <= 2 * max_cents + 1:
            continue
        for j in range(i + 1, len(pool) - 1):
            idx2, c2 = pool[j]
            k = matching_position(remaining - c2, j)
            if k is not None:
                return [idx1, idx2, pool[k][0]]
    return None


def _find_larger_combination(
    target_cents: int, candidates: List[Tuple[int, int]], *,
    tolerance_cents: int = 1, minimum_items: int = 4,
) -> Tuple[Optional[List[int]], bool]:
    """Search ranked same-sign entries, returning whether the sparse search reached its work limit."""
    if len(candidates) < minimum_items:
        return None, False
    # Compress the search when amounts share a unit (for example, whole reais).
    divisor = gcd(*(cents for _, cents in candidates))
    target = abs(target_cents)
    amounts = (target, target - 1, target + 1) if tolerance_cents else (target,)
    wanted = tuple(amount // divisor for amount in amounts if amount % divisor == 0)
    if not wanted:
        return None, False
    values = [(idx, abs(cents) // divisor) for idx, cents in candidates]
    combined = sum(value for _, value in values)
    if combined in wanted:
        return [idx for idx, _ in values], False
    if combined < min(wanted):
        return None, False

    ceiling = max(wanted)
    if ceiling > 8_000_000:
        # A dense set at this scale would allocate working memory in proportion to the amount.
        paths = {0: None}
        steps_left = 300_000
        for index, value in values:
            for subtotal in tuple(paths):
                steps_left -= 1
                if steps_left < 0:
                    return None, True
                total = subtotal + value
                if total > ceiling or total in paths:
                    continue
                paths[total] = (subtotal, index)
                if total in wanted:
                    selected = []
                    while total:
                        total, item = paths[total]
                        selected.append(item)
                    return selected[::-1], False
        return None, False

    mask = (1 << (ceiling + 1)) - 1
    reachable = 1
    for end, (_, value) in enumerate(values, 1):
        reachable |= (reachable << value) & mask
        found = next((amount for amount in wanted if (reachable >> amount) & 1), None)
        if found is not None:
            break
    else:
        return None, False

    # Reconstruct against prefix states without keeping one large bitset per row.
    selected: List[int] = []

    def trace(start: int, finish: int, prefix: int, remaining: int) -> int:
        if (prefix >> remaining) & 1:
            return remaining
        if finish - start == 1:
            index, value = values[start]
            selected.append(index)
            return remaining - value
        middle = (start + finish) // 2
        midpoint = prefix
        local_mask = (1 << (remaining + 1)) - 1
        for pos in range(start, middle):
            midpoint |= (midpoint << values[pos][1]) & local_mask
        remaining = trace(middle, finish, midpoint, remaining)
        return trace(start, middle, prefix, remaining)

    trace(0, end, 1, found)
    return selected[::-1], False


def process_condominio_reconciliation(
    consolidated_path: str,
    consolidated_filename: str,
    condo_extrato_specs: List[Tuple[str, str, Optional[str]]],
) -> Dict[str, Any]:
    """Cross-references multiple condominium bank statements against one consolidated report."""
    if not condo_extrato_specs:
        raise ValueError("Envie ao menos um extrato bancário de condomínio.")

    assoc = process_associacoes_files([(consolidated_path, consolidated_filename)])
    cons_rows: List[Dict[str, Any]] = assoc.get("transformado") or []
    if not cons_rows:
        raise ValueError(
            "Não foi possível extrair lançamentos do relatório consolidado. "
            "Verifique se o arquivo possui colunas de Histórico, Data, Débito e Crédito."
        )

    cons_dates: List[Optional[datetime]] = [_parse_iso_date(r["date"]) for r in cons_rows]
    cons_amounts: List[float] = [round(float(r["amount"]), 2) for r in cons_rows]
    cons_cents: List[int] = [int(round(a * 100)) for a in cons_amounts]

    # Pre-index Boleto groups by (boleto_num, date)
    boleto_groups: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    positive_by_date = defaultdict(list)
    for idx, r in enumerate(cons_rows):
        if cons_cents[idx] > 0 and cons_dates[idx]:
            positive_by_date[r["date"]].append(idx)
        m = _BOLETO_RE.search(r.get("history") or "")
        if not m:
            continue
        bnum = m.group(1)
        key = (bnum, r["date"], _unit_name(r["history"]))
        if key not in boleto_groups:
            boleto_groups[key] = {
                "boleto": bnum,
                "date": r["date"],
                "date_br": r["date_br"],
                "dt": cons_dates[idx],
                "indices": [],
                "sum": 0.0,
                "sample_history": r["history"],
                "norm_text": "",
            }
        g = boleto_groups[key]
        g["indices"].append(idx)
        g["sum"] = round(g["sum"] + cons_amounts[idx], 2)
    for g in boleto_groups.values():
        g["norm_text"] = _norm_text(" ".join(cons_rows[i]["history"] for i in g["indices"][:3]))

    claimed_indices: Set[int] = set()
    condominios_out: List[Dict[str, Any]] = []
    pending_statements: List[Tuple[Dict[str, Any], List[Dict[str, Any]]]] = []
    used_names: Dict[str, int] = defaultdict(int)

    for file_path, orig_filename, custom_name in condo_extrato_specs:
        raw_name = (custom_name or "").strip() or infer_condo_name_from_filename(orig_filename)
        used_names[raw_name.lower()] += 1
        condo_name = (
            raw_name
            if used_names[raw_name.lower()] == 1
            else f"{raw_name} ({used_names[raw_name.lower()]})"
        )
        tokens = _condo_tokens(condo_name)

        txs = _extract_statement_transactions(file_path, orig_filename)
        encontrados: List[Dict[str, Any]] = []
        rendimentos: List[Dict[str, Any]] = []
        pending: List[Dict[str, Any]] = []
        condo = {
            "name": condo_name,
            "filename": orig_filename,
            "summary": {
                "total_extrato": len(txs),
                "valor_total_extrato": round(sum(t["amount"] for t in txs), 2),
            },
            "encontrados": encontrados,
            "propostas": [],
            "rendimentos": rendimentos,
            "nao_encontrados": [],
        }
        condominios_out.append(condo)
        pending_statements.append((condo, pending))

        for tx in txs:
            tx_amt = tx["amount"]
            tx_hist = tx["history"]
            if _collection_lot(tx):
                pending.append(tx)
                continue

            # --- Special Rule: "Rend Pago / Res / Apl Aplic Aut Mais" & "Tar/Custas Cobrança" -> Lançamento ---
            if _is_rendimento_aplic(tx_hist):
                rendimentos.append(
                    {
                        "date": tx["date"],
                        "date_br": tx["date_br"],
                        "extrato_history": _format_auto_extrato_history(tx_hist),
                        "amount": tx_amt,
                        "status": _aplic_aut_label(tx_hist),
                    }
                )
                continue

            # --- Tier 1: Exact 1:1 (Same Date + Same Amount) -> Automatic Match ---
            tier1_cands = [
                idx
                for idx, r in enumerate(cons_rows)
                if idx not in claimed_indices
                and r["date"] == tx["date"]
                and abs(cons_amounts[idx] - tx_amt) <= 0.015
            ]
            if tier1_cands:
                best_idx = max(
                    tier1_cands,
                    key=lambda i: _history_score(cons_rows[i]["history"], tx_hist, tokens),
                )
                claimed_indices.add(best_idx)
                encontrados.append(_found_receipts(tx, [best_idx], cons_rows, cons_amounts, "Exato (Data e Valor)"))
                continue

            # --- Tier 2: Grouped Boleto on SAME Date -> Automatic Match ---
            same_day_boletos = [
                g
                for g in boleto_groups.values()
                if g["date"] == tx["date"]
                and abs(g["sum"] - tx_amt) <= 0.015
                and not any(i in claimed_indices for i in g["indices"])
            ]
            if same_day_boletos:
                same_day_boletos.sort(
                    key=lambda g: sum(50 for tok in tokens if tok in g["norm_text"]),
                    reverse=True,
                )
                best_g = same_day_boletos[0]
                for i in best_g["indices"]:
                    claimed_indices.add(i)
                encontrados.append(_found_receipts(
                    tx, best_g["indices"], cons_rows, cons_amounts,
                    f"Agrupado (Boleto {best_g['boleto']} • {len(best_g['indices'])} itens)",
                ))
                continue

            pending.append(tx)

    # Finish automatic matches in every statement before reserving rows for proposals.
    proposed_indices: Set[int] = set()
    prop_seq = 0
    lot_failures = {}
    for condo, pending in pending_statements:
        lot_counts = Counter((tx["date"], tx["amount"]) for tx in pending if _collection_lot(tx))
        for tx in pending:
            if not _collection_lot(tx):
                continue
            target = round(tx["amount"] * 100)
            candidates = _daily_candidates(
                [index for index in positive_by_date.get(tx["date"], ()) if index not in claimed_indices],
                condo["name"], cons_rows, len(condominios_out) == 1,
            )
            selected: List[int] = []
            reason: Optional[str] = None
            if lot_counts[tx["date"], tx["amount"]] > 1:
                reason = "Existem créditos de cobrança com a mesma data e valor. A composição precisa ser conferida."
            else:
                selected, reason = _select_daily_collection_items(target, candidates, cons_rows, cons_cents)
            if selected:
                claimed_indices.update(selected)
                condo["encontrados"].append(_found_receipts(
                    tx, selected, cons_rows, cons_amounts, f"Recebimentos do dia ({len(selected)} itens)",
                ))
            lot_failures[id(tx)] = None if selected else reason

    for condo, pending in pending_statements:
        tokens = _condo_tokens(condo["name"])
        propostas = condo["propostas"]
        nao_encontrados = condo["nao_encontrados"]

        for tx in pending:
            if _collection_lot(tx):
                if reason := lot_failures[id(tx)]:
                    nao_encontrados.append({
                        "date": tx["date"], "date_br": tx["date_br"], "extrato_history": tx["history"],
                        "amount": tx["amount"], "reason": "Composição de recebimentos pendente", "observation": reason,
                    })
                continue
            tx_dt = _parse_iso_date(tx["date"])
            tx_amt = tx["amount"]
            tx_cents = int(round(tx_amt * 100))
            tx_hist = tx["history"]

            # --- Tier 3A (PROPOSAL): Grouped Boleto on ANY Different Date ---
            diff_day_boletos: List[Tuple[int, int, Dict[str, Any]]] = []
            for g in boleto_groups.values():
                if g["date"] == tx["date"]:
                    continue
                if abs(g["sum"] - tx_amt) > 0.015:
                    continue
                if any(i in claimed_indices or i in proposed_indices for i in g["indices"]):
                    continue
                day_diff = abs((tx_dt - g["dt"]).days) if (tx_dt is not None and g["dt"] is not None) else 999
                kw_score = sum(50 for tok in tokens if tok in g["norm_text"])
                diff_day_boletos.append((kw_score, -day_diff, g))

            if diff_day_boletos:
                diff_day_boletos.sort(key=lambda x: (x[0], x[1]), reverse=True)
                best_g = diff_day_boletos[0][2]
                for i in best_g["indices"]:
                    proposed_indices.add(i)
                prop_seq += 1
                propostas.append(
                    {
                        "id": f"prop_{prop_seq}",
                        "date": tx["date"],
                        "date_br": tx["date_br"],
                        "extrato_history": tx_hist,
                        "amount": tx_amt,
                        "match_type": f"Combinação Boleto {best_g['boleto']} ({len(best_g['indices'])} itens em {best_g['date_br']})",
                        "consolidated_date": best_g["date"],
                        "consolidated_date_br": best_g["date_br"],
                        "consolidated_history": best_g["sample_history"],
                        "consolidated_items_count": len(best_g["indices"]),
                        "proposed_items": _component_rows(best_g["indices"], cons_rows, cons_amounts),
                    }
                )
                continue

            # --- Tier 3B (PROPOSAL): 1:1 Exact Amount on ANY Different Date ---
            diff_day_single: List[Tuple[int, int, int]] = []
            for idx, r in enumerate(cons_rows):
                if idx in claimed_indices or idx in proposed_indices:
                    continue
                if abs(cons_amounts[idx] - tx_amt) > 0.015:
                    continue
                c_dt = cons_dates[idx]
                day_diff = abs((tx_dt - c_dt).days) if (tx_dt is not None and c_dt is not None) else 999
                sc = _history_score(r["history"], tx_hist, tokens)
                diff_day_single.append((sc, -day_diff, idx))

            if diff_day_single:
                diff_day_single.sort(key=lambda x: (x[0], x[1]), reverse=True)
                best_idx = diff_day_single[0][2]
                proposed_indices.add(best_idx)
                cr = cons_rows[best_idx]
                prop_seq += 1
                propostas.append(
                    {
                        "id": f"prop_{prop_seq}",
                        "date": tx["date"],
                        "date_br": tx["date_br"],
                        "extrato_history": tx_hist,
                        "amount": tx_amt,
                        "match_type": f"Par 1:1 em Data Diferente ({cr['date_br']})",
                        "consolidated_date": cr["date"],
                        "consolidated_date_br": cr["date_br"],
                        "consolidated_history": cr["history"],
                        "consolidated_items_count": 1,
                        "proposed_items": _component_rows([best_idx], cons_rows, cons_amounts),
                    }
                )
                continue

            # --- Tier 3C (PROPOSAL): Multi-entry combination across ALL dates ---
            same_sign_cands: List[Tuple[int, int, int, int]] = []  # (score, -day_diff, idx, cents)
            for idx, r in enumerate(cons_rows):
                if idx in claimed_indices or idx in proposed_indices:
                    continue
                c_val = cons_cents[idx]
                # Only combine same-sign items strictly smaller in magnitude than target
                if (tx_cents > 0 and 0 < c_val < tx_cents) or (tx_cents < 0 and tx_cents < c_val < 0):
                    c_dt = cons_dates[idx]
                    day_diff = abs((tx_dt - c_dt).days) if (tx_dt is not None and c_dt is not None) else 999
                    sc = _history_score(r["history"], tx_hist, tokens)
                    same_sign_cands.append((sc, -day_diff, idx, c_val))
            # Prioritize candidates mentioning the condo first, then closest dates
            same_sign_cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
            candidates = [(idx, c_val) for _, _, idx, c_val in same_sign_cands]
            combo_found = _find_subset_combination(tx_cents, candidates)
            search_limited = False
            if not combo_found:
                combo_found, search_limited = _find_larger_combination(tx_cents, candidates)

            if combo_found:
                for i in combo_found:
                    proposed_indices.add(i)
                prop_seq += 1
                dates_by_iso = {cons_rows[i]["date"]: cons_rows[i]["date_br"] for i in combo_found}
                dates = sorted(dates_by_iso)
                dates_str = ", ".join(dates_by_iso[d] for d in dates)
                combined_hist = " + ".join(cons_rows[i]["history"][:60] for i in combo_found)
                propostas.append(
                    {
                        "id": f"prop_{prop_seq}",
                        "date": tx["date"],
                        "date_br": tx["date_br"],
                        "extrato_history": tx_hist,
                        "amount": tx_amt,
                        "match_type": f"Combinação de {len(combo_found)} lançamentos ({dates_str})",
                        "consolidated_date": dates[0],
                        "consolidated_date_br": dates_str,
                        "consolidated_history": combined_hist,
                        "consolidated_items_count": len(combo_found),
                        "proposed_items": _component_rows(combo_found, cons_rows, cons_amounts),
                    }
                )
                continue

            # --- Not Found in Consolidated ---
            observation = ""
            if tx_dt is not None and tokens and tx_amt >= 100.0:
                near_boletos: List[Tuple[float, Dict[str, Any]]] = []
                for g in boleto_groups.values():
                    if g["dt"] is None:
                        continue
                    if abs((tx_dt - g["dt"]).days) > 15:
                        continue
                    if any(i in claimed_indices or i in proposed_indices for i in g["indices"]):
                        continue
                    if any(tok in g["norm_text"] for tok in tokens):
                        diff = round(tx_amt - g["sum"], 2)
                        if g["sum"] > 0 and (abs(diff) / g["sum"]) <= 0.25:
                            near_boletos.append((abs(diff), g))
                if near_boletos:
                    near_boletos.sort(key=lambda x: x[0])
                    ng = near_boletos[0][1]
                    diff_val = round(tx_amt - ng["sum"], 2)
                    b_sum_fmt = f"{ng['sum']:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                    diff_fmt = f"{abs(diff_val):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                    observation = (
                        f"Boleto {ng['boleto']} ({ng['date_br']}, {len(ng['indices'])} itens) "
                        f"soma R$ {b_sum_fmt} (diferença de R$ {diff_fmt})"
                    )
            if search_limited:
                observation = " ".join(filter(None, (observation, "A busca de combinações atingiu o limite de processamento.")))

            nao_encontrados.append(
                {
                    "date": tx["date"],
                    "date_br": tx["date_br"],
                    "extrato_history": tx_hist,
                    "amount": tx_amt,
                    "reason": "Não encontrado no relatório consolidado",
                    "observation": observation,
                }
            )

        encontrados = condo["encontrados"]
        rendimentos = condo["rendimentos"]
        total_ext = condo["summary"]["total_extrato"]
        enc_cnt = len(encontrados)
        prop_cnt = len(propostas)
        rend_cnt = len(rendimentos)
        nenc_cnt = len(nao_encontrados)
        val_enc = round(sum(e["amount"] for e in encontrados), 2)
        val_prop = round(sum(p["amount"] for p in propostas), 2)
        val_rend = round(sum(r["amount"] for r in rendimentos), 2)
        val_nenc = round(sum(n["amount"] for n in nao_encontrados), 2)
        pct = round(((enc_cnt + rend_cnt) / total_ext) * 100, 1) if total_ext > 0 else 0.0

        condo["summary"].update(
            {
                "encontrados_count": enc_cnt,
                "propostas_count": prop_cnt,
                "rendimentos_count": rend_cnt,
                "nao_encontrados_count": nenc_cnt,
                "valor_encontrados": val_enc,
                "valor_propostas": val_prop,
                "valor_rendimentos": val_rend,
                "valor_nao_encontrados": val_nenc,
                "pct_encontrados": pct,
            }
        )

    tot_ext_all = sum(c["summary"]["total_extrato"] for c in condominios_out)
    tot_enc_all = sum(c["summary"]["encontrados_count"] for c in condominios_out)
    tot_prop_all = sum(c["summary"]["propostas_count"] for c in condominios_out)
    tot_rend_all = sum(c["summary"]["rendimentos_count"] for c in condominios_out)
    tot_nenc_all = sum(c["summary"]["nao_encontrados_count"] for c in condominios_out)
    val_enc_all = round(sum(c["summary"]["valor_encontrados"] for c in condominios_out), 2)
    val_nenc_all = round(sum(c["summary"]["valor_nao_encontrados"] for c in condominios_out), 2)
    pct_all = round(((tot_enc_all + tot_rend_all) / tot_ext_all) * 100, 1) if tot_ext_all > 0 else 0.0

    return label_condominio_histories({
        "consolidated_filename": consolidated_filename,
        "consolidated_total_rows": len(cons_rows),
        "summary": {
            "total_condominios": len(condominios_out),
            "total_extrato_rows": tot_ext_all,
            "total_encontrados": tot_enc_all,
            "total_propostas": tot_prop_all,
            "total_rendimentos": tot_rend_all,
            "total_nao_encontrados": tot_nenc_all,
            "valor_encontrados": val_enc_all,
            "valor_nao_encontrados": val_nenc_all,
            "pct_encontrados": pct_all,
        },
        "condominios": condominios_out,
    })


def _safe_sheet_name(name: str, used: Set[str]) -> str:
    """Sanitizes Excel sheet title (max 31 chars, no []:*?/\\, unique)."""
    clean = re.sub(r"[\[\]:\*\?/\\]+", " ", str(name or "Condominio")).strip()
    clean = re.sub(r"\s+", " ", clean) or "Condominio"
    base = clean[:31]
    candidate = base
    n = 2
    while candidate.lower() in used:
        suffix = f" ({n})"
        candidate = f"{base[: 31 - len(suffix)]}{suffix}"
        n += 1
    used.add(candidate.lower())
    return candidate


def export_condominio_to_excel(result: Dict[str, Any], out_path: str) -> str:
    """Exports Condominium reconciliation to Excel:
      1. Resumo
      2. Lançamento (encontrados, lançamentos diretos do extrato e itens para identificar)
      3. Por histórico (subtotais por condomínio e data do extrato)
      4..N+3. One sheet per Condominium
      N+4. Não Encontrados (Todos)
    """
    wb = openpyxl.Workbook()
    used_sheets: Set[str] = set()

    navy_fill = PatternFill("solid", fgColor="1E3A5F")
    green_hdr_fill = PatternFill("solid", fgColor="0F766E")
    blue_hdr_fill = PatternFill("solid", fgColor="1D4ED8")
    red_hdr_fill = PatternFill("solid", fgColor="991B1B")
    sub_fill = PatternFill("solid", fgColor="F1F5F9")
    green_row_fill = PatternFill("solid", fgColor="ECFDF5")
    blue_row_fill = PatternFill("solid", fgColor="EFF6FF")
    red_row_fill = PatternFill("solid", fgColor="FEF2F2")
    total_fill = PatternFill("solid", fgColor="E2E8F0")

    title_font = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
    hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    sec_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    bold_font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    reg_font = Font(name="Calibri", size=10, color="1E293B")
    green_font = Font(name="Calibri", size=10, bold=True, color="065F46")
    blue_font = Font(name="Calibri", size=10, bold=True, color="1E40AF")
    red_font = Font(name="Calibri", size=10, bold=True, color="991B1B")
    thin_side = Side(style="thin", color="CBD5E1")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    money_fmt = '#,##0.00;-#,##0.00;"-"'
    pct_fmt = "0.0%"

    # ==================== Sheet 1: Resumo ====================
    ws_res = wb.active
    ws_res.title = _safe_sheet_name("Resumo", used_sheets)
    ws_res.views.sheetView[0].showGridLines = True

    ws_res.merge_cells("A1:I1")
    ws_res["A1"] = f"CONCILIAÇÃO DE CONDOMÍNIOS — Consolidado: {result.get('consolidated_filename', '')}"
    ws_res["A1"].font = title_font
    ws_res["A1"].fill = navy_fill
    ws_res["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws_res.row_dimensions[1].height = 28

    ws_res.merge_cells("A2:I2")
    ws_res["A2"] = (
        f"Total de lançamentos no relatório consolidado: {result.get('consolidated_total_rows', 0)} | "
        f"Condomínios analisados: {result['summary']['total_condominios']}"
    )
    ws_res["A2"].font = bold_font
    ws_res["A2"].fill = sub_fill
    ws_res["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws_res.row_dimensions[2].height = 20

    res_headers = [
        "Condomínio",
        "Arquivo do Extrato",
        "Lanç. Extrato",
        "Encontrados",
        "Rendimentos",
        "Não Encontrados",
        "% Conciliado",
        "Valor Encontrado (R$)",
        "Valor Não Encontrado (R$)",
    ]
    ws_res.row_dimensions[4].height = 22
    for col_i, h in enumerate(res_headers, 1):
        c = ws_res.cell(row=4, column=col_i, value=h)
        c.font = hdr_font
        c.fill = navy_fill
        c.alignment = Alignment(horizontal="center" if col_i >= 3 else "left", vertical="center")
        c.border = border

    r_idx = 5
    for condo in result.get("condominios", []):
        s = condo["summary"]
        vals = [
            condo["name"],
            condo["filename"],
            s["total_extrato"],
            s["encontrados_count"],
            s.get("rendimentos_count", len(condo.get("rendimentos", []))),
            s["nao_encontrados_count"],
            (s["pct_encontrados"] / 100.0),
            s["valor_encontrados"],
            s["valor_nao_encontrados"],
        ]
        for col_i, v in enumerate(vals, 1):
            c = ws_res.cell(row=r_idx, column=col_i, value=v)
            c.font = bold_font if col_i == 1 else reg_font
            c.border = border
            if col_i == 4:
                c.font = green_font
                c.alignment = Alignment(horizontal="center")
            elif col_i == 5:
                c.font = blue_font
                c.alignment = Alignment(horizontal="center")
            elif col_i == 6:
                c.font = red_font if s["nao_encontrados_count"] > 0 else green_font
                c.alignment = Alignment(horizontal="center")
            elif col_i == 3:
                c.alignment = Alignment(horizontal="center")
            elif col_i == 7:
                c.number_format = pct_fmt
                c.alignment = Alignment(horizontal="center")
            elif col_i in (8, 9):
                c.number_format = money_fmt
                c.alignment = Alignment(horizontal="right")
        r_idx += 1

    gs = result["summary"]
    tot_vals = [
        "TOTAL GERAL",
        "",
        gs["total_extrato_rows"],
        gs["total_encontrados"],
        gs.get("total_rendimentos", 0),
        gs["total_nao_encontrados"],
        (gs["pct_encontrados"] / 100.0),
        gs["valor_encontrados"],
        gs["valor_nao_encontrados"],
    ]
    for col_i, v in enumerate(tot_vals, 1):
        c = ws_res.cell(row=r_idx, column=col_i, value=v)
        c.font = bold_font
        c.fill = total_fill
        c.border = border
        if col_i in (3, 4, 5, 6):
            c.alignment = Alignment(horizontal="center")
        elif col_i == 7:
            c.number_format = pct_fmt
            c.alignment = Alignment(horizontal="center")
        elif col_i in (8, 9):
            c.number_format = money_fmt
            c.alignment = Alignment(horizontal="right")

    for col_i, w in enumerate([24, 40, 14, 14, 14, 17, 15, 22, 24], 1):
        ws_res.column_dimensions[get_column_letter(col_i)].width = w

    # ==================== Sheet 2: Lançamento ====================
    ws_lanc = wb.create_sheet(title=_safe_sheet_name("Lançamento", used_sheets))
    mapping_rules: List[Dict[str, Any]] = result.get("mapping_rules") or []

    def _apply_rule(hist_text: str) -> Tuple[str, str, str]:
        h_norm = _norm_text(hist_text)
        for rule in mapping_rules:
            kw = _norm_text(rule.get("keyword") or "")
            if kw and kw in h_norm:
                return (
                    str(rule.get("debit_account") or "").strip(),
                    str(rule.get("credit_account") or "").strip(),
                    str(rule.get("standard_history") or "").strip(),
                )
        return ("", "", "")

    has_rules = len(mapping_rules) > 0
    last_col_letter = "I" if has_rules else "G"
    ws_lanc.merge_cells(f"A1:{last_col_letter}1")
    ws_lanc["A1"] = "LANÇAMENTOS — ENCONTRADOS, LANÇAMENTOS DIRETOS DO EXTRATO E ITENS PARA IDENTIFICAR"
    ws_lanc["A1"].font = title_font
    ws_lanc["A1"].fill = navy_fill
    ws_lanc["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws_lanc.row_dimensions[1].height = 26

    lanc_headers = [
        "Condomínio",
        "Data",
        "Histórico (Lançamento)",
        "Valor (R$)",
        "Situação",
        "Detalhe / Identificação",
    ]
    if has_rules:
        lanc_headers.extend(["Conta Débito", "Conta Crédito"])
    lanc_headers.append("Histórico resumido")
    ws_lanc.row_dimensions[3].height = 22
    for col_i, h in enumerate(lanc_headers, 1):
        c = ws_lanc.cell(row=3, column=col_i, value=h)
        c.font = hdr_font
        c.fill = navy_fill
        c.border = border
        c.alignment = Alignment(horizontal="center" if col_i in (2, 5, 7, 8) else ("right" if col_i == 4 else "left"))

    lr = 4
    by_history: dict[tuple[str, str, str, str, str], list] = {}
    for condo in result.get("condominios", []):
        cname = condo["name"]
        entries: List[Tuple[str, str, str, float, str, str, PatternFill, Font, str]] = []

        for item in condo.get("encontrados", []):
            components = _consolidated_components(item)
            for position, component in enumerate(components, 1):
                detail = f"{item.get('match_type', '')} | Extrato: {item.get('extrato_history', '')}"
                if len(components) > 1:
                    detail += f" | Item {position}/{len(components)} • origem {component['date_br']}"
                history_label = _history_label(component["history"])
                if component.get("history_label") == "Composição sem detalhes":
                    history_label = component["history_label"]
                amount = float(component["amount"])
                cents = round(amount * 100)
                date = item.get("date", "")
                date_br = item.get("date_br", "")
                kind = "Saída" if cents < 0 else "Entrada"
                key = (cname, str(condo.get("filename") or ""), date, _norm_text(history_label), kind)
                group = by_history.setdefault(key, [date_br, history_label, 0, 0])
                group[2] += 1
                group[3] += cents
                entries.append((
                    date, date_br, component["history"], amount,
                    "ENCONTRADO", detail, green_row_fill, green_font, history_label,
                ))

        for item in condo.get("rendimentos", []):
            history = _format_auto_extrato_history(item.get("extrato_history") or "Rend Pago Aplic Aut Mais")
            sit_label = item.get("status") or _aplic_aut_label(history)
            entries.append(
                (
                    item.get("date", ""),
                    item.get("date_br", ""),
                    history,
                    float(item.get("amount", 0.0)),
                    sit_label,
                    "Levado direto do extrato para Lançamento",
                    blue_row_fill,
                    blue_font,
                    "",
                )
            )

        for item in condo.get("propostas", []):
            entries.append(
                (
                    item.get("date", ""),
                    item.get("date_br", ""),
                    item.get("extrato_history", ""),
                    float(item.get("amount", 0.0)),
                    "PROPOSTA PENDENTE",
                    f"Sugestão: {item.get('match_type', '')}",
                    red_row_fill,
                    red_font,
                    "",
                )
            )

        for item in condo.get("nao_encontrados", []):
            user_ident = str(item.get("user_identification") or "").strip()
            if user_ident:
                entries.append(
                    (
                        item.get("date", ""),
                        item.get("date_br", ""),
                        f"{item.get('extrato_history', '')} — {user_ident}",
                        float(item.get("amount", 0.0)),
                        "IDENTIFICADO",
                        user_ident,
                        blue_row_fill,
                        blue_font,
                        "",
                    )
                )
            else:
                entries.append(
                    (
                        item.get("date", ""),
                        item.get("date_br", ""),
                        item.get("extrato_history", ""),
                        float(item.get("amount", 0.0)),
                        "NÃO ENCONTRADO - IDENTIFICAR",
                        item.get("observation") or "Consta apenas no extrato bancário",
                        red_row_fill,
                        red_font,
                        "",
                    )
                )

        entries.sort(key=lambda e: e[0])
        for _dt, dt_br, hist, amt, sit, det, rfill, sfont, history_label in entries:
            deb_acc, cred_acc, std_hist = _apply_rule(hist) if has_rules else ("", "", "")
            final_hist = hist if hist == _CUSTAS_HISTORY else std_hist or hist
            vals: List[Any] = [cname, dt_br, final_hist, amt, sit, det]
            if has_rules:
                vals.extend([deb_acc, cred_acc])
            vals.append(history_label)
            for col_i, v in enumerate(vals, 1):
                c = ws_lanc.cell(row=lr, column=col_i, value=v)
                if col_i == len(lanc_headers):
                    c.data_type = "s"
                c.fill = rfill
                c.border = border
                c.font = bold_font if col_i == 1 else (sfont if col_i == 5 else reg_font)
                if col_i in (2, 5, 7, 8):
                    c.alignment = Alignment(horizontal="center")
                elif col_i == 4:
                    c.number_format = money_fmt
                    c.alignment = Alignment(horizontal="right")
            lr += 1

    lanc_widths = [20, 14, 58, 16, 28, 48] + ([18, 18] if has_rules else []) + [38]
    for col_i, w in enumerate(lanc_widths, 1):
        ws_lanc.column_dimensions[get_column_letter(col_i)].width = w

    ws_history = wb.create_sheet(title=_safe_sheet_name("Por histórico", used_sheets))
    ws_history.append(["Condomínio", "Arquivo do extrato", "Data do extrato", "Histórico resumido", "Tipo", "Itens", "Subtotal (R$)"])
    for cell in ws_history[1]:
        cell.fill = navy_fill
        cell.font = hdr_font
    for (name, filename, _date, _label, kind), (date_br, label, count, cents) in sorted(by_history.items()):
        ws_history.append([name, filename, date_br, label, kind, count, cents / 100])
        row = ws_history[ws_history.max_row]
        for cell in row[:5]:
            cell.data_type = "s"
        row[-1].number_format = money_fmt
    for index, width in enumerate((26, 34, 17, 46, 12, 10, 18), 1):
        ws_history.column_dimensions[get_column_letter(index)].width = width
    ws_history.freeze_panes = "A2"
    ws_history.auto_filter.ref = ws_history.dimensions

    # ==================== Per-Condominium Sheets ====================
    all_missing: List[Tuple[str, Dict[str, Any]]] = []

    for condo in result.get("condominios", []):
        ws = wb.create_sheet(title=_safe_sheet_name(condo["name"], used_sheets))
        s = condo["summary"]

        ws.merge_cells("A1:G1")
        ws["A1"] = f"CONDOMÍNIO: {condo['name'].upper()} — Extrato: {condo['filename']}"
        ws["A1"].font = title_font
        ws["A1"].fill = navy_fill
        ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[1].height = 26

        ws.merge_cells("A2:G2")
        ws["A2"] = (
            f"Extrato: {s['total_extrato']} lançamentos | "
            f"Encontrados: {s['encontrados_count']} | "
            f"Rendimentos: {s.get('rendimentos_count', len(condo.get('rendimentos', [])))} | "
            f"Não Encontrados: {s['nao_encontrados_count']}"
        )
        ws["A2"].font = bold_font
        ws["A2"].fill = sub_fill
        ws["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[2].height = 20

        # Section 1: Encontrados
        row_cur = 4
        ws.merge_cells(start_row=row_cur, start_column=1, end_row=row_cur, end_column=7)
        ws.cell(row=row_cur, column=1, value=f"ENCONTRADOS NO RELATÓRIO CONSOLIDADO ({s['encontrados_count']})").font = sec_font
        ws.cell(row=row_cur, column=1).fill = green_hdr_fill
        ws.cell(row=row_cur, column=1).alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[row_cur].height = 22
        row_cur += 1

        enc_headers = [
            "Data Extrato", "Histórico no Extrato", "Valor Extrato (R$)", "Tipo de Vínculo",
            "Data Consolidado", "Histórico no Consolidado", "Qtd. Itens", "Valor Consolidado (R$)",
        ]
        for col_i, h in enumerate(enc_headers, 1):
            cell = ws.cell(row=row_cur, column=col_i, value=h)
            cell.font = bold_font
            cell.fill = sub_fill
            cell.border = border
            cell.alignment = Alignment(horizontal="center" if col_i in (1, 3, 5, 7, 8) else "left")
        ws.column_dimensions["H"].width = 23
        row_cur += 1

        if condo.get("encontrados"):
            for item in condo["encontrados"]:
                components = item.get("consolidated_items") or [{
                    "date_br": item["consolidated_date_br"], "history": item["consolidated_history"],
                    "amount": item["amount"],
                }]
                for index, component in enumerate(components):
                    vals = [
                        item["date_br"] if index == 0 else None, item["extrato_history"] if index == 0 else None,
                        item["amount"] if index == 0 else None, item["match_type"] if index == 0 else None,
                        component["date_br"], component["history"], item["consolidated_items_count"] if index == 0 else None,
                        component["amount"],
                    ]
                    for col_i, value in enumerate(vals, 1):
                        cell = ws.cell(row=row_cur, column=col_i, value=value)
                        cell.font = reg_font
                        cell.fill = green_row_fill
                        cell.border = border
                        if col_i in (1, 5, 7):
                            cell.alignment = Alignment(horizontal="center")
                        elif col_i in (3, 8):
                            cell.number_format = money_fmt
                            cell.alignment = Alignment(horizontal="right")
                    row_cur += 1
        else:
            ws.merge_cells(start_row=row_cur, start_column=1, end_row=row_cur, end_column=8)
            cell = ws.cell(row=row_cur, column=1, value="Nenhum lançamento encontrado no relatório consolidado.")
            cell.font = reg_font
            cell.border = border
            row_cur += 1

        # Section 2: Lançamentos diretos do extrato
        if condo.get("rendimentos"):
            row_cur += 1
            ws.merge_cells(start_row=row_cur, start_column=1, end_row=row_cur, end_column=7)
            ws.cell(
                row=row_cur,
                column=1,
                value=f"LANÇAMENTOS DIRETOS DO EXTRATO ({len(condo['rendimentos'])})",
            ).font = sec_font
            ws.cell(row=row_cur, column=1).fill = blue_hdr_fill
            ws.cell(row=row_cur, column=1).alignment = Alignment(horizontal="left", vertical="center", indent=1)
            ws.row_dimensions[row_cur].height = 22
            row_cur += 1

            for item in condo["rendimentos"]:
                ws.merge_cells(start_row=row_cur, start_column=5, end_row=row_cur, end_column=7)
                history = _format_auto_extrato_history(item["extrato_history"])
                vals = [
                    item["date_br"],
                    history,
                    item["amount"],
                    item.get("status") or _aplic_aut_label(history),
                    "Levado para aba Lançamento",
                ]
                for col_i in range(1, 8):
                    v = vals[col_i - 1] if col_i <= 5 else None
                    c = ws.cell(row=row_cur, column=col_i, value=v)
                    c.font = blue_font if col_i == 4 else reg_font
                    c.fill = blue_row_fill
                    c.border = border
                    if col_i == 1:
                        c.alignment = Alignment(horizontal="center")
                    elif col_i == 3:
                        c.number_format = money_fmt
                        c.alignment = Alignment(horizontal="right")
                row_cur += 1

        # Section 3: Não Encontrados
        row_cur += 1
        ws.merge_cells(start_row=row_cur, start_column=1, end_row=row_cur, end_column=7)
        ws.cell(
            row=row_cur,
            column=1,
            value=f"NÃO ENCONTRADOS NO CONSOLIDADO — CONSTAM APENAS NO EXTRATO ({s['nao_encontrados_count']})",
        ).font = sec_font
        ws.cell(row=row_cur, column=1).fill = red_hdr_fill
        ws.cell(row=row_cur, column=1).alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[row_cur].height = 22
        row_cur += 1

        nenc_headers = ["Data Extrato", "Histórico no Extrato", "Valor (R$)", "Status", "Observação", "", ""]
        for col_i in range(1, 8):
            c = ws.cell(row=row_cur, column=col_i, value=nenc_headers[col_i - 1])
            c.font = bold_font
            c.fill = sub_fill
            c.border = border
            c.alignment = Alignment(horizontal="center" if col_i in (1, 3) else "left")
        ws.merge_cells(start_row=row_cur, start_column=5, end_row=row_cur, end_column=7)
        row_cur += 1

        if condo.get("nao_encontrados"):
            for item in condo["nao_encontrados"]:
                all_missing.append((condo["name"], item))
                ws.merge_cells(start_row=row_cur, start_column=5, end_row=row_cur, end_column=7)
                vals = [
                    item["date_br"],
                    item["extrato_history"],
                    item["amount"],
                    item["reason"],
                    item.get("observation") or "—",
                ]
                for col_i in range(1, 8):
                    v = vals[col_i - 1] if col_i <= 5 else None
                    c = ws.cell(row=row_cur, column=col_i, value=v)
                    c.font = red_font if col_i == 4 else reg_font
                    c.fill = red_row_fill
                    c.border = border
                    if col_i == 1:
                        c.alignment = Alignment(horizontal="center")
                    elif col_i == 3:
                        c.number_format = money_fmt
                        c.alignment = Alignment(horizontal="right")
                row_cur += 1
        else:
            ws.merge_cells(start_row=row_cur, start_column=1, end_row=row_cur, end_column=7)
            c = ws.cell(row=row_cur, column=1, value="Todos os lançamentos deste extrato foram encontrados no consolidado!")
            c.font = green_font
            c.border = border
            row_cur += 1

        for col_i, w in enumerate([14, 34, 16, 32, 16, 56, 12], 1):
            ws.column_dimensions[get_column_letter(col_i)].width = w

    # ==================== Final Sheet: Não Encontrados (Todos) ====================
    ws_miss = wb.create_sheet(title=_safe_sheet_name("Não Encontrados (Todos)", used_sheets))
    ws_miss.merge_cells("A1:F1")
    ws_miss["A1"] = f"LANÇAMENTOS DO EXTRATO NÃO ENCONTRADOS NO CONSOLIDADO ({len(all_missing)})"
    ws_miss["A1"].font = title_font
    ws_miss["A1"].fill = red_hdr_fill
    ws_miss["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws_miss.row_dimensions[1].height = 26

    miss_headers = ["Condomínio", "Data Extrato", "Histórico no Extrato", "Valor (R$)", "Status", "Observação"]
    ws_miss.row_dimensions[3].height = 22
    for col_i, h in enumerate(miss_headers, 1):
        c = ws_miss.cell(row=3, column=col_i, value=h)
        c.font = hdr_font
        c.fill = navy_fill
        c.border = border
        c.alignment = Alignment(horizontal="center" if col_i in (2, 4) else "left")

    mr = 4
    if all_missing:
        for condo_name, item in all_missing:
            vals = [
                condo_name,
                item["date_br"],
                item["extrato_history"],
                item["amount"],
                item["reason"],
                item.get("observation") or "—",
            ]
            for col_i, v in enumerate(vals, 1):
                c = ws_miss.cell(row=mr, column=col_i, value=v)
                c.font = bold_font if col_i == 1 else (red_font if col_i == 5 else reg_font)
                c.fill = red_row_fill
                c.border = border
                if col_i == 2:
                    c.alignment = Alignment(horizontal="center")
                elif col_i == 4:
                    c.number_format = money_fmt
                    c.alignment = Alignment(horizontal="right")
            mr += 1
    else:
        ws_miss.merge_cells("A4:F4")
        ws_miss["A4"] = "Nenhum lançamento ausente — 100% dos extratos encontrados no consolidado!"
        ws_miss["A4"].font = green_font

    for col_i, w in enumerate([22, 14, 34, 16, 36, 48], 1):
        ws_miss.column_dimensions[get_column_letter(col_i)].width = w

    wb.save(out_path)
    return out_path
