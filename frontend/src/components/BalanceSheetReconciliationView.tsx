"use client";

import React, { useState, useEffect, useMemo, useRef } from "react";
import {
  FileSpreadsheet,
  Upload,
  Download,
  CheckCircle2,
  AlertTriangle,
  Search,
  ArrowRight,
  ArrowLeft,
  Plus,
  Trash2,
  Building2,
  Calendar,
  ExternalLink,
  Layers,
  Loader2,
  FileText,
  Sparkles,
  RotateCcw
} from "lucide-react";
import {
  uploadBalanceSheet,
  exportBalanceSheetExcel,
  getStoredAuthUser,
  BalanceSheetAccount,
  BalanceSheetMetadata,
  BalanceSheetFicha,
  FichaItem
} from "@/lib/api";

type SubTab = "painel" | "capa" | "balancete" | "fichas";

function getTodayIso(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function formatBrDate(isoOrBr: string | undefined): string {
  if (!isoOrBr) return new Date().toLocaleDateString("pt-BR");
  const m = isoOrBr.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (m) return `${m[3]}/${m[2]}/${m[1]}`;
  return isoOrBr;
}

export default function BalanceSheetReconciliationView() {
  const [subTab, setSubTab] = useState<SubTab>("painel");
  const [loading, setLoading] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [uploadedFilename, setUploadedFilename] = useState<string>("");

  // Isolated per-user localStorage key
  const storageKey = useMemo(() => {
    const user = getStoredAuthUser();
    return `concilia_ai_mapa_v2_${user?.id || "anon"}`;
  }, []);

  // 1. Capa metadata (auto-extracted from balancete + today's date)
  const [metadata, setMetadata] = useState<BalanceSheetMetadata>({
    company_name: "",
    cnpj: "",
    period: "",
    reconciliation_date: getTodayIso(),
    preparer: getStoredAuthUser()?.name || "",
    reviewer: "",
    review_date: "",
  });

  // 2. Balance sheet rows & analytical fichas (Groups 1 and 2)
  const [accounts, setAccounts] = useState<BalanceSheetAccount[]>([]);
  const [fichas, setFichas] = useState<Record<string, BalanceSheetFicha>>({});
  const [selectedAccountCode, setSelectedAccountCode] = useState<string>("");

  // Search & filters
  const [searchTerm, setSearchTerm] = useState("");
  const [groupFilter, setGroupFilter] = useState<"ALL" | "1" | "2">("ALL");
  const [balanceteSearch, setBalanceteSearch] = useState("");
  const [fichaSidebarSearch, setFichaSidebarSearch] = useState("");

  const fileInputRef = useRef<HTMLInputElement>(null);

  // Auto-clear success messages
  useEffect(() => {
    if (!successMsg) return;
    const t = setTimeout(() => setSuccessMsg(null), 6000);
    return () => clearTimeout(t);
  }, [successMsg]);

  // Restore saved state for current user
  useEffect(() => {
    try {
      const saved = localStorage.getItem(storageKey);
      if (saved) {
        const parsed = JSON.parse(saved);
        if (parsed.metadata) setMetadata(parsed.metadata);
        if (Array.isArray(parsed.accounts)) setAccounts(parsed.accounts);
        if (parsed.fichas) setFichas(parsed.fichas);
        if (parsed.selectedAccountCode) setSelectedAccountCode(parsed.selectedAccountCode);
        if (parsed.uploadedFilename) setUploadedFilename(parsed.uploadedFilename);
      }
    } catch {
      // ignore corrupted storage
    }
  }, [storageKey]);

  // Persist current user's draft locally
  useEffect(() => {
    if (accounts.length === 0) return;
    try {
      localStorage.setItem(
        storageKey,
        JSON.stringify({
          metadata,
          accounts,
          fichas,
          selectedAccountCode,
          uploadedFilename,
          saved_at: new Date().toISOString(),
        })
      );
    } catch {
      // ignore storage quota
    }
  }, [storageKey, metadata, accounts, fichas, selectedAccountCode, uploadedFilename]);

  // Analytical accounts from Groups 1 (Ativo) and 2 (Passivo / PL)
  const analyticalAccounts = useMemo(() => {
    return accounts.filter(
      (a) =>
        a.is_analytical &&
        (a.classification.startsWith("1") || a.classification.startsWith("2")) &&
        // Saldo Atual zerado: não cria aba/ficha de conciliação
        Math.round((Number(a.final_balance) || 0) * 100) !== 0
    );
  }, [accounts]);

  const analyticalCodesSet = useMemo(() => {
    return new Set(analyticalAccounts.map((a) => a.code));
  }, [analyticalAccounts]);

  // Real-time ficha math
  const getFichaMetrics = (code: string) => {
    const account = accounts.find((a) => a.code === code);
    const ficha = fichas[code];
    if (!account) return null;

    const items = ficha?.items || [];
    const sumDebit = Math.round(items.reduce((acc, it) => acc + (Number(it.debit) || 0), 0) * 100) / 100;
    const sumCredit = Math.round(items.reduce((acc, it) => acc + (Number(it.credit) || 0), 0) * 100) / 100;

    const concDebit = sumDebit > sumCredit ? Math.round((sumDebit - sumCredit) * 100) / 100 : 0;
    const concCredit = sumCredit > sumDebit ? Math.round((sumCredit - sumDebit) * 100) / 100 : 0;

    const bsBalance = Number(account.final_balance) || 0;
    const bsDebit = bsBalance >= 0 ? Math.round(Math.abs(bsBalance) * 100) / 100 : 0;
    const bsCredit = bsBalance < 0 ? Math.round(Math.abs(bsBalance) * 100) / 100 : 0;

    const diffDebit = Math.round((concDebit - bsDebit) * 100) / 100;
    const diffCredit = Math.round((concCredit - bsCredit) * 100) / 100;
    const isBalanced = diffDebit === 0 && diffCredit === 0;
    // Regra: sem documento suporte anexado, a observação é obrigatória
    const hasSupport =
      (ficha?.documents?.length || 0) > 0 || (ficha?.observations || "").trim().length > 0;
    const isReconciled = isBalanced && hasSupport;

    return {
      isBalanced,
      hasSupport,
      sumDebit,
      sumCredit,
      concDebit,
      concCredit,
      bsDebit,
      bsCredit,
      diffDebit,
      diffCredit,
      isReconciled,
    };
  };

  // Summary KPIs
  const summaryMetrics = useMemo(() => {
    let reconciled = 0;
    let ativoCount = 0;
    let passivoCount = 0;
    let totalAtivo = 0;
    let totalPassivo = 0;

    analyticalAccounts.forEach((acc) => {
      const m = getFichaMetrics(acc.code);
      if (m?.isReconciled) reconciled += 1;
      if (acc.classification.startsWith("1")) {
        ativoCount += 1;
        totalAtivo += Number(acc.final_balance) || 0;
      } else if (acc.classification.startsWith("2")) {
        passivoCount += 1;
        totalPassivo += Number(acc.final_balance) || 0;
      }
    });

    const total = analyticalAccounts.length;
    const percent = total > 0 ? Math.round((reconciled / total) * 100) : 0;
    return {
      total,
      reconciled,
      pending: total - reconciled,
      ativoCount,
      passivoCount,
      totalAtivo,
      totalPassivo,
      percent,
    };
  }, [analyticalAccounts, fichas]);

  // Open a specific account's Ficha tab directly
  const openAccountFicha = (code: string) => {
    setSelectedAccountCode(code);
    setSubTab("fichas");
  };

  // Handle Balancete Upload
  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;

    setLoading(true);
    setError(null);
    setSuccessMsg(null);

    try {
      const data = await uploadBalanceSheet(file);
      const parsedMeta = data.metadata || {
        company_name: (data as any).company_name || "",
        cnpj: (data as any).cnpj || "",
        period: (data as any).period || "",
      };

      const rawAccounts: BalanceSheetAccount[] = (data.accounts || (data as any).all_rows || []).map((a: any) => ({
        code: String(a.code || "").trim(),
        classification: String(a.classification || "").trim(),
        description: String(a.description || "").trim(),
        initial_balance: Number(a.initial_balance) || 0,
        debit: Number(a.debit) || 0,
        credit: Number(a.credit) || 0,
        final_balance: Number(a.final_balance ?? a.current_balance) || 0,
        indicator: (a.indicator || a.nature || (Number(a.final_balance ?? a.current_balance) >= 0 ? "D" : "C")) as "D" | "C",
        is_analytical: Boolean(a.is_analytical),
        group: Number(a.group) || Number(String(a.classification || "0")[0]) || 0,
      }));

      const anaList = rawAccounts.filter(
        (a) =>
          a.is_analytical &&
          (a.classification.startsWith("1") || a.classification.startsWith("2")) &&
          Math.round((Number(a.final_balance) || 0) * 100) !== 0
      );

      if (rawAccounts.length === 0 || anaList.length === 0) {
        throw new Error(
          "Nenhuma conta analítica de Ativo (grupo 1) ou Passivo (grupo 2) com saldo atual diferente de zero foi encontrada neste arquivo. Verifique se é um Balancete Q-MAX (.xls ou .xlsx)."
        );
      }

      const todayIso = getTodayIso();
      const refDate = parsedMeta.period && parsedMeta.period.includes("-")
        ? parsedMeta.period.split("-").pop()?.trim() || formatBrDate(todayIso)
        : formatBrDate(todayIso);

      setMetadata((prev) => ({
        ...prev,
        company_name: parsedMeta.company_name || prev.company_name,
        cnpj: parsedMeta.cnpj || prev.cnpj,
        period: parsedMeta.period || prev.period,
        reconciliation_date: todayIso,
        preparer: prev.preparer || getStoredAuthUser()?.name || "",
      }));

      setAccounts(rawAccounts);
      setUploadedFilename(file.name);

      // Initialize clean fichas (ready for Excel export without forcing manual filling on the site)
      const newFichas: Record<string, BalanceSheetFicha> = {};
      anaList.forEach((acc) => {
        newFichas[acc.code] = {
          code: acc.code,
          classification: acc.classification,
          description: acc.description,
          balance_sheet_balance: acc.final_balance,
          indicator: acc.indicator,
          items: [
            {
              id: "fixed_1",
              date: refDate,
              description: "SALDO CONFORME DOC. SUPORTE",
              debit: 0,
              credit: 0,
            },
          ],
          documents: [],
          observations: "",
        };
      });

      setFichas(newFichas);
      setSelectedAccountCode(anaList[0].code);
      setSubTab("painel");
      setSuccessMsg(
        `Balancete carregado! ${anaList.length} fichas de conciliação criadas (Ativo e Passivo). Você já pode conferir ou clicar em "Exportar Mapa Excel".`
      );
    } catch (err: any) {
      setError(err.message || "Erro ao ler o balancete.");
    } finally {
      setLoading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  // Clear current balancete
  const handleClearMap = () => {
    setAccounts([]);
    setFichas({});
    setSelectedAccountCode("");
    setUploadedFilename("");
    setMetadata({
      company_name: "",
      cnpj: "",
      period: "",
      reconciliation_date: getTodayIso(),
      preparer: getStoredAuthUser()?.name || "",
      reviewer: "",
      review_date: "",
    });
    try {
      localStorage.removeItem(storageKey);
    } catch {}
    setSubTab("painel");
  };

  // Export complete Excel Map (Capa + Fichas de Conciliação + Balancete + 1 aba por conta com links e fórmulas)
  const handleExportExcel = async () => {
    if (accounts.length === 0) {
      setError("Importe um balancete primeiro para gerar o Mapa em Excel.");
      return;
    }

    setExporting(true);
    setError(null);
    try {
      const orderedFichas = analyticalAccounts.map((acc) => {
        const existing = fichas[acc.code];
        return (
          existing || {
            code: acc.code,
            classification: acc.classification,
            description: acc.description,
            balance_sheet_balance: acc.final_balance,
            indicator: acc.indicator,
            items: [],
            documents: [],
          }
        );
      });

      const projectData = {
        metadata: {
          ...metadata,
          reconciliation_date: formatBrDate(metadata.reconciliation_date),
        },
        accounts,
        fichas: orderedFichas,
      };

      const blob = await exportBalanceSheetExcel(projectData);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const safeName = (metadata.company_name || "Empresa").replace(/[^a-zA-Z0-9]/g, "_").slice(0, 35);
      a.download = `Mapa_Conciliacao_${safeName}.xlsx`;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);

      setSuccessMsg(
        `Mapa Excel gerado com sucesso! Contém Capa, Fichas de Conciliação, Balancete e ${orderedFichas.length} abas individuais com hiperlinks e fórmulas.`
      );
    } catch (err: any) {
      setError(err.message || "Erro ao exportar o Mapa de Conciliação em Excel.");
    } finally {
      setExporting(false);
    }
  };

  // Optional editing inside Ficha tab
  const handleAddItem = (code: string) => {
    setFichas((prev) => {
      const f = prev[code];
      if (!f) return prev;
      const newItem: FichaItem = {
        id: `item_${Date.now()}`,
        date: formatBrDate(metadata.reconciliation_date),
        description: "",
        debit: 0,
        credit: 0,
      };
      return { ...prev, [code]: { ...f, items: [...f.items, newItem] } };
    });
  };

  const handleUpdateItem = (code: string, itemId: string, field: keyof FichaItem, value: any) => {
    setFichas((prev) => {
      const f = prev[code];
      if (!f) return prev;
      return {
        ...prev,
        [code]: {
          ...f,
          items: f.items.map((it) => (it.id === itemId ? { ...it, [field]: value } : it)),
        },
      };
    });
  };

  const handleRemoveItem = (code: string, itemId: string) => {
    setFichas((prev) => {
      const f = prev[code];
      if (!f) return prev;
      return {
        ...prev,
        [code]: { ...f, items: f.items.filter((it) => it.id !== itemId) },
      };
    });
  };

  const handleUpdateObservations = (code: string, value: string) => {
    setFichas((prev) => {
      const f = prev[code];
      if (!f) return prev;
      return { ...prev, [code]: { ...f, observations: value } };
    });
  };

  const handleAddDocuments = (code: string, files: FileList | null) => {
    if (!files || files.length === 0) return;
    const nowIso = new Date().toLocaleString("pt-BR");
    const docs = Array.from(files).map((file, i) => ({
      id: `doc_${Date.now()}_${i}`,
      name: file.name,
      size: file.size,
      type: file.type,
      uploaded_at: nowIso,
    }));
    setFichas((prev) => {
      const f = prev[code];
      if (!f) return prev;
      return { ...prev, [code]: { ...f, documents: [...(f.documents || []), ...docs] } };
    });
  };

  const handleRemoveDocument = (code: string, docId: string) => {
    setFichas((prev) => {
      const f = prev[code];
      if (!f) return prev;
      return { ...prev, [code]: { ...f, documents: (f.documents || []).filter((d) => d.id !== docId) } };
    });
  };

  const handleFillFromBalanceSheet = (code: string) => {
    const acc = accounts.find((a) => a.code === code);
    if (!acc) return;
    const deb = acc.final_balance >= 0 ? Math.abs(acc.final_balance) : 0;
    const cred = acc.final_balance < 0 ? Math.abs(acc.final_balance) : 0;
    setFichas((prev) => {
      const f = prev[code];
      if (!f || f.items.length === 0) return prev;
      const updated = f.items.map((it, idx) =>
        idx === 0 ? { ...it, debit: deb, credit: cred } : it
      );
      return { ...prev, [code]: { ...f, items: updated } };
    });
  };

  // Filtered lists
  const filteredPainelAccounts = useMemo(() => {
    const term = searchTerm.trim().toLowerCase();
    return analyticalAccounts.filter((acc) => {
      if (groupFilter !== "ALL" && !acc.classification.startsWith(groupFilter)) return false;
      if (!term) return true;
      return (
        acc.code.toLowerCase().includes(term) ||
        acc.classification.toLowerCase().includes(term) ||
        acc.description.toLowerCase().includes(term)
      );
    });
  }, [analyticalAccounts, groupFilter, searchTerm]);

  const filteredBalanceteRows = useMemo(() => {
    const term = balanceteSearch.trim().toLowerCase();
    if (!term) return accounts;
    return accounts.filter(
      (acc) =>
        acc.code.toLowerCase().includes(term) ||
        acc.classification.toLowerCase().includes(term) ||
        acc.description.toLowerCase().includes(term)
    );
  }, [accounts, balanceteSearch]);

  const filteredSidebarAccounts = useMemo(() => {
    const term = fichaSidebarSearch.trim().toLowerCase();
    if (!term) return analyticalAccounts;
    return analyticalAccounts.filter(
      (acc) =>
        acc.code.toLowerCase().includes(term) ||
        acc.classification.toLowerCase().includes(term) ||
        acc.description.toLowerCase().includes(term)
    );
  }, [analyticalAccounts, fichaSidebarSearch]);

  const currentAccount = analyticalAccounts.find((a) => a.code === selectedAccountCode) || analyticalAccounts[0];
  const currentFicha = currentAccount ? fichas[currentAccount.code] : null;
  const currentMetrics = currentAccount ? getFichaMetrics(currentAccount.code) : null;
  const currentIndex = analyticalAccounts.findIndex((a) => a.code === currentAccount?.code);

  const fmtCurrency = (val: number | undefined) => {
    if (val === undefined || isNaN(val)) return "0,00";
    return val.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };

  return (
    <div className="space-y-5">
      {/* Hidden File Input */}
      <input
        type="file"
        ref={fileInputRef}
        onChange={handleFileUpload}
        accept=".xlsx,.xls,.csv"
        className="hidden"
      />

      {/* TOP HEADER & 4 CLEAN TABS */}
      <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="flex items-center space-x-3">
            <div className="w-11 h-11 rounded-xl bg-emerald-50 border border-emerald-200 flex items-center justify-center text-emerald-700 shrink-0">
              <FileSpreadsheet className="w-6 h-6" />
            </div>
            <div>
              <div className="flex items-center space-x-2">
                <h1 className="text-lg font-black text-slate-900 tracking-tight">
                  Mapa de Conciliação Contábil
                </h1>
                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-100 text-emerald-800">
                  Grupos 1 e 2 • Excel c/ Links
                </span>
              </div>
              <p className="text-xs text-slate-500 mt-0.5">
                {metadata.company_name
                  ? `${metadata.company_name}${metadata.cnpj ? ` • CNPJ: ${metadata.cnpj}` : ""}${metadata.period ? ` • ${metadata.period}` : ""}`
                  : "Anexe o balancete para gerar automaticamente a Capa, o Balancete com links e todas as Fichas de Conciliação em Excel."}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={() => fileInputRef.current?.click()}
              disabled={loading || exporting}
              className="inline-flex items-center space-x-2 px-4 py-2 rounded-xl text-xs font-bold bg-blue-600 text-white hover:bg-blue-700 transition shadow-sm disabled:opacity-50"
            >
              {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Upload className="w-4 h-4" />}
              <span>{accounts.length > 0 ? "Anexar Outro Balancete" : "Anexar Balancete (.xls / .xlsx)"}</span>
            </button>

            {accounts.length > 0 && (
              <>
                <button
                  onClick={handleExportExcel}
                  disabled={loading || exporting}
                  className="inline-flex items-center space-x-2 px-4 py-2 rounded-xl text-xs font-bold bg-emerald-600 text-white hover:bg-emerald-700 transition shadow-sm disabled:opacity-50"
                >
                  {exporting ? <Loader2 className="w-4 h-4 animate-spin" /> : <Download className="w-4 h-4" />}
                  <span>Exportar Mapa Excel ({analyticalAccounts.length} abas)</span>
                </button>

                <button
                  onClick={handleClearMap}
                  disabled={loading || exporting}
                  title="Limpar balancete atual"
                  className="inline-flex items-center space-x-1.5 px-3 py-2 rounded-xl text-xs font-semibold bg-slate-100 text-slate-600 hover:bg-slate-200 transition"
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                  <span>Limpar</span>
                </button>
              </>
            )}
          </div>
        </div>

        {/* ALERTS */}
        {error && (
          <div className="mt-4 p-3.5 rounded-xl bg-rose-50 border border-rose-200 flex items-center justify-between text-xs text-rose-700">
            <div className="flex items-center space-x-2">
              <AlertTriangle className="w-4 h-4 text-rose-500 shrink-0" />
              <span>{error}</span>
            </div>
            <button onClick={() => setError(null)} className="text-rose-500 hover:text-rose-800 font-bold px-1">×</button>
          </div>
        )}
        {successMsg && (
          <div className="mt-4 p-3.5 rounded-xl bg-emerald-50 border border-emerald-200 flex items-center justify-between text-xs text-emerald-800">
            <div className="flex items-center space-x-2">
              <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
              <span>{successMsg}</span>
            </div>
            <button onClick={() => setSuccessMsg(null)} className="text-emerald-600 hover:text-emerald-900 font-bold px-1">×</button>
          </div>
        )}

        {/* EXACTLY THE 4 REQUESTED SUB-TABS */}
        <div className="flex items-center space-x-1 mt-5 border-b border-slate-200 overflow-x-auto">
          {[
            { id: "painel", label: "1. Painel e Resumo", count: analyticalAccounts.length },
            { id: "capa", label: "2. Capa e Informações" },
            { id: "balancete", label: "3. Aba Balancete", count: accounts.length },
            { id: "fichas", label: "4. Ficha de Conciliação", badge: currentAccount?.code },
          ].map((t) => (
            <button
              key={t.id}
              onClick={() => setSubTab(t.id as SubTab)}
              className={`flex items-center space-x-2 px-4 py-2.5 text-xs font-bold border-b-2 transition whitespace-nowrap ${
                subTab === t.id
                  ? "border-blue-600 text-blue-600 bg-blue-50/50"
                  : "border-transparent text-slate-500 hover:text-slate-900 hover:border-slate-300"
              }`}
            >
              <span>{t.label}</span>
              {t.count !== undefined && t.count > 0 && (
                <span
                  className={`px-1.5 py-0.5 rounded-full text-[10px] font-mono ${
                    subTab === t.id ? "bg-blue-600 text-white" : "bg-slate-100 text-slate-600"
                  }`}
                >
                  {t.count}
                </span>
              )}
              {t.badge && (
                <span className="px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-800 text-[10px] font-mono">
                  Cód. {t.badge}
                </span>
              )}
            </button>
          ))}
        </div>
      </div>

      {/* ===================================================================== */}
      {/* ABA 1: PAINEL E RESUMO (UPLOAD + ÍNDICE CLICÁVEL DAS FICHAS CRIADAS)  */}
      {/* ===================================================================== */}
      {subTab === "painel" && (
        <>
          {accounts.length === 0 ? (
            <div className="bg-white rounded-2xl border-2 border-dashed border-slate-300 p-12 text-center max-w-2xl mx-auto space-y-4">
              <div className="w-16 h-16 rounded-2xl bg-blue-50 border border-blue-100 flex items-center justify-center text-blue-600 mx-auto">
                <Upload className="w-8 h-8" />
              </div>
              <div>
                <h3 className="text-base font-bold text-slate-800">Coloque seu Balancete para gerar o Mapa</h3>
                <p className="text-xs text-slate-500 mt-1.5 max-w-md mx-auto leading-relaxed">
                  Envie o balancete em <strong>.xls</strong> ou <strong>.xlsx</strong> (padrão Q-MAX). O sistema extrai automaticamente a <strong>Capa</strong> (Razão Social, CNPJ, Período e Data de hoje), monta a <strong>Aba Balancete</strong> e cria <strong>uma aba de Ficha de Conciliação para cada conta de Ativo (1) e Passivo (2)</strong> com links clicáveis no Excel.
                </p>
              </div>
              <button
                onClick={() => fileInputRef.current?.click()}
                disabled={loading}
                className="inline-flex items-center space-x-2 px-6 py-3 rounded-xl text-xs font-bold bg-blue-600 text-white hover:bg-blue-700 transition shadow-sm"
              >
                {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Upload className="w-4 h-4" />}
                <span>Selecionar Arquivo do Balancete</span>
              </button>
            </div>
          ) : (
            <div className="space-y-5">
              {/* Resumo rápido */}
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                <div className="bg-white p-4 rounded-xl border border-slate-200 shadow-sm">
                  <span className="text-[11px] font-bold text-slate-500 uppercase tracking-wider">Abas Criadas (Fichas)</span>
                  <p className="text-2xl font-black text-slate-900 mt-1 font-mono">{summaryMetrics.total}</p>
                  <span className="text-[11px] text-slate-400">
                    {summaryMetrics.ativoCount} Ativo (1) • {summaryMetrics.passivoCount} Passivo/PL (2)
                  </span>
                </div>

                <div className="bg-white p-4 rounded-xl border border-slate-200 shadow-sm">
                  <span className="text-[11px] font-bold text-blue-600 uppercase tracking-wider">Ativo Analítico (Grupo 1)</span>
                  <p className="text-xl font-black text-slate-900 mt-1 font-mono">
                    R$ {fmtCurrency(summaryMetrics.totalAtivo)}
                  </p>
                  <span className="text-[11px] text-slate-400">{summaryMetrics.ativoCount} contas analíticas</span>
                </div>

                <div className="bg-white p-4 rounded-xl border border-slate-200 shadow-sm">
                  <span className="text-[11px] font-bold text-indigo-600 uppercase tracking-wider">Passivo / PL (Grupo 2)</span>
                  <p className="text-xl font-black text-slate-900 mt-1 font-mono">
                    R$ {fmtCurrency(summaryMetrics.totalPassivo)}
                  </p>
                  <span className="text-[11px] text-slate-400">{summaryMetrics.passivoCount} contas analíticas</span>
                </div>

                <div className="bg-emerald-50/70 p-4 rounded-xl border border-emerald-200 shadow-sm flex flex-col justify-between">
                  <div>
                    <span className="text-[11px] font-bold text-emerald-700 uppercase tracking-wider">Pronto para Excel</span>
                    <p className="text-xs text-emerald-900 mt-1 font-medium truncate" title={uploadedFilename}>
                      Arquivo: {uploadedFilename || "Balancete importado"}
                    </p>
                  </div>
                  <button
                    onClick={handleExportExcel}
                    disabled={exporting}
                    className="mt-2.5 w-full inline-flex items-center justify-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-bold bg-emerald-600 text-white hover:bg-emerald-700 transition"
                  >
                    {exporting ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
                    <span>Baixar Mapa (.xlsx)</span>
                  </button>
                </div>
              </div>

              {/* Tabela estilo "Fichas de Conciliação" com links clicáveis por código */}
              <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
                <div className="p-4 border-b border-slate-200 flex flex-col md:flex-row md:items-center justify-between gap-3">
                  <div>
                    <h2 className="text-sm font-bold text-slate-900">
                      Fichas de Conciliação Criadas ({filteredPainelAccounts.length})
                    </h2>
                    <p className="text-xs text-slate-500">
                      Clique no <strong>Código</strong> azul ou em <strong>Abrir Ficha</strong> para visualizar a aba da conta. No Excel exportado, todos os códigos são links clicáveis.
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <div className="relative">
                      <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                      <input
                        type="text"
                        placeholder="Buscar conta, código..."
                        value={searchTerm}
                        onChange={(e) => setSearchTerm(e.target.value)}
                        className="pl-8 pr-3 py-1.5 rounded-lg border border-slate-200 text-xs focus:outline-none focus:ring-2 focus:ring-blue-500 w-52"
                      />
                    </div>

                    <div className="flex items-center space-x-1 text-xs">
                      {[
                        { id: "ALL", label: "Todas" },
                        { id: "1", label: "Ativo (1)" },
                        { id: "2", label: "Passivo/PL (2)" },
                      ].map((g) => (
                        <button
                          key={g.id}
                          onClick={() => setGroupFilter(g.id as "ALL" | "1" | "2")}
                          className={`px-2.5 py-1.5 rounded-lg font-semibold transition ${
                            groupFilter === g.id
                              ? "bg-slate-900 text-white"
                              : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                          }`}
                        >
                          {g.label}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>

                <div className="overflow-x-auto max-h-[540px]">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 border-b border-slate-200 text-slate-600 uppercase tracking-wider font-bold sticky top-0 z-10">
                      <tr>
                        <th className="py-2.5 px-4">Conta</th>
                        <th className="py-2.5 px-3 text-center">Código</th>
                        <th className="py-2.5 px-4">Descrição da Conta</th>
                        <th className="py-2.5 px-4 text-right">Saldo (R$)</th>
                        <th className="py-2.5 px-2 text-center">D/C</th>
                        <th className="py-2.5 px-3 text-center">Status</th>
                        <th className="py-2.5 px-4 text-right">Aba da Ficha</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {filteredPainelAccounts.map((acc) => {
                        const m = getFichaMetrics(acc.code);
                        return (
                          <tr key={acc.code} className="hover:bg-blue-50/40 transition">
                            <td className="py-2.5 px-4 font-mono text-slate-700">{acc.classification}</td>
                            <td className="py-2.5 px-3 text-center">
                              <button
                                onClick={() => openAccountFicha(acc.code)}
                                className="font-mono font-bold text-blue-600 underline hover:text-blue-800"
                                title={`Abrir aba da conta ${acc.code}`}
                              >
                                {acc.code}
                              </button>
                            </td>
                            <td className="py-2.5 px-4 font-medium text-slate-900">{acc.description}</td>
                            <td className="py-2.5 px-4 text-right font-mono font-bold text-slate-900">
                              {fmtCurrency(acc.final_balance)}
                            </td>
                            <td className="py-2.5 px-2 text-center font-mono font-bold text-slate-600">
                              {acc.indicator}
                            </td>
                            <td className="py-2.5 px-3 text-center">
                              {m?.isReconciled ? (
                                <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-100 text-emerald-800">
                                  CONCILIADA
                                </span>
                              ) : (
                                <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-100 text-slate-600">
                                  PRONTA P/ EXCEL
                                </span>
                              )}
                            </td>
                            <td className="py-2.5 px-4 text-right">
                              <button
                                onClick={() => openAccountFicha(acc.code)}
                                className="inline-flex items-center space-x-1 text-blue-600 hover:text-blue-800 font-bold"
                              >
                                <span>Abrir Ficha</span>
                                <ExternalLink className="w-3 h-3" />
                              </button>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}
        </>
      )}

      {/* ===================================================================== */}
      {/* ABA 2: CAPA E INFORMAÇÕES (AUTO-PREENCHIDA PELO BALANCETE + DATA HOJE)*/}
      {/* ===================================================================== */}
      {subTab === "capa" && (
        <div className="bg-white rounded-2xl border border-slate-200 p-6 shadow-sm max-w-3xl">
          <div className="flex items-center justify-between pb-4 border-b border-slate-100">
            <div className="flex items-center space-x-2.5">
              <Building2 className="w-5 h-5 text-blue-600" />
              <div>
                <h2 className="text-base font-bold text-slate-900">Capa e Informações do Mapa</h2>
                <p className="text-xs text-slate-500">
                  Preenchida automaticamente ao importar o balancete. Ajuste apenas se desejar alterar algum dado antes de exportar o Excel.
                </p>
              </div>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mt-5 text-xs">
            <div className="md:col-span-2">
              <label className="font-bold text-slate-700 block mb-1">Razão Social</label>
              <input
                type="text"
                value={metadata.company_name}
                onChange={(e) => setMetadata({ ...metadata, company_name: e.target.value })}
                placeholder="Extraído automaticamente do balancete"
                className="w-full px-3.5 py-2.5 rounded-xl border border-slate-200 font-bold text-slate-900 focus:outline-none focus:ring-2 focus:ring-blue-500"
              />
            </div>

            <div>
              <label className="font-bold text-slate-700 block mb-1">CNPJ</label>
              <input
                type="text"
                value={metadata.cnpj}
                onChange={(e) => setMetadata({ ...metadata, cnpj: e.target.value })}
                placeholder="00.000.000/0001-00"
                className="w-full px-3.5 py-2.5 rounded-xl border border-slate-200 font-mono text-slate-900 focus:outline-none focus:ring-2 focus:ring-blue-500"
              />
            </div>

            <div>
              <label className="font-bold text-slate-700 block mb-1">Período</label>
              <input
                type="text"
                value={metadata.period}
                onChange={(e) => setMetadata({ ...metadata, period: e.target.value })}
                placeholder="Ex: 01/01/2026 - 31/12/2026"
                className="w-full px-3.5 py-2.5 rounded-xl border border-slate-200 font-mono text-slate-900 focus:outline-none focus:ring-2 focus:ring-blue-500"
              />
            </div>

            <div>
              <label className="font-bold text-slate-700 block mb-1 flex items-center space-x-1">
                <Calendar className="w-3.5 h-3.5 text-blue-600" />
                <span>Data (Dia da Elaboração)</span>
              </label>
              <input
                type="date"
                value={metadata.reconciliation_date || getTodayIso()}
                onChange={(e) => setMetadata({ ...metadata, reconciliation_date: e.target.value })}
                className="w-full px-3.5 py-2.5 rounded-xl border border-slate-200 font-mono text-slate-900 focus:outline-none focus:ring-2 focus:ring-blue-500"
              />
            </div>

            <div>
              <label className="font-semibold text-slate-500 block mb-1">Responsável (opcional)</label>
              <input
                type="text"
                value={metadata.preparer || ""}
                onChange={(e) => setMetadata({ ...metadata, preparer: e.target.value })}
                placeholder="Nome do analista"
                className="w-full px-3.5 py-2.5 rounded-xl border border-slate-200 text-slate-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
              />
            </div>

            <div className="md:col-span-2">
              <label className="font-semibold text-slate-500 block mb-1">Revisor (opcional)</label>
              <input
                type="text"
                value={metadata.reviewer || ""}
                onChange={(e) => setMetadata({ ...metadata, reviewer: e.target.value })}
                placeholder="Nome do supervisor/revisor"
                className="w-full px-3.5 py-2.5 rounded-xl border border-slate-200 text-slate-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
              />
            </div>
          </div>

          {accounts.length > 0 && (
            <div className="mt-6 pt-4 border-t border-slate-100 flex items-center justify-between">
              <span className="text-xs text-slate-500">
                Os campos da Capa são vinculados automaticamente no cabeçalho de todas as <strong>{analyticalAccounts.length} abas</strong> do Excel.
              </span>
              <button
                onClick={() => setSubTab("balancete")}
                className="inline-flex items-center space-x-1.5 px-4 py-2 rounded-xl text-xs font-bold bg-slate-900 text-white hover:bg-slate-800 transition"
              >
                <span>Ver Aba Balancete</span>
                <ArrowRight className="w-3.5 h-3.5" />
              </button>
            </div>
          )}
        </div>
      )}

      {/* ===================================================================== */}
      {/* ABA 3: ABA BALANCETE (COM LINKS CLICÁVEIS PARA CADA FICHA CRIADA)     */}
      {/* ===================================================================== */}
      {subTab === "balancete" && (
        <>
          {accounts.length === 0 ? (
            <div className="bg-white rounded-2xl border border-slate-200 p-10 text-center text-xs text-slate-500">
              Anexe um balancete na aba <strong>1. Painel e Resumo</strong> para visualizá-lo aqui com links diretos para cada ficha.
            </div>
          ) : (
            <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
              <div className="p-4 border-b border-slate-200 flex flex-col md:flex-row md:items-center justify-between gap-3">
                <div>
                  <h2 className="text-sm font-bold text-slate-900">
                    Balancete Anexado — {metadata.company_name}
                  </h2>
                  <p className="text-xs text-slate-500">
                    Clique no <strong>Código</strong> azul ou no link <strong>Abrir Ficha</strong> de qualquer conta analítica (Ativo 1 / Passivo 2) para ir direto à sua Ficha de Conciliação.
                  </p>
                </div>
                <div className="relative">
                  <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                  <input
                    type="text"
                    placeholder="Filtrar no balancete..."
                    value={balanceteSearch}
                    onChange={(e) => setBalanceteSearch(e.target.value)}
                    className="pl-8 pr-3 py-1.5 rounded-lg border border-slate-200 text-xs focus:outline-none focus:ring-2 focus:ring-blue-500 w-56"
                  />
                </div>
              </div>

              <div className="overflow-x-auto max-h-[620px]">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-900 text-white uppercase tracking-wider font-bold sticky top-0 z-10">
                    <tr>
                      <th className="py-2.5 px-3 text-center">Código</th>
                      <th className="py-2.5 px-4">Classificação</th>
                      <th className="py-2.5 px-4">Descrição da Conta</th>
                      <th className="py-2.5 px-3 text-right">Saldo Anterior</th>
                      <th className="py-2.5 px-3 text-right">Débito</th>
                      <th className="py-2.5 px-3 text-right">Crédito</th>
                      <th className="py-2.5 px-4 text-right">Saldo Atual</th>
                      <th className="py-2.5 px-2 text-center">D/C</th>
                      <th className="py-2.5 px-4 text-center">Link Ficha</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 font-mono">
                    {filteredBalanceteRows.map((acc, idx) => {
                      const hasFicha = acc.is_analytical && analyticalCodesSet.has(acc.code);
                      const isSynthetic = !acc.is_analytical;
                      return (
                        <tr
                          key={`${acc.code}_${acc.classification}_${idx}`}
                          className={isSynthetic ? "bg-slate-50 font-bold" : "hover:bg-blue-50/40 transition"}
                        >
                          <td className="py-2 px-3 text-center">
                            {hasFicha ? (
                              <button
                                onClick={() => openAccountFicha(acc.code)}
                                className="font-bold text-blue-600 underline hover:text-blue-800"
                                title={`Abrir Ficha da conta ${acc.code}`}
                              >
                                {acc.code}
                              </button>
                            ) : (
                              <span className="text-slate-500">{acc.code}</span>
                            )}
                          </td>
                          <td className="py-2 px-4 text-slate-800">{acc.classification}</td>
                          <td className="py-2 px-4 font-sans text-slate-900 max-w-md truncate" title={acc.description}>
                            {acc.description}
                          </td>
                          <td className="py-2 px-3 text-right text-slate-600">{fmtCurrency(acc.initial_balance)}</td>
                          <td className="py-2 px-3 text-right text-slate-600">{fmtCurrency(acc.debit)}</td>
                          <td className="py-2 px-3 text-right text-slate-600">{fmtCurrency(acc.credit)}</td>
                          <td className="py-2 px-4 text-right font-bold text-slate-900">
                            {fmtCurrency(acc.final_balance)}
                          </td>
                          <td className="py-2 px-2 text-center font-bold text-slate-700">{acc.indicator}</td>
                          <td className="py-2 px-4 text-center font-sans">
                            {hasFicha ? (
                              <button
                                onClick={() => openAccountFicha(acc.code)}
                                className="inline-flex items-center space-x-1 px-2.5 py-1 rounded-lg bg-blue-50 text-blue-700 hover:bg-blue-100 text-[11px] font-bold transition"
                              >
                                <span>Ficha {acc.code}</span>
                                <ExternalLink className="w-3 h-3" />
                              </button>
                            ) : (
                              <span className="text-slate-300">—</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </>
      )}

      {/* ===================================================================== */}
      {/* ABA 4: FICHA DE CONCILIAÇÃO (ABAS CONTA A CONTA + VISUALIZAÇÃO FIEL)  */}
      {/* ===================================================================== */}
      {subTab === "fichas" && (
        <>
          {!currentAccount || !currentFicha ? (
            <div className="bg-white rounded-2xl border border-slate-200 p-10 text-center text-xs text-slate-500">
              Anexe um balancete na aba <strong>1. Painel e Resumo</strong> para gerar as fichas conta a conta.
            </div>
          ) : (
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
              {/* Lista lateral das abas criadas (conta a conta) */}
              <div className="lg:col-span-3 bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden flex flex-col max-h-[700px]">
                <div className="p-3 border-b border-slate-200 bg-slate-50">
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-[11px] font-bold text-slate-700 uppercase tracking-wider flex items-center space-x-1.5">
                      <Layers className="w-3.5 h-3.5 text-blue-600" />
                      <span>Abas das Contas ({analyticalAccounts.length})</span>
                    </span>
                  </div>
                  <div className="relative">
                    <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                    <input
                      type="text"
                      placeholder="Ir para conta..."
                      value={fichaSidebarSearch}
                      onChange={(e) => setFichaSidebarSearch(e.target.value)}
                      className="w-full pl-8 pr-2.5 py-1.5 rounded-lg border border-slate-200 text-xs bg-white focus:outline-none focus:ring-2 focus:ring-blue-500"
                    />
                  </div>
                </div>

                <div className="overflow-y-auto divide-y divide-slate-100 flex-1">
                  {filteredSidebarAccounts.map((acc) => {
                    const isActive = acc.code === currentAccount.code;
                    const m = getFichaMetrics(acc.code);
                    return (
                      <button
                        key={acc.code}
                        onClick={() => setSelectedAccountCode(acc.code)}
                        className={`w-full text-left px-3 py-2.5 transition flex items-start justify-between gap-2 ${
                          isActive
                            ? "bg-blue-50 border-l-4 border-l-blue-600"
                            : "hover:bg-slate-50 border-l-4 border-l-transparent"
                        }`}
                      >
                        <div className="min-w-0">
                          <div className="flex items-center space-x-1.5">
                            <span className={`font-mono text-[11px] font-bold ${isActive ? "text-blue-700" : "text-slate-700"}`}>
                              {acc.code}
                            </span>
                            <span className="font-mono text-[10px] text-slate-400 truncate">
                              {acc.classification}
                            </span>
                          </div>
                          <p className="text-[11px] font-medium text-slate-800 truncate mt-0.5" title={acc.description}>
                            {acc.description}
                          </p>
                        </div>
                        <span
                          className={`shrink-0 w-2 h-2 rounded-full mt-1.5 ${
                            m?.isReconciled ? "bg-emerald-500" : "bg-slate-300"
                          }`}
                          title={m?.isReconciled ? "Conciliada" : "Pendente / Pronta para Excel"}
                        />
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Ficha Individual da Conta Selecionada */}
              <div className="lg:col-span-9 space-y-4">
                {/* Navegação rápida entre abas + retorno */}
                <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm flex flex-wrap items-center justify-between gap-3">
                  <div className="flex items-center space-x-2">
                    <button
                      onClick={() => setSubTab("balancete")}
                      className="inline-flex items-center space-x-1 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-100 text-slate-700 hover:bg-slate-200 transition"
                    >
                      <ArrowLeft className="w-3.5 h-3.5" />
                      <span>Voltar ao Balancete</span>
                    </button>
                    <button
                      onClick={() => setSubTab("painel")}
                      className="inline-flex items-center space-x-1 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-100 text-slate-700 hover:bg-slate-200 transition"
                    >
                      <span>Painel</span>
                    </button>
                  </div>

                  <div className="flex items-center space-x-2">
                    <button
                      onClick={() => currentIndex > 0 && setSelectedAccountCode(analyticalAccounts[currentIndex - 1].code)}
                      disabled={currentIndex <= 0}
                      className="inline-flex items-center space-x-1 px-3 py-1.5 rounded-lg text-xs font-bold border border-slate-200 text-slate-700 hover:bg-slate-50 disabled:opacity-40 transition"
                    >
                      <ArrowLeft className="w-3.5 h-3.5" />
                      <span>Anterior</span>
                    </button>
                    <span className="text-xs font-mono text-slate-500 px-1">
                      {currentIndex + 1} / {analyticalAccounts.length}
                    </span>
                    <button
                      onClick={() =>
                        currentIndex < analyticalAccounts.length - 1 &&
                        setSelectedAccountCode(analyticalAccounts[currentIndex + 1].code)
                      }
                      disabled={currentIndex >= analyticalAccounts.length - 1}
                      className="inline-flex items-center space-x-1 px-3 py-1.5 rounded-lg text-xs font-bold border border-slate-200 text-slate-700 hover:bg-slate-50 disabled:opacity-40 transition"
                    >
                      <span>Próxima</span>
                      <ArrowRight className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>

                {/* Cabeçalho + Tabela da Ficha */}
                <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
                  <div className="p-5 border-b border-slate-200 bg-slate-50/70">
                    <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
                      <div>
                        <div className="flex items-center space-x-2">
                          <span className="px-2 py-0.5 rounded bg-slate-900 text-white font-mono text-xs font-bold">
                            Aba {currentAccount.code}
                          </span>
                          <span className="font-mono text-xs font-bold text-slate-600">
                            {currentAccount.classification}
                          </span>
                        </div>
                        <h2 className="text-base font-black text-slate-900 mt-1">
                          {currentAccount.description}
                        </h2>
                        <p className="text-xs text-slate-500 mt-0.5">
                          {metadata.company_name} • Período: {metadata.period || "N/I"} • Data: {formatBrDate(metadata.reconciliation_date)}
                        </p>
                      </div>

                      <div className="flex items-center space-x-2">
                        <span
                          className={`px-3 py-1.5 rounded-xl text-xs font-black ${
                            currentMetrics?.isReconciled
                              ? "bg-emerald-100 text-emerald-800 border border-emerald-200"
                              : "bg-amber-50 text-amber-800 border border-amber-200"
                          }`}
                        >
                          {currentMetrics?.isReconciled
                            ? "CONTA CONCILIADA"
                            : currentMetrics?.isBalanced && !currentMetrics?.hasSupport
                            ? "PENDÊNCIA DE DOC. SUPORTE / OBSERVAÇÃO"
                            : "PENDÊNCIA DE CONCILIAÇÃO"}
                        </span>
                      </div>
                    </div>
                  </div>

                  {/* Ações opcionais de preenchimento rápido */}
                  <div className="px-5 py-3 border-b border-slate-100 flex flex-wrap items-center justify-between gap-2 bg-white">
                    <span className="text-[11px] text-slate-500 flex items-center space-x-1.5">
                      <FileText className="w-3.5 h-3.5 text-slate-400" />
                      <span>Preenchimento opcional no site — você pode exportar direto para preencher no Excel.</span>
                    </span>
                    <div className="flex items-center space-x-2">
                      <button
                        onClick={() => handleFillFromBalanceSheet(currentAccount.code)}
                        className="inline-flex items-center space-x-1 px-2.5 py-1 rounded-lg text-[11px] font-bold bg-blue-50 text-blue-700 hover:bg-blue-100 transition"
                      >
                        <Sparkles className="w-3 h-3" />
                        <span>Copiar Saldo do Balancete</span>
                      </button>
                      <button
                        onClick={() => handleAddItem(currentAccount.code)}
                        className="inline-flex items-center space-x-1 px-2.5 py-1 rounded-lg text-[11px] font-bold bg-slate-100 text-slate-700 hover:bg-slate-200 transition"
                      >
                        <Plus className="w-3 h-3" />
                        <span>Adicionar Linha</span>
                      </button>
                    </div>
                  </div>

                  {/* Tabela de Lançamentos */}
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-900 text-white uppercase tracking-wider font-bold">
                        <tr>
                          <th className="py-2.5 px-4 w-32">Data</th>
                          <th className="py-2.5 px-4">Histórico</th>
                          <th className="py-2.5 px-4 text-right w-36">Débito (R$)</th>
                          <th className="py-2.5 px-4 text-right w-36">Crédito (R$)</th>
                          <th className="py-2.5 px-3 text-center w-14"></th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {currentFicha.items.map((item, idx) => {
                          const isFixed = idx === 0;
                          return (
                            <tr key={item.id} className="hover:bg-slate-50/60">
                              <td className="py-2 px-4">
                                <input
                                  type="text"
                                  value={item.date}
                                  onChange={(e) =>
                                    handleUpdateItem(currentAccount.code, item.id, "date", e.target.value)
                                  }
                                  className="w-full px-2 py-1 rounded border border-slate-200 font-mono text-xs"
                                />
                              </td>
                              <td className="py-2 px-4">
                                <input
                                  type="text"
                                  value={item.description}
                                  readOnly={isFixed}
                                  onChange={(e) =>
                                    handleUpdateItem(currentAccount.code, item.id, "description", e.target.value)
                                  }
                                  className={`w-full px-2 py-1 rounded border text-xs ${
                                    isFixed
                                      ? "bg-slate-100 font-bold text-slate-700 border-slate-200"
                                      : "border-slate-200 text-slate-800"
                                  }`}
                                />
                              </td>
                              <td className="py-2 px-4">
                                <input
                                  type="number"
                                  step="0.01"
                                  value={item.debit === 0 ? "" : item.debit}
                                  placeholder="0,00"
                                  onChange={(e) =>
                                    handleUpdateItem(currentAccount.code, item.id, "debit", parseFloat(e.target.value) || 0)
                                  }
                                  className="w-full px-2 py-1 rounded border border-slate-200 font-mono text-right text-xs"
                                />
                              </td>
                              <td className="py-2 px-4">
                                <input
                                  type="number"
                                  step="0.01"
                                  value={item.credit === 0 ? "" : item.credit}
                                  placeholder="0,00"
                                  onChange={(e) =>
                                    handleUpdateItem(currentAccount.code, item.id, "credit", parseFloat(e.target.value) || 0)
                                  }
                                  className="w-full px-2 py-1 rounded border border-slate-200 font-mono text-right text-xs"
                                />
                              </td>
                              <td className="py-2 px-3 text-center">
                                {!isFixed ? (
                                  <button
                                    onClick={() => handleRemoveItem(currentAccount.code, item.id)}
                                    className="text-slate-400 hover:text-rose-600 transition"
                                    title="Remover linha"
                                  >
                                    <Trash2 className="w-3.5 h-3.5 mx-auto" />
                                  </button>
                                ) : (
                                  <span className="text-[10px] font-mono text-slate-300">FIXO</span>
                                )}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>

                      <tfoot className="bg-slate-50 border-t-2 border-slate-300 font-mono font-bold text-xs">
                        <tr className="border-b border-slate-200">
                          <td colSpan={2} className="py-2.5 px-4 text-slate-700">SOMA</td>
                          <td className="py-2.5 px-4 text-right text-slate-900">{fmtCurrency(currentMetrics?.sumDebit)}</td>
                          <td className="py-2.5 px-4 text-right text-slate-900">{fmtCurrency(currentMetrics?.sumCredit)}</td>
                          <td></td>
                        </tr>
                        <tr className="border-b border-slate-200 bg-blue-50/40">
                          <td colSpan={2} className="py-2.5 px-4 text-blue-900">SALDO DA CONCILIAÇÃO</td>
                          <td className="py-2.5 px-4 text-right text-blue-950 font-black">{fmtCurrency(currentMetrics?.concDebit)}</td>
                          <td className="py-2.5 px-4 text-right text-blue-950 font-black">{fmtCurrency(currentMetrics?.concCredit)}</td>
                          <td></td>
                        </tr>
                        <tr className="border-b border-slate-200">
                          <td colSpan={2} className="py-2.5 px-4 text-slate-700">SALDO DO BALANCETE</td>
                          <td className="py-2.5 px-4 text-right text-slate-900">{fmtCurrency(currentMetrics?.bsDebit)}</td>
                          <td className="py-2.5 px-4 text-right text-slate-900">{fmtCurrency(currentMetrics?.bsCredit)}</td>
                          <td></td>
                        </tr>
                        <tr className={currentMetrics?.isReconciled ? "bg-emerald-50 text-emerald-900" : "bg-rose-50 text-rose-900"}>
                          <td colSpan={2} className="py-3 px-4 font-black">CONFERÊNCIA [FICHA] − [BALANCETE]</td>
                          <td className="py-3 px-4 text-right font-black text-sm">{fmtCurrency(currentMetrics?.diffDebit)}</td>
                          <td className="py-3 px-4 text-right font-black text-sm">{fmtCurrency(currentMetrics?.diffCredit)}</td>
                          <td></td>
                        </tr>
                      </tfoot>
                    </table>
                  </div>

                  {/* Documento suporte + Observações */}
                  <div className="p-5 border-t border-slate-200 space-y-4 bg-white">
                    <div>
                      <div className="flex items-center justify-between mb-1.5">
                        <label className="text-xs font-black text-slate-700 uppercase tracking-wide">
                          Documento Suporte
                        </label>
                        <label className="inline-flex items-center space-x-1 px-2.5 py-1 rounded-lg text-[11px] font-bold bg-blue-50 text-blue-700 hover:bg-blue-100 transition cursor-pointer">
                          <Plus className="w-3 h-3" />
                          <span>Anexar arquivo</span>
                          <input
                            type="file"
                            multiple
                            className="hidden"
                            onChange={(e) => {
                              handleAddDocuments(currentAccount.code, e.target.files);
                              e.target.value = "";
                            }}
                          />
                        </label>
                      </div>
                      {(currentFicha.documents || []).length === 0 ? (
                        <p className="text-[11px] text-slate-400">
                          Nenhum arquivo anexado — nesse caso a <strong>observação abaixo é obrigatória</strong>.
                        </p>
                      ) : (
                        <ul className="space-y-1">
                          {currentFicha.documents.map((doc) => (
                            <li
                              key={doc.id}
                              className="flex items-center justify-between text-xs bg-slate-50 border border-slate-200 rounded-lg px-3 py-1.5"
                            >
                              <span className="font-medium text-slate-700 truncate">{doc.name}</span>
                              <button
                                onClick={() => handleRemoveDocument(currentAccount.code, doc.id)}
                                className="text-slate-400 hover:text-rose-600 transition ml-3"
                                title="Remover documento"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>

                    <div>
                      <label className="text-xs font-black text-slate-700 uppercase tracking-wide">
                        Observações
                        {(currentFicha.documents || []).length === 0 && (
                          <span className="ml-2 text-rose-600 normal-case font-bold">* obrigatória sem documento suporte</span>
                        )}
                      </label>
                      <textarea
                        value={currentFicha.observations || ""}
                        onChange={(e) => handleUpdateObservations(currentAccount.code, e.target.value)}
                        rows={3}
                        placeholder="Descreva a conciliação, origem do saldo ou justificativa..."
                        className={`mt-1.5 w-full px-3 py-2 rounded-lg border text-xs ${
                          currentMetrics && !currentMetrics.hasSupport
                            ? "border-rose-300 bg-rose-50/40"
                            : "border-slate-200"
                        }`}
                      />
                    </div>
                  </div>
                </div>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
