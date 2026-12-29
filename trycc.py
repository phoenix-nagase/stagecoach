#!/usr/bin/env python3
"""Compile one C file and diff it against a function in the retail image.

This is the inner loop when writing a function: far faster than a full build,
because it compiles a single translation unit and compares just the bytes you
care about.

    tools/trycc.py candidate.c <addr> <size>

Relocations: a jump target, or the two halves of a global's address, are
filled in by the linker, so in a standalone object they hold only the addend.
Each one in the object's relocation table is resolved here the way the linker
would: the symbol's address (from the program's linked ELF, its symbol files,
or the address a `func_`/`D_` name carries) plus the addend, applied as
R_MIPS_26, a HI16/LO16 pair or GPREL16 against the program's $gp, and the
result compared with the retail word. One that lands elsewhere is a differing
word, reported with the symbol, the addend and the address retail has there.
A symbol with no known address (a reference to the candidate's own .rodata,
such as a jump table or a string, or to a static) stays masked: only the
opcode and registers of that word are compared, and the verdict says how many
were left unchecked. Both MATCH and MATCH except unchecked relocations
exit zero. For a known placement, pass --section-base .sbss=0x80020000
using this unit's input section address from the link map. A different unit
or layout can change that address. Only a verified build confirms the result.

The candidate is compiled as the Makefile compiles the unit that holds the
address (the unit the split config places there; tools/batch.py reads the
Makefile's lines): with that unit's compiler (`...: COMPILER := gcc-<version>`
on its object, else the project file's `[build] compiler`, default
gcc-2.7.2-psx; --gcc picks another build under tools/toolchain/) and the cpp
defines it implies (`-D__GNUC_MINOR__=8` for 2.8.1), the project's cc1_flags
and maspsx_flags, the options the Makefile adds for the unit (`...: CC1FLAGS
+= -fno-common` on its object), the unit's `-G` unless -G is given, and the unit's
assembler: maspsx and gas -O0, or, where the Makefile says `...: ASSEMBLER :=
gas`, gas itself at -O2 after tools/gasprep.py (--as picks one). A game
whose libraries were built by another compiler than its own code names them
that way (Ace Combat 3's SDK units).

The program is the one whose image holds the address (its code range in the
project file, else its read-only data), else the project file's
default_program; where overlays share the address, -p names it.
"""
import argparse
import os
import re
import shlex
import signal
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = project.load()
REF = P.reference
CROSS = "mipsel-linux-gnu-"
# The maspsx checkout: the Makefile's MASPSX_DIR, which an environment variable
# of the same name overrides for both (a path relative to the repository).
MASPSX_DIR = os.path.join(REPO, os.environ.get("MASPSX_DIR") or os.path.join("tools", "maspsx"))
# gas on a C unit, as the Makefile's ASFLAGS: always -G0, maspsx alone decides
# what is reached through $gp.
AS_CMD = [CROSS + "as", "-EL", "-march=r3000", "-mabi=32", "-I" + REPO,
          "-I" + os.path.join(REPO, P.include_root), "-no-pad-sections", "-O0", "-G0"]


def maspsx_cmd(g, expand_div=False, aspsx_version=None):
    """maspsx as the Makefile runs it on a unit (MASPSXFLAGS: the project's
    [build] maspsx_flags) with threshold g; aspsx_version replaces the one
    the flags give."""
    flags = list(P.maspsx_flags)
    if aspsx_version:
        flags = [f for f in flags if not f.startswith("--aspsx-version")]
        flags.append(f"--aspsx-version={aspsx_version}")
    return ([sys.executable, os.path.join(MASPSX_DIR, "maspsx.py")] + flags + [f"-G{g}"]
            + (["--expand-div"] if expand_div else []))


def cc1_cmd(cc1, g, opt=None, extra=()):
    """cc1 as the Makefile runs it on a unit (the project's [build]
    cc1_flags) with threshold g; opt (`2`) replaces the -O level; extra are
    the unit's own options (batch.unit_cc1_flags), after -G as the Makefile's
    `CC1FLAGS += ...` puts them."""
    flags = list(P.cc1_flags)
    if opt is not None:
        flags = [f for f in flags if not f.startswith("-O")] + ["-O" + opt]
    return [cc1, "-quiet"] + flags + ["-G" + str(g)] + list(extra)


# The compiler the Makefile runs ([build] compiler) and the -D options its cpp
# gets; asmdiff.py and the tools built on trycc use them too.
TOOLCHAIN = P.toolchain()
CPP_DEFINES = list(P.cpp_defines)
LOAD_ADDR = P.boot.load
# Where each program's extracted image loads.
PROGRAMS = {p.name: p.load for p in P.programs.values()}
# Each program's $gp in the reference release, for GPREL16.
GP_VALUE = {p.name: p.gp for p in P.programs.values()}
# The symbol files splat reads and writes for each program.
SYMBOL_FILES = {
    p.name: [p.symbols, p.config_file("undefined_funcs_auto"), p.config_file("undefined_syms_auto")]
    for p in P.programs.values()}
# Names that carry their own address.
ADDR_NAME = re.compile(r"^(?:func|D|jtbl|L)_([0-9A-Fa-f]{8})$")

GREEN, RED, YELLOW, DIM, RESET = (
    "\033[32m", "\033[31m", "\033[33m", "\033[2m", "\033[0m")


# The headers make cpp/cc1 print these on every compile; they say nothing about
# the candidate. Left out unless --warnings (SHOW_WARNINGS) asks for them.
SHOW_WARNINGS = False
NOISE = ("useless keyword or type name in empty declaration",
         "conflicting types for built-in function")


def filter_warnings(text, show=None):
    """cc1/cpp stderr without the header warnings in NOISE (and the `In file
    included from` context lines that introduce them); real errors stay."""
    if show or (show is None and SHOW_WARNINGS):
        return text
    out, ctx = [], []
    for line in text.splitlines(keepends=True):
        if line.startswith(("In file included from", "                 from")):
            ctx.append(line)
            continue
        if not any(n in line for n in NOISE):
            out += ctx + [line]
        ctx = []
    return "".join(out + ctx)


def context_lines(lines, marked, n=2):
    """The lines for which marked(line) holds, with n lines around each; a gap
    between kept stretches is shown as `...`. Used by asmdiff --diff."""
    keep = set()
    for k, l in enumerate(lines):
        if marked(l):
            keep.update(range(max(0, k - n), min(len(lines), k + n + 1)))
    out, last = [], -1
    for k in sorted(keep):
        if last >= 0 and k != last + 1:
            out.append("   ...")
        out.append(lines[k])
        last = k
    return out


def failure_message(cmd, r, tail=12):
    """Why a compiler step failed: the command, its exit status or the signal
    that killed it (cc1 segfaults on some bad input), and the last lines of its
    stderr."""
    rc = r.returncode
    if rc < 0:
        try:
            how = f"killed by signal {-rc} ({signal.Signals(-rc).name})"
        except ValueError:
            how = f"killed by signal {-rc}"
    else:
        how = f"exit status {rc}"
    msg = f"failed: {' '.join(cmd[:2])}: {how}"
    last = [l for l in (r.stderr or "").splitlines() if l.strip()][-tail:]
    if last:
        msg += "\n  last lines of stderr:\n    " + "\n    ".join(last)
    elif rc < 0:
        msg += " (no error text; usually an undeclared name or a conflicting declaration)"
    return msg


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", **kw)
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        sys.exit(failure_message(cmd, r))
    err = filter_warnings(r.stderr)
    if err.strip():
        sys.stderr.write(err)
    return r


# The host-compiler pass of the Makefile's SYNTAX_CHECK, shared by trycc.py and
# asmdiff.py. An implicit function declaration is only a warning here (cc1 2.7.2
# compiles it as a call to an `int` function); the Makefile makes it an error.
HOST_CHECK = ["clang", "--target=mipsel-unknown-none-elf", "-std=gnu89", "-fsyntax-only",
              "-D__GNUC__=2", "-Wno-everything", "-Wimplicit-function-declaration",
              "-Werror=implicit-int", "-Werror=incompatible-pointer-types",
              "-Werror=int-conversion"]


def default_g(program, addr, region=REF):
    """The -G of the unit that holds addr (tools/batch.py: the split
    config's unit, at the -G the Makefile gives it), or the program's
    sdata_g where no unit holds it."""
    import batch
    unit = unit_of(program, addr, region)
    return batch.unit_g(program, unit, region) if unit else P.program(program).sdata_g


def unit_of(program, addr, region=REF):
    """The unit that holds addr (tools/batch.py unit_at; the reference
    release's where the release has no split config), or None."""
    import batch
    unit = batch.unit_at(program, addr, region)
    if (unit is None and region != REF and
            not os.path.isfile(os.path.join(REPO, "config", region, P.program(program).yaml)) and
            not P.program(program).only):
        unit = batch.unit_at(program, addr, REF)
    return unit


def default_compiler(program, addr, region=REF):
    """The compiler build the Makefile compiles the unit that holds addr
    with (tools/batch.py unit_compiler), else the project's."""
    import batch
    unit = unit_of(program, addr, region)
    return batch.unit_compiler(program, unit, region) if unit else P.compiler


def default_cc1_flags(program, addr, region=REF):
    """The cc1 options the Makefile adds for the unit that holds addr
    (tools/batch.py unit_cc1_flags), else none."""
    import batch
    unit = unit_of(program, addr, region)
    return batch.unit_cc1_flags(program, unit, region) if unit else []


def default_assembler(program, addr, region=REF):
    """"gas" or "maspsx": what assembles the unit that holds addr
    (tools/batch.py unit_assembler)."""
    import batch
    unit = unit_of(program, addr, region)
    return batch.unit_assembler(program, unit, region) if unit else "maspsx"


_GAS_FLAGS = {}


def _gas_flags():
    """The Makefile's own options for gas on a unit it assembles with gas
    itself (its GAS_CFLAGS), or None where it has none."""
    if REPO not in _GAS_FLAGS:
        _GAS_FLAGS[REPO] = project.make_var("GAS_CFLAGS", REF, REPO)
    return _GAS_FLAGS[REPO]


def gas_settings(program, unit, region=REF):
    """Read the expanded flags in the object's Make context, without building it."""
    if not unit or not os.path.isfile(os.path.join(REPO, "Makefile")):
        return None
    source = P.unit_source(program, unit, region)
    if source is None:
        raise ValueError(f"{program}/{unit} is not a selected C source in {region}")
    src = source + ".o"
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", src) or not re.fullmatch(r"[\w.-]+", region):
        raise ValueError("Invalid object name or region")
    # Override the implicit build recipe only for this dry run. Make applies
    # target-specific :=, += and filter-out just as in the actual build.
    rule = (f"_stagecoach_obj := $(BUILD)/{src}\n"
            ".PHONY: _stagecoach_probe $(_stagecoach_obj)\n"
            "_stagecoach_probe: $(_stagecoach_obj)\n"
            "$(_stagecoach_obj): ; @echo stagecoach-gas $(GAS_CFLAGS) "
            "__stagecoach_prep__ $(GASPREPFLAGS) __stagecoach_align__ $(GAS_TEXT_ALIGN)\n")
    proc = subprocess.run(["make", "-n", "--no-print-directory", "-f", "Makefile",
                           "-f", "-", "_stagecoach_probe", "REGION=" + region],
                          input=rule, cwd=REPO, capture_output=True, text=True)
    prefix = "echo stagecoach-gas "
    rows = [line[len(prefix):] for line in proc.stdout.splitlines() if line.startswith(prefix)]
    if proc.returncode or len(rows) != 1 or "__stagecoach_prep__" not in rows[0]:
        sys.exit(f"Could not read assembler settings for {src}: {proc.stderr.strip()}")
    flags, opts = rows[0].split("__stagecoach_prep__", 1)
    prep, separator, align = opts.partition("__stagecoach_align__")
    align = align.strip()
    if not separator or (align and not align.isdecimal()):
        sys.exit(f"Invalid GAS_TEXT_ALIGN for {src}")
    return shlex.split(flags), shlex.split(prep), align


def probe_settings(program, addr, region, assembler):
    if assembler == "gas":
        unit = unit_of(program, addr, region)
        # An unsplit assembly range has no C object to query in Make.
        if unit and P.unit_source(program, unit, region) is not None:
            return gas_settings(program, unit, region)


def add_probe_flags(parser):
    parser.add_argument("--gp-extern", action="append", default=[], metavar="SYMBOL",
                        help="use GP accesses for a sized .extern within -G (maspsx, repeatable)")
    parser.add_argument("--march", metavar="ARCH", help="override only the assembler architecture")
    parser.add_argument("--cc1-flag", action="append", default=[], metavar="FLAG",
                        help="append a cc1 option, e.g. --cc1-flag=-fschedule-insns2 (repeatable)")


def assembler_cmd(command, march):
    """Keep per-probe overrides local, including for repeated calls in one process."""
    if march is None:
        return command
    return [arg for arg in command if not arg.startswith("-march=")] + ["-march=" + march]


def gas_cmd(settings=None):
    """gas as the Makefile runs it on a unit with `ASSEMBLER := gas`: its
    GAS_CFLAGS (run from the repository, which its -I options are relative to).
    Without that variable, as for a unit through maspsx but at -O2; such a
    unit's objects are not rounded up to a multiple of 16 bytes only if the
    Makefile's options say -no-pad-sections, so none is passed by default
    either way unless they do."""
    flags = settings[0] if settings is not None else _gas_flags()
    if flags:
        return [CROSS + "as"] + flags
    return [("-O2" if a == "-O0" else a) for a in AS_CMD if a != "-no-pad-sections"]


def assemble(asm, obj, g, assembler="maspsx", expand_div=False, aspsx_version=None,
             gas_settings=None, march=None, gp_extern=()):
    """Assemble cc1's output file `asm` into `obj` as the Makefile does for a
    unit of that assembler: through maspsx and gas -O0, or ("gas") through
    tools/gasprep.py and gas -O2. The intermediate file is written beside
    obj. Exits with the tool's message on failure."""
    if gp_extern and assembler != "maspsx":
        sys.exit("--gp-extern requires maspsx")
    if assembler == "gas":
        import gasprep
        mid = obj + ".gas.s"
        with open(asm) as f, open(mid, "w") as out:
            opts = (gas_settings[1] if gas_settings is not None else
                    project.make_var("GASPREPFLAGS", REF, REPO) or [])
            out.write(gasprep.prepare(f.read(), opts))
            if gas_settings and gas_settings[2]:
                out.write(f"\n.text\n.balign {int(gas_settings[2])}\n")
        run(assembler_cmd(gas_cmd(gas_settings), march) + ["-o", os.path.abspath(obj), os.path.abspath(mid)], cwd=REPO)
        return
    mid = obj + ".masm"
    with open(mid, "w") as out:
        r = subprocess.run(maspsx_cmd(g, expand_div, aspsx_version),
                           stdin=open(asm), stdout=out, stderr=subprocess.PIPE, text=True)
        if r.returncode != 0:
            sys.exit(r.stderr)
    if gp_extern:
        import gpextern
        with open(mid) as source:
            try:
                prepared = gpextern.prepare(source.read(), gp_extern, int(g))
            except ValueError as error:
                sys.exit(str(error))
        mid = obj + ".gp.s"
        with open(mid, "w") as out:
            out.write(prepared)
    run(assembler_cmd(AS_CMD, march) + ["-o", obj, mid])


def program_at(addr, programs=None):
    """The program whose image holds addr: the one whose code range holds
    it, else whose read-only data (before the code) does, else the project
    file's default_program. Overlays that load at one address can all hold
    it: then ValueError, which names them, and -p decides."""
    progs = list(P.region_programs(REF)) if programs is None else programs
    hold = ([p for p in progs if p.text[0] <= addr < p.text[1]]
            or [p for p in progs if p.load <= addr < p.text[0]])
    if len(hold) > 1:
        raise ValueError(f"0x{addr:08X} is in {', '.join(p.name for p in hold)} (programs "
                         "that load at the same addresses): give -p")
    return hold[0].name if hold else P.default_program


def region_def(region):
    """The release macro the Makefile defines (REGION_DEF): REGION_USA, ..."""
    return "-DREGION_" + region.upper()


def host_check(source, region=REF):
    """cc1 crashes rather than reporting an undeclared name or a conflicting
    declaration; the host compiler says what is wrong. Errors stop the tool;
    an implicit function declaration is printed as a warning and goes on."""
    r = subprocess.run(HOST_CHECK + [region_def(region), "-I" + os.path.join(REPO, P.include_root), source],
                       capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        sys.exit(failure_message(["clang"], r))
    if "implicit declaration of function" in r.stderr:
        sys.stderr.write(r.stderr)
        sys.stderr.write("warning: implicit function declaration: the period cc1 compiles it, "
                         "but `make` rejects it (SYNTAX_CHECK); declare the callee before "
                         "integrating\n")


# ---------------------------------------------------------------- ELF

SHT_SYMTAB, SHT_REL = 2, 9
STB_LOCAL, STT_SECTION, SHN_UNDEF = 0, 3, 0
RELOC_NAMES = {2: "R_MIPS_32", 4: "R_MIPS_26", 5: "R_MIPS_HI16", 6: "R_MIPS_LO16",
               7: "R_MIPS_GPREL16"}


def read_elf(path):
    """Sections, symbols and .text relocations of a little-endian ELF32 file.

    sections: list of dicts (name, type, ...); symbols: list of
    (name, value, bind, type, shndx), a section symbol named after its
    section; relocs: (offset, type, symbol index) for .text, in table order.
    """
    data = open(path, "rb").read()
    shoff, = struct.unpack_from("<I", data, 0x20)
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", data, 0x2E)
    secs = []
    for i in range(shnum):
        n, t, _, a, o, sz, link, info, _, _ = struct.unpack_from(
            "<10I", data, shoff + i * shentsize)
        secs.append(dict(name_off=n, type=t, addr=a, off=o, size=sz,
                         link=link, info=info))

    def cstr(base, off):
        return data[base + off:data.index(b"\0", base + off)].decode("latin-1")

    for sec in secs:
        sec["name"] = cstr(secs[shstrndx]["off"], sec["name_off"])
    syms = []
    symtab = next((s for s in secs if s["type"] == SHT_SYMTAB), None)
    if symtab:
        strtab = secs[symtab["link"]]["off"]
        for i in range(symtab["size"] // 16):
            n, v, _, info, _, shndx = struct.unpack_from(
                "<IIIBBH", data, symtab["off"] + i * 16)
            name = cstr(strtab, n)
            if info & 0xF == STT_SECTION and shndx < len(secs):
                name = secs[shndx]["name"]
            syms.append((name, v, info >> 4, info & 0xF, shndx))
    relocs = []
    for sec in secs:
        if sec["type"] == SHT_REL and secs[sec["info"]]["name"] == ".text":
            for i in range(sec["size"] // 8):
                o, info = struct.unpack_from("<II", data, sec["off"] + i * 8)
                relocs.append((o, info & 0xFF, info >> 8))
    return secs, syms, relocs


STT_FUNC = 2


def linked_symbols(program, region):
    """The linked ELF's symbols, or [] before the first build."""
    elf = os.path.join(REPO, "build", region, program + ".elf")
    return read_elf(elf)[1] if os.path.exists(elf) else []


def program_symbols(program, region, elf_syms):
    """Name -> address for the symbols the program's link resolves against.

    The global symbols of the linked ELF first (what the linker will use),
    then the symbol files splat reads. A name the ELF defines at two
    addresses is left out, since it cannot be checked.
    """
    out, clash = {}, set()
    if elf_syms:
        for name, v, bind, typ, shndx in elf_syms:
            if (name and bind != STB_LOCAL and typ != STT_SECTION and shndx != SHN_UNDEF
                    and not name.endswith(".NON_MATCHING")):
                if name in out and out[name] != v:
                    clash.add(name)
                out.setdefault(name, v)
    for f in SYMBOL_FILES[program]:
        path = os.path.join(REPO, "config", region, f)
        if os.path.exists(path):
            for m in re.finditer(r"^\s*(\w+)\s*=\s*(0x[0-9A-Fa-f]+)\s*;",
                                 open(path).read(), re.M):
                out.setdefault(m.group(1), int(m.group(2), 16))
    for name in clash:
        del out[name]
    return out


def name_for(addr, table):
    """The symbol at an address, or the nearest one below it plus an offset."""
    best = None
    for name, a in table.items():
        if a == addr:
            return name
        if a < addr and addr - a < 0x1000 and (best is None or a > best[1]):
            best = (name, a)
    return f"{best[0]}+0x{addr - best[1]:X}" if best else None


def sext16(x):
    return x - 0x10000 if x & 0x8000 else x


def word(b, i):
    return struct.unpack_from("<I", b, i)[0] if i is not None and i + 4 <= len(b) else None


def in_function_asm(s):
    """Whether gcc's output has inline assembly inside a function body (the
    headers' top-level __asm__ is outside every .ent/.end)."""
    inside = False
    for line in s.splitlines():
        t = line.strip()
        if t.startswith(".ent"):
            inside = True
        elif t.startswith(".end"):
            inside = False
        elif inside and t == "#APP":
            return True
    return False


def next_function(addr, elf_syms):
    """Where the function after the one at addr starts, per the linked ELF."""
    starts = [v for name, v, bind, typ, shndx in elf_syms
              if typ == STT_FUNC and v > addr and not name.endswith(".NON_MATCHING")]
    return min(starts) if starts else None


def gp_value(program, region=REF):
    """The program's $gp in a release: config/<region>/gp.ld for the boot
    module, the split file's gp_value for the others."""
    override = P.region_gp(program, region, root=REPO)
    return GP_VALUE[program] if override is None else override


def retail_bytes(program, region, addr, size):
    """Read exactly the requested instructions. Never slice from the end."""
    off = addr - P.region_program(program, region).load
    if off < 0 or addr % 4 or size <= 0 or size % 4:
        sys.exit(f"invalid instruction range 0x{addr:08X}+{size} for {program}")
    target = os.path.join(REPO, "disc", region, program + ".text")
    if not os.path.isfile(target):
        sys.exit("no extracted image; run `make setup DISC=...` first")
    with open(target, "rb") as image:
        image.seek(off)
        want = image.read(size)
    if len(want) != size:
        sys.exit(f"0x{addr:08X}+{size} runs past the end of the image")
    return want


def section_base(value):
    name, _, number = value.partition("=")
    if not name.startswith(".") or name == ".text" or not number:
        raise argparse.ArgumentTypeError("expected a data section and address, e.g. .sbss=0x80020000")
    address = int(number, 0)
    if not 0 <= address <= 0xFFFFFFFF:
        raise argparse.ArgumentTypeError("section address must fit in 32 bits")
    return name, address


def section_size(value):
    name, _, number = value.partition("=")
    if not name.startswith(".") or name == ".text" or not number:
        raise argparse.ArgumentTypeError("expected a data section and size, e.g. .rodata=16")
    size = int(number, 0)
    if not 0 <= size <= 0xFFFFFFFF:
        raise argparse.ArgumentTypeError("section size must fit in 32 bits")
    return name, size


def check_sizes(sections, expected):
    """Compare object sections before linker padding. Missing sections occupy zero bytes."""
    for name, size in expected.items():
        actual = sum(s["size"] for s in sections if s["name"] == name)
        if actual != size:
            raise ValueError(f"{name} size differs: expected {size} bytes, built {actual}")


def check_relocs(obj, want, got, addr, program, table, resolved=None, region=REF,
                 section_bases=None):
    """Resolve each .text relocation of the candidate as the linker would and
    compare the result with the retail word.

    Returns {offset: (kind, verdict, detail)}. verdict is "ok" (resolves to
    the retail word), "wrong" (resolves elsewhere; detail gives the symbol,
    addend, result and what retail has) or "unchecked" (no address for the
    symbol; detail names it). If a dict is passed as `resolved`, the word the
    linker would write is stored in it for each "wrong" offset, so a listing of
    the built code can show the real operand instead of the object's `0(gp)`.
    """
    secs, syms, relocs = read_elf(obj)
    gp = gp_value(program, region)
    text = next(i for i, s in enumerate(secs) if s["name"] == ".text")

    bases = section_bases or {}
    for name in bases:
        if sum(s["name"] == name for s in secs) != 1:
            sys.exit(f"expected exactly one input section named {name}")

    def sym_addr(si):
        name, v, bind, typ, shndx = syms[si]
        if shndx == text:                 # the candidate's own code, placed at addr
            return addr + v
        if typ == STT_SECTION or bind == STB_LOCAL:
            if 0 < shndx < len(secs) and secs[shndx]["name"] in bases:
                return bases[secs[shndx]["name"]] + v
            return None
        if name in table:
            return table[name]
        m = ADDR_NAME.match(name)
        return int(m.group(1), 16) if m else None

    def place(a):
        n = name_for(a, table)
        return f"0x{a:08X}" + (f" ({n})" if n else "")

    out = {}
    for k, (off, rtype, si) in enumerate(relocs):
        kind = RELOC_NAMES.get(rtype, f"R_MIPS_{rtype}")
        gw, rw = word(got, off), word(want, off)
        if gw is None:
            continue
        name, S = syms[si][0], sym_addr(si)
        if S is None or rtype not in RELOC_NAMES:
            out[off] = (kind, "unchecked", name)
            continue
        retail_at = None
        if rtype == 4:                                        # R_MIPS_26
            A = (gw & 0x03FFFFFF) << 2
            if A & 0x08000000 and syms[si][4] != text:
                A -= 0x10000000
            target = (S + A) & 0xFFFFFFFF
            new = (gw & ~0x03FFFFFF) | ((target >> 2) & 0x03FFFFFF)
            if rw is not None:
                retail_at = ((addr + off + 4) & 0xF0000000) | ((rw & 0x03FFFFFF) << 2)
        elif rtype in (5, 6):                                 # R_MIPS_HI16 / LO16
            # The other half of the pair: the next LO16 after a HI16, or the
            # last HI16 before a LO16, against the same symbol.
            if rtype == 5:
                hi = off
                lo = next((o for o, t, s in relocs[k + 1:] if t == 6 and s == si), None)
            else:
                lo = off
                hi = next((o for o, t, s in reversed(relocs[:k]) if t == 5 and s == si),
                          None)
            A = 0
            if word(got, hi) is not None:
                A += (word(got, hi) & 0xFFFF) << 16
            if word(got, lo) is not None:
                A += sext16(word(got, lo) & 0xFFFF)
            target = (S + A) & 0xFFFFFFFF
            field = ((target + 0x8000) >> 16) if rtype == 5 else target
            new = (gw & ~0xFFFF) | (field & 0xFFFF)
            if word(want, hi) is not None and word(want, lo) is not None:
                retail_at = (((word(want, hi) & 0xFFFF) << 16)
                             + sext16(word(want, lo) & 0xFFFF)) & 0xFFFFFFFF
        elif rtype == 7:                                      # R_MIPS_GPREL16
            A = sext16(gw & 0xFFFF)
            target = (S + A) & 0xFFFFFFFF
            new = (gw & ~0xFFFF) | ((target - gp) & 0xFFFF)
            if rw is not None:
                retail_at = (gp + sext16(rw & 0xFFFF)) & 0xFFFFFFFF
        else:                                                 # R_MIPS_32
            A = gw
            target = new = (S + A) & 0xFFFFFFFF
            retail_at = rw
        # A GPREL16 displacement outside signed 16 bits can truncate to
        # the expected instruction even though it addresses another object.
        if new == rw and (rtype != 7 or target == retail_at):
            out[off] = (kind, "ok", "")
            continue
        if resolved is not None:
            resolved[off] = new
        detail = f"{name}{A:+#x}" if A else name
        detail += f" = 0x{target:08X}"
        if retail_at is not None:
            detail += f", retail has {place(retail_at)}"
        out[off] = (kind, "wrong", detail)
    return out


# Which bits of an instruction each relocation fills in. Everything else —
# opcode and registers — must match for a word to count as relocation-only.
RELOC_FIELD = {"R_MIPS_26": 0x03FFFFFF, "R_MIPS_HI16": 0xFFFF,
               "R_MIPS_LO16": 0xFFFF, "R_MIPS_GPREL16": 0xFFFF, "R_MIPS_32": 0xFFFFFFFF}


def reloc_only(want, got, kind):
    field = RELOC_FIELD.get(kind, 0xFFFFFFFF)
    return (struct.unpack("<I", want)[0] & ~field) == (struct.unpack("<I", got)[0] & ~field)


def compare_words(want, got, relocs):
    """Word-by-word comparison of retail and a candidate, relocations resolved.

    The one place that decides what counts as a differing word (trycc and
    asmdiff both use it). relocs is check_relocs's result. Returns
    (rows, bad, wrong, checked, unchecked): rows are (offset, retail bytes,
    built bytes, reloc kind, status, detail) for every word, status being
    "same", "reloc" (relocated word that resolves to retail's), "unchecked"
    (relocated, no address for the symbol; masked, not counted), "wrong"
    (relocated to the wrong address) or "diff"; bad counts the "wrong" and
    "diff" words (a word one side lacks is "diff"); wrong the "wrong" ones;
    checked the "reloc" ones; unchecked lists the symbol names left unchecked.
    """
    rows, bad, wrong, checked, unchecked = [], 0, 0, 0, []
    for i in range(0, max(len(want), len(got)), 4):
        w, g = want[i:i + 4], got[i:i + 4]
        kind, verdict, detail = relocs.get(i, (None, None, ""))
        status = "same"
        if kind and len(w) == 4 and len(g) == 4 and reloc_only(w, g, kind):
            if verdict == "ok":
                status, checked = "reloc", checked + 1
            elif verdict == "unchecked":
                status = "unchecked"
                unchecked.append(detail)
            else:
                status, bad, wrong = "wrong", bad + 1, wrong + 1
        elif w != g or kind:
            status, bad = "diff", bad + 1
        rows.append((i, w, g, kind, status, detail))
    return rows, bad, wrong, checked, unchecked


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("addr", help="function address in the retail image, e.g. 0x801D2A10")
    ap.add_argument("size", type=lambda s: int(s, 0), help="function size in bytes")
    ap.add_argument("--region", default=REF)
    ap.add_argument("-p", "--program", choices=list(PROGRAMS),
                    help="which program the function is in (default: the one whose image "
                         "holds the address; overlays sharing it need -p)")
    ap.add_argument("-O", help="optimisation level (default: the project's cc1_flags)")
    ap.add_argument("-G", help="small-data threshold (default: the -G the Makefile "
                    "builds the address's unit with)")
    add_probe_flags(ap)
    ap.add_argument("--aspsx-version", help="default: the project's maspsx_flags")
    ap.add_argument("--gcc", metavar="VERSION",
                    help=f"compiler build under tools/toolchain (default: the one the "
                         f"Makefile builds the address's unit with, else the project "
                         f"file's, {P.compiler[len('gcc-'):]}); "
                         "tools/get_toolchain.sh <version> builds another")
    ap.add_argument("--as", dest="assembler", choices=("maspsx", "gas"),
                    help="what assembles the compiled code (default: as the Makefile "
                         "assembles the address's unit): maspsx then gas -O0, or gas "
                         "itself at -O2 after tools/gasprep.py")
    ap.add_argument("--expand-div", action="store_true",
                    help="assemble div/rem with the divide-by-zero check, as the "
                         "units listed in the Makefile's EXPAND_DIV are")
    ap.add_argument("--section-base", metavar="SECTION=ADDR", type=section_base,
                    action="append", default=[],
                    help="input section address for this object from the link map (repeatable)")
    ap.add_argument("--section-size", metavar="SECTION=BYTES", type=section_size,
                    action="append", default=[],
                    help="require an exact object section length before padding (repeatable)")
    ap.add_argument("--warnings", action="store_true",
                    help="show cpp/cc1's header warnings (hidden by default)")
    ap.add_argument("-v", "--verbose", action="store_true",
                    help="print every word, not just the ones that differ")
    args = ap.parse_args()
    sizes = dict(args.section_size)
    if len(sizes) != len(args.section_size):
        ap.error("supply only one size per section")
    bases = dict(args.section_base)
    if len(bases) != len(args.section_base):
        ap.error("supply only one base per section")
    global SHOW_WARNINGS
    SHOW_WARNINGS = args.warnings

    addr = int(args.addr, 0)
    programs = list(P.region_programs(args.region))
    if args.program is not None and args.program not in {p.name for p in programs}:
        ap.error(f"{args.program} is not available in {args.region}")
    if args.program is None:
        try:
            args.program = program_at(addr, programs)
        except ValueError as e:
            sys.exit(str(e))
    if args.gcc is None:
        args.gcc = default_compiler(args.program, addr, args.region)
    if args.assembler is None:
        args.assembler = default_assembler(args.program, addr, args.region)
    compiler = "gcc-" + args.gcc.removeprefix("gcc-")
    try:
        defines = project.implied_defines(compiler)
    except project.ProjectError as e:
        sys.exit(f"--gcc: {e}")
    toolchain = P.toolchain(compiler)
    if not os.path.exists(os.path.join(toolchain, "cc1")):
        sys.exit(f"no {os.path.relpath(toolchain, REPO)}/cc1; run tools/get_toolchain.sh "
                 f"{compiler[len('gcc-'):]}")
    want = retail_bytes(args.program, args.region, addr, args.size)
    if args.G is None:
        args.G = str(default_g(args.program, addr, args.region))

    host_check(args.source, args.region)

    with tempfile.TemporaryDirectory() as tmp:
        j = lambda n: os.path.join(tmp, n)
        # The release's macro, as the Makefile's REGION_DEF: a candidate for
        # France reads USA_FRG(...) and MENU_CAPTION as France's build does.
        run([os.path.join(toolchain, "cpp")] + list(project.cpp_flags(compiler)) + list(defines) + [
             region_def(args.region), "-I" + os.path.join(REPO, P.include_root), args.source, j("t.i")])
        run(cc1_cmd(os.path.join(toolchain, "cc1"), args.G, args.O,
                    default_cc1_flags(args.program, addr, args.region) + args.cc1_flag)
            + [j("t.i"), "-o", j("t.s")])
        assemble(j("t.s"), j("t.o"), args.G, args.assembler, args.expand_div,
                 args.aspsx_version, probe_settings(args.program, addr, args.region, args.assembler),
                 march=args.march, gp_extern=args.gp_extern)
        if sizes:
            try:
                check_sizes(read_elf(j("t.o"))[0], sizes)
            except ValueError as error:
                sys.exit(str(error))
        run([CROSS + "objcopy", "-O", "binary", "--only-section=.text",
             j("t.o"), j("t.bin")])
        got = open(j("t.bin"), "rb").read()
        elf_syms = linked_symbols(args.program, args.region)
        table = program_symbols(args.program, args.region, elf_syms)
        relocs = check_relocs(j("t.o"), want, got, addr, args.program, table,
                              region=args.region, section_bases=bases)
        inline_asm = in_function_asm(open(j("t.s")).read())

    # Bytes retail has between this function's end and the next function's
    # start (alignment padding after hand-written code, say). A C function
    # cannot produce them, so they are part of what has to match.
    nxt = next_function(addr, elf_syms)
    pad = nxt - (addr + args.size) if nxt else 0
    if 0 < pad <= 64:
        want = retail_bytes(args.program, args.region, addr, args.size + pad)
    else:
        pad = 0
    if inline_asm:
        print(f"{YELLOW}note: the candidate contains inline assembly{RESET}")

    # By default print only the words that differ, and at most LIMIT of them:
    # once sizes differ everything after the shift does, and that is noise.
    LIMIT = 24
    rows, bad, wrong, checked, unchecked = compare_words(want, got, relocs)
    lines = []
    for i, w, g, kind, status, detail in rows:
        note, colour = "", ""
        if status == "reloc":
            note = "reloc"
        elif status == "unchecked":
            note, colour = "reloc unchecked", YELLOW
        elif status == "wrong":
            note, colour = f"<-- differs, wrong address: {detail}", RED
        elif status == "diff":
            note, colour = "<-- differs", RED
        if args.verbose and kind:
            note += f" [{kind}]"  # which field of the built word the linker fills
        if args.verbose or note.startswith("<-- differs"):
            lines.append(f"  {i:+5d}  {w.hex() or '--':<9} {g.hex() or '--':<9} "
                         f"{colour}{note}{RESET}")

    if len(got) == len(want) and bad == 0:
        if args.verbose:
            print(f"{DIM}  off   retail    built{RESET}")
            print("\n".join(lines))
        if not unchecked:
            print(f"{GREEN}MATCH{RESET}  {args.size} bytes at 0x{addr:08X}"
                  + (f", {checked} relocated word(s) resolved" if checked else ""))
        else:
            names = ", ".join(sorted(set(unchecked)))
            print(f"{YELLOW}MATCH except {len(unchecked)} relocated word(s) left "
                  f"unchecked{RESET} (no address for {names}); {checked} resolved. "
                  f"Integrate and run `make` to confirm.")
        return 0

    shown = lines if args.verbose else lines[:LIMIT]
    print(f"{DIM}  off   retail    built{RESET}")
    print("\n".join(shown))
    if len(shown) < len(lines):
        print(f"{DIM}  ... {len(lines) - len(shown)} more (-v shows all){RESET}")
    if len(got) != len(want):
        print(f"{RED}size differs: retail {len(want)}, built {len(got)}{RESET}"
              + f" ({bad} word(s) differ word by word)"
              + (f" (retail has {pad} byte(s) of padding after the function, before "
                 f"the next one at 0x{nxt:08X}, which C does not produce)" if pad else ""))
    else:
        print(f"{RED}{bad} word(s) differ{RESET}"
              + (f" ({wrong} of them relocations to the wrong address)" if wrong else "")
              + (f", plus {len(unchecked)} relocated word(s) unchecked"
                 if unchecked else ""))
    return 1


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    sys.exit(main())
