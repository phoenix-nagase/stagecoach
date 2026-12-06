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


if __name__ == "__main__":
    unittest.main()
