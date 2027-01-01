"""tools/regionmap.py: the subsegment lines it rewrites for another release."""
import os
import sys
import tempfile
import unittest

os.environ["STAGECOACH_PROJECT"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "stagecoach.toml")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import regionmap  # noqa: E402


class RegionalProbeTest(unittest.TestCase):
    def test_moved_function_and_duplicate(self):
        text = b"abcd" + bytes(2) + b"efghij"
        target = b"abcd12efghij"
        image = b"xxxx" + target + target + b"abcd12ef"
        fields = {4: "R_MIPS_LO16"}
        self.assertEqual(list(regionmap.function_offsets(image, text, fields)), [4, 16])
        self.assertEqual(list(regionmap.function_offsets(b"x" + target, text, fields)), [])
        self.assertEqual(list(regionmap.function_offsets(target.replace(b"ef", b"zz"), text, fields)), [])

    def test_jump_keeps_opcode(self):
        text = b"abcd" + bytes(4)
        image = b"abcd" + bytes([1, 2, 3, 3]) + b"abcd" + bytes([1, 2, 3, 4])
        self.assertEqual(list(regionmap.function_offsets(image, text, {4: "R_MIPS_26"})), [0])

    def test_invalid_fields(self):
        for fields in ({1: "R_MIPS_LO16"}, {4: "R_MIPS_26"}, {0: "unknown"}, {0: "R_MIPS_32"}):
            with self.assertRaises(ValueError):
                list(regionmap.function_offsets(bytes(8), bytes(4), fields))

    def test_ambiguous_calls_both_directions(self):
        votes = {1: {5: 10}, 2: {6: 1, 7: 99}, 3: {6: 5}, 4: {8: 2}, 9: {8: 1}}
        unique, conflicts = regionmap.call_targets(votes)
        self.assertEqual(unique, {1: 5})
        self.assertEqual(set(conflicts), {2, 3, 4, 9})


class PreparedBuildTest(unittest.TestCase):
    def test_cross_program_alignment(self):
        from types import SimpleNamespace

        def build(name, region, load):
            return SimpleNamespace(prog=name, region=region, load=load, gp=0,
                                   code_start=load, code_end=load + 8, pieces=[(load, 8)],
                                   words=[0x03E00008, 0], words_at=lambda a, n: [0x03E00008, 0],
                                   inside=lambda addr: load <= addr < load + 8)

        src = build("game", "usa", 0x80012000)
        dst = build("launcher", "eur", 0x80023000)
        mapping = regionmap.Mapping.from_builds(src, dst)
        self.assertEqual(mapping.addr(src.load), (dst.load, "code"))
        self.assertEqual(mapping.addr(src.load + 4), (dst.load + 4, "code"))


class SubsegmentTest(unittest.TestCase):
    def moved(self, line, offset, raw=False):
        m = regionmap.SUBSEG.match(line)
        self.assertIsNotNone(m, line)
        return int(m.group(2), 16), regionmap.subsegment_text(m.group(1), offset, m.group(3), raw)

    def test_list_form(self):
        self.assertEqual(self.moved("      - [0xF938, .data, movie]", 0xF9F4),
                         (0xF938, "      - [0xF9F4, .data, movie]\n"))

    def test_dictionary_form(self):
        line = "      - {start: 0x22A40, type: .sdata, name: cd_loader, linker_section_order: .data}"
        self.assertEqual(self.moved(line, 0x22AFC),
                         (0x22A40, "      - {start: 0x22AFC, type: .sdata, name: cd_loader, "
                                   "linker_section_order: .data}\n"))

    def test_raw_keeps_a_c_files_piece_as_assembly(self):
        """`raw <program> <offset>` in regionmap.txt: USA's C defines the
        range, this release assembles it."""
        self.assertEqual(self.moved("      - [0xF938, .data, movie]", 0xF9F4, raw=True)[1],
                         "      - [0xF9F4, data]\n")
        line = "      - {start: 0x22A40, type: .sdata, name: cd_loader, linker_section_order: .data}"
        self.assertEqual(self.moved(line, 0x22AFC, raw=True)[1], "      - [0x22AFC, data]\n")

    def test_c_data_pieces(self):
        """The pieces whose inner names the linker must supply here."""
        self.assertTrue(regionmap.C_DATA.match("      - [0x92874, .data, flt_main]"))
        self.assertTrue(regionmap.C_DATA.match(
            "      - {start: 0x22A40, type: .sdata, name: cd_loader, linker_section_order: .data}"))
        self.assertTrue(regionmap.C_DATA.match("      - [0x68, .rodata, flt_main]"))
        for line in ("      - [0x92A50, data]", "      - [0x3F24, c, flt_main]",
                     "      - [0x11C4, rodata]", "      # - [0x92874, .data, flt_main]"):
            self.assertIsNone(regionmap.C_DATA.match(line), line)

    def test_a_comment_is_not_a_subsegment(self):
        self.assertIsNone(regionmap.SUBSEG.match("      # - [0x100, c, old]"))


class OwnLabelsTest(unittest.TestCase):
    YAML = ["      - [0x100, .data, unit]\n", "      - [0x200, data]\n",
            "      - {start: 0x300, type: .sdata, name: unit, linker_section_order: .data}\n",
            "      - [0x400, data]\n", "      - [0x500, .rodata, unit]\n", "      - [0x600, rodata]\n"]

    def test_an_own_name_inside_a_c_piece_that_no_c_uses_is_a_label(self):
        own = ("D_80010110 = 0x80010110;\ncaptions = 0x80010108;\n"
               "D_80010210 = 0x80010210;\nD_80010304 = 0x80010304; // note\n"
               "func_80010120 = 0x80010120; // type:func\n"
               "D_80010504 = 0x80010504;\nD_80010604 = 0x80010604;\n")
        self.assertEqual(regionmap.own_labels(own, self.YAML, 0x80010000, {"captions"}),
                         [(0x80010110, "D_80010110"), (0x80010304, "D_80010304"),
                          (0x80010504, "D_80010504")])

    def test_nothing_without_c_pieces(self):
        self.assertEqual(regionmap.own_labels("D_80010110 = 0x80010110;\n",
                                              ["      - [0x100, data]\n", "      - [0x200, data]\n"],
                                              0x80010000, set()), [])


class CDataRangesTest(unittest.TestCase):
    def test_the_last_data_piece_ends_where_the_cleared_data_starts(self):
        """With no raw piece after it, a C file's last .sdata piece runs to
        the offset the cleared pieces start at, not to the segment's end."""
        yaml = ("      - [0x100, .data, unit]\n"
                "      - {start: 0x180, type: .sdata, name: unit, linker_section_order: .data}\n"
                "      - {start: 0x184, type: sbss, vram: 0x80010188, name: sbss_crt0}\n"
                "      - {start: 0x184, type: .sbss, vram: 0x80010190, name: unit}\n"
                "      - {start: 0x184, type: .bss, vram: 0x800101A0, name: unit}\n"
                "  - [0x800]\n")
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "config", "usa"))
            with open(os.path.join(d, "config", "usa", "dat00.yaml"), "w") as f:
                f.write(yaml)
            repo = regionmap.REPO
            regionmap.REPO = d
            try:
                got = regionmap.c_data_ranges("dat00", "usa", 0x80010000, here=True)
            finally:
                regionmap.REPO = repo
        self.assertEqual(got, [(0x80010100, 0x80010180, False), (0x80010180, 0x80010184, False),
                               (0x80010190, 0x800101A0, True)])


class AbsoluteFuncsTest(unittest.TestCase):
    def test_usa_undefined_funcs_reach_the_linker_unless_named_here(self):
        """A jal in data inside the code (a "Ps" stamp) targets a fixed address
        that can fall in read-only data a C file owns in another release."""
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "config", "usa"))
            with open(os.path.join(d, "config", "usa", "undefined_funcs_auto.dat00.txt"), "w") as f:
                f.write("func_8001CD40 = 0x8001CD40;\nfunc_8025CD40 = 0x8025CD40;\n"
                        "odd_name = 0x80010000;\n")
            repo = regionmap.REPO
            regionmap.REPO = d
            try:
                got = regionmap.absolute_funcs("dat00", {"func_8025CD40"})
            finally:
                regionmap.REPO = repo
        self.assertEqual(got, [(0x8001CD40, "func_8001CD40")])


class AsmWordsTest(unittest.TestCase):
    def test_names_from_release_split_counts(self):
        """A release whose C includes another release's split (the first
        Japanese release builds Rev 1's title_save_prompt) uses its names."""
        with tempfile.TemporaryDirectory() as d:
            for r in ("jpn", "jpn1"):
                os.makedirs(os.path.join(d, "config", r))
                os.makedirs(os.path.join(d, "asm", r, "dat00", "nonmatchings", "u"))
            os.makedirs(os.path.join(d, "src"))
            with open(os.path.join(d, "config", "jpn", "regionmap.txt"), "w") as f:
                f.write("names-from jpn1\n")
            with open(os.path.join(d, "src", "u.c"), "w") as f:
                f.write('INCLUDE_REGION_ASM("asm/jpn1/dat00/nonmatchings/u", f);\n')
            with open(os.path.join(d, "asm", "jpn1", "dat00", "nonmatchings", "u", "f.s"), "w") as f:
                f.write("lui $a0, %hi(str_press)\n")
            repo, cache = regionmap.REPO, dict(regionmap._ASM_WORDS)
            regionmap.REPO = d
            regionmap._ASM_WORDS.clear()
            try:
                self.assertIn("str_press", regionmap.asm_words("jpn", "dat00"))
            finally:
                regionmap.REPO = repo
                regionmap._ASM_WORDS.clear()
                regionmap._ASM_WORDS.update(cache)


class AsmWordsOtherReleaseTest(unittest.TestCase):
    def test_another_release_stub_does_not_count(self):
        """Europe's split holds a title_save_prompt.s too, but only the
        Japanese releases build it as assembly: its names are not Europe's."""
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "config", "eur"))
            os.makedirs(os.path.join(d, "asm", "eur", "dat00", "nonmatchings", "u"))
            os.makedirs(os.path.join(d, "src"))
            with open(os.path.join(d, "src", "u.c"), "w") as f:
                f.write('INCLUDE_REGION_ASM("asm/jpn1/dat00/nonmatchings/u", f);\n'
                        'INCLUDE_ASM("asm/usa/dat00/nonmatchings/u", g);\n')
            for fn, word in (("f", "str_jp"), ("g", "str_all")):
                with open(os.path.join(d, "asm", "eur", "dat00", "nonmatchings", "u", fn + ".s"), "w") as f:
                    f.write("lui $a0, %%hi(%s)\n" % word)
            repo, cache = regionmap.REPO, dict(regionmap._ASM_WORDS)
            regionmap.REPO = d
            regionmap._ASM_WORDS.clear()
            try:
                words = regionmap.asm_words("eur", "dat00")
            finally:
                regionmap.REPO = repo
                regionmap._ASM_WORDS.clear()
                regionmap._ASM_WORDS.update(cache)
        self.assertIn("str_all", words)
        self.assertNotIn("str_jp", words)


class DataAddrTest(unittest.TestCase):
    """A table no instruction reaches, holding code addresses that differ
    between releases, between two reached addresses that disagree: the
    pointer to it decides."""

    def mapping(self):
        import collections
        from types import SimpleNamespace
        mp = regionmap.Mapping.__new__(regionmap.Mapping)
        load = 0x1000
        usa = [0] * 16
        other = [0] * 20
        usa[4:6] = [0x100, 0x104]          # the table at 0x1010: code addresses
        other[4 + 1:6 + 1] = [0x200, 0x204]  # here at 0x1014, other code
        usa[8] = 0x1010                    # the pointer to it, at 0x1020
        other[9] = 0x1014
        mp.usa = SimpleNamespace(load=load, words=usa, code_start=0, code_end=0x100)
        mp.other = SimpleNamespace(load=load, words=other, code_start=0, code_end=0x100)
        mp.pairs = collections.defaultdict(collections.Counter)
        mp.pairs[0x1008][0x1008 + 8] += 1  # a stray pairing below
        mp.pairs[0x1020][0x1024] += 1      # the pointer, reached
        mp._data_keys = sorted(mp.pairs)
        return mp

    def test_pointer_decides(self):
        self.assertEqual(self.mapping().data_addr(0x1010), (0x1014, "pointer"))

    def test_no_pointer_stays_unmapped(self):
        mp = self.mapping()
        mp.usa.words[8] = 0
        self.assertEqual(mp.data_addr(0x1010), (None, None))


class ClearedPieceTest(unittest.TestCase):
    """Pieces of cleared data: told apart by `vram:`, which is mapped."""

    def test_vram_goes_through_the_mapping(self):
        rest = ", type: .bss, vram: 0x80020010, name: unit}"
        out, bad = regionmap.vram_text(rest, 0x80020000, 0x80030000, lambda a: a + 0x100)
        self.assertEqual(out, ", type: .bss, vram: 0x80020110, name: unit}")
        self.assertIsNone(bad)

    def test_the_first_piece_starts_where_the_data_ends_here(self):
        rest = ", type: sbss, vram: 0x80020000, name: pad}"
        out, bad = regionmap.vram_text(rest, 0x80020000, 0x80030000, lambda a: None)
        self.assertEqual(out, ", type: sbss, vram: 0x80030000, name: pad}")
        self.assertIsNone(bad)

    def test_unmapped_is_reported_and_kept(self):
        rest = ", type: bss, vram: 0x80020040}"
        out, bad = regionmap.vram_text(rest, 0x80020000, 0x80030000, lambda a: None)
        self.assertEqual((out, bad), (rest, 0x80020040))

    def test_a_piece_with_bytes_has_no_vram(self):
        rest = ", type: .sdata, name: unit, linker_section_order: .data}"
        self.assertEqual(regionmap.vram_text(rest, 1, 2, lambda a: 0), (rest, None))

    def test_bss_size_runs_to_the_mapped_end(self):
        # USA: image ends 0x80021000, cleared data 0x500 more; here the end
        # is 0x80031700 and the image ends at 0x80031800 less 0x800.
        self.assertEqual(regionmap.bss_size_here(0x500, 0x80021000, 0x80031000,
                                                 lambda a: a + 0x10200), 0x700)
        self.assertIsNone(regionmap.bss_size_here(0x500, 0x80021000, 0x80031000, lambda a: None))
        self.assertIsNone(regionmap.bss_size_here(0x500, 0x80021000, 0x80040000, lambda a: a))

    def test_region_config_reads_vram_lines(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "config", "xx"))
            with open(os.path.join(d, "config", "xx", "regionmap.txt"), "w") as f:
                f.write("vram prog 0x80020040 0x80030048  # why\n")
            old, regionmap.REPO = regionmap.REPO, d
            try:
                cfg = regionmap.region_config("xx")
            finally:
                regionmap.REPO = old
        self.assertEqual(cfg["vram"], {("prog", 0x80020040): 0x80030048})


class StaticNamesTest(unittest.TestCase):
    def test_local_data_symbols_only(self):
        table = """
   Num:    Value  Size Type    Bind   Vis      Ndx Name
     3: 80020000     0 SECTION LOCAL  DEFAULT    3 .data
    41: 80020010     0 NOTYPE  LOCAL  DEFAULT    4 unit_state
    42: 80020014     4 OBJECT  LOCAL  DEFAULT    4 unit_count
    43: 80010000    32 FUNC    LOCAL  DEFAULT    1 helper
    44: 80020020     0 NOTYPE  GLOBAL DEFAULT    4 shared
    45: 80020030     0 NOTYPE  LOCAL  DEFAULT  ABS fixed
"""
        self.assertEqual(regionmap.static_names(table), {"unit_state", "unit_count"})

    def test_cleared_c_pieces_run_to_the_next_piece(self):
        cleared = [(0x80020000, False), (0x80020008, True), (0x80020040, False),
                   (0x80020100, True)]
        self.assertEqual(regionmap.cleared_ranges(cleared), [(0x80020008, 0x80020040, True)])
        line = "      - {start: 0x1F930, type: .bss, vram: 0x800B8780, name: unit}"
        self.assertTrue(regionmap.C_CLEARED.match(line))
        self.assertFalse(regionmap.C_CLEARED.match(line.replace(".bss", "bss")))

    def test_a_static_an_assembly_function_names_gets_a_label(self):
        statics = {"unit_state", "unit_count"}
        asm = {"unit_state", "other"}
        self.assertTrue(regionmap.asm_static("unit_state", statics, asm))
        self.assertFalse(regionmap.asm_static("unit_count", statics, asm))
        self.assertFalse(regionmap.asm_static("other", statics, asm))

    def test_linker_names(self):
        prog = next(iter(regionmap.twins.P.programs))
        for name in (f"{prog}_DATA_END", f"{prog}_bss_VRAM", f"{prog}_SBSS_START"):
            self.assertTrue(regionmap.LINKER_NAME.match(name), name)
        self.assertFalse(regionmap.LINKER_NAME.match(f"{prog}_bss_buf"))


class SubsegmentUnitTest(unittest.TestCase):
    def test_the_unit_a_subsegment_line_names(self):
        self.assertEqual(regionmap.subsegment_unit(", .rodata, 6991C]"), "6991C")
        self.assertEqual(regionmap.subsegment_unit(", type: .sdata, name: keycfg, x: y}"), "keycfg")
        self.assertIsNone(regionmap.subsegment_unit(", rodata]"))


class SplitLabelsTest(unittest.TestCase):
    """The names a release's split made up: by the address each labels, so
    that what an earlier run wrote in the symbol file does not decide them
    (bellissima#55: two checkouts wrote two German symbol files)."""

    BSS = (".section .bss\n\n"
           "dlabel D_800BE574\n    /* 800BE524 */ .space 0x04\n\n"
           "dlabel D_800BE574\n    /* 800BE574 */ .space 0x04\n\n"
           "dlabel D_800BE578\n    /* 800BE578 */ .space 0x04\n\n"
           "dlabel land_zone\n    /* 800BE580 */ .space 0x04\n")
    DATA = "dlabel D_800B7930\n    /* 9F930 800B7930 */ .short 0x0\n"

    def labels(self, symbols, files, auto=""):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "config", "ger"))
            with open(os.path.join(d, "config", "ger", regionmap.SYMFILE["dat00"]), "w") as f:
                f.write(symbols)
            with open(os.path.join(d, "config", "ger", "undefined_syms_auto.dat00.txt"), "w") as f:
                f.write(auto)
            for name, text in files.items():
                path = os.path.join(d, "asm", "ger", "dat00", "data", name)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w") as f:
                    f.write(text)
            repo = regionmap.REPO
            regionmap.REPO = d
            try:
                return regionmap.split_labels("ger", "dat00")[0]
            finally:
                regionmap.REPO = repo

    def test_a_name_an_earlier_run_moved_still_labels_its_own_address(self):
        """The symbol file gives D_800BE574 another release's address for it
        (0x800BE524); the split names 0x800BE574 D_800BE574 all the same."""
        with_name = self.labels("D_800BE574 = 0x800BE524; // segment:dat00 fra's name\n"
                                "land_zone = 0x800BE580;\n", {"commons.bss.s": self.BSS})
        bss = self.BSS.replace("dlabel D_800BE574\n    /* 800BE524 */ .space 0x04\n\n", "")
        without = self.labels("land_zone = 0x800BE580;\n", {"commons.bss.s": bss})
        self.assertEqual(with_name, {"D_800BE574", "D_800BE578"})
        self.assertEqual(with_name, without)

    def test_a_name_the_symbol_file_places_elsewhere_alone_is_not_made_up(self):
        bss = "dlabel D_800BE574\n    /* 800BE524 */ .space 0x04\n"
        self.assertEqual(self.labels("D_800BE574 = 0x800BE524;\n", {"commons.bss.s": bss}), set())

    def test_initialised_data_and_cleared_data_outside_the_split(self):
        got = self.labels("", {"x.data.s": self.DATA},
                          auto="D_800BE600 = 0x800BE600;\nD_8001BD32 = 0x8001D3CA;\n")
        self.assertEqual(got, {"D_800B7930", "D_800BE600"})

    def test_an_address_the_symbol_file_names_is_not_made_up(self):
        self.assertEqual(self.labels("hud_pos = 0x800B7930;\n", {"x.data.s": self.DATA}), set())

    def test_no_split_is_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            repo = regionmap.REPO
            regionmap.REPO = d
            try:
                with self.assertRaises(SystemExit):
                    regionmap.split_labels("ger", "dat00")
            finally:
                regionmap.REPO = repo


if __name__ == "__main__":
    unittest.main()
