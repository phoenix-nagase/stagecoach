#!/usr/bin/env python3
"""ccdump's quantity estimate on a hand-written lreg dump:  python3 tools/tests/test_ccdump.py"""
import os
import sys
import tempfile
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import ccdump  # noqa: E402

LREG = """
(insn 5 4 6 (set (reg:SI 100)
        (mem:SI (reg:SI 4 a0))) 1 {x} (nil)
    (nil))

(insn 6 5 7 (set (reg:SI 101)
        (reg:SI 100)) 1 {x} (nil)
    (expr_list:REG_DEAD (reg:SI 100)
        (nil)))

(insn 7 6 8 (set (reg:SI 102)
        (plus:SI (reg:SI 101)
            (const_int 4))) 1 {x} (nil)
    (expr_list:REG_DEAD (reg:SI 101)
        (nil)))

(insn 8 7 9 (set (reg:SI 103)
        (const_int 7)) 1 {x} (nil)
    (nil))

(insn 9 8 10 (set (mem:SI (reg:SI 102))
        (reg:SI 103)) 1 {x} (nil)
    (nil))
"""


def info(n, refs, life):
    return dict(refs=refs, life=life, block=0, calls=0, reg=2, pri=0)


class Quantities(unittest.TestCase):
    def test_copy_ties_and_union_span(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "t.i.lreg"), "w").write(LREG)
            inf = {100: info(100, 2, 2), 101: info(101, 2, 2), 102: info(102, 2, 3),
                   103: info(103, 2, 2)}
            q = ccdump.quantities(d, inf)[0]
            by = {tuple(m): (refs, span) for m, refs, span, _ in q}
            # 100 and 101 are one quantity (the copy kills 100): refs add up, span 5..7 = 2 insns
            self.assertEqual(by[(100, 101)], (4, 2))
            self.assertIn((102,), by)
            self.assertIn((103,), by)
            self.assertEqual(q[0][0], [100, 101])        # the highest priority first


EQUIV = """
(insn 12 4 13 (set (reg/v:SI 74)
        (const_int 5)) 159 {movsi_internal2} (nil)
    (expr_list:REG_EQUIV (const_int 5)
        (nil)))

(insn 13 12 14 (set (reg/v:SI 75)
        (const_int 6)) 159 {movsi_internal2} (nil)
    (expr_list:REG_EQUIV (const_int 6)
        (nil)))

(insn 14 13 15 (set (reg/v:SI 75)
        (plus:SI (reg/v:SI 75)
            (const_int 1))) 1 {x} (nil)
    (nil))
"""


class Marks(unittest.TestCase):
    def test_set_once_to_constant_is_found(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "t.i.lreg"), "w").write(EQUIV)
            self.assertEqual(ccdump.equiv_constants(d), {74})

    def test_order_wraps_unless_wide(self):
        import io
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as d:
            body = "".join(f"(insn {k} 0 0 (nil) 0 (nil) (nil))\n" for k in range(100, 200))
            for ext in ("combine", "sched"):
                open(os.path.join(d, "t.i." + ext), "w").write(body)
            buf = io.StringIO()
            with redirect_stdout(buf):
                ccdump.order(d)
            self.assertLessEqual(max(map(len, buf.getvalue().splitlines())), 160)
            buf = io.StringIO()
            with redirect_stdout(buf):
                ccdump.order(d, wide=True)
            self.assertEqual(len(buf.getvalue().splitlines()), 2)


class InsnsLimit(unittest.TestCase):
    def run_insns(self, limit):
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            ccdump.insns(LREG, limit)
        return [l for l in buf.getvalue().splitlines() if not l.startswith("  note")]

    def test_n_selects_the_first_n_insns(self):
        self.assertEqual(len(self.run_insns(None)), 5)
        self.assertEqual(len(self.run_insns(3)), 3)
        self.assertEqual(self.run_insns(2)[1].split()[1], "6")
        self.assertEqual(self.run_insns(0), [])


if __name__ == "__main__":
    unittest.main()
