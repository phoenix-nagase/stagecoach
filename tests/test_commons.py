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


class Commons(unittest.TestCase):
    NAMES = [(0x100, "a"), (0x104, "b"), (0x108, "inner"), (0x110, "c"),
             (0x120, "d"), (0x124, "e"), (0x12C, "f")]

    def test_sizes_inner_names_and_holes(self):
        sizes = {"a": 4, "b": 0xC, "d": 4, "e": 4}
        reached = {"a", "b", "c", "d", "e", "f"}
        defs, inner = commons.commons(".bss", self.NAMES, 0x100, 0x130, sizes, reached)
        self.assertEqual(defs, [
            ("a", 0x100, 4, ""),
            ("b", 0x104, 0xC, ""),
            ("c", 0x110, 0x10, "size: to the next name"),
            ("d", 0x120, 4, ""),
            ("e", 0x124, 4, ""),
            # e ends at 0x128 and f, sized to the end, starts at 0x12C: a
            # word that a 4-byte object's alignment does not explain
            ("D_00000128", 0x128, 4, "named by no code"),
            ("f", 0x12C, 4, "size: to the next name"),
        ])
        self.assertEqual(inner, [("inner", 0x108)])

    def test_layout(self):
        defs = [("a", 0x100, 4, ""), ("b", 0x108, 8, ""), ("c", 0x110, 1, ""), ("d", 0x114, 4, "")]
        self.assertEqual(commons.layout_errors(".bss", 0x100, 0x118, defs), [])
        # in .sbss nothing is aligned past 4
        self.assertEqual(commons.layout_errors(".sbss", 0x100, 0x118, defs),
                         ["b: laid out at 0x00000104, retail has 0x00000108"])
        self.assertEqual(commons.layout_errors(".bss", 0x100, 0x110, defs),
                         ["end: 0x00000118, past 0x00000110"])


if __name__ == "__main__":
    unittest.main()
