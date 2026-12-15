#!/usr/bin/env python3
"""Checks of tools/showfn.py that need no build."""
import os
import sys
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import showfn  # noqa: E402

JT = """.section .rodata
.align 3
nonmatching jtbl_80010000

dlabel jtbl_80010000
    /* 000 80010000 10000280 */ .word .L80020010
enddlabel jtbl_80010000

.section .text
nonmatching func_80020000, 0x20

glabel func_80020000
    /* 100 80020000 00000000 */  nop
    /* 104 80020004 00000000 */  nop
endlabel func_80020000
""".splitlines()


class Header(unittest.TestCase):
    def test_jump_table_is_not_the_function(self):
        self.assertEqual(showfn.split_header(JT, "func_80020000"), ("80020000", 0x20))

    def test_size_from_instructions_without_nonmatching_line(self):
        lines = [l for l in JT if "func_80020000," not in l]
        self.assertEqual(showfn.split_header(lines, "func_80020000"), ("80020000", 8))


class Args(unittest.TestCase):
    """--args prints what trycc.py and asmdiff.py take after the candidate."""

    def run_showfn(self, *argv):
        import contextlib
        import io
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as root:
            d = os.path.join(root, "asm", showfn.REF, "dat00", "nonmatchings", "u")
            os.makedirs(d)
            with open(os.path.join(d, "func_80020000.s"), "w") as f:
                f.write("\n".join(JT[JT.index(".section .text"):]) + "\n")
            out = io.StringIO()
            with mock.patch.object(showfn, "REPO", root), contextlib.redirect_stdout(out):
                showfn.main_with(list(argv))
            return out.getvalue()

    def test_size_keeps_its_header_and_args_is_bare(self):
        self.assertEqual(self.run_showfn("--size", "func_80020000"),
                         "# 0x80020000 0x20 dat00/u\n")
        self.assertEqual(self.run_showfn("--args", "func_80020000"), "0x80020000 0x20 -p dat00\n")
        # the whole listing under the header is left out as with --size
        self.assertEqual(self.run_showfn("--args", "-p", "dat00", "func_80020000"),
                         "0x80020000 0x20 -p dat00\n")

    def test_asmdiff_uses_the_units_compiler_not_the_projects(self):
        # --gcc names a build under tools/toolchain: asmdiff looks for that one's cc1
        # (as trycc does), where it used to run the project's compiler whatever the unit
        import subprocess
        r = subprocess.run([sys.executable, os.path.join(os.path.dirname(showfn.__file__), "asmdiff.py"),
                            "c.c", "0x80020000", "0x20", "--gcc", "9.9.9", "-p", "dat00"],
                           capture_output=True, text=True,
                           env=dict(os.environ, TOOLS_VENV_REEXEC="1"))
        self.assertIn("toolchain/gcc-9.9.9/cc1", r.stderr)
        self.assertIn("get_toolchain.sh 9.9.9", r.stderr)

    def test_asmdiff_takes_p(self):
        import subprocess
        r = subprocess.run([sys.executable, os.path.join(os.path.dirname(showfn.__file__), "asmdiff.py"),
                            "c.c", "0x80020000", "0x20", "-p", "nosuch"],
                           capture_output=True, text=True,
                           env=dict(os.environ, TOOLS_VENV_REEXEC="1"))
        self.assertIn("-p takes one of", r.stderr)


if __name__ == "__main__":
    unittest.main()
