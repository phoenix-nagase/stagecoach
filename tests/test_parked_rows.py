#!/usr/bin/env python3
"""Checks of the game repository's drafts/parked.txt, if it has one, and of the tools that read
its rows (batch.py, llmloop.py):  python3 tools/tests/test_parked_rows.py"""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import tags  # noqa: E402
import batch  # noqa: E402
import llmloop  # noqa: E402


class Parked(unittest.TestCase):
    ROWS = ("# header\n"
            "dat00  3F24  func_80027C68  611 words, nearly there [pass:opus-structure] [pass:fable]\n"
            "main A014 SetGeomOffset  hand-written assembly [asm:handwritten]\n"
            "dat00 70DCC func_8009CCB8 LEAD(func_80044F84): write the read as a member\n")

    def test_other_tools_read_rows_with_tags(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "drafts"))
            with open(os.path.join(d, "drafts", "parked.txt"), "w") as f:
                f.write(self.ROWS)
            old = batch.REPO, llmloop.REPO
            batch.REPO = llmloop.REPO = d
            try:
                self.assertEqual(batch.parked(), {("dat00", "func_80027C68"), ("main", "SetGeomOffset"),
                                                  ("dat00", "func_8009CCB8")})
                notes = llmloop.parked_notes()
            finally:
                batch.REPO, llmloop.REPO = old
        self.assertEqual(notes[("dat00", "func_80027C68")],
                         "611 words, nearly there [pass:opus-structure] [pass:fable]")
        self.assertTrue(notes[("dat00", "func_8009CCB8")].startswith("LEAD(func_80044F84):"))

    @unittest.skipUnless(os.path.exists(os.path.join(tags.REPO, "drafts", "parked.txt")),
                         "no drafts/parked.txt in this checkout")
    def test_real_file_rows_are_well_formed(self):
        actual = batch.project.load(os.path.join(tags.REPO, "stagecoach.toml"))
        with patch.object(batch, "P", actual), open(os.path.join(tags.REPO, "drafts", "parked.txt")) as f:
            for prog, func, tg, line in tags.parked_rows(f.read()):
                self.assertIn(prog, actual.program_names(), line)
                self.assertRegex(func, r"^\w+$")
                for t in tg:
                    self.assertRegex(t, r"^(pass:(fable|opus-structure|opus-registers|opus-dumps|sonnet|sonnet-lead)|"
                                        r"asm:(handwritten|data))$")


if __name__ == "__main__":
    unittest.main()
