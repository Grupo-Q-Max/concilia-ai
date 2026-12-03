"use client";

import React, { useEffect } from "react";
import {
  LayoutDashboard,
  CheckCircle2,
  Clock,
  AlertOctagon,
  GitMerge,
  Users2,
  History,
  Scale,
  Landmark,
  FileSpreadsheet,
  ClipboardCheck,
  X,
  ChevronDown,
  ChevronRight,
} from "lucide-react";

export type NavTab =
  | "dashboard"
  | "composition"
  | "reconciled"
  | "open"
  | "divergences"
  | "manual"
  | "suppliers"
  | "bank"
  | "balancete"
  | "auditoria"
  | "history";

export function isIndependentModule(tab?: NavTab) {
  return tab === "bank" || tab === "balancete" || tab === "auditoria";
}

interface SidebarProps {
  currentTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  accountType?: "RECEIVABLE" | "PAYABLE" | string;
  mobileOpen?: boolean;
  onCloseMobile?: () => void;
  counts: {
    reconciled: number;
    open: number;
    divergences: number;
    suppliers: number;
  };
}

export const Sidebar: React.FC<SidebarProps> = ({
  currentTab,
  onSelectTab,
  counts,
  accountType = "PAYABLE",
  mobileOpen = false,
  onCloseMobile,
}) => {
  const [collapsed, setCollapsed] = React.useState(false);
  const [conciliadorOpen, setConciliadorOpen] = React.useState(false);
  const isReceivable = accountType === "RECEIVABLE";
  const isConciliadorTab = !isIndependentModule(currentTab);

  useEffect(() => {
    try {
      const saved = localStorage.getItem("concilia_ai_sidebar_collapsed");
      if (saved === "1") setCollapsed(true);
    } catch {}
  }, []);

  // Ao trocar para Módulo Bancário ou Mapa de Conciliação, recolhe automaticamente os subitens do Conciliador
  useEffect(() => {
    if (!isConciliadorTab) {
      setConciliadorOpen(false);
    }
  }, [isConciliadorTab]);

  const toggleCollapsed = () => {
    setCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem("concilia_ai_sidebar_collapsed", next ? "1" : "0");
      } catch {}
      return next;
    });
  };

  const handleSelect = (tab: NavTab) => {
    onSelectTab(tab);
    onCloseMobile?.();
  };

  const handleClickPrimaryConciliador = () => {
    if (currentTab === "composition") {
      setConciliadorOpen((prev) => !prev);
    } else {
      setConciliadorOpen(true);
      onSelectTab("composition");
    }
  };

  // Sub-opções do Conciliador Contábil (abrem ao clicar em Composição Saldo Final)
  const conciliadorSubItems = [
    { id: "dashboard", label: "Dashboard Financeiro", icon: LayoutDashboard },
    {
      id: "reconciled",
      label: "Notas Conciliadas",
      icon: CheckCircle2,
      badge: counts.reconciled,
      badgeColor: "bg-emerald-100 text-emerald-800",
    },
    {
      id: "open",
      label: isReceivable ? "Faturamento em Aberto" : "Notas em Aberto",
      icon: Clock,
      badge: counts.open,
      badgeColor: "bg-amber-100 text-amber-800",
    },
    {
      id: "divergences",
      label: "Divergências & Centavos",
      icon: AlertOctagon,
      badge: counts.divergences,
      badgeColor: "bg-rose-100 text-rose-800",
    },
    { id: "manual", label: "Conciliação Assistida", icon: GitMerge },
    {
      id: "suppliers",
      label: isReceivable ? "Resumo por Cliente" : "Resumo por Fornecedor",
      icon: Users2,
      badge: counts.suppliers,
      badgeColor: "bg-slate-100 text-slate-700",
    },
    { id: "history", label: "Histórico de Arquivos", icon: History },
  ];

  const compositionBadge = counts.open + counts.divergences;

  // Opções separadas de Conciliação Bancária & Extratos
  const bankItems = [{ id: "bank", label: "Conciliação Bancária", icon: Landmark }];
  const accountingItems = [
    { id: "balancete" as const, label: "Mapa de Conciliação", icon: FileSpreadsheet, badge: "Novo" },
    { id: "auditoria" as const, label: "Auditoria", icon: ClipboardCheck },
  ];

  return (
    <>
      {mobileOpen && (
        <div
          className="sidebar-backdrop"
          onClick={onCloseMobile}
          aria-hidden="true"
        />
      )}

      <aside
        className={`professional-sidebar ${collapsed ? "is-collapsed" : ""} ${
          mobileOpen ? "is-mobile-open" : ""
        } w-64 bg-white border-r border-slate-200 min-h-[calc(100vh-4rem)] flex flex-col justify-between p-4`}
      >
        <div className="space-y-1">
          {/* Mobile Drawer Header */}
          {mobileOpen && onCloseMobile && (
            <div className="flex items-center justify-between pb-3 mb-2 border-b border-white/10">
              <span className="text-xs font-bold uppercase tracking-wider text-slate-300">
                Navegação
              </span>
              <button
                type="button"
                onClick={onCloseMobile}
                aria-label="Fechar menu"
                className="p-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-white min-h-0"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          )}

          <button
            className="sidebar-toggle"
            aria-label={collapsed ? "Expandir menu" : "Recolher menu"}
            aria-expanded={!collapsed}
            onClick={toggleCollapsed}
          >
            {collapsed ? "»" : "«"}
          </button>

          <p className="px-3 text-[11px] font-semibold text-slate-400 uppercase tracking-wider mb-2">
            Conciliador Contábil
          </p>

          {/* Item único principal: Composição Saldo Final (expande os demais ao clicar) */}
          <button
            type="button"
            title="Composição Saldo Final (clique para abrir/recolher as telas do Conciliador)"
            aria-expanded={conciliadorOpen}
            aria-current={currentTab === "composition" ? "page" : undefined}
            onClick={handleClickPrimaryConciliador}
            className={`w-full flex items-center justify-between px-3 py-2.5 rounded-lg text-sm font-medium transition-colors ${
              currentTab === "composition" || (isConciliadorTab && !conciliadorOpen)
                ? "bg-navy-900 text-white shadow-sm"
                : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
            }`}
          >
            <div className="flex items-center space-x-3 min-w-0">
              <Scale
                className={`w-4 h-4 shrink-0 ${
                  currentTab === "composition" || (isConciliadorTab && !conciliadorOpen)
                    ? "text-blue-400"
                    : "text-slate-500"
                }`}
              />
              <span className="nav-label truncate">Composição Saldo Final</span>
            </div>
            <div className="nav-count flex items-center space-x-1.5 shrink-0">
              {compositionBadge > 0 && (
                <span
                  className={`text-xs px-2 py-0.5 rounded-full font-mono font-bold ${
                    currentTab === "composition" || (isConciliadorTab && !conciliadorOpen)
                      ? "bg-white/20 text-white"
                      : "bg-blue-100 text-blue-900"
                  }`}
                >
                  {compositionBadge}
                </span>
              )}
              {conciliadorOpen ? (
                <ChevronDown className="w-3.5 h-3.5 opacity-75" />
              ) : (
                <ChevronRight className="w-3.5 h-3.5 opacity-75" />
              )}
            </div>
          </button>

          {/* Sub-itens expandidos do Conciliador Contábil */}
          {conciliadorOpen && !collapsed && (
            <div className="ml-3 pl-2.5 border-l border-white/15 space-y-1 pt-1">
              {conciliadorSubItems.map((item) => {
                const Icon = item.icon;
                const isActive = currentTab === item.id;
                return (
                  <button
                    key={item.id}
                    title={item.label}
                    aria-current={isActive ? "page" : undefined}
                    onClick={() => handleSelect(item.id as NavTab)}
                    className={`w-full flex items-center justify-between px-2.5 py-2 rounded-lg text-xs font-medium transition-colors ${
                      isActive
                        ? "bg-navy-900 text-white shadow-sm"
                        : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                    }`}
                  >
                    <div className="flex items-center space-x-2.5 min-w-0">
                      <Icon className={`w-3.5 h-3.5 shrink-0 ${isActive ? "text-blue-400" : "text-slate-500"}`} />
                      <span className="nav-label truncate">{item.label}</span>
                    </div>
                    {item.badge !== undefined && item.badge > 0 ? (
                      <span
                        className={`nav-count text-[11px] px-1.5 py-0.5 rounded-full font-mono font-bold shrink-0 ${
                          isActive ? "bg-white/20 text-white" : item.badgeColor
                        }`}
                      >
                        {item.badge}
                      </span>
                    ) : null}
                  </button>
                );
              })}
            </div>
          )}

          {/* SEPARADOR: MÓDULO DE CONCILIAÇÃO BANCÁRIA */}
          <div className="pt-3 mt-3 border-t border-white/10">
            <p className="px-3 text-[11px] font-semibold text-slate-400 uppercase tracking-wider mb-2">
              Módulo Bancário
            </p>
            {bankItems.map((item) => {
              const Icon = item.icon;
              const isActive = currentTab === item.id;
              return (
                <button
                  key={item.id}
                  title={item.label}
                  aria-current={isActive ? "page" : undefined}
                  onClick={() => handleSelect(item.id as NavTab)}
                  className={`w-full flex items-center justify-between px-3 py-2.5 rounded-lg text-sm font-medium transition-colors ${
                    isActive
                      ? "bg-navy-900 text-white shadow-sm"
                      : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                  }`}
                >
                  <div className="flex items-center space-x-3 min-w-0">
                    <Icon className={`w-4 h-4 shrink-0 ${isActive ? "text-blue-400" : "text-slate-500"}`} />
                    <span className="nav-label truncate">{item.label}</span>
                  </div>
                </button>
              );
            })}
          </div>

          {/* SEPARADOR: MÓDULO MAPA DE CONCILIAÇÃO & BALANCETE */}
          <div className="pt-3 mt-3 border-t border-white/10">
            <p className="px-3 text-[11px] font-semibold text-slate-400 uppercase tracking-wider mb-2">
              Fechamento Contábil
            </p>
            {accountingItems.map(({ id, label, icon: Icon, badge }) => (
              <button
                key={id}
                title={label}
                aria-current={currentTab === id ? "page" : undefined}
                onClick={() => handleSelect(id)}
                className={`w-full flex items-center justify-between px-3 py-2.5 rounded-lg text-sm font-medium transition-colors ${
                  currentTab === id ? "bg-navy-900 text-white shadow-sm" : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                }`}
              >
                <div className="flex items-center space-x-3 min-w-0">
                  <Icon className={`w-4 h-4 shrink-0 ${currentTab === id ? "text-blue-400" : "text-slate-500"}`} />
                  <span className="nav-label truncate">{label}</span>
                </div>
                {badge && <span className="nav-count text-[10px] px-1.5 py-0.5 rounded font-bold bg-blue-100 text-blue-800 shrink-0">{badge}</span>}
              </button>
            ))}
          </div>
        </div>

        {/* Engine Status Footer */}
        <div className="sidebar-footer mt-8 p-3 rounded-lg bg-slate-50 border border-slate-200 text-xs space-y-1.5">
          <div className="flex items-center space-x-2 text-emerald-400 font-semibold">
            <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse"></span>
            <span>Motor Determinístico Ativo</span>
          </div>
          <p className="text-slate-400 text-[11px] leading-tight">
            Cálculos em Decimal de alta precisão contábil.
          </p>
        </div>
      </aside>
    </>
  );
};
