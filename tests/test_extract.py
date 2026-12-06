#!/usr/bin/env python3
"""Checks of tools/extract.py's reading of SYSTEM.CNF:
python3 tools/tests/test_extract.py"""
import os
import sys
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import extract  # noqa: E402


class BootName(unittest.TestCase):
    def test_usa(self):
        cnf = b"BOOT = cdrom:\\SLUS_004.04;1\r\nTCB = 4\r\nEVENT = 10\r\nSTACK = 801FFF00\r\n"
        self.assertEqual(extract.boot_name(cnf), "SLUS_004.04")

    def test_no_backslash_or_version(self):
        self.assertEqual(extract.boot_name(b"BOOT=cdrom:SCES_009.01\n"), "SCES_009.01")

    def test_lower_case_key_and_spaces(self):
        self.assertEqual(extract.boot_name(b"tcb=4\n boot =  cdrom:\\SCES_009.02;1 \n"),
                         "SCES_009.02")

    def test_missing(self):
        self.assertIsNone(extract.boot_name(b"TCB = 4\nEVENT = 10\n"))

    def test_japan_revisions(self):
        self.assertEqual(extract.region_of("SLPS_008.30", "1997042512000000\0"), "jpn")
        self.assertEqual(extract.region_of("SLPS_008.30", "1997071003010000\0"), "jpn1")
        self.assertEqual(extract.region_of("SLUS_004.04", None), "usa")

    def test_every_region_named(self):
        self.assertEqual(sorted(extract.REGIONS.values()), ["eur", "fra", "ger", "jpn", "usa"])


if __name__ == "__main__":
    unittest.main()
