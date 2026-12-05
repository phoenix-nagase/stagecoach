"""tools/regionmap.py: the subsegment lines it rewrites for another release."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import regionmap  # noqa: E402


class SubsegmentTest(unittest.TestCase):
    def moved(self, line, offset, raw=False):
        m = regionmap.SUBSEG.match(line)
        self.assertIsNotNone(m, line)
        return int(m.group(2), 16), regionmap.subsegment_text(m.group(1), offset, m.group(3), raw)

    def test_list_form(self):
        self.assertEqual(self.moved("      - [0xF938, .data, movie]", 0xF9F4),
                         (0xF938, "      - [0xF9F4, .data, movie]\n"))

    def test_dictionary_form(self):
        line = "      - {start: 0x22A40, type: .sdata, name: cd_loader, linker_section_order: .data}"
        self.assertEqual(self.moved(line, 0x22AFC),
                         (0x22A40, "      - {start: 0x22AFC, type: .sdata, name: cd_loader, "
                                   "linker_section_order: .data}\n"))

    def test_raw_keeps_a_c_files_piece_as_assembly(self):
        """`raw <program> <offset>` in regionmap.txt: USA's C defines the
        range, this release assembles it."""
        self.assertEqual(self.moved("      - [0xF938, .data, movie]", 0xF9F4, raw=True)[1],
                         "      - [0xF9F4, data]\n")
        line = "      - {start: 0x22A40, type: .sdata, name: cd_loader, linker_section_order: .data}"
        self.assertEqual(self.moved(line, 0x22AFC, raw=True)[1], "      - [0x22AFC, data]\n")

    def test_c_data_pieces(self):
        """The pieces whose inner names the linker must supply here."""
        self.assertTrue(regionmap.C_DATA.match("      - [0x92874, .data, flt_main]"))
        self.assertTrue(regionmap.C_DATA.match(
            "      - {start: 0x22A40, type: .sdata, name: cd_loader, linker_section_order: .data}"))
        for line in ("      - [0x92A50, data]", "      - [0x3F24, c, flt_main]",
                     "      - [0x68, .rodata, flt_main]", "      # - [0x92874, .data, flt_main]"):
            self.assertIsNone(regionmap.C_DATA.match(line), line)

    def test_a_comment_is_not_a_subsegment(self):
        self.assertIsNone(regionmap.SUBSEG.match("      # - [0x100, c, old]"))


if __name__ == "__main__":
    unittest.main()
