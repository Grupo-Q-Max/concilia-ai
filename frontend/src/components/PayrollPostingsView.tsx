"use client";

import { useState } from "react";
import { FileSpreadsheet, Loader2 } from "lucide-react";
import { payrollRequest, type PayrollAccounts, type PayrollAssignment, type PayrollReport } from "@/lib/payroll";

const money = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const formatMoney = (value: string) => money.format(Number(value));
const inputClass = "rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-100";
const buttonClass = "inline-flex items-center justify-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-50";
const tableClass = "w-full text-left text-sm [&_th]:whitespace-nowrap [&_th]:px-3 [&_th]:py-2 [&_td]:px-3 [&_td]:py-2";
const normalize = (value: string) => value.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

export default function PayrollPostingsView() {
  const [movements, setMovements] = useState<File | null>(null);
  const [roster, setRoster] = useState<File | null>(null);
  const [report, setReport] = useState<PayrollReport | null>(null);
  const [departmentReview, setDepartmentReview] = useState<PayrollReport | null>(null);
  const [assignments, setAssignments] = useState<PayrollAssignment>({});
  const [accounts, setAccounts] = useState<PayrollAccounts>({});
  const [filter, setFilter] = useState("");
  const [batchDepartment, setBatchDepartment] = useState("");
  const [busy, setBusy] = useState<"preview" | "export" | null>(null);
  const [error, setError] = useState("");
  const pending = report?.pending ?? [];
  const remaining = pending.filter((row) => !assignments[row.id]?.trim()).length;
  const visible = pending.filter((row) => normalize(`${row.name} ${row.registration}`).includes(normalize(filter).trim()));
  const unassignedVisible = visible.filter((row) => !assignments[row.id]?.trim());

  function selectFile(setFile: (file: File | null) => void, file: File | null) {
    setFile(file);
    setReport(null);
    setDepartmentReview(null);
    setAssignments({});
    setAccounts({});
    setFilter("");
    setBatchDepartment("");
    setError("");
  }

  async function process(action: "preview" | "export") {
    if (!movements || !roster) return;
    setBusy(action);
    setError("");
    try {
      const response = await payrollRequest(action, movements, roster, assignments, action === "export" ? accounts : undefined);
      if (action === "preview") {
        const next = await response.json() as PayrollReport;
        if (!report && next.pending.length) setDepartmentReview(next);
        setReport(next);
      } else {
        const url = URL.createObjectURL(await response.blob());
        const link = document.createElement("a");
        link.href = url;
        link.download = "lancamentos_folha.xlsx";
        document.body.appendChild(link);
        link.click();
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Não foi possível processar a folha.");
    } finally {
      setBusy(null);
    }
  }

  function applyBatch() {
    const department = batchDepartment.trim();
    if (!department) return;
    setAssignments((current) => ({
      ...current,
      ...Object.fromEntries(unassignedVisible.map((row) => [row.id, department])),
    }));
    setBatchDepartment("");
  }

  return (
    <section className="mx-auto max-w-7xl space-y-5">
      <header>
        <h1 className="text-2xl font-bold text-slate-900">Lançamentos Folha</h1>
        <p className="mt-1 text-sm text-slate-600">Importe os movimentos e confira o departamento de cada funcionário para resumir os lançamentos por evento.</p>
      </header>
      <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-4 sm:p-5">
        <div className="grid gap-4 sm:grid-cols-2">
          <label className="grid gap-2 text-sm font-semibold text-slate-800">
            Movimentos da folha
            <input type="file" accept=".xls,.xlsx,.xlsm,.csv" disabled={!!busy} className={inputClass}
              onChange={(event) => selectFile(setMovements, event.target.files?.[0] ?? null)} />
          </label>
          <label className="grid gap-2 text-sm font-semibold text-slate-800">
            Relatório de departamentos
            <input type="file" accept=".xls,.xlsx,.xlsm,.csv" disabled={!!busy} className={inputClass}
              onChange={(event) => selectFile(setRoster, event.target.files?.[0] ?? null)} />
          </label>
        </div>
        <button type="button" onClick={() => void process("preview")} disabled={!movements || !roster || !!busy || !!report}
          className={`${buttonClass} bg-blue-700 text-white hover:bg-blue-800`}>
          {busy === "preview" && !report && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
          {busy === "preview" && !report ? "Conferindo…" : "Conferir departamentos"}
        </button>
      </div>
      {error && <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">{error}</p>}
      {report && (
        <>
          <p role="status" className="text-sm text-slate-600">
            {report.movement_count} movimentos de {report.employee_count} funcionários.
            {pending.length > 0 && ` ${remaining} departamentos ainda precisam ser preenchidos.`}
          </p>
          {pending.length > 0 ? (
            <div className="space-y-4 rounded-xl border border-amber-200 bg-white p-4 sm:p-5">
              <h2 className="text-lg font-bold text-slate-900">Funcionários sem departamento confirmado</h2>
              <div className="flex flex-wrap items-end gap-3">
                <label className="grid gap-1 text-sm">
                  Buscar funcionário
                  <input className={inputClass} value={filter} onChange={(event) => setFilter(event.target.value)} />
                </label>
                <label className="grid gap-1 text-sm">
                  Departamento para preenchimento em lote
                  <input className={inputClass} list="payroll-departments" maxLength={160} value={batchDepartment}
                    onChange={(event) => setBatchDepartment(event.target.value)} />
                </label>
                <button type="button" onClick={applyBatch}
                  disabled={!!busy || !batchDepartment.trim() || !unassignedVisible.length}
                  className={`${buttonClass} border border-slate-300 text-slate-700 hover:bg-slate-50`}>
                  Preencher {unassignedVisible.length} {filter.trim() ? "resultado(s) filtrado(s)" : "pendência(s)"}
                </button>
              </div>
              <datalist id="payroll-departments">
                {report.departments.map((department) => <option key={department} value={department} />)}
              </datalist>
              <div className="max-h-[50vh] overflow-auto rounded-lg border border-slate-200">
                <table className={tableClass}>
                  <thead className="sticky top-0 bg-slate-100 text-slate-700">
                    <tr><th>Funcionário</th><th>Matrícula</th><th>Motivo</th><th>Departamento</th></tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {visible.map((row) => (
                      <tr key={row.id}>
                        <td className="font-medium">{row.name}</td><td>{row.registration || "—"}</td><td>{row.reason}</td>
                        <td>
                          <input aria-label={`Departamento de ${row.name}`} className={inputClass}
                            list="payroll-departments" maxLength={160} value={assignments[row.id] ?? ""} disabled={!!busy}
                            onChange={(event) => setAssignments((current) => ({ ...current, [row.id]: event.target.value }))} />
                        </td>
                      </tr>
                    ))}
                    {visible.length === 0 && <tr><td colSpan={4}>Nenhum funcionário encontrado na busca.</td></tr>}
                  </tbody>
                </table>
              </div>
              <button type="button" onClick={() => void process("preview")} disabled={remaining > 0 || !!busy}
                className={`${buttonClass} bg-blue-700 text-white hover:bg-blue-800`}>
                {busy === "preview" ? "Gerando resumo…" : "Gerar resumo"}
              </button>
            </div>
          ) : (
            <>
              <div className="rounded-xl border border-slate-200 bg-white p-4 sm:p-5">
                <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h2 className="text-lg font-bold text-slate-900">Resumo dos lançamentos</h2>
                    <p className="text-sm text-slate-600">Preencha as contas de débito e crédito se quiser incluí-las no Excel.</p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {departmentReview && (
                      <button type="button" disabled={!!busy} className={`${buttonClass} border border-slate-300 text-slate-700`}
                        onClick={() => { setAccounts({}); setReport(departmentReview); }}>
                        Revisar departamentos
                      </button>
                    )}
                    <button type="button" onClick={() => void process("export")} disabled={!!busy}
                      className={`${buttonClass} bg-emerald-700 text-white hover:bg-emerald-800`}>
                      <FileSpreadsheet className="h-4 w-4" aria-hidden="true" />
                      {busy === "export" ? "Exportando…" : "Exportar Excel"}
                    </button>
                  </div>
                </div>
                <div className="overflow-auto rounded-lg border border-slate-200">
                  <table className={tableClass}>
                    <thead className="bg-slate-100 text-slate-700">
                      <tr><th>Provento ou desconto</th><th>Evento</th><th>Dpto</th><th className="text-right">Valor</th><th>Débito</th><th>Crédito</th></tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {report.summary.map((row) => (
                        <tr key={row.id}>
                          <td>{row.kind}</td><td>{row.event_code && `${row.event_code} - `}{row.event}</td><td>{row.department}</td>
                          <td className="whitespace-nowrap text-right font-mono">{formatMoney(row.amount)}</td>
                          {(["debit", "credit"] as const).map((field) => (
                            <td key={field}>
                              <input className={`${inputClass} w-28`} maxLength={160} disabled={!!busy}
                                aria-label={`Conta ${field === "debit" ? "débito" : "crédito"} de ${row.event}, ${row.department}`}
                                value={accounts[row.id]?.[field] ?? ""}
                                onChange={(event) => setAccounts((current) => ({
                                  ...current, [row.id]: { ...current[row.id], [field]: event.target.value },
                                }))} />
                            </td>
                          ))}
                        </tr>
                      ))}
                      {report.summary.length === 0 && <tr><td colSpan={6}>O arquivo contém apenas eventos informativos.</td></tr>}
                    </tbody>
                  </table>
                </div>
              </div>
              <div className="rounded-xl border border-slate-200 bg-white p-4 sm:p-5">
                <h2 className="mb-3 text-lg font-bold text-slate-900">Totais por departamento</h2>
                <div className="overflow-auto">
                  <table className={tableClass}>
                    <thead className="bg-slate-100 text-slate-700"><tr><th>Dpto</th><th>Proventos</th><th>Descontos</th><th>Líquido</th><th>Informativos</th></tr></thead>
                    <tbody className="divide-y divide-slate-100">
                      {report.department_totals.map((row) => (
                        <tr key={row.department}>
                          <td>{row.department}</td><td>{formatMoney(row.earnings)}</td><td>{formatMoney(row.deductions)}</td>
                          <td>{formatMoney(row.net)}</td><td>{formatMoney(row.informational)}</td>
                        </tr>
                      ))}
                    </tbody>
                    <tfoot className="bg-slate-100 font-bold">
                      <tr><td>Total</td><td>{formatMoney(report.totals.earnings)}</td><td>{formatMoney(report.totals.deductions)}</td>
                        <td>{formatMoney(report.totals.net)}</td><td>{formatMoney(report.totals.informational)}</td></tr>
                    </tfoot>
                  </table>
                </div>
                {report.informational.length > 0 && (
                  <details className="mt-4 text-sm">
                    <summary className="cursor-pointer font-semibold text-slate-700">Eventos informativos</summary>
                    <ul className="mt-2 divide-y divide-slate-100">
                      {report.informational.map((row) => (
                        <li key={row.id} className="flex flex-wrap justify-between gap-2 py-2">
                          <span>{row.event_code && `${row.event_code} - `}{row.event} · {row.department}</span>
                          <span className="font-mono">{formatMoney(row.amount)}</span>
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
              </div>
            </>
          )}
        </>
      )}
    </section>
  );
}
