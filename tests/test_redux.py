"""Synthetic probes, no emulator or game required."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import redux


class ReduxTests(unittest.TestCase):
    def test_override(self):
        with patch.dict(os.environ, PCSX_REDUX=sys.executable):
            self.assertEqual(redux.find_redux(), sys.executable)

    @patch("redux.subprocess.run")
    def test_require_breakpoint_and_clean_exit(self, run):
        result = run.return_value
        result.returncode = 0
        result.stdout = b"loaded"
        with self.assertRaises(SystemExit):
            redux.probe("redux", Path("program"), 0x80012000, 5)
        result.stdout = b"Stagecoach reached 0x80012000 \n"
        redux.probe("redux", Path("program"), 0x80012000, 5)
        opts = run.call_args.kwargs
        self.assertEqual(opts["cwd"], opts["env"]["HOME"])
        self.assertEqual(opts["timeout"], 5)
        self.assertIn("-interpreter", run.call_args.args[0])
        self.assertIn("-loadexe", run.call_args.args[0])
        redux.probe("redux", Path("disc.bin"), 0x80012000, 5, disc=True)
        self.assertIn("-iso", run.call_args.args[0])
        self.assertNotIn("-loadexe", run.call_args.args[0])
        result.returncode = 1
        with self.assertRaises(SystemExit):
            redux.probe("redux", Path("program"), 0x80012000, 5)


if __name__ == "__main__":
    unittest.main()
