"use client";

import React from "react";
import {
  Building2,
  Calendar,
  FileSpreadsheet,
  FileText,
  UploadCloud,
  Calculator,
  Settings as SettingsIcon,
  Users,
  LogOut,
  Menu,
  X,
  Landmark,
  ClipboardCheck,
  ClipboardList,
} from "lucide-react";
import { Appearance } from "./Appearance";
import { isIndependentModule, NavTab } from "./Sidebar";
import { api, AuthUser, OnlineUser } from "@/lib/api";
import { ExportDownloadButton } from "./ExportDownloadButton";

interface HeaderProps {
  job: any;
  activeTab?: NavTab;
  currentUser?: AuthUser | null;
  onlineUsers?: OnlineUser[];
  mobileMenuOpen?: boolean;
  onToggleMobileMenu?: () => void;
  onOpenUpload: () => void;
  onOpenAudit: () => void;
  onOpenSettings: () => void;
  onOpenUsers?: () => void;
  onOpenActivity?: () => void;
  onLogout?: () => void;
}

export const Header: React.FC<HeaderProps> = ({
  job,
  activeTab,
  currentUser,
  onlineUsers = [],
  mobileMenuOpen = false,
  onToggleMobileMenu,
  onOpenUpload,
  onOpenAudit,
  onOpenSettings,
  onOpenUsers,
  onOpenActivity,
  onLogout,
}) => {
  const isBankModule = activeTab === "bank";
  const standalone = isIndependentModule(activeTab);

  return (
    <header className="bg-navy-900 text-white border-b border-navy-800 sticky top-0 z-30 shadow-md">
      <div className="max-w-7xl mx-auto px-3 sm:px-5 lg:px-6">
        <div className="flex items-center justify-between gap-2 h-16">
          {/* Mobile menu button + Brand */}
          <div className="flex items-center gap-2.5 min-w-0 shrink-0">
            {onToggleMobileMenu && (
              <button
                type="button"
                onClick={onToggleMobileMenu}
                aria-label={mobileMenuOpen ? "Fechar menu de navegação" : "Abrir menu de navegação"}
                aria-expanded={mobileMenuOpen}
                className="mobile-menu-btn items-center justify-center w-9 h-9 rounded-lg bg-white/10 hover:bg-white/20 text-white border border-white/15 shrink-0"
              >
                {mobileMenuOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
              </button>
            )}

            <div className="w-9 h-9 rounded-lg bg-gradient-to-br from-blue-500 to-blue-700 flex items-center justify-center shadow-inner font-extrabold text-lg tracking-wider text-white shrink-0">
              C
            </div>
            <div className="min-w-0">
              <div className="flex items-center space-x-1.5">
                <span className="text-lg font-extrabold tracking-tight text-white">CONCILIA</span>
                <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-blue-500/20 text-blue-300 font-mono font-semibold border border-blue-400/30">
                  AI
                </span>
              </div>
              <p className="hidden sm:block text-[10px] text-slate-400 -mt-0.5 truncate">
                Conciliação Contábil Automática & Auditoria
              </p>
            </div>
          </div>

          {/* Contextual Center Pill (never causes 2-line wrap on 1280px laptops) */}
          {standalone ? (
            <div className="hidden md:flex items-center space-x-2 text-xs text-slate-200 bg-white/5 px-3.5 py-1.5 rounded-lg border border-white/10">
              {isBankModule ? (
                <>
                  <Landmark className="w-3.5 h-3.5 text-blue-400" />
                  <span className="font-semibold">Módulo Bancário & Extratos</span>
                </>
              ) : activeTab === "auditoria" ? (
                <>
                  <ClipboardCheck className="w-3.5 h-3.5 text-blue-400" />
                  <span className="font-semibold">Auditoria Contábil</span>
                </>
              ) : activeTab === "payroll" ? (
                <>
                  <ClipboardList className="w-3.5 h-3.5 text-indigo-400" />
                  <span className="font-semibold">Folha de Pagamento • Lançamentos</span>
                </>
              ) : (
                <>
                  <FileSpreadsheet className="w-3.5 h-3.5 text-emerald-400" />
                  <span className="font-semibold">Fechamento Contábil • Mapa de Conciliação</span>
                </>
              )}
            </div>
          ) : job ? (
            <div className="hidden xl:flex items-center space-x-4 text-xs text-slate-300 bg-navy-800/80 px-3.5 py-1.5 rounded-lg border border-navy-700 min-w-0">
              <div className="flex items-center space-x-1.5 min-w-0">
                <Building2 className="w-3.5 h-3.5 text-blue-400 shrink-0" />
                <span className="font-medium text-slate-200 truncate max-w-[180px]" title={job.company_name}>
                  {job.company_name}
                </span>
              </div>
              <div className="flex items-center space-x-1.5 shrink-0">
                <Calendar className="w-3.5 h-3.5 text-blue-400 shrink-0" />
                <span className="whitespace-nowrap">{job.period}</span>
              </div>
              <button
                onClick={onOpenAudit}
                className={`flex items-center space-x-1 px-2 py-1 rounded-md text-[11px] font-semibold transition-colors whitespace-nowrap shrink-0 ${
                  job.math_validation_status === "VALID"
                    ? "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 hover:bg-emerald-500/25"
                    : "bg-amber-500/15 text-amber-300 border border-amber-500/30 hover:bg-amber-500/25"
                }`}
              >
                <Calculator className="w-3.5 h-3.5" />
                <span>Auditoria: {job.math_validation_status === "VALID" ? "Validada" : "Divergente"}</span>
              </button>
            </div>
          ) : null}

          {/* Action Buttons */}
          <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
            <Appearance />

            {!standalone && job ? (
              <>
                <ExportDownloadButton
                  url={api.getExcelExportUrl(job.id)}
                  filename="conciliacao.xlsx"
                  className="inline-flex items-center space-x-1.5 px-2.5 py-1.5 text-xs font-semibold bg-emerald-600 hover:bg-emerald-500 text-white rounded-lg transition shadow-sm whitespace-nowrap"
                  title="Exportar pasta de trabalho Excel completa"
                >
                  <FileSpreadsheet className="w-4 h-4 shrink-0" />
                  <span className="hidden lg:inline">Excel 15 Abas</span>
                </ExportDownloadButton>
                <ExportDownloadButton
                  url={api.getPdfExportUrl(job.id)}
                  filename="laudo.pdf"
                  className="inline-flex items-center space-x-1.5 px-2.5 py-1.5 text-xs font-semibold bg-slate-700 hover:bg-slate-600 text-slate-200 rounded-lg transition border border-slate-600 shadow-sm whitespace-nowrap"
                  title="Exportar Laudo Executivo em PDF"
                >
                  <FileText className="w-4 h-4 shrink-0" />
                  <span className="hidden lg:inline">Laudo PDF</span>
                </ExportDownloadButton>
              </>
            ) : null}

            {currentUser?.role === "ADMIN" && (
              <button
                onClick={onOpenSettings}
                className="inline-flex items-center space-x-1.5 px-2.5 py-1.5 text-xs font-medium bg-slate-800/90 hover:bg-slate-700 text-slate-200 rounded-lg transition border border-slate-700 shadow-sm whitespace-nowrap"
                title="Configurar tolerâncias e regras contábeis"
              >
                <SettingsIcon className="w-4 h-4 text-blue-400 shrink-0" />
                <span className="hidden md:inline">Configurações</span>
              </button>
            )}

            {!standalone && (
              <button
                onClick={onOpenUpload}
                className="inline-flex items-center space-x-1.5 px-3 py-1.5 text-xs font-semibold bg-blue-600 hover:bg-blue-500 text-white rounded-lg transition shadow hover:shadow-md whitespace-nowrap"
                title="Importar novo Razão Contábil"
              >
                <UploadCloud className="w-4 h-4 shrink-0" />
                <span className="hidden sm:inline">Importar Razão</span>
              </button>
            )}

            {/* User Profile & Actions */}
            {currentUser && (
              <div className="flex items-center gap-1.5 pl-2 border-l border-white/15">
                {onOpenActivity && (
                  <button
                    type="button"
                    onClick={onOpenActivity}
                    title={
                      onlineUsers.length > 0
                        ? `Online agora: ${onlineUsers.map((u) => u.name || u.email).join(", ")}${
                            currentUser.role === "ADMIN" ? " — Clique para ver atividades da equipe" : ""
                          }`
                        : "Usuários ativos agora"
                    }
                    className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-bold bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-300 border border-emerald-400/30 rounded-lg transition shadow-sm whitespace-nowrap"
                  >
                    <span className="relative flex h-2 w-2 shrink-0">
                      <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75" />
                      <span className="relative inline-flex rounded-full h-2 w-2 bg-emerald-400" />
                    </span>
                    <Users className="w-3.5 h-3.5 shrink-0" />
                    <span>{Math.max(1, onlineUsers.length)}</span>
                    <span className="hidden xl:inline text-[11px] font-semibold">online</span>
                  </button>
                )}
                {currentUser.role === "ADMIN" && onOpenUsers && (
                  <button
                    onClick={onOpenUsers}
                    title="Gerenciar Usuários e Permissões"
                    className="inline-flex items-center space-x-1.5 px-2.5 py-1.5 text-xs font-semibold bg-purple-900/60 hover:bg-purple-800 text-purple-200 border border-purple-500/40 rounded-lg transition shadow-sm whitespace-nowrap"
                  >
                    <Users className="w-3.5 h-3.5 text-purple-300 shrink-0" />
                    <span className="hidden lg:inline">Usuários</span>
                  </button>
                )}

                <div className="hidden md:flex items-center space-x-2 bg-white/5 px-2.5 py-1 rounded-lg border border-white/10">
                  <div className="w-6 h-6 rounded-full bg-blue-600 text-white font-bold flex items-center justify-center text-[10px] shrink-0">
                    {currentUser.name.substring(0, 2).toUpperCase()}
                  </div>
                  <div className="text-left text-xs leading-tight">
                    <p className="font-semibold text-slate-200 truncate max-w-[100px]" title={currentUser.name}>
                      {currentUser.name.split(" ")[0]}
                    </p>
                    <span className="text-[10px] text-slate-400 font-mono">
                      {currentUser.role === "ADMIN" ? "Admin" : "Analista"}
                    </span>
                  </div>
                </div>

                {onLogout && (
                  <button
                    onClick={onLogout}
                    title="Sair do Sistema"
                    className="p-2 text-slate-400 hover:text-rose-400 hover:bg-white/10 rounded-lg transition shrink-0"
                  >
                    <LogOut className="w-4 h-4" />
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </header>
  );
};
