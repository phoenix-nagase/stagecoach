#!/usr/bin/env python3
"""Checks of tools/project.py, the reader of a game's stagecoach.toml:
python3 tools/tests/test_project.py"""
import os
import sys
import tempfile
import tomllib
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, "fixtures", "stagecoach.toml")
os.environ["STAGECOACH_PROJECT"] = FIXTURE
sys.path.insert(0, os.path.join(HERE, ".."))
import project  # noqa: E402

# A made-up game: one boot program and one overlay, two releases.
SMALL = """
[game]
name = "Example"

[disc]
volume_id = "EXAMPLE"
files = ["DATA.BIN"]
extract_hook = "hooks/unpack.py"

[programs.boot]
load = 0x80010000
gp = 0x80020000
text = [0x80010800, 0x8001F000]

[programs.ov1]
load = 0x80100000
text = [0x80100000, 0x80104000]
sdata_g = 8

[[releases]]
tag = "us"
boot = "SLUS_000.01"

[[releases]]
tag = "jp"
boot = "SLPS_000.01"
version = "SLPS_000.01_jp"
macros = ["REGION_NTSC_J"]
"""


def small(root="/game"):
    return project.Project(tomllib.loads(SMALL), "/game/stagecoach.toml", root)


class RegionalLayout(unittest.TestCase):
    def test_overrides_and_defaults(self):
        data = tomllib.loads(SMALL)
        data["releases"][1].update(volume_id="OTHER", files=["NEW.BIN"],
                                   text={"ov1": [0x80101000, 0x80106000]})
        game = project.Project(data, "example")
        us, jp = game.release("us"), game.release("jp")
        self.assertEqual((us.volume_id, us.files), ("EXAMPLE", ("DATA.BIN",)))
        self.assertEqual((jp.volume_id, jp.files), ("OTHER", ("NEW.BIN",)))
        self.assertEqual(game.program_ranges("us")[0], game.program_ranges("jp")[0])
        self.assertEqual(game.program_ranges("jp")[1][1], (0x80101000, 0x80106000))
        self.assertEqual(game.program_ranges("us")[1][1], (0x80100000, 0x80104000))

    def test_loads_files_and_optional_program(self):
        data = tomllib.loads(SMALL)
        data["programs"]["ov1"]["only"] = ["jp"]
        data["releases"][1].update(loads={"boot": 0x80120000},
            text={"boot": [0x80120100, 0x80120500]},
            sources={"boot": ["src/shared.c", "src/other/boot.c"], "ov1": []})
        game = project.Project(data, "example")
        self.assertEqual([p.name for p in game.region_programs("us")], ["boot"])
        self.assertEqual(game.region_program("boot", "jp").rodata, (0x80120000, 0x80120100))
        self.assertEqual(game.unit_source("boot", "boot", "jp"), "src/other/boot.c")
        self.assertIsNone(game.unit_source("boot", "missing", "jp"))
        self.assertEqual(game.unit_source("boot", "boot", "us"), "src/boot.c")
        self.assertEqual(game.program_ranges("jp")[1][2], ())
        self.assertEqual(game.boot.load, 0x80010000)
        with self.assertRaises(project.ProjectError):
            game.region_program("ov1", "us")

    def test_invalid_selection(self):
        for paths in ("x.c", ["src/a.c", "src/b/a.c"], ["../x.c"], ["src/*.c"], ["x.o"]):
            data = tomllib.loads(SMALL)
            data["releases"][1]["sources"] = {"boot": paths}
            with self.subTest(paths=paths), self.assertRaises(project.ProjectError):
                project.Project(data, "example")

    def test_invalid_overrides(self):
        for overrides in ({"loads": {"boot": "bad"}}, {"sources": {"bad": []}},
                          {"files": "BOOT"}, {"volume_id": []}, {"text": []},
                          {"text": {"missing": [1, 2]}}, {"text": {"boot": [3, 2]}}):
            data = tomllib.loads(SMALL)
            data["releases"][1].update(overrides)
            with self.subTest(overrides=overrides), self.assertRaises(project.ProjectError):
                project.Project(data, "example")


class Fixture(unittest.TestCase):
    def test_programs_in_order(self):
        P = project.load()
        self.assertEqual(P.program_names(), ("main", "dat00", "dat01"))
        self.assertTrue(P.boot.boot and P.boot.name == "main")
        self.assertFalse(P.program("dat00").boot)

    def test_program_values(self):
        d = project.load().program("dat00")
        self.assertEqual(d.load, 0x80018000)
        self.assertEqual(d.rodata, (0x80018000, d.text[0]))
        self.assertEqual(d.sources, "src/dat00")
        self.assertEqual(d.source_glob, "src/dat00/*.c")
        self.assertEqual(d.variables, "include/dat00/variables.h")
        self.assertEqual(d.symbols, "symbol_addrs.dat00.txt")
        self.assertEqual(d.config_file("undefined_syms_auto"), "undefined_syms_auto.dat00.txt")
        self.assertEqual(d.sdata_g, 8)

    def test_releases(self):
        P = project.load()
        self.assertEqual(P.release_tags(), ("usa", "eur", "fra", "ger", "jpn1", "jpn"))
        self.assertEqual(P.release_of("SLPS_008.30", "1997042512000000\0"), "jpn")
        self.assertEqual(P.release_of("SLPS_008.30", "1997071003010000\0"), "jpn1")
        self.assertEqual(P.release_of("SLUS_004.04", None), "usa")
        self.assertIsNone(P.release_of("SLUS_999.99", None))
        self.assertEqual(P.release("jpn1").version, "SLPS_008.30_rev1")
        self.assertEqual(P.release("usa").version, "SLUS_004.04")
        self.assertEqual(P.macros("fra"),
                         {"REGION_FRA", "REGION_EUROPE", "REGION_PAL", "REGION_FRA_GER"})

    def test_cached(self):
        self.assertIs(project.load(), project.load(FIXTURE))

    def test_unknown_program(self):
        with self.assertRaises(SystemExit):
            project.load().program("dat02")


class Defaults(unittest.TestCase):
    def test_boot_program_defaults(self):
        b = small().program("boot")
        self.assertEqual((b.sources, b.include, b.symbols), ("src", "include", "symbol_addrs.txt"))
        self.assertEqual((b.description, b.category, b.sdata_g, b.end), ("boot", "boot", 0, 0))

    def test_other_program_defaults(self):
        o = small().program("ov1")
        self.assertEqual((o.sources, o.include, o.symbols),
                         ("src/ov1", "include/ov1", "symbol_addrs.ov1.txt"))
        self.assertEqual(o.sdata_g, 8)

    def test_game(self):
        P = small()
        self.assertEqual((P.name, P.volume_id, P.disc_files), ("Example", "EXAMPLE", ("DATA.BIN",)))
        self.assertEqual(P.reference, "us")
        self.assertEqual(P.shared_headers, ("common.h",))
        self.assertEqual(P.release("jp").version, "SLPS_000.01_jp")
        self.assertEqual(P.macros("us"), {"REGION_US"})

    def test_compiler_default(self):
        P = small()
        self.assertEqual(P.compiler, "gcc-2.7.2-psx")
        self.assertEqual(P.cpp_defines, ("-D__GNUC__=2",))
        self.assertEqual(P.toolchain(), os.path.join(project.TOOLS, "toolchain", "gcc-2.7.2-psx"))
        self.assertEqual(P.toolchain("gcc-2.6.3-psx"),
                         os.path.join(project.TOOLS, "toolchain", "gcc-2.6.3-psx"))

    def test_compiler_from_the_file(self):
        text = SMALL.replace("[programs.boot]", '[build]\ncompiler = "gcc-2.8.1-psx"\n\n[programs.boot]')
        P = project.Project(tomllib.loads(text), "x.toml")
        self.assertEqual(P.compiler, "gcc-2.8.1-psx")
        self.assertEqual(P.cpp_defines, ("-D__GNUC__=2", "-D__GNUC_MINOR__=8"))
        self.assertTrue(P.toolchain().endswith(os.path.join("toolchain", "gcc-2.8.1-psx")))
        self.assertEqual(project.implied_defines("gcc-2.6.3"),
                         ("-D__GNUC__=2", "-D__GNUC_MINOR__=6"))

    def test_four_part_versions_and_the_cpp_that_rejects_undef(self):
        self.assertEqual(project.implied_defines("gcc-2.7.2.1"), ("-D__GNUC__=2", "-D__GNUC_MINOR__=7"))
        self.assertEqual(project.implied_defines("gcc-2.7.2.3-fsf"), ("-D__GNUC__=2", "-D__GNUC_MINOR__=7"))
        self.assertEqual(project.implied_defines("gcc-2.95.2-psx"), ("-D__GNUC__=2", "-D__GNUC_MINOR__=95"))
        self.assertEqual(project.cpp_flags("gcc-2.8.1-psx"), ("-lang-c", "-undef"))
        self.assertEqual(project.cpp_flags("gcc-2.91.66-psx"), ("-lang-c", "-undef"))
        self.assertEqual(project.cpp_flags("gcc-2.95.2-psx"), ("-lang-c",))
        self.assertEqual(project.cpp_flags("gcc-3.0.1"), ("-lang-c",))
        text = SMALL.replace("[programs.boot]", '[build]\ncompiler = "gcc-2.7.2.1"\n\n[programs.boot]')
        self.assertEqual(project.Project(tomllib.loads(text), "x.toml").compiler, "gcc-2.7.2.1")
        P = project.Project(tomllib.loads(SMALL.replace(
            "[programs.boot]", '[build]\ncompiler = "gcc-2.95.2-psx"\n\n[programs.boot]')), "x.toml")
        self.assertEqual(P.cpp_flags, ("-lang-c",))

    def test_program_of_path(self):
        P = small()
        self.assertEqual(P.program_of_path("src/ov1/x.c"), "ov1")
        self.assertEqual(P.program_of_path("include/ov1/functions.h"), "ov1")
        self.assertEqual(P.program_of_path("src/x.c"), "boot")
        self.assertEqual(P.program_of_path("include/common.h"), "boot")
        self.assertEqual(P.program_of_path("drafts/func_80100010.ov1.c"), "ov1")
        self.assertEqual(P.program_of_path("drafts/func_80010010.c"), "boot")

    def test_headers(self):
        P = small()
        self.assertEqual(P.headers("boot"), ["common.h", "structs.h", "variables.h", "functions.h"])
        self.assertEqual(P.headers("ov1", own=("structs.h",)), ["common.h", "ov1/structs.h"])

    def test_variable_headers(self):
        with tempfile.TemporaryDirectory() as root:
            for h in ("variables.h", "types.h", "ov1/structs.h", "ov1/functions.h",
                      "ov1/variables.h", "ov1/hud.h", "ov1/cam.h", "ov1/notes.txt"):
                os.makedirs(os.path.dirname(os.path.join(root, "include", h)), exist_ok=True)
                open(os.path.join(root, "include", h), "w").close()
            P = small(root)
            # the boot program's directory is the include root: variables.h only
            self.assertEqual(P.variable_headers("boot"), ["include/variables.h"])
            self.assertEqual(P.variable_headers("ov1"), ["include/ov1/variables.h",
                                                         "include/ov1/cam.h", "include/ov1/hud.h"])
            os.unlink(os.path.join(root, "include", "ov1", "variables.h"))
            self.assertEqual(P.variable_headers("ov1"), ["include/ov1/cam.h", "include/ov1/hud.h"])


    def test_decl_headers(self):
        P = small()
        self.assertEqual(P.program("ov1").decl_headers, ())
        P = project.Project(tomllib.loads(SMALL.replace(
            "sdata_g = 8\n", 'sdata_g = 8\n\n[programs.ov1.decl_headers]\nwpn = "obj.h"\ncam_view = "menu.h"\n')),
            "x.toml")
        self.assertEqual(dict(P.program("ov1").decl_headers), {"wpn": "obj.h", "cam_view": "menu.h"})

    def test_perframe(self):
        P = small()
        self.assertEqual((P.step_counts, P.random_functions), ((), ("rand",)))
        P = project.Project(tomllib.loads(SMALL.replace(
            "[programs.boot]", '[perframe]\ncounts = ["frame_count"]\nrandom = ["rand", "my_rand"]\n\n[programs.boot]')),
            "x.toml")
        self.assertEqual((P.step_counts, P.random_functions), (("frame_count",), ("rand", "my_rand")))


class Errors(unittest.TestCase):
    def test_duplicate_releases(self):
        with self.assertRaisesRegex(project.ProjectError, "duplicate release"):
            project.Project(tomllib.loads(SMALL.replace('tag = "jp"', 'tag = "us"')), "game.toml")

    def test_overlay_region_gp(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "config/jp"))
            with open(os.path.join(root, "config/jp/ov1.yaml"), "w") as f:
                f.write("# gp_value: 0xdead\noptions:\n  gp_value: 0x0\n")
            self.assertEqual(small(root).region_gp("ov1", "jp"), 0)
            self.assertIsNone(small(root).region_gp("ov1", "us"))

    def test_bad_perframe(self):
        for v in ('counts = "frame_count"', 'random = ["rand()"]'):
            bad = SMALL.replace("[programs.boot]", f"[perframe]\n{v}\n\n[programs.boot]")
            with self.assertRaisesRegex(project.ProjectError, "perframe"):
                project.Project(tomllib.loads(bad), "x.toml")

    def test_bad_decl_headers(self):
        for v in ('wpn = "obj"', 'wpn = "ov1/obj.h"', "wpn = 3"):
            bad = SMALL.replace("sdata_g = 8\n", f"sdata_g = 8\n\n[programs.ov1.decl_headers]\n{v}\n")
            with self.assertRaisesRegex(project.ProjectError, "decl_headers"):
                project.Project(tomllib.loads(bad), "x.toml")

    def test_bad_compiler(self):
        for v in ('"2.8.1-psx"', '"gcc-2.8"', "281"):
            bad = SMALL.replace("[programs.boot]", f"[build]\ncompiler = {v}\n\n[programs.boot]")
            with self.assertRaisesRegex(project.ProjectError, "build.compiler"):
                project.Project(tomllib.loads(bad), "x.toml")

    def test_bad_range(self):
        bad = SMALL.replace("text = [0x80100000, 0x80104000]", "text = [0x80104000, 0x80100000]")
        with self.assertRaises(project.ProjectError):
            project.Project(tomllib.loads(bad), "x.toml")

    def test_missing_key(self):
        bad = SMALL.replace("load = 0x80100000\n", "")
        with self.assertRaisesRegex(project.ProjectError, "programs.ov1: no load"):
            project.Project(tomllib.loads(bad), "x.toml")

    def test_missing_file(self):
        with self.assertRaises(SystemExit):
            project.load(os.path.join(HERE, "fixtures", "no-such.toml"))


class Hooks(unittest.TestCase):
    def test_hook_imported_from_the_game(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "hooks"))
            with open(os.path.join(root, "hooks", "unpack.py"), "w") as f:
                f.write("def extract(region_dir):\n    return {'ov1': {'size': 4}}\n")
            hook = small(root).hook("extract_hook")
            self.assertEqual(hook.extract(root), {"ov1": {"size": 4}})

    def test_no_hook(self):
        self.assertIsNone(project.load().hook("extract_hook"))

    def test_missing_hook(self):
        with self.assertRaises(SystemExit):
            small("/no/such/root").hook("extract_hook")


OTHER = os.path.join(HERE, "fixtures", "other.toml")


class RegionValues(unittest.TestCase):
    def test_fixture_value_macros(self):
        rv = project.load().region_values
        self.assertEqual(rv[1].macro, "USA_EUR")
        self.assertEqual(rv[1].groups, (("usa", "jpn1", "jpn"), ("eur", "fra", "ger")))

    def test_other_game(self):
        P = project.load(OTHER)
        self.assertEqual(P.reference, "jp")
        self.assertEqual(P.release_tags(), ("jp", "us", "eu", "uk"))
        self.assertEqual([v.macro for v in P.region_values], ["JP_US_PAL", "NTSC_PAL"])
        self.assertEqual(P.macro_groups(), [("REGION_PAL", frozenset({"eu", "uk"}))])
        self.assertEqual(P.region_macro("uk"), "REGION_UK")

    def test_macro_groups_one_per_set_larger_first(self):
        groups = project.load().macro_groups()
        self.assertEqual([m for m, _ in groups], ["REGION_EUROPE", "REGION_FRA_GER", "REGION_JAPAN"])

    def test_none(self):
        self.assertEqual(small().region_values, ())

    def test_unknown_release(self):
        bad = SMALL + '[[region_values]]\nmacro = "US_XX"\ngroups = [["us"], ["xx"]]\n'
        with self.assertRaisesRegex(project.ProjectError, "'xx' unknown"):
            project.Project(tomllib.loads(bad), "x.toml")

    def test_one_group(self):
        bad = SMALL + '[[region_values]]\nmacro = "US"\ngroups = [["us"]]\n'
        with self.assertRaisesRegex(project.ProjectError, "two or more groups"):
            project.Project(tomllib.loads(bad), "x.toml")

    def test_reference_must_be_a_release(self):
        bad = SMALL.replace('name = "Example"', 'name = "Example"\nreference = "eu"')
        with self.assertRaisesRegex(project.ProjectError, "reference 'eu'"):
            project.Project(tomllib.loads(bad), "x.toml")


if __name__ == "__main__":
    unittest.main()
