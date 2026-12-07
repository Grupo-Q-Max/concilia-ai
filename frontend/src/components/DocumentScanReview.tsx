"use client";

import { useEffect, useId, useRef, useState } from "react";
import type { ReviewedDocument, ScanBalanceCheck, ScanCell } from "@/lib/api";

interface Props {
  file: File;
  review: ReviewedDocument;
  balanceCheck?: ScanBalanceCheck;
  onApply: (review: ReviewedDocument) => void;
  onCancel: () => void;
}

const currency = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const lowConfidence = (cell: ScanCell) => cell.confidence != null && cell.confidence < 0.8;

export default function DocumentScanReview({ file, review, balanceCheck, onApply, onCancel }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [pages, setPages] = useState(review.pages);
  const [pageIndex, setPageIndex] = useState(Math.max(0, review.pages.findIndex((page) => page.scanned)));
  const [sourceUrl, setSourceUrl] = useState("");
  const [edited, setEdited] = useState(false);
  const page = pages[pageIndex];

  useEffect(() => {
    const modal = dialog.current;
    if (modal && !modal.open) modal.showModal();
    const url = URL.createObjectURL(file);
    setSourceUrl(url);
    return () => {
      modal?.close();
      URL.revokeObjectURL(url);
    };
  }, [file]);

  const editCell = (rowIndex: number, cellIndex: number, text: string) => {
    setEdited(true);
    setPages((previous) => previous.map((item, index) => index !== pageIndex ? item : {
      ...item,
      rows: item.rows.map((row, rowNumber) => rowNumber !== rowIndex ? row : row.map((cell, column) =>
        column === cellIndex ? { ...cell, text } : cell)),
    }));
  };

  return (
    <dialog
      ref={dialog}
      aria-labelledby={titleId}
      onCancel={(event) => { event.preventDefault(); onCancel(); }}
      className="w-[min(76rem,calc(100%-2rem))] max-w-none rounded-2xl border border-slate-200 p-0 text-slate-900 shadow-xl backdrop:bg-slate-950/50"
    >
      <div className="space-y-4 p-5">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 id={titleId} className="text-lg font-bold">Revise a leitura do arquivo</h2>
            <p className="break-all text-sm text-slate-600">{file.name}</p>
          </div>
          {sourceUrl && (
            <a href={sourceUrl} target="_blank" rel="noreferrer" className="rounded-lg border border-slate-200 px-3 py-2 text-sm font-semibold text-blue-800">
              Abrir original
            </a>
          )}
        </header>
        <p className="text-sm text-slate-700">
          Confira datas, valores e sinais no original. Você pode corrigir os campos antes de continuar. O amarelo indica campos com menor confiança.
        </p>
        {balanceCheck && (
          <div role="status" className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm">
            {edited ? "O saldo será recalculado com as correções ao continuar." : (
              <div className="flex flex-wrap gap-x-5 gap-y-1">
                <span>Saldo no extrato <strong>{balanceCheck.reported === null ? "Não identificado" : currency.format(Number(balanceCheck.reported))}</strong></span>
                <span>Saldo calculado <strong>{currency.format(Number(balanceCheck.calculated))}</strong></span>
                {balanceCheck.difference !== null && (
                  <span className={Number(balanceCheck.difference) !== 0 ? "font-bold text-amber-800" : "text-emerald-800"}>
                    Diferença {currency.format(Number(balanceCheck.difference))}
                  </span>
                )}
              </div>
            )}
          </div>
        )}
        <label className="flex flex-wrap items-center gap-2 text-sm font-semibold">
          Página ou imagem
          <select className="max-w-full rounded-lg border border-slate-300 px-2 py-1.5 text-sm font-normal"
            value={pageIndex} onChange={(event) => setPageIndex(Number(event.target.value))}>
            {pages.map((item, index) => <option key={index} value={index}>{item.label}{item.scanned ? " · OCR" : ""}</option>)}
          </select>
        </label>
        <div className={sourceUrl && /\.(pdf|png|jpe?g)$/i.test(file.name) ? "grid gap-3 lg:grid-cols-2" : ""}>
          {sourceUrl && /\.pdf$/i.test(file.name) && (
            <iframe title="Página do PDF original" src={`${sourceUrl}#page=${pageIndex + 1}`}
              className="hidden h-[45vh] w-full rounded-lg border border-slate-200 lg:block" />
          )}
          {sourceUrl && /\.(png|jpe?g)$/i.test(file.name) && (
            <div className="hidden h-[45vh] overflow-auto rounded-lg border border-slate-200 lg:block">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={sourceUrl} alt="Documento original" className="h-auto w-full" />
            </div>
          )}
          <div className="max-h-[45vh] overflow-auto rounded-lg border border-slate-200">
          {page.rows.length === 0 && <p className="p-3 text-sm text-slate-600">Página em branco.</p>}
          {page.rows.map((row, rowIndex) => (
            <div key={rowIndex} className="flex flex-wrap items-center gap-2 border-b border-slate-100 px-3 py-1.5 last:border-0">
              <span className="w-8 shrink-0 text-right text-xs tabular-nums text-slate-500">{rowIndex + 1}</span>
              {row.map((cell, column) => (
                <input key={column} type="text" value={cell.text} maxLength={4000}
                  aria-label={`${page.label}, linha ${rowIndex + 1}, campo ${column + 1}`}
                  onChange={(event) => editCell(rowIndex, column, event.target.value)}
                  style={{ flexGrow: Math.max(1, cell.x1 - cell.x0), flexBasis: Math.min(340, Math.max(76, cell.text.length * 7 + 15)) }}
                  className={`min-w-0 rounded border px-2 py-1 text-xs focus:outline-none focus:ring-2 focus:ring-blue-500 ${lowConfidence(cell) ? "border-amber-400 bg-amber-50" : "border-slate-200 bg-white"}`}
                />
              ))}
            </div>
          ))}
        </div>
        </div>
        <footer className="flex flex-wrap justify-end gap-2">
          <button type="button" onClick={onCancel} className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold">Cancelar</button>
          <button type="button" onClick={() => onApply({ ...review, pages })} className="rounded-lg bg-blue-700 px-4 py-2 text-sm font-bold text-white hover:bg-blue-800">
            Usar leitura revisada
          </button>
        </footer>
      </div>
    </dialog>
  );
}
