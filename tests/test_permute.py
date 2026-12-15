import os
import shutil
import stat
import sys
import tempfile
import time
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
                                                   "gcc-9.9.9", "gas", quiet=True), 1)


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


SRC = """int g(int);
void f(int *p, int n)
{
    int a;
    int b = n + 1;   /* declarations stay */
    a = p[0];
    p[1] = "}{;"[0];   // a brace in a string
    if (a) {
        p[2] = 1;
        p[3] = 2;
    } else
        p[4] = 3;
    {
        int t[2] = { 1, 2 };
        p[5] = t[0];
        p[6] = t[1];
    }
    do { p[7] = 0; } while (p[7]);
top:
    p[8] = b;
    p[9] = g(b ? 1 : 2);
    switch (n) {
    case 1: p[10] = 1; p[11] = 2; break;
    default: p[12] = 3;
    }
    return;
}
"""


class StatementOrder(unittest.TestCase):
    def body(self, text=SRC):
        return permute.function_body(text, "f")

    def test_runs_stop_at_declarations_and_barriers(self):
        text = SRC
        runs = [[text[st.start:st.end] for st in r] for b in permute.all_blocks(self.body())
                for r in b.runs(text)]
        self.assertEqual(len(runs), 5)
        first = runs[0]
        self.assertEqual(first[:2], ["a = p[0];", 'p[1] = "}{;"[0];'])
        self.assertTrue(first[2].startswith("if (a) {") and first[2].endswith("p[4] = 3;"))
        self.assertEqual(len(first), 5)         # a=, p[1]=, if/else, {t}, do-while
        self.assertEqual(runs[1][:2], ["p[8] = b;", "p[9] = g(b ? 1 : 2);"])   # after the label
        self.assertEqual(len(runs[1]), 3)                              # and the switch
        self.assertIn(["p[2] = 1;", "p[3] = 2;"], runs)
        self.assertIn(["p[5] = t[0];", "p[6] = t[1];"], runs)          # t's declaration stays
        self.assertIn(["p[10] = 1;", "p[11] = 2;"], runs)              # between case and break

    def test_innermost_block_of_a_line(self):
        text = SRC
        line = text.split("\n").index("        p[3] = 2;") + 1
        blk, run = permute.run_at(text, self.body(), permute.line_offset(text, line))
        self.assertEqual([text[s.start:s.end] for s in run], ["p[2] = 1;", "p[3] = 2;"])
        line = text.split("\n").index("    if (a) {") + 1      # the if is a statement of the outer block
        blk, run = permute.run_at(text, self.body(), permute.line_offset(text, line))
        self.assertEqual(len(run), 5)
        with self.assertRaises(ValueError):       # a declaration
            permute.run_at(text, self.body(), permute.line_offset(text, 4))
        with self.assertRaises(ValueError):
            permute.run_at(text, self.body(), permute.line_offset(text, 1))
        with self.assertRaises(ValueError):
            permute.function_body(text, "nosuch")

    def test_reordered_keeps_what_lies_between(self):
        text = "void f(void) {\n    a(); /* one */\n    b();\n    // three\n    c();\n}\n"
        body = permute.function_body(text, "f")
        run = body.runs(text)[0]
        self.assertEqual(permute.reordered(text, run, (2, 0, 1)),
                         "void f(void) {\n    c(); /* one */\n    a();\n    // three\n    b();\n}\n")
        self.assertEqual(permute.reordered(text, run, (0, 1, 2)), text)

    def test_orders_nearest_first(self):
        o = permute.orders(4)
        self.assertEqual(len(o), 24)
        self.assertEqual(o[0], (0, 1, 2, 3))
        self.assertEqual(sorted(permute.inversions(p) for p in o[1:4]), [1, 1, 1])
        self.assertEqual(o[-1], (3, 2, 1, 0))

    def test_score(self):
        self.assertEqual(permute.score_words(list("abcd"), list("abcd")), 0)
        self.assertEqual(permute.score_words(list("abcd"), list("abxd")), 1)
        self.assertEqual(permute.score_words(list("abcd"), list("abd")), 1)
        self.assertEqual(permute.score_words(list("abcd"), list("cdab")), 2)

    def test_scan_finds_the_order_and_stops_at_a_match(self):
        text = "void f(void) {\n    a(); b(); c();\n}\n"
        run = permute.function_body(text, "f").runs(text)[0]
        rs = permute.Reorder.__new__(permute.Reorder)
        rs.jobs = 2
        tried = []

        def score(cand):
            tried.append(cand)
            want = "c(); a(); b();"
            return 0 if want in cand else sum(1 for x, y in zip(cand, text) if x != y) + 1
        rs.score = score
        perm, sc, n = rs.scan(text, run, time.time() + 60, lambda *a: None)
        self.assertEqual((perm, sc), ((2, 0, 1), 0))
        self.assertLessEqual(n, 6)

    @unittest.skipUnless(CROSS_AS, "no mipsel-linux-gnu-as")
    def test_function_words(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            s, o = os.path.join(tmp, "t.s"), os.path.join(tmp, "t.o")
            with open(s, "w") as f:
                f.write(".text\n.globl a\na:\n.word 1\n.word 2\n.globl b\nb:\n.word 3\n.word 4\n")
            subprocess.run([CROSS_AS, "-EL", "-o", o, s], check=True)
            self.assertEqual(permute.function_words(o, "a"), ["00000001", "00000002"])
            self.assertEqual(permute.function_words(o, "b"), ["00000003", "00000004"])
            self.assertEqual(len(permute.function_words(o)), 4)


if __name__ == "__main__":
    unittest.main()
