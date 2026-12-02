#!/usr/bin/env python3
"""Checks of tools/plainext.py, the shared reader of plain_externs.txt:
python3 tools/tests/test_plainext.py"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import plainext  # noqa: E402
import ungpopt  # noqa: E402

LIST = """# comment
D_A
D_B @dat00/51B54   # scoped
D_B @dat00/other
D_C @main/5AF4
"""
ASM = "\t.extern D_A, 4\n\t.extern D_B, 4\n\t.extern D_C, 4\n"


class Plainext(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.path = os.path.join(d, "plain_externs.txt")
        open(self.path, "w").write(LIST)

    def test_scope(self):
        f = lambda p, u: plainext.names_for(p, u, path=self.path)
        self.assertEqual(f("dat00", "51B54"), {"D_A", "D_B"})
        self.assertEqual(f("dat00", "other"), {"D_A", "D_B"})
        self.assertEqual(f("dat00", "536B0"), {"D_A"})
        self.assertEqual(f("dat01", "51B54"), {"D_A"})
        self.assertEqual(f("main", "5AF4"), {"D_A", "D_C"})
        self.assertEqual(f(None, None), {"D_A"})

    def test_bad_line(self):
        open(self.path, "a").write("D_X dat00/1\n")
        with self.assertRaises(SystemExit):
            plainext.read_entries(self.path)

    def test_unit_of_path(self):
        self.assertEqual(plainext.unit_of_path("src/dat00/51B54"), ("dat00", "51B54"))
        self.assertEqual(plainext.unit_of_path("src/5AF4.c"), ("main", "5AF4"))
        self.assertEqual(plainext.unit_of_path("src/dat01/CBC.c.o"), ("dat01", "CBC"))
        self.assertEqual(plainext.unit_of_path("drafts/x.c"), (None, None))

    def test_ungpopt_reads_scope(self):
        keep = lambda names: [l for l in ungpopt.drop_externs(ASM.splitlines(True), names)]
        self.assertEqual(len(keep(ungpopt.read_names(self.path, "dat00", "51B54"))), 1)
        self.assertEqual(len(keep(ungpopt.read_names(self.path, "dat00", "536B0"))), 2)

    @unittest.skipUnless(os.path.exists(os.path.join(plainext.REPO, "config", "usa", "dat00.yaml")),
                         "needs the game repository's config/usa/dat00.yaml")
    def test_unit_at(self):
        # the two halves of the former dat00 unit 51B54
        self.assertEqual(plainext.unit_at("dat00", 0x8006A290), "51B54")
        self.assertEqual(plainext.unit_at("dat00", 0x8006B6B0), "536B0")


if __name__ == "__main__":
    unittest.main()
