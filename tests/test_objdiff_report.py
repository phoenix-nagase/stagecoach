"""tools/objdiff_report.py: measures and the parts that need no build."""
import os
import sys
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import objdiff_report as od  # noqa: E402


class Measures(unittest.TestCase):
    def test_partial_unit(self):
        m = od.measures([("a", 0x10, 8, True), ("b", 0x18, 24, False)])
        self.assertEqual((m["total_code"], m["matched_code"]), (32, 8))
        self.assertEqual((m["total_functions"], m["matched_functions"]), (2, 1))
        self.assertEqual(m["matched_code_percent"], 25.0)
        self.assertEqual(m["fuzzy_match_percent"], 25.0)
        self.assertEqual((m["complete_units"], m["complete_code"]), (0, 0))

    def test_complete_unit_and_sum(self):
        a = od.measures([("a", 0, 8, True)])
        b = od.measures([("b", 8, 24, False)])
        self.assertEqual((a["complete_units"], a["complete_code"]), (1, 8))
        s = od.add(a, b)
        self.assertEqual((s["total_units"], s["complete_units"]), (2, 1))
        self.assertEqual((s["total_code"], s["matched_code"], s["complete_code"]), (32, 8, 8))
        self.assertEqual(s["complete_code_percent"], 25.0)
        self.assertEqual(s["matched_functions_percent"], 50.0)

    def test_empty_is_not_a_division_by_zero(self):
        self.assertEqual(od.measures([])["matched_code_percent"], 100.0)


class Data(unittest.TestCase):
    def test_data_counts_and_completeness(self):
        m = od.measures([("a", 0, 8, True)], [(".rodata", 30, True), (".data", 10, False)])
        self.assertEqual((m["total_data"], m["matched_data"]), (40, 30))
        self.assertEqual(m["matched_data_percent"], 75.0)
        self.assertEqual(m["complete_units"], 0)      # unmatched data keeps it incomplete
        m = od.measures([], [(".data", 10, False)])  # a raw data split
        self.assertEqual((m["total_code"], m["matched_code_percent"]), (0, 100.0))
        s = od.add(od.measures([("a", 0, 8, True)], [(".rodata", 30, True)]), m)
        self.assertEqual((s["total_data"], s["matched_data"], s["complete_data"]), (40, 30, 30))
        self.assertEqual(s["complete_data_percent"], 75.0)


class StandaloneAssembly(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "hasm.boot.tsv"
        self.rest = [(16, "handler", 8), (24, "next", 12)]
        self.header = "address\tname\tsize\tevidence\n"
        self.row = "0x10\thandler\t8\tregister transfer\n"

    def test_default_and_partial(self):
        self.assertEqual(od.measures(od.standalone_asm(self.path, self.rest))["matched_code"], 0)
        self.path.write_text(self.header + self.row)
        m = od.measures(od.standalone_asm(self.path, self.rest))
        self.assertEqual((m["matched_code"], m["total_code"], m["complete_units"]), (8, 20, 0))

    def test_stale_or_malformed(self):
        for row in [self.row * 2, self.row.replace("handler", "next"),
                    self.row.replace("0x10", "0x14"), self.row.replace("8", "4"),
                    self.row.replace("register transfer", " "), "*\n"]:
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.path.write_text(self.header + row)
                od.standalone_asm(self.path, self.rest)
        self.path.write_text(self.row)
        with self.assertRaises(ValueError):
            od.standalone_asm(self.path, self.rest)

    def test_ownership_change(self):
        # Once C owns this name the standalone record must fail, even when
        # the source still includes nonmatching assembly.
        self.path.write_text(self.header + self.row)
        with self.assertRaises(ValueError):
            od.standalone_asm(self.path, [])


class Parsing(unittest.TestCase):
    def test_hasm_marker(self):
        src = ('INCLUDE_ASM("asm/usa/main/nonmatchings/7C00", InitHeap); /* HASM: hand-written assembly */\n'
               'INCLUDE_ASM("asm/usa/main/nonmatchings/7C00", Exec);\n'
               'INCLUDE_REGION_ASM("asm/eur/main/nonmatchings/8F60", write); /* HASM: hand-written */\n'
               '/* HASM: not on a stub line */\n')
        self.assertEqual(od.HASM.findall(src), ["InitHeap", "write"])

    def test_hasm_data_marks_a_raw_split_by_its_comment(self):
        text = ("      - [0xF970, .data, libc_printf]\n"
                "      # HASM(data): the tables of the hand-written DecDCTvlc,\n"
                "      # 70 KB.\n"
                "      - [0xFB40, data, vlc_tables]\n"
                "      # Some other note.\n"
                "      - [0x22A60, data, tail]\n")
        self.assertEqual(od.hasm_data(text), {"vlc_tables"})

    def test_hasm_data_marks_a_cleared_piece_by_its_comment(self):
        text = ("      - {start: 0x16C14, type: .sbss, vram: 0x801DEC58, name: cd_queue}\n"
                "      # HASM(data): the library objects' own .sbss, which only\n"
                "      # hand-written routines reach.\n"
                "      - {start: 0x16C14, type: sbss, vram: 0x801DEC88, name: sbss_libs}\n"
                "      # The small commons.\n"
                "      - {start: 0x16C14, type: sbss, vram: 0x801DECC8, name: sbss_commons}\n")
        self.assertEqual(od.hasm_data(text), {"sbss_libs"})

    def test_section_headers(self):
        text = ("  [ 1] .text             PROGBITS        00000000 000040 0001a0 00  AX  0   0 16\n"
                "  [ 3] .rodata           PROGBITS        00000000 0001e0 000024 00   A  0   0  8\n"
                "  [ 4] .sbss             NOBITS          00000000 000204 000004 00 WAp  0   0  4\n")
        got = [(m.group(1), int(m.group(3), 16), m.group(4)) for m in od.SECTION.finditer(text)]
        self.assertEqual(got, [(".text", 0x1a0, "AX"), (".rodata", 0x24, "A"), (".sbss", 4, "WAp")])

    def test_cleared_sections_count_as_data(self):
        text = ("  [ 1] .text             PROGBITS        00000000 000040 0001a0 00  AX  0   0 16\n"
                "  [ 3] .rodata           PROGBITS        00000000 0001e0 000024 00   A  0   0  8\n"
                "  [ 4] .sbss             NOBITS          00000000 000204 000004 00 WAp  0   0  4\n"
                "  [ 5] .bss              NOBITS          00000000 000204 010000 00  WA  0   0 16\n"
                "  [ 6] .sdata            PROGBITS        00000000 000204 000008 00 WAp  0   0  4\n"
                "  [ 7] .reginfo          MIPS_REGINFO    00000000 00020c 000018 18   A  0   0  4\n")
        self.assertEqual(od.image_data(text),
                         [(".rodata", 0x24), (".sbss", 4), (".bss", 0x10000), (".sdata", 8)])

    def test_assembler_source(self):
        for mode, suffix in [("gas", ".gas.s"), ("maspsx", ".masm")]:
            with patch.object(od.batch, "unit_assembler", return_value=mode):
                self.assertEqual(od.assembler_input("unit", "main", "unit"), "unit" + suffix)

    def test_assembly_data_size_comes_from_real_object(self):
        table = """1: 0000 0 SECTION LOCAL DEFAULT 1 .text
2: 0000 0 SECTION LOCAL DEFAULT 4 .rodata
3: 0000 1 OBJECT GLOBAL DEFAULT 4 msg.NON_MATCHING
4: 0000 8 OBJECT GLOBAL DEFAULT 4 msg
5: 0000 16 OBJECT GLOBAL DEFAULT 1 fun.NON_MATCHING
6: 0000 16 FUNC GLOBAL DEFAULT 1 fun"""
        raw = od.raw_sizes(table)
        self.assertEqual(raw, {".rodata": 8})
        self.assertEqual(od.measures([], list(od.owned_data([(".rodata", 12)], raw)))["matched_data"], 4)
        with self.assertRaises(ValueError):
            list(od.owned_data([(".rodata", 4)], raw))
        with self.assertRaises(ValueError):
            od.raw_sizes(table.replace("4 msg\n", "4 other\n"))

    def test_include_lines(self):
        masm = ('.include "include/macro.inc"\n'
                '.include "asm/usa/dat00/nonmatchings/3F24/_start.s"\n'
                '  .include "asm/eur/main/nonmatchings/10818/PAD_dr.s"\n')
        self.assertEqual(od.INCLUDE.findall(masm), ["_start", "PAD_dr"])

    def test_unit_names(self):
        units = od.unit_files("/b", "src/*.c")
        for name, src, obj, masm in units:
            self.assertTrue(name.startswith("main/"), name)
            self.assertTrue(obj.endswith(".c.o"))
            kind = od.batch.unit_assembler(*name.split("/"))
            self.assertTrue(masm.endswith(".gas.s" if kind == "gas" else ".masm"))
        units = od.unit_files("/b", "src/dat00/*.c")
        self.assertTrue(all(n.startswith("dat00/") for n, *_ in units))

    def test_format_version(self):
        # without it, readers take the report for objdiff's oldest format
        self.assertEqual(od.REPORT_VERSION, 2)

    def test_every_release_has_a_version(self):
        self.assertEqual(od.VERSIONS["usa"], "SLUS_004.04")


if __name__ == "__main__":
    unittest.main()
