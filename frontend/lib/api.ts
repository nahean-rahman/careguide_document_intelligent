// "same-origin" = the API is reached through this app's own /api route (single-container deploys).
const RAW_API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
export const API_URL = RAW_API_URL === "same-origin" ? "" : RAW_API_URL.replace(/\/$/, "");

export type Issue = { code: string; severity: "error" | "warning"; field: string | null; message: string };
export type LineItem = { position?: number; description: string; quantity: string | null; unit_price: string | null; amount: string | null };
export type Invoice = {
  id: string;
  vendor_name: string | null;
  invoice_number: string | null;
  invoice_date: string | null;
  due_date: string | null;
  currency: string | null;
  subtotal: string | null;
  tax: string | null;
  total: string | null;
  bill_to: string | null;
  confidence: Record<string, number>;
  extraction_method: string | null;
  validation_issues: Issue[];
  is_valid: boolean;
  duplicate_of_id: string | null;
  duplicate_score: number | null;
  duplicate_reason: string | null;
  reviewed: boolean;
  line_items: LineItem[];
  updated_at: string;
};
export type DocumentSummary = {
  id: string;
  filename: string;
  file_type: string;
  status: string;
  job_id: string | null;
  error: string | null;
  created_at: string;
  processed_at: string | null;
  vendor_name: string | null;
  invoice_number: string | null;
  total: string | null;
  currency: string | null;
  is_valid: boolean | null;
  is_duplicate: boolean;
  issue_count: number;
};
export type DocumentDetail = Omit<DocumentSummary, "vendor_name" | "invoice_number" | "total" | "currency" | "is_valid" | "is_duplicate" | "issue_count"> & {
  content_type: string | null;
  sha256: string;
  size_bytes: number;
  parse_method: string | null;
  page_count: number | null;
  raw_text: string | null;
  invoice: Invoice | null;
};
export type Correction = { id: number; field: string; old_value: unknown; new_value: unknown; corrected_by: string; note: string | null; created_at: string };
export type SearchResult = {
  document_id: string; filename: string; status: string; vendor_name: string | null; invoice_number: string | null;
  invoice_date: string | null; total: string | null; currency: string | null; score: number; snippet: string | null;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, { cache: "no-store", ...init });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {}
    throw new Error(detail || `Request failed (${res.status})`);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

export const api = {
  listDocuments: () => request<DocumentSummary[]>("/api/documents"),
  getDocument: (id: string) => request<DocumentDetail>(`/api/documents/${id}`),
  history: (id: string) => request<Correction[]>(`/api/documents/${id}/history`),
  upload: (files: File[]) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    return request<{ document_id: string; job_id: string; filename: string; status: string }[]>("/api/documents", { method: "POST", body: fd });
  },
  correct: (id: string, body: { fields?: Record<string, string | null>; line_items?: LineItem[]; corrected_by: string; note?: string; not_duplicate?: boolean }) =>
    request<DocumentDetail>(`/api/documents/${id}/invoice`, {
      method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }),
  reprocess: (id: string) => request(`/api/documents/${id}/reprocess`, { method: "POST" }),
  remove: (id: string) => request(`/api/documents/${id}`, { method: "DELETE" }),
  search: (q: string, mode: string) =>
    request<{ results: SearchResult[] }>(`/api/search?q=${encodeURIComponent(q)}&mode=${mode}`),
  previewUrl: (id: string, page = 1) => `${API_URL}/api/documents/${id}/preview?page=${page}`,
  fileUrl: (id: string) => `${API_URL}/api/documents/${id}/file`,
  jsonUrl: (id: string) => `${API_URL}/api/documents/${id}/json`,
};

export function money(v: string | null, currency: string | null) {
  if (v === null || v === undefined) return "—";
  const n = Number(v);
  const s = n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return currency ? `${s} ${currency}` : s;
}
