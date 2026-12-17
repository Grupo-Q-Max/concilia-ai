"use client";

import { useEffect, useId, useRef, useState } from "react";
import { formatAccountingDate } from "@/lib/accounting-date";

export type CompositionSource = {
  origin: "RAZAO" | "SALDO_ANTERIOR";
  filename?: string | null;
  sheet?: string | null;
  row_numbers: number[];
  date?: string | null;
  history?: string | null;
  nf?: string | null;
  supplier?: string | null;
  direction?: "CREDIT" | "DEBIT";
  amount: string;
  reported_balance?: string | null;
};

export type CompositionPayment = {
  reconciliation_id: string;
  invoice_trans_id: string;
  payment_trans_id: string;
  invoice_date?: string | null;
  payment_date?: string | null;
  invoice_history?: string | null;
  payment_history?: string | null;
  invoice_amount: string;
  payment_amount: string;
  reconciled_amount: string;
  match_type?: string | null;
  match_notes?: string | null;
};

type Props = {
  entryId: string;
  linkedPayments: CompositionPayment[];
  sources: Record<string, CompositionSource>;
  matchedAmount: number;
  remainingAmount: number;
  onClose: () => void;
};

const currency = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const formatMoney = (value: number | string) => currency.format(Number(value));

export default function CompositionSourceDialog({ entryId, linkedPayments, sources, matchedAmount, remainingAmount, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [viewedEntryId, setViewedEntryId] = useState(entryId);
  const source = sources[viewedEntryId];

  useEffect(() => {
    const modal = dialog.current;
    if (modal && !modal.open) modal.showModal();
  }, []);

  function showEntry(id: string) {
    setViewedEntryId(id);
    dialog.current?.scrollTo({ top: 0 });
  }

  return (
    <dialog
      ref={dialog}
      aria-labelledby={titleId}
      onClose={onClose}
      className="max-h-[85vh] w-[calc(100%-2rem)] max-w-2xl overflow-y-auto rounded-2xl border border-slate-200 bg-white p-0 text-slate-900 shadow-xl backdrop:bg-slate-950/50"
    >
      <div className="space-y-4 p-5">
        <header className="flex items-start justify-between gap-3">
          <h2 id={titleId} className="text-lg font-bold">Origem do lançamento</h2>
          <button type="button" onClick={() => dialog.current?.close()} className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold hover:bg-slate-50">
            Fechar
          </button>
        </header>

        {viewedEntryId !== entryId && (
          <button type="button" onClick={() => showEntry(entryId)} className="text-xs font-semibold text-blue-700 hover:underline">
            Voltar ao lançamento da composição
          </button>
        )}

        {source && (
          <section aria-label="Dados importados" aria-live="polite" className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm">
            <div>
              <p className="font-semibold">{source.origin === "RAZAO" ? "Razão contábil" : "Planilha de saldo anterior"}</p>
              {source.filename && <p className="break-all text-slate-700">{source.filename}</p>}
              <p className="break-words text-xs text-slate-600">
                {source.sheet && `${source.sheet} · `}
                {source.row_numbers.length === 0 ? "Número da linha indisponível nesta importação" : (
                  `${source.row_numbers.length === 1 ? "Linha importada" : "Linhas importadas"} ${source.row_numbers.join(", ")}`
                )}
              </p>
            </div>
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-3">
              <div><dt className="text-xs text-slate-600">Data</dt><dd>{formatAccountingDate(source.date)}</dd></div>
              <div><dt className="text-xs text-slate-600">NF</dt><dd className="break-words">{source.nf || "—"}</dd></div>
              <div>
                <dt className="text-xs text-slate-600">{source.direction === "DEBIT" ? "Débito" : source.direction === "CREDIT" ? "Crédito" : "Valor original"}</dt>
                <dd className="font-mono">{formatMoney(source.amount)}</dd>
              </div>
              {source.supplier && <div><dt className="text-xs text-slate-600">Fornecedor ou cliente</dt><dd className="break-words">{source.supplier}</dd></div>}
              {source.reported_balance != null && <div><dt className="text-xs text-slate-600">Saldo da linha</dt><dd className="font-mono">{formatMoney(source.reported_balance)}</dd></div>}
            </dl>
            {source.history && <p className="whitespace-pre-wrap break-words text-slate-700">{source.history}</p>}
          </section>
        )}

        {(linkedPayments.length > 0 || matchedAmount > 0) && (
          <section className="space-y-2">
            <h3 className="text-sm font-bold">Baixas vinculadas</h3>
            <p className="text-xs text-slate-600">
              Total baixado <strong>{formatMoney(matchedAmount)}</strong> · Saldo residual <strong>{formatMoney(remainingAmount)}</strong>
            </p>
            {linkedPayments.length === 0 && <p className="text-sm text-slate-600">Baixa sem vínculo individual disponível.</p>}
            {linkedPayments.map((payment) => {
              const viewingInvoice = payment.invoice_trans_id === entryId;
              const linkedId = viewingInvoice ? payment.payment_trans_id : payment.invoice_trans_id;
              const date = viewingInvoice ? payment.payment_date : payment.invoice_date;
              const amount = viewingInvoice ? payment.payment_amount : payment.invoice_amount;
              const history = viewingInvoice ? payment.payment_history : payment.invoice_history;
              return (
                <article key={payment.reconciliation_id} className="space-y-1.5 rounded-xl border border-slate-200 p-3 text-sm">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold">{viewingInvoice ? "Pagamento ou recebimento" : "Nota ou título"} · {formatAccountingDate(date)}</span>
                    {sources[linkedId] && (
                      <button
                        type="button"
                        aria-pressed={viewedEntryId === linkedId}
                        onClick={() => showEntry(linkedId)}
                        className="rounded-lg border border-blue-200 px-2.5 py-1.5 text-xs font-semibold text-blue-700 hover:bg-blue-50 aria-pressed:bg-blue-50"
                      >
                        Ver linha vinculada
                      </button>
                    )}
                  </div>
                  <p className="text-slate-600">
                    Baixado <strong className="font-mono text-emerald-700">{formatMoney(payment.reconciled_amount)}</strong>
                    {" · Valor do lançamento "}<span className="font-mono">{formatMoney(amount)}</span>
                  </p>
                  {history && <p className="break-words text-slate-600">{history}</p>}
                  {payment.match_type && <p className="text-xs text-slate-600">Tipo da baixa {payment.match_type}</p>}
                  {payment.match_notes && <p className="break-words text-xs text-slate-600">{payment.match_notes}</p>}
                </article>
              );
            })}
          </section>
        )}
      </div>
    </dialog>
  );
}
