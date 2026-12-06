#!/usr/bin/env python3
"""Checks of tools/analysis/inlines.py on synthetic words:
python3 tools/tests/test_inlines.py"""
import os
import struct
import sys
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "analysis"))
import inlines  # noqa: E402

JR_RA = 0x03E00008
BASE = 0x80010000


def jal(target):
    return (3 << 26) | ((target >> 2) & 0x3FFFFFF)


def i(op, rs, rt, imm):
    return (op << 26) | (rs << 21) | (rt << 16) | (imm & 0xFFFF)


def r(fu, rs, rt, rd, sa=0):
    return (rs << 21) | (rt << 16) | (rd << 11) | (sa << 6) | fu


def body(a, b, c):
    """Loads two fields of the record at register a, adds them, stores."""
    return [i(0x23, a, b, 0x34), i(0x23, a, c, 0x3C), r(0x21, b, c, b),
            r(0, 0, b, b, 5), i(0x0D, b, b, 0x80), i(0x2B, a, b, 0x30),
            i(0x0A, b, c, 0x81), i(0x2B, a, c, 0x38)]


class Shape(unittest.TestCase):
    def test_registers_frame_and_moves_do_not_count(self):
        plain = body(4, 2, 3) + [JR_RA, 0]
        framed = ([i(9, 29, 29, -24), i(0x2B, 29, 31, 16), r(0x21, 4, 0, 16)]
                  + body(16, 5, 6) + [i(0x23, 29, 31, 16), JR_RA, i(9, 29, 29, 24)])
        self.assertEqual(inlines.shape(plain), inlines.shape(framed))
        self.assertEqual(len(inlines.shape(plain)), 8)

    def test_immediates_and_call_targets_count(self):
        a = inlines.shape([i(0x23, 4, 2, 0x34), jal(BASE + 0x100)])
        b = inlines.shape([i(0x23, 4, 2, 0x38), jal(BASE + 0x200)])
        self.assertNotEqual(a[0], b[0])
        self.assertNotEqual(a[1], b[1])


class Held(unittest.TestCase):
    def test_a_rescheduled_copy_inside_a_host_is_held_whole(self):
        b = inlines.shape(body(4, 2, 3))
        copy = body(17, 8, 9)
        copy[2], copy[3] = copy[3], copy[2]
        host = inlines.shape([i(0x23, 4, 2, 0x100)] * 30 + copy + [i(0x2B, 4, 2, 0x200)] * 30)
        self.assertEqual(inlines.held(b, host), 1.0)

    def test_unrelated_code_is_not(self):
        b = inlines.shape(body(4, 2, 3))
        host = inlines.shape([i(0x23, 4, 2, 0x100 + 4 * k) for k in range(60)])
        self.assertLess(inlines.held(b, host), 0.2)

    def test_a_host_shorter_than_the_body_holds_nothing(self):
        b = inlines.shape(body(4, 2, 3))
        self.assertEqual(inlines.held(b, b[:3]), 0.0)


class Callers(unittest.TestCase):
    def setUp(self):
        # f0 calls f1; f2 takes f3's address; a data word points to f4; nothing reaches f5.
        self.code = {
            BASE + 0x00: [jal(BASE + 0x10), 0, JR_RA, 0],
            BASE + 0x10: [JR_RA, 0],
            BASE + 0x18: [i(0x0F, 0, 4, 0x8001), i(9, 4, 4, 0x28), JR_RA, 0],
            BASE + 0x28: [JR_RA, 0],
            BASE + 0x30: [JR_RA, 0],
            BASE + 0x38: [JR_RA, 0],
        }
        words = [w for a in sorted(self.code) for w in self.code[a]] + [BASE + 0x30, 0]
        self.image = struct.pack("<%dI" % len(words), *words)
        self.funcs = {a: 4 * len(w) for a, w in self.code.items()}

    def test_calls_addresses_and_data_pointers(self):
        cl = inlines.callers(self.funcs, lambda f: self.code[f], self.image, BASE)
        self.assertEqual(cl[BASE + 0x10], {BASE})
        self.assertEqual(cl[BASE + 0x28], {BASE + 0x18})
        self.assertEqual(cl[BASE + 0x30], {None})
        self.assertFalse(cl.get(BASE + 0x38))
        self.assertFalse(cl.get(BASE))


class Expansions(unittest.TestCase):
    def test_only_later_functions_host_and_only_limits_the_bodies(self):
        b = inlines.shape(body(4, 2, 3))
        filler = inlines.shape([i(0x23, 4, 2, 0x100 + 4 * k) for k in range(20)])
        shapes = {0x100: filler + b, 0x200: b, 0x300: filler + b + filler, 0x400: filler}
        got = [(f, g) for f, g, _ in inlines.expansions(shapes, {0x200})]
        self.assertEqual(got, [(0x200, 0x300)])
        got = {(f, g) for f, g, _ in inlines.expansions(shapes, None, least=30)}
        self.assertEqual(got, set())


if __name__ == "__main__":
    unittest.main()
