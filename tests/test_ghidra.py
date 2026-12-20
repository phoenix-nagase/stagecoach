"""Ghidra import and cache regressions without a Ghidra installation."""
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

    def test_export_names_preserve_case(self):
        for name in ("update.c", "Update@0x80010200.c"):
            (self.root / name).touch()
        paths = ghidra.exported_paths(self.root)
        self.assertEqual(paths["update"].name, "update.c")
        self.assertEqual(paths["Update"].name, "Update@0x80010200.c")
        self.assertNotIn("UPDATE", paths)

    def test_cache_refresh_and_failed_import(self):
        self.elf.write_bytes(b"first")
        old = self.root / "build/ghidra/main"
        old.mkdir(parents=True)
        (old / "stale.c").touch()

        def headless(cmd, stdout, **kwargs):
            out = cmd[-1]
            out.mkdir()
            (out / "entry.c").write_text("complete")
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
            stamp = (out / ".source").read_text()
            run.side_effect = lambda *a, **kw: subprocess.CompletedProcess(a, 1)
            with self.assertRaises(SystemExit):
                ghidra.export("main", "usa", force=True)
            self.assertEqual((out / ".source").read_text(), stamp)
            self.assertEqual((out / "entry.c").read_text(), "complete")
