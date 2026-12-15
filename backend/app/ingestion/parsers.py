"""Turn an uploaded file into text (and, for spreadsheets, a cell grid).

* Text PDFs: pdfplumber with layout=True so columns stay on one line.
* Scanned PDFs: any page with (almost) no text layer is rasterised with
  pdf2image and OCR'd with Tesseract.
* Images: Tesseract directly (after grayscale + upscaling small images).
* Excel / CSV: pandas -> grid of strings, plus a text rendering of the grid.
"""
from __future__ import annotations

import io
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

# Tesseract's own OpenMP threads gain nothing on invoice pages, and several Tesseract processes
# each starting one thread per CPU swamp the machine (8 pages: 2.7 s with 4 single-threaded
# workers, minutes with 4 multi-threaded ones). Pages are parallelised by parse_pdf instead.
os.environ.setdefault("OMP_THREAD_LIMIT", "1")

logger = logging.getLogger(__name__)

PDF_EXT = {".pdf"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
EXCEL_EXT = {".xlsx", ".xlsm", ".xls"}
CSV_EXT = {".csv", ".tsv", ".txt"}

MIN_CHARS_PER_PAGE = 40
TESSERACT_CONFIG = "--psm 4 -c preserve_interword_spaces=1"


class UnsupportedFileType(ValueError):
    pass


@dataclass
class ParsedDocument:
    text: str
    method: str  # pdf-text | ocr | pdf-mixed | table
    page_count: int = 1
    grids: list[list[list[str]]] = field(default_factory=list)  # spreadsheets only
    page_texts: list[str] = field(default_factory=list)  # PDFs: text of each page read
    ocr_pages: list[int] = field(default_factory=list)  # PDFs: 0-based indexes (within the range) that needed OCR


def detect_file_type(filename: str, content_type: str | None = None, head: bytes = b"") -> str:
    ext = Path(filename).suffix.lower()
    if head.startswith(b"%PDF") or ext in PDF_EXT:
        return "pdf"
    if head[:4] == b"PK\x03\x04" and ext in EXCEL_EXT | {""}:
        return "xlsx"
    if ext in EXCEL_EXT:
        return "xlsx"
    if ext in IMAGE_EXT or (content_type or "").startswith("image/"):
        return "image"
    if ext in CSV_EXT or (content_type or "") in {"text/csv", "application/csv"}:
        return "csv"
    raise UnsupportedFileType(f"Unsupported file type: {filename}")


def parse_file(path: str | Path, file_type: str, first_page: int | None = None,
               last_page: int | None = None, progress=None) -> ParsedDocument:
    path = Path(path)
    if file_type == "pdf":
        return parse_pdf(path, first_page, last_page, progress)
    if file_type == "image":
        return parse_image(path)
    if file_type == "xlsx":
        return parse_excel(path)
    if file_type == "csv":
        return parse_csv(path)
    raise UnsupportedFileType(file_type)


# --------------------------------------------------------------------- PDF
def parse_pdf(path: Path, first_page: int | None = None, last_page: int | None = None,
              progress=None) -> ParsedDocument:
    """Read a PDF page by page (optionally only pages first_page..last_page, 1-based).

    Pages with no usable text layer are OCR'd one at a time, so memory stays flat however
    long the file is. `progress(pages_done, pages_total)` is called as pages are read."""
    import pdfplumber

    from collections import deque
    from concurrent.futures import ThreadPoolExecutor

    texts: list[str] = []
    ocr_pages: list[int] = []
    from ..config import get_settings

    workers = get_settings().ocr_workers or min(4, os.cpu_count() or 1)
    pending: deque = deque()  # (index in texts, future) of pages being OCR'd
    reported = 0

    def settle(keep: int) -> None:
        nonlocal reported
        while len(pending) > keep:
            i, fut = pending.popleft()
            texts[i] = _clean(fut.result())
        done = len(texts) - len(pending)
        if progress and (done == n or done - reported >= 10):
            progress(done, n)
            reported = done

    with pdfplumber.open(str(path)) as pdf, ThreadPoolExecutor(workers) as pool:
        total_pages = len(pdf.pages)
        lo = max(1, first_page or 1)
        hi = min(total_pages, last_page or total_pages)
        n = hi - lo + 1
        for k, pno in enumerate(range(lo, hi + 1)):
            page = pdf.pages[pno - 1]
            t = layout_text(page)
            page.close()  # drop pdfplumber's per-page caches (layout objects, images)
            if len(t.strip()) < MIN_CHARS_PER_PAGE:
                # Rasterising and Tesseract run as separate processes, so pages OCR in parallel;
                # at most `workers` pages are in flight, which keeps memory flat.
                ocr_pages.append(k)
                texts.append("")
                pending.append((k, pool.submit(_ocr_pdf_page, path, pno - 1)))
                settle(workers - 1)
            else:
                texts.append(_clean(t))
                settle(workers)
        settle(0)

    if not ocr_pages:
        method = "pdf-text"
    elif len(ocr_pages) == n:
        method = "ocr"
    else:
        method = "pdf-mixed"
    return ParsedDocument(text=_clean("\n\n".join(texts)), method=method, page_count=n,
                          page_texts=texts, ocr_pages=ocr_pages)


def layout_text(page, char_width: float = 4.5) -> str:
    """Rebuild lines from word boxes: words in the same phrase are joined by one
    space; a wide horizontal gap starts a new column, padded so that the column
    keeps (roughly) its x position. pdfplumber's own layout mode pads every gap,
    which splits large-font names like "Sunrise   Physio   Clinic"."""
    words = page.extract_words(keep_blank_chars=False, use_text_flow=False, x_tolerance=1.5)
    if not words:
        return ""
    words.sort(key=lambda w: (round(w["top"]), w["x0"]))
    lines: list[list[dict]] = []
    for w in words:
        if lines and abs(lines[-1][0]["top"] - w["top"]) <= max(2.5, (w["bottom"] - w["top"]) * 0.35):
            lines[-1].append(w)
        else:
            lines.append([w])
    out = []
    for ln in lines:
        ln.sort(key=lambda w: w["x0"])
        text, prev = "", None
        for w in ln:
            if prev is None:
                text = " " * int(w["x0"] / char_width)
            else:
                gap = w["x0"] - prev["x1"]
                height = max(prev["bottom"] - prev["top"], 1)
                if gap <= height * 0.6:
                    text += " "
                else:
                    target = int(w["x0"] / char_width)
                    text += " " * max(3, target - len(text))
            text += w["text"]
            prev = w
        out.append(text.rstrip())
    # strip the common left margin
    margin = min((len(l) - len(l.lstrip()) for l in out if l.strip()), default=0)
    return "\n".join(l[margin:] for l in out)


def _ocr_pdf_page(path: Path, index: int) -> str:
    from pdf2image import convert_from_path

    from ..config import get_settings

    images = convert_from_path(
        str(path), dpi=get_settings().ocr_dpi, first_page=index + 1, last_page=index + 1,
        grayscale=True,  # OCR works on greyscale anyway; a third of the memory per page in flight
    )
    return "\n".join(ocr_image(img) for img in images)


# ------------------------------------------------------------------- image
def parse_image(path: Path) -> ParsedDocument:
    from PIL import Image

    with Image.open(path) as img:
        frames = getattr(img, "n_frames", 1)
        texts = []
        for f in range(frames):
            img.seek(f)
            texts.append(ocr_image(img.copy()))
    return ParsedDocument(text=_clean("\n\n".join(texts)), method="ocr", page_count=frames)


def ocr_image(img) -> str:
    import pytesseract
    from PIL import ImageOps

    from ..config import get_settings

    img = ImageOps.exif_transpose(img).convert("L")
    # Tesseract is most accurate around 25-35px x-height; upscale small scans.
    if img.width < 1600:
        scale = 1600 / img.width
        img = img.resize((int(img.width * scale), int(img.height * scale)))
    img = ImageOps.autocontrast(img)
    return pytesseract.image_to_string(img, lang=get_settings().tesseract_lang, config=TESSERACT_CONFIG)


# ------------------------------------------------------------ spreadsheets
def parse_excel(path: Path) -> ParsedDocument:
    import pandas as pd

    sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=object)
    grids = [_frame_to_grid(df) for df in sheets.values()]
    grids = [g for g in grids if g]
    return ParsedDocument(text=_grids_to_text(grids), method="table", page_count=len(grids), grids=grids)


def parse_csv(path: Path) -> ParsedDocument:
    import csv

    text = path.read_bytes().decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), dialect)]
    width = max((len(r) for r in rows), default=0)
    grid = [r + [""] * (width - len(r)) for r in rows]
    while grid and not any(grid[-1]):
        grid.pop()
    return ParsedDocument(text=_grids_to_text([grid]), method="table", page_count=1, grids=[grid])


def _frame_to_grid(df) -> list[list[str]]:
    import math
    from datetime import date, datetime

    rows: list[list[str]] = []
    for row in df.itertuples(index=False):
        cells = []
        for v in row:
            if v is None or (isinstance(v, float) and math.isnan(v)):
                cells.append("")
            elif isinstance(v, datetime):
                cells.append(v.date().isoformat() if v.time() == datetime.min.time() else v.isoformat())
            elif isinstance(v, date):
                cells.append(v.isoformat())
            elif isinstance(v, float) and v.is_integer() and abs(v) < 1e12:
                cells.append(str(int(v)))
            else:
                cells.append(str(v).strip())
        rows.append(cells)
    # trim trailing empty rows/cols
    while rows and not any(rows[-1]):
        rows.pop()
    width = max((max((i + 1 for i, c in enumerate(r) if c), default=0) for r in rows), default=0)
    return [r[:width] + [""] * (width - len(r[:width])) for r in rows]


def _grids_to_text(grids: list[list[list[str]]]) -> str:
    out = []
    for g in grids:
        for r in g:
            cells = [c for c in r if c]
            out.append("   ".join(cells))
        out.append("")
    return _clean("\n".join(out))


def _clean(text: str) -> str:
    lines = [ln.rstrip() for ln in text.replace("\x0c", "\n").splitlines()]
    # collapse runs of blank lines
    out: list[str] = []
    for ln in lines:
        if not ln.strip() and out and not out[-1].strip():
            continue
        out.append(ln)
    return "\n".join(out).strip()
