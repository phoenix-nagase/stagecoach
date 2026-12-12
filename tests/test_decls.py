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


class OncePerProgram(unittest.TestCase):
    """A name declared in each branch of an #if (or in two headers) is one
    row: the first."""
    FILES = dict(PerHeader.FILES, **{
        "include/p/hud.h": "#ifdef REGION_J\nextern int hud_tab[17];\n#else\n"
                           "extern int hud_tab[18];\n#endif\nextern int shared_a;\n",
    })
    setUp = PerHeader.setUp
    tearDown = PerHeader.tearDown

    def test_once(self):
        got = [(h, n) for h, n, _, _, _ in decls.rows("p")]
        self.assertEqual(got, [("include/p/variables.h", "shared_a"),
                               ("include/p/variables.h", "lonely"),
                               ("include/p/hud.h", "hud_tab")])


# A made-up game: a boot program whose variables.h declares its globals, and
# an overlay whose declarations are split by subsystem (variables.h only
# includes the others).
TOML = """
[game]
name = "Example"

[programs.boot]
load = 0x80010000
text = [0x80010800, 0x8001F000]

[programs.ov1]
load = 0x80100000
text = [0x80100000, 0x80104000]

[programs.ov1.decl_headers]
wpn = "obj.h"
cam_view = "menu.h"

[[releases]]
tag = "us"
boot = "SLUS_000.01"
"""

GAME = {
    "include/variables.h": "#ifndef VARIABLES_H\n#define VARIABLES_H\nextern int boot_x;\n#endif\n",
    "include/ov1/structs.h": "",
    "include/ov1/functions.h": "",
    "include/ov1/variables.h": ('#ifndef OV1_VARIABLES_H\n#define OV1_VARIABLES_H\n'
                                '/* every subsystem header */\n#include "ov1/cam.h"\n'
                                '#include "ov1/menu.h"\n#include "ov1/obj.h"\n'
                                '#endif /* OV1_VARIABLES_H */\n'),
    "include/ov1/cam.h": "extern int cam_mode;\n",
    "include/ov1/menu.h": "extern int menu_item;\n",
    "include/ov1/obj.h": "extern int obj_count;\n",
    "src/ov1/menu_main.c": '#include "common.h"\n#include "ov1/menu.h"\nvoid m(void) { D_80100100 = 1; }\n',
    "src/ov1/menu_draw.c": '#include "common.h"\n#include "ov1/menu.h"\nvoid d(void) { D_80100100 = 2; }\n',
    "src/ov1/123AB.c": '#include "common.h"\n#include "ov1/obj.h"\n#include "ov1/menu.h"\nvoid e(void) { D_80100104 = 1; }\n',
    "src/ov1/45CD0.c": '#include "common.h"\n#include "ov1/obj.h"\nvoid f(void) { D_80100104 = 2; }\n',
    "src/ov1/9ABC0.c": '#include "common.h"\n#include "ov1/cam.h"\nvoid g(void) { D_80100108 = 2; }\n',
}


class Game(unittest.TestCase):
    """A made-up project, as decls reads it."""

    def setUp(self):
        import tomllib
        import project
        self.dir = tempfile.TemporaryDirectory()
        root = self.dir.name
        for rel, text in GAME.items():
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)
        P = project.Project(tomllib.loads(TOML), os.path.join(root, "stagecoach.toml"), root)
        self.saved = (decls.REPO, decls.HEADERS, decls.P)
        decls.REPO, decls.P = root, P
        decls.HEADERS = {p.name: (P.variable_headers(p.name), p.sources) for p in P.programs.values()}

    def tearDown(self):
        decls.REPO, decls.HEADERS, decls.P = self.saved
        self.dir.cleanup()


class Home(Game):
    def test_umbrella(self):
        self.assertTrue(decls.umbrella("include/ov1/variables.h"))
        self.assertFalse(decls.umbrella("include/ov1/cam.h"))
        self.assertFalse(decls.umbrella("include/variables.h"))
        self.assertEqual(decls.targets("ov1"), ["include/ov1/cam.h", "include/ov1/menu.h",
                                                "include/ov1/obj.h"])

    def test_by_prefix(self):
        units = ["src/ov1/9ABC0.c", "src/ov1/45CD0.c"]
        self.assertEqual(decls.home("ov1", "cam_angle", units), "include/ov1/cam.h")
        # the project file's table, the longest key first
        self.assertEqual(decls.home("ov1", "wpn_list", units), "include/ov1/obj.h")
        self.assertEqual(decls.home("ov1", "cam_view", units), "include/ov1/menu.h")
        self.assertEqual(decls.home("ov1", "cam_view_at", units), "include/ov1/menu.h")
        self.assertEqual(decls.home("ov1", "cam_viewer", units), "include/ov1/cam.h")

    def test_by_the_users(self):
        # no prefix: the users' file names (menu_*.c), then their includes
        self.assertEqual(decls.home("ov1", "D_80100100", decls.users("ov1", "D_80100100")),
                         "include/ov1/menu.h")
        self.assertEqual(decls.home("ov1", "D_80100104", decls.users("ov1", "D_80100104")),
                         "include/ov1/obj.h")
        # nothing decides
        self.assertIsNone(decls.home("ov1", "D_80100108", ["src/ov1/9ABC0.c", "src/ov1/45CD0.c"]))

    def test_never_the_umbrella_and_a_single_header(self):
        self.assertNotEqual(decls.home("ov1", "variables_x", ["src/ov1/45CD0.c"]),
                            "include/ov1/variables.h")
        self.assertEqual(decls.home("boot", "D_80010000", ["src/a.c", "src/b.c"]),
                         "include/variables.h")

    def test_users(self):
        self.assertEqual(decls.users("ov1", "D_80100100"),
                         ["src/ov1/menu_draw.c", "src/ov1/menu_main.c"])


class UnitText(Game):
    UNIT = ('#include "common.h"\n#include "ov1/structs.h"\n#include "ov1/cam.h"\n'
            '#include "ov1/obj.h"\n#include "ov1/functions.h"\n\nvoid f(void) {}\n')

    def test_add_include_in_name_order(self):
        got = decls.add_include(self.UNIT, "include/ov1/menu.h")
        self.assertIn('#include "ov1/cam.h"\n#include "ov1/menu.h"\n#include "ov1/obj.h"\n', got)
        self.assertEqual(decls.add_include(got, "include/ov1/menu.h"), got)
        bare = '#include "common.h"\n#include "ov1/structs.h"\n#include "ov1/functions.h"\n'
        self.assertIn('structs.h"\n#include "ov1/menu.h"\n#include "ov1/functions.h"',
                      decls.add_include(bare, "include/ov1/menu.h"))
        self.assertEqual(decls.add_include('#include "common.h"\nint x;\n', "include/ov1/menu.h"),
                         '#include "common.h"\n#include "ov1/menu.h"\nint x;\n')

    def test_program_structs_and_functions_include_order(self):
        only = '#include "common.h"\n\nvoid f(void) {}\n'
        got = decls.add_include(decls.add_include(only, "include/ov1/functions.h"),
                                "include/ov1/structs.h")
        self.assertTrue(got.startswith('#include "common.h"\n#include "ov1/structs.h"\n'
                                       '#include "ov1/functions.h"\n'))
        mine = '#include "common.h"\n#include "ov1/structs.h"\n#include "ov1/variables.h"\n'
        self.assertIn('variables.h"\n#include "ov1/functions.h"\n',
                      decls.add_include(mine, "include/ov1/functions.h"))
        globs = '#include "common.h"\n#include "ov1/cam.h"\n'
        self.assertIn('common.h"\n#include "ov1/structs.h"\n#include "ov1/cam.h"',
                      decls.add_include(globs, "include/ov1/structs.h"))

    def test_heading_names_commons_c_only_beside_one(self):
        unit = os.path.join(self.dir.name, "src", "ov1", "menu_main.c")
        got = decls.add_unit_decls(self.UNIT, ["extern int a;"], unit)
        self.assertIn(decls.HEADING + "\nextern int a;", got)
        self.assertNotIn("commons.c", decls.HEADING)
        open(os.path.join(self.dir.name, "src", "ov1", "commons.c"), "w").close()
        got = decls.add_unit_decls(self.UNIT, ["extern int a;"], unit)
        self.assertIn(decls.COMMONS_HEADING + "\nextern int a;", got)
        # either wording is the unit's heading: appended to, and dropped when empty
        got = decls.add_unit_decls(got, ["extern int b;"])
        self.assertIn(decls.COMMONS_HEADING + "\nextern int a;\nextern int b;\n", got)
        self.assertNotIn(decls.HEADING, got)
        got, _ = decls.drop_unit_decl(decls.drop_unit_decl(got, "a")[0], "b")
        self.assertEqual(got, self.UNIT)

    def test_unit_declarations(self):
        got = decls.add_unit_decls(self.UNIT, ["extern int a;"])
        self.assertIn('functions.h"\n\n' + decls.HEADING + "\nextern int a;\n\nvoid f", got)
        got = decls.add_unit_decls(got, ["extern int b;"])
        self.assertIn(decls.HEADING + "\nextern int a;\nextern int b;\n\nvoid f", got)

    def test_drop_unit_decl(self):
        text = decls.add_unit_decls(self.UNIT, ["/* the b of it */", "extern int b;", "",
                                                "extern int a; /* trailing */", "int c[4];",
                                                "extern int keep;"])
        text += "int g(int b);\nint d = 1;\nstatic int e;\nvoid h(void)\n{\n    extern int k;\n}\n"
        got, lines = decls.drop_unit_decl(text, "b")
        self.assertEqual(lines, ["/* the b of it */", "extern int b;"])
        got, lines = decls.drop_unit_decl(got, "a")
        self.assertEqual(lines, ["extern int a; /* trailing */"])
        got, lines = decls.drop_unit_decl(got, "c")
        self.assertEqual(lines, ["int c[4];"])
        # a prototype, a definition, a static and a block-scope extern stay
        for n in ("g", "d", "e", "k"):
            self.assertEqual(decls.drop_unit_decl(got, n), (got, None))
        # a blank line inside the block: what is below it is still under the heading
        self.assertIn(decls.HEADING, got)
        # the heading goes with the last line under it, though commons follow
        text = decls.add_unit_decls(self.UNIT, ["extern int only;"])
        got, _ = decls.drop_unit_decl(text, "only")
        self.assertEqual(got, self.UNIT)
        commons = self.UNIT.replace("\nvoid f", "\n/* u's commons */\nint u1;\n\nvoid f")
        got, _ = decls.drop_unit_decl(decls.add_unit_decls(commons, ["extern int only;"]), "only")
        self.assertEqual(got, commons)


if __name__ == "__main__":
    unittest.main()
