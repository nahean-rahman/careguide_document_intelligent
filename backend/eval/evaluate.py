"""Score the extraction pipeline against the ground truth in samples/.

    python -m eval.evaluate --samples ../samples --report ../docs/EVALUATION.md

Runs the same code path as the worker (parse -> extract -> validate ->
duplicate check), without the database, over every file in manifest order,
then writes field-level accuracy / precision / recall / F1, line-item
precision / recall, validation and duplicate-detection scores, broken down by
input format.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

from rapidfuzz import fuzz

from app.config import get_settings
from app.duplicates import Candidate, find_duplicate
from app.extraction.extractor import extract_invoice
from app.extraction.normalize import normalize_invoice_number
from app.extraction.schema import FIELDS
from app.ingestion.parsers import detect_file_type, parse_file
from app.validation import has_errors, validate_invoice

FORMAT_LABELS = {"pdf-text": "Text PDF", "scan-pdf": "Scanned PDF", "image": "Image (JPG/PNG)",
                 "xlsx": "Excel", "csv-export": "CSV (export)", "csv-form": "CSV (form)"}


def _norm_text(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def field_correct(field: str, pred, gold) -> bool:
    if gold is None:
        return pred in (None, "")
    if pred in (None, ""):
        return False
    if field in {"subtotal", "tax", "total"}:
        return Decimal(str(pred)) == Decimal(str(gold))
    if field in {"invoice_date", "due_date"}:
        return str(pred) == str(gold)
    if field == "invoice_number":
        return normalize_invoice_number(str(pred)) == normalize_invoice_number(str(gold))
    return _norm_text(pred) == _norm_text(gold)


def _dec(v):
    return None if v in (None, "") else Decimal(str(v))


def item_match(p: dict, g: dict) -> bool:
    return (fuzz.ratio(_norm_text(p["description"]), _norm_text(g["description"])) >= 90
            and _dec(p["amount"]) == _dec(g["amount"])
            and _dec(p["quantity"]) == _dec(g["quantity"])
            and _dec(p["unit_price"]) == _dec(g["unit_price"]))


def match_items(pred: list[dict], gold: list[dict]) -> int:
    used, hits = set(), 0
    for g in gold:
        for j, p in enumerate(pred):
            if j not in used and item_match(p, g):
                used.add(j); hits += 1
                break
    return hits


def run(samples: Path) -> dict:
    manifest = json.loads((samples / "manifest.json").read_text())
    seen: list[Candidate] = []
    rows = []
    for entry in manifest["files"]:
        name = entry["file"]
        path = samples / "files" / name
        gold = json.loads((samples / "ground_truth" / f"{name}.json").read_text())
        t0 = time.perf_counter()
        import hashlib

        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        parsed = parse_file(path, detect_file_type(name, None, path.read_bytes()[:8]))
        inv = extract_invoice(parsed)
        issues = validate_invoice(inv, today=date(2026, 12, 31))
        cand = Candidate(name, sha, inv.vendor_name, inv.invoice_number, inv.total, inv.invoice_date)
        dup = find_duplicate(cand, seen, threshold=get_settings().duplicate_threshold)
        seen.append(cand)
        elapsed = time.perf_counter() - t0
        pred = inv.to_json()
        rows.append({
            "file": name, "format": entry["format"], "layout": entry["layout"], "parse_method": parsed.method,
            "seconds": round(elapsed, 3), "pred": pred, "gold": gold,
            "fields": {f: field_correct(f, pred.get(f), gold.get(f)) for f in FIELDS},
            "items_pred": len(pred["line_items"]), "items_gold": len(gold["line_items"]),
            "items_hit": match_items(pred["line_items"], gold["line_items"]),
            "arith_flagged": has_errors(issues), "issues": [i.code for i in issues],
            "expected_valid": entry["expected_valid"],
            "dup_pred": dup.document_id if dup else None, "dup_gold": entry["expected_duplicate_of"],
        })
    return {"rows": rows, "manifest": manifest}


def field_metrics(rows: list[dict]) -> dict:
    out = {}
    for f in FIELDS:
        tp = sum(1 for r in rows if r["fields"][f] and r["gold"].get(f) is not None)
        predicted = sum(1 for r in rows if r["pred"].get(f) not in (None, ""))
        gold_n = sum(1 for r in rows if r["gold"].get(f) is not None)
        correct = sum(1 for r in rows if r["fields"][f])
        p = tp / predicted if predicted else 0.0
        rc = tp / gold_n if gold_n else 0.0
        out[f] = {"accuracy": correct / len(rows), "precision": p, "recall": rc,
                  "f1": 2 * p * rc / (p + rc) if p + rc else 0.0, "n": len(rows)}
    return out


def summarize(result: dict) -> dict:
    rows = result["rows"]
    fm = field_metrics(rows)
    ip, ig, ih = (sum(r[k] for r in rows) for k in ("items_pred", "items_gold", "items_hit"))
    item_p, item_r = (ih / ip if ip else 0.0), (ih / ig if ig else 0.0)
    micro_tp = sum(1 for r in rows for f in FIELDS if r["fields"][f] and r["gold"].get(f) is not None)
    micro_pred = sum(1 for r in rows for f in FIELDS if r["pred"].get(f) not in (None, ""))
    micro_gold = sum(1 for r in rows for f in FIELDS if r["gold"].get(f) is not None)
    by_format = defaultdict(list)
    for r in rows:
        by_format[r["format"]].append(r)
    fmt = {}
    for k, rs in by_format.items():
        fa = sum(sum(r["fields"].values()) for r in rs) / (len(rs) * len(FIELDS))
        hit = sum(r["items_hit"] for r in rs); gold = sum(r["items_gold"] for r in rs); pred = sum(r["items_pred"] for r in rs)
        fmt[k] = {"docs": len(rs), "field_accuracy": fa,
                  "items_precision": hit / pred if pred else 0.0, "items_recall": hit / gold if gold else 0.0,
                  "docs_all_fields_correct": sum(all(r["fields"].values()) for r in rs),
                  "avg_seconds": sum(r["seconds"] for r in rs) / len(rs)}
    # Validation: positive class = "invoice has an arithmetic/required-field error"
    non_dup = [r for r in rows if r["dup_gold"] is None]
    arith_codes = {"total_mismatch", "line_items_sum_mismatch", "missing_field"}
    tp = sum(1 for r in non_dup if not r["expected_valid"] and arith_codes & set(r["issues"]))
    fp = sum(1 for r in non_dup if r["expected_valid"] and arith_codes & set(r["issues"]))
    fn = sum(1 for r in non_dup if not r["expected_valid"] and not arith_codes & set(r["issues"]))
    tn = len(non_dup) - tp - fp - fn
    # Duplicates: a prediction is correct if it names the right original
    dtp = sum(1 for r in rows if r["dup_gold"] and r["dup_pred"] == r["dup_gold"])
    dfp = sum(1 for r in rows if r["dup_pred"] and r["dup_pred"] != r["dup_gold"])
    dfn = sum(1 for r in rows if r["dup_gold"] and r["dup_pred"] != r["dup_gold"])
    return {
        "documents": len(rows), "fields": fm,
        "micro": {"precision": micro_tp / micro_pred if micro_pred else 0.0,
                  "recall": micro_tp / micro_gold if micro_gold else 0.0,
                  "accuracy": sum(sum(r["fields"].values()) for r in rows) / (len(rows) * len(FIELDS))},
        "line_items": {"predicted": ip, "gold": ig, "matched": ih, "precision": item_p, "recall": item_r,
                       "f1": 2 * item_p * item_r / (item_p + item_r) if item_p + item_r else 0.0},
        "docs_all_fields_correct": sum(all(r["fields"].values()) for r in rows),
        "docs_all_fields_and_items_correct": sum(
            all(r["fields"].values()) and r["items_hit"] == r["items_gold"] == r["items_pred"] for r in rows),
        "by_format": fmt,
        "validation": {"tp": tp, "fp": fp, "fn": fn, "tn": tn,
                       "precision": tp / (tp + fp) if tp + fp else 0.0, "recall": tp / (tp + fn) if tp + fn else 0.0},
        "duplicates": {"tp": dtp, "fp": dfp, "fn": dfn,
                       "precision": dtp / (dtp + dfp) if dtp + dfp else 0.0, "recall": dtp / (dtp + dfn) if dtp + dfn else 0.0},
        "avg_seconds": sum(r["seconds"] for r in rows) / len(rows),
    }


def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def errors_table(rows: list[dict]) -> list[str]:
    out = []
    for r in rows:
        for f in FIELDS:
            if not r["fields"][f]:
                out.append(f"| `{r['file']}` | {f} | `{r['gold'].get(f)}` | `{r['pred'].get(f)}` |")
        if r["items_hit"] != r["items_gold"] or r["items_pred"] != r["items_gold"]:
            out.append(f"| `{r['file']}` | line_items | {r['items_gold']} items | "
                       f"{r['items_pred']} extracted, {r['items_hit']} fully correct |")
    return out


def render(sets: list[tuple[str, dict, dict]], settings) -> str:
    L = ["# Evaluation report", "",
         "Generated by `python -m eval.evaluate` (backend/eval/evaluate.py). Every number below is computed by "
         "that script on the files in `samples/` and `samples_holdout/` (68 labelled invoices); rerun it to reproduce. "
         "The accuracy sections call the extractor directly; the end-to-end section further down "
         "(`python -m eval.benchmark`) runs every file through the API, job pipeline and database and reports "
         "processing time per document and per page, success and failure rates, ~1,000-page PDFs and cross "
         "verification.", "",
         f"- Extraction: layout-aware parsing + rules, LLM provider = `{settings.llm_provider}` (no API key, no LLM)",
         "- OCR: Tesseract (`--psm 4`, page images at 300 DPI)",
         "- Scoring: a field is correct only on an exact match after normalisation (case/punctuation for text, "
         "ISO date, exact decimal for money). Precision = correct / fields the system returned; recall = correct / "
         "fields present in ground truth. A line item counts only if description (fuzzy >= 90), quantity, unit price "
         "and amount all match.", ""]
    for title, s, res in sets:
        L += [f"## {title}", "",
              f"{s['documents']} documents. Micro-averaged over all header fields: **precision {pct(s['micro']['precision'])}, "
              f"recall {pct(s['micro']['recall'])}, accuracy {pct(s['micro']['accuracy'])}**. "
              f"Line items: **precision {pct(s['line_items']['precision'])}, recall {pct(s['line_items']['recall'])}** "
              f"({s['line_items']['matched']}/{s['line_items']['gold']} items fully correct). "
              f"Documents with every header field correct: {s['docs_all_fields_correct']}/{s['documents']}; "
              f"with every field and every line item correct: {s['docs_all_fields_and_items_correct']}/{s['documents']}. "
              f"Average processing time {s['avg_seconds']:.2f} s per document (CPU).", "",
              "### Field-level", "", "| Field | Accuracy | Precision | Recall | F1 |", "|---|---|---|---|---|"]
        for f, m in s["fields"].items():
            L.append(f"| {f} | {pct(m['accuracy'])} | {pct(m['precision'])} | {pct(m['recall'])} | {pct(m['f1'])} |")
        L += ["", "### By input format", "",
              "| Format | Docs | Header-field accuracy | Line-item precision | Line-item recall | Docs fully correct | Avg s/doc |",
              "|---|---|---|---|---|---|---|"]
        for k, m in sorted(s["by_format"].items()):
            L.append(f"| {FORMAT_LABELS.get(k, k)} | {m['docs']} | {pct(m['field_accuracy'])} | {pct(m['items_precision'])} | "
                     f"{pct(m['items_recall'])} | {m['docs_all_fields_correct']}/{m['docs']} | {m['avg_seconds']:.2f} |")
        v, d = s["validation"], s["duplicates"]
        L += ["", "### Validation and duplicates", "",
              f"- Arithmetic / required-field validation (positive = invoice with an error): TP {v['tp']}, FP {v['fp']}, "
              f"FN {v['fn']}, TN {v['tn']} -> precision {pct(v['precision'])}, recall {pct(v['recall'])}.",
              f"- Duplicate detection (exact copy, re-scan as image, same invoice re-sent as CSV): TP {d['tp']}, FP {d['fp']}, "
              f"FN {d['fn']} -> precision {pct(d['precision'])}, recall {pct(d['recall'])}.", "",
              "### Every error", ""]
        errs = errors_table(res["rows"])
        L += (["| File | Field | Expected | Got |", "|---|---|---|---|"] + errs) if errs else ["None."]
        L.append("")
    bench = Path(__file__).resolve().parents[2] / "docs" / "benchmark.md"
    if bench.exists():  # written by eval/benchmark.py (end-to-end runs through the API)
        L += [bench.read_text().strip(), ""]
    hist = Path(__file__).resolve().parents[2] / "docs" / "eval_history.md"
    if hist.exists():
        L += [hist.read_text().strip(), ""]
    L += ["## Limitations", "",
          "- The dataset is synthetic: invoices generated by `eval/generate_samples.py` from templates written for this "
          "project, with scans simulated by rotation, blur, noise and JPEG compression. Real supplier invoices are more "
          "varied, so expect lower numbers on them; the held-out set (a template and seed never used while writing the "
          "rules) is the better estimate of performance on unseen layouts.",
          "- The rules were developed against the development set, so its numbers are optimistic by construction.",
          "- No LLM was used for these numbers. With `LLM_PROVIDER=anthropic` or `ollama` the refinement pass is "
          "available but was not measured here because no key/model was available in the build environment.", ""]
    return "\n".join(L)


def main():
    root = Path(__file__).resolve().parents[2]
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", nargs="*", default=[str(root / "samples"), str(root / "samples_holdout")])
    ap.add_argument("--report", default=str(root / "docs" / "EVALUATION.md"))
    ap.add_argument("--json", default=str(root / "docs" / "evaluation_results.json"))
    a = ap.parse_args()
    sets, js = [], {}
    for sp in a.samples:
        p = Path(sp)
        if not (p / "manifest.json").exists():
            continue
        res = run(p)
        s = summarize(res)
        title = "Held-out set (unseen template + seed)" if "holdout" in p.name else "Development set"
        sets.append((f"{title}: `{p.name}/`", s, res))
        js[p.name] = {"summary": s, "rows": res["rows"]}
        print(f"{p.name}: micro P={s['micro']['precision']:.3f} R={s['micro']['recall']:.3f} "
              f"items P={s['line_items']['precision']:.3f} R={s['line_items']['recall']:.3f} "
              f"dup={s['duplicates']} val={s['validation']}")
    Path(a.report).parent.mkdir(parents=True, exist_ok=True)
    Path(a.report).write_text(render(sets, get_settings()))
    Path(a.json).write_text(json.dumps(js, indent=2, default=str))
    print(f"wrote {a.report}")


if __name__ == "__main__":
    main()
