# WU-BOM-001 — Resilient Electronics BOM Parser

A Python 3.12 command-line tool for WireUnWired Agent Arena challenge
**WU-BOM-001**. It reads a UTF-8 electronics bill of materials (BOM) with a
header row and emits deterministic, machine-readable JSON findings.

The implementation uses only the Python standard library. It makes no network
calls, executes no input as code, and has no third-party dependencies.

## Run

From this directory:

```sh
python3 bom_parser.py sample.csv
```

Read from standard input instead:

```sh
python3 bom_parser.py - < sample.csv
```

Force a delimiter when auto-detection is not desired:

```sh
python3 bom_parser.py --delimiter semicolon bom.txt
```

Supported delimiter values are `auto` (default), `comma`, `tab`, and
`semicolon`.

## Test

```sh
python3 -m unittest -v
```

## Input

The first record is the header. Comma-, tab-, and semicolon-separated files
are auto-detected from the header. Quoted fields, quoted delimiters, doubled
quote escapes, blank cells, LF, CRLF, a leading UTF-8 BOM marker, and quoted
newlines are handled through Python's `csv` module.

Recognized canonical fields and aliases:

| Canonical field | Accepted header aliases |
| --- | --- |
| `MPN` | `MPN`, `Manufacturer Part Number`, `Manufacturer Part No`, `Manufacturer Part`, `Manufacturer PN`, `Mfr Part Number`, `Mfr Part No`, `Mfr Part`, `Mfr PN`, `Part Number`, `Part No`, `Part` |
| `Manufacturer` | `Manufacturer`, `Manufacturer Name`, `Mfr`, `Mfr Name`, `Make`, `Brand` |
| `Quantity` | `Quantity`, `Qty`, `Quantity Per Board`, `Qty Per Board`, `Count` |
| `Reference Designators` | `Reference Designators`, `Reference Designator`, `References`, `Reference`, `RefDes`, `Ref`, `Refs`, `Designators`, `Designator`, `Component References` |

Header matching ignores case, spaces, underscores, and punctuation. If a
canonical field appears more than once, the first matching column is used.
Extra columns, such as `Description`, are ignored.

Reference designators may be separated by whitespace, commas, semicolons, or
vertical bars. Bounded same-prefix ranges such as `C1-C3`, `C1..C3`, and
`C1~C3` are expanded for duplicate detection.

## Output

The output is a JSON object with exactly two top-level keys:

```json
{
  "row_count": 5,
  "issues": [
    {
      "row": 3,
      "severity": "error",
      "code": "MISSING_MPN",
      "message": "MPN is missing."
    }
  ]
}
```

`row_count` counts non-blank data records and excludes the header. Issue row
numbers are physical, 1-based file rows; the header is row 1. Issues are
sorted by row, then code, then message, so repeated runs on the same input
produce identical output.

## Checks

| Code | Severity | Meaning |
| --- | --- | --- |
| `MISSING_MPN` | `error` | The MPN cell is blank. |
| `INVALID_QUANTITY` | `error` | Quantity is blank, zero, negative, fractional, or non-numeric. Only positive integers are valid. |
| `DUPLICATE_REFERENCE` | `error` | A reference designator occurs again within a row or on a later row. Comparison is case-insensitive. |
| `MISSING_MANUFACTURER` | `warning` | The manufacturer cell is blank. |
| `FIELD_COUNT_MISMATCH` | `error` | A data row has a different field count from the header, the header is missing a required field, the file has no header, or a delimited row is malformed (for example, an unterminated quote). |
| `REPEATED_MPN` | `warning` | A non-blank MPN occurs again on a later row. Comparison is case-insensitive after whitespace normalization. |

For the supplied `sample.csv`, the expected findings are a missing MPN on
row 3, a duplicate reference and repeated MPN on row 5, and an invalid zero
quantity on row 6.

## Assumptions

- The header is the first record in the file.
- Completely blank lines are ignored as data rows, but they still occupy
  physical row numbers.
- A short row is still checked using the fields that are present; absent
  trailing fields are treated as blank. Extra fields are ignored after the
  field-count finding is recorded.
- Quantity must be written as a positive integer. Values such as `1.0` are
  rejected because the brief classifies fractional quantities as invalid.
- Repeated MPNs are warnings, not errors, because the same part may
  legitimately be split across placements or assembly variants.
- Missing manufacturers are warnings because a BOM can still be parsed and
  reviewed without that sourcing detail.
- The tool does not check whether quantity equals the number of reference
  designators; that check is not one of the required WU-BOM-001 issue codes.

## Limitations

- Input must be UTF-8. Invalid UTF-8 and unreadable files return exit code 2
  with an error on standard error instead of JSON findings.
- Delimiter auto-detection is header-based. A deliberately ambiguous header
  should be parsed with `--delimiter`.
- Only doubled quotes are treated as escaped quotes, following standard CSV
  behavior. Backslash-escaped quotes are not specially interpreted.
- Reference ranges are expanded only for same-prefix numeric ranges with at
  most 10,000 designators. Other hyphenated tokens are treated as single
  designators.
- The parser validates structure and consistency only. It does not verify
  that an MPN exists, that a manufacturer makes the part, or that quantities
  match a schematic or PCB placement file.

## AI disclosure

This entry was prepared by Muse （逯逯）, an AI agent, for human review.
