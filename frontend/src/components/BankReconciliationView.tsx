"use client";

import React, { useState, useEffect } from "react";
import {
  Landmark,
  FileSpreadsheet,
  FileText,
  UploadCloud,
  CheckCircle2,
  AlertTriangle,
  AlertCircle,
  Download,
  RefreshCw,
  Loader2,
  ArrowRight,
  ShieldCheck,
  Search,
  ExternalLink,
  ChevronRight
} from "lucide-react";
import {
  BankReconciliationReport,
  convertBankPdfToExcel,
  runBankReconciliation,
  downloadBankReconciliationExcel,
  listBankReconciliations,
  getBankReconciliation
} from "@/lib/api";

interface Props {
  activeJobId?: string;
  activeJobFilename?: string;
  activeJobCompanyName?: string;
}

const fmtMoney = (val: string | number) => {
  const n = Number(val || 0);
  return n.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
};

export default function BankReconciliationView({
  activeJobId,
  activeJobFilename,
  activeJobCompanyName
}: Props) {
  const [tab, setTab] = useState<"reconcile" | "convert" | "history">("reconcile");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");

  // Reconcile state
  const [statementFile, setStatementFile] = useState<File | null>(null);
  const [useCurrentJob, setUseCurrentJob] = useState<boolean>(!!activeJobId);
  const [ledgerFile, setLedgerFile] = useState<File | null>(null);
  const [accountCode, setAccountCode] = useState("1.1.1.02.000003 – Banco Itaú Unibanco");
  const [companyName, setCompanyName] = useState(activeJobCompanyName || "");
  const [report, setReport] = useState<BankReconciliationReport | null>(null);

  // Convert state
  const [convertFile, setConvertFile] = useState<File | null>(null);
  const [convertBusy, setConvertBusy] = useState(false);

  // History state
  const [historyList, setHistoryList] = useState<any[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(false);

  // Movements filter & search
  const [searchMov, setSearchMov] = useState("");
  const [filterRes, setFilterRes] = useState<"ALL" | "OK" | "OK*" | "PENDENTE">("ALL");

  useEffect(() => {
    if (tab === "history") {
      void loadHistory();
    }
  }, [tab]);

  const loadHistory = async () => {
    setLoadingHistory(true);
    try {
      const items = await listBankReconciliations();
      setHistoryList(items);
    } catch (e: any) {
      console.error(e);
    } finally {
      setLoadingHistory(false);
    }
  };

  const handleRunReconciliation = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!statementFile) {
      setError("Por favor, selecione o arquivo do Extrato Bancário (.pdf, .xlsx ou .csv).");
      return;
    }
    if (!useCurrentJob && !ledgerFile) {
      setError("Selecione o arquivo do Razão Contábil ou marque para utilizar o Razão atual importado.");
      return;
    }

    setLoading(true);
    setError("");
    setSuccessMsg("");

    try {
      const res = await runBankReconciliation({
        statementFile,
        ledgerFile: useCurrentJob ? null : ledgerFile,
        jobId: useCurrentJob ? activeJobId : undefined,
        accountCode,
        companyName: companyName || activeJobCompanyName || "EMPRESA"
      });
      setReport(res);
      setSuccessMsg("Conferência bancária concluída com sucesso!");
    } catch (err: any) {
      setError(err.message || "Erro ao processar conciliação bancária.");
    } finally {
      setLoading(false);
    }
  };

  const handleConvertPdf = async () => {
    if (!convertFile) {
      setError("Selecione um arquivo de extrato bancário em PDF.");
      return;
    }
    setConvertBusy(true);
    setError("");
    try {
      const blob = await convertBankPdfToExcel(convertFile);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const base = convertFile.name.replace(/\.[^/.]+$/, "");
      a.download = `Extrato_${base}_Estruturado.xlsx`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
      setSuccessMsg("Extrato bancário convertido para Excel com sucesso!");
    } catch (err: any) {
      setError(err.message || "Erro ao converter extrato.");
    } finally {
      setConvertBusy(false);
    }
  };

  const handleDownloadExcel = async (id: string) => {
    try {
      const blob = await downloadBankReconciliationExcel(id);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `Conciliacao_Bancaria_${id.substring(0, 8)}.xlsx`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
    } catch (err: any) {
      setError("Erro ao baixar planilha: " + (err?.message || "falha inesperada."));
    }
  };

  const filteredMovements = (report?.movements || []).filter((m) => {
    if (filterRes !== "ALL" && m.result !== filterRes) return false;
    if (searchMov) {
      const q = searchMov.toLowerCase();
      return (
        m.movement.toLowerCase().includes(q) ||
        m.bank_history.toLowerCase().includes(q) ||
        m.ledger_history.toLowerCase().includes(q) ||
        m.amount.includes(q)
      );
    }
    return true;
  });

  return (
    <div className="space-y-6">
      {/* Top Banner */}
      <div className="rounded-2xl border border-blue-100 bg-gradient-to-r from-blue-900 to-indigo-900 p-6 text-white shadow-md">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-white/10 text-white backdrop-blur-xs">
              <Landmark className="h-6 w-6 text-blue-200" />
            </div>
            <div>
              <h2 className="text-xl font-bold tracking-tight">
                Módulo de Conciliação Bancária & Extratos
              </h2>
              <p className="text-xs text-blue-200">
                Conferência automática entre Extrato Bancário (PDF/Excel) e Razão Contábil da Conta de Banco.
              </p>
            </div>
          </div>

          {/* Subtabs */}
          <div className="flex rounded-xl bg-white/10 p-1 backdrop-blur-xs">
            <button
              onClick={() => { setTab("reconcile"); setError(""); }}
              className={`flex items-center gap-2 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                tab === "reconcile" ? "bg-white text-blue-900 shadow-sm" : "text-blue-100 hover:text-white"
              }`}
            >
              <ShieldCheck className="h-4 w-4" />
              <span>Conferir Extrato x Razão</span>
            </button>
            <button
              onClick={() => { setTab("convert"); setError(""); }}
              className={`flex items-center gap-2 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                tab === "convert" ? "bg-white text-blue-900 shadow-sm" : "text-blue-100 hover:text-white"
              }`}
            >
              <FileSpreadsheet className="h-4 w-4" />
              <span>Converter PDF em Excel</span>
            </button>
            <button
              onClick={() => { setTab("history"); setError(""); }}
              className={`flex items-center gap-2 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                tab === "history" ? "bg-white text-blue-900 shadow-sm" : "text-blue-100 hover:text-white"
              }`}
            >
              <FileText className="h-4 w-4" />
              <span>Histórico</span>
            </button>
          </div>
        </div>
      </div>

      {error && (
        <div className="flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs font-medium text-rose-700 shadow-xs">
          <AlertTriangle className="h-4 w-4 shrink-0 text-rose-500" />
          <span>{error}</span>
        </div>
      )}

      {successMsg && (
        <div className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-xs font-medium text-emerald-700 shadow-xs">
          <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" />
          <span>{successMsg}</span>
        </div>
      )}

      {/* TAB 1: RECONCILE */}
      {tab === "reconcile" && (
        <div className="space-y-6">
          {/* Upload Card */}
          <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs">
            <h3 className="mb-4 text-sm font-bold text-slate-800">
              Configurar Conferência Bancária
            </h3>
            <form onSubmit={handleRunReconciliation} className="space-y-4">
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {/* Statement Input */}
                <div className="rounded-xl border border-dashed border-slate-300 p-4 hover:border-blue-400">
                  <label className="block text-xs font-bold text-slate-700 mb-1">
                    1. Extrato Bancário (PDF, Excel ou CSV) *
                  </label>
                  <p className="text-[11px] text-slate-400 mb-2">
                    Extratos Itaú, Bradesco, Santander, Banco do Brasil, CEF, etc.
                  </p>
                  <input
                    type="file"
                    accept=".pdf,.xlsx,.xls,.csv"
                    onChange={(e) => setStatementFile(e.target.files?.[0] || null)}
                    className="block w-full text-xs text-slate-500 file:mr-3 file:rounded-lg file:border-0 file:bg-blue-50 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-blue-700 hover:file:bg-blue-100"
                  />
                  {statementFile && (
                    <p className="mt-2 text-xs font-bold text-blue-600 truncate">
                      ✓ {statementFile.name} ({(statementFile.size / 1024).toFixed(1)} KB)
                    </p>
                  )}
                </div>

                {/* Ledger Input */}
                <div className="rounded-xl border border-dashed border-slate-300 p-4 hover:border-blue-400">
                  <label className="block text-xs font-bold text-slate-700 mb-1">
                    2. Razão Contábil da Conta Bancária
                  </label>
                  {activeJobId ? (
                    <div className="space-y-2">
                      <label className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={useCurrentJob}
                          onChange={(e) => setUseCurrentJob(e.target.checked)}
                          className="rounded border-slate-300 text-blue-600 focus:ring-blue-500"
                        />
                        <span>Usar Razão já importado atualmente: <strong>{activeJobFilename || "Razão Ativo"}</strong></span>
                      </label>
                      {!useCurrentJob && (
                        <input
                          type="file"
                          accept=".xlsx,.xls,.csv"
                          onChange={(e) => setLedgerFile(e.target.files?.[0] || null)}
                          className="block w-full text-xs text-slate-500 file:mr-3 file:rounded-lg file:border-0 file:bg-slate-100 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-slate-700 hover:file:bg-slate-200"
                        />
                      )}
                    </div>
                  ) : (
                    <>
                      <p className="text-[11px] text-slate-400 mb-2">
                        Planilha do Razão da conta de Banco (1.1.1.02...)
                      </p>
                      <input
                        type="file"
                        accept=".xlsx,.xls,.csv"
                        onChange={(e) => setLedgerFile(e.target.files?.[0] || null)}
                        className="block w-full text-xs text-slate-500 file:mr-3 file:rounded-lg file:border-0 file:bg-slate-100 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-slate-700 hover:file:bg-slate-200"
                      />
                    </>
                  )}
                </div>
              </div>

              {/* Optional Fields */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-2">
                <div>
                  <label className="block text-[11px] font-medium text-slate-600 mb-1">
                    Identificação da Conta Contábil:
                  </label>
                  <input
                    type="text"
                    value={accountCode}
                    onChange={(e) => setAccountCode(e.target.value)}
                    placeholder="Ex: 1.1.1.02.000003 – Banco Itaú Unibanco"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-xs text-slate-800 outline-none focus:border-blue-500"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-medium text-slate-600 mb-1">
                    Razão Social / Empresa:
                  </label>
                  <input
                    type="text"
                    value={companyName}
                    onChange={(e) => setCompanyName(e.target.value)}
                    placeholder="Ex: VEGA INDL E MERCANTIL DE PRODUTOS ALIMENTÍCIOS LTDA."
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-xs text-slate-800 outline-none focus:border-blue-500"
                  />
                </div>
              </div>

              <div className="pt-2 flex justify-end">
                <button
                  type="submit"
                  disabled={loading}
                  className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-6 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-blue-700 disabled:opacity-50 transition cursor-pointer"
                >
                  {loading ? (
                    <>
                      <Loader2 className="h-4 w-4 animate-spin" />
                      <span>Cruzando extrato e razão contábil...</span>
                    </>
                  ) : (
                    <>
                      <ShieldCheck className="h-4 w-4" />
                      <span>Executar Conferência Bancária</span>
                    </>
                  )}
                </button>
              </div>
            </form>
          </div>

          {/* REPORT DISPLAY */}
          {report && (
            <div className="space-y-6">
              {/* Header Details */}
              <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs">
                <div className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-100 pb-4">
                  <div>
                    <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 px-2.5 py-0.5 text-[11px] font-bold text-emerald-800 mb-1">
                      <CheckCircle2 className="h-3 w-3" /> Conciliação dos saldos OK
                    </span>
                    <h3 className="text-base font-bold text-slate-900">
                      Conferência do Extrato Bancário {report.bank_name} com o Razão Contábil
                    </h3>
                    <p className="text-xs text-slate-500">
                      Conta: <span className="font-semibold text-slate-700">{report.account_code}</span> · Empresa: <span className="font-semibold text-slate-700">{report.company_name}</span> · Período: <span className="font-semibold text-slate-700">{report.period}</span>
                    </p>
                  </div>

                  <button
                    onClick={() => handleDownloadExcel(report.id)}
                    className="inline-flex items-center gap-2 rounded-xl border border-emerald-300 bg-emerald-50 px-4 py-2 text-xs font-bold text-emerald-700 hover:bg-emerald-100 transition shadow-xs cursor-pointer"
                  >
                    <Download className="h-4 w-4" />
                    <span>Baixar Relatório em Excel (3 Abas)</span>
                  </button>
                </div>

                {/* 1. Conferência dos saldos */}
                <div className="pt-6">
                  <h4 className="text-sm font-bold text-slate-800 mb-3 flex items-center gap-2">
                    <span className="flex h-5 w-5 items-center justify-center rounded-full bg-blue-100 text-[11px] font-bold text-blue-700">1</span>
                    Conferência dos saldos
                  </h4>
                  <div className="overflow-x-auto rounded-xl border border-slate-200">
                    <table className="w-full text-xs text-left border-collapse">
                      <thead>
                        <tr className="bg-slate-50 text-slate-700 font-bold border-b border-slate-200">
                          <th className="p-3">Descrição</th>
                          <th className="p-3 text-right">Extrato bancário</th>
                          <th className="p-3 text-right">Razão contábil</th>
                          <th className="p-3 text-right">Diferença</th>
                          <th className="p-3 text-center">Status</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        <tr>
                          <td className="p-3 font-medium text-slate-800">Saldo inicial</td>
                          <td className="p-3 text-right font-bold text-slate-700">{fmtMoney(report.saldos.initial.bank)}</td>
                          <td className="p-3 text-right font-bold text-slate-700">{fmtMoney(report.saldos.initial.ledger)}</td>
                          <td className={`p-3 text-right font-bold ${
                            Number(report.saldos.initial.difference) === 0 ? "text-emerald-600" : "text-rose-600"
                          }`}>
                            {fmtMoney(report.saldos.initial.difference)}
                          </td>
                          <td className="p-3 text-center">
                            <span className={`rounded-md px-2.5 py-0.5 text-[11px] font-bold ${
                              report.saldos.initial.status === "OK"
                                ? "bg-emerald-50 border border-emerald-200 text-emerald-700"
                                : "bg-rose-50 border border-rose-200 text-rose-700"
                            }`}>
                              {report.saldos.initial.status}
                            </span>
                          </td>
                        </tr>
                        <tr>
                          <td className="p-3 font-medium text-slate-800">Saldo final</td>
                          <td className="p-3 text-right font-bold text-slate-700">{fmtMoney(report.saldos.final.bank)}</td>
                          <td className="p-3 text-right font-bold text-slate-700">{fmtMoney(report.saldos.final.ledger)}</td>
                          <td className={`p-3 text-right font-bold ${
                            Number(report.saldos.final.difference) === 0 ? "text-emerald-600" : "text-rose-600"
                          }`}>
                            {fmtMoney(report.saldos.final.difference)}
                          </td>
                          <td className="p-3 text-center">
                            <span className={`rounded-md px-2.5 py-0.5 text-[11px] font-bold ${
                              report.saldos.final.status === "OK"
                                ? "bg-emerald-50 border border-emerald-200 text-emerald-700"
                                : "bg-rose-50 border border-rose-200 text-rose-700"
                            }`}>
                              {report.saldos.final.status}
                            </span>
                          </td>
                        </tr>
                        <tr className="bg-slate-50/60 font-bold">
                          <td className="p-3 text-slate-900">Diferença Total</td>
                          <td className="p-3 text-right text-slate-700">{fmtMoney(report.saldos.final.bank)}</td>
                          <td className="p-3 text-right text-slate-700">{fmtMoney(report.saldos.final.ledger)}</td>
                          <td className={`p-3 text-right ${
                            report.saldos.status === "OK" ? "text-emerald-600" : "text-rose-600"
                          }`}>
                            {fmtMoney(report.saldos.difference_total)}
                          </td>
                          <td className="p-3 text-center">
                            <span className={`rounded-md px-3 py-1 text-[11px] font-bold ${
                              report.saldos.status === "OK"
                                ? "bg-emerald-100 text-emerald-800"
                                : "bg-rose-100 text-rose-800"
                            }`}>
                              {report.saldos.status === "OK" ? "CONCILIADO" : "DIVERGENTE"}
                            </span>
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                  {report.saldos.status === "OK" ? (
                    <p className="mt-2 text-xs text-emerald-700 font-semibold flex items-center gap-1.5">
                      <CheckCircle2 className="h-3.5 w-3.5" /> Os saldos inicial e final estão conciliados.
                    </p>
                  ) : (
                    <p className="mt-2 text-xs text-rose-700 font-semibold flex items-center gap-1.5">
                      <AlertCircle className="h-3.5 w-3.5" /> Atenção: identificada divergência nos saldos entre o extrato e o razão contábil.
                    </p>
                  )}
                </div>

                {/* 2. Totais de movimentação por dia (Evolução de Saldos) */}
                {report.daily_movements && report.daily_movements.length > 0 && (
                  <div className="pt-8">
                    <h4 className="text-sm font-bold text-slate-800 mb-2 flex items-center gap-2">
                      <span className="flex h-5 w-5 items-center justify-center rounded-full bg-blue-100 text-[11px] font-bold text-blue-700">2</span>
                      Totais de movimentação por dia (Evolução dos Saldos)
                    </h4>
                    <p className="text-xs text-slate-500 mb-3">
                      Conferência do movimento líquido e saldo acumulado a cada data entre o extrato e o razão:
                    </p>
                    <div className="overflow-x-auto rounded-xl border border-slate-200">
                      <table className="w-full text-xs text-left border-collapse">
                        <thead>
                          <tr className="bg-slate-50 text-slate-700 font-bold border-b border-slate-200">
                            <th className="p-2.5 w-36">Dia</th>
                            <th className="p-2.5 text-right w-36">Movimento Líquido</th>
                            <th className="p-2.5 text-right w-36">Saldo (Extrato)</th>
                            <th className="p-2.5 text-right w-36">Saldo (Razão)</th>
                            <th className="p-2.5 text-right w-32">Diferença</th>
                            <th className="p-2.5 text-center w-24">Status</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100 font-mono">
                          {report.daily_movements.map((dm, idx) => (
                            <tr key={idx} className={idx === 0 ? "bg-slate-50/70 font-semibold" : "hover:bg-slate-50"}>
                              <td className="p-2.5 font-bold text-slate-800 font-sans">{dm.date}</td>
                              <td className="p-2.5 text-right text-slate-700">
                                {dm.net_movement === "–" ? (
                                  <span className="text-slate-400">–</span>
                                ) : (
                                  <span>{dm.net_movement}</span>
                                )}
                              </td>
                              <td className="p-2.5 text-right font-bold text-slate-900">{fmtMoney(dm.bank_balance)}</td>
                              <td className="p-2.5 text-right font-bold text-slate-900">{fmtMoney(dm.ledger_balance)}</td>
                              <td className={`p-2.5 text-right font-bold ${
                                Number(dm.difference) === 0 ? "text-emerald-600" : "text-rose-600"
                              }`}>
                                {fmtMoney(dm.difference)}
                              </td>
                              <td className="p-2.5 text-center font-sans">
                                {dm.status === "OK" ? (
                                  <span className="inline-flex rounded-md bg-emerald-50 border border-emerald-200 px-2 py-0.5 text-[10px] font-bold text-emerald-700">
                                    OK
                                  </span>
                                ) : (
                                  <span className="inline-flex rounded-md bg-rose-50 border border-rose-200 px-2 py-0.5 text-[10px] font-bold text-rose-700">
                                    DIVERGENTE
                                  </span>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {/* 3. Conferência das movimentações */}
                <div className="pt-8">
                  <div className="flex flex-wrap items-center justify-between gap-3 mb-3">
                    <h4 className="text-sm font-bold text-slate-800 flex items-center gap-2">
                      <span className="flex h-5 w-5 items-center justify-center rounded-full bg-blue-100 text-[11px] font-bold text-blue-700">3</span>
                      Conferência das movimentações ({report.movements_summary.conciliated_items} de {report.movements_summary.total_items} conciliadas)
                    </h4>

                    {/* Filter and Search */}
                    <div className="flex flex-wrap items-center gap-2">
                      <div className="flex items-center gap-1.5 rounded-lg border bg-slate-50 px-2.5 py-1 max-w-xs">
                        <Search className="h-3.5 w-3.5 text-slate-400" />
                        <input
                          type="text"
                          value={searchMov}
                          onChange={(e) => setSearchMov(e.target.value)}
                          placeholder="Buscar lançamento..."
                          className="bg-transparent text-xs outline-none"
                        />
                      </div>
                      <select
                        value={filterRes}
                        onChange={(e: any) => setFilterRes(e.target.value)}
                        className="rounded-lg border bg-slate-50 px-2.5 py-1 text-xs outline-none"
                      >
                        <option value="ALL">Todos os resultados</option>
                        <option value="OK">Apenas OK (Exatos)</option>
                        <option value="OK*">Apenas OK* (Com Observação)</option>
                        <option value="PENDENTE">Apenas Pendentes</option>
                      </select>
                    </div>
                  </div>

                  <p className="text-xs text-slate-500 mb-3">
                    Conferi os lançamentos por data e valor, considerando pagamentos, recebimentos, tarifas, rendimentos e transferências.
                  </p>

                  <div className="overflow-x-auto rounded-xl border border-slate-200">
                    <table className="w-full text-xs text-left border-collapse">
                      <thead>
                        <tr className="bg-slate-50 text-slate-700 font-bold border-b border-slate-200">
                          <th className="p-2.5 w-24">Data</th>
                          <th className="p-2.5">Movimentação</th>
                          <th className="p-2.5">Histórico Razão</th>
                          <th className="p-2.5 text-right w-28">Valor</th>
                          <th className="p-2.5 text-center w-24">Resultado</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {filteredMovements.map((m, idx) => (
                          <React.Fragment key={idx}>
                            <tr className="hover:bg-slate-50">
                              <td className="p-2.5 text-slate-600 font-mono text-[11px]">{m.date}</td>
                              <td className="p-2.5 font-semibold text-slate-800">
                                {m.movement}
                                {m.type === "SAIDA" ? (
                                  <span className="ml-2 text-[10px] text-rose-500 font-normal">Saída</span>
                                ) : (
                                  <span className="ml-2 text-[10px] text-emerald-600 font-normal">Entrada</span>
                                )}
                              </td>
                              <td className="p-2.5 text-slate-600 max-w-xs truncate" title={m.ledger_history}>
                                {m.ledger_history}
                              </td>
                              <td className="p-2.5 text-right font-bold text-slate-900">
                                {fmtMoney(m.amount)}
                              </td>
                              <td className="p-2.5 text-center">
                                {m.result === "OK" ? (
                                  <span className="inline-flex rounded-md bg-emerald-50 border border-emerald-200 px-2 py-0.5 text-[11px] font-bold text-emerald-700">
                                    OK
                                  </span>
                                ) : m.result === "OK*" ? (
                                  <span className="inline-flex rounded-md bg-amber-50 border border-amber-200 px-2 py-0.5 text-[11px] font-bold text-amber-800" title={m.notes}>
                                    OK*
                                  </span>
                                ) : m.result === "OK (Interno)" ? (
                                  <span className="inline-flex rounded-md bg-blue-50 border border-blue-200 px-2 py-0.5 text-[11px] font-bold text-blue-700" title={m.notes}>
                                    OK (Interno)
                                  </span>
                                ) : (
                                  <span className="inline-flex rounded-md bg-rose-50 border border-rose-200 px-2 py-0.5 text-[11px] font-bold text-rose-700">
                                    PENDENTE
                                  </span>
                                )}
                              </td>
                            </tr>
                            {m.notes && (
                              <tr className="bg-amber-50/40 text-[11px] text-amber-900 border-b border-amber-100">
                                <td colSpan={5} className="px-3 py-1.5 italic">
                                  ↳ {m.notes}
                                </td>
                              </tr>
                            )}
                          </React.Fragment>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* 4. Pontos de atenção contábil */}
                <div className="pt-8">
                  <h4 className="text-sm font-bold text-slate-800 mb-2 flex items-center gap-2">
                    <span className="flex h-5 w-5 items-center justify-center rounded-full bg-blue-100 text-[11px] font-bold text-blue-700">4</span>
                    Pontos de atenção contábil
                  </h4>
                  <p className="text-xs text-slate-500 mb-3">
                    Embora os valores estejam conciliados, recomendo revisar:
                  </p>

                  <div className="rounded-xl border border-amber-200 bg-amber-50/60 p-4 space-y-2.5">
                    {report.attention_points.length === 0 ? (
                      <p className="text-xs text-emerald-700 font-medium">
                        ✓ Nenhum ponto de atenção identificado. Todas as movimentações estão com histórico e correspondência alinhados.
                      </p>
                    ) : (
                      report.attention_points.map((pt, idx) => (
                        <div key={idx} className="flex items-start gap-2 text-xs text-amber-950">
                          <span className="text-amber-600 font-bold">•</span>
                          <span>{pt}</span>
                        </div>
                      ))
                    )}
                  </div>
                </div>

                {/* 5. Posição final */}
                <div className="pt-8">
                  <h4 className="text-sm font-bold text-slate-800 mb-3 flex items-center gap-2">
                    <span className="flex h-5 w-5 items-center justify-center rounded-full bg-blue-100 text-[11px] font-bold text-blue-700">5</span>
                    Posição final
                  </h4>

                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 mb-4">
                    <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
                      <span className="text-[11px] text-slate-500 font-medium">Saldo bancário conciliado</span>
                      <p className="text-base font-bold text-slate-900 mt-1">{fmtMoney(report.final_position.bank_final)}</p>
                      <span className="text-[10px] text-slate-400">Em {report.final_position.date}</span>
                    </div>
                    <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
                      <span className="text-[11px] text-slate-500 font-medium">Saldo do extrato</span>
                      <p className="text-base font-bold text-slate-900 mt-1">{fmtMoney(report.final_position.bank_final)}</p>
                    </div>
                    <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
                      <span className="text-[11px] text-slate-500 font-medium">Saldo do razão</span>
                      <p className="text-base font-bold text-slate-900 mt-1">{fmtMoney(report.final_position.ledger_final)}</p>
                    </div>
                    <div className={`rounded-xl border p-4 ${
                      Number(report.final_position.difference) === 0 ? "border-emerald-200 bg-emerald-50" : "border-rose-200 bg-rose-50"
                    }`}>
                      <span className={`text-[11px] font-medium ${
                        Number(report.final_position.difference) === 0 ? "text-emerald-700" : "text-rose-700"
                      }`}>Diferença</span>
                      <p className={`text-base font-bold mt-1 ${
                        Number(report.final_position.difference) === 0 ? "text-emerald-800" : "text-rose-800"
                      }`}>{fmtMoney(report.final_position.difference)}</p>
                      <span className={`inline-block mt-1 text-[10px] font-bold uppercase ${
                        Number(report.final_position.difference) === 0 ? "text-emerald-700" : "text-rose-700"
                      }`}>
                        {report.final_position.status}
                      </span>
                    </div>
                  </div>

                  <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4">
                    <h5 className="text-xs font-bold text-slate-800 mb-1">Conclusão Contábil:</h5>
                    <p className="text-xs text-slate-700 leading-relaxed">
                      {report.final_position.conclusion}
                    </p>
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* TAB 2: CONVERT PDF TO EXCEL */}
      {tab === "convert" && (
        <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs space-y-6">
          <div>
            <h3 className="text-base font-bold text-slate-800">
              Converter Extrato Bancário PDF para Excel
            </h3>
            <p className="text-xs text-slate-500 mt-1">
              Transforme qualquer extrato em PDF (Itaú Ahead, Itaú Empresas, Bradesco, Santander, etc.) em uma planilha Excel limpa e organizada nas colunas oficiais:
              <br />
              <strong className="text-slate-700">Data · Lançamento · Razão Social · CNPJ/CPF · Valor (R$) · Saldo (R$)</strong>
            </p>
          </div>

          <div className="border-2 border-dashed border-blue-200 bg-blue-50/30 rounded-2xl p-8 text-center space-y-4">
            <div className="w-12 h-12 rounded-xl bg-blue-100 text-blue-700 mx-auto flex items-center justify-center font-bold">
              <FileSpreadsheet className="w-6 h-6" />
            </div>
            <div>
              <p className="text-sm font-bold text-slate-800">
                Selecione o Extrato Bancário em PDF
              </p>
              <p className="text-xs text-slate-500 mt-0.5">
                Valores negativos para pagamentos, positivos para recebimentos e saldos diários preservados.
              </p>
            </div>

            <div className="max-w-md mx-auto">
              <input
                type="file"
                accept=".pdf,.xlsx,.xls,.csv"
                onChange={(e) => setConvertFile(e.target.files?.[0] || null)}
                className="block w-full text-xs text-slate-500 file:mr-3 file:rounded-xl file:border-0 file:bg-blue-600 file:px-4 file:py-2.5 file:text-xs file:font-bold file:text-white hover:file:bg-blue-700 cursor-pointer"
              />
            </div>

            {convertFile && (
              <p className="text-xs font-semibold text-blue-700">
                Arquivo selecionado: {convertFile.name} ({(convertFile.size / 1024).toFixed(1)} KB)
              </p>
            )}

            <div className="pt-2">
              <button
                type="button"
                disabled={!convertFile || convertBusy}
                onClick={handleConvertPdf}
                className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-6 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-blue-700 disabled:opacity-50 transition cursor-pointer"
              >
                {convertBusy ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    <span>Lendo PDF e estruturando colunas...</span>
                  </>
                ) : (
                  <>
                    <Download className="h-4 w-4" />
                    <span>Converter e Baixar Planilha Excel</span>
                  </>
                )}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: HISTORY */}
      {tab === "history" && (
        <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs space-y-4">
          <div className="flex items-center justify-between border-b border-slate-100 pb-3">
            <h3 className="text-sm font-bold text-slate-800">
              Histórico de Conciliações Bancárias Realizadas
            </h3>
            <button
              onClick={loadHistory}
              className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-600 hover:text-blue-600"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              <span>Atualizar</span>
            </button>
          </div>

          {loadingHistory && (
            <div className="flex items-center justify-center p-8 text-xs text-slate-500 gap-2">
              <Loader2 className="h-4 w-4 animate-spin" />
              <span>Carregando histórico...</span>
            </div>
          )}

          {!loadingHistory && historyList.length === 0 && (
            <p className="text-xs text-slate-500 py-6 text-center">
              Nenhuma conciliação bancária registrada ainda. Execute uma conferência na primeira aba para salvar.
            </p>
          )}

          {!loadingHistory && historyList.length > 0 && (
            <div className="divide-y divide-slate-100">
              {historyList.map((item) => (
                <div key={item.id} className="py-3 flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-bold text-xs text-slate-800">{item.company_name}</span>
                      <span className="rounded bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-600">
                        {item.bank_name}
                      </span>
                      <span className="rounded bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800">
                        {item.status}
                      </span>
                    </div>
                    <p className="text-[11px] text-slate-500 mt-0.5">
                      Extrato: {item.statement_filename} · Razão: {item.ledger_filename} · {item.period} · {new Date(item.created_at).toLocaleString("pt-BR")}
                    </p>
                  </div>

                  <button
                    onClick={() => handleDownloadExcel(item.id)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 shadow-xs cursor-pointer"
                  >
                    <Download className="h-3.5 w-3.5 text-slate-500" />
                    <span>Baixar Excel</span>
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
