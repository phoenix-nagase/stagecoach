#!/usr/bin/env python3
"""Checks of tools/llmloop.py's host check: a match counts only if the build's
own syntax check takes it:  python3 tools/tests/test_llmloop.py"""
import argparse
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import llmloop  # noqa: E402
import twins  # noqa: E402

# A stand-in for the Makefile's SYNTAX_CHECK that needs no host compiler: it
# fails on a call of a name the file does not declare, as clang does.
CHECKER = ('SYNTAX_CHECK = $(PYTHON) $(CHECK_PY)\n')
CHECK_PY = '''import re, sys
t = open(sys.argv[1]).read()
for m in re.finditer(r"\\b(\\w+)\\(", t.split("{", 1)[1]):
    if m.group(1) not in ("if", "while") and not re.search(r"\\b%s\\(.*\\);\\s*\\n" % m.group(1), t.split("{", 1)[0]):
        sys.stderr.write("%s:3:5: error: call to undeclared function '%s'\\n" % (sys.argv[1], m.group(1)))
        sys.exit(1)
'''
BAD = "int f(int a)\n{\n    return g(a);\n}\n"
GOOD = "extern int g(int a);\n\n" + BAD


class HostCheck(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = self.dir.name
        with open(os.path.join(d, "check.py"), "w") as f:
            f.write(CHECK_PY)
        with open(os.path.join(d, "Makefile"), "w") as f:
            f.write(f"PYTHON = {sys.executable}\nCHECK_PY = check.py\n" + CHECKER)
        self.saved = (llmloop.REPO, twins.REPO)
        llmloop.REPO = twins.REPO = d
        twins._SYNTAX.clear()
        self.fn = dict(func="f", prog="dat00", unit="u", addr=0x80020000, size=8, G=0,
                       asm_path="x.s", region="usa")

    def tearDown(self):
        llmloop.REPO, twins.REPO = self.saved
        twins._SYNTAX.clear()
        self.dir.cleanup()

    def write(self, name, text):
        p = os.path.join(self.dir.name, name)
        with open(p, "w") as f:
            f.write(text)
        return p

    def test_syntax_check_expands_the_makefile_variables(self):
        self.assertEqual(twins.syntax_check("usa"), [sys.executable, "check.py"])
        os.remove(os.path.join(self.dir.name, "Makefile"))
        twins._SYNTAX.clear()
        self.assertEqual(twins.syntax_check("usa"), [])

    def test_host_check(self):
        ok, err = llmloop.host_check(self.fn, self.write("bad.c", BAD))
        self.assertFalse(ok)
        self.assertIn("cand.c:3:5: error: call to undeclared function 'g'", err)
        self.assertEqual(llmloop.host_check(self.fn, self.write("good.c", GOOD)), (True, ""))

    def test_no_syntax_check_in_the_makefile_is_no_failure(self):
        with open(os.path.join(self.dir.name, "Makefile"), "w") as f:
            f.write("all:\n")
        self.assertEqual(llmloop.host_check(self.fn, self.write("bad.c", BAD)), (True, ""))

    @unittest.skipUnless(shutil.which("clang"), "no clang")
    def test_clang_rejects_an_implicit_declaration(self):
        with open(os.path.join(self.dir.name, "Makefile"), "w") as f:
            f.write("SYNTAX_CHECK = clang -std=gnu89 -fsyntax-only -Wno-everything "
                    "-Werror=implicit-function-declaration\n")
        twins._SYNTAX.clear()
        ok, err = llmloop.host_check(self.fn, self.write("bad.c", BAD))
        self.assertFalse(ok)
        self.assertIn("error:", err)
        self.assertEqual(llmloop.host_check(self.fn, self.write("good.c", GOOD)), (True, ""))

    def test_matched_but_rejected_is_a_status_and_feedback(self):
        cand = self.write("cand_full.c", BAD)
        with mock.patch.object(llmloop, "trycc", return_value=(0, "MATCH  8 bytes\n", "")):
            matched, status, fb = llmloop.feedback_for(self.fn, cand)
            self.assertFalse(matched)
            self.assertTrue(status.startswith("MATCH, rejected by the host check: "), status)
            self.assertIn("call to undeclared function 'g'", status)
            self.assertTrue(fb.startswith(llmloop.REJECTED))
            self.assertIn("declare the missing prototype", fb)
            matched, status, fb = llmloop.feedback_for(self.fn, self.write("ok_full.c", GOOD))
            self.assertEqual((matched, status, fb), (True, "MATCH  8 bytes", ""))

    def test_the_error_goes_back_as_a_round(self):
        answers = ["```c\n" + BAD + "```", "```c\n" + GOOD + "```"]
        prompts = []

        def ask(key, args, system, user):
            prompts.append(user)
            return {"usage": {"cost": 0.01}, "choices": [
                {"message": {"content": answers[len(prompts) - 1]}}]}

        args = argparse.Namespace(model="m", rounds=3, patience=0)
        spend = llmloop.Spend(None)
        out = os.path.join(self.dir.name, "out")
        with mock.patch.object(llmloop, "gather_decls", return_value=("", [], [], [])), \
                mock.patch.object(llmloop, "show_asm", return_value="nop"), \
                mock.patch.object(llmloop, "ask", ask), \
                mock.patch.object(llmloop, "trycc", return_value=(0, "MATCH  8 bytes\n", "")):
            rec = llmloop.convert(self.fn, "", args, "", spend, out, lambda s: None)
        self.assertTrue(rec["matched"])
        self.assertEqual(rec["rounds"], 2)
        self.assertEqual(rec["rejections"], 1)
        self.assertNotIn("rejected", rec)
        self.assertTrue(rec["history"][0].startswith("MATCH, rejected by the host check"))
        self.assertEqual(rec["history"][1], "MATCH  8 bytes")
        self.assertIn("What the build's check says about it:", prompts[1])
        self.assertIn("call to undeclared function 'g'", prompts[1])
        self.assertTrue(os.path.exists(os.path.join(out, "dat00", "80020000", "f.c")))
        self.assertFalse(os.path.exists(os.path.join(out, "rejected")))

    def test_a_function_that_stays_rejected_is_kept_apart(self):
        def ask(key, args, system, user):
            return {"usage": {"cost": 0}, "choices": [{"message": {"content": "```c\n" + BAD + "```"}}]}

        args = argparse.Namespace(model="m", rounds=2, patience=0)
        out = os.path.join(self.dir.name, "out")
        with mock.patch.object(llmloop, "gather_decls", return_value=("", [], [], [])), \
                mock.patch.object(llmloop, "show_asm", return_value="nop"), \
                mock.patch.object(llmloop, "ask", ask), \
                mock.patch.object(llmloop, "trycc", return_value=(0, "MATCH  8 bytes\n", "")):
            rec = llmloop.convert(self.fn, "", args, "", llmloop.Spend(None), out, lambda s: None)
        self.assertFalse(rec["matched"])
        self.assertIn("call to undeclared function 'g'", rec["rejected"])
        self.assertEqual(rec["rejections"], 2)
        self.assertFalse(os.path.exists(os.path.join(out, "dat00", "80020000", "f.c")))
        self.assertTrue(os.path.exists(os.path.join(out, "rejected", "dat00", "80020000", "f.c")))


if __name__ == "__main__":
    unittest.main()
