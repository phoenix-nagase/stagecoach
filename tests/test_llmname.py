import argparse
import contextlib
import io
import os
import shutil
import sys
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import llmcost  # noqa: E402
import llmname  # noqa: E402
import structs  # noqa: E402


class ParseAnswer(unittest.TestCase):
    def test_last_json_block(self):
        text = 'thinking\n```json\n[{"old": "a"}]\n```\nthen\n```json\n[{"old": "b"}]\n```'
        self.assertEqual(llmname.parse_answer(text), [{"old": "b"}])

    def test_bare_array(self):
        self.assertEqual(llmname.parse_answer('Here: [{"old": "D_80010000"}] done'),
                         [{"old": "D_80010000"}])


class Check(unittest.TestCase):
    def run_check(self, old, new, grade="LIKELY", seen=None, taken=None):
        asked = {"D_80010000", "D_80010004"}
        return llmname.check(old, new, grade, asked, set() if seen is None else seen,
                             {"plr_state", "int"}, {} if taken is None else taken)

    def test_ok(self):
        taken = {}
        self.assertEqual(self.run_check("D_80010000", "hud_timer", taken=taken), "ok")
        self.assertEqual(taken, {("dat00", "hud_timer"): "D_80010000"})

    def test_refusals(self):
        self.assertEqual(self.run_check("D_80020000", "x_y"), "not asked")
        self.assertEqual(self.run_check("D_80010000", "GPU_printf"), "ok")
        self.assertEqual(self.run_check("D_80010000", "hud-timer"), "bad form")
        self.assertEqual(self.run_check("D_80010000", "D_80010008"), "bad form")
        self.assertEqual(self.run_check("D_80010000", "func_80010008"), "bad form")
        self.assertEqual(self.run_check("D_80010000", "volatile"), "bad form")
        self.assertEqual(self.run_check("D_80010000", "plr_state"), "name in use")
        self.assertEqual(self.run_check("D_80010000", "hud_x", grade="maybe"), "no grade")
        self.assertEqual(self.run_check("D_80010000", "hud_x", seen={"D_80010000"}),
                         "answered twice")
        self.assertEqual(self.run_check("D_80010004", "hud_x",
                                        taken={("dat00", "hud_x"): "D_80010000"}),
                         "also proposed for D_80010000")
        # The same SDK global in another program may share the name.
        self.assertEqual(self.run_check("D_80010004", "hud_x",
                                        taken={("dat01", "hud_x"): "D_80160000"}), "ok")


class CustomId(unittest.TestCase):
    def test_batch_id_form(self):
        import re

        class T(llmname.Tree):
            def __init__(self):
                self.kind = "data"

            def unit_block(self, key):
                return "x"
        keys = [("main", "10818"), ("dat00", "8D8F0"), ("dat01", "A7A4"), ("dat01", "421C")]
        for k in (keys[:1], keys):
            cid = T().request(k, "claude-opus-5-5", None, [])["custom_id"]
            self.assertRegex(cid, r"^[a-zA-Z0-9_-]{1,64}$")


class FuncDef(unittest.TestCase):
    def test_definitions(self):
        text = ("void func_80012345(int a)\n{\n}\n"
                "extern void func_80012350(int a);\n"
                "INCLUDE_ASM(\"asm/nonmatchings/x\", func_80012360);\n"
                "    func_80012370(1);\n")
        found = [m.group(1) or m.group(2) for m in llmname.FUNC_DEF.finditer(text)]
        self.assertEqual(found, ["func_80012345", "func_80012360"])


class Comments(unittest.TestCase):
    def test_comments_hold_no_names(self):
        text = "int a; // name?: hud_timer\n/* old_name */ int b;"
        idents = set(llmname.re.findall(r"\b[A-Za-z_]\w*\b", llmname.COMMENT.sub(" ", text)))
        self.assertNotIn("hud_timer", idents)
        self.assertNotIn("old_name", idents)
        self.assertIn("b", idents)


class UnitNames(unittest.TestCase):
    def test_unit_names_are_lower_snake_case(self):
        asked = {"dat00/70DCC"}
        self.assertEqual(llmname.check("dat00/70DCC", "menu_ui", "LIKELY", asked, set(),
                                       set(), {}, "dat00"), "ok")
        self.assertEqual(llmname.check("dat00/70DCC", "MenuUI", "LIKELY", asked, set(),
                                       set(), {}, "dat00"), "bad form")


class Spend(unittest.TestCase):
    def test_batch_is_half(self):
        u = {"input_tokens": 1_000_000, "output_tokens": 100_000}
        self.assertAlmostEqual(llmcost.cost("claude-opus-5-5", u), 6.0)
        self.assertAlmostEqual(llmcost.cost("claude-opus-5-5", u, batch=True), 3.0)

    def test_week_starts_sunday(self):
        self.assertEqual(llmcost.week_of("2026-12-03T10:00Z").isoformat(), "2026-11-29")
        self.assertEqual(llmcost.week_of("2026-11-29").isoformat(), "2026-11-29")
        self.assertEqual(llmcost.week_of("2026-12-05").isoformat(), "2026-11-29")

    def test_on_credit(self):
        self.assertTrue(llmcost.on_credit({"note": "llmname batch msgbatch_x run1"}))
        self.assertFalse(llmcost.on_credit({"note": "21 words off"}))


@unittest.skipIf(shutil.which("clang") is None, "needs the host clang")
class Fields(unittest.TestCase):
    """--kind field on the synthetic tree of test_structs.RenameField."""

    def setUp(self):
        import tempfile
        import test_structs
        self.tmp = tempfile.TemporaryDirectory()
        self.old = structs.REPO, llmname.REPO
        structs.REPO = llmname.REPO = self.tmp.name
        for rel, text in (("include/dat00/structs.h", test_structs.HEADER),
                          ("src/dat00/hud.c", test_structs.UNIT)):
            os.makedirs(os.path.dirname(os.path.join(self.tmp.name, rel)), exist_ok=True)
            with open(os.path.join(self.tmp.name, rel), "w") as f:
                f.write(text)

    def tearDown(self):
        structs.REPO, llmname.REPO = self.old
        self.tmp.cleanup()

    def test_requests_and_checks(self):
        tree = llmname.FieldTree(structs.FieldIndex(structs.c_files(drafts=False)))
        self.assertEqual(sorted(tree.owned), [("dat00", "Hud"), ("dat00", "Other"),
                                              ("dat00", "Tagged")])
        self.assertEqual(tree.owned[("dat00", "Hud")], ["Hud.f4", "Hud.f8", "Hud.in.f4"])
        groups = tree.select(argparse.Namespace(structs=None, all=True))
        self.assertEqual(groups, [[("dat00", "Hud"), ("dat00", "Other"), ("dat00", "Tagged")]])
        req = tree.request(groups[0], "claude-opus-5-5", None, [{"type": "text", "text": "x"}])
        text = req["params"]["messages"][0]["content"]
        self.assertIn("## Struct Hud (include/dat00/structs.h, program dat00", text)
        self.assertIn("- Hud.f8: int", text)
        self.assertIn("read_both (src/dat00/hud.c):", text)
        self.assertIn("int read_both(void) {", text)
        self.assertRegex(req["custom_id"], r"^[a-zA-Z0-9_-]{1,64}$")
        taken, seen = {}, set()
        asked = set(tree.owned[("dat00", "Hud")])

        def check(old, new, grade="LIKELY"):
            return llmname.check_field(old, new, grade, asked, seen, tree, taken, {"HUD_F8"}, "dat00")
        self.assertEqual(check("Hud.f4", "timer"), "ok")
        self.assertEqual(check("Hud.f8", "timer"), "also proposed for Hud.f4")
        self.assertEqual(check("Hud.in.f4", "a"), "field in use")
        self.assertEqual(check("Hud.in.f4", "x"), "answered twice")
        self.assertEqual(check("Other.f4", "x"), "not asked")

    def test_collect_writes_a_rename_table(self):
        import json
        run = os.path.join(self.tmp.name, "run")
        os.makedirs(run)
        answer = [{"old": "Hud.f8", "new": "msg_frames", "grade": "LIKELY", "why": "a # count"},
                  {"old": "Hud.f4", "new": "flags", "grade": "CERTAIN", "why": "x"},
                  {"old": "Hud.in.f4", "new": "half", "grade": "UNSURE", "why": "y"}]
        with open(os.path.join(run, "meta.json"), "w") as f:
            json.dump({"c1": {"program": "dat00", "unit": "Hud", "label": "dat00/Hud",
                              "globals": ["Hud.f4", "Hud.f8", "Hud.in.f4"]}}, f)
        with open(os.path.join(run, "raw.jsonl"), "w") as f:
            f.write(json.dumps({"custom_id": "c1", "status": "succeeded", "stop_reason": "end_turn",
                                "text": "```json\n" + json.dumps(answer) + "\n```",
                                "usage": {"input_tokens": 10, "output_tokens": 10}}) + "\n")
        info = {"model": "claude-opus-5-5", "kind": "field", "mode": "batch", "id": "b"}
        with contextlib.redirect_stdout(io.StringIO()):
            llmname.finish(run, info, record=False)
        with open(os.path.join(run, "names.txt")) as f:
            self.assertEqual(f.read(), "dat00 Hud f8 msg_frames  # LIKELY: a  count\n")
        with open(os.path.join(run, "unsure.txt")) as f:
            rest = f.read()
        self.assertIn("Hud.f4 flags  # CERTAIN [field in use]", rest)
        self.assertIn("Hud.in.f4 half  # UNSURE [ok]", rest)
        self.assertEqual(structs.read_table(os.path.join(run, "names.txt")),
                         [("dat00", "Hud", "f8", "msg_frames")])


if __name__ == "__main__":
    unittest.main()
