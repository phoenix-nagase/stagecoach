"""tools/decls.py: the top-level declarations of a program's headers of
globals, and where they are used."""
import os
import sys
import tempfile
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import decls  # noqa: E402

HEADER = """#ifndef V_H
#define V_H
extern int a; /* a trailing comment */
extern struct Rec {
    unsigned long tag;
    short x0;
};
struct Inline { int w[6]; };
extern struct { int x; int y; } pos;
extern struct Rec *recs[4];
extern struct { struct { int in1; } inner; int in2; } nested;
typedef struct { int q; } T;
int common_b;
/* extern int in_a_comment; */
#ifdef REGION_X
extern char *only_x[8]; /* only one release */
#endif
extern void f(void);
extern void (**callbacks)(void);
extern int (*handlers[4])(int);
extern int g(int (*cb)(void));
PART_NAME(int, obj_y, &obj.y);
PART_ASM_NAME(int, obj_w, "obj", &obj);
PART_ASM_NAME_N(int, obj_z, 1, "obj_z_sym", &obj.z);
#endif
"""


class Declarations(unittest.TestCase):
    def got(self):
        with tempfile.NamedTemporaryFile("w", suffix=".h", delete=False) as f:
            f.write(HEADER)
        try:
            return [(n, k) for n, k, _ in decls.declarations(f.name)]
        finally:
            os.unlink(f.name)

    def test_top_level_only(self):
        self.assertEqual(self.got(), [("a", "extern"), ("pos", "extern"), ("recs", "extern"),
                                      ("nested", "extern"), ("common_b", "common"), ("only_x", "extern"),
                                      ("callbacks", "extern"), ("handlers", "extern"),
                                      ("obj_y", "extern"), ("obj_w", "extern"), ("obj_z", "extern")])

    def test_part_symbols(self):
        self.assertEqual(decls.part("PART_NAME(int, obj_y, &obj.y);"), ("obj_y", "obj_y"))
        self.assertEqual(decls.part('PART_ASM_NAME(char, D_1, "screen+2", screen + 2);'),
                         ("D_1", "screen"))
        self.assertEqual(decls.part('PART_ASM_NAME_N(int, w, 2, "eye", &cam.eye.vx);'),
                         ("w", "eye"))
        self.assertIsNone(decls.part("extern int a;"))

    def test_struct_members_are_not_declarations(self):
        names = [n for n, _ in self.got()]
        for member in ("tag", "x0", "w", "x", "y", "q", "in1", "inner", "in2", "in_a_comment"):
            self.assertNotIn(member, names)


class Uses(unittest.TestCase):
    SRC = """#include "v.h"
int defined_here = 0;
int *init = &used_in_init;
ALIAS_AT(alias_name, alias_base, 4);
extern int only_declared;
#define M(P) { int _x = (P); \\
    if (_x) { _x = 0; } }
#if A
void f(int a) {
#else
void f(void) {
    int a = 0;
#endif
    used_in_body = a;
}
int after = 1;
PART_NAME(int, part_name, &part_target.y);
PART_ASM_NAME_N(int, part_n, 1, "part_sym", &n_target);
"""

    def test_uses(self):
        u = decls.uses(self.SRC)
        for name in ("used_in_init", "used_in_body", "part_target", "n_target"):
            self.assertIn(name, u)
        for name in ("defined_here", "alias_name", "alias_base", "only_declared", "after",
                     "part_name", "part_n", "part_sym"):
            self.assertNotIn(name, u)


class PerHeader(unittest.TestCase):
    """rows(), classify() and per_header() over two headers of one program,
    with the ELF's placed symbols given."""

    FILES = {
        "include/p/variables.h": "extern int shared_a;\nint lonely;\n",
        "include/p/hud.h": "int hud_x;\nextern int hud_tab[];\nint hud_unused;\nextern int bios;\n",
        "src/p/a.c": "void a(void) { shared_a = lonely + hud_x + bios; }\n",
        "src/p/b.c": "int b(void) { return shared_a + hud_x + hud_tab[0]; }\n",
        "src/p/c.c": "int c(void) { return hud_tab[1] + bios; }\n",
    }

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        for rel, text in self.FILES.items():
            path = os.path.join(self.dir.name, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)
        self.saved = (decls.REPO, decls.HEADERS, decls.placed_symbols)
        decls.REPO = self.dir.name
        decls.HEADERS = {"p": (["include/p/variables.h", "include/p/hud.h"], "src/p")}
        decls.placed_symbols = lambda prog, regions=None: {"shared_a", "lonely", "hud_x",
                                                           "hud_tab", "hud_unused"}

    def tearDown(self):
        decls.REPO, decls.HEADERS, decls.placed_symbols = self.saved
        self.dir.cleanup()

    def test_rows(self):
        got = [(h, n, k, c, [os.path.basename(u) for u in us]) for h, n, k, c, us in decls.rows("p")]
        self.assertEqual(got, [
            ("include/p/variables.h", "shared_a", "extern", "several", ["a.c", "b.c"]),
            ("include/p/variables.h", "lonely", "common", "one unit", ["a.c"]),
            ("include/p/hud.h", "hud_x", "common", "several", ["a.c", "b.c"]),
            ("include/p/hud.h", "hud_tab", "extern", "several", ["b.c", "c.c"]),
            ("include/p/hud.h", "hud_unused", "common", "unused", []),
            ("include/p/hud.h", "bios", "extern", "absolute", ["a.c", "c.c"]),
        ])

    def test_classify_one_header(self):
        all_ = decls.classify("p")
        self.assertEqual([n for n, _ in all_[("extern", "several")]], ["shared_a", "hud_tab"])
        only = decls.classify("p", "include/p/variables.h")
        self.assertEqual(sorted(only), [("common", "one unit"), ("extern", "several")])

    def test_per_header(self):
        got = decls.per_header(decls.rows("p"))
        self.assertEqual(list(got), ["include/p/variables.h", "include/p/hud.h"])
        self.assertEqual(dict(got["include/p/variables.h"]), {"several": 1, "one unit": 1})
        self.assertEqual(dict(got["include/p/hud.h"]), {"several": 2, "unused": 1, "absolute": 1})


if __name__ == "__main__":
    unittest.main()
