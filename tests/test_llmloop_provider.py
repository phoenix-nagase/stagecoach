"""llmloop's OpenRouter request: --provider pins endpoints with no fallback."""

import json
import os
import sys
import types
import unittest
from unittest import mock

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import llmloop  # noqa: E402


def args(**kw):
    a = dict(model="vendor/model", max_tokens=100, temperature=0.3, reasoning_tokens=None,
             effort="low", timeout=5, provider=None)
    a.update(kw)
    return types.SimpleNamespace(**a)


class UnitContext(unittest.TestCase):
    def test_object_settings(self):
        fn = dict(prog="main", unit="lib", G=0)
        with mock.patch.object(llmloop.batch, "unit_compiler", return_value="gcc-2.7.2-cdk"), \
                mock.patch.object(llmloop.batch, "unit_cc1_flags", return_value=["-mmips-as"]), \
                mock.patch.object(llmloop.batch, "unit_assembler", return_value="gas"):
            line = llmloop.unit_prompt(fn)
            self.assertIn("gcc-2.7.2-cdk", line)
            self.assertIn("-mmips-as -G0", line)
            self.assertIn("Assembler gas.", line)
            self.assertNotIn("maspsx", line)


class Provider(unittest.TestCase):
    def body(self, a):
        sent = {}

        class R:
            def __enter__(self):
                return self

            def __exit__(self, *e):
                return False

            def read(self):
                return b'{"choices": [{"message": {"content": "x"}}]}'

        def urlopen(req, timeout):
            sent.update(json.loads(req.data))
            return R()

        with mock.patch.object(llmloop.urllib.request, "urlopen", urlopen):
            llmloop.ask("k", a, "s", "u")
        return sent["provider"]

    def test_default_lets_openrouter_choose(self):
        self.assertEqual(self.body(args()), {"data_collection": "deny"})

    def test_pinned(self):
        self.assertEqual(self.body(args(provider=["relace/fp4", "deepinfra/fp8"])),
                         {"data_collection": "deny", "order": ["relace/fp4", "deepinfra/fp8"],
                          "allow_fallbacks": False})


if __name__ == "__main__":
    unittest.main()
