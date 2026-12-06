"""tools/commons.py: the definitions that place a program's commons."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import commons


class DeclaredSizes(unittest.TestCase):
    def test_scalars_pointers_and_bounded_arrays(self):
        text = ("extern int a;\n"
                "extern volatile unsigned short *b;\n"
                "extern short c[6];\n"
                "extern unsigned char d[];\n"
                "extern GpuQueue e[];\n"
                "extern struct S f;\n"
                "extern u8 g[0x10];\n")
        self.assertEqual(commons.declared_sizes([text]), {"a": 4, "b": 4, "c": 12, "g": 16})


class Alignment(unittest.TestCase):
    def test_size_to_a_power_of_two_at_most_8(self):
        self.assertEqual([commons.align_of(n) for n in (1, 2, 3, 4, 5, 8, 12, 0x800)],
                         [1, 2, 4, 4, 8, 8, 8, 8])

    def test_definition_says_it_by_its_type(self):
        self.assertEqual(commons.definition("a", 1, "SBSS"), "char a SBSS;")
        self.assertEqual(commons.definition("a", 2, "BSS"), "short a BSS;")
        self.assertEqual(commons.definition("a", 4, "BSS"), "int a BSS;")
        self.assertEqual(commons.definition("a", 3, "BSS"), "char a[3] BSS;")
        self.assertEqual(commons.definition("a", 0x18, "BSS"), "char a[0x18] BSS ALIGN8;")


class Commons(unittest.TestCase):
    def test_sizes_inner_names_and_holes(self):
        names = [(0x100, "a"), (0x104, "b"), (0x108, "inner"), (0x110, "c"),
                 (0x120, "d"), (0x124, "e"), (0x12C, "f")]
        sizes = {"a": 4, "b": 0xC, "d": 4, "e": 4}
        reached = {"a", "b", "c", "d", "e", "f"}
        defs, inner = commons.commons(names, 0x100, 0x130, sizes, reached)
        # b, 12 bytes, would start on a multiple of 8: at 0x104 it is a reach
        # into a, which runs on to c; f starts a word after e ends, a hole
        # that the alignment of a 4-byte object does not explain
        self.assertEqual([d[:3] for d in defs], [
            ("a", 0x100, 0x10), ("c", 0x110, 0x10), ("d", 0x120, 4), ("e", 0x124, 4),
            ("D_00000128", 0x128, 4), ("f", 0x12C, 4)])
        self.assertEqual(sorted(inner), [("b", 0x104), ("inner", 0x108)])

    def test_a_reach_at_an_odd_address_joins_the_objects_before_it(self):
        names = [(0x100, "v"), (0x102, "t"), (0x103, "busy"), (0x104, "w"), (0x160, "heap")]
        reached = {"v", "t", "busy", "w", "heap"}
        defs, inner = commons.commons(names, 0x100, 0x200, {"v": 2, "t": 1}, reached)
        self.assertEqual([d[:3] for d in defs], [("v", 0x100, 0x60), ("heap", 0x160, 0xA0)])
        self.assertEqual(sorted(inner, key=lambda x: x[1]),
                         [("t", 0x102), ("busy", 0x103), ("w", 0x104)])
        self.assertEqual(commons.layout_errors(0x100, 0x200, defs), [])

    def test_layout(self):
        defs = [("a", 0x100, 4, ""), ("b", 0x108, 8, ""), ("c", 0x110, 1, ""), ("d", 0x114, 4, "")]
        self.assertEqual(commons.layout_errors(0x100, 0x118, defs), [])
        self.assertEqual(commons.layout_errors(0x100, 0x110, defs),
                         ["end: 0x00000118, past 0x00000110"])
        defs = [("a", 0x100, 4, ""), ("b", 0x104, 8, "")]
        self.assertEqual(commons.layout_errors(0x100, 0x110, defs),
                         ["b: laid out at 0x00000108, retail has 0x00000104"])


if __name__ == "__main__":
    unittest.main()
