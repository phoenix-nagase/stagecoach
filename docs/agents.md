# Matching a function with Stagecoach

Run commands from the **game root**. Stagecoach lives in `tools/`. Names
such as `main`, `usa` and `dat00` in the examples belong to particular
games. Discover the local names before choosing a target.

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
