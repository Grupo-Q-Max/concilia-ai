"use client";

import { formatAccountingDate } from "@/lib/accounting-date";
import React, { useState, useRef, useEffect } from "react";
import {
  UploadCloud,
  FileSpreadsheet,
  X,
  AlertCircle,
  CheckCircle2,
  ArrowLeft,
  ArrowRight,
  Loader2,
  ShieldCheck,
  Check
} from "lucide-react";
import {
  previewOpeningV5,
  validateOpeningV5,
  attachOpening,
  type OpeningPreviewV5,
  type OpeningValidationV5
} from "@/lib/api";

interface OpeningUploadModalProps {
  isOpen: boolean;
  onClose: () => void;
  jobId: string;
  initialBalance?: string;
  initialFile?: File | null;
  accountType?: string;
  onSuccess: () => Promise<void> | void;
}

type OpeningField = {
  key: "date" | "open_amount" | "settlement" | "history" | "nf_supplier" | "nf" | "supplier";
  label: string;
  required: boolean;
};

const getOpeningFields = (accountType: string, separateIdentity: boolean): OpeningField[] => {
  const isReceivable = accountType === "RECEIVABLE";
  return [
    { key: "open_amount", label: `Valor / Saldo em aberto · ${isReceivable ? "Débitos a receber" : "Créditos a pagar"}`, required: true },
    { key: "settlement", label: `Pagamentos ou recebimentos (${isReceivable ? "créditos" : "débitos"}) — opcional, não usar Saldo acumulado`, required: false },
    { key: "date", label: "Data do título / lançamento", required: true },
    { key: "history", label: "Histórico / Descrição", required: true },
    ...(separateIdentity ? [
      { key: "nf" as const, label: "Número da NF", required: false },
      { key: "supplier" as const, label: isReceivable ? "Cliente" : "Fornecedor", required: false },
    ] : [
      { key: "nf_supplier" as const, label: `Número da NF e ${isReceivable ? "cliente" : "fornecedor"}`, required: false },
    ]),
  ];
};

const money = (value: string | number) =>
  Number(value || 0).toLocaleString("pt-BR", {
    style: "currency",
    currency: "BRL"
  });

export const OpeningUploadModal: React.FC<OpeningUploadModalProps> = ({
  isOpen,
  onClose,
  jobId,
  initialBalance,
  initialFile,
  accountType = "PAYABLE",
  onSuccess
}) => {
  const isReceivable = accountType === "RECEIVABLE";
  const counterpartyLabel = isReceivable ? "Cliente" : "Fornecedor";
  const [file, setFile] = useState<File | null>(null);
  const [step, setStep] = useState(0);

  const [preview, setPreview] = useState<OpeningPreviewV5 | null>(null);
  const [mapping, setMapping] = useState<Record<string, number>>({});
  const [separateIdentity, setSeparateIdentity] = useState(false);
  const openingFields = getOpeningFields(accountType, separateIdentity);
  const [headerRow, setHeaderRow] = useState<number>(0);
  const [validation, setValidation] = useState<OpeningValidationV5 | null>(null);

  const [busy, setBusy] = useState("");
  const [progressPct, setProgressPct] = useState(0);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [error, setError] = useState("");

  const request = useRef<AbortController | null>(null);
  const locked = useRef(false);
  const progressTimer = useRef<ReturnType<typeof setInterval> | null>(null);

  const stopProgress = (finalPct = 0) => {
    if (progressTimer.current) {
      clearInterval(progressTimer.current);
      progressTimer.current = null;
    }
    setProgressPct(finalPct);
    if (finalPct === 0) setElapsedSec(0);
  };

  const startProgress = (initialPct: number, maxCap: number, stepMs = 450) => {
    stopProgress(initialPct);
    const startedAt = Date.now();
    progressTimer.current = setInterval(() => {
      setElapsedSec(Math.floor((Date.now() - startedAt) / 1000));
      setProgressPct((prev) => {
        if (prev >= maxCap) return prev;
        const remaining = maxCap - prev;
        const inc = Math.max(1, Math.round(remaining * 0.14));
        return Math.min(maxCap, prev + inc);
      });
    }, stepMs);
  };

  useEffect(() => {
    return () => {
      if (progressTimer.current) {
        clearInterval(progressTimer.current);
        progressTimer.current = null;
      }
    };
  }, []);

  useEffect(() => {
    if (isOpen) {
      if (initialFile) {
        setFile(initialFile);
        void handleInspect(initialFile);
      } else {
        setStep(0);
        setFile(null);
        setPreview(null);
        setValidation(null);
        setError("");
      }
    } else {
      request.current?.abort();
      setFile(null);
      setStep(0);
      setPreview(null);
      setValidation(null);
      setError("");
    }
  }, [isOpen, initialFile]);

  const handleInspect = async (selectedFile: File, customHeader?: number) => {
    if (!selectedFile || locked.current) return;
    locked.current = true;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;

    setBusy("Analisando estrutura da planilha de saldo anterior...");
    startProgress(12, 88, 350);
    setError("");

    try {
      const res = await previewOpeningV5(
        jobId,
        selectedFile,
        typeof customHeader === "number" ? customHeader : undefined,
        controller.signal
      );
      setProgressPct(100);

      setPreview(res);
      setHeaderRow(res.header_row);

      const detected = res.mapping;
      const preMapped: Record<string, number> = {};
      const natureColumn = detected[isReceivable ? "debit" : "credit"];
      const openAmount = detected.signed_amount ?? natureColumn ?? detected.open_amount ?? detected.value ?? detected.amount;
      const settlement = detected.signed_amount === undefined
        ? detected.settlement ?? (natureColumn === undefined ? undefined : detected[isReceivable ? "credit" : "debit"])
        : undefined;
      const separate = detected.nf_supplier === undefined && (detected.nf !== undefined || detected.supplier !== undefined);
      for (const field of getOpeningFields(accountType, separate)) {
        const column = field.key === "open_amount" ? openAmount : field.key === "settlement" ? settlement : detected[field.key];
        if (typeof column === "number" && (field.key !== "settlement" || column !== openAmount)) {
          preMapped[field.key] = column;
        }
      }
      setSeparateIdentity(separate);
      setMapping(preMapped);
      setStep(1);
    } catch (err: any) {
      if (err.name !== "AbortError") {
        setError(err.message || "Erro ao ler a planilha.");
      }
    } finally {
      locked.current = false;
      stopProgress(0);
      setBusy("");
    }
  };

  const handleChooseFile = (selected: File | null) => {
    if (!selected) return;
    setFile(selected);
    void handleInspect(selected);
  };

  const changeColumn = (field: string, valStr: string) => {
    setValidation(null);
    if (valStr === "") {
      const next = { ...mapping };
      delete next[field];
      setMapping(next);
    } else {
      setMapping(prev => ({
        ...prev,
        [field]: Number(valStr)
      }));
    }
  };

  const isMappingValid = () => {
    if (typeof mapping.date !== "number") return false;
    if (typeof mapping.open_amount !== "number") return false;
    if (typeof mapping.history !== "number") return false;

    // Check for duplicates among assigned columns
    const assigned = Object.entries(mapping)
      .filter(([field, column]) => field !== "nf_supplier" || column !== mapping.history)
      .map(([, column]) => column);
    const unique = new Set(assigned).size === assigned.length;
    return unique;
  };

  const toggleIdentityMapping = () => {
    setMapping(current => {
      const next = { ...current };
      for (const field of separateIdentity ? ["nf", "supplier"] : ["nf_supplier"]) delete next[field];
      return next;
    });
    setSeparateIdentity(!separateIdentity);
    setValidation(null);
  };

  const handleValidate = async () => {
    if (!file || !isMappingValid() || locked.current) return;
    locked.current = true;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;

    setBusy("Validando títulos do saldo anterior...");
    startProgress(10, 90, 400);
    setError("");

    try {
      const res = await validateOpeningV5(
        jobId,
        file,
        headerRow,
        mapping,
        controller.signal
      );
      setProgressPct(100);
      setValidation(res);
      setStep(2);
    } catch (err: any) {
      if (err.name !== "AbortError") {
        setError(err.message || "Erro ao validar planilha.");
      }
    } finally {
      locked.current = false;
      stopProgress(0);
      setBusy("");
    }
  };

  const handleConfirm = async () => {
    if (!file || !validation || locked.current) return;
    locked.current = true;
    const totalCount = validation.count || 0;
    setBusy(
      totalCount > 0
        ? `Enviando e gravando ${totalCount.toLocaleString("pt-BR")} títulos do saldo anterior...`
        : "Enviando e gravando lançamentos do saldo anterior..."
    );
    startProgress(8, 74, 450);
    setError("");

    try {
      await attachOpening(jobId, file, headerRow, mapping);
      setProgressPct(78);
      setBusy("Atualizando composição e cruzando sugestões inteligentes...");
      startProgress(78, 96, 400);
      await onSuccess();
      stopProgress(100);
      onClose();
    } catch (err: any) {
      setError(err.message || "Erro ao confirmar importação do saldo anterior.");
    } finally {
      locked.current = false;
      stopProgress(0);
      setBusy("");
    }
  };

  if (!isOpen) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 backdrop-blur-xs p-4"
    >
      <div className="bg-white rounded-2xl shadow-2xl max-w-3xl w-full flex flex-col max-h-[90vh] overflow-hidden border border-slate-200">
        {/* Header */}
        <div className="px-6 py-4 border-b border-slate-100 flex justify-between items-center bg-slate-50/80">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-blue-100 text-blue-700 flex items-center justify-center font-bold">
              <UploadCloud className="w-5 h-5 text-blue-600" />
            </div>
            <div>
              <h2 className="text-base font-bold text-slate-900">
                Importar Saldo Anterior ({isReceivable ? "Clientes" : "Fornecedores"})
              </h2>
              <p className="text-xs text-slate-500">
                Concilia AI · Conciliação de Exercícios Anteriores
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            disabled={!!busy}
            aria-label="Fechar modal"
            className="p-2 rounded-xl text-slate-500 hover:text-slate-700 hover:bg-slate-200/70 disabled:opacity-40 transition-colors"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Wizard Steps indicator */}
        <div className="grid grid-cols-3 gap-3 px-6 pt-4">
          {["Selecionar planilha", "Mapear colunas", "Validar e anexar"].map((label, index) => (
            <div key={label}>
              <div
                className={`h-1.5 rounded-full mb-1.5 transition-colors ${
                  index <= step ? "bg-blue-600" : "bg-slate-200"
                }`}
              />
              <p
                className={`text-xs font-semibold ${
                  index === step ? "text-blue-700 font-bold" : "text-slate-500"
                }`}
              >
                {index + 1}. {label}
              </p>
            </div>
          ))}
        </div>

        {/* Live Progress Banner */}
        {busy && (
          <div className="px-6 pt-3">
            <div className="rounded-xl border border-blue-200 bg-blue-50/90 p-3.5 space-y-2 shadow-2xs">
              <div className="flex items-center justify-between gap-2 text-xs font-bold text-blue-950">
                <span className="flex items-center gap-2 min-w-0">
                  <Loader2 className="w-4 h-4 animate-spin text-blue-600 shrink-0" />
                  <span className="truncate">{busy}</span>
                </span>
                <span className="flex items-center gap-2 shrink-0 font-mono">
                  <span className="text-[11px] font-semibold text-blue-700">{elapsedSec}s</span>
                  <span className="rounded-md bg-white border border-blue-200 px-2 py-0.5 text-blue-900">
                    {progressPct}%
                  </span>
                </span>
              </div>
              <div className="w-full bg-blue-200/70 rounded-full h-2 overflow-hidden">
                <div
                  className="bg-blue-600 h-2 rounded-full transition-all duration-300 ease-out"
                  style={{ width: `${Math.max(5, progressPct)}%` }}
                />
              </div>
            </div>
          </div>
        )}

        {/* Content body */}
        <main className="overflow-y-auto p-6 space-y-4 flex-1">
          {error && (
            <div
              role="alert"
              className="p-4 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 text-sm flex gap-2.5 items-start"
            >
              <AlertCircle className="w-5 h-5 shrink-0 mt-0.5 text-rose-600" />
              <div className="flex-1">
                <p className="font-semibold text-rose-900">Atenção ao importar</p>
                <p className="text-xs text-rose-700 mt-0.5">{error}</p>
              </div>
            </div>
          )}

          {/* STEP 0: Select File */}
          {step === 0 && (
            <div className="space-y-4">
              <label
                className="relative block border-2 border-dashed border-slate-300 rounded-2xl p-10 text-center bg-slate-50 hover:border-blue-500 cursor-pointer transition-colors"
                onDragOver={e => e.preventDefault()}
                onDrop={e => {
                  e.preventDefault();
                  const f = e.dataTransfer.files?.[0];
                  if (f) handleChooseFile(f);
                }}
              >
                <input
                  type="file"
                  accept=".xls,.xlsx,.csv"
                  disabled={!!busy}
                  onChange={e => {
                    const f = e.target.files?.[0];
                    if (f) handleChooseFile(f);
                    e.target.value = "";
                  }}
                  className="absolute inset-0 w-full h-full opacity-0 cursor-pointer"
                />
                <FileSpreadsheet className="w-12 h-12 mx-auto text-blue-600 mb-3" />
                <p className="font-bold text-slate-800 text-base">
                  {file ? file.name : "Clique para selecionar ou arraste a planilha de saldo anterior"}
                </p>
                <p className="text-xs text-slate-500 mt-1">
                  Excel (.xlsx, .xls) ou CSV com títulos e baixas de exercícios anteriores.
                </p>
              </label>

              <div className="bg-blue-50 border border-blue-100 rounded-xl p-4 flex gap-3 text-xs text-blue-800">
                <ShieldCheck className="w-5 h-5 shrink-0 text-blue-600" />
                <p>
                  A planilha será analisada e mapeada na próxima etapa. Você poderá conferir todos os valores e linhas antes da confirmação final.
                </p>
              </div>
            </div>
          )}

          {/* STEP 1: Column Mapping */}
          {step === 1 && preview && (
            <div className="space-y-4">
              <div className="flex flex-wrap justify-between items-center gap-3 bg-slate-50 border border-slate-200 rounded-xl p-3">
                <div>
                  <p className="font-bold text-slate-800 text-sm break-all">{file?.name}</p>
                  <p className="text-xs text-slate-500">
                    {preview.sheet_name && `Aba ${preview.sheet_name} · `}
                    {preview.row_count} linhas · {preview.column_count} colunas identificadas
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setStep(0)}
                  disabled={!!busy}
                  className="text-xs text-blue-600 hover:text-blue-800 font-semibold"
                >
                  Trocar arquivo
                </button>
              </div>

              {/* Header Row selector */}
              <div className="flex flex-wrap items-center gap-3 bg-slate-50 border border-slate-200 rounded-xl p-3">
                <label className="text-xs font-semibold text-slate-700">
                  Linha do cabeçalho na planilha:
                  <select
                    value={headerRow}
                    disabled={!!busy}
                    onChange={e => {
                      const val = Number(e.target.value);
                      setHeaderRow(val);
                      if (file) void handleInspect(file, val);
                    }}
                    className="ml-2 border border-slate-300 rounded-lg px-2.5 py-1.5 bg-white text-xs font-normal"
                  >
                    <option value={0}>Sem cabeçalho (dados iniciam na linha 1)</option>
                    {Array.from({ length: Math.min(10, preview.row_count) }, (_, i) => i + 1).map(num => (
                      <option key={num} value={num}>
                        Linha {num} {num === 1 ? "(padrão)" : ""}
                      </option>
                    ))}
                  </select>
                </label>
                <p className="text-[11px] text-slate-500">
                  Se a planilha não possui títulos de coluna, selecione &quot;Sem cabeçalho&quot;.
                </p>
              </div>

              {/* Mapping Fields */}
              <div>
                <p className="text-xs font-bold text-slate-700 mb-2">Mapeamento dos campos contábeis</p>
                <div className="mb-3 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2">
                  <p className="text-xs font-semibold text-slate-700">Natureza da conta</p>
                  <p className="mt-1 text-sm font-bold text-slate-900">{isReceivable ? "Débito · Débitos a receber" : "Crédito · Créditos a pagar"}</p>
                  <p className="mt-0.5 text-xs text-slate-500">Definida pelo Razão selecionado.</p>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  {openingFields.map(f => (
                    <label key={f.key} className="block text-xs font-medium text-slate-700">
                      <span className="flex items-center justify-between">
                        <span>
                          {f.label} {f.required && <span className="text-rose-500 font-bold" aria-hidden="true">*</span>}
                        </span>
                        <span className="text-[10px] text-slate-400 font-normal">
                          {f.required ? "Obrigatório" : "Opcional"}
                        </span>
                      </span>
                      <select
                        value={mapping[f.key] ?? ""}
                        disabled={!!busy}
                        onChange={e => changeColumn(f.key, e.target.value)}
                        className={`block w-full mt-1 border rounded-xl px-3 py-2 text-xs bg-white ${
                          f.required && typeof mapping[f.key] !== "number"
                            ? "border-amber-300 bg-amber-50/30"
                            : "border-slate-300"
                        }`}
                      >
                        <option value="">
                          {f.required ? "-- Selecione a coluna --" : f.key === "settlement" ? "Sem coluna de baixas" : "Extrair do Histórico"}
                        </option>
                        {preview.columns.map(col => (
                          <option key={col.index} value={col.index}>
                            Coluna {col.letter} {col.header ? `(${col.header})` : ""}
                          </option>
                        ))}
                      </select>
                    </label>
                  ))}
                </div>
                <p className="mt-2 text-xs text-slate-500">Selecione as baixas que ainda precisam ser abatidas do valor informado.</p>
                <button type="button" onClick={toggleIdentityMapping} disabled={!!busy} className="mt-2 text-xs font-semibold text-blue-700 hover:underline disabled:opacity-50">
                  {separateIdentity ? "Usar uma coluna para NF e contraparte" : `Usar colunas separadas para NF e ${counterpartyLabel.toLowerCase()}`}
                </button>
              </div>

              {/* Table Data Preview */}
              <div>
                <p className="text-xs font-bold text-slate-700 mb-1.5">
                  Pré-visualização das primeiras linhas da sua planilha:
                </p>
                <div className="border border-slate-200 rounded-xl overflow-x-auto max-h-48">
                  <table className="w-full text-[11px] text-left border-collapse">
                    <thead>
                      <tr className="bg-slate-100 text-slate-700 font-bold border-b border-slate-200">
                        {preview.columns.map(col => (
                          <th key={col.index} className="p-2 border-r border-slate-200 whitespace-nowrap">
                            Coluna {col.letter}
                            {col.header && <span className="block text-[10px] text-slate-500 font-normal">{col.header}</span>}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {preview.sample_rows.map((rowVals, rIdx) => (
                        <tr key={rIdx} className="border-b border-slate-100 hover:bg-slate-50">
                          {rowVals.map((val, cIdx) => (
                            <td key={cIdx} className="p-2 border-r border-slate-100 text-slate-600 truncate max-w-[200px]">
                              {val}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}

          {/* STEP 2: Validate and Confirm */}
          {step === 2 && validation && (
            <div className="space-y-4">
              <div className="p-4 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 flex items-center gap-3">
                <CheckCircle2 className="w-6 h-6 text-emerald-600 shrink-0" />
                <div>
                  <p className="font-bold text-emerald-900 text-sm">
                    Validação do Saldo Anterior Concluída com Sucesso!
                  </p>
                  <p className="text-xs text-emerald-700">
                    Confira o resumo financeiro dos títulos identificados antes de gravar.
                  </p>
                </div>
              </div>

              {/* Financial comparison cards */}
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
                <div className="bg-slate-50 border border-slate-200 rounded-xl p-3 text-center">
                  <p className="text-[11px] text-slate-500 font-medium">Saldos identificados</p>
                  <p className="text-base font-bold text-slate-800 mt-1">{validation.count}</p>
                </div>
                {validation.open_amount_total !== undefined && (
                  <div className="bg-slate-50 border border-slate-200 rounded-xl p-3 text-center">
                    <p className="text-[11px] text-slate-500 font-medium">{isReceivable ? "Débitos a receber" : "Créditos a pagar"}</p>
                    <p className="text-base font-bold text-slate-800 mt-1">{money(validation.open_amount_total)}</p>
                  </div>
                )}
                {validation.settlement_total !== undefined && (
                  <div className="bg-slate-50 border border-slate-200 rounded-xl p-3 text-center">
                    <p className="text-[11px] text-slate-500 font-medium">{isReceivable ? "Recebimentos" : "Pagamentos"}</p>
                    <p className="text-base font-bold text-slate-800 mt-1">{money(validation.settlement_total)}</p>
                  </div>
                )}
                <div className="bg-slate-50 border border-slate-200 rounded-xl p-3 text-center">
                  <p className="text-[11px] text-slate-500 font-medium">Saldo líquido da planilha</p>
                  <p className="text-base font-bold text-blue-700 mt-1">
                    {money(validation.total_amount)}
                  </p>
                </div>
                <div className="bg-slate-50 border border-slate-200 rounded-xl p-3 text-center">
                  <p className="text-[11px] text-slate-500 font-medium">Saldo Razão</p>
                  <p className="text-base font-bold text-slate-800 mt-1">
                    {money(validation.job_initial_balance)}
                  </p>
                </div>
                <div className="bg-slate-50 border border-slate-200 rounded-xl p-3 text-center">
                  <p className="text-[11px] text-slate-500 font-medium">Diferença</p>
                  <p
                    className={`text-base font-bold mt-1 ${
                      Number(validation.difference) === 0 ? "text-emerald-600" : "text-amber-600"
                    }`}
                  >
                    {money(validation.difference)}
                  </p>
                </div>
              </div>

              {/* Parsed rows preview */}
              <div>
                <p className="text-xs font-bold text-slate-700 mb-1.5">
                  Lançamentos identificados prontos para cruzamento:
                </p>
                <div className="border border-slate-200 rounded-xl overflow-x-auto max-h-52">
                  <table className="w-full text-xs text-left border-collapse">
                    <thead>
                      <tr className="bg-slate-100 text-slate-700 font-bold border-b border-slate-200">
                        <th className="p-2.5">Data</th>
                        <th className="p-2.5">NF</th>
                        <th className="p-2.5">Histórico / {counterpartyLabel}</th>
                        <th className="p-2.5 text-right">Saldo líquido</th>
                      </tr>
                    </thead>
                    <tbody>
                      {validation.sample.map((row, idx) => (
                        <tr key={idx} className="border-b border-slate-100 hover:bg-slate-50">
                          <td className="p-2.5 text-slate-600 font-mono text-[11px]">{formatAccountingDate(row.trans_date)}</td>
                          <td className="p-2.5 font-bold text-blue-700">{row.extracted_nf || "S/N"}</td>
                          <td className="p-2.5 text-slate-700 truncate max-w-xs">{row.history}</td>
                          <td className="p-2.5 text-right font-bold text-slate-800">
                            {money(row.value)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}
        </main>

        {/* Footer actions */}
        <footer className="px-6 py-4 border-t border-slate-100 flex justify-between items-center bg-slate-50/60">
          <div>
            {step === 1 && (
              <button
                type="button"
                onClick={() => setStep(0)}
                disabled={!!busy}
                className="px-4 py-2 rounded-xl border border-slate-200 text-slate-600 text-xs font-semibold hover:bg-slate-100 disabled:opacity-40 inline-flex items-center gap-1.5"
              >
                <ArrowLeft className="w-3.5 h-3.5" />
                Voltar
              </button>
            )}
            {step === 2 && (
              <button
                type="button"
                onClick={() => setStep(1)}
                disabled={!!busy}
                className="px-4 py-2 rounded-xl border border-slate-200 text-slate-600 text-xs font-semibold hover:bg-slate-100 disabled:opacity-40 inline-flex items-center gap-1.5"
              >
                <ArrowLeft className="w-3.5 h-3.5" />
                Ajustar mapeamento
              </button>
            )}
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              disabled={!!busy}
              className="px-4 py-2 rounded-xl text-slate-600 text-xs font-semibold hover:bg-slate-100 disabled:opacity-40"
            >
              Cancelar
            </button>

            {step === 1 && (
              <button
                type="button"
                onClick={handleValidate}
                disabled={!!busy || !isMappingValid()}
                className="px-5 py-2 rounded-xl bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold disabled:opacity-40 inline-flex items-center gap-2 shadow-sm"
              >
                {busy ? (
                  <>
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    <span>Validando {progressPct}%...</span>
                  </>
                ) : (
                  <>
                    <span>Avançar para validação</span>
                    <ArrowRight className="w-3.5 h-3.5" />
                  </>
                )}
              </button>
            )}

            {step === 2 && (
              <button
                type="button"
                onClick={handleConfirm}
                disabled={!!busy}
                className="px-5 py-2 rounded-xl bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold disabled:opacity-40 inline-flex items-center gap-2 shadow-sm"
              >
                {busy ? (
                  <>
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    <span>Gravando {progressPct}%...</span>
                  </>
                ) : (
                  <>
                    <Check className="w-4 h-4" />
                    <span>Confirmar e Conciliar Saldo Anterior</span>
                  </>
                )}
              </button>
            )}
          </div>
        </footer>
      </div>
    </div>
  );
};
