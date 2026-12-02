"use client";

import React, { useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Building2,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  FileText,
  Layers,
  Loader2,
  Search,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";
import {
  CondominioProcessResult,
  exportCondominioExcel,
  processCondominioReconciliation,
} from "@/lib/api";

interface CondoUploadEntry {
  id: string;
  file: File;
  name: string;
}

interface Props {
  onSwitchToAssociacoes?: () => void;
}

const fmtMoney = (val: string | number) => {
  const n = Number(val || 0);
  return n.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
};

function inferCondoName(filename: string): string {
  const base = filename.replace(/\.[^/.]+$/, "");
  let cleaned = base.replace(/[_\-.]+/g, " ");
  cleaned = cleaned.replace(/\b\d{1,2}\s+\d{4}\b/g, " ");
  cleaned = cleaned.replace(/\b\d{4}\b/g, " ");
  cleaned = cleaned.replace(
    /\b(extratos?|cc|c\s*c|conta|corrente|investimentos?|invest|mensal|bancario|itau|bradesco|santander|bb|banco|do|brasil|condominio|cond|e|de|da|das|dos|jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez|janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\b/gi,
    " "
  );
  cleaned = cleaned.replace(/\b\d+\b/g, " ");
  cleaned = cleaned.replace(/\s+/g, " ").trim();
  if (!cleaned) cleaned = base.replace(/[_\-]+/g, " ").trim() || "Condomínio";
  return cleaned
    .split(" ")
    .map((w) => (w ? w[0].toUpperCase() + w.slice(1).toLowerCase() : ""))
    .join(" ");
}

export default function CondominioReconciliationPanel({ onSwitchToAssociacoes }: Props) {
  const consInputRef = useRef<HTMLInputElement>(null);
  const extInputRef = useRef<HTMLInputElement>(null);

  const [consolidatedFile, setConsolidatedFile] = useState<File | null>(null);
  const [condoEntries, setCondoEntries] = useState<CondoUploadEntry[]>([]);
  const [consDragOver, setConsDragOver] = useState(false);
  const [extDragOver, setExtDragOver] = useState(false);

  const [processing, setProcessing] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const [result, setResult] = useState<CondominioProcessResult | null>(null);
  // activeTab: "RESUMO" | "MISSING_ALL" | `CONDO_${index}`
  const [activeTab, setActiveTab] = useState<string>("RESUMO");
  const [sectionFilter, setSectionFilter] = useState<"ALL" | "FOUND" | "MISSING">("ALL");

  const handleAddExtratoFiles = (fileList: FileList | File[]) => {
    const incoming = Array.from(fileList);
    if (!incoming.length) return;
    setCondoEntries((prev) => {
      const next = [...prev];
      for (const f of incoming) {
        const exists = next.some((e) => e.file.name === f.name && e.file.size === f.size);
        if (!exists) {
          next.push({
            id: `${f.name}-${f.size}-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
            file: f,
            name: inferCondoName(f.name),
          });
        }
      }
      return next;
    });
    setError(null);
  };

  const handleUpdateCondoName = (id: string, newName: string) => {
    setCondoEntries((prev) => prev.map((e) => (e.id === id ? { ...e, name: newName } : e)));
  };

  const handleRemoveCondoEntry = (id: string) => {
    setCondoEntries((prev) => prev.filter((e) => e.id !== id));
  };

  const handleClearAll = () => {
    setConsolidatedFile(null);
    setCondoEntries([]);
    setResult(null);
    setError(null);
    setSuccessMsg(null);
    setActiveTab("RESUMO");
    setSectionFilter("ALL");
  };

  const handleProcess = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!consolidatedFile) {
      setError("Anexe o arquivo de Relatório Consolidado (.xls, .xlsx, .xlsm ou .csv).");
      return;
    }
    if (condoEntries.length === 0) {
      setError("Anexe ao menos um extrato bancário de condomínio (.pdf, .xlsx, .xls ou .csv).");
      return;
    }

    setProcessing(true);
    setError(null);
    setSuccessMsg(null);
    try {
      const res = await processCondominioReconciliation(
        consolidatedFile,
        condoEntries.map((c) => ({ file: c.file, name: c.name }))
      );
      setResult(res);
      setActiveTab(res.condominios.length > 0 ? "CONDO_0" : "RESUMO");
      setSectionFilter("ALL");
      setSuccessMsg(
        `Conciliação concluída! ${res.summary.total_condominios} condomínio(s) analisado(s): ` +
          `${res.summary.total_encontrados} encontrado(s) no consolidado e ` +
          `${res.summary.total_nao_encontrados} não encontrado(s).`
      );
    } catch (err: any) {
      setError(err?.message || "Erro ao processar conciliação de Condomínio.");
    } finally {
      setProcessing(false);
    }
  };

  const handleExportExcel = async () => {
    if (!result) return;
    setExporting(true);
    setError(null);
    try {
      const blob = await exportCondominioExcel(result);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "Condominios_Conciliacao_Por_Abas.xlsx";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err: any) {
      setError(err?.message || "Erro ao exportar planilha Excel.");
    } finally {
      setExporting(false);
    }
  };

  const allMissingRows = result
    ? result.condominios.flatMap((c) =>
        c.nao_encontrados.map((item) => ({
          condoName: c.name,
          ...item,
        }))
      )
    : [];

  const selectedCondoIndex = activeTab.startsWith("CONDO_")
    ? Number(activeTab.replace("CONDO_", ""))
    : -1;
  const selectedCondo =
    result && selectedCondoIndex >= 0 ? result.condominios[selectedCondoIndex] : null;

  return (
    <div className="space-y-6">
      {/* Hidden File Inputs */}
      <input
        ref={consInputRef}
        type="file"
        accept=".xlsx,.xls,.xlsm,.csv"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) {
            setConsolidatedFile(f);
            setError(null);
          }
          e.target.value = "";
        }}
        className="hidden"
      />
      <input
        ref={extInputRef}
        type="file"
        multiple
        accept=".pdf,.xlsx,.xls,.xlsm,.csv"
        onChange={(e) => {
          if (e.target.files) handleAddExtratoFiles(e.target.files);
          e.target.value = "";
        }}
        className="hidden"
      />

      {error && (
        <div className="flex items-start gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-medium text-rose-800">
          <AlertCircle className="h-4 w-4 shrink-0 mt-0.5 text-rose-600" />
          <span className="flex-1">{error}</span>
          <button type="button" onClick={() => setError(null)} className="text-rose-500 hover:text-rose-700">
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      {successMsg && (
        <div className="flex items-start gap-2.5 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-medium text-emerald-800">
          <CheckCircle2 className="h-4 w-4 shrink-0 mt-0.5 text-emerald-600" />
          <span className="flex-1">{successMsg}</span>
          <button type="button" onClick={() => setSuccessMsg(null)} className="text-emerald-500 hover:text-emerald-700">
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      {/* Card de Upload */}
      <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs space-y-5">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 pb-4">
          <div className="flex items-center gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-indigo-50 border border-indigo-200 text-indigo-700 shrink-0">
              <Building2 className="h-5 w-5" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-base font-black text-slate-900 tracking-tight">
                  CONDOMÍNIO — Relatório Consolidado × Extratos por Condomínio
                </h3>
                <span className="rounded-full bg-indigo-100 px-2.5 py-0.5 text-[10px] font-bold text-indigo-800">
                  Separação Automática por Abas
                </span>
              </div>
              <p className="text-xs text-slate-500 mt-0.5">
                Envie o <strong>Relatório Consolidado</strong> e anexe o <strong>extrato bancário de cada condomínio</strong> (PDF, Excel ou CSV). O sistema procura cada movimentação no consolidado, separa por aba o que foi encontrado e aponta o que consta no extrato mas não foi encontrado.
              </p>
            </div>
          </div>

          {onSwitchToAssociacoes && (
            <div className="inline-flex rounded-xl bg-slate-100 p-1 text-xs font-bold shrink-0">
              <button
                type="button"
                onClick={onSwitchToAssociacoes}
                className="rounded-lg px-3 py-1.5 text-slate-600 hover:text-slate-900 transition"
              >
                Consolidar &amp; Transformar
              </button>
              <button
                type="button"
                className="rounded-lg bg-white px-3 py-1.5 text-indigo-700 shadow-xs"
              >
                Condomínio (Consolidado × Extratos)
              </button>
            </div>
          )}
        </div>

        <form onSubmit={handleProcess} className="space-y-5">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            {/* Passo 1: Relatório Consolidado */}
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <label className="text-xs font-extrabold text-slate-800 flex items-center gap-1.5">
                  <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-indigo-600 text-[10px] font-black text-white">
                    1
                  </span>
                  Relatório Consolidado (Excel / CSV)
                </label>
                {consolidatedFile && (
                  <button
                    type="button"
                    onClick={() => setConsolidatedFile(null)}
                    className="text-[11px] font-bold text-rose-600 hover:text-rose-800"
                  >
                    Remover
                  </button>
                )}
              </div>

              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setConsDragOver(true);
                }}
                onDragLeave={() => setConsDragOver(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setConsDragOver(false);
                  const f = e.dataTransfer.files?.[0];
                  if (f) {
                    setConsolidatedFile(f);
                    setError(null);
                  }
                }}
                onClick={() => consInputRef.current?.click()}
                className={`cursor-pointer rounded-xl border-2 border-dashed p-5 text-center transition ${
                  consDragOver
                    ? "border-indigo-500 bg-indigo-50/50 scale-[1.005]"
                    : consolidatedFile
                    ? "border-emerald-300 bg-emerald-50/40"
                    : "border-slate-300 bg-slate-50/50 hover:border-indigo-400"
                }`}
              >
                {consolidatedFile ? (
                  <div className="flex items-center justify-center gap-3 text-left">
                    <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-emerald-100 text-emerald-700 shrink-0">
                      <FileSpreadsheet className="h-5 w-5" />
                    </div>
                    <div className="min-w-0">
                      <p className="text-xs font-extrabold text-slate-900 truncate">
                        {consolidatedFile.name}
                      </p>
                      <p className="text-[11px] text-emerald-700 font-semibold">
                        {(consolidatedFile.size / 1024).toFixed(1)} KB • Clique ou arraste para trocar
                      </p>
                    </div>
                  </div>
                ) : (
                  <div className="space-y-1.5 py-2">
                    <UploadCloud className="h-7 w-7 text-indigo-500 mx-auto" />
                    <p className="text-xs font-bold text-slate-700">
                      Arraste o Relatório Consolidado aqui ou clique para selecionar
                    </p>
                    <p className="text-[11px] text-slate-500">
                      Formatos aceitos: .xls, .xlsx, .xlsm, .csv
                    </p>
                  </div>
                )}
              </div>
            </div>

            {/* Passo 2: Extratos por Condomínio */}
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <label className="text-xs font-extrabold text-slate-800 flex items-center gap-1.5">
                  <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-indigo-600 text-[10px] font-black text-white">
                    2
                  </span>
                  Extratos Bancários por Condomínio ({condoEntries.length})
                </label>
                {condoEntries.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setCondoEntries([])}
                    className="text-[11px] font-bold text-rose-600 hover:text-rose-800"
                  >
                    Limpar extratos
                  </button>
                )}
              </div>

              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setExtDragOver(true);
                }}
                onDragLeave={() => setExtDragOver(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setExtDragOver(false);
                  if (e.dataTransfer.files) handleAddExtratoFiles(e.dataTransfer.files);
                }}
                onClick={() => extInputRef.current?.click()}
                className={`cursor-pointer rounded-xl border-2 border-dashed p-5 text-center transition ${
                  extDragOver
                    ? "border-indigo-500 bg-indigo-50/50 scale-[1.005]"
                    : "border-slate-300 bg-slate-50/50 hover:border-indigo-400"
                }`}
              >
                <div className="space-y-1.5 py-2">
                  <UploadCloud className="h-7 w-7 text-teal-600 mx-auto" />
                  <p className="text-xs font-bold text-slate-700">
                    Arraste os extratos dos condomínios aqui ou clique para adicionar
                  </p>
                  <p className="text-[11px] text-slate-500">
                    Selecione 1 ou vários extratos (PDF Itaú/Santander/OCR, Excel ou CSV)
                  </p>
                </div>
              </div>
            </div>
          </div>

          {/* Lista de Condomínios Anexados (com edição do nome da aba) */}
          {condoEntries.length > 0 && (
            <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-2.5">
              <div className="flex items-center justify-between">
                <p className="text-xs font-extrabold text-slate-700">
                  Condomínios anexados — edite o nome se quiser personalizar a aba:
                </p>
                <span className="text-[11px] text-slate-500 font-semibold">
                  {condoEntries.length} extrato(s)
                </span>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                {condoEntries.map((entry, idx) => (
                  <div
                    key={entry.id}
                    className="flex items-center gap-2.5 rounded-lg border border-slate-200 bg-white px-3 py-2 shadow-2xs"
                  >
                    <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-50 text-indigo-700 shrink-0">
                      <FileText className="h-4 w-4" />
                    </div>
                    <div className="flex-1 min-w-0 space-y-1">
                      <input
                        type="text"
                        value={entry.name}
                        onChange={(e) => handleUpdateCondoName(entry.id, e.target.value)}
                        placeholder={`Condomínio ${idx + 1}`}
                        className="w-full rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs font-bold text-slate-900 focus:border-indigo-500 focus:bg-white focus:outline-none"
                      />
                      <p className="text-[10px] text-slate-500 truncate" title={entry.file.name}>
                        {entry.file.name} ({(entry.file.size / 1024).toFixed(0)} KB)
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => handleRemoveCondoEntry(entry.id)}
                      className="rounded-lg p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600 transition"
                      title="Remover extrato"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Botões de Ação */}
          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            <div className="flex flex-wrap items-center gap-2.5">
              <button
                type="submit"
                disabled={processing || !consolidatedFile || condoEntries.length === 0}
                className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-5 py-2.5 text-xs font-extrabold text-white shadow-sm hover:bg-indigo-700 disabled:opacity-50 disabled:cursor-not-allowed transition"
              >
                {processing ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Procurando movimentações...
                  </>
                ) : (
                  <>
                    <Search className="h-4 w-4" />
                    Procurar no Consolidado e Separar por Abas
                  </>
                )}
              </button>

              {(consolidatedFile || condoEntries.length > 0 || result) && (
                <button
                  type="button"
                  onClick={handleClearAll}
                  disabled={processing}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-xs font-bold text-slate-600 hover:bg-slate-50 transition"
                >
                  <X className="h-3.5 w-3.5" />
                  Limpar
                </button>
              )}
            </div>

            {result && (
              <button
                type="button"
                onClick={handleExportExcel}
                disabled={exporting}
                className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 text-xs font-extrabold text-white shadow-sm hover:bg-emerald-700 disabled:opacity-60 transition"
              >
                {exporting ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Download className="h-4 w-4" />
                )}
                Baixar Excel (Separado por Abas)
              </button>
            )}
          </div>
        </form>
      </div>

      {/* Resultados */}
      {result && (
        <div className="space-y-5">
          {/* KPIs */}
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
              <p className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                Condomínios Analisados
              </p>
              <p className="mt-1 text-2xl font-black text-slate-900">
                {result.summary.total_condominios}
              </p>
              <p className="text-[11px] text-slate-500 mt-0.5">
                {result.summary.total_extrato_rows} lançamentos nos extratos
              </p>
            </div>

            <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-4 shadow-2xs">
              <p className="text-[11px] font-bold uppercase tracking-wider text-emerald-700">
                Encontrados no Consolidado
              </p>
              <p className="mt-1 text-2xl font-black text-emerald-800">
                {result.summary.total_encontrados}
              </p>
              <p className="text-[11px] text-emerald-700 font-semibold mt-0.5">
                {fmtMoney(result.summary.valor_encontrados)} ({result.summary.pct_encontrados}%)
              </p>
            </div>

            <div className="rounded-xl border border-rose-200 bg-rose-50/50 p-4 shadow-2xs">
              <p className="text-[11px] font-bold uppercase tracking-wider text-rose-700">
                Não Encontrados (Só no Extrato)
              </p>
              <p className="mt-1 text-2xl font-black text-rose-800">
                {result.summary.total_nao_encontrados}
              </p>
              <p className="text-[11px] text-rose-700 font-semibold mt-0.5">
                {fmtMoney(result.summary.valor_nao_encontrados)}
              </p>
            </div>

            <div className="rounded-xl border border-indigo-200 bg-indigo-50/40 p-4 shadow-2xs">
              <p className="text-[11px] font-bold uppercase tracking-wider text-indigo-700">
                Base Consolidada Lida
              </p>
              <p className="mt-1 text-2xl font-black text-indigo-900">
                {result.consolidated_total_rows}
              </p>
              <p className="text-[11px] text-indigo-700 truncate mt-0.5" title={result.consolidated_filename}>
                {result.consolidated_filename}
              </p>
            </div>
          </div>

          {/* Barra de Abas por Condomínio */}
          <div className="rounded-2xl border border-slate-200 bg-white shadow-xs overflow-hidden">
            <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-200 bg-slate-50 px-4 py-3">
              <button
                type="button"
                onClick={() => setActiveTab("RESUMO")}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-extrabold transition ${
                  activeTab === "RESUMO"
                    ? "bg-indigo-600 text-white shadow-xs"
                    : "bg-white text-slate-700 border border-slate-200 hover:bg-slate-100"
                }`}
              >
                <Layers className="h-3.5 w-3.5" />
                Resumo Geral
              </button>

              {result.condominios.map((c, idx) => {
                const key = `CONDO_${idx}`;
                const isAct = activeTab === key;
                return (
                  <button
                    key={key}
                    type="button"
                    onClick={() => {
                      setActiveTab(key);
                      setSectionFilter("ALL");
                    }}
                    className={`inline-flex items-center gap-2 rounded-lg px-3 py-1.5 text-xs font-extrabold transition ${
                      isAct
                        ? "bg-indigo-600 text-white shadow-xs"
                        : "bg-white text-slate-700 border border-slate-200 hover:bg-slate-100"
                    }`}
                  >
                    <Building2 className="h-3.5 w-3.5" />
                    <span>{c.name}</span>
                    <span
                      className={`rounded-full px-1.5 py-0.2 text-[10px] font-black ${
                        isAct
                          ? "bg-white/20 text-white"
                          : "bg-emerald-100 text-emerald-800"
                      }`}
                    >
                      {c.summary.encontrados_count}✓
                    </span>
                    {c.summary.nao_encontrados_count > 0 && (
                      <span
                        className={`rounded-full px-1.5 py-0.2 text-[10px] font-black ${
                          isAct
                            ? "bg-rose-400/30 text-white"
                            : "bg-rose-100 text-rose-800"
                        }`}
                      >
                        {c.summary.nao_encontrados_count}!
                      </span>
                    )}
                  </button>
                );
              })}

              <button
                type="button"
                onClick={() => setActiveTab("MISSING_ALL")}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-extrabold transition ml-auto ${
                  activeTab === "MISSING_ALL"
                    ? "bg-rose-600 text-white shadow-xs"
                    : "bg-rose-50 text-rose-700 border border-rose-200 hover:bg-rose-100"
                }`}
              >
                <AlertTriangle className="h-3.5 w-3.5" />
                Não Encontrados ({allMissingRows.length})
              </button>
            </div>

            {/* ABA: RESUMO GERAL */}
            {activeTab === "RESUMO" && (
              <div className="p-5 overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-200 text-[11px] uppercase tracking-wider text-slate-500">
                      <th className="py-2.5 pr-3 font-extrabold">Condomínio</th>
                      <th className="py-2.5 px-3 font-extrabold">Extrato</th>
                      <th className="py-2.5 px-3 text-center font-extrabold">Lançamentos</th>
                      <th className="py-2.5 px-3 text-center font-extrabold text-emerald-700">Encontrados</th>
                      <th className="py-2.5 px-3 text-center font-extrabold text-rose-700">Não Encontrados</th>
                      <th className="py-2.5 px-3 text-right font-extrabold">Valor Encontrado</th>
                      <th className="py-2.5 pl-3 text-right font-extrabold">Valor Não Encontrado</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {result.condominios.map((c, idx) => (
                      <tr
                        key={c.name}
                        onClick={() => setActiveTab(`CONDO_${idx}`)}
                        className="cursor-pointer hover:bg-indigo-50/40 transition"
                      >
                        <td className="py-3 pr-3 font-extrabold text-indigo-700">{c.name}</td>
                        <td className="py-3 px-3 text-slate-500 max-w-[260px] truncate" title={c.filename}>
                          {c.filename}
                        </td>
                        <td className="py-3 px-3 text-center font-bold text-slate-800">
                          {c.summary.total_extrato}
                        </td>
                        <td className="py-3 px-3 text-center">
                          <span className="inline-flex items-center rounded-full bg-emerald-100 px-2.5 py-0.5 text-[11px] font-extrabold text-emerald-800">
                            {c.summary.encontrados_count} ({c.summary.pct_encontrados}%)
                          </span>
                        </td>
                        <td className="py-3 px-3 text-center">
                          <span
                            className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-extrabold ${
                              c.summary.nao_encontrados_count > 0
                                ? "bg-rose-100 text-rose-800"
                                : "bg-emerald-100 text-emerald-800"
                            }`}
                          >
                            {c.summary.nao_encontrados_count}
                          </span>
                        </td>
                        <td className="py-3 px-3 text-right font-mono font-bold text-emerald-700">
                          {fmtMoney(c.summary.valor_encontrados)}
                        </td>
                        <td className="py-3 pl-3 text-right font-mono font-bold text-rose-700">
                          {fmtMoney(c.summary.valor_nao_encontrados)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {/* ABA: CONDOMÍNIO ESPECÍFICO */}
            {selectedCondo && (
              <div className="p-5 space-y-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h4 className="text-sm font-black text-slate-900">
                      {selectedCondo.name}
                    </h4>
                    <p className="text-[11px] text-slate-500">
                      Extrato: <strong>{selectedCondo.filename}</strong> •{" "}
                      {selectedCondo.summary.total_extrato} lançamento(s) •{" "}
                      <span className="text-emerald-700 font-bold">
                        {selectedCondo.summary.encontrados_count} encontrado(s)
                      </span>{" "}
                      •{" "}
                      <span className="text-rose-700 font-bold">
                        {selectedCondo.summary.nao_encontrados_count} não encontrado(s)
                      </span>
                    </p>
                  </div>

                  <div className="inline-flex rounded-lg bg-slate-100 p-0.5 text-[11px] font-bold">
                    <button
                      type="button"
                      onClick={() => setSectionFilter("ALL")}
                      className={`rounded-md px-2.5 py-1 transition ${
                        sectionFilter === "ALL" ? "bg-white text-slate-900 shadow-2xs" : "text-slate-600"
                      }`}
                    >
                      Todos ({selectedCondo.summary.total_extrato})
                    </button>
                    <button
                      type="button"
                      onClick={() => setSectionFilter("FOUND")}
                      className={`rounded-md px-2.5 py-1 transition ${
                        sectionFilter === "FOUND" ? "bg-white text-emerald-700 shadow-2xs" : "text-slate-600"
                      }`}
                    >
                      Encontrados ({selectedCondo.summary.encontrados_count})
                    </button>
                    <button
                      type="button"
                      onClick={() => setSectionFilter("MISSING")}
                      className={`rounded-md px-2.5 py-1 transition ${
                        sectionFilter === "MISSING" ? "bg-white text-rose-700 shadow-2xs" : "text-slate-600"
                      }`}
                    >
                      Não Encontrados ({selectedCondo.summary.nao_encontrados_count})
                    </button>
                  </div>
                </div>

                {/* Seção 1: Encontrados */}
                {(sectionFilter === "ALL" || sectionFilter === "FOUND") && (
                  <div className="rounded-xl border border-emerald-200 overflow-hidden">
                    <div className="bg-emerald-50 px-4 py-2.5 border-b border-emerald-200 flex items-center justify-between">
                      <span className="text-xs font-extrabold text-emerald-900 flex items-center gap-1.5">
                        <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                        Encontrados no Relatório Consolidado ({selectedCondo.encontrados.length})
                      </span>
                      <span className="text-xs font-mono font-extrabold text-emerald-800">
                        {fmtMoney(selectedCondo.summary.valor_encontrados)}
                      </span>
                    </div>
                    {selectedCondo.encontrados.length > 0 ? (
                      <div className="overflow-x-auto">
                        <table className="w-full text-left text-xs">
                          <thead className="bg-slate-50 border-b border-slate-200 text-[11px] text-slate-500 uppercase">
                            <tr>
                              <th className="py-2 px-3 font-extrabold">Data Extrato</th>
                              <th className="py-2 px-3 font-extrabold">Histórico no Extrato</th>
                              <th className="py-2 px-3 text-right font-extrabold">Valor</th>
                              <th className="py-2 px-3 font-extrabold">Vínculo</th>
                              <th className="py-2 px-3 font-extrabold">Data Consol.</th>
                              <th className="py-2 px-3 font-extrabold">Histórico no Consolidado</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-emerald-100 bg-white">
                            {selectedCondo.encontrados.map((row, idx) => (
                              <tr key={idx} className="hover:bg-emerald-50/40">
                                <td className="py-2.5 px-3 font-mono font-bold text-slate-700 whitespace-nowrap">
                                  {row.date_br}
                                </td>
                                <td className="py-2.5 px-3 font-semibold text-slate-900">
                                  {row.extrato_history}
                                </td>
                                <td
                                  className={`py-2.5 px-3 text-right font-mono font-extrabold whitespace-nowrap ${
                                    row.amount < 0 ? "text-rose-700" : "text-emerald-700"
                                  }`}
                                >
                                  {fmtMoney(row.amount)}
                                </td>
                                <td className="py-2.5 px-3 whitespace-nowrap">
                                  <span className="inline-flex rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-extrabold text-emerald-800">
                                    {row.match_type}
                                  </span>
                                </td>
                                <td className="py-2.5 px-3 font-mono text-slate-600 whitespace-nowrap">
                                  {row.consolidated_date_br}
                                </td>
                                <td className="py-2.5 px-3 text-slate-600 max-w-[380px]">
                                  <p className="line-clamp-2" title={row.consolidated_history}>
                                    {row.consolidated_history}
                                  </p>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    ) : (
                      <p className="p-4 text-xs text-slate-500">
                        Nenhum lançamento deste extrato foi encontrado no relatório consolidado.
                      </p>
                    )}
                  </div>
                )}

                {/* Seção 2: Não Encontrados */}
                {(sectionFilter === "ALL" || sectionFilter === "MISSING") && (
                  <div className="rounded-xl border border-rose-200 overflow-hidden">
                    <div className="bg-rose-50 px-4 py-2.5 border-b border-rose-200 flex items-center justify-between">
                      <span className="text-xs font-extrabold text-rose-900 flex items-center gap-1.5">
                        <AlertTriangle className="h-4 w-4 text-rose-600" />
                        Não Encontrados no Consolidado — Constam apenas no Extrato ({selectedCondo.nao_encontrados.length})
                      </span>
                      <span className="text-xs font-mono font-extrabold text-rose-800">
                        {fmtMoney(selectedCondo.summary.valor_nao_encontrados)}
                      </span>
                    </div>
                    {selectedCondo.nao_encontrados.length > 0 ? (
                      <div className="overflow-x-auto">
                        <table className="w-full text-left text-xs">
                          <thead className="bg-slate-50 border-b border-slate-200 text-[11px] text-slate-500 uppercase">
                            <tr>
                              <th className="py-2 px-3 font-extrabold">Data Extrato</th>
                              <th className="py-2 px-3 font-extrabold">Histórico no Extrato</th>
                              <th className="py-2 px-3 text-right font-extrabold">Valor</th>
                              <th className="py-2 px-3 font-extrabold">Status</th>
                              <th className="py-2 px-3 font-extrabold">Observação</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-rose-100 bg-white">
                            {selectedCondo.nao_encontrados.map((row, idx) => (
                              <tr key={idx} className="hover:bg-rose-50/40">
                                <td className="py-2.5 px-3 font-mono font-bold text-slate-700 whitespace-nowrap">
                                  {row.date_br}
                                </td>
                                <td className="py-2.5 px-3 font-semibold text-slate-900">
                                  {row.extrato_history}
                                </td>
                                <td
                                  className={`py-2.5 px-3 text-right font-mono font-extrabold whitespace-nowrap ${
                                    row.amount < 0 ? "text-rose-700" : "text-emerald-700"
                                  }`}
                                >
                                  {fmtMoney(row.amount)}
                                </td>
                                <td className="py-2.5 px-3 whitespace-nowrap">
                                  <span className="inline-flex rounded-full bg-rose-100 px-2 py-0.5 text-[10px] font-extrabold text-rose-800">
                                    Não encontrado
                                  </span>
                                </td>
                                <td className="py-2.5 px-3 text-amber-800 font-medium">
                                  {row.observation || "—"}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    ) : (
                      <p className="p-4 text-xs font-bold text-emerald-700">
                        Todos os lançamentos deste extrato foram encontrados no relatório consolidado!
                      </p>
                    )}
                  </div>
                )}
              </div>
            )}

            {/* ABA: NÃO ENCONTRADOS (TODOS) */}
            {activeTab === "MISSING_ALL" && (
              <div className="p-5 overflow-x-auto">
                {allMissingRows.length > 0 ? (
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 text-[11px] uppercase tracking-wider text-slate-500">
                        <th className="py-2.5 pr-3 font-extrabold">Condomínio</th>
                        <th className="py-2.5 px-3 font-extrabold">Data Extrato</th>
                        <th className="py-2.5 px-3 font-extrabold">Histórico no Extrato</th>
                        <th className="py-2.5 px-3 text-right font-extrabold">Valor</th>
                        <th className="py-2.5 pl-3 font-extrabold">Observação</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-rose-100">
                      {allMissingRows.map((row, idx) => (
                        <tr key={idx} className="hover:bg-rose-50/40">
                          <td className="py-2.5 pr-3 font-extrabold text-indigo-700 whitespace-nowrap">
                            {row.condoName}
                          </td>
                          <td className="py-2.5 px-3 font-mono font-bold text-slate-700 whitespace-nowrap">
                            {row.date_br}
                          </td>
                          <td className="py-2.5 px-3 font-semibold text-slate-900">
                            {row.extrato_history}
                          </td>
                          <td
                            className={`py-2.5 px-3 text-right font-mono font-extrabold whitespace-nowrap ${
                              row.amount < 0 ? "text-rose-700" : "text-emerald-700"
                            }`}
                          >
                            {fmtMoney(row.amount)}
                          </td>
                          <td className="py-2.5 pl-3 text-amber-800 font-medium">
                            {row.observation || "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <p className="text-xs font-bold text-emerald-700">
                    Nenhum lançamento pendente — 100% dos extratos foram encontrados no relatório consolidado!
                  </p>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
