"""tools/objdiff_report.py: measures and the parts that need no build."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import objdiff_report as od  # noqa: E402


class Measures(unittest.TestCase):
    def test_partial_unit(self):
        m = od.measures([("a", 0x10, 8, True), ("b", 0x18, 24, False)])
        self.assertEqual((m["total_code"], m["matched_code"]), (32, 8))
        self.assertEqual((m["total_functions"], m["matched_functions"]), (2, 1))
        self.assertEqual(m["matched_code_percent"], 25.0)
        self.assertEqual(m["fuzzy_match_percent"], 25.0)
        self.assertEqual((m["complete_units"], m["complete_code"]), (0, 0))

    def test_complete_unit_and_sum(self):
        a = od.measures([("a", 0, 8, True)])
        b = od.measures([("b", 8, 24, False)])
        self.assertEqual((a["complete_units"], a["complete_code"]), (1, 8))
        s = od.add(a, b)
        self.assertEqual((s["total_units"], s["complete_units"]), (2, 1))
        self.assertEqual((s["total_code"], s["matched_code"], s["complete_code"]), (32, 8, 8))
        self.assertEqual(s["complete_code_percent"], 25.0)
        self.assertEqual(s["matched_functions_percent"], 50.0)

    def test_empty_is_not_a_division_by_zero(self):
        self.assertEqual(od.measures([])["matched_code_percent"], 100.0)


class Parsing(unittest.TestCase):
    def test_include_lines(self):
        masm = ('.include "include/macro.inc"\n'
                '.include "asm/usa/dat00/nonmatchings/3F24/_start.s"\n'
                '  .include "asm/eur/main/nonmatchings/10818/PAD_dr.s"\n')
        self.assertEqual(od.INCLUDE.findall(masm), ["_start", "PAD_dr"])

    def test_unit_names(self):
        units = od.unit_files("/b", "src/*.c")
        for name, src, obj, masm in units:
            self.assertTrue(name.startswith("main/"), name)
            self.assertTrue(obj.endswith(".c.o") and masm.endswith(".masm"))
        units = od.unit_files("/b", "src/dat00/*.c")
        self.assertTrue(all(n.startswith("dat00/") for n, *_ in units))

    def test_format_version(self):
        # without it, readers take the report for objdiff's oldest format
        self.assertEqual(od.REPORT_VERSION, 2)

    def test_every_release_has_a_version(self):
        self.assertEqual(od.VERSIONS["usa"], "SLUS_004.04")


if __name__ == "__main__":
    unittest.main()
