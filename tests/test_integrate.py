#!/usr/bin/env python3
"""Checks of tools/integrate.py that need no build:  python3 tools/tests/test_integrate.py"""
import json
from pathlib import Path
import os
import sys
import tempfile
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import integrate  # noqa: E402
import rename  # noqa: E402


class Integrate(unittest.TestCase):
    def test_legacy_and_scoped_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = [dict(func="f", prog="main", matched=True)]
            paths = [root / "f.c"]
            for prog in ("a", "b"):
                rows.append(dict(func="f", prog=prog, matched=True, layout=2, addr="0x1234"))
                paths.append(root / prog / "00001234/f.c")
            for path in paths:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            (root / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
            files, programs = integrate.candidates([tmp, tmp])
            self.assertEqual(files, list(map(str, paths)))
            self.assertEqual([programs[f] for f in files], ["main", "a", "b"])

    def test_comment_above_is_carried(self):
        with tempfile.TemporaryDirectory() as d:
            c = os.path.join(d, "func_80000000.c")
            open(c, "w").write('#include "common.h"\n\n/* Does a thing. */\n'
                               "int func_80000000(int a)\n{\n    return a;\n}\n")
            body, _, _ = integrate.parse_candidate(c, "func_80000000")
            self.assertEqual(body, "/* Does a thing. */\nint func_80000000(int a)\n{\n    return a;\n}")

    def test_loop_header_is_not_carried(self):
        with tempfile.TemporaryDirectory() as d:
            c = os.path.join(d, "func_80000000.c")
            open(c, "w").write("/* m, round 3 of 8: size differs */\n"
                               "int func_80000000(int a)\n{\n    return a;\n}\n")
            body, _, _ = integrate.parse_candidate(c, "func_80000000")
            self.assertTrue(body.startswith("int func_80000000"))

    def test_prototype_has_no_inline(self):
        for sig in ("inline int f(int a);", "static inline int f(int a);", "extern inline int f(int a);"):
            self.assertEqual(integrate.prototype(sig), "extern int f(int a);")

    def test_prune_only_the_function(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "drafts", "loop"))
            tried = os.path.join(d, "drafts", "tried.tsv")
            open(tried, "w").write("# head\ndat00\tA\tfunc_80000000\tm\t1\tx\n"
                                   "dat00\tA\tfunc_80000004\tm\t1\tx\n")
            for n in ("func_80000000", "func_80000004"):
                open(os.path.join(d, "drafts", "loop", n + ".c"), "w").write("x")
            old = integrate.TRIED, rename.REPO, integrate.REPO
            integrate.TRIED, rename.REPO, integrate.REPO = tried, d, d
            try:
                self.assertTrue(integrate.prune_tried([("dat00", "func_80000000")], dry=True))
                self.assertEqual(len(open(tried).readlines()), 3)
                integrate.prune_tried([("dat00", "func_80000000")])
            finally:
                integrate.TRIED, rename.REPO, integrate.REPO = old
            self.assertEqual(open(tried).read().count("func_80000004"), 1)
            self.assertNotIn("func_80000000", open(tried).read())
            self.assertEqual(sorted(os.listdir(os.path.join(d, "drafts", "loop"))), ["func_80000004.c"])

    def test_existing_symbol_line_is_left_alone(self):
        for line in ("func_80000000 = 0x80000000; // type:func main 0x801C8000\n",
                     "  func_80000000=0x80000000;\n",
                     "func_80000000 = 0x80000000; // type:func\n"):
            text = "a = 0x80000004; // type:func\n" + line
            self.assertTrue(integrate.has_symbol(text, "func_80000000"))
            self.assertEqual(integrate.pin(text, "func_80000000", 0x80000000), text)
        self.assertFalse(integrate.has_symbol("func_800000000 = 0x1;\n", "func_80000000"))
        self.assertEqual(integrate.pin("a = 0x1;\n", "func_80000000", 0x80000000),
                         "a = 0x1;\nfunc_80000000 = 0x80000000; // type:func\n")

    def test_duplicate_symbols_are_found_and_not_written(self):
        text = "a = 0x1; // type:func\n// a = 0x9;\nb = 0x2;\n  a = 0x3;\n"
        self.assertEqual(rename.duplicate_symbols(text), ["a"])
        self.assertEqual(rename.duplicate_symbols("a = 0x1;\nb = 0x2;\n"), [])
        # a pin that would make a duplicate is not added, with a note
        orig = integrate.pin
        integrate.pin = lambda t, f, a: t + "a = 0x5;\n"
        try:
            out, why = integrate.guarded_pin("a = 0x1;\n", "func_80000000", 0x80000000)
        finally:
            integrate.pin = orig
        self.assertEqual(out, "a = 0x1;\n")
        self.assertIn("twice", why)
        out, why = integrate.guarded_pin("a = 0x1;\n", "func_80000000", 0x80000000)
        self.assertIsNone(why)
        self.assertIn("func_80000000 = 0x80000000", out)

    def test_calls_in_comments_and_strings_are_not_calls(self):
        import twins
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src"))
            open(os.path.join(d, "src", "a.c"), "w").write(
                '/* was f(1, 2) once */\nint g(void)\n{\n    // f(3, 4, 5)\n'
                '    puts("f(6, 7)"); /* f(8) */\n    return f(9);\n}\n')

            class P:
                srcglob = "src/*.c"
            old = twins.REPO
            twins.REPO = d
            try:
                got = twins.call_arities(P, "f")
            finally:
                twins.REPO = old
            self.assertEqual(got, [("src/a.c:6", 1)])

    def test_typed_prototype_is_not_overwritten(self):
        self.assertTrue(integrate.placeholder("extern int f();", "f"))
        self.assertTrue(integrate.placeholder("extern int f(char *fmt, ...);", "f") is False)
        self.assertFalse(integrate.placeholder("extern int f(int a);", "f"))
        self.assertFalse(integrate.placeholder("extern void f(void);", "f"))

    def _cand(self, d, text):
        c = os.path.join(d, "func_80000000.c")
        open(c, "w").write(text)
        return c

    def test_static_helper_is_carried(self):
        with tempfile.TemporaryDirectory() as d:
            c = self._cand(d, "static inline int twice(int a)\n{\n    return a * 2;\n}\n\n"
                              "int func_80000000(int a)\n{\n    return twice(a);\n}\n")
            body, _, _ = integrate.parse_candidate(c, "func_80000000")
            self.assertTrue(body.startswith("int func_80000000"))
            helpers = integrate.candidate_helpers(c, "func_80000000")
            self.assertEqual([n for n, _ in helpers], ["twice"])
            unit = '#include "common.h"\n\nINCLUDE_ASM("asm/x", func_80000000);\n'
            out = integrate.place_helpers(unit, helpers, "func_80000000")
            self.assertLess(out.index("twice"), out.index("INCLUDE_ASM"))
            # the same helper again: nothing to add
            self.assertEqual(integrate.place_helpers(out, helpers, "func_80000000"), out)
            # a different one of that name stops the candidate
            other = [("twice", "static inline int twice(int a)\n{\n    return a * 3;\n}")]
            with self.assertRaises(ValueError) as e:
                integrate.place_helpers(out, other, "func_80000000")
            self.assertIn("twice", str(e.exception))

    def test_non_static_second_definition_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            c = self._cand(d, "int other(int a)\n{\n    return a;\n}\n"
                              "int func_80000000(int a)\n{\n    return other(a);\n}\n")
            with self.assertRaises(ValueError):
                integrate.parse_candidate(c, "func_80000000")

    UNIT = ('#include "common.h"\n\n#define OLD(x) ((x) + 1)\n\n'
            'int other(int a)\n{\n    return OLD(a);\n}\n\n'
            'INCLUDE_ASM("asm/x", func_80000000);\n')

    def test_macro_used_only_here_goes_above_the_function(self):
        defs = ["#define SETBOX(p) ((p)->w = 1)"]
        top, local = integrate.split_macros(self.UNIT, defs, "func_80000000")
        self.assertEqual((top, local), ([], defs))
        out = integrate.place_helpers(self.UNIT, [], "func_80000000", "\n".join(local))
        self.assertLess(out.index("SETBOX"), out.index("INCLUDE_ASM"))
        self.assertGreater(out.index("SETBOX"), out.index("return OLD"))
        self.assertNotIn("SETBOX", out[:out.index("int other")])

    def test_macro_used_by_another_function_stays_at_top(self):
        unit = self.UNIT.replace("OLD(a)", "SETBOX(a)")
        defs = ["#define SETBOX(p) ((p)->w = 1)"]
        self.assertEqual(integrate.split_macros(unit, defs, "func_80000000"), (defs, []))

    def test_same_macro_is_skipped_and_other_body_refused(self):
        same = integrate.split_macros(self.UNIT, ["#define OLD(x)   ((x) + 1)"], "func_80000000")
        self.assertEqual(same, ([], []))
        with self.assertRaises(ValueError) as e:
            integrate.split_macros(self.UNIT, ["#define OLD(x) ((x) + 2)"], "func_80000000")
        self.assertIn("OLD", str(e.exception))

    def test_local_macro_sits_above_helpers_and_placed_lines(self):
        helpers = [("twice", "static inline int twice(int a)\n{\n    return DBL(a);\n}")]
        out = integrate.place_helpers(self.UNIT, helpers, "func_80000000", "#define DBL(x) ((x) * 2)")
        self.assertLess(out.index("DBL(x)"), out.index("twice"))
        self.assertLess(out.index("twice"), out.index("INCLUDE_ASM"))
        n = out[:out.index("#define DBL")].count("\n") + 1
        self.assertEqual(integrate.line_of(None, "DBL", out), n)
        entry = ("#define", "DBL", os.path.join(integrate.REPO, "src", "a.c"), n)
        self.assertEqual(integrate.placed_line(entry, False), f"#define DBL at src/a.c:{n}")

    def test_local_macro_has_blank_lines_around_it(self):
        unit = self.UNIT.replace('INCLUDE_ASM("asm/x", func_80000000);',
                                 '/* Does a thing. */\nINCLUDE_ASM("asm/x", func_80000000);')
        out = integrate.place_helpers(unit, [], "func_80000000", "#define DBL(x) ((x) * 2)")
        self.assertIn("}\n\n#define DBL(x) ((x) * 2)\n\n/* Does a thing. */\nINCLUDE_ASM", out)
        out = integrate.place_helpers(self.UNIT, [], "func_80000000", "#define DBL(x) ((x) * 2)")
        self.assertIn("}\n\n#define DBL(x) ((x) * 2)\n\nINCLUDE_ASM", out)

    def test_comment_above_typedef_and_macro_is_carried(self):
        with tempfile.TemporaryDirectory() as d:
            c = self._cand(d, '/* round 2 of 8 */\n#include "common.h"\n\n'
                              "/* A pair. */\ntypedef struct { int a, b; } Pair;\n\n"
                              "/* Doubles. */\n#define DBL(x) ((x) * 2)\n"
                              "#define BARE 1\n"
                              "int func_80000000(Pair *p)\n{\n    return DBL(p->a) + BARE;\n}\n")
            com = integrate.candidate_comments(c)
            self.assertEqual(com, {"typedef struct { int a, b; } Pair;": "/* A pair. */",
                                   "#define DBL(x) ((x) * 2)": "/* Doubles. */"})
            self.assertEqual(integrate.with_comment("#define DBL(x) ((x) * 2)", com),
                             "/* Doubles. */\n#define DBL(x) ((x) * 2)")
            self.assertEqual(integrate.with_comment("#define BARE 1", com), "#define BARE 1")
            out = integrate.place_helpers(self.UNIT, [], "func_80000000",
                                          integrate.with_comment("#define DBL(x) ((x) * 2)", com))
            self.assertIn("/* Doubles. */\n#define DBL", out)


class Faults(unittest.TestCase):
    def test_macro_defined_below_the_stub_is_named(self):
        text = ('#include "common.h"\n\nINCLUDE_ASM("asm/x", func_80000000);\n\n'
                "#define LATE(x) ((x) + 1)\n#define OTHER 2\n")
        self.assertEqual(integrate.late_macros(text, "func_80000000", "int f(int a) { return LATE(a); }"),
                         [("LATE", 5)])
        self.assertEqual(integrate.late_macros(text, "func_80000000", "int f(int a) { return a; }"), [])
        self.assertEqual(integrate.late_macros(text, "func_80000000", "/* LATE */ int f(int a) { return a; }"), [])

    def test_macro_above_the_stub_is_fine(self):
        text = '#define EARLY 1\nINCLUDE_ASM("asm/x", func_80000000);\n'
        self.assertEqual(integrate.late_macros(text, "func_80000000", "int f(void) { return EARLY; }"), [])

    def test_comments_above_extern_and_function_are_carried(self):
        with tempfile.TemporaryDirectory() as d:
            c = os.path.join(d, "func_80000000.c")
            open(c, "w").write("/* Frame counter. */\nextern int D_80011111;\n"
                               "// Don't lose\n// this one.\nextern int D_80011112;\n"
                               "extern int D_80011113;\n\n"
                               "// Does a thing.\n// More.\nint func_80000000(int a)\n{\n    return a;\n}\n")
            dc = integrate.decl_comments(c)
            self.assertEqual(dc, {"D_80011111": "/* Frame counter. */",
                                  "D_80011112": "/* Don't lose this one. */"})
            body, decls, _ = integrate.parse_candidate(c, "func_80000000")
            self.assertEqual(decls, ["extern int D_80011111;", "extern int D_80011112;",
                                     "extern int D_80011113;"])
            self.assertTrue(body.startswith("// Does a thing.\n// More.\nint func_80000000"))

    def test_build_failure_shows_the_error_not_make(self):
        out = ("cc1 -quiet x.c\nsrc/a.c:9: storage size of `D_80012345' isn't known\n"
               "mipsel-linux-gnu-ld: build/usa/src/a.c.o: undefined reference to `D_80012346'\n"
               "make: *** [build/usa/dat00.elf] Error 1\n")
        why = integrate.build_failure(out)
        self.assertIn("isn't known", why)
        self.assertIn("undefined reference to `D_80012346'", why)
        self.assertNotIn("Error 1", why)
        self.assertIn("Error 1", integrate.build_failure("make: *** [x] Error 1\n"))


class Faults2(unittest.TestCase):
    UNIT = ('#include "common.h"\n\nINCLUDE_ASM("asm/x", func_80000000);\n\n'
            "/* Second. */\n#define SECOND(x) (FIRST(x) + 1)\n#define FIRST(x) ((x) * 2)\n"
            "#define UNUSED 3\nint late(int a);\ntypedef int Word;\n")

    def test_late_macros_are_hoisted_with_the_ones_they_use(self):
        used = "int f(int a) { return SECOND(a); }"
        text, defs, names = integrate.hoist_late_macros(self.UNIT, "func_80000000", used)
        self.assertEqual(names, ["SECOND", "FIRST"])
        self.assertEqual(defs, ["/* Second. */\n#define SECOND(x) (FIRST(x) + 1)",
                                "#define FIRST(x) ((x) * 2)"])
        self.assertNotIn("SECOND", text)
        self.assertIn("#define UNUSED 3", text)
        out = integrate.place_helpers(text, [], "func_80000000", "\n".join(defs))
        self.assertLess(out.index("SECOND"), out.index("INCLUDE_ASM"))
        self.assertEqual(integrate.hoist_late_macros(self.UNIT, "func_80000000", "int f(void);")[1:], ([], []))

    def test_other_late_things_are_named(self):
        used = "int f(Word a) { return late(a); }"
        got = integrate.late_things(self.UNIT, "func_80000000", used)
        self.assertEqual(sorted(n for n, _ in got), ["Word", "late"])
        self.assertEqual(integrate.late_things(self.UNIT, "func_80000000", "int f(int a) { return a; }"), [])

    def test_asm_alias_is_a_variable(self):
        d = 'extern Blk16 BEBB8_blk __asm__("D_800BEBB8");'
        self.assertEqual(integrate.decl_name(d), "BEBB8_blk")
        self.assertFalse(integrate.is_function(d, "BEBB8_blk"))
        self.assertEqual(integrate.decl_name("extern int g(int a);"), "g")

    def test_alias_is_placed_by_its_label_address(self):
        class P:
            def address_of(self, n):
                return {"a": 0x80000010, "c": 0x80000030, "D_80000020": 0x80000020}.get(n)
        with tempfile.TemporaryDirectory() as d:
            h = os.path.join(d, "v.h")
            open(h, "w").write("extern int a;\nextern int c;\n")
            H = integrate.Header(h, P())
            name = integrate.alias_sort_name('extern int b __asm__("D_80000020");', "b", P())
            self.assertEqual(name, "D_80000020")
            self.assertEqual(integrate.alias_sort_name("extern int a;", "a", P()), "a")
            H.insert('extern int b __asm__("D_80000020");', name)
            self.assertEqual(H.lines[:3], ["extern int a;", 'extern int b __asm__("D_80000020");', "extern int c;"])
            self.assertEqual(H.find("b")["addr"], 0x80000020)

    def _unit(self, d, text):
        c = os.path.join(d, "u.c")
        open(c, "w").write(text)
        return c

    def test_sized_block_extern_completes_unsized(self):
        body = "int f(int i)\n{\n    extern int T[4];\n    return T[i];\n}"
        with tempfile.TemporaryDirectory() as d:
            c = self._unit(d, "extern int T[];\n")
            notes = []
            integrate.check_block_externs(body, "f", "dat00", c, None, notes)
            self.assertEqual(len(notes), 1)
            self.assertIn("completes", notes[0])
            # the same size, and a name nobody declares: nothing to say
            c2 = self._unit(d, "extern int T[4];\nextern int Q;\n")
            notes = []
            integrate.check_block_externs(body, "f", "dat00", c2, None, notes)
            integrate.check_block_externs(body.replace("T", "U"), "f", "dat00", c2, None, notes)
            self.assertEqual(notes, [])

    def test_conflicting_block_extern_size_is_refused(self):
        body = "int f(int i)\n{\n    extern int T[4];\n    return T[i];\n}"
        with tempfile.TemporaryDirectory() as d:
            c = self._unit(d, "extern int T[2];\n")
            with self.assertRaises(ValueError) as e:
                integrate.check_block_externs(body, "f", "dat00", c, None, [])
            self.assertIn("conflicting types", str(e.exception))
            # an __asm__ alias under its own name is the way out
            ok = body.replace("T[4]", 'T4[4] __asm__("T")')
            integrate.check_block_externs(ok, "f", "dat00", c, None, [])

    def test_typedef_clash_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            c = self._unit(d, "typedef struct { int a; } Pair;\n")
            same = "typedef struct {  int a; } Pair;"
            other = "typedef struct { int a, b; } Pair;"
            self.assertIsNone(integrate.typedef_clash(same, "Pair", None, None, "dat00", c, "f"))
            msg = integrate.typedef_clash(other, "Pair", None, None, "dat00", c, "f")
            self.assertIn("Pair", msg)
            self.assertIn("u.c", msg)
            # one the header has
            h = "typedef struct { int z; } Pair;"
            self.assertIn("structs.h", integrate.typedef_clash(
                other, "Pair", h, os.path.join(d, "structs.h"), "dat00", os.path.join(d, "none.c") if False else c, "f"))
            self.assertIsNone(integrate.typedef_clash("typedef int Q;", "Q", None, None, "dat00", c, "f"))

    def test_other_drafts_typedef_is_found(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "drafts", "loop"))
            open(os.path.join(d, "drafts", "g.c"), "w").write("typedef struct { int z; } Pair;\nint g(void) { return 0; }\n")
            open(os.path.join(d, "drafts", "loop", "f.c"), "w").write("typedef struct { int a; } Pair;\n")
            old = integrate.REPO
            integrate.REPO = d
            try:
                got = integrate.other_draft_typedef_clashes("f", "typedef struct { int a; } Pair;", "Pair")
            finally:
                integrate.REPO = old
            self.assertEqual(got, [os.path.join("drafts", "g.c")])


class Globals(unittest.TestCase):
    """apply() in a made-up checkout of the fixture's dat00, whose
    declarations are split by subsystem: a global only the unit uses is
    declared there; one another unit uses too goes in the header its prefix
    names, out of that unit, and both include it; one a header has is
    included; variables.h, which only includes the others, gets nothing."""

    STUB = 'INCLUDE_ASM("asm/usa/dat00/nonmatchings/a", func_80020000);\n'
    FILES = {
        "include/dat00/structs.h": "#ifndef S_H\n#define S_H\n#endif\n",
        "include/dat00/functions.h": "#ifndef F_H\n#define F_H\n#endif\n",
        "include/dat00/variables.h": ('#ifndef V_H\n#define V_H\n#include "dat00/hud.h"\n'
                                      '#include "dat00/sys.h"\n#endif\n'),
        "include/dat00/hud.h": "#ifndef HUD_H\n#define HUD_H\nextern int hud_x;\n#endif\n",
        "include/dat00/sys.h": "#ifndef SYS_H\n#define SYS_H\nextern int sys_mode;\n#endif\n",
        "src/dat00/a.c": ('#include "common.h"\n#include "dat00/structs.h"\n'
                          '#include "dat00/sys.h"\n#include "dat00/functions.h"\n\n' + STUB),
        "src/dat00/b.c": ('#include "common.h"\n#include "dat00/structs.h"\n#include "dat00/functions.h"\n\n'
                          + integrate.twins.decls.HEADING + "\nextern int b_own;\n/* shared with a.c */\n"
                          "extern int hud_shared;\n\nvoid b(void) { b_own = hud_shared; }\n"),
        "config/usa/symbol_addrs.dat00.txt": "func_80020000 = 0x80020000; // type:func\n",
    }
    CAND = ("extern int hud_x;\nextern int hud_shared;\nextern int sys_mode;\nextern int lonely;\n\n"
            "void func_80020000(void) { lonely = hud_x + hud_shared + sys_mode; }\n")

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = self.dir.name
        for rel, text in self.FILES.items():
            os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
            open(os.path.join(d, rel), "w").write(text)
        self.cand = os.path.join(d, "func_80020000.c")
        open(self.cand, "w").write(self.CAND)
        twins = integrate.twins
        decls = twins.decls
        self.saved = (integrate.REPO, twins.REPO, rename.REPO, decls.REPO, decls.HEADERS)
        integrate.REPO = twins.REPO = rename.REPO = decls.REPO = d
        hs = ["include/dat00/variables.h", "include/dat00/hud.h", "include/dat00/sys.h"]
        decls.HEADERS = dict(decls.HEADERS, dat00=(hs, "src/dat00"))

    def tearDown(self):
        twins = integrate.twins
        decls = twins.decls
        (integrate.REPO, twins.REPO, rename.REPO, decls.REPO, decls.HEADERS) = self.saved
        self.dir.cleanup()

    def read(self, rel):
        return open(os.path.join(self.dir.name, rel)).read()

    def test_other_units_are_not_edited_by_default(self):
        notes = []
        integrate.apply("func_80020000", self.cand, integrate.Files(), notes, "dat00")
        # b.c, the header of globals and variables.h are as they were
        self.assertEqual(self.read("src/dat00/b.c"), self.FILES["src/dat00/b.c"])
        self.assertEqual(self.read("include/dat00/hud.h"),
                         "#ifndef HUD_H\n#define HUD_H\nextern int hud_x;\n#endif\n")
        a = self.read("src/dat00/a.c")
        # the function's own unit declares what it alone adds, the shared one too
        self.assertIn(integrate.twins.decls.HEADING + "\nextern int hud_shared;\nextern int lonely;\n", a)
        self.assertTrue(any("hud_shared is used by b.c too: declared in this unit only" in n
                            and "--share-globals" in n for n in notes), notes)

    def test_other_units_declaration_with_another_type_is_named(self):
        b = self.FILES["src/dat00/b.c"].replace("extern int hud_shared;", "extern short hud_shared;")
        open(os.path.join(self.dir.name, "src/dat00/b.c"), "w").write(b)
        notes = []
        integrate.apply("func_80020000", self.cand, integrate.Files(), notes, "dat00")
        self.assertEqual(self.read("src/dat00/b.c"), b)
        self.assertTrue(any("src/dat00/b.c declares it `short hud_shared`" in n
                            and "(candidate: `int hud_shared`)" in n for n in notes), notes)

    def test_retyped_global_names_the_lines_that_depend_on_it(self):
        open(self.cand, "w").write("extern unsigned char hud_x;\n\nint func_80020000(void)\n{\n"
                                   "    int a = hud_x;   /* hud_x as a byte */\n"
                                   "    return a + hud_x;\n}\n")
        notes = []
        integrate.apply("func_80020000", self.cand, integrate.Files(), notes, "dat00")
        kept = [n for n in notes if "kept include/dat00/hud.h's" in n]
        self.assertEqual(len(kept), 1, notes)
        self.assertIn("written for the candidate's type: line 5: int a = hud_x;", kept[0])
        self.assertIn("line 6: return a + hud_x;", kept[0])

    def test_prototype_with_a_function_pointer_parameter_is_a_function(self):
        twins = integrate.twins
        self.assertEqual(twins.decl_name("void DecDCToutCallback(void (*func)());"), "DecDCToutCallback")
        self.assertTrue(twins.is_function("void DecDCToutCallback(void (*func)());", "DecDCToutCallback"))
        self.assertFalse(twins.is_function("void DecDCToutCallback(void (*func)());", "func"))
        # a function-pointer variable is still the name in its first parentheses
        self.assertEqual(twins.decl_name("extern void (*hook)(int);"), "hook")
        self.assertFalse(twins.is_function("extern void (*hook)(int);", "hook"))
        open(self.cand, "w").write("extern void DecDCToutCallback(void (*func)());\n\n"
                                   "void func_80020000(void) { DecDCToutCallback(0); }\n")
        integrate.apply("func_80020000", self.cand, integrate.Files(), [], "dat00")
        self.assertIn("extern void DecDCToutCallback(void (*func)());", self.read("include/dat00/functions.h"))
        self.assertNotIn("func)", self.read("src/dat00/a.c"))
        self.assertNotIn("extern void (*func)", self.read("src/dat00/a.c"))

    def test_apply(self):
        notes = []
        integrate.apply("func_80020000", self.cand, integrate.Files(), notes, "dat00",
                        share_globals=True)
        a, b = self.read("src/dat00/a.c"), self.read("src/dat00/b.c")
        self.assertIn('#include "dat00/structs.h"\n#include "dat00/hud.h"\n#include "dat00/sys.h"\n', a)
        self.assertIn(integrate.twins.decls.HEADING + "\nextern int lonely;\n", a)
        self.assertNotIn("hud_shared;", a.split("void func_80020000")[0])
        self.assertNotIn("hud_shared", b.split("void b")[0])
        self.assertIn('#include "dat00/structs.h"\n#include "dat00/hud.h"\n', b)
        self.assertIn(integrate.twins.decls.HEADING + "\nextern int b_own;\n\nvoid b", b)
        self.assertEqual(self.read("include/dat00/hud.h"),
                         "#ifndef HUD_H\n#define HUD_H\nextern int hud_x;\n/* shared with a.c */\n"
                         "extern int hud_shared;\n#endif\n")
        self.assertEqual(self.read("include/dat00/variables.h"), self.FILES["include/dat00/variables.h"])
        self.assertEqual(self.read("include/dat00/sys.h"), self.FILES["include/dat00/sys.h"])

    def test_unit_with_only_common_h_includes_what_it_now_uses(self):
        # a typedef goes to structs.h and a callee's prototype to functions.h:
        # a unit that included neither includes them, in that order
        only = '#include "common.h"\n\n' + self.STUB
        open(os.path.join(self.dir.name, "src/dat00/a.c"), "w").write(only)
        hdr = "#ifndef F_H\n#define F_H\n\n#endif\n"
        open(os.path.join(self.dir.name, "include/dat00/functions.h"), "w").write(hdr)
        open(self.cand, "w").write("typedef struct { int n; } Pair;\nextern int pair_sum(Pair *p);\n\n"
                                   "int func_80020000(Pair *p) { return pair_sum(p); }\n")
        integrate.apply("func_80020000", self.cand, integrate.Files(), [], "dat00")
        a = self.read("src/dat00/a.c")
        self.assertTrue(a.startswith('#include "common.h"\n#include "dat00/structs.h"\n'
                                     '#include "dat00/functions.h"\n\nint func_80020000'), a)
        # the first typedef goes below the guard's #define, not above it
        self.assertEqual(self.read("include/dat00/structs.h"),
                         "#ifndef S_H\n#define S_H\n\ntypedef struct { int n; } Pair;\n#endif\n")
        # the first prototype keeps the blank line before #endif
        self.assertEqual(self.read("include/dat00/functions.h"),
                         "#ifndef F_H\n#define F_H\n\nextern int pair_sum(Pair *p);\n\n#endif\n")

    def test_candidate_includes_the_unit_lacks_are_carried(self):
        # a library header the unit lacks goes after its last #include; one it
        # reaches through another header, or already has, is not added again
        os.makedirs(os.path.join(self.dir.name, "include/psyq"))
        open(os.path.join(self.dir.name, "include/psyq/libgpu.h"), "w").write("typedef int DR_MODE;\n")
        open(os.path.join(self.dir.name, "include/common.h"), "w").write('#include "types.h"\n')
        open(os.path.join(self.dir.name, "include/types.h"), "w").write("")
        open(self.cand, "w").write('#include "common.h"\n#include "types.h"\n#include "psyq/libgpu.h"\n'
                                   '#include "dat00/sys.h"\n#include "dat00/hud.h"\n\n'
                                   "void func_80020000(void) { }\n")
        integrate.PLACED.clear()
        integrate.apply("func_80020000", self.cand, integrate.Files(), [], "dat00")
        a = self.read("src/dat00/a.c")
        self.assertTrue(a.startswith('#include "common.h"\n#include "dat00/structs.h"\n'
                                     '#include "dat00/hud.h"\n#include "dat00/sys.h"\n'
                                     '#include "dat00/functions.h"\n#include "psyq/libgpu.h"\n\n'
                                     "void func_80020000"), a)
        self.assertEqual([(k, n) for k, n, _, _ in integrate.PLACED],
                         [("#include", "psyq/libgpu.h"), ("#include", "dat00/hud.h")])

    def test_no_header_fits(self):
        open(self.cand, "w").write(self.CAND.replace("hud_shared", "D_80030000"))
        b = self.FILES["src/dat00/b.c"].replace("hud_shared", "D_80030000")
        open(os.path.join(self.dir.name, "src/dat00/b.c"), "w").write(b)
        files = integrate.Files()
        with self.assertRaisesRegex(ValueError, "decl_headers"):
            integrate.apply("func_80020000", self.cand, files, [], "dat00", share_globals=True)
        files.undo()
        self.assertEqual(self.read("src/dat00/b.c"), b)
        # without sharing no header is needed: the unit declares it
        integrate.apply("func_80020000", self.cand, integrate.Files(), [], "dat00")
        self.assertIn("extern int D_80030000;", self.read("src/dat00/a.c"))


if __name__ == "__main__":
    unittest.main()
