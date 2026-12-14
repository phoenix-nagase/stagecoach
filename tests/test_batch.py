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
