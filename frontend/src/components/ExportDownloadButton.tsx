"use client";

import { useState, type ReactNode } from "react";
import { authFetch } from "@/lib/api";

type Props = {
  url: string;
  filename: string;
  className?: string;
  title?: string;
  children: ReactNode;
};

export function ExportDownloadButton({ url, filename, className, title, children }: Props) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function download() {
    setBusy(true);
    setError("");
    try {
      const response = await authFetch(url);
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(typeof body?.detail === "string" ? body.detail : "Não foi possível exportar.");
      }
      const disposition = response.headers.get("content-disposition") ?? "";
      const namedFile = /filename="([^"]+)"/i.exec(disposition)?.[1];
      const objectUrl = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = objectUrl;
      link.download = namedFile || filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Não foi possível exportar.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="relative inline-flex">
      <button type="button" onClick={download} disabled={busy} aria-busy={busy} className={className} title={title}>
        {children}
      </button>
      {error && (
        <span role="alert" className="absolute right-0 top-full z-10 mt-1 w-56 rounded bg-white p-2 text-xs text-rose-800 shadow">
          {error}
        </span>
      )}
    </span>
  );
}
