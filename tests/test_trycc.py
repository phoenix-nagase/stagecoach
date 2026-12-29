#!/usr/bin/env python3
"""Checks of the shared helpers in tools/trycc.py that need no build."""
import argparse
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import trycc  # noqa: E402


class Helpers(unittest.TestCase):
    def test_section_sizes(self):
        expected = dict(map(trycc.section_size, [".rodata=0x10", ".bss=32", ".data=0"]))
        sections = [dict(name=".rodata", size=16), dict(name=".bss", size=32)]
        trycc.check_sizes(sections, expected)
        sections[0]["size"] += 1
        with self.assertRaisesRegex(ValueError, r"expected 16 bytes, built 17"):
            trycc.check_sizes(sections, expected)
        with self.assertRaisesRegex(ValueError, r"built 0"):
            trycc.check_sizes([], {".rodata": 16})

    def test_invalid_section_sizes(self):
        for value in [".text=20", "data=4", ".bss", ".sdata=-1", ".data=0x100000000"]:
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                trycc.section_size(value)

    def test_context_lines(self):
        lines = [f"{k:4x}  same" for k in range(12)]
        lines[2] = "   2* a b"
        lines[9] = "   9* c d"
        out = trycc.context_lines(lines, lambda l: l[4:5] == "*", 1)
        self.assertEqual([l[:4].strip() for l in out], ["1", "2", "3", ".", "8", "9", "a"])

    def test_context_lines_nothing_marked(self):
        self.assertEqual(trycc.context_lines(["a", "b"], lambda l: False), [])

    def test_failure_message_names_signal_and_stderr(self):
        r = subprocess.CompletedProcess(["cc1"], -11, "", "x.c:3: In function `f':\nx.c:3: ")
        msg = trycc.failure_message(["cc1", "-quiet", "x"], r)
        self.assertIn("SIGSEGV", msg)
        self.assertIn("x.c:3: In function", msg)
        r = subprocess.CompletedProcess(["cc1"], 1, "", "")
        self.assertIn("exit status 1", trycc.failure_message(["cc1"], r))

    @unittest.skipUnless(shutil.which("clang"), "needs clang")
    def test_implicit_declaration_is_a_warning(self):
        with tempfile.TemporaryDirectory() as d:
            ok = os.path.join(d, "ok.c")
            open(ok, "w").write("int f(int a) { return g(a); }\n")
            err = io.StringIO()
            with redirect_stderr(err):
                trycc.host_check(ok)
            self.assertIn("implicit declaration", err.getvalue())
            self.assertIn("warning: implicit function declaration", err.getvalue())
            bad = os.path.join(d, "bad.c")
            open(bad, "w").write("int f(int a) { return nope + a; }\n")
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                trycc.host_check(bad)


class DefaultG(unittest.TestCase):
    """-G when not given: the -G of the unit that holds the address."""

    def test_unit_g_else_sdata_g(self):
        from unittest import mock
        import batch
        units = {("dat00", 0x80020000): "hud", ("dat00", 0x80030000): "libgpu"}
        at = lambda prog, addr, region=None: units.get((prog, addr))
        with mock.patch.object(batch, "unit_at", side_effect=at), \
                mock.patch.object(batch, "gp_units", return_value={"dat00/hud": 8}):
            self.assertEqual(trycc.default_g("dat00", 0x80020000), 8)
            self.assertEqual(trycc.default_g("dat00", 0x80030000), 0)
            # no unit holds it: the program's sdata_g
            self.assertEqual(trycc.default_g("dat00", 0x80040000),
                             trycc.P.program("dat00").sdata_g)

    def test_unit_compiler_and_assembler(self):
        from unittest import mock
        import batch
        units = {("dat00", 0x80030000): "libgpu"}
        at = lambda prog, addr, region=None: units.get((prog, addr))
        settings = {"COMPILER": {"dat00/libgpu": "gcc-2.6.3-psx"},
                    "ASSEMBLER": {"dat00/libgpu": "gas"}}
        with mock.patch.object(batch, "unit_at", side_effect=at), \
                mock.patch.object(batch, "unit_settings", side_effect=lambda k, **kw: settings.get(k)):
            self.assertEqual(trycc.default_compiler("dat00", 0x80030000), "gcc-2.6.3-psx")
            self.assertEqual(trycc.default_assembler("dat00", 0x80030000), "gas")
            # no unit holds it: the project's compiler, through maspsx
            self.assertEqual(trycc.default_compiler("dat00", 0x80040000), trycc.P.compiler)
            self.assertEqual(trycc.default_assembler("dat00", 0x80040000), "maspsx")

    def test_program_is_the_one_whose_image_holds_the_address(self):
        import dataclasses
        P = trycc.P
        self.assertEqual(trycc.program_at(0x80020000), "dat00")        # dat00's code
        self.assertEqual(trycc.program_at(0x801CC000), "main")         # main's code
        self.assertEqual(trycc.program_at(0x80160100), "dat01")        # dat01's read-only data
        self.assertEqual(trycc.program_at(0x80000100), P.default_program)  # nobody's
        # two overlays that load at one address: both hold it, -p decides
        a = dataclasses.replace(P.program("dat01"), name="ovl1", text=(0x80160CBC, 0x80168000))
        b = dataclasses.replace(P.program("dat01"), name="ovl2", text=(0x80161000, 0x8016F938))
        self.assertEqual(trycc.program_at(0x80160D00, [a, b]), "ovl1")
        with self.assertRaisesRegex(ValueError, "ovl1, ovl2.*-p"):
            trycc.program_at(0x80162000, [a, b])

    def test_compiler_is_the_project_files(self):
        self.assertEqual(trycc.TOOLCHAIN, trycc.P.toolchain())
        self.assertEqual(trycc.CPP_DEFINES, ["-D__GNUC__=2"])


class GasPrep(unittest.TestCase):
    """tools/gasprep.py: `move` as the period's `addu` and optional division checks."""

    def test_move_only(self):
        import gasprep
        src = ("f:\n\tmove\t$16,$4\n\tjal\tg\n\t.set\tnoreorder\n"
               "\tmove $2,$0\n\tmovn\t$2,$3,$4\n # move $1,$2\n")
        self.assertEqual(gasprep.prepare(src),
                         "f:\n\taddu\t$16,$4,$0\n\tjal\tg\n\t.set\tnoreorder\n"
                         "\taddu $2,$0,$0\n\tmovn\t$2,$3,$4\n # move $1,$2\n")

    def test_rdata_unchanged(self):
        import gasprep
        src = "\t.rdata\n\t.align 2\nx:\t.word 1\n"
        self.assertEqual(gasprep.prepare(src), src)


    def test_legacy_div_scope(self):
        import gasprep
        src = "div $2,$4,$5\n"
        other = ("div $0,$2,$3\ndiv $4,$5,10\ndivu $1,$4,$5\n"
                 "div $3,$4,$0\ndiv $2,$3\n#APP\nrem $4,$5,$6\n#NO_APP\n")
        flags = ["--binutils-2.8-div"]
        self.assertEqual(gasprep.prepare(src), src)
        self.assertEqual(gasprep.prepare(other, flags), other)
        result = gasprep.prepare(other + src, flags)
        self.assertIn("div $0,$4,$5", result)
        self.assertIn("mflo $2", result)

    @unittest.skipUnless(all(shutil.which("mipsel-linux-gnu-" + t)
                             for t in ("as", "objcopy")), "needs MIPS binutils")
    def test_binutils_28_division(self):
        import gasprep
        import struct
        src = ("lw $4,0($6)\ndiv $16,$4,$5\ndivu $8,$4,$5\n"
               "rem $9,$4,$5\nremu $2,$4,$5\naddu $3,$4,$5\naddu $4,$3,$5\n")
        # GNU as 2.8.1 -EL -mips1 -O2 -G0. Includes the load delay,
        # HI/LO hazard gaps and both signed overflow tests.
        signed = [0x0085001a, 0x14a00002, 0, 0x0007000d, 0x2401ffff,
                  0x14a10004, 0x3c018000, 0x14810002, 0, 0x0006000d]
        unsigned = [0x0085001b, 0x14a00002, 0, 0x0007000d]
        words = ([0x8cc40000, 0] + signed + [0x8012, 0, 0] + unsigned +
                 [0x4012, 0, 0] + signed + [0x4810, 0, 0] + unsigned +
                 [0x1010, 0x00851821, 0x00652021])
        with tempfile.TemporaryDirectory() as root:
            subprocess.run(["mipsel-linux-gnu-as", "-EL", "-march=r3000", "-O2",
                            "-G0", "-no-pad-sections", "-o", "test.o"],
                           input=gasprep.prepare(src, ["--binutils-2.8-div"]),
                           text=True, cwd=root, check=True)
            subprocess.run(["mipsel-linux-gnu-objcopy", "-j", ".text", "-O",
                            "binary", "test.o", "text"], cwd=root, check=True)
            with open(os.path.join(root, "text"), "rb") as f:
                self.assertEqual(f.read(), struct.pack("<%dI" % len(words), *words))

class GasFlags(unittest.TestCase):
    """What gas gets on a unit the Makefile assembles with gas itself: the
    Makefile's own GAS_CFLAGS, so no -no-pad-sections where it has none."""

    def test_probe_flags(self):
        import argparse
        parser = argparse.ArgumentParser()
        trycc.add_probe_flags(parser)
        args = parser.parse_args(["--march", "mips2", "--cc1-flag=-fschedule-insns2",
                                  "--cc1-flag=-fno-common"])
        self.assertEqual(trycc.cc1_cmd("cc1", 0, extra=args.cc1_flag)[-2:],
                         ["-fschedule-insns2", "-fno-common"])
        for command in (trycc.AS_CMD, ["as", "-G0"], ["as", "-march=mips1", "-O2"]):
            original = command.copy()
            result = trycc.assembler_cmd(command, args.march)
            self.assertEqual([x for x in result if x.startswith("-march=")], ["-march=mips2"])
            self.assertEqual(trycc.assembler_cmd(command, None), original)

    def test_unsplit_gas_probe(self):
        from unittest import mock
        with mock.patch.object(trycc, "unit_of", return_value="unsplit"), \
                mock.patch.object(type(trycc.P), "unit_source", return_value=None), \
                mock.patch.object(trycc, "gas_settings") as query:
            self.assertIsNone(trycc.probe_settings("main", 0, "test", "gas"))
            query.assert_not_called()

    def test_object_gas_settings(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as root, mock.patch.object(trycc, "REPO", root):
            with open(os.path.join(root, "Makefile"), "w") as f:
                f.write("""BUILD := build/$(REGION)
GAS_CFLAGS := -EL -O2 -G0
GASPREPFLAGS := --base
$(BUILD)/src/dat00/div.c.o: GAS_CFLAGS := $(filter-out -O2,$(GAS_CFLAGS)) -O1
$(BUILD)/src/dat00/div.c.o: GAS_CFLAGS += -no-pad-sections
$(BUILD)/src/dat00/div.c.o: GASPREPFLAGS += --$(REGION)
$(BUILD)/src/dat00/div.c.o: GAS_TEXT_ALIGN := 16
""")
            flags = trycc.gas_settings("dat00", "div", "test")
            self.assertEqual(flags, (["-EL", "-G0", "-O1", "-no-pad-sections"],
                                     ["--base", "--test"], "16"))
            self.assertEqual(trycc.gas_cmd(flags)[1:], flags[0])
            self.assertEqual(trycc.gas_settings("main", "div")[0], ["-EL", "-O2", "-G0"])
            self.assertIsNone(trycc.probe_settings("main", 0, "test", "maspsx"))
            with self.assertRaises(ValueError):
                trycc.gas_settings("main", "bad: target")
            with open(os.path.join(root, "Makefile"), "a") as f:
                f.write("$(error broken settings)\n")
            with self.assertRaises(SystemExit):
                trycc.gas_settings("main", "div")

    def test_the_makefiles_flags_else_none_to_pad_sections(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "Makefile"), "w") as f:
                f.write("GAS_CFLAGS = -EL -march=r3000 -mabi=32 -I. -Iinclude \\\n  -O2 -G0\n")
            with mock.patch.object(trycc, "REPO", root):
                cmd = trycc.gas_cmd()
            self.assertEqual(cmd, [trycc.CROSS + "as", "-EL", "-march=r3000", "-mabi=32", "-I.",
                                   "-Iinclude", "-O2", "-G0"])
            self.assertNotIn("-no-pad-sections", cmd)
            with mock.patch.object(trycc, "REPO", root + "/none"):
                cmd = trycc.gas_cmd()
        self.assertIn("-O2", cmd)
        self.assertNotIn("-O0", cmd)
        self.assertNotIn("-no-pad-sections", cmd)

    def test_make_var_expands_make_variables(self):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, "Makefile"), "w") as f:
                f.write("REGION ?= usa\nCHECK = cc -I$(REGION) $(EXTRA)\nEXTRA = -DX\n")
            self.assertEqual(trycc.project.make_var("CHECK", "fra", root), ["cc", "-Ifra", "-DX"])
            self.assertEqual(trycc.project.make_var("CHECK", None, root), ["cc", "-Iusa", "-DX"])
            self.assertIsNone(trycc.project.make_var("NOPE", None, root))


if __name__ == "__main__":
    unittest.main()
