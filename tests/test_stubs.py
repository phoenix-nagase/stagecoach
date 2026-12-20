#!/usr/bin/env python3
"""Checks of tools/stubs.py with made-up data:  python3 tools/tests/test_stubs.py"""
import io
import os
import sys
import tempfile
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import stubs  # noqa: E402

ROWS = """# comment
main  A  f1  BIOS call stub (A0:0x3F) [asm:handwritten]
main  A  f2  data island [asm:data]
main  A  f3  C candidate, never attempted
dat00 B  g1  hand-written [asm:handwritten] [pass:fable]
dat00 B  g9  gone, no draft
"""


class Classify(unittest.TestCase):
    def test_address_draft_needs_one_parked_owner(self):
        rows = stubs.find_rows("func_80020000 dat00: still has a draft\n")
        with tempfile.TemporaryDirectory() as root:
            os.mkdir(os.path.join(root, "drafts"))
            for name in ("func_80020000.c", "update.main.c"):
                open(os.path.join(root, "drafts", name), "w").close()
            self.assertEqual(stubs.draft_names(root, rows),
                             {("dat00", "func_80020000"), ("main", "update")})
            rows.append(("dat01", "func_80020000", None))
            self.assertEqual(stubs.draft_names(root, rows), {("main", "update")})

    def test_short_rows_use_the_program_after_the_function(self):
        rows = stubs.find_rows("f1 main: BIOS call [asm:handwritten]\n"
                               "f1 dat00: 2 words off\n"
                               "dat00 B f1 second attempt\n")
        res = stubs.classify({"main": ["f1"], "dat00": ["f1"]}, rows)
        self.assertEqual(res["main"]["handwritten"], ["f1"])
        self.assertEqual(res["dat00"]["candidate"], ["f1"])
        self.assertEqual(res["dat00"]["dup"], ["f1"])

    def test_counts_and_problems(self):
        stubs_ = {"main": ["f1", "f2", "f3", "f4"], "dat00": ["g1"], "dat01": []}
        res = stubs.classify(stubs_, stubs.find_rows(ROWS))
        self.assertEqual(res["main"]["handwritten"], ["f1"])
        self.assertEqual(res["main"]["data"], ["f2"])
        self.assertEqual(res["main"]["candidate"], ["f3"])
        self.assertEqual(res["main"]["norow"], ["f4"])
        self.assertEqual(res["dat00"]["stale"], ["g9"])
        self.assertTrue(stubs.report(res, True, out=io.StringIO()))

    def test_draft_keeps_row_alive_and_program_matters(self):
        res = stubs.classify({"main": [], "dat00": ["f1"], "dat01": []}, stubs.find_rows(ROWS),
                             {("dat00", "g9"), ("main", "f1")})
        self.assertEqual(res["dat00"]["stale"], ["g1"])   # g9 has a draft, g1 has neither
        self.assertEqual(res["dat00"]["norow"], ["f1"])   # main's row does not cover dat00
        self.assertEqual(res["main"]["stale"], ["f2", "f3"])

    def test_row_for_another_release_only_is_not_stale(self):
        rows = stubs.find_rows("main A f5 eur: 2 words\n")
        res = stubs.classify({"main": [], "dat00": [], "dat01": []}, rows,
                             region={"main": ["f5"]})
        self.assertEqual(res["main"]["stale"], [])
        self.assertEqual(stubs.find_stubs.__defaults__[-1], False)

    def test_region_stub_lines_are_found_apart(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src"))
            open(os.path.join(d, "src", "a.c"), "w").write(
                'INCLUDE_ASM("asm/usa/main/nonmatchings/A", f1);\n'
                '#ifdef REGION_JPN\nINCLUDE_REGION_ASM("asm/jpn/main/nonmatchings/A", f2);\n#endif\n')
            self.assertEqual(stubs.find_stubs(d)["main"], ["f1"])
            self.assertEqual(stubs.find_stubs(d, region=True)["main"], ["f2"])

    def test_duplicate_row_fails(self):
        rows = stubs.find_rows("main A f1 x [asm:data]\nmain A f1 y\n")
        res = stubs.classify({"main": ["f1"], "dat00": [], "dat01": []}, rows)
        self.assertEqual(res["main"]["dup"], ["f1"])
        self.assertTrue(stubs.report(res, out=io.StringIO()))

    def test_clean_exits_zero(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src", "dat00"))
            os.makedirs(os.path.join(d, "drafts"))
            open(os.path.join(d, "src", "a.c"), "w").write(
                '#include "x.h"\nINCLUDE_ASM("asm/usa/main/nonmatchings/A", f1); /* HASM: stub */\n'
                '// INCLUDE_ASM("x", commented)\n')
            open(os.path.join(d, "src", "dat00", "b.c"), "w").write(
                'INCLUDE_ASM("asm/usa/dat00/nonmatchings/B", g1); /* HASM: data */\n')
            open(os.path.join(d, "drafts", "parked.txt"), "w").write(
                "main A f1 stub [asm:handwritten]\ndat00 B g1 stub [asm:data]\n")
            self.assertEqual(stubs.find_stubs(d)["dat00"], ["g1"])
            self.assertEqual(stubs.run(root=d, out=io.StringIO()), 0)
            self.assertEqual(stubs.find_stubs(d, marked=True)["main"], ["f1"])
            # a marked stub whose row is a C candidate disagrees
            open(os.path.join(d, "drafts", "parked.txt"), "w").write(
                "main A f1 stub\ndat00 B g1 stub [asm:data]\n")
            self.assertEqual(stubs.run(root=d, out=io.StringIO()), 1)

    def test_hasm_marker_must_match_row(self):
        rows = stubs.find_rows("main A f1 x [asm:handwritten]\nmain A f2 y\n")
        st = {"main": ["f1", "f2"], "dat00": [], "dat01": []}
        res = stubs.classify(st, rows, hasm={"main": ["f1"]})
        self.assertEqual(res["main"]["hasm"], [])
        res = stubs.classify(st, rows, hasm={"main": ["f2"]})
        self.assertEqual(res["main"]["hasm"], ["f1", "f2"])
        self.assertTrue(stubs.report(res, out=io.StringIO()))


if __name__ == "__main__":
    unittest.main()
