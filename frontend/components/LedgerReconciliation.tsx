"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, money, Reconciliation } from "@/lib/api";

const TONE = { matched: "text-emerald-700", mismatch: "text-rose-700", missing: "text-amber-800" } as const;
const LABEL = { matched: "Matched", mismatch: "Amount differs", missing: "No invoice uploaded" } as const;

export default function LedgerReconciliation({ id, refreshKey }: { id: string; refreshKey: string }) {
  const [rec, setRec] = useState<Reconciliation | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.reconciliation(id).then(setRec, (e) => setError((e as Error).message));
  }, [id, refreshKey]);
  if (error) return <div className="card p-4 text-sm text-rose-700">Couldn&apos;t load the reconciliation: {error}</div>;
  if (!rec) return <div className="h-48 animate-pulse rounded-lg bg-slate-100" />;
  const s = rec.summary;
  return (
    <div className="space-y-4" data-testid="reconciliation">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {([["Matched", s.matched, "matched"], ["Amount differs", s.mismatch, "mismatch"], ["Missing invoice", s.missing, "missing"],
           ["Not in ledger", s.not_in_ledger, "nil"]] as const).map(([label, n, key]) => (
          <div key={key} className="card px-3 py-2" data-testid={`rec-${key}`}>
            <p className="text-xs text-slate-500">{label}</p><p className="text-lg font-semibold tabular-nums">{n}</p>
          </div>
        ))}
      </div>
      <ul className="card divide-y divide-slate-100 md:hidden" data-testid="ledger-cards">
        {rec.rows.map((r) => (
          <li key={r.row} className="px-4 py-3 text-sm" data-testid="ledger-card" data-status={r.status}>
            <div className="flex items-baseline justify-between gap-3">
              <span className="min-w-0 truncate"><span className="mr-1.5 tabular-nums text-slate-400">#{r.row}</span><span className="font-mono text-xs">{r.invoice_number ?? "—"}</span></span>
              <span className="shrink-0 tabular-nums">{money(r.total, r.currency)}</span>
            </div>
            <p className="truncate text-slate-600">{r.vendor_name ?? "—"}</p>
            <p className={`mt-1 text-xs font-medium ${TONE[r.status]}`}>{LABEL[r.status]}</p>
            {r.differences.map((d) => <p key={d.field} className="text-xs text-slate-600">{d.label}: invoice {d.this ?? "—"}, ledger {d.other ?? "—"}</p>)}
            {r.document_id && <Link className="tap-link inline-block break-all text-xs text-brand-700 hover:underline" href={`/documents/${r.document_id}`}>{r.filename}</Link>}
          </li>
        ))}
      </ul>
      <div className="card hidden overflow-x-auto md:block">
        <table className="w-full min-w-[560px] text-sm">
          <thead className="bg-slate-50 text-left text-xs font-medium uppercase tracking-wide text-slate-500">
            <tr><th className="px-3 py-2">Row</th><th className="px-3 py-2">Invoice #</th><th className="px-3 py-2">Vendor</th>
              <th className="px-3 py-2 text-right">Ledger total</th><th className="px-3 py-2">Result</th></tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {rec.rows.map((r) => (
              <tr key={r.row} data-testid="ledger-row" data-status={r.status}>
                <td className="px-3 py-2 tabular-nums text-slate-500">{r.row}</td>
                <td className="whitespace-nowrap px-3 py-2 font-mono text-xs">{r.invoice_number ?? "—"}</td>
                <td className="max-w-[200px] truncate px-3 py-2">{r.vendor_name ?? "—"}</td>
                <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{money(r.total, r.currency)}</td>
                <td className="px-3 py-2 text-xs">
                  <span className={`font-medium ${TONE[r.status]}`}>{LABEL[r.status]}</span>
                  {r.differences.map((d) => <span key={d.field} className="block text-slate-600">{d.label}: invoice {d.this ?? "—"}, ledger {d.other ?? "—"}</span>)}
                  {r.document_id && <Link className="tap-link block text-brand-700 hover:underline" href={`/documents/${r.document_id}`}>{r.filename}</Link>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rec.not_in_ledger.length > 0 && (
        <div className="card p-4">
          <h2 className="text-sm font-semibold">Uploaded invoices missing from this ledger</h2>
          <ul className="mt-2 space-y-1 text-sm">
            {rec.not_in_ledger.map((i) => (
              <li key={i.document_id} data-testid="not-in-ledger">
                <Link className="tap-link inline-block break-all text-brand-700 hover:underline" href={`/documents/${i.document_id}`}>{i.filename}</Link>
                <span className="text-slate-500"> · {i.invoice_number ?? "no number"} · {i.vendor_name ?? "unknown vendor"} · {i.total ?? "—"}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
