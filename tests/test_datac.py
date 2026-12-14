"""tools/datac.py: types, initialisers, object boundaries, and the files it edits."""
import os
import struct
import sys
import tempfile
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import datac  # noqa: E402

LOAD = 0x80010000


def image(words_at):
    """An Image of 0x100 bytes at LOAD with {offset: bytes} written in."""
    data = bytearray(0x100)
    for off, b in words_at.items():
        data[off:off + len(b)] = b
    return datac.Image(LOAD, bytes(data))


def w32(*vals):
    return struct.pack("<%dI" % len(vals), *vals)


def writer(variables, usa, other=None, shift=0, symbols=None, functions=None):
    """A Writer over one or two releases; the other release has every USA
    address `shift` higher. symbols {address: name}."""
    by_addr, by_name = {}, {}
    for a, n in (symbols or {}).items():
        by_addr.setdefault(a, []).append(n)
        by_name[n] = (a, "FUNC" if functions and n in functions else "OBJECT", "1")
    images = [("usa", usa, lambda a: a)]
    if other is not None:
        images.append(("eur", other, lambda a: a + shift))
    v = {n: (t, None) for n, t in variables.items()}
    return datac.Writer(datac.Types(), images, by_addr, by_name, v, dict(functions or {}),
                        (LOAD, LOAD + 0x1000))


def decls(*lines):
    return {datac.DECL_LINE.match(l).group("name"): (i, datac.FNPTR_LINE.match(l) or datac.DECL_LINE.match(l))
            for i, l in enumerate(lines)}


class TypesTest(unittest.TestCase):
    def test_scalars_pointers_arrays(self):
        t = datac.Types({"u32": "unsigned int"})
        self.assertEqual((t.parse("volatile u32").kind, t.parse("u32").size), ("int", 4))
        self.assertFalse(t.parse("unsigned short").signed)
        p = t.parse("volatile unsigned int *")
        self.assertEqual((p.kind, p.spelling), ("ptr", "volatile unsigned int *"))
        a = t.parse("short [2][3]")
        self.assertEqual((a.kind, a.count, a.elem.count, a.size), ("array", 2, 3, 12))
        self.assertIsNone(t.parse("int []").count)

    def test_function_pointers(self):
        t = datac.Types()
        p = t.parse("int (*)()")
        self.assertEqual((p.kind, p.spelling), ("ptr", "int (*)()"))
        a = t.parse("int (*[15])()")
        self.assertEqual((a.kind, a.count, a.elem.spelling, a.size), ("array", 15, "int (*)()", 60))

    def test_unknown_type_is_an_error(self):
        with self.assertRaises(KeyError):
            datac.Types().parse("Mystery")

    def test_object_alignment_is_the_compilers(self):
        t = datac.Types()
        self.assertEqual(datac.object_align(t.parse("char")), 1)
        self.assertEqual(datac.object_align(t.parse("short")), 2)
        self.assertEqual(datac.object_align(t.parse("char [3]")), 4)   # arrays start on a word


class ValueTest(unittest.TestCase):
    def test_integers_by_type(self):
        w = writer({}, image({0: w32(0x7FFFFFFF, 0xFFFFFFFF, 5, 0x1000)}))
        t = datac.Types()
        f = lambda sp, off: w.value(t.parse(sp), LOAD, off, [LOAD], 0)
        self.assertEqual(f("int", 0), "0x7FFFFFFF")
        self.assertEqual(f("int", 4), "-1")
        self.assertEqual(f("unsigned int", 4), "0xFFFFFFFF")
        self.assertEqual(f("int", 8), "5")
        self.assertEqual(f("int", 12), "0x1000")

    def test_pointer_to_a_register_keeps_its_qualifier(self):
        w = writer({}, image({0: w32(0x1F801070)}))
        t = datac.Types().parse("volatile unsigned int *")
        self.assertEqual(w.value(t, LOAD, 0, [LOAD], 0), "(volatile unsigned int *)0x1F801070")

    def test_pointer_to_a_symbol(self):
        syms = {LOAD + 0x40: "tbl", LOAD + 0x50: "one", LOAD + 0x60: "fn"}
        w = writer({"tbl": "char [8]", "one": "int"}, image({0: w32(LOAD + 0x40, LOAD + 0x50, LOAD + 0x60)}),
                   symbols=syms, functions={"fn": ("void (int)", "")})
        t = datac.Types()
        self.assertEqual(w.value(t.parse("char *"), LOAD, 0, [LOAD], 0), "tbl")
        self.assertEqual(w.value(t.parse("int *"), LOAD, 4, [LOAD], 0), "&one")
        self.assertEqual(w.value(t.parse("short *"), LOAD, 4, [LOAD], 0), "(short *)&one")
        self.assertEqual(w.value(t.parse("int"), LOAD, 4, [LOAD], 0), "(int)&one")
        self.assertEqual(w.value(t.parse("void (*)(int)"), LOAD, 8, [LOAD], 0), "fn")
        self.assertEqual(w.value(t.parse("int (*)()"), LOAD, 8, [LOAD], 0), "(int (*)())fn")

    def test_unnamed_image_address_is_reported_for_a_pin(self):
        usa = image({0: w32(LOAD + 0x80), 0x80: b"CdlSync\0"})
        w = writer({}, usa)
        self.assertEqual(w.value(datac.Types().parse("char *"), LOAD, 0, [LOAD], 0),
                         "(char *)0x%08X" % (LOAD + 0x80))
        self.assertEqual(datac.pins(w), ["str_CdlSync = 0x%08X; // type:asciz" % (LOAD + 0x80)])

    def test_arrays_strings_and_zeros(self):
        usa = image({0: w32(0x10, 0x20, 0, 0), 0x10: b"abc\0\0\0\0\0", 0x20: bytes([1, 0x80, 0xFF, 0])})
        w = writer({}, usa)
        t = datac.Types()
        self.assertEqual(w.value(t.parse("int [4]"), LOAD, 0, [LOAD], 0), "{ 0x10, 0x20 }")
        self.assertEqual(w.value(t.parse("char [8]"), LOAD, 0x10, [LOAD], 0), '"abc"')
        self.assertEqual(w.value(t.parse("char [4]"), LOAD, 0x20, [LOAD], 0), "{ 1, 0x80, -1 }")
        self.assertEqual(w.value(t.parse("int [4]"), LOAD, 0x30, [LOAD], 0), "{ 0 }")

    def test_a_value_another_release_changes_takes_the_macro(self):
        usa, eur = image({0: w32(60, 7)}), image({0: w32(50, 7)})
        w = writer({}, usa, eur)
        t = datac.Types().parse("int [2]")
        self.assertEqual(w.value(t, LOAD, 0, [LOAD, LOAD], 0), "{ USA_EUR(0x3C, 0x32), 7 }")
        self.assertEqual(w.problems, [])

    def test_an_address_that_moves_is_one_value(self):
        """The other release has the object 0x10 higher: the same symbol, no macro."""
        syms = {LOAD + 0x40: "buf"}
        usa, eur = image({0: w32(LOAD + 0x40)}), image({0: w32(LOAD + 0x50)})
        w = writer({"buf": "char [16]"}, usa, eur, shift=0x10, symbols=syms)
        self.assertEqual(w.value(datac.Types().parse("char *"), LOAD, 0, [LOAD, LOAD], 0), "buf")
        # No symbol exactly there: written from the one below, and flagged.
        usa, eur = image({0: w32(LOAD + 0x44)}), image({0: w32(LOAD + 0x54)})
        w = writer({"buf": "char [16]"}, usa, eur, shift=0x10, symbols=syms)
        self.assertEqual(w.value(datac.Types().parse("int"), LOAD, 0, [LOAD, LOAD], 0), "(int)(buf + 0x4)")
        self.assertEqual(len(w.problems), 1)


class ReleaseMapTest(unittest.TestCase):
    def test_own_symbol_names_win_over_the_mapping(self):
        """A string that moved where the image mapping cannot follow it: the
        release's own-symbols section names it, under the USA name."""
        class Mp:
            def addr(self, a):
                return (a + 0x10, "data")
        amap = datac.release_map(Mp(), {0x100: ["s_card"], 0x200: ["t"]}, {"s_card": 0x5000})
        self.assertEqual(amap(0x100), 0x5000)
        self.assertEqual(amap(0x200), 0x210)
        self.assertEqual(amap(0x300), 0x310)


class LayOutTest(unittest.TestCase):
    def lay(self, variables, lines, usa, symbols, start, end, refs=None, small=0):
        w = writer(variables, usa, symbols=symbols)
        out, defined, problems, _ = datac.lay_out(w, datac.Types(), decls(*lines), "unit",
                                                  LOAD + start, LOAD + end, refs or {}, small)
        return out, defined, problems

    def test_small_objects_of_a_gp_unit_stay_in_data(self):
        """In a -G8 unit cc1 puts an object of at most 8 bytes in .sdata;
        an array in .data is written without its size, which cc1 keeps in
        .data, and any other object gets a section attribute, tagged on the
        line above."""
        usa = image({0: b"ab\0\0" + bytes(4) + w32(1, 2, 3) + w32(7)})
        out, _, _ = self.lay({"s": "char [8]", "t": "int [3]", "v": "int"},
                             ["extern char s[];", "extern int t[];", "extern int v;"],
                             usa, {LOAD: "s", LOAD + 8: "t", LOAD + 20: "v"}, 0, 24, small=8)
        self.assertEqual(out, ["char s[] = { 0x61, 0x62, 0, 0, 0, 0, 0, 0 };",
                               "int t[3] = { 1, 2, 3 };",
                               datac.SECTION_TAG,
                               'int v __attribute__((section(".data"))) = 7;'])

    def test_small_array_declared_with_a_size_keeps_the_attribute(self):
        usa = image({0: b"ab\0\0"})
        out, _, _ = self.lay({"s": "char [4]"}, ["extern char s[4];"],
                             usa, {LOAD: "s"}, 0, 4, small=8)
        self.assertEqual(out, [datac.SECTION_TAG,
                               'char s[4] __attribute__((section(".data"))) = { 0x61, 0x62 };'])

    def test_definitions_from_the_header_lines(self):
        usa = image({0: w32(3, 0x10, 0x20, 0x40, 1)})
        out, defined, problems = self.lay(
            {"count": "volatile int", "masks": "unsigned int []"},
            ["extern volatile int count; /* frames */", "extern unsigned int masks[];"],
            usa, {LOAD: "count", LOAD + 4: "masks"}, 0, 0x14)
        self.assertEqual(out, ["volatile int count = 3; /* frames */",
                               "unsigned int masks[4] = { 0x10, 0x20, 0x40, 1 };"])
        self.assertEqual(defined, ["count", "masks"])
        self.assertEqual(problems, [])

    def test_alignment_zeros_are_not_an_object(self):
        """A byte, three zeros, then a word: the word's alignment."""
        usa = image({0: bytes([2, 0, 0, 0]) + w32(9)})
        out, _, _ = self.lay({"b": "unsigned char", "n": "int"},
                             ["extern unsigned char b;", "extern int n;"],
                             usa, {LOAD: "b", LOAD + 4: "n"}, 0, 8)
        self.assertEqual(out, ["unsigned char b = 2;", "int n = 9;"])

    def test_zeros_before_a_byte_are_written(self):
        """A byte, three zeros, then another byte at the word boundary: a
        byte needs no alignment, so the zeros are objects (bytes of their
        own: an array would move to the boundary)."""
        usa = image({0: bytes([2, 0, 0, 0, 7])})
        out, defined, _ = self.lay({"b": "unsigned char", "c": "unsigned char"},
                                   ["extern unsigned char b;", "extern unsigned char c;"],
                                   usa, {LOAD: "b", LOAD + 4: "c"}, 0, 8)
        self.assertEqual(len(out), 5)
        self.assertTrue(out[1].startswith("unsigned char D_80010001 = 0;"))
        self.assertEqual(out[4], "unsigned char c = 7;")
        self.assertEqual(defined, ["b", "c"])

    def test_unnamed_bytes_become_an_object(self):
        usa = image({0: w32(1, 0xAA, 0xBB, 2)})
        out, _, _ = self.lay({"a": "int", "z": "int"}, ["extern int a;", "extern int z;"],
                             usa, {LOAD: "a", LOAD + 12: "z"}, 0, 16)
        self.assertEqual(out[1], "unsigned int D_80010004[2] = { 0xAA, 0xBB }; "
                                 "/* no symbol: nothing refers to these bytes */")

    def test_an_array_symbol_off_a_word_boundary_is_inside_the_object_before(self):
        """cc1 starts an array on a word boundary, so `tail` at +6 cannot be
        an object: its bytes stay in the one before, its declaration stays."""
        usa = image({0: w32(0xC0000000, 0xC0000000, 5)})
        out, defined, problems = self.lay(
            {"tail": "unsigned short []", "n": "int"},
            ["extern unsigned short tail[];", "extern int n;"],
            usa, {LOAD: "head", LOAD + 6: "tail", LOAD + 8: "n"}, 0, 12, refs={"tail": ["unit"]})
        self.assertEqual(out, ["unsigned int head[2] = { 0xC0000000, 0xC0000000 };", "int n = 5;"])
        self.assertEqual(defined, ["head", "n"])
        self.assertTrue(any(p.startswith("tail: an address inside") for p in problems))

    def test_a_typed_object_swallows_the_labels_inside_it(self):
        usa = image({0: w32(1, 2, 3)})
        out, defined, problems = self.lay(
            {"rec": "int [3]"}, ["extern int rec[3];"],
            usa, {LOAD: "rec", LOAD + 4: "D_80010004"}, 0, 12)
        self.assertEqual(out, ["int rec[3] = { 1, 2, 3 };"])
        self.assertEqual(problems, [])          # nothing refers to the inner label


class FilesTest(unittest.TestCase):
    def test_insertion_line(self):
        src = ["#include \"common.h\"", "", "extern int f(int);", "", "/* What g does,",
               "   over two lines. */", "int g(a)", "int a;", "{", "    return a;", "}"]
        self.assertEqual(datac.insertion_line(src), 4)
        self.assertEqual(datac.insertion_line(["#define X 1", "", 'INCLUDE_ASM("asm", f);']), 2)
        self.assertEqual(datac.insertion_line(["int x;"]), 1)
        # A first function inside a conditional: above the #if and its comment.
        src = ["#include \"common.h\"", "", "/* crt0. */", "#ifndef REGION_JPN",
               "void __main(void) {", "}", "#endif", "", "void f(void)", "{", "}"]
        self.assertEqual(datac.insertion_line(src), 2)
        # A definition on one line.
        src = ["#include \"common.h\"", "", "void f(void) { int i; for (i = 0; i < 4; i++) g(i); }"]
        self.assertEqual(datac.insertion_line(src), 2)
        src = ["#ifdef X", "#define Y 1", "#endif", "", "void f(void)", "{", "}"]
        self.assertEqual(datac.insertion_line(src), 4)
        # A brace inside a literal, and a table each release defines in its
        # own branch, open nothing.
        src = ['char *t[1] = {', '    "a{b",', '};', "#if defined(X)",
               "char *u[1] __attribute__((section(\".data\"))) = {", '    "x",', "};",
               "#else", "char *u[1] __attribute__((section(\".data\"))) = {", '    "y",', "};",
               "#endif", "", "void f(void)", "{", "}"]
        self.assertEqual(datac.insertion_line(src), 13)

    def yaml(self, text, *args):
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            f.write(text)
        try:
            err = datac.write_yaml(f.name, *args)
            return err, datac.read_text(f.name)
        finally:
            os.unlink(f.name)

    def test_yaml_a_range_that_continues_the_units_piece(self):
        text = "      - [0x200, .data, a]\n      - [0x280, data]\n\n  - [0x400]\n"
        err, out = self.yaml(text, "a", 0x280, 0x290, ".data", 0)
        self.assertIsNone(err)
        self.assertEqual(out, "      - [0x200, .data, a]\n      - [0x290, data]\n\n  - [0x400]\n")

    def test_unit_heading_takes_the_new_end(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "src"))
            path = os.path.join(d, "src", "a.c")
            with open(path, "w") as f:
                f.write("/* a's .data, 0x80010200-0x80010280. */\nint x = 1;\n\nvoid f(void) {\n}\n")
            old_repo, datac.REPO = datac.REPO, d
            try:
                datac.write_unit("main", "a", ["/* a's .data, 0x80010280-0x80010290. */",
                                               "int y = 2;"])
            finally:
                datac.REPO = old_repo
            text = open(path).read()
        self.assertIn("/* a's .data, 0x80010200-0x80010290. */\nint x = 1;\n", text)
        self.assertIn("int y = 2;", text)
        self.assertEqual(text.count("a's .data"), 1)

    def test_yaml_takes_the_start_of_a_raw_split(self):
        text = "      - [0x100, c, a]\n      - [0x200, data]\n\n  - [0x400]\n"
        err, out = self.yaml(text, "a", 0x200, 0x240, ".data", 0)
        self.assertIsNone(err)
        self.assertEqual(out, "      - [0x100, c, a]\n      - [0x200, .data, a]\n"
                              "      - [0x240, data]\n\n  - [0x400]\n")

    def test_yaml_cuts_the_middle_and_writes_sdata_in_data_order(self):
        text = "      - [0x200, data]\n  - [0x400]\n"
        err, out = self.yaml(text, "q", 0x300, 0x320, ".sdata", 0)
        self.assertIsNone(err)
        self.assertEqual(out, "      - [0x200, data]\n"
                              "      - {start: 0x300, type: .sdata, name: q, linker_section_order: .data}\n"
                              "      - [0x320, data]\n  - [0x400]\n")
        # The next cut reads the dictionary form as a subsegment.
        err, out2 = self.yaml(out, "p", 0x320, 0x400, ".data", 0)
        self.assertIsNone(err)
        self.assertIn("      - [0x320, .data, p]\n  - [0x400]\n", out2)

    def test_yaml_refuses_a_range_a_c_file_owns(self):
        err, out = self.yaml("      - [0x200, .data, a]\n  - [0x400]\n", "b", 0x200, 0x300, ".data", 0)
        self.assertIn("not in a raw data split", err)

    def test_definition_sizes_an_unsized_array_and_keeps_the_comment(self):
        m = datac.DECL_LINE.match("extern int tbl[]; /* per mode */")
        self.assertEqual(datac.definition(m, None, "{ 1, 2 }", 2), "int tbl[2] = { 1, 2 }; /* per mode */")
        m = datac.FNPTR_LINE.match("extern int (*GPU_printf)();")
        self.assertEqual(datac.definition(m, None, "printf", None), "int (*GPU_printf)() = printf;")

    def test_a_header_comment_goes_with_its_declaration(self):
        lines = ["extern int a;", "/* The state. */", "extern int b;", "",
                 "/* Two lines", "   of text. */", "extern int c;", "// one", "// two",
                 "extern int d;", "extern int e; /* trailing */", "extern int f;"]
        self.assertEqual(datac.header_comment(lines, 0), 0)
        self.assertEqual(datac.header_comment(lines, 2), 1)
        self.assertEqual(datac.header_comment(lines, 6), 4)
        self.assertEqual(datac.header_comment(lines, 9), 7)
        self.assertEqual(datac.header_comment(lines, 11), 11)   # a trailing comment is not one
        group = ["/* The loader's state. */", "int g1;", "int g2;", "", "int h;"]
        self.assertTrue(datac.comment_goes(group, 1, {1, 2}))
        self.assertFalse(datac.comment_goes(group, 1, {1}))    # g2 stays: so does the comment
        block = ["/* x's .data */", "int a = 0;", "int b[2] = {", "    1, 2,", "};", "int c = 0;"]
        got = datac.with_comments(block, {"b": ["/* The state. */"], "c": ["// c"]})
        self.assertEqual(got, ["/* x's .data */", "int a = 0;", "/* The state. */", "int b[2] = {",
                               "    1, 2,", "};", "// c", "int c = 0;"])


class StringsTest(unittest.TestCase):
    def test_string_objects(self):
        usa = image({0: b"Read Error\0\0", 0x0C: b"File %s\n\0\0\0\0", 0x18: w32(0x44444444)})
        syms = {LOAD: ["str_a"], LOAD + 0x0C: ["fmt_b"]}
        got, bad = datac.string_objects(usa, syms, LOAD, LOAD + 0x18)
        self.assertEqual(got, [("str_a", '"Read Error"'), ("fmt_b", '"File %s\\n"')])
        # A word that is not text stops it, naming the object.
        syms[LOAD + 0x18] = ["tbl"]
        got, bad = datac.string_objects(usa, syms, LOAD, LOAD + 0x1C)
        self.assertIsNone(got)
        self.assertEqual(bad, ["tbl: not one NUL-terminated string"])

    def test_region_choice_takes_the_macro_the_pattern_fits(self):
        f = str
        vals = [("usa", 1), ("eur", 1), ("fra", 2), ("ger", 3), ("jpn1", 1), ("jpn", 1)]
        self.assertEqual(datac.region_choice(vals, f), ("USA_FRA_GER(1, 2, 3)", None))
        vals = [("usa", 1), ("eur", 1), ("fra", 1), ("ger", 1), ("jpn1", 3), ("jpn", 2)]
        self.assertEqual(datac.region_choice(vals, f), ("USA_JPN_JPN1(1, 2, 3)", None))
        vals = [("usa", 1), ("eur", 2), ("fra", 2), ("ger", 2), ("jpn1", None), ("jpn", 1)]
        self.assertEqual(datac.region_choice(vals, f), ("USA_EUR(1, 2)", None))
        text, problem = datac.region_choice([("usa", 1), ("eur", 2), ("jpn", 3)], f)
        self.assertEqual(text, "1 /* REGION(data): eur 2, jpn 3 */")
        self.assertIn("no region macro fits", problem)

    def test_a_string_the_releases_change_takes_the_macro(self):
        usa = image({0: b"TARGET AIR \0"})
        fra = image({0: b" CIBLE AIR \0"})
        ger = image({0: b"  ZIEL AIR \0"})
        same = lambda a: a
        images = [("usa", usa, same), ("eur", usa, same), ("fra", fra, same), ("ger", ger, same)]
        got, problems = datac.regional_literals([("s", '"TARGET AIR "')], images, {"s": (LOAD, "OBJECT")})
        self.assertEqual(got, [("s", 'USA_FRA_GER("TARGET AIR ", " CIBLE AIR ", "  ZIEL AIR ")')])
        self.assertEqual(problems, [])
        got, _ = datac.regional_literals([("s", '"TARGET AIR "')], images[:2], {"s": (LOAD, "OBJECT")})
        self.assertEqual(got, [("s", '"TARGET AIR "')])

    def test_c_literal_escapes(self):
        raw = bytes([ord("a"), 34, ord("b"), 92, ord("c"), 10, 0x82])
        self.assertEqual(datac.c_literal(raw), '"a' + chr(92) + '"b' + chr(92) * 2 + "c"
                         + chr(92) + "n" + chr(92) + '202"')

    def test_names_become_literals_outside_comments(self):
        src = "/* prints str_a */\nvoid f(void) {\n    puts(str_a); // str_a again\n    puts(str_ab);\n}\n"
        out, uses = datac.literals_in(src, [("str_a", '"Read Error"')])
        self.assertEqual(out, "/* prints str_a */\nvoid f(void) {\n    puts(\"Read Error\"); "
                              "// str_a again\n    puts(str_ab);\n}\n")
        self.assertEqual(uses, {"str_a": 1})
        # The unit's own declaration of the name goes.
        out, uses = datac.literals_in("extern char str_a[];\nchar *p = str_a;\n", [("str_a", '"x"')])
        self.assertEqual((out, uses), ('char *p = "x";\n', {"str_a": 1}))

    def rodata_yaml(self, text, *args):
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            f.write(text)
        try:
            return datac.write_rodata_yaml(f.name, *args), datac.read_text(f.name)
        finally:
            os.unlink(f.name)

    def test_rodata_range_joins_the_units_table(self):
        """The strings before a unit's jump table: one .rodata piece, earlier."""
        text = ("      - [0x0, rodata]\n      - [0x98, .rodata, cd_loader]\n"
                "      - [0xAC, rodata]\n  - [0x400]\n")
        err, out = self.rodata_yaml(text, "cd_loader", 0x40, 0x98, 0)
        self.assertIsNone(err)
        self.assertEqual(out, "      - [0x0, rodata]\n      - [0x40, .rodata, cd_loader]\n"
                              "      - [0xAC, rodata]\n  - [0x400]\n")

    def test_sdata_strings_join_the_units_small_data(self):
        """A -G8 unit's short literals: cut from the raw data split, after
        the unit's own .sdata variable."""
        text = ("      - {start: 0x200, type: .sdata, name: a, linker_section_order: .data}\n"
                "      - [0x204, data]\n  - [0x400]\n")
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            f.write(text)
        try:
            err = datac.strings_yaml(f.name, "a", 0x204, 0x210, 0, ".sdata")
            out = datac.read_text(f.name)
        finally:
            os.unlink(f.name)
        self.assertIsNone(err)
        self.assertEqual(out, "      - {start: 0x200, type: .sdata, name: a, linker_section_order: .data}\n"
                              "      - [0x210, data]\n  - [0x400]\n")

    def test_rodata_range_in_the_middle(self):
        text = "      - [0x0, rodata]\n      - [0x100, c, a]\n  - [0x400]\n"
        err, out = self.rodata_yaml(text, "a", 0x40, 0x80, 0)
        self.assertIsNone(err)
        self.assertEqual(out, "      - [0x0, rodata]\n      - [0x40, .rodata, a]\n"
                              "      - [0x80, rodata]\n      - [0x100, c, a]\n  - [0x400]\n")


class ReleasesTest(unittest.TestCase):
    """--releases: one block from each release's own definitions."""

    ALL = ["usa", "eur", "fra", "ger", "jpn1", "jpn"]

    def test_condition_uses_the_group_macros(self):
        self.assertEqual(datac.region_condition(["fra", "ger"]), "defined(REGION_FRA_GER)")
        self.assertEqual(datac.region_condition(["eur", "fra", "ger", "usa"]),
                         "defined(REGION_EUROPE) || defined(REGION_USA)")
        self.assertEqual(datac.region_condition(["jpn"]), "defined(REGION_JPN)")

    def test_same_everywhere_is_one_definition(self):
        got = datac.merge_object("x", {r: "int x = 1;" for r in self.ALL}, self.ALL)
        self.assertEqual(got, [(None, "int x = 1;")])

    def test_an_element_that_differs_takes_the_macro(self):
        texts = {r: 'char *t[2] = {\n    "A",\n    "B",\n};' for r in self.ALL}
        texts["fra"] = texts["fra"].replace('"B"', '"F"')
        texts["ger"] = texts["ger"].replace('"B"', '"G"')
        texts["jpn"] = texts["jpn1"] = texts["jpn"].replace('"B"', '"J"')
        (cond, text), = datac.merge_object("t", texts, self.ALL)
        self.assertIsNone(cond)
        self.assertIn('    USA_FRA_GER_JPN("B", "F", "G", "J"),', text)
        self.assertIn('    "A",', text)

    def test_other_shapes_are_definitions_under_if(self):
        texts = {r: "int t[2] = { 1, 2 };" for r in self.ALL}
        texts["fra"] = "int t[3] = { 1, 2, 3 };"
        got = datac.merge_object("t", texts, self.ALL)
        self.assertEqual(got, [("defined(REGION_FRA)", "int t[3] = { 1, 2, 3 };"),
                               ("else", "int t[2] = { 1, 2 };")])

    def test_an_object_some_releases_lack(self):
        got = datac.merge_object("t", {"fra": "int t = 1;", "ger": "int t = 1;"}, self.ALL)
        self.assertEqual(got, [("defined(REGION_FRA_GER)", "int t = 1;")])
        got = datac.merge_object("t", {"fra": "int t = 1;", "ger": "int t = 2;"}, self.ALL)
        self.assertEqual([c for c, _ in got], ["defined(REGION_FRA)", "defined(REGION_GER)"])

    def test_neighbours_with_the_same_conditions_share_the_if(self):
        a = [("defined(REGION_FRA)", "int a = 1;"), ("else", "int a = 0;")]
        b = [("defined(REGION_FRA)", "int b = 1;"), ("else", "int b = 0;")]
        got = datac.conditional_lines([[(None, "int z;")], a, b])
        self.assertEqual(got, ["int z;", "#if defined(REGION_FRA)", "int a = 1;", "int b = 1;",
                               "#else", "int a = 0;", "int b = 0;", "#endif"])

    def test_merged_order_inserts_a_release_s_own_objects(self):
        per = {"usa": [("a", "int a;"), ("c", "int c;")],
               "fra": [("a", "int a;"), ("b", "int b;"), ("c", "int c;")]}
        lines, problems = datac.merge_releases(per)
        self.assertEqual(lines, ["int a;", "#if defined(REGION_FRA)", "int b;", "#endif", "int c;"])
        self.assertEqual(problems, [])

    def test_a_pointed_to_string_is_a_literal_only_in_the_given_spans(self):
        img = image({0x10: b"Hello\0\0\0", 0x40: w32(LOAD + 0x10)})
        w = datac.Writer(datac.Types({}, {}), [("usa", img, lambda a: a)], {}, {}, {}, {},
                         (LOAD, LOAD + 0x100))
        t = datac.Type("ptr", 4, spelling="char *")
        self.assertEqual(w.scalar(t, LOAD + 0x10), "(char *)0x80010010")
        w.literal_spans = [(LOAD, LOAD + 0x20)]
        self.assertEqual(w.scalar(t, LOAD + 0x10), '"Hello"')
        self.assertEqual(w.scalar(datac.Type("int", 4, signed=True), LOAD + 0x10), '(int)"Hello"')



OTHER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "other.toml")


class OtherGameTest(unittest.TestCase):
    """The reference release, its macros and the value macros come from the
    project file: a game with another reference and other macros."""

    def setUp(self):
        import project
        from unittest import mock
        P = project.load(OTHER)
        patch = mock.patch.multiple(datac, P=P, REF=P.reference, REGIONS=list(P.release_tags()))
        patch.start()
        self.addCleanup(patch.stop)

    def test_value_macros_are_the_projects(self):
        f = str
        vals = [("jp", 1), ("us", 2), ("eu", 3), ("uk", 3)]
        self.assertEqual(datac.region_choice(vals, f), ("JP_US_PAL(1, 2, 3)", None))
        vals = [("jp", 1), ("us", 1), ("eu", None), ("uk", 2)]
        self.assertEqual(datac.region_choice(vals, f), ("NTSC_PAL(1, 2)", None))
        text, problem = datac.region_choice([("jp", 1), ("us", 1), ("eu", 2), ("uk", 3)], f)
        self.assertEqual(text, "1 /* REGION(data): eu 2, uk 3 */")
        self.assertIn("no region macro fits", problem)

    def test_conditions_use_the_projects_macros(self):
        self.assertEqual(datac.region_condition(["eu", "uk"]), "defined(REGION_PAL)")
        self.assertEqual(datac.region_condition(["uk", "eu", "jp"]),
                         "defined(REGION_PAL) || defined(REGION_JP)")

    def test_the_reference_groups_last(self):
        merged = datac.merge_object("x", {"jp": "int x = 1;", "us": "int x = 2;"}, ["jp", "us"])
        self.assertEqual([c for c, _ in merged], ["defined(REGION_US)", "else"])

if __name__ == "__main__":
    unittest.main()


class SubsegmentsTest(unittest.TestCase):
    def test_a_unit_named_by_hex_digits_alone_is_a_string(self):
        # YAML reads [0x10, .data, 62720] with the name as an int.
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "config", "usa"))
            with open(os.path.join(d, "config", "usa", "prog.yaml"), "w") as f:
                f.write("segments:\n  - name: prog\n    vram: 0x80010000\n    subsegments:\n"
                        "      - [0x0, c, 62720]\n"
                        "      - {start: 0x10, type: .sdata, name: 62720}\n"
                        "      - [0x20, data]\n")
            old = datac.REPO
            datac.REPO = d
            try:
                subs, load = datac._subsegments("prog", "usa")
            finally:
                datac.REPO = old
        self.assertEqual(subs, [(0, "c", "62720"), (0x10, ".sdata", "62720"), (0x20, "data", None)])
        self.assertEqual(load, 0x80010000)


class MixedStringsTest(unittest.TestCase):
    def test_only_the_char_arrays_of_a_mixed_range(self):
        # "DOWN", then an int 4 that reads as the string "\004", then "Power".
        data = b"DOWN\0\0\0\0" + b"\x04\0\0\0" + b"Power\0\0\0"
        img = datac.Image(LOAD, data)
        by_addr = {LOAD: ["str_down"], LOAD + 8: ["orbit_step"], LOAD + 12: ["D_power"]}
        out, left = datac.string_objects(img, by_addr, LOAD, LOAD + len(data),
                                         {"str_down", "D_power"}.__contains__)
        self.assertEqual(out, [("str_down", '"DOWN"'), ("D_power", '"Power"')])
        self.assertEqual(left, ["orbit_step"])

    def test_without_the_test_a_mixed_range_is_refused(self):
        data = b"DOWN\0\0\0\0" + b"\x01\x02\x03\x04\x05\0\0\0\0\0\0\0\0\0\0\0"
        img = datac.Image(LOAD, data)
        by_addr = {LOAD: ["str_down"], LOAD + 8: ["table"]}
        out, bad = datac.string_objects(img, by_addr, LOAD, LOAD + len(data))
        self.assertIsNone(out)
        self.assertTrue(bad)


class MoveDeclsTest(unittest.TestCase):
    HEADER = ["#ifndef V_H", "#define V_H", "",
              "/* Shared state. */", "extern int a;", "extern int b;", "",
              "/* The loader's pair. */", "extern int c;", "extern int d;",
              "extern int e; /* trailing */",
              "#ifdef REGION_X", "extern int f;", "#endif", "", "#endif /* V_H */"]

    def test_guarded_lines(self):
        self.assertEqual(datac.guarded(self.HEADER), {12})

    def test_a_group_comment_goes_when_the_whole_group_leaves(self):
        # c and d (the commented group, with e) leave, to two units; a stays
        kept, blocks = datac.plan_decls(self.HEADER, {8: "u1", 9: "u2", 10: "u1", 5: "u3"})
        self.assertEqual(blocks["u1"], ["/* The loader's pair. */", "extern int c;",
                                        "extern int e; /* trailing */"])
        self.assertEqual(blocks["u2"], ["/* The loader's pair. */", "extern int d;"])
        self.assertEqual(blocks["u3"], ["extern int b;"])      # a stays: so does its comment
        self.assertIn("/* Shared state. */", kept)
        self.assertNotIn("/* The loader's pair. */", kept)
        self.assertNotIn("extern int c;", kept)

    def test_the_comment_stays_with_a_declaration_that_stays(self):
        kept, blocks = datac.plan_decls(self.HEADER, {8: "u1"})
        self.assertEqual(blocks["u1"], ["extern int c;"])
        self.assertIn("/* The loader's pair. */", kept)

    def test_a_commented_group_stands_apart(self):
        kept, blocks = datac.plan_decls(self.HEADER, {5: "u", 8: "u", 9: "u", 10: "u"})
        self.assertEqual(blocks["u"], ["extern int b;", "", "/* The loader's pair. */",
                                       "extern int c;", "extern int d;",
                                       "extern int e; /* trailing */"])

    def test_a_tag_comment_is_copied(self):
        lines = ["/* ALIAS: fields under their own names */", "extern int f1[];", "extern int f2[];"]
        kept, blocks = datac.plan_decls(lines, {2: "u"})
        self.assertEqual(blocks["u"], lines[:1] + ["extern int f2[];"])
        self.assertEqual(kept, lines[:2])

    def test_after_the_include_lines(self):
        src = ["/* unit */", '#include "common.h"', '#include "v.h"', "", "#define N 3",
               "int x = 0;", '#include "late.h"']
        self.assertEqual(datac.include_end(src), 3)
        self.assertEqual(datac.include_end(["int x;"]), 0)


class SplitHeadersTest(unittest.TestCase):
    """--write, --decls and --commons read every header of a program's
    globals and edit the one a declaration is in: a made-up dat00 with
    hud.h and sys.h beside a variables.h that only includes them."""

    FILES = {
        "include/dat00/variables.h": '#include "dat00/hud.h"\n#include "dat00/sys.h"\n',
        "include/dat00/hud.h": "extern int hud_x;\n/* hud_t's own */\nint hud_t;\n\nint hud_c;\n",
        "include/dat00/sys.h": "extern int sys_a;\nint sys_b;\n",
        "src/dat00/u.c": ('#include "common.h"\n#include "dat00/hud.h"\n#include "dat00/sys.h"\n\n'
                          "void u(void) { sys_a = hud_x + hud_t + hud_c + sys_b; }\n"),
        "src/dat00/v.c": ('#include "common.h"\n#include "dat00/sys.h"\n\n'
                          "void v(void) { sys_b = 1; }\n"),
    }

    def setUp(self):
        import decls
        self.dir = tempfile.TemporaryDirectory()
        d = self.dir.name
        for rel, text in self.FILES.items():
            os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
            datac.write_text(os.path.join(d, rel), text)
        hs = ["include/dat00/variables.h", "include/dat00/hud.h", "include/dat00/sys.h"]
        self.saved = (datac.REPO, datac.HEADERS, decls.REPO, decls.HEADERS, decls.placed_symbols)
        datac.REPO = decls.REPO = d
        datac.HEADERS = dict(datac.HEADERS, dat00=hs)
        decls.HEADERS = dict(decls.HEADERS, dat00=(hs, "src/dat00"))
        decls.placed_symbols = lambda prog, regions=None: {"hud_x", "hud_t", "hud_c", "sys_a", "sys_b"}

    def tearDown(self):
        import decls
        (datac.REPO, datac.HEADERS, decls.REPO, decls.HEADERS, decls.placed_symbols) = self.saved
        self.dir.cleanup()

    def read(self, rel):
        return datac.read_text(os.path.join(self.dir.name, rel))

    def test_program_decls(self):
        lines, found = datac.program_decls("dat00")
        self.assertEqual(list(lines), datac.HEADERS["dat00"])
        self.assertEqual({n: h for n, (h, _, _) in found.items()},
                         {"hud_x": "include/dat00/hud.h", "hud_t": "include/dat00/hud.h",
                          "hud_c": "include/dat00/hud.h", "sys_a": "include/dat00/sys.h",
                          "sys_b": "include/dat00/sys.h"})
        self.assertEqual(sorted(datac.all_header_decls("dat00")), sorted(found))

    def test_write_header_edits_each_header(self):
        comments = {}
        removed, kept = datac.write_header("dat00", "u", ["hud_t", "sys_a", "sys_b"], comments)
        self.assertEqual((removed, kept), (["hud_t", "sys_a"], ["sys_b"]))
        self.assertEqual(comments, {"hud_t": ["/* hud_t's own */"]})
        self.assertEqual(self.read("include/dat00/hud.h"), "extern int hud_x;\n\nint hud_c;\n")
        self.assertEqual(self.read("include/dat00/sys.h"), "extern int sys_b;\n")
        self.assertEqual(self.read("include/dat00/variables.h"),
                         self.FILES["include/dat00/variables.h"])

    def test_move_decls_from_every_header(self):
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()):
            datac.move_decls("dat00", True)
        u = self.read("src/dat00/u.c")
        self.assertIn(datac.decls.HEADING + "\nextern int hud_x;\n\n/* hud_t's own */\nint hud_t;\n"
                      "\nint hud_c;\n\nextern int sys_a;\n\nvoid u", u)
        self.assertEqual(self.read("include/dat00/hud.h"), "\n")
        self.assertEqual(self.read("include/dat00/sys.h"), "int sys_b;\n")

    def test_move_commons_from_every_header(self):
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()):
            datac.move_commons("dat00", True)
        self.assertIn("/* u's uninitialised data: commons, which the linker places. */\n"
                      "int hud_t;\nint hud_c;\n", self.read("src/dat00/u.c"))
        self.assertEqual(self.read("include/dat00/hud.h"), "extern int hud_x;\n/* hud_t's own */\n\n")
        self.assertEqual(self.read("include/dat00/sys.h"), self.FILES["include/dat00/sys.h"])


class OwnersTest(unittest.TestCase):
    """--owners: the units that refer to each symbol, assembly units too, and
    the read-only data with --section .rodata."""

    def test_asm_units_and_rodata_range(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "config", datac.REF))
            open(os.path.join(d, "config", datac.REF, "dat01.yaml"), "w").write(
                "options:\n  asm_path: asm/x/dat01\nsegments:\n  - name: dat01\n"
                "    subsegments:\n      - [0x0, rodata]\n      - [0xCBC, c, a]\n"
                "      - [0x1000, asm, crt0]\n      - [0x1100, hasm, gte]\n")
            for rel in ("build/%s/src/dat01/a.c.o" % datac.REF,
                        "build/%s/asm/x/dat01/crt0.s.o" % datac.REF):
                os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
                open(os.path.join(d, rel), "w").close()
            nm = {"a.c.o": "00000000 R D_80160000\n         U D_80160010\n",
                  "crt0.s.o": "00000000 T crt0\n         U D_80160010\n"}

            def run(cmd, **kw):
                return mock.Mock(stdout=nm[os.path.basename(cmd[-1])])
            elf = ({0x80160000: ["D_80160000"], 0x80160010: ["D_80160010"],
                    0x80170000: ["D_80170000"]}, {})
            with mock.patch.object(datac, "REPO", d), \
                    mock.patch.object(datac.subprocess, "run", side_effect=run), \
                    mock.patch.object(datac, "elf_symbols", return_value=elf), \
                    mock.patch("sys.stdout", new_callable=__import__("io").StringIO) as out:
                self.assertEqual([u for u, _ in datac.asm_unit_objects("dat01")], ["crt0", "gte"])
                datac.owners("dat01", None, None, ".rodata")
        self.assertEqual(out.getvalue().split("\n")[:-1],
                         ["0x80160000  D_80160000                       a(defines)",
                          "0x80160010  D_80160010                       a crt0"])
