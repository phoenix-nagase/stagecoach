# Stagecoach

Tools and a reference for matching decompilation of PlayStation games built
with GCC 2.7.2 and Sony's ASPSX assembler.

Stagecoach is developed alongside the
[Ace Combat 2 decompilation](https://github.com/phoenix-nagase/bellissima),
where it is the `tools/` submodule. The method and the compiler reference
apply to any game built with the same toolchain; what the tools know of one
game (its programs, addresses, releases and disc) is in the game repository's
`stagecoach.toml` ([Starting a new game](#starting-a-new-game)).

The tools and documentation were written with Anthropic's Claude models
under human direction.

## Setup

Add it as a submodule at `tools/` and run everything from the game
repository's root:

```sh
git submodule add https://github.com/phoenix-nagase/stagecoach.git tools
bash tools/get_toolchain.sh   # GCC 2.7.2 from source, maspsx, decomp-permuter
```

Building the compiler needs `clang` on macOS or Docker on Linux; the build
needs GNU binutils for `mipsel-linux-gnu`. The game repository provides a
`.venv/` with splat, spimdisasm and rabbitizer, a splat-based `Makefile`,
`config/<region>/` (splat configuration, symbol files, `gp.ld`), `src/` and
`include/` per program, and `stagecoach.toml`. `asm/`, `build/` and `disc/`
are generated locally. The tools need Python 3.11 or later (`tomllib`); run
through their shebang, they start again under the repository's `.venv`.

## Starting a new game

[`docs/new-game.md`](docs/new-game.md) walks through what a new game
writes itself (the project file, an extract hook, the splat configuration,
the Makefile, the headers) and what to run first. This section is the
reference for the project file.

Every tool reads the game through `project.py`, from `stagecoach.toml` at
the game repository's root (the directory above `tools/`; the environment
variable `STAGECOACH_PROJECT` names another file). `tools/project.py show`
prints what the tools read. Addresses are the reference release's; a range is
`[start, end]`, end exclusive.

| Key | What it holds |
|---|---|
| `[game] name` | the game's name, in reports |
| `[game] reference` | the release the C is written for (default: the first `[[releases]]`) |
| `[game] shared_headers` | headers under `include/` that every program's units include |
| `[game] default_program` | the program a tool's `-p` means when not given (default: the boot program) |
| `[game] include` | the include root (default `include`) |
| `[disc] volume_id` | the volume id `extract.py` expects, so a wrong disc is refused |
| `[disc] files` | files copied out of the disc besides `SYSTEM.CNF` and the boot file |
| `[disc] extract_hook` | the game's hook for programs packed inside its files (below) |
| `[build] cc1_flags` | cc1's options besides `-quiet` and `-G`, as the Makefile's (default `["-O2"]`) |
| `[build] maspsx_flags` | maspsx's options besides `-G`, as the Makefile's (`--aspsx-version=...`, `--dont-expand-li`, ...; default none) |
| `[programs.<name>]` | one per linked program, the boot executable first |
| `load`, `gp`, `end` | where its image loads, its `$gp`, the end of its address space with bss |
| `text` | `[start, end]` of its code; what precedes it is read-only data |
| `sources`, `include` | its C units and its own headers (default `src/` and `include/` for the boot program, `src/<name>/` and `include/<name>/` for the others) |
| `symbols` | its splat symbol file in `config/<release>/` (default `symbol_addrs.txt`, `symbol_addrs.<name>.txt`); the other splat files share its suffix |
| `sdata_g` | the `-G` most of its units are built with |
| `[programs.<name>.decl_headers]` | `prefix = "<header>.h"`: for a program whose shared declarations are split by subsystem, the header a new declaration several units use goes in when no header is named for its prefix; a whole name as key overrides its prefix's (`decls.py`, `home`) |
| `doc`, `description`, `category` | its document, its row in README.md's Status table (`progress.py --readme`), its category in an objdiff report |
| `[[releases]]` | one per release, in build order |
| `tag`, `boot` | its short name (`config/<tag>/`, `disc/<tag>/`) and the boot file `SYSTEM.CNF` names |
| `date` | the volume's creation date, `YYYYMMDD`, for a release that keeps another's boot file name |
| `version` | the version name a progress tracker shows (default: the boot file) |
| `macros`, `pieces` | C macros its build defines besides `REGION_<TAG>` (`datac.py` writes `#if defined(<macro>)` for the releases that share one); the pieces that need a regional variant (`progress.py`) |
| `[[region_values]]` | `macro`, `groups`: a macro of the game's headers that picks its n-th argument in the releases of `groups[n]`, such as `USA_EUR(u, e)`; `datac.py` writes the first that fits a value the releases differ in |

The conventions the file does not state: a program's image is
`disc/<release>/<name>.text` and its link `build/<release>/<name>.elf`, its
splat configuration `config/<release>/<name>.yaml` and linker script
`<name>.ld`; the boot program's `$gp` in another release is in
`config/<release>/gp.ld`, the others' in their yaml's `gp_value`.

Hooks are Python files in the game repository that the project file names;
`project.load().hook(key)` imports one. There is one:

- `extract_hook`: `extract(region_dir)`, called by `extract.py` after it has
  copied the disc's files into `disc/<release>/`. It writes each program
  that is packed inside a file as `<name>.text` (the image splat reads) and
  `<name>.exe`, and returns `{name: {"size": ..., "sha1": ...}}` for the
  manifest. Ace Combat 2's (`scripts/ace2dat.py` in Bellissima) reads the
  programs out of `ACE2.DAT`.

The tests read `tests/fixtures/stagecoach.toml`, so they run without a game
checkout.

## Tools

Every tool prints its usage with `--help`; the docstring at the top of each
file describes it in full.

| Area | Tools |
|---|---|
| Build | `get_toolchain.sh` (compiler and assemblers), `extract.py` (programs from a disc image), `psxdisc.py`, `mkexe.py`, `psxexe.py`, `verify.py` (compare with retail), `stale.py` (what make 3.81's one-second timestamps could keep, removed before a verified build), `ungpopt.py`, `bininc.py` (a binary object's bytes as a generated initialiser list), `padimage.py` (zeros to a whole sector after the linked image), `ldalign.py` (the alignment of each C object's `.bss`, and of the cleared data's start and end, in a generated linker script) |
| Comparing | `trycc.py` (compile one function and diff it against retail), `asmdiff.py`, `showfn.py`, `ccasm.sh` |
| Compiler internals | `ccdump.py` (cc1's RTL dumps, read for a difference), `permute.py` (decomp-permuter with the unit's flags), `volsearch.py` |
| Drafting | `autodraft.py` (m2c drafts that already match), `idioms.py`, `families.py`, `siblings.py`, `twins.py` (shared functions across programs), `funcsig.py` (signatures; `--header` writes the boot module's `functions.h` from the C), `ghidra.py` |
| Integrating | `integrate.py` (place matches, building after each), `rehome.py`, `batch.py` (what to convert next) |
| Names and types | `rename.py`, `renameunit.py`, `structs.py` (raw offsets to struct fields, field renames by type), `dataref.py`, `decls.py` (where each declaration belongs; `--headers` per header; where a new one goes, for `integrate.py` and `twins.py`) |
| Data | `datac.py` (a unit's data as C definitions with initialisers, from the image; one-unit declarations into their unit), `commons.py` (the definitions that place a program's commons where retail has them, a pointer as `void *`), `datacheck.sh` (the checks after each unit) |
| Releases | `regionmap.py` (another release's configuration from the reference one), `allregions.sh` (split and build every release, stale files removed first) |
| Project | `project.py` (the game's `stagecoach.toml`, read once for every tool) |
| Progress | `progress.py` (`make progress`), `objdiff_report.py` (objdiff report format, for progress trackers), `tags.py` (compiler-steering forms and their lint), `stubs.py` (assembly stubs against the parked list), `checkdrafts.py` (drafts that no longer compile) |
| Language models | `llmloop.py` (a model converts functions, with compiler feedback each round), `llmname.py` (names and struct fields from a model, by batch), `llmcost.py` (prices, keys and an optional spending ledger) |
| Publishing | `audit.py` (a repository's tracked files hold no disassembly, game data, keys or private names; run before every push and in CI) |
| Analysis | `analysis/`: PsyQ signatures, BIOS call names, unit boundaries (some written for Ace Combat 2 only: `analysis/README.md`) |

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
- [`docs/lessons.md`](docs/lessons.md): what a new PlayStation decompilation
  can start from.

## Tests

```sh
python3 -m unittest discover -s tests -p "test_*.py"   # Python 3.11 or later
```

From a game repository, use `-s tools/tests` (and `./.venv/bin/python`). No
game data or project file is needed (the tests read
`tests/fixtures/stagecoach.toml`); tests that need `clang` or the built
compiler skip without it, and the check of the game's parked list skips where
there is no `drafts/parked.txt`.

## Licence

MIT ([`LICENSE`](LICENSE)), except `patches/gcc-2.6.3-psx-macos.sh`, which is
adapted from [old-gcc](https://github.com/decompals/old-gcc)'s build script
and follows its terms. maspsx, decomp-permuter, the compiler and m2c are
fetched separately and keep their own licences.
