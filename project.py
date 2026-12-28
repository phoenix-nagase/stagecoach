#!/usr/bin/env python3
"""The game this checkout decompiles, as its project file describes it.

Every tool that needs to know the game (its programs, their addresses and
files, its releases, its disc) reads it here, from `stagecoach.toml` at the
game repository's root: the directory above `tools/`. STAGECOACH_PROJECT names
another file (the tests use `tests/fixtures/stagecoach.toml`).

    import project
    P = project.load()
    P.name                      # the game's name
    P.programs                  # {name: Program}, the boot program first
    P.program("<name>").load    # load address
    P.release("<tag>").version  # the version name a progress tracker shows
    P.reference                 # the release the C is written for
    P.compiler, P.toolchain()   # the compiler ([build] compiler) and its directory
    P.cpp_defines               # the -D options its cpp gets, as the Makefile's

Usage:  tools/project.py [programs|releases|regions|compiler|cpp|show]
    programs   the program names, one per line
    releases   the release tags, the reference first, in build order
    regions    the same, without the reference (what tools/allregions.sh maps)
    compiler   the compiler's directory under tools/toolchain, then the cpp
               defines it implies, on one line (what tools/ccasm.sh reads)
    cpp        the options cpp gets: `-lang-c`, `-undef` where the compiler's
               cpp takes it (not GCC 2.95's), then the defines
    show       everything, as the tools read it

The file's keys are in tools/README.md ("Starting a new game").
"""
import dataclasses
import glob
import importlib.util
import os
import re
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
# The game repository: Stagecoach is its tools/ directory.
ROOT = os.path.dirname(TOOLS)
FILENAME = "stagecoach.toml"
ENV = "STAGECOACH_PROJECT"


# The compiler a game is built with when its project file names none: the
# build under tools/toolchain/ that tools/get_toolchain.sh makes by default.
DEFAULT_COMPILER = "gcc-2.7.2-psx"


class ProjectError(Exception):
    pass


def _version(compiler):
    """(major, minor) of a compiler build's name, `gcc-<major>.<minor>.<patch>`
    with any further `.<n>` (gcc-2.7.2.1) and a `-<suffix>` (gcc-2.8.1-psx);
    ProjectError for another name."""
    m = isinstance(compiler, str) and re.fullmatch(
        r"gcc-(\d+)\.(\d+)\.\d+(?:\.\d+)*(?:-[\w.-]+)?", compiler)
    if not m:
        raise ProjectError(f"compiler {compiler!r}: want gcc-<major>.<minor>.<patch>[-<suffix>], "
                           "a directory under tools/toolchain/")
    return int(m.group(1)), int(m.group(2))


def cpp_flags(compiler):
    """The options before the defines that the game's Makefile gives cpp:
    `-lang-c -undef`; GCC 2.95's preprocessor (cpplib) rejects -undef, so for
    it, and later builds, just `-lang-c`."""
    return ("-lang-c",) if _version(compiler) >= (2, 95) else ("-lang-c", "-undef")


def implied_defines(compiler):
    """The -D options cpp gets for a compiler (`gcc-<major>.<minor>...`), as
    the game's Makefile passes them: `-D__GNUC__=<major>` and
    `-D__GNUC_MINOR__=<minor>`, but for the default compiler only
    `-D__GNUC__=2` (the Makefile of a GCC 2.7.2 game passes no minor, and the
    tools never have)."""
    major, minor = _version(compiler)
    if compiler == DEFAULT_COMPILER:
        return ("-D__GNUC__=2",)
    return (f"-D__GNUC__={major}", f"-D__GNUC_MINOR__={minor}")


def make_var(name, region=None, root=None):
    """The game's Makefile variable `name` as a list of words, its make
    variables expanded for the release (`make REGION=<region>` is asked, with a
    `$(info)` in a makefile read after the game's own: the Makefile's other
    targets do not run), or None where there is no Makefile or the variable is
    empty or not set. Where `make` fails, the variable's definition on its
    own line, split at spaces (a recursive one then keeps its $(...))."""
    import shlex
    import subprocess
    import tempfile
    root = root or ROOT
    path = os.path.join(root, "Makefile")
    if not os.path.exists(path):
        return None
    with open(path) as f:
        text = f.read()
    m = re.search(r"^%s\s*[:?]?=\s*((?:.*\\\n)*.*)$" % re.escape(name), text, re.M)
    if not m:
        return None
    raw = m.group(1).replace("\\\n", " ").split()
    with tempfile.NamedTemporaryFile("w", suffix=".mk") as f:
        f.write(f"$(info $({name}))\n_stagecoach_vars:\n\t@:\n")
        f.flush()
        r = subprocess.run(["make", "-s", "--no-print-directory", "-f", path, "-f", f.name,
                            "_stagecoach_vars"] + ([f"REGION={region}"] if region else []),
                           cwd=root, capture_output=True, text=True)
    if r.returncode == 0 and r.stdout.strip():
        try:
            return shlex.split(r.stdout.strip().splitlines()[-1])
        except ValueError:
            pass
    return raw or None


def _toml():
    try:
        import tomllib
        return tomllib
    except ImportError:
        pass
    # Started through the shebang's older python: run the tool again under
    # the repository's .venv, as each tool's main does.
    main = sys.modules.get("__main__")
    if getattr(main, "__file__", "").endswith(".py") and os.path.exists(sys.argv[0]):
        sys.path.insert(0, TOOLS)
        import _venv
        _venv.reexec()
    try:
        import tomli as tomllib
        return tomllib
    except ImportError:
        raise SystemExit("reading stagecoach.toml needs Python 3.11 or later "
                         "(the repository's .venv)") from None


def _range(v, where):
    if v is None:
        return None
    if not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, int) for x in v)
            and v[0] <= v[1]):
        raise ProjectError(f"{where}: want [start, end] addresses, got {v!r}")
    return (v[0], v[1])


def _decl_headers(v, where):
    if not isinstance(v, dict) or not all(
            isinstance(h, str) and h.endswith(".h") and "/" not in h for h in v.values()):
        raise ProjectError(f"{where}: want {{prefix = \"<header>.h\", ...}}, got {v!r}")
    return tuple(sorted(v.items()))


@dataclasses.dataclass(frozen=True)
class Program:
    """One linked program: the boot executable or one loaded at run time."""
    name: str
    load: int                 # where its image loads
    gp: int                   # its $gp
    end: int                  # end of its address space (image and bss)
    text: tuple               # [start, end) of its code
    sources: str              # directory of its C units, from the root
    include: str              # directory of its own headers
    symbols: str              # its symbol file in config/<release>/
    sdata_g: int              # the -G most of its C units are built with
    doc: str                  # its document, or ""
    description: str          # its row in README.md's Status table
    category: str             # its category in an objdiff report
    boot: bool                # the boot executable (built first, always present)
    only: tuple = ()          # available on these releases, or all when empty
    decl_headers: tuple = ()  # ((prefix or name, header), ...): where a shared
                              # declaration goes when no header is named for its prefix

    @property
    def rodata(self):
        """[start, end) of what precedes the code: read-only data."""
        return (self.load, self.text[0])

    @property
    def source_glob(self):
        return os.path.join(self.sources, "*.c")

    @property
    def variables(self):
        return os.path.join(self.include, "variables.h")

    @property
    def functions(self):
        return os.path.join(self.include, "functions.h")

    @property
    def structs(self):
        return os.path.join(self.include, "structs.h")

    @property
    def yaml(self):
        return self.name + ".yaml"

    @property
    def ld(self):
        return self.name + ".ld"

    def config_file(self, kind):
        """A splat symbol file of this program by its kind: symbol_addrs,
        undefined_funcs_auto, undefined_syms_auto, code_labels."""
        return self.symbols.replace("symbol_addrs", kind, 1)


@dataclasses.dataclass(frozen=True)
class Release:
    """One release of the game on disc."""
    tag: str                  # short name: config/<tag>/, disc/<tag>/, build/<tag>/
    boot: str                 # the boot file SYSTEM.CNF names
    date: str                 # volume creation date (YYYYMMDD) when the boot file
                              # name alone does not tell this release, else ""
    version: str              # the version name a progress tracker shows
    macros: tuple             # C macros besides REGION_<TAG> that its build defines
    pieces: int               # pieces that need a regional variant (progress), or 0
    volume_id: str            # defaults to [disc]
    files: tuple
    text: dict                # code range overrides by program
    loads: dict               # load address overrides
    sources: dict             # optional exact C input lists by program


@dataclasses.dataclass(frozen=True)
class RegionValue:
    """A macro of the game's headers that picks one of its arguments by
    release: the n-th argument in the releases of groups[n]."""
    macro: str
    groups: tuple             # (tuple of release tags, ...), in argument order


class Project:
    def __init__(self, data, path, root=ROOT):
        self.path = path
        self.root = root
        game = data.get("game", {})
        self.name = game.get("name") or os.path.basename(root)
        self.include_root = game.get("include", "include")
        self.shared_headers = tuple(game.get("shared_headers", ["common.h"]))
        disc = data.get("disc", {})
        self.volume_id = disc.get("volume_id", "")
        self.disc_files = tuple(disc.get("files", []))
        self.extract_hook = disc.get("extract_hook", "")
        build = data.get("build", {})
        # cc1's options besides -quiet and -G, and maspsx's besides -G, as the
        # Makefile passes them: the tools compile a candidate the same way.
        self.cc1_flags = tuple(build.get("cc1_flags", ["-O2"]))
        self.maspsx_flags = tuple(build.get("maspsx_flags", []))
        # The compiler build under tools/toolchain/ the Makefile runs, and the
        # -D options its cpp gets (implied_defines).
        self.compiler = build.get("compiler", DEFAULT_COMPILER)
        try:
            self.cpp_defines = implied_defines(self.compiler)
            self.cpp_flags = cpp_flags(self.compiler)
        except ProjectError as e:
            raise ProjectError(f"{path}: build.{e}") from None
        # The logic's step counts (variables read as a time) and the random
        # number functions: what tags.py --perframe --candidates looks for
        # (docs/delta-time.md).
        perframe = data.get("perframe", {})
        for key in ("counts", "random"):
            v = perframe.get(key, [] if key == "counts" else ["rand"])
            if not (isinstance(v, list) and all(isinstance(x, str) and x.isidentifier() for x in v)):
                raise ProjectError(f"{path}: perframe.{key}: want a list of names, got {v!r}")
        self.step_counts = tuple(perframe.get("counts", []))
        self.random_functions = tuple(perframe.get("random", ["rand"]))
        self.programs = {}
        for i, (name, p) in enumerate((data.get("programs") or {}).items()):
            where = f"{path}: programs.{name}"
            only = p.get("only", [])
            if not isinstance(only, list) or not all(isinstance(t, str) for t in only) or (not i and only):
                raise ProjectError(f"{where}: only must list release tags for a non-boot program")
            try:
                self.programs[name] = Program(
                    name=name, only=tuple(only), load=p["load"], gp=p.get("gp", 0), end=p.get("end", 0),
                    text=_range(p["text"], where + ".text"),
                    sources=p.get("sources", "src" if i == 0 else f"src/{name}"),
                    include=p.get("include", self.include_root if i == 0
                                  else f"{self.include_root}/{name}"),
                    symbols=p.get("symbols", "symbol_addrs.txt" if i == 0
                                  else f"symbol_addrs.{name}.txt"),
                    sdata_g=p.get("sdata_g", 0), doc=p.get("doc", ""),
                    description=p.get("description", name),
                    category=p.get("category", name), boot=i == 0,
                    decl_headers=_decl_headers(p.get("decl_headers", {}),
                                               where + ".decl_headers"))
            except KeyError as e:
                raise ProjectError(f"{where}: no {e.args[0]}") from None
        if not self.programs:
            raise ProjectError(f"{path}: no [programs.<name>]")
        self.releases = {}
        for r in data.get("releases", []):
            text = r.get("text", {})
            if not isinstance(text, dict) or text.keys() - self.programs.keys():
                raise ProjectError(f"{path}: releases.text must map known program names to ranges")
            loads = r.get("loads", {})
            sources = r.get("sources", {})
            if not isinstance(loads, dict) or not all(type(v) is int and v >= 0 for v in loads.values()):
                raise ProjectError(f"{path}: releases.loads must map programs to addresses")
            if not isinstance(sources, dict):
                raise ProjectError(f"{path}: releases.sources must map programs to C file lists")
            for key in text.keys() | loads.keys() | sources.keys():
                prog = self.programs.get(key)
                if prog is None or (prog.only and r.get("tag") not in prog.only):
                    raise ProjectError(f"{path}: unavailable program {key} in release {r.get('tag')}")
            for key, paths in sources.items():
                if (not isinstance(paths, list) or not all(isinstance(f, str) and
                        re.fullmatch(r"(?:[\w-]+/)*[\w-]+\.c", f) for f in paths)
                        or len({os.path.basename(f) for f in paths}) != len(paths)):
                    raise ProjectError(f"{path}: {key} needs relative C paths with unique unit names")
            files = r.get("files", self.disc_files)
            volume = r.get("volume_id", self.volume_id)
            if not isinstance(volume, str) or not isinstance(files, (tuple, list)) or not all(
                    isinstance(name, str) and name for name in files):
                raise ProjectError(f"{path}: release needs a volume string and a list of file names")
            try:
                rel = Release(tag=r["tag"], boot=r["boot"], date=str(r.get("date", "")),
                              version=r.get("version", r["boot"]),
                              macros=tuple(r.get("macros", [])), pieces=r.get("pieces", 0),
                              volume_id=volume, files=tuple(files), loads=loads,
                              sources={k: tuple(v) for k, v in sources.items()},
                              text={k: _range(v, f"{path}: releases.text.{k}") for k, v in text.items()})
            except KeyError as e:
                raise ProjectError(f"{path}: a [[releases]] has no {e.args[0]}") from None
            if rel.tag in self.releases:
                raise ProjectError(f"{path}: duplicate release {rel.tag!r}")
            self.releases[rel.tag] = rel
        for prog in self.programs.values():
            if set(prog.only) - self.releases.keys():
                raise ProjectError(f"{path}: unknown release for {prog.name}")
        self.reference = game.get("reference") or next(iter(self.releases), "")
        if self.reference and self.releases and self.reference not in self.releases:
            raise ProjectError(f"{path}: reference {self.reference!r} is not one of the releases")
        self.region_values = []
        for v in data.get("region_values", []):
            where = f"{path}: region_values {v.get('macro', '?')}"
            groups = v.get("groups")
            if not v.get("macro") or not isinstance(groups, list) or len(groups) < 2:
                raise ProjectError(f"{where}: want macro and two or more groups")
            seen = set()
            for g in groups:
                for t in g:
                    if t not in self.releases or t in seen:
                        raise ProjectError(f"{where}: {t!r} unknown or in two groups")
                    seen.add(t)
            self.region_values.append(RegionValue(v["macro"], tuple(tuple(g) for g in groups)))
        self.region_values = tuple(self.region_values)
        # The program a tool's -p/--program means when not given, where the
        # tool has no better choice: where most of the work is.
        self.default_program = game.get("default_program") or self.boot.name
        if self.default_program not in self.programs:
            raise ProjectError(f"{path}: default_program {self.default_program!r} is not "
                               "one of the programs")

    def toolchain(self, compiler=None):
        """The directory of a compiler build (default the project's):
        tools/toolchain/<compiler> beside the tools."""
        return os.path.join(TOOLS, "toolchain", compiler or self.compiler)

    # -- programs
    def program(self, name):
        try:
            return self.programs[name]
        except KeyError:
            raise SystemExit(f"no program {name!r} in {self.path} "
                             f"(have {', '.join(self.programs)})") from None

    def program_names(self):
        return tuple(self.programs)

    @property
    def boot(self):
        """The boot program (the first one)."""
        return next(iter(self.programs.values()))

    def program_of_path(self, rel):
        """The program a file belongs to by where it is: under a program's
        source or header directory (the deepest that holds it), or a draft
        named `<func>.<program>.c`; else the boot program."""
        rel = rel.replace(os.sep, "/")
        base = os.path.basename(rel)
        parts = base.split(".")
        if len(parts) >= 3 and parts[-1] == "c" and parts[-2] in self.programs:
            return parts[-2]
        best, depth = self.boot.name, -1
        for p in self.programs.values():
            for d in (p.sources, p.include):
                d = d.rstrip("/") + "/"
                if rel.startswith(d) and len(d) > depth:
                    best, depth = p.name, len(d)
        return best

    def own_include(self, name):
        """The program's own header directory, or None for a program whose
        headers are the include root's (the boot program, usually)."""
        d = self.program(name).include
        return None if os.path.normpath(d) == os.path.normpath(self.include_root) else d

    def variable_headers(self, name):
        """The headers that declare program `name`'s globals (from the
        root), the ones that exist: its variables.h and, for a program with
        a header directory of its own, every other header there but
        structs.h and functions.h (a header per subsystem), by name."""
        p = self.program(name)
        out = [p.variables]
        if self.own_include(name):
            d = os.path.join(self.root, p.include)
            if os.path.isdir(d):
                out += [os.path.join(p.include, f) for f in sorted(os.listdir(d))
                        if f.endswith(".h") and f not in ("structs.h", "functions.h", "variables.h")]
        return [h for h in out if os.path.exists(os.path.join(self.root, h))]

    def headers(self, name, own=("structs.h", "variables.h", "functions.h")):
        """The headers a unit of program `name` includes (from the include
        root): the shared ones, then the program's own."""
        p = self.program(name)
        sub = os.path.relpath(p.include, self.include_root)
        prefix = "" if sub == "." else sub + "/"
        out = list(self.shared_headers)
        out += [prefix + h for h in own if prefix + h not in out]
        return out

    # -- releases
    def region_gp(self, name, region, *, root=None):
        """Return a release override, or None to use the project's gp."""
        if region == self.reference:
            return None
        boot = self.program(name).boot
        path = os.path.join(root or self.root, "config", region,
                            "gp.ld" if boot else name + ".yaml")
        if not os.path.isfile(path):
            return None
        with open(path) as f:
            text = f.read()
        if boot:
            text = re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)
        key = r"\b_gp\s*=" if boot else r"^\s*gp_value:"
        m = re.search(key + r"\s*(0[xX][\da-fA-F]+|\d+)\b", text, re.M)
        return int(m[1], 0) if m else None

    def release(self, tag):
        try:
            return self.releases[tag]
        except KeyError:
            raise SystemExit(f"no release {tag!r} in {self.path} "
                             f"(have {', '.join(self.releases)})") from None

    def region_programs(self, tag):
        """Use the selected memory layout without modifying the reference."""
        rel = self.releases.get(tag)
        for p in self.programs.values():
            if p.only and tag not in p.only:
                continue
            if rel:
                p = dataclasses.replace(p, load=rel.loads.get(p.name, p.load),
                                        text=rel.text.get(p.name, p.text))
            yield p

    def region_program(self, name, tag):
        for p in self.region_programs(tag):
            if p.name == name:
                return p
        raise ProjectError(f"{name} is not available for {tag}")

    def region_sources(self, name, tag):
        """An explicit tuple (including empty for assembly) or the default glob."""
        rel = self.releases.get(tag)
        p = self.region_program(name, tag)
        return rel.sources.get(name, p.source_glob) if rel else p.source_glob

    def unit_source(self, name, unit, tag):
        selection = self.region_sources(name, tag)
        if isinstance(selection, str):
            return os.path.join(self.program(name).sources, unit + ".c")
        return next((f for f in selection if os.path.basename(f) == unit + ".c"), None)

    def program_ranges(self, tag):
        """Return the selected report inputs, rejecting unknown builds."""
        if self.releases:
            self.release(tag)
        return [(p.name, p.text, self.region_sources(p.name, tag)) for p in self.region_programs(tag)]

    def release_tags(self):
        """Every release, the reference first, then in the file's order."""
        return (self.reference,) + tuple(t for t in self.releases if t != self.reference)

    def release_of(self, boot, created=None):
        """The release tag of a disc by its boot file and volume creation date
        (`YYYYMMDD...`): a release whose date matches first, then the one with
        that boot file and no date."""
        day = (created or "")[:8]
        for r in self.releases.values():
            if r.boot == boot and r.date and r.date == day:
                return r.tag
        for r in self.releases.values():
            if r.boot == boot and not r.date:
                return r.tag
        return None

    def boot_files(self):
        return sorted({r.boot for r in self.releases.values()})

    def macros(self, tag):
        """The REGION_ macros the build of release `tag` defines."""
        return {f"REGION_{tag.upper()}"} | set(self.release(tag).macros)

    def region_macro(self, tag):
        """The macro only release `tag`'s build defines: REGION_<TAG>."""
        return f"REGION_{tag.upper()}"

    def macro_groups(self):
        """[(macro, frozenset of release tags)] for the macros besides
        REGION_<TAG> that several releases define, the larger sets first and
        one macro per set (the first the file names)."""
        sets = {}
        for r in self.releases.values():
            for m in r.macros:
                sets.setdefault(m, set()).add(r.tag)
        out, seen = [], set()
        for m, tags in sorted(sets.items(), key=lambda kv: -len(kv[1])):
            tags = frozenset(tags)
            if len(tags) > 1 and tags not in seen:
                seen.add(tags)
                out.append((m, tags))
        return out

    # -- hooks
    def hook(self, key):
        """The game's own module that the project file names under `key`
        (e.g. disc.extract_hook), imported, or None."""
        rel = {"extract_hook": self.extract_hook}.get(key, key)
        if not rel:
            return None
        path = os.path.join(self.root, rel)
        if not os.path.exists(path):
            raise SystemExit(f"{self.path}: {key} names {rel}, which does not exist")
        name = "stagecoach_hook_" + os.path.splitext(os.path.basename(path))[0]
        if name in sys.modules:
            return sys.modules[name]
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        if TOOLS not in sys.path:
            sys.path.insert(0, TOOLS)
        spec.loader.exec_module(mod)
        return mod


_CACHE = {}


def path():
    """The project file the tools read."""
    return os.environ.get(ENV) or os.path.join(ROOT, FILENAME)


def source_paths(root, selection):
    """Expand legacy globs. Exact paths are mandatory, even when missing."""
    if isinstance(selection, str):
        return sorted(glob.glob(os.path.join(root, selection)))
    return sorted(os.path.join(root, f) for f in selection)


def load(file=None):
    """The project (read once per file)."""
    file = os.path.abspath(file or path())
    if file not in _CACHE:
        if not os.path.exists(file):
            raise SystemExit(f"no project file at {file}: the game repository describes "
                             f"itself in {FILENAME} at its root (tools/README.md, "
                             "\"Starting a new game\")")
        with open(file, "rb") as f:
            data = _toml().load(f)
        _CACHE[file] = Project(data, file)
    return _CACHE[file]


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", nargs="?", default="show",
                    choices=("programs", "releases", "regions", "compiler", "cpp", "sources", "show"))
    ap.add_argument("--region", help="release for sources (default: reference)")
    args = ap.parse_args(argv)
    P = load()
    if args.what == "sources":
        for name, _, selection in P.program_ranges(args.region or P.reference):
            print(name + ":", *[name + ":" + os.path.relpath(f, P.root)
                               for f in source_paths(P.root, selection)])
    elif args.what == "programs":
        print("\n".join(P.programs))
    elif args.what == "releases":
        print("\n".join(P.release_tags()))
    elif args.what == "regions":
        print("\n".join(P.release_tags()[1:]))
    elif args.what == "compiler":
        print(" ".join((P.compiler,) + P.cpp_defines))
    elif args.what == "cpp":
        print(" ".join(cpp_flags(P.compiler) + P.cpp_defines))
    else:
        print(f"{P.name}  ({os.path.relpath(P.path, os.getcwd())})")
        print(f"  {P.compiler}  cpp {' '.join(P.cpp_defines)}")
        print(f"  cc1 {' '.join(P.cc1_flags)}  maspsx {' '.join(P.maspsx_flags)}")
        if P.step_counts:
            print(f"  perframe counts {' '.join(P.step_counts)}  random {' '.join(P.random_functions)}")
        for p in P.programs.values():
            print(f"  program {p.name:<6} load 0x{p.load:08X} gp 0x{p.gp:08X} "
                  f"text 0x{p.text[0]:08X}-0x{p.text[1]:08X} {p.sources}/ {p.include}/ "
                  f"{p.symbols} -G{p.sdata_g}")
            if p.decl_headers:
                print("    decl_headers " + " ".join(f"{k}={h}" for k, h in p.decl_headers))
        for t in P.release_tags():
            r = P.releases.get(t)
            if r:
                print(f"  release {r.tag:<5} {r.boot}{' ' + r.date if r.date else ''} "
                      f"({r.version})")


if __name__ == "__main__":
    sys.path.insert(0, TOOLS)
    import _venv
    _venv.reexec()
    main()
