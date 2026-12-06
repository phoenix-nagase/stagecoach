#!/usr/bin/env python3
"""Checks of tools/structs.py on synthetic sources (no game data, no period
toolchain; the AST tests need the host clang and skip without it):
python3 tools/tests/test_structs.py"""
import argparse
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import structs  # noqa: E402

DUMP = """
*** Dumping AST Record Layout
         0 | Req
         0 |   unsigned int * entry
         4 |   int mode
         8 |   int dest
           | [sizeof=12, align=4]

*** Dumping AST Record Layout
         0 | Obj
         0 |   short x
         2 |   char[3] c
         8 |   struct Inner in
         8 |     int a
        12 |     short b
        16 |   Req[2] r
     40:0-3 |   unsigned int bf
           | [sizeof=44, align=4]
"""

SOURCE = r"""
typedef struct { int a; int b; short c; short d; int arr[4]; } S;
typedef struct { S *s; int n; } Holder;

int f(char *p) {
    return *(int *)(p + 4) + *(short *)(p + 10) + ((int *)p)[3];
}

int g(char *p, int *w, Holder *h) {
    *(int *)(p + 4) = 1;
    p[0] = 2;
    return *(unsigned char *)(w + 2) + h->s->b + h->n;
}

int k(char *p, int i) {
    return ((int *)p)[i * 3];
}

typedef struct { int *ptr; int arr[2]; } PA;

int m(PA *q) {
    return q->ptr[1] + q->arr[1];
}
"""


class Types(unittest.TestCase):
    def test_canon(self):
        self.assertEqual(structs.canon("const u32 *"), "unsigned int*")
        self.assertEqual(structs.canon("struct Foo"), "Foo")
        self.assertEqual(structs.canon("long"), "int")
        self.assertEqual(structs.canon("void (*)(int)"), "fnptr")

    def test_arrays_and_sizes(self):
        self.assertEqual(structs.parse_array("short[8][2]"), ("short", [8, 2]))
        self.assertIsNone(structs.parse_array("int"))
        self.assertEqual(structs.sizeof("u16[3]", {}), 6)
        self.assertEqual(structs.sizeof("char *", {}), 4)

    def test_compatible(self):
        self.assertTrue(structs.compatible("s16", "short"))
        self.assertFalse(structs.compatible("short", "unsigned short"))
        self.assertTrue(structs.compatible("void *", "int *"))
        self.assertFalse(structs.compatible("int *", "int"))


class Layouts(unittest.TestCase):
    def setUp(self):
        self.r = structs.parse_layouts(DUMP)

    def test_parse(self):
        self.assertEqual(self.r["Req"].size, 12)
        obj = self.r["Obj"]
        self.assertEqual(obj.size, 44)
        paths = [(f.path, f.offset) for f in obj.fields]
        self.assertIn(("in.a", 8), paths)
        self.assertIn(("in.b", 12), paths)
        self.assertEqual([f.bits for f in obj.fields if f.path == "bf"], ["0-3"])
        self.assertFalse(next(f for f in obj.fields if f.path == "in").leaf)

    def test_find_field(self):
        ff = structs.find_field
        self.assertEqual(ff(self.r, "Obj", 0, 2, "short"), "x")
        self.assertEqual(ff(self.r, "Obj", 3, 1, "char"), "c[1]")
        self.assertEqual(ff(self.r, "Obj", 12, 2, "s16"), "in.b")
        self.assertEqual(ff(self.r, "Obj", 32, 4, "int"), "r[1].mode")
        self.assertEqual(ff(self.r, "Obj", 16, 4, "unsigned int *"), "r[0].entry")
        self.assertIsNone(ff(self.r, "Obj", 0, 2, "unsigned short"))   # sign differs
        self.assertIsNone(ff(self.r, "Obj", 8, 2, "short"))            # width differs
        self.assertIsNone(ff(self.r, "Obj", 40, 4, "unsigned int"))    # bitfield


class Dups(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        for sub in ("include/a", "include/b", "src"):
            os.makedirs(os.path.join(d, sub))
        self.write("include/a/structs.h", "typedef struct { int a; int b; } Same;\n"
                   "typedef struct Tagged { int q; int r; } Tagged;\n"
                   "typedef struct { short x; short y; } Pt;\n"
                   "typedef struct { u32 *p; int b; int c; } Req;\n")
        self.write("include/b/structs.h", "typedef struct {\n    int a; /* x */\n    int b;\n} Same;\n"
                   "typedef struct { short x, y; char pad[4]; } Pt;\n"
                   "typedef struct { s16 u; s16 v; } Uv;\n")
        self.write("src/t.c", "typedef struct { int a, b, c; } Triple;\n"
                   "extern struct Tagged { int q; int r; } var;\n"
                   "struct Pt { long z; };\n"
                   "void f(void) { struct { int q; } local; }\n")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        with open(os.path.join(self.tmp.name, rel), "w") as f:
            f.write(text)

    def test_fields_of(self):
        self.assertEqual(structs.fields_of("unsigned char pad[4]; int f0, *p; unsigned int len : 28; "
                                           "struct { int a; short b; } in; void (*fn)(int);"),
                         [("unsigned char", ("4",), None), ("int", (), None), ("int*", (), None),
                          ("unsigned int", (), "28"), ("{int;short}", (), None), ("fnptr", (), None)])

    def test_names(self):
        defs, names, differ = structs.find_dups(self.tmp.name)
        self.assertEqual(sorted(names), ["Pt", "Same", "struct Tagged"])   # struct Pt is another namespace
        self.assertIn("src/t.c", [f for f, _, _ in names["struct Tagged"]])
        self.assertEqual(differ, {"Pt"})
        self.assertNotIn("local", [d[0] for d in defs])
        lines = {(d[0], d[1]): d[2] for d in defs}
        self.assertEqual(lines[("Same", "include/b/structs.h")], 1)
        self.assertEqual(lines[("Uv", "include/b/structs.h")], 6)   # after a comment's lines

    def test_one_definition_two_keys(self):
        import io, contextlib
        out = io.StringIO()
        old = structs.REPO
        structs.REPO = self.tmp.name
        try:
            with contextlib.redirect_stdout(out):
                structs.cmd_dups(argparse.Namespace(layout=False))
        finally:
            structs.REPO = old
        self.assertIn("Tagged (include/a/structs.h:2)", out.getvalue())
        self.assertNotIn("struct Tagged (include/a/structs.h:2)", out.getvalue())

    def test_layout_groups(self):
        defs, _, _ = structs.find_dups(self.tmp.name)
        sigs = {d[0]: structs.layout_sig(d[3], {}) for d in defs}
        self.assertEqual(sigs["Req"], sigs["Triple"])        # pointer counts as a word
        self.assertEqual(sigs["Uv"], ((0, 2), (2, 2)))


def clang_missing():
    return shutil.which("clang") is None


@unittest.skipIf(clang_missing(), "needs the host clang")
class Ast(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = structs.REPO
        structs.REPO = self.tmp.name
        os.makedirs(os.path.join(self.tmp.name, "src"))
        self.path = "src/t.c"
        with open(os.path.join(self.tmp.name, self.path), "w") as f:
            f.write(SOURCE)

    def tearDown(self):
        structs.REPO = self.old
        self.tmp.cleanup()

    def read(self):
        with open(os.path.join(self.tmp.name, self.path)) as f:
            return f.read()

    def test_offsets(self):
        u = structs.Unit(self.path)
        fns = {fn.name: fn for fn in u.functions}
        self.assertEqual(sorted(fns), ["f", "g", "k", "m"])
        f = [(a.base, a.offset, a.width, a.how) for a in fns["f"].accesses]
        self.assertEqual(sorted(f), [("p", 4, 4, "load"), ("p", 10, 2, "load"), ("p", 12, 4, "load")])
        g = {(a.base, a.offset, a.kind, a.how) for a in fns["g"].accesses}
        self.assertIn(("p", 4, "deref", "store"), g)
        self.assertIn(("p", 0, "index", "store"), g)
        self.assertIn(("w", 8, "deref", "load"), g)                # int * + 2 is 8 bytes
        self.assertIn(("h->s", 4, "field", "load"), g)
        self.assertIn(("h", 4, "field", "load"), g)
        m = sorted((a.base, a.offset, a.kind, a.field) for a in fns["m"].accesses)
        self.assertEqual(m, [("q", 0, "field", "PA.ptr"), ("q", 8, "field", "PA.arr[1]"),
                             ("q->ptr", 4, "index", None)])       # a pointer member's subscript is new memory
        k = fns["k"].accesses[0]
        self.assertTrue(k.indexed)
        self.assertEqual(k.stride, 12)

    def retype(self, **kw):
        a = dict(file=self.path, type="S", base=["p"], func=None, declare=False,
                 dry_run=False, verbose=False, max_compiles=50, region="usa")
        a.update(kw)
        structs.cmd_retype(argparse.Namespace(**a))

    def test_retype_declare(self):
        calls = []
        real = structs.assemble
        structs.assemble = lambda path, region: calls.append(1) or "same"
        try:
            self.retype(func=["f"], declare=True)
        finally:
            structs.assemble = real
        src = self.read()
        self.assertIn("int f(S *p) {", src)
        self.assertIn("return p->b + p->d + p->arr[0];", src.replace("\n    ", " "))
        self.assertIn("*(int *)(p + 4) = 1;", src)                 # g was not asked for

    def test_retype_declare_lists_prototypes(self):
        os.makedirs(os.path.join(self.tmp.name, "include"))
        with open(os.path.join(self.tmp.name, "include", "functions.h"), "w") as f:
            f.write("extern int f(char *p);\nextern int g(char *p, int *w);\n")
        real = structs.assemble
        structs.assemble = lambda path, region: "same"
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                self.retype(func=["f"], declare=True)
        finally:
            structs.assemble = real
        text = out.getvalue()
        self.assertIn("prototype include/functions.h:1: extern int f(char *p);", text)
        self.assertNotIn("functions.h:2", text)

    def test_retype_leaves_a_name_shared_by_two_variables(self):
        with open(os.path.join(self.tmp.name, self.path), "w") as f:
            f.write("typedef struct { int a; int b; } S;\n"
                    "int two(char *x, int *y) {\n"
                    "    int r = 0;\n"
                    "    { char *v = x; r += *(int *)(v + 4); }\n"
                    "    { int *v = y; r += *(int *)((char *)v + 4); }\n"
                    "    return r;\n}\n")
        real = structs.assemble
        structs.assemble = lambda path, region: "same"
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                self.retype(base=["v"])
        finally:
            structs.assemble = real
        self.assertNotIn("->b", self.read())
        self.assertIn("2 variables named v in two", out.getvalue())

    def test_retype_reverts(self):
        real = structs.assemble

        def fake(path, region):
            return "diff" if "->d" in self.read() else "same"
        structs.assemble = fake
        try:
            self.retype(func=["f"])
        finally:
            structs.assemble = real
        src = self.read()
        self.assertIn("((S *)p)->b", src)
        self.assertIn("((S *)p)->arr[0]", src)
        self.assertIn("*(short *)(p + 10)", src)                  # kept as it was

    def test_retype_leaves_mismatches(self):
        structs.assemble, real = (lambda path, region: "same"), structs.assemble
        try:
            self.retype(func=["g"], declare=True)
        finally:
            structs.assemble = real
        src = self.read()
        self.assertIn("((S *)p)->b = 1;", src)
        self.assertIn("p[0] = 2;", src)                            # char store: no char field at 0
        self.assertIn("int g(char *p,", src)                       # p has another use: not declared


class Propose(unittest.TestCase):
    def test_typedef(self):
        A = structs.Access
        rows = {(0, False): [("f", A(width=4, ctype="int", how="load", field=None))],
                (8, False): [("f", A(width=2, ctype="short", how="store", field=None)),
                             ("g", A(width=2, ctype="unsigned short", how="load", field=None))],
                (12, True): [("f", A(width=4, ctype="int", how="load", field=None))]}
        text = structs.propose("Rec", rows, {})
        self.assertIn("    int f0;", text)
        self.assertIn("    unsigned char pad4[0x4];", text)
        self.assertIn("short f8; /* also unsigned short (2) */", text)
        self.assertIn("} Rec; /* at least 0xA bytes */", text)


HEADER = """typedef struct {
    int flags;
    int f4;                 /* see f8 */
    int f8;
    struct { short a; short f4; } in;
} Hud;

typedef struct { int f4; int f8; } Other;

struct Tagged { int f0; int keep; };

#define HUD_F8(h) ((h)->f8)
#define ANY_F4(p) ((p)->f4)
"""

UNIT = """#include "dat00/structs.h"

extern Hud *hud;
extern Other *oth;

int read_both(void) {
    int s = hud->f4 + oth->f4 + hud->in.f4;
    hud->f4 = 3;
    hud->f8++;
    s += HUD_F8(hud) + ANY_F4(hud) + ANY_F4(oth);
#ifdef REGION_JPN
    s += hud->f8 * 2;
#endif
    return s;
}

int tag(struct Tagged *t) { return t->f0; }
"""

DRAFT = """#include "dat00/structs.h"
int draft(Hud *h) { return h->f8 + ((Other *)h)->f8; }
"""


@unittest.skipIf(clang_missing(), "needs the host clang")
class RenameField(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = structs.REPO
        structs.REPO = self.tmp.name
        for rel, text in (("include/dat00/structs.h", HEADER), ("src/dat00/hud.c", UNIT),
                          ("drafts/draft.dat00.c", DRAFT)):
            os.makedirs(os.path.dirname(os.path.join(self.tmp.name, rel)), exist_ok=True)
            with open(os.path.join(self.tmp.name, rel), "w") as f:
                f.write(text)

    def tearDown(self):
        structs.REPO = self.old
        self.tmp.cleanup()

    def read(self, rel):
        with open(os.path.join(self.tmp.name, rel)) as f:
            return f.read()

    def rename(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = structs.main(["rename-field", "-j", "2"] + list(argv))
        return rc, out.getvalue()

    def test_index(self):
        ix = structs.FieldIndex(structs.c_files(), structs.REGIONS)
        hud = ix.record_named("Hud", "dat00")
        self.assertEqual(len(hud), 1)
        paths = sorted(ix.fields[k].path for k in hud[0].fields)
        self.assertEqual(paths, ["f4", "f8", "flags", "in", "in.a", "in.f4"])
        f8 = ix.field(hud[0], "f8")
        hows = sorted(r.how for r in ix.refs[f8])
        # f8++, the macro, the JPN-only line and the draft
        self.assertEqual(hows, ["read", "read", "read", "update"])
        self.assertEqual(len(ix.record_named("Tagged", "dat00")), 1)   # a tag alone

    def test_type_aware(self):
        rc, out = self.rename("Hud", "f8", "msg_frames")
        self.assertEqual(rc, 0, out)
        h = self.read("include/dat00/structs.h")
        self.assertIn("    int msg_frames;\n", h)
        self.assertIn("int f4;                 /* see msg_frames */", h)  # its struct's comments
        self.assertIn("typedef struct { int f4; int f8; } Other;", h)      # not Other's
        self.assertIn("#define HUD_F8(h) ((h)->msg_frames)", h)          # a macro only Hud reaches
        u = self.read("src/dat00/hud.c")
        self.assertIn("hud->msg_frames++;", u)
        self.assertIn("s += hud->msg_frames * 2;", u)                    # under #ifdef REGION_JPN
        d = self.read("drafts/draft.dat00.c")
        self.assertIn("return h->msg_frames + ((Other *)h)->f8;", d)

    def test_comment_column(self):
        rc, out = self.rename("Hud", "f4", "timer")
        # ANY_F4 also reaches Other.f4: refused, nothing written
        self.assertEqual(rc, 1)
        self.assertIn("refused", out)
        self.assertIn("Other.f4", out)
        self.assertNotIn("timer", self.read("include/dat00/structs.h"))

    def test_table_and_macro_shared(self):
        table = os.path.join(self.tmp.name, "names.txt")
        with open(table, "w") as f:
            f.write("# a comment\n"
                    "dat00 Hud f4 timer  # LIKELY: why\n"
                    "dat00 Other f4 timer\n"
                    "dat00 Hud in.f4 half\n"
                    "dat00 Tagged f0 count\n")
        rc, out = self.rename("--table", table)
        self.assertEqual(rc, 0, out)
        h = self.read("include/dat00/structs.h")
        self.assertIn("    int timer;              /* see f8 */", h)          # the comment keeps its column
        self.assertIn("typedef struct { int timer; int f8; } Other;", h)
        self.assertIn("struct { short a; short half; } in;", h)
        self.assertIn("#define ANY_F4(p) ((p)->timer)", h)
        self.assertIn("struct Tagged { int count; int keep; };", h)
        u = self.read("src/dat00/hud.c")
        self.assertIn("int s = hud->timer + oth->timer + hud->in.half;", u)
        self.assertIn("return t->count;", u)

    def test_refusals(self):
        table = os.path.join(self.tmp.name, "names.txt")
        with open(table, "w") as f:
            f.write("dat00 Hud f8 flags\n"          # another field's name
                    "dat00 Hud flags Flags\n"       # not lower snake_case
                    "dat00 Hud in.a f1C\n"          # a placeholder
                    "dat00 Hud f8 HUD_F8\n"
                    "dat00 Nope f8 x\n"
                    "dat00 Other f8 ANY_F4\n")
        rc, out = self.rename("--table", table, "--dry-run")
        self.assertEqual(rc, 1, out)
        self.assertIn("(field in use)", out)
        self.assertIn("(bad form)", out)
        self.assertIn("0 definitions of Nope", out)
        self.assertIn("asked twice", out)
        self.assertIn("nothing to rename", out)

    def test_field_check(self):
        self.assertEqual(structs.check_field_name("timer", "f4", {"flags"}, set()), "ok")
        self.assertEqual(structs.check_field_name("fade", "f4", set(), set()), "ok")
        self.assertEqual(structs.check_field_name("f1c", "f4", set(), set()), "bad form")
        self.assertEqual(structs.check_field_name("pad_2", "f4", set(), set()), "bad form")
        self.assertEqual(structs.check_field_name("int", "f4", set(), set()), "bad form")
        self.assertEqual(structs.check_field_name("x", "f4", set(), {"x"}), "a macro's name")


if __name__ == "__main__":
    unittest.main()
