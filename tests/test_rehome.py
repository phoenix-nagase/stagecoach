#!/usr/bin/env python3
"""Checks of tools/rehome.py's text handling:  python3 tools/tests/test_rehome.py"""
import os
import sys
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import rehome  # noqa: E402


class Stubs(unittest.TestCase):
    def test_stub_with_a_comment(self):
        text = ('INCLUDE_ASM("asm/usa/main/nonmatchings/a", f); /* HASM: stub */\n'
                'INCLUDE_ASM("asm/usa/main/nonmatchings/a", g);\n')
        self.assertEqual([m.group(2) for m in rehome.STUB.finditer(text)], ["f", "g"])


class Items(unittest.TestCase):
    def test_first_definition_keeps_its_comment(self):
        text = ('#include "common.h"\n\nextern int x;\n\n'
                "/* Does f. */\nint f(void) {\n    return x;\n}\n")
        (s, e, kind, name), = rehome.items(text)
        self.assertEqual((kind, name), ("defn", "f"))
        self.assertTrue(text[s:e].startswith("/* Does f. */\nint f"))

    def test_first_definition_leaves_a_detached_comment(self):
        text = "/* The file. */\n\nint f(void) {\n    return 0;\n}\n"
        (s, e, _, _), = rehome.items(text)
        self.assertTrue(text[s:e].startswith("int f"))


class Definitions(unittest.TestCase):
    def test_old_style_and_what_follows(self):
        text = ("int x = 1;\n\n/* PROTO: old style */\nvoid f(a, b)\nint a;\nchar *b;\n{\n"
                "    x = a;\n}\n\nint g(int a)\n{\n    return a + x;\n}\n")
        self.assertEqual([d[2] for d in rehome.definitions(text)], ["f", "g"])

    def test_data_left_behind(self):
        text = ('#include "common.h"\nextern int y;\nvoid h(void);\n'
                "/* a table */\nint tbl[2] = { 1, 2 };\n")
        self.assertEqual(len(rehome.data_definitions(text)), 1)
        self.assertEqual(rehome.data_definitions('#include "common.h"\nextern int y;\n'), [])


class Declarations(unittest.TestCase):
    def test_names(self):
        for decl, name in [("extern int x;\n", "x"),
                           ("extern char tbl[];\n", "tbl"),
                           ("extern void f(int a, void (*cb)(void));\n", "f"),
                           ("extern void (**hook)(void);\n", "hook"),
                           ("void g(); /* PROTO: two arguments */\n", "g"),
                           ("typedef struct {\n    int w;\n} Env;\n", "Env")]:
            self.assertEqual(rehome.decl_name(decl), name, decl)

    def test_prune(self):
        text = ('#include "common.h"\n\n'
                "/* Defined later in this file and called before that. */\n"
                "void gone(void);\n\n"
                "typedef struct { int w; } T;\n"
                "extern T unused;\n"
                "extern int used(void);\n"
                "extern int used(void);\n"
                "extern void cb(int callback);\n"
                "#define TWICE(x) ((x) * 2)\n"
                "#define KEPT 3\n\n"
                "int f(void) {\n    return used() + KEPT; /* gone(), TWICE */\n}\n")
        out = rehome.prune(text)
        self.assertEqual(out.count("extern int used(void);"), 1)
        for gone in ("gone(void)", "Defined later", "unused", "typedef", "TWICE(x)", "cb("):
            self.assertNotIn(gone, out.split("int f(void)")[0], gone)
        self.assertIn("#define KEPT 3", out)

    def test_uses(self):
        text = "int f(void) {\n    s.g = 1; p->h = 2; /* k */ puts(\"k\");\n    return m;\n}\n"
        for name, want in [("g", False), ("h", False), ("k", False), ("m", True)]:
            self.assertEqual(rehome.uses(text, name, ""), want, name)


if __name__ == "__main__":
    unittest.main()
