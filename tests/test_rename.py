#!/usr/bin/env python3
"""Checks of tools/rename.py on a synthetic tree (no game data):
python3 tools/tests/test_rename.py"""
import os
import sys
import tempfile
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import rename  # noqa: E402

YAML = """name: t
segments:
  - name: dat00
    type: code
    start: 0x0
    vram: 0x80018000
    subsegments:
      - [0x0, c, 0]
  - [0xA0000]
"""
SYMS = "_start = 0x8001BF2C; // type:func\n"


class Tree(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = rename.REPO
        rename.REPO = self.d = self.tmp.name
        for sub in ("config/usa", "src/dat00", "docs/matching", "drafts"):
            os.makedirs(os.path.join(self.d, sub))
        self.put("config/usa/dat00.yaml", YAML)
        self.put("config/usa/symbol_addrs.dat00.txt", SYMS)
        self.put("docs/dat00.md", "")

    def tearDown(self):
        rename.REPO = self.old
        self.tmp.cleanup()

    def put(self, rel, text):
        with open(os.path.join(self.d, rel), "w") as f:
            f.write(text)

    def get(self, rel):
        return open(os.path.join(self.d, rel)).read()

    def rename(self, old, new, addr):
        rename.edit_symfile("dat00", old, new, addr, "usa", False)
        return self.get("config/usa/symbol_addrs.dat00.txt")


class DataSymbols(Tree):
    def test_function_gets_type_func(self):
        text = self.rename("func_80020000", "Foo", 0x80020000)
        self.assertIn("Foo = 0x80020000; // type:func\n", text)

    def test_data_gets_no_type(self):
        text = self.rename("D_80030000", "table", 0x80030000)
        self.assertIn("table = 0x80030000;\n", text)
        self.assertNotIn("type:func", text.split("table", 1)[1])

    def test_named_data_by_address(self):
        # rodata below the code range, a name that says nothing
        text = self.rename("jtbl_80018100", "tab", 0x80018100)
        self.assertIn("tab = 0x80018100;\n", text)

    def test_existing_line_keeps_its_attributes(self):
        self.put("config/usa/symbol_addrs.dat00.txt", SYMS + "D_80030000 = 0x80030000; // size:0x4\n")
        text = self.rename("D_80030000", "tab", 0x80030000)
        self.assertIn("tab = 0x80030000; // size:0x4\n", text)


class OutsideImage(Tree):
    def test_bss_past_the_image_names_its_segment(self):
        text = self.rename("D_800B8654", "buf", 0x800B8654)
        self.assertIn("buf = 0x800B8654; // segment:dat00\n", text)

    def test_inside_image_has_no_segment(self):
        self.assertNotIn("segment:", self.rename("D_80030000", "tab", 0x80030000))

    def test_existing_line_gains_segment_once(self):
        self.put("config/usa/symbol_addrs.dat00.txt", SYMS + "D_800B8654 = 0x800B8654; // size:0x4\n")
        text = self.rename("D_800B8654", "buf", 0x800B8654)
        self.assertIn("buf = 0x800B8654; // size:0x4 segment:dat00\n", text)
        text = self.rename("buf", "buf2", 0x800B8654)
        self.assertEqual(text.count("segment:"), 1)


class Texts(Tree):
    def test_rule_book_in_docs_matching_is_rewritten(self):
        self.put("src/dat00/a.c", "void func_80020000(void);\n")
        self.put("docs/matching/README.md", "see func_80020000 and func_800200001x\n")
        self.put("drafts/parked.txt", "dat00 0 func_80020000 note\n")
        notes = []
        changed = rename.edit_texts("dat00", "func_80020000", "Foo", "usa", False, notes)
        self.assertEqual(self.get("docs/matching/README.md"),
                         "see Foo and func_800200001x\n")
        self.assertIn("docs/matching/README.md", changed)
        self.assertEqual(self.get("drafts/parked.txt"), "dat00 0 Foo note\n")
        self.assertIn("Foo", self.get("src/dat00/a.c"))


    def test_yaml_comments_follow_but_settings_do_not(self):
        self.put("config/usa/dat00.yaml", YAML +
                 "# func_80020000 starts the menu\n"
                 "      - [0x100, asm, func_80020000]  # was func_80020000\n")
        notes = []
        changed = rename.edit_texts("dat00", "func_80020000", "Foo", "usa", False, notes)
        self.assertIn("config/usa/dat00.yaml", changed)
        text = self.get("config/usa/dat00.yaml")
        self.assertIn("# Foo starts the menu\n", text)
        self.assertIn("      - [0x100, asm, func_80020000]  # was Foo\n", text)
        self.assertTrue(any("outside a comment" in n for n in notes))

class TagsAllow(unittest.TestCase):
    def test_allow_entry_follows_the_rename_in_own_files_only(self):
        with tempfile.TemporaryDirectory() as d:
            for p in ("src/dat00", "src/dat01", "config", "docs"):
                os.makedirs(os.path.join(d, p))
            open(os.path.join(d, "src/dat00/a.c"), "w").write("int x = menu_flag;\n")
            open(os.path.join(d, "src/dat01/b.c"), "w").write("int y = menu_flag;\n")
            allow = os.path.join(d, "config", "tags_allow.txt")
            open(allow, "w").write(
                "# head menu_flag\n"
                "src/dat00/a.c:\\(volatile int \\*\\)&menu_flag  # real\n"
                "src/dat01/*.c:&menu_flag  # dat01 has its own\n")
            old = rename.REPO, rename.unique_name
            rename.REPO, rename.unique_name = d, lambda *a: False
            try:
                changed = rename.edit_texts("dat00", "menu_flag", "menu_done", "usa", False, [])
            finally:
                rename.REPO, rename.unique_name = old
            self.assertIn("config/tags_allow.txt", changed)
            self.assertEqual(open(allow).read(),
                             "# head menu_flag\n"
                             "src/dat00/a.c:\\(volatile int \\*\\)&menu_done  # real\n"
                             "src/dat01/*.c:&menu_flag  # dat01 has its own\n")


if __name__ == "__main__":
    unittest.main()
