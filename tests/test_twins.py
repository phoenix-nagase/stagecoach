#!/usr/bin/env python3
"""Checks of tools/twins.py's headers of globals, in a made-up checkout of
the fixture's dat00 (declarations split by subsystem): python3
tools/tests/test_twins.py"""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import twins  # noqa: E402

decls = twins.decls
HEADERS = ["include/dat00/variables.h", "include/dat00/hud.h", "include/dat00/sys.h"]
FILES = {
    "include/dat00/structs.h": "",
    "include/dat00/functions.h": "#ifndef F_H\n#define F_H\n#endif\n",
    "include/dat00/variables.h": '#include "dat00/hud.h"\n#include "dat00/sys.h"\n',
    "include/dat00/hud.h": "extern int hud_x;\n#endif\n",
    "include/dat00/sys.h": "extern int sys_mode;\n#endif\n",
    "src/dat00/a.c": '#include "common.h"\n#include "dat00/structs.h"\n#include "dat00/functions.h"\n',
    "src/dat00/b.c": ('#include "common.h"\n#include "dat00/structs.h"\n#include "dat00/functions.h"\n\n'
                      + decls.HEADING + "\nint hud_n;\n\nvoid b(void) { hud_n++; }\n"),
    "src/dat00/c.c": ('#include "common.h"\n\n' + decls.HEADING + "\nextern int hud_n;\n\n"
                      "void c(void) { hud_n--; }\n"),
}


class Prog:
    name = "dat00"

    def address_of(self, name):
        return None


class Globals(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = self.dir.name
        for rel, text in FILES.items():
            os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
            open(os.path.join(d, rel), "w").write(text)
        self.saved = (twins.REPO, decls.REPO, decls.HEADERS)
        twins.REPO = decls.REPO = d
        decls.HEADERS = dict(decls.HEADERS, dat00=(HEADERS, "src/dat00"))
        self.hdrs = twins.program_headers(Prog())

    def test_release_sources_include_shared_units_and_exclude_other_units(self):
        shared = "src/shared.c"
        with open(self.path(shared), "w") as f:
            f.write("void shared(void) {\n    b(1);\n}\n")
        with patch.object(twins.P, "region_sources", return_value=(shared,)) as sources, \
                patch.object(twins.Program, "_functions", return_value={}), \
                patch.object(twins.Program, "_names", return_value={}):
            for rel in ("disc/usa/dat00.text", "build/usa/dat00.elf"):
                os.makedirs(os.path.dirname(self.path(rel)), exist_ok=True)
                open(self.path(rel), "wb").close()
            prog = twins.Program("dat00", "usa")
        sources.assert_called_once_with("dat00", "usa")
        self.assertEqual(prog.c_defs, {"shared": shared})
        self.assertEqual(twins.callers(prog, "b"), ["src/shared.c:2"])
        self.assertEqual(twins.call_arities(prog, "b"), [("src/shared.c:2", 1)])

    def tearDown(self):
        twins.REPO, decls.REPO, decls.HEADERS = self.saved
        self.dir.cleanup()

    def path(self, rel):
        return os.path.join(self.dir.name, rel)

    def read(self, rel):
        with open(self.path(rel)) as f:
            return f.read()

    def write(self, path, text):
        with open(path, "w") as f:
            f.write(text)

    def test_program_headers(self):
        self.assertEqual(list(self.hdrs), ["structs", "functions"] + HEADERS)
        self.assertEqual(list(twins.global_headers(self.hdrs)), HEADERS)
        self.assertEqual(twins.find_global(self.hdrs, "sys_mode").path, self.path(HEADERS[2]))
        self.assertIsNone(twins.find_global(self.hdrs, "nobody"))

    def test_one_user_is_the_units(self):
        got = twins.place_global(self.hdrs, "dat00", "a_only", "extern int a_only;",
                                 self.path("src/dat00/a.c"), lambda p: open(p).read(), self.write)
        self.assertEqual(got, (None, "extern int a_only;", []))

    def test_shared_goes_to_the_prefix_header(self):
        h, d, notes = twins.place_global(self.hdrs, "dat00", "hud_n", "extern int hud_n;",
                                         self.path("src/dat00/a.c"), lambda p: open(p).read(),
                                         self.write)
        # b.c's common is the header's (the first other user's); c.c's
        # extern is another declaration, so c.c keeps it
        self.assertEqual((h.path, d), (self.path(HEADERS[1]), "int hud_n;"))
        self.assertEqual(len(notes), 2)
        self.assertIn("kept src/dat00/b.c's `int hud_n`", notes[0])
        self.assertIn("src/dat00/c.c keeps its own", notes[1])
        b = self.read("src/dat00/b.c")
        self.assertNotIn("int hud_n;", b)
        self.assertNotIn(decls.HEADING, b)
        self.assertIn('#include "dat00/structs.h"\n#include "dat00/hud.h"\n', b)
        self.assertEqual(self.read("src/dat00/c.c"), FILES["src/dat00/c.c"])
        for k in self.hdrs.values():
            k.save()
        self.assertEqual(self.read(HEADERS[1]), "extern int hud_x;\nint hud_n;\n#endif\n")
        self.assertEqual(self.read(HEADERS[0]), FILES[HEADERS[0]])

    def test_no_header_fits(self):
        self.write(self.path("src/dat00/d.c"), "void d(void) { D_80010000 = 0; }\n")
        with self.assertRaisesRegex(ValueError, r"\[programs.dat00.decl_headers\]"):
            twins.place_global(self.hdrs, "dat00", "D_80010000", "extern int D_80010000;",
                               self.path("src/dat00/a.c"), lambda p: open(p).read(), self.write)

    def test_unit_includes(self):
        text = "/* sys_mode */\nvoid f(void) { hud_x = 1; }\n"
        self.assertEqual(twins.unit_includes(self.hdrs, text), [HEADERS[1]])


class CastErr(unittest.TestCase):
    """clang's diagnostics that fix_casts reads, with and without an aka."""

    def ty(self, line):
        m = twins.CAST_ERR.match(line)
        return m.group(6) if m.group(4) == "passing" else m.group(5)

    def test_passing_aka(self):
        self.assertEqual(self.ty(
            "src/a.c:26:24:{26:24-26:25}: error: incompatible pointer types passing "
            "'u8 *' (aka 'unsigned char *') to parameter of type 'Unk800287E4 *' "
            "[-Wincompatible-pointer-types]"), "Unk800287E4 *")

    def test_passing_plain(self):
        self.assertEqual(self.ty(
            "src/a.c:9:8:{9:8-9:9}: error: incompatible pointer types passing "
            "'char *' to parameter of type 'short *' [-Wincompatible-pointer-types]"),
            "short *")

    def test_assigning_aka(self):
        self.assertEqual(self.ty(
            "src/a.c:9:7:{9:7-9:8}: error: incompatible pointer types assigning to "
            "'Unk *' from 'u8 *' (aka 'unsigned char *')"), "Unk *")


if __name__ == "__main__":
    unittest.main()
