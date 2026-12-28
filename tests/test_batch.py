#!/usr/bin/env python3
"""Checks of tools/batch.py that need no build:  python3 tools/tests/test_batch.py"""
import os
import sys
import tempfile
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import batch  # noqa: E402


class WorkflowDoc(unittest.TestCase):
    def make(self, root, *parts):
        path = os.path.join(root, *parts, "docs", "workflow.md")
        os.makedirs(os.path.dirname(path))
        open(path, "w").write("x\n")
        return path

    def test_tools_docs_first(self):
        with tempfile.TemporaryDirectory() as d:
            tools = os.path.join(d, "tools")
            mine = self.make(d, "tools")
            self.make(d)
            self.assertEqual(batch.workflow_doc(tools, d), mine)

    def test_game_docs_when_tools_have_none(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "tools"))
            game = self.make(d)
            self.assertEqual(batch.workflow_doc(os.path.join(d, "tools"), d), game)

    def test_neither(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(batch.workflow_doc(d, d))


class ReleaseInputs(unittest.TestCase):
    def test_nested_stubs(self):
        self.assertEqual(batch.stub_folder("asm/ref/boot/nonmatchings/family/title", "title"),
                         "family/title")
        self.assertEqual(batch.stub_folder("asm/alt/boot/nonmatchings/../title", "title"), "title")

    def test_alternate_source_and_load(self):
        from pathlib import Path
        from unittest.mock import patch
        import project, trycc, objdiff_report
        with tempfile.TemporaryDirectory() as root:
            game = project.Project({"programs": {"boot": {"load": 0x100, "text": [0x100, 0x200]}},
                "releases": [{"tag": "base", "boot": "A"}, {"tag": "alt", "boot": "B",
                    "loads": {"boot": 0x200}, "text": {"boot": [0x210, 0x220]},
                    "sources": {"boot": ["src/family/title.c"]}}]}, "example", root)
            folder = Path(root) / "config/alt"
            folder.mkdir(parents=True)
            (folder / "boot.yaml").write_text("  - [0x0, .rodata, family/title]\n"
                                               "  - [0x10, c, family/title]\n")
            (Path(root) / "Makefile").write_text(
                "$(BUILD)/src/title.c.o: ASSEMBLER := gas\n"
                "$(BUILD)/src/family/title.c.o: SDATA_G := 8\n")
            disc = Path(root) / "disc/alt"
            disc.mkdir(parents=True)
            (disc / "boot.text").write_bytes(bytes(range(32)))
            with patch.multiple(batch, P=game, REPO=root), patch.multiple(trycc, P=game, REPO=root), \
                    patch.multiple(objdiff_report, P=game, REPO=root):
                self.assertEqual(batch.owned_slices("boot", "alt"), {"title": [(0x200, 0x210)]})
                self.assertEqual(batch.unit_at("boot", 0x210, "alt"), "title")
                self.assertEqual(trycc.default_g("boot", 0x210, "alt"), 8)
                self.assertEqual(trycc.retail_bytes("boot", "alt", 0x210, 4), bytes(range(16, 20)))
                self.assertEqual(batch.unit_assembler("boot", "title", "base"), "gas")
                self.assertEqual(batch.unit_assembler("boot", "title", "alt"), "maspsx")
                sources = game.region_sources("boot", "alt")
                row, = objdiff_report.unit_files("build/alt", sources, "boot")
                self.assertEqual(row[2], "build/alt/src/family/title.c.o")
                self.assertTrue(row[3].endswith(".masm"))


class GpUnits(unittest.TestCase):
    """-G per unit from a game's Makefile, with another game's programs."""

    def test_values_and_g0_list(self):
        import project
        from unittest import mock
        other = project.load(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                          "fixtures", "other.toml"))
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "src", "ov1"))
            for u in ("b", "c", "d"):
                open(os.path.join(root, "src", "ov1", u + ".c"), "w").close()
            with open(os.path.join(root, "Makefile"), "w") as f:
                f.write("$(BUILD)/src/a.c.o: SDATA_G := 4\n"
                        "$(BUILD)/src/z.c.o: SDATA_G := 0\n"
                        "OV1_G0 := b \\\n  d\n"
                        "$(patsubst %.c,$(BUILD)/%.c.o,$(filter-out $(OV1_G0:%=src/ov1/%.c),"
                        "$(wildcard src/ov1/*.c))): SDATA_G := 8\n")
            with mock.patch.multiple(batch, REPO=root, P=other):
                self.assertEqual(batch.gp_units(), {"boot/a": 4, "ov1/c": 8})


class UnitSettings(unittest.TestCase):
    """A unit's compiler and assembler from a game's Makefile."""

    def test_compiler_and_assembler_lines(self):
        import project
        from unittest import mock
        other = project.load(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                          "fixtures", "other.toml"))
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "Makefile"), "w") as f:
                f.write("COMPILER ?= gcc-2.8.1-psx\n"
                        "BOOT_SDK := libetc \\\n  libcd\n"
                        "OV1_SDK := libgpu\n"
                        "SDK_OBJS := $(BOOT_SDK:%=$(BUILD)/src/%.c.o) "
                        "$(OV1_SDK:%=$(BUILD)/src/ov1/%.c.o)\n"
                        "$(SDK_OBJS): COMPILER := gcc-2.7.2-psx\n"
                        "$(SDK_OBJS): ASSEMBLER := gas\n"
                        "# $(BUILD)/src/no.c.o: COMPILER := gcc-2.6.3-psx\n"
                        "$(BUILD)/src/one.c.o: COMPILER := gcc-2.6.3-psx\n")
            with mock.patch.multiple(batch, REPO=root, P=other):
                self.assertEqual(batch.unit_settings("COMPILER"),
                                 {"boot/libetc": "gcc-2.7.2-psx", "boot/libcd": "gcc-2.7.2-psx",
                                  "ov1/libgpu": "gcc-2.7.2-psx", "boot/one": "gcc-2.6.3-psx"})
                self.assertEqual(batch.unit_compiler("ov1", "libgpu"), "gcc-2.7.2-psx")
                self.assertEqual(batch.unit_compiler("ov1", "game"), other.compiler)
                self.assertEqual(batch.unit_assembler("boot", "libcd"), "gas")
                self.assertEqual(batch.unit_assembler("boot", "one"), "maspsx")

    def test_no_makefile(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.object(batch, "REPO", root):
                self.assertEqual(batch.unit_settings("COMPILER"), {})


def listing(off, addr, word, text):
    """A line of splat's assembly listing, as `/* offset address word */ text`."""
    return "/* %X %08X %08X */  %s" % (off, addr, word, text)


class ListedFunctions(unittest.TestCase):
    """What batch.py lists, marks and leaves out, on a made-up game."""

    FUNCS = {   # name: (head before .section .text, instructions)
        "plain": ("", "addiu $sp, $sp, -8"),
        "strs": ('dlabel D_80018100\n    /* 0 80018100 */ .asciz "hi"\nenddlabel D_80018100\n',
                 "lui $a0, %hi(D_80018100)"),
        "floats": ("dlabel D_80018104\n    " + listing(4, 0x80018104, 0, ".word 0x3F800000")
                   + "\nenddlabel D_80018104\n", "lui $a0, %hi(D_80018104)"),
        "named": ("", "lui $a0, %hi(D_80018200)"),
        "table": ("", "lui $v0, %hi(jtbl_80018300)"),
        "held": ("", "jr $ra"),
        "held2": ("", "jr $ra"),
    }

    def run_batch(self, *argv):
        import contextlib
        import io
        from unittest import mock
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "config", "usa"))
            os.makedirs(os.path.join(root, "drafts"))
            os.makedirs(os.path.join(root, "src", "dat00"))
            open(os.path.join(root, "Makefile"), "w").close()
            with open(os.path.join(root, "config", "usa", batch.P.program("dat00").yaml), "w") as f:
                f.write("    subsegments:\n      - [0x0, rodata]\n")
            with open(os.path.join(root, "drafts", "parked.txt"), "w") as f:
                f.write("# header\ndat00 u held  a note\nheld2 dat00: the other form of a row\n")
            stubs = ""
            for n, (head, ins) in self.FUNCS.items():
                d = os.path.join(root, "asm", "usa", "dat00", "nonmatchings", "u")
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, n + ".s"), "w") as f:
                    f.write((".section .rodata\n" + head if head else "")
                            + f".section .text\nnonmatching {n}, 0x8\n\nglabel {n}\n"
                            f"    {listing(0, 0x8001C000, 0, ins)}\n    {listing(4, 0x8001C004, 0, 'nop')}\n")
                stubs += f'INCLUDE_ASM("asm/usa/dat00/nonmatchings/u", {n});\n'
            with open(os.path.join(root, "src", "dat00", "u.c"), "w") as f:
                f.write(stubs)
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(batch, "REPO", root), mock.patch.object(sys, "argv", ["batch.py", "dat00"] + list(argv)), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    batch.main()
                except SystemExit:
                    pass
            return {l.split()[1]: (l.split()[-1] if "calls=" not in l.split()[-1] else "")
                    for l in out.getvalue().splitlines()}, err.getvalue()

    def test_marks_and_left_out(self):
        rows, err = self.run_batch("-n", "50")
        self.assertEqual(rows, {"plain": "", "strs": "own-strings", "floats": "own-rodata",
                                "named": "rodata-by-name"})
        self.assertIn("left out 1 that need a rodata cut", err)

    def test_all_and_parked(self):
        rows, err = self.run_batch("-n", "50", "--all", "--parked")
        self.assertEqual(rows["table"], "needs-jtbl")
        self.assertEqual((rows["held"], rows["held2"]), ("parked", "parked"))
        self.assertNotIn("rodata cut", err)

    def test_parked_row_forms(self):
        self.assertEqual(batch.parked_row("dat00 3F24 func_1 words differ\n"),
                         ("dat00", "func_1", "words differ"))
        self.assertEqual(batch.parked_row("func_2 dat00: 30 words: registers\n"),
                         ("dat00", "func_2", "30 words: registers"))
        self.assertIsNone(batch.parked_row("# Drafts: <function> <program>: x\n"))
        self.assertIsNone(batch.parked_row("\n"))


class UnitAt(unittest.TestCase):
    """The unit that holds an address, from the split config, and its -G."""

    def test_unit_at_and_g(self):
        from unittest import mock
        P = batch.P
        prog = P.programs["dat00"]
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "config", "usa"))
            t0 = prog.text[0] - prog.load
            with open(os.path.join(root, "config", "usa", prog.yaml), "w") as f:
                f.write("    subsegments:\n"
                        "      - [0x0, rodata]\n"
                        f"      - [0x{t0:X}, c, first]\n"
                        f"      - [0x{t0 + 0x100:X}, asm, lib]       # a library object\n"
                        f"      - [0x{t0 + 0x200:X}, c, second]\n"
                        f"      - [0x{t0 + 0x300:X}, .rodata, second]\n")
            with open(os.path.join(root, "Makefile"), "w") as f:
                f.write("$(BUILD)/src/dat00/second.c.o: SDATA_G := 8\n")
            with mock.patch.multiple(batch, REPO=root):
                self.assertEqual(batch.unit_at("dat00", prog.text[0]), "first")
                self.assertEqual(batch.unit_at("dat00", prog.text[0] + 0x104), "lib")
                self.assertEqual(batch.unit_at("dat00", prog.text[0] + 0x2FC), "second")
                self.assertIsNone(batch.unit_at("dat00", prog.load))
                self.assertIsNone(batch.unit_at("dat00", prog.text[1]))
                self.assertIsNone(batch.unit_at("dat00", prog.text[0], "jpn"))
                self.assertEqual(batch.unit_g("dat00", "second"), 8)
                self.assertEqual(batch.unit_g("dat00", "first"), 0)


if __name__ == "__main__":
    unittest.main()
