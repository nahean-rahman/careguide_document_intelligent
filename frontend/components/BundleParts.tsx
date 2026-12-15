import Link from "next/link";
import StatusBadge from "@/components/StatusBadge";
import { Child, money } from "@/lib/api";

export default function BundleParts({ parts, pages }: { parts: Child[]; pages: number | null }) {
  return (
    <div className="card overflow-x-auto" data-testid="bundle-parts">
      <div className="px-4 pt-4">
        <h2 className="text-sm font-semibold">Invoices found in this file</h2>
        <p className="mt-1 text-xs text-slate-500">
          {pages ?? "?"} pages, split into {parts.length} invoices where the invoice number changes. Each part is extracted, validated and reviewed on its own.
        </p>
      </div>
      <table className="mt-3 w-full min-w-[520px] text-sm">
        <thead className="bg-slate-50 text-left text-xs font-medium uppercase tracking-wide text-slate-500">
          <tr><th className="px-3 py-2">Pages</th><th className="px-3 py-2">Invoice #</th><th className="px-3 py-2">Vendor</th>
            <th className="px-3 py-2 text-right">Total</th><th className="px-3 py-2">Status</th></tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {parts.map((p) => (
            <tr key={p.id} data-testid="bundle-part">
              <td className="px-3 py-2 tabular-nums">
                <Link className="text-brand-700 hover:underline" href={`/documents/${p.id}`}>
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
  );
}
