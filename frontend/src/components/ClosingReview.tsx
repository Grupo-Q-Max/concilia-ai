"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { PayrollScope } from "@/lib/payroll";

type Ledger = {
  job_id: string; account_code: string | null; opening_pending: boolean; opening_difference: string;
  balance_valid: boolean; difference: string; cent_differences: string; cent_count: number; open_count: number;
};
type Bank = { id: string; job_id: string; bank_name: string; status: string; pending_count?: number };
type Payroll = { report_type: string; employee_count: number; pending_count: number };
type Entry = { date: string; history: string; value: string; transaction_id: string };
type Payment = { payment_date: string; payment_history: string; reconciled_amount: string; payment_row: number };
type ComparisonItem = {
  nf: string; supplier: string; previous_balance: string | null; current_balance: string | null;
  previous_rows: Entry[]; current_rows: Entry[]; payments: Payment[];
};
type ComparisonGroup = "new" | "persistent" | "settled" | "unconfirmed";
type Comparison = {
  previous_job_id: string; competence: string; complete: boolean;
  unidentified_previous: number; unidentified_current: number;
  groups: Record<ComparisonGroup, ComparisonItem[]>;
};
type Review = { available: false; reason: string } | {
  available: true; cnpj: string; competence: string; previous_competence: string | null;
  accounts: Ledger[]; bank: Bank[]; payroll: Payroll[]; comparison: Comparison | null;
};

const currency = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const balance = (value: string | null) => value === null ? "—" : currency.format(Number(value));
const month = (value: string) => value.slice(5, 7) + "/" + value.slice(0, 4);
const link = "rounded text-left font-semibold text-blue-800 underline-offset-2 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-blue-600";
const reportLabels = {
  movements: "Movimentos da folha", vacation: "Provisão de férias", thirteenth: "Provisão de 13º salário",
  employer_charges: "Encargos da empresa",
};
const bankLabels: Record<string, string> = {
  CONCILIADO: "Conciliado", CONCILIADO_COM_RESSALVAS: "Com ressalvas", DIVERGENTE: "Divergente", PENDENTE: "Pendente",
};

export default function ClosingReview({ jobId, revision, onLedger, onBank, onPayroll }: {
  jobId: string;
  revision: number;
  onLedger: (id: string, view: "composition" | "opening") => void;
  onBank: (id: string, ledgerId: string) => void;
  onPayroll: (scope: PayrollScope) => void;
}) {
  const [review, setReview] = useState<Review | null>(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const request = new AbortController();
    setError("");
    api.getClosingReview(jobId, request.signal).then((data) => {
      if (!request.signal.aborted) setReview(data);
    }).catch((failure) => {
      if (!request.signal.aborted) setError(failure instanceof Error ? failure.message : "Falha ao buscar o fechamento.");
    });
    return () => request.abort();
  }, [jobId, revision, retry]);

  const ledgerPending = review?.available && review.accounts.filter((row) => row.opening_pending || !row.balance_valid || row.cent_count);
  const bankPending = review?.available && review.bank.filter((row) => row.status !== "CONCILIADO");
  const payrollPending = review?.available && review.payroll.reduce((total, row) => total + Number(row.pending_count > 0), 0);

  return (
    <section aria-label="Fechamento da competência" className="mb-5 space-y-4 rounded-2xl border border-slate-200 bg-white p-4 sm:p-5">
      <h2 className="text-lg font-bold text-slate-900">
        Fechamento da competência{review?.available && <span className="ml-2 text-sm font-semibold text-slate-600">{month(review.competence)}</span>}
      </h2>
      {error ? <p className="text-sm text-rose-800" role="alert">{error} <button className={link} onClick={() => setRetry((value) => value + 1)}>Recarregar fechamento</button></p>
        : !review ? <p role="status" className="text-sm text-slate-600">Buscando evidências do fechamento…</p>
          : "reason" in review ? <p className="text-sm text-slate-600">{review.reason}</p>
            : <>
              <div className="grid gap-3 lg:grid-cols-3">
                <section aria-label="Contabilidade" className="space-y-2 rounded-xl border border-slate-200 p-3 text-sm">
                  <h3 className="font-bold text-slate-900">Contabilidade</h3>
                  <p className="text-slate-700">{ledgerPending ? ledgerPending.length : 0} de {review.accounts.length} conta(s) para revisar</p>
                  <details>
                    <summary className={link}>Conferir contas do Razão</summary>
                    <ul className="mt-2 max-h-56 divide-y divide-slate-100 overflow-auto">
                      {review.accounts.map((account) => <li className="space-y-1 py-2" key={account.job_id}>
                        <button className={link} onClick={() => onLedger(account.job_id, "composition")}>{account.account_code || "Conta sem código"}</button>
                        {account.opening_pending && <p className="text-amber-900"><button className={link} onClick={() => onLedger(account.job_id, "opening")}>Conferir abertura</button> · {balance(account.opening_difference)}</p>}
                        {!account.balance_valid && <p className="text-rose-800">Composição a conferir{Number(account.difference) !== 0 && ` · ${balance(account.difference)}`}</p>}
                        {account.cent_count > 0 && <p className="text-amber-900">{account.cent_count} diferença(s) de centavos · {balance(account.cent_differences)}</p>}
                        <p className="text-xs text-slate-600">{account.open_count} lançamento(s) em aberto</p>
                      </li>)}
                    </ul>
                  </details>
                </section>
                <section aria-label="Bancos" className="space-y-2 rounded-xl border border-slate-200 p-3 text-sm">
                  <h3 className="font-bold text-slate-900">Bancos</h3>
                  {review.bank.length ? <>
                    <p className="text-slate-700">{bankPending ? bankPending.length : 0} de {review.bank.length} conciliação(ões) para revisar</p>
                    <ul className="max-h-56 divide-y divide-slate-100 overflow-auto">
                      {review.bank.map((item) => <li className="py-1.5" key={item.id}>
                        <button className={link} onClick={() => onBank(item.id, item.job_id)}>{item.bank_name || "Ver conciliação"}</button>
                        <p className="text-xs text-slate-600">{bankLabels[item.status] ?? item.status}{item.pending_count != null && ` · ${item.pending_count} lançamento(s) pendente(s)`}</p>
                      </li>)}
                    </ul>
                  </> : <p className="text-slate-600">Nenhuma conciliação bancária vinculada aos Razões desta competência.</p>}
                </section>
                <section aria-label="Folha de pagamento" className="space-y-2 rounded-xl border border-slate-200 p-3 text-sm">
                  <h3 className="font-bold text-slate-900">Folha de pagamento</h3>
                  {review.payroll.length ? <>
                    <p className="text-slate-700">{payrollPending || 0} relatório(s) com departamentos pendentes</p>
                    <ul className="space-y-1 text-xs text-slate-700">
                      {Object.entries(reportLabels).map(([code, label]) => {
                        const item = review.payroll.find((row) => row.report_type === code);
                        return <li key={code}>{label} · {item ? `${item.pending_count} de ${item.employee_count} pendente(s)` : "Sem conferência"}</li>;
                      })}
                    </ul>
                  </> : <p className="text-slate-600">Sem conferência de folha registrada nesta competência.</p>}
                  <button className={link} onClick={() => onPayroll({ cnpj: review.cnpj, competence: review.competence })}>Abrir folha da competência</button>
                </section>
              </div>
              {review.comparison ? <MonthComparison comparison={review.comparison} onOpen={() => onLedger(review.comparison!.previous_job_id, "composition")} />
                : <p className="text-sm text-slate-600">{review.previous_competence ? `Importe o Razão desta conta de ${month(review.previous_competence)} para comparar os saldos em aberto.` : "Competência anterior indisponível."}</p>}
            </>}
    </section>
  );
}

const groups: { id: ComparisonGroup; label: string }[] = [
  { id: "new", label: "Novas no saldo" }, { id: "persistent", label: "Permanecem no saldo" },
  { id: "settled", label: "Baixas confirmadas" }, { id: "unconfirmed", label: "Saíram do saldo sem baixa confirmada" },
];

function MonthComparison({ comparison, onOpen }: { comparison: Comparison; onOpen: () => void }) {
  const [group, setGroup] = useState<ComparisonGroup>("new");
  const [visible, setVisible] = useState(25);
  const items = comparison.groups[group];
  return (
    <section aria-label="Comparação entre competências" className="space-y-3 border-t border-slate-200 pt-4 text-sm">
      <div className="flex flex-wrap justify-between gap-2">
        <h3 className="font-bold text-slate-900">Comparação desta conta com {month(comparison.competence)}</h3>
        <button className={link} onClick={onOpen}>Abrir composição anterior</button>
      </div>
      {!comparison.complete && <p className="rounded-lg bg-amber-50 p-2 text-amber-950">Comparação parcial. Confira a composição dos saldos e a transferência da abertura entre os períodos antes de validar as baixas.</p>}
      {(comparison.unidentified_previous > 0 || comparison.unidentified_current > 0) && <p className="text-slate-600">
        Fora da comparação por documento · {comparison.unidentified_previous} linha(s) do saldo anterior e {comparison.unidentified_current} do atual.
      </p>}
      <div className="flex flex-wrap gap-2" role="group" aria-label="Situação dos documentos">
        {groups.map(({ id, label }) => <button type="button" key={id} aria-pressed={group === id}
          onClick={() => { setGroup(id); setVisible(25); }}
          className={`rounded-lg border px-3 py-2 text-xs font-semibold ${group === id ? "border-blue-700 bg-blue-50 text-blue-900" : "border-slate-200 text-slate-700"}`}>
          {label} · {comparison.groups[id].length}
        </button>)}
      </div>
      {items.length === 0 && <p className="text-slate-600">Nenhum documento nesta situação.</p>}
      {items.slice(0, visible).map((item, index) => (
        <details key={`${group}-${index}`} className="rounded-lg border border-slate-200 p-2">
          <summary className="cursor-pointer text-slate-800">
            <span className="font-semibold">NF {item.nf} · {item.supplier}</span>
            <span className="block pl-4 text-xs text-slate-600">Saldo anterior {balance(item.previous_balance)} · Saldo atual {balance(item.current_balance)}</span>
          </summary>
          <div className="space-y-2 py-2 pl-4 text-xs text-slate-700">
            <Entries label="Lançamentos do saldo anterior" entries={item.previous_rows} />
            <Entries label="Lançamentos do saldo atual" entries={item.current_rows} />
            {item.payments.length > 0 && <div><p className="font-semibold">Baixas vinculadas na abertura</p>
              <ul className="space-y-1">{item.payments.map((payment, index) => <li key={index}>
                {payment.payment_date} · {payment.payment_history} · {balance(payment.reconciled_amount)}
              </li>)}</ul></div>}
          </div>
        </details>
      ))}
      {visible < items.length && <button className={link} onClick={() => setVisible((count) => count + 25)}>Mostrar mais documentos</button>}
    </section>
  );
}

function Entries({ label, entries }: { label: string; entries: Entry[] }) {
  if (!entries.length) return null;
  return <div><p className="font-semibold">{label}</p>
    <ul className="space-y-1">{entries.map((item) => <li key={item.transaction_id}>{item.date} · {item.history} · {balance(item.value)}</li>)}</ul>
  </div>;
}
