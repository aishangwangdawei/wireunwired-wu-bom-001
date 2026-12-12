#!/usr/bin/env python3.12
"""Resilient electronics BOM parser for WireUnWired WU-BOM-001.

The tool intentionally uses only the Python standard library and performs no
network access.  It reads a UTF-8 CSV, TSV, or semicolon-separated BOM with a
header row and writes deterministic JSON findings to standard output.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence


CANONICAL_FIELDS = ("mpn", "manufacturer", "quantity", "references")

# Header names are normalized by lower-casing and deleting every character
# other than ASCII letters and digits before lookup.  For example,
# "Manufacturer Part #", "manufacturer_part_no" and "ManufacturerPartNo"
# therefore all resolve through the aliases below.
HEADER_ALIASES: dict[str, str] = {
    # Manufacturer part number.
    "mpn": "mpn",
    "manufacturerpartnumber": "mpn",
    "manufacturerpartno": "mpn",
    "manufacturerpart": "mpn",
    "manufacturerpn": "mpn",
    "mfrpartnumber": "mpn",
    "mfrpartno": "mpn",
    "mfrpart": "mpn",
    "mfrpn": "mpn",
    "partnumber": "mpn",
    "partno": "mpn",
    "part": "mpn",
    # Manufacturer.
    "manufacturer": "manufacturer",
    "manufacturername": "manufacturer",
    "mfr": "manufacturer",
    "mfrname": "manufacturer",
    "make": "manufacturer",
    "brand": "manufacturer",
    # Quantity.
    "quantity": "quantity",
    "qty": "quantity",
    "quantityperboard": "quantity",
    "qtyperboard": "quantity",
    "count": "quantity",
    # Reference designators.
    "referencedesignators": "references",
    "referencedesignator": "references",
    "references": "references",
    "reference": "references",
    "refdes": "references",
    "ref": "references",
    "refs": "references",
    "designators": "references",
    "designator": "references",
    "componentreferences": "references",
}

DELIMITERS = {
    "comma": ",",
    "tab": "\t",
    "semicolon": ";",
}

_INTEGER_RE = re.compile(r"^[+-]?\d+$")
_REFERENCE_SPLIT_RE = re.compile(r"[\s,;|]+")
_REFERENCE_RANGE_RE = re.compile(
    r"^([A-Za-z][A-Za-z0-9_]*?)(\d+)(?:-|\.\.|~)([A-Za-z][A-Za-z0-9_]*?)?(\d+)$"
)
_MAX_EXPANDED_RANGE = 10_000


@dataclass(frozen=True)
class Issue:
    row: int
    severity: str
    code: str
    message: str

    def as_dict(self) -> dict[str, object]:
        return {
            "row": self.row,
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
        }


@dataclass(frozen=True)
class Record:
    row: int
    fields: list[str]


def _normalize_header(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.strip().lower())


def _canonical_header_map(header: Sequence[str]) -> dict[str, int]:
    """Map canonical field names to the first matching header index."""

    result: dict[str, int] = {}
    for index, raw_name in enumerate(header):
        canonical = HEADER_ALIASES.get(_normalize_header(raw_name))
        if canonical is not None and canonical not in result:
            result[canonical] = index
    return result


def _read_records(text: str, delimiter: str) -> tuple[list[Record], list[Issue]]:
    """Read CSV records while retaining physical, 1-based row numbers.

    ``csv.reader.line_num`` is the physical line on which a record ends.  The
    start line is therefore one more than the previous record's end line.
    This keeps row numbers meaningful when a quoted field contains a newline.
    """

    reader = csv.reader(
        io.StringIO(text, newline=""),
        delimiter=delimiter,
        quotechar='"',
        doublequote=True,
        strict=True,
    )
    records: list[Record] = []
    issues: list[Issue] = []
    previous_end_line = 0

    while True:
        start_line = previous_end_line + 1
        try:
            fields = next(reader)
        except StopIteration:
            break
        except csv.Error as exc:
            # An unterminated quote normally consumes the remainder of the
            # file.  Report the malformed record instead of crashing; there
            # is no reliable record boundary from which to resume.
            issues.append(
                Issue(
                    row=start_line,
                    severity="error",
                    code="FIELD_COUNT_MISMATCH",
                    message=f"Malformed delimited row: {exc}.",
                )
            )
            break

        previous_end_line = reader.line_num
        records.append(Record(row=start_line, fields=fields))

    return records, issues


def _detect_delimiter(text: str) -> str:
    """Choose comma, tab, or semicolon from the header record.

    Recognized BOM headers are the strongest signal.  Header width is the
    tie-breaker.  Comma wins an exact tie, matching the published fixture.
    """

    best_delimiter = ","
    best_score: tuple[int, int, int] | None = None

    for preference, delimiter in enumerate((",", "\t", ";")):
        records, _ = _read_records(text, delimiter)
        header = records[0].fields if records else []
        recognized = len(_canonical_header_map(header))
        # Negative preference makes comma, then tab, then semicolon win ties.
        score = (recognized, len(header), -preference)
        if best_score is None or score > best_score:
            best_score = score
            best_delimiter = delimiter

    return best_delimiter


def _cell(record: Record, column_map: dict[str, int], field: str) -> str:
    index = column_map.get(field)
    if index is None or index >= len(record.fields):
        return ""
    return record.fields[index].strip()


def _expand_reference_token(token: str) -> list[str]:
    """Expand a bounded designator range such as C1-C3 or C1..C3.

    A token is treated as a range only when both ends have the same alphabetic
    prefix (or the second prefix is omitted), the numeric end is not before
    the start, and the expansion is reasonably small.  Other hyphenated
    designators are returned unchanged.
    """

    match = _REFERENCE_RANGE_RE.match(token)
    if not match:
        return [token]

    prefix, start_text, end_prefix, end_text = match.groups()
    if end_prefix and end_prefix.casefold() != prefix.casefold():
        return [token]

    start = int(start_text)
    end = int(end_text)
    if end < start or end - start + 1 > _MAX_EXPANDED_RANGE:
        return [token]

    width = max(len(start_text), len(end_text))
    return [f"{prefix}{number:0{width}d}" for number in range(start, end + 1)]


def _reference_designators(value: str) -> list[str]:
    tokens = [token for token in _REFERENCE_SPLIT_RE.split(value.strip()) if token]
    designators: list[str] = []
    for token in tokens:
        designators.extend(_expand_reference_token(token))
    return designators


def parse_bom_text(text: str, delimiter: str = "auto") -> dict[str, object]:
    """Parse BOM text and return the JSON-ready result object."""

    if delimiter == "auto":
        chosen_delimiter = _detect_delimiter(text)
    else:
        try:
            chosen_delimiter = DELIMITERS[delimiter]
        except KeyError as exc:
            raise ValueError(f"unsupported delimiter: {delimiter}") from exc

    records, issues = _read_records(text, chosen_delimiter)

    if not records:
        issues.append(
            Issue(
                row=1,
                severity="error",
                code="FIELD_COUNT_MISMATCH",
                message="Missing header row.",
            )
        )
        return _result(0, issues)

    header = records[0]
    column_map = _canonical_header_map(header.fields)

    missing_columns = [field for field in CANONICAL_FIELDS if field not in column_map]
    if missing_columns:
        pretty_names = {
            "mpn": "MPN",
            "manufacturer": "Manufacturer",
            "quantity": "Quantity",
            "references": "Reference Designators",
        }
        missing = ", ".join(pretty_names[field] for field in missing_columns)
        issues.append(
            Issue(
                row=header.row,
                severity="error",
                code="FIELD_COUNT_MISMATCH",
                message=f"Header is missing required field(s): {missing}.",
            )
        )

    row_count = 0
    first_mpn_row: dict[str, int] = {}
    first_reference_row: dict[str, int] = {}

    for record in records[1:]:
        # Completely blank physical lines are not BOM rows.  Their line
        # numbers are still preserved for subsequent records.
        if not record.fields or all(not field.strip() for field in record.fields):
            continue

        row_count += 1

        if len(record.fields) != len(header.fields):
            issues.append(
                Issue(
                    row=record.row,
                    severity="error",
                    code="FIELD_COUNT_MISMATCH",
                    message=(
                        f"Expected {len(header.fields)} field(s) from the header, "
                        f"found {len(record.fields)}."
                    ),
                )
            )

        mpn = _cell(record, column_map, "mpn")
        manufacturer = _cell(record, column_map, "manufacturer")
        quantity = _cell(record, column_map, "quantity")
        references = _cell(record, column_map, "references")

        if "mpn" in column_map:
            if not mpn:
                issues.append(
                    Issue(
                        row=record.row,
                        severity="error",
                        code="MISSING_MPN",
                        message="MPN is missing.",
                    )
                )
            else:
                normalized_mpn = " ".join(mpn.split()).casefold()
                if normalized_mpn in first_mpn_row:
                    issues.append(
                        Issue(
                            row=record.row,
                            severity="warning",
                            code="REPEATED_MPN",
                            message=(
                                f"MPN {mpn!r} also appears on row "
                                f"{first_mpn_row[normalized_mpn]}."
                            ),
                        )
                    )
                else:
                    first_mpn_row[normalized_mpn] = record.row

        if "manufacturer" in column_map and not manufacturer:
            issues.append(
                Issue(
                    row=record.row,
                    severity="warning",
                    code="MISSING_MANUFACTURER",
                    message="Manufacturer is missing.",
                )
            )

        if "quantity" in column_map:
            if not _INTEGER_RE.fullmatch(quantity) or int(quantity) <= 0:
                issues.append(
                    Issue(
                        row=record.row,
                        severity="error",
                        code="INVALID_QUANTITY",
                        message=(
                            f"Quantity {quantity!r} is not a positive integer."
                            if quantity
                            else "Quantity is missing and is not a positive integer."
                        ),
                    )
                )

        if "references" in column_map:
            for designator in _reference_designators(references):
                normalized_reference = designator.casefold()
                if normalized_reference in first_reference_row:
                    first_row = first_reference_row[normalized_reference]
                    if first_row == record.row:
                        message = (
                            f"Reference designator {designator!r} is duplicated "
                            f"within row {record.row}."
                        )
                    else:
                        message = (
                            f"Reference designator {designator!r} is duplicated "
                            f"on rows {first_row} and {record.row}."
                        )
                    issues.append(
                        Issue(
                            row=record.row,
                            severity="error",
                            code="DUPLICATE_REFERENCE",
                            message=message,
                        )
                    )
                else:
                    first_reference_row[normalized_reference] = record.row

    return _result(row_count, issues)


def _result(row_count: int, issues: Iterable[Issue]) -> dict[str, object]:
    ordered = sorted(issues, key=lambda issue: (issue.row, issue.code, issue.message))
    return {
        "row_count": row_count,
        "issues": [issue.as_dict() for issue in ordered],
    }


def _read_input(path: str) -> str:
    if path == "-":
        raw = sys.stdin.buffer.read()
    else:
        raw = Path(path).read_bytes()
    # utf-8-sig accepts plain UTF-8 and also removes one leading BOM marker.
    return raw.decode("utf-8-sig")


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Parse an electronics BOM and emit structured JSON findings."
    )
    parser.add_argument(
        "input",
        nargs="?",
        default="-",
        help="UTF-8 BOM file to read, or '-' / omitted for standard input",
    )
    parser.add_argument(
        "--delimiter",
        choices=("auto", "comma", "tab", "semicolon"),
        default="auto",
        help="input delimiter (default: auto)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_argument_parser().parse_args(argv)

    try:
        text = _read_input(args.input)
    except OSError as exc:
        print(f"error: cannot read input: {exc}", file=sys.stderr)
        return 2
    except UnicodeDecodeError as exc:
        print(f"error: input is not valid UTF-8: {exc}", file=sys.stderr)
        return 2

    result = parse_bom_text(text, delimiter=args.delimiter)
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
