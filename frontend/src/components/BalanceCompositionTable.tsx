"use client";
import { formatAccountingDate } from "@/lib/accounting-date";
import React, { useMemo, useState } from "react";
import UndoReconciliation from "@/components/UndoReconciliation";

type CompositionFilter = "ALL" | "OPENING" | "PARTIAL" | "OPEN" | "CENT";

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
  const c = summary?.composition_v3;
  const fmt = (v: any) =>
    Number(v || 0).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });

  const allRows: any[] = useMemo(() => (Array.isArray(c?.rows) ? c.rows : []), [c]);
  const paymentDetails: any[] = useMemo(
    () => (Array.isArray(c?.payment_details) ? c.payment_details : []),
    [c]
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

  const getLinkedPayments = (r: any) => {
    if (!r.transaction_id) return [];
    const baseId = String(r.transaction_id)
      .replace(/_PARTIAL_(?:PAY|INV|REC|FAT)$/, "")
      .replace(/^OPENING_MATCH:/, "OPENING:");
    return paymentDetails.filter(
      (d: any) => d.invoice_trans_id === baseId || d.payment_trans_id === baseId
    );
  };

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
                const linked = Number(r.matched_amount || 0) > 0 ? getLinkedPayments(r) : [];
                return (
                  <tr key={r.transaction_id || i} className="hover:bg-slate-50/80 transition-colors">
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
                      {fmt(r.value)}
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

                      {Number(r.matched_amount || 0) > 0 && (
                        <details className="mt-2">
                          <summary className="cursor-pointer text-[11px] font-semibold text-blue-600 hover:text-blue-800">
                            Consultar baixas{linked.length > 0 ? ` (${linked.length})` : ""}
                          </summary>

                          <div className="mt-2 min-w-[280px] space-y-2.5 rounded-xl border border-slate-200 bg-slate-50/70 p-3">
                            <div className="text-xs grid grid-cols-3 gap-2 border-b border-slate-200 pb-2">
                              <div>
                                <span className="text-[10px] text-slate-500 block">Original</span>
                                <strong className="font-mono">{fmt(r.original)}</strong>
                              </div>
                              <div>
                                <span className="text-[10px] text-slate-500 block">Baixado</span>
                                <strong className="font-mono text-emerald-700">
                                  {fmt(r.matched_amount)}
                                </strong>
                              </div>
                              <div>
                                <span className="text-[10px] text-slate-500 block">Residual</span>
                                <strong className="font-mono text-amber-800">
                                  {fmt(r.remaining_amount ?? r.value)}
                                </strong>
                              </div>
                            </div>

                            {linked.map((d: any, index: number) => (
                              <div
                                key={d.reconciliation_id || index}
                                className="rounded-lg border border-slate-200 bg-white p-2.5 text-xs space-y-1"
                              >
                                <div className="flex items-center justify-between gap-2">
                                  <p className="font-bold text-blue-700">Baixa {index + 1}</p>
                                  <span className="text-[10px] font-mono text-slate-500">
                                    {formatAccountingDate(d.payment_date)}
                                  </span>
                                </div>
                                <p>
                                  NF: <strong>{d.nf || "S/N"}</strong> · Linha {d.payment_row}
                                </p>
                                <p>
                                  Valor utilizado:{" "}
                                  <strong className="text-emerald-700 font-mono">
                                    {fmt(d.reconciled_amount)}
                                  </strong>{" "}
                                  <span className="text-slate-400">
                                    (de {fmt(d.payment_amount)})
                                  </span>
                                </p>
                                {d.match_type && (
                                  <p className="text-[10px] text-slate-500">
                                    Tipo: <strong>{d.match_type}</strong>
                                  </p>
                                )}
                                <p className="break-words text-slate-600">{d.payment_history}</p>
                              </div>
                            ))}

                            {linked.length === 0 && (
                              <p className="text-xs text-amber-700">
                                Baixa sem vínculo individual disponível.
                              </p>
                            )}
                          </div>
                        </details>
                      )}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};

// CONCILIA_V5_ANALYTICAL
