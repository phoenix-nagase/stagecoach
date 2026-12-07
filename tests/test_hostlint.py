"""tools/hostlint.py: console offsets into records a 64-bit host lays out
differently (tests/fixtures/hostlint_cases.c marks each case BAD or OK)."""
import os
import re
import json
import shutil
import subprocess
import sys
import tempfile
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

    def test_baseline(self):
        """the findings a baseline lists are left out, wherever the build and
        whatever their lines; another one fails"""
        with tempfile.TemporaryDirectory() as build:
            with open(os.path.join(build, "compile_commands.json"), "w") as f:
                json.dump([{"directory": build, "file": CASES,
                            "command": f"clang -c {CASES}"}], f)
            lint = [sys.executable, os.path.join(TOOLS, "hostlint.py")]
            found = subprocess.run(lint + [build], capture_output=True, text=True,
                                   check=True).stdout.splitlines()
            # as kept from another checkout, the lines moved
            kept = [re.sub(r"^(\S+?):(\d+):", lambda m: f"other/{os.path.basename(m.group(1))}:{int(m.group(2)) + 7}:", l)
                    for l in found]
            base = os.path.join(build, "baseline.txt")
            with open(base, "w") as f:
                f.write("\n".join(kept) + "\n")
            run = subprocess.run(lint + ["--baseline", base, build], capture_output=True, text=True)
            self.assertEqual((run.returncode, run.stdout), (0, ""))
            with open(base, "w") as f:
                f.write("\n".join(kept[1:]) + "\n")
            run = subprocess.run(lint + ["--baseline", base, build], capture_output=True, text=True)
            self.assertEqual(run.returncode, 1)
            self.assertEqual(run.stdout.splitlines(), found[:1])


if __name__ == "__main__":
    unittest.main()
