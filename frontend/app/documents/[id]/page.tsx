"use client";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import BundleParts from "@/components/BundleParts";
import CrossChecks from "@/components/CrossChecks";
import LedgerReconciliation from "@/components/LedgerReconciliation";
import StatusBadge from "@/components/StatusBadge";
import { api, Correction, DocumentDetail, LineItem, money } from "@/lib/api";

type FieldKey = "vendor_name" | "invoice_number" | "invoice_date" | "due_date" | "currency" | "bill_to" | "subtotal" | "tax" | "total";
const FIELDS: { key: FieldKey; label: string; type?: string; mono?: boolean }[] = [
  { key: "vendor_name", label: "Vendor" },
  { key: "invoice_number", label: "Invoice number", mono: true },
  { key: "invoice_date", label: "Invoice date", type: "date" },
  { key: "due_date", label: "Due date", type: "date" },
  { key: "bill_to", label: "Bill to" },
  { key: "currency", label: "Currency", mono: true },
  { key: "subtotal", label: "Subtotal", mono: true },
  { key: "tax", label: "Tax", mono: true },
  { key: "total", label: "Total", mono: true },
];

const s = (v: unknown) => (v === null || v === undefined ? "" : String(v));
const num = (v: string) => (v.trim() === "" ? null : Number(v.replace(/,/g, "")));

function Confidence({ value }: { value: number | undefined }) {
  if (value === undefined) return null;
  const pct = Math.round(value * 100);
  const color = value >= 0.85 ? "bg-emerald-500" : value >= 0.6 ? "bg-amber-500" : "bg-rose-500";
  const text = value >= 0.85 ? "High" : value >= 0.6 ? "Check" : value > 0 ? "Low" : "Not found";
  return (
    <span className="inline-flex items-center gap-1 text-[11px] text-slate-500" title={`Extraction confidence ${pct}%`}>
      <span className={`h-1.5 w-1.5 rounded-full ${value > 0 ? color : "bg-slate-300"}`} />{text}
    </span>
  );
}

function fmtValue(v: unknown) {
  if (v === null || v === undefined || v === "") return "empty";
  if (Array.isArray(v)) return `${v.length} line item${v.length === 1 ? "" : "s"}`;
  return String(v);
}

export default function ReviewPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [doc, setDoc] = useState<DocumentDetail | null>(null);
  const [history, setHistory] = useState<Correction[]>([]);
  const [form, setForm] = useState<Record<FieldKey, string>>({} as Record<FieldKey, string>);
  const [items, setItems] = useState<LineItem[]>([]);
  const [reviewer, setReviewer] = useState("reviewer");
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [flash, setFlash] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [tab, setTab] = useState<"preview" | "text">("preview");
  const [notFound, setNotFound] = useState(false);

  const reset = useCallback((d: DocumentDetail) => {
    setDoc(d);
    if (d.invoice) {
      const f = {} as Record<FieldKey, string>;
      FIELDS.forEach(({ key }) => (f[key] = s(d.invoice![key])));
      setForm(f);
      const trim = (v: string | null) => (v === null ? null : String(Number(v)));
      setItems(d.invoice.line_items.map(({ description, quantity, unit_price, amount }) => ({ description, quantity: trim(quantity), unit_price, amount })));
    }
  }, []);

  const load = useCallback(async () => {
    try {
      const d = await api.getDocument(id);
      reset(d);
      setHistory(await api.history(id));
    } catch (e) {
      if ((e as Error).message.includes("not found")) setNotFound(true);
      else setFlash({ kind: "error", text: (e as Error).message });
    }
  }, [id, reset]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    const busy = (st: string) => st === "queued" || st === "processing";
    if (doc && (busy(doc.status) || doc.children.some((c) => busy(c.status)))) {
      const t = setInterval(load, 1500);
      return () => clearInterval(t);
    }
  }, [doc, load]);
  useEffect(() => { const saved = localStorage.getItem("reviewer"); if (saved) setReviewer(saved); }, []);

  const inv = doc?.invoice ?? null;
  const changedFields = useMemo(() => {
    if (!inv) return {};
    const out: Record<string, string | null> = {};
    FIELDS.forEach(({ key }) => {
      const before = s(inv[key]);
      const after = form[key] ?? "";
      const same = ["subtotal", "tax", "total"].includes(key) ? num(before) === num(after) : before === after;
      if (!same) out[key] = after.trim() === "" ? null : after.trim();
    });
    return out;
  }, [inv, form]);
  const itemsChanged = useMemo(() => {
    if (!inv) return false;
    const norm = (l: LineItem[]) => JSON.stringify(l.map((i) => [i.description.trim(), num(s(i.quantity)), num(s(i.unit_price)), num(s(i.amount))]));
    return norm(inv.line_items) !== norm(items);
  }, [inv, items]);
  const dirty = Object.keys(changedFields).length > 0 || itemsChanged;

  const lineSum = items.reduce((acc, i) => acc + (num(s(i.amount)) ?? 0), 0);
  const subtotal = num(form.subtotal ?? "");
  const sumMismatch = items.length > 0 && subtotal !== null && Math.abs(lineSum - subtotal) > 0.02;

  async function dismissDuplicate() {
    if (!doc) return;
    setSaving(true);
    setFlash(null);
    try {
      const updated = await api.correct(doc.id, { corrected_by: reviewer || "reviewer", note: note || undefined, not_duplicate: true });
      reset(updated);
      setHistory(await api.history(doc.id));
      setNote("");
      setFlash({ kind: "ok", text: "Marked as not a duplicate. Checks were re-run." });
    } catch (e) {
      setFlash({ kind: "error", text: `Couldn't save: ${(e as Error).message}` });
    } finally {
      setSaving(false);
    }
  }

  async function save(approveOnly = false) {
    if (!doc) return;
    setSaving(true);
    setFlash(null);
    localStorage.setItem("reviewer", reviewer);
    try {
      const body: Parameters<typeof api.correct>[1] = { corrected_by: reviewer || "reviewer", note: note || undefined };
      if (!approveOnly) {
        body.fields = changedFields;
        if (itemsChanged) body.line_items = items.map((i) => ({ ...i, description: i.description.trim() }));
      }
      const updated = await api.correct(doc.id, body);
      reset(updated);
      setHistory(await api.history(doc.id));
      setNote("");
      setFlash({ kind: "ok", text: approveOnly ? "Marked as reviewed." : "Corrections saved. Checks were re-run." });
    } catch (e) {
      setFlash({ kind: "error", text: `Couldn't save: ${(e as Error).message}` });
    } finally {
      setSaving(false);
    }
  }

  if (notFound) return (
    <div className="card px-6 py-12 text-center">
      <p className="font-medium">This document doesn&apos;t exist or was deleted.</p>
      <Link href="/" className="btn-secondary mt-4">Back to documents</Link>
    </div>
  );
  if (!doc) return <div className="h-96 animate-pulse rounded-lg bg-slate-100" />;

  const isImage = doc.file_type === "image";
  const isPdf = doc.file_type === "pdf";
  const errors = inv?.validation_issues.filter((i) => i.severity === "error") ?? [];
  const warnings = inv?.validation_issues.filter((i) => i.severity === "warning") ?? [];
  const fieldIssue = (k: string) => inv?.validation_issues.find((i) => i.field === k && i.severity === "error");

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <Link href="/" className="tap-link inline-block text-sm text-slate-500 hover:text-slate-800">← Documents</Link>
          <h1 className="mt-1 flex flex-wrap items-center gap-3 text-xl font-semibold">
            <span className="min-w-0 break-all sm:truncate">{doc.filename}</span><StatusBadge status={doc.status} />
          </h1>
          <p className="mt-1 text-xs text-slate-500">
            {doc.file_type.toUpperCase()} · {doc.size_bytes < 1024 ? `${doc.size_bytes} B` : `${(doc.size_bytes / 1024).toFixed(0)} KB`} · parsed with {doc.parse_method ?? "—"}
            {inv?.extraction_method ? ` · extracted by ${inv.extraction_method}` : ""}
            {doc.page_count ? ` · ${doc.page_count} page${doc.page_count > 1 ? "s" : ""}` : ""}
            {doc.processing_ms !== null && doc.processing_ms !== undefined ? ` · processed in ${(doc.processing_ms / 1000).toFixed(1)} s` : ""}
          </p>
          {(doc.role === "reference" || doc.parent_id) && (
            <p className="mt-1 flex flex-wrap gap-2 text-xs">
              {doc.role === "reference" && (
                <span className="rounded bg-brand-50 px-1.5 py-px font-medium text-brand-700" data-testid="reference-tag">
                  {doc.kind === "ledger" ? "Ledger" : "Reference record"}: invoices are checked against it; it is not counted as an invoice
                </span>
              )}
              {doc.parent_id && (
                <Link href={`/documents/${doc.parent_id}`} className="rounded bg-slate-100 px-1.5 py-px font-medium text-slate-700 hover:underline">
                  {doc.page_start === doc.page_end ? `Page ${doc.page_start}` : `Pages ${doc.page_start}–${doc.page_end}`} of a multi-invoice file
                </Link>
              )}
            </p>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          {inv && <a className="btn-secondary" href={api.jsonUrl(doc.id)} target="_blank" rel="noreferrer">View JSON</a>}
          <button className="btn-secondary" onClick={async () => {
            if (history.length && !confirm("Re-run extraction? Your corrected values will be replaced by a fresh extraction (the history is kept).")) return;
            await api.reprocess(doc.id); load();
          }}
            title="Run extraction again. Corrected values are replaced; the history is kept.">Re-run extraction</button>
          <button className="btn-ghost text-rose-700 hover:bg-rose-50" onClick={async () => {
            if (confirm(`Delete "${doc.filename}"? This removes the file and its extracted data.`)) { await api.remove(doc.id); router.push("/"); }
          }}>Delete document</button>
        </div>
      </div>

      {doc.status === "failed" && (
        <div className="rounded-md border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">
          We couldn&apos;t read this file: {doc.error}. If it&apos;s a scan, try a clearer copy, then use “Re-run extraction”.
        </div>
      )}
      {(doc.status === "queued" || doc.status === "processing") && (
        <div className="rounded-md border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-800">
          This document is {doc.status}
          {doc.status === "processing" && doc.page_count ? ` (page ${doc.pages_done ?? 0} of ${doc.page_count})` : ""}. Results appear here automatically.
        </div>
      )}
      {inv?.duplicate_of_id && (
        <div data-testid="duplicate-banner" className="rounded-md border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          <strong>Possible duplicate</strong> of <Link className="underline" href={`/documents/${inv.duplicate_of_id}`}>another document</Link>
          {" "}({inv.duplicate_reason}, score {inv.duplicate_score?.toFixed(2)}). Check before paying it twice.
          {" "}If it is a separate invoice,{" "}
          <button type="button" data-testid="not-duplicate" className="font-medium underline disabled:opacity-50" disabled={saving}
                  onClick={dismissDuplicate}>mark it as not a duplicate</button>.
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
        <section className={`card flex min-w-0 flex-col overflow-hidden lg:h-auto lg:min-h-[640px] ${isPdf || isImage ? "h-[70vh] min-h-[360px]" : "max-h-[70vh] min-h-[200px]"}`}>
          <div className="flex gap-1 border-b border-slate-200 px-3 py-2 text-sm">
            {(["preview", "text"] as const).map((t) => (
              <button key={t} onClick={() => setTab(t)}
                className={`rounded-md px-2.5 py-1 ${tab === t ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-100"}`}>
                {t === "preview" ? "Original" : "Extracted text"}
              </button>
            ))}
          </div>
          {tab === "preview" && (isPdf || isImage) && doc.status === "failed" && (
            <div className="flex flex-1 items-center justify-center p-6 text-center text-sm text-slate-500">
              No preview: the file could not be opened. <a className="ml-1 text-brand-700 hover:underline" href={api.fileUrl(doc.id)} target="_blank" rel="noreferrer">Download it</a>
            </div>
          )}
          {tab === "preview" && (isPdf || isImage) && doc.status !== "failed" && (
            <div className="flex-1 space-y-3 overflow-auto bg-slate-100 p-3">
              {Array.from({ length: Math.min(doc.page_count ?? 1, 10) }, (_, i) => (
                // eslint-disable-next-line @next/next/no-img-element
                <img key={i} src={api.previewUrl(doc.id, i + 1)} onError={(e) => { e.currentTarget.style.display = "none"; }} alt={`Page ${i + 1} of the original document`} className="mx-auto max-w-full bg-white shadow" />
              ))}
              <p className="text-center text-xs"><a className="tap-link inline-block text-brand-700 hover:underline" href={api.fileUrl(doc.id)} target="_blank" rel="noreferrer">Open original file</a></p>
            </div>
          )}
          {(tab === "text" || (!isPdf && !isImage)) && (
            <pre className="flex-1 overflow-auto whitespace-pre p-4 font-mono text-xs leading-5 text-slate-700">{doc.raw_text || "No text extracted yet."}</pre>
          )}
        </section>

        {/* on phones, ledger and bundle results come first; the original is still one scroll away */}
        <section className={`min-w-0 space-y-4 ${doc.kind === "ledger" || doc.kind === "bundle" ? "order-first lg:order-none" : ""}`}>
          {doc.kind === "ledger" ? (
            <LedgerReconciliation id={doc.id} refreshKey={`${doc.status}:${doc.processed_at}`} />
          ) : doc.kind === "bundle" ? (
            <BundleParts parts={doc.children} pages={doc.page_count} />
          ) : inv ? (
            <>
              {(errors.length > 0 || warnings.length > 0) ? (
                <div className="card p-4" data-testid="issues">
                  <h2 className="text-sm font-semibold">Checks</h2>
                  <ul className="mt-2 space-y-1.5 text-sm">
                    {errors.map((i, n) => <li key={`e${n}`} className="flex gap-2 text-rose-700"><span aria-hidden>●</span>{i.message}</li>)}
                    {warnings.map((i, n) => <li key={`w${n}`} className="flex gap-2 text-amber-800"><span aria-hidden>●</span>{i.message}</li>)}
                  </ul>
                </div>
              ) : (
                <div className="rounded-md border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-800" data-testid="issues-ok">
                  All checks passed: totals add up, required fields present, dates and currency look valid.
                </div>
              )}
              <CrossChecks checks={inv.cross_checks ?? []} />

              <form className="card p-4" onSubmit={(e) => { e.preventDefault(); save(); }}>
                <h2 className="text-sm font-semibold">Extracted fields</h2>
                <div className="mt-3 grid gap-3 sm:grid-cols-2">
                  {FIELDS.map(({ key, label, type, mono }) => (
                    <div key={key} className={key === "vendor_name" || key === "bill_to" ? "sm:col-span-2" : ""}>
                      <div className="flex items-center justify-between">
                        <label htmlFor={key} className="label">{label}</label>
                        {key in changedFields ? <span className="text-[11px] font-medium text-brand-700">Edited</span> : <Confidence value={inv.confidence[key]} />}
                      </div>
                      <input id={key} name={key} type={type ?? "text"} inputMode={["subtotal", "tax", "total"].includes(key) ? "decimal" : undefined}
                        className={`input ${mono ? "font-mono" : ""} ${fieldIssue(key) ? "border-rose-400" : ""}`}
                        value={form[key] ?? ""} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />
                    </div>
                  ))}
                </div>

                <div className="mt-5 flex items-center justify-between">
                  <h3 className="text-sm font-semibold">Line items</h3>
                  <button type="button" className="btn-ghost text-xs" onClick={() => setItems([...items, { description: "", quantity: "1", unit_price: null, amount: null }])}>+ Add line</button>
                </div>
                <div className="mt-2 overflow-x-auto">
                  <table className="w-full min-w-[520px] text-sm">
                    <thead className="text-left text-xs text-slate-500">
                      <tr><th className="pb-1 font-medium">Description</th><th className="w-16 pb-1 font-medium">Qty</th>
                        <th className="w-24 pb-1 font-medium">Unit price</th><th className="w-24 pb-1 font-medium">Amount</th><th className="w-8" /></tr>
                    </thead>
                    <tbody>
                      {items.map((it, i) => (
                        <tr key={i} data-testid="line-item">
                          {(["description", "quantity", "unit_price", "amount"] as const).map((k) => (
                            <td key={k} className="py-0.5 pr-1.5">
                              <input aria-label={`Line ${i + 1} ${k.replace("_", " ")}`} className={`input py-1 ${k !== "description" ? "text-right font-mono" : ""}`}
                                value={s(it[k])} onChange={(e) => setItems(items.map((x, j) => (j === i ? { ...x, [k]: e.target.value } : x)))} />
                            </td>
                          ))}
                          <td><button type="button" aria-label={`Remove line ${i + 1}`} className="tap btn-ghost px-2 py-1 text-slate-400 hover:text-rose-700"
                            onClick={() => setItems(items.filter((_, j) => j !== i))}>×</button></td>
                        </tr>
                      ))}
                      {items.length === 0 && <tr><td colSpan={5} className="py-3 text-center text-sm text-slate-500">No line items found. Add them with “+ Add line”.</td></tr>}
                    </tbody>
                  </table>
                </div>
                <p className={`mt-2 text-right text-xs ${sumMismatch ? "text-rose-700" : "text-slate-500"}`}>
                  Lines sum to {money(lineSum.toFixed(2), form.currency || null)}{sumMismatch ? ` — doesn't match the subtotal (${money(form.subtotal, form.currency || null)})` : ""}
                </p>

                <div className="mt-5 grid gap-3 border-t border-slate-200 pt-4 sm:grid-cols-[160px_1fr]">
                  <div><label htmlFor="reviewer" className="label">Reviewer</label>
                    <input id="reviewer" className="input" value={reviewer} onChange={(e) => setReviewer(e.target.value)} /></div>
                  <div><label htmlFor="note" className="label">Note (optional)</label>
                    <input id="note" className="input" value={note} placeholder="e.g. total corrected from the paper copy" onChange={(e) => setNote(e.target.value)} /></div>
                </div>
                {flash && <p role="status" className={`mt-3 text-sm ${flash.kind === "ok" ? "text-emerald-700" : "text-rose-700"}`}>{flash.text}</p>}
                <div className="mt-4 flex flex-wrap justify-end gap-2">
                  {dirty && <button type="button" className="btn-ghost" onClick={() => reset(doc)}>Discard changes</button>}
                  {!dirty && !inv.reviewed && errors.length === 0 && <button type="button" className="btn-secondary" disabled={saving} onClick={() => save(true)}>Approve as correct</button>}
                  <button type="submit" className="btn-primary" disabled={!dirty || saving}>{saving ? "Saving…" : "Save corrections"}</button>
                </div>
              </form>

              <div className="card p-4">
                <h2 className="text-sm font-semibold">Correction history</h2>
                {history.length === 0 ? <p className="mt-2 text-sm text-slate-500">No corrections yet. Edits you save are recorded here with who made them.</p> : (
                  <ol className="mt-2 divide-y divide-slate-100 text-sm" data-testid="history">
                    {history.map((h) => (
                      <li key={h.id} className="py-2">
                        <div className="flex justify-between gap-2">
                          <span><span className="font-medium">{h.field === "approved" ? "Approved" : h.field === "reprocessed" ? "Extraction re-run" : h.field === "duplicate_dismissed" ? "Not a duplicate" : h.field.replace("_", " ")}</span>
                            {!["approved", "reprocessed", "duplicate_dismissed"].includes(h.field) && <> : <span className="text-slate-500 line-through">{fmtValue(h.old_value)}</span> → <span>{fmtValue(h.new_value)}</span></>}
                          </span>
                          <span className="shrink-0 text-xs text-slate-500">{h.corrected_by} · {new Date(h.created_at).toLocaleString()}</span>
                        </div>
                        {h.note && <p className="text-xs text-slate-500">“{h.note}”</p>}
                      </li>
                    ))}
                  </ol>
                )}
              </div>
            </>
          ) : (
            <div className="card p-6 text-sm text-slate-500">No extracted data yet.</div>
          )}
        </section>
      </div>
    </div>
  );
}
