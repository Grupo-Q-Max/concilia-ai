"use client";

import React, { useEffect, useState } from "react";
import {
  BookOpen,
  CalendarPlus,
  ChevronDown,
  ChevronUp,
  Clock,
  Loader2,
  Plus,
  Trash2,
} from "lucide-react";
import {
  AccountingMappingRule,
  CompanyRoutineRunSummary,
  createMappingRule,
  deleteCompanyRun,
  deleteMappingRule,
  extendCompanyRun,
  getCompanyRun,
  listCompanyRuns,
  listMappingRules,
} from "@/lib/api";

interface Props {
  companyKey: "CONDOMINIO" | "MARIA_DO_BOLO" | "ELYON" | "ASSOCIACOES";
  activeRunId: string;
  onLoadSavedRun: (runId: string, payload: any) => void;
  onClearActiveRun: () => void;
  onRulesChanged?: (rules: AccountingMappingRule[]) => void;
  refreshTrigger?: number;
}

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

export default function CompanyExtrasBar({
  companyKey,
  activeRunId,
  onLoadSavedRun,
  onClearActiveRun,
  onRulesChanged,
  refreshTrigger = 0,
}: Props) {
  const [runs, setRuns] = useState<CompanyRoutineRunSummary[]>([]);
  const [loadingRuns, setLoadingRuns] = useState(false);
  const [extending, setExtending] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const [rulesOpen, setRulesOpen] = useState(false);
  const [rules, setRules] = useState<AccountingMappingRule[]>([]);
  const [kw, setKw] = useState("");
  const [debAcc, setDebAcc] = useState("");
  const [credAcc, setCredAcc] = useState("");
  const [savingRule, setSavingRule] = useState(false);

  const loadRuns = async () => {
    setLoadingRuns(true);
    try {
      const list = await listCompanyRuns(companyKey);
      setRuns(list);
    } catch {
      // non-blocking
    } finally {
      setLoadingRuns(false);
    }
  };

  const loadRules = async () => {
    try {
      const list = await listMappingRules(companyKey);
      setRules(list);
      onRulesChanged?.(list);
    } catch {
      // non-blocking
    }
  };

  useEffect(() => {
    void loadRuns();
    void loadRules();
  }, [companyKey, refreshTrigger]);

  const activeRun = runs.find((r) => r.id === activeRunId) || null;

  const handleSelectRun = async (id: string) => {
    if (!id) {
      onClearActiveRun();
      return;
    }
    try {
      const full = await getCompanyRun(id);
      onLoadSavedRun(id, full.payload);
    } catch (err: any) {
      setNotice(err?.message || "Não foi possível abrir esta sessão.");
    }
  };

  const handleExtend = async () => {
    if (!activeRunId) return;
    setExtending(true);
    try {
      const upd = await extendCompanyRun(activeRunId, 3);
      setRuns((prev) => prev.map((r) => (r.id === activeRunId ? { ...r, ...upd } : r)));
      setNotice(`Prazo prorrogado em +3 dias! Salvo até ${formatExpiryFull(upd.expires_at)}.`);
      setTimeout(() => setNotice(null), 5000);
    } catch (err: any) {
      setNotice(err?.message || "Erro ao prorrogar prazo.");
    } finally {
      setExtending(false);
    }
  };

  const handleDelete = async () => {
    if (!activeRunId) return;
    if (!window.confirm("Excluir esta sessão salva?")) return;
    setDeleting(true);
    try {
      await deleteCompanyRun(activeRunId);
      setRuns((prev) => prev.filter((r) => r.id !== activeRunId));
      onClearActiveRun();
      setNotice("Sessão excluída.");
      setTimeout(() => setNotice(null), 4000);
    } catch (err: any) {
      setNotice(err?.message || "Erro ao excluir sessão.");
    } finally {
      setDeleting(false);
    }
  };

  const handleAddRule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!kw.trim()) return;
    setSavingRule(true);
    try {
      const created = await createMappingRule({
        company_key: companyKey,
        keyword: kw.trim(),
        debit_account: debAcc.trim(),
        credit_account: credAcc.trim(),
      });
      const next = [...rules, created];
      setRules(next);
      onRulesChanged?.(next);
      setKw("");
      setDebAcc("");
      setCredAcc("");
    } finally {
      setSavingRule(false);
    }
  };

  const handleDeleteRule = async (id: string) => {
    try {
      await deleteMappingRule(id);
      const next = rules.filter((r) => r.id !== id);
      setRules(next);
      onRulesChanged?.(next);
    } catch {
      // ignore
    }
  };

  return (
    <div className="space-y-2.5">
      {/* Barra de Sessões Salvas (3 dias + Prorrogação) */}
      <div className="bg-white rounded-2xl border border-slate-200 px-4 py-3 shadow-2xs flex flex-wrap items-center gap-2.5">
        <label className="text-xs font-bold text-slate-700 whitespace-nowrap flex items-center gap-1.5">
          <Clock className="w-3.5 h-3.5 text-indigo-600 shrink-0" />
          <span>Sessão salva (3 dias)</span>
        </label>

        <select
          value={activeRunId}
          disabled={loadingRuns || deleting}
          onChange={(e) => void handleSelectRun(e.target.value)}
          className="flex-1 min-w-[200px] max-w-xl border border-slate-300 rounded-lg px-3 py-1.5 text-xs bg-slate-50 text-slate-800 focus:outline-none focus:ring-2 focus:ring-indigo-500"
        >
          <option value="">
            {loadingRuns
              ? "Carregando sessões salvas..."
              : runs.length === 0
              ? "Nenhuma sessão salva (salvas automaticamente por 3 dias)"
              : "+ Nova análise"}
          </option>
          {runs.map((r) => (
            <option key={r.id} value={r.id}>
              {r.title} • {r.created_at ? new Date(r.created_at).toLocaleString("pt-BR") : ""} •{" "}
              {formatRemainingShort(r)}
            </option>
          ))}
        </select>

        {activeRun && (
          <span
            title={`Salvo até ${formatExpiryFull(activeRun.expires_at)}`}
            className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-bold whitespace-nowrap ${
              activeRun.hours_remaining <= 24
                ? "bg-amber-100 text-amber-800 border border-amber-300"
                : "bg-blue-50 text-blue-700 border border-blue-200"
            }`}
          >
            <Clock className="w-3 h-3" />
            <span>{formatRemainingShort(activeRun)}</span>
          </span>
        )}

        <div className="flex items-center gap-2 ml-auto">
          <button
            type="button"
            disabled={!activeRunId || extending || deleting}
            onClick={() => void handleExtend()}
            className="inline-flex items-center gap-1 border border-indigo-200 bg-indigo-50 text-indigo-700 hover:bg-indigo-100 rounded-lg px-2.5 py-1.5 text-xs font-bold disabled:opacity-40 whitespace-nowrap transition"
          >
            {extending ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CalendarPlus className="w-3.5 h-3.5" />}
            <span>+3 dias</span>
          </button>

          <button
            type="button"
            disabled={!activeRunId || deleting}
            onClick={() => void handleDelete()}
            className="border border-rose-200 text-rose-700 hover:bg-rose-50 rounded-lg px-2.5 py-1.5 text-xs font-semibold disabled:opacity-40 whitespace-nowrap transition"
          >
            Excluir
          </button>

          <button
            type="button"
            onClick={() => setRulesOpen((o) => !o)}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold border transition whitespace-nowrap ${
              rulesOpen
                ? "bg-slate-800 text-white border-slate-800"
                : "bg-slate-50 text-slate-700 border-slate-300 hover:bg-slate-100"
            }`}
          >
            <BookOpen className="w-3.5 h-3.5" />
            <span>De-Para Contábil ({rules.length})</span>
            {rulesOpen ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
          </button>
        </div>

        {notice && (
          <div className="w-full text-xs font-semibold text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-lg px-3 py-1.5">
            {notice}
          </div>
        )}
      </div>

      {/* Painel De-Para de Contas Contábeis */}
      {rulesOpen && (
        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-2xs space-y-3">
          <div>
            <h4 className="text-xs font-black text-slate-900">
              Regras De-Para de Conta Contábil (aplicadas automaticamente na exportação Excel)
            </h4>
            <p className="text-[11px] text-slate-500">
              Informe uma palavra-chave do histórico (ex.: <code>Rend Pago Aplic Aut Mais</code>, <code>SALARIO</code>, <code>PIX QR</code>) e as contas Débito/Crédito para sair preenchido no Excel.
            </p>
          </div>

          <form onSubmit={handleAddRule} className="grid grid-cols-1 sm:grid-cols-4 gap-2">
            <input
              type="text"
              value={kw}
              onChange={(e) => setKw(e.target.value)}
              placeholder="Palavra-chave (ex: Rend Pago)"
              required
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs focus:border-indigo-500 focus:outline-none"
            />
            <input
              type="text"
              value={debAcc}
              onChange={(e) => setDebAcc(e.target.value)}
              placeholder="Conta Débito (ex: 1.1.1.02)"
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs focus:border-indigo-500 focus:outline-none"
            />
            <input
              type="text"
              value={credAcc}
              onChange={(e) => setCredAcc(e.target.value)}
              placeholder="Conta Crédito (ex: 3.1.1.01)"
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs focus:border-indigo-500 focus:outline-none"
            />
            <button
              type="submit"
              disabled={savingRule || !kw.trim()}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-extrabold text-white hover:bg-indigo-700 disabled:opacity-50 transition"
            >
              <Plus className="w-3.5 h-3.5" />
              Adicionar Regra
            </button>
          </form>

          {rules.length > 0 && (
            <div className="divide-y divide-slate-100 border border-slate-200 rounded-xl overflow-hidden">
              {rules.map((r) => (
                <div key={r.id} className="flex items-center justify-between gap-3 px-3 py-2 text-xs bg-slate-50/50">
                  <div className="flex flex-wrap items-center gap-3 min-w-0">
                    <span className="font-extrabold text-slate-900">{r.keyword}</span>
                    <span className="text-slate-600">
                      Déb: <strong className="font-mono text-indigo-700">{r.debit_account || "—"}</strong>
                    </span>
                    <span className="text-slate-600">
                      Créd: <strong className="font-mono text-emerald-700">{r.credit_account || "—"}</strong>
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleDeleteRule(r.id)}
                    className="text-slate-400 hover:text-rose-600 p-1"
                    title="Remover regra"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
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
