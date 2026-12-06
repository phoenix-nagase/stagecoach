#!/usr/bin/env python3
"""Checks of the shared helpers in tools/trycc.py that need no build."""
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import trycc  # noqa: E402


class Helpers(unittest.TestCase):
    def test_context_lines(self):
        lines = [f"{k:4x}  same" for k in range(12)]
        lines[2] = "   2* a b"
        lines[9] = "   9* c d"
        out = trycc.context_lines(lines, lambda l: l[4:5] == "*", 1)
        self.assertEqual([l[:4].strip() for l in out], ["1", "2", "3", ".", "8", "9", "a"])

    def test_context_lines_nothing_marked(self):
        self.assertEqual(trycc.context_lines(["a", "b"], lambda l: False), [])

    def test_failure_message_names_signal_and_stderr(self):
        r = subprocess.CompletedProcess(["cc1"], -11, "", "x.c:3: In function `f':\nx.c:3: ")
        msg = trycc.failure_message(["cc1", "-quiet", "x"], r)
        self.assertIn("SIGSEGV", msg)
        self.assertIn("x.c:3: In function", msg)
        r = subprocess.CompletedProcess(["cc1"], 1, "", "")
        self.assertIn("exit status 1", trycc.failure_message(["cc1"], r))

    @unittest.skipUnless(shutil.which("clang"), "needs clang")
    def test_implicit_declaration_is_a_warning(self):
        with tempfile.TemporaryDirectory() as d:
            ok = os.path.join(d, "ok.c")
            open(ok, "w").write("int f(int a) { return g(a); }\n")
            err = io.StringIO()
            with redirect_stderr(err):
                trycc.host_check(ok)
            self.assertIn("implicit declaration", err.getvalue())
            self.assertIn("warning: implicit function declaration", err.getvalue())
            bad = os.path.join(d, "bad.c")
            open(bad, "w").write("int f(int a) { return nope + a; }\n")
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                trycc.host_check(bad)


if __name__ == "__main__":
    unittest.main()
