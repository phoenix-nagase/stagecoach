#!/usr/bin/env python3
"""Checks of tools/rocut.py with made-up objects:  python3 tools/tests/test_rocut.py"""
import os
import struct
import sys
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import rocut  # noqa: E402
from rocut import Obj, UNNAMED  # noqa: E402

LO = 0x80010000
JR_RA, NOP = 0x03E00008, 0


def lui(rt, imm):
    return (0x0F << 26) | (rt << 16) | imm


def addiu(rt, rs, imm):
    return (0x09 << 26) | (rs << 21) | (rt << 16) | (imm & 0xFFFF)


class FakeProgram:
    """What twins.analyse reads of a program: words, its bounds and $gp."""

    def __init__(self, load, words):
        self.load, self.gp, self.data = load, 0, struct.pack(f"<{len(words)}I", *words)

    def words(self, addr, size):
        o = addr - self.load
        return list(struct.unpack_from(f"<{size // 4}I", self.data, o))

    def inside(self, addr):
        return 0x80000000 <= addr < 0x80200000


def analysis(objs, users, units, kinds=None, data=None):
    """An Analysis over objs; users {name: [function addresses]}; units
    {function address: unit}."""
    by_addr = {o.addr: users.get(o.name, []) for o in objs}
    kinds = {o.addr: (kinds or {}).get(o.name, "data") for o in objs}
    data = {o.addr: (data or {}).get(o.name, []) for o in objs}
    return rocut.Analysis(objs, kinds, by_addr, units.get, {f: f"func_{f:X}" for f in units}, data)


class Objects(unittest.TestCase):
    def test_sizes_labels_and_unnamed_words(self):
        syms = {LO: ("A", 8), LO + 0x10: ("B", 0), LO + 0x16: ("C", 0)}
        objs = rocut.objects(syms, LO, LO + 0x30)
        # A ends at its size; the words after it are unnamed; C, off a word
        # boundary, is a label inside B, which has no size of its own
        self.assertEqual(objs, [Obj(LO, "A", 8), Obj(LO + 8, UNNAMED, 8, True),
                                Obj(LO + 0x10, "B", 0x20, True)])
        # no symbol at all: one unnamed object
        self.assertEqual(rocut.objects({}, LO, LO + 0x10), [Obj(LO, UNNAMED, 0x10, True)])

    def test_unknown_ends_are_cut_where_the_code_points(self):
        objs = [Obj(LO, "A", 8), Obj(LO + 8, "B", 0x28, True)]
        got = rocut.split_unnamed(objs, {0x80020000: [LO + 0x20, LO + 0x22]}, [LO + 0x18])
        self.assertEqual(got, [Obj(LO, "A", 8), Obj(LO + 8, "B", 0x10, True),
                               Obj(LO + 0x18, UNNAMED, 8, True), Obj(LO + 0x20, UNNAMED, 0x10, True)])

    def test_users_from_the_code(self):
        f = 0x80020000
        words = [lui(4, 0x8001), addiu(4, 4, 0x10), JR_RA, NOP]
        prog = FakeProgram(f, words)
        refs = rocut.function_refs(prog, {f: (16, "f")}, LO, LO + 0x100)
        self.assertEqual(refs, {f: [LO + 0x10]})
        objs = [Obj(LO, "A", 0x10), Obj(LO + 0x10, "B", 0x10)]
        self.assertEqual(dict(rocut.users_of(objs, {f: [LO + 0x14], f + 0x40: [LO + 0x10]})),
                         {LO + 0x10: [f, f + 0x40]})

    def test_kinds(self):
        funcs = {0x80020000: (0x40, "f")}
        table = struct.pack("<3I", 0x80020008, 0x80020010, 0x80020020)
        self.assertEqual(rocut.kind_of("D_1", table, [0x80020000], funcs), "table")
        self.assertEqual(rocut.kind_of("D_1", table, [], funcs), "data")
        self.assertEqual(rocut.kind_of("jtbl_1", b"\0" * 8, [], funcs), "table")
        self.assertEqual(rocut.kind_of("D_1", b"easy\0\0\0\0", [], funcs), "string")
        self.assertEqual(rocut.kind_of("D_1", b"\0\0\x80\x3f", [], funcs), "data")

    def test_pointer_words_and_units(self):
        image = struct.pack("<4I", LO + 4, 0x1234, LO + 6, LO + 0x10)
        # the second word is not an address, the third not on a word, and the
        # last is in the code (skipped)
        got = rocut.pointer_words(image, 0x80030000, LO, LO + 0x100, [(0x8003000C, 0x80030010)])
        self.assertEqual(dict(got), {LO + 4: [0x80030000]})
        unit = rocut.unit_finder([(LO, ".rodata", "a"), (0x80020000, "c", "a"),
                                  (0x80020100, "asm", "b"), (0x80030000, ".data", "b"),
                                  (0x80030010, "data", None)])
        self.assertEqual([unit(a) for a in (LO, 0x80020004, 0x80020100, 0x80030000, 0x80030010)],
                         [None, "a", "b", "b", None])


class Deferred(unittest.TestCase):
    F1, F2 = 0x80020000, 0x80020100

    def test_in_place_and_deferred(self):
        units = {self.F1: "u", self.F2: "u"}
        # in place: f1's literal, f1's table, f2's literal
        objs = [Obj(LO, "L1", 8), Obj(LO + 8, "T1", 8), Obj(LO + 0x10, "L2", 8)]
        an = analysis(objs, {"L1": [self.F1], "T1": [self.F1], "L2": [self.F2]}, units,
                      {"T1": "table"})
        self.assertEqual(rocut.deferred(an), {"u": []})
        # deferred: every literal first, then the tables
        objs = [Obj(LO, "L1", 8), Obj(LO + 8, "L2", 8), Obj(LO + 0x10, "T1", 8)]
        an = analysis(objs, {"L1": [self.F1], "T1": [self.F1], "L2": [self.F2]}, units,
                      {"T1": "table"})
        self.assertEqual([(o.name, t.name) for o, t in rocut.deferred(an)["u"]], [("L2", "T1")])


class Cuts(unittest.TestCase):
    def test_pieces_by_owner(self):
        fa, fb, fc = 0x80020000, 0x80020100, 0x80020200
        units = {fa: "a", fb: "b", fc: "c"}
        objs = [Obj(LO, "A1", 8), Obj(LO + 8, "free", 8), Obj(LO + 0x10, "big", 8),
                Obj(LO + 0x18, "A2", 8), Obj(LO + 0x20, "shared", 8), Obj(LO + 0x28, "B1", 4),
                Obj(LO + 0x2C, "TB", 8), Obj(LO + 0x34, "C1", 4), Obj(LO + 0x38, "A3", 8),
                Obj(LO + 0x40, "S", 4), Obj(LO + 0x44, "C2", 4)]
        users = {"A1": [fa], "big": [fa, fb], "A2": [fa], "shared": [fb, fc], "B1": [fb],
                 "TB": [fb], "C1": [fc], "A3": [fa], "C2": [fc]}
        an = analysis(objs, users, units, {"TB": "table"}, {"S": [0x80030000]})
        an.unit_of = lambda a: {fa: "a", fb: "b", fc: "c", 0x80030000: "c"}.get(a)
        pieces, problems = rocut.cuts(an, LO)
        self.assertEqual([(a - LO, u) for a, u, _ in pieces],
                         [(0, "a"), (0x20, None), (0x28, "b"), (0x34, "c"), (0x38, "a"),
                          (0x40, "c")])
        text = "\n".join(problems)
        # an object nothing uses, and one two units use, between two of a's
        self.assertNotIn("free", text)
        self.assertIn("big: used by a, b: given to a", text)
        self.assertIn("shared: used by b, c: stays raw", text)
        self.assertIn("a: owns objects in 2 places (0x0, 0x38)", text)
        self.assertIn("TB: a table at +0x4 from its piece's start (0x28), not 8-aligned", text)
        # S: only data of c's points to it, which makes it c's
        self.assertEqual(pieces[-1][1], "c")


class Place(unittest.TestCase):
    FOLDER = "asm/x/nonmatchings/u"
    TEXT = ('#include "common.h"\n\n'
            f'INCLUDE_ASM("{FOLDER}", f1);\n\n'
            "/* f2 does a thing. */\n"
            "int f2(void)\n{\n    return 0;\n}\n\n"
            f'INCLUDE_ASM("{FOLDER}", f3);\n\n'
            f'INCLUDE_RODATA("{FOLDER}", Y);\n\n'
            f'INCLUDE_ASM("{FOLDER}", f4);\n')

    def objs(self, *names):
        return [Obj(LO + 8 * i, n, 8) for i, n in enumerate(names)]

    def test_lines_by_address_among_the_stubs(self):
        items = rocut.unit_items(self.TEXT)
        self.assertEqual([(k, n) for _, k, n in items],
                         [("stub", "f1"), ("c", "f2"), ("stub", "f3"), ("rodata", "Y"), ("stub", "f4")])
        # X: carried by f1's file; L: f2's own literal; F: used by f3 only;
        # Y: its line before f4; G: nobody's, after Y; Z: used by f4
        objs = self.objs("X", "L", "F", "Y", "G", "Z")
        users = {objs[1].addr: ["f2"], objs[2].addr: ["f3"], objs[5].addr: ["f4"]}
        lines, problems = rocut.place(objs, users, items, {"X": "f1"}, self.TEXT)
        self.assertEqual(problems, [])
        self.assertEqual(lines, {2: ["F"], 3: ["G", "Z"]})
        out = rocut.insert_lines(self.TEXT, lines, items, self.FOLDER)
        self.assertIn('}\n\nINCLUDE_RODATA("%s", F);\n\nINCLUDE_ASM("%s", f3);' % (self.FOLDER, self.FOLDER), out)
        self.assertIn('INCLUDE_RODATA("%s", Y);\n\nINCLUDE_RODATA("%s", G);\n\n'
                      'INCLUDE_RODATA("%s", Z);\n\nINCLUDE_ASM("%s", f4);'
                      % ((self.FOLDER,) * 4), out)

    def test_a_line_goes_above_the_comment_and_late_when_it_must(self):
        items = rocut.unit_items(self.TEXT)
        # an object f2 uses by name (an extern) needs a line, above f2's
        # comment; R is f1's, but follows an object of f3's file in the image,
        # so it can only go after f3
        text = self.TEXT.replace("return 0;", "return N;")
        objs = self.objs("N", "Q", "R")
        users = {objs[0].addr: ["f2"], objs[2].addr: ["f1"]}
        lines, problems = rocut.place(objs, users, items, {"Q": "f3"}, text)
        self.assertEqual(problems, [])
        self.assertEqual(lines, {1: ["N"], 3: ["R"]})
        out = rocut.insert_lines(text, lines, items, self.FOLDER)
        self.assertIn('INCLUDE_RODATA("%s", N);\n\n/* f2 does a thing. */\nint f2' % self.FOLDER, out)

    def test_carried_objects_out_of_order_are_reported(self):
        items = rocut.unit_items(self.TEXT)
        objs = self.objs("P", "Q")
        lines, problems = rocut.place(objs, {}, items, {"P": "f3", "Q": "f1"}, self.TEXT)
        self.assertEqual(lines, {})
        self.assertEqual(len(problems), 1)
        self.assertIn("Q (carried by f1) comes out before P", problems[0])

    def test_c_tables_and_literals_are_not_reported(self):
        # a C function's table can come out after every body: never placed
        # nor reported; nor is a literal out of the modelled order
        items = rocut.unit_items(self.TEXT)
        objs = self.objs("Y", UNNAMED, UNNAMED)
        objs = [objs[0], Obj(objs[1].addr, UNNAMED, 8), Obj(objs[2].addr, UNNAMED, 8)]
        users = {objs[1].addr: ["f2"], objs[2].addr: ["f2"]}
        kinds = {objs[2].addr: "table"}
        lines, problems = rocut.place(objs, users, items, {}, self.TEXT, kinds)
        self.assertEqual((lines, problems), ({}, []))

    def test_an_object_the_c_defines_is_where_it_is_defined(self):
        text = self.TEXT.replace("/* f2 does a thing. */\n", "const char D[] = \"x\";\n\n")
        items = rocut.unit_items(text)
        objs = self.objs("D", "E")
        users = {objs[1].addr: ["f1"]}
        lines, problems = rocut.place(objs, users, items, {}, text)
        # E is f1's, but D (defined after f1) comes out first: E goes after it
        self.assertEqual((lines, problems), ({1: ["E"]}, []))


if __name__ == "__main__":
    unittest.main()
