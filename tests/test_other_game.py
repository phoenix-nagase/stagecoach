#!/usr/bin/env python3
"""The tools take the game's values from its project file: each is imported
under tests/fixtures/other.toml (another reference release, other program
names and macros) and its game values checked.
python3 tools/tests/test_other_game.py"""
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
OTHER = os.path.join(HERE, "fixtures", "other.toml")

PROBE = r"""
import json, sys
sys.path[:0] = [%r, %r]
import datac, regions, regionmap
sys.path.insert(0, %r)
import romap, psyqsig
print(json.dumps({
    "regions": [regions.REF, regions.REGIONS, regions.PROGRAMS],
    "regionmap": regionmap.REF,
    "datac": [datac.REF, datac.CLANG, datac.REGION_BLOCK],
    "romap": romap.RO_END,
    "psyqsig": [psyqsig.REF, psyqsig.IMG],
}))
"""


class OtherGame(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env = dict(os.environ, STAGECOACH_PROJECT=OTHER)
        code = PROBE % (TOOLS, os.path.join(TOOLS, "analysis"), os.path.join(TOOLS, "analysis"))
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
        if r.returncode:
            raise AssertionError(r.stderr[-2000:])
        cls.got = json.loads(r.stdout)

    def test_regions(self):
        self.assertEqual(self.got["regions"], ["jp", ["jp", "us", "eu", "uk"], ["boot", "ov1"]])

    def test_regionmap(self):
        self.assertEqual(self.got["regionmap"], "jp")

    def test_datac(self):
        ref, clang, block = self.got["datac"]
        self.assertEqual(ref, "jp")
        self.assertIn("-Ibuild/jp", clang)
        self.assertIn("-DREGION_JP", clang)
        self.assertTrue(block.startswith("#ifdef REGION_JP "))

    def test_analysis(self):
        self.assertEqual(self.got["romap"], {"boot": 0x80010800, "ov1": 0x80100400})
        self.assertEqual(self.got["psyqsig"], ["jp", {"boot": 0x80010000, "ov1": 0x80100000}])


if __name__ == "__main__":
    unittest.main()
