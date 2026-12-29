# Starting a new game

What a new PlayStation decompilation needs besides Stagecoach, in the order
it is needed. Two working examples:

- [`examples/standin/`](../examples/standin/): a stand-in game written for
  this page (a few C functions, a jump table, initialised and cleared data,
  a crt0 the split keeps as assembly; no byte of any commercial game),
  which its Makefile builds with the period toolchain into a PS-X EXE and a
  disc image. Its `project/` is a complete starting project for it:
  `stagecoach.toml`, the splat configuration, a one-program Makefile, the
  headers. The last section runs this page on it from nothing to a
  matching function, and `tests/test_new_game.py` does the same as a test.
- [Bellissima](https://github.com/phoenix-nagase/bellissima) (Ace Combat
  2): three programs, six releases, packed programs and an extract hook.

Where this page says "copy", it means a file of the stand-in's project or
of Bellissima, changed for the new game.

The tools fit a game built with GCC 2.7.2 (or another GCC that
`get_toolchain.sh` builds) and Sony's ASPSX assembler, which maspsx
emulates. Check that first, from the binary
([toolchain.md](toolchain.md), [lessons.md](lessons.md)).

## 1. The repository

- A git repository with Stagecoach as the `tools/` submodule and the
  toolchain built (README, "Setup").
- `.venv/` with splat, spimdisasm, rabbitizer and PyYAML, from a Python of 3.11 or
  later (the tools read `stagecoach.toml` with `tomllib`; macOS's
  `python3` is 3.9): copy `requirements.txt`, then
  `python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt`.
  A tool started through its shebang by an older Python runs itself again
  under `.venv`.
- A no-reply commit identity (GitHub's `users.noreply.github.com` address),
  and the names that must never be published but cannot be listed in a
  public file (a real name, a host name, private folders) in
  `~/.config/stagecoach/private-terms.txt`, one per line: `audit.py`
  checks tracked files and unpushed commits against both before a push.
- `.gitignore` for `asm/`, `build/`, `disc/`, `.venv/` and what splat
  regenerates in `config/` (`<program>.ld`, `undefined_*_auto*.txt`): they
  are generated, and `disc/` holds the game's own files.

## 2. `stagecoach.toml`

The game describes itself once, at the repository's root; every tool reads
it through `project.py`. The keys are in [project-file.md](project-file.md);
`tools/project.py show` prints what the tools read.

Start from the disc: `tools/psxdisc.py /path/to/disc.bin` prints its volume
id, creation date and files, the boot file `SYSTEM.CNF` names and that
file's PS-X EXE header (load address, entry, `$gp`, size).

The least a game writes:

```toml
[game]
name = "<game>"

[disc]
volume_id = "<volume id>"     # refuses a wrong disc
files = []                    # files to copy out besides SYSTEM.CNF and the boot file

[programs.main]               # the boot executable, always first
load = 0x80010000             # from the PS-X EXE header
gp = 0x80000000               # its $gp (0 if it has none)
end = 0x80200000
text = [0x80010000, 0x80020000]

[[releases]]
tag = "usa"
boot = "SLUS_000.00"          # the name SYSTEM.CNF gives
```

Add `[build]` when the compiler is not GCC 2.7.2 (`compiler =
"gcc-2.8.1-psx"`), its options are not `-O2` or maspsx needs options (the
ASPSX version, `--dont-expand-li`, ...): the tools compile a candidate with
them, so they must be the Makefile's. Add a
`[programs.<name>]` for each program loaded at run time (an overlay), and a
`[[releases]]` for each other release, once the first builds.

`text` starts where the code does: what precedes it is read-only data.
`$gp` is the value the entry code loads, and `end` the end of the
program's `.bss` (the entry code clears it). Neither `text` nor `end` is
needed to extract or split: a first guess (the whole image) does until the
split shows where the first function is and crt0 where the cleared data
ends.

## 3. Extracting

`tools/extract.py /path/to/disc.bin` (`make setup DISC=...` once the
Makefile exists) reads the disc image, finds the release by its boot file
(and volume date), and writes `disc/<tag>/`: the boot executable,
`SYSTEM.CNF`, the files `[disc] files` lists, `<boot program>.text` (the
image without its header, what splat reads) and `manifest.json`.

A game whose other programs are packed inside a file (an archive on the
disc) supplies a hook, `[disc] extract_hook = "scripts/<name>.py"`, with
`extract(region_dir)`: it writes each such program as `<name>.text` and
`<name>.exe` and returns `{name: {"size": ..., "sha1": ...}}` for the
manifest. Bellissima's `scripts/ace2dat.py` reads `ACE2.DAT`. The format of
the archive is the game's own; nothing in Stagecoach knows it.

## 4. The split and the build

These are the game's own files; copy the stand-in's (one program) or
Bellissima's (three) and change them.

- `config/<tag>/<program>.yaml`: splat's configuration, one per program,
  with `symbol_addrs.txt` (`symbol_addrs.<program>.txt` for the others; the
  `symbols` key overrides). Splat writes `<program>.ld` and the
  `undefined_funcs_auto` and `undefined_syms_auto` files beside them.
  The yaml's `name:` is `<game>_<tag>_<program>`: `regionmap.py` rewrites
  the tag for the other releases. Its target is `disc/<tag>/<program>.text`,
  the image without the header, as one `code` segment at the load address,
  with `bss_size` from the end of the image to `end`. (`splat
  create_config` writes a configuration for the whole PS-X EXE, header
  included; only its guesses at the boundaries carry over.) The
  subsegments, in link order:
  - hand-written assembly (crt0, the BIOS stubs) is `asm`;
  - a unit to convert is `c`: the first split writes `src/<unit>.c`, a
    stub (`INCLUDE_ASM`) per function, and a stub's assembly under
    `asm/<tag>/<program>/nonmatchings/<unit>/`;
  - a C unit's read-only data is `.rodata`, with the dot: splat attaches
    each string and jump table to the function that uses it (it refuses an
    undotted `rodata` piece with the name of a `c` one);
  - writable and cleared data stay raw and unnamed (`[0x350, data]`,
    `{start: 0x394, type: bss, vram: 0x80010394}`) until `datac.py` moves a
    unit's into its C as `[start, .data, unit]` (workflow.md, "Moving data
    into C"): the Makefile leaves a piece named after a C unit out of the
    link, since that unit's C supplies the bytes.
- `config/<tag>/gp.ld`: `_gp = 0x...;`, the boot program's `$gp` for the
  link (`_gp = 0;` without one).
- `include/`: splat writes `include_asm.h` (`INCLUDE_ASM`), `macro.inc`,
  `labels.inc` and `gte_macros.inc` on the first split. The game writes
  `common.h` (its `types.h`, `#define INCLUDE_ASM_USE_MACRO_INC 1` and
  `include_asm.h`), `types.h` (`s8` to `u32`), the shared `structs.h` and,
  per program, `variables.h` and `functions.h` (the boot program's at the
  include root, the others' under `include/<program>/`; empty to start,
  `funcsig.py --header` writes the boot program's `functions.h`). A
  program with its own directory may split its shared declarations into a
  header per subsystem beside `variables.h`: every header there but
  `structs.h` and `functions.h` counts as one of its headers of globals
  (`decls.py`), and a `variables.h` that only includes them gets no
  declaration from the tools. A new shared declaration goes in the header
  named for its prefix; `[programs.<name>.decl_headers]` in
  `stagecoach.toml` names the header for other prefixes (workflow.md,
  "Where a global is declared").
- `Makefile`: the stand-in's is one program and one release; Bellissima's
  adds the programs packed in `ACE2.DAT`, binary assets, the per-unit `-G`
  and alignment rules and the other releases. Both have the rules for cpp,
  cc1, maspsx, gas, the link per program, `mkexe.py` for the PS-X EXE
  headers, and `verify.py` (with `stale.py` run when a verifying goal is
  parsed, not in a dry run: [workflow.md](workflow.md), "Rebuild after a
  fast edit"). The tools read these lines from it, so keep their form:
  - `TOOLCHAIN`, `CC1FLAGS`, `MASPSXFLAGS` and cpp's `-D__GNUC__` defines:
    the same as `[build]` in the project file (`project.py compiler` prints
    the compiler and the defines the tools pass);
  - a unit built with another `-G`: `$(BUILD)/src/<unit>.c.o: SDATA_G := 8`,
    or for a program where most units use it, `<PROGRAM>_G0 := <units>` and
    a `filter-out $(<PROGRAM>_G0...)` line that sets the rest
    (`batch.py`'s `gp_units`);
  - `EXPAND_DIV :=` the units maspsx expands division in (`permute.py`,
    `trycc.py --expand-div`);
  - `SYNTAX_CHECK =` the clang pass before cc1 (`twins.py`);
  - `MASPSX_DIR` (`trycc.py` reads the same environment variable);
  - `REGION_DEF := -DREGION_<TAG>` and `-Ibuild/<tag>` in `CPPFLAGS`.
  `config/<tag>/region.mk` (boot file name, entry points, the header's
  region string) is read only by the Makefile.

Then `make split` and `make`: the first goal is a byte-identical build of
pure assembly (`verify.py` compares every image with the extracted one).

For an executable that declares cleared memory, pass `--bss-addr` and
`--bss-size` together to `mkexe.py`. Use the address and byte count from
the executable header. The range may start inside the final sector's padding.
Omitting both fields keeps the original zero defaults.

Use `verify.py <release> --require-all` to require the extracted image and
executable of every program selected for that release. Without this option,
a secondary program absent from the manifest and the extraction directory
is skipped. A partial pair always fails verification.

## 5. Converting

From there the [workflow](workflow.md) applies as written: `batch.py
<program>` lists what to convert, smallest first, `showfn.sh` prints a
function (`--size` its address and size), `trycc.py` and `asmdiff.py`
compare a candidate, `integrate.py` places matches, `make progress`
measures. A candidate is named after its stub: `drafts/func_80010100.c`
defines `func_80010100`, which is how `integrate.py` finds the stub it
replaces; `rename.py` gives it a real name afterwards. Parked functions go
in `drafts/parked.txt` (`<program> <unit> <function> <what differs>`, or
`<function> <program>: <what differs>`) and drafts in `drafts/`. Both
`stubs.py` and `batch.py` read either row format. Once a parked list exists,
`stubs.py` checks every stub against it. A missing row can mean the function
has yet to be tried. A converted function may keep its row while it has a
`<function>.<program>.c` draft or a `func_XXXXXXXX.c` draft whose parked
rows identify a single program. Run
`tools/tags.py --lint` and `tools/audit.py . tools` before each push.

## 6. Other releases

Add each release to `[[releases]]`, extract it, and run
`tools/allregions.sh`: `regionmap.py` maps the reference release's split and
symbols onto it and writes `config/<tag>/`, so one set of C builds every
release. Each release's build defines `REGION_<TAG>` and the `macros` its
entry lists (shared conditions such as `REGION_EUROPE`, defined in
`common.h`). A value that differs between releases is written with a macro
that picks it by release, such as `USA_EUR(u, e)`: the game defines these in
its headers and lists them under `[[region_values]]`, and `datac.py` writes
the first that fits. Bellissima's `docs/regions.md` describes the method.

## The stand-in, from nothing to a match

Every command from the new repository's root; the release is `usa`, the
disc image the stand-in's own.

```sh
git init game && cd game
git submodule add https://github.com/phoenix-nagase/stagecoach.git tools
bash tools/get_toolchain.sh
cp -R tools/examples/standin/project/. .          # the files of sections 1, 2 and 4
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
make -C tools/examples/standin OUT=$PWD/../standin # ../standin/standin.iso

tools/psxdisc.py ../standin/standin.iso           # STANDIN, SLUS_999.99, entry 0x80010044
make setup DISC=../standin/standin.iso            # disc/usa/
make split                                        # src/game.c, asm/usa/main/, include/include_asm.h
make                                              # Stand-in [usa] rebuilds byte-identical.
tools/batch.py main                               # six functions of game.c, smallest first
tools/showfn.sh func_80010100                     # 0x80010100 0x44 main/game
```

`func_80010100` adds to two halfwords of a record and clamps each at zero.
`drafts/func_80010100.c`:

```c
#include "common.h"

typedef struct Unit {
    s16 x;
    s16 y;
    s32 hp;
} Unit;

void func_80010100(Unit *u, s32 dx, s32 dy)
{
    u->x += dx;
    u->y += dy;
    if (u->x < 0) {
        u->x = 0;
    }
    if (u->y < 0) {
        u->y = 0;
    }
}
```

For GP-relative globals, check [small globals shared across objects](agents.md#small-globals-shared-across-objects)
first. Try a tentative definition with maspsx `--use-comm-section` when
the linker should merge a common with split data. Verify the final
address in every linked program before choosing an extern override.

```sh
# In trycc and asmdiff, --march mips2 changes only the assembler.
# Repeat --cc1-flag=-fschedule-insns2 or other --cc1-flag= options as needed.
# For a required extern, -G8 --gp-extern gBuffer enables GP loads and stores
# for that sized extern without allocating a second definition. Repeat
# --gp-extern for other symbols. Use the same filter after maspsx in make
# with python3 tools/gpextern.py -G8 gBuffer < input.s > ready.s.
# Direct gas probes of unsplit assembly use project-wide gas settings.
tools/trycc.py drafts/func_80010100.c 0x80010100 0x44   # MATCH  68 bytes
tools/integrate.py drafts/func_80010100.c               # the stub replaced, the typedef placed
tools/rename.py main func_80010100 unit_move --split
make && make progress                                   # functions 1 / 9
tools/tags.py --lint && tools/audit.py . tools
```

The switch in `func_80010098` matches the same way (its jump table is in
`game.c`'s `.rodata`), and `tools/datac.py -p main game 0x80010350
0x80010394 --write` moves the writable data into `game.c`.

## What a new game writes itself

- `stagecoach.toml`;
- the extract hook, if its programs are packed in an archive: the one hook
  the tools call (`[disc] extract_hook`, `project.load().hook()`);
  everything else a game supplies is files;
- the splat configuration per program and release, `gp.ld`,
  `region.mk`, and the symbol files as names are found;
- the `Makefile` (from the stand-in's or Bellissima's), with the lines
  above in their form, and the game's own rules besides: Bellissima's
  binary assets (`bininc.py`), its `commons.c` and `ldalign.py` when the
  original link aligned each object's cleared data;
- `include/`: `common.h` with `INCLUDE_ASM`, the region macros and the
  value macros, `types.h`, the headers per program;
- `requirements.txt`, `.gitignore`, and `.audit.toml` if `audit.py` needs
  exceptions; `config/tags_allow.txt` for lines `tags.py --lint` should
  accept (splat's `include_asm.h` is accepted already);
- its own documents (`doc` of each program) and analysis: the scripts in
  `analysis/` marked as written for Ace Combat 2 show what was needed there.
