"use client";

import { useEffect, useState } from "react";
import { CalendarPlus, Clock, FolderOpen, Trash2 } from "lucide-react";
import {
  deleteSavedAudit, extendSavedAudit, getSavedAudit, listAuditHistory,
  type AuditHistoryEntry, type SavedAudit,
} from "@/lib/api";

const dateFormat = new Intl.DateTimeFormat("pt-BR", { dateStyle: "short", timeStyle: "short" });
const actionClass = "inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50";

export default function AuditHistoryPanel({ revision, disabled, onOpen, onDelete }: {
  revision: number;
  disabled: boolean;
  onOpen: (entry: SavedAudit) => void;
  onDelete: (id: string) => void;
}) {
  const [entries, setEntries] = useState<AuditHistoryEntry[]>([]);
  const [selected, setSelected] = useState("");
  const [loading, setLoading] = useState(true);
  const [action, setAction] = useState<"open" | "extend" | "delete" | null>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const entry = entries.find((item) => item.id === selected);
  const busy = disabled || loading || action !== null;

  useEffect(() => {
    const request = new AbortController();
    setLoading(true);
    setError("");
    listAuditHistory(request.signal).then((items) => {
      if (request.signal.aborted) return;
      setEntries(items);
      setSelected((id) => items.some((item) => item.id === id) ? id : items[0]?.id ?? "");
    }).catch((failure) => {
      if (!request.signal.aborted) {
        setError(failure instanceof Error ? failure.message : "Não foi possível carregar o histórico.");
      }
    }).finally(() => {
      if (!request.signal.aborted) setLoading(false);
    });
    return () => request.abort();
  }, [revision]);

  async function handle(task: "open" | "extend" | "delete") {
    if (!entry || busy) return;
    if (task === "delete" && !window.confirm("Excluir esta auditoria salva?")) return;

    setAction(task);
    setMessage("");
    setError("");
    try {
      if (task === "open") {
        onOpen(await getSavedAudit(entry.id));
      } else if (task === "extend") {
        const updated = await extendSavedAudit(entry.id);
        setEntries((current) => current.map((item) => item.id === updated.id ? updated : item));
        setMessage("Prazo prorrogado por 3 dias.");
      } else {
        await deleteSavedAudit(entry.id);
        setEntries((current) => current.filter((item) => item.id !== entry.id));
        setSelected(entries.find((item) => item.id !== entry.id)?.id ?? "");
        onDelete(entry.id);
        setMessage("Auditoria excluída do histórico.");
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Não foi possível atualizar o histórico.");
    } finally {
      setAction(null);
    }
  }

  return (
    <section aria-labelledby="audit-history-title" className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5">
      <div>
        <h2 id="audit-history-title" className="flex items-center gap-2 text-sm font-semibold text-slate-900">
          <Clock className="h-4 w-4" aria-hidden="true" /> Histórico de auditorias
        </h2>
        <p className="mt-1 text-xs text-slate-600">Os resultados ficam salvos por 3 dias.</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <select aria-label="Auditorias salvas" value={selected} disabled={busy || !entries.length}
          onChange={(event) => { setSelected(event.target.value); setError(""); setMessage(""); }}
          className="min-w-0 max-w-full flex-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm sm:max-w-lg">
          {!entries.length && <option value="">{loading ? "Carregando auditorias…" : "Nenhuma auditoria salva"}</option>}
          {entries.map((item) => (
            <option key={item.id} value={item.id}>{item.filename} · {dateFormat.format(new Date(item.created_at))}</option>
          ))}
        </select>
        <button type="button" onClick={() => void handle("open")} disabled={!entry || busy} className={actionClass}>
          <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" /> {action === "open" ? "Abrindo…" : "Abrir"}
        </button>
        <button type="button" onClick={() => void handle("extend")} disabled={!entry || busy} className={actionClass}>
          <CalendarPlus className="h-3.5 w-3.5" aria-hidden="true" /> Prorrogar +3 dias
        </button>
        <button type="button" onClick={() => void handle("delete")} disabled={!entry || busy} className={actionClass}>
          <Trash2 className="h-3.5 w-3.5" aria-hidden="true" /> Excluir do histórico
        </button>
      </div>
      {entry && <p className="text-xs text-slate-600">Salvo até {dateFormat.format(new Date(entry.expires_at))}</p>}
      {message && <p role="status" className="text-xs text-emerald-800">{message}</p>}
      {error && <p role="alert" className="text-xs text-rose-800">{error}</p>}
    </section>
  );
}
