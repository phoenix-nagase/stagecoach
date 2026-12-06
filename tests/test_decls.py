"""tools/decls.py: the top-level declarations of a variables.h."""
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
                                      ("nested", "extern"), ("common_b", "common"), ("only_x", "extern")])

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
"""

    def test_uses(self):
        u = decls.uses(self.SRC)
        for name in ("used_in_init", "used_in_body"):
            self.assertIn(name, u)
        for name in ("defined_here", "alias_name", "alias_base", "only_declared", "after"):
            self.assertNotIn(name, u)


if __name__ == "__main__":
    unittest.main()
