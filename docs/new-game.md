# Starting a new game

What a new PlayStation decompilation needs besides Stagecoach, in the order
it is needed. [Bellissima](https://github.com/phoenix-nagase/bellissima)
(Ace Combat 2) is the working example: where this page says "copy", it means
a file of that repository, changed for the new game.

The tools fit a game built with GCC 2.7.2 (or another GCC that
`get_toolchain.sh` builds) and Sony's ASPSX assembler, which maspsx
emulates. Check that first, from the binary
([toolchain.md](toolchain.md), [lessons.md](lessons.md)).

## 1. The repository

- A git repository with Stagecoach as the `tools/` submodule and the
  toolchain built (README, "Setup").
- `.venv/` with splat, spimdisasm and rabbitizer: copy Bellissima's
  `requirements.txt` (`python3 -m venv .venv && .venv/bin/pip install -r
  requirements.txt`). The tools need Python 3.11 or later.
- `.gitignore` for `asm/`, `build/`, `disc/`, `.venv/` and what splat
  regenerates in `config/` (`<program>.ld`, `undefined_*_auto*.txt`): they
  are generated, and `disc/` holds the game's own files.

## 2. `stagecoach.toml`

The game describes itself once, at the repository's root; every tool reads
it through `project.py`. The keys are in the README's table ("Starting a new
game"); `tools/project.py show` prints what the tools read.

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

Add `[build]` when the compiler options are not `-O2` or maspsx needs
options (the ASPSX version, `--dont-expand-li`, ...): the tools compile a
candidate with them, so they must be the Makefile's. Add a
`[programs.<name>]` for each program loaded at run time (an overlay), and a
`[[releases]]` for each other release, once the first builds.

The load address, entry point and sizes are in the PS-X EXE header
(`psxexe.parse` reads it, `psxexe.describe` prints it). `text` starts where the code does: what precedes
it is read-only data. `$gp` is the value the entry code loads, and `end` the
end of the program's `.bss` (the entry code clears it).

## 3. Extracting

`tools/extract.py /path/to/disc.bin` (Bellissima: `make setup DISC=...`)
reads the disc image, finds the release by its boot file (and volume date),
and writes `disc/<tag>/`: the boot executable, `SYSTEM.CNF`, the files
`[disc] files` lists, `<boot program>.text` (the image without its header,
what splat reads) and `manifest.json`.

A game whose other programs are packed inside a file (an archive on the
disc) supplies a hook, `[disc] extract_hook = "scripts/<name>.py"`, with
`extract(region_dir)`: it writes each such program as `<name>.text` and
`<name>.exe` and returns `{name: {"size": ..., "sha1": ...}}` for the
manifest. Bellissima's `scripts/ace2dat.py` reads `ACE2.DAT`. The format of
the archive is the game's own; nothing in Stagecoach knows it.

## 4. The split and the build

These are the game's own files; copy Bellissima's and change them.

- `config/<tag>/<program>.yaml`: splat's configuration, one per program,
  with `symbol_addrs.txt` (`symbol_addrs.<program>.txt` for the others; the
  `symbols` key overrides). Splat writes `<program>.ld` and the
  `undefined_funcs_auto` and `undefined_syms_auto` files beside them.
  The yaml's `name:` is `<game>_<tag>_<program>`: `regionmap.py` rewrites
  the tag for the other releases.
- `config/<tag>/gp.ld`: `_gp = 0x...;`, the boot program's `$gp` for the
  link.
- `include/`: `common.h` (with `include_asm.h` and `INCLUDE_ASM`),
  `macro.inc`, `labels.inc`, `types.h`, the shared `structs.h` and, per
  program, `variables.h` and `functions.h` (the boot program's at the
  include root, the others' under `include/<program>/`). A program with its
  own directory may split its shared declarations into a header per
  subsystem beside `variables.h`: every header there but `structs.h` and
  `functions.h` counts as one of its headers of globals (`decls.py`), and
  a `variables.h` that only includes them gets no declaration from the
  tools. A new shared declaration goes in the header named for its prefix;
  `[programs.<name>.decl_headers]` in `stagecoach.toml` names the header
  for other prefixes (workflow.md, "Where a global is declared").
- `Makefile`: Bellissima's rules for cpp, cc1, maspsx, gas, the link per
  program, `mkexe.py` for the PS-X EXE headers, and `verify.py` (with
  `stale.py` run when a verifying goal is parsed, not in a dry run: [workflow.md](workflow.md),
  "Rebuild after a fast edit"). The tools
  read these lines from it, so keep their form:
  - `CC1FLAGS` and `MASPSXFLAGS`: the same as `[build]` in the project file;
  - a unit built with another `-G`: `$(BUILD)/src/<unit>.c.o: SDATA_G := 8`,
    or for a program where most units use it, `<PROGRAM>_G0 := <units>` and
    a `filter-out $(<PROGRAM>_G0...)` line that sets the rest
    (`batch.py`'s `gp_units`);
  - `EXPAND_DIV :=` the units maspsx expands division in (`permute.py`,
    `trycc.py --expand-div`);
  - `SYNTAX_CHECK =` the clang pass before cc1 (`twins.py`);
  - `MASPSX_DIR` (`trycc.py` reads the same environment variable);
  - `REGION_DEF := -DREGION_<TAG>` and `-Ibuild/<tag>` in `CPPFLAGS`.
  Bellissima's `config/<tag>/region.mk` (boot file name, entry points) is
  read only by its Makefile.

Then `make split` and `make`: the first goal is a byte-identical build of
pure assembly (`verify.py` compares every image with the extracted one).

## 5. Converting

From there the [workflow](workflow.md) applies as written: `batch.py`
lists what to convert, `trycc.py` and `asmdiff.py` compare a candidate,
`integrate.py` places matches, `make progress` measures. Parked functions go
in `drafts/parked.txt` (`<program> <unit> <function> <what differs>`,
the format `stubs.py` and `batch.py` read) and drafts in `drafts/`.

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

## What a new game writes itself

- `stagecoach.toml`;
- the extract hook, if its programs are packed in an archive;
- the splat configuration per program and release, `gp.ld`, and the
  symbol files as names are found;
- the `Makefile` (from Bellissima's), with the lines above in their form;
- `include/`: `common.h` with `INCLUDE_ASM`, the region macros and the
  value macros, the assembler includes and the headers per program;
- `requirements.txt`, `.gitignore`, and `.audit.toml` if `audit.py` needs
  exceptions;
- its own documents (`doc` of each program) and analysis: the scripts in
  `analysis/` marked as written for Ace Combat 2 show what was needed there.
