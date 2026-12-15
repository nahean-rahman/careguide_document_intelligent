"""Business-rule validation of an extracted invoice."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, timedelta
from decimal import Decimal

from .extraction.normalize import ISO_CURRENCIES
from .extraction.schema import InvoiceData

TOLERANCE = Decimal("0.02")
REQUIRED = ("vendor_name", "invoice_number", "invoice_date", "total")


@dataclass
class Issue:
    code: str
    severity: str  # error | warning
    field: str | None
    message: str

    def to_json(self) -> dict:
        return asdict(self)


def _close(a: Decimal, b: Decimal, tol: Decimal = TOLERANCE) -> bool:
    return abs(a - b) <= tol


def validate_invoice(inv: InvoiceData, today: date | None = None) -> list[Issue]:
    today = today or date.today()
    issues: list[Issue] = []

    for f in REQUIRED:
        if getattr(inv, f) in (None, ""):
            issues.append(Issue("missing_field", "error", f, f"Required field '{f}' was not found."))

    if not inv.line_items:
        issues.append(Issue("no_line_items", "warning", "line_items", "No line items were extracted."))

    # Each line: quantity x unit price = amount
    for i, li in enumerate(inv.line_items, start=1):
        if li.quantity is not None and li.unit_price is not None and li.amount is not None:
            expected = (li.quantity * li.unit_price).quantize(Decimal("0.01"))
            if not _close(expected, li.amount, max(TOLERANCE, abs(li.amount) * Decimal("0.001"))):
                issues.append(Issue(
                    "line_amount_mismatch", "warning", "line_items",
                    f"Line {i}: {li.quantity} x {li.unit_price} = {expected}, but amount is {li.amount}.",
                ))
        if li.amount is not None and li.amount < 0:
            issues.append(Issue("negative_amount", "warning", "line_items", f"Line {i} has a negative amount."))

    amounts = [li.amount for li in inv.line_items if li.amount is not None]
    line_sum = sum(amounts, Decimal("0")) if amounts else None

    if line_sum is not None and inv.subtotal is not None and not _close(line_sum, inv.subtotal):
        issues.append(Issue(
            "line_items_sum_mismatch", "error", "subtotal",
            f"Line items sum to {line_sum}, but subtotal is {inv.subtotal}.",
        ))

    if inv.total is not None:
        base = inv.subtotal if inv.subtotal is not None else line_sum
        if base is not None:
            expected_total = base + (inv.tax or Decimal("0"))
            if not _close(expected_total, inv.total):
                label = "subtotal" if inv.subtotal is not None else "line items"
                issues.append(Issue(
                    "total_mismatch", "error", "total",
                    f"{label} {base} + tax {inv.tax or 0} = {expected_total}, but total is {inv.total}.",
                ))
        if inv.total <= 0:
            issues.append(Issue("non_positive_total", "warning", "total", "Total is zero or negative."))

    for f in ("subtotal", "tax"):
        v = getattr(inv, f)
        if v is not None and v < 0:
            issues.append(Issue("negative_amount", "warning", f, f"{f} is negative."))
    if inv.tax is not None and inv.subtotal and inv.subtotal > 0 and inv.tax / inv.subtotal > Decimal("0.5"):
        issues.append(Issue("tax_rate_unusual", "warning", "tax", "Tax is more than 50% of the subtotal."))

    # Dates
    if inv.invoice_date:
        if inv.invoice_date > today + timedelta(days=1):
            issues.append(Issue("future_date", "error", "invoice_date", f"Invoice date {inv.invoice_date} is in the future."))
        if inv.invoice_date < date(2000, 1, 1):
            issues.append(Issue("date_out_of_range", "warning", "invoice_date", f"Invoice date {inv.invoice_date} looks too old."))
    if inv.invoice_date and inv.due_date:
        if inv.due_date < inv.invoice_date:
            issues.append(Issue("due_before_issue", "error", "due_date", "Due date is before the invoice date."))
        elif (inv.due_date - inv.invoice_date).days > 365:
            issues.append(Issue("due_date_far", "warning", "due_date", "Due date is more than a year after the invoice date."))

    # Currency
    if inv.currency is None:
        issues.append(Issue("missing_currency", "warning", "currency", "Currency could not be determined."))
    elif inv.currency not in ISO_CURRENCIES:
        issues.append(Issue("unknown_currency", "warning", "currency", f"'{inv.currency}' is not a recognised ISO 4217 code."))

    return issues


def has_errors(issues: list[Issue]) -> bool:
    return any(i.severity == "error" for i in issues)
