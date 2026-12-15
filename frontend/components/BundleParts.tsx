import Link from "next/link";
import StatusBadge from "@/components/StatusBadge";
import { Child, money } from "@/lib/api";

export default function BundleParts({ parts, pages }: { parts: Child[]; pages: number | null }) {
  return (
    <div className="card" data-testid="bundle-parts">
      <div className="px-4 pt-4">
        <h2 className="text-sm font-semibold">Invoices found in this file</h2>
        <p className="mt-1 text-xs text-slate-500">
          {pages ?? "?"} pages, split into {parts.length} invoices where the invoice number changes. Each part is extracted, validated and reviewed on its own.
        </p>
      </div>
      <ul className="mt-3 divide-y divide-slate-100 md:hidden" data-testid="bundle-cards">
        {parts.map((p) => (
          <li key={p.id} className="relative px-4 py-3 text-sm active:bg-slate-50" data-testid="bundle-card">
            <div className="flex items-center justify-between gap-3">
              <Link className="font-medium text-brand-700 after:absolute after:inset-0" href={`/documents/${p.id}`}>
                Pages {p.page_start === p.page_end ? p.page_start : `${p.page_start}–${p.page_end}`}
              </Link>
              <StatusBadge status={p.status} />
            </div>
            <div className="mt-1 flex items-baseline justify-between gap-3">
              <span className="min-w-0 truncate"><span className="font-mono text-xs">{p.invoice_number ?? "—"}</span> · {p.vendor_name ?? "—"}</span>
              <span className="shrink-0 tabular-nums">{money(p.total, p.currency)}</span>
            </div>
          </li>
        ))}
      </ul>
      <div className="hidden overflow-x-auto md:block">
      <table className="mt-3 w-full min-w-[520px] text-sm">
        <thead className="bg-slate-50 text-left text-xs font-medium uppercase tracking-wide text-slate-500">
          <tr><th className="px-3 py-2">Pages</th><th className="px-3 py-2">Invoice #</th><th className="px-3 py-2">Vendor</th>
            <th className="px-3 py-2 text-right">Total</th><th className="px-3 py-2">Status</th></tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {parts.map((p) => (
            <tr key={p.id} data-testid="bundle-part">
              <td className="px-3 py-2 tabular-nums">
                <Link className="tap-link inline-block min-w-[44px] text-brand-700 hover:underline" href={`/documents/${p.id}`}>
                  {p.page_start === p.page_end ? p.page_start : `${p.page_start}–${p.page_end}`}
                </Link>
              </td>
              <td className="px-3 py-2 font-mono text-xs">{p.invoice_number ?? "—"}</td>
              <td className="max-w-[200px] truncate px-3 py-2">{p.vendor_name ?? "—"}</td>
              <td className="px-3 py-2 text-right tabular-nums">{money(p.total, p.currency)}</td>
              <td className="px-3 py-2"><StatusBadge status={p.status} /></td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
    </div>
  );
}
