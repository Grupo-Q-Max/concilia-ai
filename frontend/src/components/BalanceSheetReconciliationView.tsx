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
  RotateCcw,
  Paperclip,
  Eye,
  FolderArchive,
  X,
  Clock,
  CalendarPlus,
  RefreshCw
} from "lucide-react";
import {
  uploadBalanceSheet,
  uploadDywidagBalanceSheets,
  exportBalanceSheetExcel,
  exportBalanceSheetViaSession,
  StagedExportDocument,
  listSavedBalanceSheetMaps,
  getSavedBalanceSheetMap,
  saveBalanceSheetMap,
  extendBalanceSheetMap,
  deleteBalanceSheetMap,
  getStoredAuthUser,
  BalanceSheetAccount,
  BalanceSheetMetadata,
  BalanceSheetFicha,
  FichaDocument,
  FichaItem,
  SavedBalanceSheetMapSummary
} from "@/lib/api";
import {
  saveFichaDocData,
  getFichaDocData,
  deleteFichaDocData,
  readFileAsBase64DataUrl,
  formatFileSize,
} from "@/lib/fichaDocStore";

const MAX_DOC_FILE_BYTES = 25 * 1024 * 1024; // 25 MB per supporting document

function getDocVisualStyle(filename: string): {
  badge: string;
  badgeClass: string;
  borderClass: string;
  softBgClass: string;
} {
  const ext = (filename.split(".").pop() || "").toLowerCase();
  if (ext === "pdf") {
    return {
      badge: "PDF",
      badgeClass: "bg-red-600 text-white",
      borderClass: "border-red-300",
      softBgClass: "bg-red-50",
    };
  }
  if (["xlsx", "xls", "xlsm", "csv"].includes(ext)) {
    return {
      badge: "XLS",
      badgeClass: "bg-emerald-600 text-white",
      borderClass: "border-emerald-300",
      softBgClass: "bg-emerald-50",
    };
  }
  if (["docx", "doc", "rtf"].includes(ext)) {
    return {
      badge: "DOC",
      badgeClass: "bg-blue-600 text-white",
      borderClass: "border-blue-300",
      softBgClass: "bg-blue-50",
    };
  }
  if (["png", "jpg", "jpeg", "gif", "webp", "bmp"].includes(ext)) {
    return {
      badge: "IMG",
      badgeClass: "bg-violet-600 text-white",
      borderClass: "border-violet-300",
      softBgClass: "bg-violet-50",
    };
  }
  if (["xml", "ofx", "json"].includes(ext)) {
    return {
      badge: ext.toUpperCase().slice(0, 4),
      badgeClass: "bg-amber-600 text-white",
      borderClass: "border-amber-300",
      softBgClass: "bg-amber-50",
    };
  }
  return {
    badge: (ext.toUpperCase().slice(0, 4) || "ARQ"),
    badgeClass: "bg-slate-700 text-white",
    borderClass: "border-slate-300",
    softBgClass: "bg-slate-50",
  };
}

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

function formatExpiryFull(isoStr: string | undefined): string {
  if (!isoStr) return "";
  try {
    return new Date(isoStr).toLocaleString("pt-BR", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return isoStr;
  }
}

function formatRemainingShort(m: SavedBalanceSheetMapSummary): string {
  const days = Math.max(0, Number(m.days_remaining) || 0);
  const hours = Math.max(0, Number(m.hours_remaining) || 0);
  if (days >= 1) {
    const extraH = Math.max(0, Math.floor(hours - days * 24));
    return extraH > 0 ? `Restam ${days}d ${extraH}h` : `Restam ${days}d`;
  }
  const h = Math.max(1, Math.ceil(hours));
  return `Expira em ${h}h`;
}

function formatMapOptionLabel(m: SavedBalanceSheetMapSummary): string {
  const title = m.filename || m.company_name || "Mapa";
  const compPart = m.company_name && m.company_name !== title ? ` — ${m.company_name}` : "";
  const periodPart = m.period ? ` — ${m.period}` : "";
  const modePart = m.source_mode === "DYWIDAG" ? " [DYWIDAG]" : "";
  const remPart = ` — ${formatRemainingShort(m)}`;
  return `${title}${compPart}${periodPart}${modePart}${remPart}`;
}

export default function BalanceSheetReconciliationView() {
  const [subTab, setSubTab] = useState<SubTab>("painel");
  const [loading, setLoading] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [exportingZip, setExportingZip] = useState(false);
  const [exportProgress, setExportProgress] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [uploadedFilename, setUploadedFilename] = useState<string>("");
  const [dragOverDoc, setDragOverDoc] = useState(false);
  const [quickAttachCode, setQuickAttachCode] = useState<string | null>(null);
  const [lastAddedItemId, setLastAddedItemId] = useState<string | null>(null);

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
  const [statusFilter, setStatusFilter] = useState<"ALL" | "PENDING" | "RECONCILED" | "NO_DOC" | "CHANGED" | "UNREVIEWED">("ALL");
  const [balanceteSearch, setBalanceteSearch] = useState("");
  const [balanceteTypeFilter, setBalanceteTypeFilter] = useState<"ALL" | "ANALYTICAL" | "SYNTHETIC">("ALL");
  const [fichaSidebarSearch, setFichaSidebarSearch] = useState("");
  const [dragOverBalancete, setDragOverBalancete] = useState(false);
  const [lastRemovedAccount, setLastRemovedAccount] = useState<{
    code: string;
    classification: string;
    description: string;
  } | null>(null);

  // DYWIDAG dual-file upload mode state
  const [uploadMode, setUploadMode] = useState<"standard" | "dywidag">("standard");
  const [showDywidagPanel, setShowDywidagPanel] = useState(false);
  const [dywidagCompletoFile, setDywidagCompletoFile] = useState<File | null>(null);
  const [dywidagAnaliticoFile, setDywidagAnaliticoFile] = useState<File | null>(null);
  const [dragOverCompleto, setDragOverCompleto] = useState(false);
  const [dragOverAnalitico, setDragOverAnalitico] = useState(false);

  // Saved maps list (3-day retention + extendable deadline)
  const [savedMaps, setSavedMaps] = useState<SavedBalanceSheetMapSummary[]>([]);
  const [activeMapId, setActiveMapId] = useState<string>("");
  const [loadingMapList, setLoadingMapList] = useState(false);
  const [savingMap, setSavingMap] = useState(false);
  const [extendingMap, setExtendingMap] = useState(false);
  const [deletingMap, setDeletingMap] = useState(false);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const updateBalancesInputRef = useRef<HTMLInputElement>(null);
  const rolloverInputRef = useRef<HTMLInputElement>(null);
  const updateBalancesRef = useRef<boolean>(false);
  const rolloverModeRef = useRef<boolean>(false);
  const [updatingBalances, setUpdatingBalances] = useState(false);
  const quickAttachInputRef = useRef<HTMLInputElement>(null);
  const dywidagCompletoInputRef = useRef<HTMLInputElement>(null);
  const dywidagAnaliticoInputRef = useRef<HTMLInputElement>(null);
  const skipAutoSaveRef = useRef<boolean>(true);
  const hydratedRef = useRef<boolean>(false);

  const activeSavedMap = useMemo(
    () => savedMaps.find((m) => m.id === activeMapId) || null,
    [savedMaps, activeMapId]
  );

  // Auto-clear success messages
  useEffect(() => {
    if (!successMsg) return;
    const t = setTimeout(() => {
      setSuccessMsg(null);
      setLastRemovedAccount(null);
    }, 8000);
    return () => clearTimeout(t);
  }, [successMsg]);

  // Helper to hydrate editor state from a loaded saved map detail
  const hydrateFromSavedDetail = (detail: {
    id: string;
    filename?: string;
    payload?: {
      metadata?: BalanceSheetMetadata;
      accounts?: BalanceSheetAccount[];
      fichas?: Record<string, BalanceSheetFicha>;
      selectedAccountCode?: string;
      uploadedFilename?: string;
    };
  }) => {
    skipAutoSaveRef.current = true;
    const p = detail.payload || {};
    setActiveMapId(detail.id);
    setMetadata(
      p.metadata || {
        company_name: "",
        cnpj: "",
        period: "",
        reconciliation_date: getTodayIso(),
        preparer: getStoredAuthUser()?.name || "",
        reviewer: "",
        review_date: "",
      }
    );
    setAccounts(Array.isArray(p.accounts) ? p.accounts : []);
    setFichas(p.fichas || {});
    setSelectedAccountCode(p.selectedAccountCode || "");
    setUploadedFilename(p.uploadedFilename || detail.filename || "");
    setLastRemovedAccount(null);
  };

  // Load saved maps from backend on mount (purging expired > 3 days automatically); migrate legacy local draft if none exist
  useEffect(() => {
    let cancelled = false;
    const initSavedMaps = async () => {
      setLoadingMapList(true);
      try {
        const list = await listSavedBalanceSheetMaps();
        if (cancelled) return;
        setSavedMaps(list);
        if (list.length > 0) {
          const latest = await getSavedBalanceSheetMap(list[0].id);
          if (cancelled) return;
          hydrateFromSavedDetail(latest);
        } else {
          // Fallback: restore legacy localStorage draft and migrate it to backend (3-day retention)
          try {
            const saved = localStorage.getItem(storageKey);
            if (saved) {
              const parsed = JSON.parse(saved);
              if (Array.isArray(parsed.accounts) && parsed.accounts.length > 0) {
                skipAutoSaveRef.current = true;
                if (parsed.metadata) setMetadata(parsed.metadata);
                setAccounts(parsed.accounts);
                if (parsed.fichas) setFichas(parsed.fichas);
                if (parsed.selectedAccountCode) setSelectedAccountCode(parsed.selectedAccountCode);
                if (parsed.uploadedFilename) setUploadedFilename(parsed.uploadedFilename);
                try {
                  const created = await saveBalanceSheetMap({
                    metadata: parsed.metadata || {},
                    accounts: parsed.accounts,
                    fichas: parsed.fichas || {},
                    selectedAccountCode: parsed.selectedAccountCode || "",
                    filename: parsed.uploadedFilename || "",
                  });
                  if (!cancelled) {
                    setActiveMapId(created.id);
                    setSavedMaps([created]);
                  }
                } catch {
                  // keep local draft even if offline
                }
              }
            }
          } catch {
            // ignore corrupted storage
          }
        }
      } catch {
        // Fallback offline: restore localStorage draft
        try {
          const saved = localStorage.getItem(storageKey);
          if (saved && !cancelled) {
            const parsed = JSON.parse(saved);
            skipAutoSaveRef.current = true;
            if (parsed.metadata) setMetadata(parsed.metadata);
            if (Array.isArray(parsed.accounts)) setAccounts(parsed.accounts);
            if (parsed.fichas) setFichas(parsed.fichas);
            if (parsed.selectedAccountCode) setSelectedAccountCode(parsed.selectedAccountCode);
            if (parsed.uploadedFilename) setUploadedFilename(parsed.uploadedFilename);
          }
        } catch {}
      } finally {
        if (!cancelled) {
          hydratedRef.current = true;
          setLoadingMapList(false);
        }
      }
    };
    void initSavedMaps();
    return () => {
      cancelled = true;
    };
  }, [storageKey]);

  // Persist active map to localStorage cache + debounced auto-save to backend DB
  useEffect(() => {
    if (!hydratedRef.current || accounts.length === 0) return;

    try {
      localStorage.setItem(
        storageKey,
        JSON.stringify({
          id: activeMapId,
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

    if (skipAutoSaveRef.current) {
      skipAutoSaveRef.current = false;
      return;
    }

    if (!activeMapId) return;

    const timer = setTimeout(async () => {
      setSavingMap(true);
      try {
        const updated = await saveBalanceSheetMap({
          id: activeMapId,
          metadata,
          accounts,
          fichas,
          selectedAccountCode,
          filename: uploadedFilename,
        });
        setSavedMaps((prev) => {
          const others = prev.filter((m) => m.id !== updated.id);
          return [updated, ...others];
        });
      } catch {
        // silent fallback (localStorage already preserved draft)
      } finally {
        setSavingMap(false);
      }
    }, 800);

    return () => clearTimeout(timer);
  }, [storageKey, activeMapId, metadata, accounts, fichas, selectedAccountCode, uploadedFilename]);

  // Select a saved map from the dropdown
  const handleSelectSavedMap = async (mapId: string) => {
    if (!mapId || mapId === activeMapId) return;
    setLoading(true);
    setError(null);
    try {
      const detail = await getSavedBalanceSheetMap(mapId);
      hydrateFromSavedDetail(detail);
      setSubTab("painel");
    } catch (err: any) {
      setError(err.message || "Erro ao carregar o mapa selecionado.");
      // Refresh list in case it expired
      listSavedBalanceSheetMaps().then(setSavedMaps).catch(() => {});
    } finally {
      setLoading(false);
    }
  };

  // Extend the active saved map's deadline by +3 days
  const handleExtendSelectedMap = async (days: number = 3) => {
    if (!activeMapId) return;
    setExtendingMap(true);
    setError(null);
    setLastRemovedAccount(null);
    try {
      const updated = await extendBalanceSheetMap(activeMapId, days);
      setSavedMaps((prev) => prev.map((m) => (m.id === updated.id ? updated : m)));
      setSuccessMsg(
        `Prazo prorrogado em +${updated.extended_days || days} dias! Este mapa ficará salvo até ${formatExpiryFull(updated.expires_at)}.`
      );
    } catch (err: any) {
      setError(err.message || "Erro ao prorrogar o prazo do mapa.");
    } finally {
      setExtendingMap(false);
    }
  };

  // Delete the currently selected saved map
  const handleDeleteSelectedMap = async () => {
    if (!activeMapId) return;
    setDeletingMap(true);
    setError(null);
    setLastRemovedAccount(null);
    const deletingId = activeMapId;
    const docsToDelete: string[] = [];
    Object.values(fichas).forEach((f) => {
      (f.documents || []).forEach((d) => docsToDelete.push(d.id));
    });

    try {
      await deleteBalanceSheetMap(deletingId);
      // Clean up binary docs from IndexedDB for the deleted map only
      await Promise.all(
        docsToDelete.map((docId) => deleteFichaDocData(`${storageKey}::${docId}`).catch(() => {}))
      );

      const remaining = savedMaps.filter((m) => m.id !== deletingId);
      setSavedMaps(remaining);
      if (remaining.length > 0) {
        const nextDetail = await getSavedBalanceSheetMap(remaining[0].id);
        hydrateFromSavedDetail(nextDetail);
        setSubTab("painel");
      } else {
        handleStartNewMap();
      }
      setSuccessMsg("Mapa excluído com sucesso.");
    } catch (err: any) {
      setError(err.message || "Erro ao excluir o mapa selecionado.");
    } finally {
      setDeletingMap(false);
    }
  };

  // Reset editor workspace to upload a brand-new map (without deleting existing saved maps)
  const handleStartNewMap = () => {
    skipAutoSaveRef.current = true;
    setActiveMapId("");
    setAccounts([]);
    setFichas({});
    setSelectedAccountCode("");
    setUploadedFilename("");
    setDywidagCompletoFile(null);
    setDywidagAnaliticoFile(null);
    setShowDywidagPanel(false);
    setLastRemovedAccount(null);
    setMetadata({
      company_name: "",
      cnpj: "",
      period: "",
      reconciliation_date: getTodayIso(),
      preparer: getStoredAuthUser()?.name || "",
      reviewer: "",
      review_date: "",
      source_mode: undefined,
    });
    try {
      localStorage.removeItem(storageKey);
    } catch {}
    setSubTab("painel");
  };

  // Analytical accounts from Groups 1 (Ativo) and 2 (Passivo / PL)
  const analyticalAccounts = useMemo(() => {
    return accounts.filter((a) => {
      const grp = Number(a.group) || Number(String(a.classification || "").split(".")[0]) || 0;
      return (
        a.is_analytical &&
        (grp === 1 || grp === 2) &&
        // Saldo Atual zerado: não cria aba/ficha de conciliação
        Math.round((Number(a.final_balance) || 0) * 100) !== 0
      );
    });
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
    // Regra: sem documento suporte anexado/informado, a observação é obrigatória
    const hasSupport =
      (ficha?.documents?.length || 0) > 0 ||
      (ficha?.support_doc_note || "").trim().length > 0 ||
      (ficha?.observations || "").trim().length > 0;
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
    let totalAttachedDocs = 0;

    analyticalAccounts.forEach((acc) => {
      const m = getFichaMetrics(acc.code);
      if (m?.isReconciled) reconciled += 1;
      totalAttachedDocs += fichas[acc.code]?.documents?.length || 0;
      const grp = Number(acc.group) || Number(String(acc.classification || "").split(".")[0]) || 0;
      if (grp === 1) {
        ativoCount += 1;
        totalAtivo += Number(acc.final_balance) || 0;
      } else if (grp === 2) {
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
      totalAttachedDocs,
      percent,
    };
  }, [analyticalAccounts, fichas]);

  // Open a specific account's Ficha tab directly
  const openAccountFicha = (code: string) => {
    setSelectedAccountCode(code);
    setSubTab("fichas");
  };

  // Apply parsed balance sheet response (shared by Standard 1-file & DYWIDAG 2-file flows)
  const applyParsedBalanceSheetData = async (
    data: any,
    displayFilename: string,
    mode: "STANDARD" | "DYWIDAG"
  ) => {
    const parsedMeta = data.metadata || {
      company_name: (data as any).company_name || "",
      cnpj: (data as any).cnpj || "",
      period: (data as any).period || "",
      source_mode: mode,
    };

    const rawAccounts: BalanceSheetAccount[] = (data.accounts || (data as any).all_rows || []).map((a: any) => {
      const clsStr = String(a.classification || "").trim();
      const firstSeg = Number(clsStr.split(".")[0]) || 0;
      return {
        code: String(a.code || "").trim(),
        classification: clsStr,
        description: String(a.description || "").trim(),
        initial_balance: Number(a.initial_balance) || 0,
        debit: Number(a.debit) || 0,
        credit: Number(a.credit) || 0,
        final_balance: Number(a.final_balance ?? a.current_balance) || 0,
        indicator: (a.indicator || a.nature || (Number(a.final_balance ?? a.current_balance) >= 0 ? "D" : "C")) as "D" | "C",
        is_analytical: Boolean(a.is_analytical),
        group: Number(a.group) || firstSeg,
      };
    });

    const anaList = rawAccounts.filter(
      (a) =>
        a.is_analytical &&
        (a.group === 1 || a.group === 2) &&
        Math.round((Number(a.final_balance) || 0) * 100) !== 0
    );

    // Modo "Virar Mês": cria um NOVO mapa aproveitando Analíticas/Sintéticas, capa e observações recorrentes
    if (rolloverModeRef.current && accounts.length > 0) {
      if (rawAccounts.length === 0) {
        throw new Error("Nenhuma conta foi encontrada no balancete do novo mês.");
      }
      await applyRolloverMonth(rawAccounts, parsedMeta, displayFilename, mode);
      return;
    }

    // Modo "Atualizar Saldos do Balancete": mantém fichas, itens, documentos e observações já preenchidos
    if (updateBalancesRef.current && accounts.length > 0) {
      if (rawAccounts.length === 0) {
        throw new Error("Nenhuma conta foi encontrada no balancete enviado para atualizar os saldos.");
      }
      applyBalanceUpdate(rawAccounts, parsedMeta, displayFilename, mode);
      return;
    }

    if (rawAccounts.length === 0 || anaList.length === 0) {
      const totalG12 = rawAccounts.filter((a) => a.group === 1 || a.group === 2).length;
      const detail =
        rawAccounts.length > 0
          ? ` (${rawAccounts.length} contas lidas, ${totalG12} nos grupos 1/2, mas nenhuma analítica com saldo atual diferente de zero).`
          : ".";
      throw new Error(
        mode === "DYWIDAG"
          ? `Nenhuma conta analítica de Ativo (grupo 1) ou Passivo (grupo 2) com saldo atual/base diferente de zero foi encontrada nos arquivos DYWIDAG${detail} Verifique se os arquivos COMPLETO e ANALÍTICO foram anexados nos campos corretos.`
          : `Nenhuma conta analítica de Ativo (grupo 1) ou Passivo (grupo 2) com saldo atual diferente de zero foi encontrada neste arquivo${detail} Verifique se o arquivo é um Balancete (.xls, .xlsx, .xml ou .csv).`
      );
    }

    const todayIso = getTodayIso();
    const refDate = parsedMeta.period && parsedMeta.period.includes("-")
      ? parsedMeta.period.split("-").pop()?.trim() || formatBrDate(todayIso)
      : formatBrDate(todayIso);

    const nextMeta: BalanceSheetMetadata = {
      company_name: parsedMeta.company_name || (mode === "DYWIDAG" ? "DYWIDAG" : metadata.company_name),
      cnpj: parsedMeta.cnpj || (mode === "DYWIDAG" ? "" : metadata.cnpj),
      period: parsedMeta.period || "",
      reconciliation_date: todayIso,
      preparer: metadata.preparer || getStoredAuthUser()?.name || "",
      reviewer: metadata.reviewer || "",
      review_date: metadata.review_date || "",
      source_mode: mode,
    };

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
        support_doc_note: "",
      };
    });

    skipAutoSaveRef.current = true;
    setMetadata(nextMeta);
    setAccounts(rawAccounts);
    setUploadedFilename(displayFilename);
    setFichas(newFichas);
    setSelectedAccountCode(anaList[0].code);
    setSubTab("painel");
    setShowDywidagPanel(false);
    setLastRemovedAccount(null);

    // Save brand-new map to backend with 3-day retention (keeps other saved maps intact!)
    let savedMsgSuffix = "";
    try {
      const created = await saveBalanceSheetMap({
        metadata: nextMeta,
        accounts: rawAccounts,
        fichas: newFichas,
        selectedAccountCode: anaList[0].code,
        filename: displayFilename,
      });
      setActiveMapId(created.id);
      setSavedMaps((prev) => [created, ...prev.filter((m) => m.id !== created.id)]);
      savedMsgSuffix = ` Salvo automaticamente por 3 dias (até ${formatExpiryFull(created.expires_at)}).`;
    } catch {
      setActiveMapId("");
    }

    setSuccessMsg(
      mode === "DYWIDAG"
        ? `Mapa DYWIDAG carregado! ${rawAccounts.length} contas no Balancete Completo e ${anaList.length} fichas de conciliação criadas a partir do Analítico.${savedMsgSuffix}`
        : `Balancete carregado! ${anaList.length} fichas de conciliação criadas (Ativo e Passivo).${savedMsgSuffix}`
    );
  };

  // Atualiza somente os saldos do balancete, preservando tudo o que já foi preenchido no mapa
  const applyBalanceUpdate = (
    rawAccounts: BalanceSheetAccount[],
    parsedMeta: any,
    displayFilename: string,
    mode: "STANDARD" | "DYWIDAG"
  ) => {
    const keyOf = (a: { code: string; classification: string }) => `${a.code}::${a.classification}`;
    const oldByKey = new Map(accounts.map((a) => [keyOf(a), a]));
    const oldByCode = new Map(accounts.map((a) => [a.code, a]));

    let updatedCount = 0;
    let newCount = 0;
    const mergedAccounts: BalanceSheetAccount[] = rawAccounts.map((nAcc) => {
      const old = oldByKey.get(keyOf(nAcc)) || oldByCode.get(nAcc.code);
      if (old) {
        updatedCount += 1;
        // Mantém a escolha Analítica/Sintética feita pelo usuário
        return { ...nAcc, is_analytical: old.is_analytical };
      }
      newCount += 1;
      return nAcc;
    });

    const nextAna = mergedAccounts.filter(
      (a) =>
        a.is_analytical &&
        (a.group === 1 || a.group === 2) &&
        Math.round((Number(a.final_balance) || 0) * 100) !== 0
    );

    const nextPeriod = parsedMeta?.period || metadata.period || "";
    const todayIso = getTodayIso();
    const refDate =
      nextPeriod && nextPeriod.includes("-")
        ? nextPeriod.split("-").pop()?.trim() || formatBrDate(todayIso)
        : formatBrDate(todayIso);

    let preservedFichas = 0;
    let createdFichas = 0;
    let changedBalancesCount = 0;
    const nextFichas: Record<string, BalanceSheetFicha> = { ...fichas };
    nextAna.forEach((acc) => {
      const existing = fichas[acc.code];
      if (existing) {
        preservedFichas += 1;
        const oldCents = Math.round((Number(existing.balance_sheet_balance) || 0) * 100);
        const newCents = Math.round((Number(acc.final_balance) || 0) * 100);
        const didChange = oldCents !== newCents;
        if (didChange) changedBalancesCount += 1;
        nextFichas[acc.code] = {
          ...existing,
          classification: acc.classification,
          description: acc.description,
          balance_sheet_balance: acc.final_balance,
          indicator: acc.indicator,
          balance_changed: didChange ? true : existing.balance_changed,
          previous_balance: didChange ? existing.balance_sheet_balance : existing.previous_balance,
          reviewed: didChange ? false : existing.reviewed,
        };
      } else {
        createdFichas += 1;
        nextFichas[acc.code] = {
          code: acc.code,
          classification: acc.classification,
          description: acc.description,
          balance_sheet_balance: acc.final_balance,
          indicator: acc.indicator,
          balance_changed: true,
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
          support_doc_note: "",
        };
      }
    });

    const removedFichas = analyticalAccounts.filter((a) => !nextAna.some((n) => n.code === a.code)).length;

    setMetadata((prev) => ({
      ...prev,
      company_name: prev.company_name || parsedMeta?.company_name || "",
      cnpj: prev.cnpj || parsedMeta?.cnpj || "",
      period: nextPeriod,
      source_mode: prev.source_mode || mode,
    }));
    setAccounts(mergedAccounts);
    setFichas(nextFichas);
    setUploadedFilename(displayFilename);
    if (!nextAna.some((a) => a.code === selectedAccountCode) && nextAna.length > 0) {
      setSelectedAccountCode(nextAna[0].code);
    }
    setShowDywidagPanel(false);
    setLastRemovedAccount(null);
    updateBalancesRef.current = false;
    setUpdatingBalances(false);

    setSuccessMsg(
      `Saldos do balancete atualizados! ${updatedCount} conta(s) atualizada(s)` +
        (changedBalancesCount ? `, ${changedBalancesCount} com saldo alterado (destacadas em laranja)` : " (nenhum saldo mudou)") +
        (newCount ? `, ${newCount} nova(s)` : "") +
        `. ${preservedFichas} ficha(s) mantiveram o que já estava preenchido` +
        (createdFichas ? `, ${createdFichas} ficha(s) nova(s) criada(s)` : "") +
        (removedFichas ? ` e ${removedFichas} conta(s) saíram das fichas por saldo zerado` : "") +
        "."
    );
  };

  // "Virar Mês": cria um NOVO mapa salvo aproveitando Analíticas/Sintéticas, capa e observações recorrentes
  const applyRolloverMonth = async (
    rawAccounts: BalanceSheetAccount[],
    parsedMeta: any,
    displayFilename: string,
    mode: "STANDARD" | "DYWIDAG"
  ) => {
    const keyOf = (a: { code: string; classification: string }) => `${a.code}::${a.classification}`;
    const oldByKey = new Map(accounts.map((a) => [keyOf(a), a]));
    const oldByCode = new Map(accounts.map((a) => [a.code, a]));

    const mergedAccounts: BalanceSheetAccount[] = rawAccounts.map((nAcc) => {
      const old = oldByKey.get(keyOf(nAcc)) || oldByCode.get(nAcc.code);
      return old ? { ...nAcc, is_analytical: old.is_analytical } : nAcc;
    });

    const nextAna = mergedAccounts.filter(
      (a) =>
        a.is_analytical &&
        (a.group === 1 || a.group === 2) &&
        Math.round((Number(a.final_balance) || 0) * 100) !== 0
    );

    const todayIso = getTodayIso();
    const nextPeriod = parsedMeta?.period || "";
    const refDate =
      nextPeriod && nextPeriod.includes("-")
        ? nextPeriod.split("-").pop()?.trim() || formatBrDate(todayIso)
        : formatBrDate(todayIso);

    const nextMeta: BalanceSheetMetadata = {
      company_name: parsedMeta?.company_name || metadata.company_name || "",
      cnpj: parsedMeta?.cnpj || metadata.cnpj || "",
      period: nextPeriod,
      reconciliation_date: todayIso,
      preparer: metadata.preparer || getStoredAuthUser()?.name || "",
      reviewer: metadata.reviewer || "",
      review_date: "",
      source_mode: metadata.source_mode || mode,
    };

    const nextFichas: Record<string, BalanceSheetFicha> = {};
    let carriedObs = 0;
    nextAna.forEach((acc) => {
      const prevF = fichas[acc.code];
      if (prevF?.observations?.trim()) carriedObs += 1;
      nextFichas[acc.code] = {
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
        observations: prevF?.observations || "",
        support_doc_note: "",
        reviewed: false,
        balance_changed: false,
      };
    });

    skipAutoSaveRef.current = true;
    setMetadata(nextMeta);
    setAccounts(mergedAccounts);
    setFichas(nextFichas);
    setUploadedFilename(displayFilename);
    setSelectedAccountCode(nextAna[0]?.code || "");
    setSubTab("painel");
    setShowDywidagPanel(false);
    setLastRemovedAccount(null);
    rolloverModeRef.current = false;

    let savedSuffix = "";
    try {
      const created = await saveBalanceSheetMap({
        metadata: nextMeta,
        accounts: mergedAccounts,
        fichas: nextFichas,
        selectedAccountCode: nextAna[0]?.code || "",
        filename: displayFilename,
      });
      setActiveMapId(created.id);
      setSavedMaps((prev) => [created, ...prev.filter((m) => m.id !== created.id)]);
      savedSuffix = ` Novo mapa salvo por 3 dias (até ${formatExpiryFull(created.expires_at)}), preservando o mês anterior intacto.`;
    } catch {
      setActiveMapId("");
    }

    setSuccessMsg(
      `Mês virado com sucesso! ${nextAna.length} ficha(s) criada(s) herdando suas escolhas Analítica/Sintética` +
        (carriedObs ? ` e ${carriedObs} observação(ões) recorrente(s)` : "") +
        `.${savedSuffix}`
    );
  };

  const handleToggleReviewed = (code: string) => {
    setFichas((prev) => {
      const cur = prev[code];
      if (!cur) return prev;
      const nextRev = !cur.reviewed;
      return {
        ...prev,
        [code]: {
          ...cur,
          reviewed: nextRev,
          reviewed_at: nextRev ? new Date().toISOString() : undefined,
          balance_changed: nextRev ? false : cur.balance_changed,
        },
      };
    });
  };

  const handleRolloverFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) {
      rolloverModeRef.current = false;
      return;
    }
    rolloverModeRef.current = true;
    try {
      await processBalanceteFile(file, false);
    } finally {
      rolloverModeRef.current = false;
    }
  };

  // Handle Standard Single-File Balancete Upload (shared by file input & drag-and-drop)
  const processBalanceteFile = async (file: File, asBalanceUpdate: boolean = false) => {
    updateBalancesRef.current = asBalanceUpdate;
    setLoading(true);
    setError(null);
    setSuccessMsg(null);

    try {
      const data = await uploadBalanceSheet(file);
      await applyParsedBalanceSheetData(data, file.name, "STANDARD");
    } catch (err: any) {
      setError(err.message || "Erro ao ler o balancete.");
    } finally {
      updateBalancesRef.current = false;
      setUpdatingBalances(false);
      setLoading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
      if (updateBalancesInputRef.current) updateBalancesInputRef.current.value = "";
    }
  };

  // "Atualizar Saldos do Balancete": envia outro balancete e troca só os saldos
  const handleStartBalanceUpdate = () => {
    if (accounts.length === 0) return;
    setError(null);
    if (metadata.source_mode === "DYWIDAG") {
      updateBalancesRef.current = true;
      setUpdatingBalances(true);
      setDywidagCompletoFile(null);
      setDywidagAnaliticoFile(null);
      setShowDywidagPanel(true);
      return;
    }
    updateBalancesRef.current = true;
    setUpdatingBalances(true);
    updateBalancesInputRef.current?.click();
  };

  const handleUpdateBalancesFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) {
      updateBalancesRef.current = false;
      setUpdatingBalances(false);
      return;
    }
    updateBalancesRef.current = true;
    await processBalanceteFile(file, true);
  };

  // Handle DYWIDAG Dual-File Upload (Completo + Analítico)
  const processDywidagFiles = async () => {
    if (!dywidagCompletoFile || !dywidagAnaliticoFile) {
      setError("Anexe os dois arquivos (COMPLETO e ANALÍTICO) para gerar o Mapa DYWIDAG.");
      return;
    }

    updateBalancesRef.current = updatingBalances && accounts.length > 0;
    setLoading(true);
    setError(null);
    setSuccessMsg(null);

    try {
      const data = await uploadDywidagBalanceSheets(dywidagCompletoFile, dywidagAnaliticoFile);
      await applyParsedBalanceSheetData(
        data,
        `${dywidagCompletoFile.name} + ${dywidagAnaliticoFile.name}`,
        "DYWIDAG"
      );
      setDywidagCompletoFile(null);
      setDywidagAnaliticoFile(null);
    } catch (err: any) {
      setError(err.message || "Erro ao processar os arquivos DYWIDAG.");
    } finally {
      updateBalancesRef.current = false;
      setUpdatingBalances(false);
      setLoading(false);
      if (dywidagCompletoInputRef.current) dywidagCompletoInputRef.current.value = "";
      if (dywidagAnaliticoInputRef.current) dywidagAnaliticoInputRef.current.value = "";
    }
  };

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    await processBalanceteFile(file);
  };

  // Start a new blank map workspace without deleting saved maps from the list
  const handleClearMap = () => {
    handleStartNewMap();
  };

  // Build lightweight JSON payload + lazy binary upload queue (avoids HTTP 413 Content Too Large on maps with many attachments)
  const buildStagedExportPayload = () => {
    const documentsToUpload: StagedExportDocument[] = [];
    const orderedFichas = analyticalAccounts.map((acc) => {
      const existing = fichas[acc.code];
      const baseFicha: BalanceSheetFicha = existing || {
        code: acc.code,
        classification: acc.classification,
        description: acc.description,
        balance_sheet_balance: acc.final_balance,
        indicator: acc.indicator,
        items: [],
        documents: [],
        observations: "",
        support_doc_note: "",
      };

      const leanDocs = (baseFicha.documents || []).map((doc, idx) => {
        const docId = doc.id || `doc_idx_${idx}`;
        const inlineBase64 = doc.base64;
        documentsToUpload.push({
          docKey: `${baseFicha.code}::${docId}`,
          filename: doc.name || "documento",
          mimeType: doc.type,
          loadDataUrl: async () => {
            if (inlineBase64) return inlineBase64;
            return await getFichaDocData(`${storageKey}::${docId}`);
          },
        });
        // Strip inline base64 from the JSON payload; binary goes via chunked multipart upload
        const { base64: _stripped, ...restDoc } = doc;
        return { ...restDoc, id: docId };
      });

      return {
        ...baseFicha,
        documents: leanDocs,
      };
    });

    return {
      documentsToUpload,
      orderedFichas,
      projectData: {
        metadata: {
          ...metadata,
          reconciliation_date: formatBrDate(metadata.reconciliation_date),
        },
        accounts,
        fichas: orderedFichas,
      },
    };
  };

  // Export complete Excel Map (Capa + Fichas de Conciliação + Balancete + 1 aba por conta com links, fórmulas e Objetos OLE embutidos)
  const handleExportExcel = async () => {
    if (accounts.length === 0) {
      setError("Importe um balancete primeiro para gerar o Mapa em Excel.");
      return;
    }

    setExporting(true);
    setExportProgress(null);
    setError(null);
    try {
      const { projectData, orderedFichas, documentsToUpload } = buildStagedExportPayload();

      let blob: Blob;
      let embeddedDocsCount = 0;
      if (documentsToUpload.length > 0) {
        const res = await exportBalanceSheetViaSession(
          projectData,
          documentsToUpload,
          "excel",
          (status) => setExportProgress(status)
        );
        blob = res.blob;
        embeddedDocsCount = res.uploadedDocsCount;
      } else {
        blob = await exportBalanceSheetExcel(projectData);
      }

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
        embeddedDocsCount > 0
          ? `Mapa Excel gerado com sucesso! ${orderedFichas.length} abas com hiperlinks, fórmulas e ${embeddedDocsCount} documento(s) suporte embutido(s) como Objeto clicável no Excel.`
          : `Mapa Excel gerado com sucesso! Contém Capa, Fichas de Conciliação, Balancete e ${orderedFichas.length} abas individuais com hiperlinks e fórmulas.`
      );
    } catch (err: any) {
      setError(err.message || "Erro ao exportar o Mapa de Conciliação em Excel.");
    } finally {
      setExporting(false);
      setExportProgress(null);
    }
  };

  // Export ZIP package (Excel com Objetos embutidos + pasta documentos_suporte/)
  const handleExportZip = async () => {
    if (accounts.length === 0) {
      setError("Importe um balancete primeiro para gerar o pacote ZIP.");
      return;
    }

    setExportingZip(true);
    setExportProgress(null);
    setError(null);
    try {
      const { projectData, documentsToUpload } = buildStagedExportPayload();

      const { blob, uploadedDocsCount: embeddedDocsCount } = await exportBalanceSheetViaSession(
        projectData,
        documentsToUpload,
        "zip",
        (status) => setExportProgress(status)
      );
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const safeName = (metadata.company_name || "Empresa").replace(/[^a-zA-Z0-9]/g, "_").slice(0, 35);
      a.download = `Mapa_Conciliacao_${safeName}.zip`;
      document.body.appendChild(a);
      a.click();
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);

      setSuccessMsg(
        `Pacote ZIP gerado com sucesso! Inclui o Mapa Excel e ${embeddedDocsCount} arquivo(s) na pasta documentos_suporte/.`
      );
    } catch (err: any) {
      setError(err.message || "Erro ao exportar pacote ZIP.");
    } finally {
      setExportingZip(false);
      setExportProgress(null);
    }
  };

  // Optional editing inside Ficha tab
  const handleAddItem = (code: string, initialDescription: string = "") => {
    const newId = `item_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
    const refDate =
      metadata.period && metadata.period.includes("-")
        ? metadata.period.split("-").pop()?.trim() || formatBrDate(metadata.reconciliation_date)
        : formatBrDate(metadata.reconciliation_date);

    setFichas((prev) => {
      const f = prev[code];
      if (!f) return prev;
      const newItem: FichaItem = {
        id: newId,
        date: refDate,
        description: initialDescription,
        debit: 0,
        credit: 0,
      };
      return { ...prev, [code]: { ...f, items: [...f.items, newItem] } };
    });
    setLastAddedItemId(newId);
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
      if (!f || f.items.length <= 1) return prev;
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

  const handleUpdateSupportDocNote = (code: string, value: string) => {
    setFichas((prev) => {
      const f = prev[code];
      if (!f) return prev;
      return { ...prev, [code]: { ...f, support_doc_note: value } };
    });
  };

  const handleAddDocuments = async (code: string, files: FileList | File[] | null) => {
    if (!files || files.length === 0) return;
    const fileList = Array.from(files);
    const nowIso = new Date().toLocaleString("pt-BR");
    const addedDocs: FichaDocument[] = [];
    const rejected: string[] = [];

    for (let i = 0; i < fileList.length; i++) {
      const file = fileList[i];
      if (file.size > MAX_DOC_FILE_BYTES) {
        rejected.push(`${file.name} (acima de 25 MB)`);
        continue;
      }
      try {
        const dataUrl = await readFileAsBase64DataUrl(file);
        const docId = `doc_${Date.now()}_${i}_${Math.random().toString(36).slice(2, 7)}`;
        await saveFichaDocData(`${storageKey}::${docId}`, dataUrl);
        addedDocs.push({
          id: docId,
          name: file.name,
          size: file.size,
          type: file.type,
          uploaded_at: nowIso,
          has_binary: true,
        });
      } catch {
        rejected.push(file.name);
      }
    }

    if (addedDocs.length > 0) {
      setFichas((prev) => {
        const f = prev[code];
        if (!f) return prev;
        return { ...prev, [code]: { ...f, documents: [...(f.documents || []), ...addedDocs] } };
      });
      setSuccessMsg(
        `${addedDocs.length} objeto(s)/arquivo(s) anexado(s) à conta ${code} — será(ão) embutido(s) como Objeto clicável no Excel.`
      );
    }
    if (rejected.length > 0) {
      setError(`Não foi possível anexar: ${rejected.join(", ")}.`);
    }
  };

  const handleRemoveDocument = (code: string, docId: string) => {
    deleteFichaDocData(`${storageKey}::${docId}`).catch(() => {});
    setFichas((prev) => {
      const f = prev[code];
      if (!f) return prev;
      return { ...prev, [code]: { ...f, documents: (f.documents || []).filter((d) => d.id !== docId) } };
    });
  };

  const handleOpenDocument = async (doc: FichaDocument) => {
    try {
      const dataUrl = doc.base64 || (await getFichaDocData(`${storageKey}::${doc.id}`));
      if (!dataUrl) {
        setError(`Arquivo "${doc.name}" não tem conteúdo salvo localmente. Anexe novamente para abrir ou embutir no Excel.`);
        return;
      }
      const res = await fetch(dataUrl);
      const blob = await res.blob();
      const blobUrl = window.URL.createObjectURL(blob);
      const isInlinePreviewable =
        blob.type.includes("pdf") || blob.type.startsWith("image/") || blob.type.startsWith("text/");
      if (isInlinePreviewable) {
        window.open(blobUrl, "_blank", "noopener,noreferrer");
        setTimeout(() => window.URL.revokeObjectURL(blobUrl), 60000);
      } else {
        const a = document.createElement("a");
        a.href = blobUrl;
        a.download = doc.name;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        setTimeout(() => window.URL.revokeObjectURL(blobUrl), 10000);
      }
    } catch {
      setError(`Não foi possível abrir o arquivo "${doc.name}".`);
    }
  };

  const triggerQuickAttach = (code: string) => {
    setQuickAttachCode(code);
    quickAttachInputRef.current?.click();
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

  const handleBulkFillAllBalances = () => {
    let filledCount = 0;
    setFichas((prev) => {
      const next = { ...prev };
      analyticalAccounts.forEach((acc) => {
        const f = next[acc.code];
        if (!f || f.items.length === 0) return;
        const sumTotal = f.items.reduce(
          (s, it) => s + Math.abs(Number(it.debit) || 0) + Math.abs(Number(it.credit) || 0),
          0
        );
        if (sumTotal === 0) {
          const deb = acc.final_balance >= 0 ? Math.abs(acc.final_balance) : 0;
          const cred = acc.final_balance < 0 ? Math.abs(acc.final_balance) : 0;
          next[acc.code] = {
            ...f,
            items: f.items.map((it, idx) => (idx === 0 ? { ...it, debit: deb, credit: cred } : it)),
          };
          filledCount += 1;
        }
      });
      return next;
    });
    if (filledCount > 0) {
      setSuccessMsg(
        `Saldos do balancete copiados automaticamente para ${filledCount} ficha(s) em branco. Agora basta anexar os documentos suporte ou preencher observações.`
      );
    } else {
      setSuccessMsg("Todas as fichas já possuem valores preenchidos.");
    }
  };

  // Toggle whether an account is Analítica (generates a Ficha) or Sintética (excluded from Fichas)
  const handleToggleAccountAnalytical = (
    targetCode: string,
    targetClassification: string,
    nextAnalytical: boolean
  ) => {
    const targetAcc = accounts.find(
      (a) => a.code === targetCode && a.classification === targetClassification
    ) || accounts.find((a) => a.code === targetCode);

    if (!targetAcc) return;

    const updatedAccounts = accounts.map((a) =>
      a.code === targetAcc.code && a.classification === targetAcc.classification
        ? { ...a, is_analytical: nextAnalytical }
        : a
    );
    setAccounts(updatedAccounts);

    if (nextAnalytical) {
      // Ensure a Ficha object exists (preserving any previously entered items/docs if re-enabled)
      const todayIso = getTodayIso();
      const refDate =
        metadata.period && metadata.period.includes("-")
          ? metadata.period.split("-").pop()?.trim() || formatBrDate(todayIso)
          : formatBrDate(todayIso);

      setFichas((prev) => {
        if (prev[targetAcc.code]) return prev;
        return {
          ...prev,
          [targetAcc.code]: {
            code: targetAcc.code,
            classification: targetAcc.classification,
            description: targetAcc.description,
            balance_sheet_balance: targetAcc.final_balance,
            indicator: targetAcc.indicator,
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
            support_doc_note: "",
          },
        };
      });
      setLastRemovedAccount(null);
      const isZero = Math.round((Number(targetAcc.final_balance) || 0) * 100) === 0;
      setSuccessMsg(
        isZero
          ? `Conta ${targetAcc.code} (${targetAcc.classification}) marcada como Analítica (como o saldo atual é 0,00, ela não gera aba de ficha).`
          : `Conta ${targetAcc.code} (${targetAcc.classification}) marcada como Analítica — Ficha de Conciliação incluída.`
      );
    } else {
      // If removing the currently selected ficha, move smoothly to the next available ficha
      if (selectedAccountCode === targetAcc.code) {
        const remaining = updatedAccounts.filter(
          (a) =>
            a.is_analytical &&
            (a.group === 1 || a.group === 2) &&
            Math.round((Number(a.final_balance) || 0) * 100) !== 0
        );
        const curIdx = analyticalAccounts.findIndex((a) => a.code === targetAcc.code);
        const nextAcc = remaining[curIdx] || remaining[curIdx - 1] || remaining[0];
        setSelectedAccountCode(nextAcc ? nextAcc.code : "");
      }
      setLastRemovedAccount({
        code: targetAcc.code,
        classification: targetAcc.classification,
        description: targetAcc.description,
      });
      setSuccessMsg(
        `Conta ${targetAcc.code} (${targetAcc.classification} — ${targetAcc.description}) marcada como Sintética e removida da criação de fichas.`
      );
    }
  };

  // Filtered lists
  const filteredPainelAccounts = useMemo(() => {
    const term = searchTerm.trim().toLowerCase();
    return analyticalAccounts.filter((acc) => {
      const grp = String(Number(acc.group) || Number(String(acc.classification || "").split(".")[0]) || 0);
      if (groupFilter !== "ALL" && grp !== groupFilter) return false;
      if (statusFilter !== "ALL") {
        const m = getFichaMetrics(acc.code);
        const docsLen = fichas[acc.code]?.documents?.length || 0;
        const noteLen = (fichas[acc.code]?.support_doc_note || "").trim().length;
        if (statusFilter === "RECONCILED" && !m?.isReconciled) return false;
        if (statusFilter === "PENDING" && m?.isReconciled) return false;
        if (statusFilter === "NO_DOC" && (docsLen > 0 || noteLen > 0)) return false;
        if (statusFilter === "CHANGED" && !fichas[acc.code]?.balance_changed) return false;
        if (statusFilter === "UNREVIEWED" && fichas[acc.code]?.reviewed) return false;
      }
      if (!term) return true;
      return (
        acc.code.toLowerCase().includes(term) ||
        acc.classification.toLowerCase().includes(term) ||
        acc.description.toLowerCase().includes(term)
      );
    });
  }, [analyticalAccounts, fichas, groupFilter, statusFilter, searchTerm]);

  const filteredBalanceteRows = useMemo(() => {
    const term = balanceteSearch.trim().toLowerCase();
    return accounts.filter((acc) => {
      if (balanceteTypeFilter === "ANALYTICAL" && !(acc.is_analytical && analyticalCodesSet.has(acc.code))) {
        return false;
      }
      if (balanceteTypeFilter === "SYNTHETIC" && acc.is_analytical) {
        return false;
      }
      if (!term) return true;
      return (
        acc.code.toLowerCase().includes(term) ||
        acc.classification.toLowerCase().includes(term) ||
        acc.description.toLowerCase().includes(term)
      );
    });
  }, [accounts, balanceteSearch, balanceteTypeFilter, analyticalCodesSet]);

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

  // Keyboard shortcuts (Alt + Left / Alt + Right) to navigate between accounts in Ficha view
  useEffect(() => {
    if (subTab !== "fichas" || analyticalAccounts.length === 0) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (!e.altKey) return;
      if (e.key === "ArrowRight" && currentIndex >= 0 && currentIndex < analyticalAccounts.length - 1) {
        e.preventDefault();
        setSelectedAccountCode(analyticalAccounts[currentIndex + 1].code);
      } else if (e.key === "ArrowLeft" && currentIndex > 0) {
        e.preventDefault();
        setSelectedAccountCode(analyticalAccounts[currentIndex - 1].code);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [subTab, currentIndex, analyticalAccounts]);

  const fmtCurrency = (val: number | undefined) => {
    if (val === undefined || isNaN(val)) return "0,00";
    return val.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };

  const renderDywidagUploader = (isInlinePanel = false) => (
    <div
      className={`bg-white rounded-2xl border ${
        isInlinePanel ? "border-indigo-200 shadow-sm p-5" : "border-slate-200 shadow-sm p-6 sm:p-8 max-w-3xl mx-auto"
      } space-y-5`}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center space-x-3">
          <div className="w-10 h-10 rounded-xl bg-indigo-50 border border-indigo-200 flex items-center justify-center text-indigo-700 shrink-0">
            <Layers className="w-5 h-5" />
          </div>
          <div>
            <div className="flex items-center space-x-2">
              <h3 className="text-sm sm:text-base font-black text-slate-900">
                {isInlinePanel && updatingBalances ? "Atualizar Saldos — DYWIDAG (2 Arquivos)" : "Importação DYWIDAG (2 Arquivos)"}
              </h3>
              <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-indigo-100 text-indigo-800">
                XML / Excel • Saldo Base = Saldo Atual
              </span>
            </div>
            <p className="text-xs text-slate-500 mt-0.5">
              {isInlinePanel && updatingBalances ? (
                <>Envie o novo <strong>Completo</strong> e o novo <strong>Analítico</strong>: só os saldos serão trocados, e o que já foi preenchido nas fichas continua salvo.</>
              ) : (
                <>Anexe o <strong>Balancete Completo</strong> (todas as contas) e o <strong>Balancete Analítico</strong> (contas que receberão Ficha de Conciliação).</>
              )}
            </p>
          </div>
        </div>
        {isInlinePanel && (
          <button
            type="button"
            onClick={() => {
              setShowDywidagPanel(false);
              updateBalancesRef.current = false;
              setUpdatingBalances(false);
            }}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition"
            title="Fechar painel DYWIDAG"
          >
            <X className="w-4 h-4" />
          </button>
        )}
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {/* SLOT 1: COMPLETO */}
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragOverCompleto(true);
          }}
          onDragLeave={() => setDragOverCompleto(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOverCompleto(false);
            const f = e.dataTransfer.files?.[0];
            if (f) setDywidagCompletoFile(f);
          }}
          onClick={() => dywidagCompletoInputRef.current?.click()}
          className={`cursor-pointer rounded-xl border-2 border-dashed p-5 transition flex flex-col justify-between min-h-[155px] ${
            dragOverCompleto
              ? "border-indigo-500 bg-indigo-50/50 scale-[1.01]"
              : dywidagCompletoFile
              ? "border-emerald-400 bg-emerald-50/30"
              : "border-slate-300 hover:border-indigo-400 hover:bg-slate-50/60"
          }`}
        >
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="px-2 py-0.5 rounded-md text-[10px] font-black uppercase tracking-wider bg-slate-800 text-white">
                Arquivo 1 • Completo
              </span>
              {dywidagCompletoFile && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setDywidagCompletoFile(null);
                    if (dywidagCompletoInputRef.current) dywidagCompletoInputRef.current.value = "";
                  }}
                  className="text-slate-400 hover:text-rose-600 p-1 rounded"
                  title="Remover arquivo Completo"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
            <p className="text-xs font-bold text-slate-800">Balancete Completo (Todas as contas)</p>
            <p className="text-[11px] text-slate-500 leading-relaxed">
              Popula integralmente a <strong>Aba Balancete</strong> com contas sintéticas e analíticas (ex: <code className="text-[10px] bg-slate-100 px-1 rounded">COMPLETO DYWIDAG.xml</code>).
            </p>
          </div>

          <div className="mt-4 pt-3 border-t border-slate-200/70">
            {dywidagCompletoFile ? (
              <div className="flex items-center space-x-2 text-emerald-700 text-xs font-bold truncate">
                <CheckCircle2 className="w-4 h-4 shrink-0" />
                <span className="truncate">{dywidagCompletoFile.name}</span>
                <span className="text-[10px] font-mono text-emerald-600 shrink-0">
                  ({formatFileSize(dywidagCompletoFile.size)})
                </span>
              </div>
            ) : (
              <div className="flex items-center space-x-1.5 text-indigo-600 text-xs font-bold">
                <Upload className="w-3.5 h-3.5 shrink-0" />
                <span>Clique ou arraste o arquivo COMPLETO (.xml, .xls, .xlsx)</span>
              </div>
            )}
          </div>
        </div>

        {/* SLOT 2: ANALÍTICO */}
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragOverAnalitico(true);
          }}
          onDragLeave={() => setDragOverAnalitico(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOverAnalitico(false);
            const f = e.dataTransfer.files?.[0];
            if (f) setDywidagAnaliticoFile(f);
          }}
          onClick={() => dywidagAnaliticoInputRef.current?.click()}
          className={`cursor-pointer rounded-xl border-2 border-dashed p-5 transition flex flex-col justify-between min-h-[155px] ${
            dragOverAnalitico
              ? "border-indigo-500 bg-indigo-50/50 scale-[1.01]"
              : dywidagAnaliticoFile
              ? "border-emerald-400 bg-emerald-50/30"
              : "border-slate-300 hover:border-indigo-400 hover:bg-slate-50/60"
          }`}
        >
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="px-2 py-0.5 rounded-md text-[10px] font-black uppercase tracking-wider bg-indigo-600 text-white">
                Arquivo 2 • Analítico
              </span>
              {dywidagAnaliticoFile && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setDywidagAnaliticoFile(null);
                    if (dywidagAnaliticoInputRef.current) dywidagAnaliticoInputRef.current.value = "";
                  }}
                  className="text-slate-400 hover:text-rose-600 p-1 rounded"
                  title="Remover arquivo Analítico"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
            <p className="text-xs font-bold text-slate-800">Balancete Analítico (Contas das Fichas)</p>
            <p className="text-[11px] text-slate-500 leading-relaxed">
              Define exatamente quais contas de Ativo (1) e Passivo/PL (2) terão <strong>Ficha de Conciliação</strong> criada (ex: <code className="text-[10px] bg-slate-100 px-1 rounded">ANALITICO DYWIDAG.xml</code>).
            </p>
          </div>

          <div className="mt-4 pt-3 border-t border-slate-200/70">
            {dywidagAnaliticoFile ? (
              <div className="flex items-center space-x-2 text-emerald-700 text-xs font-bold truncate">
                <CheckCircle2 className="w-4 h-4 shrink-0" />
                <span className="truncate">{dywidagAnaliticoFile.name}</span>
                <span className="text-[10px] font-mono text-emerald-600 shrink-0">
                  ({formatFileSize(dywidagAnaliticoFile.size)})
                </span>
              </div>
            ) : (
              <div className="flex items-center space-x-1.5 text-indigo-600 text-xs font-bold">
                <Upload className="w-3.5 h-3.5 shrink-0" />
                <span>Clique ou arraste o arquivo ANALÍTICO (.xml, .xls, .xlsx)</span>
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="flex flex-col sm:flex-row items-center justify-between gap-3 pt-1">
        <p className="text-[11px] text-slate-500">
          O período é lido automaticamente da aba <code className="bg-slate-100 px-1 rounded">Parametros</code> e a coluna <strong>Saldo Atual / Saldo Base</strong> é usada como saldo de conciliação.
        </p>
        <button
          type="button"
          onClick={processDywidagFiles}
          disabled={loading || !dywidagCompletoFile || !dywidagAnaliticoFile}
          className="w-full sm:w-auto inline-flex items-center justify-center space-x-2 px-6 py-2.5 rounded-xl text-xs font-bold bg-indigo-600 text-white hover:bg-indigo-700 transition shadow-sm disabled:opacity-45 disabled:cursor-not-allowed whitespace-nowrap shrink-0"
        >
          {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />}
          <span>{loading ? "Processando DYWIDAG..." : updatingBalances && isInlinePanel ? "Atualizar Saldos" : "Gerar Mapa DYWIDAG"}</span>
        </button>
      </div>
    </div>
  );

  return (
    <div className="space-y-5">
      {/* Hidden File Inputs */}
      <input
        type="file"
        ref={fileInputRef}
        onChange={handleFileUpload}
        accept=".xlsx,.xls,.xlsm,.csv,.xml"
        className="hidden"
      />
      <input
        type="file"
        ref={updateBalancesInputRef}
        onChange={handleUpdateBalancesFile}
        accept=".xlsx,.xls,.xlsm,.csv,.xml"
        className="hidden"
      />
      <input
        type="file"
        ref={rolloverInputRef}
        onChange={handleRolloverFile}
        accept=".xlsx,.xls,.xlsm,.csv,.xml"
        className="hidden"
      />
      <input
        type="file"
        ref={dywidagCompletoInputRef}
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) setDywidagCompletoFile(f);
        }}
        accept=".xml,.xlsx,.xls,.xlsm,.csv"
        className="hidden"
      />
      <input
        type="file"
        ref={dywidagAnaliticoInputRef}
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) setDywidagAnaliticoFile(f);
        }}
        accept=".xml,.xlsx,.xls,.xlsm,.csv"
        className="hidden"
      />
      <input
        type="file"
        ref={quickAttachInputRef}
        multiple
        onChange={(e) => {
          if (quickAttachCode && e.target.files) {
            handleAddDocuments(quickAttachCode, e.target.files);
          }
          e.target.value = "";
          setQuickAttachCode(null);
        }}
        className="hidden"
      />

      {/* BARRA DE MAPAS SALVOS (RETENÇÃO DE 3 DIAS + PRORROGAÇÃO) */}
      <div className="bg-white rounded-2xl border border-slate-200 px-4 py-3 shadow-sm flex flex-wrap items-center gap-2.5">
        <label
          htmlFor="mapa-selector"
          className="text-xs font-bold text-slate-700 whitespace-nowrap flex items-center space-x-1.5"
        >
          <Clock className="w-3.5 h-3.5 text-blue-600 shrink-0" />
          <span>Mapa selecionado</span>
        </label>

        <select
          id="mapa-selector"
          value={activeMapId || ""}
          disabled={loading || loadingMapList || deletingMap}
          onChange={(e) => {
            const val = e.target.value;
            if (!val) {
              handleStartNewMap();
            } else {
              void handleSelectSavedMap(val);
            }
          }}
          className="flex-1 min-w-[220px] max-w-2xl border border-slate-300 rounded-lg px-3 py-1.5 text-xs sm:text-sm bg-slate-50 text-slate-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
        >
          <option value="">
            {loadingMapList
              ? "Carregando mapas salvos..."
              : savedMaps.length === 0
              ? "Nenhum mapa salvo (salvos automaticamente por 3 dias)"
              : "+ Novo mapa (anexar outro balancete)"}
          </option>
          {savedMaps.map((m) => (
            <option key={m.id} value={m.id}>
              {formatMapOptionLabel(m)}
            </option>
          ))}
        </select>

        <span className="text-xs text-slate-500 whitespace-nowrap">
          {savedMaps.length} mapa(s)
        </span>

        {activeSavedMap && (
          <span
            title={`Salvo até ${formatExpiryFull(activeSavedMap.expires_at)}${
              activeSavedMap.extensions_count > 0
                ? ` • Prorrogado ${activeSavedMap.extensions_count}x`
                : ""
            }`}
            className={`inline-flex items-center space-x-1 px-2.5 py-1 rounded-full text-[11px] font-bold whitespace-nowrap ${
              activeSavedMap.hours_remaining <= 24
                ? "bg-amber-100 text-amber-800 border border-amber-300"
                : "bg-blue-50 text-blue-700 border border-blue-200"
            }`}
          >
            <Clock className="w-3 h-3 shrink-0" />
            <span>{formatRemainingShort(activeSavedMap)}</span>
          </span>
        )}

        {savingMap && (
          <span className="inline-flex items-center space-x-1 text-[11px] text-slate-400 whitespace-nowrap">
            <Loader2 className="w-3 h-3 animate-spin" />
            <span>Salvando...</span>
          </span>
        )}

        {/* AÇÕES À DIREITA: PRORROGAR PRAZO + EXCLUIR SELECIONADO */}
        <div className="flex items-center gap-2 ml-auto">
          <button
            type="button"
            disabled={!activeMapId || extendingMap || loading || deletingMap}
            onClick={() => void handleExtendSelectedMap(3)}
            title={
              activeSavedMap
                ? `Expira em ${formatExpiryFull(activeSavedMap.expires_at)}. Clique para prorrogar +3 dias.`
                : "Selecione um mapa salvo para prorrogar o prazo"
            }
            className="inline-flex items-center space-x-1.5 border border-indigo-200 bg-indigo-50 text-indigo-700 hover:bg-indigo-100 rounded-lg px-3 py-1.5 text-xs font-bold disabled:opacity-40 whitespace-nowrap transition"
          >
            {extendingMap ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
            ) : (
              <CalendarPlus className="w-3.5 h-3.5 shrink-0" />
            )}
            <span>Prorrogar prazo (+3 dias)</span>
          </button>

          <button
            type="button"
            disabled={!activeMapId || deletingMap || loading}
            onClick={() => void handleDeleteSelectedMap()}
            className="border border-red-200 text-red-700 hover:bg-red-50 rounded-lg px-3 py-1.5 text-xs font-semibold disabled:opacity-40 whitespace-nowrap transition"
          >
            {deletingMap ? "Excluindo..." : "Excluir selecionado"}
          </button>
        </div>
      </div>

      {/* TOP HEADER & 4 CLEAN TABS */}
      <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="flex items-center space-x-3">
            <div className="w-11 h-11 rounded-xl bg-emerald-50 border border-emerald-200 flex items-center justify-center text-emerald-700 shrink-0">
              <FileSpreadsheet className="w-6 h-6" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-lg font-black text-slate-900 tracking-tight">
                  Mapa de Conciliação Contábil
                </h1>
                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-100 text-emerald-800">
                  Grupos 1 e 2 • Excel c/ Links
                </span>
                {metadata.source_mode === "DYWIDAG" && (
                  <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-indigo-100 text-indigo-800">
                    Modo DYWIDAG
                  </span>
                )}
              </div>
              <p className="text-xs text-slate-500 mt-0.5">
                {metadata.company_name
                  ? `${metadata.company_name}${metadata.cnpj ? ` • CNPJ: ${metadata.cnpj}` : ""}${metadata.period ? ` • ${metadata.period}` : ""}`
                  : "Anexe o balancete para gerar automaticamente a Capa, o Balancete com links e todas as Fichas de Conciliação em Excel."}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <button
              onClick={() => fileInputRef.current?.click()}
              disabled={loading || exporting || exportingZip}
              className="inline-flex items-center space-x-2 px-4 py-2 rounded-xl text-xs font-bold bg-blue-600 text-white hover:bg-blue-700 transition shadow-sm disabled:opacity-50 whitespace-nowrap"
            >
              {loading && uploadMode === "standard" ? <Loader2 className="w-4 h-4 animate-spin shrink-0" /> : <Upload className="w-4 h-4 shrink-0" />}
              <span>{accounts.length > 0 ? "Anexar Outro Balancete" : "Anexar Balancete (.xls / .xlsx)"}</span>
            </button>

            {accounts.length === 0 ? (
              <button
                type="button"
                onClick={() => {
                  setUploadMode("dywidag");
                  setSubTab("painel");
                }}
                disabled={loading || exporting || exportingZip}
                className={`inline-flex items-center space-x-1.5 px-3.5 py-2 rounded-xl text-xs font-bold transition shadow-sm disabled:opacity-50 whitespace-nowrap ${
                  uploadMode === "dywidag"
                    ? "bg-indigo-600 text-white hover:bg-indigo-700"
                    : "bg-indigo-50 text-indigo-700 border border-indigo-200 hover:bg-indigo-100"
                }`}
              >
                <Layers className="w-4 h-4 shrink-0" />
                <span>DYWIDAG (2 Arquivos)</span>
              </button>
            ) : (
              <button
                type="button"
                onClick={handleStartBalanceUpdate}
                disabled={loading || exporting || exportingZip}
                title={
                  metadata.source_mode === "DYWIDAG"
                    ? "Enviar novos arquivos COMPLETO + ANALÍTICO e atualizar só os saldos, sem perder o que já foi preenchido"
                    : "Enviar outro balancete e atualizar só os saldos, sem perder o que já foi preenchido nas fichas"
                }
                className={`inline-flex items-center space-x-1.5 px-3.5 py-2 rounded-xl text-xs font-bold transition shadow-sm disabled:opacity-50 whitespace-nowrap ${
                  updatingBalances
                    ? "bg-indigo-600 text-white hover:bg-indigo-700"
                    : "bg-indigo-50 text-indigo-700 border border-indigo-200 hover:bg-indigo-100"
                }`}
              >
                {loading && updatingBalances ? (
                  <Loader2 className="w-4 h-4 animate-spin shrink-0" />
                ) : (
                  <RefreshCw className="w-4 h-4 shrink-0" />
                )}
                <span>Atualizar Saldos do Balancete</span>
              </button>
            )}

            {accounts.length > 0 && (
              <button
                type="button"
                onClick={() => rolloverInputRef.current?.click()}
                disabled={loading || exporting || exportingZip}
                title="Criar um novo mapa para o próximo mês aproveitando suas marcações Analítica/Sintética, dados da capa e observações recorrentes"
                className="inline-flex items-center space-x-1.5 px-3 py-2 rounded-xl text-xs font-bold bg-amber-50 text-amber-800 border border-amber-200 hover:bg-amber-100 transition shadow-sm disabled:opacity-50 whitespace-nowrap"
              >
                <CalendarPlus className="w-4 h-4 shrink-0" />
                <span>Virar Mês</span>
              </button>
            )}

            {accounts.length > 0 && (
              <>
                <button
                  onClick={handleExportExcel}
                  disabled={loading || exporting || exportingZip}
                  className="inline-flex items-center space-x-2 px-4 py-2 rounded-xl text-xs font-bold bg-emerald-600 text-white hover:bg-emerald-700 transition shadow-sm disabled:opacity-50 whitespace-nowrap"
                >
                  {exporting ? <Loader2 className="w-4 h-4 animate-spin shrink-0" /> : <Download className="w-4 h-4 shrink-0" />}
                  <span>
                    {exporting && exportProgress
                      ? exportProgress
                      : `Exportar Mapa Excel (${analyticalAccounts.length} abas${
                          summaryMetrics.totalAttachedDocs > 0 ? ` • ${summaryMetrics.totalAttachedDocs} obj.` : ""
                        })`}
                  </span>
                </button>

                {summaryMetrics.totalAttachedDocs > 0 && (
                  <button
                    onClick={handleExportZip}
                    disabled={loading || exporting || exportingZip}
                    title="Baixar ZIP contendo o Excel (com objetos embutidos) + pasta separada documentos_suporte/"
                    className="inline-flex items-center space-x-1.5 px-3 py-2 rounded-xl text-xs font-bold bg-slate-800 text-white hover:bg-slate-900 transition shadow-sm disabled:opacity-50 whitespace-nowrap"
                  >
                    {exportingZip ? <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" /> : <FolderArchive className="w-3.5 h-3.5 shrink-0" />}
                    <span>{exportingZip && exportProgress ? exportProgress : "ZIP + Docs"}</span>
                  </button>
                )}

                <button
                  onClick={handleClearMap}
                  disabled={loading || exporting || exportingZip}
                  title="Abrir tela limpa para anexar um novo mapa (mantém os mapas salvos na lista)"
                  className="inline-flex items-center space-x-1.5 px-3 py-2 rounded-xl text-xs font-semibold bg-slate-100 text-slate-600 hover:bg-slate-200 transition whitespace-nowrap"
                >
                  <Plus className="w-3.5 h-3.5 shrink-0" />
                  <span>Novo Mapa</span>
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
          <div className="mt-4 p-3.5 rounded-xl bg-emerald-50 border border-emerald-200 flex items-center justify-between gap-3 text-xs text-emerald-800">
            <div className="flex items-center space-x-2 min-w-0">
              <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
              <span className="truncate sm:whitespace-normal">{successMsg}</span>
            </div>
            <div className="flex items-center space-x-2 shrink-0">
              {lastRemovedAccount && (
                <button
                  type="button"
                  onClick={() =>
                    handleToggleAccountAnalytical(
                      lastRemovedAccount.code,
                      lastRemovedAccount.classification,
                      true
                    )
                  }
                  className="px-2.5 py-1 rounded-lg text-[11px] font-bold bg-white text-emerald-800 border border-emerald-300 hover:bg-emerald-100 transition whitespace-nowrap"
                >
                  Desfazer
                </button>
              )}
              <button
                onClick={() => {
                  setSuccessMsg(null);
                  setLastRemovedAccount(null);
                }}
                className="text-emerald-600 hover:text-emerald-900 font-bold px-1"
              >
                ×
              </button>
            </div>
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

      {/* PAINEL INLINE DYWIDAG QUANDO JÁ EXISTE UM BALANCETE CARREGADO */}
      {accounts.length > 0 && showDywidagPanel && renderDywidagUploader(true)}

      {/* ===================================================================== */}
      {/* ABA 1: PAINEL E RESUMO (UPLOAD + ÍNDICE CLICÁVEL DAS FICHAS CRIADAS)  */}
      {/* ===================================================================== */}
      {subTab === "painel" && (
        <>
          {accounts.length === 0 ? (
            <div className="space-y-4">
              {/* Seletor de Modo: Padrão (1 Arquivo) vs DYWIDAG (2 Arquivos) */}
              <div className="flex items-center justify-center">
                <div className="inline-flex items-center p-1 rounded-xl bg-slate-100 border border-slate-200 shadow-inner">
                  <button
                    type="button"
                    onClick={() => setUploadMode("standard")}
                    className={`inline-flex items-center space-x-2 px-4 py-2 rounded-lg text-xs font-bold transition ${
                      uploadMode === "standard"
                        ? "bg-white text-blue-700 shadow-sm border border-slate-200/80"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    <FileSpreadsheet className="w-3.5 h-3.5" />
                    <span>Padrão (1 Arquivo)</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setUploadMode("dywidag")}
                    className={`inline-flex items-center space-x-2 px-4 py-2 rounded-lg text-xs font-bold transition ${
                      uploadMode === "dywidag"
                        ? "bg-indigo-600 text-white shadow-sm"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    <Layers className="w-3.5 h-3.5" />
                    <span>DYWIDAG (2 Arquivos)</span>
                  </button>
                </div>
              </div>

              {uploadMode === "dywidag" ? (
                renderDywidagUploader(false)
              ) : (
                <div
                  onDragOver={(e) => {
                    e.preventDefault();
                    setDragOverBalancete(true);
                  }}
                  onDragLeave={() => setDragOverBalancete(false)}
                  onDrop={(e) => {
                    e.preventDefault();
                    setDragOverBalancete(false);
                    const dropped = e.dataTransfer.files?.[0];
                    if (dropped) void processBalanceteFile(dropped);
                  }}
                  className={`bg-white rounded-2xl border-2 border-dashed p-8 sm:p-12 text-center max-w-2xl mx-auto space-y-4 transition ${
                    dragOverBalancete ? "border-blue-500 bg-blue-50/40 scale-[1.01]" : "border-slate-300"
                  }`}
                >
                  <div className="w-16 h-16 rounded-2xl bg-blue-50 border border-blue-100 flex items-center justify-center text-blue-600 mx-auto">
                    <Upload className="w-8 h-8" />
                  </div>
                  <div>
                    <h3 className="text-base font-bold text-slate-800">
                      Arraste ou selecione seu Balancete para gerar o Mapa
                    </h3>
                    <p className="text-xs text-slate-500 mt-1.5 max-w-md mx-auto leading-relaxed">
                      Envie o balancete em <strong>.xls</strong>, <strong>.xlsx</strong>, <strong>.xml</strong> ou <strong>.csv</strong> (Q-MAX e demais ERPs). O sistema extrai automaticamente a <strong>Capa</strong>, monta a <strong>Aba Balancete</strong> e cria <strong>uma aba de Ficha de Conciliação para cada conta de Ativo (1) e Passivo (2)</strong> com links clicáveis e suporte a Objetos OLE no Excel.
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
              )}
            </div>
          ) : (
            <div className="space-y-5">
              {/* Barra de Progresso de Conciliação ao vivo + Ação em Massa */}
              <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm flex flex-col md:flex-row md:items-center justify-between gap-4">
                <div className="flex-1 min-w-0 space-y-1.5">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-bold text-slate-800 flex items-center space-x-2">
                      <span>Progresso de Conciliação do Mapa</span>
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-mono font-bold bg-emerald-100 text-emerald-800">
                        {summaryMetrics.reconciled} / {summaryMetrics.total} conciliadas
                      </span>
                      {summaryMetrics.totalAttachedDocs > 0 && (
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-mono font-bold bg-blue-100 text-blue-800">
                          {summaryMetrics.totalAttachedDocs} objeto(s) suporte
                        </span>
                      )}
                    </span>
                    <span className="font-mono font-black text-sm text-emerald-700">{summaryMetrics.percent}%</span>
                  </div>
                  <div className="w-full h-2.5 bg-slate-100 rounded-full overflow-hidden">
                    <div
                      className="h-full bg-gradient-to-r from-blue-500 to-emerald-500 rounded-full transition-all duration-500"
                      style={{ width: `${summaryMetrics.percent}%` }}
                    />
                  </div>
                </div>

                <button
                  type="button"
                  onClick={handleBulkFillAllBalances}
                  title="Preenche automaticamente a 1ª linha (Saldo Conforme Doc. Suporte) das fichas ainda vazias com o saldo do balancete"
                  className="inline-flex items-center justify-center space-x-1.5 px-3.5 py-2 rounded-xl text-xs font-bold bg-blue-50 text-blue-700 hover:bg-blue-100 border border-blue-200 transition whitespace-nowrap shrink-0"
                >
                  <Sparkles className="w-3.5 h-3.5" />
                  <span>Preencher Saldos nas Fichas</span>
                </button>
              </div>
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

                    <div className="flex flex-wrap items-center gap-1 text-xs">
                      {[
                        { id: "ALL", label: "Todas" },
                        { id: "1", label: "Ativo (1)" },
                        { id: "2", label: "Passivo/PL (2)" },
                      ].map((g) => (
                        <button
                          key={g.id}
                          onClick={() => setGroupFilter(g.id as "ALL" | "1" | "2")}
                          className={`px-2.5 py-1.5 rounded-lg font-semibold transition whitespace-nowrap ${
                            groupFilter === g.id
                              ? "bg-blue-600 text-white shadow-sm"
                              : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                          }`}
                        >
                          {g.label}
                        </button>
                      ))}
                    </div>

                    <div className="flex flex-wrap items-center gap-1 text-xs border-l border-slate-200 pl-2">
                      {[
                        { id: "ALL", label: "Todos Status" },
                        { id: "PENDING", label: "Pendentes" },
                        { id: "RECONCILED", label: "Conciliadas" },
                        { id: "NO_DOC", label: "Sem Doc." },
                        {
                          id: "CHANGED",
                          label: `Saldo alterado (${analyticalAccounts.filter((a) => fichas[a.code]?.balance_changed).length})`,
                        },
                        {
                          id: "UNREVIEWED",
                          label: `Falta revisar (${analyticalAccounts.filter((a) => !fichas[a.code]?.reviewed).length})`,
                        },
                      ].map((st) => (
                        <button
                          key={st.id}
                          onClick={() =>
                            setStatusFilter(st.id as "ALL" | "PENDING" | "RECONCILED" | "NO_DOC" | "CHANGED" | "UNREVIEWED")
                          }
                          className={`px-2.5 py-1.5 rounded-lg font-semibold transition whitespace-nowrap ${
                            statusFilter === st.id
                              ? st.id === "CHANGED"
                                ? "bg-amber-600 text-white shadow-sm"
                                : st.id === "UNREVIEWED"
                                ? "bg-indigo-600 text-white shadow-sm"
                                : "bg-emerald-600 text-white shadow-sm"
                              : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                          }`}
                        >
                          {st.label}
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
                        <th className="py-2.5 px-3 text-center">Doc. Suporte</th>
                        <th className="py-2.5 px-3 text-center">Status</th>
                        <th className="py-2.5 px-4 text-right">Aba da Ficha</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {filteredPainelAccounts.map((acc) => {
                        const m = getFichaMetrics(acc.code);
                        const accDocs = fichas[acc.code]?.documents || [];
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
                              {accDocs.length > 0 ? (
                                <div className="inline-flex items-center space-x-1">
                                  <button
                                    onClick={() => openAccountFicha(acc.code)}
                                    title={accDocs.map((d) => d.name).join(" • ")}
                                    className="inline-flex items-center space-x-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200 hover:bg-emerald-100 transition"
                                  >
                                    <Paperclip className="w-3 h-3" />
                                    <span>{accDocs.length} obj.</span>
                                  </button>
                                  <button
                                    onClick={() => triggerQuickAttach(acc.code)}
                                    title="Anexar mais objetos/arquivos"
                                    className="p-0.5 rounded text-slate-400 hover:text-blue-600 hover:bg-blue-50 transition"
                                  >
                                    <Plus className="w-3.5 h-3.5" />
                                  </button>
                                </div>
                              ) : (
                                <button
                                  onClick={() => triggerQuickAttach(acc.code)}
                                  title={`Anexar objeto/arquivo suporte na conta ${acc.code}`}
                                  className="inline-flex items-center space-x-1 px-2 py-0.5 rounded-lg text-[10px] font-bold bg-blue-50 text-blue-700 hover:bg-blue-100 transition"
                                >
                                  <Paperclip className="w-3 h-3" />
                                  <span>Anexar</span>
                                </button>
                              )}
                            </td>
                            <td className="py-2.5 px-3 text-center">
                              {m?.isReconciled ? (
                                <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-100 text-emerald-800 whitespace-nowrap">
                                  CONCILIADA
                                </span>
                              ) : m?.isBalanced && !m?.hasSupport ? (
                                <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-100 text-amber-800 whitespace-nowrap">
                                  FALTA DOC / OBS
                                </span>
                              ) : (
                                <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-100 text-slate-600 whitespace-nowrap">
                                  PENDENTE
                                </span>
                              )}
                            </td>
                            <td className="py-2.5 px-4 text-right whitespace-nowrap">
                              <div className="inline-flex items-center space-x-2">
                                <button
                                  onClick={() => openAccountFicha(acc.code)}
                                  className="inline-flex items-center space-x-1 text-blue-600 hover:text-blue-800 font-bold"
                                >
                                  <span>Abrir Ficha</span>
                                  <ExternalLink className="w-3 h-3" />
                                </button>
                                <button
                                  type="button"
                                  onClick={() => handleToggleAccountAnalytical(acc.code, acc.classification, false)}
                                  title="Tirar da lista de criação de fichas (marcar como Sintética)"
                                  className="p-1 rounded-lg text-slate-400 hover:text-rose-600 hover:bg-rose-50 transition"
                                >
                                  <X className="w-3.5 h-3.5" />
                                </button>
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                      {filteredPainelAccounts.length === 0 && (
                        <tr>
                          <td colSpan={8} className="py-10 text-center text-xs text-slate-500">
                            Nenhuma conta encontrada para os filtros aplicados.{" "}
                            <button
                              type="button"
                              onClick={() => {
                                setSearchTerm("");
                                setGroupFilter("ALL");
                                setStatusFilter("ALL");
                              }}
                              className="font-bold text-blue-600 hover:underline ml-1"
                            >
                              Limpar filtros
                            </button>
                          </td>
                        </tr>
                      )}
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
              <div className="p-4 border-b border-slate-200 flex flex-col lg:flex-row lg:items-center justify-between gap-3">
                <div>
                  <h2 className="text-sm font-bold text-slate-900">
                    Balancete Anexado — {metadata.company_name}
                  </h2>
                  <p className="text-xs text-slate-500">
                    Clique em <strong>Analítica / Sintética</strong> em qualquer conta de Ativo (1) ou Passivo/PL (2) para escolher se ela deve gerar Ficha de Conciliação.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <div className="flex items-center space-x-1 text-xs">
                    {[
                      { id: "ALL", label: `Todas (${accounts.length})` },
                      { id: "ANALYTICAL", label: `Com Ficha (${analyticalAccounts.length})` },
                      { id: "SYNTHETIC", label: "Sintéticas" },
                    ].map((ft) => (
                      <button
                        key={ft.id}
                        type="button"
                        onClick={() => setBalanceteTypeFilter(ft.id as "ALL" | "ANALYTICAL" | "SYNTHETIC")}
                        className={`px-2.5 py-1.5 rounded-lg font-semibold transition whitespace-nowrap ${
                          balanceteTypeFilter === ft.id
                            ? "bg-blue-600 text-white shadow-sm"
                            : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                        }`}
                      >
                        {ft.label}
                      </button>
                    ))}
                  </div>
                  <div className="relative">
                    <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                    <input
                      type="text"
                      placeholder="Filtrar no balancete..."
                      value={balanceteSearch}
                      onChange={(e) => setBalanceteSearch(e.target.value)}
                      className="pl-8 pr-3 py-1.5 rounded-lg border border-slate-200 text-xs focus:outline-none focus:ring-2 focus:ring-blue-500 w-52"
                    />
                  </div>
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
                      <th className="py-2.5 px-3 text-center">Tipo / Ficha</th>
                      <th className="py-2.5 px-4 text-center">Link Ficha</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 font-mono">
                    {filteredBalanceteRows.map((acc, idx) => {
                      const hasFicha = acc.is_analytical && analyticalCodesSet.has(acc.code);
                      const isSynthetic = !acc.is_analytical;
                      const grp = Number(acc.group) || Number(String(acc.classification || "").split(".")[0]) || 0;
                      const isEligibleGroup = grp === 1 || grp === 2;
                      const isZeroBalance = Math.round((Number(acc.final_balance) || 0) * 100) === 0;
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
                          <td className="py-2 px-3 text-center font-sans">
                            {isEligibleGroup ? (
                              <button
                                type="button"
                                onClick={() =>
                                  handleToggleAccountAnalytical(acc.code, acc.classification, !acc.is_analytical)
                                }
                                title={
                                  acc.is_analytical
                                    ? "Clique para marcar como Sintética e remover da criação de fichas"
                                    : isZeroBalance
                                    ? "Clique para marcar como Analítica (contas com saldo 0,00 não geram aba de ficha)"
                                    : "Clique para marcar como Analítica e criar Ficha de Conciliação"
                                }
                                className={`inline-flex items-center space-x-1 px-2.5 py-1 rounded-full text-[10px] font-bold border transition whitespace-nowrap ${
                                  hasFicha
                                    ? "bg-emerald-50 text-emerald-800 border-emerald-300 hover:bg-rose-50 hover:text-rose-700 hover:border-rose-300"
                                    : acc.is_analytical && isZeroBalance
                                    ? "bg-amber-50 text-amber-800 border-amber-200 hover:bg-slate-100 hover:text-slate-700"
                                    : "bg-slate-100 text-slate-600 border-slate-200 hover:bg-emerald-50 hover:text-emerald-700 hover:border-emerald-300"
                                }`}
                              >
                                <span>
                                  {hasFicha
                                    ? "Analítica • Com Ficha"
                                    : acc.is_analytical && isZeroBalance
                                    ? "Analítica • Saldo Zero"
                                    : "Sintética • Sem Ficha"}
                                </span>
                              </button>
                            ) : (
                              <span className="text-[10px] text-slate-400 font-semibold whitespace-nowrap">
                                Resultado (Gr. {grp})
                              </span>
                            )}
                          </td>
                          <td className="py-2 px-4 text-center font-sans">
                            {hasFicha ? (
                              <button
                                onClick={() => openAccountFicha(acc.code)}
                                className="inline-flex items-center space-x-1 px-2.5 py-1 rounded-lg bg-blue-50 text-blue-700 hover:bg-blue-100 text-[11px] font-bold transition whitespace-nowrap"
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
            <div className="bg-white rounded-2xl border border-slate-200 p-10 text-center text-xs text-slate-500 space-y-3">
              {accounts.length > 0 ? (
                <>
                  <p>
                    Nenhuma conta está marcada como <strong>Analítica (Com Ficha)</strong> no momento.
                  </p>
                  <button
                    type="button"
                    onClick={() => setSubTab("balancete")}
                    className="inline-flex items-center space-x-1.5 px-4 py-2 rounded-xl text-xs font-bold bg-blue-600 text-white hover:bg-blue-700 transition"
                  >
                    <span>Escolher contas na Aba Balancete</span>
                    <ArrowRight className="w-3.5 h-3.5" />
                  </button>
                </>
              ) : (
                <p>
                  Anexe um balancete na aba <strong>1. Painel e Resumo</strong> para gerar as fichas conta a conta.
                </p>
              )}
            </div>
          ) : (
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
              {/* Seletor compacto de contas para Mobile/Tablet (< lg) */}
              <div className="lg:hidden bg-white rounded-2xl border border-slate-200 p-3 shadow-sm">
                <label className="text-[11px] font-bold text-slate-500 uppercase tracking-wider block mb-1.5">
                  Selecionar Conta ({currentIndex + 1} de {analyticalAccounts.length})
                </label>
                <select
                  value={currentAccount.code}
                  onChange={(e) => setSelectedAccountCode(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg border border-slate-200 text-xs font-medium bg-slate-50"
                >
                  {analyticalAccounts.map((acc) => {
                    const m = getFichaMetrics(acc.code);
                    const hasDoc = (fichas[acc.code]?.documents?.length || 0) > 0;
                    const flag = m?.isReconciled ? "✓ " : hasDoc ? "📎 " : "• ";
                    return (
                      <option key={acc.code} value={acc.code}>
                        {flag}{acc.code} — {acc.classification} — {acc.description}
                      </option>
                    );
                  })}
                </select>
              </div>

              {/* Lista lateral das abas criadas (conta a conta — desktop) */}
              <div className="hidden lg:flex lg:col-span-3 bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden flex-col max-h-[720px]">
                <div className="p-3 border-b border-slate-200 bg-slate-50">
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-[11px] font-bold text-slate-700 uppercase tracking-wider flex items-center space-x-1.5">
                      <Layers className="w-3.5 h-3.5 text-blue-600" />
                      <span>Abas das Contas ({analyticalAccounts.length})</span>
                    </span>
                    <span className="text-[10px] font-mono font-bold text-emerald-700">
                      {summaryMetrics.percent}%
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
                  <button
                    type="button"
                    onClick={() => setSubTab("balancete")}
                    className="mt-2 w-full inline-flex items-center justify-center space-x-1 px-2.5 py-1 rounded-lg text-[10px] font-bold bg-white text-slate-600 border border-slate-200 hover:border-blue-300 hover:text-blue-700 transition"
                  >
                    <span>Gerenciar Analíticas / Sintéticas no Balancete</span>
                  </button>
                </div>

                <div className="overflow-y-auto divide-y divide-slate-100 flex-1">
                  {filteredSidebarAccounts.map((acc) => {
                    const isActive = acc.code === currentAccount.code;
                    const m = getFichaMetrics(acc.code);
                    const docCount = fichas[acc.code]?.documents?.length || 0;
                    return (
                      <div
                        key={acc.code}
                        onClick={() => setSelectedAccountCode(acc.code)}
                        role="button"
                        tabIndex={0}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            setSelectedAccountCode(acc.code);
                          }
                        }}
                        className={`group w-full text-left px-3 py-2.5 transition flex items-start justify-between gap-2 cursor-pointer ${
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
                            {fichas[acc.code]?.balance_changed && (
                              <span
                                className="px-1 py-0.5 rounded bg-amber-100 text-amber-800 text-[9px] font-bold shrink-0"
                                title="Saldo alterado na última atualização do balancete"
                              >
                                Alt.
                              </span>
                            )}
                            {fichas[acc.code]?.reviewed && (
                              <span
                                className="px-1 py-0.5 rounded bg-indigo-100 text-indigo-800 text-[9px] font-bold shrink-0"
                                title="Ficha marcada como Revisada"
                              >
                                Rev.
                              </span>
                            )}
                          </div>
                          <p className="text-[11px] font-medium text-slate-800 truncate mt-0.5" title={acc.description}>
                            {acc.description}
                          </p>
                        </div>
                        <div className="flex items-center space-x-1 shrink-0 mt-0.5">
                          {docCount > 0 && (
                            <span
                              className="inline-flex items-center text-[10px] font-bold text-blue-600"
                              title={`${docCount} objeto(s)/arquivo(s) anexado(s)`}
                            >
                              <Paperclip className="w-3 h-3" />
                            </span>
                          )}
                          <span
                            className={`w-2 h-2 rounded-full ${
                              m?.isReconciled
                                ? "bg-emerald-500"
                                : m?.isBalanced
                                ? "bg-amber-400"
                                : "bg-slate-300"
                            }`}
                            title={
                              m?.isReconciled
                                ? "Conta Conciliada"
                                : m?.isBalanced
                                ? "Saldo zerado — falta Doc. Suporte ou Observação"
                                : "Pendente de conciliação"
                            }
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Ficha Individual da Conta Selecionada */}
              <div className="lg:col-span-9 space-y-4">
                {/* Navegação rápida entre abas + retorno */}
                <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm flex flex-wrap items-center justify-between gap-3">
                  <div className="flex flex-wrap items-center gap-2">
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
                    <button
                      type="button"
                      onClick={() => handleToggleReviewed(currentAccount.code)}
                      title="Marcar ou desmarcar esta ficha como Revisada (limpa também o alerta de saldo alterado)"
                      className={`inline-flex items-center space-x-1 px-3 py-1.5 rounded-lg text-xs font-bold border transition ${
                        fichas[currentAccount.code]?.reviewed
                          ? "bg-indigo-600 text-white border-indigo-600 hover:bg-indigo-700"
                          : "bg-indigo-50 text-indigo-700 border-indigo-200 hover:bg-indigo-100"
                      }`}
                    >
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      <span>{fichas[currentAccount.code]?.reviewed ? "Revisada ✓" : "Marcar como Revisada"}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        handleToggleAccountAnalytical(
                          currentAccount.code,
                          currentAccount.classification,
                          false
                        )
                      }
                      title="Marcar esta conta como Sintética e removê-la da criação de fichas e da exportação Excel"
                      className="inline-flex items-center space-x-1 px-3 py-1.5 rounded-lg text-xs font-bold bg-rose-50 text-rose-700 border border-rose-200 hover:bg-rose-100 transition"
                    >
                      <X className="w-3.5 h-3.5" />
                      <span>Tirar das Fichas (Sintética)</span>
                    </button>
                  </div>

                  <div className="flex items-center space-x-2">
                    <button
                      onClick={() => currentIndex > 0 && setSelectedAccountCode(analyticalAccounts[currentIndex - 1].code)}
                      disabled={currentIndex <= 0}
                      title="Conta anterior (Alt + ←)"
                      className="inline-flex items-center space-x-1 px-3 py-1.5 rounded-lg text-xs font-bold border border-slate-200 text-slate-700 hover:bg-slate-50 disabled:opacity-40 transition"
                    >
                      <ArrowLeft className="w-3.5 h-3.5" />
                      <span>Anterior</span>
                    </button>
                    <span className="text-xs font-mono text-slate-500 px-1" title="Use Alt + ← ou Alt + → para navegar">
                      {currentIndex + 1} / {analyticalAccounts.length}
                    </span>
                    <button
                      onClick={() =>
                        currentIndex < analyticalAccounts.length - 1 &&
                        setSelectedAccountCode(analyticalAccounts[currentIndex + 1].code)
                      }
                      disabled={currentIndex >= analyticalAccounts.length - 1}
                      title="Próxima conta (Alt + →)"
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
                        {currentFicha.items.map((item) => {
                          const canRemove = currentFicha.items.length > 1;
                          return (
                            <tr key={item.id} className="hover:bg-slate-50/60">
                              <td className="py-2 px-4">
                                <input
                                  type="text"
                                  value={item.date}
                                  placeholder="dd/mm/aaaa"
                                  onChange={(e) =>
                                    handleUpdateItem(currentAccount.code, item.id, "date", e.target.value)
                                  }
                                  className="w-full px-2 py-1 rounded border border-slate-200 font-mono text-xs focus:outline-none focus:ring-2 focus:ring-blue-500"
                                />
                              </td>
                              <td className="py-2 px-4">
                                <input
                                  type="text"
                                  value={item.description}
                                  autoFocus={lastAddedItemId === item.id}
                                  placeholder="Digite o histórico do lançamento..."
                                  onFocus={() => {
                                    if (lastAddedItemId === item.id) setLastAddedItemId(null);
                                  }}
                                  onChange={(e) =>
                                    handleUpdateItem(currentAccount.code, item.id, "description", e.target.value)
                                  }
                                  className="w-full px-2.5 py-1 rounded border border-slate-200 text-slate-800 text-xs focus:outline-none focus:ring-2 focus:ring-blue-500"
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
                                  className="w-full px-2 py-1 rounded border border-slate-200 font-mono text-right text-xs focus:outline-none focus:ring-2 focus:ring-blue-500"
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
                                  className="w-full px-2 py-1 rounded border border-slate-200 font-mono text-right text-xs focus:outline-none focus:ring-2 focus:ring-blue-500"
                                />
                              </td>
                              <td className="py-2 px-3 text-center">
                                {canRemove ? (
                                  <button
                                    type="button"
                                    onClick={() => handleRemoveItem(currentAccount.code, item.id)}
                                    className="text-slate-400 hover:text-rose-600 transition p-1"
                                    title="Remover linha"
                                  >
                                    <Trash2 className="w-3.5 h-3.5 mx-auto" />
                                  </button>
                                ) : (
                                  <button
                                    type="button"
                                    onClick={() => handleAddItem(currentAccount.code)}
                                    className="text-blue-500 hover:text-blue-700 transition p-1"
                                    title="Incluir nova linha"
                                  >
                                    <Plus className="w-3.5 h-3.5 mx-auto" />
                                  </button>
                                )}
                              </td>
                            </tr>
                          );
                        })}
                        <tr>
                          <td colSpan={5} className="py-2 px-4 bg-slate-50/40">
                            <button
                              type="button"
                              onClick={() => handleAddItem(currentAccount.code)}
                              className="inline-flex items-center space-x-1.5 text-[11px] font-bold text-blue-600 hover:text-blue-800 transition"
                            >
                              <Plus className="w-3.5 h-3.5" />
                              <span>Incluir outra linha com histórico editável</span>
                            </button>
                          </td>
                        </tr>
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
                        <tr className={currentMetrics?.isBalanced ? "bg-emerald-50 text-emerald-900" : "bg-rose-50 text-rose-900"}>
                          <td colSpan={2} className="py-3 px-4 font-black">CONFERÊNCIA [FICHA] − [BALANCETE]</td>
                          <td className="py-3 px-4 text-right font-black text-sm">{fmtCurrency(currentMetrics?.diffDebit)}</td>
                          <td className="py-3 px-4 text-right font-black text-sm">{fmtCurrency(currentMetrics?.diffCredit)}</td>
                          <td></td>
                        </tr>
                      </tfoot>
                    </table>
                  </div>

                  {/* Documento suporte (Objeto / Arquivo) + Observações */}
                  <div className="p-5 border-t border-slate-200 space-y-4 bg-white">
                    <div className="space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <label className="text-xs font-black text-slate-800 uppercase tracking-wide flex items-center space-x-1.5">
                            <Paperclip className="w-3.5 h-3.5 text-blue-600" />
                            <span>Documento Suporte (Objeto / Arquivo)</span>
                            {(currentFicha.documents || []).length > 0 && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-100 text-emerald-800 normal-case">
                                Objeto Anexado: SIM ({currentFicha.documents.length})
                              </span>
                            )}
                          </label>
                          <p className="text-[11px] text-slate-500 mt-0.5">
                            Os arquivos anexados aqui são embutidos como <strong>Objeto clicável do Excel</strong> (ícone quadrado na área de Documento Suporte) e validam o STATUS automaticamente.
                          </p>
                        </div>

                        <label className="inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-xl text-xs font-bold bg-blue-600 text-white hover:bg-blue-700 transition cursor-pointer shadow-sm">
                          <Paperclip className="w-3.5 h-3.5" />
                          <span>Anexar Objeto / Arquivo</span>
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

                      {/* Área de arrastar/soltar + Prévia em quadrados estilo Objeto do Excel */}
                      <div
                        onDragOver={(e) => {
                          e.preventDefault();
                          setDragOverDoc(true);
                        }}
                        onDragLeave={() => setDragOverDoc(false)}
                        onDrop={(e) => {
                          e.preventDefault();
                          setDragOverDoc(false);
                          if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
                            handleAddDocuments(currentAccount.code, e.dataTransfer.files);
                          }
                        }}
                        className={`rounded-xl border-2 border-dashed p-4 transition ${
                          dragOverDoc
                            ? "border-blue-500 bg-blue-50/70"
                            : (currentFicha.documents || []).length > 0
                            ? "border-emerald-200 bg-amber-50/30"
                            : "border-slate-300 bg-slate-50/60"
                        }`}
                      >
                        {(currentFicha.documents || []).length === 0 ? (
                          <label className="flex flex-col items-center justify-center py-4 text-center cursor-pointer">
                            <div className="w-10 h-10 rounded-xl bg-white border border-slate-200 shadow-sm flex items-center justify-center text-blue-600 mb-2">
                              <Upload className="w-5 h-5" />
                            </div>
                            <span className="text-xs font-bold text-slate-700">
                              Arraste o PDF, Excel, imagem ou comprovante aqui — ou clique para selecionar
                            </span>
                            <span className="text-[11px] text-slate-400 mt-1">
                              Sem arquivo anexado ou referência, a <strong>observação abaixo é obrigatória</strong>.
                            </span>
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
                        ) : (
                          <div className="flex flex-wrap items-start gap-3">
                            {currentFicha.documents.map((doc) => {
                              const st = getDocVisualStyle(doc.name);
                              return (
                                <div
                                  key={doc.id}
                                  className="group relative w-36 bg-white border border-slate-300 rounded-lg p-2.5 shadow-sm hover:shadow-md hover:border-blue-400 transition flex flex-col items-center text-center"
                                  title={`${doc.name} (${formatFileSize(doc.size)}) — Embutido como Objeto no Excel`}
                                >
                                  {/* Ícone quadrado estilo Objeto do Excel */}
                                  <div
                                    className={`w-12 h-14 rounded-md border-2 ${st.borderClass} ${st.softBgClass} flex flex-col items-center justify-end pb-1.5 relative mb-2`}
                                  >
                                    <span className={`px-1.5 py-0.5 rounded text-[9px] font-black tracking-wider ${st.badgeClass}`}>
                                      {st.badge}
                                    </span>
                                  </div>

                                  <p className="text-[11px] font-semibold text-slate-800 break-all line-clamp-2 leading-tight w-full">
                                    {doc.name}
                                  </p>
                                  <span className="text-[10px] text-slate-400 font-mono mt-0.5">
                                    {formatFileSize(doc.size)}
                                  </span>

                                  {/* Ações: Abrir/Baixar e Remover */}
                                  <div className="mt-2 pt-1.5 border-t border-slate-100 w-full flex items-center justify-center space-x-2">
                                    <button
                                      type="button"
                                      onClick={() => handleOpenDocument(doc)}
                                      className="inline-flex items-center space-x-1 text-[10px] font-bold text-blue-600 hover:text-blue-800 transition"
                                      title="Visualizar ou baixar arquivo"
                                    >
                                      <Eye className="w-3 h-3" />
                                      <span>Abrir</span>
                                    </button>
                                    <span className="text-slate-200">|</span>
                                    <button
                                      type="button"
                                      onClick={() => handleRemoveDocument(currentAccount.code, doc.id)}
                                      className="inline-flex items-center space-x-1 text-[10px] font-bold text-slate-400 hover:text-rose-600 transition"
                                      title="Remover documento"
                                    >
                                      <Trash2 className="w-3 h-3" />
                                      <span>Excluir</span>
                                    </button>
                                  </div>
                                </div>
                              );
                            })}

                            {/* Card compacto "+" para anexar mais objetos */}
                            <label className="w-28 h-[152px] rounded-lg border-2 border-dashed border-slate-300 hover:border-blue-400 hover:bg-blue-50/40 transition flex flex-col items-center justify-center text-slate-500 hover:text-blue-700 cursor-pointer p-2 text-center">
                              <Plus className="w-5 h-5 mb-1" />
                              <span className="text-[11px] font-bold">Adicionar outro</span>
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
                        )}
                      </div>

                      {/* Referência / Link opcional (preenche C28 mesmo sem arquivo binário) */}
                      <div>
                        <label className="text-[11px] font-bold text-slate-600 block mb-1">
                          Nome / Link de Referência (opcional — exibido em C28 no Excel)
                        </label>
                        <input
                          type="text"
                          value={currentFicha.support_doc_note || ""}
                          onChange={(e) => handleUpdateSupportDocNote(currentAccount.code, e.target.value)}
                          placeholder="Ex: Extrato Itaú Dez/2026 ou link do SharePoint/Drive..."
                          className="w-full px-3 py-1.5 rounded-lg border border-slate-200 text-xs text-slate-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
                        />
                      </div>
                    </div>

                    <div>
                      <label className="text-xs font-black text-slate-700 uppercase tracking-wide">
                        Observações
                        {(currentFicha.documents || []).length === 0 && !(currentFicha.support_doc_note || "").trim() && (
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
