"""tools/padimage.py: a flat image padded with zeros to whole sectors."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import padimage


class Padded(unittest.TestCase):
    def test_rounds_up_with_zeros(self):
        self.assertEqual(padimage.padded(b"\x01" * 3, 8), b"\x01" * 3 + b"\x00" * 5)
        self.assertEqual(len(padimage.padded(b"\x01" * 0x801)), 0x1000)

    def test_whole_and_empty_stay(self):
        self.assertEqual(padimage.padded(b"\x02" * 16, 8), b"\x02" * 16)
        self.assertEqual(padimage.padded(b""), b"")


class InPlace(unittest.TestCase):
    def test_file_is_extended_once(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "image")
            with open(path, "wb") as f:
                f.write(b"\xAA" * 5)
            for _ in range(2):          # the second run changes nothing
                self.assertEqual(padimage.main([path, "--sector", "4"]), 0)
                with open(path, "rb") as f:
                    self.assertEqual(f.read(), b"\xAA" * 5 + b"\x00" * 3)

    def test_bad_sector_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "image")
            open(path, "wb").close()
            with self.assertRaises(SystemExit):
                padimage.main([path, "--sector", "0"])


if __name__ == "__main__":
    unittest.main()
