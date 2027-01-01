# Matching a function with Stagecoach

Run commands from the **game root**. Stagecoach lives in `tools/`. Names
such as `main`, `usa` and `dat00` in the examples belong to particular
games. Discover the local names before choosing a target.
For emulator work, check `python tools/redux.py` first. See the
[PCSX-Redux smoke test](console-traces.md) for overrides and limits.

```sh
source .venv/bin/activate
tools/project.py show
tools/project.py releases
git status --short
```

Start with a split and verified build for the release you are investigating.
If the inputs are absent, see [setup](new-game.md). The linked ELF supplies
symbol addresses, so rebuild it after editing symbols or changing the split.

## Reference release

Set `program` and `fn` to the program name and exact symbol. Use a separate
candidate file per worker. The following commands assume Bash.

```bash
tools/progress.py --brief
tools/batch.py "$program" -n 10
tools/showfn.sh -p "$program" "$fn"
target=$(tools/showfn.sh --args -p "$program" "$fn") || exit 1
read -r -a args <<< "$target"
tools/trycc.py candidate.c "${args[@]}"
```

* `showfn.sh --args` emits the address, byte size and program option for
  the **reference** release. For another release, get the address and size
  from its own split and pass `--region "$region" -p "$program"` to trycc
  and asmdiff. Check the program explicitly when overlays overlap.
* On a mismatch run `tools/asmdiff.py candidate.c "${args[@]}" --diff`.
  Use the word count for comparison. Aligned lines mask branch targets.
  A successful asmdiff exit means it produced the report.
* Trycc exits zero for both **MATCH** and **MATCH except**. The latter
  still has unresolved relocation fields. A nonzero exit can mean a
  compile failure, bad input, or different bytes. Keep stderr.
* Check [the symptom index](matching/README.md) before spending more
  compiler iterations. For another reading use
  `tools/ghidra.py "$program" "$fn"`. The command may start a headless
  analysis. It writes C to stdout and diagnostics to stderr. Check
  [coverage and regional settings](workflow.md#a-second-reading-ghidra-and-other-projects-library-code)
  before relying on a prototype. Confirm it against callers and assembly.

## Small globals shared across objects

If retail uses one load or store through `$gp` where the candidate builds
an absolute address, check how the original object owned the symbol.
Check the project's Makefile, `[build].maspsx_flags` and existing small
globals before adding a new assembly filter.

1. Check the unit's `-G` threshold, symbol size and linked address relative
   to the program's GP. Keep gas at `-G0` when maspsx selects GP accesses.
2. For a shared common, try the period compiler's tentative definition
   (`int counter;` at file scope in the C unit). Check that cc1 emits
   `.comm`. An `extern int counter;` declaration alone can produce an
   absolute access. An initializer or `static` changes storage ownership.
3. Pass `--use-comm-section` to maspsx in the build and mirror it in
   `maspsx_flags` for probes using that configuration. This keeps the
   symbol available for the linker to resolve against the split data.
   Without it, a private `.sbss` copy can produce the right instruction
   shape but the wrong address. Check alignment against the original
   data layout before applying `--max-comm-alignment=4`.
4. Inspect the map for a single address at the original location. Check
   for new storage, alignment changes and unresolved relocations. Rebuild
   and compare every program sharing the object. A probe with unchecked
   relocations is provisional.

For a symbol that must remain external, use `--gp-extern` only after
checking the common approach. The filter requires a sized extern within
the threshold. List the same symbols in the build after maspsx. Check
both offsets for unaligned word pairs. Keep these exceptions local to
the affected units.

## Before reporting a match

Check that the intended stub was replaced. Run the game's verifying
`make` target, check the exit status and confirm the byte-identical
verdict. A build can still include the original assembly. Use
`tools/progress.py --brief --list` to see which functions the source
scanner counts as C. For a breakdown using assembler inputs, run
`tools/objdiff_report.py`. Its matched totals include HASM credit.

| Command | Effects to account for |
| --- | --- |
| `tools/autodraft.py --apply` | Writes boot candidates, including those with unchecked relocations. Run the build afterwards. |
| `tools/integrate.py DIR --dry-run` | Temporarily edits the tree, builds and undoes edits. Use a separate worktree for concurrent integrations. |
| `tools/allregions.sh` | Regenerates release configs and splits, clears stale outputs and verifies each release. Missing extractions fail. Name a subset to include only those releases plus the reference. |
| `tools/allregions.sh --no-map` | Reuses existing splits and configs. Use after C-only changes. |
| `tools/llmloop.py` | Can send source and assembly to a provider and incur charges. Inspect prompts with `--dry-run` and read [run and budget handling](loop-runs.md) first. |

Keep game bytes, disassembly, generated decompilations, prompts and keys
out of commits. Review the diff and run `tools/audit.py` before publishing.
