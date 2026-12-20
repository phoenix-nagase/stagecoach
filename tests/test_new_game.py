#!/usr/bin/env python3
"""docs/new-game.md, followed by a test: the stand-in game
(examples/standin/) built into a disc image, a project made from its
skeleton (examples/standin/project/) in a temporary directory, then
extracted, split, built byte-identical, one function matched with trycc.py
and integrated, and `make progress` read. Also the pieces that need no
toolchain: the disc image writer and reader, and the executable bit of every
tool with a shebang.
python3 tools/tests/test_new_game.py"""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
STANDIN = os.path.join(TOOLS, "examples", "standin")
sys.path.insert(0, TOOLS)
import psxdisc  # noqa: E402
import psxexe  # noqa: E402

CANDIDATE = """#include "common.h"

typedef struct Unit {
    s16 x;
    s16 y;
    s32 hp;
} Unit;

void func_80010100(Unit *u, s32 dx, s32 dy)
{
    u->x += dx;
    u->y += dy;
    if (u->x < 0) {
        u->x = 0;
    }
    if (u->y < 0) {
        u->y = 0;
    }
}
"""


class Disc(unittest.TestCase):
    def test_round_trip(self):
        exe = psxexe.build({"pc": 0x80010034, "text_addr": 0x80010000, "text_size": 0x800},
                           psxexe.REGION_STRINGS["SLUS"]) + bytes(0x800)
        cnf = b"BOOT = cdrom:\\SLUS_999.99;1\r\nTCB = 4\r\n"
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "disc.iso")
            psxdisc.write_iso(path, "STANDIN", {"SYSTEM.CNF": cnf, "SLUS_999.99": exe,
                                                "DATA.BIN": b"x" * 5000}, "19990102")
            with psxdisc.Disc(path) as disc:
                info = disc.volume_info()
                files = {p.lstrip("/"): (lba, size) for p, lba, size in disc.files()}
                self.assertEqual(disc.read(*files["DATA.BIN"]), b"x" * 5000)
                cnf = disc.read(*files["SYSTEM.CNF"])
                head = disc.read(*files["SLUS_999.99"])
            self.assertEqual(info["volume_id"], "STANDIN")
            self.assertEqual(info["created"][:8], "19990102")
            self.assertEqual(sorted(files), ["DATA.BIN", "SLUS_999.99", "SYSTEM.CNF"])
            self.assertEqual(psxdisc.boot_name(cnf), "SLUS_999.99")
            self.assertEqual(psxexe.parse(head)["pc"], 0x80010034)


class Executable(unittest.TestCase):
    def test_tools_with_a_shebang_run(self):
        """docs say `tools/<tool> ...`: every tool with a shebang is executable."""
        missing = []
        for f in sorted(os.listdir(TOOLS)):
            path = os.path.join(TOOLS, f)
            if f.endswith((".py", ".sh")) and os.path.isfile(path):
                with open(path, "rb") as fh:
                    if fh.read(2) == b"#!" and not os.access(path, os.X_OK):
                        missing.append(f)
        self.assertEqual(missing, [])

    def test_help_works_without_a_build(self):
        env = dict(os.environ, STAGECOACH_PROJECT=os.path.join(HERE, "fixtures", "stagecoach.toml"),
                   TOOLS_VENV_REEXEC="1")
        for directory in (Path(TOOLS), Path(TOOLS, "analysis")):
            for script in sorted(directory.iterdir()):
                if script.suffix not in (".py", ".sh") or not script.read_bytes().startswith(b"#!"):
                    continue
                with self.subTest(script=script.name):
                    self.assertTrue(os.access(script, os.X_OK))
                    cmd = [str(script), "--help"]
                    if script.suffix == ".py":
                        cmd.insert(0, sys.executable)
                    result = subprocess.run(cmd, env=env, text=True, capture_output=True,
                                            stdin=subprocess.DEVNULL, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue(result.stdout.strip())


def toolchain_missing():
    need = [os.path.join(TOOLS, "toolchain", "gcc-2.7.2-psx", "cc1"),
            os.path.join(TOOLS, "maspsx", "maspsx.py")]
    if not all(os.path.exists(p) for p in need):
        return "no toolchain (tools/get_toolchain.sh)"
    if not shutil.which("mipsel-linux-gnu-as") or not shutil.which("make"):
        return "no mipsel-linux-gnu binutils or make"
    if sys.version_info < (3, 11) or not importlib.util.find_spec("splat"):
        return "run under the game repository's .venv (splat, Python 3.11 or later)"
    return None


@unittest.skipIf(toolchain_missing(), toolchain_missing() or "")
class NewGame(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="stagecoach-newgame-")
        cls.env = {k: v for k, v in os.environ.items()
                   if k not in ("STAGECOACH_PROJECT", "TOOLS_VENV_REEXEC", "MASPSX_DIR")}
        out = os.path.join(cls.tmp, "standin")
        cls.run_ok(["make", "-s", "-C", STANDIN, f"OUT={out}", f"PYTHON={sys.executable}"])
        cls.iso = os.path.join(out, "standin.iso")
        cls.game = os.path.join(cls.tmp, "game")
        shutil.copytree(os.path.join(STANDIN, "project"), cls.game)
        os.symlink(TOOLS, os.path.join(cls.game, "tools"))
        os.symlink(sys.prefix, os.path.join(cls.game, ".venv"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def run_ok(cls, cmd, cwd=None):
        r = subprocess.run(cmd, cwd=cwd, env=cls.env, capture_output=True, text=True)
        if r.returncode:
            raise AssertionError(f"{' '.join(cmd)}: {r.returncode}\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
        return r.stdout

    def tool(self, *args):
        return self.run_ok(list(args), cwd=self.game)

    def test_dry_run(self):
        listing = self.run_ok([sys.executable, os.path.join(TOOLS, "psxdisc.py"), self.iso])
        self.assertIn("volume id  STANDIN", listing)
        self.assertIn("boot file  SLUS_999.99", listing)
        self.assertIn("entry      0x80010044", listing)
        self.tool("make", "setup", f"DISC={self.iso}")
        self.tool("make", "split")
        with open(os.path.join(self.game, "src", "game.c")) as f:
            self.assertIn('INCLUDE_ASM("asm/usa/main/nonmatchings/game", func_80010100);', f.read())
        self.assertIn("rebuilds byte-identical", self.tool("make"))
        os.makedirs(os.path.join(self.game, "drafts"))
        with open(os.path.join(self.game, "drafts", "func_80010100.c"), "w") as f:
            f.write(CANDIDATE)
        target = self.tool("tools/showfn.sh", "--args", "-p", "main", "func_80010100").split()
        self.assertEqual(target, ["0x80010100", "0x44", "-p", "main"])
        candidate = "drafts/func_80010100.c"
        self.assertIn("MATCH", self.tool("tools/trycc.py", candidate, *target))
        diff = self.tool("tools/asmdiff.py", candidate, *target, "--diff")
        self.assertIn("summary: 0 word(s) differing", diff)
        self.assertIn("retail 17, built 17", diff)
        self.assertIn("integrated 1 of 1", self.tool("tools/integrate.py",
                                                     "drafts/func_80010100.c"))
        self.assertIn("rebuilds byte-identical", self.tool("make"))
        progress = self.tool("make", "progress")
        self.assertRegex(progress, r"functions\s+1 / 9")
        self.tool("tools/tags.py", "--lint")
        self.tool("tools/stubs.py")
        self.assertIn("rebuilds byte-identical", self.tool("tools/allregions.sh", "--no-map"))


if __name__ == "__main__":
    unittest.main()
