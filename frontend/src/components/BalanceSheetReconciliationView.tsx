"use client";

import React, { useState, useEffect, useMemo, useRef } from "react";
import {
  FileSpreadsheet,
  Upload,
  Download,
  Save,
  FolderOpen,
  CheckCircle2,
  AlertTriangle,
  XCircle,
  FileText,
  Search,
  Filter,
  ArrowRight,
  ArrowLeft,
  Plus,
  Trash2,
  Paperclip,
  Building2,
  Calendar,
  UserCheck,
  ShieldCheck,
  Info,
  ChevronRight,
  ExternalLink,
  Layers,
  FileCheck2,
  Archive,
  RefreshCw
} from "lucide-react";
import {
  uploadBalanceSheet,
  exportBalanceSheetExcel,
  exportBalanceSheetZip,
  BalanceSheetAccount,
  BalanceSheetMetadata,
  BalanceSheetFicha,
  FichaItem,
  FichaDocument
} from "@/lib/api";

type SubTab = "painel" | "fichas" | "balancete" | "capa" | "ocorrencias" | "checklist";

const LOCAL_STORAGE_KEY = "concilia_ai_balance_sheet_project_v1";

export default function BalanceSheetReconciliationView() {
  const [subTab, setSubTab] = useState<SubTab>("painel");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  // Project state
  const [metadata, setMetadata] = useState<BalanceSheetMetadata>({
    company_name: "",
    cnpj: "",
    period: "",
    reconciliation_date: new Date().toISOString().split("T")[0],
    preparer: "",
    reviewer: "",
    review_date: new Date().toISOString().split("T")[0],
  });

  const [generalInfo, setGeneralInfo] = useState({
    company_type: "",
    activities: "",
    address: "",
    state_reg: "",
    municipal_reg: "",
    junta_comercial: "",
    cnae: "",
    financial_contact: "",
    partners_contact: "",
    accounting_system: "Q-MAX",
    general_notes: "",
    periodicity: "Mensal",
  });

  const [partners, setPartners] = useState<Array<{ id: string; name: string; cpf: string; quotas: number }>>([
    { id: "1", name: "", cpf: "", quotas: 0 }
  ]);

  const [accounts, setAccounts] = useState<BalanceSheetAccount[]>([]);
  const [fichas, setFichas] = useState<Record<string, BalanceSheetFicha>>({});
  const [selectedAccountCode, setSelectedAccountCode] = useState<string>("");

  // Ocorrências adicionais
  const [ocorrencias, setOcorrencias] = useState<Record<string, {
    points_of_attention: string;
    action: string;
    responsible: string;
    deadline: string;
  }>>({});

  // Checklist
  const [checklist, setChecklist] = useState<Record<string, { status: "S" | "N" | "NA"; notes: string }>>({
    "1": { status: "S", notes: "Balancete de verificação conferido e importado." },
    "2": { status: "S", notes: "Todas as contas analíticas de Ativo e Passivo mapeadas." },
    "3": { status: "NA", notes: "" },
    "4": { status: "NA", notes: "" },
    "5": { status: "NA", notes: "" },
    "6": { status: "NA", notes: "" },
    "7": { status: "NA", notes: "" },
    "8": { status: "NA", notes: "" },
  });

  // Search & Filter
  const [searchTerm, setSearchTerm] = useState("");
  const [statusFilter, setStatusFilter] = useState<"ALL" | "CONCILIADA" | "SEM_DOC" | "PENDENCIA" | "DISPENSADA">("ALL");

  const fileInputRef = useRef<HTMLInputElement>(null);
  const jsonInputRef = useRef<HTMLInputElement>(null);
  const docInputRef = useRef<HTMLInputElement>(null);

  // Auto-clear messages
  useEffect(() => {
    if (successMsg) {
      const t = setTimeout(() => setSuccessMsg(null), 5000);
      return () => clearTimeout(t);
    }
  }, [successMsg]);

  // Load from localStorage on mount
  useEffect(() => {
    try {
      const saved = localStorage.getItem(LOCAL_STORAGE_KEY);
      if (saved) {
        const parsed = JSON.parse(saved);
        if (parsed.metadata) setMetadata(parsed.metadata);
        if (parsed.generalInfo) setGeneralInfo(parsed.generalInfo);
        if (parsed.partners) setPartners(parsed.partners);
        if (parsed.accounts) setAccounts(parsed.accounts);
        if (parsed.fichas) setFichas(parsed.fichas);
        if (parsed.ocorrencias) setOcorrencias(parsed.ocorrencias);
        if (parsed.checklist) setChecklist(parsed.checklist);
        if (parsed.selectedAccountCode) setSelectedAccountCode(parsed.selectedAccountCode);
      }
    } catch (e) {
      console.warn("Erro ao restaurar do localStorage", e);
    }
  }, []);

  // Save to localStorage whenever state changes
  useEffect(() => {
    if (accounts.length > 0) {
      try {
        const project = {
          metadata,
          generalInfo,
          partners,
          accounts,
          fichas,
          ocorrencias,
          checklist,
          selectedAccountCode,
          saved_at: new Date().toISOString()
        };
        localStorage.setItem(LOCAL_STORAGE_KEY, JSON.stringify(project));
      } catch (e) {
        // quota exceeded if large base64 docs
      }
    }
  }, [metadata, generalInfo, partners, accounts, fichas, ocorrencias, checklist, selectedAccountCode]);

  // Analytical accounts (Groups 1 and 2)
  const analyticalAccounts = useMemo(() => {
    return accounts.filter(
      (a) => a.is_analytical && (a.classification.startsWith("1") || a.classification.startsWith("2"))
    );
  }, [accounts]);

  // Helpers to calculate ficha values
  const getFichaMetrics = (code: string) => {
    const account = accounts.find((a) => a.code === code);
    const ficha = fichas[code];

    if (!account) return null;

    const items = ficha?.items || [];
    const sumDebit = items.reduce((acc, it) => acc + (Number(it.debit) || 0), 0);
    const sumCredit = items.reduce((acc, it) => acc + (Number(it.credit) || 0), 0);

    const concDebit = sumDebit > sumCredit ? Math.round((sumDebit - sumCredit) * 100) / 100 : 0;
    const concCredit = sumCredit > sumDebit ? Math.round((sumCredit - sumDebit) * 100) / 100 : 0;

    const bsBalance = account.final_balance;
    const bsDebit = bsBalance >= 0 ? Math.round(bsBalance * 100) / 100 : 0;
    const bsCredit = bsBalance < 0 ? Math.round(Math.abs(bsBalance) * 100) / 100 : 0;

    const diffDebit = Math.round(Math.abs(concDebit - bsDebit) * 100) / 100;
    const diffCredit = Math.round(Math.abs(concCredit - bsCredit) * 100) / 100;
    const isZeroDiff = diffDebit === 0 && diffCredit === 0;

    const docs = ficha?.documents || [];
    const hasDocs = docs.length > 0;
    const isDispensed = !!ficha?.dispensed;

    let status: "CONCILIADA" | "SEM_DOC" | "PENDENCIA" | "DISPENSADA" = "PENDENCIA";

    if (isDispensed) {
      status = "DISPENSADA";
    } else if (isZeroDiff) {
      if (hasDocs || (bsBalance === 0 && account.debit === 0 && account.credit === 0)) {
        status = "CONCILIADA";
      } else {
        status = "SEM_DOC";
      }
    } else {
      status = "PENDENCIA";
    }

    return {
      sumDebit,
      sumCredit,
      concDebit,
      concCredit,
      bsDebit,
      bsCredit,
      diffDebit,
      diffCredit,
      isZeroDiff,
      hasDocs,
      docsCount: docs.length,
      isDispensed,
      status
    };
  };

  // Progress and summary counters
  const summaryMetrics = useMemo(() => {
    if (analyticalAccounts.length === 0) {
      return { total: 0, reconciled: 0, semDoc: 0, pending: 0, dispensed: 0, percent: 0, balanced: true };
    }

    let reconciled = 0;
    let semDoc = 0;
    let pending = 0;
    let dispensed = 0;

    analyticalAccounts.forEach((acc) => {
      const m = getFichaMetrics(acc.code);
      if (!m) return;
      if (m.status === "CONCILIADA") reconciled++;
      else if (m.status === "SEM_DOC") semDoc++;
      else if (m.status === "DISPENSADA") dispensed++;
      else pending++;
    });

    const total = analyticalAccounts.length;
    const percent = Math.round(((reconciled + dispensed) / total) * 100);

    // Conferência integridade Ativo vs Passivo
    const totalAtivo = accounts
      .filter((a) => a.classification === "1" || a.classification === "1.0" || a.classification.startsWith("1."))
      .reduce((max, a) => (a.classification === "1" ? Math.abs(a.final_balance) : max), 0);

    const totalPassivo = accounts
      .filter((a) => a.classification === "2" || a.classification === "2.0" || a.classification.startsWith("2."))
      .reduce((max, a) => (a.classification === "2" ? Math.abs(a.final_balance) : max), 0);

    const balanced = totalAtivo === 0 || Math.abs(totalAtivo - totalPassivo) < 0.05;

    return { total, reconciled, semDoc, pending, dispensed, percent, balanced, totalAtivo, totalPassivo };
  }, [analyticalAccounts, fichas]);

  // Handle Balancete Upload
  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;

    setLoading(true);
    setError(null);

    try {
      const data = await uploadBalanceSheet(file);
      setMetadata((prev) => ({
        ...prev,
        company_name: data.metadata.company_name || prev.company_name,
        cnpj: data.metadata.cnpj || prev.cnpj,
        period: data.metadata.period || prev.period,
      }));

      setAccounts(data.accounts);

      // Initialize fichas for each analytical account
      const newFichas: Record<string, BalanceSheetFicha> = {};
      data.analytical_accounts.forEach((acc) => {
        // First fixed row: "SALDO CONFORME DOC. SUPORTE" with balance
        const initialDebit = acc.final_balance >= 0 ? acc.final_balance : 0;
        const initialCredit = acc.final_balance < 0 ? Math.abs(acc.final_balance) : 0;

        newFichas[acc.code] = {
          code: acc.code,
          classification: acc.classification,
          description: acc.description,
          balance_sheet_balance: acc.final_balance,
          indicator: acc.indicator,
          dispensed: false,
          dispense_reason: "",
          items: [
            {
              id: "fixed_1",
              date: data.metadata.period.split("-")[1]?.trim() || new Date().toLocaleDateString("pt-BR"),
              description: "SALDO CONFORME DOC. SUPORTE",
              debit: initialDebit,
              credit: initialCredit,
            }
          ],
          documents: []
        };
      });

      setFichas(newFichas);
      if (data.analytical_accounts.length > 0) {
        setSelectedAccountCode(data.analytical_accounts[0].code);
      }

      setSuccessMsg(`Balancete importado com sucesso! ${data.analytical_accounts.length} contas analíticas identificadas.`);
      setSubTab("painel");
    } catch (err: any) {
      setError(err.message || "Erro ao processar o balancete.");
    } finally {
      setLoading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  // Export to Excel
  const handleExportExcel = async () => {
    if (accounts.length === 0) {
      setError("Importe um balancete primeiro para gerar o arquivo.");
      return;
    }

    setLoading(true);
    try {
      const projectData = {
        metadata,
        general_info: generalInfo,
        partners,
        accounts,
        fichas: Object.values(fichas),
        ocorrencias,
        checklist,
      };

      const blob = await exportBalanceSheetExcel(projectData);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `Mapa_Conciliacao_${metadata.company_name.replace(/[^a-zA-Z0-9]/g, "_") || "Empresa"}.xlsx`;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);
      setSuccessMsg("Planilha Excel com todas as fichas e fórmulas gerada com sucesso!");
    } catch (err: any) {
      setError(err.message || "Erro ao exportar planilha Excel.");
    } finally {
      setLoading(false);
    }
  };

  // Export to ZIP
  const handleExportZip = async () => {
    if (accounts.length === 0) {
      setError("Importe um balancete primeiro para gerar o pacote ZIP.");
      return;
    }

    setLoading(true);
    try {
      const projectData = {
        metadata,
        general_info: generalInfo,
        partners,
        accounts,
        fichas: Object.values(fichas),
        ocorrencias,
        checklist,
      };

      const blob = await exportBalanceSheetZip(projectData);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `Pacote_Conciliacao_${metadata.company_name.replace(/[^a-zA-Z0-9]/g, "_") || "Empresa"}.zip`;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);
      setSuccessMsg("Pacote ZIP com Excel + Documentos Suporte exportado com sucesso!");
    } catch (err: any) {
      setError(err.message || "Erro ao exportar pacote ZIP.");
    } finally {
      setLoading(false);
    }
  };

  // Save Project JSON
  const handleSaveJson = () => {
    const project = {
      metadata,
      generalInfo,
      partners,
      accounts,
      fichas,
      ocorrencias,
      checklist,
      selectedAccountCode,
      version: "1.0",
      saved_at: new Date().toISOString()
    };
    const blob = new Blob([JSON.stringify(project, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `Projeto_Conciliacao_${metadata.company_name.replace(/[^a-zA-Z0-9]/g, "_") || "Empresa"}.json`;
    document.body.appendChild(a);
    a.click();
    URL.revokeObjectURL(url);
    document.body.removeChild(a);
    setSuccessMsg("Arquivo de projeto salvo com sucesso!");
  };

  // Open Project JSON
  const handleOpenJson = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;

    const reader = new FileReader();
    reader.onload = (event) => {
      try {
        const parsed = JSON.parse(event.target?.result as string);
        if (parsed.metadata) setMetadata(parsed.metadata);
        if (parsed.generalInfo) setGeneralInfo(parsed.generalInfo);
        if (parsed.partners) setPartners(parsed.partners);
        if (parsed.accounts) setAccounts(parsed.accounts);
        if (parsed.fichas) setFichas(parsed.fichas);
        if (parsed.ocorrencias) setOcorrencias(parsed.ocorrencias);
        if (parsed.checklist) setChecklist(parsed.checklist);
        if (parsed.selectedAccountCode) setSelectedAccountCode(parsed.selectedAccountCode);
        setSuccessMsg("Projeto carregado com sucesso!");
      } catch (err) {
        setError("Erro ao ler o arquivo de projeto JSON.");
      }
    };
    reader.readAsText(file);
    if (jsonInputRef.current) jsonInputRef.current.value = "";
  };

  // Add Item to Ficha
  const handleAddItem = (code: string) => {
    setFichas((prev) => {
      const ficha = prev[code];
      if (!ficha) return prev;
      const newItem: FichaItem = {
        id: `item_${Date.now()}`,
        date: new Date().toLocaleDateString("pt-BR"),
        description: "",
        debit: 0,
        credit: 0
      };
      return {
        ...prev,
        [code]: {
          ...ficha,
          items: [...ficha.items, newItem]
        }
      };
    });
  };

  // Update Item in Ficha
  const handleUpdateItem = (code: string, itemId: string, field: keyof FichaItem, value: any) => {
    setFichas((prev) => {
      const ficha = prev[code];
      if (!ficha) return prev;
      const items = ficha.items.map((it) => {
        if (it.id === itemId) {
          return { ...it, [field]: value };
        }
        return it;
      });
      return {
        ...prev,
        [code]: { ...ficha, items }
      };
    });
  };

  // Remove Item from Ficha
  const handleRemoveItem = (code: string, itemId: string) => {
    setFichas((prev) => {
      const ficha = prev[code];
      if (!ficha) return prev;
      return {
        ...prev,
        [code]: {
          ...ficha,
          items: ficha.items.filter((it) => it.id !== itemId)
        }
      };
    });
  };

  // Handle Document Upload for Ficha
  const handleDocUpload = (e: React.ChangeEvent<HTMLInputElement>, code: string) => {
    const files = e.target.files;
    if (!files || files.length === 0) return;

    Array.from(files).forEach((file) => {
      const reader = new FileReader();
      reader.onload = (event) => {
        const b64 = event.target?.result as string;
        const newDoc: FichaDocument = {
          id: `doc_${Date.now()}_${Math.random().toString(36).substr(2, 4)}`,
          name: file.name,
          size: file.size,
          type: file.type,
          uploaded_at: new Date().toLocaleDateString("pt-BR"),
          base64: b64,
        };

        setFichas((prev) => {
          const ficha = prev[code];
          if (!ficha) return prev;
          return {
            ...prev,
            [code]: {
              ...ficha,
              documents: [...ficha.documents, newDoc]
            }
          };
        });
      };
      reader.readAsDataURL(file);
    });

    if (docInputRef.current) docInputRef.current.value = "";
  };

  // Remove Document from Ficha
  const handleRemoveDoc = (code: string, docId: string) => {
    setFichas((prev) => {
      const ficha = prev[code];
      if (!ficha) return prev;
      return {
        ...prev,
        [code]: {
          ...ficha,
          documents: ficha.documents.filter((d) => d.id !== docId)
        }
      };
    });
  };

  // Toggle Dispense
  const handleToggleDispense = (code: string, dispensed: boolean) => {
    setFichas((prev) => {
      const ficha = prev[code];
      if (!ficha) return prev;
      return {
        ...prev,
        [code]: {
          ...ficha,
          dispensed,
          dispense_reason: dispensed ? ficha.dispense_reason || "Conta sem saldo e sem movimentação no período." : ""
        }
      };
    });
  };

  // Filtered analytical accounts
  const filteredAnalyticalAccounts = useMemo(() => {
    return analyticalAccounts.filter((acc) => {
      const m = getFichaMetrics(acc.code);
      if (statusFilter !== "ALL" && m?.status !== statusFilter) {
        return false;
      }
      if (searchTerm) {
        const term = searchTerm.toLowerCase();
        return (
          acc.code.toLowerCase().includes(term) ||
          acc.classification.toLowerCase().includes(term) ||
          acc.description.toLowerCase().includes(term)
        );
      }
      return true;
    });
  }, [analyticalAccounts, statusFilter, searchTerm, fichas]);

  // Current selected account & metrics
  const currentAccount = analyticalAccounts.find((a) => a.code === selectedAccountCode) || analyticalAccounts[0];
  const currentFicha = currentAccount ? fichas[currentAccount.code] : null;
  const currentMetrics = currentAccount ? getFichaMetrics(currentAccount.code) : null;

  // Next / Previous Account Navigation
  const currentIndex = analyticalAccounts.findIndex((a) => a.code === currentAccount?.code);
  const handlePrevAccount = () => {
    if (currentIndex > 0) {
      setSelectedAccountCode(analyticalAccounts[currentIndex - 1].code);
    }
  };
  const handleNextAccount = () => {
    if (currentIndex < analyticalAccounts.length - 1) {
      setSelectedAccountCode(analyticalAccounts[currentIndex + 1].code);
    }
  };

  // Format currency
  const fmtCurrency = (val: number | undefined) => {
    if (val === undefined || isNaN(val)) return "0,00";
    return val.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };

  return (
    <div className="space-y-6">
      {/* Hidden File Inputs */}
      <input
        type="file"
        ref={fileInputRef}
        onChange={handleFileUpload}
        accept=".xlsx,.xls,.csv"
        className="hidden"
      />
      <input
        type="file"
        ref={jsonInputRef}
        onChange={handleOpenJson}
        accept=".json"
        className="hidden"
      />

      {/* TOP HEADER & ACTIONS */}
      <div className="bg-white rounded-2xl border border-slate-200 p-6 shadow-sm">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="flex items-center space-x-3">
            <div className="w-12 h-12 rounded-xl bg-blue-50 border border-blue-200 flex items-center justify-center text-blue-600">
              <FileSpreadsheet className="w-6 h-6" />
            </div>
            <div>
              <div className="flex items-center space-x-2">
                <h1 className="text-xl font-black text-slate-900 tracking-tight">
                  Mapa de Conciliação Contábil & Fichas
                </h1>
                <span className="px-2.5 py-0.5 rounded-full text-xs font-bold bg-blue-100 text-blue-800">
                  Q-MAX Standard
                </span>
              </div>
              <p className="text-sm text-slate-500 mt-0.5">
                {metadata.company_name
                  ? `${metadata.company_name} • CNPJ: ${metadata.cnpj || "N/I"} • Período: ${metadata.period || "N/I"}`
                  : "Importe o balancete contábil (.xls, .xlsx) para gerar automaticamente todas as fichas de Ativo e Passivo."}
              </p>
            </div>
          </div>

          {/* Action buttons */}
          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={() => fileInputRef.current?.click()}
              disabled={loading}
              className="inline-flex items-center space-x-2 px-3.5 py-2 rounded-xl text-xs font-bold bg-blue-600 text-white hover:bg-blue-700 transition shadow-sm"
            >
              <Upload className="w-4 h-4" />
              <span>{accounts.length > 0 ? "Trocar Balancete" : "Importar Balancete"}</span>
            </button>

            {accounts.length > 0 && (
              <>
                <button
                  onClick={handleSaveJson}
                  title="Salvar projeto no computador (.json)"
                  className="inline-flex items-center space-x-1.5 px-3 py-2 rounded-xl text-xs font-semibold bg-slate-100 text-slate-700 hover:bg-slate-200 transition"
                >
                  <Save className="w-3.5 h-3.5" />
                  <span>Salvar (.json)</span>
                </button>

                <button
                  onClick={() => jsonInputRef.current?.click()}
                  title="Abrir projeto salvo (.json)"
                  className="inline-flex items-center space-x-1.5 px-3 py-2 rounded-xl text-xs font-semibold bg-slate-100 text-slate-700 hover:bg-slate-200 transition"
                >
                  <FolderOpen className="w-3.5 h-3.5" />
                  <span>Abrir (.json)</span>
                </button>

                <button
                  onClick={handleExportExcel}
                  disabled={loading}
                  className="inline-flex items-center space-x-1.5 px-3.5 py-2 rounded-xl text-xs font-bold bg-emerald-600 text-white hover:bg-emerald-700 transition shadow-sm"
                >
                  <FileSpreadsheet className="w-4 h-4" />
                  <span>Exportar Excel</span>
                </button>

                <button
                  onClick={handleExportZip}
                  disabled={loading}
                  className="inline-flex items-center space-x-1.5 px-3.5 py-2 rounded-xl text-xs font-bold bg-slate-800 text-white hover:bg-slate-900 transition shadow-sm"
                >
                  <Archive className="w-4 h-4" />
                  <span>Exportar ZIP + Docs</span>
                </button>
              </>
            )}
          </div>
        </div>

        {/* FEEDBACK ALERTS */}
        {error && (
          <div className="mt-4 p-3.5 rounded-xl bg-red-50 border border-red-200 flex items-center justify-between text-xs text-red-700">
            <div className="flex items-center space-x-2">
              <AlertTriangle className="w-4 h-4 text-red-500 shrink-0" />
              <span>{error}</span>
            </div>
            <button onClick={() => setError(null)} className="text-red-500 hover:text-red-800 font-bold">×</button>
          </div>
        )}
        {successMsg && (
          <div className="mt-4 p-3.5 rounded-xl bg-emerald-50 border border-emerald-200 flex items-center justify-between text-xs text-emerald-800">
            <div className="flex items-center space-x-2">
              <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
              <span>{successMsg}</span>
            </div>
            <button onClick={() => setSuccessMsg(null)} className="text-emerald-600 hover:text-emerald-900 font-bold">×</button>
          </div>
        )}

        {/* SUB-TABS NAVIGATION */}
        <div className="flex items-center space-x-1 mt-6 border-b border-slate-200 overflow-x-auto">
          {[
            { id: "painel", label: "Painel & Resumo", count: analyticalAccounts.length },
            { id: "fichas", label: "Ficha de Conciliação", badge: currentAccount?.code },
            { id: "balancete", label: "Aba Balancete", count: accounts.length },
            { id: "capa", label: "Capa & Informações Gerais" },
            { id: "ocorrencias", label: "Ocorrências de Fechamento", count: summaryMetrics.pending + summaryMetrics.semDoc },
            { id: "checklist", label: "Checklist de Envio" },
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
                <span className={`px-1.5 py-0.5 rounded-full text-[10px] font-mono ${
                  subTab === t.id ? "bg-blue-600 text-white" : "bg-slate-100 text-slate-600"
                }`}>
                  {t.count}
                </span>
              )}
            </button>
          ))}
        </div>
      </div>

      {/* EMPTY STATE */}
      {accounts.length === 0 && !loading && (
        <div className="bg-white rounded-2xl border-2 border-dashed border-slate-300 p-12 text-center max-w-2xl mx-auto space-y-4">
          <div className="w-16 h-16 rounded-2xl bg-blue-50 border border-blue-100 flex items-center justify-center text-blue-600 mx-auto">
            <Upload className="w-8 h-8" />
          </div>
          <div>
            <h3 className="text-base font-bold text-slate-800">Nenhum balancete carregado</h3>
            <p className="text-xs text-slate-500 mt-1 max-w-md mx-auto">
              Envie o arquivo do balancete (.xls ou .xlsx exportado do Q-MAX). O Concilia AI irá ler a capa, identificar todas as contas analíticas de Ativo (1) e Passivo (2), e criar uma ficha para cada uma.
            </p>
          </div>
          <button
            onClick={() => fileInputRef.current?.click()}
            className="inline-flex items-center space-x-2 px-5 py-2.5 rounded-xl text-xs font-bold bg-blue-600 text-white hover:bg-blue-700 transition shadow-sm"
          >
            <Upload className="w-4 h-4" />
            <span>Selecionar Arquivo do Balancete</span>
          </button>
        </div>
      )}

      {/* SUBTAB 1: PAINEL GERAL & ÍNDICE */}
      {accounts.length > 0 && subTab === "painel" && (
        <div className="space-y-6">
          {/* Progress Bar & Metric Cards */}
          <div className="grid grid-cols-1 md:grid-cols-5 gap-4">
            <div className="bg-white p-4 rounded-xl border border-slate-200 shadow-sm flex flex-col justify-between">
              <div>
                <span className="text-[11px] font-semibold text-slate-500 uppercase tracking-wider">Conclusão Geral</span>
                <p className="text-2xl font-black text-slate-900 mt-1 font-mono">{summaryMetrics.percent}%</p>
              </div>
              <div className="w-full bg-slate-100 h-2 rounded-full mt-3 overflow-hidden">
                <div
                  className="bg-blue-600 h-2 rounded-full transition-all duration-500"
                  style={{ width: `${summaryMetrics.percent}%` }}
                ></div>
              </div>
            </div>

            <div className="bg-white p-4 rounded-xl border border-slate-200 shadow-sm">
              <span className="text-[11px] font-semibold text-emerald-600 uppercase tracking-wider flex items-center space-x-1">
                <CheckCircle2 className="w-3.5 h-3.5" />
                <span>Conciliadas (c/ Doc)</span>
              </span>
              <p className="text-2xl font-black text-emerald-700 mt-1 font-mono">{summaryMetrics.reconciled}</p>
              <span className="text-[11px] text-slate-400">Diferença = 0 e doc anexado</span>
            </div>

            <div className="bg-white p-4 rounded-xl border border-slate-200 shadow-sm">
              <span className="text-[11px] font-semibold text-amber-600 uppercase tracking-wider flex items-center space-x-1">
                <AlertTriangle className="w-3.5 h-3.5" />
                <span>Sem Documento</span>
              </span>
              <p className="text-2xl font-black text-amber-600 mt-1 font-mono">{summaryMetrics.semDoc}</p>
              <span className="text-[11px] text-slate-400">Saldo bate, falta comprovante</span>
            </div>

            <div className="bg-white p-4 rounded-xl border border-slate-200 shadow-sm">
              <span className="text-[11px] font-semibold text-rose-600 uppercase tracking-wider flex items-center space-x-1">
                <XCircle className="w-3.5 h-3.5" />
                <span>Pendências</span>
              </span>
              <p className="text-2xl font-black text-rose-600 mt-1 font-mono">{summaryMetrics.pending}</p>
              <span className="text-[11px] text-slate-400">Diferença de valor != 0</span>
            </div>

            <div className="bg-white p-4 rounded-xl border border-slate-200 shadow-sm">
              <span className="text-[11px] font-semibold text-slate-500 uppercase tracking-wider">Dispensadas</span>
              <p className="text-2xl font-black text-slate-700 mt-1 font-mono">{summaryMetrics.dispensed}</p>
              <span className="text-[11px] text-slate-400">Sem saldo / justificado</span>
            </div>
          </div>

          {/* Balance sheet integrity alert */}
          {!summaryMetrics.balanced && (
            <div className="p-4 rounded-xl bg-amber-50 border border-amber-200 flex items-center space-x-3 text-xs text-amber-800">
              <AlertTriangle className="w-5 h-5 text-amber-600 shrink-0" />
              <div>
                <p className="font-bold">Atenção na Integridade do Balancete:</p>
                <p className="mt-0.5">
                  O Ativo Total (R$ {fmtCurrency(summaryMetrics.totalAtivo)}) difere do Passivo Total (R$ {fmtCurrency(summaryMetrics.totalPassivo)}). Verifique se o balancete importado está fechado.
                </p>
              </div>
            </div>
          )}

          {/* Search, Filter & Table */}
          <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
            <div className="p-4 border-b border-slate-200 flex flex-col md:flex-row md:items-center justify-between gap-3">
              <div className="relative flex-1 max-w-md">
                <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  placeholder="Buscar por conta, classificação ou código..."
                  value={searchTerm}
                  onChange={(e) => setSearchTerm(e.target.value)}
                  className="w-full pl-9 pr-4 py-2 rounded-xl border border-slate-200 text-xs focus:outline-none focus:ring-2 focus:ring-blue-500"
                />
              </div>

              {/* Status Filters */}
              <div className="flex items-center space-x-1.5 overflow-x-auto text-xs">
                {[
                  { id: "ALL", label: "Todas" },
                  { id: "CONCILIADA", label: "Conciliadas" },
                  { id: "SEM_DOC", label: "Sem Doc" },
                  { id: "PENDENCIA", label: "Pendências" },
                  { id: "DISPENSADA", label: "Dispensadas" },
                ].map((f) => (
                  <button
                    key={f.id}
                    onClick={() => setStatusFilter(f.id as any)}
                    className={`px-3 py-1.5 rounded-lg font-semibold transition ${
                      statusFilter === f.id
                        ? "bg-slate-900 text-white"
                        : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                    }`}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Analytical Accounts Table */}
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-50 border-b border-slate-200 text-slate-500 uppercase tracking-wider font-semibold">
                  <tr>
                    <th className="py-3 px-4">Classificação</th>
                    <th className="py-3 px-3">Cód.</th>
                    <th className="py-3 px-4">Descrição da Conta</th>
                    <th className="py-3 px-4 text-right">Saldo Balancete</th>
                    <th className="py-3 px-4 text-right">Diferença</th>
                    <th className="py-3 px-3 text-center">Docs</th>
                    <th className="py-3 px-4 text-center">Status</th>
                    <th className="py-3 px-4 text-right">Ação</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {filteredAnalyticalAccounts.map((acc) => {
                    const m = getFichaMetrics(acc.code);
                    const isSelected = acc.code === selectedAccountCode;
                    return (
                      <tr
                        key={acc.code}
                        className={`hover:bg-slate-50 transition cursor-pointer ${
                          isSelected ? "bg-blue-50/50" : ""
                        }`}
                        onClick={() => {
                          setSelectedAccountCode(acc.code);
                          setSubTab("fichas");
                        }}
                      >
                        <td className="py-3 px-4 font-mono font-medium text-slate-700">{acc.classification}</td>
                        <td className="py-3 px-3 font-mono font-bold text-slate-900">{acc.code}</td>
                        <td className="py-3 px-4 font-medium text-slate-800 max-w-xs truncate" title={acc.description}>
                          {acc.description}
                        </td>
                        <td className="py-3 px-4 text-right font-mono font-bold text-slate-900">
                          R$ {fmtCurrency(Math.abs(acc.final_balance))} {acc.indicator}
                        </td>
                        <td className="py-3 px-4 text-right font-mono font-bold">
                          {m && (m.diffDebit > 0 || m.diffCredit > 0) ? (
                            <span className="text-rose-600">
                              R$ {fmtCurrency(Math.max(m.diffDebit, m.diffCredit))}
                            </span>
                          ) : (
                            <span className="text-emerald-600">R$ 0,00</span>
                          )}
                        </td>
                        <td className="py-3 px-3 text-center">
                          {m && m.docsCount > 0 ? (
                            <span className="inline-flex items-center space-x-1 px-2 py-0.5 rounded-full text-[11px] font-bold bg-blue-100 text-blue-800">
                              <Paperclip className="w-3 h-3" />
                              <span>{m.docsCount}</span>
                            </span>
                          ) : (
                            <span className="text-slate-300">-</span>
                          )}
                        </td>
                        <td className="py-3 px-4 text-center">
                          {m?.status === "CONCILIADA" && (
                            <span className="px-2.5 py-1 rounded-full text-[10px] font-bold bg-emerald-100 text-emerald-800">
                              CONTA CONCILIADA
                            </span>
                          )}
                          {m?.status === "SEM_DOC" && (
                            <span className="px-2.5 py-1 rounded-full text-[10px] font-bold bg-amber-100 text-amber-800">
                              SEM DOCUMENTO
                            </span>
                          )}
                          {m?.status === "PENDENCIA" && (
                            <span className="px-2.5 py-1 rounded-full text-[10px] font-bold bg-rose-100 text-rose-800">
                              PENDÊNCIA
                            </span>
                          )}
                          {m?.status === "DISPENSADA" && (
                            <span className="px-2.5 py-1 rounded-full text-[10px] font-bold bg-slate-100 text-slate-600">
                              DISPENSADA
                            </span>
                          )}
                        </td>
                        <td className="py-3 px-4 text-right">
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              setSelectedAccountCode(acc.code);
                              setSubTab("fichas");
                            }}
                            className="inline-flex items-center space-x-1 px-2.5 py-1 rounded-lg text-xs font-bold text-blue-600 hover:bg-blue-100 transition"
                          >
                            <span>Abrir Ficha</span>
                            <ArrowRight className="w-3 h-3" />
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

      {/* SUBTAB 2: FICHA DE CONCILIAÇÃO INDIVIDUAL */}
      {accounts.length > 0 && subTab === "fichas" && currentAccount && currentFicha && (
        <div className="space-y-6">
          {/* Account Selector & Navigation Bar */}
          <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm flex flex-col md:flex-row items-center justify-between gap-4">
            <div className="flex items-center space-x-2 w-full md:w-auto">
              <button
                onClick={handlePrevAccount}
                disabled={currentIndex <= 0}
                className="p-2 rounded-xl border border-slate-200 text-slate-600 hover:bg-slate-100 disabled:opacity-30 disabled:cursor-not-allowed transition"
                title="Conta anterior"
              >
                <ArrowLeft className="w-4 h-4" />
              </button>

              <div className="flex-1 md:w-96">
                <select
                  value={currentAccount.code}
                  onChange={(e) => setSelectedAccountCode(e.target.value)}
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 text-xs font-semibold bg-white focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  {analyticalAccounts.map((a) => (
                    <option key={a.code} value={a.code}>
                      {a.code} - {a.classification} - {a.description}
                    </option>
                  ))}
                </select>
              </div>

              <button
                onClick={handleNextAccount}
                disabled={currentIndex >= analyticalAccounts.length - 1}
                className="p-2 rounded-xl border border-slate-200 text-slate-600 hover:bg-slate-100 disabled:opacity-30 disabled:cursor-not-allowed transition"
                title="Próxima conta"
              >
                <ArrowRight className="w-4 h-4" />
              </button>
            </div>

            <div className="flex items-center space-x-3 text-xs">
              <span className="text-slate-500 font-mono">
                Conta {currentIndex + 1} de {analyticalAccounts.length}
              </span>

              {/* Status Badge */}
              {currentMetrics?.status === "CONCILIADA" && (
                <div className="flex items-center space-x-1.5 px-3 py-1 rounded-full text-xs font-bold bg-emerald-100 text-emerald-800">
                  <CheckCircle2 className="w-4 h-4" />
                  <span>CONTA CONCILIADA</span>
                </div>
              )}
              {currentMetrics?.status === "SEM_DOC" && (
                <div className="flex items-center space-x-1.5 px-3 py-1 rounded-full text-xs font-bold bg-amber-100 text-amber-800">
                  <AlertTriangle className="w-4 h-4" />
                  <span>SEM DOCUMENTO SUPORTE</span>
                </div>
              )}
              {currentMetrics?.status === "PENDENCIA" && (
                <div className="flex items-center space-x-1.5 px-3 py-1 rounded-full text-xs font-bold bg-rose-100 text-rose-800">
                  <XCircle className="w-4 h-4" />
                  <span>PENDÊNCIA DE CONCILIAÇÃO</span>
                </div>
              )}
              {currentMetrics?.status === "DISPENSADA" && (
                <div className="flex items-center space-x-1.5 px-3 py-1 rounded-full text-xs font-bold bg-slate-100 text-slate-600">
                  <ShieldCheck className="w-4 h-4" />
                  <span>CONCILIAÇÃO DISPENSADA</span>
                </div>
              )}
            </div>
          </div>

          {/* Ficha Header Card (Identificação & Metadados) */}
          <div className="bg-white rounded-2xl border border-slate-200 p-6 shadow-sm space-y-4">
            <div className="grid grid-cols-1 md:grid-cols-4 gap-4 pb-4 border-b border-slate-100 text-xs">
              <div>
                <span className="text-slate-400 font-semibold uppercase">Empresa</span>
                <p className="font-bold text-slate-800 text-sm mt-0.5">{metadata.company_name || "NÃO INFORMADA"}</p>
              </div>
              <div>
                <span className="text-slate-400 font-semibold uppercase">Mês de Referência</span>
                <p className="font-bold text-slate-800 text-sm mt-0.5">{metadata.period || "NÃO INFORMADO"}</p>
              </div>
              <div>
                <span className="text-slate-400 font-semibold uppercase">Responsável Conciliação</span>
                <p className="font-bold text-slate-800 text-sm mt-0.5">{metadata.preparer || "Rodrigo Penhalves"}</p>
              </div>
              <div>
                <span className="text-slate-400 font-semibold uppercase">Revisado Por</span>
                <p className="font-bold text-slate-800 text-sm mt-0.5">{metadata.reviewer || "Supervisão Contábil"}</p>
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pt-1 text-xs">
              <div>
                <span className="text-slate-400 font-semibold uppercase">Código Reduzido</span>
                <p className="font-mono font-black text-slate-900 text-base mt-0.5">{currentAccount.code}</p>
              </div>
              <div>
                <span className="text-slate-400 font-semibold uppercase">Nº da Conta (Classificação)</span>
                <p className="font-mono font-bold text-slate-800 text-sm mt-0.5">{currentAccount.classification}</p>
              </div>
              <div>
                <span className="text-slate-400 font-semibold uppercase">Descrição Oficial</span>
                <p className="font-bold text-slate-900 text-sm mt-0.5">{currentAccount.description}</p>
              </div>
            </div>

            {/* Dispense Option */}
            <div className="pt-3 border-t border-slate-100 flex flex-col md:flex-row md:items-center justify-between gap-3 text-xs bg-slate-50/70 p-3 rounded-xl">
              <label className="flex items-center space-x-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={!!currentFicha.dispensed}
                  onChange={(e) => handleToggleDispense(currentAccount.code, e.target.checked)}
                  className="rounded text-blue-600 focus:ring-blue-500 w-4 h-4"
                />
                <span className="font-bold text-slate-700">
                  Dispensar conciliação desta conta (conta sem saldo / sem movimento)
                </span>
              </label>

              {currentFicha.dispensed && (
                <input
                  type="text"
                  placeholder="Justificativa obrigatória para dispensa..."
                  value={currentFicha.dispense_reason || ""}
                  onChange={(e) => {
                    const r = e.target.value;
                    setFichas((prev) => ({
                      ...prev,
                      [currentAccount.code]: { ...prev[currentAccount.code], dispense_reason: r }
                    }));
                  }}
                  className="px-3 py-1.5 rounded-lg border border-slate-200 text-xs w-full md:w-96 focus:outline-none focus:ring-2 focus:ring-blue-500 bg-white"
                />
              )}
            </div>
          </div>

          {/* Interactive Lançamentos Table */}
          <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
            <div className="p-4 border-b border-slate-200 flex items-center justify-between">
              <div>
                <h3 className="text-sm font-bold text-slate-900">Lançamentos da Conciliação</h3>
                <p className="text-xs text-slate-500">
                  Linha 1 fixa com o saldo do documento suporte. Adicione linhas para pendências ou ajustes contábeis.
                </p>
              </div>
              <button
                onClick={() => handleAddItem(currentAccount.code)}
                className="inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-xl text-xs font-bold bg-blue-50 text-blue-700 hover:bg-blue-100 transition"
              >
                <Plus className="w-3.5 h-3.5" />
                <span>Adicionar Linha</span>
              </button>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-50 border-b border-slate-200 text-slate-500 uppercase tracking-wider font-semibold">
                  <tr>
                    <th className="py-2.5 px-4 w-32">Data</th>
                    <th className="py-2.5 px-4">Histórico / Descrição</th>
                    <th className="py-2.5 px-4 text-right w-44">Débito (R$)</th>
                    <th className="py-2.5 px-4 text-right w-44">Crédito (R$)</th>
                    <th className="py-2.5 px-3 text-center w-12">Ação</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {currentFicha.items.map((item, idx) => {
                    const isFixed = idx === 0;
                    return (
                      <tr key={item.id} className={isFixed ? "bg-blue-50/20" : ""}>
                        <td className="py-2 px-4">
                          <input
                            type="text"
                            value={item.date}
                            onChange={(e) => handleUpdateItem(currentAccount.code, item.id, "date", e.target.value)}
                            className="w-full px-2 py-1 rounded border border-slate-200 font-mono text-xs focus:ring-1 focus:ring-blue-500"
                          />
                        </td>
                        <td className="py-2 px-4">
                          <input
                            type="text"
                            value={item.description}
                            readOnly={isFixed}
                            onChange={(e) => handleUpdateItem(currentAccount.code, item.id, "description", e.target.value)}
                            className={`w-full px-2 py-1 rounded border text-xs focus:ring-1 focus:ring-blue-500 ${
                              isFixed ? "bg-slate-100 font-bold text-slate-700 border-slate-200" : "border-slate-200 text-slate-800"
                            }`}
                          />
                        </td>
                        <td className="py-2 px-4 text-right">
                          <input
                            type="number"
                            step="0.01"
                            value={item.debit === 0 ? "" : item.debit}
                            placeholder="0,00"
                            onChange={(e) =>
                              handleUpdateItem(currentAccount.code, item.id, "debit", parseFloat(e.target.value) || 0)
                            }
                            className="w-full px-2 py-1 rounded border border-slate-200 font-mono text-right text-xs focus:ring-1 focus:ring-blue-500"
                          />
                        </td>
                        <td className="py-2 px-4 text-right">
                          <input
                            type="number"
                            step="0.01"
                            value={item.credit === 0 ? "" : item.credit}
                            placeholder="0,00"
                            onChange={(e) =>
                              handleUpdateItem(currentAccount.code, item.id, "credit", parseFloat(e.target.value) || 0)
                            }
                            className="w-full px-2 py-1 rounded border border-slate-200 font-mono text-right text-xs focus:ring-1 focus:ring-blue-500"
                          />
                        </td>
                        <td className="py-2 px-3 text-center">
                          {!isFixed ? (
                            <button
                              onClick={() => handleRemoveItem(currentAccount.code, item.id)}
                              className="text-slate-400 hover:text-red-600 transition"
                              title="Remover linha"
                            >
                              <Trash2 className="w-3.5 h-3.5 mx-auto" />
                            </button>
                          ) : (
                            <span className="text-slate-300 font-mono text-[10px]">FIXO</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>

                {/* FORMULAS FOOTER (Reproduz exatamente a macro do Excel) */}
                <tfoot className="bg-slate-50 border-t-2 border-slate-300 font-mono font-bold text-xs">
                  {/* SOMA */}
                  <tr className="border-b border-slate-200">
                    <td colSpan={2} className="py-2.5 px-4 uppercase text-slate-700">
                      SOMA
                    </td>
                    <td className="py-2.5 px-4 text-right text-slate-900">
                      {fmtCurrency(currentMetrics?.sumDebit)}
                    </td>
                    <td className="py-2.5 px-4 text-right text-slate-900">
                      {fmtCurrency(currentMetrics?.sumCredit)}
                    </td>
                    <td></td>
                  </tr>

                  {/* SALDO DA CONCILIAÇÃO */}
                  <tr className="border-b border-slate-200 bg-blue-50/40">
                    <td colSpan={2} className="py-2.5 px-4 uppercase text-blue-900">
                      SALDO DA CONCILIAÇÃO
                    </td>
                    <td className="py-2.5 px-4 text-right text-blue-950 font-black">
                      {fmtCurrency(currentMetrics?.concDebit)}
                    </td>
                    <td className="py-2.5 px-4 text-right text-blue-950 font-black">
                      {fmtCurrency(currentMetrics?.concCredit)}
                    </td>
                    <td></td>
                  </tr>

                  {/* SALDO DO BALANCETE */}
                  <tr className="border-b border-slate-200">
                    <td colSpan={2} className="py-2.5 px-4 uppercase text-slate-700">
                      SALDO DO BALANCETE
                    </td>
                    <td className="py-2.5 px-4 text-right text-slate-900">
                      {fmtCurrency(currentMetrics?.bsDebit)}
                    </td>
                    <td className="py-2.5 px-4 text-right text-slate-900">
                      {fmtCurrency(currentMetrics?.bsCredit)}
                    </td>
                    <td></td>
                  </tr>

                  {/* CONFERÊNCIA [FICHA] - [BALANCETE] */}
                  <tr className={currentMetrics?.isZeroDiff ? "bg-emerald-50 text-emerald-900" : "bg-rose-50 text-rose-900"}>
                    <td colSpan={2} className="py-3 px-4 uppercase tracking-wider font-black">
                      CONFERÊNCIA [FICHA] − [BALANCETE]
                    </td>
                    <td className="py-3 px-4 text-right font-black text-sm">
                      {fmtCurrency(currentMetrics?.diffDebit)}
                    </td>
                    <td className="py-3 px-4 text-right font-black text-sm">
                      {fmtCurrency(currentMetrics?.diffCredit)}
                    </td>
                    <td></td>
                  </tr>
                </tfoot>
              </table>
            </div>
          </div>

          {/* Supporting Documents Section (Mandatório para aprovação) */}
          <div className="bg-white rounded-2xl border border-slate-200 p-6 shadow-sm space-y-4">
            <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
              <div>
                <div className="flex items-center space-x-2">
                  <Paperclip className="w-4 h-4 text-blue-600" />
                  <h3 className="text-sm font-bold text-slate-900">Documentos Suporte Anexados</h3>
                  <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-100 text-slate-600">
                    {currentFicha.documents.length} anexo(s)
                  </span>
                </div>
                <p className="text-xs text-slate-500 mt-0.5">
                  Extratos bancários, relatórios auxiliares, planilhas de cálculo ou composições que fundamentam o saldo.
                </p>
              </div>

              <div>
                <input
                  type="file"
                  multiple
                  ref={docInputRef}
                  onChange={(e) => handleDocUpload(e, currentAccount.code)}
                  className="hidden"
                  id={`doc-upload-${currentAccount.code}`}
                />
                <label
                  htmlFor={`doc-upload-${currentAccount.code}`}
                  className="inline-flex items-center space-x-1.5 px-3.5 py-2 rounded-xl text-xs font-bold bg-blue-50 text-blue-700 hover:bg-blue-100 cursor-pointer transition shadow-sm"
                >
                  <Upload className="w-3.5 h-3.5" />
                  <span>Anexar Documento</span>
                </label>
              </div>
            </div>

            {currentFicha.documents.length === 0 ? (
              <div className="p-6 rounded-xl border border-dashed border-slate-200 text-center bg-slate-50/50">
                <FileText className="w-8 h-8 text-slate-300 mx-auto mb-2" />
                <p className="text-xs font-bold text-slate-600">Nenhum documento suporte anexado a esta ficha.</p>
                <p className="text-[11px] text-slate-400 mt-0.5">
                  Para ser considerada CONCILIADA, a conta com saldo precisa conter ao menos um documento de suporte.
                </p>
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {currentFicha.documents.map((doc) => (
                  <div
                    key={doc.id}
                    className="p-3 rounded-xl border border-slate-200 bg-white flex items-center justify-between hover:border-slate-300 transition"
                  >
                    <div className="flex items-center space-x-3 overflow-hidden">
                      <div className="w-9 h-9 rounded-lg bg-blue-50 text-blue-600 flex items-center justify-center shrink-0">
                        <FileText className="w-5 h-5" />
                      </div>
                      <div className="truncate">
                        <p className="text-xs font-bold text-slate-800 truncate" title={doc.name}>
                          {doc.name}
                        </p>
                        <p className="text-[10px] text-slate-400 font-mono">
                          {(doc.size / 1024).toFixed(1)} KB • {doc.uploaded_at}
                        </p>
                      </div>
                    </div>
                    <div className="flex items-center space-x-2 shrink-0">
                      {doc.base64 && (
                        <a
                          href={doc.base64}
                          download={doc.name}
                          className="p-1.5 rounded-lg text-slate-500 hover:text-blue-600 hover:bg-blue-50 transition"
                          title="Baixar comprovante"
                        >
                          <Download className="w-4 h-4" />
                        </a>
                      )}
                      <button
                        onClick={() => handleRemoveDoc(currentAccount.code, doc.id)}
                        className="p-1.5 rounded-lg text-slate-400 hover:text-red-600 hover:bg-red-50 transition"
                        title="Remover documento"
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* SUBTAB 3: ABA BALANCETE COMPLETA COM AUDITORIA (VERIFICAR E DOCS) */}
      {accounts.length > 0 && subTab === "balancete" && (
        <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
          <div className="p-4 border-b border-slate-200 flex flex-col md:flex-row md:items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-bold text-slate-900">Aba Balancete (Q-MAX) com Validação Cruzada</h3>
              <p className="text-xs text-slate-500">
                Visualização fiel do arquivo importado com colunas de auditoria contábil e atalho direto para a ficha.
              </p>
            </div>
            <div className="text-xs font-mono text-slate-500">
              Total de linhas: {accounts.length}
            </div>
          </div>

          <div className="overflow-x-auto max-h-[600px]">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 border-b border-slate-200 text-slate-500 uppercase tracking-wider font-semibold sticky top-0 z-10">
                <tr>
                  <th className="py-2.5 px-3">Cód.</th>
                  <th className="py-2.5 px-4">Classificação</th>
                  <th className="py-2.5 px-4">Descrição</th>
                  <th className="py-2.5 px-3 text-right">Saldo Anterior</th>
                  <th className="py-2.5 px-3 text-right">Débito</th>
                  <th className="py-2.5 px-3 text-right">Crédito</th>
                  <th className="py-2.5 px-4 text-right">Saldo Atual</th>
                  <th className="py-2.5 px-2 text-center">D/C</th>
                  <th className="py-2.5 px-3 text-center">VERIFICAR</th>
                  <th className="py-2.5 px-3 text-center">DOCS</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 font-mono">
                {accounts.map((acc, idx) => {
                  const m = acc.is_analytical ? getFichaMetrics(acc.code) : null;
                  let verifyBadge = "-";
                  let verifyColor = "text-slate-400";

                  if (acc.is_analytical && (acc.classification.startsWith("1") || acc.classification.startsWith("2"))) {
                    if (m?.status === "CONCILIADA") {
                      verifyBadge = "OK";
                      verifyColor = "bg-emerald-100 text-emerald-800";
                    } else if (m?.status === "SEM_DOC") {
                      verifyBadge = "SEM DOCUMENTO";
                      verifyColor = "bg-amber-100 text-amber-800";
                    } else if (m?.status === "PENDENCIA") {
                      verifyBadge = "VALOR DIVERGENTE";
                      verifyColor = "bg-rose-100 text-rose-800";
                    } else if (m?.status === "DISPENSADA") {
                      verifyBadge = "DISPENSADA";
                      verifyColor = "bg-slate-100 text-slate-600";
                    }
                  }

                  const isSynthetic = !acc.is_analytical;

                  return (
                    <tr
                      key={`${acc.code}_${idx}`}
                      className={isSynthetic ? "bg-slate-50/70 font-bold" : "hover:bg-slate-50 transition"}
                    >
                      <td className="py-2 px-3 text-slate-700">{acc.code || ""}</td>
                      <td className="py-2 px-4 text-slate-900 font-medium">{acc.classification}</td>
                      <td className="py-2 px-4 font-sans font-medium text-slate-800 max-w-sm truncate" title={acc.description}>
                        {acc.description}
                      </td>
                      <td className="py-2 px-3 text-right text-slate-600">{fmtCurrency(acc.initial_balance)}</td>
                      <td className="py-2 px-3 text-right text-slate-600">{fmtCurrency(acc.debit)}</td>
                      <td className="py-2 px-3 text-right text-slate-600">{fmtCurrency(acc.credit)}</td>
                      <td className="py-2 px-4 text-right font-bold text-slate-900">{fmtCurrency(acc.final_balance)}</td>
                      <td className="py-2 px-2 text-center font-bold text-slate-700">{acc.indicator}</td>
                      <td className="py-2 px-3 text-center">
                        {verifyBadge !== "-" ? (
                          <span className={`px-2 py-0.5 rounded text-[10px] font-bold ${verifyColor}`}>
                            {verifyBadge}
                          </span>
                        ) : (
                          <span className="text-slate-300">-</span>
                        )}
                      </td>
                      <td className="py-2 px-3 text-center">
                        {m && m.docsCount > 0 ? (
                          <button
                            onClick={() => {
                              setSelectedAccountCode(acc.code);
                              setSubTab("fichas");
                            }}
                            className="inline-flex items-center space-x-1 px-1.5 py-0.5 rounded text-[10px] font-bold bg-blue-100 text-blue-800 hover:bg-blue-200 transition"
                          >
                            <Paperclip className="w-2.5 h-2.5" />
                            <span>{m.docsCount}</span>
                          </button>
                        ) : (
                          <span className="text-slate-300">-</span>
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

      {/* SUBTAB 4: CAPA & INFORMAÇÕES GERAIS */}
      {subTab === "capa" && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          {/* Identificação Geral da Empresa */}
          <div className="bg-white rounded-2xl border border-slate-200 p-6 shadow-sm space-y-4">
            <div className="flex items-center space-x-2 pb-3 border-b border-slate-100">
              <Building2 className="w-5 h-5 text-blue-600" />
              <h3 className="text-base font-bold text-slate-900">Identificação & Dados do Fechamento</h3>
            </div>

            <div className="space-y-3 text-xs">
              <div>
                <label className="font-semibold text-slate-600 block mb-1">Razão Social / Nome da Empresa</label>
                <input
                  type="text"
                  value={metadata.company_name}
                  onChange={(e) => setMetadata({ ...metadata, company_name: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 font-bold focus:ring-2 focus:ring-blue-500"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="font-semibold text-slate-600 block mb-1">CNPJ</label>
                  <input
                    type="text"
                    value={metadata.cnpj}
                    onChange={(e) => setMetadata({ ...metadata, cnpj: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-slate-200 font-mono focus:ring-2 focus:ring-blue-500"
                  />
                </div>
                <div>
                  <label className="font-semibold text-slate-600 block mb-1">Período de Referência</label>
                  <input
                    type="text"
                    value={metadata.period}
                    onChange={(e) => setMetadata({ ...metadata, period: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-slate-200 focus:ring-2 focus:ring-blue-500"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="font-semibold text-slate-600 block mb-1">Responsável pela Conciliação</label>
                  <input
                    type="text"
                    value={metadata.preparer || ""}
                    placeholder="Nome do analista contábil"
                    onChange={(e) => setMetadata({ ...metadata, preparer: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-slate-200 focus:ring-2 focus:ring-blue-500"
                  />
                </div>
                <div>
                  <label className="font-semibold text-slate-600 block mb-1">Data da Conciliação</label>
                  <input
                    type="date"
                    value={metadata.reconciliation_date || ""}
                    onChange={(e) => setMetadata({ ...metadata, reconciliation_date: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-slate-200 focus:ring-2 focus:ring-blue-500"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="font-semibold text-slate-600 block mb-1">Revisado Por</label>
                  <input
                    type="text"
                    value={metadata.reviewer || ""}
                    placeholder="Nome do revisor / supervisor"
                    onChange={(e) => setMetadata({ ...metadata, reviewer: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-slate-200 focus:ring-2 focus:ring-blue-500"
                  />
                </div>
                <div>
                  <label className="font-semibold text-slate-600 block mb-1">Data da Revisão</label>
                  <input
                    type="date"
                    value={metadata.review_date || ""}
                    onChange={(e) => setMetadata({ ...metadata, review_date: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-slate-200 focus:ring-2 focus:ring-blue-500"
                  />
                </div>
              </div>
            </div>
          </div>

          {/* Composição Societária & Dados Cadastrais */}
          <div className="bg-white rounded-2xl border border-slate-200 p-6 shadow-sm space-y-4">
            <div className="flex items-center justify-between pb-3 border-b border-slate-100">
              <div className="flex items-center space-x-2">
                <ShieldCheck className="w-5 h-5 text-blue-600" />
                <h3 className="text-base font-bold text-slate-900">Composição Societária</h3>
              </div>
              <button
                onClick={() =>
                  setPartners([...partners, { id: Date.now().toString(), name: "", cpf: "", quotas: 0 }])
                }
                className="inline-flex items-center space-x-1 px-2.5 py-1 rounded-lg text-xs font-bold bg-blue-50 text-blue-700 hover:bg-blue-100 transition"
              >
                <Plus className="w-3 h-3" />
                <span>Adicionar Sócio</span>
              </button>
            </div>

            <div className="space-y-3">
              {partners.map((p, idx) => {
                const totalQuotas = partners.reduce((acc, it) => acc + (Number(it.quotas) || 0), 0);
                const percent = totalQuotas > 0 ? ((Number(p.quotas) || 0) / totalQuotas) * 100 : 0;
                return (
                  <div key={p.id} className="grid grid-cols-12 gap-2 items-center text-xs">
                    <div className="col-span-5">
                      <input
                        type="text"
                        placeholder="Nome do Sócio"
                        value={p.name}
                        onChange={(e) => {
                          const val = e.target.value;
                          setPartners(partners.map((item) => (item.id === p.id ? { ...item, name: val } : item)));
                        }}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-slate-200 text-xs font-semibold focus:ring-1 focus:ring-blue-500"
                      />
                    </div>
                    <div className="col-span-3">
                      <input
                        type="text"
                        placeholder="CPF / CNPJ"
                        value={p.cpf}
                        onChange={(e) => {
                          const val = e.target.value;
                          setPartners(partners.map((item) => (item.id === p.id ? { ...item, cpf: val } : item)));
                        }}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-slate-200 text-xs font-mono focus:ring-1 focus:ring-blue-500"
                      />
                    </div>
                    <div className="col-span-2">
                      <input
                        type="number"
                        placeholder="Quotas"
                        value={p.quotas === 0 ? "" : p.quotas}
                        onChange={(e) => {
                          const val = parseFloat(e.target.value) || 0;
                          setPartners(partners.map((item) => (item.id === p.id ? { ...item, quotas: val } : item)));
                        }}
                        className="w-full px-2 py-1.5 rounded-lg border border-slate-200 text-xs font-mono text-right focus:ring-1 focus:ring-blue-500"
                      />
                    </div>
                    <div className="col-span-1 text-center font-bold text-slate-700 font-mono">
                      {percent.toFixed(1)}%
                    </div>
                    <div className="col-span-1 text-right">
                      {partners.length > 1 && (
                        <button
                          onClick={() => setPartners(partners.filter((item) => item.id !== p.id))}
                          className="text-slate-400 hover:text-red-600 transition"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>

            <div className="pt-4 border-t border-slate-100 space-y-3 text-xs">
              <div>
                <label className="font-semibold text-slate-600 block mb-1">Atividades da Empresa</label>
                <textarea
                  rows={2}
                  value={generalInfo.activities}
                  onChange={(e) => setGeneralInfo({ ...generalInfo, activities: e.target.value })}
                  placeholder="Descrição sucinta do objeto social..."
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 focus:ring-2 focus:ring-blue-500"
                />
              </div>

              <div>
                <label className="font-semibold text-slate-600 block mb-1">Observações Gerais do Fechamento</label>
                <textarea
                  rows={2}
                  value={generalInfo.general_notes}
                  onChange={(e) => setGeneralInfo({ ...generalInfo, general_notes: e.target.value })}
                  placeholder="Particularidades contábeis, regimes tributários ou notas relevantes..."
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 focus:ring-2 focus:ring-blue-500"
                />
              </div>
            </div>
          </div>
        </div>
      )}

      {/* SUBTAB 5: OCORRÊNCIAS DE FECHAMENTO */}
      {subTab === "ocorrencias" && (
        <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden space-y-4 p-6">
          <div className="flex items-center justify-between pb-3 border-b border-slate-200">
            <div>
              <h3 className="text-base font-bold text-slate-900">Ocorrências de Fechamento Contábil</h3>
              <p className="text-xs text-slate-500">
                Alimentada automaticamente com contas em PENDÊNCIA ou SEM DOCUMENTO. Defina ações, responsáveis e prazos.
              </p>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 border-b border-slate-200 text-slate-500 uppercase tracking-wider font-semibold">
                <tr>
                  <th className="py-2.5 px-3">Cód.</th>
                  <th className="py-2.5 px-4">Conta</th>
                  <th className="py-2.5 px-4">Pontos de Atenção</th>
                  <th className="py-2.5 px-3 text-right">Diferença</th>
                  <th className="py-2.5 px-4">Ação Necessária</th>
                  <th className="py-2.5 px-3">Responsável</th>
                  <th className="py-2.5 px-3">Prazo</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {analyticalAccounts
                  .filter((a) => {
                    const m = getFichaMetrics(a.code);
                    return m && (m.status === "PENDENCIA" || m.status === "SEM_DOC");
                  })
                  .map((acc) => {
                    const m = getFichaMetrics(acc.code);
                    const oc = ocorrencias[acc.code] || {
                      points_of_attention: m?.status === "SEM_DOC" ? "Falta anexar documento suporte" : "Diferença no saldo da conciliação",
                      action: "",
                      responsible: metadata.preparer || "",
                      deadline: ""
                    };

                    const handleUpdateOc = (field: string, val: string) => {
                      setOcorrencias((prev) => ({
                        ...prev,
                        [acc.code]: { ...oc, [field]: val }
                      }));
                    };

                    return (
                      <tr key={acc.code}>
                        <td className="py-2 px-3 font-mono font-bold text-slate-900">{acc.code}</td>
                        <td className="py-2 px-4 font-semibold text-slate-800 max-w-xs truncate" title={acc.description}>
                          {acc.description}
                        </td>
                        <td className="py-2 px-4">
                          <input
                            type="text"
                            value={oc.points_of_attention}
                            onChange={(e) => handleUpdateOc("points_of_attention", e.target.value)}
                            className="w-full px-2 py-1 rounded border border-slate-200 text-xs focus:ring-1 focus:ring-blue-500"
                          />
                        </td>
                        <td className="py-2 px-3 text-right font-mono font-bold text-rose-600">
                          {m ? fmtCurrency(Math.max(m.diffDebit, m.diffCredit)) : "0,00"}
                        </td>
                        <td className="py-2 px-4">
                          <input
                            type="text"
                            placeholder="Definir ação corretiva..."
                            value={oc.action}
                            onChange={(e) => handleUpdateOc("action", e.target.value)}
                            className="w-full px-2 py-1 rounded border border-slate-200 text-xs focus:ring-1 focus:ring-blue-500"
                          />
                        </td>
                        <td className="py-2 px-3">
                          <input
                            type="text"
                            value={oc.responsible}
                            onChange={(e) => handleUpdateOc("responsible", e.target.value)}
                            className="w-full px-2 py-1 rounded border border-slate-200 text-xs focus:ring-1 focus:ring-blue-500"
                          />
                        </td>
                        <td className="py-2 px-3">
                          <input
                            type="date"
                            value={oc.deadline}
                            onChange={(e) => handleUpdateOc("deadline", e.target.value)}
                            className="w-full px-2 py-1 rounded border border-slate-200 text-xs focus:ring-1 focus:ring-blue-500"
                          />
                        </td>
                      </tr>
                    );
                  })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* SUBTAB 6: CHECKLIST DE FECHAMENTO */}
      {subTab === "checklist" && (
        <div className="bg-white rounded-2xl border border-slate-200 p-6 shadow-sm space-y-6">
          <div>
            <h3 className="text-base font-bold text-slate-900">Checklist de Envio dos Relatórios Contábeis</h3>
            <p className="text-xs text-slate-500">
              Conferência dos pré-requisitos antes do envio final e encerramento do exercício.
            </p>
          </div>

          <div className="space-y-3">
            {[
              { id: "1", title: "1. Balancete de Verificação", desc: "Balancete oficial emitido e conferido com os livros auxiliares." },
              { id: "2", title: "2. Mapeamento de Todas as Contas", desc: "Todas as contas analíticas de Ativo (1) e Passivo (2) possuem ficha gerada." },
              { id: "3", title: "3. Conciliação Bancária & Aplicações", desc: "Saldos bancários batem integralmente com os extratos bancários na data base." },
              { id: "4", title: "4. Contas a Receber / Faturamento", desc: "Composição de títulos em aberto bate com o saldo contábil da conta de clientes." },
              { id: "5", title: "5. Fornecedores / Contas a Pagar", desc: "Contas de fornecedores batem com a composição de notas em aberto." },
              { id: "6", title: "6. Obrigações Fiscais e Trabalhistas", desc: "Guias de impostos (DAS, GPS, DARF, FGTS) e folha batem com o passivo." },
              { id: "7", title: "7. Documentos Suporte Anexados", desc: "Todas as contas ativas contêm comprovantes anexados nas fichas de conciliação." },
              { id: "8", title: "8. Revisão e Aprovação da Supervisão", desc: "Mapa revisado e aprovado pelo revisor contábil responsável." },
            ].map((chk) => {
              const item = checklist[chk.id] || { status: "NA", notes: "" };
              const handleSetStatus = (s: "S" | "N" | "NA") => {
                setChecklist({
                  ...checklist,
                  [chk.id]: { ...item, status: s }
                });
              };
              const handleSetNotes = (notes: string) => {
                setChecklist({
                  ...checklist,
                  [chk.id]: { ...item, notes }
                });
              };

              return (
                <div
                  key={chk.id}
                  className="p-4 rounded-xl border border-slate-200 bg-slate-50/50 flex flex-col md:flex-row md:items-center justify-between gap-4 text-xs"
                >
                  <div className="md:w-1/2">
                    <p className="font-bold text-slate-900">{chk.title}</p>
                    <p className="text-slate-500 text-[11px] mt-0.5">{chk.desc}</p>
                  </div>

                  <div className="flex items-center space-x-2">
                    {(["S", "N", "NA"] as const).map((opt) => (
                      <button
                        key={opt}
                        onClick={() => handleSetStatus(opt)}
                        className={`px-3 py-1.5 rounded-lg font-bold transition text-xs ${
                          item.status === opt
                            ? opt === "S"
                              ? "bg-emerald-600 text-white"
                              : opt === "N"
                              ? "bg-rose-600 text-white"
                              : "bg-slate-700 text-white"
                            : "bg-white border border-slate-200 text-slate-600 hover:bg-slate-100"
                        }`}
                      >
                        {opt === "S" ? "SIM" : opt === "N" ? "NÃO" : "N/A"}
                      </button>
                    ))}
                  </div>

                  <div className="flex-1">
                    <input
                      type="text"
                      placeholder="Observações da conferência..."
                      value={item.notes}
                      onChange={(e) => handleSetNotes(e.target.value)}
                      className="w-full px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-xs focus:ring-1 focus:ring-blue-500"
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
