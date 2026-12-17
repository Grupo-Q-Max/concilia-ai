"use client";

import dynamic from "next/dynamic";
import React, { useState, useEffect, useRef } from "react";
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
  ChevronRight,
  Building2,
  ChevronDown,
  Layers,
  RotateCcw,
  X,
  Clock,
  CalendarPlus
} from "lucide-react";
import {
  BankReconciliationReport,
  ElyonProcessResult,
  AssociacoesProcessResult,
  convertBankPdfToExcel,
  convertBankPdfsBatchToExcel,
  runBankReconciliation,
  downloadBankReconciliationExcel,
  listBankReconciliations,
  getBankReconciliation,
  extendBankReconciliationRetention,
  deleteBankReconciliation,
  processElyonBankFiles,
  exportElyonExcel,
  processAssociacoesBankFiles,
  exportAssociacoesExcel,
  ScanReviewRequired,
  type ReviewedDocument,
} from "@/lib/api";
const PanelLoading = () => (
  <div role="status" aria-label="Carregando painel" className="space-y-3 p-4 animate-pulse">
    <div className="h-12 rounded-xl bg-slate-200/70" />
    <div className="h-44 rounded-xl bg-slate-100 border border-slate-200" />
    <span className="sr-only">Carregando painel…</span>
  </div>
);
const CondominioReconciliationPanel = dynamic(() => import("./CondominioReconciliationPanel"), { loading: PanelLoading });
const MariaDoBoloPanel = dynamic(() => import("./MariaDoBoloPanel"), { loading: PanelLoading });
const DocumentScanReview = dynamic(() => import("./DocumentScanReview"), { loading: PanelLoading });

interface CompanyAutomationItem {
  id: "ELYON" | "ASSOCIACOES_CONDOMINIO" | "CONDOMINIO" | "MARIA_DO_BOLO";
  name: string;
  shortName: string;
  badge: string;
  description: string;
}

const COMPANY_AUTOMATIONS: CompanyAutomationItem[] = [
  {
    id: "ELYON",
    name: "ELYON",
    shortName: "ELYON",
    badge: "Relatório + Conferência",
    description: "Consolida Pagos (-) e Recebidos (+) no Relatório, filtra por banco e confere com o Extrato.",
  },
  {
    id: "ASSOCIACOES_CONDOMINIO",
    name: "ASSOCIAÇÕES",
    shortName: "Associações",
    badge: "Consolidar + Transformar",
    description: "Consolida vários extratos Excel/CSV e transforma históricos em PAGAMENTO (-) e RECEBIMENTO (+).",
  },
  {
    id: "CONDOMINIO",
    name: "CONDOMÍNIO",
    shortName: "Condomínio",
    badge: "Consolidado × Extratos",
    description: "Cruza o Relatório Consolidado com os extratos de cada condomínio, separa por abas o que encontrou e aponta os ausentes.",
  },
  {
    id: "MARIA_DO_BOLO",
    name: "MARIA DO BOLO",
    shortName: "Maria do Bolo",
    badge: "PDF DTM → Excel + Conferência",
    description: "Converte o PDF DTM (Extrato de Movimentação) em DATA | HISTÓRICO | VALOR | SALDO e confere com o Extrato.",
  },
];

interface Props {
  initialReconciliationId?: string;
  activeJobId?: string;
  activeJobFilename?: string;
  activeJobCompanyName?: string;
}

const fmtMoney = (val: string | number) => {
  const n = Number(val || 0);
  return n.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
};

const BANK_FEE_YIELD_RE = /\b(?:TAR(?:IFA)?|TAR\/CUSTAS|CUSTAS|IOF|RENDIMENTO|REND\s+PAGO|APLIC\s+AUT|RES\s+APLIC|APL\s+APLIC|MANUTENCAO\s+CONTA|PACOTE\s+SERV|CESTA\s+DE\s+SERV|JUROS\s+S\/|ENCARGOS|ANUIDADE)\b/i;

const isBankFeeOrYieldHistory = (history: string) => {
  const norm = (history || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  return BANK_FEE_YIELD_RE.test(norm);
};

// Encontra subconjunto (2..8 itens do mesmo sinal) cuja soma em centavos bate exatamente com targetCents
const findSameSignSubsetSum = (
  targetCents: number,
  candidates: Array<{ idx: number; cents: number }>,
  maxItems = 8,
  maxNodes = 8000
): number[] | null => {
  if (targetCents === 0 || candidates.length < 2) return null;
  const targetAbs = Math.abs(targetCents);
  const sign = targetCents > 0 ? 1 : -1;
  const filteredAll = candidates
    .filter((c) => c.cents !== 0 && (c.cents > 0 ? 1 : -1) === sign && Math.abs(c.cents) < targetAbs)
    .map((c) => ({ idx: c.idx, abs: Math.abs(c.cents) }));
  if (filteredAll.length < 2) return null;
  if (filteredAll.reduce((acc, x) => acc + x.abs, 0) === targetAbs) {
    return filteredAll.map((x) => x.idx);
  }
  const filtered = filteredAll.sort((a, b) => b.abs - a.abs).slice(0, 40);
  const n = filtered.length;

  const suffix = new Array<number>(n + 1).fill(0);
  for (let i = n - 1; i >= 0; i--) suffix[i] = suffix[i + 1] + filtered[i].abs;
  if (suffix[0] < targetAbs) return null;

  let nodes = 0;
  const chosen: number[] = [];

  const dfs = (start: number, rem: number, depth: number): boolean => {
    if (rem === 0 && depth >= 2) return true;
    if (depth >= maxItems || start >= n || rem < 0) return false;
    if (rem > suffix[start]) return false;
    nodes++;
    if (nodes > maxNodes) return false;
    for (let i = start; i < n; i++) {
      const val = filtered[i].abs;
      if (val > rem) continue;
      if (rem > suffix[i]) break;
      chosen.push(filtered[i].idx);
      if (dfs(i + 1, rem - val, depth + 1)) return true;
      chosen.pop();
      if (nodes > maxNodes) return false;
    }
    return false;
  };

  return dfs(0, targetAbs, 0) ? [...chosen] : null;
};

// Pareia 1-para-1 e 1-para-N / N-para-1 (soma no mesmo dia) os lançamentos por valor em centavos
const renderDayDrilldown = (
  dateBr: string,
  extList: { history: string; amount: number }[],
  relList: { history: string; amount: number }[],
  rightTitle: string
) => {
  const extCents = extList.map((e) => Math.round(e.amount * 100));
  const relCents = relList.map((r) => Math.round(r.amount * 100));

  const relCentsPool = new Map<number, number[]>();
  relCents.forEach((c, idx) => {
    const arr = relCentsPool.get(c) || [];
    arr.push(idx);
    relCentsPool.set(c, arr);
  });

  const matchedExt = new Set<number>();
  const matchedRel = new Set<number>();
  const sumMatchedExt = new Set<number>();
  const sumMatchedRel = new Set<number>();

  // Passo 1: 1-para-1 exato
  extCents.forEach((c, eIdx) => {
    const arr = relCentsPool.get(c);
    if (arr && arr.length > 0) {
      const rIdx = arr.shift()!;
      matchedExt.add(eIdx);
      matchedRel.add(rIdx);
    }
  });

  // Passo 1.5: Se o total do dia já fechou (diferença = 0,00), todos os restantes do dia estão conciliados
  const sumExtDay = extCents.reduce((a, b) => a + b, 0);
  const sumRelDay = relCents.reduce((a, b) => a + b, 0);
  if (extList.length > 0 && relList.length > 0 && sumExtDay === sumRelDay) {
    extCents.forEach((_, idx) => {
      if (!matchedExt.has(idx)) {
        matchedExt.add(idx);
        sumMatchedExt.add(idx);
      }
    });
    relCents.forEach((_, idx) => {
      if (!matchedRel.has(idx)) {
        matchedRel.add(idx);
        sumMatchedRel.add(idx);
      }
    });
  }

  // Passo 1.6: Soma total de todos os itens restantes do mesmo sinal (ex.: 74 boletos positivos em dia com tarifa bancária)
  [1, -1].forEach((signVal) => {
    const remE: number[] = [];
    const remR: number[] = [];
    extCents.forEach((c, i) => { if (!matchedExt.has(i) && c * signVal > 0) remE.push(i); });
    relCents.forEach((c, j) => { if (!matchedRel.has(j) && c * signVal > 0) remR.push(j); });
    if (remE.length > 0 && remR.length > 0) {
      const sE = remE.reduce((a, i) => a + extCents[i], 0);
      const sR = remR.reduce((a, j) => a + relCents[j], 0);
      if (sE === sR) {
        remE.forEach((i) => { matchedExt.add(i); sumMatchedExt.add(i); });
        remR.forEach((j) => { matchedRel.add(j); sumMatchedRel.add(j); });
      }
    }
  });

  // Passo 2: 1 Extrato == soma de N Transformado/Relatório (mesmo dia e mesmo sinal)
  const remExtOrder = extCents
    .map((c, idx) => ({ idx, abs: Math.abs(c) }))
    .filter((x) => !matchedExt.has(x.idx))
    .sort((a, b) => b.abs - a.abs);

  remExtOrder.forEach(({ idx: eIdx }) => {
    const remRelCands: Array<{ idx: number; cents: number }> = [];
    relCents.forEach((c, rIdx) => {
      if (!matchedRel.has(rIdx)) remRelCands.push({ idx: rIdx, cents: c });
    });
    const subset = findSameSignSubsetSum(extCents[eIdx], remRelCands);
    if (subset) {
      matchedExt.add(eIdx);
      sumMatchedExt.add(eIdx);
      subset.forEach((rIdx) => {
        matchedRel.add(rIdx);
        sumMatchedRel.add(rIdx);
      });
    }
  });

  // Passo 3: soma de N Extrato == 1 Transformado/Relatório (mesmo dia e mesmo sinal)
  const remRelOrder = relCents
    .map((c, idx) => ({ idx, abs: Math.abs(c) }))
    .filter((x) => !matchedRel.has(x.idx))
    .sort((a, b) => b.abs - a.abs);

  remRelOrder.forEach(({ idx: rIdx }) => {
    const remExtCands: Array<{ idx: number; cents: number }> = [];
    extCents.forEach((c, eIdx) => {
      if (!matchedExt.has(eIdx)) remExtCands.push({ idx: eIdx, cents: c });
    });
    const subset = findSameSignSubsetSum(relCents[rIdx], remExtCands);
    if (subset) {
      matchedRel.add(rIdx);
      sumMatchedRel.add(rIdx);
      subset.forEach((eIdx) => {
        matchedExt.add(eIdx);
        sumMatchedExt.add(eIdx);
      });
    }
  });

  const extTagged = extList.map((e, idx) => ({
    ...e,
    matched: matchedExt.has(idx),
    bySum: sumMatchedExt.has(idx),
  }));

  const relTagged = relList.map((r, idx) => ({
    ...r,
    matched: matchedRel.has(idx),
    bySum: sumMatchedRel.has(idx),
  }));

  const extSorted = [...extTagged].sort((a, b) => Number(a.matched) - Number(b.matched));
  const relSorted = [...relTagged].sort((a, b) => Number(a.matched) - Number(b.matched));
  const extUnmatchedCount = extSorted.filter((x) => !x.matched).length;
  const relUnmatchedCount = relSorted.filter((x) => !x.matched).length;

  return (
    <tr className="bg-slate-50/90 font-sans">
      <td colSpan={5} className="p-4 border-t border-b border-slate-200">
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {/* Coluna Esquerda: Extrato Bancário */}
          <div className="rounded-xl border border-blue-200 bg-white overflow-hidden">
            <div className="px-3 py-2 bg-blue-50/80 border-b border-blue-200 flex items-center justify-between text-[11px] font-bold text-blue-900">
              <span>Extrato Bancário em {dateBr} ({extSorted.length})</span>
              {extUnmatchedCount > 0 && (
                <span className="rounded-full bg-rose-100 text-rose-800 px-2 py-0.5 text-[10px]">
                  {extUnmatchedCount} sem par
                </span>
              )}
            </div>
            {extSorted.length === 0 ? (
              <p className="p-3 text-[11px] text-slate-400 italic">Nenhum lançamento no extrato nesta data.</p>
            ) : (
              <div className="divide-y divide-slate-100 max-h-64 overflow-y-auto">
                {extSorted.map((it, idx) => (
                  <div
                    key={idx}
                    className={`px-3 py-2 flex items-center justify-between gap-2 text-[11px] ${it.matched ? "text-slate-600" : "bg-rose-50/80 text-slate-900 font-semibold"
                      }`}
                  >
                    <div className="min-w-0 flex items-center gap-1.5">
                      <span
                        className={`shrink-0 rounded px-1.5 py-0.5 text-[9px] font-bold ${it.matched
                          ? "bg-emerald-100 text-emerald-800"
                          : isBankFeeOrYieldHistory(it.history)
                            ? "bg-teal-600 text-white"
                            : "bg-rose-600 text-white"
                          }`}
                      >
                        {it.matched
                          ? (it.bySum ? "OK (Soma)" : "OK")
                          : isBankFeeOrYieldHistory(it.history)
                            ? "TARIFA / REND."
                            : "SEM PAR"}
                      </span>
                      <span className="truncate" title={it.history}>{it.history}</span>
                    </div>
                    <span
                      className={`shrink-0 font-mono font-bold ${it.amount < 0 ? "text-rose-700" : "text-emerald-700"
                        }`}
                    >
                      {fmtMoney(it.amount)}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Coluna Direita: Relatório / Transformado */}
          <div className="rounded-xl border border-indigo-200 bg-white overflow-hidden">
            <div className="px-3 py-2 bg-indigo-50/80 border-b border-indigo-200 flex items-center justify-between text-[11px] font-bold text-indigo-900">
              <span>{rightTitle} em {dateBr} ({relSorted.length})</span>
              {relUnmatchedCount > 0 && (
                <span className="rounded-full bg-amber-100 text-amber-800 px-2 py-0.5 text-[10px]">
                  {relUnmatchedCount} sem par
                </span>
              )}
            </div>
            {relSorted.length === 0 ? (
              <p className="p-3 text-[11px] text-slate-400 italic">Nenhum lançamento no {rightTitle.toLowerCase()} nesta data.</p>
            ) : (
              <div className="divide-y divide-slate-100 max-h-64 overflow-y-auto">
                {relSorted.map((it, idx) => (
                  <div
                    key={idx}
                    className={`px-3 py-2 flex items-center justify-between gap-2 text-[11px] ${it.matched ? "text-slate-600" : "bg-amber-50/80 text-slate-900 font-semibold"
                      }`}
                  >
                    <div className="min-w-0 flex items-center gap-1.5">
                      <span
                        className={`shrink-0 rounded px-1.5 py-0.5 text-[9px] font-bold ${it.matched ? "bg-emerald-100 text-emerald-800" : "bg-amber-600 text-white"
                          }`}
                      >
                        {it.matched ? (it.bySum ? "OK (Soma)" : "OK") : "SEM PAR"}
                      </span>
                      <span className="truncate" title={it.history}>{it.history}</span>
                    </div>
                    <span
                      className={`shrink-0 font-mono font-bold ${it.amount < 0 ? "text-rose-700" : "text-emerald-700"
                        }`}
                    >
                      {fmtMoney(it.amount)}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </td>
    </tr>
  );
};

export default function BankReconciliationView({
  initialReconciliationId,
  activeJobId,
  activeJobFilename,
  activeJobCompanyName
}: Props) {
  const [tab, setTab] = useState<"reconcile" | "convert" | "history" | "company">("reconcile");
  const [selectedCompany, setSelectedCompany] = useState<CompanyAutomationItem["id"]>("ELYON");
  const [companiesMenuOpen, setCompaniesMenuOpen] = useState(false);
  const companiesMenuRef = useRef<HTMLDivElement>(null);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");
  const [dragZone, setDragZone] = useState<string | null>(null);

  const makeDropProps = (zone: string, onFile: (file: File) => void) => ({
    onDragOver: (e: React.DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      if (dragZone !== zone) setDragZone(zone);
    },
    onDragLeave: (e: React.DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      if (dragZone === zone) setDragZone(null);
    },
    onDrop: (e: React.DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      setDragZone(null);
      const dropped = e.dataTransfer.files?.[0];
      if (dropped) onFile(dropped);
    },
  });

  // ELYON specialized state
  const [elyonInputMode, setElyonInputMode] = useState<"workbook" | "separate">("workbook");
  const [elyonWorkbookFile, setElyonWorkbookFile] = useState<File | null>(null);
  const [elyonPagosFile, setElyonPagosFile] = useState<File | null>(null);
  const [elyonRecebidosFile, setElyonRecebidosFile] = useState<File | null>(null);
  const [elyonExtratoFiles, setElyonExtratoFiles] = useState<File[]>([]);
  const [elyonBusy, setElyonBusy] = useState(false);
  const [elyonExportBusy, setElyonExportBusy] = useState(false);
  const [elyonResult, setElyonResult] = useState<ElyonProcessResult | null>(null);
  const [elyonSubTab, setElyonSubTab] = useState<"conferencia" | "relatorio">("conferencia");
  const [elyonOnlyDiff, setElyonOnlyDiff] = useState(false);
  const [elyonExpandedDate, setElyonExpandedDate] = useState<string | null>(null);
  const [elyonOriginFilter, setElyonOriginFilter] = useState<"ALL" | "PAGO" | "RECEBIDO">("ALL");
  const [elyonSearch, setElyonSearch] = useState("");

  // ASSOCIAÇÕES E CONDOMÍNIO specialized state
  const [assocFiles, setAssocFiles] = useState<File[]>([]);
  const [assocExtratoFiles, setAssocExtratoFiles] = useState<File[]>([]);
  const [assocDragOver, setAssocDragOver] = useState(false);
  const [assocBusy, setAssocBusy] = useState(false);
  const [assocExportBusy, setAssocExportBusy] = useState(false);
  const [assocResult, setAssocResult] = useState<AssociacoesProcessResult | null>(null);
  const [assocSubTab, setAssocSubTab] = useState<"conferencia" | "transformado" | "consolidado">("transformado");
  const [assocOnlyDiff, setAssocOnlyDiff] = useState(false);
  const [assocExpandedDate, setAssocExpandedDate] = useState<string | null>(null);
  const [assocOriginFilter, setAssocOriginFilter] = useState<"ALL" | "RECEBIMENTO" | "PAGAMENTO">("ALL");
  const [assocSearch, setAssocSearch] = useState("");
  const assocFileInputRef = useRef<HTMLInputElement>(null);

  // Close Empresas dropdown on outside click
  useEffect(() => {
    if (!companiesMenuOpen) return;
    const handleClickOutside = (ev: MouseEvent) => {
      if (companiesMenuRef.current && !companiesMenuRef.current.contains(ev.target as Node)) {
        setCompaniesMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, [companiesMenuOpen]);

  // Reconcile state
  const [statementFile, setStatementFile] = useState<File | null>(null);
  const [scanPrompt, setScanPrompt] = useState<ScanReviewRequired | null>(null);
  const [reviewedScan, setReviewedScan] = useState<ReviewedDocument | undefined>();
  const [useCurrentJob, setUseCurrentJob] = useState<boolean>(!!activeJobId);
  const [ledgerFile, setLedgerFile] = useState<File | null>(null);
  const [accountCode, setAccountCode] = useState("1.1.1.02.000003 – Banco Itaú Unibanco");
  const [companyName, setCompanyName] = useState(activeJobCompanyName || "");
  const [groupLedgerEntries, setGroupLedgerEntries] = useState(false);
  const [report, setReport] = useState<BankReconciliationReport | null>(null);

  // Convert state
  const [convertFiles, setConvertFiles] = useState<File[]>([]);
  const [convertBusy, setConvertBusy] = useState(false);

  // History state (3-day retention + extendable)
  const [historyList, setHistoryList] = useState<any[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [activeHistoryId, setActiveHistoryId] = useState<string>("");
  const [extendingHistory, setExtendingHistory] = useState(false);
  const [deletingHistory, setDeletingHistory] = useState(false);

  // Movements filter & search
  const [searchMov, setSearchMov] = useState("");
  const [filterRes, setFilterRes] = useState<"ALL" | "OK" | "OK*" | "PENDENTE">("ALL");

  useEffect(() => {
    void loadHistory();
  }, []);

  useEffect(() => {
    if (tab === "history") {
      void loadHistory();
    }
  }, [tab]);

  const formatExpiryFull = (iso?: string): string => {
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
  };

  const formatRemainingShort = (item: { days_remaining?: number; hours_remaining?: number }): string => {
    const hrs = Math.max(0, Number(item?.hours_remaining) || 0);
    const days = Math.max(0, Number(item?.days_remaining) || 0);
    if (hrs <= 0) return "Expira em breve";
    if (days >= 1) return `Expira em ${days}d (${Math.round(hrs)}h)`;
    return `Expira em ${Math.max(1, Math.round(hrs))}h`;
  };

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

  const handleSelectSavedBankRec = async (id: string) => {
    setActiveHistoryId(id);
    if (!id) {
      setReport(null);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const data = await getBankReconciliation(id);
      setReport(data);
      setTab("reconcile");
    } catch (err: any) {
      setError(err?.message || "Erro ao carregar conciliação salva.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (initialReconciliationId) void handleSelectSavedBankRec(initialReconciliationId);
  }, [initialReconciliationId]);

  const handleExtendSelectedBankRec = async (days: number = 3) => {
    if (!activeHistoryId) return;
    setExtendingHistory(true);
    setError("");
    try {
      const updated = await extendBankReconciliationRetention(activeHistoryId, days);
      setHistoryList((prev) => prev.map((h) => (h.id === activeHistoryId ? { ...h, ...updated } : h)));
      setSuccessMsg(
        `Prazo prorrogado em +${updated.extended_days || days} dias! Conciliação salva até ${formatExpiryFull(updated.expires_at)}.`
      );
    } catch (err: any) {
      setError(err?.message || "Erro ao prorrogar o prazo da conciliação bancária.");
    } finally {
      setExtendingHistory(false);
    }
  };

  const handleDeleteSelectedBankRec = async () => {
    if (!activeHistoryId) return;
    if (!window.confirm("Tem certeza que deseja excluir esta conciliação bancária salva?")) return;
    setDeletingHistory(true);
    setError("");
    try {
      await deleteBankReconciliation(activeHistoryId);
      setHistoryList((prev) => prev.filter((h) => h.id !== activeHistoryId));
      setActiveHistoryId("");
      setReport(null);
      setSuccessMsg("Conciliação bancária excluída com sucesso.");
    } catch (err: any) {
      setError(err?.message || "Erro ao excluir conciliação bancária.");
    } finally {
      setDeletingHistory(false);
    }
  };

  const activeSavedBankRec = historyList.find((h) => h.id === activeHistoryId) || null;

  const selectStatement = (file: File | null) => {
    if (loading) return;
    setStatementFile(file);
    setScanPrompt(null);
    setReviewedScan(undefined);
  };

  const reconcileStatement = async (scanReview?: ReviewedDocument) => {
    if (!statementFile) {
      setError("Selecione um extrato bancário em PDF, Excel, CSV ou imagem.");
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
        groupLedgerEntries,
        scanReview,
        companyName: companyName || activeJobCompanyName || "EMPRESA"
      });
      setReport(res);
      const savedId = (res as any)?.id || (res as any)?.reconcile_id;
      if (savedId) {
        setActiveHistoryId(String(savedId));
      }
      void loadHistory();
      setSuccessMsg("Conferência bancária concluída com sucesso! Salva automaticamente por 3 dias.");
    } catch (err: any) {
      if (err instanceof ScanReviewRequired) setScanPrompt(err);
      else setError(err.message || "Erro ao processar conciliação bancária.");
    } finally {
      setLoading(false);
    }
  };

  const handleAddConvertFiles = (incoming: FileList | File[]) => {
    const arr = Array.from(incoming || []);
    if (arr.length === 0) return;
    setConvertFiles((prev) => {
      const keys = new Set(prev.map((f) => `${f.name}_${f.size}_${f.lastModified}`));
      const fresh = arr.filter((f) => !keys.has(`${f.name}_${f.size}_${f.lastModified}`));
      return [...prev, ...fresh];
    });
  };

  const handleConvertPdf = async () => {
    if (convertFiles.length === 0) {
      setError("Selecione ou arraste um ou mais extratos bancários em PDF.");
      return;
    }
    setConvertBusy(true);
    setError("");
    setSuccessMsg("");
    try {
      const isBatch = convertFiles.length > 1;
      const blob = isBatch
        ? await convertBankPdfsBatchToExcel(convertFiles)
        : await convertBankPdfToExcel(convertFiles[0]);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      if (isBatch) {
        a.download = `Extratos_Convertidos_Lote_${convertFiles.length}_arquivos.xlsx`;
      } else {
        const base = convertFiles[0].name.replace(/\.[^/.]+$/, "");
        a.download = `Extrato_${base}_Estruturado.xlsx`;
      }
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
      setSuccessMsg(
        isBatch
          ? `${convertFiles.length} extratos convertidos em lote para Excel (aba Resumo + 1 aba por arquivo)!`
          : "Extrato bancário convertido para Excel com sucesso!"
      );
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

  const runElyonWithBank = async (
    bankFilter?: string | null,
    extratosOverride?: File[]
  ) => {
    setError("");
    setSuccessMsg("");

    const activeExtratos = extratosOverride !== undefined ? extratosOverride : elyonExtratoFiles;

    if (elyonInputMode === "workbook" && !elyonWorkbookFile) {
      setError("Selecione a planilha ELYON (.xlsm, .xlsx ou .xls) com as abas Pagos, Recebidos e Extrato.");
      return;
    }
    if (elyonInputMode === "separate" && !elyonPagosFile && !elyonRecebidosFile) {
      setError("Selecione pelo menos um arquivo (Pagos ou Recebidos) para iniciar.");
      return;
    }

    setElyonBusy(true);
    try {
      const res = await processElyonBankFiles(
        elyonInputMode === "workbook"
          ? { workbookFile: elyonWorkbookFile, bankFilter: bankFilter || undefined }
          : {
            pagosFile: elyonPagosFile,
            recebidosFile: elyonRecebidosFile,
            extratoFiles: activeExtratos,
            bankFilter: bankFilter || undefined,
          }
      );
      setElyonResult(res);
      setElyonSubTab(activeExtratos.length > 0 || elyonInputMode === "workbook" ? "conferencia" : "relatorio");

      if (res.needs_bank_selection && (res.available_banks?.length || 0) > 1) {
        setSuccessMsg(
          `Encontramos ${res.available_banks?.length} bancos diferentes nos arquivos. Selecione abaixo o banco desejado para anexar o extrato correspondente.`
        );
      } else {
        const bankLabel =
          res.selected_bank && res.selected_bank !== "ALL"
            ? ` (${res.selected_bank})`
            : res.selected_bank === "ALL"
              ? " (Todos os bancos)"
              : "";
        if (activeExtratos.length > 0 && res.summary.count_extrato === 0) {
          setError(
            `Os extratos enviados (${activeExtratos.map((f) => f.name).join(", ")}) foram lidos, mas nenhum lançamento com data e valor foi reconhecido. Verifique se os arquivos possuem colunas de Data e Valor (ou Crédito/Débito).`
          );
        } else if (activeExtratos.length > 0) {
          setSuccessMsg(
            `Conferência ELYON${bankLabel} atualizada com ${activeExtratos.length} extrato(s) (${activeExtratos.map((f) => f.name).join(", ")})! ${res.summary.count_extrato} lançamento(s) lido(s) do extrato e ${res.summary.count_relatorio} no relatório.`
          );
        } else {
          setSuccessMsg(
            `Relatório ELYON${bankLabel} carregado (${res.summary.count_recebidos} recebidos e ${res.summary.count_pagos} pagos). Agora anexe um ou mais Extratos deste banco abaixo para fazer a conferência dia a dia.`
          );
        }
      }
    } catch (err: any) {
      setError(err?.message || "Erro ao executar rotina ELYON.");
    } finally {
      setElyonBusy(false);
    }
  };

  const handleProcessElyon = async (e: React.FormEvent) => {
    e.preventDefault();
    setElyonExtratoFiles([]);
    await runElyonWithBank(null, []);
  };

  const handleSelectElyonBank = async (bankName: string) => {
    // Ao escolher ou trocar de banco, limpa os extratos anteriores para evitar cruzar extratos de bancos diferentes
    setElyonExtratoFiles([]);
    await runElyonWithBank(bankName, []);
  };

  const handleAddElyonExtratos = async (incoming: File[]) => {
    if (!incoming.length) return;
    const seen = new Set(elyonExtratoFiles.map((f) => `${f.name}:${f.size}`));
    const merged = [...elyonExtratoFiles];
    incoming.forEach((f) => {
      const key = `${f.name}:${f.size}`;
      if (!seen.has(key)) {
        seen.add(key);
        merged.push(f);
      }
    });
    setElyonExtratoFiles(merged);
    if (!elyonResult || elyonResult.needs_bank_selection) return;
    await runElyonWithBank(elyonResult.selected_bank || "ALL", merged);
  };

  const handleRemoveElyonExtrato = async (index: number) => {
    const next = elyonExtratoFiles.filter((_, i) => i !== index);
    setElyonExtratoFiles(next);
    if (!elyonResult || elyonResult.needs_bank_selection) return;
    await runElyonWithBank(elyonResult.selected_bank || "ALL", next);
  };

  const handleClearElyonExtratos = async () => {
    setElyonExtratoFiles([]);
    if (!elyonResult || elyonResult.needs_bank_selection) return;
    await runElyonWithBank(elyonResult.selected_bank || "ALL", []);
  };

  const handleExportElyonExcel = async (onlyDivergences = false) => {
    if (!elyonResult) return;
    setElyonExportBusy(true);
    setError("");
    try {
      const blob = await exportElyonExcel(elyonResult, onlyDivergences);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const bankSlug =
        elyonResult.selected_bank && elyonResult.selected_bank !== "ALL"
          ? "_" + elyonResult.selected_bank.replace(/[^a-zA-Z0-9_-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 35)
          : "";
      a.download = onlyDivergences
        ? `ELYON${bankSlug}_Divergencias.xlsx`
        : `ELYON${bankSlug}_Relatorio_Conferencia.xlsx`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
      setSuccessMsg(
        onlyDivergences
          ? "Planilha enxuta de Divergências + Tarifas/Rendimentos baixada com sucesso!"
          : "Planilha Excel ELYON (Conferencia + Relatório) baixada com sucesso!"
      );
    } catch (err: any) {
      setError(err?.message || "Erro ao exportar planilha ELYON.");
    } finally {
      setElyonExportBusy(false);
    }
  };

  const handleClearElyon = () => {
    setElyonResult(null);
    setElyonWorkbookFile(null);
    setElyonPagosFile(null);
    setElyonRecebidosFile(null);
    setElyonExtratoFiles([]);
    setElyonSearch("");
    setElyonOnlyDiff(false);
    setElyonOriginFilter("ALL");
    setError("");
    setSuccessMsg("");
  };

  const cloneFileToMemory = async (file: File): Promise<File> => {
    try {
      const buffer = await file.arrayBuffer();
      return new File([buffer], file.name, {
        type: file.type,
        lastModified: file.lastModified,
      });
    } catch {
      return file;
    }
  };

  const handleAddAssocFiles = async (incoming: FileList | File[]) => {
    const arr = Array.from(incoming || []);
    if (arr.length === 0) return;
    const snapshots = await Promise.all(arr.map(cloneFileToMemory));
    setAssocFiles((prev) => {
      const existingKeys = new Set(prev.map((f) => `${f.name}_${f.size}_${f.lastModified}`));
      const fresh = snapshots.filter((f) => !existingKeys.has(`${f.name}_${f.size}_${f.lastModified}`));
      return [...prev, ...fresh];
    });
  };

  const handleRemoveAssocFile = (index: number) => {
    setAssocFiles((prev) => prev.filter((_, i) => i !== index));
  };

  const runAssocProcess = async (extratosOverride?: File[]): Promise<boolean> => {
    setError("");
    setSuccessMsg("");
    if (assocFiles.length === 0) {
      setError("Selecione ou arraste um ou mais arquivos de extrato (.xlsx, .xls, .xlsm ou .csv).");
      return false;
    }

    const activeExtratos = extratosOverride !== undefined ? extratosOverride : assocExtratoFiles;
    setAssocBusy(true);
    try {
      const res = await processAssociacoesBankFiles(assocFiles, activeExtratos);
      setAssocResult(res);
      setAssocSubTab(activeExtratos.length > 0 ? "conferencia" : "transformado");
      if (activeExtratos.length > 0 && (res.summary.count_extrato || 0) === 0) {
        setError(
          `Os extratos enviados (${activeExtratos.map((f) => f.name).join(", ")}) foram lidos, mas nenhum lançamento com data e valor foi reconhecido. Verifique os arquivos enviados.`
        );
      } else if (activeExtratos.length > 0) {
        setSuccessMsg(
          `Conferência atualizada com ${activeExtratos.length} extrato(s) (${activeExtratos.map((f) => f.name).join(", ")})! ${res.summary.count_extrato} lançamento(s) lido(s) em ${res.summary.days_total || 0} data(s).`
        );
      } else {
        setSuccessMsg(
          `Consolidação e transformação concluídas! ${res.summary.files_count} arquivo(s) processado(s) com ${res.summary.count_total} lançamento(s) (${res.summary.count_recebimentos} recebimentos e ${res.summary.count_pagamentos} pagamentos). Agora você pode anexar um ou mais Extratos Bancários abaixo para conferência dia a dia.`
        );
      }
      return true;
    } catch (err: any) {
      setError(err?.message || "Erro ao consolidar e transformar extratos.");
      return false;
    } finally {
      setAssocBusy(false);
    }
  };

  const handleProcessAssoc = async (e: React.FormEvent) => {
    e.preventDefault();
    setAssocExtratoFiles([]);
    await runAssocProcess([]);
  };

  const handleAddAssocExtratos = async (incoming: File[]) => {
    if (!incoming.length) return;
    const snapshots = await Promise.all(incoming.map(cloneFileToMemory));
    const seen = new Set(assocExtratoFiles.map((f) => `${f.name}:${f.size}`));
    const fresh: File[] = [];
    snapshots.forEach((f) => {
      const key = `${f.name}:${f.size}`;
      if (!seen.has(key)) {
        seen.add(key);
        fresh.push(f);
      }
    });
    if (!fresh.length) return;

    // When multiple PDFs are added at once, process them progressively one by one so each
    // request stays well below Azure's 230s HTTP timeout (previous PDFs hit the SHA-256 OCR cache).
    const hasMultiplePdfs = fresh.filter((f) => f.name.toLowerCase().endsWith(".pdf")).length > 1;
    if (hasMultiplePdfs) {
      let current = [...assocExtratoFiles];
      for (const nextFile of fresh) {
        const candidate = [...current, nextFile];
        const ok = await runAssocProcess(candidate);
        if (!ok) break;
        current = candidate;
        setAssocExtratoFiles(current);
      }
      return;
    }

    const merged = [...assocExtratoFiles, ...fresh];
    const ok = await runAssocProcess(merged);
    if (ok) {
      setAssocExtratoFiles(merged);
    }
  };

  const handleRemoveAssocExtrato = async (index: number) => {
    const next = assocExtratoFiles.filter((_, i) => i !== index);
    const ok = await runAssocProcess(next);
    if (ok) {
      setAssocExtratoFiles(next);
    }
  };

  const handleClearAssocExtratos = async () => {
    const ok = await runAssocProcess([]);
    if (ok) {
      setAssocExtratoFiles([]);
    }
  };

  const handleExportAssocExcel = async (onlyDivergences = false) => {
    if (!assocResult) return;
    setAssocExportBusy(true);
    setError("");
    try {
      const blob = await exportAssociacoesExcel(assocResult, onlyDivergences);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = onlyDivergences
        ? "Associacoes_Divergencias.xlsx"
        : assocResult.has_extrato
          ? "Associacoes_Condominio_Conferencia_Transformado.xlsx"
          : "Associacoes_Condominio_Transformado.xlsx";
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
      setSuccessMsg(
        onlyDivergences
          ? "Planilha enxuta de Divergências + Tarifas/Rendimentos baixada com sucesso!"
          : assocResult.has_extrato
            ? "Planilha Excel (Conferencia + Transformado + Consolidado) baixada com sucesso!"
            : "Planilha Excel (Transformado + Consolidado) baixada com sucesso!"
      );
    } catch (err: any) {
      setError(err?.message || "Erro ao exportar planilha de Associações e Condomínio.");
    } finally {
      setAssocExportBusy(false);
    }
  };

  const handleClearAssoc = () => {
    setAssocResult(null);
    setAssocFiles([]);
    setAssocExtratoFiles([]);
    setAssocOnlyDiff(false);
    setAssocSearch("");
    setAssocOriginFilter("ALL");
    setError("");
    setSuccessMsg("");
    if (assocFileInputRef.current) assocFileInputRef.current.value = "";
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
      {/* BARRA DE CONCILIAÇÕES BANCÁRIAS SALVAS (RETENÇÃO DE 3 DIAS + PRORROGAÇÃO) */}
      <div className="bg-white rounded-2xl border border-slate-200 px-4 py-3 shadow-sm flex flex-wrap items-center gap-2.5">
        <label
          htmlFor="bank-rec-selector"
          className="text-xs font-bold text-slate-700 whitespace-nowrap flex items-center space-x-1.5"
        >
          <Clock className="w-3.5 h-3.5 text-blue-600 shrink-0" />
          <span>Arquivo selecionado</span>
        </label>

        <select
          id="bank-rec-selector"
          value={activeHistoryId}
          disabled={loading || loadingHistory || deletingHistory}
          onChange={(e) => void handleSelectSavedBankRec(e.target.value)}
          className="flex-1 min-w-[220px] max-w-2xl border border-slate-300 rounded-lg px-3 py-1.5 text-xs sm:text-sm bg-slate-50 text-slate-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
        >
          <option value="">
            {loadingHistory
              ? "Carregando conciliações salvas..."
              : historyList.length === 0
                ? "Nenhuma conciliação salva (retidas automaticamente por 3 dias)"
                : "+ Nova conciliação (anexar outro extrato/razão)"}
          </option>
          {historyList.map((h) => (
            <option key={h.id} value={h.id}>
              {h.company_name || "Empresa"} — {h.statement_filename || "Extrato"} ({h.bank_name || "Banco"}) •{" "}
              {h.created_at ? new Date(h.created_at).toLocaleString("pt-BR") : ""} • {formatRemainingShort(h)}
            </option>
          ))}
        </select>

        <span className="text-xs text-slate-500 whitespace-nowrap">
          {historyList.length} arquivo(s)
        </span>

        {activeSavedBankRec && (
          <span
            title={`Salvo até ${formatExpiryFull(activeSavedBankRec.expires_at)}${(activeSavedBankRec.extensions_count || 0) > 0
              ? ` • Prorrogado ${activeSavedBankRec.extensions_count}x`
              : ""
              }`}
            className={`inline-flex items-center space-x-1 px-2.5 py-1 rounded-full text-[11px] font-bold whitespace-nowrap ${(activeSavedBankRec.hours_remaining ?? 72) <= 24
              ? "bg-amber-100 text-amber-800 border border-amber-300"
              : "bg-blue-50 text-blue-700 border border-blue-200"
              }`}
          >
            <Clock className="w-3 h-3 shrink-0" />
            <span>{formatRemainingShort(activeSavedBankRec)}</span>
          </span>
        )}

        <div className="flex items-center gap-2 ml-auto">
          <button
            type="button"
            disabled={!activeHistoryId || extendingHistory || loading || deletingHistory}
            onClick={() => void handleExtendSelectedBankRec(3)}
            title={
              activeSavedBankRec
                ? `Expira em ${formatExpiryFull(activeSavedBankRec.expires_at)}. Clique para prorrogar +3 dias.`
                : "Selecione uma conciliação salva para prorrogar o prazo"
            }
            className="inline-flex items-center space-x-1.5 border border-indigo-200 bg-indigo-50 text-indigo-700 hover:bg-indigo-100 rounded-lg px-3 py-1.5 text-xs font-bold disabled:opacity-40 whitespace-nowrap transition"
          >
            {extendingHistory ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
            ) : (
              <CalendarPlus className="w-3.5 h-3.5 shrink-0" />
            )}
            <span>Prorrogar prazo (+3 dias)</span>
          </button>

          <button
            type="button"
            disabled={!activeHistoryId || deletingHistory || loading}
            onClick={() => void handleDeleteSelectedBankRec()}
            className="border border-red-200 text-red-700 hover:bg-red-50 rounded-lg px-3 py-1.5 text-xs font-semibold disabled:opacity-40 whitespace-nowrap transition"
          >
            {deletingHistory ? "Excluindo..." : "Excluir selecionado"}
          </button>
        </div>
      </div>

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
          <div className="flex flex-wrap items-center gap-1 rounded-xl bg-white/10 p-1 backdrop-blur-xs">
            <button
              onClick={() => { setTab("reconcile"); setCompaniesMenuOpen(false); setError(""); }}
              className={`flex items-center gap-2 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${tab === "reconcile" ? "bg-white text-blue-900 shadow-sm" : "text-blue-100 hover:text-white"
                }`}
            >
              <ShieldCheck className="h-4 w-4" />
              <span>Conferir Extrato x Razão</span>
            </button>
            <button
              onClick={() => { setTab("convert"); setCompaniesMenuOpen(false); setError(""); }}
              className={`flex items-center gap-2 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${tab === "convert" ? "bg-white text-blue-900 shadow-sm" : "text-blue-100 hover:text-white"
                }`}
            >
              <FileSpreadsheet className="h-4 w-4" />
              <span>Converter PDF em Excel</span>
            </button>
            <button
              onClick={() => { setTab("history"); setCompaniesMenuOpen(false); setError(""); }}
              className={`flex items-center gap-2 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${tab === "history" ? "bg-white text-blue-900 shadow-sm" : "text-blue-100 hover:text-white"
                }`}
            >
              <FileText className="h-4 w-4" />
              <span>Histórico</span>
            </button>

            {/* Menu Empresas (planilhas/rotinas específicas por empresa) */}
            <div className="relative" ref={companiesMenuRef}>
              <button
                type="button"
                onClick={() => setCompaniesMenuOpen((open) => !open)}
                className={`flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${tab === "company"
                  ? "bg-white text-blue-900 shadow-sm"
                  : "text-blue-100 hover:text-white"
                  }`}
              >
                <Building2 className="h-4 w-4" />
                <span>
                  {tab === "company"
                    ? `Empresas: ${COMPANY_AUTOMATIONS.find((c) => c.id === selectedCompany)?.shortName || selectedCompany}`
                    : "Empresas"}
                </span>
                <ChevronDown className={`h-3.5 w-3.5 transition-transform ${companiesMenuOpen ? "rotate-180" : ""}`} />
              </button>

              {companiesMenuOpen && (
                <div className="absolute right-0 mt-2 w-72 rounded-xl border border-slate-200 bg-white p-1.5 text-slate-800 shadow-xl z-40">
                  <div className="px-2.5 py-1.5 border-b border-slate-100">
                    <p className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                      Rotinas Específicas por Empresa
                    </p>
                  </div>
                  <div className="py-1 space-y-0.5">
                    {COMPANY_AUTOMATIONS.map((comp) => {
                      const isActive = tab === "company" && selectedCompany === comp.id;
                      return (
                        <button
                          key={comp.id}
                          type="button"
                          onClick={() => {
                            setSelectedCompany(comp.id);
                            setTab("company");
                            setCompaniesMenuOpen(false);
                            setError("");
                          }}
                          className={`w-full text-left rounded-lg px-3 py-2 transition ${isActive
                            ? "bg-blue-50 text-blue-900"
                            : "hover:bg-slate-50 text-slate-700"
                            }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-xs font-black tracking-tight">{comp.name}</span>
                            <span className="rounded-full bg-indigo-100 px-2 py-0.5 text-[10px] font-bold text-indigo-800">
                              {comp.badge}
                            </span>
                          </div>
                          <p className="mt-0.5 text-[11px] text-slate-500 leading-snug">
                            {comp.description}
                          </p>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>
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
          {scanPrompt && statementFile && (
            <DocumentScanReview
              file={statementFile}
              review={scanPrompt.review}
              balanceCheck={scanPrompt.balanceCheck}
              onCancel={() => setScanPrompt(null)}
              onApply={(review) => {
                setScanPrompt(null);
                setReviewedScan(review);
                void reconcileStatement(review);
              }}
            />
          )}
          {/* Upload Card */}
          <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs">
            <h3 className="mb-4 text-sm font-bold text-slate-800">
              Configurar Conferência Bancária
            </h3>
            <form onSubmit={(event) => {
              event.preventDefault();
              void reconcileStatement(reviewedScan);
            }} className="space-y-4">
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {/* Statement Input */}
                <div
                  {...makeDropProps("reconcile_statement", selectStatement)}
                  className={`rounded-xl border-2 border-dashed p-4 transition ${dragZone === "reconcile_statement"
                    ? "border-blue-500 bg-blue-50/70"
                    : "border-slate-300 hover:border-blue-400"
                    }`}
                >
                  <label className="block text-xs font-bold text-slate-700 mb-1">
                    1. Extrato Bancário (PDF, Excel, CSV ou imagem) *
                  </label>
                  <p className="text-[11px] text-slate-400 mb-2">
                    Arraste o arquivo aqui ou clique para selecionar (Itaú, Bradesco, Santander, BB, CEF, etc.).
                  </p>
                  <input
                    type="file"
                    accept=".pdf,.xlsx,.xls,.xlsm,.csv,.png,.jpg,.jpeg,.tif,.tiff"
                    onChange={(e) => selectStatement(e.target.files?.[0] || null)}
                    disabled={loading}
                    className="block w-full text-xs text-slate-500 file:mr-3 file:rounded-lg file:border-0 file:bg-blue-50 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-blue-700 hover:file:bg-blue-100 cursor-pointer"
                  />
                  {statementFile && (
                    <p className="mt-2 text-xs font-bold text-blue-600 truncate">
                      ✓ {statementFile.name} ({(statementFile.size / 1024).toFixed(1)} KB)
                    </p>
                  )}
                  {reviewedScan && (
                    <button type="button" disabled={loading}
                      onClick={() => setScanPrompt(new ScanReviewRequired(reviewedScan))}
                      className="mt-2 text-xs font-bold text-blue-700 underline">
                      Revisar leitura novamente
                    </button>
                  )}
                </div>

                {/* Ledger Input */}
                <div
                  {...makeDropProps("reconcile_ledger", (f) => {
                    setUseCurrentJob(false);
                    setLedgerFile(f);
                  })}
                  className={`rounded-xl border-2 border-dashed p-4 transition ${dragZone === "reconcile_ledger"
                    ? "border-blue-500 bg-blue-50/70"
                    : "border-slate-300 hover:border-blue-400"
                    }`}
                >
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
                      {!useCurrentJob ? (
                        <>
                          <p className="text-[11px] text-slate-400">
                            Arraste a planilha do Razão aqui ou clique para selecionar.
                          </p>
                          <input
                            type="file"
                            accept=".xlsx,.xls,.csv"
                            onChange={(e) => setLedgerFile(e.target.files?.[0] || null)}
                            className="block w-full text-xs text-slate-500 file:mr-3 file:rounded-lg file:border-0 file:bg-slate-100 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-slate-700 hover:file:bg-slate-200 cursor-pointer"
                          />
                        </>
                      ) : (
                        <p className="text-[11px] text-slate-400">
                          Ou arraste outra planilha de Razão diretamente para este quadro.
                        </p>
                      )}
                      {!useCurrentJob && ledgerFile && (
                        <p className="mt-1 text-xs font-bold text-blue-600 truncate">
                          ✓ {ledgerFile.name} ({(ledgerFile.size / 1024).toFixed(1)} KB)
                        </p>
                      )}
                    </div>
                  ) : (
                    <>
                      <p className="text-[11px] text-slate-400 mb-2">
                        Arraste a planilha do Razão da conta de Banco (1.1.1.02...) ou clique para selecionar.
                      </p>
                      <input
                        type="file"
                        accept=".xlsx,.xls,.csv"
                        onChange={(e) => setLedgerFile(e.target.files?.[0] || null)}
                        className="block w-full text-xs text-slate-500 file:mr-3 file:rounded-lg file:border-0 file:bg-slate-100 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-slate-700 hover:file:bg-slate-200 cursor-pointer"
                      />
                      {ledgerFile && (
                        <p className="mt-2 text-xs font-bold text-blue-600 truncate">
                          ✓ {ledgerFile.name} ({(ledgerFile.size / 1024).toFixed(1)} KB)
                        </p>
                      )}
                    </>
                  )}
                </div>
              </div>

              <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3">
                <input
                  type="checkbox"
                  className="mt-0.5 accent-blue-600"
                  checked={groupLedgerEntries}
                  onChange={(e) => setGroupLedgerEntries(e.target.checked)}
                />
                <span>
                  <span className="block text-sm font-semibold text-slate-800">Somar vários lançamentos do Razão</span>
                  <span className="block text-xs text-slate-500">Busca o valor do extrato pela soma de lançamentos em qualquer dia do Razão.</span>
                </span>
              </label>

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
                          <td className={`p-3 text-right font-bold ${Number(report.saldos.initial.difference) === 0 ? "text-emerald-600" : "text-rose-600"
                            }`}>
                            {fmtMoney(report.saldos.initial.difference)}
                          </td>
                          <td className="p-3 text-center">
                            <span className={`rounded-md px-2.5 py-0.5 text-[11px] font-bold ${report.saldos.initial.status === "OK"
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
                          <td className={`p-3 text-right font-bold ${Number(report.saldos.final.difference) === 0 ? "text-emerald-600" : "text-rose-600"
                            }`}>
                            {fmtMoney(report.saldos.final.difference)}
                          </td>
                          <td className="p-3 text-center">
                            <span className={`rounded-md px-2.5 py-0.5 text-[11px] font-bold ${report.saldos.final.status === "OK"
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
                          <td className={`p-3 text-right ${report.saldos.status === "OK" ? "text-emerald-600" : "text-rose-600"
                            }`}>
                            {fmtMoney(report.saldos.difference_total)}
                          </td>
                          <td className="p-3 text-center">
                            <span className={`rounded-md px-3 py-1 text-[11px] font-bold ${report.saldos.status === "OK"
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
                              <td className={`p-2.5 text-right font-bold ${Number(dm.difference) === 0 ? "text-emerald-600" : "text-rose-600"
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
                    <div className={`rounded-xl border p-4 ${Number(report.final_position.difference) === 0 ? "border-emerald-200 bg-emerald-50" : "border-rose-200 bg-rose-50"
                      }`}>
                      <span className={`text-[11px] font-medium ${Number(report.final_position.difference) === 0 ? "text-emerald-700" : "text-rose-700"
                        }`}>Diferença</span>
                      <p className={`text-base font-bold mt-1 ${Number(report.final_position.difference) === 0 ? "text-emerald-800" : "text-rose-800"
                        }`}>{fmtMoney(report.final_position.difference)}</p>
                      <span className={`inline-block mt-1 text-[10px] font-bold uppercase ${Number(report.final_position.difference) === 0 ? "text-emerald-700" : "text-rose-700"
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

          <div
            onDragOver={(e) => {
              e.preventDefault();
              e.stopPropagation();
              if (dragZone !== "convert_pdf") setDragZone("convert_pdf");
            }}
            onDragLeave={(e) => {
              e.preventDefault();
              e.stopPropagation();
              if (dragZone === "convert_pdf") setDragZone(null);
            }}
            onDrop={(e) => {
              e.preventDefault();
              e.stopPropagation();
              setDragZone(null);
              if (e.dataTransfer.files) handleAddConvertFiles(e.dataTransfer.files);
            }}
            className={`border-2 border-dashed rounded-2xl p-8 text-center space-y-4 transition ${dragZone === "convert_pdf"
              ? "border-blue-500 bg-blue-100/50"
              : "border-blue-200 bg-blue-50/30 hover:border-blue-400"
              }`}
          >
            <div className="w-12 h-12 rounded-xl bg-blue-100 text-blue-700 mx-auto flex items-center justify-center font-bold">
              <FileSpreadsheet className="w-6 h-6" />
            </div>
            <div>
              <p className="text-sm font-bold text-slate-800">
                Arraste um ou vários Extratos em PDF aqui ou clique para selecionar
              </p>
              <p className="text-xs text-slate-500 mt-0.5">
                Com 1 arquivo, baixa o Excel estruturado; com vários arquivos, gera um Excel consolidado em lote (aba Resumo + 1 aba por extrato).
              </p>
            </div>

            <div className="max-w-md mx-auto">
              <input
                type="file"
                multiple
                accept=".pdf,.xlsx,.xls,.csv"
                onChange={(e) => {
                  if (e.target.files) handleAddConvertFiles(e.target.files);
                  e.target.value = "";
                }}
                className="block w-full text-xs text-slate-500 file:mr-3 file:rounded-xl file:border-0 file:bg-blue-600 file:px-4 file:py-2.5 file:text-xs file:font-bold file:text-white hover:file:bg-blue-700 cursor-pointer"
              />
            </div>

            {convertFiles.length > 0 && (
              <div className="max-w-2xl mx-auto rounded-xl border border-blue-200 bg-white/90 p-3 text-left space-y-2">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-bold text-slate-700">
                    {convertFiles.length} arquivo(s) selecionado(s):
                  </span>
                  <button
                    type="button"
                    onClick={() => setConvertFiles([])}
                    className="text-xs font-semibold text-rose-600 hover:underline"
                  >
                    Limpar fila
                  </button>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {convertFiles.map((f, idx) => (
                    <span
                      key={`${f.name}_${idx}`}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-blue-200 bg-blue-50/70 px-2.5 py-1 text-xs font-semibold text-blue-900"
                    >
                      <span className="max-w-[220px] truncate">{f.name}</span>
                      <button
                        type="button"
                        onClick={() => setConvertFiles((prev) => prev.filter((_, i) => i !== idx))}
                        className="text-blue-500 hover:text-rose-600"
                        title="Remover"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div className="pt-2">
              <button
                type="button"
                disabled={convertFiles.length === 0 || convertBusy}
                onClick={handleConvertPdf}
                className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-6 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-blue-700 disabled:opacity-50 transition cursor-pointer"
              >
                {convertBusy ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    <span>
                      {convertFiles.length > 1
                        ? `Convertendo ${convertFiles.length} extratos em lote...`
                        : "Lendo PDF e estruturando colunas..."}
                    </span>
                  </>
                ) : (
                  <>
                    <Download className="h-4 w-4" />
                    <span>
                      {convertFiles.length > 1
                        ? `Converter ${convertFiles.length} Extratos em Lote (Excel)`
                        : "Converter e Baixar Planilha Excel"}
                    </span>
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

      {/* TAB 4: EMPRESAS ESPECÍFICAS — ELYON */}
      {tab === "company" && selectedCompany === "ELYON" && (
        <div className="space-y-6">
          {/* Card de Configuração / Upload ELYON */}
          <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs space-y-5">
            <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 pb-4">
              <div className="flex items-center gap-3">
                <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-indigo-50 border border-indigo-200 text-indigo-700 shrink-0">
                  <Building2 className="h-5 w-5" />
                </div>
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-base font-black text-slate-900 tracking-tight">
                      ELYON — Relatório &amp; Conferência Diária
                    </h3>
                    <span className="rounded-full bg-indigo-100 px-2.5 py-0.5 text-[10px] font-bold text-indigo-800">
                      Rotina Específica (Macro Unificada)
                    </span>
                  </div>
                  <p className="text-xs text-slate-500 mt-0.5">
                    Consolida <strong>Pagos (-)</strong> e <strong>Recebidos (+)</strong> no <strong>Relatório</strong> com histórico padronizado e gera a aba <strong>Conferencia</strong> comparando com o <strong>Extrato</strong> dia a dia.
                  </p>
                </div>
              </div>

              {/* Seletor de Modo de Entrada */}
              <div className="inline-flex rounded-xl bg-slate-100 p-1 border border-slate-200">
                <button
                  type="button"
                  onClick={() => setElyonInputMode("workbook")}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition ${elyonInputMode === "workbook"
                    ? "bg-white text-indigo-700 shadow-xs"
                    : "text-slate-600 hover:text-slate-900"
                    }`}
                >
                  <FileSpreadsheet className="h-3.5 w-3.5" />
                  <span>Planilha Única (3 abas)</span>
                </button>
                <button
                  type="button"
                  onClick={() => setElyonInputMode("separate")}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition ${elyonInputMode === "separate"
                    ? "bg-white text-indigo-700 shadow-xs"
                    : "text-slate-600 hover:text-slate-900"
                    }`}
                >
                  <Layers className="h-3.5 w-3.5" />
                  <span>Pagos e Recebidos</span>
                </button>
              </div>
            </div>

            {/* Resumo das Colunas (equivalente à aba Instruções) */}
            <div className="rounded-xl bg-slate-50 border border-slate-200/80 px-4 py-3 text-[11px] text-slate-600 flex flex-wrap gap-x-6 gap-y-1">
              <span>
                <strong className="text-slate-800">Pagos:</strong> Col. F = Data • H/M/G = Histórico (<code className="bg-white px-1 rounded">PGTO ...</code>) • J = Valor (negativado)
              </span>
              <span>
                <strong className="text-slate-800">Recebidos:</strong> Col. F = Data • H/M/G = Histórico (<code className="bg-white px-1 rounded">RECEBIMENTO ...</code>) • J = Valor (+)
              </span>
              <span>
                <strong className="text-slate-800">Extrato:</strong> {elyonInputMode === "separate" ? "anexado após selecionar o banco (Excel, CSV ou PDF)" : "Col. A = Data • Col. E = Valor (ou detecção automática)"}
              </span>
            </div>

            <form onSubmit={handleProcessElyon} className="space-y-4">
              {elyonInputMode === "workbook" ? (
                <div
                  {...makeDropProps("elyon_workbook", (f) => setElyonWorkbookFile(f))}
                  className={`rounded-xl border-2 border-dashed p-6 transition ${dragZone === "elyon_workbook"
                    ? "border-indigo-500 bg-indigo-50/70"
                    : "border-slate-300 hover:border-indigo-400 bg-slate-50/40"
                    }`}
                >
                  <label className="block text-xs font-bold text-slate-800 mb-1">
                    Planilha ELYON (.xlsm, .xlsx ou .xls) com abas Pagos, Recebidos e Extrato *
                  </label>
                  <p className="text-[11px] text-slate-500 mb-3">
                    Arraste o arquivo aqui ou clique para selecionar (ex.: <code className="bg-white px-1.5 py-0.5 rounded border border-slate-200">EDIÇÃO EXTRATO TESTE.xlsm</code>).
                  </p>
                  <input
                    type="file"
                    accept=".xlsm,.xlsx,.xls"
                    onChange={(e) => setElyonWorkbookFile(e.target.files?.[0] || null)}
                    className="block w-full text-xs text-slate-600 file:mr-4 file:rounded-lg file:border-0 file:bg-indigo-50 file:px-4 file:py-2 file:text-xs file:font-bold file:text-indigo-700 hover:file:bg-indigo-100 cursor-pointer"
                  />
                  {elyonWorkbookFile && (
                    <p className="mt-2 text-xs font-bold text-emerald-700 flex items-center gap-1.5">
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      <span>Selecionado: {elyonWorkbookFile.name}</span>
                    </p>
                  )}
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {/* Slot 1: Pagos */}
                  <div
                    {...makeDropProps("elyon_pagos", (f) => setElyonPagosFile(f))}
                    className={`rounded-xl border-2 border-dashed p-4 transition ${dragZone === "elyon_pagos"
                      ? "border-rose-500 bg-rose-50/70"
                      : "border-slate-300 hover:border-indigo-400"
                      }`}
                  >
                    <label className="block text-xs font-bold text-slate-800 mb-1">
                      1. Arquivo Pagos (.xlsx / .xls / .csv)
                    </label>
                    <p className="text-[11px] text-slate-400 mb-2">
                      Arraste o arquivo aqui ou clique para selecionar. Lançamentos viram negativos com prefixo <code>PGTO</code>.
                    </p>
                    <input
                      type="file"
                      accept=".xlsx,.xls,.xlsm,.csv"
                      onChange={(e) => setElyonPagosFile(e.target.files?.[0] || null)}
                      className="block w-full text-xs text-slate-600 file:mr-3 file:rounded-lg file:border-0 file:bg-rose-50 file:px-3 file:py-1.5 file:text-xs file:font-bold file:text-rose-700 hover:file:bg-rose-100 cursor-pointer"
                    />
                    {elyonPagosFile && (
                      <p className="mt-2 text-[11px] font-semibold text-emerald-700 truncate">
                        ✓ {elyonPagosFile.name}
                      </p>
                    )}
                  </div>

                  {/* Slot 2: Recebidos */}
                  <div
                    {...makeDropProps("elyon_recebidos", (f) => setElyonRecebidosFile(f))}
                    className={`rounded-xl border-2 border-dashed p-4 transition ${dragZone === "elyon_recebidos"
                      ? "border-emerald-500 bg-emerald-50/70"
                      : "border-slate-300 hover:border-indigo-400"
                      }`}
                  >
                    <label className="block text-xs font-bold text-slate-800 mb-1">
                      2. Arquivo Recebidos (.xlsx / .xls / .csv)
                    </label>
                    <p className="text-[11px] text-slate-400 mb-2">
                      Arraste o arquivo aqui ou clique para selecionar. Lançamentos entram positivos com prefixo <code>RECEBIMENTO</code>.
                    </p>
                    <input
                      type="file"
                      accept=".xlsx,.xls,.xlsm,.csv"
                      onChange={(e) => setElyonRecebidosFile(e.target.files?.[0] || null)}
                      className="block w-full text-xs text-slate-600 file:mr-3 file:rounded-lg file:border-0 file:bg-emerald-50 file:px-3 file:py-1.5 file:text-xs file:font-bold file:text-emerald-700 hover:file:bg-emerald-100 cursor-pointer"
                    />
                    {elyonRecebidosFile && (
                      <p className="mt-2 text-[11px] font-semibold text-emerald-700 truncate">
                        ✓ {elyonRecebidosFile.name}
                      </p>
                    )}
                  </div>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                <div className="flex items-center gap-2">
                  <button
                    type="submit"
                    disabled={elyonBusy}
                    className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-5 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-indigo-700 disabled:opacity-50 transition cursor-pointer"
                  >
                    {elyonBusy ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : (
                      <UploadCloud className="h-4 w-4" />
                    )}
                    <span>
                      {elyonBusy
                        ? "Processando ELYON..."
                        : elyonInputMode === "separate"
                          ? "Carregar Pagos e Recebidos"
                          : "Iniciar Relatório e Conferência"}
                    </span>
                  </button>

                  {elyonResult && (
                    <button
                      type="button"
                      onClick={handleClearElyon}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs font-semibold text-slate-600 hover:bg-slate-100 transition cursor-pointer"
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      <span>Limpar Relatório e Conferência</span>
                    </button>
                  )}
                </div>

                {elyonResult && !elyonResult.needs_bank_selection && (
                  <div className="flex flex-wrap items-center gap-2">
                    {(elyonResult.summary.count_extrato || 0) > 0 && (
                      <button
                        type="button"
                        onClick={() => void handleExportElyonExcel(true)}
                        disabled={elyonExportBusy}
                        className="inline-flex items-center gap-1.5 rounded-xl border border-rose-300 bg-rose-50 px-3.5 py-2.5 text-xs font-bold text-rose-800 hover:bg-rose-100 disabled:opacity-50 transition cursor-pointer"
                      >
                        <Download className="h-3.5 w-3.5" />
                        <span>Só Divergências (.xlsx)</span>
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => void handleExportElyonExcel(false)}
                      disabled={elyonExportBusy}
                      className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-5 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-emerald-700 disabled:opacity-50 transition cursor-pointer"
                    >
                      {elyonExportBusy ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <Download className="h-4 w-4" />
                      )}
                      <span>Baixar Excel ELYON (Conferencia + Relatório)</span>
                    </button>
                  </div>
                )}
              </div>
            </form>
          </div>

          {/* PERGUNTA INTERATIVA QUANDO HÁ VÁRIOS BANCOS NOS ARQUIVOS */}
          {elyonResult && elyonResult.needs_bank_selection && (elyonResult.available_banks?.length || 0) > 1 && (
            <div className="rounded-2xl border-2 border-indigo-300 bg-gradient-to-br from-indigo-50/90 to-white p-6 shadow-sm space-y-4">
              <div className="flex items-start gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-600 text-white shrink-0">
                  <Landmark className="h-5 w-5" />
                </div>
                <div>
                  <h4 className="text-sm sm:text-base font-black text-slate-900">
                    De qual banco você deseja seguir a conferência?
                  </h4>
                  <p className="text-xs text-slate-600 mt-0.5">
                    Identificamos <strong>{elyonResult.available_banks?.length} bancos diferentes</strong> na coluna <strong>Banco (Col. N)</strong> de Pagos e Recebidos. Selecione abaixo o banco desejado para gerar o Relatório e habilitar o campo do Extrato correspondente:
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                {(elyonResult.available_banks || []).map((bank) => (
                  <button
                    key={bank.name}
                    type="button"
                    disabled={elyonBusy}
                    onClick={() => void handleSelectElyonBank(bank.name)}
                    className="group text-left rounded-xl border border-slate-200 bg-white p-4 hover:border-indigo-500 hover:bg-indigo-50/40 hover:shadow-sm transition cursor-pointer disabled:opacity-50"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-black text-slate-900 group-hover:text-indigo-700 truncate" title={bank.name}>
                        {bank.name}
                      </span>
                      <ArrowRight className="h-4 w-4 text-slate-300 group-hover:text-indigo-600 shrink-0 transition" />
                    </div>
                    <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10px] font-bold">
                      <span className="rounded-full bg-emerald-100 text-emerald-800 px-2 py-0.5">
                        {bank.count_recebidos} receb.
                      </span>
                      <span className="rounded-full bg-rose-100 text-rose-800 px-2 py-0.5">
                        {bank.count_pagos} pagos
                      </span>
                      <span className="rounded-full bg-slate-100 text-slate-700 px-2 py-0.5 font-mono">
                        Líq.: {fmtMoney(bank.total_net)}
                      </span>
                    </div>
                  </button>
                ))}

                <button
                  type="button"
                  disabled={elyonBusy}
                  onClick={() => void handleSelectElyonBank("ALL")}
                  className="group text-left rounded-xl border border-dashed border-slate-300 bg-slate-50/70 p-4 hover:border-slate-500 hover:bg-slate-100/70 transition cursor-pointer disabled:opacity-50"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-black text-slate-700">
                      Todos os bancos (Consolidado)
                    </span>
                    <ArrowRight className="h-4 w-4 text-slate-400 group-hover:text-slate-700 shrink-0" />
                  </div>
                  <p className="mt-2 text-[11px] text-slate-500">
                    Somar todos os {elyonResult.available_banks?.length} bancos juntos sem filtrar.
                  </p>
                </button>
              </div>
            </div>
          )}

          {/* RESULTADO ELYON */}
          {elyonResult && !elyonResult.needs_bank_selection && (
            <div className="space-y-5">
              {/* Barra do Banco Selecionado (permite trocar de banco em 1 clique sem reenviar arquivos) */}
              {(elyonResult.available_banks?.length || 0) > 0 && (
                <div className="rounded-xl border border-indigo-200 bg-indigo-50/60 px-4 py-3 flex flex-wrap items-center justify-between gap-3">
                  <div className="flex items-center gap-2 text-xs">
                    <Landmark className="h-4 w-4 text-indigo-700 shrink-0" />
                    <span className="font-semibold text-slate-600">Banco em conferência:</span>
                    <span className="rounded-lg bg-indigo-600 px-2.5 py-1 text-xs font-black text-white">
                      {elyonResult.selected_bank === "ALL"
                        ? "Todos os bancos (Consolidado)"
                        : elyonResult.selected_bank}
                    </span>
                  </div>

                  {(elyonResult.available_banks?.length || 0) > 1 && (
                    <div className="flex items-center gap-2">
                      <label htmlFor="elyon-bank-switcher" className="text-[11px] font-bold text-slate-600 whitespace-nowrap">
                        Trocar banco:
                      </label>
                      <select
                        id="elyon-bank-switcher"
                        value={elyonResult.selected_bank || "ALL"}
                        disabled={elyonBusy}
                        onChange={(e) => void handleSelectElyonBank(e.target.value)}
                        className="rounded-lg border border-indigo-200 bg-white px-3 py-1.5 text-xs font-bold text-slate-800 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                      >
                        {(elyonResult.available_banks || []).map((b) => (
                          <option key={b.name} value={b.name}>
                            {b.name} ({b.count_total} lanç.)
                          </option>
                        ))}
                        <option value="ALL">Todos os bancos (Consolidado)</option>
                      </select>
                    </div>
                  )}
                </div>
              )}

              {/* ETAPA 2 (Modo Pagos e Recebidos): Extrato(s) habilitado(s) após selecionar o banco */}
              {elyonInputMode === "separate" && (
                <div
                  onDragOver={(e) => {
                    e.preventDefault();
                    setDragZone("elyon_extrato");
                  }}
                  onDragLeave={() => setDragZone(null)}
                  onDrop={(e) => {
                    e.preventDefault();
                    setDragZone(null);
                    const dropped = Array.from(e.dataTransfer.files || []);
                    if (dropped.length > 0) void handleAddElyonExtratos(dropped);
                  }}
                  className={`rounded-2xl border-2 border-dashed p-5 transition ${dragZone === "elyon_extrato"
                    ? "border-blue-500 bg-blue-50/80"
                    : elyonExtratoFiles.length > 0
                      ? "border-emerald-300 bg-emerald-50/40"
                      : "border-blue-300 bg-blue-50/30 hover:border-blue-400"
                    }`}
                >
                  <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
                    <div className="space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="inline-flex items-center rounded-full bg-blue-600 px-2.5 py-0.5 text-[10px] font-black text-white">
                          Passo 2 • Extrato Bancário
                        </span>
                        <h4 className="text-xs sm:text-sm font-black text-slate-900">
                          Anexar Extrato(s) de{" "}
                          <span className="text-indigo-700">
                            {elyonResult.selected_bank === "ALL"
                              ? "Todos os bancos"
                              : elyonResult.selected_bank || "Banco Selecionado"}
                          </span>
                        </h4>
                      </div>
                      <p className="text-[11px] text-slate-600">
                        Arraste um ou mais extratos aqui (ex.: vários meses juntos) ou clique para adicionar (<code>.xlsx</code>, <code>.xls</code>, <code>.csv</code> ou <code>.pdf</code>).
                      </p>
                      {elyonExtratoFiles.length > 0 && (
                        <div className="space-y-1.5 pt-1">
                          <p className="text-xs font-bold text-emerald-700 flex items-center gap-1.5">
                            <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                            <span>
                              {elyonExtratoFiles.length} extrato(s) carregado(s) ({elyonResult.summary.count_extrato} lançamento(s) reconhecido(s) no total)
                            </span>
                          </p>
                          <div className="flex flex-wrap gap-1.5">
                            {elyonExtratoFiles.map((ef, idx) => (
                              <span
                                key={`${ef.name}-${idx}`}
                                className="inline-flex items-center gap-1.5 rounded-full bg-white border border-emerald-200 px-2.5 py-1 text-[11px] font-semibold text-slate-700 shadow-2xs"
                              >
                                <FileSpreadsheet className="h-3 w-3 text-emerald-600 shrink-0" />
                                <span className="max-w-[240px] truncate" title={ef.name}>{ef.name}</span>
                                <button
                                  type="button"
                                  disabled={elyonBusy}
                                  onClick={() => void handleRemoveElyonExtrato(idx)}
                                  className="rounded-full p-0.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600 transition cursor-pointer disabled:opacity-40"
                                  title={`Remover ${ef.name}`}
                                  aria-label={`Remover ${ef.name}`}
                                >
                                  <X className="h-3 w-3" />
                                </button>
                              </span>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-2 shrink-0">
                      <label className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-4 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-blue-700 transition cursor-pointer">
                        {elyonBusy ? (
                          <Loader2 className="h-4 w-4 animate-spin" />
                        ) : (
                          <UploadCloud className="h-4 w-4" />
                        )}
                        <span>{elyonExtratoFiles.length > 0 ? "+ Adicionar Extrato(s)" : "Selecionar Extrato(s)"}</span>
                        <input
                          type="file"
                          multiple
                          accept=".xlsx,.xls,.xlsm,.csv,.pdf"
                          disabled={elyonBusy}
                          onChange={(e) => {
                            const picked = Array.from(e.target.files || []);
                            e.target.value = "";
                            if (picked.length > 0) void handleAddElyonExtratos(picked);
                          }}
                          className="hidden"
                        />
                      </label>

                      {elyonExtratoFiles.length > 0 && (
                        <button
                          type="button"
                          disabled={elyonBusy}
                          onClick={() => void handleClearElyonExtratos()}
                          className="inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-xs font-semibold text-slate-600 hover:bg-slate-100 transition cursor-pointer disabled:opacity-50"
                        >
                          <X className="h-3.5 w-3.5" />
                          <span>Limpar todos</span>
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              )}
              {/* KPIs */}
              <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
                <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-4">
                  <p className="text-[11px] font-bold uppercase tracking-wider text-emerald-700">
                    Recebidos ({elyonResult.summary.count_recebidos})
                  </p>
                  <p className="mt-1 text-base font-black font-mono text-emerald-800">
                    {fmtMoney(elyonResult.summary.total_recebidos)}
                  </p>
                </div>

                <div className="rounded-xl border border-rose-200 bg-rose-50/50 p-4">
                  <p className="text-[11px] font-bold uppercase tracking-wider text-rose-700">
                    Pagos ({elyonResult.summary.count_pagos})
                  </p>
                  <p className="mt-1 text-base font-black font-mono text-rose-800">
                    {fmtMoney(elyonResult.summary.total_pagos)}
                  </p>
                </div>

                <div className="rounded-xl border border-slate-200 bg-white p-4">
                  <p className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                    Total Relatório ({elyonResult.summary.count_relatorio})
                  </p>
                  <p className="mt-1 text-base font-black font-mono text-slate-900">
                    {fmtMoney(elyonResult.summary.total_relatorio)}
                  </p>
                </div>

                <div className="rounded-xl border border-blue-200 bg-blue-50/40 p-4">
                  <p className="text-[11px] font-bold uppercase tracking-wider text-blue-700">
                    Total Extrato ({elyonResult.summary.count_extrato})
                  </p>
                  <p className="mt-1 text-base font-black font-mono text-blue-900">
                    {fmtMoney(elyonResult.summary.total_extrato)}
                  </p>
                </div>

                <div
                  className={`rounded-xl border p-4 ${elyonResult.summary.days_divergent > 0
                    ? "border-rose-300 bg-rose-50"
                    : "border-emerald-300 bg-emerald-50"
                    }`}
                >
                  <p
                    className={`text-[11px] font-bold uppercase tracking-wider ${elyonResult.summary.days_divergent > 0 ? "text-rose-700" : "text-emerald-700"
                      }`}
                  >
                    Dias c/ Diferença
                  </p>
                  <p
                    className={`mt-1 text-base font-black font-mono ${elyonResult.summary.days_divergent > 0 ? "text-rose-800" : "text-emerald-800"
                      }`}
                  >
                    {elyonResult.summary.days_divergent} / {elyonResult.summary.days_total}
                  </p>
                </div>
              </div>

              {/* Abas Conferência vs Relatório */}
              <div className="rounded-2xl border border-slate-200 bg-white shadow-xs overflow-hidden">
                <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-4 py-3 bg-slate-50/70">
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => setElyonSubTab("conferencia")}
                      className={`rounded-lg px-3.5 py-1.5 text-xs font-bold transition ${elyonSubTab === "conferencia"
                        ? "bg-indigo-600 text-white shadow-xs"
                        : "bg-white text-slate-600 border border-slate-200 hover:bg-slate-100"
                        }`}
                    >
                      Conferência Diária ({elyonResult.conferencia.length})
                    </button>
                    <button
                      type="button"
                      onClick={() => setElyonSubTab("relatorio")}
                      className={`rounded-lg px-3.5 py-1.5 text-xs font-bold transition ${elyonSubTab === "relatorio"
                        ? "bg-indigo-600 text-white shadow-xs"
                        : "bg-white text-slate-600 border border-slate-200 hover:bg-slate-100"
                        }`}
                    >
                      Relatório Consolidado ({elyonResult.relatorio.length})
                    </button>
                  </div>

                  {elyonSubTab === "conferencia" ? (
                    <label className="inline-flex items-center gap-2 text-xs font-semibold text-slate-700 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={elyonOnlyDiff}
                        onChange={(e) => setElyonOnlyDiff(e.target.checked)}
                        className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                      />
                      <span>Mostrar apenas datas divergentes</span>
                    </label>
                  ) : (
                    <div className="flex flex-wrap items-center gap-2">
                      <div className="flex items-center gap-1 text-xs">
                        {(["ALL", "RECEBIDO", "PAGO"] as const).map((orig) => (
                          <button
                            key={orig}
                            type="button"
                            onClick={() => setElyonOriginFilter(orig)}
                            className={`rounded-lg px-2.5 py-1 font-semibold transition ${elyonOriginFilter === orig
                              ? "bg-indigo-600 text-white"
                              : "bg-white text-slate-600 border border-slate-200 hover:bg-slate-100"
                              }`}
                          >
                            {orig === "ALL" ? "Todos" : orig === "RECEBIDO" ? "Recebidos (+)" : "Pagos (-)"}
                          </button>
                        ))}
                      </div>
                      <div className="relative">
                        <Search className="h-3.5 w-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                        <input
                          type="text"
                          value={elyonSearch}
                          onChange={(e) => setElyonSearch(e.target.value)}
                          placeholder="Buscar histórico ou data..."
                          className="pl-8 pr-3 py-1 rounded-lg border border-slate-200 text-xs bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500 w-52"
                        />
                      </div>
                    </div>
                  )}
                </div>

                {elyonSubTab === "conferencia" ? (
                  <div className="overflow-x-auto max-h-[520px]">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-900 text-white uppercase tracking-wider font-bold sticky top-0">
                        <tr>
                          <th className="py-2.5 px-4 text-center">Data</th>
                          <th className="py-2.5 px-4 text-right">Valor Extrato</th>
                          <th className="py-2.5 px-4 text-right">Valor Relatório</th>
                          <th className="py-2.5 px-4 text-right">Diferença</th>
                          <th className="py-2.5 px-4 text-center">Status</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 font-mono">
                        {elyonResult.conferencia
                          .filter((row) => (!elyonOnlyDiff ? true : row.status === "DIVERGENTE"))
                          .map((row) => {
                            const isDiff = row.status === "DIVERGENTE";
                            const isOpen = elyonExpandedDate === row.date;
                            return (
                              <React.Fragment key={row.date}>
                                <tr
                                  onClick={() => setElyonExpandedDate(isOpen ? null : row.date)}
                                  title="Clique para comparar os lançamentos deste dia lado a lado"
                                  className={`cursor-pointer transition ${isDiff ? "bg-rose-50/60 hover:bg-rose-100/70" : "hover:bg-slate-50"
                                    }`}
                                >
                                  <td className="py-2.5 px-4 text-center font-semibold text-slate-800">
                                    <span className="inline-flex items-center gap-1.5">
                                      <span className="text-[10px] text-slate-400">{isOpen ? "▼" : "▶"}</span>
                                      <span>{row.date_br}</span>
                                    </span>
                                  </td>
                                  <td className="py-2.5 px-4 text-right text-slate-700">
                                    {fmtMoney(row.valor_extrato)}
                                  </td>
                                  <td className="py-2.5 px-4 text-right text-slate-700">
                                    {fmtMoney(row.valor_relatorio)}
                                  </td>
                                  <td
                                    className={`py-2.5 px-4 text-right font-bold ${isDiff ? "text-rose-700" : "text-emerald-700"
                                      }`}
                                  >
                                    {fmtMoney(row.diferenca)}
                                  </td>
                                  <td className="py-2.5 px-4 text-center font-sans">
                                    <span
                                      className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-[10px] font-bold ${isDiff
                                        ? "bg-rose-100 text-rose-800"
                                        : "bg-emerald-100 text-emerald-800"
                                        }`}
                                    >
                                      {isDiff ? "DIVERGENTE" : "BATIDO (OK)"}
                                    </span>
                                  </td>
                                </tr>
                                {isOpen &&
                                  renderDayDrilldown(
                                    row.date_br,
                                    (elyonResult.extrato_items || []).filter((e) => e.date === row.date),
                                    elyonResult.relatorio.filter((r) => r.date === row.date),
                                    "Relatório ELYON"
                                  )}
                              </React.Fragment>
                            );
                          })}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="overflow-x-auto max-h-[520px]">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-900 text-white uppercase tracking-wider font-bold sticky top-0">
                        <tr>
                          <th className="py-2.5 px-4 text-center w-28">Data</th>
                          <th className="py-2.5 px-3 text-center w-28">Origem</th>
                          <th className="py-2.5 px-4">Título / Histórico Padronizado</th>
                          <th className="py-2.5 px-4 text-right w-36">Valor</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {elyonResult.relatorio
                          .filter((row) => {
                            if (elyonOriginFilter !== "ALL" && row.origin !== elyonOriginFilter) return false;
                            if (elyonSearch.trim()) {
                              const q = elyonSearch.trim().toLowerCase();
                              return (
                                row.history.toLowerCase().includes(q) ||
                                row.date_br.includes(q) ||
                                String(row.amount).includes(q)
                              );
                            }
                            return true;
                          })
                          .map((row, idx) => (
                            <tr key={`${row.date}_${idx}`} className="hover:bg-slate-50">
                              <td className="py-2.5 px-4 text-center font-mono text-slate-700">
                                {row.date_br}
                              </td>
                              <td className="py-2.5 px-3 text-center">
                                <span
                                  className={`inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-bold ${row.origin === "RECEBIDO"
                                    ? "bg-emerald-100 text-emerald-800"
                                    : "bg-rose-100 text-rose-800"
                                    }`}
                                >
                                  {row.origin === "RECEBIDO" ? "RECEBIDO" : "PAGO"}
                                </span>
                              </td>
                              <td className="py-2.5 px-4 text-slate-800 font-medium">{row.history}</td>
                              <td
                                className={`py-2.5 px-4 text-right font-mono font-bold ${row.amount < 0 ? "text-rose-700" : "text-emerald-700"
                                  }`}
                              >
                                {fmtMoney(row.amount)}
                              </td>
                            </tr>
                          ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}

      {/* TAB 4B: EMPRESAS ESPECÍFICAS — ASSOCIAÇÕES E CONDOMÍNIO */}
      {tab === "company" && selectedCompany === "ASSOCIACOES_CONDOMINIO" && (
        <div className="space-y-6">
          <input
            ref={assocFileInputRef}
            type="file"
            multiple
            accept=".xlsx,.xls,.xlsm,.csv"
            onChange={(e) => {
              if (e.target.files) handleAddAssocFiles(e.target.files);
              e.target.value = "";
            }}
            className="hidden"
          />

          {/* Card de Upload Múltiplo */}
          <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs space-y-5">
            <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 pb-4">
              <div className="flex items-center gap-3">
                <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-teal-50 border border-teal-200 text-teal-700 shrink-0">
                  <Building2 className="h-5 w-5" />
                </div>
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-base font-black text-slate-900 tracking-tight">
                      ASSOCIAÇÕES — Consolidar &amp; Transformar Extratos
                    </h3>
                    <span className="rounded-full bg-teal-100 px-2.5 py-0.5 text-[10px] font-bold text-teal-800">
                      Múltiplos Arquivos Excel/CSV
                    </span>
                  </div>
                  <p className="text-xs text-slate-500 mt-0.5">
                    Consolida todos os extratos selecionados na aba <strong>Consolidado</strong> e transforma na aba <strong>Transformado</strong> (<code>DATA | HISTÓRICO | VALOR</code>) com prefixo automático <strong>PAGAMENTO</strong> (-) e <strong>RECEBIMENTO</strong> (+).
                  </p>
                </div>
              </div>
            </div>

            {/* Regra da Macro */}
            <div className="rounded-xl bg-slate-50 border border-slate-200/80 px-4 py-3 text-[11px] text-slate-600 flex flex-wrap gap-x-6 gap-y-1">
              <span>
                <strong className="text-slate-800">Entrada:</strong> Col. A = HISTÓRICO • Col. B = DATA • Col. C = DÉBITO • Col. D = CRÉDITO
              </span>
              <span>
                <strong className="text-rose-700">Crédito ≠ 0:</strong> vira negativo com prefixo <code className="bg-white px-1 rounded">PAGAMENTO </code>
              </span>
              <span>
                <strong className="text-emerald-700">Débito ≠ 0:</strong> vira positivo com prefixo <code className="bg-white px-1 rounded">RECEBIMENTO </code>
              </span>
            </div>

            <form onSubmit={handleProcessAssoc} className="space-y-4">
              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setAssocDragOver(true);
                }}
                onDragLeave={() => setAssocDragOver(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setAssocDragOver(false);
                  if (e.dataTransfer.files) handleAddAssocFiles(e.dataTransfer.files);
                }}
                onClick={() => assocFileInputRef.current?.click()}
                className={`cursor-pointer rounded-xl border-2 border-dashed p-6 text-center transition ${assocDragOver
                  ? "border-teal-500 bg-teal-50/50 scale-[1.005]"
                  : "border-slate-300 bg-slate-50/40 hover:border-teal-400"
                  }`}
              >
                <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl bg-teal-50 border border-teal-100 text-teal-600 mb-3">
                  <UploadCloud className="h-6 w-6" />
                </div>
                <p className="text-xs font-bold text-slate-800">
                  Arraste vários extratos aqui ou clique para selecionar múltiplos arquivos (.xlsx, .xls, .xlsm, .csv)
                </p>
                <p className="text-[11px] text-slate-500 mt-1">
                  Você pode selecionar todos os arquivos da pasta de uma vez ou adicionar mais arquivos antes de consolidar.
                </p>
              </div>

              {assocFiles.length > 0 && (
                <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-bold text-slate-700">
                      {assocFiles.length} arquivo(s) na fila de consolidação:
                    </span>
                    <button
                      type="button"
                      onClick={() => assocFileInputRef.current?.click()}
                      className="text-xs font-bold text-teal-700 hover:underline"
                    >
                      + Adicionar mais arquivos
                    </button>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {assocFiles.map((f, idx) => (
                      <span
                        key={`${f.name}_${idx}`}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-teal-200 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 shadow-2xs"
                      >
                        <FileSpreadsheet className="h-3.5 w-3.5 text-teal-600 shrink-0" />
                        <span className="max-w-[240px] truncate">{f.name}</span>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            handleRemoveAssocFile(idx);
                          }}
                          className="text-slate-400 hover:text-rose-600 p-0.5 rounded"
                          title="Remover arquivo"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </span>
                    ))}
                  </div>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                <div className="flex items-center gap-2">
                  <button
                    type="submit"
                    disabled={assocBusy || assocFiles.length === 0}
                    className="inline-flex items-center gap-2 rounded-xl bg-teal-600 px-5 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-teal-700 disabled:opacity-45 transition cursor-pointer"
                  >
                    {assocBusy ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : (
                      <Layers className="h-4 w-4" />
                    )}
                    <span>{assocBusy ? "Consolidando e Transformando..." : "Consolidar e Transformar"}</span>
                  </button>

                  {(assocResult || assocFiles.length > 0) && (
                    <button
                      type="button"
                      onClick={handleClearAssoc}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs font-semibold text-slate-600 hover:bg-slate-100 transition cursor-pointer"
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      <span>Limpar Registros</span>
                    </button>
                  )}
                </div>

                {assocResult && (
                  <div className="flex flex-wrap items-center gap-2">
                    {assocResult.has_extrato && (
                      <button
                        type="button"
                        onClick={() => void handleExportAssocExcel(true)}
                        disabled={assocExportBusy}
                        className="inline-flex items-center gap-1.5 rounded-xl border border-rose-300 bg-rose-50 px-3.5 py-2.5 text-xs font-bold text-rose-800 hover:bg-rose-100 disabled:opacity-50 transition cursor-pointer"
                      >
                        <Download className="h-3.5 w-3.5" />
                        <span>Só Divergências (.xlsx)</span>
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => void handleExportAssocExcel(false)}
                      disabled={assocExportBusy}
                      className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-5 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-emerald-700 disabled:opacity-50 transition cursor-pointer"
                    >
                      {assocExportBusy ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <Download className="h-4 w-4" />
                      )}
                      <span>
                        {assocResult.has_extrato
                          ? "Baixar Excel (Conferencia + Transformado + Consolidado)"
                          : "Baixar Excel (Transformado + Consolidado)"}
                      </span>
                    </button>
                  </div>
                )}
              </div>
            </form>
          </div>

          {/* RESULTADO ASSOCIAÇÕES E CONDOMÍNIO */}
          {assocResult && (
            <div className="space-y-5">
              {/* PASSO 2: CONFERÊNCIA COM EXTRATO BANCÁRIO (MÚLTIPLOS EXTRATOS SIMULTÂNEOS) */}
              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setDragZone("assoc_extrato");
                }}
                onDragLeave={() => setDragZone(null)}
                onDrop={(e) => {
                  e.preventDefault();
                  setDragZone(null);
                  const dropped = Array.from(e.dataTransfer.files || []);
                  if (dropped.length > 0) void handleAddAssocExtratos(dropped);
                }}
                className={`rounded-2xl border-2 border-dashed p-5 transition ${dragZone === "assoc_extrato"
                  ? "border-blue-500 bg-blue-50/80"
                  : assocExtratoFiles.length > 0
                    ? "border-emerald-300 bg-emerald-50/40"
                    : "border-blue-300 bg-blue-50/30 hover:border-blue-400"
                  }`}
              >
                <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
                  <div className="space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="inline-flex items-center rounded-full bg-blue-600 px-2.5 py-0.5 text-[10px] font-black text-white">
                        Passo 2 • Conferência com Extrato
                      </span>
                      <h4 className="text-xs sm:text-sm font-black text-slate-900">
                        Anexar Extrato(s) Bancário(s) para Conferência Dia a Dia
                      </h4>
                    </div>
                    <p className="text-[11px] text-slate-600">
                      Arraste um ou mais extratos aqui (ex.: mês 10 + mês 11 juntos) ou clique para adicionar (<code>.pdf</code>, <code>.xlsx</code>, <code>.xls</code> ou <code>.csv</code> — suporta Itaú PDF, Santander, Bradesco, BB, Stone, etc.).
                    </p>
                    {assocExtratoFiles.length > 0 && (
                      <div className="space-y-1.5 pt-1">
                        <p className="text-xs font-bold text-emerald-700 flex items-center gap-1.5">
                          <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                          <span>
                            {assocExtratoFiles.length} extrato(s) carregado(s) ({assocResult.summary.count_extrato || 0} lançamento(s) reconhecido(s) no total)
                          </span>
                        </p>
                        <div className="flex flex-wrap gap-1.5">
                          {assocExtratoFiles.map((ef, idx) => (
                            <span
                              key={`${ef.name}-${idx}`}
                              className="inline-flex items-center gap-1.5 rounded-full bg-white border border-emerald-200 px-2.5 py-1 text-[11px] font-semibold text-slate-700 shadow-2xs"
                            >
                              <FileSpreadsheet className="h-3 w-3 text-emerald-600 shrink-0" />
                              <span className="max-w-[240px] truncate" title={ef.name}>{ef.name}</span>
                              <button
                                type="button"
                                disabled={assocBusy}
                                onClick={() => void handleRemoveAssocExtrato(idx)}
                                className="rounded-full p-0.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600 transition cursor-pointer disabled:opacity-40"
                                title={`Remover ${ef.name}`}
                                aria-label={`Remover ${ef.name}`}
                              >
                                <X className="h-3 w-3" />
                              </button>
                            </span>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    <label className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-4 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-blue-700 transition cursor-pointer">
                      {assocBusy ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <UploadCloud className="h-4 w-4" />
                      )}
                      <span>{assocExtratoFiles.length > 0 ? "+ Adicionar Extrato(s)" : "Selecionar Extrato(s)"}</span>
                      <input
                        type="file"
                        multiple
                        accept=".pdf,.xlsx,.xls,.xlsm,.csv"
                        disabled={assocBusy}
                        onChange={(e) => {
                          const picked = Array.from(e.target.files || []);
                          e.target.value = "";
                          if (picked.length > 0) void handleAddAssocExtratos(picked);
                        }}
                        className="hidden"
                      />
                    </label>

                    {assocExtratoFiles.length > 0 && (
                      <button
                        type="button"
                        disabled={assocBusy}
                        onClick={() => void handleClearAssocExtratos()}
                        className="inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-xs font-semibold text-slate-600 hover:bg-slate-100 transition cursor-pointer disabled:opacity-50"
                      >
                        <X className="h-3.5 w-3.5" />
                        <span>Limpar todos</span>
                      </button>
                    )}
                  </div>
                </div>
              </div>

              {/* KPIs */}
              <div className={`grid grid-cols-2 ${assocResult.has_extrato ? "lg:grid-cols-6" : "lg:grid-cols-4"} gap-3`}>
                <div className="rounded-xl border border-slate-200 bg-white p-4">
                  <p className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                    Arquivos / Lançamentos
                  </p>
                  <p className="mt-1 text-base font-black font-mono text-slate-900">
                    {assocResult.summary.files_count} arq. · {assocResult.summary.count_total} linhas
                  </p>
                </div>

                <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-4">
                  <p className="text-[11px] font-bold uppercase tracking-wider text-emerald-700">
                    Recebimentos ({assocResult.summary.count_recebimentos})
                  </p>
                  <p className="mt-1 text-base font-black font-mono text-emerald-800">
                    {fmtMoney(assocResult.summary.total_recebimentos)}
                  </p>
                </div>

                <div className="rounded-xl border border-rose-200 bg-rose-50/50 p-4">
                  <p className="text-[11px] font-bold uppercase tracking-wider text-rose-700">
                    Pagamentos ({assocResult.summary.count_pagamentos})
                  </p>
                  <p className="mt-1 text-base font-black font-mono text-rose-800">
                    {fmtMoney(assocResult.summary.total_pagamentos)}
                  </p>
                </div>

                <div className="rounded-xl border border-blue-200 bg-blue-50/40 p-4">
                  <p className="text-[11px] font-bold uppercase tracking-wider text-blue-700">
                    Total Transformado
                  </p>
                  <p className="mt-1 text-base font-black font-mono text-blue-900">
                    {fmtMoney(assocResult.summary.total_liquido)}
                  </p>
                </div>

                {assocResult.has_extrato && (
                  <>
                    <div className="rounded-xl border border-indigo-200 bg-indigo-50/40 p-4">
                      <p className="text-[11px] font-bold uppercase tracking-wider text-indigo-700">
                        Total Extrato ({assocResult.summary.count_extrato || 0})
                      </p>
                      <p className="mt-1 text-base font-black font-mono text-indigo-900">
                        {fmtMoney(assocResult.summary.total_extrato || 0)}
                      </p>
                    </div>

                    <div
                      className={`rounded-xl border p-4 ${Math.abs(assocResult.summary.total_diferenca || 0) < 0.005
                        ? "border-emerald-200 bg-emerald-50/60"
                        : "border-rose-300 bg-rose-50/70"
                        }`}
                    >
                      <p
                        className={`text-[11px] font-bold uppercase tracking-wider ${Math.abs(assocResult.summary.total_diferenca || 0) < 0.005
                          ? "text-emerald-700"
                          : "text-rose-700"
                          }`}
                      >
                        Diferença ({assocResult.summary.days_ok || 0} OK / {assocResult.summary.days_divergent || 0} Div.)
                      </p>
                      <p
                        className={`mt-1 text-base font-black font-mono ${Math.abs(assocResult.summary.total_diferenca || 0) < 0.005
                          ? "text-emerald-800"
                          : "text-rose-800"
                          }`}
                      >
                        {fmtMoney(assocResult.summary.total_diferenca || 0)}
                      </p>
                    </div>
                  </>
                )}
              </div>

              {/* Abas Conferencia vs Transformado vs Consolidado */}
              <div className="rounded-2xl border border-slate-200 bg-white shadow-xs overflow-hidden">
                <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-4 py-3 bg-slate-50/70">
                  <div className="flex flex-wrap items-center gap-1.5">
                    {assocResult.has_extrato && (
                      <button
                        type="button"
                        onClick={() => setAssocSubTab("conferencia")}
                        className={`rounded-lg px-3.5 py-1.5 text-xs font-bold transition ${assocSubTab === "conferencia"
                          ? "bg-blue-600 text-white shadow-xs"
                          : "bg-white text-slate-600 border border-slate-200 hover:bg-slate-100"
                          }`}
                      >
                        Conferencia Dia a Dia ({(assocResult.conferencia || []).length})
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => setAssocSubTab("transformado")}
                      className={`rounded-lg px-3.5 py-1.5 text-xs font-bold transition ${assocSubTab === "transformado"
                        ? "bg-teal-600 text-white shadow-xs"
                        : "bg-white text-slate-600 border border-slate-200 hover:bg-slate-100"
                        }`}
                    >
                      Transformado ({assocResult.transformado.length})
                    </button>
                    <button
                      type="button"
                      onClick={() => setAssocSubTab("consolidado")}
                      className={`rounded-lg px-3.5 py-1.5 text-xs font-bold transition ${assocSubTab === "consolidado"
                        ? "bg-teal-600 text-white shadow-xs"
                        : "bg-white text-slate-600 border border-slate-200 hover:bg-slate-100"
                        }`}
                    >
                      Consolidado ({assocResult.consolidado.length})
                    </button>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    {assocSubTab === "conferencia" && (
                      <label className="flex items-center gap-1.5 text-xs font-semibold text-slate-700 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={assocOnlyDiff}
                          onChange={(e) => setAssocOnlyDiff(e.target.checked)}
                          className="rounded border-slate-300 text-rose-600 focus:ring-rose-500"
                        />
                        <span>Apenas divergências</span>
                      </label>
                    )}
                    {assocSubTab === "transformado" && (
                      <div className="flex items-center gap-1 text-xs">
                        {(["ALL", "RECEBIMENTO", "PAGAMENTO"] as const).map((orig) => (
                          <button
                            key={orig}
                            type="button"
                            onClick={() => setAssocOriginFilter(orig)}
                            className={`rounded-lg px-2.5 py-1 font-semibold transition ${assocOriginFilter === orig
                              ? "bg-teal-600 text-white"
                              : "bg-white text-slate-600 border border-slate-200 hover:bg-slate-100"
                              }`}
                          >
                            {orig === "ALL" ? "Todos" : orig === "RECEBIMENTO" ? "Recebimentos (+)" : "Pagamentos (-)"}
                          </button>
                        ))}
                      </div>
                    )}
                    {assocSubTab !== "conferencia" && (
                      <div className="relative">
                        <Search className="h-3.5 w-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                        <input
                          type="text"
                          value={assocSearch}
                          onChange={(e) => setAssocSearch(e.target.value)}
                          placeholder="Buscar histórico, data ou arquivo..."
                          className="pl-8 pr-3 py-1 rounded-lg border border-slate-200 text-xs bg-white focus:outline-none focus:ring-2 focus:ring-teal-500 w-56"
                        />
                      </div>
                    )}
                  </div>
                </div>

                {assocSubTab === "conferencia" && assocResult.has_extrato ? (
                  <div className="overflow-x-auto max-h-[520px]">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-900 text-white uppercase tracking-wider font-bold sticky top-0">
                        <tr>
                          <th className="py-2.5 px-4 text-center w-32">Data</th>
                          <th className="py-2.5 px-4 text-right">Valor Extrato</th>
                          <th className="py-2.5 px-4 text-right">Valor Transformado</th>
                          <th className="py-2.5 px-4 text-right">Diferença</th>
                          <th className="py-2.5 px-4 text-center w-32">Status</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {(assocResult.conferencia || [])
                          .filter((row) => (!assocOnlyDiff ? true : row.status !== "OK"))
                          .map((row) => {
                            const isOk = row.status === "OK";
                            const isOpen = assocExpandedDate === row.date;
                            return (
                              <React.Fragment key={row.date}>
                                <tr
                                  onClick={() => setAssocExpandedDate(isOpen ? null : row.date)}
                                  title="Clique para comparar os lançamentos deste dia lado a lado"
                                  className={`cursor-pointer transition ${isOk ? "hover:bg-slate-50" : "bg-rose-50/60 hover:bg-rose-100/70"
                                    }`}
                                >
                                  <td className="py-2.5 px-4 text-center font-mono font-semibold text-slate-800">
                                    <span className="inline-flex items-center gap-1.5">
                                      <span className="text-[10px] text-slate-400">{isOpen ? "▼" : "▶"}</span>
                                      <span>{row.date_br}</span>
                                    </span>
                                  </td>
                                  <td className="py-2.5 px-4 text-right font-mono text-slate-800">
                                    {fmtMoney(row.valor_extrato)}
                                  </td>
                                  <td className="py-2.5 px-4 text-right font-mono text-slate-800">
                                    {fmtMoney(row.valor_transformado)}
                                  </td>
                                  <td
                                    className={`py-2.5 px-4 text-right font-mono font-bold ${isOk ? "text-emerald-700" : "text-rose-700"
                                      }`}
                                  >
                                    {fmtMoney(row.diferenca)}
                                  </td>
                                  <td className="py-2.5 px-4 text-center">
                                    <span
                                      className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-[10px] font-bold ${isOk
                                        ? "bg-emerald-100 text-emerald-800"
                                        : "bg-rose-100 text-rose-800"
                                        }`}
                                    >
                                      {isOk ? "✓ OK" : "DIVERGENTE"}
                                    </span>
                                  </td>
                                </tr>
                                {isOpen &&
                                  renderDayDrilldown(
                                    row.date_br,
                                    (assocResult.extrato_items || []).filter((e) => e.date === row.date),
                                    assocResult.transformado.filter((t) => t.date === row.date),
                                    "Transformado"
                                  )}
                              </React.Fragment>
                            );
                          })}
                      </tbody>
                    </table>
                  </div>
                ) : assocSubTab === "transformado" ? (
                  <div className="overflow-x-auto max-h-[520px]">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-900 text-white uppercase tracking-wider font-bold sticky top-0">
                        <tr>
                          <th className="py-2.5 px-4 text-center w-28">DATA</th>
                          <th className="py-2.5 px-3 text-center w-28">TIPO</th>
                          <th className="py-2.5 px-4">HISTÓRICO TRANSFORMADO</th>
                          <th className="py-2.5 px-4 text-right w-36">VALOR</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {assocResult.transformado
                          .filter((row) => {
                            if (assocOriginFilter !== "ALL" && row.origin !== assocOriginFilter) return false;
                            if (assocSearch.trim()) {
                              const q = assocSearch.trim().toLowerCase();
                              return (
                                row.history.toLowerCase().includes(q) ||
                                row.date_br.includes(q) ||
                                (row.source_file || "").toLowerCase().includes(q)
                              );
                            }
                            return true;
                          })
                          .map((row, idx) => (
                            <tr key={`${row.date}_${idx}`} className="hover:bg-slate-50">
                              <td className="py-2.5 px-4 text-center font-mono text-slate-700">{row.date_br}</td>
                              <td className="py-2.5 px-3 text-center">
                                <span
                                  className={`inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-bold ${row.origin === "RECEBIMENTO"
                                    ? "bg-emerald-100 text-emerald-800"
                                    : row.origin === "PAGAMENTO"
                                      ? "bg-rose-100 text-rose-800"
                                      : "bg-slate-100 text-slate-600"
                                    }`}
                                >
                                  {row.origin}
                                </span>
                              </td>
                              <td className="py-2.5 px-4 text-slate-800 font-medium">{row.history}</td>
                              <td
                                className={`py-2.5 px-4 text-right font-mono font-bold ${row.amount < 0
                                  ? "text-rose-700"
                                  : row.amount > 0
                                    ? "text-emerald-700"
                                    : "text-slate-600"
                                  }`}
                              >
                                {fmtMoney(row.amount)}
                              </td>
                            </tr>
                          ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="overflow-x-auto max-h-[520px]">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-900 text-white uppercase tracking-wider font-bold sticky top-0">
                        <tr>
                          <th className="py-2.5 px-4">HISTÓRICO</th>
                          <th className="py-2.5 px-4 text-center w-28">DATA</th>
                          <th className="py-2.5 px-4 text-right w-32">DÉBITO</th>
                          <th className="py-2.5 px-4 text-right w-32">CRÉDITO</th>
                          <th className="py-2.5 px-4 w-48">ARQUIVO ORIGEM</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {assocResult.consolidado
                          .filter((row) => {
                            if (!assocSearch.trim()) return true;
                            const q = assocSearch.trim().toLowerCase();
                            return (
                              row.history.toLowerCase().includes(q) ||
                              row.date_br.includes(q) ||
                              row.source_file.toLowerCase().includes(q)
                            );
                          })
                          .map((row, idx) => (
                            <tr key={`${row.date}_${idx}`} className="hover:bg-slate-50">
                              <td className="py-2.5 px-4 text-slate-800">{row.history}</td>
                              <td className="py-2.5 px-4 text-center font-mono text-slate-700">{row.date_br}</td>
                              <td className="py-2.5 px-4 text-right font-mono text-emerald-700">
                                {row.debit ? fmtMoney(row.debit) : "—"}
                              </td>
                              <td className="py-2.5 px-4 text-right font-mono text-rose-700">
                                {row.credit ? fmtMoney(row.credit) : "—"}
                              </td>
                              <td className="py-2.5 px-4 text-[11px] text-slate-500 truncate max-w-[200px]" title={row.source_file}>
                                {row.source_file}
                              </td>
                            </tr>
                          ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}

      {/* TAB 4C: EMPRESAS ESPECÍFICAS — CONDOMÍNIO (CONSOLIDADO × EXTRATOS POR CONDOMÍNIO) */}
      {tab === "company" && selectedCompany === "CONDOMINIO" && (
        <CondominioReconciliationPanel />
      )}

      {/* TAB 4D: EMPRESAS ESPECÍFICAS — MARIA DO BOLO */}
      {tab === "company" && selectedCompany === "MARIA_DO_BOLO" && (
        <MariaDoBoloPanel />
      )}
    </div>
  );
}
