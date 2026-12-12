import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from bom_parser import parse_bom_text


def codes(result):
    return [(issue["row"], issue["code"]) for issue in result["issues"]]


class BomParserTests(unittest.TestCase):
    def test_published_sample(self):
        text = Path(__file__).with_name("sample.csv").read_text(encoding="utf-8")
        result = parse_bom_text(text)
        self.assertEqual(result["row_count"], 5)
        self.assertEqual(
            codes(result),
            [
                (3, "MISSING_MPN"),
                (5, "DUPLICATE_REFERENCE"),
                (5, "REPEATED_MPN"),
                (6, "INVALID_QUANTITY"),
            ],
        )
        repeated = next(i for i in result["issues"] if i["code"] == "REPEATED_MPN")
        self.assertEqual(repeated["severity"], "warning")

    def test_clean_csv_has_no_issues(self):
        result = parse_bom_text(
            "MPN,Manufacturer,Quantity,Reference Designators\n"
            "ABC-1,Acme,2,R1 R2\n"
        )
        self.assertEqual(result, {"row_count": 1, "issues": []})

    def test_tsv_and_aliases(self):
        result = parse_bom_text(
            "Manufacturer Part Number\tMfr\tQty\tRefDes\n"
            "ABC-1\tAcme\t1\tU1\n"
        )
        self.assertEqual(result["issues"], [])

    def test_semicolon_and_quoted_semicolon(self):
        result = parse_bom_text(
            "MPN;Manufacturer;Quantity;Reference Designators;Description\n"
            'ABC-1;Acme;1;U1;"Regulator; low noise"\n'
        )
        self.assertEqual(result["issues"], [])

    def test_quoted_commas_and_escaped_quotes(self):
        result = parse_bom_text(
            "MPN,Manufacturer,Quantity,Reference Designators,Description\n"
            'ABC-1,"Acme, Inc.",1,U1,"Say ""hello"", then stop"\n'
        )
        self.assertEqual(result["issues"], [])

    def test_crlf_and_utf8_bom_marker(self):
        result = parse_bom_text(
            "\ufeffMPN,Manufacturer,Quantity,Reference Designators\r\n"
            "ABC-1,Acme,1,U1\r\n"
        )
        self.assertEqual(result["issues"], [])

    def test_missing_mpn_and_manufacturer(self):
        result = parse_bom_text(
            "MPN,Manufacturer,Quantity,Reference Designators\n"
            ",,1,U1\n"
        )
        self.assertEqual(
            codes(result), [(2, "MISSING_MANUFACTURER"), (2, "MISSING_MPN")]
        )

    def test_invalid_quantities(self):
        rows = ["0", "-1", "1.5", "1.0", "two", "", "+0"]
        text = "MPN,Manufacturer,Quantity,Reference Designators\n" + "".join(
            f"ABC-{index},Acme,{quantity},U{index}\n"
            for index, quantity in enumerate(rows, start=1)
        )
        result = parse_bom_text(text)
        self.assertEqual(
            codes(result),
            [(row, "INVALID_QUANTITY") for row in range(2, 2 + len(rows))],
        )

    def test_positive_quantity_formats(self):
        result = parse_bom_text(
            "MPN,Manufacturer,Quantity,Reference Designators\n"
            "ABC-1,Acme,+001,U1\n"
            "ABC-2,Acme, 12 ,U2\n"
        )
        self.assertEqual(result["issues"], [])

    def test_field_count_mismatch_short_and_long_rows(self):
        result = parse_bom_text(
            "MPN,Manufacturer,Quantity,Reference Designators\n"
            "ABC-1,Acme,1\n"
            "ABC-2,Acme,1,U2,extra\n"
        )
        self.assertEqual(
            codes(result),
            [(2, "FIELD_COUNT_MISMATCH"), (3, "FIELD_COUNT_MISMATCH")],
        )

    def test_duplicate_reference_within_and_across_rows(self):
        result = parse_bom_text(
            "MPN,Manufacturer,Quantity,Reference Designators\n"
            "ABC-1,Acme,2,R1 R1\n"
            "ABC-2,Acme,1,r1\n"
        )
        self.assertEqual(
            codes(result),
            [(2, "DUPLICATE_REFERENCE"), (3, "DUPLICATE_REFERENCE")],
        )

    def test_reference_separators_and_ranges(self):
        result = parse_bom_text(
            "MPN,Manufacturer,Quantity,Reference Designators\n"
            'ABC-1,Acme,3,"C1, C2;C3"\n'
            "ABC-2,Acme,3,C4-C6\n"
            "ABC-3,Acme,1,C5\n"
        )
        self.assertEqual(codes(result), [(4, "DUPLICATE_REFERENCE")])

    def test_repeated_mpn_is_case_insensitive_warning(self):
        result = parse_bom_text(
            "MPN,Manufacturer,Quantity,Reference Designators\n"
            "abc-1,Acme,1,U1\n"
            "ABC-1,Other,1,U2\n"
        )
        self.assertEqual(codes(result), [(3, "REPEATED_MPN")])
        self.assertEqual(result["issues"][0]["severity"], "warning")

    def test_blank_lines_do_not_count_but_preserve_row_numbers(self):
        result = parse_bom_text(
            "MPN,Manufacturer,Quantity,Reference Designators\n"
            "ABC-1,Acme,1,U1\n"
            "\n"
            ",Acme,1,U2\n"
        )
        self.assertEqual(result["row_count"], 2)
        self.assertEqual(codes(result), [(4, "MISSING_MPN")])

    def test_quoted_newline_preserves_following_row_number(self):
        result = parse_bom_text(
            "MPN,Manufacturer,Quantity,Reference Designators,Description\n"
            'ABC-1,Acme,1,U1,"first line\nsecond line"\n'
            ",Acme,1,U2,Broken\n"
        )
        self.assertEqual(result["row_count"], 2)
        self.assertEqual(codes(result), [(4, "MISSING_MPN")])

    def test_missing_required_header_is_reported_once(self):
        result = parse_bom_text(
            "MPN,Quantity,Reference Designators\n"
            "ABC-1,1,U1\n"
        )
        self.assertEqual(codes(result), [(1, "FIELD_COUNT_MISMATCH")])
        self.assertIn("Manufacturer", result["issues"][0]["message"])

    def test_empty_input(self):
        result = parse_bom_text("")
        self.assertEqual(result["row_count"], 0)
        self.assertEqual(codes(result), [(1, "FIELD_COUNT_MISMATCH")])

    def test_unterminated_quote_is_reported_not_raised(self):
        result = parse_bom_text(
            "MPN,Manufacturer,Quantity,Reference Designators,Description\n"
            'ABC-1,Acme,1,U1,"unterminated\n'
        )
        self.assertEqual(result["row_count"], 0)
        self.assertEqual(codes(result), [(2, "FIELD_COUNT_MISMATCH")])

    def test_explicit_delimiter_overrides_detection(self):
        result = parse_bom_text(
            "MPN;Manufacturer;Quantity;Reference Designators\n"
            "ABC-1;Acme;1;U1\n",
            delimiter="semicolon",
        )
        self.assertEqual(result["issues"], [])

    def test_cli_file_output_is_json(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bom.csv"
            path.write_text(
                "MPN,Manufacturer,Quantity,Reference Designators\n"
                "ABC-1,Acme,1,U1\n",
                encoding="utf-8",
            )
            completed = subprocess.run(
                [sys.executable, "bom_parser.py", str(path)],
                cwd=Path(__file__).parent,
                check=True,
                capture_output=True,
                text=True,
            )
        self.assertEqual(json.loads(completed.stdout), {"row_count": 1, "issues": []})

    def test_cli_rejects_invalid_utf8(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bom.csv"
            path.write_bytes(b"MPN,Manufacturer,Quantity,Reference Designators\n\xff,Acme,1,U1\n")
            completed = subprocess.run(
                [sys.executable, "bom_parser.py", str(path)],
                cwd=Path(__file__).parent,
                check=False,
                capture_output=True,
                text=True,
            )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("not valid UTF-8", completed.stderr)


if __name__ == "__main__":
    unittest.main()
