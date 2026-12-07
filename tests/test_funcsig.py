"""tools/funcsig.py: the boot module's prototypes from its C."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import funcsig


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


UNIT = """#include "common.h"
/* int commented(int a) { */
extern int setjmp(int *);
extern void used(int a);
void used(int);
static int helper(int x) { return x; }
void (*CdDataCallback(void (*func)()))
{
    return 0;
}
char *CdComstr(int id)
{
    if (id) { return "}"; }
    return 0;
}
int table[] = { 1, 2 };
struct S { int a; };
long (*hook)(void);
INCLUDE_ASM("asm/x", setjmp);
void f()
{
}
"""


class Definitions(unittest.TestCase):
    def test_definitions_and_prototypes(self):
        defs, protos = funcsig.definitions(UNIT)
        self.assertEqual(defs, {
            "helper": "int helper(int x)",
            "CdDataCallback": "void (*CdDataCallback(void (*func)()))",
            "CdComstr": "char *CdComstr(int id)",
            "f": "void f(void)"})
        self.assertEqual(dict(protos), {"setjmp": ["int setjmp(int *)"],
                                        "used": ["void used(int a)", "void used(int)"]})

    def test_the_prototype_most_declarations_give(self):
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for i, text in enumerate(["extern void g(int);", "extern void g(int *p);",
                                      "extern void g(int *p);"]):
                paths.append(os.path.join(d, f"{i}.c"))
                write(paths[-1], text)
            self.assertEqual(funcsig.declared(paths), ({}, {"g": "void g(int *p)"}))


class Header(unittest.TestCase):
    def test_precedence(self):
        functions = [(0x10, "sdk"), (0x20, "defined"), (0x30, "declared"),
                     (0x40, "asm"), (0x50, "thunk"), (0x60, "unknown")]
        defs = {"defined": "int defined(char *s)", "sdk": "int sdk(void)"}
        protos = {"declared": "void declared(int *)", "defined": "void defined(int)"}
        recovered = {"asm": (2, 2, True), "thunk": (0, 1, False), "declared": (0, 0, False)}
        includes, lines, missing = funcsig.header_lines(
            functions, defs, protos, {"sdk": "psyq/libx.h"}, recovered)
        self.assertEqual(includes, ["psyq/libx.h"])
        self.assertEqual(lines, [
            "extern int defined(char *s);",
            "extern void declared(int *);",
            "extern int asm(int, int);",
            "extern void thunk(int);  /* callee 0, callers 1 */"])
        self.assertEqual(missing, ["unknown"])

    def test_type_words(self):
        self.assertEqual(funcsig.type_words("int unpack(TmdPacket *s, TMD_PRIM *d)"),
                         ["TmdPacket", "TMD_PRIM"])
        self.assertEqual(funcsig.type_words("void (*CdDataCallback(void (*func)()))"), [])
        self.assertEqual(funcsig.type_words("unsigned short f(u16, int n)"), ["u16"])

    def test_typedefs_follow_includes(self):
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, "psyq"))
            write(os.path.join(d, "a.h"),
                  '#include "psyq/b.h"\ntypedef struct { int x; } A;\ntypedef int (*Fn)(void);\n')
            write(os.path.join(d, "psyq", "b.h"),
                  "typedef unsigned char u_char;\ntypedef struct B { int y; } B;\n")
            self.assertEqual(funcsig.typedefs("a.h", d), {"A", "Fn", "u_char", "B"})


if __name__ == "__main__":
    unittest.main()
