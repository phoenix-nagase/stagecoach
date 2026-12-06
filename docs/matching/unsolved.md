# Unsolved: blockers no source form has reversed

Recurring differences that the notes describe but that no C form has yet
reproduced, by the pass that owns them, with the functions that show them.
Every function here except those under [Matched only with a stand-in](#stand-ins)
was still assembly when this list was made. Numbers are
from when each was last tried. This is the list for a stronger model or a new
idea.

## <a id="cse"></a>cse

- (`boot_init_prims` is solved in all six releases: the base pointer is
  written first and the cursor copied from it, and the cursor has to be the
  later-used of the two, see [cse.md](cse.md#base-and-cursor). What gave the
  cursor its later use in the original is not known: the C has a dead
  `sp = 0;` at the end of the loop body.)
- (`setIntr` is solved: its environment is one struct variable, see
  [cse.md](cse.md#related-values).)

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
- `hud_init_prims`: an empty `__asm__("");` after a call (what it stands
  for, why the sibling `hud_init_radar` needs none and what was tried:
  [sched.md](sched.md#barrier)). Open: a natural statement in the first block
  whose insn depends on the call, is not raised and emits no instruction.
- `flt_update`, 0x21 block: `register int v __asm__("$2")` and a `volatile`
  re-read. Found so far: (1) the re-read of `flt_stage_model_y_ofs` after
  the vertex stores, and the `map_objs` load staying below them, come out
  with no `volatile` when the global is read as an array element
  ([alias.md](alias.md#array-of-one): an in-struct value is forgotten at any
  store through a pointer); the 0x19 block then re-reads it inside its loop
  where retail keeps the first value, so that block would hold it in a local,
  and `flt_main` stores to it twice. Not applied: it changes the global's
  type for both units. (2) `v` has to be unraised (set twice) and still
  local-alloc's (one block, one death: retail gives it `v0` ahead of the byte
  load's temporary). One function-scope `v` for the 0x21 and 0x19 blocks
  gives retail's instruction order in both with no two-step set, but it is a
  global pseudo: `a1`, and a `move` for the chained stores' short temporary.
  A second set by the re-read (`v = G; ...; v = G;`) is two deaths, global
  again. Twelve orders of the four statements before the stores leave the
  2 words (the unraised `c = a + 8` fills the byte load's delay) or move the
  byte load above the flag store.
- `title_init_slots`: one dead store as `*(volatile int *)&D_800B8008 = ...`.
- `hud_msg_post`, `acsel_frame`, `mnv_rise_turn`: an empty `do { } while (0);`
  after a store; `mnv_rise_turn` also matches with `-fno-schedule-insns` and no
  `do`, so the original form there is unknown.
- `ai_follow_obj` (dat00/38640): two `do { ... } while (0)` around uses of
  the state index `i` (`int i = 0;`, never changed). Without them `i` and the
  object index `n` swap `s5`/`s6` (13 words): `i` is set once to a constant,
  so global-alloc doubles its life (priority 164 against `n`'s 300); with an
  undoubled life it would rank first. Open: what made the original's `i` not
  a constant (a parameter, or a second set).
  `ai_scripted_step` (dat00/ai_air) has the same `i` (13 refs, needs 14;
  a `do { } while (0)` around one `a[i] = 4` store). It and
  `ai_evasive_step` also keep a `goto` from a case of the threat switch
  into the body of the state check after it: retail's branch lands past
  the `a[i] == 3` (or `== 6`) test, and since `i` sits in a register (not
  folded to 0) a `break` reaches that test and nothing threads it.
- `brief_text_frame` (dat00/70DCC): a `do { } while (0)` around the confirm
  arm doubles the weight of `v` (`v = brief_text_state; if (v == 1)`), which
  then takes `a0` before the first test's load; without it the two swap
  `a0`/`a1` (5 words). Reading `brief_text_state` again, or storing `1`,
  is worse.

- Tried and kept in a pass over the tags, with what the natural form gave:
  `hud_draw_lock_marks` (`lock[flag != 0]` or a conditional between the
  fields: the flag load below the table load and the branch inverted, 8 bytes
  longer); `hud_update_targets` (member stores for the node let the
  `hud_seek_tone` store sink; `D_800BC790[hud_target]` gives an 8-byte larger
  frame; the argument read in the call leaves the fifth argument's store
  out of the delay slot; a separate cursor for the marker loop is 2 words
  shorter); `hud_draw_gauges` (member stores let the `hud_ot` and tag loads,
  or the `hud_data` load, rise above them); `hud_fill_readout` (`c` set as a
  statement before the store is computed before `i * 12`);
  `keycfg_calib_update` (`menu_tile_prims[disp_buf] + menu_tile_count` and
  `menu_font = 1` in any order: the `menu_font` store is scheduled above
  the tile address); `keycfg_load_record` (a `do`/`while` reduces the
  record pointer to a separate one at +776 and compares unsigned; a `for`
  with a counter keeps the counter); `dma_execute` (`*dpcr |= 1 << (ch * 4 +
  3)` computes the channel address before the bit); `title_top_update` (no
  `do { } while (0)`: the link mask constants rise above the last vertex
  stores and `x0` moves from `a0` to `a2`); `ai_evade` (without the unused
  `tgt_records + tgt` the inlined helpers compute the address after the
  `k` test); `plr_m21_accomplished` (the stop block as an `else if` arm, or
  tested first, is one or two words off).

## <a id="leads-only"></a>Parked with leads but no recorded blocker

Still assembly, with a lead but no record of what is left:
`snd_pan_1c_at`, `font_put_char_alt` (check the
tag/colour order of its text-sprite siblings first), `hud_draw_number` (needs `hud_draw_small_text` made
`inline` in its unit), `hud_draw_main` (34 words, all in the pitch ladder loop: global-alloc takes the sign and high product of `d % 72` (lives 12 and 21) ahead of the loop's `yv` and the `sc[k]` address giv, retail has those two in a0/a1 and the temporaries in a3/t0; the cx/cy order came out by itself once the stores were written plainly), `fx_spawn_shadow`,
`brief_terrain_draw`, `acsel_draw_gauges`,
`sndtest_draw` (2 words: b's spill slot
below one of the min/max loop's dead `(use)` slots).
