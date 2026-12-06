# global-alloc: values that live across blocks

A variable used in several basic blocks goes to the global allocator. Use this
file when two values are in each other's `t`/`s` registers across a loop or a
call. The numbers are in the dumps: `tools/ccdump.py cand.c -G 8 rank` prints
pseudo, refs, life, priority and register; `.lreg` (`cc1 -dl`) has the
"Register N used R times across L insns" lines; `tools/ccdump.py ... conflicts
N` shows where pseudo N lives, what it conflicts with and the register it
got; `.greg` (`cc1 -dg`) lists, per pseudo, the hard registers it conflicts
with and where each landed.

The method: find the two pseudos' lines, see which number can move, compute
the priority the change would give, and only then change the source.

## <a id="rank"></a>The rank: `floor_log2(refs) * refs / life`

**Seen.** Two cross-block values in each other's registers.

**Why.** Pseudos that live across blocks are allocated in descending
`floor_log2(refs) * refs / life`, each taking the first free register of
`v0 v1 a0..a3 t0..t7 t8 t9` (then `s0..`), with `s` registers first for a
pseudo that crosses a call. `refs` counts every set and use, weighted by loop
depth (1 outside, 2 in a loop, 3 in a nested loop). `life` is the number of
insns the pseudo is live across, after sched1: the insns where it is live,
not its span, so a value dead between two uses loses little by being shared
and gains a lot by being split off a long-lived one. Equal priorities go to
the lower pseudo number, the one created first. Block-local values were
placed before all of these ([local-alloc.md](local-alloc.md)).

A pseudo set once to a constant (`int k = 0;` that cse could not fold, a
hoisted literal) gets a `REG_EQUIV` note in local-alloc, which doubles its
life: the `.lreg` listing (and `ccdump rank`) shows twice the `.flow` number,
and its priority is half of what its span suggests. `refs` are counted at
flow, before combine and before cross-jumping: an insn combine folds away
afterwards still counts, and still keeps its operands live up to that point
for the conflicts; two arms that jump2 later merges into one tail count
twice.

**Change it.** Compare the numbers to see whether a swap needs one more
reference or a shorter life, then use [more-refs](#more-refs) or
[life](#life). When the ranks come out in the wrong order but the final
assembly has the same number of uses of each register, the retail source had
references that later passes delete (phony loops, dead reads): changing the
declaration order or moving assignments will not fix it. In `death_roll`
declaration order made no difference.

**Examples.** `mmdl_draw_f4` (dat00/70DCC), `hud_draw_gauges` (dat00/2A064), `save_menu_run` (dat00/menu_select).

## <a id="more-refs"></a>More references

**Change it.**
- A `for` header instead of a guarded `do` gives the counter one more
  reference ([loop.md](loop.md#for-ref)).
- An unsigned entry test keeps a counter reference: guarding the `do`-`while`
  with `if ((unsigned)i < n)` gave `i` 8 refs instead of 7 (6486, between two
  pointers at 7000 and 6363; `mmdl_draw_gt`).
- A use at a deeper nesting.
- Code the source repeats and cross-jumping merges after reload still counts
  once per copy: three copies of a loop tail `if (f(idx) == 0) return 0; cnt++;
  idx++;` gave the reduced giv `idx * 4` 32 refs for 20 (one increment per
  copy) and `idx` 37 for 19, which is retail's order giv, sy, sx, k, i, idx,
  value (`debrief_replay`). A register order that needs about ten more
  references on a counter and its givs, with all arms of an if-chain jumping
  to one tail, is this ([jump-reorg.md](jump-reorg.md#else-break)).
- A variable reused for a second value (its references add up, but so does
  its life).
- Splitting an expression into two statements: `dx = (a - b) * t >> 4;` into
  `dx = a - b; dx = dx * t >> 4;` adds a reference; `x = .. >> 11; x /= k;`,
  `a = (..) & 0xFFF; a >>= 8;` fixed register choice the same way.
- A phony loop ([phony-loop](#phony-loop)).
- Arms written out in full that cross-jumping merges: retail's `j L; li
  v0,0x800` / `beqz ..; li v0,-0x800` in front of one shared tail was `if (t >
  0x400) { q[0x11] = 0x800 - t; WRAP(q[0x12]); WRAP(q[0x13]); } else if (t <
  -0x400) { q[0x11] = -0x800 - t; WRAP(q[0x12]); WRAP(q[0x13]); }`. At flow
  the tail exists twice, so `q` had 61 refs, not 54, and took `s0` from `p`
  (62 refs, longer life). A draft that reproduced the merged shape by hand
  (`c = 0x800` / `c = -0x800`, then one copy) had retail's code in swapped
  registers (`plr_update_attitude`). The same sign for a value: `lw v0; addiu
  v0,v0,0x400` in place in each arm with the shared code after it is a
  block-local temporary in each arm, that is a macro expanded in both arms
  (`if (c) { INTERP(q[4] + 0x400); } else { INTERP(-q[4] + 0xC00); }`); one
  variable set in both arms and used after the join is global and takes the
  other register.
- Two globals stored in each arm with the arm's constant, then a variable set
  to it (`if (m == 0x19) { G1 = -0x1C0; G2 = -0x1C0; d = -0x1C0; } else {
  G1 = -0x12A; G2 = -0x12A; d = -0x12A; }`): the constant is a block temporary
  (`v0`) in each arm, cross-jumping shares the two `sw`, and `d` is a second
  register; with `d` assigned first cse stores the globals from `d`, and with
  one `e` variable stored after the join the stores sit below the next
  statement's address arithmetic. `d` (4 refs over 13) still ranked below the
  record pointer (7 over 19); a term combine folds to zero (`d * 4 + ((d << 1)
  & 1)`) gave it the fifth reference and retail's register (`flt_init_objects`, a
  stand-in: the original use is not known).
- The same in a loop: retail's `j L; ori v0,a0,0x3300` / `ori v0,a0,0x3A00`
  before one `or v0,v1,v0; sw v0,12(s0)` was the store written in each arm
  (`{ int uv = c2 | 0x3300; W(q, 0xC) = u | uv; }`), which gave the pointer
  giv two more (loop-weighted) refs and the saved register a variable with
  32 refs had taken; one `uv` variable stored after the join is global and
  shares `c2`'s register. Two `W(t7, 0xC) = cx | (... << 16)` written in both
  arms of `t5 < 0x38` added two refs to `cx` the same way (`hud_draw_main`).

## <a id="phony-loop"></a>`do { } while (0)` doubles the references inside it

**Seen.** A saved-register order that needs one variable to gain a few
references and nothing else.

**Why.** References inside loop notes count at a deeper loop depth, so every
reference inside a `do { } while (0)` counts twice, and two nested wrappers
count four times. The original sources use such macros. The converse: a goto
loop is not a loop to loop.c and its references count at depth 1.

**Change it.** Wrap exactly the statements whose variable must gain:
- `#define SETST(n) do { p->st[slot] = (n); } while (0)` took `slot` from 8
  refs (1121) to 12 (1682), past `e` (1428) (`mnv_bank_turn`).
- `#define NEXT_STATE(n) do { win_count = 0; save_menu_state = (n); arg = 0; }
  while (0)` in the two arms of case 9 gave `arg` 16 refs (1662 against
  1548). A macro that also held `menu_draw_confirm(mode)` raised `mode` as well
  and overshot (`save_menu_run`).
- Before wrapping, look for the references a later pass folds away; three
  wrappers of this kind turned out to be that:
  - `dx` (5 refs over 31, 3225) lost `s1` to `dy` (2 over 6, 3333). The
    source was `dx = (a[0] >> 11) - (b[0] >> 11); dx = -dx;`, as the siblings
    negate theirs (`dx = -m[0]`): two more references at flow, and combine
    folds the negation into the subtraction, leaving `b - a` with `a` loaded
    first. A separate `x0 = a[0] >> 11` gives the same instructions and one
    reference too few (`vec_angles_to`).
  - `buf` (6 over 12, 10000) lost `v1` to a walker giv (7 over 9, 15555).
    The statement after the loop was the difference of two addresses in the
    buffer, `(buf + h[0]) - (buf + h[3])`: two more references of `buf`,
    which combine cancels (`func_8006E7A0`).
  - A hex digit loop's pointer giv (11 refs over 17) lost `a0` to the value
    (18 over 25). The digit was stored in each of the three arms (`if (d <
    10) buf[i--] = d + '0'; else if (...) buf[i--] = d + 'a' - 10; else
    ...`), which cross-jumping merges into retail's one store: 17 refs at
    flow (`font_printf`).
- A position pointer (26 refs over 333, 3123) lost `s3` to the first loop's
  counter (8 over 76, 3157); the two coordinate differences of that loop
  inside one `do { dx = ...; dz = ...; } while (0)` count its two reads three
  times each (28 refs) and nothing in the wrapper can be hoisted. The same
  wrapper around a later test moved a `lui` out of it (`col_test_world`).
- `do { k = 0; } while (0); for (; k < 2; k++)` gave a counter the one ref it
  lacked against a giv (`menu_wipe_init`); `{ int four = 4; do { self->a[i] =
  four; } while (0); }` gave `i` 14 refs over 520 (`ai_scripted_step`).
- In `ai_follow_obj` the argument copy (3 over 100, 300) outranked the state
  index (6 over 732, 164); weighting the `p->st[i] = 0` store and `v = i + 1`
  gave 8 refs, 328. Weighting stores that cross-jumping shares between cases
  broke the shared tail and added 16-20 bytes: pick refs outside shared
  tails.
- `do { do { buf[i--] = ch; } while (0); } while (0);` gave a giv 17 refs over
  17 (40000) to pass a value at 28800 (`font_printf`).
- `i = 0` at the start of the body and the two updates in `do { } while (0)`
  put a goto-loop counter (4 refs over 48) between the vertex pointer (3200)
  and the vertex offset (3076): 7 refs over 44, 3181. No placement of `i = 0`
  did it with 4 refs (life 26 ties the offset, 25 ties the pointer and beats
  it on pseudo number). List the neighbours' priorities first and solve for
  refs and life; `ccdump rank` over a set of placements is cheap
  (`mmdl_draw_ft`).
- Code that cross-jumping merges still counts once per copy, since global-alloc
  runs before jump2. A loop's store pointer giv (37 refs over 117, 15811) lost
  `a1` to a sign temporary of 8 over 12 (20000) whose life sched1 fixes. Three
  identical arms `if (s == 0) R; else if (s == -18) R; else if (s == 18) R;`
  for retail's `s == 0 || s == -18 || s == 18` give the same code and 53 over
  137 (19343); `R` as a `do { } while (0)` macro of the four stores gave 65
  (28467) and the match (`hud_draw_main`).
- `do { x = y; } while (0);` on one copy doubles a local's refs;
  `do { G = vz; } while (0)` weights its refs into the band between two other
  priorities (`brief_path_frame`); wrapping the four stores that use `v` gave
  `v` its register (`brief_text_frame`).
- Going the other way, writing a bit-search loop as a goto loop (`again: if
  (!(x & (b = 1 << k))) { k--; if (k >= 0) goto again; }`) dropped its refs
  to depth 1 and swapped two s-register counters into retail's order (`.lreg`
  showed 24 against 23 refs).

- `out` (4 refs over 20, 4000) had to be allocated before the loop counter
  (22 over 216, 4074) with the giv copy written first; `do { *out = y; } while
  (0);` on its one store gave 5 refs over 19 (5263). A real `for (;;)` round
  the scan gave the same weight but hoisted the scan's `12` and `-1` out of
  the outer loop (`rec_log_layout`).

Check the wrapper captures no `break` or `continue`: `mnv_op9` matched
in the permuter with the limit computation wrapped, but its `break`s then left
the `do`, not the switch; replacing them with `return ret;` kept both the
weight and the meaning. A `do { } while (0)` can fix one pair and break
another (`obj_draw_all`), but the listing shows at once what it did.

- A value adjusted between calls, `y += 0x1C; f(buf, 0x50, y); g(); f(buf,
  0x9C, y); ...`, is one pseudo with the whole loop body's life, and sched1
  lifts its in-place add above the call before it (a pseudo that crosses calls
  does not depend on them). Passing `y + 0x1C` in each call instead gives cse's
  temporary set after that call: the add stays there and `y` ranks above the
  loop counter as in retail (`rec_times_frame`: 45 words to a match).

**Examples.** `mnv_bank_turn` (dat00/38640), `save_menu_run` (dat00/menu_select), `menu_wipe_init` (dat00/70DCC), `ai_scripted_step` (dat00/ai_air), `ai_follow_obj` (dat00/38640),
`mmdl_draw_ft` (dat00/70DCC), `mnv_op9` (dat00/38640), `map_draw_rows` (dat00/flt_main), `rec_log_layout` (dat00/menu_select).

## <a id="life"></a>A shorter or longer life

**Why.** A source initialisation in front of a loop lives longer than a giv's
initial value, which loop.c emits last; a value computed inside the loop and
hoisted lives from the preheader only. A counter and a giv of the same loop
differ by the few insns between `i = 0` and the giv's initial value, so with
equal references the giv always wins and takes the lower register: retail
having the counter first means the counter has a reference more.

**Change it.**
- Compute the later-dying value later: two pointers of 3 refs crossing calls
  (28 and 29 insns) went in source order to `s2`, `s3`; writing the later
  one's computation after the TILE pointer shortened its life to 26 (1153
  against 1034) (`menu_draw_bg`).
- Function-wide values reassigned per section (`cx`, `cy`, the buffer base
  `b` of a HUD function) rank within a few points of each other, and which
  gets `fp` and which a caller-saved `t` register follows from where each
  section assigns them: a load moved a few statements later inside its
  block leaves the code the same after sched1 but shortens that variable's
  life. In `hud_draw_main` (draft) the operand counts of all three matched
  retail section by section; moving `cx = D_800B8720 + ...` below each
  section's first prim link took cx from 2529 to 2555, past `b` (2530).
- sched2 reorders a run of field stores after the registers are chosen, so
  retail's store order says little about the source order, but the source
  order sets each value's life. Two quads written in `setXY4` order (x0, y0,
  x1, y1, x2, y2, x3, y3) with the second quad's colour bytes after its
  coordinates gave `y` 5 refs over 56 (1785) above `r` 7 over 80 (1750) and
  the 0x68 constant 757 above the table address 731, retail's registers; in
  retail's output order they were 1612 against 1971 and 694 against 731
  (`rec_sorties_draw_bar`).
- One counter for both loops (14 refs) tied a pointer giv (7/9, 15555) and won
  on its lower number; writing the second loop's `i = 2` before the base load
  (`for (i = 2, b = a[1]; ...)`) lengthened its life by one insn (15000) and
  gave the giv `v1` first (`menu_link_parts_by_ids`).
- A byte-offset biv took `fp` from the `0xFF000000` constant only once
  `xo = 0` sat in the `for` init: life 151 gives 927, above the constant's
  924; at life 152 it was 921 (`acsel_draw_gauges`).
- Parameter copies interleaved with initialisations: retail's prologue
  `s4 = a0; s5 = -1; s3 = a1; s1 = 0; fp = a2; s7 = a3` was locals initialised
  from the parameters in that order (`int idx = -1; int best = dist; unsigned
  i = 0; int type = kind; int mask = bits;`), with the first parameter used
  directly (`void *p`, cast at each use). `mask` copied one insn later lives
  one insn less, which broke a 3-refs-over-44 tie.
- Before splitting or merging a variable, compute both priorities. In
  `death_blast_spread` the `n` of case 1 (crossing three calls) lost to `p` because
  `int n = 0` also served as the state index of case 0: 8 refs over 57. A
  separate `k = 0` for case 0 left `n` 6 over 23 (5217, before `p`'s 4500), and
  `k` still lands in retail's register since nothing in case 0 holds it.
- Split what the listing shows too heavy: `i` counting three loops (29 refs
  over 54) outranked the pointer retail allocates first (16 over 33); with the
  third loop on a separate pointer `w` the order was retail's
  (`flt_link_data`).
- A counter reused for a constant: the fill loop's counter (7 over 6, 23333)
  lost `v0` to the pointer giv (7 over 5, 28000); `i = 0x880; arr[3] = i;`
  after the loop gave it 9 over 8 (33750), and retail's `li v0,0x880` is that
  reuse. The fill constant 3 and a later divisor 48 were one variable
  (`flt_init`).

A state index `k = 0` (4 refs, life doubled as a constant) had to be live to
the end of the other case to conflict with that case's saved registers and
land in `fp`; retail shows no use of it there. A use that combine folds away
does it without code: `p->f3C -= 0x1000 + ((k << 1) & 1);` (flow sees `k`
used, combine reduces the term to 0). It adds one ref, so check the priority
still falls where it must (5 refs over a doubled life of 722 gave 138, below
the parameter's 169). Placed in an expression with two loads it swapped
them; a constant operand is safe. An empty `__asm__` with `k` as input also
kept it live but took a delay slot. A dead store (`i = k;`) does nothing:
flow drops it without marking `k` live (`death_chain_blasts`, a stand-in: the
original use is not known).

A state constant `int s = 3;` declared before a call crossed it and took `s1`; set after the call it is a block local in `v1` (`ai_pick_attack_state`).

## <a id="set-before-call"></a>A value set before a call keeps its saved register when sched1 moves the set below the call

**Seen.** `la s0,sym` (or a constant) in a saved register although the
instruction sits after the last call before its uses and nothing after it
crosses a call; the build has it in `a1`/`t`-register at the same place.
Often the same `s` register later holds another variable.

**Why.** flow counts calls crossed from the source position: a pointer
assigned before a call and read after it crosses the call, so only saved
registers are allowed, and it takes the first one whose owner it does not
overlap (here `s0`, the register of a value computed later). A pseudo that
crosses a call is free to move over calls in sched1
([sched.md](sched.md#calls)), and a single-set one is raised, so its `la`
lands at the end of the block, next to the first branch that leads to its
uses. The move does not change the register it gets.

**Change it.** Assign the pointer where the source first needed it: before
the call whose argument reads through it. `bc = cam_obj;
map_draw((void *)bc[1]); obj_draw_all(); ... if (bc[1] < K || ...)`
gave `la s0` in the load-delay slot of the `bc[1]` load, three hundred
instructions below the calls; cse folds `bc[1]` to the absolute address, so
the loads do not show the pointer.

**Examples.** `demo_draw` (dat00/demo_main).

## <a id="reuse"></a>One variable for several values

**Seen.** A value in an earlier local's register; a draft with a fresh local
for each value that comes out one register off.

**Why.** Retail's source reused variables. Reusing one `int` for unrelated
short-lived values raises its refs and so its rank, and a global pseudo
avoids `v0`/`v1` everywhere if they are taken anywhere in its life, so a
counter that lived in `a0` across a loop keeps `a0` when reused later. A value
retail loads into a callee-saved register just before arithmetic, with no call
in between, is often a later loop counter used as a temporary.

*The reverse.* A draft that reuses one variable where retail had two pins both
values to one pseudo: in `acsel_draw` one `i` was both the index read at the
top and the counter of a loop 600 bytes later, and one `t` two temporaries in
unrelated blocks; `conflicts` on the pseudo listed the loop's pseudos. One
variable each took the draft from 23 to 12 words. Retail showing one value in
`a0` and the later loop counter in `a3` is two variables. Conversely, a pointer
retail keeps in one saved register for two objects in a case (`s1` = `s2 + 9`,
then `cam_obj`) is one variable reassigned: the anti-dependence keeps every
store through the first value above the second `la` (`plr_land`).
A clip rectangle's top and height computed per section into one function-wide
`v` and `w` gave every clip the same `a3`/`t0`; retail's clips use `a2`, `a0`,
`a3` in turn, so each clip had its own locals. Splitting them also changed
sched1's order in one block: tape 2's `disp_buf` load stayed below the
prim link's last store (`lw; nop; beqz` with the pointer step in the slot) as
in retail, 52 aligned lines fewer (`hud_draw_main`, draft).

A record pointer reassigned for each of three scratchpad swaps (`c = *(int **)(B
+ 0x6E4); ...; c = *(int **)(B + 0x1ADC); ...`) is one pseudo from the first
swap to the end with over 150 refs, and it took `fp` from the 0x14 scratch
address, which then spilled and pushed the rest of the function 4 words long.
A block-local `int *c` in braces per swap, as the sibling `flt_draw`
writes it, gave each swap its own `v0` and matched (`flt_load_env`, 611
words to 0 with one statement moved).

**Change it.**
- `hud_fill_readout`: a switch whose eight cases share two function-level `int`
  variables (the divisor and the counter of the digit loops, the two glyph
  coordinates of case 4, quotient and digit in the time cases). With a
  divisor and scratch values local to each case the counter ranked first and
  took `a2`; shared, both rank below the loop givs and take `t0`/`t1`, and
  every other register follows. Retail showing the same `t` register for
  unrelated values in several cases is this. The value two cases must not
  share (`(clut << 16) | 0x9200`, in `a0` in one case and `v1` in the other,
  tails not merged) is a block local per case, assigned inside its first use
  (`p->uvclut = (i * 12) | (c = ...)`) so that it is computed after `i * 12`.
- `death_roll`: one variable is the loop index of state 0, a mask in state 1
  and the wrapped angle after it.
- A parameter holds the rate, then the stepped value, then the sum
  (`mnv_level_pitch`); a loop counter also holds a call's result
  (`ai_lift_off_step`); one local holds `~second` and later the third word
  (`pad_decode`); one `int k` as the counter of two loops and the
  accumulator of a byte swap (`pad_read`); after `for (i = 0; ...)`,
  `i = v->f24;` clamped in place, then `i = Fade(...)` twice: with a separate
  variable the value took `v1` (`conflicts` showed the draft's pseudo had no
  conflict with register 3 while the loop counter had: the register retail
  used named the variable) (`hud_draw_gauges`).
- A value computed and used in one block between calls is a local-alloc
  pseudo and takes `s0`/`s1` ahead of every global; retail's later `s`
  registers for it mean the source stored it in a variable used elsewhere.
  `hud_draw_map` (dat00/hud_draw, parked): the blip centre as `n` (later the
  rotation count) and `a0` (the saved angle) moved `p` and the cosine to
  retail's `s2`/`s1`.
- A register shared with a value that crosses a call is not always one
  variable: see [set-before-call](#set-before-call) (`demo_draw`, where an
  `int` holding the address let cse fold it back into the loads and lost the
  raise).
- `death_toss` counts a loop with the same local that later holds `abs(t)`
  in another case; `x = x * 100 / 4096;` on the clamped `x`, not a new local
  (`debrief_sum_credit`); the result variable holds the intermediate (`result = b -
  a; result = result * frac / 1024; result += a;`, `plr_speed_up`); a single
  `x` for a coordinate, the mask and a temporary (`hud_draw_target_arrow`); the loop
  counter also the temporary for `s1[1] - 0x9000` in another case
  (`mnv_loop`); the loop counter the same local as the clamped argument of
  case 3 (`mnv_op9`); the `do { st[r] = 0; r++; } while (r < 4)` counter
  and the later result `r` (`ai_vtol_takeoff_step`); `k = I(8)` into a later loop
  counter (`flt_init_player`, `s1`); reusing the loop counter for a preheader
  value (`n = (i = s[0])`, `title_draw_shape`); one function-level variable reused
  across distant blocks put pointers in retail's registers; reusing top-level
  variables in a loop makes them global and moves them into retail's
  callee-saved order (`acsel_layout`: `idx, cd, b` reloaded in the loop).
- One function-level `POLY_FT4 *p` reused for every primitive a function
  links (loop element, `D_800B7D08[i]`, `b + 1`) gave retail's single register
  for all of them; a local copy of `D_800B7D08[i]` is also what keeps it in a
  register across the `setaddr` store instead of reloading.
- One local for a flag word (`e = plr_land_flags; if (e & 0x1000000)`) moved it
  into retail's register; a local shared with code across a call goes to an
  `s` register, and a separate one does not.
- When the permuter merges two of a draft's locals, try that merge alone
  first.
- A `t`-register value that retail keeps in the same register as unrelated
  short-lived values of later loops is one variable for all of them:
  `sndtest_draw`'s two bar counts (`c0`, `c1`) are also the previous and next
  sample of the waveform loop and the x and y of the third loop; reusing them
  fixed every register of the first 0x620 bytes (207 to 20 words).

The converse happens as often; try both when a loop's counter and pointer are
swapped:
- A call result that shares a local with another branch where retail gives it
  its own (`title_intro_step`); a separate local for a call result instead of
  reusing the loop counter, and a fresh counter name for a later loop
  (`keycfg_custom_update`); a second loop's own index variable fixed seven registers
  at once (`hgr_draw_floor`); locals per role for a half period and a 1/16 flag
  (`death_blast_column`).
- A pointer used in a loop and again after it must be two variables if retail
  gives them two registers (`debrief_rows_init`).
- A pointer reassigned in another block is a global pseudo, and its sum then
  never lands in the register of the base just loaded. One block-local pointer
  per use (`{ char *r = menu_boxes + off; ... }`) gives retail's "add into the
  loaded register" (`rank_grid_layout`, which also stopped hoisting a constant
  out of the loop).
- One temporary reused across sections swaps `a0` and `a1`: give each section
  its own.

A local that holds two constants: `k = 0xD7D4; t = (vz >> 11) + k; ... k = 0x800; d2 = k - t;` puts the second constant in the first one's register, which a fresh local or a literal does not give (`plr_update_ground`). Reusing one `int` local for several values in turn puts them all in one register once a parameter's register is free (`mnv_seq_by_range`).

**Examples.** `death_roll` (dat00/38640), `hud_draw_gauges` (dat00/2A064), `pad_read` (dat00/47220),
`death_toss` (dat00/38640), `plr_speed_up` (dat00/plr_flight), `mnv_loop` (dat00/38640), `hgr_draw_floor` (dat00/70DCC).

A short-lived value that sits in a register past free ones (`sll a2,s0,2;
addiu a2,a2,3` with `v0` free) is the first life of a reused function-scope
variable: in `dma_execute` the shift count and, ten insns later, the register
value read, or-ed and written back are one `sh`, a global pseudo that
conflicts with all the block's locals.

Signs that a block-local in the draft is a reused variable in retail: its
register is a `t` or `s` register although nothing is live that would keep
`a0..a3` from a local; its set sits early in the block where a single-set
value would be raised onto its consumer (a reused variable is set more than
once in the function, so sched1 does not raise it); a mask or address that
follows it lands in the register it just left. In `hud_draw_main` four such
values were the tape position `y` (as a half-size), the digit variable `d`
(as `% 72`), a pointer shared by two primitives, and an `x`/`y` pair shared by
two loops; each rename fixed 20 to 60 lines.

## <a id="param-in-place"></a>A parameter reassigned in place

**Seen.** A shifted or updated parameter in the parameter's saved register in
retail, elsewhere in the build; or `move a1,a0` at entry with a later result
built in `a0`.

**Change it.** `v = 1 << v;` on the parameter gave the shifted value 5 refs
over 20 insns (born two insns after `a`'s copy): 5000 against 4761, so it
took `s0` as in retail; a separate `int m = 1 << v` had 3 refs (1500), and
writing the xor with `m` was undone by cse, which replaces `m` by `a` inside
`if (a == m)`. A separate `x = x0 + w` for a moving x, instead of `x += w` on
the parameter, kept its priority below the packet pointer (9/54 against
12/62). `flags = (flags & 1) ? 0xD : 0xC;` reuses the parameter's register.
`move a1,a0` at entry with a later result in `a0` is the parameter variable
reassigned (`a0 = ((a1 % 15) + 0x1F0) << 6`) while a copy carries the
original. Against that, a parameter modified in place is loaded early, which
gives wrong registers for stack arguments: copy it to a local.

**Examples.** `pause_draw_toggle` (dat00/flt_main), `hud_msg_draw_text` (dat00/hud_msg), `title_draw_mission_pic` (dat00/5AF00).

## <a id="entry-live"></a>A pseudo live at entry avoids the argument registers

**Why.** A pointer live from the function entry conflicts with `a1`/`a2` while
the incoming arguments are; that put `str` in `a3`. Global-alloc also keeps the
first-allocated pointer off `a0` when a conflicting pseudo prefers it
(`regs_someone_prefers`).
A preference also comes from a block-local value loaded through a global
pointer: `p->f134 = tbl[b]` with `&tbl[b]` shared from earlier blocks is
`(set local (mem q))`, the local already sits in `v1`, so `q` prefers `v1`,
and the higher-ranked `t` (8 refs over 8) that conflicts with `q` skips both
`v1` and `a0` and takes `a1`, as retail has it. With the loaded value in a
variable that lives in several blocks there is no preference and `t` takes
`v1` (`mnv_op7`: the draft used one `t` for the sums and the table
value; `ccdump conflicts N` prints the `preferences:` line).

**Change it.** In `font_print_ascii` retail's moving pointer, copied from `str`
after the hoisted constants, was the giv of an index (`c = str[i]`), not a
copy `s = str` in front of the loop; and the offset `(c - 0x21) * step` was
stored back into `c`, which freed the register retail gives `w`.

**Examples.** `font_print_ascii` (dat00/497F0, parked at 5 words), `save_sys_set_sum` (dat00/62720).

## <a id="dead-param-use"></a>An unused parameter that still blocks its register

**Seen.** Parameters copied to `t1`/`t2` at entry (`move t1,a0; move t2,a1`)
although `a2` is free in the build, which puts them in `a2`/`t1`; every later
temporary one register lower than retail's. Nothing in retail reads `a2`
before it is overwritten.

**Why.** A statement that tests the parameter and has no effect, `if (b <= 0)
b = 1;` with `b` not used afterwards. flow deletes the dead `b = 1`, but the
branch around it stays until the jump pass after reload, so through both
register allocators `b` is a live pseudo sitting in its argument register up
to that point and conflicts with everything live at entry. The branch to the
next instruction is then deleted and no code is left.

**Change it.** Look at the sibling functions for a clamp or test of the
parameter the function does not use, and copy it to the same place. In
`fx_spawn_shadow` the third parameter is unused and its siblings
(`fx_spawn_smoke`, `fx_spawn_explosion`) have `if (b <= 0) b = 1;` after the slot
search; the same line there moved `v`, `a` and the reload register of `mfhi`
to retail's `t1`, `t2`, `t3`.

**Examples.** `fx_spawn_shadow` (dat00/19078).

## <a id="constants"></a>Constants kept in saved registers

**Seen.** A constant in a callee-saved register, reused for a compare and a
store (`beq v1,s1`, later `sb s1`), or copied between registers.

**Change it.** It comes from a variable: `int s = 2;` inside the later case is
cse-linked to the switch compare; `k = 1; if (x != k) ... x = k;` likewise. A
constant from the switch dispatch kept for a later store needs the store
written in each arm, so cse follows it from the compare; a `goto` to a shared
store lost it (`hud_phase_events`). A constant held in one register and copied to
another after an `if` (`lui a1,D; ...; move s5,a1`) was `t = D; if (c) { x =
5; s5 = t; } else { x = 3; s5 = t; }`; one `s5 = t` after the `if` was folded
to `lui s5`. A constant compared and then passed to a call in the same register
after a join (`slt v0,v0,a0` ... `jal f` with `a0` unchanged) is a block-local
variable (`int lim = 0xFC568000; if (x < lim) ...; f(lim);`); a function-level
one went to an `s` register. A constant stored from a register (`sw a1,0x44`
after `li a1,-2`, or `li a2,-2; sw a2`) is a local set to the constant and
stored by name (`int k = -2; e = f44 - k; ... f44 = k;`); a second such local,
not the same one, gave the second register (`mnv_pitch_by`, `mnv_turn_by`).
Where retail stores the switch value (`sw a0`) for a constant equal to the case
label, write the literal and cse picks the register. But constants held in saved registers across a *loop* are
usually literals that loop.c hoisted ([loop.md](loop.md#hoisted-literals)).
Literal `1` written at each use let cse share the register as retail did,
where a local `k = 1` made it worse (`shop_frame`). An inlined function
called with constants shows as: the constant where an immediate is valid
(`slti v0,v1,0x800`), a register loaded once before the body where it is not
(`mult v1,a2`, `div v0,a0`), and expressions of the constants folded (`li
v0,0x800` for `0x1000 - half`); an open-coded copy gives shifts for the
multiply and division instead.

**Examples.** `hud_phase_events` (dat00/hud_msg), `shop_frame` (dat00/menu_select).

## <a id="reread-field"></a>A field read again into a variable after the expression that used it

**Seen.** The loop counter and a later value one register too high (`a2` for
`a1`, `a3` for `a0`), with the registers they skip holding plain `int`
locals that rank far below them; a global load floated to the top of the
entry block; `lhu; sll; sra` with the raw halfword dying at once.

**Why.** `x0 = src->x - src->w / 2; y0 = src->y - src->h / 2; w = src->w; h
= src->h;` makes the sign-extended width and height temporaries of the first
two statements, local to the entry block, and `w`/`h` copies of them (cse).
local-alloc gives the temporaries `a1`/`a0`, which blocks those registers
for everything global-alloc ranks above `w` and `h`; the copies then take
the same registers by copy preference and emit nothing. Written `w =
src->w; x0 = src->x - w / 2;` the variable itself is the extended value, a
global pseudo that waits its turn, and every register after it shifts; the
no-code copies also give sched1 the fillers that keep the global loads below
the last subtraction.

**Change it.** Use the field in the expression and assign the variable
afterwards (all `int`). A `short` variable makes the raw halfword the global
instead (`lhu a1` kept), and puts a `short` operand first in a later sum
(`addu v0,a1,t1` for `x0 + w`).

**Examples.** `menu_box_draw_crosshair` (dat00/menu_widgets).

A pseudo is kept out of a register that a lower-priority pseudo in conflict
with it prefers, unless it prefers that register too (`prune_preferences`).
A loop pointer copied from a table address (`move a0,v1` in the preheader)
hands the address its own `v0` preference (the body reads the entry into a
`v0` local), so a guard value in conflict with the address took `v1` although
it ranked first. Giving the guard's variable a `v0` preference of its own
fixed it: the same scratch variable also takes `rand() / 0x4000` (set from a
value local-alloc put in `v0`) in a later block (`plr_land`, case 2: 11
words to 0; `ccdump.py conflicts N` prints the preferences).
