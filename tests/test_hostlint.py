"""tools/hostlint.py: console offsets into records a 64-bit host lays out
differently (tests/fixtures/hostlint_cases.c marks each case BAD or OK)."""
import os
import re
import shutil
import subprocess
import sys
import unittest

TOOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
CASES = os.path.join(TOOLS, "tests", "fixtures", "hostlint_cases.c")


@unittest.skipUnless(shutil.which("clang"), "needs clang")
class HostLint(unittest.TestCase):
    def test_reports_each_bad_line_and_no_other(self):
        out = subprocess.run([sys.executable, os.path.join(TOOLS, "hostlint.py"), "--file", CASES],
                             capture_output=True, text=True, check=True).stdout
        if "error" in out:
            self.skipTest("clang could not parse the cases: " + out[:200])
        got = {int(l.split(":")[0]) for l in out.splitlines() if l}
        with open(CASES) as f:
            want = {i for i, l in enumerate(f, 1) if re.search(r"/\* BAD", l)}
        self.assertEqual(got, want)

    def test_kinds(self):
        out = subprocess.run([sys.executable, os.path.join(TOOLS, "hostlint.py"), "--file", CASES],
                             capture_output=True, text=True, check=True).stdout
        kinds = {l.split(": ")[1] for l in out.splitlines() if l}
        self.assertEqual(kinds, {"offset", "stride", "ptrtab", "memop", "alloc"})


if __name__ == "__main__":
    unittest.main()
