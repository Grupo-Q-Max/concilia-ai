"use client";
import { formatAccountingDate } from "@/lib/accounting-date";
import React, {useState} from "react";
import UndoReconciliation from "@/components/UndoReconciliation";
export const BalanceCompositionTable: React.FC<{job:any;summary:any;openItems:any[];divergentItems:any[];onOpenAudit:()=>void;onRefresh:()=>Promise<void>;revision:number}> = ({job,summary,onOpenAudit,onRefresh}) => {
 const [search,setSearch]=useState("");
 const c=summary?.composition_v3;
 const fmt=(v:any)=>Number(v||0).toLocaleString("pt-BR",{style:"currency",currency:"BRL"});
 if(!c)return <div>Composição indisponível.</div>;
 return (
  <div className="space-y-4 bg-white p-5 rounded-2xl border border-slate-200 shadow-sm">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h2 className="text-lg font-extrabold text-slate-900 tracking-tight">Composição analítica do saldo final</h2>
        <p className="text-xs text-slate-500">Débito positivo; crédito negativo.</p>
      </div>
      <button className="text-xs text-blue-600 hover:text-blue-800 underline font-semibold" onClick={onOpenAudit}>Ver memória de cálculo</button>
    </div>
    <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
      <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5"><span className="text-[11px] font-bold uppercase tracking-wider text-slate-500 block">Saldo do razão</span><b className="mt-1 block font-mono text-base text-slate-900">{fmt(c.reported)}</b></div>
      <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5"><span className="text-[11px] font-bold uppercase tracking-wider text-slate-500 block">Saldo composto</span><b className="mt-1 block font-mono text-base text-slate-900">{fmt(c.total)}</b></div>
      <div className={`rounded-xl border p-3.5 ${c.valid ? "border-emerald-200 bg-emerald-50/60" : "border-rose-200 bg-rose-50/60"}`}><span className="text-[11px] font-bold uppercase tracking-wider text-slate-500 block">Diferença</span><b className={`mt-1 block font-mono text-base ${c.valid ? "text-emerald-800" : "text-rose-800"}`}>{fmt(c.difference)}</b></div>
    </div>
    <p className={`text-xs font-bold ${c.valid ? "text-emerald-700" : "text-rose-700"}`}>{c.valid ? "Composição matematicamente exata" : "Composição divergente — revisar lançamentos"}</p>

    {/* CONCILIA_V5_UNDO_PANEL */}
    {job?.id && (
      <UndoReconciliation
        key={job.id}
        jobId={job.id}
        composition={c}
        onRefresh={onRefresh}
      />
    )}
<input className="w-full sm:w-80 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-800 focus:border-blue-500 focus:bg-white focus:outline-none" placeholder="Buscar NF, fornecedor ou histórico..." value={search} onChange={e=>setSearch(e.target.value)}/><div className="overflow-auto max-h-[68vh] rounded-xl border border-slate-200"><table className="w-full text-xs"><thead className="sticky top-0 z-10 bg-slate-50 text-slate-600 font-bold border-b border-slate-200 shadow-2xs"><tr>{["Origem","Data","NF","Fornecedor","Histórico","Original","Total baixado","Residual D+/C-","Status / Baixas"].map(x=><th key={x} className="p-2.5 text-left whitespace-nowrap">{x}</th>)}</tr></thead><tbody className="divide-y divide-slate-100 bg-white">{c.rows.filter((r:any)=>JSON.stringify(r).toLowerCase().includes(search.toLowerCase())).map((r:any,i:number)=><tr key={i} className="hover:bg-slate-50/80 transition-colors">{[r.kind,formatAccountingDate(r.date),r.nf,r.supplier,r.history,fmt(r.original),fmt(r.matched_amount || 0),fmt(r.value)].map((x:any,j:number)=><td key={j} className="p-2.5">{x}</td>)}
    <td className="p-3 align-top min-w-[180px]">
        <span className={
            Number(r.matched_amount || 0) > 0
            ? "inline-block rounded-full bg-amber-100 px-3 py-1 text-xs font-bold text-amber-800"
            : "inline-block rounded-full bg-slate-100 px-3 py-1 text-xs text-slate-700"
        }>
            {Number(r.matched_amount || 0) > 0
                ? "Parcial"
                : r.status || r.kind}
        </span>

        {Number(r.matched_amount || 0) > 0 && (
            <details className="mt-3">
                <summary className="cursor-pointer font-semibold text-blue-600">
                    Consultar baixas
                </summary>

                <div className="mt-3 min-w-[280px] space-y-3 rounded-xl border p-3">
                    <div className="text-xs">
                        <p>Original: <strong>{fmt(r.original)}</strong></p>
                        <p>Baixado: <strong>{fmt(r.matched_amount)}</strong></p>
                        <p>Residual: <strong>{fmt(r.remaining_amount ?? r.value)}</strong></p>
                    </div>

                    {(c.payment_details || []).filter(
                        (d:any) => {
                            if (!r.transaction_id) return false;
                            const baseId = String(r.transaction_id)
                                .replace(/_PARTIAL_(?:PAY|INV)$/, "")
                                .replace(/^OPENING_MATCH:/, "OPENING:");
                            return (
                                d.invoice_trans_id === baseId ||
                                d.payment_trans_id === baseId
                            );
                        }
                    ).map((d:any, index:number) => (
                        <div key={d.reconciliation_id || index}
                            className="rounded-lg border p-3 text-xs space-y-1">
                            <p className="font-bold text-blue-600">
                                Baixa {index + 1}
                            </p>
                            <p>NF: {d.nf || "S/N"}</p>
                            <p>Data: {formatAccountingDate(d.payment_date)}</p>
                            <p>Linha do razao: {d.payment_row}</p>
                            <p>Pagamento: {fmt(d.payment_amount)}</p>
                            <p className="font-bold text-emerald-600">
                                Valor utilizado: {fmt(d.reconciled_amount)}
                            </p>
                            <p className="break-words">
                                {d.payment_history}
                            </p>
                        </div>
                    ))}

                    {!(c.payment_details || []).some(
                        (d:any) => {
                            if (!r.transaction_id) return false;
                            const baseId = String(r.transaction_id)
                                .replace(/_PARTIAL_(?:PAY|INV)$/, "")
                                .replace(/^OPENING_MATCH:/, "OPENING:");
                            return (
                                d.invoice_trans_id === baseId ||
                                d.payment_trans_id === baseId
                            );
                        }
                    ) && (
                        <p className="text-xs text-amber-700">
                            Baixa sem vinculo individual disponivel.
                        </p>
                    )}
                </div>
            </details>
        )}
    </td>
    </tr>)}</tbody></table></div></div>
  );
};

// CONCILIA_V5_ANALYTICAL
