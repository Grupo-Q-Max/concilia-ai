"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { FileSpreadsheet, Loader2 } from "lucide-react";
import {
  downloadPayrollSheet, payrollPost, payrollRequest, type PayrollAccounts, type PayrollAssignment,
  type PayrollDepartmentReport, type PayrollReport, type PayrollReportType, type PayrollScope,
} from "@/lib/payroll";

const money = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const formatMoney = (value: string) => money.format(Number(value));
const inputClass = "rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-100";
const buttonClass = "inline-flex items-center justify-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-50";
const tableClass = "w-full text-left text-sm [&_th]:whitespace-nowrap [&_th]:px-3 [&_th]:py-2 [&_td]:px-3 [&_td]:py-2";
const normalize = (value: string) => value.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

const reportSlots: { label: string; type: PayrollReportType }[] = [
  { label: "Movimentos da folha", type: "movements" },
  { label: "Provisão de férias", type: "vacation" },
  { label: "Provisão de 13º salário", type: "thirteenth" },
  { label: "Encargos da empresa", type: "employer_charges" },
];

type PendingEmployee = PayrollReport["pending"][number];
type DepartmentRow = Pick<PendingEmployee, "name" | "registration" | "reason"> & { key: string; sources: string[] };
type ReportSummary = { report: PayrollReport; assignments: PayrollAssignment };
type ReportCheck = { review?: PayrollReport; summary?: ReportSummary; error?: string };
type ReportChecks = Partial<Record<PayrollReportType, ReportCheck>>;

function employeeKey(employee: PendingEmployee) {
  const name = normalize(employee.name).replace(/[^a-z0-9]+/g, " ").trim();
  return JSON.stringify([employee.registration, name]);
}

function reportAssignments(review: PayrollReport, assignments: PayrollAssignment) {
  return Object.fromEntries(review.pending.flatMap((employee) => {
    const department = assignments[employeeKey(employee)]?.trim();
    return department ? [[employee.id, department]] : [];
  }));
}

function currentSummary(check: ReportCheck | undefined, assignments: PayrollAssignment) {
  if (!check?.review || !check.summary) return undefined;
  const { review, summary } = check;
  return review.pending.every((employee) => (
    summary.assignments[employee.id] === assignments[employeeKey(employee)]?.trim()
  )) ? summary : undefined;
}

function PayrollFileInput({ label, disabled, onSelect }: {
  label: string;
  disabled: boolean;
  onSelect: (file: File | null) => void;
}) {
  return (
    <label className="grid min-w-0 gap-2 text-sm font-semibold text-slate-800">
      {label}
      <input type="file" accept=".xls,.xlsx,.xlsm,.csv" disabled={disabled} className={`${inputClass} min-w-0 w-full`}
        onChange={(event) => onSelect(event.target.files?.[0] ?? null)} />
    </label>
  );
}

export default function PayrollPostingsView({ initialScope }: { initialScope?: PayrollScope } = {}) {
  const [roster, setRoster] = useState<File | null>(null);
  const [files, setFiles] = useState<Partial<Record<PayrollReportType, File | null>>>({});
  const [checks, setChecks] = useState<ReportChecks>({});
  const [assignments, setAssignments] = useState<PayrollAssignment>({});
  const [busy, setBusy] = useState<"check" | "summarize" | "departments" | null>(null);
  const [scope, setScope] = useState<PayrollScope>(initialScope ?? { cnpj: "", competence: "" });
  const [reuseDepartments, setReuseDepartments] = useState(true);
  const [notice, setNotice] = useState("");
  const [actionError, setActionError] = useState("");
  const activeRequest = useRef<AbortController | null>(null);
  const cnpjDigits = scope.cnpj.replace(/[.\/\s-]/g, "");
  const scopeValid = /^\d{14}$/.test(cnpjDigits) && !/^(\d)\1+$/.test(cnpjDigits)
    && /^\d{4}-(0[1-9]|1[0-2])$/.test(scope.competence);
  const scopeIncomplete = !!(scope.cnpj || scope.competence) && !scopeValid;

  const selected = reportSlots.flatMap((slot) => {
    const file = files[slot.type];
    return file ? [{ ...slot, file }] : [];
  });
  const unread = selected.filter(({ type }) => !checks[type]?.review);
  const ready = selected.filter(({ type }) => {
    const check = checks[type];
    return check?.review && !currentSummary(check, assignments)
      && check.review.pending.every((employee) => assignments[employeeKey(employee)]?.trim());
  });

  const rows = new Map<string, DepartmentRow>();
  const departments = new Set<string>();
  for (const { label, type } of selected) {
    const review = checks[type]?.review;
    if (!review) continue;
    review.departments.forEach((department) => departments.add(department));
    for (const employee of review.pending) {
      const key = employeeKey(employee);
      const row = rows.get(key);
      if (row) {
        row.sources.push(label);
        if (employee.reason === "Vínculo ambíguo") row.reason = employee.reason;
      } else {
        rows.set(key, {
          key, name: employee.name, registration: employee.registration, reason: employee.reason, sources: [label],
        });
      }
    }
  }
  const pending = Array.from(rows.values()).sort((a, b) => a.name.localeCompare(b.name, "pt-BR"));
  const filled = pending.filter((row) => row.registration && assignments[row.key]?.trim());

  useEffect(() => () => activeRequest.current?.abort(), []);

  function selectRoster(file: File | null) {
    setRoster(file);
    setChecks({});
    setAssignments({});
  }

  function changeScope(field: keyof PayrollScope, value: string) {
    setScope((current) => ({ ...current, [field]: value }));
    setChecks({});
    setAssignments({});
    setNotice("");
    setActionError("");
  }

  function selectReport(type: PayrollReportType, file: File | null) {
    setFiles((current) => ({ ...current, [type]: file }));
    setChecks((current) => ({ ...current, [type]: undefined }));
  }

  function assignDepartment(keys: string[], department: string) {
    setAssignments((current) => ({
      ...current,
      ...Object.fromEntries(keys.map((key) => [key, department])),
    }));
  }

  async function process(task: "check" | "summarize") {
    if (scopeIncomplete || activeRequest.current) return;
    const request = new AbortController();
    activeRequest.current = request;
    setBusy(task);
    const options = { scope: scopeValid ? scope : undefined, reuseDepartments, signal: request.signal };
    try {
      for (const { type, file } of task === "check" ? unread : ready) {
        let review = checks[type]?.review;
        try {
          if (!review) {
            const response = await payrollRequest(type, "preview", file, roster, {}, options);
            review = await response.json() as PayrollReport;
          }
          const byEmployee = reportAssignments(review, assignments);
          let summary: ReportSummary | undefined;
          if (!review.pending.length) {
            summary = { report: review, assignments: byEmployee };
          } else if (Object.keys(byEmployee).length === review.pending.length) {
            const response = await payrollRequest(type, "preview", file, roster, byEmployee, options);
            const report = await response.json() as PayrollReport;
            if (report.pending.length > 0) throw new Error("Confira os departamentos antes de gerar o resumo.");
            summary = { report, assignments: byEmployee };
          }
          if (request.signal.aborted) return;
          setChecks((current) => ({ ...current, [type]: { review, summary } }));
        } catch (failure) {
          if (request.signal.aborted) return;
          const error = failure instanceof Error ? failure.message : "Não foi possível processar o relatório.";
          setChecks((current) => ({ ...current, [type]: { review, error } }));
        }
      }
    } finally {
      activeRequest.current = null;
      if (!request.signal.aborted) setBusy(null);
    }
  }

  async function departmentAction(action: "download" | "upload" | "confirm", file?: File) {
    if (activeRequest.current) return;
    const request = new AbortController();
    activeRequest.current = request;
    setBusy("departments");
    setNotice("");
    setActionError("");
    try {
      if (action === "download") {
        const response = await payrollPost("departments/sheet", pending.map(({ key, name, registration }) => ({
          key, name, registration, department: assignments[key] ?? "",
        })), request.signal);
        const workbook = await response.blob();
        if (!request.signal.aborted) downloadPayrollSheet(workbook, "departamentos_pendentes.xlsx");
      } else if (action === "upload" && file) {
        const form = new FormData();
        form.append("sheet", file);
        const response = await payrollPost("departments/sheet/import", form, request.signal);
        const { assignments: imported } = await response.json() as { assignments: PayrollAssignment };
        const entries = Object.entries(imported);
        if (!entries.length) throw new Error("Preencha ao menos um departamento na planilha.");
        if (entries.some(([key]) => !rows.has(key))) throw new Error("A planilha tem vínculos de outra conferência. Baixe a planilha desta lista.");
        if (!request.signal.aborted) {
          setAssignments((current) => ({ ...current, ...imported }));
          setNotice(`${entries.length} departamento(s) preenchido(s) pela planilha.`);
        }
      } else if (action === "confirm" && scopeValid && filled.length) {
        const response = await payrollPost("departments/confirm", {
          ...scope, rows: filled.map(({ key, name, registration }) => ({ name, registration, department: assignments[key] })),
        }, request.signal);
        const { saved } = await response.json();
        if (!request.signal.aborted) setNotice(`${saved} vínculo(s) confirmado(s) para esta competência e as seguintes.`);
      }
    } catch (failure) {
      if (!request.signal.aborted) setActionError(failure instanceof Error ? failure.message : "Não foi possível atualizar os departamentos.");
    } finally {
      activeRequest.current = null;
      if (!request.signal.aborted) setBusy(null);
    }
  }

  return (
    <section className="mx-auto max-w-7xl space-y-5">
      <header>
        <h1 className="text-2xl font-bold text-slate-900">Lançamentos Folha</h1>
        <p className="mt-1 text-sm text-slate-600">Preencha o CNPJ e a competência para usar vínculos confirmados e registrar a conferência no fechamento.</p>
      </header>
      <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-4 sm:p-5">
        <div className="grid max-w-2xl gap-4 sm:grid-cols-2">
          <label className="grid gap-1 text-sm font-semibold text-slate-800">
            CNPJ da folha
            <input className={inputClass} inputMode="numeric" maxLength={18} value={scope.cnpj} disabled={!!busy}
              onChange={(event) => changeScope("cnpj", event.target.value)} />
          </label>
          <label className="grid gap-1 text-sm font-semibold text-slate-800">
            Competência da folha
            <input type="month" className={inputClass} value={scope.competence} disabled={!!busy}
              onChange={(event) => changeScope("competence", event.target.value)} />
          </label>
        </div>
        {scopeIncomplete && <p className="text-sm text-amber-800">Informe os 14 dígitos do CNPJ e a competência.</p>}
        {scopeValid && <label className="flex items-center gap-2 text-sm text-slate-800">
          <input type="checkbox" checked={reuseDepartments} disabled={!!busy} onChange={(event) => {
            setReuseDepartments(event.target.checked);
            setChecks({});
            setAssignments({});
            setNotice("");
            setActionError("");
          }} />
          Usar os departamentos já confirmados para este CNPJ
        </label>}
        <div className="grid gap-4 sm:grid-cols-2">
          {reportSlots.map(({ label, type }) => (
            <div key={type} className={type !== "movements" ? "sm:col-start-1" : undefined}>
              <PayrollFileInput label={label} disabled={!!busy} onSelect={(file) => selectReport(type, file)} />
              {checks[type]?.error && <p role="alert" className="mt-2 text-sm text-rose-800">{checks[type]?.error}</p>}
            </div>
          ))}
          <div className="sm:col-start-2 sm:row-start-1">
            <PayrollFileInput label="Relatório de departamentos (opcional)" disabled={!!busy} onSelect={selectRoster} />
          </div>
        </div>
        <button type="button" onClick={() => void process("check")} disabled={scopeIncomplete || !unread.length || !!busy}
          className={`${buttonClass} bg-blue-700 text-white hover:bg-blue-800`}>
          {busy === "check" && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
          {busy === "check" ? "Conferindo…" : "Conferir departamentos"}
        </button>
      </div>
      {pending.length > 0 && (
        <PayrollDepartmentEditor rows={pending} departments={Array.from(departments)} assignments={assignments}
          busy={!!busy} onAssign={assignDepartment}>
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={() => void departmentAction("download")} disabled={!!busy} className={`${buttonClass} border border-slate-300`}>
              Baixar planilha de revisão
            </button>
            <label className={`${buttonClass} cursor-pointer border border-slate-300 focus-within:ring-2 focus-within:ring-blue-600`}>
              Importar planilha preenchida
              <input type="file" className="sr-only" accept=".xlsx" disabled={!!busy} onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) void departmentAction("upload", file);
                event.target.value = "";
              }} />
            </label>
            {scopeValid && <button type="button" onClick={() => void departmentAction("confirm")} disabled={!filled.length || !!busy}
              className={`${buttonClass} border border-slate-300`}>Confirmar {filled.length} vínculo(s) para reutilizar</button>}
            <button type="button" onClick={() => void process("summarize")} disabled={!ready.length || !!busy}
              className={`${buttonClass} bg-blue-700 text-white hover:bg-blue-800`}>
              {busy === "summarize" ? "Gerando resumos…" : "Gerar resumos"}
            </button>
          </div>
          {scopeValid && pending.some((row) => !row.registration) && <p className="text-sm text-slate-600">Os vínculos reutilizáveis precisam de matrícula.</p>}
          {notice && <p role="status" className="text-sm text-emerald-800">{notice}</p>}
          {actionError && <p role="alert" className="text-sm text-rose-800">{actionError}</p>}
        </PayrollDepartmentEditor>
      )}
      {selected.map(({ type, label, file }) => {
        const summary = currentSummary(checks[type], assignments);
        return summary && <PayrollReportOutput key={type} label={label} file={file} roster={roster}
          reportType={type} summary={summary} scope={scopeValid ? scope : undefined} reuseDepartments={reuseDepartments} />;
      })}
    </section>
  );
}

function PayrollDepartmentEditor({ rows, departments, assignments, busy, onAssign, children }: {
  rows: DepartmentRow[];
  departments: string[];
  assignments: PayrollAssignment;
  busy: boolean;
  onAssign: (keys: string[], department: string) => void;
  children: ReactNode;
}) {
  const departmentsId = useId();
  const [filter, setFilter] = useState("");
  const [batchDepartment, setBatchDepartment] = useState("");
  const remaining = rows.filter((row) => !assignments[row.key]?.trim()).length;
  const visible = rows.filter((row) => normalize(row.name + " " + row.registration).includes(normalize(filter).trim()));
  const unassignedVisible = visible.filter((row) => !assignments[row.key]?.trim());

  return (
    <section aria-labelledby="payroll-department-review" className="space-y-4 rounded-xl border border-amber-200 bg-white p-4 sm:p-5">
      <div>
        <h2 id="payroll-department-review" className="text-lg font-bold text-slate-900">Departamentos dos funcionários</h2>
        <p role="status" className="text-sm text-slate-600">
          {remaining ? remaining + " funcionário(s) sem departamento nesta conferência." : "Todos os departamentos foram preenchidos."}
        </p>
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <label className="grid gap-1 text-sm">
          Buscar funcionário
          <input className={inputClass} value={filter} onChange={(event) => setFilter(event.target.value)} />
        </label>
        <label className="grid gap-1 text-sm">
          Departamento para preenchimento em lote
          <input className={inputClass} list={departmentsId} maxLength={160} value={batchDepartment} disabled={busy}
            onChange={(event) => setBatchDepartment(event.target.value)} />
        </label>
        <button type="button" onClick={() => {
          onAssign(unassignedVisible.map((row) => row.key), batchDepartment.trim());
          setBatchDepartment("");
        }} disabled={busy || !batchDepartment.trim() || !unassignedVisible.length}
          className={`${buttonClass} border border-slate-300 text-slate-700 hover:bg-slate-50`}>
          Preencher {unassignedVisible.length} {filter.trim() ? "resultado(s) filtrado(s)" : "pendência(s)"}
        </button>
      </div>
      <datalist id={departmentsId}>
        {departments.map((department) => <option key={department} value={department} />)}
      </datalist>
      <div className="max-h-[50vh] overflow-auto rounded-lg border border-slate-200">
        <table className={tableClass}>
          <thead className="sticky top-0 bg-slate-100 text-slate-700">
            <tr><th>Funcionário</th><th>Matrícula</th><th>Relatórios</th><th>Departamento</th></tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {visible.map((row) => (
              <tr key={row.key}>
                <td>
                  <span className="font-medium">{row.name}</span>
                  {row.reason === "Vínculo ambíguo" && <p className="text-xs text-amber-800">{row.reason}</p>}
                </td>
                <td>{row.registration || "—"}</td>
                <td>{row.sources.join(", ")}</td>
                <td>
                  <input aria-label={"Departamento de " + row.name} className={inputClass}
                    list={departmentsId} maxLength={160} value={assignments[row.key] ?? ""} disabled={busy}
                    onChange={(event) => onAssign([row.key], event.target.value)} />
                </td>
              </tr>
            ))}
            {visible.length === 0 && <tr><td colSpan={4}>Nenhum funcionário encontrado na busca.</td></tr>}
          </tbody>
        </table>
      </div>
      {children}
    </section>
  );
}

function PayrollReportOutput({ label, file, roster, reportType, summary, scope, reuseDepartments }: {
  label: string;
  file: File;
  roster: File | null;
  reportType: PayrollReportType;
  summary: ReportSummary;
  scope?: PayrollScope;
  reuseDepartments: boolean;
}) {
  const { report, assignments } = summary;
  const [accounts, setAccounts] = useState<PayrollAccounts>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const activeRequest = useRef<AbortController | null>(null);

  useEffect(() => () => activeRequest.current?.abort(), []);

  async function download() {
    if (activeRequest.current) return;
    const request = new AbortController();
    activeRequest.current = request;
    setBusy(true);
    setError("");
    try {
      const response = await payrollRequest(reportType, "export", file, roster, assignments, {
        accounts: reportType === "movements" ? accounts : undefined,
        scope,
        reuseDepartments,
        signal: request.signal,
      });
      const workbook = await response.blob();
      if (request.signal.aborted) return;
      const filename = response.headers.get("Content-Disposition")?.match(/filename="([^"]+)"/)?.[1] ?? "lancamentos_folha.xlsx";
      downloadPayrollSheet(workbook, filename);
    } catch (failure) {
      if (!request.signal.aborted) {
        setError(failure instanceof Error ? failure.message : "Não foi possível exportar o relatório.");
      }
    } finally {
      activeRequest.current = null;
      if (!request.signal.aborted) setBusy(false);
    }
  }

  const exportAction = (
    <button type="button" onClick={() => void download()} disabled={busy} className={`${buttonClass} bg-emerald-700 text-white hover:bg-emerald-800`}>
      <FileSpreadsheet className="h-4 w-4" aria-hidden="true" />
      {busy ? "Exportando…" : "Exportar Excel"}
    </button>
  );

  return (
    <section aria-label={label} className="space-y-4 rounded-xl border border-slate-200 bg-white p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-slate-900">{label}</h2>
          <p className="text-sm text-slate-600">
            {"movement_count" in report ? report.movement_count + " movimentos de " : ""}
            {report.employee_count} funcionários no relatório.
          </p>
        </div>
        {exportAction}
      </div>
      {error && <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-800">{error}</p>}
      {"columns" in report ? (
        <DepartmentReportTable report={report} />
      ) : (
        <>
          <p className="text-sm text-slate-600">Preencha as contas de débito e crédito se quiser incluí-las no Excel.</p>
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
                        <input className={`${inputClass} w-28`} maxLength={160} disabled={busy}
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
    </section>
  );
}

function DepartmentReportTable({ report }: { report: PayrollDepartmentReport }) {
  const renderRows = (department: string, rows: PayrollDepartmentReport["total_rows"]) => rows.map((row, index) => (
    <tr key={row.item}>
      {index === 0 && <th scope="rowgroup" rowSpan={rows.length} className="align-top">{department}</th>}
      {report.has_items && <th scope="row" className="font-medium">{row.item}</th>}
      {row.amounts.map((amount, column) => (
        <td key={report.columns[column]} className="whitespace-nowrap text-right font-mono">{formatMoney(amount)}</td>
      ))}
    </tr>
  ));

  return (
    <div className="overflow-auto rounded-lg border border-slate-200">
      <table className={tableClass}>
        <thead className="bg-slate-100 text-slate-700">
          <tr>
            <th scope="col">Dpto</th>
            {report.has_items && <th scope="col">Linha da provisão</th>}
            {report.columns.map((column) => <th scope="col" key={column} className="text-right">{column}</th>)}
          </tr>
        </thead>
        {report.department_rows.map(({ department, rows }) => (
          <tbody key={department} className="divide-y divide-slate-100 border-t border-slate-200">
            {renderRows(department, rows)}
          </tbody>
        ))}
        <tfoot className="divide-y divide-slate-200 bg-slate-100 font-bold text-slate-800">
          {renderRows("Total geral", report.total_rows)}
        </tfoot>
      </table>
    </div>
  );
}
