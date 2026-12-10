#!/usr/bin/env python3
"""Checks of tools/tags.py and of the parked-row tag syntax:  python3 tools/tests/test_tags.py"""
import os
import sys
import tempfile
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import tags  # noqa: E402
import batch  # noqa: E402
import rename  # noqa: E402


def lint(text, rel="src/x.c", allow=()):
    return [(l, k) for l, k, _ in tags.lint_source(tags.Source(text), rel, list(allow))]


class Parse(unittest.TestCase):
    def test_tag_kinds_and_reasons(self):
        src = tags.Source(
            "void f(void)\n{\n"
            "    int pad[2]; /* FAKE(pad): frame size */\n"
            "    /* ALIAS: second name for D_800B8000,\n       clean fix: one declaration */\n"
            "    extern int x __asm__(\"D_800B8000\");\n"
            "    /* a plain comment */\n"
            "}\n")
        self.assertEqual([(s, k, r) for s, e, k, r in src.tags],
                         [(3, "pad", "frame size"),
                          (4, "ALIAS", "second name for D_800B8000, clean fix: one declaration")])
        self.assertEqual(src.func_at(3), "f")

    def test_tag_must_open_the_comment(self):
        src = tags.Source("/* see FAKE(pad): not a tag */\n/* FAKE(bogus): no */\n")
        self.assertEqual(src.tags, [])

    def test_functions_skip_initializers_and_structs(self):
        src = tags.Source("int a[2] = { 1, 2 };\ntypedef struct { int x; } S;\n"
                          "int g(int n)\n{\n    return n;\n}\n")
        self.assertEqual([f[0] for f in src.funcs], ["g"])

    def test_strings_and_comments_do_not_confuse_braces(self):
        src = tags.Source('void f(void)\n{\n    char *s = "}{";\n    /* } */\n}\nvoid g(void)\n{\n}\n')
        self.assertEqual([f[0] for f in src.funcs], ["f", "g"])

    def test_branches_of_a_conditional_are_alternatives(self):
        """A function whose braces are split over #if branches closes once,
        so what follows it at file scope is not taken for its locals."""
        src = tags.Source("void f(int a)\n{\n#ifdef X\n    if (a) {\n        g();\n#else\n"
                          "    if (!a) {\n#endif\n    }\n}\nchar s[] = \"x\";\nvoid h(void)\n{\n}\n")
        self.assertEqual([(f[0], f[1], f[2]) for f in src.funcs], [("f", 2, 10), ("h", 13, 14)])


    def test_condition_written_in_two_branches_opens_one_block(self):
        src = tags.Source("void f(void)\n{\n#ifdef A\n    if (a) {\n#else\n    if (b) {\n#endif\n"
                          "        g();\n    }\n}\n#ifdef A\nconst char s[] = \"x\";\n#else\n"
                          "void h(void)\n{\n}\n#endif\n")
        self.assertEqual(src.funcs, [("f", 2, 10), ("h", 15, 16)])


class Lint(unittest.TestCase):
    BODY = "void f(void)\n{\n%s\n}\n"

    def test_unprototyped_named_declaration(self):
        for t in ("extern int printf();", "void PAD_init();", "    extern int CD_vol();"):
            self.assertEqual(lint("%s\n" % t), [(1, "proto-named")], t)
        self.assertEqual(lint(self.BODY % "    extern int g();"), [(3, "proto-named")])
        self.assertEqual(lint("extern int func_80012345();\n"), [(1, "proto")])
        self.assertEqual(lint("/* PROTO: callers pass 1 */\nextern int printf();\n"), [])
        self.assertEqual(lint("extern int printf(); /* PROTO: variadic */\n"), [])
        # prototyped, calls and returns are not declarations
        for t in ("extern int printf(char *fmt, ...);", "extern void f(void);"):
            self.assertEqual(lint(t + "\n"), [], t)
        self.assertEqual(lint(self.BODY % "    foo();\n    else bar();\n    return baz();"), [])

    def test_named_unprototyped_is_a_warning_not_a_failure(self):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as d:
            old = tags.REPO
            tags.REPO = d
            os.makedirs(os.path.join(d, "src"))
            open(os.path.join(d, "src", "a.c"), "w").write("extern int printf();\n")
            args = type("A", (), {"drafts": False, "program": None})()
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out):
                    rc = tags.lint(args)
                with open(os.path.join(d, "src", "a.c"), "a") as f:
                    f.write("void f(void)\n{\n    int x;\n    x |= 0;\n}\n")
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    rc2 = tags.lint(args)
            finally:
                tags.REPO = old
            self.assertEqual(rc, 0)
            self.assertIn("WARN", out.getvalue())
            self.assertEqual(rc2, 1)

    def test_drafts_option_lists_and_never_fails(self):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as d:
            old = tags.REPO
            tags.REPO = d
            os.makedirs(os.path.join(d, "drafts"))
            os.makedirs(os.path.join(d, "src"))
            open(os.path.join(d, "drafts", "f.c"), "w").write(
                "void f(void)\n{\n    int x;\n    x |= 0;\n}\n")
            out = io.StringIO()
            old_argv = sys.argv
            sys.argv = ["tags.py", "--drafts"]
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                    rc = tags.main()
            finally:
                tags.REPO = old
                sys.argv = old_argv
            self.assertEqual(rc, 0)
            self.assertIn("drafts/f.c:4", out.getvalue())

    def test_noop_statements(self):
        for t in ("x |= 0;", "x &= ~0;", "x *= 1;", "x <<= 0;"):
            self.assertEqual(lint(self.BODY % ("    int x = 1;\n    " + t + "\n    return x;")), [(4, "noop")], t)
        self.assertEqual(lint(self.BODY % "    int x = 1;\n    x |= 0; /* FAKE(expr): keeps the or */\n    return x;"), [])
        self.assertEqual(lint(self.BODY % "    int x = 1;\n    x |= 8;\n    x *= 10;\n    return x;"), [])

    def test_untagged_pad_array(self):
        self.assertEqual(lint(self.BODY % "    int pad[2];"), [(3, "pad")])

    def test_tag_same_line_line_above_and_multiline_above(self):
        self.assertEqual(lint(self.BODY % "    int pad[2]; /* FAKE(pad): frame size */"), [])
        self.assertEqual(lint(self.BODY % "    /* FAKE(pad): frame size */\n    int pad[2];"), [])
        self.assertEqual(lint(self.BODY % "    /* FAKE(pad): frame\n       size */\n    int pad[2];"), [])

    def test_unused_local(self):
        self.assertEqual(lint(self.BODY % "    int a, b;\n    b = 1;"), [(3, "unused")])
        self.assertEqual(lint(self.BODY % "    int a;\n    a = 1;"), [])

    def test_local_used_only_by_a_macro(self):
        text = "#define W(o) (*(int *)(w + (o)))\nvoid f(void)\n{\n    char *w;\n    W(0) = 1;\n}\n"
        self.assertEqual(lint(text), [])

    def test_local_struct_members_are_not_locals(self):
        text = self.BODY % "    struct {\n        int a;\n        char pad[4];\n    } P;\n    P.a = 1;"
        self.assertEqual(lint(text), [])

    def test_declaration_statements_are_not_locals(self):
        self.assertEqual(lint(self.BODY % "    return 1;\n    goto x;"), [(4, "goto")])

    def test_while0_and_its_do_line(self):
        self.assertEqual(lint(self.BODY % "    do { } while (0);"), [(3, "while0")])
        self.assertEqual(lint(self.BODY % "    do { } while (0); /* FAKE(block): weight */"), [])
        multi = self.BODY % "    do { /* FAKE(block): weight */\n        x = 1;\n    } while (0);"
        self.assertEqual(lint(multi), [])
        self.assertEqual(lint(self.BODY % "    do {\n        x = 1;\n    } while (0);"),
                         [(5, "while0")])

    def test_macro_bodies_are_skipped(self):
        text = "#define M(x) \\\n    do { x; } while (0)\n" + self.BODY % "    M(1);"
        self.assertEqual(lint(text), [])

    def test_goto_needs_one_tag_per_function(self):
        body = "    /* FAKE(goto): shapes the loop */\n    goto a;\n  a:\n    goto a;"
        self.assertEqual(lint(self.BODY % body), [])
        two = (self.BODY % "    goto a;\n  a:\n    goto a;")
        self.assertEqual([l for l, k in lint(two)], [3, 5])
        both = "void f(void)\n{\n    goto a; /* FAKE(goto): x */\n a:;\n}\nvoid g(void)\n{\n    goto b;\n b:;\n}\n"
        self.assertEqual(lint(both), [(8, "goto")])

    def test_volatile_cast_of_a_register_address_is_not_a_form(self):
        """`(volatile T *)0x1F80...` types a hardware register; it steers nothing."""
        self.assertEqual(lint("volatile unsigned int *gp0 = (volatile unsigned int *)0x1F801810;\n"), [])
        self.assertEqual(len(lint("void f(int *p)\n{\n    *(volatile int *)p = 1;\n}\n")), 1)

    def test_volatile_and_asm_runs(self):
        run = "    *(volatile int *)p = 1;\n    *(volatile int *)q = 2;"
        self.assertEqual([l for l, k in lint(self.BODY % run)], [3, 4])
        self.assertEqual(lint(self.BODY % ("    /* FAKE(expr): hardware order */\n" + run)), [])
        self.assertEqual(lint(self.BODY % '    __asm__("");'), [(3, "asm")])
        self.assertEqual(lint(self.BODY % '    __asm__(""); /* FAKE(asm): barrier */'), [])

    def test_port_forms_that_hide_asm_or_a_second_name(self):
        """HARD_REG and PART_ASM_NAME are __asm__ in the matching build;
        PART_NAME names part of an object (an ALIAS)."""
        self.assertEqual(lint(self.BODY % '    register int v HARD_REG("$2");'), [(3, "asm")])
        self.assertEqual(lint(self.BODY % '    /* FAKE(asm): v in $v0 */\n'
                                          '    register int v HARD_REG("$2");'), [])
        parts = ("PART_NAME(int, a_y, &a.y);\nPART_NAME(int, a_z, &a.z);\n"
                 'PART_ASM_NAME(int, a_w, "a", &a);\n')
        self.assertEqual(lint(parts), [(1, "alias"), (2, "alias"), (3, "asm")])
        self.assertEqual(lint("/* ALIAS: a's fields apart */\n" + parts), [])
        self.assertEqual(lint("int SCRATCHPAD_user(void)\n{\n    return *(short *)SCRATCHPAD(0x80);\n}\n"), [])

    def test_section_attribute(self):
        attr = 'char s[8] __attribute__((section(".data"))) = { 1 };\n'
        self.assertEqual(lint(attr), [(1, "section")])
        self.assertEqual(lint("/* FAKE(section): in .data */\n" + attr), [])
        src = tags.Source("/* FAKE(section): in .data */\n" + attr)
        self.assertEqual([(s, k) for s, e, k, r in src.tags], [(1, "section")])

    def test_cleared_section_attribute(self):
        attr = 'char x[4] __attribute__((section(".sbss")));\n'
        self.assertEqual(lint(attr), [(1, "link")])
        self.assertEqual(lint("/* FAKE(link): the commons in the linker's order */\n" + attr), [])
        src = tags.Source("/* FAKE(link): the commons in the linker's order */\n" + attr)
        self.assertEqual([(s, k) for s, e, k, r in src.tags], [(1, "link")])

    def test_unprototyped_func_declarations(self):
        self.assertEqual(lint("extern int func_80012345();\n"), [(1, "proto")])
        self.assertEqual(lint("extern int func_80012345(); /* PROTO: callers pass 1 */\n"), [])
        self.assertEqual(lint("extern int func_80012345(void);\nvoid f(void)\n{\n    func_80012345();\n}\n"), [])

    def test_allowlist(self):
        allow = [("src/*.c", tags.re.compile(r"while \(0\)"), "macro")]
        self.assertEqual(lint(self.BODY % "    do { } while (0);", allow=allow), [])
        self.assertEqual(lint(self.BODY % "    do { } while (0);", rel="include/x.h", allow=allow),
                         [(3, "while0")])


class PerFrame(unittest.TestCase):
    TEXT = ("/* PERFRAME(step): position += velocity, once a step. */\n"   # 1
            "void move(int *p)\n{\n    p[0] += p[3];\n}\n"                # 2-5
            "void tick(Thing *t)\n{\n"                                     # 6-7
            "    if (t->live) {\n"                                          # 8
            "        /* PERFRAME(timer): its age, one a step;\n"            # 9
            "           it ends at 30. */\n"                                # 10
            "        t->age++;\n"                                           # 11
            "        if (t->age == 30) t->live = 0;\n"                      # 12
            "    }\n"                                                       # 13
            "    t->hold_timer--;\n"                                        # 14
            "    if ((frame_count & 7) == 0) t->x = rand();\n"              # 15
            "    t->y += (t->goal - t->y) >> 3;\n"                          # 16
            "    for (i = 0; i < n; i++) list_frame[i] = 0;\n"              # 17
            "    things_count++;\n"                                         # 18
            "    /* PERFRAME(often): not a kind */\n"                       # 19
            "}\n")

    def test_tags_kinds_and_scope(self):
        src = tags.Source(self.TEXT)
        self.assertEqual([(s, e, k) for s, e, k, _ in src.perframe], [(1, 1, "step"), (9, 10, "timer")])
        self.assertEqual(src.perframe[1][3], "its age, one a step; it ends at 30.")
        self.assertEqual(src.perframe_bad, [(19, "often")])
        # above a function: that function; in a block: the rest of the block
        self.assertEqual(src.perframe_scope(1, 1), (1, 5))
        self.assertEqual(src.perframe_scope(9, 10), (9, 13))
        # steering tags do not see them
        self.assertEqual(src.tags, [])

    def test_candidates(self):
        src = tags.Source(self.TEXT)
        got = [(l, p) for l, p, _ in tags.perframe_candidates(src, ["frame_count"], ["rand"])]
        self.assertEqual(got, [(14, "countdown"), (15, "count"), (15, "random"), (16, "ease")])
        # without the project's step counts, only the patterns
        got = [(l, p) for l, p, _ in tags.perframe_candidates(src, [], [])]
        self.assertEqual(got, [(14, "countdown"), (16, "ease")])

    def test_steps_by_one(self):
        def hits(line):
            src = tags.Source("void f(T *p)\n{\n    %s\n}\n" % line)
            return [p for _, p, _ in tags.perframe_candidates(src, [], [])]
        for line in ("--p->step_timer;", "p->m.life -= 1;", "wait_frames += 1;", "if (--t->delay < 0) g();"):
            self.assertEqual(hits(line), ["countdown"], line)
        for line in ("p->count++;", "t->hold_timer -= 10;", "x = a->time + 1;", "p->speed++;"):
            self.assertEqual(hits(line), [], line)

    def run_main(self, argv, files):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as d:
            for rel, text in files.items():
                os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
                with open(os.path.join(d, rel), "w") as f:
                    f.write(text)
            old, old_argv = tags.REPO, sys.argv
            tags.REPO, sys.argv = d, ["tags.py"] + argv
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out):
                    rc = tags.main()
            finally:
                tags.REPO, sys.argv = old, old_argv
        return rc, out.getvalue()

    def test_listing_and_counts(self):
        files = {"src/dat00/a.c": self.TEXT.replace("    /* PERFRAME(often): not a kind */\n", ""),
                 "src/dat00/b.c": "void f(void)\n{\n    /* PERFRAME(every): every 8th step */\n    g();\n}\n"}
        rc, out = self.run_main(["--perframe"], files)
        self.assertEqual(rc, 0)
        self.assertEqual(out.splitlines(), [
            "src/dat00/a.c:1 PERFRAME(step) move position += velocity, once a step.",
            "src/dat00/a.c:9 PERFRAME(timer) tick its age, one a step; it ends at 30.",
            "src/dat00/b.c:3 PERFRAME(every) f every 8th step"])
        rc, out = self.run_main(["--perframe", "--kind", "timer"], files)
        self.assertEqual(len(out.splitlines()), 1)
        rc, out = self.run_main(["--perframe", "--count"], files)
        self.assertEqual(out.splitlines(), [
            "    1  PERFRAME(step)", "    1  PERFRAME(timer)", "    1  PERFRAME(every)",
            "    3  total, in 2 files",
            "    2  src/dat00/a.c (step 1, timer 1)", "    1  src/dat00/b.c (every 1)"])
        rc, out = self.run_main(["--perframe", "--candidates"], files)
        self.assertEqual(rc, 0)
        self.assertIn("src/dat00/a.c:14 candidate(countdown) tick t->hold_timer--;", out)
        self.assertIn("candidate(random)", out)   # rand, the default

    def test_lint_fails_on_an_unknown_kind(self):
        rc, out = self.run_main(["--lint"], {"src/a.c": "void f(void)\n{\n    /* PERFRAME(often): x */\n}\n"})
        self.assertEqual(rc, 1)
        self.assertIn("src/a.c:3: perframe-kind: PERFRAME(often)", out)
        rc, _ = self.run_main(["--lint"], {"src/a.c": "void f(void)\n{\n    /* PERFRAME(timer): x */\n}\n"})
        self.assertEqual(rc, 0)


class Parked(unittest.TestCase):
    ROWS = ("# header\n"
            "dat00  3F24  func_80027C68  611 words, nearly there [pass:opus-structure] [pass:fable]\n"
            "main A014 SetGeomOffset  hand-written assembly [asm:handwritten]\n"
            "dat00 70DCC func_8009CCB8 LEAD(func_80044F84): write the read as a member\n")

    def test_rows_and_tags(self):
        rows = tags.parked_rows(self.ROWS)
        self.assertEqual([(p, f, t) for p, f, t, _ in rows],
                         [("dat00", "func_80027C68", ["pass:opus-structure", "pass:fable"]),
                          ("main", "SetGeomOffset", ["asm:handwritten"]),
                          ("dat00", "func_8009CCB8", [])])

    def test_rename_follows_a_function_in_a_lead(self):
        row = "dat00 70DCC func_8009CCB8 LEAD(func_80044F84): a member [pass:fable]"
        self.assertEqual(rename.sub_word(row, "func_80044F84", "DrawPanel"),
                         "dat00 70DCC func_8009CCB8 LEAD(DrawPanel): a member [pass:fable]")

    def run_main(self, argv, root):
        import contextlib
        import io
        old, old_argv = tags.REPO, sys.argv
        tags.REPO, sys.argv = root, ["tags.py"] + argv
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                rc = tags.main()
        finally:
            tags.REPO, sys.argv = old, old_argv
        return rc, out.getvalue()

    def test_parked_and_stubs_without_the_list_say_so(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src"))
            for argv in (["--parked"], ["--stubs"], ["--stubs", "--list"]):
                rc, out = self.run_main(argv, d)
                self.assertEqual(rc, 0, argv)
                self.assertIn("no parked list", out, argv)

    def test_lint_needs_no_parked_list(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src"))
            open(os.path.join(d, "src", "a.c"), "w").write("void f(void)\n{\n}\n")
            rc, _ = self.run_main(["--lint"], d)
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
