import os
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import permute  # noqa: E402


class StripBodies(unittest.TestCase):
    def test_keeps_one_body_and_initialisers(self):
        text = ('int t[2] = { 1, 2 };\n'
                'struct S { int a; } s;\n'
                'static int f(int (*cb)(void)) { if (1) { return "}"[0]; } return \'{\'; }\n'
                'void keep(void) { t[0] = 1; }\n'
                'void g(void)\n{\n    s.a = 0;\n}\n')
        out = permute.strip_bodies(text, "keep")
        self.assertIn("int t[2] = { 1, 2 };", out)
        self.assertIn("struct S { int a; } s;", out)
        self.assertIn("static int f(int (*cb)(void));", out)
        self.assertIn("void keep(void) { t[0] = 1; }", out)
        self.assertIn("void g(void);", out)
        self.assertNotIn("s.a = 0", out)


CROSS_AS = shutil.which("mipsel-linux-gnu-as")


class GteMacros(unittest.TestCase):
    """A draft that uses a GTE macro assembles: the permuter's compile step
    reads include/gte_macros.inc itself (include_asm.h leaves the unit's own
    `.include` out under PERMUTER)."""

    MACROS = (".macro dpcs\n    cop2 0x780010\n.endm\n")
    CC1 = "#!/bin/sh\n" + (
        'while [ $# -gt 0 ]; do [ "$1" = -o ] && out=$2; shift; done\n'
        "printf '%s\\n' '\t.text' '\t.globl f' 'f:' '\tdpcs' '\tjr $31' '\tnop' > \"$out\"\n")

    def make_root(self, tmp, macros=True):
        os.makedirs(os.path.join(tmp, "include"))
        if macros:
            with open(os.path.join(tmp, "include", "gte_macros.inc"), "w") as f:
                f.write(self.MACROS)
        tc = os.path.join(tmp, "tc")
        os.makedirs(tc)
        with open(os.path.join(tc, "cc1"), "w") as f:
            f.write(self.CC1)
        os.chmod(os.path.join(tc, "cc1"), stat.S_IRWXU)
        with open(os.path.join(tmp, "t.i"), "w") as f:
            f.write("int f;\n")
        return tc

    def test_prefix_only_where_the_game_has_the_macros(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.make_root(tmp)
            with mock.patch.object(permute, "REPO", tmp):
                self.assertTrue(permute.with_gte_macros("x\n").startswith(
                    '.include "include/gte_macros.inc"\n'))
            self.make_root(os.path.join(tmp, "two"), macros=False)
            with mock.patch.object(permute, "REPO", os.path.join(tmp, "two")):
                self.assertEqual(permute.with_gte_macros("x\n"), "x\n")

    @unittest.skipUnless(CROSS_AS, "no mipsel-linux-gnu-as")
    def test_gte_draft_builds(self):
        import trycc
        with tempfile.TemporaryDirectory() as tmp:
            tc = self.make_root(tmp)
            as_cmd = [a for a in trycc.AS_CMD if not a.startswith("-I")] + [
                "-I" + tmp, "-I" + os.path.join(tmp, "include")]
            obj = os.path.join(tmp, "t.o")
            with mock.patch.object(permute, "REPO", tmp), \
                    mock.patch.object(permute.P, "toolchain", lambda c=None: tc), \
                    mock.patch.object(trycc, "AS_CMD", as_cmd):
                self.assertEqual(permute.compile_c(os.path.join(tmp, "t.i"), obj, "0", False,
                                                   "gcc-9.9.9", "gas"), 0)
                self.assertTrue(os.path.exists(obj))
                self.assertEqual(sorted(os.listdir(tmp)), ["include", "t.i", "t.o", "tc"])
            with open(obj, "rb") as f:
                data = f.read()
            self.assertIn(bytes.fromhex("1000784a"), data)   # cop2 0x780010, little endian
            os.remove(obj)
            # Without the macros the same unit fails as it used to.
            os.remove(os.path.join(tmp, "include", "gte_macros.inc"))
            with mock.patch.object(permute, "REPO", tmp), \
                    mock.patch.object(permute.P, "toolchain", lambda c=None: tc), \
                    mock.patch.object(trycc, "AS_CMD", as_cmd):
                self.assertEqual(permute.compile_c(os.path.join(tmp, "t.i"), obj, "0", False,
                                                   "gcc-9.9.9", "gas"), 1)


class UnitBuild(unittest.TestCase):
    def test_compiler_assembler_and_cc1_flags_of_a_unit(self):
        import batch
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "Makefile"), "w") as f:
                f.write("$(BUILD)/src/lib.c.o: COMPILER := gcc-2.7.2-cdk\n"
                        "$(BUILD)/src/lib.c.o: ASSEMBLER := gas\n"
                        "$(BUILD)/src/lib.c.o: CC1FLAGS += -mmips-as  # SN's flag\n")
            with mock.patch.object(batch, "REPO", root):
                prog = batch.P.boot.name
                self.assertEqual(permute.unit_build(prog, "lib"),
                                 ("gcc-2.7.2-cdk", "gas", ["-mmips-as"]))
                self.assertEqual(permute.unit_build(prog, "other"),
                                 (batch.P.compiler, "maspsx", []))


if __name__ == "__main__":
    unittest.main()
