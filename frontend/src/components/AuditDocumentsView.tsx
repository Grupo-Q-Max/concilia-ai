"use client";

import { useMemo, useRef, useState } from "react";
import { AuditBalanceLine, AccountingAuditReport, AuditSeverity, AuditTotal, AuditValidation, type AuditHistoryEntry, type SavedAudit, downloadAuditPdf, uploadAuditDocument, ScanReviewRequired, type ReviewedDocument } from "@/lib/api";
import {
  AlertCircle,
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  Download,
  FileSpreadsheet,
  FileText,
  Layers,
  LayoutGrid,
  List,
  Loader2,
  Search,
  ShieldCheck,
  Sparkles,
  UploadCloud,
  X,
} from "lucide-react";
import DocumentScanReview from "./DocumentScanReview";
import AuditHistoryPanel from "./AuditHistoryPanel";
import BalanceConsolidationView from "./BalanceConsolidationView";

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

function exportFindingsCsv(filename: string, title: string, audit: AuditValidation) {
  const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const header = ["Nível", "Conta", "Origem", "Valor / Diferença", "Regra", "Achado", "Sugestão de Correção"];
  const rows = audit.findings.map((f) => [
    severityStyles[f.severity].label,
    f.account,
    f.source || "",
    f.amount === null ? "" : f.amount.toFixed(2).replace(".", ","),
    f.rule,
    f.detail,
    f.suggestion,
  ]);
  const csv = "\uFEFF" + [header, ...rows].map((r) => r.map(esc).join(";")).join("\r\n");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `Auditoria_${filename.replace(/\.[^.]+$/, "")}_${title.replace(/\s+/g, "_")}.csv`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function ValidationReport({ filename, title, audit }: { filename: string; title: string; audit: AuditValidation }) {
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState("");
  const [severityFilter, setSeverityFilter] = useState<"all" | "critico" | "atencao">("all");
  const [viewMode, setViewMode] = useState<"executive" | "table">("executive");
  const [search, setSearch] = useState("");
  const [expandedRule, setExpandedRule] = useState<string | null>(null);
  const [showChecks, setShowChecks] = useState(false);
  const [resolvedKeys, setResolvedKeys] = useState<Record<string, boolean>>({});

  const criticalCount = audit.findings.filter(({ severity }) => severity === "critico").length;
  const attentionCount = audit.findings.filter(({ severity }) => severity === "atencao").length;
  const totalChecks = audit.checks.length;
  const okChecks = audit.checks.filter((c) => c.severity === "ok").length;
  const scorePct = totalChecks > 0 ? Math.round((okChecks / totalChecks) * 100) : audit.severity === "ok" ? 100 : 0;

  const findingKey = (idx: number, rule: string, account: string) => `${idx}:${rule}:${account}`;
  const resolvedCount = audit.findings.filter((f, idx) => resolvedKeys[findingKey(idx, f.rule, f.account)]).length;

  const filteredFindings = useMemo(() => {
    const q = search.trim().toLowerCase();
    return audit.findings
      .map((f, idx) => ({ finding: f, idx, key: findingKey(idx, f.rule, f.account) }))
      .filter(({ finding }) => {
        if (severityFilter !== "all" && finding.severity !== severityFilter) return false;
        if (!q) return true;
        return (
          finding.account.toLowerCase().includes(q) ||
          finding.rule.toLowerCase().includes(q) ||
          finding.detail.toLowerCase().includes(q) ||
          (finding.source || "").toLowerCase().includes(q) ||
          finding.suggestion.toLowerCase().includes(q)
        );
      });
  }, [audit.findings, severityFilter, search]);

  const topImpacts = useMemo(() => {
    return audit.findings
      .map((f, idx) => ({ finding: f, idx, absAmount: Math.abs(f.amount ?? 0) }))
      .filter((x) => x.absAmount > 0)
      .sort((a, b) => (a.finding.severity === "critico" ? -1 : 1) - (b.finding.severity === "critico" ? -1 : 1) || b.absAmount - a.absAmount)
      .slice(0, 5);
  }, [audit.findings]);

  const groupedByRule = useMemo(() => {
    const map = new Map<string, { rule: string; severity: AuditSeverity; totalImpact: number; items: typeof filteredFindings }>();
    for (const entry of filteredFindings) {
      const existing = map.get(entry.finding.rule);
      const impact = Math.abs(entry.finding.amount ?? 0);
      if (!existing) {
        map.set(entry.finding.rule, {
          rule: entry.finding.rule,
          severity: entry.finding.severity,
          totalImpact: impact,
          items: [entry],
        });
      } else {
        existing.items.push(entry);
        existing.totalImpact += impact;
        if (entry.finding.severity === "critico") existing.severity = "critico";
      }
    }
    return Array.from(map.values()).sort((a, b) => {
      const rank = (s: AuditSeverity) => (s === "critico" ? 0 : s === "atencao" ? 1 : 2);
      return rank(a.severity) - rank(b.severity) || b.items.length - a.items.length;
    });
  }, [filteredFindings]);

  const toggleResolved = (key: string) => {
    setResolvedKeys((prev) => ({ ...prev, [key]: !prev[key] }));
  };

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

  const scoreBarColor = scorePct >= 90 ? "bg-emerald-500" : scorePct >= 60 ? "bg-amber-500" : "bg-rose-500";
  const scoreTextColor = scorePct >= 90 ? "text-emerald-700" : scorePct >= 60 ? "text-amber-800" : "text-rose-700";

  return (
    <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-4 sm:p-5 shadow-2xs">
      {/* Executive Header + Actions */}
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-4">
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-base font-extrabold text-slate-900">Painel Executivo de Auditoria</h3>
            <SeverityBadge severity={audit.severity} />
          </div>
          <div className="flex items-center gap-3">
            <div className="h-2 w-36 sm:w-48 overflow-hidden rounded-full bg-slate-100">
              <div className={`h-full rounded-full transition-all ${scoreBarColor}`} style={{ width: `${scorePct}%` }} />
            </div>
            <span className={`text-xs font-extrabold tabular-nums ${scoreTextColor}`}>
              {scorePct}% de conformidade ({okChecks}/{totalChecks} regras OK)
            </span>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {audit.findings.length > 0 && (
            <button
              type="button"
              onClick={() => exportFindingsCsv(filename, title, audit)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs font-bold text-emerald-800 hover:bg-emerald-100 transition"
            >
              <FileSpreadsheet className="h-3.5 w-3.5" /> Baixar Excel (CSV)
            </button>
          )}
          <button
            type="button"
            disabled={exporting}
            onClick={() => void download()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-2 text-xs font-bold text-white hover:bg-slate-800 disabled:opacity-60 transition"
          >
            {exporting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />} Baixar relatório PDF
          </button>
        </div>
      </div>

      {error && <p role="alert" className="text-xs font-semibold text-rose-700 bg-rose-50 border border-rose-200 rounded-lg px-3 py-2">{error}</p>}

      {/* Clickable Executive KPI Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <button
          type="button"
          onClick={() => setSeverityFilter(severityFilter === "critico" ? "all" : "critico")}
          className={`text-left rounded-xl border p-3.5 transition ${
            severityFilter === "critico"
              ? "border-rose-500 bg-rose-50 ring-2 ring-rose-200"
              : "border-rose-200/80 bg-rose-50/40 hover:bg-rose-50"
          }`}
        >
          <div className="flex items-center justify-between text-[11px] font-bold uppercase tracking-wider text-rose-700">
            <span>Erros Críticos</span>
            <AlertCircle className="h-4 w-4 text-rose-600" />
          </div>
          <p className="mt-1 text-2xl font-black text-rose-900 tabular-nums">{criticalCount}</p>
          <p className="text-[11px] text-rose-700/80 mt-0.5">{severityFilter === "critico" ? "Filtro ativo (clique p/ limpar)" : "Clique para filtrar"}</p>
        </button>

        <button
          type="button"
          onClick={() => setSeverityFilter(severityFilter === "atencao" ? "all" : "atencao")}
          className={`text-left rounded-xl border p-3.5 transition ${
            severityFilter === "atencao"
              ? "border-amber-500 bg-amber-50 ring-2 ring-amber-200"
              : "border-amber-200/80 bg-amber-50/40 hover:bg-amber-50"
          }`}
        >
          <div className="flex items-center justify-between text-[11px] font-bold uppercase tracking-wider text-amber-800">
            <span>Pontos de Atenção</span>
            <AlertTriangle className="h-4 w-4 text-amber-600" />
          </div>
          <p className="mt-1 text-2xl font-black text-amber-950 tabular-nums">{attentionCount}</p>
          <p className="text-[11px] text-amber-800/80 mt-0.5">{severityFilter === "atencao" ? "Filtro ativo (clique p/ limpar)" : "Clique para filtrar"}</p>
        </button>

        <button
          type="button"
          onClick={() => setShowChecks((v) => !v)}
          className="text-left rounded-xl border border-emerald-200/80 bg-emerald-50/40 hover:bg-emerald-50 p-3.5 transition"
        >
          <div className="flex items-center justify-between text-[11px] font-bold uppercase tracking-wider text-emerald-700">
            <span>Regras Verificadas</span>
            <ShieldCheck className="h-4 w-4 text-emerald-600" />
          </div>
          <p className="mt-1 text-2xl font-black text-emerald-900 tabular-nums">{okChecks}/{totalChecks}</p>
          <p className="text-[11px] text-emerald-700/80 mt-0.5">{showChecks ? "Ocultar checklist de regras" : "Ver todas as regras"}</p>
        </button>

        <div className="rounded-xl border border-blue-200/80 bg-blue-50/40 p-3.5">
          <div className="flex items-center justify-between text-[11px] font-bold uppercase tracking-wider text-blue-700">
            <span>Revisados na Sessão</span>
            <CheckCircle2 className="h-4 w-4 text-blue-600" />
          </div>
          <p className="mt-1 text-2xl font-black text-blue-900 tabular-nums">
            {resolvedCount}/{audit.findings.length}
          </p>
          <p className="text-[11px] text-blue-700/80 mt-0.5">Marque itens já conferidos</p>
        </div>
      </div>

      {/* Collapsible Rules Checklist (always open if no findings or toggled) */}
      {(showChecks || audit.findings.length === 0) && audit.checks.length > 0 && (
        <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-3.5 space-y-2.5">
          <p className="text-xs font-extrabold uppercase tracking-wider text-slate-600">Checklist das Regras Contábeis Avaliadas</p>
          <ul className="grid gap-2 sm:grid-cols-2">
            {audit.checks.map((check) => (
              <li key={check.id} className="rounded-lg border border-slate-200/80 bg-white px-3 py-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-bold text-slate-900">{check.rule}</span>
                  <SeverityBadge severity={check.severity} />
                </div>
                {check.detail && <p className="mt-1 text-xs leading-relaxed text-slate-600">{check.detail}</p>}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Top 5 Impacts Highlight (Executive Presentation Block) */}
      {viewMode === "executive" && topImpacts.length > 0 && severityFilter === "all" && !search && (
        <div className="rounded-xl border border-indigo-200 bg-gradient-to-r from-indigo-50/70 to-slate-50 p-4 space-y-2.5">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-indigo-600" />
            <h4 className="text-xs font-extrabold uppercase tracking-wider text-indigo-950">
              Principais Impactos para Apresentação (Top {topImpacts.length})
            </h4>
          </div>
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {topImpacts.map(({ finding, idx }) => (
              <div key={idx} className="rounded-lg border border-indigo-100 bg-white p-3 shadow-2xs space-y-1">
                <div className="flex items-center justify-between gap-2">
                  <SeverityBadge severity={finding.severity} />
                  <span className="font-mono text-xs font-black text-slate-900">{formatAmount(finding.amount)}</span>
                </div>
                <p className="text-xs font-bold text-slate-900 truncate" title={finding.account}>{finding.account}</p>
                <p className="text-[11px] text-slate-600 line-clamp-2">{finding.rule}: {finding.detail}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Findings Toolbar: View Mode + Search + Filter */}
      {audit.findings.length > 0 ? (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div className="relative flex-1 min-w-[220px] max-w-md">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Filtrar por conta, regra ou sugestão..."
                className="w-full rounded-lg border border-slate-200 bg-slate-50 py-1.5 pl-8 pr-3 text-xs text-slate-800 focus:border-blue-500 focus:bg-white focus:outline-none"
              />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="inline-flex rounded-lg bg-slate-100 p-0.5 text-[11px] font-bold">
                <button
                  type="button"
                  onClick={() => setViewMode("executive")}
                  className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 transition ${
                    viewMode === "executive" ? "bg-white text-indigo-700 shadow-2xs" : "text-slate-600"
                  }`}
                >
                  <LayoutGrid className="h-3.5 w-3.5" /> Agrupado por regra
                </button>
                <button
                  type="button"
                  onClick={() => setViewMode("table")}
                  className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 transition ${
                    viewMode === "table" ? "bg-white text-slate-900 shadow-2xs" : "text-slate-600"
                  }`}
                >
                  <List className="h-3.5 w-3.5" /> Tabela completa ({filteredFindings.length})
                </button>
              </div>
            </div>
          </div>

          {filteredFindings.length === 0 ? (
            <p className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-600">
              Nenhum achado encontrado para o filtro atual.
            </p>
          ) : viewMode === "executive" ? (
            <div className="space-y-2.5">
              {groupedByRule.map((group) => {
                const isOpen = expandedRule === group.rule || groupedByRule.length === 1;
                const groupResolved = group.items.filter((x) => resolvedKeys[x.key]).length;
                return (
                  <div key={group.rule} className="overflow-hidden rounded-xl border border-slate-200 bg-white">
                    <button
                      type="button"
                      onClick={() => setExpandedRule(isOpen && groupedByRule.length > 1 ? null : group.rule)}
                      className="flex w-full flex-wrap items-center justify-between gap-3 bg-slate-50/80 px-4 py-3 text-left hover:bg-slate-100/70 transition"
                    >
                      <div className="flex items-center gap-2.5 min-w-0">
                        {isOpen ? <ChevronDown className="h-4 w-4 text-slate-500 shrink-0" /> : <ChevronRight className="h-4 w-4 text-slate-500 shrink-0" />}
                        <SeverityBadge severity={group.severity} />
                        <span className="text-xs font-extrabold text-slate-900">{group.rule}</span>
                        <span className="rounded-full bg-slate-200/80 px-2 py-0.5 text-[10px] font-bold text-slate-700">
                          {group.items.length} {group.items.length === 1 ? "item" : "itens"}
                        </span>
                        {groupResolved > 0 && (
                          <span className="rounded-full bg-blue-100 px-2 py-0.5 text-[10px] font-bold text-blue-800">
                            {groupResolved}/{group.items.length} revisados
                          </span>
                        )}
                      </div>
                      {group.totalImpact > 0 && (
                        <span className="font-mono text-xs font-extrabold text-slate-800">
                          Impacto: {formatAmount(group.totalImpact)}
                        </span>
                      )}
                    </button>
                    {isOpen && (
                      <div className="divide-y divide-slate-100">
                        {group.items.map(({ finding, key }) => {
                          const isDone = !!resolvedKeys[key];
                          return (
                            <div key={key} className={`flex flex-wrap items-start justify-between gap-3 px-4 py-3 text-xs transition ${isDone ? "bg-emerald-50/40 opacity-75" : "bg-white"}`}>
                              <div className="min-w-0 flex-1 space-y-1">
                                <div className="flex flex-wrap items-center gap-2">
                                  <span className={`font-bold ${isDone ? "line-through text-slate-500" : "text-slate-900"}`}>{finding.account}</span>
                                  {finding.source && <span className="text-[11px] text-slate-500">· {finding.source}</span>}
                                </div>
                                <p className="text-slate-700">{finding.detail}</p>
                                {finding.suggestion && (
                                  <p className="text-[11px] font-medium text-indigo-800 bg-indigo-50/70 rounded-md px-2.5 py-1 inline-block">
                                    Sugestão: {finding.suggestion}
                                  </p>
                                )}
                              </div>
                              <div className="flex items-center gap-3 shrink-0">
                                <span className="font-mono font-bold text-slate-900">{formatAmount(finding.amount)}</span>
                                <button
                                  type="button"
                                  onClick={() => toggleResolved(key)}
                                  className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] font-bold transition ${
                                    isDone
                                      ? "border-emerald-300 bg-emerald-100 text-emerald-800"
                                      : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                                  }`}
                                >
                                  <Check className="h-3.5 w-3.5" />
                                  {isDone ? "Revisado" : "Marcar OK"}
                                </button>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="overflow-auto max-h-[60vh] rounded-xl border border-slate-200">
              <table className="w-full text-sm" aria-label="Achados de auditoria">
                <thead className="sticky top-0 z-10 bg-slate-50 shadow-2xs">
                  <tr>
                    <th scope="col" className={headingCell}>Nível</th>
                    <th scope="col" className={headingCell}>Conta e origem</th>
                    <th scope="col" className={headingCell}>Valor ou diferença</th>
                    <th scope="col" className={headingCell}>Regra e achado</th>
                    <th scope="col" className={headingCell}>Sugestão de correção</th>
                    <th scope="col" className={headingCell}>Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 text-xs leading-relaxed text-slate-700">
                  {filteredFindings.map(({ finding, key }) => {
                    const isDone = !!resolvedKeys[key];
                    return (
                      <tr key={key} className={isDone ? "bg-emerald-50/40 opacity-75" : "hover:bg-slate-50/60"}>
                        <td className="px-4 py-3 align-top"><SeverityBadge severity={finding.severity} /></td>
                        <td className="min-w-40 px-4 py-3 align-top">
                          <p className="font-medium text-slate-900">{finding.account}</p>
                          {finding.source && <p className="mt-0.5 text-slate-500">{finding.source}</p>}
                        </td>
                        <td className={`${amountCell} align-top font-mono font-semibold`}>{formatAmount(finding.amount)}</td>
                        <td className="min-w-48 px-4 py-3 align-top">
                          <p className="font-semibold text-slate-900">{finding.rule}</p>
                          <p>{finding.detail}</p>
                        </td>
                        <td className="min-w-48 px-4 py-3 align-top">{finding.suggestion}</td>
                        <td className="px-4 py-3 align-top whitespace-nowrap">
                          <button
                            type="button"
                            onClick={() => toggleResolved(key)}
                            className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-bold transition ${
                              isDone
                                ? "border-emerald-300 bg-emerald-100 text-emerald-800"
                                : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                            }`}
                          >
                            <Check className="h-3 w-3" /> {isDone ? "Revisado" : "OK"}
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      ) : (
        <div className="flex items-center gap-2.5 rounded-xl border border-emerald-200 bg-emerald-50/60 px-4 py-3 text-xs font-semibold text-emerald-800">
          <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0" />
          Nenhum achado crítico ou ponto de atenção nas regras avaliadas — demonstrativo 100% conforme!
        </div>
      )}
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
  const [auditSubTab, setAuditSubTab] = useState<"audit" | "consolidation">("audit");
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
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="rounded-xl bg-blue-100 p-2.5 text-blue-700"><ClipboardCheck className="h-6 w-6" /></div>
          <div>
            <h1 className="text-xl font-bold text-slate-900">Auditoria</h1>
            <p className="mt-0.5 text-sm text-slate-600">Balancete, balanço patrimonial, DRE, Livro Razão e Consolidação de Balanço</p>
          </div>
        </div>

        <div className="inline-flex rounded-xl border border-slate-200 bg-slate-100 p-1">
          <button
            type="button"
            onClick={() => setAuditSubTab("audit")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-bold transition cursor-pointer ${
              auditSubTab === "audit"
                ? "bg-white text-blue-700 shadow-xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <ShieldCheck className="h-4 w-4" />
            Auditoria de Documentos
          </button>
          <button
            type="button"
            onClick={() => setAuditSubTab("consolidation")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-bold transition cursor-pointer ${
              auditSubTab === "consolidation"
                ? "bg-white text-indigo-700 shadow-xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Layers className="h-4 w-4" />
            Consolidação de Balanço
          </button>
        </div>
      </div>

      {auditSubTab === "consolidation" ? (
        <BalanceConsolidationView />
      ) : (
        <>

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

      {attachments.some((a) => a.reports && (!a.saved || a.saved.id !== restored?.id)) && (
        <AuditResultsTabs
          items={attachments
            .filter((a): a is Attachment & { reports: AccountingAuditReport[] } => Boolean(a.reports && (!a.saved || a.saved.id !== restored?.id)))
            .map((a) => ({ id: String(a.id), filename: a.file.name, reports: a.reports }))}
        />
      )}
        </>
      )}
    </div>
  );
}

function AuditResultsTabs({ items }: { items: Array<{ id: string; filename: string; reports: AccountingAuditReport[] }> }) {
  const [selectedId, setSelectedId] = useState<string>(items[0]?.id || "");
  const activeItem = items.find((i) => i.id === selectedId) || items[0];
  if (!activeItem) return null;

  const docSummary = (reports: AccountingAuditReport[]) => {
    let crit = 0;
    let att = 0;
    let worst: AuditSeverity = "ok";
    for (const r of reports) {
      const a = r.audit;
      if (!a) continue;
      if (a.severity === "critico") worst = "critico";
      else if (a.severity === "atencao" && worst !== "critico") worst = "atencao";
      for (const f of a.findings) {
        if (f.severity === "critico") crit += 1;
        else if (f.severity === "atencao") att += 1;
      }
    }
    return { crit, att, worst };
  };

  const crossVariances = useMemo(() => {
    if (items.length < 2) return null;
    const balanceDocs = items
      .map((item) => ({
        filename: item.filename,
        report: item.reports.find((r) => r.kind === "balancete" || r.kind === "balanco"),
      }))
      .filter((x): x is { filename: string; report: Extract<AccountingAuditReport, { kind: "balancete" | "balanco" }> } => Boolean(x.report));
    if (balanceDocs.length < 2) return null;
    const prevDoc = balanceDocs[0];
    const currDoc = balanceDocs[1];
    const prevMap = new Map<string, AuditBalanceLine>();
    for (const row of prevDoc.report.rows) {
      const k = (row.classification || row.code || row.description || "").trim().toLowerCase();
      if (k && row.balance !== null) prevMap.set(k, row);
    }
    const alerts: Array<{ account: string; prev: number; curr: number; pct: number | null; natureChanged: boolean; prevNat: string; currNat: string }> = [];
    for (const row of currDoc.report.rows) {
      if (row.balance === null || row.status === "sintetica") continue;
      const k = (row.classification || row.code || row.description || "").trim().toLowerCase();
      const prevRow = prevMap.get(k);
      if (!prevRow || prevRow.balance === null) continue;
      const pVal = Math.abs(prevRow.balance);
      const cVal = Math.abs(row.balance);
      const natureChanged = Boolean(prevRow.nature && row.nature && prevRow.nature !== row.nature);
      const pct = pVal >= 100 ? ((cVal - pVal) / pVal) * 100 : null;
      if (natureChanged || (pct !== null && Math.abs(pct) >= 50 && Math.abs(cVal - pVal) >= 500)) {
        alerts.push({
          account: `${row.classification ? row.classification + " · " : ""}${row.description}`,
          prev: prevRow.balance,
          curr: row.balance,
          pct,
          natureChanged,
          prevNat: prevRow.nature || "—",
          currNat: row.nature || "—",
        });
      }
    }
    alerts.sort((a, b) => Number(b.natureChanged) - Number(a.natureChanged) || Math.abs(b.curr - b.prev) - Math.abs(a.curr - a.prev));
    return { prevName: prevDoc.filename, currName: currDoc.filename, alerts: alerts.slice(0, 12) };
  }, [items]);

  return (
    <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
      {crossVariances && crossVariances.alerts.length > 0 && (
        <div className="rounded-xl border border-purple-200 bg-purple-50/50 p-4 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-extrabold uppercase tracking-wider text-purple-950 flex items-center gap-1.5">
              <Sparkles className="h-4 w-4 text-purple-600" />
              Variações Atípicas entre Períodos ({crossVariances.prevName} → {crossVariances.currName})
            </h3>
            <span className="rounded-full bg-purple-100 px-2.5 py-0.5 text-[10px] font-black text-purple-900">
              {crossVariances.alerts.length} alerta(s)
            </span>
          </div>
          <div className="overflow-x-auto rounded-lg border border-purple-200/70 bg-white">
            <table className="w-full text-left text-xs">
              <thead className="bg-purple-50/70 text-[11px] text-purple-900">
                <tr>
                  <th className="px-3 py-2 font-bold">Conta</th>
                  <th className="px-3 py-2 text-right font-bold">Anterior</th>
                  <th className="px-3 py-2 text-right font-bold">Atual</th>
                  <th className="px-3 py-2 text-right font-bold">Variação</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {crossVariances.alerts.map((al, i) => (
                  <tr key={i}>
                    <td className="px-3 py-2 font-medium text-slate-900">
                      {al.account}
                      {al.natureChanged && (
                        <span className="ml-2 rounded bg-rose-100 px-1.5 py-0.5 text-[10px] font-bold text-rose-800">
                          Natureza {al.prevNat} → {al.currNat}
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-slate-600">{formatAmount(al.prev)}</td>
                    <td className="px-3 py-2 text-right font-mono font-bold text-slate-900">{formatAmount(al.curr)}</td>
                    <td className={`px-3 py-2 text-right font-mono font-bold ${al.pct !== null && al.pct > 0 ? "text-amber-700" : "text-indigo-700"}`}>
                      {al.pct !== null ? `${al.pct > 0 ? "+" : ""}${al.pct.toFixed(0)}%` : "Inversão"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {items.length > 1 && (
        <div className="flex flex-wrap items-center gap-2 border-b border-slate-200 pb-3">
          <span className="inline-flex items-center gap-1.5 text-xs font-extrabold uppercase tracking-wider text-slate-500 mr-1">
            <Layers className="h-3.5 w-3.5" /> Documentos ({items.length})
          </span>
          {items.map((item) => {
            const st = docSummary(item.reports);
            const isAct = item.id === activeItem.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setSelectedId(item.id)}
                className={`inline-flex items-center gap-2 rounded-lg px-3 py-1.5 text-xs font-bold transition ${
                  isAct
                    ? "bg-blue-700 text-white shadow-xs"
                    : "border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                }`}
              >
                <span className={`h-2 w-2 rounded-full ${severityStyles[st.worst].dot}`} />
                <span className="max-w-[200px] truncate">{item.filename}</span>
                {(st.crit > 0 || st.att > 0) && (
                  <span className={`rounded-full px-1.5 py-0.2 text-[10px] font-black ${isAct ? "bg-white/20 text-white" : "bg-slate-200 text-slate-800"}`}>
                    {st.crit + st.att}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="break-words text-base font-extrabold text-slate-900">{activeItem.filename}</h2>
      </div>
      {activeItem.reports.map((report, index) => (
        <AuditReport key={`${activeItem.id}:${index}`} filename={activeItem.filename} report={report} />
      ))}
    </section>
  );
}
