"""All requests in these tests are local fakes."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch
from types import SimpleNamespace

os.environ["STAGECOACH_PROJECT"] = str(Path(__file__).resolve().parent / "fixtures/stagecoach.toml")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import llmloop
import looprun


def answer(cost=0.01):
    return {"usage": {"cost": cost}, "choices": [
        {"message": {"content": "int f(void) { return 1; }", "reasoning": "private"}}]}


class Run(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "work/a/80001000/r1.receipt"
        self.fn = dict(func="f", prog="a", addr=0x80001000, region="jpn1",
                       size=8, unit="u", G=0, asm_path="test.s")
        self.args = SimpleNamespace(model="fake", budget=.01, reserve_usd=.01,
                                    rounds=2, jobs=2, patience=0)

    def test_manifest_and_lock(self):
        with looprun.run(self.root, False, {"region": "jp"}):
            with self.assertRaises(BlockingIOError):
                with looprun.run(self.root, True, {"region": "jp"}):
                    self.fail()
        for resume, region in [(False, "jp"), (True, "us")]:
            with self.assertRaises(ValueError):
                with looprun.run(self.root, resume, {"region": region}):
                    self.fail()

    def test_conflicting_input_and_legacy_paths(self):
        self.assertEqual(looprun.batch([self.fn, self.fn]), [self.fn])
        with self.assertRaises(ValueError):
            looprun.batch([self.fn, dict(self.fn, func="other")])
        with self.assertRaises(ValueError):
            looprun.identity(dict(self.fn, prog="../a"))
        self.assertEqual(looprun.directory(self.fn), "")
        self.assertEqual(looprun.directory(dict(self.fn, layout=2)), "a/80001000")

    def test_parallel_reservations(self):
        spend = looprun.Spend(.03, .02)
        send = Mock(side_effect=answer)
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda i: spend.request(self.root / str(i), "", "", send), range(8)))
        self.assertEqual(send.call_count, 2)
        self.assertEqual(str(spend.total), "0.02")

    def test_missing_usage_or_connection_loss_blocks_resume(self):
        for send in (lambda: answer(None), Mock(side_effect=TimeoutError)):
            with self.assertRaises((RuntimeError, TimeoutError)):
                looprun.Spend(None).request(self.path, "", "", send)
            with self.assertRaisesRegex(RuntimeError, "unresolved"):
                looprun.Spend(None, root=self.root)
            self.path.unlink()

    def test_underestimated_reservation_stops_dispatch(self):
        spend = looprun.Spend(1, .005)
        with self.assertRaisesRegex(RuntimeError, "exceeded"):
            spend.request(self.path, "", "", answer)
        with self.assertRaisesRegex(RuntimeError, "suspended"):
            spend.request(self.root / "two", "", "", self.fail)
        with self.assertRaises(ValueError):
            looprun.Spend(1, .005, self.root)
        self.assertEqual(str(looprun.Spend(1, .02, self.root).initial), "0.01")

    def test_receipt_before_compiler_and_no_prompt_drift(self):
        looprun.Spend(None).request(self.path, "s", "u", answer)
        self.assertNotIn("private", self.path.read_text())
        with self.assertRaisesRegex(RuntimeError, "prompt changed"):
            looprun.Spend(None).request(self.path, "s", "different", self.fail)

    @patch.object(llmloop, "build_prompt", return_value="prompt")
    @patch.object(llmloop, "show_asm", return_value="nop")
    @patch.object(llmloop, "gather_decls", return_value=("", [], [], []))
    @patch.object(llmloop, "ask", return_value=answer())
    @patch.object(llmloop, "feedback_for")
    def test_resume_after_compiler_crash_and_budget_pause(self, feedback, ask, *_):
        def run(funcs):
            llmloop.execute(self.root, funcs, self.args, "system", "")
        feedback.side_effect = RuntimeError("interrupted")
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            run([self.fn])
        self.assertTrue(self.path.exists())
        feedback.side_effect = None
        feedback.return_value = (True, "MATCH", "")
        funcs = [self.fn, dict(self.fn, prog="b")]
        run(funcs)
        self.assertEqual(ask.call_count, 1)
        self.args.budget = .02
        run(funcs)
        run(funcs)
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(feedback.call_count, 3)
        rows = [json.loads(s) for s in (self.root / "results.jsonl").read_text().splitlines()]
        self.assertEqual([r["prog"] for r in rows], ["a", "b"])
        for row in rows:
            self.assertTrue(row["matched"])
            self.assertTrue((self.root / looprun.directory(row) / "f.c").exists())
