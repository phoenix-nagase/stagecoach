"""tools/stale.py: what make 3.81 could take for up to date."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import stale  # noqa: E402


def touch(path, t):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("")
    os.utime(path, (t, t))


class Stale(unittest.TestCase):
    def test_same_second_objects_and_every_linked_file(self):
        with tempfile.TemporaryDirectory() as root:
            b = os.path.join(root, "build", "usa")
            touch(os.path.join(root, "include", "common.h"), 1000)
            touch(os.path.join(root, "src", "old.c"), 1000)
            touch(os.path.join(b, "src", "old.c.o"), 1005)
            # edited in the second the object was built: make 3.81 keeps it
            touch(os.path.join(root, "src", "same.c"), 1005.7)
            touch(os.path.join(b, "src", "same.c.o"), 1005.2)
            touch(os.path.join(root, "asm", "usa", "data", "d.s"), 1001)
            touch(os.path.join(b, "asm", "usa", "data", "d.s.o"), 1001.9)
            touch(os.path.join(b, "src", "gone.c.o"), 1005)      # no source: left
            touch(os.path.join(b, "main.elf"), 1006)
            touch(os.path.join(b, "SLUS_004.04"), 1006)
            got = {os.path.relpath(p, b) for p in stale.stale(b, root, "include")}
            self.assertEqual(got, {"main.elf", "SLUS_004.04", os.path.join("src", "same.c.o"),
                                   os.path.join("asm", "usa", "data", "d.s.o")})

    def test_a_header_in_the_same_second_rebuilds_the_c(self):
        with tempfile.TemporaryDirectory() as root:
            b = os.path.join(root, "build", "usa")
            touch(os.path.join(root, "src", "a.c"), 1000)
            touch(os.path.join(b, "src", "a.c.o"), 1005.1)
            touch(os.path.join(root, "asm", "x.s"), 1000)
            touch(os.path.join(b, "asm", "x.s.o"), 1005.1)
            touch(os.path.join(root, "include", "psyq", "libgpu.h"), 1005.8)
            got = {os.path.relpath(p, b) for p in stale.stale(b, root, "include")}
            self.assertEqual(got, {os.path.join("src", "a.c.o")})


if __name__ == "__main__":
    unittest.main()
