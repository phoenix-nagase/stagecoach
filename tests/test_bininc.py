"""tools/bininc.py: an object's extent from the symbol file, and its bytes as an initialiser list."""
import os
import subprocess
import sys
import tempfile
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import bininc

TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bininc.py")
SYMBOLS = """// a comment
first = 0x80010000; // type:asciz
blob = 0x80010004; // type:u8
after = 0x80010018;
sized = 0x80010020; // type:u8 size:0x3
last = 0x80010030;
"""


class Extent(unittest.TestCase):
    def test_runs_to_the_next_pinned_address(self):
        self.assertEqual(bininc.extent(SYMBOLS, "blob"), (0x80010004, 0x14))

    def test_size_attribute_wins(self):
        self.assertEqual(bininc.extent(SYMBOLS, "sized"), (0x80010020, 3))

    def test_unknown_and_unbounded_names_are_refused(self):
        with self.assertRaises(SystemExit):
            bininc.extent(SYMBOLS, "missing")
        with self.assertRaises(SystemExit):
            bininc.extent(SYMBOLS, "last")


class Output(unittest.TestCase):
    def test_bytes_come_out_sixteen_a_row(self):
        with tempfile.TemporaryDirectory() as d:
            image, syms, out = (os.path.join(d, n) for n in ("i.bin", "s.txt", "o.inc"))
            with open(image, "wb") as f:
                f.write(bytes(range(0x40)))
            with open(syms, "w") as f:
                f.write(SYMBOLS)
            subprocess.run([sys.executable, TOOL, image, "0x80010000", syms, "blob", "-o", out],
                           check=True)
            with open(out) as f:
                rows = f.read().splitlines()
            self.assertEqual(len(rows), 2)
            self.assertTrue(rows[0].startswith("0x04,0x05,"))
            self.assertEqual(rows[1], "0x14,0x15,0x16,0x17,")
            values = [int(v, 16) for r in rows for v in r.rstrip(",").split(",")]
            self.assertEqual(values, list(range(4, 0x18)))

    def test_an_object_outside_the_image_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            image, syms = os.path.join(d, "i.bin"), os.path.join(d, "s.txt")
            with open(image, "wb") as f:
                f.write(bytes(8))
            with open(syms, "w") as f:
                f.write(SYMBOLS)
            r = subprocess.run([sys.executable, TOOL, image, "0x80010000", syms, "blob"],
                               capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
