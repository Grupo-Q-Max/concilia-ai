"use client";

import { useRef as useSyncRefV5 } from "react";
import {
    createRefreshCenterV5,
    fetchJobSnapshotV5,
    notifyRefreshV5
} from "@/lib/refresh-v5";


import dynamic from "next/dynamic";
import React, { useState, useEffect } from "react";
import { Header } from "@/components/Header";
import { isIndependentModule, Sidebar, NavTab } from "@/components/Sidebar";
import { Dashboard } from "@/components/Dashboard";
import { ExportDownloadButton } from "@/components/ExportDownloadButton";
import LoginView from "@/components/LoginView";
import { api, approveOpeningV5, type Transaction, deleteHistory, extendJobRetention, getStoredAuthUser, getStoredAuthToken, clearStoredAuth, getMe, sendActivityHeartbeat, AuthUser, OnlineUser, JobReadError } from "@/lib/api";
import { Loader2, AlertCircle, FileSpreadsheet, History as HistoryIcon, Clock, CalendarPlus } from "lucide-react";

const ModuleLoading = () => (
  <div role="status" aria-label="Carregando módulo" className="space-y-4 p-2 animate-pulse">
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
      {[0, 1, 2, 3].map((k) => (
        <div key={k} className="h-20 rounded-xl bg-slate-200/70 border border-slate-200" />
      ))}
    </div>
    <div className="h-64 rounded-2xl bg-slate-100 border border-slate-200" />
    <span className="sr-only">Carregando módulo…</span>
  </div>
);

const BankReconciliationView = dynamic(() => import("@/components/BankReconciliationView"), { loading: ModuleLoading });
const BalanceSheetReconciliationView = dynamic(() => import("@/components/BalanceSheetReconciliationView"), { loading: ModuleLoading });
const AuditDocumentsView = dynamic(() => import("@/components/AuditDocumentsView"), { loading: ModuleLoading });
const SmartSuggestions = dynamic(() => import("@/components/SmartSuggestions"), { loading: ModuleLoading });
const PayrollPostingsView = dynamic(() => import("@/components/PayrollPostingsView"), { loading: ModuleLoading });
const ReconciledTable = dynamic(() => import("@/components/ReconciledTable").then((m) => m.ReconciledTable), { loading: ModuleLoading });
const OpenInvoicesTable = dynamic(() => import("@/components/OpenInvoicesTable").then((m) => m.OpenInvoicesTable), { loading: ModuleLoading });
const DivergencesTable = dynamic(() => import("@/components/DivergencesTable").then((m) => m.DivergencesTable), { loading: ModuleLoading });
const SupplierSummaryTable = dynamic(() => import("@/components/SupplierSummaryTable").then((m) => m.SupplierSummaryTable), { loading: ModuleLoading });
const BalanceCompositionTable = dynamic(() => import("@/components/BalanceCompositionTable").then((m) => m.BalanceCompositionTable), { loading: ModuleLoading });
const ManualMatchModal = dynamic(() => import("@/components/ManualMatchModal").then((m) => m.ManualMatchModal));
const MathAuditModal = dynamic(() => import("@/components/MathAuditModal").then((m) => m.MathAuditModal));
const UploadModal = dynamic(() => import("@/components/UploadModal").then((m) => m.UploadModal));
const SettingsModal = dynamic(() => import("@/components/SettingsModal").then((m) => m.SettingsModal));
const UserManagementModal = dynamic(() => import("@/components/UserManagementModal").then((m) => m.UserManagementModal));
const ActivityMonitorModal = dynamic(() => import("@/components/ActivityMonitorModal"));
const DocumentCompareView = dynamic(() => import("@/components/DocumentCompareView"), { loading: ModuleLoading });

function formatExpiryFull(iso?: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatRemainingShort(item: { days_remaining?: number; hours_remaining?: number }): string {
  const hrs = Math.max(0, Number(item?.hours_remaining) || 0);
  const days = Math.max(0, Number(item?.days_remaining) || 0);
  if (hrs <= 0) return "Expira em breve";
  if (days >= 1) return `Expira em ${days}d (${Math.round(hrs)}h)`;
  return `Expira em ${Math.max(1, Math.round(hrs))}h`;
}

export default function Home() {
  const [currentUser, setCurrentUser] = useState<AuthUser | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [isUsersOpen, setIsUsersOpen] = useState(false);
  const [isActivityOpen, setIsActivityOpen] = useState(false);
  const [onlineUsers, setOnlineUsers] = useState<OnlineUser[]>([]);

  const [currentTab, setCurrentTab] = useState<NavTab>("dashboard");
  const [centralSubTab, setCentralSubTab] = useState<"composition" | "current" | "opening">("composition");
  const [jobs, setJobs] = useState<any[]>([]);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  
  // Data state
  const [jobSummary, setJobSummary] = useState<any>(null);
  const [reconciledItems, setReconciledItems] = useState<any[]>([]);
  const [openItems, setOpenItems] = useState<any[]>([]);
  const [divergencesData, setDivergencesData] = useState<{ divergent_pairs: any[]; unmapped_debits: any[]; opening_pending?: Transaction[] }>({
    divergent_pairs: [],
    unmapped_debits: []
  });
  const [supplierSummary, setSupplierSummary] = useState<any[]>([]);
  
  const [loading, setLoading] = useState(true);
  const [extendingJob, setExtendingJob] = useState(false);
  const [retentionNotice, setRetentionNotice] = useState<string | null>(null);
  const [documentNotice, setDocumentNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Modals & responsive navigation
  const [isUploadOpen, setIsUploadOpen] = useState(false);
  const [uploadContinuation, setUploadContinuation] = useState<{ jobId: string; label: string } | null>(null);
  const [continuationNotice, setContinuationNotice] = useState<string | null>(null);

  const [isAuditOpen, setIsAuditOpen] = useState(false);
  const [isSettingsOpen, setIsSettingsOpen] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const resetWorkspaceState = () => {
    setJobs([]);
    setActiveJobId(null);
    setJobSummary(null);
    setReconciledItems([]);
    setOpenItems([]);
    setDivergencesData({ divergent_pairs: [], unmapped_debits: [] });
    setSupplierSummary([]);
    setDocumentNotice(null);
    setError(null);
  };

  useEffect(() => {
    if (!currentUser) {
      setOnlineUsers([]);
      return;
    }
    const tabLabels: Record<string, string> = {
      dashboard: "Razão • Dashboard",
      reconciled: "Razão • Conciliados",
      open: "Razão • Em Aberto",
      divergences: "Razão • Divergências",
      suppliers: "Razão • Fornecedores",
      composition: "Razão • Composição",
      bank: "Conciliação Bancária",
      balancete: "Mapa de Conciliação",
      auditoria: "Auditoria Contábil",
      payroll: "Lançamentos Folha",
    };
    const label = tabLabels[currentTab] || "Painel";
    let stopped = false;
    const ping = async () => {
      try {
        const res = await sendActivityHeartbeat(label);
        if (!stopped && Array.isArray(res.online_users)) {
          setOnlineUsers(res.online_users);
        }
      } catch {
        // non-blocking
      }
    };
    void ping();
    const timer = setInterval(() => void ping(), 45000);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [currentUser, currentTab]);

  // Load jobs list
  const loadJobs = async () => {
    try {
      setLoading(true);
      setError(null);
      const list = await api.getJobs();
      setJobs(list);
      if (list.length > 0) {
        const stillExists = list.some((j: any) => j.id === activeJobId);
        if (!activeJobId || !stillExists) {
          setActiveJobId(list[0].id);
        } else {
          setLoading(false);
        }
      } else {
        setActiveJobId(null);
        setJobSummary(null);
        setReconciledItems([]);
        setOpenItems([]);
        setDivergencesData({ divergent_pairs: [], unmapped_debits: [] });
        setSupplierSummary([]);
        setLoading(false);
      }
    } catch (err: any) {
      setError("Erro ao carregar histórico: verifique sua sessão ou conexão com o servidor.");
      setLoading(false);
    }
  };

  const handleLogout = () => {
    clearStoredAuth();
    setCurrentUser(null);
    resetWorkspaceState();
  };

  useEffect(() => {
    let active = true;
    const validateSession = async () => {
      const token = getStoredAuthToken();
      const storedUser = getStoredAuthUser();
      if (!token || !storedUser) {
        clearStoredAuth();
        if (active) setAuthChecked(true);
        return;
      }
      try {
        const liveUser = await getMe();
        if (active) {
          setCurrentUser(liveUser);
          setAuthChecked(true);
          loadJobs();
        }
      } catch {
        clearStoredAuth();
        if (active) {
          setCurrentUser(null);
          resetWorkspaceState();
          setAuthChecked(true);
        }
      }
    };
    validateSession();

    const onAuthExpired = () => {
      handleLogout();
    };
    window.addEventListener("concilia-auth-expired", onAuthExpired);
    return () => {
      active = false;
      window.removeEventListener("concilia-auth-expired", onAuthExpired);
    };
  }, []);

  const handleUploadSuccess = async (newJobId: string, continuing: boolean) => {
    if (continuing) {
      if (activeDocumentV5.current !== newJobId) return;
      setContinuationNotice("Novo Razão anexado. As baixas anteriores e os saldos em aberto foram preservados.");
      try {
        await refreshActiveJob();
        await loadJobs();
      } catch {
        setError("O Razão foi anexado, mas a tela não atualizou. Recarregue o documento antes de continuar.");
      }
      return;
    }
    setContinuationNotice(null);
    setDocumentNotice(null);
    await loadJobs();
    setActiveJobId(newJobId);
    setCurrentTab("dashboard");
  };




  // CONCILIA_V5_SAFE_REFRESH_23E

  const refreshCenterV5 = useSyncRefV5(
    createRefreshCenterV5()
  );

  const activeDocumentV5 = useSyncRefV5(activeJobId);

  activeDocumentV5.current = activeJobId;

  const [refreshRevisionV5, setRefreshRevisionV5] =
    useState(0);

  const refreshActiveJob = async () => {

    const id = activeJobId;

    if (!id || activeDocumentV5.current !== id) {
      return;
    }

    const center = refreshCenterV5.current;
    const ticket = center.begin(id);

    const isCurrent = () =>
      center.isCurrent(ticket) &&
      activeDocumentV5.current === id;

    try {

      const snapshot = await fetchJobSnapshotV5(id, ticket.signal);

      if (!isCurrent()) return;

      setJobSummary(snapshot.summary);
      setReconciledItems(snapshot.reconciled);
      setOpenItems(snapshot.open);
      setDivergencesData(snapshot.divergences);
      setSupplierSummary(snapshot.suppliers);

      setError(null);

      setRefreshRevisionV5(v => v + 1);

      notifyRefreshV5(id, "snapshot");

    } catch (err) {

      if (!isCurrent()) return;

      if (err instanceof JobReadError && err.status === 404) {
        const available = await api.getJobs(ticket.signal).catch(() => null);
        if (!isCurrent()) return;
        if (Array.isArray(available)) {
          setJobs(available);
          if (!available.some((job) => job.id === id)) {
            const nextId = available[0]?.id ?? null;
            setDocumentNotice("O Razão selecionado não está mais disponível. A lista de documentos foi atualizada.");
            setContinuationNotice(null);
            setUploadContinuation(null);
            setCurrentTab("dashboard");
            setLoading(Boolean(nextId));
            activeDocumentV5.current = nextId;
            setActiveJobId(nextId);
            return;
          }
        }
      }

      throw err;

    } finally {

      if (isCurrent()) {
        setLoading(false);
      }

    }

  };

  const loadActiveDocument = async () => {
    if (!activeJobId) {
      await loadJobs();
      return;
    }

    setLoading(true);
    setError(null);
    try {
      await refreshActiveJob();
    } catch (err) {
      if (activeDocumentV5.current === activeJobId) {
        setError(err instanceof Error ? err.message : "Falha ao carregar o documento.");
      }
    }
  };

  useEffect(() => {

    const center = refreshCenterV5.current;

    center.invalidate();

    setJobSummary(null);
    setReconciledItems([]);
    setOpenItems([]);
    setDivergencesData({
      divergent_pairs: [],
      unmapped_debits: []
    });
    setSupplierSummary([]);

    setError(null);

    if (!activeJobId) {
      return;
    }

    void loadActiveDocument();

    return () => {

      center.invalidate();

    };

  }, [activeJobId]);

  // CONCILIA_V5_MANUAL_UI_30A3C4A
  const handleManualMatchConfirm = async (
    invId: string,
    payId: string,
    expectedInvoiceRemaining: string,
    expectedPaymentRemaining: string,
    opening?: Transaction["opening"],
  ) => {
    const jobId = activeJobId;

    if (!jobId || activeDocumentV5.current !== jobId) {
      throw new Error(
        "Documento ativo alterado. Atualize os dados."
      );
    }

    const result = opening
      ? await approveOpeningV5(jobId, {
          opening_index: opening.index,
          opening_hash: opening.hash,
          payment_trans_id: payId,
          opening_amount: expectedInvoiceRemaining,
          payment_amount: expectedPaymentRemaining,
        }, true)
      : await api.manualMatch(
          jobId,
          invId,
          payId,
          "Conciliação manual revisada pelo usuário.",
          {
            expected_invoice_remaining: expectedInvoiceRemaining,
            expected_payment_remaining: expectedPaymentRemaining,
            approval_source: "MANUAL",
            confirm_review: true
          }
        );

    if (!result.success) {
      throw new Error(
        result.detail || "Nao foi possivel concluir a baixa."
      );
    }
  };



  const [deleting, setDeleting] = useState(false);

  const removeHistory = async (id?: string) => {
    const message = id
      ? "Excluir este documento e sua conciliacao?"
      : "Excluir TODOS os documentos do historico?";
    if (!window.confirm(message)) return;

    setDeleting(true);
    try {
      await deleteHistory(id);
      window.location.reload();
    } catch (err: any) {
      window.alert(err.message);
    } finally {
      setDeleting(false);
    }
  };

  const counts = {
    reconciled: reconciledItems.length,
    open: openItems.length,
    divergences: (divergencesData?.divergent_pairs?.length || 0) + (divergencesData?.unmapped_debits?.length || 0),
    suppliers: supplierSummary.length,
  };

  const isIndependentTab = isIndependentModule(currentTab) || currentTab === "compare";

  if (!authChecked) {
    return (
      <div className="min-h-screen bg-slate-900 flex flex-col items-center justify-center space-y-3">
        <Loader2 className="w-8 h-8 animate-spin text-blue-500" />
        <p className="text-xs text-slate-400 font-medium">Carregando sessão...</p>
      </div>
    );
  }

  if (!currentUser) {
    return (
      <LoginView
        onLoginSuccess={(user) => {
          resetWorkspaceState();
          setCurrentUser(user);
          loadJobs();
        }}
      />
    );
  }

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col">
      {/* Top Header */}
      <Header
        job={jobSummary?.job?.id === activeJobId ? jobSummary.job : undefined}
        activeTab={currentTab}
        currentUser={currentUser}
        onlineUsers={onlineUsers}
        mobileMenuOpen={mobileMenuOpen}
        onToggleMobileMenu={() => setMobileMenuOpen((v) => !v)}
        onOpenUpload={() => setIsUploadOpen(true)}
        onOpenAudit={() => setIsAuditOpen(true)}
        onOpenSettings={() => setIsSettingsOpen(true)}
        onOpenUsers={() => setIsUsersOpen(true)}
        onOpenActivity={() => setIsActivityOpen(true)}
        onLogout={handleLogout}
      />


      {!isIndependentTab && (
      <div className="bg-white border-b border-slate-200 px-4 sm:px-6 py-2.5 flex flex-wrap items-center gap-2.5">
        <label htmlFor="document-selector" className="text-xs font-bold text-slate-700 whitespace-nowrap flex items-center gap-1.5">
          <Clock className="w-3.5 h-3.5 text-blue-600 shrink-0" />
          <span>Documento selecionado</span>
        </label>
        <select
          id="document-selector"
          value={activeJobId || ""}
          disabled={loading || deleting || jobs.length === 0}
          onChange={(e) => {
            refreshCenterV5.current.invalidate();
            activeDocumentV5.current = e.target.value;
            setJobSummary(null);
            setReconciledItems([]);
            setOpenItems([]);
            setDivergencesData({
              divergent_pairs: [],
              unmapped_debits: []
            });
            setSupplierSummary([]);
            setDocumentNotice(null);
            setLoading(true);
            setActiveJobId(e.target.value);
            setCurrentTab("dashboard");
          }}
          className="flex-1 min-w-[200px] max-w-2xl border border-slate-300 rounded-lg px-3 py-1.5 text-xs sm:text-sm bg-slate-50"
        >
          <option value="" disabled>
            {jobs.length === 0
              ? "Nenhum documento salvo (retidos automaticamente por 3 dias)"
              : "Nenhum documento selecionado"}
          </option>
          {jobs.map((j) => (
            <option key={j.id} value={j.id}>
              {j.filename} — {j.company_name} ({j.period || "s/ período"}) • {new Date(j.created_at).toLocaleString("pt-BR")} • {formatRemainingShort(j)}
            </option>
          ))}
        </select>
        <span className="text-xs text-slate-500 whitespace-nowrap">
          {jobs.length} documento(s)
        </span>
        {(() => {
          const activeJobObj = jobs.find((j) => j.id === activeJobId);
          if (!activeJobObj) return null;
          return (
            <span
              title={`Salvo até ${formatExpiryFull(activeJobObj.expires_at)}${
                (activeJobObj.extensions_count || 0) > 0
                  ? ` • Prorrogado ${activeJobObj.extensions_count}x`
                  : ""
              }`}
              className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-bold whitespace-nowrap ${
                (activeJobObj.hours_remaining ?? 72) <= 24
                  ? "bg-amber-100 text-amber-800 border border-amber-300"
                  : "bg-blue-50 text-blue-700 border border-blue-200"
              }`}
            >
              <Clock className="w-3 h-3 shrink-0" />
              <span>{formatRemainingShort(activeJobObj)}</span>
            </span>
          );
        })()}
        <div className="flex items-center gap-2 ml-auto">
          <button
            type="button"
            disabled={loading || deleting || extendingJob || !activeJobId}
            onClick={async () => {
              if (!activeJobId) return;
              setExtendingJob(true);
              setRetentionNotice(null);
              try {
                const updated = await extendJobRetention(activeJobId, 3);
                setJobs((prev) => prev.map((j) => (j.id === activeJobId ? { ...j, ...updated } : j)));
                setRetentionNotice(`Prazo prorrogado em +3 dias! Salvo até ${formatExpiryFull(updated.expires_at)}.`);
                setTimeout(() => setRetentionNotice(null), 5000);
              } catch (err: any) {
                setError(err?.message || "Erro ao prorrogar o prazo do documento.");
              } finally {
                setExtendingJob(false);
              }
            }}
            title="Prorrogar prazo de retenção deste documento em +3 dias"
            className="inline-flex items-center gap-1.5 border border-indigo-200 bg-indigo-50 text-indigo-700 hover:bg-indigo-100 rounded-lg px-3 py-1.5 text-xs font-bold disabled:opacity-40 whitespace-nowrap transition"
          >
            {extendingJob ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
            ) : (
              <CalendarPlus className="w-3.5 h-3.5 shrink-0" />
            )}
            <span>Prorrogar prazo (+3 dias)</span>
          </button>
          <button
            disabled={loading || deleting || !activeJobId}
            onClick={() => removeHistory(activeJobId || undefined)}
            className="border border-red-200 text-red-700 hover:bg-red-50 rounded-lg px-3 py-1.5 text-xs font-semibold disabled:opacity-40 whitespace-nowrap transition"
          >
            Excluir selecionado
          </button>
          <button
            disabled={loading || deleting || jobs.length === 0}
            onClick={() => removeHistory()}
            className="bg-red-600 hover:bg-red-700 text-white rounded-lg px-3 py-1.5 text-xs font-semibold disabled:opacity-40 whitespace-nowrap transition"
          >
            Limpar histórico
          </button>
        </div>
        {retentionNotice && (
          <div className="w-full text-xs font-semibold text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-lg px-3 py-1.5">
            {retentionNotice}
          </div>
        )}
        {(() => {
          const expiringSoon = jobs.filter((j) => (j.hours_remaining ?? 72) <= 24);
          if (expiringSoon.length === 0) return null;
          return (
            <div className="w-full flex flex-wrap items-center justify-between gap-2 text-xs font-semibold text-amber-900 bg-amber-50 border border-amber-300 rounded-lg px-3 py-1.5">
              <span>
                Atenção: <strong>{expiringSoon.length}</strong> documento(s) expira(m) em menos de 24h (
                {expiringSoon.slice(0, 2).map((x) => x.filename).join(", ")}
                {expiringSoon.length > 2 ? "..." : ""}).
              </span>
              <button
                type="button"
                disabled={extendingJob}
                onClick={async () => {
                  setExtendingJob(true);
                  try {
                    for (const j of expiringSoon) {
                      const upd = await extendJobRetention(j.id, 3);
                      setJobs((prev) => prev.map((it) => (it.id === j.id ? { ...it, ...upd } : it)));
                    }
                    setRetentionNotice(`Prazo prorrogado em +3 dias para ${expiringSoon.length} documento(s)!`);
                    setTimeout(() => setRetentionNotice(null), 5000);
                  } finally {
                    setExtendingJob(false);
                  }
                }}
                className="rounded-md bg-amber-600 hover:bg-amber-700 text-white px-2.5 py-1 text-[11px] font-extrabold transition"
              >
                Prorrogar todos (+3 dias)
              </button>
            </div>
          );
        })()}
      </div>
      )}

      <div className="flex-1 flex max-w-7xl w-full mx-auto">
        {/* Left Sidebar */}
        <Sidebar
          currentTab={currentTab}
          onSelectTab={setCurrentTab}
          accountType={jobSummary?.job?.account_type || "PAYABLE"}
          mobileOpen={mobileMenuOpen}
          onCloseMobile={() => setMobileMenuOpen(false)}
          counts={counts}
        />

        {/* Main Content Area */}
        <main className="flex-1 p-6 overflow-y-auto">
          {/* Módulos independentes: não dependem do Razão Geral */}
          {currentTab === "bank" && (
            <BankReconciliationView
              activeJobId={activeJobId || undefined}
              activeJobFilename={jobSummary?.job?.filename}
              activeJobCompanyName={jobSummary?.job?.company_name}
            />
          )}
          {currentTab === "balancete" && <BalanceSheetReconciliationView />}
          {currentTab === "auditoria" && <AuditDocumentsView />}
          {currentTab === "payroll" && <PayrollPostingsView />}
          {currentTab === "compare" && (
            <DocumentCompareView onBack={() => setCurrentTab("composition")} />
          )}

          {!isIndependentTab && documentNotice && (
            <p role="status" className="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
              {documentNotice}
            </p>
          )}
          {!isIndependentTab && !loading && !error && activeJobId && jobSummary?.job?.id === activeJobId && (
            <div className="flex justify-end mb-4">
              <ExportDownloadButton
                key={`${activeJobId}:${currentTab}`}
                url={api.getTabExportUrl(activeJobId, currentTab)}
                filename={currentTab === "composition" ? "composicao-do-saldo-final.xlsx" : "conciliacao.xlsx"}
                className="inline-flex items-center gap-2 bg-emerald-700 hover:bg-emerald-800 text-white rounded-lg px-4 py-2 text-sm font-semibold"
              >
                <FileSpreadsheet className="w-4 h-4" />
                Exportar esta aba (Excel)
              </ExportDownloadButton>
            </div>
          )}
          {isIndependentTab ? null : loading ? (
            <div className="h-96 flex flex-col items-center justify-center space-y-3 text-slate-500">
              <Loader2 className="w-8 h-8 animate-spin text-blue-600" />
              <p className="text-xs font-medium">Carregando auditoria contábil...</p>
            </div>
          ) : error ? (
            <div className="p-6 rounded-xl bg-white border border-rose-200 shadow-sm text-center space-y-3">
              <AlertCircle className="w-8 h-8 text-rose-500 mx-auto" />
              <h3 className="text-base font-bold text-slate-900">Falha ao carregar os dados</h3>
              <p className="text-xs text-slate-500 max-w-md mx-auto">{error}</p>
              <button
                type="button"
                onClick={() => void loadActiveDocument()}
                className="px-4 py-2 bg-blue-600 text-white text-xs font-semibold rounded-lg shadow hover:bg-blue-500 transition"
              >
                Tentar novamente
              </button>
            </div>
          ) : !activeJobId ? (
            /* Empty State: 2 opções lado a lado (Importar Razão Contábil | Comparativo entre Documentos) */
            <div className="grid grid-cols-1 md:grid-cols-2 gap-6 py-4">
              <div className="min-h-[320px] flex flex-col items-center justify-center space-y-4 text-center p-8 bg-white rounded-2xl border border-slate-200 shadow-sm hover:border-blue-300 transition">
                <div className="w-14 h-14 rounded-2xl bg-blue-50 text-blue-600 flex items-center justify-center">
                  <FileSpreadsheet className="w-8 h-8" />
                </div>
                <div>
                  <h3 className="text-base font-bold text-slate-900">Importar Razão Contábil</h3>
                  <p className="text-xs text-slate-500 mt-1 max-w-sm">
                    Envie o arquivo Razão.xls ou qualquer planilha de razão contábil para iniciar a conciliação automática.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setIsUploadOpen(true)}
                  className="px-5 py-2.5 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-xs font-semibold shadow transition cursor-pointer"
                >
                  Importar Razão Contábil Agora
                </button>
              </div>

              <div className="min-h-[320px] flex flex-col items-center justify-center space-y-4 text-center p-8 bg-white rounded-2xl border border-slate-200 shadow-sm hover:border-indigo-300 transition">
                <div className="w-14 h-14 rounded-2xl bg-indigo-50 text-indigo-600 flex items-center justify-center">
                  <FileSpreadsheet className="w-8 h-8" />
                </div>
                <div>
                  <h3 className="text-base font-bold text-slate-900">Comparativo entre Documentos</h3>
                  <p className="text-xs text-slate-500 mt-1 max-w-sm">
                    Anexe dois documentos distintos para conciliação cruzada automática (ex.: Relatório de Líquidos da Folha × Razão da Conta Salários).
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setCurrentTab("compare")}
                  className="px-5 py-2.5 bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg text-xs font-semibold shadow transition cursor-pointer"
                >
                  Abrir Comparativo entre Documentos
                </button>
              </div>
            </div>
          ) : (
            /* Views by Tab */
            <>
              {currentTab === "dashboard" && (
                <Dashboard
                  summary={jobSummary?.summary}
                  job={jobSummary?.job}
                  mathAudit={jobSummary?.math_audit}
                  monthlyEvolution={jobSummary?.monthly_evolution || []}
                  onOpenAudit={() => setIsAuditOpen(true)}
                  onNavigateTab={(t: NavTab) => {
                    if (t === "manual") {
                      setCentralSubTab("current");
                      setCurrentTab("composition");
                    } else {
                      setCurrentTab(t);
                    }
                  }}
                />
              )}

              {(currentTab === "composition" || currentTab === "manual") && activeJobId && (
                <SmartSuggestions
                  revision={refreshRevisionV5}
                  key={activeJobId}
                  jobId={activeJobId}
                  onRefresh={refreshActiveJob}
                  initialBalance={jobSummary?.job?.initial_balance}
                  composition={jobSummary?.summary?.composition_v3}
                  accountType={jobSummary?.job?.account_type || "PAYABLE"}
                  activeSubTab={centralSubTab}
                  onSubTabChange={setCentralSubTab}
                  compositionNode={
                    <BalanceCompositionTable
                      key={activeJobId}
                      onRefresh={refreshActiveJob}
                      revision={refreshRevisionV5}
                      job={jobSummary?.job}
                      summary={jobSummary?.summary}
                      openItems={openItems}
                      divergentItems={divergencesData?.divergent_pairs || []}
                      onOpenAudit={() => setIsAuditOpen(true)}
                    />
                  }
                  reconciliationHeaderNode={
                    <div className="space-y-4">
                      {continuationNotice && (
                        <p role="status" className="rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800">
                          {continuationNotice}
                        </p>
                      )}
                      {jobSummary?.job?.id === activeJobId && (
                        <div className="flex justify-end">
                          <button
                            type="button"
                            className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-blue-700"
                            onClick={() => {
                              setContinuationNotice(null);
                              setUploadContinuation({ jobId: activeJobId, label: jobSummary.job.filename });
                              setIsUploadOpen(true);
                            }}
                          >
                            <CalendarPlus className="h-4 w-4" />
                            Anexar Razão do próximo mês
                          </button>
                        </div>
                      )}
                      {(divergencesData?.divergent_pairs?.length || 0) > 0 && (
                        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200 bg-amber-50/80 px-4 py-3 text-xs text-amber-950">
                          <span>
                            Existem <strong>{divergencesData.divergent_pairs.length}</strong> nota(s) vinculada(s) em{" "}
                            <strong>Divergências &amp; Centavos</strong>. Libere-as para aparecerem na Conciliação Manual.
                          </span>
                          <button
                            type="button"
                            onClick={() => setCurrentTab("divergences")}
                            className="rounded-lg bg-amber-600 hover:bg-amber-700 text-white px-3 py-1.5 text-xs font-bold transition"
                          >
                            Ver e liberar em Divergências &amp; Centavos
                          </button>
                        </div>
                      )}
                    </div>
                  }
                  manualMatchNode={
                    <details className="rounded-2xl border border-slate-200 bg-white p-5">
                      <summary className="cursor-pointer font-bold text-slate-700">
                        Abrir conciliação manual (seleção livre sem sugestões)
                      </summary>
                      <div className="mt-5">
                        <ManualMatchModal
                          key={activeJobId || "manual"}
                          openInvoices={[...(divergencesData.opening_pending || []).filter((item) => item.opening?.can_match), ...openItems]}
                          openingToReview={(divergencesData.opening_pending || []).filter((item) => !item.opening?.can_match)}
                          unmappedPayments={divergencesData?.unmapped_debits || []}
                          accountType={jobSummary?.job?.account_type || "PAYABLE"}
                          onConfirmMatch={handleManualMatchConfirm}
                          onRefresh={refreshActiveJob}
                        />
                      </div>
                    </details>
                  }
                />
              )}

              {currentTab === "reconciled" && (
                <ReconciledTable items={reconciledItems} />
              )}

              {currentTab === "open" && (
                <OpenInvoicesTable items={openItems} />
              )}

              {currentTab === "divergences" && (
                <DivergencesTable
                  jobId={activeJobId}
                  divergentPairs={divergencesData?.divergent_pairs || []}
                  unmappedDebits={divergencesData?.unmapped_debits || []}
                  onRefresh={refreshActiveJob}
                  onNavigateManual={() => {
                    setCentralSubTab("current");
                    setCurrentTab("composition");
                  }}
                />
              )}

              {currentTab === "suppliers" && (
                <SupplierSummaryTable items={supplierSummary} />
              )}

              {currentTab === "history" && (
                <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm space-y-4">
                  <div className="flex items-center space-x-2 border-b border-slate-200 pb-3">
                    <HistoryIcon className="w-5 h-5 text-blue-600" />
                    <h3 className="text-base font-bold text-slate-900">Histórico de Arquivos Processados</h3>
                  </div>
                  <div className="divide-y divide-slate-100">
                    {jobs.map((j) => (
                      <div
                        key={j.id}
                        onClick={() => setActiveJobId(j.id)}
                        className={`p-4 rounded-lg flex items-center justify-between cursor-pointer transition ${
                          activeJobId === j.id
                            ? "bg-blue-50/70 border border-blue-200"
                            : "hover:bg-slate-50"
                        }`}
                      >
                        <div>
                          <p className="font-bold text-sm text-slate-900">{j.filename}</p>
                          <p className="text-xs text-slate-500 mt-0.5">
                            {j.company_name} • {j.period} • CNPJ: {j.cnpj}
                          </p>
                          <p className="text-[11px] text-slate-400 mt-1">
                            Processado em: {new Date(j.created_at).toLocaleString("pt-BR")}
                          </p>
                        </div>
                        <div className="text-right">
                          <span className="text-xs font-mono font-bold text-slate-900 block">
                            Saldo: R$ {parseFloat(j.final_reported_balance || 0).toLocaleString("pt-BR", { minimumFractionDigits: 2 })}
                          </span>
                          <span className="inline-block mt-1 px-2.5 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-100 text-emerald-800">
                            {activeJobId === j.id ? "Selecionado" : j.status}
                          </span>
                          <button
                            disabled={loading || deleting}
                            onClick={(e) => {
                              e.stopPropagation();
                              removeHistory(j.id);
                            }}
                            className="block ml-auto mt-2 text-xs font-semibold text-red-600 hover:underline"
                          >
                            Excluir documento
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
        </main>
      </div>

      {/* Upload Modal */}
      <UploadModal
        isOpen={isUploadOpen}
        continuation={uploadContinuation}
        onClose={() => {
          setIsUploadOpen(false);
          setUploadContinuation(null);
        }}
        onUploadSuccess={(id) => void handleUploadSuccess(id, Boolean(uploadContinuation))}
      />

      {/* Math Audit Modal */}
      <MathAuditModal
        isOpen={isAuditOpen}
        onClose={() => setIsAuditOpen(false)}
        mathAudit={jobSummary?.math_audit}
        job={jobSummary?.job}
      />

      {/* Settings Modal */}
      <SettingsModal
        isOpen={isSettingsOpen}
        onClose={() => setIsSettingsOpen(false)}
        activeJobId={activeJobId}
        onSettingsSaved={async () => {
          // CONCILIA_V5_SETTINGS_REFRESH_29C
          if (activeJobId) {
            try {
              await refreshActiveJob();
            } catch (err: any) {
              setError(
                err?.message ||
                "Nao foi possivel atualizar o documento."
              );
              throw err;
            }
          }
        }}
      />

      {/* User Management Modal (ADMIN only) */}
      <UserManagementModal
        isOpen={isUsersOpen}
        onClose={() => setIsUsersOpen(false)}
        currentUser={currentUser}
      />

      <ActivityMonitorModal
        isOpen={isActivityOpen}
        onClose={() => setIsActivityOpen(false)}
        currentUser={currentUser}
        onlineUsers={onlineUsers}
      />
    </div>
  );
}
