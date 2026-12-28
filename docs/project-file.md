# The project file

Project-aware tools read the game through `project.py`, from `stagecoach.toml` at
the game repository's root (the directory above `tools/`; the environment
variable `STAGECOACH_PROJECT` selects another TOML file, leaving the game root unchanged). `tools/project.py show`
prints what the tools read. Addresses are the reference release's; a range is
`[start, end]`, end exclusive.

| Key | What it holds |
|---|---|
| `[game] name` | the game's name, in reports |
| `[game] reference` | the release the C is written for (default: the first `[[releases]]`) |
| `[game] shared_headers` | headers under `include/` that every program's units include |
| `[game] default_program` | the program a tool's `-p` means when not given (default: the boot program); `trycc.py` and `asmdiff.py` first take the program whose image holds the address |
| `[game] include` | the include root (default `include`) |
| `[disc] volume_id` | the volume id `extract.py` expects, so a wrong disc is refused |
| `[disc] files` | files copied out of the disc besides `SYSTEM.CNF` and the boot file |
| `[disc] extract_hook` | the game's hook for programs packed inside its files (below) |
| `[build] compiler` | the compiler build under `tools/toolchain/` the Makefile runs (default `"gcc-2.7.2-psx"`; `"gcc-2.8.1-psx"` for a GCC 2.8.1 game). Every tool that compiles (`trycc.py`, `asmdiff.py`, `ccasm.sh`, `permute.py`, `autodraft.py`, `checkdrafts.py`, `ccdump.py`) runs it, its cpp with the defines it implies (`-D__GNUC__=2`, and `-D__GNUC_MINOR__=8` for 2.8.1, as such a game's Makefile passes them), and `get_toolchain.sh` builds it; `project.py compiler` prints both (`project.py cpp`: the cpp options, `-lang-c -undef` and the defines; GCC 2.95 and later get no `-undef`, their cpp rejects it). Names of four parts (`gcc-2.7.2.1`) are accepted. A unit built by another compiler is named in the game's Makefile (`...: COMPILER := gcc-<version>`, and `ASSEMBLER := gas` where gas assembled it: `toolchain.md`, "A unit assembled by gas itself"), which `trycc.py` follows |
| `[build] cc1_flags` | cc1's options besides `-quiet` and `-G`, as the Makefile's (default `["-O2"]`) |
| `[build] maspsx_flags` | maspsx's options besides `-G`, as the Makefile's (`--aspsx-version=...`, `--dont-expand-li`, ...; default none) |
| `[perframe] counts` | the logic's step counts, variables read as a time (`tags.py --perframe --candidates` lists their untagged reads; [delta time](delta-time.md)) |
| `[perframe] random` | the random number functions the logic draws from (default `["rand"]`) |
| `[programs.<name>]` | one per linked program, the boot executable first |
| `load`, `gp`, `end` | where its image loads, its `$gp`, the end of its address space with bss |
| `text` | `[start, end]` of its code; what precedes it is read-only data |
| `sources`, `include` | its C units and its own headers (default `src/` and `include/` for the boot program, `src/<name>/` and `include/<name>/` for the others) |
| `symbols` | its splat symbol file in `config/<release>/` (default `symbol_addrs.txt`, `symbol_addrs.<name>.txt`); the other splat files share its suffix |
| `sdata_g` | the `-G` most of its units are built with (the Makefile's per-unit lines decide each unit's: `batch.py`, `gp_units`; `trycc.py` uses that of the unit holding the address) |
| `[programs.<name>.decl_headers]` | `prefix = "<header>.h"`: for a program whose shared declarations are split by subsystem, the header a new declaration several units use goes in when no header is named for its prefix; a whole name as key overrides its prefix's (`decls.py`, `home`) |
| `doc`, `description`, `category` | its document, its row in README.md's Status table (`progress.py --readme`), its category in an objdiff report |
| `[[releases]]` | one per release with a unique tag, in build order |
| `tag`, `boot` | its short name (`config/<tag>/`, `disc/<tag>/`) and the boot file `SYSTEM.CNF` names |
| `date` | the volume's creation date, `YYYYMMDD`, for a release that keeps another's boot file name |
| `version` | the version name a progress tracker shows (defaults to the boot file) |
| `volume_id`, `files` | Optional replacements for the corresponding `[disc]` fields. Extraction identifies the release before checking the volume and copying files. |
| `text` | Optional overrides for progress and objdiff ranges, e.g. `text = { main = [0x80011000, 0x80020000] }`. Unlisted programs use their reference ranges. |
| `macros`, `pieces` | C macros its build defines besides `REGION_<TAG>` (`datac.py` writes `#if defined(<macro>)` for the releases that share one); the pieces that need a regional variant (`progress.py`) |
| `[[region_values]]` | `macro`, `groups`: a macro of the game's headers that picks its n-th argument in the releases of `groups[n]`, such as `USA_EUR(u, e)`; `datac.py` writes the first that fits a value the releases differ in |

The conventions the file does not state: a program's image is
`disc/<release>/<name>.text` and its link `build/<release>/<name>.elf`, its
splat configuration `config/<release>/<name>.yaml` and linker script
`<name>.ld`; the boot program's `$gp` in another release is in
`config/<release>/gp.ld`, the others' in their yaml's `gp_value`. Use literal integer values.
`trycc.py` and `ghidra.py` fall back to the project’s `gp` when no override
is found.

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

### Selecting regional code

In a program table, optional `only = ["us", "eu"]` limits a non-boot
program to the named releases. In a release table, `loads` and `text`
override the program load addresses and half-open code ranges. Use
`sources` to list exact C paths for a program whose input set differs.
Omitting a program from this table keeps its usual source glob. An empty
list selects assembly only. Unit basenames must be unique within a program.

```toml
[releases.loads]
main = 0x80160000
[releases.text]
main = [0x80161000, 0x80170000]
[releases.sources]
main = ["src/shared.c", "src/other/boot.c"]
overlay = []
```

`project.py sources --region us` prints the program name with a trailing
colon followed by space-separated `program:path` entries for Make.
Use the same region with `batch.py`, `trycc.py`, and progress tools.
