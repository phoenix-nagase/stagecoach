# loop.c: hoisting, strength reduction and counters

loop.c moves invariants out of loops into a preheader and strength-reduces
induction variables: a *biv* is a basic induction variable (a counter or a
pointer stepped by a constant); a *giv* is a value computed from one (`i * 12
+ base`), which loop.c may replace by its own stepped register ("reduced") and
whose biv it may then eliminate. Use this file for the order of constants and
copies in front of a loop, for a constant hoisted that retail loads inside the
loop (or the reverse), for an extra or missing stepped pointer, and for a
scalar global reloaded or not in a loop.

Dump: `tools/ccdump.py cand.c -G 8 loop` (what was hoisted, bivs, givs), or
`cc1 -dL` (`x.i.loop`, with "giv at N reduced", "biv N can be eliminated",
"giv of insn N not worth while", "combined with" and "not desirable" lines).

Only loops that loop.c sees count: a loop closed with `goto` is not one
([goto-loop](#goto-loop)).

## <a id="preheader"></a>The preheader order

**Seen.** Constants and copies in front of a loop in another order.

**Why.** The preheader holds, in this order: the source's own
initialisations, the insns hoisted from the body in body order, then the
initial values of the reduced givs. So a pointer copy (`move a1,a0`) placed
after `li t2,10; li t1,32` in retail's preheader is a reduced giv, not a
source assignment before the loop. sched1 then schedules the preheader block
([sched.md](sched.md#no-consumer)).

**Change it.** Read which of the three groups each retail insn belongs to and
move the statement accordingly. In `CdControl` the zero-extension of `com`,
`&D_801DCF38[com]` and `ret = 0` are all hoisted out of the retry loop, and
retail has them in that order: locals declared in the loop block (`int c =
com; int *tbl = D_801DCF38; int *p = &tbl[c];`) gave the `andi`, `la`,
`sll`, `addu` order, and `ret = 0` written at the top of the loop body after
them is hoisted last; written before the loop, the zero lands first.

**Examples.** `CdControl`, `func_80070C38` (dat00/588E8).

## <a id="giv-steps"></a>Giv increments and second counters

**Seen.** A pointer or offset stepped before or after `i++`; an initial value
before or after the hoisted constants.

**Why.** A giv's increment is inserted just before the increment of its biv.
When one biv has several givs they are initialised and incremented in the
reverse of the order loop.c found them; in `func_8005F430` that list started
with the giv of the body's last store. The giv that the others are combined into, and so the
base register's offset, is the one of the last field store in the body: a
LINE_F2 loop whose source ends with `l->tag.b0 = ...` steps `l + 6` (retail's
`addiu a1,s1,6`), one ending with `l->y1` steps `l + 14` (`func_8007C7A4`). Givs of bivs stepped in a `for` header
are incremented in the order of the header's increments. Several bivs are
processed last first.

**Change it.** Decide from retail which shape it is:
- Stepped *after* `i++` and initialised *after* the hoisted constants: a giv of
  a second counter. `for (i = 0, j = 0; i < 3; i++, j++) f(tab[i], 0x30, j *
  32 + 0x40);` has `j` eliminated, its giv's 0x40 emitted after the constants
  (before the pointer giv of `i`), and its increment where `j++` was. The
  neighbouring cases of `func_80070C38` used `j` for exactly this.
- Stepped after `i++` and initialised *before* the constants: a source biv in
  the header, `for (i = 0, y = 0x40; i < 3; i++, y += 32)`.
- Stepped *before* `i++`: `i * 32 + 0x40`, a giv of `i` itself.
- Retail's `addiu a1,4; addiu i,1; slti; bnez; addiu a0,2` was the record
  pointer as a DEST_REG giv (`u8 *t = tbl + i * 4;`, so the parameter register
  steps) and the buffer as a second biv in the header, `for (i = 0; i < 4;
  i++, buf++)`, which reorg puts in the branch slot. With `buf++` in the body
  or `buf[i]` its increment came first.
- A second clip bit `1 << (i + 16)` is a giv initialised after the hoisted
  masks: write `1 << (i + 16)`, not a second counter `j = 21` (a biv set
  before them) (`func_8001D5A8`).
- `li sN, 1` after a loop's entry test is loop.c's init of a reduced giv
  (`k = i + 1`); a second counter set before the loop puts it before the test.
- A biv `u += 0x9C` in the for header with `k + u` and `-u - k` gave retail's
  givs and let the invariants be hoisted; `n * 0x9C` at every use made the
  loop too large for hoisting.

- Induction constants in order of the givs: retail's hoisted `li 0x8C / 0xB8 / 0x64` came from `p->x0 = 0x64 + i * 2;` and the like (loop.c makes the givs), not from `w -= 4` counters, and the store order in the source decides their registers (x0, y0, w for retail's `t1` = x, `t0` = y, `a3` = w) (`func_80088B50`).

A hand-stepped pointer in the `for` header after the counter (`for (; i < n;
i++, pos += 4)`) puts `addiu i` at the top of a call-free body, above the
loads through `pos`: sched1 places the later of two free ALU insns lower.
Stepped in the body after the loads, `i++` came after it (`func_8006D664`).

**Examples.** `func_80070C38` (dat00/588E8), `func_8005F430` (dat00/47220), `func_8001D5A8` (dat00/3F24).

## <a id="budget"></a>Hoisting has a budget

**Seen.** A constant hoisted that retail loads inside the loop, or the reverse;
or a whole set of constants hoisted in another register order.

**Why.** loop.c moves an invariant when `threshold * savings * lifetime >=
insn_count` (shown in the `loop` listing; "not desirable" when refused). The
threshold is about 58 in a loop without a call and about 29 (half) in a loop
with one, and drops by 3 for each insn already moved. So constants used once
(`life 1`) pass until enough insns have been moved ahead of them; constants
with a longer life (used several times) still pass. Measured: a 50-insn loop
moved three life-1 constants and refused the fourth, a 48-insn loop four, a
52-insn loop refused one after five moves but took one after two; with a call,
an 18-insn loop moved four and refused the fifth, a 22-insn loop refused the
fourth; in `func_80032290` 58 - 3 * 6 = 40 still passed and 58 - 3 * 7 did
not (retail's seven hoists); `func_800962B4` measured 31; a 48-insn inner loop
moved its tag constant as the fourth movable at threshold 49. An insn already
moved out of an inner loop is moved again out of the outer one.

A constant stored to a stack slot in the prologue and reloaded at each use
need not be a variable: it is a literal loop.c hoisted out of an outer loop
and reload then spilled. Written as variables (`wh20 = 0x60020`) the two
most-used literals of `func_80044F84` no longer drew on the budget, a third
literal (0xC000C) was hoisted with them once the loop got ten insns shorter,
and the prologue stores came out in another order; as literals at each use
the hoists, the spills and the prologue matched.

Use the budget to tell a real loop from a goto loop: in an 86-insn colour
loop of `func_80096BD8` (parked) written as `for (s = 0; s < 2; s++)`, life-1
constants (`0xA00`, `m << 5`) were refused as in retail, but the array
address (life 2) and a two-insn range test of an invariant (savings 2) were
moved, and retail recomputes both in the loop; no loop length the threshold
allows refuses a savings-2, life-2 movable, so retail's loop was not a loop
to loop.c (closed with `goto`, invariants computed before its label).

loop.c weighs movables in their first-use order in the body. So retail's
preheader tells the body order: the constants it hoists are the first movables
in the body, and one left in the loop came after them.

**Change it.**
- A symbol address retail hoists that the build leaves in the loop (`la t5`
  in the preheader, `addu a3,a3,t5` in the body): read the element twice
  (`a = D_800BC790[f]; ... D_800BC790[f][14]`) rather than through one
  pointer `e = &D_800BC790[f]`. The two sets of the symbol are combined
  ("move-insn matches", savings 2) and pass in a 100-insn loop where one set
  with life 1 is not desirable (`func_8002BB48`, draft).
- A constant used twice late in the body (a tag word stored to two prims) is
  hoisted, spilled and rematerialised (`lui t1` twice) when its life spans the
  colour computation between the stores; computing the colour into a
  temporary first (`col = c0 | c1 << 8 | ..; m->tag = K; m->c = col; m =
  ..; m->tag = K; m->c = col;`) shortened its life and left it in the loop
  (`func_80028BB4`).
- Reorder the body's statements so the movables retail hoists come first.
  Writing `p->c11 = 0xC` after the halfword stores, instead of in front, left
  0xC in the loop with retail's register (`func_8008319C`); the `s18/s1C/s1E`
  stores in retail's hoisting order fixed `func_8008D020`; sched1 then put the
  stores back in retail's output order. `p->tpage = 7` written right after the
  header words was hoisted to `s3` with retail's `0xAA` left in the inner
  preheader (`func_80080904`). In the two menu-entry functions the constant
  hoisted last (`0xC`, `0xC8`) was the last movable before the budget ran out
  (`func_80084E54`, `func_80087928`).
- With every constant a literal, the order of first use sets the budget: write
  the multiply-used ones (0x14, 0x28, 0x3C) before the single-use ones (0x118,
  8, 7, 0xC, 0xA) in the body; the single-use ones are then refused as in
  retail (`func_80089664`; the sched order of the stores still follows source
  order, so the store order of retail needs the same order).
- Constants written as variables at the loop top, or before the loop, use up
  the budget first. Retail's set (0x80 and six packet words hoisted, four later
  constants refused) came from writing the six words as literals: cse gives
  each word a pseudo at its first use, so they reach loop.c in retail's order
  (`func_800923E0`, `func_80092AA0` family).
- Pointer constants set inside the body count toward the budget, so a later
  mask is refused as in retail (`func_800923E0`: five pointer movables, the
  0xFF000000 mask refused). A parameter used directly as the stepped pointer
  makes the giv start from `a0`, with one ref fewer.
- The operand order of a compare sets a movable's life: `lo < D_800B7B74[i]`
  expands the `andi` of the `unsigned char` `lo` before the load (life 2, hoisted
  as the fifth movable), `D_800B7B74[i] > lo` after it (life 1, refused as in
  retail); with that, the loop's register use and the spill register and frame
  of `func_80077554` (dat00/5BD60, parked) came out as retail's.
- A compare against a literal is not a movable: the constant stays in the
  branch until reload, so `== 4` as a literal does not use up the budget.
- Each movable that was already moved out of an inner loop ("halved since
  already moved" in the `loop` listing) doubles `insn_count` for itself *and
  for every movable after it*, so the second such constant needs twice the
  first one's `threshold * lifetime`. When retail leaves all of an inner
  loop's constants in the inner preheader of a small outer loop, the budget
  cannot explain it: the outer loop was not a loop for loop.c
  ([goto-loop](#goto-loop), `func_8006E824`).
- A `short` local stored in both arms of an `if`/`else` adds two insns that
  leave no trace: `c = ...; p->clut = c;` in each arm gives a truncation per
  arm (combine folds it into the `sh`) and a store per arm (cross-jumping
  merges them). That raised a 48-insn loop to 50 and kept the first packet
  word in the loop as in retail; one store after the `if` gave 49 and hoisted
  it. The byte fields were written as direct expressions (`p->u1 = (j & 7) *
  24 + 24`), not through `u`/`v` locals: locals changed sched1's order of the
  two chains (`func_80085968`).
- Change the insn count. Writing the record address as `i * 0x24 + base` in
  each statement instead of a stepped `off` raised a loop from 28 to 33 insns:
  nothing hoisted, and the multiply was still reduced to retail's stepped
  register (`func_800838AC`). An extra multiply in the body raised a loop to 40
  insns, which stopped the budget after seven hoists, retail's count
  (`func_80032290`). Whether loop.c hoists or reduces also depends on the insn
  count before the loop: retail had about five more preheader insns than a
  draft; computing `mask = 1 << *(u8 *)D` before the first `addPrim`, and a
  `short` temporary for `t2 = D; t2 -= e->z`, brought the counts level
  (`func_80097E38`).
- Hoisting needs the insn to pay: the listing says "not desirable" for an
  invariant whose value lives one insn and is used once. Retail's preheader
  computing `&D_800B8538[D_800B7E14]` and `D_800B7E14 * 4 + D_800B8008` after
  the hoisted constants, with one shared `sll`, was both expressions written
  out in the body (the ordering-table entry in full in both halves of the
  link), so each load has two uses and pays (`func_80070258`). Statements in
  front of the loop give the same instructions with local-alloc's registers
  swapped.

**Doubtful.** A `la` of a symbol inside a conditional arm was reported as
"savings 1 and lifetime 1, below threshold (124 * 1 * 1 < 254 insns)", with
`&D[i]` then "giv not worth while, 0 vs 254"; writing `tbl = D;` before the
loop made `&tbl[i]` a giv (mult 4, add tbl), reduced to retail's stepped
pointer (`func_8008682C`). (doubtful: a threshold of 124 does not fit the
58 − 3n pattern above; the numbers may be counted differently for that loop.)

*Earlier belief:* the threshold is always met here, so constants retail keeps
in the loop must be non-movable sets. It falls as insns are moved.

**Examples.** `func_8008319C` (dat00/6991C), `func_8008D020` (dat00/70DCC), `func_80032290` (dat00/19078),
`func_800838AC` (dat00/6B530), `func_80080904` (dat00/68428), `func_800923E0` (dat00/70DCC), `func_80092AA0` (dat00/70DCC).

In `func_80096BD8` the budget also decided the shape of an address: with `t
= 8 - m` and the `(t - i) << 7` expression written inside the innermost
loop, loop.c hoists that chain first, and the budget left then refuses the
copy of `D_800B81F8 + i * 0x44`, so the inline `(short *)(D_800B81F8 + i *
0x44 + k * 4)` argument becomes a giv with no copy, as retail has it. The
sign of a constant written in an inner loop and hoisted out of two loops is
its `li` rematerialised in the spill register (`li t9,8`) where it is used
(the pseudo has a REG_EQUIV and no hard register). A row offset and the
triangle counter in one variable put the counter in the saved register
retail uses; `vx` there was `(k - 8) << 7`, a giv, not a stepped variable.

## <a id="what-is-hoisted"></a>What becomes a movable

**Why and change it.**
- In a loop with a call, a constant address used exactly once, with no label
  between its set and its use, is folded back into the access (a `lui at`
  pair, or an offset on a hoisted base); used twice in one extended block it
  is hoisted in body order, and equal constants share a register. loop.c also
  folds a constant pseudo with one use in its own block into that use. A dead
  read of the same address in the arm (`d = SCR(0x3E0);` before the store)
  gives the second use: flow deletes the load, the hoist stays. The else arm
  keeps the literal, since cse does not follow into it from that arm
  (`func_80092CFC`, `func_80092AA0`).
- loop.c hoists constant addresses in the order of their first use in the
  loop, so `TBL[SCR(0x3C0)] > SCR(0x3E0)` (table first) instead of `SCR(0x3E0)
  < TBL[...]` gave retail's register order (`func_80092674`).
- The same constant store written in both arms of an `if`/`else` inside a loop
  (`p->clut = 0x7890` in each arm, merged later by cross-jumping) is counted
  twice and hoisted. Writing a value the arm already knows (`p->u0 = 0xE0` in
  the `a == 0xE0` arm) gives the compare constant more uses, and it is hoisted
  too. Statement order changes each constant's lifetime and so whether it is
  hoisted (`func_8006F3D8`, draft).
- fold makes one invariant of `(w & C) & (a | b)`: written as one condition,
  `(w & 0xF0000) & (mask | skip)` is reassociated into `w & ((mask | skip) &
  0xF0000)` and the right part is hoisted (savings 2, life 3). With `t = w &
  0xF0000;` as its own statement the `or` is a life-1 movable after the budget
  has dropped (threshold 26 against 38 insns) and the constant has no partner,
  so both stay in the loop as in retail (`func_80059B70`).
- A byte constant stored in a loop is hoisted as a `subreg` copy, after the
  source's initialisations; an `unsigned char` variable set before the loop
  keeps it first (`func_80062E20`, with a user pointer `*p-- = c` for the
  store).
- An invariant index variable gives a hoisted zero: `j = 0;` before a loop and
  `EN(j)` inside gives loop.c a hoisted `j * 0x2C` that cse2 makes `move
  t3,zero` after the other hoisted constants (`func_80084644`).
- A hoisted constant that gets no hard register is given a stack slot
  ([frame.md](frame.md#spills)).
- Whether a global pointer's load leaves the loop depends on the stores'
  alias class. A loop that stores through `((Rec *)G)[i].w[k]` (in-struct)
  lets loop.c hoist the load of `G`; the same stores as `*(int *)(p + off)`
  through a `char *` local kept a separate pointer register. Retail's `sw
  v0,G` straight from the call's result, then `move v1,v0` as the loop
  pointer, is that form with no local at all (`func_8006C4E0`). In small packet
  loops, retail reloading the global base each iteration came from a
  block-local `u32 *t = SL->tile[j];` with `t[0] = ...` (scalar stores);
  member stores (`SL->tile[j][0]`) let the loop hoist the base.
- A pointer copy of a table before a loop (`out = D_800B70FC; q = D_800B70F8;`
  ahead of the guard) made loop.c hoist `&D_800BC790` into a register (`la t4`,
  then `addu; lw 0(v0)` in the body) where indexing the global directly gave
  `lw D_800BC790(v0)` (`func_800436D8`).
- An unsized declaration keeps an address in one pseudo (cse folds a sized
  small-data symbol's address into each memory operand), and that pseudo can be
  hoisted, which changes the loop's insn count: copies through `*(Short4 *)`
  of `short D_800B7588[]` made the size match (`func_800870A4`).

## <a id="set-twice"></a>A value set twice is neither hoisted nor raised

**Seen.** A constant that retail keeps inside the loop.

**Why.** A local set once inside a loop (`k = 0xC;`) is hoisted; one assigned
several constants is not movable. In retail such sets were not movable: set
twice, set after a branch, or not invariant.

**Change it.** `c = 0xA0; t[4] = c; t[5] = c; c = 0xFF; t[6] = c;` makes `c`
a multiply-set pseudo, which is neither hoisted nor raised by sched1. Locals
set before the loop come out as `li` in that order.

**Examples.** `func_80098334` (dat00/70DCC).

## <a id="hoisted-literals"></a>Constants in saved registers across a loop are literals

**Seen.** Constants in `s` registers across a loop (`0x80`, `3`,
`0x4A10FF30` in `s6/s7/s4`).

**Why.** A literal's load is a compiler temporary, which loop.c may move
even when the set is not reached on every pass (a user variable set behind a
branch may not), and loads of the same constant in different arms are matched
and share one register (`combine_movables`). Each loop then applies its own
threshold, so some constants leave the whole nest and others only the inner
loop. Named locals set once are hoisted out of every enclosing loop whatever
their position.

**Change it.** Three constants in front of a loop nest and three more after
`j = 0` in the outer body, all used in the arms of an if-chain in the inner
loop (`func_800706F8`): each arm was `setUVWH(p, 0x50, 0x30, 0x50, 0x10);
setXYWH(p, 0x78, 0x15C, 0x50, 0x10);` with literal arguments, UV before XY.
Six named locals placed where retail's `li`s are gave every register and
left 7 words, because loop.c moved the inner three out as well.
Write the literals in each store and let loop.c hoist them;
named locals with the same values were constant-propagated for one of them
and cost a register (`func_8003F50C`). Retail's `lui 0x4000` *inside* the third
search loop of `func_800617F0` came from `arr[i] = a0 | 0xC0000000` written in
each loop; a local `s5 = a0 | 0xC0000000` before the loops let loop.c hoist the
other constant too (the remaining swap matched once a local `w` was also set
in the first loop, `w = i; pr[0xD] = (w & 3) * ..`). Constants retail builds as
reg+offset from a centre (`addiu a0, s1, 8`) come from centre variables
assigned inside the loop body (`cx = 0xA0; cy = 0xF0;`); assigned once before
the loop, cse folds them. But constants retail sets up before a loop nest in an
order that is not the order of first use (`0`, `0x90`, `0x98`, `0x9E`, `0x97`)
are locals assigned before the loop in that order (`top = 0x90; mid = 0x98;
...`); hoisting alone gave a different order and left one in the loop. Where
the counter's `move a2, zero` comes first, write `j = 0;` before them and
`for (; j < 2; j++)` (`func_80065034`).

**Examples.** `func_8003F50C` (dat00/228B0), `func_800617F0` (dat00/497F0), `func_80065034` (dat00/4D034).

## <a id="memory-clobber"></a>An asm with a memory clobber stops all hoisting

**Seen.** A scalar global reloaded in every pass of a loop that contains GTE
stores.

**Why.** The GTE store macros (`swc2`) carry a `"memory"` clobber; with it
loop.c hoists no load at all out of the loop (cse probably forgets memory
there too; not checked). Plain-word stores (as opposed to in-struct ones) also
keep a global reloaded in the loop.

**Change it.** With the clobber in `include/psyq/inline_c.h` the SDK's
`addPrim` matched inside the loops of `func_80020D08`, and its bitfield code
also emits the 0xFFFFFF mask before 0xFF000000, which is the order retail
hoists them in. A draft that fights a hoisted or cse'd global next to GTE
stores should be retried as plain SDK macros first.

*Earlier belief:* plain-word primitive links, struct views and re-read
expressions were needed to keep `D_800B7E14` reloaded; the cause was the
clobber.

**Examples.** `func_80020D08` (dat00/3F24).

## <a id="goto-loop"></a>Loops closed with `goto` are not loop-optimised

**Seen.** A division constant or invariant inside a loop; retail's body twice
(entry copy then loop copy); a test at the top with `j` back at the bottom; a
load at a fixed offset not reduced.

**Why.** loop.c does not see a loop closed with `goto`, so nothing is hoisted
or reduced, and its references count at depth 1 for the allocators. A `while
(x != 1)` or a `do`-`while` with `break` is rotated by jump and its exit test
duplicated.

**Change it.**
- `top: ... if (i < n) goto top;` with `int i = 0` declared first in the block
  keeps a load at a fixed offset unreduced (`func_8007FAC4`).
- Signs of a goto-closed outer loop around real inner loops: the inner loops'
  constants stay in the inner preheaders, an `addiu v0,s7,8; slt v0,s1,v0`
  end test is recomputed in every pass (`if ((int)p5 < (int)(base + 2)) goto
  top;` with `base = p5` copied before the loop: `la s1; move s7,s1`), and a
  compared constant sits in a saved register set first in the preheader
  (`mode = 4;` before the pointers). All pointers are then plain stepped
  variables in source order (`func_8006E824`, as its sibling
  `func_8006BF70`).
- A goto loop with the 1 in a variable set before the calls gives retail's
  test at the top and `j` at the bottom (`func_8006DBBC`). A loop with a
  constant held in a saved register and no rotation:
  `one = 1; top: if (x != one) { ...; goto top; }`.
- A loop body retail has twice is a goto loop (entry copy, `goto test;`, loop
  copy). When both copies end in the same call and return, put the label
  (`quit:`) on the first copy and `goto quit;` from the later one, since
  cross-jumping keeps the later copy (`func_8003A158`).
- A free-slot search matched only as `top: if (!flag) goto out; idx++; if (idx
  < 0x10) goto top; out:` with the table base in a local read once
  (`func_80032B00`).
- Hand-written steps (`p++; d1++; ...`) closed with `if (out < pend) goto
  top;` keep the walking pointer on the loaded register with every offset
  relative to it (a `for`/`do` form reduces one reference to a separate
  pointer plus 776). The copy `move a0,v0` after the global load needs the
  global read into a local first (`base = D_800B8670; flags = base[0x86]; p =
  (u16 *)base;`). A signed `slt` loop test came from `(int)out < (int)pend`
  (`func_800771B4`).
- A goto-closed loop (`top:`/`cont:`) keeps the 0xFFFFFF/0xFF000000 masks out
  of the preheader (`func_80092CFC`); a switch on a call result in a
  goto-closed loop (`func_80067DBC`, see [frontend.md](frontend.md#switch-on-call)).
- Loop-depth weights without hoisting: put the body in `do { top: ... } while
  (0);` and close it from outside, `if (k == 0) goto top;`. The jump into the
  wrapper makes loop.c print "Loop at N ignored due to multiple entry points",
  so nothing is hoisted, while every reference in the body still counts
  double. With the `goto` inside the wrapper the phony loop is valid and its
  constants are hoisted. A `for (;;)` whose first conditional jump is not an
  exit is rotated (its head copied in front), which also ends in "multiple
  entry points" but with the head twice. In `func_80098C0C` the plain goto
  loop had the loaded word (3 refs over 8, 3750) below the scan pointer (8
  over 46, 5217); doubled they are 15000 and 9130, retail's order, with 0x5F,
  0x5B and 1 left in the body.
- The same wrapper with the test outside it (`stop: { do { body; s++; } while
  (0); if (s < 2) goto stop; }`) matched `func_80096BD8`'s two-triangle loop:
  a real `for`/`do` there hoisted the range test's constant and a table
  address retail keeps in the body, and the bare goto loop left the
  triangle counter, the 0xFFFFFF mask and the offset chain under-weighted
  (the mask's 13 refs are what put it in `t9` and, spilled, gave retail's
  0x80 frame). One wrapper over the whole body: a wrapper around part of it
  is a sched barrier and moves an if-arm whose join is outside it.
- A goto loop gave retail's constant order in `func_80089664` but loses the
  loop-depth weights. (`func_800706F8` was parked on the same symptom; its
  constants were literals, see [hoisted-literals](#hoisted-literals).)

**Examples.** `func_8005CB3C` (dat00/441E4), `func_8007FAC4` (dat00/62720), `func_8006DBBC` (dat00/55B4C),
`func_8003A158` (dat00/1DF40), `func_80032B00` (dat00/19078), `func_800771B4` (dat00/5BD60).

## <a id="let-it-reduce"></a>Let loop.c make the walking pointer

**Seen.** A draft with a hand-made walking pointer comes out the same size with
the counter and the pointer in each other's registers, or with extra induction
variables.

**Why.** loop.c makes the walking pointer (and an 8-byte frame) itself from an
indexed loop. A leaf with an 8-byte frame it never uses, a counter and a
pointer stepping through a table is `for (i = 0; i < n; i++) { p = table[i];
... }`.

**Change it.** Index the array and let loop.c reduce it. The hand-made `pp =
table; do { p = *pp; ...; pp++; } while (++i < n);` with `int pad[2]` gave
swapped registers. The same goes for a global read once before the loop: use
the global where it is needed and let the compiler hoist it. That also
decides registers: a local `base = G;` in front of a `while` is one pseudo
across the entry test and the loop and competes in global-alloc (it lost `a0`
to the mask, 5555 against 6666); `G` written at each use is loaded once for
the entry test (block-local, taken first) and loop.c's hoisted copy for the
body is tied to it, so the base has the first register and the mask the next
(`func_8008C078`). Every access
relative to the stepped pointers, steps in the `for` header (`i++, in += 0xC,
out += 0x48`) and no separate `p`/`q` removed extra induction variables
(`func_8004638C`). A fixed 64-entry loop written with an index
(`D_800BC790[i]`) gives the retail pointer loop with signed `slt` and no entry
test; a pointer loop gives `sltu` and a guard. Two pointers stepped together
(`0(s7)` for one field and `t5 = s7 + 2` for the rest) come from one walking
pointer, `e++`, not `e[i]`. A constant-zero register added to a
strength-reduced value (`addu v0, a3, t5`, `t5` = 0 throughout) is a local
holding 0 added in the source (`(k - 3) * 8 + ofs`). Typing records as structs
and writing plain indexed loops made loop.c produce the mixture of stepped
pointers and index a draft had spelled out by hand (`func_8007F548`: 85 asmdiff
lines to 33, `Rec7F548`). But the reverse is also seen: a stepped pointer
instead of an index (`*offsets++` instead of `offsets[j]` with `offsets = elem
+ 8`, whose giv init is a copy) is a biv with retail's register order, and
`(char *)(*offsets++ + (int)elem)` keeps the offset first (`func_8006D130`);
stepping `p += 2` instead of indexing `p[i * 2]`, `p[i * 2 + 1]` makes `p` the
biv and loses retail's preheader copy (`func_80070258`).

**Examples.** `func_8006B3CC` (dat00/51B54), `func_8004638C` (dat00/2A064), `func_8007F548` (dat00/62720),
`func_8006D130` (dat00/536B0), `func_80070258` (dat00/55B4C).

## <a id="index-or-step"></a>Indexing against stepping, by what retail shows

**Change it.** Match the giv retail has:
- A separate offset register per inner loop, the table slot reloaded in each
  pass (`lw v0,0(t8); addu a0,v0,t0`), is plain two-level indexing of typed
  pointer tables, `p = &D_800B80F8[i][j];`, one typed pointer per pool. A
  draft with `char *` pools and one hand-stepped offset reused by every loop
  was 16 bytes short and "blocked" on a copy preference (`func_800738C0`);
  `x0 = 0xF0 + j * 16` likewise for stepped coordinates.
- Inner-loop registers initialised from outer ones in the inner preheader
  (`move s3,s5; addiu s2,s7,0x200; move s1,s6`, each outer register stepped at
  the outer bottom) are two-dimensional indexing, `sc->z[i][j] =
  RotTransPers(&v, &sc->xy[i][j], ..)` with `tbl[i][j].vx` read three times,
  through one struct pointer to the scratchpad (`Scr *sc = (Scr *)0x1F800000`,
  retail's `lui fp`). The nine registers of that loop are what leaves four
  locals without a register (reloads through `t8`), in declaration order. A
  draft with hand-stepped `xb`, `zb`, `pp` pointers was 6 words short and 290
  lines off (`func_800953D4`).
- Indexing from a base (`POLY_FT4 *p = b + i;`) keeps one base register;
  stepping `p++` splits off a second derived pointer, which made one loop 8
  bytes too big (`func_800833D4`, `func_800733D8`, `func_80098B7C`).
- A field at a fixed offset inside a loop over records can need a stepped
  pointer (`for (i = 0, p = base; ...; i++, p += 0x18) p->f`): `base + i * 0x18
  + 0x14` folds the offset into the symbol's addend and comes out a word short.
  Elsewhere `i * 0x2C + D` rather than a pointer stepped by 0x2C gave retail's
  giv and its placement after the hoisted constants (`func_8009A550`). Both
  shapes occur.
- A call argument in one register and the same record's stores at negative
  offsets from a second register that points at the *last* field stored
  (`jal SetSprt` on `s5`, `sb -2(s0); sb -1(s0); sb 0(s0)`) is one typed
  pointer stepped in the `for` header (`for (j = 0; j < 32; j++, sp++) {
  SetSprt(sp); ... sp->r0 = ..; }`): the pointer stays a biv because of the
  calls, its field addresses are reduced and combined onto the last one. Two
  hand-stepped pointers, or `&r->arr[j]`, do not give it (`func_800403B8`).
  All increments in the header, in retail's order (`i++, col++, v += 2, pt++,
  q += 0x14`), also put `i++` at the top of the body (`func_8003F860`).
- `q = p + i * 0x1B8` inside the body keeps `q` at the block start; `q +=
  0x1B8` in the `for` gave a pointer biased by the last offset.
- Two packets per pass with stores at `0x20/0x24/0x28` off a register that is
  the prim pointer minus one record, beside the pointer itself: one pointer
  stepped twice (`q->..; q++; q->..; addPrims(ot, q - 1, q); q++;`). `q - 1`
  is the giv that is reduced and the field addresses combine with it; two
  hand-stepped pointers `p = q - 0x18` made loop.c add a third register and
  came out 7 words long (`func_800424F0`).
- `q = p + 8;` then `q + i * 8` puts the `+8` in the giv's initial value; `p +
  i * 8 + 8` leaves an `addu` in the loop.
- When retail keeps two stepping offsets (one starting at `17 * size`), the
  source has a second counter: `for (i = 0, j = 17; i < 17; i++, j++)` with
  `tab[j]`; `tab[i + 17]` folds `17 * size` into each displacement. Index at
  each use (`tab[j].f16 = ...`), not through `p = &tab[j]` (`func_8008B4A0`).
- `gte_stsxy3c(w + (i * 4 + 0x48))` gives offset registers stepped by 12 and
  added to `w` at each use; `w + i * 4 + 0x48` gives one pointer giv; likewise
  `o + (k * 32 + i * 8) + 0x254`.
- `t->y0 = 0x190 - i * 8` gave retail's hoisted start value in a saved
  register, where a separate decremented `y` did not (`func_8007C7A4`, draft).
- `SPW(3) + j * SPW(8)` (reduced by loop.c) gave retail's hoisted loads and
  moves in a search loop over scratch words; `XY16 *w = (XY16 *)s; w[i].x` kept
  one pointer and hoisted the global loads, where a walking pointer or
  `short *` did not.
- Retail recomputing `sll v1,j,4; addiu v0,v1,0x3C; addu v0,q,v0` in each
  pass while another giv of the same record is stepped: the prim is taken by
  address, `l = &q->l[0][j]; l->tag = ..; l->c = ..;`. The field offset then
  stays inside the index sum, a short-lived giv that loop.c finds not worth
  reducing; `q->l[0][j].tag = ..` folds to `(q + j*16) + 0x3C` and joins the
  long-lived giv of `q->v[j*2]` (`func_80028BB4`). A variable used
  for two jobs (`k = j * 2` here, the inner counter of later loops) is set
  more than once, so it is no giv: `q->v[k + 1]` stays `addiu; sll; addu`
  per pass as retail has it, where a `k` used only here was reduced.
- `lw v1,252(t2)` with `t2` loaded from the base and stepped by 4 next to
  `i++` is `base[i + 0x3F]`: the sum folds to `(base + i*4) + 252`, the
  inner giv is reduced and the offset stays. A hand-stepped `pa` with
  `pa[0x3F]` reduces to its own `base + 252` register with offset 0. The
  same for `-20..0(a1)` from one register stepped at the loop top: an index
  stepped there, `k += 6; base[k - 5] .. base[k]` (a stepped pointer keeps
  the pointer for `[0]` and makes a second register for the rest). In the
  same loop `(yv << 16)` stayed `sll` per use, with `yv = t5 - 0x66` in the
  body, because `yv` is set again in one arm (`yv = (ys + 2) << 16`); a
  `(short)` cast on each use does not stop the giv, and a second copy of
  the biv step in each arm is not cross-jumped (`func_8003B700`, parked).
- Typed record arrays fold prim offsets like retail:
  `&((Obj8564 *)D_800B8564)[i]` then `&b->f3[D_800B7E14]` gives `b + (E14 *
  0x14 + 0x68)`; byte arithmetic folds the 0x68 into each store's offset.
- A loop that reads fields at fixed offsets from a stepped pointer is a struct
  with named fields, written in retail's store order: the field stored first
  decides the offset taken as the giv base (`func_80036514`, base moved to
  `r + 4` once `b` was written before `a`).
- A copied bound (`addu t1,v1,zero` before a loop) is `m = n;` with `m` as the
  bound. One pointer variable per loop (`p = G; p += K;`) lets each loop use
  `$v0` while a shared counter stays in `$a0` (`func_800352D0`).
- Index everything by the counter before trying stepped variables: in
  `func_80090D58` `D_800BC230[i]`, `D_800AF288[i].r`, `xs[i]` and
  `&D_800B7E30[n][i * 2]` / `[i * 2 + 1]` gave retail's five givs (two of them
  spilled), their preheader order and their increments at the head of the
  last block in one compile; five hand-stepped variables had left 40 lines.
  *Earlier belief:* that `func_8006E824` was a mix of `i`-indexed arrays and
  stepped pointers; its outer loop is a goto loop ([goto-loop](#goto-loop)).
- Read retail's registers as indexed or stepped one by one, not per loop.
  A record pointer whose register sits at the last field's offset with
  negative offsets (`addiu t0,v1,38`, `-6(t0)`, `-2(t0)`, `0(t0)`) is a stepped
  pointer used only in addresses (`nd = base + 1; ... nd++`); a row pointer
  kept as is for offset 0 plus a second register at `+4` for the other fields
  is a stepped pointer used directly (`out++`); retail's step order `i, out+4,
  out, nd` came from `for (...; i++, out++, nd++)` (`func_800436D8`). An outer
  giv retail uses inside the inner loop with no preheader copy, next to one
  that is copied (`move s6,s4`), was a hand-stepped offset (`xo += 0x44` after
  the inner loop) beside an indexed `SC->z[i][k]` (`func_80096BD8`).

## <a id="dest-reg-giv"></a>Address givs and DEST_REG givs

**Why.** A stepped pointer used only in addresses is an eliminated biv: its
address givs are combined into one reduced register at the offset of one of
the stores (`addiu a2,a0,0x58`, offsets negative from it). A pointer computed
in the body and assigned to a variable (`char *q = p + i * 0x28;`) is a
DEST_REG giv: its preheader copy is its initial value and the parameter shares
its register.

**Change it.** Retail's `move a2,a0` in the preheader with the offsets kept is
a DEST_REG giv (`func_80032290`). `x + i * 5` in a loop is a giv whose initial
value copies the parameter in the preheader, which was retail's "copy of x in
another register" (`func_80036E14`, where `p++` gave the `p + 10` base of the
reduced address giv). `sp = d + i * 8` in a loop gives retail's preheader
`move` (`func_80032608`, parked). A constant offset belongs in a DEST_REG giv
(`o = m * 40 + 0x38`), with one pointer for the paired stores. An invariant
written inside the inner loop (`int *q = e + 1;`) is hoisted behind the guard
and becomes the base of the address giv (`addiu s0,v0,4` then `lw 0(s0)`);
written outside, the offset is folded into the giv. Reading the record pointer
inside the inner loop as its first statement moved its load into the
preheader after the `blez` guard and gave retail's size, where the same read
before the loop was one word short (`func_80161CB8`).

A `move` of the loop bound in the preheader (`blez a3` on the guard load,
then `move a1,a3` and `slt v0,s3,a1` in the loop) is `if (G > 0) { n = G; i
= 0; do { ... i++; } while (i < n); }`: cse turns the second read of `G`
into a copy of the guard's register (`func_800352D0` in 1CEC8.c). A plain
`for (i = 0; i < G; i++)` can give the same guard and `move`: in
`func_8002BB48` it did once the stores before the loop were chained
assignments and the frame was right, and the do-while form was then a word
off. Try both.

Retail's `li v1,N` before the `la` of a table's last element in a
count-down clearing loop is `for (i = N; i >= 0; i--) T[i] = 0;` on the table's
first symbol; a stepped pointer set before the loop puts the `la` first
(`func_80098C0C`). Seven registers stepped at the loop bottom next to the
counter, initialised after it in the preheader, are givs of one counter, not
variables (`func_8009BE7C`).

Retail's `move s0,s4` and `li s2,-7` in a preheader with `addu a2,s1,s2`
(x0 plus step) recomputed in each arm of the body came from `q = s4 + i *
0x3C;` and `dx = i * 40 - 7;` assigned at the top of the body; as stepped
variables (`q += 0x3C; dx += 40;`) the two arms' `x0 + dx` were combined and
reduced into one register initialised to `x0 - 7`, and `q`'s address givs
were rebased on the frame pointer (`func_8003B700`, draft). Writing the
invariants of that loop inline (`(cy - 0xE) << 16` in the store, not a
local set before the loop) made them movables that used up the hoisting
budget, so the `/ 10` constant stayed in the loop as in retail.

**Examples.** `func_80032290` (dat00/19078), `func_80036E14` (dat00/1DF40), `func_80161CB8` (dat01/1CA4).

## <a id="array-in-register"></a>An int-array index forces the symbol into a register

**Seen.** Retail's `lui at; addu at,at,s1; sw %lo(sym+4)(at)` with only
`i * 12` reduced; the build hoists the symbol and reduces the address to a
pointer.

**Why.** `D_801DF518[i * 3 + 1] = 1` (or a second symbol `D_801DF51C[i * 3]`)
expands with the symbol in a pseudo; loop.c hoists it (life 1) and the address
becomes a reduced pointer. A field of an array declared as structs is `(plus
reg (const sym+4))` inside the store, and there is nothing to hoist.

**Change it.** Declare the array as structs and store the field:
`D_801DF518[i].b = 1`; the first word of the record stays
`((int *)D_801DF518)[i * 3]` (a reduced pointer, as retail). Three byte stores
`D_800BCD90[i*4 + k]` reduced to three pointer givs; as `Rgb4 D_800BCD90[]`
(`.r`, `.g`, `.b`) the three addresses share one `mult` and loop.c reduces that
alone.

*Earlier belief:* these functions were blamed on the hoisting budget.

**Examples.** `func_801CF00C` (main/6E80), `func_80068F54` (dat00/50DC8), `func_80163168` (dat01/2FDC), `func_8009480C` (dat00/70DCC).

## <a id="combined-givs"></a>When a giv is reduced

**Why.** Two givs of the same form combine (benefit 2 + 2, minus add cost 2)
and are reduced; one alone prints "0 vs 94" and is not. A giv's benefit
depends on its lifetime: the `(i + 1) << 4` giv is reduced when the base global
is loaded between the shift and the add (lifetime 2) and "not worth while, 62
vs 95" when the base is read into a variable before the shift (lifetime 1).

A giv built on another giv adds that one's benefit (`(j - 11) * 40` prints
2, 4, 8, 10 along its chain), so only a bare `j - K` falls short. Retail
having a stepped `j - 16` register means the expression is written out in two
blocks that cse cannot join: in `func_8009BE7C` once in the else arm of the
CLUT (`((j - 16) * 16 + 0x100) >> 4`, whose `* 16` giv then combines with the
other arm's `j * 16`) and once in the third position arm. A `k = j - 16`
variable used in one place stays `addiu k,j,-16` in the body. The preheader
lists giv initial values in reverse order of their first use in the body,
which tells where each expression sits.

**Examples.** `func_800962B4` (dat00/70DCC, two `i + 1` givs reduced to retail's `li s5,1`).

## <a id="biv-elimination"></a>A counter shared with other code is never eliminated

**Why.** loop.c only eliminates a biv that is dead after the loop; a
function-level `t` also used in another case counts as live.

**Change it.** Give the loop its own counter (`buf[n]`, `n` used nowhere else):
loop.c then eliminates `n`, reduces `&buf[n]` to a pointer and compares it
with a hoisted `sp+96`, as retail does. The reverse: `for (i = 0; i < 4; i++,
n++)` kept `n` as a live register with retail's `blez n` guard on the next
loop, where `n++` in the body let loop.c replace `n` by its final value. To
stop loop.c reducing `i * 0x60`, test through the expression and copy after:
`if (!(*(int *)(D + i * 0x60) & 0x100)) continue; r = (int *)(D + i * 0x60);`
gave retail's `move s1,v1`; and `if (arr[i].flags & 0x100) { b = &arr[i]; ...`
gives `addu v1,...; lw v0,0x48(v1); ... move s3,v1`.

**Examples.** `func_80070C38` (dat00/588E8, 10 to 5 words).

## <a id="for-ref"></a>`for` against a guarded `do`

**Why.** A `for` loop gives its counter one more reference than `i = 0; if (n >
0) do { } while (++i < n);`: the copy of the exit test at the loop entry still
counts when the references are taken, though it is folded to `blez n`
afterwards. That one reference can decide the counter against a pointer giv of
equal references, and the duplicated test can cost a frame slot
([frame.md](frame.md#use-reg)).

**Change it.** Constants and loads after the loop guard mean `if (n != 0) {
init; do { ... } while (...); }` with the initialising statements inside the
`if` (`func_80085CF0`, `func_8009B53C`).

**Examples.** `func_80070258` (dat00/55B4C, the `for` form also needed no padding local).

## <a id="bounds"></a>Loop bounds

**Change it.**
- `int n = 0x35C; while (i < n) { i++; ... }` keeps an up-counter compared with
  a register; a literal bound lets the loop be reduced to a pointer compare or
  a count-down (`func_801D03E4`).
- `n = 16; for (; i < n; i++)` reproduced retail's unfolded guard (`li t0,16;
  beqz`) and its extra frame slot (`func_8006D664`, draft).
- `unsigned n = X; ... i < n + 1` matched where `i <= X` and `i < X + 1` did not
  (`func_8005ECA4`, `func_8005ED58`).
- An array declared without a size (`extern char X[]`) is not strength-reduced
  to a pointer in a loop; a sized one is (`func_8005EDB4`).
- A loop retail tests at the top and at the bottom on different conditions is
  `do { if (i < 0) break; ... } while (v != 0);`.
- A string copy with a second pointer (`move a0, v1`) and the index reset in
  the delay slot of the entry test is `for (k = 0; s[k] != 0; k++) d[k] =
  s[k];`, not `while (*s) d[k++] = *s++;`.
- A copy pointer for a scan loop: `q = p; for (i = 0; i < 0x40;) { c = *q++; if
  (!c) break; ... }` with `(char *)g + (c << 3)` in that operand order
  (`func_80036190`).
- A search loop whose only exit is a `return` from inside it, with a value
  computed in the delay slot, is `for (...) { if (...) return i + K; }` with
  nothing after the loop.
