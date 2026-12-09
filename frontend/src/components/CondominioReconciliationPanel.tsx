"use client";

import React, { useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Building2,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  FileSpreadsheet,
  FileText,
  Layers,
  Loader2,
  Search,
  Sparkles,
  Trash2,
  UploadCloud,
  X,
} from "lucide-react";
import {
  AccountingMappingRule,
  CondominioEncontradoRow,
  CondominioItemResult,
  CondominioProcessResult,
  exportCondominioExcel,
  processCondominioReconciliation,
  saveCompanyRun,
} from "@/lib/api";
import CompanyExtrasBar from "./CompanyExtrasBar";

interface CondoUploadEntry {
  id: string;
  file: File;
  name: string;
}

const fmtMoney = (val: string | number) => {
  const n = Number(val || 0);
  return n.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
};

function HistoryBreakdown({ entries }: { entries: CondominioEncontradoRow[] }) {
  const groups = new Map<string, { date: string; dateLabel: string; label: string; kind: string; count: number; cents: number }>();
  for (const entry of entries) {
    const items = entry.consolidated_items?.length ? entry.consolidated_items : [{
      amount: entry.amount,
      history: entry.consolidated_history,
      history_label: entry.consolidated_items_count > 1 ? "Composição sem detalhes" : undefined,
    }];
    for (const item of items) {
      const label = item.history_label || item.history || "Histórico não identificado";
      const cents = Math.round(item.amount * 100);
      const kind = cents < 0 ? "Saída" : "Entrada";
      const normalized = label.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
      const key = JSON.stringify([entry.date, normalized, kind]);
      const group = groups.get(key) ?? { date: entry.date, dateLabel: entry.date_br, label, kind, count: 0, cents: 0 };
      group.count += 1;
      group.cents += cents;
      groups.set(key, group);
    }
  }
  const rows = Array.from(groups.entries()).sort(([, a], [, b]) => (
    a.date.localeCompare(b.date) || a.label.localeCompare(b.label, "pt-BR") || a.kind.localeCompare(b.kind)
  ));
  return (
    <section className="overflow-hidden rounded-xl border border-slate-200">
      <h5 className="border-b border-slate-200 bg-slate-50 px-4 py-3 text-xs font-bold text-slate-900">
        Composição conciliada por histórico
      </h5>
      {rows.length ? (
        <div className="overflow-x-auto">
          <table aria-label="Composição conciliada por histórico" className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-600">
              <tr>
                <th scope="col" className="px-4 py-2">Data do extrato</th>
                <th scope="col" className="px-4 py-2">Histórico resumido</th>
                <th scope="col" className="px-4 py-2">Tipo</th>
                <th scope="col" className="px-4 py-2 text-right">Itens</th>
                <th scope="col" className="px-4 py-2 text-right">Subtotal</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {rows.map(([key, row]) => (
                <tr key={key}>
                  <td className="whitespace-nowrap px-4 py-2.5">{row.dateLabel}</td>
                  <td className="px-4 py-2.5 font-semibold text-slate-900">{row.label}</td>
                  <td className="px-4 py-2.5">{row.kind}</td>
                  <td className="px-4 py-2.5 text-right">{row.count}</td>
                  <td className="whitespace-nowrap px-4 py-2.5 text-right font-mono font-semibold">{fmtMoney(row.cents / 100)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <p className="p-4 text-xs text-slate-600">A composição por histórico aparece quando há itens conciliados.</p>}
    </section>
  );
}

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

function recalcResultSummary(condos: CondominioItemResult[], base: CondominioProcessResult): CondominioProcessResult {
  const updatedCondos = condos.map((c) => {
    const enc = c.encontrados || [];
    const props = c.propostas || [];
    const rends = c.rendimentos || [];
    const nenc = c.nao_encontrados || [];
    const totalExt = enc.length + props.length + rends.length + nenc.length;
    const valEnc = Number(enc.reduce((acc, x) => acc + Number(x.amount || 0), 0).toFixed(2));
    const valProp = Number(props.reduce((acc, x) => acc + Number(x.amount || 0), 0).toFixed(2));
    const valRend = Number(rends.reduce((acc, x) => acc + Number(x.amount || 0), 0).toFixed(2));
    const valNenc = Number(nenc.reduce((acc, x) => acc + Number(x.amount || 0), 0).toFixed(2));
    const valTotal = Number((valEnc + valProp + valRend + valNenc).toFixed(2));
    const pct = totalExt > 0 ? Number((((enc.length + rends.length) / totalExt) * 100).toFixed(1)) : 0;
    return {
      ...c,
      summary: {
        total_extrato: totalExt,
        encontrados_count: enc.length,
        propostas_count: props.length,
        rendimentos_count: rends.length,
        nao_encontrados_count: nenc.length,
        valor_total_extrato: valTotal,
        valor_encontrados: valEnc,
        valor_propostas: valProp,
        valor_rendimentos: valRend,
        valor_nao_encontrados: valNenc,
        pct_encontrados: pct,
      },
    };
  });

  const totExt = updatedCondos.reduce((s, c) => s + c.summary.total_extrato, 0);
  const totEnc = updatedCondos.reduce((s, c) => s + c.summary.encontrados_count, 0);
  const totProp = updatedCondos.reduce((s, c) => s + (c.summary.propostas_count || 0), 0);
  const totRend = updatedCondos.reduce((s, c) => s + (c.summary.rendimentos_count || 0), 0);
  const totNenc = updatedCondos.reduce((s, c) => s + c.summary.nao_encontrados_count, 0);
  const valEncAll = Number(updatedCondos.reduce((s, c) => s + c.summary.valor_encontrados, 0).toFixed(2));
  const valNencAll = Number(updatedCondos.reduce((s, c) => s + c.summary.valor_nao_encontrados, 0).toFixed(2));
  const pctAll = totExt > 0 ? Number((((totEnc + totRend) / totExt) * 100).toFixed(1)) : 0;

  return {
    ...base,
    summary: {
      total_condominios: updatedCondos.length,
      total_extrato_rows: totExt,
      total_encontrados: totEnc,
      total_propostas: totProp,
      total_rendimentos: totRend,
      total_nao_encontrados: totNenc,
      valor_encontrados: valEncAll,
      valor_nao_encontrados: valNencAll,
      pct_encontrados: pctAll,
    },
    condominios: updatedCondos,
  };
}

export default function CondominioReconciliationPanel() {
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
  const [activeRunId, setActiveRunId] = useState<string>("");
  const [runsRefresh, setRunsRefresh] = useState(0);
  const [mappingRules, setMappingRules] = useState<AccountingMappingRule[]>([]);
  const [activeTab, setActiveTab] = useState<string>("RESUMO");
  const [sectionFilter, setSectionFilter] = useState<"ALL" | "FOUND" | "PROPOSALS" | "MISSING" | "HISTORY">("ALL");
  const [expandedPropId, setExpandedPropId] = useState<string | null>(null);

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
    setExpandedPropId(null);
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
      setExpandedPropId(null);
      // Auto-save session for 3 days
      try {
        const saved = await saveCompanyRun({
          company_key: "CONDOMINIO",
          title: `${res.consolidated_filename} (${res.condominios.map((c) => c.name).join(", ")})`,
          summary_text: `${res.summary.total_encontrados} encontrados, ${res.summary.total_nao_encontrados} não encontrados`,
          payload: res,
        });
        setActiveRunId(saved.id);
        setRunsRefresh((n) => n + 1);
      } catch {
        // non-blocking
      }
      const propInfo =
        (res.summary.total_propostas || 0) > 0
          ? `, ${res.summary.total_propostas} proposta(s) para aprovação`
          : "";
      const rendInfo =
        (res.summary.total_rendimentos || 0) > 0
          ? `, ${res.summary.total_rendimentos} direto(s) para Lançamento`
          : "";
      setSuccessMsg(
        `Conciliação concluída! ${res.summary.total_condominios} condomínio(s): ` +
          `${res.summary.total_encontrados} encontrado(s)${propInfo}${rendInfo} e ` +
          `${res.summary.total_nao_encontrados} não encontrado(s).`
      );
    } catch (err: any) {
      setError(err?.message || "Erro ao processar conciliação de Condomínio.");
    } finally {
      setProcessing(false);
    }
  };

  const handleApproveProposal = (condoIdx: number, propId: string) => {
    if (!result) return;
    const nextCondos = result.condominios.map((c, idx) => {
      if (idx !== condoIdx) return c;
      const prop = (c.propostas || []).find((p) => p.id === propId);
      if (!prop) return c;
      return {
        ...c,
        propostas: (c.propostas || []).filter((p) => p.id !== propId),
        encontrados: [
          ...c.encontrados,
          {
            date: prop.date,
            date_br: prop.date_br,
            extrato_history: prop.extrato_history,
            amount: prop.amount,
            match_type: `Aprovado • ${prop.match_type}`,
            consolidated_date: prop.consolidated_date,
            consolidated_date_br: prop.consolidated_date_br,
            consolidated_history: prop.consolidated_history,
            consolidated_items_count: prop.consolidated_items_count,
            consolidated_items: prop.proposed_items,
          },
        ],
      };
    });
    setResult(recalcResultSummary(nextCondos, result));
  };

  const handleRejectProposal = (condoIdx: number, propId: string) => {
    if (!result) return;
    const nextCondos = result.condominios.map((c, idx) => {
      if (idx !== condoIdx) return c;
      const prop = (c.propostas || []).find((p) => p.id === propId);
      if (!prop) return c;
      return {
        ...c,
        propostas: (c.propostas || []).filter((p) => p.id !== propId),
        nao_encontrados: [
          ...c.nao_encontrados,
          {
            date: prop.date,
            date_br: prop.date_br,
            extrato_history: prop.extrato_history,
            amount: prop.amount,
            reason: "Não encontrado no relatório consolidado",
            observation: `Proposta rejeitada (${prop.match_type})`,
          },
        ],
      };
    });
    setResult(recalcResultSummary(nextCondos, result));
  };

  const handleApproveAllProposals = (condoIdx: number) => {
    if (!result) return;
    const nextCondos = result.condominios.map((c, idx) => {
      if (idx !== condoIdx) return c;
      const props = c.propostas || [];
      if (props.length === 0) return c;
      return {
        ...c,
        propostas: [],
        encontrados: [
          ...c.encontrados,
          ...props.map((prop) => ({
            date: prop.date,
            date_br: prop.date_br,
            extrato_history: prop.extrato_history,
            amount: prop.amount,
            match_type: `Aprovado • ${prop.match_type}`,
            consolidated_date: prop.consolidated_date,
            consolidated_date_br: prop.consolidated_date_br,
            consolidated_history: prop.consolidated_history,
            consolidated_items_count: prop.consolidated_items_count,
            consolidated_items: prop.proposed_items,
          })),
        ],
      };
    });
    setResult(recalcResultSummary(nextCondos, result));
  };

  const persistUpdatedResult = (updated: CondominioProcessResult) => {
    setResult(updated);
    if (activeRunId) {
      void saveCompanyRun({
        id: activeRunId,
        company_key: "CONDOMINIO",
        title: `${updated.consolidated_filename} (${updated.condominios.map((c) => c.name).join(", ")})`,
        summary_text: `${updated.summary.total_encontrados} encontrados, ${updated.summary.total_nao_encontrados} não encontrados`,
        payload: updated,
      }).catch(() => {});
    }
  };

  const handleUpdateMissingIdentification = (condoIdx: number, missingIdx: number, text: string) => {
    if (!result) return;
    const nextCondos = result.condominios.map((c, idx) => {
      if (idx !== condoIdx) return c;
      return {
        ...c,
        nao_encontrados: c.nao_encontrados.map((item, mi) =>
          mi === missingIdx ? { ...item, user_identification: text } : item
        ),
      };
    });
    persistUpdatedResult({ ...result, condominios: nextCondos });
  };

  const handleExportErpCsv = () => {
    if (!result) return;
    const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const findRule = (hist: string) => {
      const norm = hist.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
      return mappingRules.find((r) => r.keyword && norm.includes(r.keyword.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase()));
    };
    const header = ["Data", "Conta Débito", "Conta Crédito", "Valor", "Histórico", "Condomínio", "Situação"];
    const rows: string[][] = [];
    for (const condo of result.condominios) {
      for (const enc of condo.encontrados || []) {
        const comps = enc.consolidated_items?.length ? enc.consolidated_items : [{ date_br: enc.date_br, history: enc.consolidated_history || enc.extrato_history, amount: enc.amount }];
        for (const c of comps) {
          const rule = findRule(c.history || "");
          rows.push([
            enc.date_br,
            rule?.debit_account || "",
            rule?.credit_account || "",
            Number(c.amount || 0).toFixed(2).replace(".", ","),
            rule?.standard_history || c.history || "",
            condo.name,
            "ENCONTRADO",
          ]);
        }
      }
      for (const rend of condo.rendimentos || []) {
        const rule = findRule(rend.extrato_history || "");
        rows.push([
          rend.date_br,
          rule?.debit_account || "",
          rule?.credit_account || "",
          Number(rend.amount || 0).toFixed(2).replace(".", ","),
          rule?.standard_history || rend.extrato_history || "",
          condo.name,
          rend.status || "DIRETO EXTRATO",
        ]);
      }
    }
    const csv = "\uFEFF" + [header, ...rows].map((r) => r.map(esc).join(";")).join("\r\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "Condominios_Importacao_ERP.csv";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  const handleExportExcel = async () => {
    if (!result) return;
    setExporting(true);
    setError(null);
    try {
      const payloadWithRules = mappingRules.length > 0 ? { ...result, mapping_rules: mappingRules } : result;
      const blob = await exportCondominioExcel(payloadWithRules as any);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "Condominios_Conciliacao_Lancamento.xlsx";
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
      <CompanyExtrasBar
        companyKey="CONDOMINIO"
        activeRunId={activeRunId}
        refreshTrigger={runsRefresh}
        onRulesChanged={setMappingRules}
        onLoadSavedRun={(runId, payload) => {
          setActiveRunId(runId);
          setResult(payload);
          setActiveTab(payload?.condominios?.length > 0 ? "CONDO_0" : "RESUMO");
          setError(null);
        }}
        onClearActiveRun={() => {
          setActiveRunId("");
          setResult(null);
        }}
      />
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
                  Combinações + Aba Lançamento
                </span>
              </div>
              <p className="text-xs text-slate-500 mt-0.5">
                Envie o <strong>Relatório Consolidado</strong> e os <strong>extratos de cada condomínio</strong>. O sistema identifica pares exatos e busca combinações em todas as datas do consolidado para aprovação. Movimentações de <strong>Aplic Aut Mais</strong> e tarifas de <strong>Tar/Custas Cobrança</strong> vão direto para a aba <strong>Lançamento</strong>.
              </p>
            </div>
          </div>
        </div>

        <form onSubmit={handleProcess} className="space-y-5">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            {/* Passo 1 */}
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

            {/* Passo 2 */}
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
                    Procurando movimentações e combinações...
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
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={handleExportErpCsv}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-indigo-200 bg-indigo-50 px-3.5 py-2.5 text-xs font-extrabold text-indigo-800 hover:bg-indigo-100 transition"
                >
                  <FileSpreadsheet className="h-4 w-4" />
                  Baixar CSV (Importação ERP)
                </button>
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
                  Baixar Excel (Resumo + Lançamento + Abas)
                </button>
              </div>
            )}
          </div>
        </form>
      </div>

      {/* Resultados */}
      {result && (
        <div className="space-y-5">
          {/* KPIs */}
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-2xs">
              <p className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                Condomínios
              </p>
              <p className="mt-1 text-2xl font-black text-slate-900">
                {result.summary.total_condominios}
              </p>
              <p className="text-[11px] text-slate-500 mt-0.5">
                {result.summary.total_extrato_rows} lanç. nos extratos
              </p>
            </div>

            <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-4 shadow-2xs">
              <p className="text-[10px] font-bold uppercase tracking-wider text-emerald-700">
                Encontrados
              </p>
              <p className="mt-1 text-2xl font-black text-emerald-800">
                {result.summary.total_encontrados}
              </p>
              <p className="text-[11px] text-emerald-700 font-semibold mt-0.5">
                {fmtMoney(result.summary.valor_encontrados)}
              </p>
            </div>

            <div className="rounded-xl border border-amber-200 bg-amber-50/60 p-4 shadow-2xs">
              <p className="text-[10px] font-bold uppercase tracking-wider text-amber-800">
                Propostas p/ Aprovar
              </p>
              <p className="mt-1 text-2xl font-black text-amber-900">
                {result.summary.total_propostas || 0}
              </p>
              <p className="text-[11px] text-amber-700 font-semibold mt-0.5">
                Combinações em todas as datas
              </p>
            </div>

            <div className="rounded-xl border border-blue-200 bg-blue-50/50 p-4 shadow-2xs">
              <p className="text-[10px] font-bold uppercase tracking-wider text-blue-700">
                Direto para Lançamento
              </p>
              <p className="mt-1 text-2xl font-black text-blue-900">
                {result.summary.total_rendimentos || 0}
              </p>
              <p className="text-[11px] text-blue-700 font-semibold mt-0.5">
                Aplic. Aut. e tarifas
              </p>
            </div>

            <div className="rounded-xl border border-rose-200 bg-rose-50/50 p-4 shadow-2xs">
              <p className="text-[10px] font-bold uppercase tracking-wider text-rose-700">
                Não Encontrados
              </p>
              <p className="mt-1 text-2xl font-black text-rose-800">
                {result.summary.total_nao_encontrados}
              </p>
              <p className="text-[11px] text-rose-700 font-semibold mt-0.5">
                {fmtMoney(result.summary.valor_nao_encontrados)}
              </p>
            </div>
          </div>

          {/* Barra de Abas */}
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
                const pCount = (c.propostas || []).length;
                return (
                  <button
                    key={key}
                    type="button"
                    onClick={() => {
                      setActiveTab(key);
                      setSectionFilter("ALL");
                    }}
                    className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-extrabold transition ${
                      isAct
                        ? "bg-indigo-600 text-white shadow-xs"
                        : "bg-white text-slate-700 border border-slate-200 hover:bg-slate-100"
                    }`}
                  >
                    <Building2 className="h-3.5 w-3.5" />
                    <span>{c.name}</span>
                    <span
                      className={`rounded-full px-1.5 py-0.2 text-[10px] font-black ${
                        isAct ? "bg-white/20 text-white" : "bg-emerald-100 text-emerald-800"
                      }`}
                    >
                      {c.summary.encontrados_count}✓
                    </span>
                    {pCount > 0 && (
                      <span
                        className={`rounded-full px-1.5 py-0.2 text-[10px] font-black ${
                          isAct ? "bg-amber-300 text-amber-950" : "bg-amber-100 text-amber-800"
                        }`}
                        title={`${pCount} proposta(s) para aprovação`}
                      >
                        {pCount}?
                      </span>
                    )}
                    {c.summary.nao_encontrados_count > 0 && (
                      <span
                        className={`rounded-full px-1.5 py-0.2 text-[10px] font-black ${
                          isAct ? "bg-rose-400/30 text-white" : "bg-rose-100 text-rose-800"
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

            {/* ABA: RESUMO */}
            {activeTab === "RESUMO" && (
              <div className="p-5 overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-200 text-[11px] uppercase tracking-wider text-slate-500">
                      <th className="py-2.5 pr-3 font-extrabold">Condomínio</th>
                      <th className="py-2.5 px-3 font-extrabold">Extrato</th>
                      <th className="py-2.5 px-3 text-center font-extrabold">Lanç.</th>
                      <th className="py-2.5 px-3 text-center font-extrabold text-emerald-700">Encontrados</th>
                      <th className="py-2.5 px-3 text-center font-extrabold text-amber-700">Propostas</th>
                      <th className="py-2.5 px-3 text-center font-extrabold text-blue-700">Aplic. Aut. e tarifas</th>
                      <th className="py-2.5 px-3 text-center font-extrabold text-rose-700">Não Encontrados</th>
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
                        <td className="py-3 px-3 text-slate-500 max-w-[240px] truncate" title={c.filename}>
                          {c.filename}
                        </td>
                        <td className="py-3 px-3 text-center font-bold text-slate-800">{c.summary.total_extrato}</td>
                        <td className="py-3 px-3 text-center">
                          <span className="inline-flex rounded-full bg-emerald-100 px-2.5 py-0.5 text-[11px] font-extrabold text-emerald-800">
                            {c.summary.encontrados_count}
                          </span>
                        </td>
                        <td className="py-3 px-3 text-center">
                          <span className="inline-flex rounded-full bg-amber-100 px-2.5 py-0.5 text-[11px] font-extrabold text-amber-800">
                            {c.summary.propostas_count || 0}
                          </span>
                        </td>
                        <td className="py-3 px-3 text-center">
                          <span className="inline-flex rounded-full bg-blue-100 px-2.5 py-0.5 text-[11px] font-extrabold text-blue-800">
                            {c.summary.rendimentos_count || 0}
                          </span>
                        </td>
                        <td className="py-3 px-3 text-center">
                          <span
                            className={`inline-flex rounded-full px-2.5 py-0.5 text-[11px] font-extrabold ${
                              c.summary.nao_encontrados_count > 0
                                ? "bg-rose-100 text-rose-800"
                                : "bg-emerald-100 text-emerald-800"
                            }`}
                          >
                            {c.summary.nao_encontrados_count}
                          </span>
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
                    <h4 className="text-sm font-black text-slate-900">{selectedCondo.name}</h4>
                    <p className="text-[11px] text-slate-500">
                      Extrato: <strong>{selectedCondo.filename}</strong> •{" "}
                      {selectedCondo.summary.total_extrato} lançamento(s)
                    </p>
                  </div>

                  <div className="inline-flex flex-wrap rounded-lg bg-slate-100 p-0.5 text-[11px] font-bold">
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
                      onClick={() => setSectionFilter("PROPOSALS")}
                      className={`rounded-md px-2.5 py-1 transition ${
                        sectionFilter === "PROPOSALS" ? "bg-white text-amber-800 shadow-2xs" : "text-slate-600"
                      }`}
                    >
                      Propostas ({(selectedCondo.propostas || []).length})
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
                      onClick={() => setSectionFilter("HISTORY")}
                      aria-pressed={sectionFilter === "HISTORY"}
                      className={`rounded-md px-2.5 py-1 transition ${sectionFilter === "HISTORY" ? "bg-white text-indigo-700 shadow-2xs" : "text-slate-600"}`}
                    >
                      Por histórico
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

                {sectionFilter === "HISTORY" && <HistoryBreakdown entries={selectedCondo.encontrados} />}

                {/* Seção 0: PROPOSTAS PARA APROVAÇÃO (combinações em outra data) */}
                {(sectionFilter === "ALL" || sectionFilter === "PROPOSALS") &&
                  (selectedCondo.propostas || []).length > 0 && (
                    <div className="rounded-xl border-2 border-amber-300 bg-amber-50/40 overflow-hidden">
                      <div className="bg-amber-100/80 px-4 py-2.5 border-b border-amber-200 flex flex-wrap items-center justify-between gap-2">
                        <span className="text-xs font-extrabold text-amber-950 flex items-center gap-1.5">
                          <Sparkles className="h-4 w-4 text-amber-700" />
                          Propostas de Combinação em Data Diferente — Aguardando Aprovação (
                          {(selectedCondo.propostas || []).length})
                        </span>
                        <button
                          type="button"
                          onClick={() => handleApproveAllProposals(selectedCondoIndex)}
                          className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1 text-[11px] font-extrabold text-white hover:bg-emerald-700 transition"
                        >
                          <Check className="h-3.5 w-3.5" />
                          Aprovar Todas
                        </button>
                      </div>

                      <div className="divide-y divide-amber-200/80 bg-white">
                        {(selectedCondo.propostas || []).map((prop) => {
                          const isExp = expandedPropId === prop.id;
                          return (
                            <div key={prop.id} className="p-3.5 space-y-2.5">
                              <div className="flex flex-wrap items-center justify-between gap-3">
                                <div className="min-w-0 flex-1 space-y-1">
                                  <div className="flex flex-wrap items-center gap-2 text-xs">
                                    <span className="font-mono font-bold text-slate-700">{prop.date_br}</span>
                                    <span className="font-extrabold text-slate-900">{prop.extrato_history}</span>
                                    <span
                                      className={`font-mono font-black ${
                                        prop.amount < 0 ? "text-rose-700" : "text-emerald-700"
                                      }`}
                                    >
                                      {fmtMoney(prop.amount)}
                                    </span>
                                  </div>
                                  <div className="flex flex-wrap items-center gap-2 text-[11px] text-amber-900">
                                    <span className="rounded-full bg-amber-100 px-2 py-0.5 font-extrabold">
                                      {prop.match_type}
                                    </span>
                                    <button
                                      type="button"
                                      onClick={() => setExpandedPropId(isExp ? null : prop.id)}
                                      className="inline-flex items-center gap-1 font-bold text-indigo-700 hover:underline"
                                    >
                                      {isExp ? (
                                        <ChevronDown className="h-3.5 w-3.5" />
                                      ) : (
                                        <ChevronRight className="h-3.5 w-3.5" />
                                      )}
                                      Ver {prop.consolidated_items_count} lançamento(s) combinado(s)
                                    </button>
                                  </div>
                                </div>

                                <div className="flex items-center gap-2 shrink-0">
                                  <button
                                    type="button"
                                    onClick={() => handleApproveProposal(selectedCondoIndex, prop.id)}
                                    className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-extrabold text-white hover:bg-emerald-700 transition"
                                  >
                                    <Check className="h-3.5 w-3.5" />
                                    Aprovar
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => handleRejectProposal(selectedCondoIndex, prop.id)}
                                    className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-bold text-rose-700 hover:bg-rose-100 transition"
                                  >
                                    <X className="h-3.5 w-3.5" />
                                    Rejeitar
                                  </button>
                                </div>
                              </div>

                              {isExp && prop.proposed_items && prop.proposed_items.length > 0 && (
                                <div className="rounded-lg border border-slate-200 bg-slate-50 p-2.5 max-h-52 overflow-y-auto">
                                  <table className="w-full text-[11px]">
                                    <thead>
                                      <tr className="text-slate-500 border-b border-slate-200">
                                        <th className="py-1 pr-2 text-left">Data Consol.</th>
                                        <th className="py-1 px-2 text-left">Histórico no Consolidado</th>
                                        <th className="py-1 pl-2 text-right">Valor</th>
                                      </tr>
                                    </thead>
                                    <tbody className="divide-y divide-slate-200/60">
                                      {prop.proposed_items.map((pi, piIdx) => (
                                        <tr key={piIdx}>
                                          <td className="py-1 pr-2 font-mono whitespace-nowrap">{pi.date_br}</td>
                                          <td className="py-1 px-2 text-slate-700">
                                            {pi.history_label && pi.history_label !== pi.history && (
                                              <p className="font-semibold text-slate-900">{pi.history_label}</p>
                                            )}
                                            {pi.history}
                                          </td>
                                          <td className="py-1 pl-2 text-right font-mono font-bold whitespace-nowrap">
                                            {fmtMoney(pi.amount)}
                                          </td>
                                        </tr>
                                      ))}
                                    </tbody>
                                  </table>
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}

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
                      <div className="overflow-auto max-h-[65vh]">
                        <table className="w-full text-left text-xs">
                          <thead className="sticky top-0 z-10 bg-slate-50 border-b border-slate-200 text-[11px] text-slate-500 uppercase shadow-2xs">
                            <tr>
                              <th className="py-2 px-3 font-extrabold">Data Extrato</th>
                              <th className="py-2 px-3 font-extrabold">Histórico no Extrato</th>
                              <th className="py-2 px-3 text-right font-extrabold">Valor</th>
                              <th className="py-2 px-3 font-extrabold">Vínculo</th>
                              <th className="py-2 px-3 font-extrabold">Data Consol.</th>
                              <th className="py-2 px-3 font-extrabold">Composição no consolidado</th>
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
                                  {row.consolidated_items?.length ? (
                                    <ul className="divide-y divide-slate-100">
                                      {row.consolidated_items.map((item, index) => (
                                        <li key={index} className="flex items-start justify-between gap-3 py-1.5">
                                          <div>
                                            {item.history_label && item.history_label !== item.history && (
                                              <p className="font-semibold text-slate-900">{item.history_label}</p>
                                            )}
                                            <span className="mr-2 whitespace-nowrap font-medium">{item.date_br}</span>{item.history}
                                          </div>
                                          <span className="whitespace-nowrap font-mono font-semibold text-slate-800">{fmtMoney(item.amount)}</span>
                                        </li>
                                      ))}
                                    </ul>
                                  ) : <p>{row.consolidated_history}</p>}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    ) : (
                      <p className="p-4 text-xs text-slate-500">
                        Nenhum lançamento encontrado automaticamente no relatório consolidado.
                      </p>
                    )}
                  </div>
                )}

                {/* Seção 2: Lançamentos diretos do extrato */}
                {sectionFilter === "ALL" && (selectedCondo.rendimentos || []).length > 0 && (
                  <div className="rounded-xl border border-blue-200 overflow-hidden">
                    <div className="bg-blue-50 px-4 py-2.5 border-b border-blue-200 flex items-center justify-between">
                      <span className="text-xs font-extrabold text-blue-900">
                        Aplic. Aut. Mais e tarifas na aba Lançamento (
                        {(selectedCondo.rendimentos || []).length})
                      </span>
                      <span className="text-xs font-mono font-extrabold text-blue-800">
                        {fmtMoney(selectedCondo.summary.valor_rendimentos || 0)}
                      </span>
                    </div>
                    <div className="overflow-x-auto">
                      <table className="w-full text-left text-xs">
                        <tbody className="divide-y divide-blue-100 bg-white">
                          {(selectedCondo.rendimentos || []).map((row, idx) => (
                            <tr key={idx} className="hover:bg-blue-50/40">
                              <td className="py-2 px-3 font-mono font-bold text-slate-700 whitespace-nowrap w-28">
                                {row.date_br}
                              </td>
                              <td className="py-2 px-3 font-semibold text-slate-900">{row.extrato_history}</td>
                              <td
                                className={`py-2 px-3 text-right font-mono font-extrabold whitespace-nowrap ${
                                  row.amount < 0 ? "text-rose-700" : "text-emerald-700"
                                }`}
                              >
                                {fmtMoney(row.amount)}
                              </td>
                              <td className="py-2 px-3 text-right whitespace-nowrap">
                                <span className="inline-flex rounded-full bg-blue-100 px-2 py-0.5 text-[10px] font-extrabold text-blue-800">
                                  {row.status || "Vai para aba Lançamento"}
                                </span>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {/* Seção 3: Não Encontrados */}
                {(sectionFilter === "ALL" || sectionFilter === "MISSING") && (
                  <div className="rounded-xl border border-rose-200 overflow-hidden">
                    <div className="bg-rose-50 px-4 py-2.5 border-b border-rose-200 flex items-center justify-between">
                      <span className="text-xs font-extrabold text-rose-900 flex items-center gap-1.5">
                        <AlertTriangle className="h-4 w-4 text-rose-600" />
                        Não Encontrados no Consolidado — Para Identificação ({selectedCondo.nao_encontrados.length})
                      </span>
                      <span className="text-xs font-mono font-extrabold text-rose-800">
                        {fmtMoney(selectedCondo.summary.valor_nao_encontrados)}
                      </span>
                    </div>
                    {selectedCondo.nao_encontrados.length > 0 ? (
                      <div className="overflow-auto max-h-[65vh]">
                        <table className="w-full text-left text-xs">
                          <thead className="sticky top-0 z-10 bg-slate-50 border-b border-slate-200 text-[11px] text-slate-500 uppercase shadow-2xs">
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
                                <td className="py-2.5 px-3 text-amber-800 font-medium space-y-1.5 min-w-[220px]">
                                  {row.observation && (
                                    <p className="text-[11px] text-amber-800">{row.observation}</p>
                                  )}
                                  <input
                                    type="text"
                                    value={row.user_identification || ""}
                                    onChange={(e) =>
                                      handleUpdateMissingIdentification(selectedCondoIndex, idx, e.target.value)
                                    }
                                    placeholder="Identificar / classificar p/ aba Lançamento..."
                                    className="w-full rounded border border-slate-300 bg-white px-2 py-1 text-[11px] text-slate-800 focus:border-indigo-500 focus:outline-none"
                                  />
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    ) : (
                      <p className="p-4 text-xs font-bold text-emerald-700">
                        Nenhum lançamento ausente neste condomínio!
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
                    Nenhum lançamento pendente — 100% conciliado!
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
