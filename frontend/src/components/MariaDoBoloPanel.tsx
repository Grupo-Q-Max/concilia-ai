"use client";

import React, { useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Building2,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  FileSpreadsheet,
  FileText,
  Loader2,
  Search,
  ShieldCheck,
  UploadCloud,
  X,
} from "lucide-react";
import {
  AccountingMappingRule,
  MariaDoBoloProcessResult,
  exportMariaDoBoloExcel,
  processMariaDoBoloPdf,
  saveCompanyRun,
} from "@/lib/api";
import CompanyExtrasBar from "./CompanyExtrasBar";

const fmtMoney = (val: string | number | null | undefined) => {
  if (val === null || val === undefined) return "—";
  const n = Number(val || 0);
  return n.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
};

export default function MariaDoBoloPanel() {
  const pdfInputRef = useRef<HTMLInputElement>(null);
  const extInputRef = useRef<HTMLInputElement>(null);

  const [pdfFile, setPdfFile] = useState<File | null>(null);
  const [extratoFile, setExtratoFile] = useState<File | null>(null);
  const [pdfDragOver, setPdfDragOver] = useState(false);
  const [extDragOver, setExtDragOver] = useState(false);

  const [busy, setBusy] = useState(false);
  const [exportBusy, setExportBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const [result, setResult] = useState<MariaDoBoloProcessResult | null>(null);
  const [activeRunId, setActiveRunId] = useState<string>("");
  const [runsRefresh, setRunsRefresh] = useState(0);
  const [mappingRules, setMappingRules] = useState<AccountingMappingRule[]>([]);
  const [subTab, setSubTab] = useState<"movimentacao" | "conferencia">("movimentacao");
  const [originFilter, setOriginFilter] = useState<"ALL" | "RECEBIMENTO" | "PAGAMENTO">("ALL");
  const [search, setSearch] = useState("");
  const [onlyDiff, setOnlyDiff] = useState(false);
  const [expandedDate, setExpandedDate] = useState<string | null>(null);

  const runProcess = async (targetPdf: File, targetExt?: File | null) => {
    setBusy(true);
    setError(null);
    setSuccessMsg(null);
    try {
      const res = await processMariaDoBoloPdf(targetPdf, targetExt ?? null);
      setResult(res);
      setSubTab(res.has_extrato ? "conferencia" : "movimentacao");
      setExpandedDate(null);
      try {
        const saved = await saveCompanyRun({
          id: activeRunId || undefined,
          company_key: "MARIA_DO_BOLO",
          title: `${res.pdf_filename}${res.periodo ? ` (${res.periodo})` : ""}`,
          summary_text: `${res.summary.total_rows} lançamentos`,
          payload: res,
        });
        setActiveRunId(saved.id);
        setRunsRefresh((n) => n + 1);
      } catch {
        // non-blocking
      }
      if (res.has_extrato && res.conferencia_summary) {
        setSuccessMsg(
          `Conferência concluída! ${res.summary.total_rows} lançamentos da Maria do Bolo conferidos contra ${res.conferencia_summary.extrato_rows_count} do extrato (${res.conferencia_summary.days_ok} dia(s) OK, ${res.conferencia_summary.days_divergent} divergente(s)).`
        );
      } else {
        setSuccessMsg(
          `PDF convertido com sucesso! ${res.summary.total_rows} lançamentos (${res.summary.count_recebimentos} recebimentos e ${res.summary.count_pagamentos} pagamentos).`
        );
      }
    } catch (err: any) {
      setError(err?.message || "Erro ao processar arquivo da Maria do Bolo.");
    } finally {
      setBusy(false);
    }
  };

  const handleSubmitStep1 = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pdfFile) {
      setError("Anexe o arquivo PDF (Extrato de Movimentação - Sintético) da Maria do Bolo.");
      return;
    }
    await runProcess(pdfFile, extratoFile);
  };

  const handleRunConferencia = async () => {
    if (!pdfFile) {
      setError("Anexe primeiro o PDF da Maria do Bolo.");
      return;
    }
    if (!extratoFile) {
      setError("Anexe o arquivo de Extrato Bancário (PDF, Excel ou CSV) para realizar a conferência.");
      return;
    }
    await runProcess(pdfFile, extratoFile);
  };

  const handleExportExcel = async () => {
    if (!result) return;
    setExportBusy(true);
    setError(null);
    try {
      const payloadWithRules = mappingRules.length > 0 ? { ...result, mapping_rules: mappingRules } : result;
      const blob = await exportMariaDoBoloExcel(payloadWithRules as any);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = result.has_extrato
        ? "Maria_do_Bolo_Movimentacao_Conferencia.xlsx"
        : "Maria_do_Bolo_Movimentacao.xlsx";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err: any) {
      setError(err?.message || "Erro ao exportar planilha Excel.");
    } finally {
      setExportBusy(false);
    }
  };

  const handleClear = () => {
    setPdfFile(null);
    setExtratoFile(null);
    setResult(null);
    setError(null);
    setSuccessMsg(null);
    setSubTab("movimentacao");
    setOriginFilter("ALL");
    setSearch("");
    setOnlyDiff(false);
    setExpandedDate(null);
  };

  const filteredRows = (result?.rows || []).filter((r) => {
    if (originFilter !== "ALL" && r.origin !== originFilter) return false;
    if (search.trim()) {
      const q = search.trim().toLowerCase();
      return (
        r.history.toLowerCase().includes(q) ||
        r.date_br.includes(q) ||
        String(r.amount).includes(q.replace(",", "."))
      );
    }
    return true;
  });

  const filteredConf = (result?.conferencia || []).filter((c) => !onlyDiff || c.status !== "OK");

  const renderDayDrilldown = (dateIso: string, dateBr: string) => {
    if (!result) return null;
    const extDay = (result.extrato_items || []).filter((e) => e.date === dateIso);
    const relDay = (result.rows || []).filter((r) => r.date === dateIso);

    const pool = new Map<number, number[]>();
    relDay.forEach((r, i) => {
      const k = Math.round(Number(r.amount) * 100);
      const arr = pool.get(k) || [];
      arr.push(i);
      pool.set(k, arr);
    });
    const matchedRel = new Set<number>();
    const extMatched = extDay.map((e) => {
      const k = Math.round(Number(e.amount) * 100);
      const arr = pool.get(k);
      if (arr && arr.length > 0) {
        matchedRel.add(arr.shift()!);
        return true;
      }
      return false;
    });

    return (
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 p-4 bg-slate-50 border-t border-slate-200">
        <div className="rounded-xl border border-slate-200 bg-white overflow-hidden">
          <div className="px-3 py-2 bg-slate-100 border-b border-slate-200 text-[11px] font-extrabold text-slate-700">
            Extrato Bancário em {dateBr} ({extDay.length} lançamento(s))
          </div>
          <div className="divide-y divide-slate-100 max-h-64 overflow-y-auto">
            {extDay.length === 0 ? (
              <p className="p-3 text-xs text-slate-400">Nenhum lançamento no extrato neste dia.</p>
            ) : (
              extDay.map((item, i) => (
                <div
                  key={i}
                  className={`flex items-center justify-between gap-2 px-3 py-2 text-xs ${
                    extMatched[i] ? "" : "bg-rose-50/70"
                  }`}
                >
                  <span className="truncate text-slate-800" title={item.history}>
                    {!extMatched[i] && (
                      <span className="mr-1.5 rounded bg-rose-100 px-1.5 py-0.5 text-[10px] font-black text-rose-700">
                        SEM PAR
                      </span>
                    )}
                    {item.history}
                  </span>
                  <span
                    className={`font-mono font-bold whitespace-nowrap ${
                      item.amount < 0 ? "text-rose-700" : "text-emerald-700"
                    }`}
                  >
                    {fmtMoney(item.amount)}
                  </span>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white overflow-hidden">
          <div className="px-3 py-2 bg-slate-100 border-b border-slate-200 text-[11px] font-extrabold text-slate-700">
            Maria do Bolo em {dateBr} ({relDay.length} lançamento(s))
          </div>
          <div className="divide-y divide-slate-100 max-h-64 overflow-y-auto">
            {relDay.length === 0 ? (
              <p className="p-3 text-xs text-slate-400">Nenhum lançamento no relatório neste dia.</p>
            ) : (
              relDay.map((item, i) => (
                <div
                  key={i}
                  className={`flex items-center justify-between gap-2 px-3 py-2 text-xs ${
                    matchedRel.has(i) ? "" : "bg-amber-50/70"
                  }`}
                >
                  <span className="truncate text-slate-800" title={item.history}>
                    {!matchedRel.has(i) && (
                      <span className="mr-1.5 rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-black text-amber-800">
                        SEM PAR
                      </span>
                    )}
                    {item.history}
                  </span>
                  <span
                    className={`font-mono font-bold whitespace-nowrap ${
                      item.amount < 0 ? "text-rose-700" : "text-emerald-700"
                    }`}
                  >
                    {fmtMoney(item.amount)}
                  </span>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    );
  };

  return (
    <div className="space-y-6">
      <CompanyExtrasBar
        companyKey="MARIA_DO_BOLO"
        activeRunId={activeRunId}
        refreshTrigger={runsRefresh}
        onRulesChanged={setMappingRules}
        onLoadSavedRun={(runId, payload) => {
          setActiveRunId(runId);
          setResult(payload);
          setSubTab(payload?.has_extrato ? "conferencia" : "movimentacao");
          setError(null);
        }}
        onClearActiveRun={() => {
          setActiveRunId("");
          setResult(null);
        }}
      />
      <input
        ref={pdfInputRef}
        type="file"
        accept=".pdf"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) {
            setPdfFile(f);
            setError(null);
          }
          e.target.value = "";
        }}
        className="hidden"
      />
      <input
        ref={extInputRef}
        type="file"
        accept=".pdf,.xlsx,.xls,.xlsm,.csv"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) {
            setExtratoFile(f);
            setError(null);
          }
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

      {/* Card Passo 1: PDF Maria do Bolo */}
      <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs space-y-5">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 pb-4">
          <div className="flex items-center gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-amber-50 border border-amber-200 text-amber-700 shrink-0">
              <Building2 className="h-5 w-5" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-base font-black text-slate-900 tracking-tight">
                  MARIA DO BOLO — Converter PDF DTM em Excel + Conferência
                </h3>
                <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-[10px] font-bold text-amber-800">
                  DATA | HISTÓRICO | VALOR | SALDO
                </span>
              </div>
              <p className="text-xs text-slate-500 mt-0.5">
                Converte o <strong>Extrato de Movimentação - Sintético (PDF)</strong> em Excel com <strong>PAGAMENTO</strong> (débito negativo) e <strong>RECEBIMENTO</strong> (crédito positivo) + Descrição + Observação, Valor em coluna única e Saldo.
              </p>
            </div>
          </div>
        </div>

        <form onSubmit={handleSubmitStep1} className="space-y-4">
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setPdfDragOver(true);
            }}
            onDragLeave={() => setPdfDragOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setPdfDragOver(false);
              const f = e.dataTransfer.files?.[0];
              if (f) {
                setPdfFile(f);
                setError(null);
              }
            }}
            onClick={() => pdfInputRef.current?.click()}
            className={`cursor-pointer rounded-xl border-2 border-dashed p-6 text-center transition ${
              pdfDragOver
                ? "border-amber-500 bg-amber-50/50 scale-[1.005]"
                : pdfFile
                ? "border-emerald-300 bg-emerald-50/40"
                : "border-slate-300 bg-slate-50/50 hover:border-amber-400"
            }`}
          >
            {pdfFile ? (
              <div className="flex items-center justify-center gap-3 text-left">
                <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-emerald-100 text-emerald-700 shrink-0">
                  <FileText className="h-5 w-5" />
                </div>
                <div className="min-w-0">
                  <p className="text-xs font-extrabold text-slate-900 truncate">{pdfFile.name}</p>
                  <p className="text-[11px] text-emerald-700 font-semibold">
                    {(pdfFile.size / 1024).toFixed(1)} KB • Clique ou arraste outro PDF para trocar
                  </p>
                </div>
              </div>
            ) : (
              <div className="space-y-1.5 py-2">
                <UploadCloud className="h-8 w-8 text-amber-600 mx-auto" />
                <p className="text-xs font-bold text-slate-700">
                  Arraste o PDF da Maria do Bolo aqui ou clique para selecionar (.pdf)
                </p>
                <p className="text-[11px] text-slate-500">
                  Relatório DTM — Extrato de Movimentação - Sintético
                </p>
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2.5">
              <button
                type="submit"
                disabled={busy || !pdfFile}
                className="inline-flex items-center gap-2 rounded-xl bg-amber-600 px-5 py-2.5 text-xs font-extrabold text-white shadow-sm hover:bg-amber-700 disabled:opacity-50 disabled:cursor-not-allowed transition"
              >
                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <FileSpreadsheet className="h-4 w-4" />}
                {busy ? "Convertendo PDF..." : "Converter PDF Maria do Bolo"}
              </button>

              {(pdfFile || result) && (
                <button
                  type="button"
                  onClick={handleClear}
                  disabled={busy}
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
                disabled={exportBusy}
                className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 text-xs font-extrabold text-white shadow-sm hover:bg-emerald-700 disabled:opacity-60 transition"
              >
                {exportBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
                Baixar Excel ({result.has_extrato ? "Movimentação + Conferência" : "DATA | HISTÓRICO | VALOR | SALDO"})
              </button>
            )}
          </div>
        </form>
      </div>

      {/* Passo 2: Conferência opcional com Extrato Bancário */}
      {result && (
        <div className="rounded-2xl border border-indigo-200 bg-indigo-50/40 p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-100 text-indigo-700">
                <ShieldCheck className="h-5 w-5" />
              </div>
              <div>
                <h4 className="text-sm font-black text-slate-900">
                  Passo 2 • Conferência com Extrato Bancário (Opcional)
                </h4>
                <p className="text-xs text-slate-600">
                  Anexe o extrato bancário (PDF, Excel ou CSV) para comparar os totais diários e identificar itens divergentes.
                </p>
              </div>
            </div>
          </div>

          <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-3">
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setExtDragOver(true);
              }}
              onDragLeave={() => setExtDragOver(false)}
              onDrop={(e) => {
                e.preventDefault();
                setExtDragOver(false);
                const f = e.dataTransfer.files?.[0];
                if (f) {
                  setExtratoFile(f);
                  setError(null);
                }
              }}
              onClick={() => extInputRef.current?.click()}
              className={`flex-1 cursor-pointer rounded-xl border-2 border-dashed px-4 py-3 text-xs transition ${
                extDragOver
                  ? "border-indigo-500 bg-indigo-100/50"
                  : extratoFile
                  ? "border-emerald-300 bg-white"
                  : "border-indigo-300 bg-white/80 hover:border-indigo-500"
              }`}
            >
              {extratoFile ? (
                <div className="flex items-center justify-between gap-2">
                  <span className="font-bold text-slate-800 truncate">{extratoFile.name}</span>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setExtratoFile(null);
                    }}
                    className="text-rose-500 hover:text-rose-700"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
              ) : (
                <span className="text-slate-600 font-semibold">
                  Arraste o extrato bancário aqui ou clique para selecionar (.pdf, .xlsx, .xls, .csv)
                </span>
              )}
            </div>

            <button
              type="button"
              onClick={handleRunConferencia}
              disabled={busy || !extratoFile}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-5 py-3 text-xs font-extrabold text-white shadow-sm hover:bg-indigo-700 disabled:opacity-50 transition whitespace-nowrap"
            >
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <ShieldCheck className="h-4 w-4" />}
              Conferir com Extrato
            </button>
          </div>
        </div>
      )}

      {/* Resultados */}
      {result && (
        <div className="space-y-5">
          {/* KPIs */}
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
            <div className="rounded-xl border border-slate-200 bg-white p-3.5">
              <p className="text-[10px] font-bold uppercase text-slate-500">Saldo Inicial</p>
              <p className="mt-1 text-lg font-black font-mono text-slate-800">
                {fmtMoney(result.summary.saldo_inicial)}
              </p>
            </div>
            <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-3.5">
              <p className="text-[10px] font-bold uppercase text-emerald-700">
                Recebimentos ({result.summary.count_recebimentos})
              </p>
              <p className="mt-1 text-lg font-black font-mono text-emerald-800">
                {fmtMoney(result.summary.total_creditos)}
              </p>
            </div>
            <div className="rounded-xl border border-rose-200 bg-rose-50/50 p-3.5">
              <p className="text-[10px] font-bold uppercase text-rose-700">
                Pagamentos ({result.summary.count_pagamentos})
              </p>
              <p className="mt-1 text-lg font-black font-mono text-rose-800">
                {fmtMoney(result.summary.total_debitos)}
              </p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-3.5">
              <p className="text-[10px] font-bold uppercase text-slate-500">Resultado Líquido</p>
              <p className="mt-1 text-lg font-black font-mono text-slate-900">
                {fmtMoney(result.summary.resultado_liquido)}
              </p>
            </div>
            <div className="rounded-xl border border-indigo-200 bg-indigo-50/50 p-3.5">
              <p className="text-[10px] font-bold uppercase text-indigo-700">Saldo Final</p>
              <p className="mt-1 text-lg font-black font-mono text-indigo-900">
                {fmtMoney(result.summary.saldo_final)}
              </p>
            </div>
          </div>

          {/* Subtabs Movimentação / Conferência */}
          <div className="rounded-2xl border border-slate-200 bg-white shadow-xs overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-slate-50 px-4 py-3">
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setSubTab("movimentacao")}
                  className={`rounded-lg px-3 py-1.5 text-xs font-extrabold transition ${
                    subTab === "movimentacao"
                      ? "bg-amber-600 text-white shadow-xs"
                      : "bg-white text-slate-700 border border-slate-200 hover:bg-slate-100"
                  }`}
                >
                  Movimentação ({result.summary.total_rows})
                </button>
                {result.has_extrato && (
                  <button
                    type="button"
                    onClick={() => setSubTab("conferencia")}
                    className={`rounded-lg px-3 py-1.5 text-xs font-extrabold transition ${
                      subTab === "conferencia"
                        ? "bg-indigo-600 text-white shadow-xs"
                        : "bg-white text-slate-700 border border-slate-200 hover:bg-slate-100"
                    }`}
                  >
                    Conferência Diária ({result.conferencia.length} dias)
                  </button>
                )}
              </div>

              {subTab === "movimentacao" ? (
                <div className="flex flex-wrap items-center gap-2">
                  <div className="relative">
                    <Search className="h-3.5 w-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                    <input
                      type="text"
                      value={search}
                      onChange={(e) => setSearch(e.target.value)}
                      placeholder="Buscar histórico, data ou valor..."
                      className="rounded-lg border border-slate-300 bg-white pl-8 pr-3 py-1 text-xs focus:border-amber-500 focus:outline-none"
                    />
                  </div>
                  <div className="inline-flex rounded-lg bg-slate-200/70 p-0.5 text-[11px] font-bold">
                    {(["ALL", "RECEBIMENTO", "PAGAMENTO"] as const).map((opt) => (
                      <button
                        key={opt}
                        type="button"
                        onClick={() => setOriginFilter(opt)}
                        className={`rounded-md px-2.5 py-1 transition ${
                          originFilter === opt ? "bg-white text-slate-900 shadow-2xs" : "text-slate-600"
                        }`}
                      >
                        {opt === "ALL" ? "Todos" : opt === "RECEBIMENTO" ? "Recebimentos" : "Pagamentos"}
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                <label className="inline-flex items-center gap-2 text-xs font-bold text-slate-700 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={onlyDiff}
                    onChange={(e) => setOnlyDiff(e.target.checked)}
                    className="rounded border-slate-300 text-indigo-600"
                  />
                  Mostrar apenas dias divergentes
                </label>
              )}
            </div>

            {subTab === "movimentacao" && (
              <div className="overflow-x-auto max-h-[540px] overflow-y-auto">
                <table className="w-full text-left text-xs">
                  <thead className="sticky top-0 bg-slate-100 border-b border-slate-200 text-[11px] uppercase text-slate-600">
                    <tr>
                      <th className="py-2.5 px-4 font-extrabold">DATA</th>
                      <th className="py-2.5 px-4 font-extrabold">HISTÓRICO</th>
                      <th className="py-2.5 px-4 text-right font-extrabold">VALOR</th>
                      <th className="py-2.5 px-4 text-right font-extrabold">SALDO</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {filteredRows.map((row, idx) => (
                      <tr key={idx} className="hover:bg-slate-50">
                        <td className="py-2 px-4 font-mono font-bold text-slate-700 whitespace-nowrap">
                          {row.date_br}
                        </td>
                        <td className="py-2 px-4 text-slate-900 font-medium">{row.history}</td>
                        <td
                          className={`py-2 px-4 text-right font-mono font-extrabold whitespace-nowrap ${
                            row.amount < 0 ? "text-rose-700" : "text-emerald-700"
                          }`}
                        >
                          {fmtMoney(row.amount)}
                        </td>
                        <td className="py-2 px-4 text-right font-mono text-slate-700 whitespace-nowrap">
                          {fmtMoney(row.saldo)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {subTab === "conferencia" && result.has_extrato && (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-100 border-b border-slate-200 text-[11px] uppercase text-slate-600">
                    <tr>
                      <th className="py-2.5 px-4 font-extrabold">Data</th>
                      <th className="py-2.5 px-4 text-right font-extrabold">Valor Extrato</th>
                      <th className="py-2.5 px-4 text-right font-extrabold">Valor Maria do Bolo</th>
                      <th className="py-2.5 px-4 text-right font-extrabold">Diferença</th>
                      <th className="py-2.5 px-4 text-center font-extrabold">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {filteredConf.map((c) => {
                      const isOpen = expandedDate === c.date;
                      const isOk = c.status === "OK";
                      return (
                        <React.Fragment key={c.date}>
                          <tr
                            onClick={() => setExpandedDate(isOpen ? null : c.date)}
                            className={`cursor-pointer transition ${
                              isOk ? "hover:bg-emerald-50/40" : "bg-rose-50/40 hover:bg-rose-50/80"
                            }`}
                          >
                            <td className="py-2.5 px-4 font-mono font-bold text-slate-800 whitespace-nowrap">
                              <span className="inline-flex items-center gap-1.5">
                                {isOpen ? (
                                  <ChevronDown className="h-3.5 w-3.5 text-slate-500" />
                                ) : (
                                  <ChevronRight className="h-3.5 w-3.5 text-slate-500" />
                                )}
                                {c.date_br}
                              </span>
                            </td>
                            <td className="py-2.5 px-4 text-right font-mono font-semibold text-slate-700">
                              {fmtMoney(c.valor_extrato)}
                            </td>
                            <td className="py-2.5 px-4 text-right font-mono font-semibold text-slate-700">
                              {fmtMoney(c.valor_relatorio)}
                            </td>
                            <td
                              className={`py-2.5 px-4 text-right font-mono font-extrabold ${
                                isOk ? "text-emerald-700" : "text-rose-700"
                              }`}
                            >
                              {fmtMoney(c.diferenca)}
                            </td>
                            <td className="py-2.5 px-4 text-center">
                              <span
                                className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[10px] font-extrabold ${
                                  isOk
                                    ? "bg-emerald-100 text-emerald-800"
                                    : "bg-rose-100 text-rose-800"
                                }`}
                              >
                                {isOk ? (
                                  <CheckCircle2 className="h-3 w-3" />
                                ) : (
                                  <AlertTriangle className="h-3 w-3" />
                                )}
                                {c.status}
                              </span>
                            </td>
                          </tr>
                          {isOpen && (
                            <tr>
                              <td colSpan={5} className="p-0">
                                {renderDayDrilldown(c.date, c.date_br)}
                              </td>
                            </tr>
                          )}
                        </React.Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
