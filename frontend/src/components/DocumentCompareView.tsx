"use client";

import React, { useMemo, useState } from "react";
import {
  FileSpreadsheet,
  UploadCloud,
  CheckCircle2,
  AlertTriangle,
  Download,
  Loader2,
  RotateCcw,
  Search,
  GitCompare,
  ArrowLeft,
} from "lucide-react";
import {
  compareDocuments,
  exportCompareDocumentsExcel,
  type DocCompareResult,
} from "@/lib/api";

interface Props {
  onBack?: () => void;
}

const fmtMoney = (v: number) =>
  Number(v || 0).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });

export default function DocumentCompareView({ onBack }: Props) {
  const [preset, setPreset] = useState("folha_x_razao_salarios");
  const [fileA, setFileA] = useState<File | null>(null);
  const [fileB, setFileB] = useState<File | null>(null);
  const [dragZone, setDragZone] = useState<"A" | "B" | null>(null);
  const [busy, setBusy] = useState(false);
  const [exportBusy, setExportBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<DocCompareResult | null>(null);

  const [compFilter, setCompFilter] = useState("ALL");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [search, setSearch] = useState("");

  const handleCompare = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    if (!fileA || !fileB) {
      setError("Anexe os dois documentos antes de iniciar o comparativo.");
      return;
    }
    setBusy(true);
    try {
      const res = await compareDocuments(fileA, fileB, preset);
      setResult(res);
      setCompFilter("ALL");
      setStatusFilter(res.summary.total_divergencias > 0 ? "DIVERGENCIAS" : "ALL");
      setSearch("");
    } catch (err: any) {
      setError(err?.message || "Erro ao comparar os documentos.");
    } finally {
      setBusy(false);
    }
  };

  const handleExport = async () => {
    if (!result) return;
    setExportBusy(true);
    setError("");
    try {
      const blob = await exportCompareDocumentsExcel(result);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "Comparativo_Folha_x_Razao_Salarios.xlsx";
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
    } catch (err: any) {
      setError(err?.message || "Erro ao exportar Excel do comparativo.");
    } finally {
      setExportBusy(false);
    }
  };

  const handleClear = () => {
    setFileA(null);
    setFileB(null);
    setResult(null);
    setError("");
    setCompFilter("ALL");
    setStatusFilter("ALL");
    setSearch("");
  };

  const filteredRows = useMemo(() => {
    if (!result) return [];
    const q = search.trim().toLowerCase();
    return result.rows.filter((r) => {
      if (compFilter !== "ALL" && r.competence !== compFilter) return false;
      if (statusFilter === "DIVERGENCIAS" && r.status === "CONCILIADO") return false;
      if (statusFilter !== "ALL" && statusFilter !== "DIVERGENCIAS" && r.status !== statusFilter) {
        return false;
      }
      if (q) {
        const hay = `${r.employee_folha} ${r.employee_razao} ${r.history_razao} ${r.competence} ${r.valor_folha} ${r.valor_razao}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [result, compFilter, statusFilter, search]);

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            {onBack && (
              <button
                type="button"
                onClick={onBack}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-100 transition cursor-pointer"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                <span>Voltar</span>
              </button>
            )}
            <div className="w-10 h-10 rounded-xl bg-indigo-100 text-indigo-700 flex items-center justify-center shrink-0">
              <GitCompare className="w-5 h-5" />
            </div>
            <div>
              <h2 className="text-base sm:text-lg font-extrabold text-slate-900">
                Comparativo entre Documentos
              </h2>
              <p className="text-xs text-slate-500">
                Anexe dois documentos distintos para conciliação cruzada automática e identificação de divergências.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <label className="text-xs font-semibold text-slate-600">
              Tipo de comparativo:
              <select
                value={preset}
                onChange={(e) => setPreset(e.target.value)}
                className="ml-2 rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-xs font-bold text-slate-800"
              >
                <option value="folha_x_razao_salarios">
                  Folha Líquidos × Razão Conta Salários
                </option>
              </select>
            </label>
          </div>
        </div>

        {/* Upload Form */}
        <form onSubmit={handleCompare} className="space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {/* Document A */}
            <label
              onDragOver={(e) => {
                e.preventDefault();
                setDragZone("A");
              }}
              onDragLeave={() => setDragZone(null)}
              onDrop={(e) => {
                e.preventDefault();
                setDragZone(null);
                const f = e.dataTransfer.files?.[0];
                if (f) setFileA(f);
              }}
              className={`relative block rounded-2xl border-2 border-dashed p-5 text-center transition cursor-pointer ${
                dragZone === "A"
                  ? "border-blue-500 bg-blue-50/80"
                  : fileA
                    ? "border-emerald-300 bg-emerald-50/40"
                    : "border-slate-300 bg-slate-50/60 hover:border-blue-400"
              }`}
            >
              <input
                type="file"
                accept=".xls,.xlsx,.xlsm,.csv"
                disabled={busy}
                onChange={(e) => {
                  const f = e.target.files?.[0] || null;
                  if (f) setFileA(f);
                  e.target.value = "";
                }}
                className="hidden"
              />
              <span className="inline-flex items-center rounded-full bg-indigo-100 text-indigo-800 px-2.5 py-0.5 text-[10px] font-bold mb-2">
                Documento 1
              </span>
              <FileSpreadsheet className="w-8 h-8 mx-auto text-indigo-600 mb-2" />
              <p className="text-xs font-bold text-slate-800 break-all">
                {fileA ? fileA.name : "Relatório de Líquidos da Folha (.xls, .xlsx, .csv)"}
              </p>
              <p className="text-[11px] text-slate-500 mt-1">
                {fileA ? "Clique ou arraste para trocar" : "Clique para selecionar ou arraste o arquivo aqui"}
              </p>
            </label>

            {/* Document B */}
            <label
              onDragOver={(e) => {
                e.preventDefault();
                setDragZone("B");
              }}
              onDragLeave={() => setDragZone(null)}
              onDrop={(e) => {
                e.preventDefault();
                setDragZone(null);
                const f = e.dataTransfer.files?.[0];
                if (f) setFileB(f);
              }}
              className={`relative block rounded-2xl border-2 border-dashed p-5 text-center transition cursor-pointer ${
                dragZone === "B"
                  ? "border-blue-500 bg-blue-50/80"
                  : fileB
                    ? "border-emerald-300 bg-emerald-50/40"
                    : "border-slate-300 bg-slate-50/60 hover:border-blue-400"
              }`}
            >
              <input
                type="file"
                accept=".xls,.xlsx,.xlsm,.csv"
                disabled={busy}
                onChange={(e) => {
                  const f = e.target.files?.[0] || null;
                  if (f) setFileB(f);
                  e.target.value = "";
                }}
                className="hidden"
              />
              <span className="inline-flex items-center rounded-full bg-blue-100 text-blue-800 px-2.5 py-0.5 text-[10px] font-bold mb-2">
                Documento 2
              </span>
              <UploadCloud className="w-8 h-8 mx-auto text-blue-600 mb-2" />
              <p className="text-xs font-bold text-slate-800 break-all">
                {fileB ? fileB.name : "Razão da Conta Salários (.xls, .xlsx, .csv)"}
              </p>
              <p className="text-[11px] text-slate-500 mt-1">
                {fileB ? "Clique ou arraste para trocar" : "Clique para selecionar ou arraste o arquivo aqui"}
              </p>
            </label>
          </div>

          {error && (
            <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-3.5 text-xs text-rose-800 font-medium">
              {error}
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="submit"
                disabled={busy || !fileA || !fileB}
                className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white px-5 py-2.5 text-xs font-bold shadow-sm disabled:opacity-50 transition cursor-pointer"
              >
                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <GitCompare className="h-4 w-4" />}
                <span>{busy ? "Comparando documentos..." : "Conciliar Documentos"}</span>
              </button>

              {(fileA || fileB || result) && (
                <button
                  type="button"
                  onClick={handleClear}
                  disabled={busy}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs font-semibold text-slate-600 hover:bg-slate-100 transition cursor-pointer"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  <span>Limpar</span>
                </button>
              )}
            </div>

            {result && (
              <button
                type="button"
                onClick={handleExport}
                disabled={exportBusy}
                className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white px-4 py-2.5 text-xs font-bold shadow-sm disabled:opacity-50 transition cursor-pointer"
              >
                {exportBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
                <span>Exportar Comparativo (.xlsx)</span>
              </button>
            )}
          </div>
        </form>
      </div>

      {/* Results */}
      {result && (
        <div className="space-y-4">
          {/* KPIs */}
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <p className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                Total Folha ({result.summary.folha_count})
              </p>
              <p className="mt-1 text-base font-black font-mono text-slate-900">
                {fmtMoney(result.summary.folha_total)}
              </p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <p className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                Total Razão ({result.summary.razao_count})
              </p>
              <p className="mt-1 text-base font-black font-mono text-slate-900">
                {fmtMoney(result.summary.razao_total)}
              </p>
            </div>
            <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-4">
              <p className="text-[11px] font-bold uppercase tracking-wider text-emerald-700">
                Conciliados
              </p>
              <p className="mt-1 text-base font-black font-mono text-emerald-800">
                {result.summary.conciliados}
              </p>
            </div>
            <div className="rounded-xl border border-rose-200 bg-rose-50/50 p-4">
              <p className="text-[11px] font-bold uppercase tracking-wider text-rose-700">
                Divergências
              </p>
              <p className="mt-1 text-base font-black font-mono text-rose-800">
                {result.summary.total_divergencias}
              </p>
            </div>
            <div className="rounded-xl border border-amber-200 bg-amber-50/50 p-4">
              <p className="text-[11px] font-bold uppercase tracking-wider text-amber-800">
                Diferença Líquida
              </p>
              <p className="mt-1 text-base font-black font-mono text-amber-900">
                {fmtMoney(result.summary.diferenca_total)}
              </p>
            </div>
          </div>

          {/* Resumo por Competência */}
          <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-3">
            <h3 className="text-xs font-extrabold uppercase tracking-wider text-slate-600">
              Resumo por Competência (clique na linha para filtrar)
            </h3>
            <div className="overflow-x-auto rounded-xl border border-slate-200">
              <table className="w-full text-xs">
                <thead className="bg-slate-50 text-slate-600 font-bold border-b border-slate-200">
                  <tr>
                    <th className="p-2.5 text-left">Competência</th>
                    <th className="p-2.5 text-center">Mês Pagto</th>
                    <th className="p-2.5 text-right">Total Folha</th>
                    <th className="p-2.5 text-right">Total Razão</th>
                    <th className="p-2.5 text-right">Diferença</th>
                    <th className="p-2.5 text-center">Conciliados</th>
                    <th className="p-2.5 text-center">Só Folha</th>
                    <th className="p-2.5 text-center">Só Razão</th>
                    <th className="p-2.5 text-center">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {result.competences.map((c) => {
                    const active = compFilter === c.competence;
                    return (
                      <tr
                        key={c.competence}
                        onClick={() => setCompFilter(active ? "ALL" : c.competence)}
                        className={`cursor-pointer transition-colors ${
                          active ? "bg-indigo-50" : "hover:bg-slate-50"
                        }`}
                      >
                        <td className="p-2.5 font-bold text-slate-900">{c.competence}</td>
                        <td className="p-2.5 text-center text-slate-600">{c.payment_month}</td>
                        <td className="p-2.5 text-right font-mono">{fmtMoney(c.folha_total)}</td>
                        <td className="p-2.5 text-right font-mono">{fmtMoney(c.razao_total)}</td>
                        <td className="p-2.5 text-right font-mono font-bold text-slate-800">
                          {fmtMoney(c.diferenca)}
                        </td>
                        <td className="p-2.5 text-center font-bold text-emerald-700">{c.conciliados}</td>
                        <td className="p-2.5 text-center font-bold text-amber-700">{c.so_folha}</td>
                        <td className="p-2.5 text-center font-bold text-rose-700">{c.so_razao}</td>
                        <td className="p-2.5 text-center">
                          <span
                            className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[10px] font-bold ${
                              c.status === "OK"
                                ? "bg-emerald-100 text-emerald-800"
                                : "bg-rose-100 text-rose-800"
                            }`}
                          >
                            {c.status === "OK" ? (
                              <CheckCircle2 className="h-3 w-3" />
                            ) : (
                              <AlertTriangle className="h-3 w-3" />
                            )}
                            {c.status}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          {/* Detalhamento */}
          <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-1.5">
                {[
                  { id: "ALL", label: `Todos (${result.rows.length})` },
                  { id: "DIVERGENCIAS", label: `Divergências (${result.summary.total_divergencias})` },
                  { id: "CONCILIADO", label: `Conciliados (${result.summary.conciliados})` },
                  { id: "SO_DOC_A", label: `Só na Folha (${result.summary.so_doc_a})` },
                  { id: "SO_DOC_B", label: `Só no Razão (${result.summary.so_doc_b})` },
                ].map((pill) => (
                  <button
                    key={pill.id}
                    type="button"
                    onClick={() => setStatusFilter(pill.id)}
                    className={`rounded-full px-3 py-1.5 text-xs font-bold transition cursor-pointer ${
                      statusFilter === pill.id
                        ? "bg-slate-900 text-white"
                        : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                    }`}
                  >
                    {pill.label}
                  </button>
                ))}
              </div>

              <div className="flex items-center gap-2">
                {compFilter !== "ALL" && (
                  <button
                    type="button"
                    onClick={() => setCompFilter("ALL")}
                    className="rounded-lg bg-indigo-100 text-indigo-800 px-2.5 py-1.5 text-xs font-bold cursor-pointer"
                  >
                    Competência: {compFilter} ×
                  </button>
                )}
                <div className="flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5">
                  <Search className="h-3.5 w-3.5 text-slate-400" />
                  <input
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="Buscar empregado ou valor..."
                    className="bg-transparent text-xs outline-none w-48"
                  />
                </div>
              </div>
            </div>

            <div className="overflow-auto max-h-[60vh] rounded-xl border border-slate-200">
              <table className="w-full text-xs">
                <thead className="sticky top-0 z-10 bg-slate-50 text-slate-600 font-bold border-b border-slate-200">
                  <tr>
                    <th className="p-2.5 text-center whitespace-nowrap">Comp.</th>
                    <th className="p-2.5 text-center whitespace-nowrap">Status</th>
                    <th className="p-2.5 text-left">Empregado (Folha)</th>
                    <th className="p-2.5 text-left">Empregado (Razão)</th>
                    <th className="p-2.5 text-center whitespace-nowrap">Data Pagto</th>
                    <th className="p-2.5 text-right whitespace-nowrap">Valor Folha</th>
                    <th className="p-2.5 text-right whitespace-nowrap">Valor Razão</th>
                    <th className="p-2.5 text-right whitespace-nowrap">Diferença</th>
                    <th className="p-2.5 text-left">Observação</th>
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
                    filteredRows.map((r, idx) => (
                      <tr key={idx} className="hover:bg-slate-50/80 transition-colors">
                        <td className="p-2.5 text-center font-mono text-slate-600 whitespace-nowrap">
                          {r.competence}
                        </td>
                        <td className="p-2.5 text-center whitespace-nowrap">
                          <span
                            className={`inline-block rounded-full px-2.5 py-0.5 text-[10px] font-bold ${
                              r.status === "CONCILIADO"
                                ? "bg-emerald-100 text-emerald-800"
                                : r.status === "DIVERGENCIA_VALOR"
                                  ? "bg-amber-100 text-amber-800"
                                  : r.status === "SO_DOC_A"
                                    ? "bg-orange-100 text-orange-800"
                                    : "bg-rose-100 text-rose-800"
                            }`}
                          >
                            {r.status === "CONCILIADO"
                              ? "Conciliado"
                              : r.status === "DIVERGENCIA_VALOR"
                                ? "Div. Valor"
                                : r.status === "SO_DOC_A"
                                  ? "Só na Folha"
                                  : "Só no Razão"}
                          </span>
                        </td>
                        <td className="p-2.5 max-w-[220px] truncate text-slate-800 font-medium" title={r.employee_folha}>
                          {r.employee_folha || "—"}
                        </td>
                        <td className="p-2.5 max-w-[200px] truncate text-slate-700" title={r.history_razao || r.employee_razao}>
                          {r.employee_razao || "—"}
                        </td>
                        <td className="p-2.5 text-center font-mono text-slate-600 whitespace-nowrap">
                          {r.date_razao || "—"}
                        </td>
                        <td className="p-2.5 text-right font-mono text-slate-800 whitespace-nowrap">
                          {r.valor_folha ? fmtMoney(r.valor_folha) : "—"}
                        </td>
                        <td className="p-2.5 text-right font-mono text-slate-800 whitespace-nowrap">
                          {r.valor_razao ? fmtMoney(r.valor_razao) : "—"}
                        </td>
                        <td
                          className={`p-2.5 text-right font-mono font-bold whitespace-nowrap ${
                            r.diferenca === 0 ? "text-emerald-700" : "text-rose-700"
                          }`}
                        >
                          {fmtMoney(r.diferenca)}
                        </td>
                        <td className="p-2.5 text-slate-600 max-w-[240px] truncate" title={r.observacao}>
                          {r.observacao}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
