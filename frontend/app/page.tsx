"use client";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import StatusBadge from "@/components/StatusBadge";
import UploadZone from "@/components/UploadZone";
import { api, DocumentSummary, money } from "@/lib/api";

const FILTERS = [
  { key: "all", label: "All" },
  { key: "needs_review", label: "Needs review" },
  { key: "processed", label: "Processed" },
  { key: "reviewed", label: "Reviewed" },
  { key: "active", label: "In progress" },
  { key: "failed", label: "Failed" },
];

export default function DocumentsPage() {
  const [docs, setDocs] = useState<DocumentSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState("all");

  const load = useCallback(async () => {
    try {
      setDocs(await api.listDocuments());
      setError(null);
    } catch (e) {
      setError(`Can't reach the API (${(e as Error).message}). It may still be starting; this page retries automatically.`);
    }
  }, []);

  useEffect(() => { load(); }, [load]);
  const active = docs?.some((d) => d.status === "queued" || d.status === "processing");
  useEffect(() => {
    const t = setInterval(load, active || error ? 1500 : 8000);
    return () => clearInterval(t);
  }, [active, error, load]);

  const counts = useMemo(() => {
    const c: Record<string, number> = { all: docs?.length ?? 0 };
    for (const d of docs ?? []) {
      c[d.status] = (c[d.status] ?? 0) + 1;
      if (d.status === "queued" || d.status === "processing") c.active = (c.active ?? 0) + 1;
    }
    return c;
  }, [docs]);
  const shown = (docs ?? []).filter((d) =>
    filter === "all" ? true : filter === "active" ? d.status === "queued" || d.status === "processing" : d.status === filter);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold">Documents</h1>
        <p className="mt-1 text-sm text-slate-600">Upload invoices; each one is parsed, extracted, validated and checked for duplicates in the background.</p>
      </div>
      <UploadZone onUploaded={load} />
      {error && <p className="rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-700">{error}</p>}

      <div className="card overflow-hidden">
        <div className="flex flex-wrap gap-1 border-b border-slate-200 px-3 py-2">
          {FILTERS.map((f) => (
            <button key={f.key} onClick={() => setFilter(f.key)}
              className={`rounded-md px-2.5 py-1 text-sm ${filter === f.key ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-100"}`}>
              {f.label} <span className="ml-0.5 tabular-nums opacity-70">{counts[f.key] ?? 0}</span>
            </button>
          ))}
        </div>
        {docs === null ? (
          <div className="space-y-2 p-4">{[0, 1, 2].map((i) => <div key={i} className="h-9 animate-pulse rounded bg-slate-100" />)}</div>
        ) : shown.length === 0 ? (
          <div className="px-6 py-12 text-center">
            <p className="text-sm font-medium text-slate-800">{docs.length ? "No documents match this filter" : "No documents yet"}</p>
            <p className="mt-1 text-sm text-slate-500">
              {docs.length ? "Choose another filter above." : "Upload an invoice above to get started; sample files are in the repo's samples/ folder."}
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] text-sm" data-testid="documents-table">
              <thead className="bg-slate-50 text-left text-xs font-medium uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-4 py-2">File</th><th className="px-4 py-2">Status</th><th className="px-4 py-2">Vendor</th>
                  <th className="px-4 py-2">Invoice #</th><th className="px-4 py-2 text-right">Total</th><th className="px-4 py-2">Checks</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {shown.map((d) => (
                  <tr key={d.id} className="hover:bg-slate-50" data-testid="document-row" data-filename={d.filename}>
                    <td className="max-w-[260px] px-4 py-2.5">
                      <Link href={`/documents/${d.id}`} className="block truncate font-medium text-brand-700 hover:underline">{d.filename}</Link>
                      <span className="text-xs uppercase text-slate-400">{d.file_type}</span>
                    </td>
                    <td className="px-4 py-2.5"><StatusBadge status={d.status} /></td>
                    <td className="max-w-[220px] truncate px-4 py-2.5">{d.vendor_name ?? <span className="text-slate-400">—</span>}</td>
                    <td className="px-4 py-2.5 font-mono text-xs">{d.invoice_number ?? <span className="text-slate-400">—</span>}</td>
                    <td className="px-4 py-2.5 text-right tabular-nums">{money(d.total, d.currency)}</td>
                    <td className="px-4 py-2.5 text-xs">
                      {d.status === "failed" ? <span className="text-rose-700" title={d.error ?? ""}>Could not process</span>
                        : d.is_duplicate ? <span className="font-medium text-amber-800">Possible duplicate</span>
                        : d.issue_count ? <span className="text-amber-800">{d.issue_count} issue{d.issue_count > 1 ? "s" : ""}</span>
                        : d.is_valid ? <span className="text-emerald-700">All checks passed</span> : <span className="text-slate-400">—</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
