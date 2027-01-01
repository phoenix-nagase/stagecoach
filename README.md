# Stagecoach

Tools and a reference for matching decompilation of PlayStation games built
with GCC 2.7.2 (or another period GCC: the project file names it) and Sony's
ASPSX assembler.

Stagecoach is developed alongside the
[Ace Combat 2 decompilation](https://github.com/phoenix-nagase/bellissima),
where it is the `tools/` submodule. The method and the compiler reference
apply to any game built with the same toolchain; what the tools know of one
game (its programs, addresses, releases and disc) is in the game repository's
`stagecoach.toml` ([the project file](docs/project-file.md)).

The tools and documentation were originally written with Anthropic's Claude models
under human direction.

## Setup

Add it as a submodule at `tools/` and run everything from the game
repository's root:

```sh
git submodule add https://github.com/phoenix-nagase/stagecoach.git tools
bash tools/get_toolchain.sh   # the game's GCC (2.7.2 unless stagecoach.toml names another) from source, maspsx, decomp-permuter
```

Building the compiler needs `clang` on macOS or Docker on Linux; the build
needs GNU binutils for `mipsel-linux-gnu`. The game repository provides a
`.venv/` with splat, spimdisasm, rabbitizer and PyYAML, a splat-based `Makefile`,
`config/<region>/` (splat configuration, symbol files, `gp.ld`), `src/` and
`include/` per program, and `stagecoach.toml`. `asm/`, `build/` and `disc/`
are generated locally. The tools need Python 3.11 or later (`tomllib`;
make the `.venv` with one, `python3.12 -m venv .venv`); use the
game environment for consistent dependencies. Several tools re-execute
under the game’s `.venv` automatically. For scripts and agents, activate it
first with `source .venv/bin/activate` or run `.venv/bin/python tools/<tool>.py`.

## Quick start for agents

See [the agent guide](docs/agents.md) for a short matching loop, exit
statuses, commands that edit files and the limits of Ghidra exports.

## Starting a new game

[`docs/new-game.md`](docs/new-game.md) walks through what a new game
writes itself (the project file, an extract hook, the splat configuration,
the Makefile, the headers) and what to run first, and ends with a stand-in
game ([`examples/standin/`](examples/standin/), no commercial game's bytes)
taken from a disc image to a matching function. Its `project/` is a
complete one-program project to copy.

[`docs/project-file.md`](docs/project-file.md) is the reference for the
project file, `stagecoach.toml`, through which every tool reads the game.

## Tools

Run executable tools with `--help` from the configured game root.
`psxexe.py`, `looprun.py` and `_venv.py` are support modules. See
[analysis/README.md](analysis/README.md) before using the historical scripts.

| Area | Tool | What it does |
|---|---|---|
| Build | `get_toolchain.sh` | builds the project file's compiler (`[build] compiler`, GCC 2.7.2 by default; other 2.7.x, 2.91.66, 2.95.2 and a period gas on macOS: `docs/toolchain.md`) from source and checks out maspsx and decomp-permuter at pinned commits |
|  | `psxdisc.py` | reads a disc image: the volume id, date, files and boot header a new `stagecoach.toml` takes (`--mkiso` writes one) |
|  | `extract.py` | the files the build needs from a disc image, into `disc/<release>/` |
|  | `psxexe.py` | parses and rebuilds the PS-X EXE header |
|  | `mkexe.py` | wraps a linked image in a PS-X EXE header with optional `--bss-addr` and `--bss-size` |
|  | `padimage.py` | zeros to a whole sector after the linked image |
|  | `verify.py` | compares rebuilt images and executables with the originals. Use `--require-all` to require every program of a release |
|  | `stale.py` | removes what make 3.81's one-second timestamps could keep, before a verified build |
|  | `ungpopt.py` | puts back the function bodies cc1 defers to the end of its output under a non-zero `-G` |
|  | `bininc.py` | a binary object's bytes as a generated initialiser list |
|  | `ldalign.py` | the alignment of each C object's `.bss`, and of the cleared data's start and end, in a generated linker script |
|  | `gasprep.py` | cc1's output prepared for gas itself (`move` as `addu`, `.rdata` preserved, optional binutils 2.8.1 division checks), for a unit the Makefile assembles without maspsx (`ASSEMBLER := gas`) |
| Comparing | `trycc.py` | compiles one function as the Makefile compiles its unit (the unit's compiler, `-G` and assembler, else the project file's) and diffs it against retail, relocations resolved; use `--section-base .sbss=ADDR` for a known input section address from the link map and `--section-size .rodata=16` to check an object section before padding |
|  | `asmdiff.py` | retail and a candidate side by side, aligned (trycc's compiler and flags) |
|  | `showfn.py`, `showfn.sh` | a function's assembly, one instruction per line, from the split or the built ELF |
|  | `ccasm.sh` | what a candidate compiles to, with the project file's compiler |
| Compiler internals | `ccdump.py` | cc1's RTL dumps (the project file's compiler), read for a register or scheduling difference |
|  | `permute.py` | decomp-permuter on a close draft, built as `make` builds the unit (its compiler, cc1 options, assembler; GTE macros too), or `--reorder` to try every order of the statements of a block; `--time` is a hard limit on it and its workers |
|  | `volsearch.py` | tries subsets of volatile globals against the compiled bytes |
| Drafting | `autodraft.py` | m2c drafts (context: `ctx.c`, the boot program's headers) compared by trycc, with unchecked relocations reported separately |
|  | `idioms.py` | functions whose assembly is an unambiguous C idiom |
|  | `families.py` | functions grouped by instruction shape, for batches |
|  | `siblings.py` | the converted functions most like one still in assembly |
|  | `twins.py` | the same function in another program, and the address map it implies |
|  | `funcsig.py` | signatures from the calling convention; `--header` writes the boot program's `functions.h` |
|  | `ghidra.py` | Ghidra's decompilation, a second opinion to m2c (`ghidra/`) |
| Integrating | `integrate.py` | places matched candidates (and the `#include` of each header it adds to), building after each group; edits no unit but the function's own unless `--share-globals` |
|  | `rehome.py` | moves each function into the C file of the unit that holds it |
|  | `batch.py` | the next functions to convert, as a batch (parked ones left out unless `--parked`; marks: `switch`, `own-strings`, `rodata-by-name`, ...); each unit's `-G`, compiler and assembler and the unit at an address, for the other tools |
| Names and types | `rename.py` | renames a symbol in one program and its twins |
|  | `renameunit.py` | renames a unit everywhere the tree names it |
|  | `structs.py` | raw offsets to struct fields, field renames by type |
|  | `dataref.py` | how each data symbol is accessed, for its type |
|  | `decls.py` | where each declaration belongs (`--headers` per header; where a new one goes, and the unit's heading and `#include`s, for `integrate.py` and `twins.py`) |
| Data | `datac.py` | a unit's data as C definitions with initialisers, from the image; one-unit declarations into their unit; `--owners` the units that refer to each symbol (`--section .rodata`: of the read-only data) |
|  | `rocut.py` | the read-only data by who uses each object: the units' `.rodata` pieces, the INCLUDE_RODATA lines among a unit's stubs, and whether the compiler deferred the function bodies |
|  | `commons.py` | the definitions that place a program's commons where retail has them |
|  | `datacheck.sh` | the checks after each unit's data move |
| Releases | `regionmap.py` | another release's configuration from the reference one |
|  | `allregions.sh` | maps, splits and verifies selected releases, failing on missing extractions or build errors |
| Project | `project.py` | the game's `stagecoach.toml`, read once for every tool; the compiler and the cpp defines it implies |
|  | `_venv.py` | runs a tool again under the repository's `.venv` when started by another Python |
| Progress | `progress.py` | `make progress`: functions, bytes and names in C, and the other measures |
|  | `objdiff_report.py` | the same in objdiff's report format, for progress trackers |
|  | `tags.py` | the compiler-steering forms' tags, and their lint; `--perframe` the amounts per step a port with delta time converts, and the lines that look like one untagged |
|  | `stubs.py` | the assembly stubs against the parked list |
|  | `checkdrafts.py` | parked drafts that no longer compile (with the project file's compiler) |
| Language models | `llmloop.py` | a model converts functions in [resumable runs](docs/loop-runs.md), with compiler feedback each round; a match must also pass the build's own syntax check (else its error is the next round's feedback) |
|  | `llmname.py` | names and struct fields from a model, by batch |
|  | `llmcost.py` | prices, keys and an optional spending ledger |
| Emulator | `redux.py` | find PCSX-Redux and [check execution to a breakpoint](docs/console-traces.md) |
| Porting | `hostlint.py` | in a native port's 64-bit build, C that reaches into records by the console's offsets, strides or sizes |
|  | `dtcheck.py` | a port with delta time against the console's logic, from the two runs' logs: the same at every game step (`--each`: where each thing first went apart), or within bounds; frame-to-frame moves against the step's share; the display's frame times as logic steps ([`docs/delta-time.md`](docs/delta-time.md)); a port against an emulator's trace of the console's game ([`docs/console-traces.md`](docs/console-traces.md)) |
| Publishing | `audit.py` | a repository's tracked files hold no disassembly, game data, keys or private names, and its unpushed commits only no-reply identities (with a local list of private terms, `~/.config/stagecoach/private-terms.txt`); run before every push and in CI |
| Analysis | `analysis/` | PsyQ signatures, BIOS call names, unit boundaries (some written for Ace Combat 2 only: `analysis/README.md`) |
| Example | `examples/standin/` | a stand-in game, built from its own C into a disc image, for a dry run of [`docs/new-game.md`](docs/new-game.md) |

## Documentation

- [`docs/workflow.md`](docs/workflow.md): converting a function from
  assembly to matching C, verifying and naming it.
- [`docs/matching/`](docs/matching/README.md): how GCC 2.7.2 decides the code
  it emits, filed by compiler pass, with a symptom index.
- [`docs/toolchain.md`](docs/toolchain.md): compiler and assembler versions
  and flags, with the evidence for each.
- [`docs/tags.md`](docs/tags.md): the comment tags that mark forms which only
  steer the compiler.
- [`docs/new-game.md`](docs/new-game.md): starting a new game, step by
  step, and what it writes itself.
- [`docs/project-file.md`](docs/project-file.md): `stagecoach.toml`, key by
  key, and the hooks a game provides.
- [`docs/lessons.md`](docs/lessons.md): what a new PlayStation decompilation
  can start from.
- [`docs/delta-time.md`](docs/delta-time.md): a native port that steps the
  game's logic at the display's rate, from the decomp's tags to the tests.
- [`docs/console-traces.md`](docs/console-traces.md): a port against the
  console's own game in an emulator, the same controller at the same steps.

## Tests

```sh
python3 -m pip install PyYAML   # in a Python 3.11+ virtual environment
python3 -m unittest discover -s tests -p "test_*.py"   # Python 3.11 or later
```

From a game repository, use `-s tools/tests` (and `./.venv/bin/python`). No
game data or project file is needed (the tests read
`tests/fixtures/stagecoach.toml`); tests that need `clang` or the built
compiler skip without it, and the check of the game's parked list skips where
there is no `drafts/parked.txt`.

To exercise the Java scripts against a synthetic MIPS ELF, install Ghidra
and MIPS binutils and run the following from the Stagecoach checkout.
Set `GHIDRA_HOME` to the directory containing `support/analyzeHeadless`
if Ghidra is outside the usual Homebrew paths.

```sh
STAGECOACH_TEST_GHIDRA=1 python3 -m unittest discover -s tests -p test_ghidra.py
```

## Licence

MIT ([`LICENSE`](LICENSE)), except the `patches/gcc-*-macos.sh` scripts, which are
adapted from [old-gcc](https://github.com/decompals/old-gcc)'s build script
and follow its terms. maspsx, decomp-permuter, the compiler and m2c are
fetched separately and keep their own licences.
