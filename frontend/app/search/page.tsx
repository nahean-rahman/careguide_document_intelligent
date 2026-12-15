"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import StatusBadge from "@/components/StatusBadge";
import { api, money, SearchResult } from "@/lib/api";

const MODES = [
  { key: "hybrid", label: "Hybrid", hint: "Keyword and meaning combined (recommended)" },
  { key: "keyword", label: "Keyword", hint: "Exact words, invoice numbers, vendor names" },
  { key: "semantic", label: "Semantic", hint: "Similar meaning, e.g. “mobility equipment”" },
];

export default function SearchPage() {
  const [q, setQ] = useState("");
  const [mode, setMode] = useState("hybrid");
  const [results, setResults] = useState<SearchResult[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run(query = q, m = mode) {
    if (!query.trim()) return;
    setLoading(true);
    setError(null);
    try {
      setResults((await api.search(query.trim(), m)).results);
    } catch (e) {
      setError(`Search failed: ${(e as Error).message}`);
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => { if (results !== null) run(q, mode); /* re-run on mode change */ // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode]);

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold">Search invoices</h1>
        <p className="mt-1 text-sm text-slate-600">Full-text search over extracted fields and document text, plus semantic search with local embeddings.</p>
      </div>
      <form className="card flex flex-col gap-3 p-4 sm:flex-row sm:items-end" onSubmit={(e) => { e.preventDefault(); run(); }}>
        <div className="flex-1">
          <label htmlFor="q" className="label">Search</label>
          <input id="q" className="input" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Vendor, invoice number, item…" autoFocus />
        </div>
        <div>
          <span className="label">Mode</span>
          <div className="flex rounded-md border border-slate-300 p-0.5" role="radiogroup" aria-label="Search mode">
            {MODES.map((m) => (
              <button type="button" role="radio" aria-checked={mode === m.key} key={m.key} title={m.hint} onClick={() => setMode(m.key)}
                className={`rounded px-3 py-1 text-sm ${mode === m.key ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-100"}`}>{m.label}</button>
            ))}
          </div>
        </div>
        <button className="btn-primary" disabled={loading || !q.trim()}>{loading ? "Searching…" : "Search"}</button>
      </form>
      <p className="text-xs text-slate-500">{MODES.find((m) => m.key === mode)?.hint}</p>
      {error && <p className="text-sm text-rose-700">{error}</p>}
      {results !== null && (
        results.length === 0 ? (
          <div className="card px-6 py-10 text-center text-sm">
            <p className="font-medium">No invoices match “{q}”</p>
            <p className="mt-1 text-slate-500">Try fewer words, or switch to Semantic to match by meaning.</p>
          </div>
        ) : (
          <ul className="space-y-2" data-testid="search-results">
            {results.map((r) => (
              <li key={r.document_id} className="card p-4 hover:border-slate-300">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <Link href={`/documents/${r.document_id}`} className="tap-link font-medium text-brand-700 hover:underline">
                    {r.vendor_name ?? "Unknown vendor"} <span className="font-mono text-sm text-slate-500">{r.invoice_number}</span>
                  </Link>
                  <div className="flex items-center gap-3 text-sm">
                    <span className="tabular-nums">{money(r.total, r.currency)}</span>
                    <StatusBadge status={r.status} />
                    <span className="text-xs tabular-nums text-slate-400" title="Relevance score">{r.score.toFixed(3)}</span>
                  </div>
                </div>
                <p className="mt-0.5 text-xs text-slate-500">{r.filename}{r.invoice_date ? ` · ${r.invoice_date}` : ""}</p>
                {/* snippet comes from Postgres ts_headline over our own extracted text; only <mark> tags are added */}
                {r.snippet && <p className="mt-2 text-sm text-slate-600" dangerouslySetInnerHTML={{ __html: escapeExceptMark(r.snippet) }} />}
              </li>
            ))}
          </ul>
        )
      )}
    </div>
  );
}

function escapeExceptMark(html: string) {
  return html.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/&lt;mark&gt;/g, "<mark>").replace(/&lt;\/mark&gt;/g, "</mark>").replace(/\n/g, " ");
}
