#!/usr/bin/env python3
"""Checks of tools/progress.py's text measures (no build needed):
python3 tools/tests/test_progress.py"""
import os
import sys
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import progress  # noqa: E402


class Measures(unittest.TestCase):
    def test_raw_offsets(self):
        src = ("*(short *)(p + 0x1C) = 1; x = *(int *)(a->b + 4); y = ((int *)p)[3];"
               " z = ((unsigned char *)q)[0x10]; w = p->f; v = buf[3]; u = *(int *)p;")
        self.assertEqual(len(progress.RAW_OFFSET.findall(src)), 4)
        # an element of a typed array, then a member: not a raw offset
        typed = "((Win *)p)[14].w = 1; ((MenuLine *)recs)[8] .step = 1; t = ((SVECTOR *)q)[16].vz;"
        self.assertEqual(len(progress.RAW_OFFSET.findall(typed)), 0)
        self.assertEqual(len(progress.RAW_OFFSET.findall("x = ((int *)p)[3]; y = ((short *)q)[2] + 1;")), 2)
        # the port's fixed addresses are reached by number on purpose
        port = ("x = *(short *)SCRATCHPAD(0x80); y = *(int *)(SCRATCHPAD(0x3D8) + 4);"
                " z = ((short *)SCRATCHPAD(0x80))[3]; w = *(int *)(FIXED_RAM(0x80016804) + 8);"
                " PART_NAME(int, rec_13, rec_values + 13);")
        self.assertEqual(len(progress.RAW_OFFSET.findall(port)), 0)

    def test_names(self):
        self.assertTrue(progress.DATA_ADDRESS_NAME.match("D_800B9498"))
        self.assertTrue(progress.DATA_ADDRESS_NAME.match("jtbl_80018000"))
        self.assertFalse(progress.DATA_ADDRESS_NAME.match("cdld_request"))
        for n in ("Unk9D72C", "T8009FD20", "unk_80166664", "struct Rec31C9C_"):
            self.assertTrue(progress.ADDRESS_TYPE.search(n), n)
        for n in ("CdldRequest", "SpriteIn", "Vec3S", "B4", "MdlFaceFT3", "Decade"):
            self.assertFalse(progress.ADDRESS_TYPE.search(n), n)


if __name__ == "__main__":
    unittest.main()
