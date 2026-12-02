"use client";

import React, { useMemo, useState } from "react";
import { Search, Clock, AlertTriangle, Building } from "lucide-react";
import { Transaction } from "@/lib/api";
import { displayNf } from "@/components/SmartSuggestions";

interface OpenInvoicesTableProps {
  items: Transaction[];
}

type AgingBucket = "ALL" | "0_30" | "31_60" | "61_90" | "90_PLUS";

function parseDateMs(raw?: string): number | null {
  if (!raw) return null;
  const s = String(raw).trim();
  const iso = s.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (iso) return Date.UTC(Number(iso[1]), Number(iso[2]) - 1, Number(iso[3]));
  const br = s.match(/^(\d{2})\/(\d{2})\/(\d{4})/);
  if (br) return Date.UTC(Number(br[3]), Number(br[2]) - 1, Number(br[1]));
  return null;
}

function getBucket(days: number | null): Exclude<AgingBucket, "ALL"> {
  if (days === null || days <= 30) return "0_30";
  if (days <= 60) return "31_60";
  if (days <= 90) return "61_90";
  return "90_PLUS";
}

export const OpenInvoicesTable: React.FC<OpenInvoicesTableProps> = ({ items }) => {
  const [search, setSearch] = useState("");
  const [agingFilter, setAgingFilter] = useState<AgingBucket>("ALL");

  // Data-base para cálculo de Aging: maior data de emissão do documento (ou hoje se mais recente)
  const refDateMs = useMemo(() => {
    const today = new Date();
    const todayUtc = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
    let maxMs = 0;
    items.forEach((it) => {
      const ms = parseDateMs(it.trans_date);
      if (ms && ms > maxMs) maxMs = ms;
    });
    return maxMs > 0 ? Math.max(maxMs, todayUtc) : todayUtc;
  }, [items]);

  const enriched = useMemo(() => {
    return items.map((item) => {
      const ms = parseDateMs(item.trans_date);
      const days = ms !== null ? Math.max(0, Math.floor((refDateMs - ms) / 86400000)) : null;
      return { item, days, bucket: getBucket(days) };
    });
  }, [items, refDateMs]);

  const agingStats = useMemo(() => {
    const stats: Record<AgingBucket, { count: number; total: number }> = {
      ALL: { count: 0, total: 0 },
      "0_30": { count: 0, total: 0 },
      "31_60": { count: 0, total: 0 },
      "61_90": { count: 0, total: 0 },
      "90_PLUS": { count: 0, total: 0 },
    };
    enriched.forEach(({ item, bucket }) => {
      const val = parseFloat(item.remaining_amount || "0") || 0;
      stats.ALL.count += 1;
      stats.ALL.total += val;
      stats[bucket].count += 1;
      stats[bucket].total += val;
    });
    return stats;
  }, [enriched]);

  const filtered = enriched.filter(({ item, bucket }) => {
    if (agingFilter !== "ALL" && bucket !== agingFilter) return false;
    const q = search.trim().toLowerCase();
    if (!q) return true;
    const nfVal = displayNf(item.extracted_nf, item.history);
    return Boolean(
      (item.extracted_nf && item.extracted_nf.toLowerCase().includes(q)) ||
      (nfVal && nfVal.toLowerCase().includes(q)) ||
      (item.extracted_supplier && item.extracted_supplier.toLowerCase().includes(q)) ||
      (item.history && item.history.toLowerCase().includes(q))
    );
  });

  const formatMoney = (val: any) => {
    const num = parseFloat(val || 0);
    return num.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
  };

  const totalOpenSum = filtered.reduce((acc, { item }) => acc + parseFloat(item.remaining_amount || "0"), 0);

  return (
    <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden space-y-4 p-4">
      {/* Top Banner */}
      <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4 pb-4 border-b border-slate-200">
        <div>
          <h3 className="text-base font-bold text-slate-900 flex items-center space-x-2">
            <span>Notas Fiscais em Aberto (Contas a Pagar)</span>
            <span className="text-xs font-mono px-2 py-0.5 rounded-full bg-amber-100 text-amber-800 font-bold">
              {filtered.length} Títulos
            </span>
          </h3>
          <p className="text-xs text-slate-500">
            Títulos contábeis provisionados no período que não possuem quitação correspondente.
          </p>
        </div>

        <div className="flex items-center space-x-3 w-full sm:w-auto">
          <div className="bg-amber-50 border border-amber-200 px-3.5 py-1.5 rounded-lg text-right">
            <span className="text-[10px] uppercase font-bold text-amber-700 block">Total a Pagar</span>
            <span className="font-mono font-bold text-sm text-amber-900">{formatMoney(totalOpenSum)}</span>
          </div>

          <div className="relative w-full sm:w-64">
            <Search className="w-4 h-4 absolute left-3 top-2.5 text-slate-400" />
            <input
              type="text"
              placeholder="Buscar NF ou Fornecedor..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="w-full pl-9 pr-3 py-1.5 text-xs rounded-lg border border-slate-200 focus:outline-none focus:ring-2 focus:ring-amber-500/20 focus:border-amber-500"
            />
          </div>
        </div>
      </div>

      {/* Aging (Faixas de tempo em aberto) */}
      <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
        {(
          [
            { id: "ALL", label: "Todos", color: "slate" },
            { id: "0_30", label: "0 – 30 dias", color: "emerald" },
            { id: "31_60", label: "31 – 60 dias", color: "amber" },
            { id: "61_90", label: "61 – 90 dias", color: "orange" },
            { id: "90_PLUS", label: "+90 dias", color: "rose" },
          ] as const
        ).map((b) => {
          const st = agingStats[b.id];
          const active = agingFilter === b.id;
          return (
            <button
              key={b.id}
              type="button"
              onClick={() => setAgingFilter(b.id)}
              className={`text-left rounded-xl border p-2.5 transition cursor-pointer ${
                active
                  ? "border-amber-500 bg-amber-50 ring-1 ring-amber-400"
                  : "border-slate-200 bg-slate-50/60 hover:border-slate-300"
              }`}
            >
              <div className="flex items-center justify-between text-[10px] font-bold uppercase tracking-wider text-slate-500">
                <span>{b.label}</span>
                <span className="font-mono text-slate-700">{st.count}</span>
              </div>
              <p
                className={`mt-1 font-mono text-xs font-black ${
                  b.id === "90_PLUS" && st.count > 0
                    ? "text-rose-700"
                    : b.id === "61_90" && st.count > 0
                    ? "text-amber-800"
                    : "text-slate-900"
                }`}
              >
                {formatMoney(st.total)}
              </p>
            </button>
          );
        })}
      </div>

      {/* Table */}
      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className="bg-slate-50 text-slate-600 font-semibold border-b border-slate-200">
            <tr>
              <th className="py-3 px-4">Linha Razão</th>
              <th className="py-3 px-4">Data Emissão</th>
              <th className="py-3 px-3 text-center">Idade</th>
              <th className="py-3 px-4">Nota Fiscal</th>
              <th className="py-3 px-4">Fornecedor</th>
              <th className="py-3 px-4">Histórico Contábil</th>
              <th className="py-3 px-4 text-right">Valor Original</th>
              <th className="py-3 px-4 text-right">Saldo a Pagar</th>
              <th className="py-3 px-4 text-center">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {filtered.length === 0 ? (
              <tr>
                <td colSpan={9} className="py-8 text-center text-slate-400">
                  Nenhuma nota em aberto encontrada.
                </td>
              </tr>
            ) : (
              filtered.map(({ item, days, bucket }) => (
                <tr key={item.id} className="hover:bg-amber-50/30 transition-colors">
                  <td className="py-3 px-4 font-mono text-slate-400">
                    #{item.row_index}
                  </td>
                  <td className="py-3 px-4 font-mono text-slate-600 whitespace-nowrap">
                    {item.trans_date}
                  </td>
                  <td className="py-3 px-3 text-center whitespace-nowrap">
                    {days !== null ? (
                      <span
                        className={`inline-block px-2 py-0.5 rounded-full text-[10px] font-mono font-bold ${
                          bucket === "90_PLUS"
                            ? "bg-rose-100 text-rose-800"
                            : bucket === "61_90"
                            ? "bg-orange-100 text-orange-800"
                            : bucket === "31_60"
                            ? "bg-amber-100 text-amber-800"
                            : "bg-slate-100 text-slate-600"
                        }`}
                      >
                        {days}d
                      </span>
                    ) : (
                      <span className="text-slate-300">-</span>
                    )}
                  </td>
                  <td className="py-3 px-4 font-mono font-bold text-slate-900">
                    NF {displayNf(item.extracted_nf, item.history)}
                  </td>
                  <td className="py-3 px-4 font-semibold text-slate-800 max-w-xs truncate" title={item.extracted_supplier}>
                    {item.extracted_supplier}
                  </td>
                  <td className="py-3 px-4 text-slate-500 max-w-md truncate" title={item.history}>
                    {item.history}
                  </td>
                  <td className="py-3 px-4 text-right font-mono text-slate-600">
                    {formatMoney(item.amount)}
                  </td>
                  <td className="py-3 px-4 text-right font-mono font-bold text-amber-700">
                    {formatMoney(item.remaining_amount)}
                  </td>
                  <td className="py-3 px-4 text-center">
                    <span className="inline-flex items-center space-x-1 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-amber-100 text-amber-800">
                      <Clock className="w-3 h-3" />
                      <span>{
            Number(item.matched_amount || 0) > 0
                ? "Parcial"
                : "Em Aberto"
        }</span>
                    </span>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};

// CONCILIA_V5_OPEN_PARTIAL
