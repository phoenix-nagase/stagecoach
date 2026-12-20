"""Ghidra import and cache regressions, with an optional headless analysis."""
import contextlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
with patch.dict(os.environ, STAGECOACH_PROJECT=str(HERE / "fixtures/stagecoach.toml")):
    import ghidra


class Import(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, STAGECOACH_PROJECT=str(HERE / "fixtures/stagecoach.toml"))
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.elf = self.root / "build/usa/main.elf"
        self.elf.parent.mkdir(parents=True)
        repo = patch.object(ghidra, "REPO", str(self.root))
        repo.start()
        self.addCleanup(repo.stop)

    @unittest.skipUnless(all(shutil.which("mipsel-linux-gnu-" + name)
                             for name in ("as", "ld", "objcopy", "readelf")),
                         "needs MIPS binutils")
    def test_analysis_copy_preserves_code_globals_and_data_islands(self):
        obj = self.root / "test.o"
        subprocess.run(["mipsel-linux-gnu-as", "-EL", "-o", obj], check=True,
                       text=True, input="""
.text
.globl entry
.type entry, @function
gcc2_compiled.:
__gnu_compiled_c:
main_TEXT_START:
entry:
.type entry.NON_MATCHING, @object
entry.NON_MATCHING:
    nop
.type island, @function
island:
.type island.NON_MATCHING, @object
island.NON_MATCHING:
    .word 12
.data
.type table, @object
table:
.type table.NON_MATCHING, @object
table.NON_MATCHING:
    .word 42
""")
        subprocess.run(["mipsel-linux-gnu-ld", "-EL", "-e", "entry", "-o", self.elf, obj],
                       check=True)
        original = self.elf.read_bytes()
        (self.root / "drafts").mkdir()
        (self.root / "drafts/parked.txt").write_text(
            "main unit island embedded words [asm:data]\ndat00 unit entry data [asm:data]\n")
        with self.assertRaises(ValueError):
            ghidra.analysis_elf(self.elf, self.elf.parent, set())
        clean, names = ghidra.analysis_elf(self.elf, self.root, ghidra.data_islands("main"))
        self.assertEqual(names, {"entry"})
        self.assertEqual(original, self.elf.read_bytes())

        def symbols(path):
            listing = subprocess.check_output(["mipsel-linux-gnu-readelf", "-sW", path], text=True)
            return {row.split()[-1] for row in listing.splitlines() if len(row.split()) == 8}
        self.assertEqual(symbols(self.elf) - symbols(clean),
                         {"entry.NON_MATCHING", "island", "gcc2_compiled.", "__gnu_compiled_c", "main_TEXT_START"})
        self.assertTrue({"entry", "island.NON_MATCHING", "table", "table.NON_MATCHING"} <= symbols(clean))
        for path in (self.elf, clean):
            subprocess.run(["mipsel-linux-gnu-objcopy", "-O", "binary", path, path.with_suffix(".bin")],
                           check=True)
        self.assertEqual(self.elf.with_suffix(".bin").read_bytes(), clean.with_suffix(".bin").read_bytes())

    @unittest.skipUnless(os.environ.get("STAGECOACH_TEST_GHIDRA") == "1",
                         "set STAGECOACH_TEST_GHIDRA=1 for a real Ghidra run")
    def test_headless_unmatched_function_and_regional_gp(self):
        (self.root / "tools").symlink_to(HERE.parent, target_is_directory=True)
        config = self.root / "config/eur"
        config.mkdir(parents=True)
        (config / "gp.ld").write_text("_gp = 0x80015570;\n")
        elf = self.root / "build/eur/main.elf"
        elf.parent.mkdir()
        obj = self.root / "test.o"
        subprocess.run(["mipsel-linux-gnu-as", "-EL", "-o", obj], check=True,
                       text=True, input="""
.text
.set noreorder
.globl entry
.type entry, @function
entry:
.type entry.NON_MATCHING, @object
entry.NON_MATCHING:
    jr $ra
    addiu $v0,$a0,3
.size entry,.-entry
""")
        subprocess.run(["mipsel-linux-gnu-ld", "-EL", "-Ttext", "0x801CB60C",
                        "-e", "entry", "-o", elf, obj], check=True)
        cmd = [sys.executable, "tools/ghidra.py", "main", "entry", "--region", "eur"]
        result = subprocess.run(cmd, cwd=self.root, text=True, capture_output=True, timeout=180)
        log = self.root / "build/ghidra/main.log"
        self.assertEqual(result.returncode, 0, result.stderr +
                         (log.read_text(errors="replace")[-3000:] if log.exists() else ""))
        self.assertIn("initialized gp 0x80015570", log.read_text(errors="replace"))
        self.assertIn("1/1 named ELF functions exported", result.stderr)
        self.assertIn("entry(", result.stdout)
        self.assertEqual(result.stdout, (log.parent / "main/entry.c").read_text())

    def test_export_names_preserve_case(self):
        for name in ("update.c", "Update@0x80010200.c"):
            (self.root / name).touch()
        paths = ghidra.exported_paths(self.root)
        self.assertEqual(paths["update"].name, "update.c")
        self.assertEqual(paths["Update"].name, "Update@0x80010200.c")
        self.assertNotIn("UPDATE", paths)

    def test_protos_use_boot_header_and_pointer_return(self):
        (self.root / "include").mkdir()
        (self.root / "include/functions.h").write_text("extern void lookup(void);\n")
        (self.root / "lookup.c").write_text("char *lookup(int index)\n{\n}\n")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ghidra.check_protos("main", self.root)
        self.assertIn("header void", out.getvalue())
        self.assertIn("header 0 parameters, Ghidra sees 1", out.getvalue())

    def test_explicit_installation_precedes_homebrew(self):
        with patch.dict(os.environ, GHIDRA_HOME=str(self.root)), patch.object(os.path, "exists", return_value=True):
            self.assertEqual(ghidra.find_headless(), str(self.root / "support/analyzeHeadless"))

    def test_duplicate_local_names_are_addressable(self):
        for name in ("tick.c", "tick@0x80010200.c"):
            (self.root / name).touch()
        self.assertEqual(set(ghidra.exported_paths(self.root)), {"tick", "tick@0x80010200"})

    def test_cache_refresh_and_failed_import(self):
        self.elf.write_bytes(b"first")
        old = self.root / "build/ghidra/main"
        old.mkdir(parents=True)
        (old / "stale.c").touch()

        def headless(cmd, stdout, **kwargs):
            out = cmd[-1]
            out.mkdir()
            (out / "entry.c").write_text("complete")
            stdout.write(f"initialized gp 0x{cmd[cmd.index('-postScript') - 1]}\n")
            stdout.write("exported 1 functions, 0 failed\n")
            return subprocess.CompletedProcess(cmd, 0)

        with patch.object(ghidra, "find_headless", return_value="headless"), \
             patch.object(ghidra, "analysis_elf", return_value=(self.elf, {"entry", "missing"})), \
             patch.object(subprocess, "run", side_effect=headless) as run, \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            out = ghidra.export("main", "usa")
            self.assertFalse((out / "stale.c").exists())
            self.assertEqual((out / "missing.txt").read_text(), "missing\n")
            ghidra.export("main", "usa")
            self.assertEqual(run.call_count, 1)
            self.elf.write_bytes(b"changed")
            ghidra.export("main", "usa")
            self.assertEqual(run.call_count, 2)
            other = self.root / "build/eur/main.elf"
            other.parent.mkdir()
            other.write_bytes(self.elf.read_bytes())
            ghidra.export("main", "eur")
            with patch.dict(ghidra.GP_VALUE, main=0):
                ghidra.export("main", "eur")
            self.assertEqual(run.call_count, 4)
            config = self.root / "config/eur"
            config.mkdir(parents=True)
            (config / "gp.ld").write_text("/* _gp = 0xdead; */\n_gp = 0x80015570;")
            ghidra.export("main", "eur")
            self.assertIn("80015570", run.call_args.args[0])
            (out / "entry.c").unlink()
            (out / "other.c").touch()
            ghidra.export("main", "eur")
            self.assertEqual(run.call_count, 6)
            stamp = (out / ".source").read_text()

            def no_gp(cmd, stdout, **kwargs):
                headless(cmd, io.StringIO())
                stdout.write("exported 1 functions, 0 failed\n")
                return subprocess.CompletedProcess(cmd, 0)
            run.side_effect = no_gp
            with self.assertRaises(SystemExit):
                ghidra.export("main", "usa", force=True)
            self.assertEqual((out / ".source").read_text(), stamp)
            run.side_effect = lambda *a, **kw: subprocess.CompletedProcess(a, 1)
            with self.assertRaises(SystemExit):
                ghidra.export("main", "usa", force=True)
            self.assertEqual((out / ".source").read_text(), stamp)
            self.assertEqual((out / "entry.c").read_text(), "complete")
