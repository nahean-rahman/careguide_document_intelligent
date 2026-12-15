const STYLES: Record<string, string> = {
  queued: "bg-slate-100 text-slate-700",
  processing: "bg-sky-50 text-sky-700",
  processed: "bg-emerald-50 text-emerald-700",
  needs_review: "bg-amber-50 text-amber-800",
  reviewed: "bg-brand-50 text-brand-700",
  failed: "bg-rose-50 text-rose-700",
  split: "bg-slate-100 text-slate-700",
};
const LABELS: Record<string, string> = {
  queued: "Queued", processing: "Processing", processed: "Processed",
  needs_review: "Needs review", reviewed: "Reviewed", failed: "Failed", split: "Split into invoices",
};

export default function StatusBadge({ status }: { status: string }) {
  const busy = status === "queued" || status === "processing";
  return (
    <span data-testid="status" data-status={status}
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ${STYLES[status] ?? STYLES.queued}`}>
      {busy && <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-current" />}
      {LABELS[status] ?? status}
    </span>
  );
}
