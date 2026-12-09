"use client";

import React, { useEffect, useState } from "react";
import {
  Activity,
  BarChart3,
  Clock,
  Loader2,
  RefreshCw,
  Search,
  Shield,
  Users,
  X,
} from "lucide-react";
import {
  ActivityLogsResponse,
  AuthUser,
  OnlineUser,
  getActivityLogs,
} from "@/lib/api";

interface Props {
  isOpen: boolean;
  onClose: () => void;
  currentUser: AuthUser | null;
  onlineUsers: OnlineUser[];
}

const MODULE_COLORS: Record<string, string> = {
  RAZAO: "bg-blue-100 text-blue-800",
  BANCO: "bg-indigo-100 text-indigo-800",
  EMPRESAS: "bg-amber-100 text-amber-800",
  MAPA: "bg-emerald-100 text-emerald-800",
  SISTEMA: "bg-purple-100 text-purple-800",
};

function fmtDateTime(iso: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function fmtAgo(sec: number): string {
  if (sec < 10) return "agora";
  if (sec < 60) return `há ${sec}s`;
  const min = Math.floor(sec / 60);
  return `há ${min} min`;
}

export default function ActivityMonitorModal({
  isOpen,
  onClose,
  currentUser,
  onlineUsers,
}: Props) {
  const isAdmin = currentUser?.role === "ADMIN";
  const [tab, setTab] = useState<"online" | "logs" | "productivity">(isAdmin ? "logs" : "online");
  const [loading, setLoading] = useState(false);
  const [data, setData] = useState<ActivityLogsResponse | null>(null);
  const [userFilter, setUserFilter] = useState<string>("ALL");
  const [moduleFilter, setModuleFilter] = useState<string>("ALL");
  const [search, setSearch] = useState("");
  const [error, setError] = useState<string | null>(null);

  const loadLogs = async (uid = userFilter, mod = moduleFilter) => {
    if (!isAdmin) return;
    setLoading(true);
    setError(null);
    try {
      const res = await getActivityLogs({ userId: uid, module: mod, limit: 200 });
      setData(res);
    } catch (err: any) {
      setError(err?.message || "Erro ao carregar atividades.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (isOpen && isAdmin) {
      void loadLogs(userFilter, moduleFilter);
    }
  }, [isOpen, isAdmin, userFilter, moduleFilter]);

  useEffect(() => {
    if (!isOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const liveOnline = data?.online_users?.length ? data.online_users : onlineUsers;
  const filteredLogs = (data?.logs || []).filter((l) => {
    if (!search.trim()) return true;
    const q = search.trim().toLowerCase();
    return (
      (l.user_name || "").toLowerCase().includes(q) ||
      (l.user_email || "").toLowerCase().includes(q) ||
      (l.details || "").toLowerCase().includes(q) ||
      (l.action || "").toLowerCase().includes(q)
    );
  });

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 backdrop-blur-xs p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-4xl max-h-[88vh] flex flex-col rounded-2xl bg-white shadow-2xl border border-slate-200 overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between gap-3 bg-navy-900 text-white px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-500/20 border border-emerald-400/30 text-emerald-300">
              <Activity className="h-5 w-5" />
            </div>
            <div>
              <h3 className="text-base font-black tracking-tight">
                {isAdmin ? "Usuários Ativos & Monitor de Atividades" : "Usuários Online Agora"}
              </h3>
              <p className="text-xs text-slate-300">
                {liveOnline.length} usuário(s) ativo(s) nos últimos 3 minutos
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {isAdmin && (
              <button
                type="button"
                onClick={() => void loadLogs(userFilter, moduleFilter)}
                disabled={loading}
                className="inline-flex items-center gap-1.5 rounded-lg bg-white/10 hover:bg-white/20 px-3 py-1.5 text-xs font-bold transition"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
                Atualizar
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-slate-300 hover:bg-white/10 hover:text-white transition"
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        {/* Subtabs */}
        <div className="flex items-center gap-2 border-b border-slate-200 bg-slate-50 px-6 py-2.5">
          <button
            type="button"
            onClick={() => setTab("online")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-extrabold transition ${
              tab === "online"
                ? "bg-emerald-600 text-white shadow-xs"
                : "bg-white text-slate-700 border border-slate-200 hover:bg-slate-100"
            }`}
          >
            <Users className="h-3.5 w-3.5" />
            Online Agora ({liveOnline.length})
          </button>

          {isAdmin && (
            <>
              <button
                type="button"
                onClick={() => setTab("logs")}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-extrabold transition ${
                  tab === "logs"
                    ? "bg-indigo-600 text-white shadow-xs"
                    : "bg-white text-slate-700 border border-slate-200 hover:bg-slate-100"
                }`}
              >
                <Shield className="h-3.5 w-3.5" />
                Atividade da Equipe ({data?.logs?.length ?? 0})
              </button>
              <button
                type="button"
                onClick={() => setTab("productivity")}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-extrabold transition ${
                  tab === "productivity"
                    ? "bg-blue-600 text-white shadow-xs"
                    : "bg-white text-slate-700 border border-slate-200 hover:bg-slate-100"
                }`}
              >
                <BarChart3 className="h-3.5 w-3.5" />
                Produtividade
              </button>
            </>
          )}
        </div>

        {/* Content */}
        <div className="flex-1 overflow-y-auto p-6 space-y-5">
          {error && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-semibold text-rose-700">
              {error}
            </div>
          )}

          {tab === "productivity" && isAdmin && (() => {
            const logs = data?.logs || [];
            const byUser = new Map<string, { name: string; email: string; total: number; exports: number; reconciliations: number; lastAt: string; modules: Record<string, number> }>();
            const byModule = new Map<string, number>();
            for (const l of logs) {
              const uid = l.user_id || l.user_email || "desconhecido";
              const cur = byUser.get(uid) || {
                name: l.user_name || l.user_email || "Usuário",
                email: l.user_email || "",
                total: 0,
                exports: 0,
                reconciliations: 0,
                lastAt: l.created_at,
                modules: {},
              };
              cur.total += 1;
              const act = (l.action || "").toUpperCase();
              if (act.includes("EXPORT")) cur.exports += 1;
              if (act.includes("MATCH") || act.includes("UPLOAD") || act.includes("PROCESS") || act.includes("CONCIL")) cur.reconciliations += 1;
              cur.modules[l.module] = (cur.modules[l.module] || 0) + 1;
              if (l.created_at > cur.lastAt) cur.lastAt = l.created_at;
              byUser.set(uid, cur);
              byModule.set(l.module, (byModule.get(l.module) || 0) + 1);
            }
            const userRows = Array.from(byUser.values()).sort((a, b) => b.total - a.total);
            const modRows = Array.from(byModule.entries()).sort((a, b) => b[1] - a[1]);
            const maxMod = modRows[0]?.[1] || 1;
            return (
              <div className="space-y-5">
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-2.5">
                    <h4 className="text-xs font-extrabold uppercase tracking-wider text-slate-600">Uso por Módulo (últimas {logs.length} ações)</h4>
                    {modRows.length === 0 ? (
                      <p className="text-xs text-slate-500">Sem atividades registradas.</p>
                    ) : (
                      <div className="space-y-2">
                        {modRows.map(([mod, cnt]) => (
                          <div key={mod} className="space-y-1">
                            <div className="flex justify-between text-xs font-bold text-slate-700">
                              <span>{mod}</span>
                              <span className="font-mono">{cnt}</span>
                            </div>
                            <div className="h-2 rounded-full bg-slate-200 overflow-hidden">
                              <div className="h-full rounded-full bg-indigo-600" style={{ width: `${Math.round((cnt / maxMod) * 100)}%` }} />
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                  <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 flex flex-col justify-center gap-2">
                    <h4 className="text-xs font-extrabold uppercase tracking-wider text-slate-600">Resumo Geral da Equipe</h4>
                    <div className="grid grid-cols-3 gap-2 text-center">
                      <div className="rounded-lg bg-white border border-slate-200 p-3">
                        <p className="text-xl font-black text-slate-900">{userRows.length}</p>
                        <p className="text-[10px] font-bold text-slate-500 uppercase">Analistas</p>
                      </div>
                      <div className="rounded-lg bg-white border border-slate-200 p-3">
                        <p className="text-xl font-black text-indigo-700">{logs.length}</p>
                        <p className="text-[10px] font-bold text-slate-500 uppercase">Ações</p>
                      </div>
                      <div className="rounded-lg bg-white border border-slate-200 p-3">
                        <p className="text-xl font-black text-emerald-700">{userRows.reduce((s, u) => s + u.exports, 0)}</p>
                        <p className="text-[10px] font-bold text-slate-500 uppercase">Exportações</p>
                      </div>
                    </div>
                  </div>
                </div>
                <div className="overflow-auto rounded-xl border border-slate-200">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 text-[11px] uppercase text-slate-500 border-b border-slate-200">
                      <tr>
                        <th className="py-2.5 px-3 font-extrabold">Analista</th>
                        <th className="py-2.5 px-3 text-center font-extrabold">Ações</th>
                        <th className="py-2.5 px-3 text-center font-extrabold">Processamentos / Baixas</th>
                        <th className="py-2.5 px-3 text-center font-extrabold">Exportações</th>
                        <th className="py-2.5 px-3 font-extrabold">Última atividade</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 bg-white">
                      {userRows.map((u) => (
                        <tr key={u.email || u.name} className="hover:bg-slate-50">
                          <td className="py-2.5 px-3">
                            <p className="font-bold text-slate-900">{u.name}</p>
                            <p className="text-[10px] text-slate-500">{u.email}</p>
                          </td>
                          <td className="py-2.5 px-3 text-center font-mono font-black text-slate-800">{u.total}</td>
                          <td className="py-2.5 px-3 text-center font-mono font-bold text-indigo-700">{u.reconciliations}</td>
                          <td className="py-2.5 px-3 text-center font-mono font-bold text-emerald-700">{u.exports}</td>
                          <td className="py-2.5 px-3 font-mono text-[11px] text-slate-500 whitespace-nowrap">{fmtDateTime(u.lastAt)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            );
          })()}

          {tab === "online" && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              {liveOnline.length === 0 ? (
                <p className="text-xs text-slate-500 col-span-2">Nenhum usuário ativo detectado no momento.</p>
              ) : (
                liveOnline.map((u) => (
                  <div
                    key={u.id}
                    className="flex items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-2xs"
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <span className="relative flex h-3 w-3 shrink-0">
                        <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75" />
                        <span className="relative inline-flex rounded-full h-3 w-3 bg-emerald-500" />
                      </span>
                      <div className="min-w-0">
                        <p className="text-xs font-extrabold text-slate-900 truncate">{u.name || u.email}</p>
                        <p className="text-[11px] text-slate-500 truncate">{u.email}</p>
                        <p className="text-[11px] font-semibold text-indigo-700 mt-0.5">
                          Tela atual: {u.current_module}
                        </p>
                      </div>
                    </div>
                    <div className="text-right shrink-0 space-y-1">
                      <span
                        className={`inline-block rounded-full px-2 py-0.5 text-[10px] font-extrabold ${
                          u.role === "ADMIN"
                            ? "bg-purple-100 text-purple-800"
                            : "bg-slate-100 text-slate-700"
                        }`}
                      >
                        {u.role}
                      </span>
                      <p className="text-[10px] text-slate-400 font-mono">{fmtAgo(u.seconds_ago)}</p>
                    </div>
                  </div>
                ))
              )}
            </div>
          )}

          {tab === "logs" && isAdmin && (
            <div className="space-y-4">
              {/* Resumo de ações hoje por usuário */}
              {data?.today_summary && data.today_summary.length > 0 && (
                <div className="space-y-2">
                  <p className="text-[11px] font-extrabold uppercase tracking-wider text-slate-500">
                    Resumo de Atividades Hoje
                  </p>
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                    {data.today_summary.map((s) => (
                      <button
                        key={s.user_id}
                        type="button"
                        onClick={() => setUserFilter(userFilter === s.user_id ? "ALL" : s.user_id)}
                        className={`text-left rounded-xl border p-3 transition ${
                          userFilter === s.user_id
                            ? "border-indigo-500 bg-indigo-50/70"
                            : "border-slate-200 bg-slate-50/60 hover:border-indigo-300"
                        }`}
                      >
                        <p className="text-xs font-extrabold text-slate-900 truncate">
                          {s.user_name || s.user_email}
                        </p>
                        <p className="text-[11px] font-bold text-indigo-700 mt-0.5">
                          {s.actions_today} ação(ões) hoje
                        </p>
                        <p className="text-[10px] text-slate-500 mt-0.5 flex items-center gap-1">
                          <Clock className="h-3 w-3" />
                          Última: {fmtDateTime(s.last_action_at)}
                        </p>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {/* Filtros */}
              <div className="flex flex-wrap items-center gap-2.5">
                <select
                  value={userFilter}
                  onChange={(e) => setUserFilter(e.target.value)}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700"
                >
                  <option value="ALL">Todos os usuários</option>
                  {(data?.users || []).map((u) => (
                    <option key={u.id} value={u.id}>
                      {u.name} ({u.email})
                    </option>
                  ))}
                </select>

                <select
                  value={moduleFilter}
                  onChange={(e) => setModuleFilter(e.target.value)}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700"
                >
                  <option value="ALL">Todos os módulos</option>
                  <option value="RAZAO">Razão Contábil</option>
                  <option value="BANCO">Conciliação Bancária</option>
                  <option value="EMPRESAS">Empresas (Condomínio / Maria do Bolo / ELYON / Associações)</option>
                  <option value="MAPA">Mapa de Conciliação</option>
                  <option value="SISTEMA">Sistema / Login</option>
                </select>

                <div className="relative flex-1 min-w-[180px]">
                  <Search className="h-3.5 w-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                  <input
                    type="text"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="Buscar ação ou usuário..."
                    className="w-full rounded-lg border border-slate-300 bg-white pl-8 pr-3 py-1.5 text-xs focus:border-indigo-500 focus:outline-none"
                  />
                </div>
              </div>

              {/* Tabela de Logs */}
              {loading ? (
                <div className="flex items-center justify-center py-10 text-xs text-slate-500 gap-2">
                  <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />
                  Carregando atividades...
                </div>
              ) : filteredLogs.length === 0 ? (
                <p className="text-xs text-slate-500 py-8 text-center">
                  Nenhuma atividade registrada para este filtro ainda.
                </p>
              ) : (
                <div className="rounded-xl border border-slate-200 overflow-hidden">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 border-b border-slate-200 text-[11px] uppercase text-slate-500">
                      <tr>
                        <th className="py-2.5 px-3 font-extrabold">Data / Hora</th>
                        <th className="py-2.5 px-3 font-extrabold">Usuário</th>
                        <th className="py-2.5 px-3 font-extrabold">Módulo</th>
                        <th className="py-2.5 px-3 font-extrabold">Atividade Realizada</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 bg-white">
                      {filteredLogs.map((log) => (
                        <tr key={log.id} className="hover:bg-slate-50">
                          <td className="py-2 px-3 font-mono text-[11px] text-slate-600 whitespace-nowrap">
                            {fmtDateTime(log.created_at)}
                          </td>
                          <td className="py-2 px-3 font-bold text-slate-900 whitespace-nowrap">
                            {log.user_name || log.user_email}
                          </td>
                          <td className="py-2 px-3 whitespace-nowrap">
                            <span
                              className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-extrabold ${
                                MODULE_COLORS[log.module] || "bg-slate-100 text-slate-700"
                              }`}
                            >
                              {log.module}
                            </span>
                          </td>
                          <td className="py-2 px-3 text-slate-700">{log.details || log.action}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
