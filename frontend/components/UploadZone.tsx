"use client";
import { useRef, useState } from "react";
import { api } from "@/lib/api";

const ACCEPT = ".pdf,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp,.xlsx,.xls,.csv,.tsv";

export default function UploadZone({ onUploaded }: { onUploaded: () => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const [busy, setBusy] = useState(false);
  const [role, setRole] = useState<"invoice" | "reference">("invoice");
  const [message, setMessage] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  async function send(files: File[]) {
    if (!files.length) return;
    setBusy(true);
    setMessage(null);
    try {
      const res = await api.upload(files, role);
      const what = role === "reference" ? "reference record" : "file";
      setMessage({ kind: "ok", text: `Queued ${res.length} ${what}${res.length > 1 ? "s" : ""} for processing.` });
      onUploaded();
    } catch (e) {
      setMessage({ kind: "error", text: `Upload failed: ${(e as Error).message}. Check the file type and try again.` });
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  }

  return (
    <div>
      <div role="radiogroup" aria-label="What are you uploading?" className="mb-2 inline-flex rounded-md border border-slate-200 bg-white p-0.5 text-sm">
        {([["invoice", "Invoices"], ["reference", "Reference records (PO, statement, ledger)"]] as const).map(([k, label]) => (
          <button key={k} type="button" role="radio" aria-checked={role === k} data-testid={`role-${k}`} onClick={() => setRole(k)}
            className={`rounded px-3 py-1 ${role === k ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-100"}`}>{label}</button>
        ))}
      </div>
      <div
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); send(Array.from(e.dataTransfer.files)); }}
        className={`flex flex-col items-center justify-center gap-3 rounded-lg border-2 border-dashed px-6 py-8 text-center transition-colors ${drag ? "border-brand-500 bg-brand-50" : "border-slate-300 bg-white"}`}
      >
        <svg aria-hidden className="h-8 w-8 text-slate-400" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5}>
          <path strokeLinecap="round" strokeLinejoin="round" d="M12 16.5V3m0 0L7.5 7.5M12 3l4.5 4.5M3 15v3.75A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V15" />
        </svg>
        <div>
          <p className="text-sm font-medium text-slate-800">
            {role === "invoice" ? "Drop invoices here, or choose files" : "Drop purchase orders, supplier statements, accounting exports or ledgers here"}
          </p>
          <p className="mt-1 text-xs text-slate-500">
            {role === "invoice"
              ? "PDF (text or scanned, one invoice or many in one file), JPG/PNG/TIFF images, Excel and CSV"
              : "Invoices are checked against these by invoice number: totals, tax, dates and line items. A ledger sheet is reconciled row by row."}
          </p>
        </div>
        <label className="btn-primary cursor-pointer">
          {busy ? "Uploading…" : "Choose files"}
          <input ref={input} data-testid="file-input" type="file" multiple accept={ACCEPT} className="sr-only" disabled={busy}
            onChange={(e) => send(Array.from(e.target.files ?? []))} />
        </label>
      </div>
      {message && (
        <p role="status" className={`mt-2 text-sm ${message.kind === "ok" ? "text-emerald-700" : "text-rose-700"}`}>{message.text}</p>
      )}
    </div>
  );
}
