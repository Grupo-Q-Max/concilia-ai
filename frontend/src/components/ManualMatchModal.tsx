"use client";

import { formatAccountingDate } from "@/lib/accounting-date";
import React, { useState, useMemo, useRef } from "react";
import { 
  GitMerge, 
  Search, 
  Check, 
  AlertCircle, 
  ArrowRight, 
  FileText,
  Loader2,
  X
} from "lucide-react";
import { Transaction } from "@/lib/api";
import { displayNf } from "@/components/SmartSuggestions";

interface ManualMatchModalProps {
  openInvoices: Transaction[];
  unmappedPayments: Transaction[];
  openingToReview?: Transaction[];
  accountType?: "RECEIVABLE" | "PAYABLE" | string;
  // CONCILIA_V5_MANUAL_UI_30A3C4A
  onConfirmMatch: (
    invId: string,
    payId: string,
    expectedInvoiceRemaining: string,
    expectedPaymentRemaining: string,
    opening?: Transaction["opening"],
  ) => Promise<void>;
}

export const ManualMatchModal: React.FC<ManualMatchModalProps> = ({
  openInvoices,
  unmappedPayments,
  openingToReview = [],
  accountType = "PAYABLE",
  onConfirmMatch
}) => {
  const isReceivable = accountType === "RECEIVABLE";
  const [selectedInvs, setSelectedInvs] = useState<string[]>([]);
  const [selectedPays, setSelectedPays] = useState<string[]>([]);
  
  // Filtros de busca manual
  const [searchInv, setSearchInv] = useState("");
  const [searchPay, setSearchPay] = useState("");

  // Visualização de Histórico Completo
  const [showFullHistory, setShowFullHistory] = useState(false);
  const [expandedHistories, setExpandedHistories] = useState<Set<string>>(new Set());

  const [loading, setLoading] = useState(false);
  const manualBusyV5 = useRef(false);

  const toggleItemHistory = (id: string, e?: React.MouseEvent) => {
    if (e) e.stopPropagation();
    setExpandedHistories(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const strictResidualV5 = (value: unknown): string => {
    if (typeof value !== "string" && typeof value !== "number") {
      throw new Error("Saldo residual ausente. Atualize os dados.");
    }

    const raw = String(value).trim();

    if (!/^\d+(?:\.\d{1,2})?$/.test(raw)) {
      throw new Error("Saldo residual invalido. Atualize os dados.");
    }

    const parts = raw.split(".");
    const whole = parts[0].replace(/^0+(?=\d)/, "");
    const fraction = (parts[1] || "").padEnd(2, "0");
    const normalized = whole + "." + fraction;

    if (!/[1-9]/.test(normalized)) {
      throw new Error("O saldo residual deve ser positivo.");
    }

    return normalized;
  };

  const [msg, setMsg] = useState<{ text: string; type: "success" | "error" } | null>(null);

  const formatMoney = (val: any) => {
    const num = parseFloat(val || 0);
    return num.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
  };

  const matchesAmountQuery = (amtStr: string, query: string) => {
    const normalizedQuery = query.replace(/\s+/g, "").replace(/\./g, "").replace(",", ".");
    const brAmt = amtStr.replace(".", ",");
    return amtStr.includes(query) || brAmt.includes(query) || (normalizedQuery.length > 0 && amtStr.includes(normalizedQuery));
  };

  // Lista filtrada de Notas em Aberto (100% manual, sem sugestões automáticas)
  const filteredInvoices = useMemo(() => {
    return openInvoices.filter((inv) => {
      const amtStr = parseFloat(String(inv.remaining_amount || inv.amount || "0")).toFixed(2);
      if (searchInv) {
        const q = searchInv.trim().toLowerCase();
        const nfVal = displayNf(inv.extracted_nf, inv.history);
        const matchesNf = (inv.extracted_nf && inv.extracted_nf.toLowerCase().includes(q)) || (nfVal && nfVal.toLowerCase().includes(q));
        const matchesSup = inv.extracted_supplier && inv.extracted_supplier.toLowerCase().includes(q);
        const matchesHist = inv.history && inv.history.toLowerCase().includes(q);
        const matchesVal = matchesAmountQuery(amtStr, q);
        return Boolean(matchesNf || matchesSup || matchesHist || matchesVal);
      }
      return true;
    });
  }, [openInvoices, searchInv]);

  // Lista filtrada de Pagamentos / Recebimentos Pendentes (100% manual, sem sugestões automáticas)
  const filteredPayments = useMemo(() => {
    return unmappedPayments.filter((pay) => {
      const amtStr = parseFloat(String(pay.remaining_amount || pay.amount || "0")).toFixed(2);
      if (searchPay) {
        const q = searchPay.trim().toLowerCase();
        const matchesSup = pay.extracted_supplier && pay.extracted_supplier.toLowerCase().includes(q);
        const matchesHist = pay.history && pay.history.toLowerCase().includes(q);
        const matchesVal = matchesAmountQuery(amtStr, q);
        const matchesRow = String(pay.row_index || "").includes(q);
        return Boolean(matchesSup || matchesHist || matchesVal || matchesRow);
      }
      return true;
    });
  }, [unmappedPayments, searchPay]);

  const selectedInvObjs = useMemo(
    () => selectedInvs.map((id) => openInvoices.find((i) => i.id === id)).filter(Boolean) as Transaction[],
    [selectedInvs, openInvoices]
  );
  const selectedPayObjs = useMemo(
    () => selectedPays.map((id) => unmappedPayments.find((p) => p.id === id)).filter(Boolean) as Transaction[],
    [selectedPays, unmappedPayments]
  );
  const invObj = selectedInvObjs[0];
  const payObj = selectedPayObjs[0];
  const totalInvSelected = useMemo(
    () => Math.round(selectedInvObjs.reduce((acc, i) => acc + parseFloat(String(i.remaining_amount || "0")), 0) * 100) / 100,
    [selectedInvObjs]
  );
  const totalPaySelected = useMemo(
    () => Math.round(selectedPayObjs.reduce((acc, p) => acc + parseFloat(String(p.remaining_amount || "0")), 0) * 100) / 100,
    [selectedPayObjs]
  );
  const isInvalidManyToMany = selectedInvObjs.length > 1 && selectedPayObjs.length > 1;

  // Seleção manual livre 1×1, N×1 ou 1×N: clicar em um lado NUNCA sobrescreve o outro lado.
  const handleSelectInvoice = (invId: string) => {
    setSelectedInvs((prev) =>
      prev.includes(invId) ? prev.filter((id) => id !== invId) : [...prev, invId]
    );
  };

  const handleSelectPayment = (payId: string) => {
    setSelectedPays((prev) =>
      prev.includes(payId) ? prev.filter((id) => id !== payId) : [...prev, payId]
    );
  };

  const handleMatch = async () => {
    if (selectedInvObjs.length === 0 || selectedPayObjs.length === 0 || isInvalidManyToMany || manualBusyV5.current) return;

    manualBusyV5.current = true;
    setLoading(true);
    setMsg(null);

    try {
      const labelRight = isReceivable ? "recebimento(s)" : "pagamento(s)";
      const approved = window.confirm(
        `Confirmar conciliação manual (${selectedInvObjs.length} nota(s) × ${selectedPayObjs.length} ${labelRight})?\n\n` +
        `Total selecionado em notas: ${formatMoney(totalInvSelected)}\n` +
        `Total selecionado em ${labelRight}: ${formatMoney(totalPaySelected)}\n\n` +
        `A baixa será limitada ao menor saldo disponível.\n` +
        `Confirme somente após revisar os lançamentos.`
      );

      if (!approved) return;

      let appliedPairs = 0;

      if (selectedInvObjs.length >= 1 && selectedPayObjs.length === 1) {
        // 1×1 ou N notas × 1 pagamento
        const pay = selectedPayObjs[0];
        let payRemCents = Math.round(parseFloat(strictResidualV5(pay.remaining_amount)) * 100);
        for (const inv of selectedInvObjs) {
          if (payRemCents <= 0) break;
          const invRemStr = strictResidualV5(inv.remaining_amount);
          const invRemCents = Math.round(parseFloat(invRemStr) * 100);
          const payRemStr = (payRemCents / 100).toFixed(2);
          await onConfirmMatch(inv.id, pay.id, invRemStr, payRemStr, inv.opening);
          payRemCents -= Math.min(invRemCents, payRemCents);
          appliedPairs += 1;
        }
      } else {
        // 1 nota × N pagamentos
        const inv = selectedInvObjs[0];
        let invRemCents = Math.round(parseFloat(strictResidualV5(inv.remaining_amount)) * 100);
        for (const pay of selectedPayObjs) {
          if (invRemCents <= 0) break;
          const payRemStr = strictResidualV5(pay.remaining_amount);
          const payRemCents = Math.round(parseFloat(payRemStr) * 100);
          const invRemStr = (invRemCents / 100).toFixed(2);
          await onConfirmMatch(inv.id, pay.id, invRemStr, payRemStr, inv.opening);
          invRemCents -= Math.min(invRemCents, payRemCents);
          appliedPairs += 1;
        }
      }

      setMsg({
        text:
          appliedPairs > 1
            ? `Conciliação manual 1-para-N aplicada com sucesso (${appliedPairs} baixas auditadas)!`
            : "Conciliação manual aplicada e auditada com sucesso!",
        type: "success",
      });
      setSelectedInvs([]);
      setSelectedPays([]);
    } catch (err: any) {
      setMsg({ text: `Erro ao conciliar: ${err.message}`, type: "error" });
    } finally {
      manualBusyV5.current = false;
      setLoading(false);
    }
  };

  return (
    <div className="bg-white rounded-xl border border-slate-200 shadow-sm p-6 space-y-5">
      {/* Cabeçalho */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between pb-4 border-b border-slate-200 gap-4">
        <div>
          <h3 className="text-base font-bold text-slate-900 flex items-center space-x-2">
            <span className="p-1.5 bg-blue-100 text-blue-700 rounded-lg">
              <GitMerge className="w-5 h-5" />
            </span>
            <span>Conciliação Manual</span>
          </h3>
          <p className="text-xs text-slate-500 mt-1">
            {isReceivable
              ? "Seleção livre sem sugestões automáticas: escolha manualmente uma nota a receber à esquerda e um recebimento à direita."
              : "Seleção livre sem sugestões automáticas: escolha manualmente uma nota em aberto à esquerda e um pagamento à direita."}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {(selectedInvs.length > 0 || selectedPays.length > 0) && (
            <button
              type="button"
              onClick={() => {
                setSelectedInvs([]);
                setSelectedPays([]);
              }}
              className="px-3 py-2 rounded-lg text-xs font-semibold flex items-center space-x-1.5 border border-slate-300 bg-white hover:bg-slate-100 text-slate-700 transition"
              title="Limpar os itens selecionados"
            >
              <X className="w-3.5 h-3.5" />
              <span>Limpar seleção</span>
            </button>
          )}

          {/* Botão de Exibição de Histórico Completo */}
          <button
            type="button"
            onClick={() => setShowFullHistory(!showFullHistory)}
            className={`px-3 py-2 rounded-lg text-xs font-semibold flex items-center space-x-1.5 border transition ${
              showFullHistory
                ? "bg-slate-800 text-white border-slate-800 shadow-sm"
                : "bg-slate-50 hover:bg-slate-100 text-slate-700 border-slate-300"
            }`}
            title="Alternar visualização completa de todos os históricos sem cortes"
          >
            <FileText className="w-4 h-4" />
            <span>{showFullHistory ? "Histórico Resumido" : "Ler Histórico Completo"}</span>
          </button>
        </div>
      </div>

      {msg ? (
        <div
          className={`p-3 rounded-lg text-xs font-medium border flex items-center space-x-2 ${
            msg.type === "success"
              ? "bg-emerald-50 text-emerald-800 border-emerald-200"
              : "bg-rose-50 text-rose-800 border-rose-200"
          }`}
        >
          {msg.type === "success" ? <Check className="w-4 h-4 text-emerald-600" /> : <AlertCircle className="w-4 h-4 text-rose-600" />}
          <span>{msg.text}</span>
        </div>
      ) : null}

      {openingToReview.length > 0 && (
        <details className="rounded-lg border border-slate-200 px-4 py-3 text-sm">
          <summary className="cursor-pointer font-semibold text-slate-700">
            Outros saldos anteriores em aberto ({openingToReview.length})
          </summary>
          <ul className="mt-2 divide-y divide-slate-100 text-xs text-slate-600">
            {openingToReview.map((item) => (
              <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span>{formatAccountingDate(item.trans_date)} · {item.history || item.extracted_supplier}</span>
                <span className="font-mono">{formatMoney(item.remaining_amount)} {item.trans_type === "DEBIT" ? "D" : "C"}</span>
              </li>
            ))}
          </ul>
        </details>
      )}

      {/* Grid de Seleção */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        {/* Coluna 1: Notas Fiscais em Aberto / Faturamento a Receber */}
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <h4 className="text-xs font-bold uppercase tracking-wider text-amber-900 flex items-center space-x-1.5">
              <span>{isReceivable ? "1. Faturamento / Notas a Receber" : "1. Notas Fiscais em Aberto"}</span>
              <span className="text-[11px] font-mono px-2 py-0.5 rounded-full bg-amber-100 text-amber-800">
                {filteredInvoices.length} de {openInvoices.length}
              </span>
            </h4>
          </div>

          {/* Campo de Busca de Notas */}
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              placeholder={isReceivable ? "Buscar por NF, cliente ou valor..." : "Buscar por NF, fornecedor ou valor..."}
              value={searchInv}
              onChange={(e) => setSearchInv(e.target.value)}
              className="w-full pl-8 pr-3 py-1.5 text-xs border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-amber-500 bg-slate-50/50"
            />
          </div>

          <div className="max-h-96 overflow-y-auto space-y-2 pr-1 border border-slate-200 rounded-lg p-2 bg-slate-50">
            {filteredInvoices.length === 0 ? (
              <div className="p-8 text-center text-slate-400 text-xs">
                Nenhuma nota em aberto encontrada.
              </div>
            ) : (
              filteredInvoices.map((inv) => {
                const isSelected = selectedInvs.includes(inv.id);
                const isHistExpanded = showFullHistory || expandedHistories.has(inv.id);

                return (
                  <div
                    key={inv.id}
                    onClick={() => handleSelectInvoice(inv.id)}
                    className={`p-3 rounded-lg border text-xs cursor-pointer transition relative ${
                      isSelected
                        ? "bg-amber-100/90 border-amber-500 shadow-sm ring-2 ring-amber-500"
                        : "bg-white border-slate-200 hover:border-amber-300"
                    }`}
                  >
                    <div className="flex justify-between font-bold text-slate-900">
                      <div className="flex items-center space-x-1.5">
                        <span className="text-blue-700 font-bold">NF {displayNf(inv.extracted_nf, inv.history)}</span>
                        {isSelected && (
                          <span className="px-1.5 py-0.5 rounded text-[9px] font-bold bg-amber-600 text-white inline-flex items-center gap-0.5">
                            <Check className="w-2.5 h-2.5" />
                            Selecionada
                          </span>
                        )}
                      </div>
                      <span className="font-mono font-bold text-amber-800">{formatMoney(inv.remaining_amount)}</span>
                    </div>

                    <p className="text-[11px] text-slate-700 font-semibold truncate mt-1" title={inv.extracted_supplier}>
                      {inv.extracted_supplier || (isReceivable ? "Sem cliente identificado" : "Sem fornecedor claro")}
                    </p>

                    {/* Exibição do Histórico */}
                    {isHistExpanded ? (
                      <div
                        onClick={(e) => e.stopPropagation()}
                        className="mt-1.5 p-2 rounded bg-amber-50 border border-amber-200 text-[11px] font-mono text-slate-800 break-words whitespace-pre-wrap select-text leading-relaxed cursor-text"
                      >
                        <div className="flex justify-between items-center text-[10px] text-amber-900 font-semibold mb-1">
                          <span>Data: {formatAccountingDate(inv.trans_date)} • Histórico Completo:</span>
                          <button
                            type="button"
                            onClick={(e) => toggleItemHistory(inv.id, e)}
                            className="text-amber-700 hover:text-amber-950 font-bold underline cursor-pointer"
                          >
                            recolher
                          </button>
                        </div>
                        {inv.history || "Sem histórico"}
                      </div>
                    ) : (
                      <div className="mt-0.5 flex items-start justify-between gap-1.5">
                        <p className="text-[10px] text-slate-500 font-mono line-clamp-1 flex-1" title={inv.history}>
                          {inv.opening && <span className="mr-1 font-semibold text-amber-700">Saldo anterior ·</span>}{formatAccountingDate(inv.trans_date)} • {inv.history}
                        </p>
                        <button
                          type="button"
                          onClick={(e) => toggleItemHistory(inv.id, e)}
                          className="text-[10px] text-blue-600 hover:text-blue-800 font-semibold shrink-0 hover:underline"
                        >
                          Ler mais
                        </button>
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </div>

        {/* Coluna 2: Pagamentos / Recebimentos Pendentes */}
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <h4 className="text-xs font-bold uppercase tracking-wider text-blue-900 flex items-center space-x-1.5">
              <span>{isReceivable ? "2. Recebimentos Pendentes" : "2. Pagamentos Pendentes"}</span>
              <span className="text-[11px] font-mono px-2 py-0.5 rounded-full bg-blue-100 text-blue-800">
                {filteredPayments.length} de {unmappedPayments.length}
              </span>
            </h4>
          </div>

          {/* Campo de Busca de Pagamentos / Recebimentos */}
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              placeholder={isReceivable ? "Buscar por cliente, histórico ou valor..." : "Buscar por fornecedor, histórico ou valor..."}
              value={searchPay}
              onChange={(e) => setSearchPay(e.target.value)}
              className="w-full pl-8 pr-3 py-1.5 text-xs border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500 bg-slate-50/50"
            />
          </div>

          <div className="max-h-96 overflow-y-auto space-y-2 pr-1 border border-slate-200 rounded-lg p-2 bg-slate-50">
            {filteredPayments.length === 0 ? (
              <div className="p-8 text-center text-slate-400 text-xs">
                {isReceivable
                  ? "Nenhum recebimento sem nota pendente."
                  : "Nenhum pagamento sem provisão pendente."}
              </div>
            ) : (
              filteredPayments.map((pay) => {
                const isSelected = selectedPays.includes(pay.id);
                const isHistExpanded = showFullHistory || expandedHistories.has(pay.id);

                return (
                  <div
                    key={pay.id}
                    onClick={() => handleSelectPayment(pay.id)}
                    className={`p-3 rounded-lg border text-xs cursor-pointer transition relative ${
                      isSelected
                        ? "bg-blue-100/90 border-blue-500 shadow-sm ring-2 ring-blue-500"
                        : "bg-white border-slate-200 hover:border-blue-300"
                    }`}
                  >
                    <div className="flex justify-between font-bold text-slate-900">
                      <div className="flex items-center space-x-1.5">
                        <span className="text-slate-800 font-bold">Lançamento #{pay.row_index}</span>
                        {isSelected && (
                          <span className="px-1.5 py-0.5 rounded text-[9px] font-bold bg-blue-600 text-white inline-flex items-center gap-0.5">
                            <Check className="w-2.5 h-2.5" />
                            Selecionado
                          </span>
                        )}
                      </div>
                      <span className="font-mono font-bold text-blue-800">{formatMoney(pay.remaining_amount)}</span>
                    </div>

                    <p className="text-[11px] text-slate-700 font-semibold truncate mt-1" title={pay.extracted_supplier}>
                      {pay.extracted_supplier || (isReceivable ? "Sem cliente identificado" : "Sem fornecedor claro")}
                    </p>

                    {/* Exibição do Histórico */}
                    {isHistExpanded ? (
                      <div
                        onClick={(e) => e.stopPropagation()}
                        className="mt-1.5 p-2 rounded bg-blue-50 border border-blue-200 text-[11px] font-mono text-slate-800 break-words whitespace-pre-wrap select-text leading-relaxed cursor-text"
                      >
                        <div className="flex justify-between items-center text-[10px] text-blue-900 font-semibold mb-1">
                          <span>Data: {formatAccountingDate(pay.trans_date)} • Histórico Completo:</span>
                          <button
                            type="button"
                            onClick={(e) => toggleItemHistory(pay.id, e)}
                            className="text-blue-700 hover:text-blue-950 font-bold underline cursor-pointer"
                          >
                            recolher
                          </button>
                        </div>
                        {pay.history || "Sem histórico"}
                      </div>
                    ) : (
                      <div className="mt-0.5 flex items-start justify-between gap-1.5">
                        <p className="text-[10px] text-slate-500 font-mono line-clamp-1 flex-1" title={pay.history}>
                          {formatAccountingDate(pay.trans_date)} • {pay.history}
                        </p>
                        <button
                          type="button"
                          onClick={(e) => toggleItemHistory(pay.id, e)}
                          className="text-[10px] text-blue-600 hover:text-blue-800 font-semibold shrink-0 hover:underline"
                        >
                          Ler mais
                        </button>
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </div>
      </div>

      {/* PAINEL DE AUDITORIA E COMPARAÇÃO DOS SELECIONADOS */}
      {(selectedInvObjs.length > 0 || selectedPayObjs.length > 0) && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 p-4 bg-slate-50 rounded-xl border border-slate-200">
          {/* Detalhes Notas Selecionadas */}
          {selectedInvObjs.length > 0 ? (
            <div className="p-3.5 bg-amber-50/90 rounded-lg border border-amber-300 text-xs space-y-2">
              <div className="flex justify-between items-center font-bold text-amber-950 border-b border-amber-200 pb-1.5">
                <span className="text-sm">
                  {selectedInvObjs.length === 1
                    ? `Nota Fiscal: NF ${displayNf(invObj.extracted_nf, invObj.history)}`
                    : `${selectedInvObjs.length} Notas Fiscais Selecionadas`}
                </span>
                <div className="flex items-center space-x-2">
                  <span className="font-mono text-sm text-amber-900">{formatMoney(totalInvSelected)}</span>
                  <button
                    type="button"
                    onClick={() => setSelectedInvs([])}
                    className="text-[10px] font-semibold text-amber-700 hover:text-amber-950 underline"
                    title="Desmarcar todas as notas"
                  >
                    desmarcar
                  </button>
                </div>
              </div>
              {selectedInvObjs.length === 1 ? (
                <>
                  <p className="font-semibold text-slate-800">{invObj.extracted_supplier || (isReceivable ? "Cliente não identificado" : "Fornecedor não identificado")}</p>
                  <p className="text-[11px] text-slate-600">Data de Emissão: <strong className="font-mono">{formatAccountingDate(invObj.trans_date)}</strong></p>
                  <div className="mt-1">
                    <span className="text-[10px] font-bold text-amber-900 uppercase tracking-wider">
                      {isReceivable ? "Histórico Integral da Nota:" : "Histórico Integral da Provisão:"}
                    </span>
                    <div className="mt-1 p-2 bg-white rounded border border-amber-200 font-mono text-[11px] text-slate-900 break-words whitespace-pre-wrap select-text leading-relaxed">
                      {invObj.history}
                    </div>
                  </div>
                </>
              ) : (
                <div className="space-y-1.5 max-h-40 overflow-y-auto">
                  {selectedInvObjs.map((inv) => (
                    <div key={inv.id} className="flex items-center justify-between gap-2 bg-white rounded border border-amber-200 px-2.5 py-1.5">
                      <span className="truncate font-semibold text-slate-800">
                        NF {displayNf(inv.extracted_nf, inv.history)} • {formatAccountingDate(inv.trans_date)}
                      </span>
                      <div className="flex items-center gap-2 shrink-0">
                        <span className="font-mono font-bold text-amber-900">{formatMoney(inv.remaining_amount)}</span>
                        <button
                          type="button"
                          onClick={() => handleSelectInvoice(inv.id)}
                          className="text-amber-600 hover:text-rose-600"
                          title="Remover nota"
                        >
                          <X className="w-3 h-3" />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : (
            <div className="p-6 rounded-lg border-2 border-dashed border-amber-200 text-center text-amber-700 text-xs italic flex items-center justify-center">
              Selecione uma ou mais notas fiscais na coluna 1.
            </div>
          )}

          {/* Detalhes Pagamentos / Recebimentos Selecionados */}
          {selectedPayObjs.length > 0 ? (
            <div className="p-3.5 bg-blue-50/90 rounded-lg border border-blue-300 text-xs space-y-2">
              <div className="flex justify-between items-center font-bold text-blue-950 border-b border-blue-200 pb-1.5">
                <span className="text-sm">
                  {selectedPayObjs.length === 1
                    ? `${isReceivable ? "Recebimento" : "Pagamento"}: Lançamento #${payObj.row_index}`
                    : `${selectedPayObjs.length} ${isReceivable ? "Recebimentos" : "Pagamentos"} Selecionados`}
                </span>
                <div className="flex items-center space-x-2">
                  <span className="font-mono text-sm text-blue-900">{formatMoney(totalPaySelected)}</span>
                  <button
                    type="button"
                    onClick={() => setSelectedPays([])}
                    className="text-[10px] font-semibold text-blue-700 hover:text-blue-950 underline"
                    title="Desmarcar todos"
                  >
                    desmarcar
                  </button>
                </div>
              </div>
              {selectedPayObjs.length === 1 ? (
                <>
                  <p className="font-semibold text-slate-800">{payObj.extracted_supplier || "Sem nome identificado"}</p>
                  <p className="text-[11px] text-slate-600">{isReceivable ? "Data do Recebimento:" : "Data do Pagamento:"} <strong className="font-mono">{formatAccountingDate(payObj.trans_date)}</strong></p>
                  <div className="mt-1">
                    <span className="text-[10px] font-bold text-blue-900 uppercase tracking-wider">
                      {isReceivable ? "Histórico Integral do Recebimento:" : "Histórico Integral do Pagamento:"}
                    </span>
                    <div className="mt-1 p-2 bg-white rounded border border-blue-200 font-mono text-[11px] text-slate-900 break-words whitespace-pre-wrap select-text leading-relaxed">
                      {payObj.history}
                    </div>
                  </div>
                </>
              ) : (
                <div className="space-y-1.5 max-h-40 overflow-y-auto">
                  {selectedPayObjs.map((pay) => (
                    <div key={pay.id} className="flex items-center justify-between gap-2 bg-white rounded border border-blue-200 px-2.5 py-1.5">
                      <span className="truncate font-semibold text-slate-800">
                        Lanç. #{pay.row_index} • {formatAccountingDate(pay.trans_date)}
                      </span>
                      <div className="flex items-center gap-2 shrink-0">
                        <span className="font-mono font-bold text-blue-900">{formatMoney(pay.remaining_amount)}</span>
                        <button
                          type="button"
                          onClick={() => handleSelectPayment(pay.id)}
                          className="text-blue-600 hover:text-rose-600"
                          title="Remover lançamento"
                        >
                          <X className="w-3 h-3" />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : (
            <div className="p-6 rounded-lg border-2 border-dashed border-blue-200 text-center text-blue-700 text-xs italic flex items-center justify-center">
              {isReceivable
                ? "Selecione um ou mais recebimentos na coluna 2."
                : "Selecione um ou mais pagamentos na coluna 2."}
            </div>
          )}
        </div>
      )}

      {/* Barra de Ação e Associação */}
      <div className="p-4 bg-slate-100/90 rounded-xl border border-slate-200 flex flex-col sm:flex-row items-center justify-between gap-4">
        <div className="text-xs text-slate-700">
          {isInvalidManyToMany ? (
            <span className="text-rose-700 font-semibold">
              Para manter rastreabilidade exata, selecione 1×1, várias notas × 1 {isReceivable ? "recebimento" : "pagamento"} ou 1 nota × vários {isReceivable ? "recebimentos" : "pagamentos"}.
            </span>
          ) : selectedInvObjs.length > 0 && selectedPayObjs.length > 0 ? (
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-bold text-amber-900 bg-amber-100 px-2.5 py-1 rounded border border-amber-200">
                {selectedInvObjs.length === 1
                  ? `NF ${displayNf(invObj.extracted_nf, invObj.history)}`
                  : `${selectedInvObjs.length} Notas`}: {formatMoney(totalInvSelected)}
              </span>
              <ArrowRight className="w-4 h-4 text-slate-400" />
              <span className="font-bold text-blue-900 bg-blue-100 px-2.5 py-1 rounded border border-blue-200">
                {selectedPayObjs.length === 1
                  ? (isReceivable ? "Recebimento" : "Pagamento")
                  : `${selectedPayObjs.length} ${isReceivable ? "Recebimentos" : "Pagamentos"}`}: {formatMoney(totalPaySelected)}
              </span>
              {Math.abs(totalInvSelected - totalPaySelected) < 0.005 ? (
                <span className="text-[11px] font-bold text-emerald-700 bg-emerald-100 px-2 py-0.5 rounded">
                  ✓ Soma 100% Igual
                </span>
              ) : (
                <span className="text-[11px] font-bold text-amber-700 bg-amber-100 px-2 py-0.5 rounded">
                  Diferença: {formatMoney(Math.abs(totalInvSelected - totalPaySelected))}
                </span>
              )}
            </div>
          ) : (
            <span className="text-slate-500 italic">
              {isReceivable
                ? "Selecione uma ou mais notas à esquerda e recebimentos à direita (1×1, N×1 ou 1×N)."
                : "Selecione uma ou mais notas à esquerda e pagamentos à direita (1×1, N×1 ou 1×N)."}
            </span>
          )}
        </div>

        <button
          disabled={selectedInvObjs.length === 0 || selectedPayObjs.length === 0 || isInvalidManyToMany || loading}
          onClick={handleMatch}
          className="px-6 py-2.5 bg-blue-600 hover:bg-blue-500 disabled:bg-slate-300 text-white rounded-lg text-xs font-bold shadow-md transition disabled:cursor-not-allowed whitespace-nowrap flex items-center gap-2"
        >
          {loading ? (
            <>
              <Loader2 className="w-4 h-4 animate-spin" />
              <span>Conciliando e auditando...</span>
            </>
          ) : (
            <span>Confirmar Conciliação Manual</span>
          )}
        </button>
      </div>
    </div>
  );
};
