"use client";

import { useMemo, useRef, useState } from "react";
import {
  BalanceConsolidationResult,
  consolidateBalanceFiles,
  exportBalanceConsolidationExcel,
} from "@/lib/api";
import {
  AlertCircle,
  Building2,
  CheckCircle2,
  Columns,
  Download,
  FileSpreadsheet,
  Layers,
  Loader2,
  Search,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";

const currency = new Intl.NumberFormat("pt-BR", {
  style: "currency",
  currency: "BRL",
});

function formatMoney(v: number) {
  return currency.format(v || 0);
}

async function cloneFileToMemory(file: File): Promise<File> {
  try {
    const buffer = await file.arrayBuffer();
    return new File([buffer], file.name, {
      type: file.type,
      lastModified: file.lastModified,
    });
  } catch {
    return file;
  }
}

export default function BalanceConsolidationView() {
  const inputRef = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  const [result, setResult] = useState<BalanceConsolidationResult | null>(null);

  const [statusFilter, setStatusFilter] = useState<"ALL" | "UNIFICADA" | "EXCLUSIVA">("ALL");
  const [groupFilter, setGroupFilter] = useState<string>("ALL");
  const [search, setSearch] = useState("");
  const [showCompaniesCols, setShowCompaniesCols] = useState(true);

  const addFiles = async (incoming: FileList | File[]) => {
    const arr = Array.from(incoming || []);
    if (!arr.length) return;
    setError("");
    const snapshots = await Promise.all(arr.map(cloneFileToMemory));
    setFiles((prev) => {
      const seen = new Set(prev.map((f) => `${f.name}:${f.size}:${f.lastModified}`));
      const fresh = snapshots.filter((f) => !seen.has(`${f.name}:${f.size}:${f.lastModified}`));
      return [...prev, ...fresh];
    });
  };

  const removeFile = (idx: number) => {
    setFiles((prev) => prev.filter((_, i) => i !== idx));
  };

  const handleConsolidate = async () => {
    setError("");
    setSuccess("");
    if (files.length === 0) {
      setError("Anexe pelo menos um balancete ou balanço (.xlsx, .xls ou .pdf) para consolidar.");
      return;
    }
    setBusy(true);
    try {
      const res = await consolidateBalanceFiles(files);
      setResult(res);
      setStatusFilter("ALL");
      setGroupFilter("ALL");
      setSearch("");
      setSuccess(
        `Consolidação concluída! ${res.summary.companies_count} empresa(s) unificadas em ${res.summary.total_accounts} conta(s) (${res.summary.unified_accounts} unificadas e ${res.summary.exclusive_accounts} exclusivas).`
      );
    } catch (err: any) {
      setError(err?.message || "Erro ao consolidar balancetes.");
    } finally {
      setBusy(false);
    }
  };

  const handleExport = async () => {
    if (!result) return;
    setExporting(true);
    setError("");
    try {
      const blob = await exportBalanceConsolidationExcel(result);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "Balanco_Consolidado.xlsx";
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
    } catch (err: any) {
      setError(err?.message || "Erro ao exportar Excel consolidado.");
    } finally {
      setExporting(false);
    }
  };

  const handleClear = () => {
    setFiles([]);
    setResult(null);
    setError("");
    setSuccess("");
    setSearch("");
    setStatusFilter("ALL");
    setGroupFilter("ALL");
  };

  const filteredRows = useMemo(() => {
    if (!result) return [];
    const q = search.trim().toLowerCase();
    return result.rows.filter((r) => {
      if (statusFilter !== "ALL" && r.status !== statusFilter) return false;
      if (groupFilter !== "ALL" && r.group !== groupFilter) return false;
      if (!q) return true;
      return (
        r.code.toLowerCase().includes(q) ||
        r.classification.toLowerCase().includes(q) ||
        r.description.toLowerCase().includes(q) ||
        r.companies.some((c) => c.toLowerCase().includes(q))
      );
    });
  }, [result, statusFilter, groupFilter, search]);

  return (
    <div className="space-y-5">
      {/* Upload Card */}
      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-base font-bold text-slate-900 flex items-center gap-2">
              <Layers className="h-4.5 w-4.5 text-indigo-600" />
              <span>Anexar Balancetes / Balanços das Empresas</span>
            </h2>
            <p className="mt-0.5 text-xs text-slate-600">
              Envie os balancetes de várias empresas (.xlsx, .xls ou .pdf). O sistema unifica automaticamente as linhas com <strong>código e descrição iguais</strong> somando os saldos, e lista as demais contas separadamente.
            </p>
          </div>
          {(files.length > 0 || result) && (
            <button
              type="button"
              onClick={handleClear}
              disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-50 transition cursor-pointer disabled:opacity-50"
            >
              <Trash2 className="h-3.5 w-3.5" />
              Limpar tudo
            </button>
          )}
        </div>

        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            if (e.dataTransfer.files?.length) void addFiles(e.dataTransfer.files);
          }}
          onClick={() => inputRef.current?.click()}
          className={`flex flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-7 text-center transition cursor-pointer ${
            dragging
              ? "border-indigo-500 bg-indigo-50/70"
              : "border-slate-300 bg-slate-50/60 hover:border-indigo-400 hover:bg-indigo-50/30"
          }`}
        >
          <UploadCloud className="h-8 w-8 text-indigo-600 mb-2" />
          <p className="text-sm font-semibold text-slate-800">
            Arraste vários balancetes aqui ou clique para selecionar
          </p>
          <p className="mt-1 text-xs text-slate-500">
            Suporta Excel (.xlsx, .xls, .xlsm) e PDF de múltiplos sistemas contábeis
          </p>
          <input
            ref={inputRef}
            type="file"
            multiple
            accept=".xlsx,.xls,.xlsm,.pdf"
            className="hidden"
            onChange={(e) => {
              if (e.target.files?.length) void addFiles(e.target.files);
              e.target.value = "";
            }}
          />
        </div>

        {files.length > 0 && (
          <div className="space-y-2.5">
            <div className="flex flex-wrap gap-2">
              {files.map((f, idx) => (
                <span
                  key={`${f.name}-${idx}`}
                  className="inline-flex items-center gap-1.5 rounded-full border border-indigo-200 bg-indigo-50/70 px-3 py-1 text-xs font-semibold text-indigo-900"
                >
                  <FileSpreadsheet className="h-3.5 w-3.5 text-indigo-600 shrink-0" />
                  <span className="max-w-[240px] truncate" title={f.name}>
                    {f.name}
                  </span>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      removeFile(idx);
                    }}
                    disabled={busy}
                    className="rounded-full p-0.5 text-indigo-500 hover:bg-rose-100 hover:text-rose-600 transition cursor-pointer"
                    aria-label={`Remover ${f.name}`}
                  >
                    <X className="h-3 w-3" />
                  </button>
                </span>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-3 pt-1">
              <button
                type="button"
                onClick={handleConsolidate}
                disabled={busy}
                className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-5 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-indigo-700 transition cursor-pointer disabled:opacity-60"
              >
                {busy ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Consolidando {files.length} arquivo(s)...
                  </>
                ) : (
                  <>
                    <Layers className="h-4 w-4" />
                    Consolidar Balanços ({files.length})
                  </>
                )}
              </button>

              {result && (
                <button
                  type="button"
                  onClick={handleExport}
                  disabled={exporting}
                  className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-emerald-700 transition cursor-pointer disabled:opacity-60"
                >
                  {exporting ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Download className="h-4 w-4" />
                  )}
                  Exportar Excel Consolidado (.xlsx)
                </button>
              )}
            </div>
          </div>
        )}

        {error && (
          <div className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-medium text-rose-800">
            <AlertCircle className="h-4 w-4 shrink-0 mt-0.5 text-rose-600" />
            <span>{error}</span>
          </div>
        )}

        {success && (
          <div className="flex items-start gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs font-medium text-emerald-800">
            <CheckCircle2 className="h-4 w-4 shrink-0 mt-0.5 text-emerald-600" />
            <span>{success}</span>
          </div>
        )}
      </section>

      {/* Results */}
      {result && (
        <>
          {/* KPIs */}
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
              <p className="text-[11px] font-bold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
                <Building2 className="h-3.5 w-3.5 text-indigo-600" />
                Empresas Consolidadas
              </p>
              <p className="mt-1.5 text-2xl font-black text-slate-900 tabular-nums">
                {result.summary.companies_count}
              </p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
              <p className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                Total de Contas
              </p>
              <p className="mt-1.5 text-2xl font-black text-slate-900 tabular-nums">
                {result.summary.total_accounts}
              </p>
            </div>
            <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-4 shadow-2xs">
              <p className="text-[11px] font-bold uppercase tracking-wider text-emerald-700">
                Contas Unificadas (2+ emp.)
              </p>
              <p className="mt-1.5 text-2xl font-black text-emerald-800 tabular-nums">
                {result.summary.unified_accounts}
              </p>
            </div>
            <div className="rounded-xl border border-amber-200 bg-amber-50/50 p-4 shadow-2xs">
              <p className="text-[11px] font-bold uppercase tracking-wider text-amber-700">
                Contas Exclusivas (1 emp.)
              </p>
              <p className="mt-1.5 text-2xl font-black text-amber-800 tabular-nums">
                {result.summary.exclusive_accounts}
              </p>
            </div>
          </div>

          {/* Group Totals */}
          {result.group_totals.length > 0 && (
            <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500">
                Totais Consolidados por Grupo
              </h3>
              <dl className="mt-2.5 grid grid-cols-2 gap-2.5 md:grid-cols-3 xl:grid-cols-6">
                {result.group_totals.map((gt) => (
                  <div key={gt.label} className="rounded-lg bg-slate-50 px-3 py-2">
                    <dt className="text-[11px] text-slate-600 truncate" title={gt.label}>
                      {gt.label}
                    </dt>
                    <dd className="mt-0.5 text-sm font-bold text-slate-900 tabular-nums">
                      {formatMoney(gt.value)}
                    </dd>
                  </div>
                ))}
              </dl>
            </section>
          )}

          {/* Filter Bar + Table */}
          <section className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-slate-50/70 px-4 py-3">
              <div className="flex flex-wrap items-center gap-1.5">
                {(
                  [
                    { id: "ALL", label: `Todas (${result.summary.total_accounts})` },
                    { id: "UNIFICADA", label: `Unificadas (${result.summary.unified_accounts})` },
                    { id: "EXCLUSIVA", label: `Exclusivas (${result.summary.exclusive_accounts})` },
                  ] as const
                ).map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setStatusFilter(tab.id)}
                    className={`rounded-lg px-3 py-1.5 text-xs font-bold transition cursor-pointer ${
                      statusFilter === tab.id
                        ? "bg-indigo-600 text-white shadow-2xs"
                        : "bg-white text-slate-600 border border-slate-200 hover:bg-slate-100"
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}

                {result.groups.length > 1 && (
                  <select
                    value={groupFilter}
                    onChange={(e) => setGroupFilter(e.target.value)}
                    className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700"
                  >
                    <option value="ALL">Todos os grupos</option>
                    {result.groups.map((g) => (
                      <option key={g} value={g}>
                        {g}
                      </option>
                    ))}
                  </select>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => setShowCompaniesCols((v) => !v)}
                  className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition cursor-pointer ${
                    showCompaniesCols
                      ? "border-indigo-200 bg-indigo-50 text-indigo-700"
                      : "border-slate-200 bg-white text-slate-600 hover:bg-slate-100"
                  }`}
                >
                  <Columns className="h-3.5 w-3.5" />
                  Colunas por empresa
                </button>

                <div className="relative">
                  <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
                  <input
                    type="text"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="Buscar cód., classificação ou conta..."
                    className="w-60 rounded-lg border border-slate-200 bg-white py-1.5 pl-8 pr-3 text-xs text-slate-800 placeholder:text-slate-400 focus:border-indigo-400 focus:outline-none"
                  />
                </div>
              </div>
            </div>

            <div className="overflow-x-auto max-h-[600px]">
              <table className="w-full text-left text-xs border-collapse">
                <thead className="sticky top-0 z-10 bg-slate-100 text-[11px] font-bold uppercase tracking-wider text-slate-600 border-b border-slate-200">
                  <tr>
                    <th className="px-3 py-2.5">Classificação</th>
                    <th className="px-3 py-2.5">Cód.</th>
                    <th className="px-3 py-2.5 min-w-[240px]">Descrição da Conta</th>
                    <th className="px-3 py-2.5">Origem</th>
                    <th className="px-3 py-2.5 text-right">Saldo Ant.</th>
                    <th className="px-3 py-2.5 text-right">Débitos</th>
                    <th className="px-3 py-2.5 text-right">Créditos</th>
                    <th className="px-3 py-2.5 text-right bg-indigo-50/70 text-indigo-900">
                      Saldo Consolidado
                    </th>
                    {showCompaniesCols &&
                      result.company_labels.map((lbl) => (
                        <th
                          key={lbl}
                          className="px-3 py-2.5 text-right max-w-[160px] truncate"
                          title={lbl}
                        >
                          {lbl}
                        </th>
                      ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {filteredRows.length === 0 ? (
                    <tr>
                      <td
                        colSpan={8 + (showCompaniesCols ? result.company_labels.length : 0)}
                        className="px-4 py-8 text-center text-slate-500"
                      >
                        Nenhuma conta encontrada com os filtros selecionados.
                      </td>
                    </tr>
                  ) : (
                    filteredRows.map((row, idx) => (
                      <tr
                        key={`${row.classification}-${row.code}-${idx}`}
                        className={
                          row.is_synthetic
                            ? "bg-slate-50/90 font-semibold text-slate-900"
                            : "hover:bg-slate-50/70 text-slate-700"
                        }
                      >
                        <td className="px-3 py-2 font-mono text-[11px] whitespace-nowrap">
                          {row.classification || "—"}
                        </td>
                        <td className="px-3 py-2 font-mono text-[11px] whitespace-nowrap">
                          {row.code || "—"}
                        </td>
                        <td className="px-3 py-2">
                          <div className="leading-snug">{row.description}</div>
                          <div className="text-[10px] text-slate-400">{row.group}</div>
                        </td>
                        <td className="px-3 py-2 whitespace-nowrap">
                          {row.status === "UNIFICADA" ? (
                            <span
                              className="inline-flex items-center rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800"
                              title={row.companies.join(", ")}
                            >
                              Unificada ({row.companies_count})
                            </span>
                          ) : (
                            <span
                              className="inline-flex items-center rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-800 max-w-[160px] truncate"
                              title={row.companies[0]}
                            >
                              {row.companies[0]}
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-2 text-right tabular-nums whitespace-nowrap">
                          {formatMoney(row.initial)}
                        </td>
                        <td className="px-3 py-2 text-right tabular-nums whitespace-nowrap">
                          {formatMoney(row.debit)}
                        </td>
                        <td className="px-3 py-2 text-right tabular-nums whitespace-nowrap">
                          {formatMoney(row.credit)}
                        </td>
                        <td className="px-3 py-2 text-right font-bold tabular-nums whitespace-nowrap bg-indigo-50/40 text-slate-900">
                          {formatMoney(row.balance)}{" "}
                          <span className="text-[10px] font-semibold text-slate-500">
                            {row.nature !== "-" ? row.nature : ""}
                          </span>
                        </td>
                        {showCompaniesCols &&
                          result.company_labels.map((lbl) => {
                            const val = row.by_company[lbl] || 0;
                            return (
                              <td
                                key={lbl}
                                className={`px-3 py-2 text-right tabular-nums whitespace-nowrap ${
                                  val === 0 ? "text-slate-300" : "text-slate-700"
                                }`}
                              >
                                {val === 0 ? "—" : formatMoney(val)}
                              </td>
                            );
                          })}
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
