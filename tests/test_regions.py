#!/usr/bin/env python3
"""Checks of tools/analysis/regions.py on synthetic words:
python3 tools/tests/test_regions.py"""
import os
import sys
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "analysis"))
import regions  # noqa: E402

NOP = 0
JR_RA = 0x03E00008
JR_T2 = 0x01400008
ADDIU_SP = 0x27BDFFE8          # addiu sp, sp, -24
BREAK_7 = 0x0007000D           # division-by-zero check
BREAK_1 = 0x0001004D           # end of crt0


def jal(target):
    return (3 << 26) | ((target >> 2) & 0x3FFFFFF)


def lui(rt, imm):
    return (0x0F << 26) | (rt << 16) | imm


def addiu(rt, rs, imm):
    return (0x09 << 26) | (rs << 21) | (rt << 16) | (imm & 0xFFFF)


class Split(unittest.TestCase):
    def test_pieces_end_after_delay_slot(self):
        w = [ADDIU_SP, JR_RA, NOP, ADDIU_SP, NOP, JR_RA, NOP]
        self.assertEqual(regions.split(w, 0, len(w)), [(0, 3), (3, 7)])

    def test_padding_skipped(self):
        w = [ADDIU_SP, JR_RA, NOP, NOP, NOP, ADDIU_SP, JR_RA, NOP]
        self.assertEqual(regions.split(w, 0, len(w)), [(0, 3), (5, 8)])

    def test_bios_stub_and_break(self):
        w = [0x240A00A0, JR_T2, 0x24090044, ADDIU_SP, BREAK_1, ADDIU_SP, JR_RA, NOP]
        self.assertEqual(regions.split(w, 0, len(w)), [(0, 3), (3, 5), (5, 8)])

    def test_division_check_does_not_end(self):
        w = [ADDIU_SP, BREAK_7, ADDIU_SP, JR_RA, NOP]
        self.assertEqual(regions.split(w, 0, len(w)), [(0, 5)])


class Crt0(unittest.TestCase):
    def test_header_precedes_code_guess(self):
        from unittest.mock import patch
        header = regions.psxexe.build(dict(text_addr=0x80010000, pc=0x80010000,
                                          bss_addr=0x80020000, bss_size=32), b"")
        with patch.object(regions, "exe_bytes", return_value=header + bytes(32)):
            build = regions.Build("test", "main")
        self.assertEqual((build.bss_start, build.end), (0x80020000, 0x80020020))

    def test_reversed_constants_are_not_bss(self):
        w = [lui(2, 0x800B), addiu(2, 2, 40), lui(3, 0x800B), addiu(3, 3, 8)]
        self.assertEqual(regions.crt0(w, 0x80010000, 0x80010000)[1:], (None, None))

    def test_gp_and_cleared_range(self):
        load = 0x80010000
        w = [JR_RA, NOP,
             lui(2, 0x800B), addiu(2, 2, 0x7930),
             lui(3, 0x801F), addiu(3, 3, 0x7FB8),
             lui(28, 0x800C), addiu(28, 28, -0x7000)]
        gp, lo, hi = regions.crt0(w, load, load + 8)
        self.assertEqual((gp, lo, hi), (0x800B9000, 0x800B7930, 0x801F7FB8))


class CodeRange(unittest.TestCase):
    def test_single_jal_word_in_data_ignored(self):
        load = 0x80010000
        w = [0x11111111] * 4                       # read-only data
        w += [JR_RA, NOP]                          # empty function at +0x10
        w += [lui(2, 0x8001), jal(load + 0x30), NOP, NOP]   # crt0 at +0x18
        w += [ADDIU_SP, JR_RA, NOP]                # +0x28: function
        w += [jal(load + 0x28), jal(load + 0x28), JR_RA, NOP]
        w += [jal(load), 0x003794DA]               # a jal-like word in data
        start, end = regions.code_range(w, load, load + 0x18)
        self.assertEqual(start, load + 0x10)
        self.assertEqual(end, load + 4 * 17)

    def test_jr_ra_far_in_data_ignored(self):
        load = 0x80010000
        w = [JR_RA, NOP, ADDIU_SP, JR_RA, NOP] + [0x5555] * 0x3000 + [JR_RA, NOP]
        start, end = regions.code_range(w, load, load + 8)
        self.assertEqual((start, end), (load, load + 4 * 5))

    def test_overlay_without_an_entry_point(self):
        # An overlay's header has pc 0: the code starts at the jal target,
        # and the pieces cut from it stay inside the image.
        load = 0x800CBFE8
        w = [0x11111111] * 4                        # read-only data
        w += [ADDIU_SP, JR_RA, NOP]                 # +0x10: function
        w += [jal(load + 0x10), jal(load + 0x10), JR_RA, NOP]
        start, end = regions.code_range(w, load, 0)
        self.assertEqual((start, end), (load + 0x10, load + 4 * len(w)))
        lo, hi = (start - load) // 4, (end - load) // 4
        self.assertEqual(regions.split(w, lo, hi), [(4, 7), (7, 11)])
        # no jal target and no jr $ra: the whole image
        self.assertEqual(regions.code_range([0x11111111] * 4, load, 0), (load, load + 16))


class Pairing(unittest.TestCase):
    def test_pairs_similar_in_order(self):
        a = [(1, 2, 3, 4), (9, 9, 9, 9)]
        b = [(1, 2, 3, 5), (7, 7, 7, 7), (9, 9, 9, 8)]
        self.assertEqual(regions.pair_block(a, b), [(0, 0), (None, 1), (1, 2)])

    def test_in_order(self):
        rows = [("same", 0, 0, 0), ("only", 1, None, 0), ("same", 2, 3, 0)]
        self.assertTrue(regions.in_order(rows, 1, 2))
        self.assertFalse(regions.in_order(rows, 1, 5))


class DatRanges(unittest.TestCase):
    def test_runs_by_grouping_and_delta(self):
        rows = [(0, [10, 12], "a b"), (1, [20, 22], "a b"), (2, [5, 5], "a=b"),
                (3, [30, 32], "a b")]
        got = [(lo, hi) for lo, hi, _ in regions.ranges(rows, ["a", "b"])]
        self.assertEqual(got, [(0, 1), (2, 2), (3, 3)])


if __name__ == "__main__":
    unittest.main()
