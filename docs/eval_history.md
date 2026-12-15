## How the held-out numbers moved (kept for honesty)

The held-out set (`samples_holdout/`, seed 2026, including the `stacked` template that was written after the
rules were finished) was run once before any change. That **first run** scored:

| | First run (before any held-out-informed change) |
|---|---|
| Header fields, micro precision / recall | 100.0% / 98.1% |
| Line items, precision / recall | 97.8% / 94.4% (134/142 items) |
| Documents with every header field correct | 30/36 |
| Validation precision / recall | 50.0% / 100.0% (3 false alarms) |
| Duplicate detection precision / recall | 100.0% / 100.0% |

All 3 validation false alarms and the remaining header-field gap came from one cause: in the `stacked`
layout the invoice number sits *under* its label, while the label's own line continues with other labels
("Invoice Number   Invoice Date   Due Date"). The extractor only looked for a value on the same line, found
none, and reported the required field as missing. I fixed that generally (look for a value column-aligned
under the label when the same line holds another column) and made no other change after seeing held-out
results. The numbers above this section are after that one fix, so the held-out set is no longer fully
"unseen"; the first-run row is the cleaner estimate for a new layout.
