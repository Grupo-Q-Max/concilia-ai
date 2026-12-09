"use client";

import { formatAccountingDate } from "@/lib/accounting-date";
import React, { useState } from "react";
import { Scale, AlertCircle, GitMerge, Loader2, ArrowRight } from "lucide-react";
import { ReconciliationPair, Transaction, undoReconciliationV5 } from "@/lib/api";
import { displayNf } from "@/components/SmartSuggestions";

interface DivergencesTableProps {
  jobId?: string | null;
  divergentPairs: ReconciliationPair[];
  unmappedDebits: Transaction[];
  onRefresh?: () => Promise<void>;
  onNavigateManual?: () => void;
}

export const DivergencesTable: React.FC<DivergencesTableProps> = ({
  jobId,
  divergentPairs,
  unmappedDebits,
  onRefresh,
  onNavigateManual,
}) => {
  const [releasingId, setReleasingId] = useState<string | null>(null);
  const [releasingAll, setReleasingAll] = useState(false);
  const [feedback, setFeedback] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  const formatMoney = (val: any) => {
    const num = parseFloat(val || 0);
    return num.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
  };

  const releasePairToManual = async (pair: ReconciliationPair, goToManual = true) => {
    if (!jobId) return;
    setReleasingId(pair.id);
    setFeedback(null);
    try {
      await undoReconciliationV5(
        jobId,
        pair.id,
        "CURRENT",
        "Liberado de Divergências & Centavos para conciliação manual"
      );
      if (onRefresh) await onRefresh();
      setFeedback({ type: "ok", text: `NF ${pair.nf || "S/N"} liberada para a Conciliação Manual.` });
      if (goToManual && onNavigateManual) onNavigateManual();
    } catch (err: any) {
      setFeedback({ type: "err", text: err?.message || "Não foi possível liberar o lançamento para conciliação manual." });
    } finally {
      setReleasingId(null);
    }
  };

  const releaseAllToManual = async () => {
    if (!jobId || divergentPairs.length === 0) return;
    setReleasingAll(true);
    setFeedback(null);
    let okCount = 0;
    let lastErr = "";
    try {
      for (const pair of divergentPairs) {
        try {
          await undoReconciliationV5(
            jobId,
            pair.id,
            "CURRENT",
            "Liberado em lote de Divergências & Centavos para conciliação manual"
          );
          okCount += 1;
        } catch (err: any) {
          lastErr = err?.message || "Erro ao liberar item.";
        }
      }
      if (onRefresh) await onRefresh();
      if (okCount > 0) {
        setFeedback({ type: "ok", text: `${okCount} caso(s) liberado(s) para a Conciliação Manual.` });
        if (onNavigateManual) onNavigateManual();
      } else if (lastErr) {
        setFeedback({ type: "err", text: lastErr });
      }
    } finally {
      setReleasingAll(false);
    }
  };

  return (
    <div className="space-y-6">
      {feedback && (
        <div
          role="status"
          className={`rounded-xl border px-4 py-2.5 text-xs font-semibold ${
            feedback.type === "ok"
              ? "border-emerald-200 bg-emerald-50 text-emerald-800"
              : "border-rose-200 bg-rose-50 text-rose-800"
          }`}
        >
          {feedback.text}
        </div>
      )}

      {/* 1. Diferenças de Centavos */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-slate-200">
          <div>
            <h3 className="text-base font-bold text-slate-900 flex flex-wrap items-center gap-2">
              <Scale className="w-5 h-5 text-rose-500" />
              <span>Diferenças Residuais de Centavos (Arredondamento / Descontos)</span>
              <span className="text-xs font-mono px-2 py-0.5 rounded-full bg-rose-100 text-rose-800 font-bold">
                {divergentPairs.length} Casos
              </span>
            </h3>
            <p className="text-xs text-slate-500 mt-0.5">
              Lançamentos associados automaticamente com divergência mínima. Você pode liberá-los para refazer o vínculo na Conciliação Manual.
            </p>
          </div>
          {jobId && divergentPairs.length > 0 && (
            <button
              type="button"
              disabled={releasingAll || releasingId !== null}
              onClick={() => void releaseAllToManual()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 hover:bg-blue-700 text-white px-3 py-2 text-xs font-bold shadow-xs disabled:opacity-50 transition"
            >
              {releasingAll ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <GitMerge className="w-3.5 h-3.5" />}
              Liberar todos p/ Conciliação Manual
            </button>
          )}
        </div>

        <div className="overflow-auto max-h-[60vh]">
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 z-10 bg-slate-50 text-slate-600 font-semibold border-b border-slate-200 shadow-2xs">
              <tr>
                <th className="py-3 px-4">Nota Fiscal</th>
                <th className="py-3 px-4">Fornecedor</th>
                <th className="py-3 px-4 text-right">Valor da Provisão</th>
                <th className="py-3 px-4 text-right">Valor do Pagamento</th>
                <th className="py-3 px-4 text-right">Diferença Residual</th>
                <th className="py-3 px-4">Justificativa & Auditoria</th>
                {jobId && <th className="py-3 px-4 text-center">Conciliação Manual</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {divergentPairs.length === 0 ? (
                <tr>
                  <td colSpan={jobId ? 7 : 6} className="py-6 text-center text-slate-400">
                    Nenhuma divergência de centavos encontrada.
                  </td>
                </tr>
              ) : (
                divergentPairs.map((item) => (
                  <tr key={item.id} className="hover:bg-rose-50/20 transition-colors">
                    <td className="py-3 px-4 font-mono font-bold text-slate-900">
                      NF {item.nf}
                    </td>
                    <td className="py-3 px-4 font-medium text-slate-800">
                      {item.supplier}
                    </td>
                    <td className="py-3 px-4 text-right font-mono text-slate-700">
                      {formatMoney(item.invoice_amount)}
                    </td>
                    <td className="py-3 px-4 text-right font-mono text-slate-700">
                      {formatMoney(item.payment_amount)}
                    </td>
                    <td className="py-3 px-4 text-right font-mono font-bold text-rose-600">
                      {parseFloat(item.difference) > 0 ? "+" : ""}
                      {formatMoney(item.difference)}
                    </td>
                    <td className="py-3 px-4 text-slate-500">
                      {item.match_notes}
                    </td>
                    {jobId && (
                      <td className="py-3 px-4 text-center whitespace-nowrap">
                        <button
                          type="button"
                          disabled={releasingAll || releasingId !== null}
                          onClick={() => void releasePairToManual(item, true)}
                          className="inline-flex items-center gap-1 rounded-lg border border-blue-200 bg-blue-50 hover:bg-blue-100 text-blue-800 px-2.5 py-1.5 text-[11px] font-bold disabled:opacity-50 transition"
                        >
                          {releasingId === item.id ? (
                            <Loader2 className="w-3.5 h-3.5 animate-spin" />
                          ) : (
                            <GitMerge className="w-3.5 h-3.5" />
                          )}
                          Enviar p/ Manual
                        </button>
                      </td>
                    )}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* 2. Pagamentos Sem Provisão */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-slate-200">
          <div>
            <h3 className="text-base font-bold text-slate-900 flex flex-wrap items-center gap-2">
              <AlertCircle className="w-5 h-5 text-amber-500" />
              <span>Pagamentos / Recebimentos Pendentes (Sem Provisão Vinculada)</span>
              <span className="text-xs font-mono px-2 py-0.5 rounded-full bg-slate-100 text-slate-700 font-bold">
                {unmappedDebits.length} Itens
              </span>
            </h3>
            <p className="text-xs text-slate-500 mt-0.5">
              Estes lançamentos já estão disponíveis na coluna direita da Conciliação Manual para vínculo livre.
            </p>
          </div>
          {onNavigateManual && unmappedDebits.length > 0 && (
            <button
              type="button"
              onClick={onNavigateManual}
              className="inline-flex items-center gap-1.5 rounded-lg border border-blue-200 bg-blue-50 hover:bg-blue-100 text-blue-800 px-3 py-2 text-xs font-bold transition"
            >
              Abrir na Conciliação Manual
              <ArrowRight className="w-3.5 h-3.5" />
            </button>
          )}
        </div>

        <div className="overflow-auto max-h-[60vh]">
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 z-10 bg-slate-50 text-slate-600 font-semibold border-b border-slate-200 shadow-2xs">
              <tr>
                <th className="py-3 px-4">Linha</th>
                <th className="py-3 px-4">Data Pagto</th>
                <th className="py-3 px-4">NF Extraída</th>
                <th className="py-3 px-4">Fornecedor</th>
                <th className="py-3 px-4">Histórico Contábil</th>
                <th className="py-3 px-4 text-right">Valor do Pagto</th>
                <th className="py-3 px-4 text-center">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {unmappedDebits.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-6 text-center text-slate-400">
                    Nenhum pagamento sem provisão. Todos os pagamentos foram devidamente conciliados ou compensados!
                  </td>
                </tr>
              ) : (
                unmappedDebits.map((item) => (
                  <tr key={item.id} className="hover:bg-slate-50">
                    <td className="py-3 px-4 font-mono text-slate-400 whitespace-nowrap">#{item.row_index}</td>
                    <td className="py-3 px-4 font-mono text-slate-600 whitespace-nowrap">{formatAccountingDate(item.trans_date)}</td>
                    <td className="py-3 px-4 font-mono font-bold text-slate-900 whitespace-nowrap">{displayNf(item.extracted_nf, item.history)}</td>
                    <td className="py-3 px-4 font-medium text-slate-800 max-w-[220px] truncate" title={item.extracted_supplier || ""}>{item.extracted_supplier}</td>
                    <td className="py-3 px-4 text-slate-500 max-w-[260px] truncate" title={item.history || ""}>{item.history}</td>
                    <td className="py-3 px-4 text-right font-mono font-bold text-slate-900 whitespace-nowrap">{formatMoney(item.amount)}</td>
                    <td className="py-3 px-4 text-center whitespace-nowrap">
                      <span className="inline-flex px-2.5 py-0.5 rounded-full text-[10px] font-semibold bg-rose-100 text-rose-800 whitespace-nowrap">
                        Sem Provisão
                      </span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
