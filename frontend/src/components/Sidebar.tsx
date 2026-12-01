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
  X,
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
  | "history";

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
  const isReceivable = accountType === "RECEIVABLE";

  useEffect(() => {
    try {
      const saved = localStorage.getItem("concilia_ai_sidebar_collapsed");
      if (saved === "1") setCollapsed(true);
    } catch {}
  }, []);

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

  // Opções principais do Conciliador Contábil (Razão)
  const conciliadorItems = [
    { id: "dashboard", label: "Dashboard Financeiro", icon: LayoutDashboard },
    {
      id: "composition",
      label: "Composição Saldo Final",
      icon: Scale,
      badge: counts.open + counts.divergences,
      badgeColor: "bg-blue-100 text-blue-900",
    },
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

  // Opções separadas de Conciliação Bancária & Extratos
  const bankItems = [{ id: "bank", label: "Conciliação Bancária", icon: Landmark }];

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
          {conciliadorItems.map((item) => {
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
                {item.badge !== undefined && item.badge > 0 ? (
                  <span
                    className={`nav-count text-xs px-2 py-0.5 rounded-full font-mono font-bold shrink-0 ${
                      isActive ? "bg-white/20 text-white" : item.badgeColor
                    }`}
                  >
                    {item.badge}
                  </span>
                ) : null}
              </button>
            );
          })}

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
            <button
              title="Mapa de Conciliação Contábil (Balancete)"
              aria-current={currentTab === "balancete" ? "page" : undefined}
              onClick={() => handleSelect("balancete")}
              className={`w-full flex items-center justify-between px-3 py-2.5 rounded-lg text-sm font-medium transition-colors ${
                currentTab === "balancete"
                  ? "bg-navy-900 text-white shadow-sm"
                  : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
              }`}
            >
              <div className="flex items-center space-x-3 min-w-0">
                <FileSpreadsheet
                  className={`w-4 h-4 shrink-0 ${
                    currentTab === "balancete" ? "text-blue-400" : "text-slate-500"
                  }`}
                />
                <span className="nav-label truncate">Mapa de Conciliação</span>
              </div>
              <span className="nav-count text-[10px] px-1.5 py-0.5 rounded font-bold bg-blue-100 text-blue-800 shrink-0">
                Novo
              </span>
            </button>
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
