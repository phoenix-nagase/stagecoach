#!/usr/bin/env python3
"""Checks of tools/get_toolchain.sh's choice of build script and of the build
scripts' syntax; nothing is built and nothing is downloaded."""
import os
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = ("gcc-2.7.x-macos.sh", "gcc-2.9x-psx-macos.sh", "binutils-old-macos.sh",
           "gcc-2.6.3-psx-macos.sh", "gcc-2.8.0-psx-macos.sh")


def dry(version, os_name):
    r = subprocess.run(["bash", os.path.join(ROOT, "get_toolchain.sh"), "--dry-run", version],
                       capture_output=True, text=True, env=dict(os.environ, GET_TOOLCHAIN_OS=os_name))
    return r.returncode, r.stdout.strip(), r.stderr.strip()


class BuildScripts(unittest.TestCase):
    def test_syntax(self):
        for name in SCRIPTS + ("../get_toolchain.sh",):
            r = subprocess.run(["bash", "-n", os.path.join(ROOT, "patches", name)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, (name, r.stderr))

    @unittest.skipUnless(shutil.which("shellcheck"), "no shellcheck")
    def test_shellcheck_errors(self):
        r = subprocess.run(["shellcheck", "-S", "error"] + [os.path.join(ROOT, "patches", n)
                                                            for n in SCRIPTS],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_no_game_in_the_scripts(self):
        for name in SCRIPTS:
            with open(os.path.join(ROOT, "patches", name)) as f:
                text = f.read()
            self.assertNotIn("/" + "Users/", text, name)
            self.assertNotIn("Ace Combat", text, name)

    def test_get_toolchain_picks_the_script(self):
        self.assertEqual(dry("2.7.2.1", "Darwin")[:2],
                         (0, "would run: (in old-gcc) bash gcc-2.7.x-macos.sh 2.7.2.1 -> toolchain/gcc-2.7.2.1"))
        self.assertIn("gcc-2.9x-psx-macos.sh 2.95.2 ", dry("2.95.2-psx", "Darwin")[1])
        self.assertIn("gcc-2.9x-psx-macos.sh 2.91.66 ", dry("2.91.66-psx", "Darwin")[1])
        self.assertIn("gcc-2.8.1-psx-macos.sh  ->", dry("2.8.1-psx", "Darwin")[1])
        self.assertIn("make VERSION=2.95.2-psx", dry("2.95.2-psx", "Linux")[1])
        self.assertEqual(dry("binutils-2.9.1", "Darwin")[:2],
                         (0, "would run: bash patches/binutils-old-macos.sh 2.9.1 (OUTDIR toolchain/binutils-2.9.1)"))
        code, _, err = dry("binutils-2.9.1", "Linux")
        self.assertEqual(code, 0)       # a dry run says what it would do; the build refuses on Linux


if __name__ == "__main__":
    unittest.main()
