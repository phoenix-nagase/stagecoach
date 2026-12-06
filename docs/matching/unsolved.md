# Unsolved: blockers no source form has reversed

Recurring differences that the notes describe but that no C form has yet
reproduced, by the pass that owns them, with the functions that show them.
Every function here except those under [Matched only with a stand-in](#stand-ins)
was still assembly when this list was made. Numbers are
from when each was last tried. This is the list for a stronger model or a new
idea.

## <a id="cse"></a>cse

- **A copy and an address computation in the other order before a loop.**
  `boot_init_prims` (Europe and Japan, 2 words): sched1's tie-break keeps
  source order, but writing the copy first makes its longer-lived variable
  the head of cse's equivalence class, and cse2 then rewrites the later
  computation through it, so the copy and the computation cannot both come
  out as retail has them (18 or 31 words off). Draft and attempts in
  `drafts/eur/boot_init_prims.main.c`.
- `setIntr` is in C through a stand-in, see [below](#stand-ins).

## <a id="sched"></a>sched1

- (none open; `rank_gauge_draw` is solved, see
  [sched.md](sched.md#use-gap) and [local-alloc.md](local-alloc.md#order).)

## <a id="loop"></a>loop.c

- **One movable too many.** `rec_sorties_init_icons`: the inner loop has 48 insns at loop
  time and moves the tag constant as the fourth movable (threshold 49); retail
  moves only the three address insns.
- **Constants retail keeps inside the loop.** `msel_choice_boxes_init`:
  loop.c hoists them; a goto loop gives retail's order but loses the
  loop-depth weights, so in retail these sets were not movable (set twice, set
  after a branch, or not invariant). It also reuses one variable for three
  constants, which makes it global. `title_init_label_prims` had the same symptom and
  was literals in the arms of an if-chain
  ([loop.md](loop.md#hoisted-literals)); try that reading first.

For the 70DCC pointer constants (`pB8 = (int *)0x1F8003B8; ...`), assigning only the ones used before the call to variables and writing the rest as absolute addresses moved one spill (`*(int *)0x1F8003E0 = 0x7FE`); `p[1]..p[4]` reads give one giv at `p + 0x10`.

## <a id="local-alloc"></a>local-alloc

- `snd_play_at`: `d = vol - t` gives `d` the register `vol` arrived in (`a1`)
  as its preference ([local-alloc.md](local-alloc.md#preference)).
- `obj_velocity_from_heading`: retail keeps `p + 9` in `s0` (set before the `id` test,
  copied to `a0` at the call), the register the entry pointer computed next
  takes. With 2 refs and no call crossing it has only the copy preference for
  `a0`; neither one variable for both pointers (its second set cannot pass the
  call: the global load) nor one for the speed and the pointer (the angle, a
  block local, then takes `s0` first) reproduced it.

## <a id="global-alloc"></a>global-alloc

- `flt_init_player`: two call-crossing values passed as call arguments sit in
  those argument registers in retail (`a2`/`a3`, saved by the caller around
  later calls: `sw a2, 0x30(sp)` before `jal`, `lw` after); the build gives them
  `t0`/`t1` because the argument copy conflicts, and puts four spilled pseudos in
  the opposite slot order.
- `font_print_ascii`: 5 words after the entry-live rule.

## <a id="jump"></a>jump

- none open (`debrief_replay` was the source repeating the loop tail in each arm,
  [jump-reorg.md](jump-reorg.md#else-break)).

## <a id="frame"></a>Frame

- `sndtest_draw` (2 words): three 8-byte slots after `buf[16]`; the build has
  the spilled `b` first and combine's two `(use)` pseudos of the min/max loop
  after it, retail has `b` in the middle. `a, b` declared in the section-3
  loop body and the tile loop as a plain `for` give retail's order if one
  min/max `(use)` goes; an `int` copy for one pair removes it but swaps that
  pair's two registers.

## <a id="sdk"></a>SDK

- `dma_execute` (dat01): the shared `1 << ch` of the two arms of the flag test.

## <a id="stand-ins"></a>Matched only with a stand-in

These are in C but through a form the original probably did not have:
- `hud_init_prims`: an empty `__asm__("");` after a call.
- `title_init_slots`: one dead store as `*(volatile int *)&D_800B8008 = ...`.
- <a id="setintr"></a>`setIntr` (all three programs): retail's `-4(a1)` and
  `0x2C(a1)` are related-value addresses that the cse after loop folds back
  to symbol+offset in every plain form (the original was likely built with
  other cse flags; unit libcd (main) cannot take `-fno-rerun-cse-after-loop`). An
  empty asm with an operand, `__asm__("" : "=r"(h) : "0"(intrEnv.handlers))`,
  hides the table's address from cse ([cse.md](cse.md#related-values)).
- `hud_msg_post`, `acsel_frame`, `mnv_rise_turn`: an empty `do { } while (0);`
  after a store; `mnv_rise_turn` also matches with `-fno-schedule-insns` and no
  `do`, so the original form there is unknown.

## <a id="leads-only"></a>Parked with leads but no recorded blocker

Still assembly, with a lead but no record of what is left:
`snd_pan_1c_at`, `font_put_char_alt` (check the
tag/colour order of its text-sprite siblings first), `hud_draw_number` (needs `hud_draw_small_text` made
`inline` in its unit), `hud_draw_main` (34 words, all in the pitch ladder loop: global-alloc takes the sign and high product of `d % 72` (lives 12 and 21) ahead of the loop's `yv` and the `sc[k]` address giv, retail has those two in a0/a1 and the temporaries in a3/t0; the cx/cy order came out by itself once the stores were written plainly), `fx_spawn_shadow`,
`brief_terrain_draw`, `acsel_draw_gauges`,
`sndtest_draw` (2 words: b's spill slot
below one of the min/max loop's dead `(use)` slots).
