# The assembler (maspsx) and what is not compiler output

The build assembles `cc1`'s output through maspsx, which imitates ASPSX:
expanding macros, choosing `$gp` or `lui`, inserting load-delay and branch
`nop`s. Its behaviour, and the marks of hand-written code, explain the
differences no C change can reach.

## <a id="delay-slots"></a>maspsx fills no delay slots

**Why.** `cc1` fills branch delay slots and brackets each branch it filled with
`.set noreorder`; the assembler only adds a `nop` after the ones left bare.
`tools/ccasm.sh` prints those as `nop # unfilled`. So every filled slot is a
compiler decision ([jump-reorg.md](jump-reorg.md)), including a copy of the
target's first instruction.

## <a id="indexed-gp"></a>An indexed access of a small common

**Seen.** A 4-byte load-delay `nop` too many before an indexed load or store
(`lbu $4,sym($2)`) whose index the previous instruction loads, where `sym` is a
small common of the unit.

**Why.** ASPSX expands an indexed access to `lui/addu/%lo`; the `lui` does not
read the index, so no `nop` is needed and retail has none. maspsx counts the
access as a `$gp` one when `sym` is small data of the file (what GNU as at
`-G8` would make of it) and puts a `nop` before it. An `extern` symbol is not
affected.

**Change it.** Declare the indexed view under an offset label, which maspsx does
not take for the common and which assembles to the same `lui`/`%lo` pair:
`extern unsigned char D_800B83E8[] __asm__("D_800B83E8+0");` tagged `ALIAS`,
with the common under another C name for the `$gp` accesses
(`unsigned char b83e8 __asm__("D_800B83E8");`). When one unit's functions
disagree on `$gp`, suspect this before an object boundary.

*Earlier:* a patch to maspsx (`maspsx-extern-sdata`) made `_uses_gp()` return
False for an indexed access of a small `.extern`; with commons and maspsx
unmodified the label does the same job (`docs/toolchain.md`, "Small data and
$gp").

**Examples.** `msel_mission_init` (dat00/menu_select), `msel_map_frame` (dat00/70DCC).

## <a id="divide"></a>The divide check: `EXPAND_DIV`

**Seen.** `bnez; break 7` after a `div` in retail, missing in the build (or the
reverse).

**Why.** The check is emitted per unit by the assembler's expansion of `div`.

**Change it.** A unit whose code has `break 7` after a divide goes in
`EXPAND_DIV` in the Makefile (`_spu_FsetRXXa`'s units `libspu.c`, dat00
`libspu.c`, dat01 `libspu.c`; dat00 `libspu_voice.c` for `_spu_pitch2note`; dat00
`libgpu.c` for `ratan2`), and then no other C in it may divide without the
check. Test with `trycc.py --expand-div` (and `EXPAND_DIV=1` for
`asmdiff.py`). Still assembly with `break`: main `func_801DC7B4`, dat00
`func_800AA718`, `func_800A48C4`, `func_800A93DC`, dat01 `func_8016F2EC`.

## <a id="gte"></a>GTE macros and inline assembly

**Why.** GTE operations come from macros in `include/psyq/inline_c.h`, whose
store macros carry a `"memory"` clobber that stops loop.c hoisting
([loop.md](loop.md#memory-clobber)). Present: `gte_ldv3`, `gte_ldsxy3`,
`gte_nclip`, `gte_stopz`, `gte_ldrgb`, `gte_ncs`, `gte_nct`, `gte_strgb`,
`gte_strgb3`, `gte_SetRotMatrix`, `gte_rtv0tr()` (`mvmva 1,0,0,0,0`).
`tools/permute.py` cannot build GTE code (its assembler rejects `rtpt`,
`nclip`). A text filter for inline assembly misses `__as##m__` built by token
pasting: look for asm in the compiled output, not only in the source.

## <a id="not-compiled"></a>Signs that a function was not compiled

A stub that starts with a data word, uses trapping `add`/`addi` (GCC emits
`addu`/`addiu`), jumps through a register to its own label or through a
register loaded from a table, reads a register it never sets, uses only
`$t0`-`$t9`/`$k0` with no frame, uses `multu` for signed products,
coprocessor moves, has data words inside the code, or nop padding after the
return, is not compiler output. Park it as "stays assembly" with the evidence;
the list is in `docs/workflow.md`, "Hand-written, stays assembly". An indirect
tail call through a function pointer is not something the compiler emits
either. One listed function in a small batch turned out to be hand-written
libgte.
