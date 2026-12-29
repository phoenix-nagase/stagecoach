"""Exercise the statuses consumed by agents and build scripts."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1]
PROJECT = TOOLS / "tests/fixtures/stagecoach.toml"
sys.path.insert(0, str(TOOLS))
with patch.dict(os.environ, STAGECOACH_PROJECT=str(PROJECT)):
    import autodraft
    import mkexe
    import psxexe
    import progress
    import stale
    import trycc
    import verify


class Verdicts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.disc = self.root / "disc/usa"
        self.build = self.root / "build/usa"
        self.disc.mkdir(parents=True)
        self.build.mkdir(parents=True)

    def test_verify_counts_tail_and_excludes_equal_bytes_and_header(self):
        (self.disc / "manifest.json").write_text(json.dumps({
            "boot": "boot", "exe": {"text_addr": 0x80010000}}))
        for name, header in (("main.text", b""), ("boot", bytes(2048))):
            (self.disc / name).write_bytes(header + b"abcde")
            (self.build / name).write_bytes(header + b"axcz")
        out = io.StringIO()
        with patch.object(verify, "REPO", str(self.root)), contextlib.redirect_stdout(out), \
             patch.object(sys, "argv", ["verify.py", "--verbose"]):
            self.assertEqual(verify.main(), 1)
        self.assertEqual(out.getvalue().count("3 differing in 1 cluster"), 2)
        self.assertEqual(out.getvalue().count("vram 0x80010001"), 2)
        self.assertEqual(verify.clusters(b"a", b"abc"), ([(1, 2)], 2))

    def test_verify_requires_all_programs_only_when_requested(self):
        (self.disc / "manifest.json").write_text(json.dumps({
            "boot": "boot", "exe": {"text_addr": 0x80010000}}))
        for folder in (self.disc, self.build):
            for name in ("boot", "main.text"):
                (folder / name).write_bytes(bytes(2048))
        with patch.object(verify, "REPO", str(self.root)), contextlib.redirect_stdout(io.StringIO()):
            with patch.object(sys, "argv", ["verify.py", "usa"]):
                self.assertEqual(verify.main(), 0)
            with patch.object(sys, "argv", ["verify.py", "usa", "--require-all"]):
                with self.assertRaisesRegex(SystemExit, "incomplete extraction for dat00"):
                    verify.main()
            (self.disc / "dat00.text").touch()
            with patch.object(sys, "argv", ["verify.py", "usa"]):
                with self.assertRaisesRegex(SystemExit, "incomplete extraction for dat00"):
                    verify.main()

    def test_executable_bss_is_independent_of_sector_padding(self):
        image, exe = self.build / "image", self.build / "out.exe"
        image.write_bytes(b"abc")
        args = [str(image), str(exe), "--entry", "0x80010000", "--addr", "0x80010000",
                "--region", "SLUS"]
        with contextlib.redirect_stdout(io.StringIO()):
            mkexe.main(args)
            original = exe.read_bytes()
            mkexe.main(args + ["--bss-addr", "0x80010004", "--bss-size", "4096"])
        data = exe.read_bytes()
        self.assertEqual(original[0x28:0x30], bytes(8))
        self.assertEqual(data[0x28:0x30], bytes.fromhex("04000180 00100000"))
        self.assertEqual(original[:0x28] + original[0x30:], data[:0x28] + data[0x30:])
        self.assertEqual(len(data), 2 * psxexe.HEADER_SIZE)
        for bad in (["--bss-size", "8"], ["--bss-addr", "0"],
                    ["--bss-addr", "0", "--bss-size", "-1"],
                    ["--bss-addr", "0xffffffff", "--bss-size", "2"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                mkexe.main(args + bad)

    def test_probe_local_section_relocations(self):
        sections = [{"name": name} for name in ("", ".text", ".sbss")]
        symbols = [(".sbss", 0, trycc.STB_LOCAL, trycc.STT_SECTION, 2),
                   ("local", 4, trycc.STB_LOCAL, 1, 2)]
        obj = (sections, symbols, [(0, 7, 0), (4, 7, 1)])
        want = bytes.fromhex("10000000 14000000")

        def probe(bases=None):
            return trycc.check_relocs("test.o", want, bytes(8), 0x80010000, "main", {},
                                      section_bases=bases)

        with patch.object(trycc, "read_elf", return_value=obj), patch.object(trycc, "gp_value", return_value=0x80020000):
            self.assertEqual(probe()[0][1], "unchecked")
            bases = dict([trycc.section_base(".sbss=0x80020010")])
            self.assertEqual([v[1] for v in probe(bases).values()], ["ok", "ok"])
            self.assertEqual(probe({".sbss": 0x80020020})[0][1], "wrong")
            self.assertEqual(probe({".sbss": 0x80030010})[0][1], "wrong")
            with self.assertRaisesRegex(SystemExit, "exactly one"):
                probe({".missing": 0})

    def test_retail_range(self):
        (self.disc / "main.text").write_bytes(b"AAAABBBBCCCC")
        base = trycc.PROGRAMS["main"]
        with patch.object(trycc, "REPO", str(self.root)):
            self.assertEqual(trycc.retail_bytes("main", "usa", base + 4, 4), b"BBBB")
            for offset, size in [(-8, 4), (1, 4), (0, 0), (0, 3), (8, 8)]:
                with self.assertRaises(SystemExit):
                    trycc.retail_bytes("main", "usa", base + offset, size)

    def test_stale_validates_all_releases_before_removing_files(self):
        elf = self.build / "main.elf"
        elf.touch()
        with patch.object(stale, "REPO", str(self.root)), patch.dict(os.environ, STAGECOACH_PROJECT=str(PROJECT)), \
             contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            stale.main(["usa", ".."])
        self.assertTrue(elf.exists())

    def test_autodraft_keeps_unchecked_separate_and_passes_region(self):
        args = Namespace(min=4, max=16, limit=0, region="eur", apply=False)
        out = io.StringIO()
        with patch.object(autodraft, "unconverted", return_value=[(8, "f", "u", 0x80010000, "f.s")]), \
             patch.object(autodraft, "draft", return_value="void f(void) {}"), \
             patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                 [], 0, "MATCH except 1 relocated word(s) left unchecked")) as run, \
             contextlib.redirect_stdout(out):
            autodraft.run(args, "ctx")
        self.assertEqual(run.call_args.args[0][-4:], ["-p", "main", "--region", "eur"])
        self.assertIn("0 exact, 1 with unchecked", out.getvalue())

    def test_brief_progress_lists_every_program_once(self):
        for name in ("main", "dat00"):
            (self.build / (name + ".elf")).touch()
        out = io.StringIO()
        with patch.object(progress, "REPO", str(self.root)), patch.object(sys, "argv", ["progress", "--brief", "--list"]), \
             patch.object(progress, "symbol_lines", side_effect=[
                 ["1: 801CB610 8 FUNC GLOBAL DEFAULT 1 f"],
                 ["1: 80020000 8 FUNC GLOBAL DEFAULT 1 g"]]) as read, \
             patch.object(progress, "converted", return_value={"f", "g"}), \
             patch.object(progress, "raw_offsets", side_effect=AssertionError), contextlib.redirect_stdout(out):
            progress.main()
        self.assertIn("dat00/g", out.getvalue())
        self.assertEqual(read.call_count, 2)

    def test_build_wrappers_propagate_failures(self):
        tools = self.root / "tools"
        tools.mkdir()
        for script in ("allregions.sh", "datacheck.sh"):
            shutil.copy(TOOLS / script, tools)
        bin_dir = self.root / ".venv/bin"
        bin_dir.mkdir(parents=True)
        python = bin_dir / "python"
        python.write_text("""#!/bin/sh
echo "$1" >> calls
case "$1" in
    tools/project.py) echo usa;;
    tools/decls.py) exit 1;;
    tools/objdiff_report.py) echo '{"categories": []}';;
    -m) echo OK;;
esac
""")
        python.chmod(0o755)
        make = bin_dir / "make"
        make.write_text("#!/bin/sh\\necho 'rebuilds byte-identical'\\nexit 2\\n")
        make.chmod(0o755)
        for script in ("allregions.sh", "datacheck.sh"):
            result = subprocess.run([tools / script], cwd=self.root, capture_output=True,
                                    env=dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ["PATH"]))
            self.assertEqual(result.returncode, 1, result)
        self.assertEqual((self.root / "calls").read_text().splitlines().count("-m"), 1)
