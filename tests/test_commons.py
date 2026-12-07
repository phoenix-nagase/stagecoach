"""tools/commons.py: the definitions that place a program's commons."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import commons


class DeclaredSizes(unittest.TestCase):
    def test_scalars_pointers_and_bounded_arrays(self):
        text = ("extern int a;\n"
                "extern volatile unsigned short *b;\n"
                "extern short c[6];\n"
                "extern unsigned char d[];\n"
                "extern GpuQueue e[];\n"
                "extern struct S f;\n"
                "extern u8 g[0x10];\n")
        self.assertEqual(commons.declared_sizes([text]), {"a": 4, "b": 4, "c": 12, "g": 16})


class Declared(unittest.TestCase):
    def test_units_commons_and_pointers(self):
        text = ("int *filetab_count;\n"
                "u32 *volatile boot_tim_pack0;\n"
                "extern struct EXEC *sys_exec;\n"
                "extern short st_sector_no;\n"
                "extern POLY_F3 *polys[2];\n"
                "void (*hook)(int);\n"
                "static int unit_pad;\n"
                "void f(void) {\n    int local;\n}\n"
                "/* int commented; */\n")
        self.assertEqual(commons.declared([text]), {
            "filetab_count": (4, True), "boot_tim_pack0": (4, True),
            "sys_exec": (4, True), "st_sector_no": (2, False),
            "polys": (8, True), "hook": (4, True)})

    def test_the_first_declaration_with_a_size_wins(self):
        self.assertEqual(commons.declared(["extern char a[];\n", "extern char a[4];\n",
                                           "extern char a[8];\n"]), {"a": (4, False)})

    def test_parts(self):
        text = ("PART_NAME(short, scratch_half, SCRATCHPAD(0x80));\n"
                "PART_NAME(int, cam_obj_pos_y, &cam_obj.m.pos.vy);\n"
                "PART_NAME(int, rec_log_values_13, rec_log_values + 13);\n"
                "PART_ASM_NAME(int, cam_obj_w, \"cam_obj\", &cam_obj);\n"
                "PART_ASM_NAME(char, D_800B97EA, \"keycfg_btn_screen+2\", keycfg_btn_screen + 2);\n"
                "    PART_ASM_NAME_N(int, bd20c, 1, \"cam_view_at_y\", &cam_view.at.vy);\n")
        self.assertEqual(commons.parts([text]), {
            "scratch_half": "SCRATCHPAD", "cam_obj_pos_y": "cam_obj",
            "rec_log_values_13": "rec_log_values", "cam_view_at_y": "cam_view"})


class Alignment(unittest.TestCase):
    def test_size_to_a_power_of_two_at_most_8(self):
        self.assertEqual([commons.align_of(n) for n in (1, 2, 3, 4, 5, 8, 12, 0x800)],
                         [1, 2, 4, 4, 8, 8, 8, 8])

    def test_definition_says_it_by_its_type(self):
        self.assertEqual(commons.definition("a", 1, "SBSS"), "char a SBSS;")
        self.assertEqual(commons.definition("a", 2, "BSS"), "short a BSS;")
        self.assertEqual(commons.definition("a", 4, "BSS"), "int a BSS;")
        self.assertEqual(commons.definition("a", 3, "BSS"), "char a[3] BSS;")
        self.assertEqual(commons.definition("a", 0x18, "BSS"), "char a[0x18] BSS ALIGN8;")

    def test_a_pointer_is_void_star(self):
        self.assertEqual(commons.definition("p", 4, "SBSS", True), "void *p SBSS;")
        self.assertEqual(commons.definition("p", 0xC, "BSS", True), "void *p[3] BSS ALIGN8;")
        self.assertEqual(commons.definition("p", 6, "BSS", True), "char p[6] BSS ALIGN8;")


class Commons(unittest.TestCase):
    def test_sizes_inner_names_and_holes(self):
        names = [(0x100, "a"), (0x104, "b"), (0x108, "inner"), (0x110, "c"),
                 (0x120, "d"), (0x124, "e"), (0x12C, "f")]
        sizes = {"a": 4, "b": 0xC, "d": 4, "e": 4}
        reached = {"a", "b", "c", "d", "e", "f"}
        defs, inner = commons.commons(names, 0x100, 0x130, sizes, reached)
        # b, 12 bytes, would start on a multiple of 8: at 0x104 it is a reach
        # into a, which runs on to c; f starts a word after e ends, a hole
        # that the alignment of a 4-byte object does not explain
        self.assertEqual([d[:3] for d in defs], [
            ("a", 0x100, 0x10), ("c", 0x110, 0x10), ("d", 0x120, 4), ("e", 0x124, 4),
            ("D_00000128", 0x128, 4), ("f", 0x12C, 4)])
        self.assertEqual(sorted(inner), [("b", 0x104), ("inner", 0x108)])

    def test_a_reach_at_an_odd_address_joins_the_objects_before_it(self):
        names = [(0x100, "v"), (0x102, "t"), (0x103, "busy"), (0x104, "w"), (0x160, "heap")]
        reached = {"v", "t", "busy", "w", "heap"}
        defs, inner = commons.commons(names, 0x100, 0x200, {"v": 2, "t": 1}, reached)
        self.assertEqual([d[:3] for d in defs], [("v", 0x100, 0x60), ("heap", 0x160, 0xA0)])
        self.assertEqual(sorted(inner, key=lambda x: x[1]),
                         [("t", 0x102), ("busy", 0x103), ("w", 0x104)])
        self.assertEqual(commons.layout_errors(0x100, 0x200, defs), [])

    def test_parts_are_aliases_not_objects(self):
        # cam_obj has no declared size: without the part, it would end at
        # cam_obj_pos_y; the part is no boundary
        names = [(0x100, "cam_obj"), (0x104, "cam_obj_pos_y"), (0x140, "next")]
        reached = {"cam_obj", "cam_obj_pos_y", "next"}
        defs, inner = commons.commons(names, 0x100, 0x144, {"next": 4}, reached,
                                      {"cam_obj_pos_y": "cam_obj"})
        self.assertEqual([d[:3] for d in defs], [("cam_obj", 0x100, 0x40), ("next", 0x140, 4)])
        self.assertEqual(inner, [("cam_obj_pos_y", 0x104)])

    def test_a_hole_name_is_not_laid_out_around(self):
        by_addr = {0x100: ["a"], 0x104: ["D_00000104"], 0x108: ["D_00000108"]}
        self.assertEqual(commons.layout_names(by_addr, {"a", "D_00000108"}),
                         [(0x100, "a"), (0x108, "D_00000108")])

    def test_layout(self):
        defs = [("a", 0x100, 4, ""), ("b", 0x108, 8, ""), ("c", 0x110, 1, ""), ("d", 0x114, 4, "")]
        self.assertEqual(commons.layout_errors(0x100, 0x118, defs), [])
        self.assertEqual(commons.layout_errors(0x100, 0x110, defs),
                         ["end: 0x00000118, past 0x00000110"])
        defs = [("a", 0x100, 4, ""), ("b", 0x104, 8, "")]
        self.assertEqual(commons.layout_errors(0x100, 0x110, defs),
                         ["b: laid out at 0x00000108, retail has 0x00000104"])


if __name__ == "__main__":
    unittest.main()
