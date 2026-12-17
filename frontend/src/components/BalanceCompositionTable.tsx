"use client";
import { formatAccountingDate } from "@/lib/accounting-date";
import React, { useMemo, useState } from "react";
import UndoReconciliation from "@/components/UndoReconciliation";
import CompositionSourceDialog, { type CompositionPayment, type CompositionSource } from "@/components/CompositionSourceDialog";

type CompositionFilter = "ALL" | "OPENING" | "PARTIAL" | "OPEN" | "CENT";

function compositionEntryId(id?: string) {
  return id?.replace(/_PARTIAL_(?:PAY|INV|REC|FAT)$/, "").replace(/^OPENING_MATCH:/, "OPENING:") ?? "";
}

const classifyRow = (r: any) => {
  const kind = String(r.kind || "").toLowerCase();
  const status = String(r.status || "").toLowerCase();
  const matched = Number(r.matched_amount || 0);
  const isOpening = r.origin === "SALDO_ANTERIOR" || kind.includes("saldo anterior");
  const isCent = kind.includes("centavos") || status.includes("centavos");
  const isPartial = !isCent && (matched > 0 || status.includes("parcial") || kind.includes("parcial"));
  const isOpen = !isCent && !isPartial;
  return { isOpening, isPartial, isOpen, isCent };
};

export const BalanceCompositionTable: React.FC<{
  job: any;
  summary: any;
  openItems: any[];
  divergentItems: any[];
  onOpenAudit: () => void;
  onRefresh: () => Promise<void>;
  revision: number;
}> = ({ job, summary, onOpenAudit, onRefresh }) => {
  const [search, setSearch] = useState("");
  const [categoryFilter, setCategoryFilter] = useState<CompositionFilter>("ALL");
  const [selectedEntry, setSelectedEntry] = useState<{ id: string; kind: string } | null>(null);
  const c = summary?.composition_v3;
  const sources: Record<string, CompositionSource> = summary?.composition_sources ?? {};
  const fmt = (v: any) =>
    Number(v || 0).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });

  const allRows: any[] = useMemo(() => (Array.isArray(c?.rows) ? c.rows : []), [c]);
  const paymentsByEntry = useMemo(() => {
    const index = new Map<string, CompositionPayment[]>();
    const payments: CompositionPayment[] = Array.isArray(c?.payment_details) ? c.payment_details : [];
    for (const payment of payments) {
      for (const id of [payment.invoice_trans_id, payment.payment_trans_id]) {
        const linked = index.get(id);
        if (linked) linked.push(payment);
        else index.set(id, [payment]);
      }
    }
    return index;
  }, [c]);
  const selectedRow = selectedEntry && allRows.find((row) =>
    row.transaction_id === selectedEntry.id && row.kind === selectedEntry.kind
  );

  const counts = useMemo(() => {
    let opening = 0;
    let partial = 0;
    let open = 0;
    let cent = 0;
    allRows.forEach((r) => {
      const cls = classifyRow(r);
      if (cls.isOpening) opening++;
      if (cls.isPartial) partial++;
      if (cls.isOpen) open++;
      if (cls.isCent) cent++;
    });
    return { all: allRows.length, opening, partial, open, cent };
  }, [allRows]);

  const filteredRows = useMemo(() => {
    const q = search.trim().toLowerCase();
    return allRows.filter((r) => {
      const cls = classifyRow(r);
      if (categoryFilter === "OPENING" && !cls.isOpening) return false;
      if (categoryFilter === "PARTIAL" && !cls.isPartial) return false;
      if (categoryFilter === "OPEN" && !cls.isOpen) return false;
      if (categoryFilter === "CENT" && !cls.isCent) return false;
      if (!q) return true;
      return JSON.stringify(r).toLowerCase().includes(q);
    });
  }, [allRows, categoryFilter, search]);

  const filteredSubtotal = useMemo(
    () => filteredRows.reduce((acc, r) => acc + Number(r.value || 0), 0),
    [filteredRows]
  );

  if (!c) return <div>Composição indisponível.</div>;

  const filterPills: Array<{ id: CompositionFilter; label: string; count: number; tone: string }> = [
    { id: "ALL", label: "Todos", count: counts.all, tone: "bg-slate-900 text-white" },
    { id: "OPENING", label: "Saldo Anterior", count: counts.opening, tone: "bg-emerald-600 text-white" },
    { id: "PARTIAL", label: "Baixa Parcial", count: counts.partial, tone: "bg-amber-600 text-white" },
    { id: "OPEN", label: "Em Aberto", count: counts.open, tone: "bg-blue-600 text-white" },
    { id: "CENT", label: "Divergência de Centavos", count: counts.cent, tone: "bg-rose-600 text-white" },
  ];

  return (
    <div className="space-y-4 bg-white p-5 rounded-2xl border border-slate-200 shadow-sm">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-extrabold text-slate-900 tracking-tight">
            Composição analítica do saldo final
          </h2>
          <p className="text-xs text-slate-500">Débito positivo; crédito negativo.</p>
        </div>
        <button
          type="button"
          className="text-xs text-blue-600 hover:text-blue-800 underline font-semibold cursor-pointer"
          onClick={onOpenAudit}
        >
          Ver memória de cálculo
        </button>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
          <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500 block">
            Saldo do razão
          </span>
          <b className="mt-1 block font-mono text-base text-slate-900">{fmt(c.reported)}</b>
        </div>
        <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
          <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500 block">
            Saldo composto
          </span>
          <b className="mt-1 block font-mono text-base text-slate-900">{fmt(c.total)}</b>
        </div>
        <div
          className={`rounded-xl border p-3.5 ${
            c.valid ? "border-emerald-200 bg-emerald-50/60" : "border-rose-200 bg-rose-50/60"
          }`}
        >
          <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500 block">
            Diferença
          </span>
          <b
            className={`mt-1 block font-mono text-base ${
              c.valid ? "text-emerald-800" : "text-rose-800"
            }`}
          >
            {fmt(c.difference)}
          </b>
        </div>
      </div>

      <p className={`text-xs font-bold ${c.valid ? "text-emerald-700" : "text-rose-700"}`}>
        {c.valid
          ? "Composição matematicamente exata"
          : "Composição divergente — revisar lançamentos"}
      </p>

      {/* CONCILIA_V5_UNDO_PANEL */}
      {job?.id && (
        <UndoReconciliation
          key={job.id}
          jobId={job.id}
          composition={c}
          onRefresh={onRefresh}
        />
      )}

      {/* QUICK FILTER PILLS + SEARCH */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1.5">
          {filterPills.map((pill) => {
            const active = categoryFilter === pill.id;
            return (
              <button
                key={pill.id}
                type="button"
                onClick={() => setCategoryFilter(pill.id)}
                className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-bold transition-colors cursor-pointer ${
                  active
                    ? `${pill.tone} shadow-xs`
                    : "bg-slate-100 text-slate-600 hover:bg-slate-200/80"
                }`}
              >
                <span>{pill.label}</span>
                <span
                  className={`rounded-full px-1.5 py-0.5 text-[10px] font-mono ${
                    active ? "bg-white/20 text-white" : "bg-white text-slate-700"
                  }`}
                >
                  {pill.count}
                </span>
              </button>
            );
          })}
        </div>

        <input
          className="w-full sm:w-72 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-800 focus:border-blue-500 focus:bg-white focus:outline-none"
          placeholder="Buscar NF, fornecedor ou histórico..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      {(categoryFilter !== "ALL" || search.trim() !== "") && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-slate-50 border border-slate-200 px-3 py-2 text-xs text-slate-600">
          <span>
            Exibindo <strong>{filteredRows.length}</strong> de <strong>{allRows.length}</strong>{" "}
            lançamentos
          </span>
          <span className="font-mono font-bold text-slate-800">
            Subtotal filtrado: {fmt(filteredSubtotal)}
          </span>
        </div>
      )}

      <div className="overflow-auto max-h-[68vh] rounded-xl border border-slate-200">
        <table className="w-full text-xs">
          <thead className="sticky top-0 z-10 bg-slate-50 text-slate-600 font-bold border-b border-slate-200 shadow-2xs">
            <tr>
              {[
                "Origem",
                "Data",
                "NF",
                "Fornecedor",
                "Histórico",
                "Original",
                "Total baixado",
                "Residual D+/C-",
                "Status / Baixas",
              ].map((x) => (
                <th key={x} className="p-2.5 text-left whitespace-nowrap">
                  {x}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 bg-white">
            {filteredRows.length === 0 ? (
              <tr>
                <td colSpan={9} className="p-8 text-center text-slate-400">
                  Nenhum lançamento encontrado para este filtro.
                </td>
              </tr>
            ) : (
              filteredRows.map((r: any, i: number) => {
                const entryId = compositionEntryId(r.transaction_id);
                const source = sources[entryId];
                const linkedCount = paymentsByEntry.get(entryId)?.length ?? 0;
                const openSource = () => setSelectedEntry({ id: r.transaction_id, kind: r.kind });
                return (
                  <tr key={r.transaction_id ? `${r.transaction_id}:${r.kind}` : i} className="hover:bg-slate-50/80 transition-colors">
                    <td className="p-2.5 text-slate-700 font-medium max-w-[200px]">{r.kind}</td>
                    <td className="p-2.5 whitespace-nowrap text-slate-600">
                      {formatAccountingDate(r.date)}
                    </td>
                    <td className="p-2.5 whitespace-nowrap font-bold text-slate-800">{r.nf}</td>
                    <td
                      className="p-2.5 max-w-[200px] truncate text-slate-700"
                      title={r.supplier || ""}
                    >
                      {r.supplier}
                    </td>
                    <td
                      className="p-2.5 max-w-[260px] truncate text-slate-600"
                      title={r.history || ""}
                    >
                      {r.history}
                    </td>
                    <td className="p-2.5 whitespace-nowrap font-mono text-slate-700">
                      {fmt(r.original)}
                    </td>
                    <td className="p-2.5 whitespace-nowrap font-mono text-emerald-700">
                      {fmt(r.matched_amount || 0)}
                    </td>
                    <td className="p-2.5 whitespace-nowrap font-mono font-bold text-slate-900">
                      {source ? (
                        <button type="button" onClick={openSource} aria-haspopup="dialog"
                          aria-label={`Ver origem de ${r.nf && r.nf !== "S/N" ? `NF ${r.nf}` : r.kind}, residual de ${fmt(r.value)}`}
                          className="block text-left text-blue-700 hover:text-blue-900"
                        >
                          <span className="underline underline-offset-2">{fmt(r.value)}</span>
                          <span className="block font-sans text-[10px] font-semibold">Ver origem</span>
                        </button>
                      ) : fmt(r.value)}
                    </td>
                    <td className="p-2.5 align-top min-w-[180px]">
                      <span
                        className={
                          Number(r.matched_amount || 0) > 0
                            ? "inline-block rounded-full bg-amber-100 px-2.5 py-0.5 text-[11px] font-bold text-amber-800"
                            : String(r.status || "").toLowerCase().includes("centavos")
                            ? "inline-block rounded-full bg-rose-100 px-2.5 py-0.5 text-[11px] font-bold text-rose-800"
                            : "inline-block rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-semibold text-slate-700"
                        }
                      >
                        {Number(r.matched_amount || 0) > 0 ? "Parcial" : r.status || r.kind}
                      </span>

                      {entryId && (linkedCount > 0 || Number(r.matched_amount || 0) > 0) && (
                        <button type="button" onClick={openSource} aria-haspopup="dialog"
                          className="mt-1 block text-left text-[11px] font-semibold text-blue-700 underline underline-offset-2 hover:text-blue-900"
                        >
                          Consultar baixas{linkedCount > 0 ? ` (${linkedCount})` : ""}
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
      {selectedRow && (
        <CompositionSourceDialog
          entryId={compositionEntryId(selectedRow.transaction_id)}
          linkedPayments={paymentsByEntry.get(compositionEntryId(selectedRow.transaction_id)) ?? []}
          sources={sources}
          matchedAmount={Number(selectedRow.matched_amount || 0)}
          remainingAmount={Number(selectedRow.remaining_amount ?? selectedRow.value ?? 0)}
          onClose={() => setSelectedEntry(null)}
        />
      )}
    </div>
  );
};

// CONCILIA_V5_ANALYTICAL
