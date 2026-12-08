"use client";

import { useRef, useState } from "react";
import { AuditBalanceLine, AccountingAuditReport, AuditSeverity, AuditTotal, AuditValidation, type AuditHistoryEntry, type SavedAudit, downloadAuditPdf, uploadAuditDocument, ScanReviewRequired, type ReviewedDocument } from "@/lib/api";
import { ClipboardCheck, Download, FileText, Loader2, UploadCloud, X } from "lucide-react";
import DocumentScanReview from "./DocumentScanReview";
import AuditHistoryPanel from "./AuditHistoryPanel";

type Attachment = {
  id: number;
  file: File;
  reports?: AccountingAuditReport[];
  error?: string;
  scanReview?: ReviewedDocument;
  saved?: AuditHistoryEntry;
  history_error?: string;
};

const reportTitle = { balancete: "Balancete", balanco: "Balanço patrimonial", dre: "DRE", razao: "Livro Razão" };
const ledgerOrigin = { manual: "Manual", sistema: "Sistema", indefinida: "Indefinida" };
const statusLabel = {
  regular: "Conforme",
  divergente: "Natureza divergente",
  zerado: "Saldo zerado",
  indefinido: "Conferência manual",
  sintetica: "Conta sintética",
};
const natureLabel = { D: "Devedor", C: "Credor" };
const severityStyles = {
  critico: { label: "Erro crítico", badge: "bg-rose-50 text-rose-800", dot: "bg-rose-600" },
  atencao: { label: "Atenção", badge: "bg-amber-50 text-amber-900", dot: "bg-amber-500" },
  ok: { label: "OK", badge: "bg-emerald-50 text-emerald-800", dot: "bg-emerald-600" },
};
const currency = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const headingCell = "px-4 py-3 text-left text-xs font-semibold text-slate-600";
const amountCell = "whitespace-nowrap px-4 py-3 text-right tabular-nums";

function formatAmount(amount: number | null, absolute = false) {
  return amount === null ? "—" : currency.format(absolute ? Math.abs(amount) : amount);
}

function AuditTotals({ totals, title }: { totals?: AuditTotal[]; title: string }) {
  if (!totals?.length) return null;
  return (
    <section className="rounded-xl border border-slate-200 p-4">
      <h3 className="text-sm font-semibold text-slate-900">{title}</h3>
      <dl className="mt-3 grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-6">
        {totals.map(({ label, value }) => (
          <div key={label} className="rounded-lg bg-slate-50 px-3 py-2.5">
            <dt className="text-xs text-slate-600">{label}</dt>
            <dd className="mt-1 text-sm font-semibold tabular-nums text-slate-900">{formatAmount(value)}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function SeverityBadge({ severity }: { severity: AuditSeverity }) {
  const { label, badge, dot } = severityStyles[severity];
  return (
    <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold ${badge}`}>
      <span aria-hidden className={`h-2 w-2 rounded-full ${dot}`} />
      {label}
    </span>
  );
}

function ValidationReport({ filename, title, audit }: { filename: string; title: string; audit: AuditValidation }) {
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState("");
  const criticalCount = audit.findings.filter(({ severity }) => severity === "critico").length;

  const download = async () => {
    setExporting(true);
    setError("");
    try {
      const blob = await downloadAuditPdf(filename, title, audit);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `Auditoria_${filename.replace(/\.[^.]+$/, "")}.pdf`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Não foi possível gerar o PDF.");
    } finally {
      setExporting(false);
    }
  };

  return (
    <section className="space-y-4 rounded-xl border border-slate-200 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-base font-semibold text-slate-900">Relatório de auditoria</h3>
            <SeverityBadge severity={audit.severity} />
          </div>
          <p className="mt-1 text-xs text-slate-600">{criticalCount} críticos · {audit.findings.length - criticalCount} pontos de atenção</p>
        </div>
        <button
          type="button"
          disabled={exporting}
          onClick={() => void download()}
          className="inline-flex items-center gap-2 rounded-lg border border-slate-200 px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-60"
        >
          {exporting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />} Baixar relatório PDF
        </button>
      </div>
      {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
      <ul className="grid gap-2 sm:grid-cols-2">
        {audit.checks.map((check) => (
          <li key={check.id} className="rounded-lg bg-slate-50 px-3 py-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-sm font-medium text-slate-900">{check.rule}</span>
              <SeverityBadge severity={check.severity} />
            </div>
            {check.detail && <p className="mt-1 text-xs leading-relaxed text-slate-600">{check.detail}</p>}
          </li>
        ))}
      </ul>
      {audit.findings.length ? (
        <div className="overflow-x-auto rounded-lg border border-slate-200">
          <table className="w-full text-sm" aria-label="Achados de auditoria">
            <thead className="bg-slate-50">
              <tr>
                <th scope="col" className={headingCell}>Nível</th>
                <th scope="col" className={headingCell}>Conta e origem</th>
                <th scope="col" className={headingCell}>Valor ou diferença</th>
                <th scope="col" className={headingCell}>Regra e achado</th>
                <th scope="col" className={headingCell}>Sugestão de correção</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-xs leading-relaxed text-slate-700">
              {audit.findings.map((finding, index) => (
                <tr key={index}>
                  <td className="px-4 py-3 align-top"><SeverityBadge severity={finding.severity} /></td>
                  <td className="min-w-40 px-4 py-3 align-top">
                    <p className="font-medium text-slate-900">{finding.account}</p>
                    {finding.source && <p className="mt-0.5 text-slate-500">{finding.source}</p>}
                  </td>
                  <td className={`${amountCell} align-top`}>{formatAmount(finding.amount)}</td>
                  <td className="min-w-48 px-4 py-3 align-top">
                    <p className="font-semibold text-slate-900">{finding.rule}</p>
                    <p>{finding.detail}</p>
                  </td>
                  <td className="min-w-48 px-4 py-3 align-top">{finding.suggestion}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <p className="text-sm text-slate-600">Nenhum achado nas regras avaliadas.</p>}
    </section>
  );
}

function AuditReport({ filename, report }: { filename: string; report: AccountingAuditReport }) {
  const [accountFilter, setAccountFilter] = useState<"review" | "all" | "hierarchy">("review");
  const title = reportTitle[report.kind];
  if (report.kind === "razao") {
    return (
      <div className="space-y-3">
        <ValidationReport filename={filename} title={report.title} audit={report.audit} />
        <details className="overflow-hidden rounded-xl border border-slate-200">
          <summary className="cursor-pointer px-4 py-3 text-sm font-semibold text-slate-900">
            Livro Razão · {report.rows.length} lançamentos
          </summary>
          <div className="overflow-x-auto">
            <table className="w-full text-sm" aria-label="Lançamentos do Livro Razão">
              <thead className="bg-slate-50">
                <tr>
                  {["Data", "Lote", "Conta", "Histórico", "Contrapartida", "Débito", "Crédito", "Saldo acumulado", "Origem"].map((label) => (
                    <th key={label} scope="col" className={headingCell}>{label}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 text-slate-700">
                {report.rows.map((row, index) => (
                  <tr key={index}>
                    <td className="whitespace-nowrap px-4 py-3">{row.date ? row.date.split("-").reverse().join("/") : "—"}</td>
                    <td className="px-4 py-3">{row.lot || "—"}</td>
                    <td className="min-w-44 px-4 py-3">
                      <p className="font-medium text-slate-900">{row.account || "—"}</p>
                      <p className="text-xs text-slate-500">{[row.code, row.classification].filter(Boolean).join(" · ")}</p>
                    </td>
                    <td className="min-w-56 px-4 py-3">
                      <p>{row.description || "—"}</p>
                      <p className="text-xs text-slate-500">{row.source}</p>
                    </td>
                    <td className="px-4 py-3">{row.counterpart || "—"}</td>
                    <td className={amountCell}>{formatAmount(row.debit)}</td>
                    <td className={amountCell}>{formatAmount(row.credit)}</td>
                    <td className={amountCell}>{formatAmount(row.balance)}</td>
                    <td className="px-4 py-3">{ledgerOrigin[row.origin]}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      </div>
    );
  }
  if (report.kind === "dre") {
    return (
      <div className="space-y-3">
        <AuditTotals totals={report.totals} title="Totais da DRE" />
        {report.audit && <ValidationReport filename={filename} title={report.title || title} audit={report.audit} />}
        <section className="rounded-xl border border-slate-200">
        <h3 className="border-b border-slate-200 px-4 py-3 text-sm font-semibold text-slate-900">{title}</h3>
        <div className="overflow-x-auto">
          <table className="w-full text-sm" aria-label={title}>
            <thead className="bg-slate-50">
              <tr>
                <th scope="col" className={headingCell}>Descrição</th>
                <th scope="col" className={`${headingCell} text-right`}>Saldo</th>
                <th scope="col" className={`${headingCell} text-right`}>Total</th>
                <th scope="col" className={headingCell}>Natureza</th>
                <th scope="col" className={headingCell}>Esperada</th>
                <th scope="col" className={headingCell}>Origem</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {report.rows.map((row, index) => (
                <tr key={index} className={row.balance === null ? "font-semibold text-slate-900" : "text-slate-700"}>
                  <td className="min-w-48 px-4 py-3">{row.description}</td>
                  <td className={amountCell}>{formatAmount(row.balance)}</td>
                  <td className={amountCell}>{formatAmount(row.total)}</td>
                  <td className={row.nature && row.nature !== row.expected_nature ? "px-4 py-3 font-semibold text-amber-800" : "px-4 py-3"}>
                    {row.nature ? natureLabel[row.nature] : "—"}
                  </td>
                  <td className="px-4 py-3">{row.expected_nature ? natureLabel[row.expected_nature] : "—"}</td>
                  <td className="whitespace-nowrap px-4 py-3 text-xs font-normal text-slate-500">{[report.title, row.source].filter(Boolean).join(" · ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        </section>
      </div>
    );
  }

  const rows = report.rows;
  const needsReview = rows.filter((row) => row.classification && (row.status === "divergente" || row.status === "indefinido"));
  const sameHierarchy = rows.filter((row) => row.hierarchy_note);
  const visibleRows = accountFilter === "hierarchy" ? sameHierarchy : accountFilter === "review" && needsReview.length ? needsReview : rows;

  return (
    <div className="space-y-3">
      <AuditTotals totals={report.totals} title={`Totais do ${title.toLowerCase()}`} />
      <ValidationReport filename={filename} title={report.title} audit={report.audit} />
      <details className="overflow-hidden rounded-xl border border-slate-200">
        <summary className="cursor-pointer px-4 py-3 text-sm font-semibold text-slate-900">{title} · {rows.length} contas</summary>
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-4 py-3">
        <div>
          <p className="mt-1 text-xs text-slate-600">
            {needsReview.length} contas com natureza a revisar
          </p>
        </div>
        {(needsReview.length > 0 || sameHierarchy.length > 0) && (
          <label className="text-xs font-medium text-slate-700">
            Exibir{" "}
            <select
              value={accountFilter === "review" && !needsReview.length ? "all" : accountFilter}
              onChange={(event) => setAccountFilter(event.target.value as typeof accountFilter)}
              className="rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
            >
              {needsReview.length > 0 && <option value="review">Contas a revisar</option>}
              <option value="all">Todas as contas</option>
              {sameHierarchy.length > 0 && <option value="hierarchy">Mesmo nome na hierarquia</option>}
            </select>
          </label>
        )}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm" aria-label={title}>
          <thead className="bg-slate-50">
            <tr>
              <th scope="col" className={headingCell}>Conta</th>
              <th scope="col" className={`${headingCell} text-right`}>Saldo final</th>
              <th scope="col" className={headingCell}>Natureza</th>
              <th scope="col" className={headingCell}>Esperada</th>
              <th scope="col" className={headingCell}>Situação</th>
              <th scope="col" className={headingCell}>Origem</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 text-slate-700">
            {visibleRows.map((row: AuditBalanceLine, index) => {
              const attention = row.status === "divergente" || row.status === "indefinido";
              return (
                <tr key={index}>
                  <td className="min-w-52 px-4 py-3">
                    <p className="font-medium text-slate-900">{row.description}</p>
                    <p className="mt-0.5 text-xs text-slate-500">
                      {[row.code !== row.classification ? row.code : "", row.classification, row.group].filter(Boolean).join(" · ")}
                    </p>
                    {row.hierarchy_note && <p className="mt-1 text-xs text-slate-600">{row.hierarchy_note}</p>}
                  </td>
                  <td className={amountCell}>{formatAmount(row.balance, !!row.nature)}</td>
                  <td className="px-4 py-3">{row.nature ? natureLabel[row.nature] : "—"}</td>
                  <td className="px-4 py-3">{row.expected_nature ? natureLabel[row.expected_nature] : "—"}</td>
                  <td className="min-w-48 px-4 py-3">
                    <p className={`text-xs font-semibold ${attention ? "text-amber-800" : "text-slate-600"}`}>{statusLabel[row.status]}</p>
                    {row.reason && <p className="mt-1 text-xs text-slate-600">{row.reason}</p>}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 text-xs text-slate-500">{[report.title, row.source].filter(Boolean).join(" · ")}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      </details>
    </div>
  );
}

export default function AuditDocumentsView() {
  const fileInput = useRef<HTMLInputElement>(null);
  const nextId = useRef(0);
  const dragDepth = useRef(0);
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const [dragging, setDragging] = useState(false);
  const [chart, setChart] = useState<File | null>(null);
  const [processingId, setProcessingId] = useState<number | null>(null);
  const [scanPrompt, setScanPrompt] = useState<{ attachment: Attachment; review: ReviewedDocument; remaining: Attachment[] } | null>(null);
  const [historyRevision, setHistoryRevision] = useState(0);
  const [restored, setRestored] = useState<SavedAudit | null>(null);
  const busy = processingId !== null;
  const pending = attachments.filter((entry) => !entry.reports);

  const addFiles = (files: FileList | null) => {
    if (!files || busy) return;
    const added = Array.from(files, (file) => ({ id: nextId.current++, file }));
    setAttachments((current) => [...current, ...added]);
  };

  const updateChart = (file: File | null) => {
    setChart(file);
    setAttachments((current) => current.map(({ id, file, scanReview }) => ({ id, file, scanReview })));
  };

  const audit = async (queue = pending) => {
    let saved = false;
    for (let index = 0; index < queue.length; index += 1) {
      const attachment = queue[index];
      setProcessingId(attachment.id);
      let outcome: Pick<Attachment, "reports" | "error" | "saved" | "history_error">;
      try {
        outcome = { ...(await uploadAuditDocument(attachment.file, chart, attachment.scanReview)), error: undefined };
        if (outcome.saved) saved = true;
      } catch (error) {
        if (error instanceof ScanReviewRequired) {
          setScanPrompt({ attachment, review: error.review, remaining: queue.slice(index + 1) });
          break;
        }
        outcome = { error: error instanceof Error ? error.message : "Erro ao auditar o arquivo." };
      }
      setAttachments((current) => current.map((entry) => entry.id === attachment.id ? { ...entry, ...outcome } : entry));
    }
    setProcessingId(null);
    if (saved) setHistoryRevision((current) => current + 1);
  };

  const onDeleteSaved = (id: string) => {
    setRestored((current) => current?.id === id ? null : current);
    setAttachments((current) => current.filter((entry) => entry.saved?.id !== id));
  };

  return (
    <div className="space-y-5">
      {scanPrompt && (
        <DocumentScanReview
          file={scanPrompt.attachment.file}
          review={scanPrompt.review}
          onCancel={() => setScanPrompt(null)}
          onApply={(review) => {
            const attachment = { ...scanPrompt.attachment, scanReview: review, reports: undefined, error: undefined };
            setAttachments((current) => current.map((entry) => entry.id === attachment.id ? attachment : entry));
            setScanPrompt(null);
            void audit([attachment, ...scanPrompt.remaining]);
          }}
        />
      )}
      <div className="flex items-center gap-3">
        <div className="rounded-xl bg-blue-100 p-2.5 text-blue-700"><ClipboardCheck className="h-6 w-6" /></div>
        <div>
          <h1 className="text-xl font-bold text-slate-900">Auditoria</h1>
          <p className="mt-0.5 text-sm text-slate-600">Balancete, balanço patrimonial, DRE e Livro Razão</p>
        </div>
      </div>

      <AuditHistoryPanel revision={historyRevision} disabled={busy} onOpen={setRestored} onDelete={onDeleteSaved} />
      {restored && (
        <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
          <div className="flex items-start justify-between gap-3">
            <div>
              <h2 className="break-words text-base font-bold text-slate-900">{restored.filename}</h2>
              {restored.chart_filename && <p className="text-xs text-slate-600">Plano usado · {restored.chart_filename}</p>}
            </div>
            <button type="button" onClick={() => setRestored(null)} className="rounded-md border border-slate-200 px-2 py-1 text-xs">
              Fechar resultado salvo
            </button>
          </div>
          {restored.reports.map((report, index) => <AuditReport key={restored.id + ":" + index} filename={restored.filename} report={report} />)}
        </section>
      )}

      <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        <div
          className={`m-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border-2 border-dashed p-4 sm:m-5 ${dragging ? "border-blue-500 bg-blue-50" : "border-slate-200"}`}
          onDragEnter={(event) => {
            if (!event.dataTransfer.types.includes("Files")) return;
            event.preventDefault();
            dragDepth.current += 1;
            if (!busy) setDragging(true);
          }}
          onDragOver={(event) => {
            if (!event.dataTransfer.types.includes("Files")) return;
            event.preventDefault();
            event.dataTransfer.dropEffect = busy ? "none" : "copy";
          }}
          onDragLeave={() => {
            dragDepth.current = Math.max(0, dragDepth.current - 1);
            if (!dragDepth.current) setDragging(false);
          }}
          onDrop={(event) => {
            event.preventDefault();
            dragDepth.current = 0;
            setDragging(false);
            addFiles(event.dataTransfer.files);
          }}
        >
          <div>
            <h2 className="text-sm font-semibold text-slate-900">Arquivos para auditar</h2>
            <p className="mt-0.5 text-xs text-slate-600">Arraste arquivos PDF, planilhas Excel ou imagens PNG, JPG e TIFF.</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <input
              ref={fileInput}
              type="file"
              multiple
              accept=".pdf,.xls,.xlsx,.xlsm,.png,.jpg,.jpeg,.tif,.tiff"
              className="hidden"
              aria-label="Selecionar arquivos para auditoria"
              disabled={busy}
              onChange={(event) => {
                addFiles(event.currentTarget.files);
                event.currentTarget.value = "";
              }}
            />
            <button
              type="button"
              onClick={() => fileInput.current?.click()}
              disabled={busy}
              className="inline-flex items-center gap-2 rounded-lg border border-slate-200 px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-60"
            >
              <UploadCloud className="h-4 w-4" /> Anexar arquivos
            </button>
            <button
              type="button"
              onClick={() => void audit()}
              disabled={busy || !pending.length}
              className="inline-flex items-center gap-2 rounded-lg bg-blue-700 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-50"
            >
              {busy && <Loader2 className="h-4 w-4 animate-spin" />}
              {busy ? "Auditando…" : "Auditar arquivos"}
            </button>
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 px-4 py-3 sm:px-5">
          <div>
            <p className="text-sm font-medium text-slate-900">Plano de contas de referência</p>
            <p className="mt-0.5 break-all text-xs text-slate-600">{chart ? chart.name : "Opcional · Excel com colunas Código e Classificação"}</p>
          </div>
          <div className="flex items-center gap-2">
            <label className={`rounded-md border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 focus-within:outline focus-within:outline-2 focus-within:outline-blue-600 ${busy ? "opacity-50" : "cursor-pointer hover:bg-slate-50"}`}>
              <input
                type="file"
                className="sr-only"
                accept=".xls,.xlsx"
                disabled={busy}
                onChange={(event) => {
                  const file = event.currentTarget.files?.[0];
                  if (file) updateChart(file);
                  event.currentTarget.value = "";
                }}
              />
              {chart ? "Trocar plano" : "Anexar plano"}
            </label>
            {chart && (
              <button type="button" disabled={busy} onClick={() => updateChart(null)} aria-label="Remover plano de contas" className="rounded-md p-1 text-slate-500 hover:bg-slate-100 disabled:opacity-50">
                <X className="h-4 w-4" />
              </button>
            )}
          </div>
        </div>
        {attachments.length > 0 && (
          <ul className="divide-y divide-slate-100 border-t border-slate-200" aria-live="polite">
            {attachments.map(({ id, file, reports, error, saved, history_error, scanReview }) => (
              <li key={id} className="flex items-start gap-3 px-4 py-3 sm:px-5">
                <FileText className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" />
                <div className="min-w-0 flex-1">
                  <p className="break-words text-sm font-medium text-slate-900">{file.name}</p>
                  <p className={`mt-0.5 text-xs ${error && processingId !== id ? "text-rose-700" : "text-slate-600"}`}>
                    {processingId === id ? "Em processamento" : error || (saved ? "Resultado salvo no histórico" : reports ? "Resultado disponível" : "Aguardando auditoria")}
                  </p>
                  {scanReview && (
                    <button type="button" disabled={busy}
                      onClick={() => setScanPrompt({ attachment: { id, file }, review: scanReview, remaining: [] })}
                      className="mt-1 text-xs font-bold text-blue-700 underline">
                      Revisar leitura novamente
                    </button>
                  )}
                  {history_error && <p role="alert" className="mt-1 text-xs text-amber-800">{history_error}</p>}
                </div>
                <button
                  type="button"
                  aria-label={`Remover ${file.name}`}
                  onClick={() => setAttachments((current) => current.filter((entry) => entry.id !== id))}
                  disabled={busy}
                  className="rounded-md p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-800 disabled:opacity-50"
                >
                  <X className="h-4 w-4" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      {attachments.map(({ id, file, reports, saved }) => reports && (!saved || saved.id !== restored?.id) && (
        <section key={id} className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
          <h2 className="break-words text-base font-bold text-slate-900">{file.name}</h2>
          {reports.map((report, index) => <AuditReport key={index} filename={file.name} report={report} />)}
        </section>
      ))}
    </div>
  );
}
