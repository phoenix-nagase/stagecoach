import os
import sys
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import renameunit  # noqa: E402


def sub(prog, old, new, text, shared=False):
    for rx, rep in renameunit.patterns(prog, old, new, shared):
        text = rx.sub(rep, text)
    return text


class Patterns(unittest.TestCase):
    def test_paths_rows_and_splat(self):
        text = ("see src/dat00/70DCC.c and (dat00/70DCC)\n"
                'INCLUDE_ASM("asm/usa/dat00/nonmatchings/70DCC", f);\n'
                "      - [0x70DCC, c, 70DCC]\n      - [0x31B4, .rodata, 70DCC]\n"
                "dat00\t70DCC\tfunc_80012345\tmodel\n"
                "dat00  70DCC  func_8009CCB8 note\n"
                "0x70DCC D_80070DCC the 70DCC.c unit, unit 70DCC\n")
        want = ("see src/dat00/menu.c and (dat00/menu)\n"
                'INCLUDE_ASM("asm/usa/dat00/nonmatchings/menu", f);\n'
                "      - [0x70DCC, c, menu]\n      - [0x31B4, .rodata, menu]\n"
                "dat00\tmenu\tfunc_80012345\tmodel\n"
                "dat00  menu  func_8009CCB8 note\n"
                "0x70DCC D_80070DCC the menu.c unit, unit menu\n")
        self.assertEqual(sub("dat00", "70DCC", "menu", text), want)

    def test_other_program_untouched(self):
        text = "src/dat01/70DCC.c dat01/70DCC"
        self.assertEqual(sub("dat00", "70DCC", "menu", text, shared=True), text)

    def test_digit_names_only_in_context(self):
        text = "src/3610.c main/3610, 3610 bytes, 3610.c"
        self.assertEqual(sub("main", "3610", "boot", text),
                         "src/boot.c main/boot, 3610 bytes, boot.c")

    def test_makefile_list(self):
        text = "DAT00_G0 := 855DC 85EC4 86F48\nOTHER := 855DC\n"
        self.assertEqual(renameunit.makefile_list(text, "86F48", "libgpu"),
                         "DAT00_G0 := 855DC 85EC4 libgpu\nOTHER := 855DC\n")


if __name__ == "__main__":
    unittest.main()
