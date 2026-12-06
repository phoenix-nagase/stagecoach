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


if __name__ == "__main__":
    unittest.main()
