"""tools/ldalign.py: an ALIGN above each C object's cleared section in a linker script."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import ldalign

SCRIPT = """    .prog_bss (NOLOAD) : SUBALIGN(4)
    {
        prog_SBSS_START = .;
        build/src/a.c.o(.sbss);
        build/asm/data/raw.sbss.s.o(.sbss);
        prog_BSS_START = .;
        build/src/a.c.o(.bss);
        build/src/b.c.o(.bss);
        build/asm/data/tail.bss.s.o(.bss);
        prog_BSS_END = .;
    }
"""


class Aligned(unittest.TestCase):
    def test_only_c_objects_of_the_section(self):
        out = ldalign.aligned(SCRIPT).splitlines()
        self.assertEqual(out.count("        . = ALIGN(8);"), 2)
        for unit in ("a", "b"):
            i = out.index(f"        build/src/{unit}.c.o(.bss);")
            self.assertEqual(out[i - 1], "        . = ALIGN(8);")
        # .sbss and the raw splits are untouched
        i = out.index("        build/src/a.c.o(.sbss);")
        self.assertEqual(out[i - 1], "        prog_SBSS_START = .;")
        i = out.index("        build/asm/data/tail.bss.s.o(.bss);")
        self.assertEqual(out[i - 1], "        build/src/b.c.o(.bss);")

    def test_second_run_changes_nothing(self):
        once = ldalign.aligned(SCRIPT)
        self.assertEqual(ldalign.aligned(once), once)

    def test_other_section_and_alignment(self):
        out = ldalign.aligned(SCRIPT, 16, ".sbss")
        self.assertIn("        . = ALIGN(16);\n        build/src/a.c.o(.sbss);\n", out)
        self.assertNotIn("ALIGN(16);\n        build/src/a.c.o(.bss)", out)

    def test_end_of_the_cleared_data(self):
        self.assertNotIn("ALIGN(8);\n        prog_BSS_END", ldalign.aligned(SCRIPT))
        once = ldalign.aligned(SCRIPT, end=True)
        self.assertIn("        . = ALIGN(8);\n        prog_BSS_END = .;\n", once)
        self.assertEqual(once.count(". = ALIGN(8);"), 3)
        self.assertEqual(ldalign.aligned(once, end=True), once)


    def test_start_of_the_cleared_data(self):
        self.assertNotIn("ALIGN(8);\n        prog_SBSS_START", ldalign.aligned(SCRIPT))
        once = ldalign.aligned(SCRIPT, start=True)
        self.assertIn("    {\n        . = ALIGN(8);\n        prog_SBSS_START = .;\n", once)
        # only the first start of the section: not prog_BSS_START
        self.assertNotIn("ALIGN(8);\n        prog_BSS_START", once)
        self.assertEqual(once.count(". = ALIGN(8);"), 3)
        self.assertEqual(ldalign.aligned(once, start=True), once)


class LoadedSection(unittest.TestCase):
    def test_a_section_the_image_holds_is_left_alone(self):
        loaded = ("    .prog 0x80010000 : AT(prog_ROM_START) SUBALIGN(4)\n"
                  "    {\n"
                  "        build/src/a.c.o(.data);\n"
                  "        build/src/a.c.o(.bss);\n"
                  "    }\n")
        self.assertEqual(ldalign.aligned(loaded), loaded)
        both = ldalign.aligned(loaded + SCRIPT)
        self.assertTrue(both.startswith(loaded))
        self.assertEqual(both.count(". = ALIGN(8);"), 2)


class Files(unittest.TestCase):
    def test_rewrites_in_place_and_refuses_a_bad_alignment(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "p.ld")
            with open(path, "w") as f:
                f.write(SCRIPT)
            self.assertEqual(ldalign.main([path]), 0)
            with open(path) as f:
                self.assertEqual(f.read(), ldalign.aligned(SCRIPT))
            with self.assertRaises(SystemExit):
                ldalign.main([path, "--align", "6"])


if __name__ == "__main__":
    unittest.main()
