# jump, cross-jumping and delay slots

Three passes shape control flow after the front end: jump (jump1 before cse,
another after cse), jump2 after reload, whose *cross-jumping* merges identical
tails, and reorg, which fills branch delay slots. The compiler fills delay
slots, not the assembler: `cc1` brackets each branch it filled with `.set
noreorder`, and the assembler only adds a `nop` after the ones left bare
(`docs/toolchain.md`). `tools/ccasm.sh` prints those as `nop # unfilled`. So a
`nop` where retail has an instruction, or the reverse, is a source clue.

`tools/asmdiff.py` does not compare branch targets (it prints `T`): a 0-line
asmdiff can still differ by one word in `trycc.py`. A `beq` one word further
than the build's means retail's reorg stole the target's first insn into the
delay slot (`hud_update_alerts`: folding the `x == 6 || ...` tests and a
following `(g & 0x100)` test into one condition with one `v = MAX` arm gave it).

## <a id="int-return"></a>An empty delay slot before the exit: the function returns `int`

**Seen.** `beq ..., exit; nop; li v0, K` right before the epilogue, where a
`void` draft puts the `li` in the slot; a `nop` on a loop's closing branch; a
`nop` in the delay slot of a switch range check's `beqz` with the `sll` after
it; `move v0,zero` on an early exit of a function the header says is `void`.

**Why.** A function declared `int` (or with no type) keeps `$v0` live to its
exit even on a path with no `return`, so reorg will not fill a branch's slot
from the fall-through, or from a loop top, with an insn that sets `$v0`.

**Change it.** Declare the function `int` with no `return` on that path
(`return;` in a branch is fine); callers that ignore the result compile the
same. Fix the prototype and any drafts that use it. The reverse, retail
filling a slot with a `$v0` setter that a draft leaves empty, is a draft
wrongly declared `int`. In an `int` function `return 0` in an early exit fills
the slot with `move v0,zero`. An `int` function whose `default:` returns 1
explains a stray `li v0,1` in the slot of the last case compare. The slot is
not always empty: in the last block reorg skips the `li v0,-1` and takes the
next insn it can (`beqz v0,exit; li v1,1; li v0,-1; sw v0,..; sb v1,..` where
a `void` draft has `li v0,-1` in the slot and `li v1,1` before its `sb`,
`sup_choice_frame`, draft).

**Examples.** `keycfg_response_update` (dat00/keycfg), `title_ending_update` (dat00/title_screens), `debrief_draw_amount` (dat00/70DCC),
`SpuIsTransferCompleted` (dat00/libcd), `main` (dat00/47220, its exit test), `snd_set_volume` (dat00/497F0),
`sys_load_pack` (dat00/536B0), `ai_pick_attack_state` (dat00/ai_air), `menu_box_step` (dat00/menu_widgets), `wpn_spawn_missile` (dat00/19078),
`acsel_frame` (dat00/70DCC), `dbg_win_pick` (dat00/4BCA0), `plr_crash` (dat00/plr_flight), `dbg_menu_update` (dat00/debug_menu),
`obj_draw_lines` (dat00/flt_main), `disp_init_slots` (dat00/disp_slots_init), `font_print` (dat00/497F0), `win_update` (dat00/menu_widgets),
`keycfg_custom_enter` (dat00/keycfg), `death_pick_fall` (dat00/ai_air).

## <a id="what-moves"></a>What can go into a delay slot

**Why.** An instruction from before the branch, or one after the point where
both paths meet, can go in the slot. From one path only, a register operation
or a constant load can, if the other path does not read its result; a store or
a load from memory does not (a load seen in a slot came from before the
branch). `la` and a store to a non-small symbol are two instructions and never
go in a slot, which is why a `jal` after `la a0, X` keeps its `nop`. A
volatile store is never put in a delay slot: retail's `jal; nop` after `sw
zero,flag`, where a plain store does go into the slot. So a store retail has
in a `jal` delay slot is not volatile: write it through a plain pointer (`*(u8
*)p = d3`, not through `volatile u8 *`). `fill_simple_delay_slots` only takes
a slot insn from before a conditional branch, and `mark_target_live_regs`
keeps a counter live at the loop's increment block.

**Change it.** A poll flag set by a callback (`while (menu_load_done == 0)`,
the global declared `volatile int`) took its clear before the call as a
volatile store too.

A volatile *read* also stops reorg looking further down a thread: any
volatile reference among the skipped insns counts as a conflict, so an insn
after it is neither taken into a branch slot nor merged with the copy already
there. `dma_execute`'s two arms each compute `1 << ch`; retail has one copy in
the `bne` slot and none in either arm. With the DICR byte read through
`volatile u8 *` the then-arm kept its own `sllv` (one extra word, shifted
tail); through a plain `unsigned char *` both copies went.

*Earlier belief:* maspsx refuses to move a volatile store into a `jal` slot.
The slot is filled by the compiler's reorg, which does the refusing.

**Examples.** `viewer_load` (dat00/62720), `loadscr_init_prims` (dat00/536B0), `_exeque` (`gpu_env_drawsync_pending`
clear), `tgt_rank_candidate` (dat00/ai_air).

## <a id="slot-source"></a>A delay-slot instruction names a source position

**Seen.** The slot of a branch or call holds an instruction the build puts
elsewhere.

**Why.** reorg takes the slot insn from just before the branch or, for a
copy, from the first insn of the target. A delay slot holding a copy of the
target's first instruction is reorg's fill from the target.

**Change it.**
- A copy in a branch delay slot is the first statement of the target:
  `move s2,s0` in the slot came from `q = &p->f24;` at the top of the else arm.
  A copy of a just-loaded value in the slot of the `beqz` that skips an
  if-body is an else arm holding only that copy: `k = w[1]; v = w[0]; if (k <
  v) { ... c = v - 1; ... c = v; } else c = k;` (`sndtest_draw`); with `c =
  w[1]` before the test the load goes straight into `c` and the slot stays
  empty.
- A `j` whose slot holds the first store of the join, and whose target is
  the store after it, is a jump to the join that reorg filled from its target
  and advanced, not a `goto` past a store written in that arm: `if (a1 == 0)
  y = A; else if (a1 == 1) y = B; else y = C; d->x0 = vx; d->y0 = y;` gave
  retail's `lh v0; j L_y; sh x0` in the middle arm, which a draft had written
  as `d->x0 = vx; goto L_y;` (`menu_box_band`).
- A delay-slot instruction from before a call is source order: `p->fEC = 0x11`
  in the first call's slot is written before the call (`death_blast_column`); `sll
  s1,s2,7` in the `rand` slot means `span = n << 7` precedes it
  (`death_blast_spread`).
- Computing a value before the test that guards its use lets it fill the slot
  (`filetab_entry`). `t = 0xA0 >> D_800B8398; cc = f; if (cc) f = cc - 1; else
  f = t;` gives the `srav` in the `beqz` slot and the `li` in the previous
  branch's slot, with the two stores kept apart (the expression inside the
  else arm is merged into one store). A branch with an `sll` in its slot, `lw; j; nop`
  in one arm and a bare `lw` in the other is two arms written in full (`if (c)
  { x += A[idx].x; y += A[idx].y; } else { ...B... }`): cross-jumping merges
  the tails, reorg takes the `sll` from the target arm (which only this branch
  reaches) and deletes the fall-through's copy; the `j` slot stays empty
  because the join then starts at the load's delay. An index variable set
  before the choice gives the same size with other registers
  (`keycfg_draw_label`).
- The last store before a branch in the source is the one in its slot (`f14C`
  after `fEC`, not before), and with it the actor-field loads stayed in
  retail's order (`ai_fly_to_obj`).
- A store in a branch delay slot is executed on both paths: it is
  unconditional and precedes the test (`p->w30 = f54 + 0x2000` in the slot of
  `if (idx < 4)`, `wpn_spawn_missile`; `p->w = 0` stored before the state test, not
  in one arm, `menu_box_step`).
- A result set late: the `ret = 1;` the compiler put into two slots matched
  once written after the last call in the arm (`... = -1; ret = 1;`)
  (`mnv_fire_missile`).
- A delay slot holding a load whose result is used at once, or an `slt` feeding
  a `bgez`, usually means the value is a separate local: read the slot before
  changing the control flow.
- `found = 1;` placed after both loop tests rather than inside the inner loop
  fixed the one `nop` left in the inner loop's slot (`brief_info_frame`).
- `if (f()) r = 0; else r = g();` puts `r = 0` in the `bnez` slot where `r =
  0; if (!f()) r = g();` sets it before the call (`ai_pick_attack_state`).

*Earlier belief:* a delay slot holding a copy of the target's first
instruction is the assembler's fill and no source clue. The assembler fills
nothing ([assembler.md](assembler.md#delay-slots)); reorg took it from the
target.

- An argument move (`move a2,s8`) in the slot of a branch that precedes the
  call's join, with the first argument in the `jal` slot, is not argument
  setup: it is a variable set at the end of both arms of the `if`/`else` in
  front (`if (c) { ...; if (off) continue; cy = y; } else { cx = x; cy = y;
  }`). Two sets keep cse, loop.c and combine from folding the copy, the copies
  cross-jump to one at the join, and reorg lifts it into the next branch's
  slot. A single `cy = y;` after the join is propagated by cse through the
  skipped `if` body and the build then has `a0` in the branch slot and `a2`
  in the `jal` slot (`loadscr_load`, dat00/536B0). A temporary for the
  first argument cannot reverse that order: loop.c substitutes a single-use
  invariant into its use in a loop with a call, and combine folds it
  otherwise.
- `li s5,K` in the slot of the branch inside `if (c) s = A; else s = B;`
  is the statement after the `if`/`else` (reorg copies the join's first insn
  and deletes the redundant one); written before the `if` it gives the same
  bytes but a longer life for that variable (`loadscr_load`: 8 insns, which
  swapped two saved registers).

**Examples.** `death_blast_column` (dat00/38640), `death_blast_spread` (dat00/38640), `ai_fly_to_obj` (dat00/38640),
`wpn_spawn_missile` (dat00/19078), `mnv_fire_missile` (dat00/38640).

An insn both arms of an `if` start with ends up once, in the delay slot of the
branch: reorg takes it from the target and deletes the fall-through copy as
redundant. So `beqz; addiu v1,a3,0x1F` followed by two one-insn arms and one
run of stores is the same macro expanded in both arms (`SETUV(p, u, v, 0x1F,
0x3F)` against `0x1F, 0x1F`), with cross-jumping merging the stores. The
sums are then block-local and take `v0`/`v1` before the cross-block `u`, `v`
are placed, which a `u1 = u + 0x1F` in front of the `if` cannot give
(`rank_grid_init_prims`). The same deletion puts the `lui` of a constant that opens
a join block into the slot of the branch around the previous arm, with its
`ori` after the label (`rec_sorties_draw_bar`).

## <a id="two-constants"></a>Two constants for one variable: `if/else`, not a default

**Seen.** `bnez v0, L; li a0, A` with `li a0, B` on the fall-through; or the
default constant scheduled above the loads of the condition.

**Why.** `s4 = A; if (c) s4 = B;` puts a multiply-set constant with no
consumer at the top of the block, above the loads of `c`, conflicting with
their registers. `if (c) s4 = B; else s4 = A;` is turned by jump into a set
just before the branch and keeps retail's order; it also shortens the
variable's life, which moves it in `rank`. But where an arm is a single `r =
K` `if/else` at the innermost level, jump turns it into `r = K2; if (c) goto;
r = K1`, `r` is then live across the test and cannot share its register.

**Change it.** Use `if (c) x = B; else x = A;`. For the innermost single-`r =
K` case, write the selection so no arm is that: `if (a == 0 || (b && c)) r =
2; else r = 1;` matched where the nested form did not. Storing the constant in
each arm (`if (c) G = -0x3C0; else G = 0x780;`) puts it in the register of the
compare it follows (`slt v0; bnez; li v0,..; li v0,..; sw v0`); a local or a
ternary stored once takes a fresh register. `if (c) buf[0] = '-'; else buf[0]
= ' ';` gives the cross-jumped `li v0` pair before the store, where a `char c`
variable took `v1`. `p = B; if (c) p = A;` schedules `la B` above the compare;
retail's `slti; la B; beqz; la A` came from a copy through a second variable in
the then-arm (`q = A; p = q;`). `if (c) s = X; else s = f();` stops the
constant `li` being hoisted to the top; `s = X; if (c) s = f();` hoists it.
Two arms ending in the same store merge only if the differing value is
assigned before the test (`lim = -3;` / `lim = 3;`).
The same holds for a computed default: `u = D - 0x40; if (D == B - 1) u = B - 0x42;`
kept `u` live across the compare's temporary and shifted `D`, `B` and `u` one
register up; `if (D == B - 1) u = B - 0x42; else u = D - 0x40;` gave retail's
`bne; addiu v0,v1,-64 (slot); addiu v0,a0,-66` (`acsel_draw`). For two
constants stored to one field (`s2[14]`), the if/else of local sets became the
default form again; the store in each arm matched and, being a real join,
also stopped cse from folding a later `q + 4` into `s2 + 52`
(`plr_land`, case 0).

The same constant in both arms is still an `if/else`. `if (c == 2) y = K;
else y = K;` leaves one `li` for `y` just before the branch, *behind* the
compare's load and constant in insn order, and when the same test follows
(`if (c == 2) f(9, .., y - 4); else f(4, .., y - 4);`) cse reuses the first
test's operands and jump drops the first branch. What is left is retail's
`li v1,2; lw v0,c; li s0,K; bne` (sched1 keeps the load off the branch, so
the set with the highest luid goes lowest, then the load, then the 2). `y =
K;` in front of the tests, or `y = K; if (c == 2) y = K;`, puts `y` first in
insn order and gives `li s0; lw; li 2` with the compare's registers swapped
(`keycfg_calib_update`, France and Germany: the other releases have two
different rows there).
`bnez v0, Ljoin; lui a0,K` with the long arm falling into `Ljoin` (no `j` at
its end) is the constant in the *then* arm: `if (y < MIN) lim = K; else {
long arm }`. reorg puts the `lui` in the slot of the `j Ljoin` after it and
then inverts the branch around that jump, taking the slot. The default form
(`lim = K; if (y >= MIN) { ... }`) leaves the `lui` to float in the block
above (it landed between a shift and its add and cost a load-delay `nop`),
and cse deletes a second `lim = K` inside the arm as redundant, emptying
that slot; the constant in the else arm leaves the slot empty and adds a `j`
(`plr_update_attitude`).

A chain of three such arms, each storing its own constant (`if (d < 4) p->clut
= 0x7A8A; else if (d < 8) p->clut = 0x7A89; else p->clut = 0x7A88;` under `if
(c1 && c2) ... else p->clut = 0x7A8F;`), gives `slti v0; bnez v0,store; li
v0,K1; bnez t4,store; li v0,K2; j store; li v0,K3`; one variable assigned in
the arms and stored once leaves `beqz; nop; j store; li` for the first arm,
and nesting the two outer tests adds four words (`sup_choice_frame`).

**Examples.** `loadscr_load` (dat00/536B0, still assembly), `mnv_match_player_alt` (dat00/38640), `sup_choice_frame` (dat00/70DCC), `sup_draw_aircraft` (dat00/70DCC),
`brief_menu_frame` (dat00/70DCC), `fmt_int_right` (dat00/6991C), `pad_set_act` (dat01/pad), `mnv_op8_step` (dat00/mnv_steps).

## <a id="cross-jump"></a>Cross-jumping merges identical tails and keeps the later copy

**Seen.** One copy of a call or of stores at a join where retail has it, or a
`j` into another arm's code; or a draft one word short because a tail merged
that retail kept, or the reverse.

**Why.** jump2 (after reload) merges identical tails and keeps the later copy.
Anything that differs only in an operand set before the branch is merged too:
two arms written out in full with one differing operand, `if (c) { f(A, x1);
... } else { f(B, x1); ... }`, leave `x = B; if (c) x = A;` in front (the
address just before the branch, a nop in the slot) and a label where the
merged tail starts, which keeps later no-dependence insns (the `lui` of a split
constant) from floating above the calls. A single call with `c ? A : B` gives
neither. Because merging happens after sched1, a store written at the end of
both arms stays out of the join block during sched1. It also happens after
register allocation, so arms written in full count their operands twice:
`if (c) { r0 = 0x80; g0 = 0x80; b0 = 0; } else { r0 = 0; g0 = 0x80; b0 = 0; }`
gave the hoisted 0x80 three refs and retail's `t3` in a loop
(`keycfg_draw_label`), and one default arm reached from three places (a `goto`
here) instead of three copies took two refs off its index variable and
swapped two saved registers back.

**Change it.** When retail shows one shared tail, write the tail in full in
each arm (a macro, or the statements repeated) and let cross-jumping merge
them; a shared tail after the `if`, a flag, or a `goto` to one copy is not the
same (a `goto` shares all of it and comes out smaller).
- A `goto` into the body of a later `if` (or into another `case`, or to a
  label in front of the final `return`) can usually be replaced by the target
  statements written again in the jumping arm, ending in the same `break` or
  `return`: cross-jumping merged them back byte for byte in seven functions
  (`ai_loiter_at`, `mnv_op7`, `ai_approach_point`, `title_story_text_draw`,
  `title_screen_update`, `title_game_update`, `ai_attack_maneuvers`). Not when the tail holds
  a long macro body (`demo_draw`, not merged).
  Seven more in a second pass (`msel_choice_input`, `menu_box_step`,
  `hud_draw_markers`, `plr_orbit_view`, `brief_map_draw`, `plr_m21_accomplished`,
  `menu_init`). Not merged: a copy whose operand cse turns into a
  constant (`snd = 1; ... f(snd, ...)` in the copy became `li a0,1`,
  `title_game_update`) and a long call block (`debrief_tally_log`). A goto
  from one arm to the other arm's store of a constant can be one variable
  holding the constant in both: `if (dir < 0) { dir = -1; RAMP(dir) } else
  { dir = 1; RAMP(dir) }`, the unit's ramp macro in each arm with `dir`
  itself set first; cse folds `c - dir` to `c + 1` and cross-jumping merges
  the two `rate = dir` stores, where a literal `-1` / `1` in each store is
  not merged (`mnv_yaw_by`). When
  the copies merge but registers swap, count the references the copies add:
  a variable set in each copied tail (`arg = 0` in a `NEXT_STATE` macro,
  `return s2`) can rise above a neighbour in global-alloc (`save_menu_run`,
  kept as gotos; in `ai_run_op` each copy written as `if (s2 != 0) { ... }
  break;`, to the function's one `return s2;`, has no such reference and
  matched); two variables left at equal priority
  fall back on pseudo order, so swapping their declarations
  (`short b, a, c;`) settled it in `brief_map_draw`, whose three locals
  turned out to be a `setXYWH` ([local-alloc.md](local-alloc.md#order)).
- Thirteen `goto next;` and `goto chk;` from the cases of a state switch to
  one `next: f(self); break;` tail: each case's exits written as one
  condition holding the call, `if (t == 0 || !alive(f) || (f == 0 &&
  rank(self) != 1)) f(self); break;`, merged back byte for byte; the `goto
  dec;` over the checks in front of the switch became those checks nested in
  `if (!(flags & 1))`, the second an `else if` (`ai_fighter_step`).
- Which copy cross-jumping keeps follows the arm order: in `menu_init`
  the two `menu_init_async()` / `menu_init_sync()` arms landed in retail's
  shared blocks only with the inner test written `if (x >= 0)
  menu_init_sync(); else menu_init_async();`, the call retail keeps elsewhere
  in the later (else) arm.
- Values local to each copied arm are block-local pseudos, so local-alloc ties
  each dying input to its output (`ori v1,v1,0x25; ori a0,a0,0x25`) and sched2
  can group the `ori`s before the stores; the same tail after a join, with the
  values in variables that cross it, gives `ori v0,a1,0x25` interleaved with the
  stores. A join whose first insns are a shift and a store that only one arm
  could have computed (`sll v1,v1,16; sw v0,-20(a1)` after an arm ending
  `addiu v1,v1,3`) is such a merged tail (`hud_draw_main`, still parked: the
  ladder's two bracket arms written out in full, 34 to 12 words).
- A `goto` to a label in front of the `return` that follows a `switch` is
  `break`: `goto ret; ... } ret: return 1;` and `break; ... } return 1;` are
  the same, while `return 1;` in the case sets `v0` in that block and moves
  the case's last constant to `v1` (`title_game_update`).
- `if (a) goto fail; if (b) goto ok; fail: ...; return -1; ok: return 0;` is
  `if (a || !b) { ...; return -1; } return 0;` (`get_alarm`), and `if (c)
  goto fail; body; goto out; fail: r = 1; out: return r;` is `if (!c) { body
  } else r = 1; return r;` (`brief_path_step`); `return 1` at the test instead
  moves the fail block (see [return-block](#return-block)).
- A `goto done` out of a loop past `if (i < N) ...;` when the jump is taken
  because `i >= N` is `break`: -fthread-jumps skips the retest
  (`CD_newmedia`); likewise `if (g) { ...; if (g != 0) goto L; } path; L:` for
  a global `g` is `if (g) { ... } if (g == 0) { path }` (`acsel_draw`).
- `if (a == 0) { if (g != 0) goto L; ...; } if (g != 0) { L: ... }` is the same
  as `if (a == 0 && g == 0) { ... } if (g != 0) { ... }` for a global `g`:
  -fthread-jumps threads the second test (`viewer_list_update`).
- Calls: `if (c) f(A, x, y); else f(B, x, y);` gave retail's `and; la a0,B;
  beqz; nop; la a0,A`, where a ternary or an `if`/`else` on a variable has jump1
  put the address before the condition (`pause_draw_toggle`); `if (...) f(0x26,
  ...); else if (...) f(0x2C, ...); else f(0x2D, ...)` for `li a0,K` in each
  arm before a jump to one call (a variable took `a1` and a `move`); two calls
  that differ in one argument avoid the store-flag form a `?:` argument gives
  (`msel_map_frame`); `if (c == 0) f(x, 0, h); else f(x, 0, 0);` gives two `move
  a1, zero` where `f(x, 0, c ? 0 : h)` gives `sltiu; negu; and`; `if (i == 0) b =
  f(&p[0]); else b = f(&p[2]);`. Identical call tails in different arms are
  merged, so write each arm's call separately with its own constants
  (`ai_lift_off_step`). When retail shows one call reached from two arms, write
  the call with its argument setup in each arm (a macro); written once after
  the `if` it gives a different block order (`debrief_draw_count`).
- The same initialiser in both arms (`s4 = 0;` at the top of the then and else
  blocks) changed the allocation priority where one statement before the `if`
  did not.
- Stores: `if (c) { A = B = C = 1; } else { A = B = C = 2; }` shows the two
  constants loaded in the arms and one copy of the stores after the join
  (`demo_init_light`, `rec_open`); stores written once after the `if` put
  the value in another register. `tp[6] = 0` at the end of both arms kept the
  store ahead of `addiu i` in the join (`title_draw_mission_pic`). `if (c) { v = A; s->f
  = v; } else { v = B; s->f = v; } s->g = v;` keeps one store per arm and one at
  the join. A store at the head of a join, before the next call's argument
  setup, is the same store written in both arms. Two branches storing
  different constants to one place cross-jump to a single store when each
  writes the constant into a local first (`int t = -1; ... x = t;`). A
  block-local `void *ptr = X; <last stores>; keycfg_rows = ptr;` per arm made a
  shared `sw` tail merge (`keycfg_select_pad`, 63 words from 87).
- Switch cases: when two cases end in the same statements, write the tail out
  in full in both; when cases end in the same `if (--x < 0) {...} return 0;`,
  retail's shared tail comes from `break` in each case and one `return 0`
  after the switch; cases that `break` to one `return 0;` cross-jump the shared
  `jal; nop; move v0,zero` tail (`ai_engage`). Two cases that end in `f(arg);
  n++; return r;` match when each writes its own copy: cross-jumping merges them
  after the argument move has gone into the earlier branch's slot, where a
  `goto` keeps the move after the label (`save_menu_run`).
- Fail blocks: retail's `j` into a shared `D_820C = 8; ...` tail with `li v0,8`
  in the slot came from separate copies of the block plus `return`, not a
  `goto`. `beqz L; nop; j L; sw` at the end of each arm means cross-jumping did
  *not* merge that arm with a twin: if yours merged, the twins differ in retail
  (a comparison with the loads in the other order, `if (o[k] > R)` against `if
  (R < o[k])`). A tail that is partly shared (retail loads `lw v1,0x128; ori
  v0,..0xF` before a `j` into the other arm's code) is the tail in full in both
  arms. The order of the two arms of an inner `if` decides which tail is kept
  (`plr_steer_3axis`).
- A macro is one expression: written as `if`/`else` with temporaries, the same
  logic lets cross-jumping merge a final `or` and comes out one word short
  (`GetTPage`, `SetDrawTPage`; [frontend.md](frontend.md#inline)).
- Twin arms that retail keeps apart although they are identical (`srl; andi;
  beq ret; <step in the slot>; j L; nop` twice, the build one copy and a `j`
  into it): each arm ended in its own copy of the statements at the join
  (`idx++; cnt++; continue;` in every arm of a `while`, the last arm falling
  out of the body). jump2 first merges each arm's tail with the copy in front
  of the join label and makes a new label for it; jumps to a label made
  during the pass are not in its jump chain, so the two arms, now identical,
  are never compared with each other. A shared `idx++` after an if/else-if
  chain leaves both arms jumping to the old join label, and they merge. The
  marks in retail: the step the `j` would have taken from its target sits in
  the `beq` slot above it (stolen from the `j`, whose own slot is left a
  `nop`), and the load delays of the loop test are unfilled although
  increments stand right above them, because a label stood between them at
  sched1 time (`debrief_draw_marks`).
- Ending the cse path: two calls that cross-jumping merges back into one end
  cse's path at the join ([cse.md](cse.md#extended-block)).
- `move v0,zero` in a load-delay slot at the end of a function means sched1
  hoisted the return value above the last statement; putting that statement
  into each arm of the preceding `if`/`else` (cross-jumped back into one tail)
  keeps `return 0` in its own block (`mnv_turn_by`).

**Examples.** `dbg_info_stats` (dat00/debug_menu), `filetab_read` (dat01/cd_loader), `pause_draw_toggle` (dat00/flt_main),
`debrief_draw_count` (dat00/70DCC), `title_draw_mission_pic` (dat00/5AF00), `ai_engage` (dat00/38640), `demo_init_light` (dat00/536B0).

## <a id="keep-apart"></a>Keeping two identical tails apart

**Seen.** Retail has `j epilogue; move v0,s3` followed by `move v0,s3`; the
build merged them.

**Why.** Two identical tails stay apart when a small return block sits between
them at jump2 time.

**Change it.** `if / else if / else { return K; }` with the single `return
r;` at the end. Wrapping the two tests before the last block in `do { } while
(0)` also keeps them apart (the loop notes stop the merge) but changes the
saved-register order. When a loop body's two copies end in the same call, put
the label on the first copy and `goto` it from the later one
([loop.md](loop.md#goto-loop)).

Two arms that look identical in retail also stay apart when the label they
both jump to was made by cross-jumping in the same pass: jump2 tries a jump
against the code falling into its label (one matching insn is enough) and
against the other jumps to that label only for labels that existed when the
pass began. `hud_banner_draw` (dat00/hud_msg): cases 0 and 3 keep their own `j =
age; if (j > 8) j = 8; c3 = j << 4;` because each arm of both cases ends in
`c2 = c3; c1 = c3; c0 = c3;` written out (the merged tail's label is new);
with those three stores once after case 3's `if`/`else` the label is the
source's join and the two clamps merged, 3 words short.

**Examples.** `save_load_slot` (dat00/70DCC).

## <a id="return-block"></a>Where a `return K` block goes

**Seen.** The `v0 = K` of a return in a branch's slot, hoisted above a test,
or in another block order than retail.

**Why.** jump1 moves a block `v0 = K; goto return_label` to just before the
return label when nothing falls through to that label (the last statement is
itself a `return`). `if (A && B) return x; return -1;` lets jump1 hoist `v0 =
-1` above the first test (and its load then avoids `v0`). After cse, the jump
pass turns `if (c) goto L; v0 = -1; goto ret; L: v0 = i;` into `v0 = i; if (c)
goto ret; v0 = -1;` unless the fall-through block is a label; sched1 then lifts
`v0 = i` into a load's slot and the tested value takes `v1`.

**Change it.**
- One result variable assigned in an if / else-if / else chain and a single
  `return r;` gave retail's `bnez ..., epilogue` with `lui v0,K` in the slot
  (`vec_distance`).
- Nested `if (A) { if (B) return x; return -1; } return -1;` hoists `v0 = -1`
  only inside the inner block, retail's form (`cdq_get_stream_index`).
- Make the `-1` block a branch target: `if (i >= 0) { ... if (c) return i; }
  return -1;`, the early `i < 0` test jumping to that block, gave `bnez v0,ret;
  move v0,a0` (`tgt_tailer`). Returning a re-read field does not help: cse
  replaces it by the register before that jump pass.
- An early `if (d == 0) return 2;` with the plain `return 1; return 2;` tail
  gave `beqz; li v0,1; li v0,2` and kept an argument copy that a nested form
  lost (`menu_print_nth_char`). `if (a >= 0x50) return 0;` followed by the body at
  top level has retail's `bnez ..; li v1,160; j ..; move v0,zero`; the nested
  `if (a < 0x50) { .. return 1; } return 0;` branches the other way
  (`ai_fire_mounted_gun`, parked).
- A bounded lookup written `if (i < n) return table[i]; return fallback;`
  puts the lookup on the fall-through; inverting it to `if (i >= n) return
  fallback; return table[i];` matched two functions three words out. If a
  draft differs by one word and it is a branch, the condition is probably
  written the wrong way round.
- `if (cond) goto fail; ... fail: return K;` reproduces a layout with the body
  placed last (`map_tile_height`). `goto out; fail: ret = 1; out: return ret;`
  gives `li s2,1; move v0,s2` before the epilogue and `j; move v0,s2` elsewhere
  (`brief_path_step`).
- A case that skips the shared `move v0,zero` returns what its compare slot
  loaded: retail's `beq v1,2,L; li v0,1` with case 2 ending in `j epilogue`
  past `move v0,zero` is `return 1;`. `return 0;` in each case gives a `move
  v0,zero; j` per case.

**Examples.** `vec_distance` (dat00/flt_main), `cdq_get_stream_index` (main/cd_queue), `tgt_tailer` (dat00/tgt),
`menu_print_nth_char` (dat00/menu_widgets), `map_tile_height` (dat00/flt_main), `brief_path_step` (dat00/70DCC).

## <a id="else-break"></a>A then-block moved below its else-chain: jump's "if (foo) bar; else break" swap

**Seen.** Retail keeps `bne ..., L1; <then>; j join; L1: <else ...; j X>; join:`
and the build has the then-block after the else block, entered by the inverted
branch (often 8 bytes shorter). Or a loop's `bnez v0, latch; <return 0>; latch:
idx++; j top` comes out as `beqz v0, ret0; idx++; j top; ret0: move v0,zero`.

**Why.** jump.c swaps `condjump L1; range1; jump L2; L1: range2; jump X;
L2:` into `invert condjump; range2; jump X; range1; L2:` when range1 and range2
hold no label, range2 ends in an unconditional jump, and the label after it is
range1's target. A loop's `if (f() == 0) return 0; idx++; }` with nothing after
the loop qualifies (range1 is `v0 = 0; jump return_label`, the return label
follows the latch's `j top`).

**Change it.** Put something between range2's jump and the label: in
`debrief_replay` `if (i > q) break;` in the body with `return 1;` after the
loop, in place of `if (i > q) return 1;`, kept the return-0 block inline (reorg
then steals `li v0,1` into the break's slot and deletes that block, so nothing
of it shows).

A goto into a shared tail (`goto snd1;` to a later arm's `snd_play(snd,
..); return 1;`) is often an if/else-if chain whose arms set the tail's
argument and fall into one call after it (`if (a) { if (c == 0) st = 2; else
{ ...; break; } } else if (b) { ...; snd = 2; } else return 1;
snd_play(snd, ..);`, `title_game_update`); written with the inverted test
(`if (c != 0) { ...; break; } st = 2;`) the swap above moves the `st = 2` arm
below the chain. A goto that leaves an `if` body to skip the next `if` is that
next `if` with its own test in front: `if (cnt != 0 && --cnt == 0 && ...)`
compiles to the code of the goto (`hud_update_targets`).

When retail keeps a then-arm above an else-chain whose arms all jump to one
shared tail, suspect that the source repeated the tail in every arm. In
`debrief_replay` the loop body ended `if (f(idx) == 0) return 0; cnt++; idx++;`
and the `0x60` and `0x61/0x62` arms each held their own copy followed by
`continue`. The else-if then leaves a label inside range2 (the swap tests
`next_label(label1)` against range1's target, so it does not fire), and
cross-jumping, which runs after reload when the swap is off, merges the three
copies into the one retail shows: the arms become bare branches to the tail.
The copies exist at flow time, so each `idx++` carries its own giv increments
and call argument: that is also what ranked the registers
([global-alloc.md](global-alloc.md#more-refs)) and placed the latch's stack
increment. A draft with `goto next` from the arms had the same instructions
4 words short, with the saved registers permuted (221 words).

A loop note also keeps two labels apart: `else do { call: ...; } while (0);`
leaves `NOTE_INSN_LOOP_BEG` between the else label and `call:`, so
`mark_jump_label` does not merge them and the swap's label test fails. It
stopped the swap in the same function (measured) but was not retail's form.

**Examples.** `debrief_replay` (dat00/70DCC).

## <a id="store-flag"></a>Store-flag: `slt` into the result, or branches

**Why.** jump turns `if (x) return 1; return 0;` shapes into a store-flag
(`slt`, `sltu`) when it can; it cannot when the condition reads the
destination.

**Change it.** `if (p[6] > 0) return 1; return 0;` became `slt`; retail's
`bgtz v0; li v0,1; move v0,zero` was a result variable holding the loaded word:
`r = p[6]; if (r > 0) r = 1; else r = 0; return r;` (`tgt_alive`). The
other way, `return (x & 4) != 0;` compiles to `srl/andi 1`, and retail's `andi
4; sltu v0,zero,v0` is `if (x & 4) return 1; return 0;` (`ai_loiter_at`). `if
(a & 1 && b & 1) return 1; return 0;` is folded into `andi` as the result;
retail's `bnez; li v0,1` then `move v0,0` came from `if (a & 1) { if (b & 1)
goto one; } return 0; one: return 1;` (`_IsVSync`).

**Examples.** `tgt_alive` (dat00/tgt), `ai_loiter_at` (dat00/38640), `_IsVSync`.

## <a id="threading"></a>Jump threading and skip blocks

**Why.** jump threads a second test that the first already decides, and turns
a one-insn then-block into a skip block before cse.

**Change it.** When the clamped path reloads the value and tests it again
before falling into the second test, the source had two `if`s, `if (a < lim)
{...} if (lim < o) {...}`, not `else if`: jump threading then skips the second
test only on the path without a reload. `if (v < 0) t = -t; if (v < 0) v = -v;`
is merged by threading; `v = v >= 0 ? v : -v;` as the second statement keeps
two tests and places the mult between them (`mnv_turn_by`). Writing a max
with the loads in the arms, `if (T[b0] > T[b1]) v = T[b0]; else v = T[b1];`,
stops jump making it a skip block, and reorg then turns `beqz ELSE; ...; j JOIN`
into `bnez JOIN` with the then-arm in the slot (`mmdl_draw_dark_ft3`). `if
(spec.l) val = va_arg(ap, long); else val = va_arg(ap, int);` has identical
arms, merged late with the test deleted: a load that sched does not move past
the next load marks such a removed block boundary.

A second test of the same global that retail keeps (the first branch lands on
the second test's branch, just past its reload, with a `nop` in its own slot
because the loaded register is live there) had something between the two
`if`s when jump ran: threading walks back from both branches in step and gives
up on an insn that has no partner. A dead store to a variable that is used
elsewhere does it and leaves no code (`s = 0;` before `if (keycfg_custom_edit == 0)`
in `keycfg_draw_label`; a store to a never-used variable is deleted too early).
Without it the first branch goes straight to the else arm, which then has two
users and reorg cannot take its first insn for the slot.

**Examples.** `mnv_turn_by` (dat00/33634), `mmdl_draw_dark_ft3` (dat00/70DCC), `keycfg_draw_label` (dat00/keycfg).
