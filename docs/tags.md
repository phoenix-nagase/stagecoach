# Tags for forms that steer the compiler

To make the compiler reproduce the original bytes, some matched C functions
hold forms that exist only to steer it and have no known meaning: an unused
local that sizes the stack frame, a statement that emits no code, a goto that
shapes a loop. Other decompilation projects call these "fake matches". They
are correct as far as the build goes, but they are places to revisit when
related functions are matched and during the naming pass, so each one carries
a tag that can be searched.

The tag is the first thing inside a C comment. The text after the colon is a
short reason: what the code says about why it is there, or plainly that the
purpose is unknown. Never invent a meaning. An existing prose explanation
becomes the reason (shortened if long).

| Tag | Marks | Example |
| --- | --- | --- |
| `FAKE(pad)` | an unused local that only sizes the stack frame, or an unused static that stands for cleared bytes inside a unit's run that no code reaches | `int pad[2]; /* FAKE(pad): frame size */` |
| `FAKE(dead)` | a statement or term that emits no code or is a dead store, kept for liveness, block boundaries or register choice | `if (sn < 0) t = 0; /* FAKE(dead): ends the basic block; t is never read */` |
| `FAKE(block)` | `do { } while (0)` or bare braces that are not a real loop or a known macro | `do { } while (0); /* FAKE(block): keeps the load below the store */` |
| `FAKE(goto)` | a goto that shapes loops or tails; one tag per function, on its first goto | `goto top; /* FAKE(goto): closes the scan from outside the loop body */` |
| `FAKE(expr)` | an odd expression form: an assignment embedded in an expression, a redundant mask or cast, a `volatile` cast, `x \|= 0`, a value routed through a plain-load cast | `*(volatile int *)p = 0; /* FAKE(expr): volatile keeps the store out of the call's delay slot */` |
| `FAKE(var)` | an extra variable, or a deliberately shared or split one, kept for register allocation or evaluation order; only where a comment already says so | `u32 m; /* FAKE(var): the mask is a variable set before the colour bytes */` |
| `FAKE(asm)` | `__asm__("")` or other inline asm inside a function body | `__asm__(""); /* FAKE(asm): keeps the stores below the call's constants */` |
| `FAKE(section)` | a section attribute on a data definition: a scalar or struct of at most 8 bytes that retail has in `.data` (reached with `lui`), defined in a `-G8` unit where cc1 would put it in `.sdata`; `tools/datac.py` writes it. An array needs none: defined without its size (`char s[] = { ... };`) it stays in `.data` | `/* FAKE(section): small object retail has in .data, ... */` above `char s[8] __attribute__((section(".data"))) = { ... };` |
| `FAKE(link)` | a definition that stands in for the original linker: a common (`int x;`) defined at the address that linker gave it, with a section attribute (`.bss`, `.sbss`) and `-fno-common`, in a program's `commons.c` ([workflow.md](workflow.md), "Cleared data"); one tag above the definitions | `/* FAKE(link): the commons in the original linker's order */` above `COMMON(disp_buf, 4);` |
| `ALIAS` | one piece of data reached under a second name: an `__asm__("D_...")` label on a declaration, a second symbol for the middle of an array or struct, a block-scope `extern` that re-declares a global with another type or size; in C a port can compile, the `PART_NAME` and `PART_ASM_NAME` declarations ([workflow.md](workflow.md), "C a port can compile") | `PART_NAME(int, cam_view_at, &cam_view.at.vx); /* ALIAS: a field under its own symbol, for the accesses that only match so */` |
| `PROTO` | a declaration that is knowingly not the real one: a function defined or declared unprototyped `()` on purpose, called with another argument count, or declared with another return type in one unit | `extern void f(); /* PROTO: defined with 3 arguments; callers pass 1 */` |

A comment that explains a tag over several lines starts with the tag; the
code it marks follows on the line below, or the tag trails the line:

```c
/* FAKE(pad): the frame has 16 bytes no instruction touches; an unused
   local array is the one thing this compiler still allocates. */
int unused[4];
```

A run of consecutive lines with a `volatile`, `__asm__` or `PART_NAME` form
needs one tag, on the first line. `HARD_REG` and `PART_ASM_NAME`, which are
`__asm__` in the matching build, count as `__asm__`; `RETURN_UNSET`,
`setTagLen`, `SCRATCHPAD` and `FIXED_RAM` steer nothing and need no tag. A `while (0)` is covered by a tag on the line of its
`do {`. Lines inside a `#define` are not checked.

## Assembly that was never C: `HASM`

Some stubs stay assembly for good: Sony's hand-written library routines (BIOS
call stubs, kernel patches, the GTE matrix routines, the MDEC decoder) and
the data islands inside the code. Their `INCLUDE_ASM` line carries a comment,
named after splat's `hasm` segment type:

```c
INCLUDE_ASM("asm/usa/main/nonmatchings/save_card", InitHeap); /* HASM: hand-written assembly */
INCLUDE_ASM("asm/usa/main/nonmatchings/libgpu", gte_ps_stamp); /* HASM: data in the code, not a function */
```

It changes nothing in the build. `tools/objdiff_report.py` counts these
functions as matched, as projects that split hand-written assembly into
`hasm` segments do; every other `INCLUDE_ASM` is code still to convert. It is
not a steering tag and `tools/tags.py` does not list it. Also mark embedded
data with `[asm:data]` on its row in `drafts/parked.txt`. Ghidra uses that
row to exclude the function alias. The HASM comment alone has no effect
on the analysis ELF.

### Standalone assembly

When a split assembly object has no C owner, list only reviewed entries in
`config/<region>/hasm.<program>.tsv`. Its tab-separated header is
`address`, `name`, `size`, `evidence`. Use the linked address (hex with
`0x` or decimal), ELF symbol, decimal byte length and a reason or reference
to the project's assembly inventory. Check each span against the original
image. Include embedded records only when their non-code role is established.

The tracker rejects duplicate or stale entries, including a symbol that
moves into a C object. Unlisted spans stay unmatched. A manifest never
credits an entire object or a C stub. Local C coverage excludes assembly,
even when the tracker credits it.

## Data that is not C, or not in every release: `HASM(data)`, `REGION(data)`

Moving the data into C ([workflow.md](workflow.md#moving-data-into-c)) leaves
two kinds of range behind, each with a tag that `tools/tags.py --data` lists:

- `HASM(data)` marks a raw data split that was never C, in the splat config,
  as a comment above the subsegment's line:

  ```yaml
  # HASM(data): the three tables of the hand-written DecDCTvlc
  - [0xFB40, data, vlc_tables]
  ```

  The split has a name (not only an offset) and stays assembly, as the
  routine that reads it does. `tools/objdiff_report.py` counts it as matched
  data, as it counts a `HASM` function.
- `REGION(data)` marks definitions that only some releases build, on the
  `#if` line that guards them:

  ```c
  #ifdef REGION_USA /* REGION(data): defined for USA only; the other releases differ here and keep the range as assembly */
  int table[4] = { 1, 2, 3, 4 };
  #else
  extern int table[];
  #endif
  ```

  It is the fallback for a range whose values differ between releases in ways
  the region macros (`USA_EUR(u, e)` and the rest, `include/common.h`) do not
  cover: `tools/datac.py --reference-only` writes it, and each other release keeps
  the range as a raw split through a `raw <program> <offset>` line in its
  `config/<region>/regionmap.txt`. `tools/datac.py` also writes the tag on a
  single value it could fit no macro to (`5 /* REGION(data): fra 6, ger 7 */`):
  settle those by hand before building the other releases. A `REGION(data)`
  block is work left over: the aim is one definition, with macros or `#if`
  where the releases differ.

Neither is a steering form, so the lint does not ask for them.

A `(volatile T *)` cast of a constant address, as in a register pointer's
initialiser (`volatile u32 *gp0 = (volatile u32 *)0x1F801810;`), is the
register's type and needs no tag.

## Logic per step, for a port: `PERFRAME`

A console game's logic usually has no time in it: each frame runs one step,
and a speed is the distance of a step, a turn rate the angle of a step, a
timer a count of steps. A port that runs the logic at another rate (delta
time) has to make each of those a function of the step's length. The tag
marks them, first thing in a comment above the place, with its kind and
what the amount is in the code's own numbers:

```c
/* PERFRAME(step): it gains 0xB2A of speed a step, up to max_speed. */
```

| Kind | Marks | With a step of `dt` (in the game's own steps) |
| --- | --- | --- |
| `step` | an amount added once a step (a place by its velocity, a rate by its acceleration) | times `dt` (an acceleration's effect on the place, `dt` squared); whole-number amounts need finer units first |
| `ease` | a share of what is left taken each step | `1 - (1 - k)^dt` |
| `timer` | a count of steps, or a step count read as a time | advances by `dt` with its fraction; an equality test becomes "passed since the last step" |
| `every` | something done on the steps a count picks (`count & 7`) | done when the time crosses a multiple of the period |
| `chance` | a draw per step, or a step count used as a random number | `1 - (1 - p)^dt`; a shared generator's later draws change with the count of steps |
| `emit` | one thing made per step | a rate, its fraction kept |
| `pulse` | a flag that lasts exactly one step | once per event, whatever the step |

It changes nothing in the build and is not a steering tag (it covers no
steering form). `tools/tags.py --perframe` lists them, `--count` by kind
and by file; `--perframe --candidates` lists the lines no tag covers that
look like an amount per step (a read of one of the step counts the project
file names, `[perframe] counts`; a call of a random number function; `x +=
(y - x) >> n`; a timer's name stepped by one), a list to read when tagging
a file, not a rule. A tag covers the rest of the block it is written in,
and one above a function the whole function. `--lint` fails on a kind not
in the table. The project's own docs say what a step is in that game
(Bellissima: `docs/port.md`); [`delta-time.md`](delta-time.md) is how a
port uses the tags.

## Listing

```sh
tools/tags.py                    # file:line TAG(kind) function reason
tools/tags.py --kind goto        # one kind: pad dead block goto expr var asm section alias proto
tools/tags.py --program dat00    # one program (main, dat00, dat01)
tools/tags.py --count            # totals per tag and kind
tools/tags.py --data             # HASM(data) and REGION(data)
tools/tags.py --perframe         # PERFRAME tags (--kind step, --count per kind and file)
tools/tags.py --perframe --candidates   # untagged lines that look like an amount per step
```

## The rule

A steering form without a tag fails `tools/tags.py --lint` (exit status 1).
It reports a local array named `pad`, `unused`, `gap` or `dummy`, a local
never used again, `while (0)`, `goto`, `__asm__`, a section attribute, a `(volatile T *)` cast, a
statement that changes nothing (`x |= 0;`, `x &= ~0;`, `x *= 1;`, also `^=`,
`+=`, `-=`, `<<=`, `>>=` with 0), and an unprototyped `()` `func_*`
declaration in `src/` and `include/` (and local drafts with `--drafts`) that has no
tag on the same line, on the line above or, for a goto, earlier in the same
function. Run it before every commit.

An unprototyped `T name();` (file or block scope, `extern` or not, or a
definition with empty parentheses) whose name is not `func_*` is listed under
a `WARN` heading and does not change the exit status: the tree has such
declarations of SDK functions that have no tag yet. Tag one with `PROTO` (or
add it to the allowlist) to make it go away; a plain call `name();` is not a
declaration and is not reported.

The lint also fails on a struct name defined in more than one place (headers
or C files) with different bodies: which body a file sees then depends on its
includes. Identical copies pass; `tools/structs.py dups` lists them, and the
same shapes under different names, for folding into one header.

The lint does not see `FAKE(dead)`, `FAKE(var)` or the rest of `FAKE(expr)`:
a dead statement, an extra variable, an assignment inside an expression or a
redundant mask or cast has no mechanical definition (the same text is real
code elsewhere; `while ((c = *p++))` is ordinary), so those kinds are not
linted. Tag them by hand when you write them. When a construct is a real one
(an SDK macro body in a header, the `.include` lines of `include_asm.h`) it
goes into `config/tags_allow.txt` as `path-glob:regex  # reason` instead of
being tagged.

## Why

Tags are for later. When a related function is matched, its leads may remove
a `FAKE(...)` in an earlier one, and the naming pass starts from the list of
`ALIAS` and `PROTO` sites (they mark data and signatures that are probably
wrong). Counting the tags also shows how much of the matched code is still
shaped by the compiler rather than by the original source.
