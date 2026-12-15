import Link from "next/link";
import { CrossCheck } from "@/lib/api";

const show = (v: string | null) => (v === null || v === "" ? "—" : v);

export default function CrossChecks({ checks }: { checks: CrossCheck[] }) {
  if (!checks.length) return null;
  const bad = checks.filter((c) => c.status === "mismatch").length;
  return (
    <div className="card p-4" data-testid="cross-checks">
      <div className="flex items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold">Cross verification</h2>
        <span className={`text-xs font-medium ${bad ? "text-rose-700" : "text-emerald-700"}`}>
          {bad ? `${bad} of ${checks.length} record${checks.length > 1 ? "s" : ""} disagree` : `Matches ${checks.length} record${checks.length > 1 ? "s" : ""}`}
        </span>
      </div>
      <ul className="mt-3 space-y-3">
        {checks.map((c, i) => {
          const diffs = c.fields.filter((f) => !f.ok);
          const li = c.line_items;
          const lineProblems = li ? li.mismatched.length + li.only_here.length + li.only_there.length : 0;
          return (
            <li key={i} data-testid="cross-check" data-status={c.status} className="rounded-md border border-slate-200">
              <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm">
                <span className="min-w-0">
                  <span className={`mr-2 font-medium ${c.status === "match" ? "text-emerald-700" : "text-rose-700"}`}>
                    {c.status === "match" ? "Matches" : "Doesn't match"}
                  </span>
                  <Link href={`/documents/${c.source_document_id}`} className="tap-link inline-block break-all text-brand-700 hover:underline">{c.source_filename}</Link>
                  {c.source_kind === "ledger" && c.ledger_row ? <span className="text-slate-500"> · ledger row {c.ledger_row}</span> : null}
                </span>
                <span className="text-xs text-slate-500">
                  {c.fields.length} field{c.fields.length === 1 ? "" : "s"} compared{li ? ` · ${li.matched + li.mismatched.length} line${li.matched + li.mismatched.length === 1 ? "" : "s"} paired` : ""}
                </span>
              </div>
              {(diffs.length > 0 || lineProblems > 0) && (
                <div className="border-t border-slate-100 px-3 py-2 text-sm">
                  {diffs.length > 0 && (
                    <table className="w-full text-left text-xs">
                      <thead className="text-slate-500"><tr><th className="pb-1 font-medium">Field</th><th className="pb-1 font-medium">This invoice</th><th className="pb-1 font-medium">{c.source_kind === "ledger" ? "Ledger" : "Reference"}</th></tr></thead>
                      <tbody>
                        {diffs.map((f) => (
                          <tr key={f.field}><td className="py-0.5 pr-2 capitalize">{f.label}</td>
                            <td className="py-0.5 pr-2 font-mono">{show(f.this)}</td><td className="py-0.5 font-mono text-rose-700">{show(f.other)}</td></tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                  {li && lineProblems > 0 && (
                    <ul className="mt-2 space-y-0.5 text-xs text-amber-800">
                      {li.mismatched.map((m, j) => (
                        <li key={`m${j}`}>“{m.description}”: {m.differences.map((d) => `${d.field} ${show(d.this)} vs ${show(d.other)}`).join(", ")}</li>
                      ))}
                      {li.only_here.map((d, j) => <li key={`h${j}`}>“{d}” is on this invoice only</li>)}
                      {li.only_there.map((d, j) => <li key={`t${j}`}>“{d}” is on the reference only</li>)}
                    </ul>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
