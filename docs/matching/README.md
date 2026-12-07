# Matching notes

How GCC 2.7.2 `cc1 -O2` (with maspsx as the assembler) turns C into the bytes
retail has, written as rules you can look up by symptom. This file is the only
one to read before starting; open a rule file when the index sends you there.
The same compiler built the other Ace Combat PS1 games, so the rules carry over.

## The method

When a draft has retail's size and only registers or instruction order differ,
the compiler can say why. `cc1` writes its RTL after each pass, with the
numbers its allocators and scheduler decide on. Find the number that decides
the difference, then change the source so the number comes out the other way.
Guessing source forms took ten compiles where a dump took minutes; drafts that
two or three passes of trial had left at 2 to 24 words matched this way in
under thirty compiles.

1. `tools/trycc.py` (or `tools/asmdiff.py` for anything large: aligned diff, last
   line gives trycc's word count, sizes and how many lines differ in registers only)
   for the differing words.
2. Retail's assembly at those words. Name retail's registers by what they hold.
   The question is always "which of these two came first", in a register order
   or in an insn order.
3. Decide which pass owns the difference (next section), and read that pass's
   dump: what the two values' numbers are, and which number can move.
4. Change the source, and check the number moved before checking the bytes.

`tools/ccdump.py cand.c [-p dat00] -G 8 <cmd>` runs the compile and prints the useful part
(`-p` takes the program as in `trycc.py`; the compile is the same for all three):

| Command | Shows | For |
|---|---|---|
| `rank` | local-alloc order (block-local pseudos), then global-alloc order: pseudo, refs, life, priority, register | [global-alloc.md](global-alloc.md) |
| `conflicts N` | pseudo N's register, refs, life, priority and its conflicts with their registers | global-alloc, local-alloc |
| `order` | insn order before and after sched1 | [sched.md](sched.md) |
| `sched [TEXT]` | sched1's log: ready lists, priorities (`17 (0x11)`), "launching X before Y" | sched.md |
| `sched2 [TEXT]` | the same for sched2, the pass after reload | sched.md |
| `insns PASS N` | one insn per line with its dependences and loop notes | any pass |
| `loop` | loop.c: hoisted invariants, bivs, givs, "not desirable" | [loop.md](loop.md) |
| `raw LETTER [N]` | one dump unchanged, by cc1's `-d` letter (`j s L t f c S l g R J d r`) | `.cse2`, `.jump2`, `.dbr`, `.rtl` |
| `keep DIR` | every dump (`.jump .cse .loop .cse2 .flow .combine .sched .lreg .greg .sched2 .jump2 .dbr .rtl`) | reading by hand |

By hand: `cc1 -O2 -G8 -dl -dg -dS x.i` writes `.lreg` ("Register N used R
times across L insns"), `.greg` (conflicts, spills, every pseudo's register)
and `.sched`; `-dR` sched2's log; `-dc` `.combine`; `-dL` `.loop`.

Two other tools save most of the work before any dump:
`tools/siblings.py <func>` ranks the functions already in C that look most like
the one you have (and their twins in the other programs); copying a matched
sibling's form is the cheapest fix there is.
`tools/dataref.py --structs -p dat00` proposes typedefs for strided records and
runs; most alias problems are a record that should be a struct.
`tools/structs.py offsets` maps a record the C reaches through raw offsets, and
`retype` rewrites it to fields, keeping only what compiles the same.

## Which pass owns it

- **The same instructions in another order, inside one block**: sched1
  (`order`, `sched`, `insns sched`). A block runs from a label or branch to the
  next; a call does not end it. Also read [alias.md](alias.md): whether a load
  may pass a store is decided there.
- **The order of constants and copies in front of a loop**: loop.c (`loop`),
  then sched1 on that preheader block.
- **Two values in each other's `t`/`s` registers across a loop or a call**:
  global-alloc (`rank`), unless one of them is block-local
  ([local-alloc.md](local-alloc.md#which-pseudos)).
- **Two short-lived values in each other's `v0`/`v1`/`a0` inside one block**:
  local-alloc, which follows the insn order sched1 left.
- **A scalar global reloaded, or not, in a loop**: loop.c's invariant test and
  the alias class of the stores, not the allocator.
- **A global reloaded, or not, after a store; a load above or below a store**:
  [alias.md](alias.md), then [cse.md](cse.md).
- **An address in a saved register where retail recomputes it, or the
  reverse**: [cse.md](cse.md).
- **A `nop` or a different instruction in a delay slot; a tail merged or
  not**: [jump-reorg.md](jump-reorg.md).
- **Operands in the other order, an extension, a `mult` against shifts, a
  compare tree**: [frontend.md](frontend.md), before any dump.
- **Frame size**: [frame.md](frame.md), first.
- **`$gp` against `lui`, volatile**: [data.md](data.md),
  [assembler.md](assembler.md).

## Symptom index

| What `asmdiff` shows | Look at |
|---|---|
| Frame 8 bytes larger (or smaller) than retail, no instruction uses it | [frame.md#use-reg](frame.md#use-reg), [frame.md#dead-pseudo](frame.md#dead-pseudo) |
| Frame bigger than anything the function touches | [frame.md#unused-locals](frame.md#unused-locals) |
| Frame 16 bytes larger around a struct-returning call | [frontend.md#prototypes](frontend.md#prototypes) |
| Frame 8/16 bytes larger, same spill slots, unused bytes above them | [frame.md#use-slots](frame.md#use-slots) |
| `sw t0,N(sp)` / `lw t0,N(sp)` around a `jal`; one caller-save slot more than retail | [frame.md#caller-saves](frame.md#caller-saves) |
| Locals or spill slots at other offsets | [frame.md#slot-order](frame.md#slot-order), [frame.md#spills](frame.md#spills) |
| `lw/sw` traffic through one temporary, constants rebuilt at each use | [frame.md#spills](frame.md#spills), [frame.md#spill-regs](frame.md#spill-regs) |
| Function N words short or long, blocks look right | [frontend.md#prototypes](frontend.md#prototypes), [local-alloc.md#short-draft](local-alloc.md#short-draft), [loop.md#let-it-reduce](loop.md#let-it-reduce), [jump-reorg.md#cross-jump](jump-reorg.md#cross-jump) |
| One word differs and it is a branch | [jump-reorg.md#return-block](jump-reorg.md#return-block) |
| A then-block (or a loop's `return 0` block) placed after its else-chain, entered by the inverted branch | [jump-reorg.md#else-break](jump-reorg.md#else-break) |
| 0 asmdiff lines but `trycc` still differs by a word | [jump-reorg.md](jump-reorg.md) (branch targets) |
| `nop` in a delay slot where the build has an instruction (before the exit or at a loop bottom) | [jump-reorg.md#int-return](jump-reorg.md#int-return) |
| Delay slot filled with another instruction than retail's | [jump-reorg.md#slot-source](jump-reorg.md#slot-source), [jump-reorg.md#what-moves](jump-reorg.md#what-moves), [sched.md#load-delay](sched.md#load-delay) |
| A store retail has in a `jal` slot, or a `nop` after a store before a call | [jump-reorg.md#what-moves](jump-reorg.md#what-moves) |
| One shared tail where retail has two, or the reverse | [jump-reorg.md#cross-jump](jump-reorg.md#cross-jump), [jump-reorg.md#keep-apart](jump-reorg.md#keep-apart) |
| Default constant loaded before the test; `li` pair before a store | [jump-reorg.md#two-constants](jump-reorg.md#two-constants) |
| `slt` into the result where retail branches, or the reverse | [jump-reorg.md#store-flag](jump-reorg.md#store-flag) |
| `v0 = K` of a return hoisted above a test or in another block | [jump-reorg.md#return-block](jump-reorg.md#return-block) |
| Switch compare tree differs; tree against jump table | [frontend.md#switch](frontend.md#switch) |
| Switch selector loaded in another place; `move a1,a0` before a switch | [frontend.md#switch-on-call](frontend.md#switch-on-call), [frontend.md#entry-move](frontend.md#entry-move) |
| Parameters moved to `t` registers at entry past a free argument register | [global-alloc.md#dead-param-use](global-alloc.md#dead-param-use) |
| Extra or missing `move` at entry | [frontend.md#entry-move](frontend.md#entry-move), [global-alloc.md#param-in-place](global-alloc.md#param-in-place) |
| Stray `li a0`/`lw a3` before a `jal`; `andi 0xff` after every call | [frontend.md#prototypes](frontend.md#prototypes) |
| Sign/zero extension dropped or added; `lhu` for `lh` | [frontend.md#widths](frontend.md#widths), [cse.md#combine-zext](cse.md#combine-zext) |
| `sll 16; sra 16` kept apart from the shift before it; a division's sign from the half-shifted value | [cse.md#shift-in-place](cse.md#shift-in-place) |
| `addu` operands in the other order | [frontend.md#add-order](frontend.md#add-order) |
| A constant added to the other operand of a sum | [frontend.md#reassociation](frontend.md#reassociation) |
| Shifts where retail has `mult`; a value in a fresh register instead of in place | [frontend.md#split-statements](frontend.md#split-statements) |
| `srav; andi` for `sllv; and`; `beqz` for a compare with a held 1 | [frontend.md#bit-tests](frontend.md#bit-tests) |
| Mask constants of a prim link in each other's registers | [frontend.md#addprim](frontend.md#addprim), [loop.md#memory-clobber](loop.md#memory-clobber) |
| One word off at a `negu` | [frontend.md#abs](frontend.md#abs) |
| Field stores in another order (prims, sprites) | [sched.md#macro-order](sched.md#macro-order), [frontend.md#chained](frontend.md#chained) |
| Word ops where retail reads part of a word, or the reverse | [frontend.md#bitfields](frontend.md#bitfields) |
| A `nop` after a load with a movable insn just above the load | [sched.md#anchors](sched.md#anchors) |
| Load scheduled earlier than retail (above a store) | [alias.md#plain-store-holds-load](alias.md#plain-store-holds-load), [alias.md#array-vs-scalar](alias.md#array-vs-scalar), [sched.md#anchors](sched.md#anchors) |
| Global scalar stores all above an `addPrim` where retail has them inside it; link registers one off | [alias.md#plain-load-held](alias.md#plain-load-held) |
| Load scheduled later than retail (below a store) | [alias.md#struct-store-lets-load-rise](alias.md#struct-store-lets-load-rise), [alias.md#fixed-address](alias.md#fixed-address), [alias.md#stack-args](alias.md#stack-args) |
| Loads reordered or hoisted after retyping an access to a struct member; registers change with `->a.b` vs a pointer to the member | [alias.md#retype-member](alias.md#retype-member) |
| Global reloaded after a store where retail is not, or the reverse | [alias.md](alias.md), [cse.md#keep-value](cse.md#keep-value), [data.md#volatile](data.md#volatile) |
| A value re-read right after its store; `lhu; sll; sra` | [data.md#volatile](data.md#volatile), [alias.md#bytes](alias.md#bytes) |
| Instructions of one block in another order | [sched.md#model](sched.md#model), [sched.md#raise](sched.md#raise), [sched.md#source-order](sched.md#source-order) |
| Temporaries packed at their use where retail computes them early, or the reverse | [sched.md#raise](sched.md#raise), [sched.md#multiset](sched.md#multiset) |
| `i = 0` or a constant in another place among argument setup | [sched.md#no-consumer](sched.md#no-consumer), [sched.md#calls](sched.md#calls) |
| `move s0,v0` after a call in another place | [sched.md#call-result](sched.md#call-result) |
| `li` and stores interleaved differently; prologue saves in another order | [sched.md#sched2](sched.md#sched2) |
| `sw; li; lw` where the build has `li; sw; lw`, and the frame has an unused slot | [sched.md#use-gap](sched.md#use-gap) |
| Constant hoisted out of a loop that retail loads inside, or the reverse | [loop.md#budget](loop.md#budget), [loop.md#what-is-hoisted](loop.md#what-is-hoisted), [loop.md#set-twice](loop.md#set-twice), [loop.md#goto-loop](loop.md#goto-loop) |
| Constants in front of a loop in another order | [loop.md#preheader](loop.md#preheader), [loop.md#budget](loop.md#budget) |
| Pointer or offset stepped before/after `i++`; giv init before/after the constants | [loop.md#giv-steps](loop.md#giv-steps) |
| Extra or missing stepped pointer; counter not eliminated | [loop.md#let-it-reduce](loop.md#let-it-reduce), [loop.md#index-or-step](loop.md#index-or-step), [loop.md#biv-elimination](loop.md#biv-elimination) |
| `lui at; addu at; sw %lo(sym+k)(at)` in a loop where the build hoists the symbol | [loop.md#array-in-register](loop.md#array-in-register) |
| `move` in a preheader (a copy of a parameter, bound or base) | [loop.md#dest-reg-giv](loop.md#dest-reg-giv), [cse.md#cse2-loop-notes](cse.md#cse2-loop-notes) |
| Global reloaded in every pass of a loop | [loop.md#memory-clobber](loop.md#memory-clobber), [loop.md#what-is-hoisted](loop.md#what-is-hoisted) |
| Two registers swapped inside a loop | [global-alloc.md#rank](global-alloc.md#rank), [loop.md#let-it-reduce](loop.md#let-it-reduce), [global-alloc.md#reuse](global-alloc.md#reuse) |
| Loop counter and later values one register up, past registers that hold low-ranked `int` locals | [global-alloc.md#reread-field](global-alloc.md#reread-field) |
| Two saved registers swapped across calls | [global-alloc.md#rank](global-alloc.md#rank), [global-alloc.md#phony-loop](global-alloc.md#phony-loop), [global-alloc.md#life](global-alloc.md#life), [local-alloc.md#which-pseudos](local-alloc.md#which-pseudos) |
| `la sN,sym` or a constant in a saved register, placed after the last call | [global-alloc.md#set-before-call](global-alloc.md#set-before-call) |
| Two short values swapped in `v0`/`v1`/`a0` | [local-alloc.md#order](local-alloc.md#order), [local-alloc.md#one-per-role](local-alloc.md#one-per-role), [local-alloc.md#store-runs](local-alloc.md#store-runs) |
| An operation in place in retail, into a fresh register in the build | [local-alloc.md#ties](local-alloc.md#ties) |
| A value in the register an argument arrived in | [local-alloc.md#preference](local-alloc.md#preference), [cse.md#copy-swap](cse.md#copy-swap), [global-alloc.md#entry-live](global-alloc.md#entry-live) |
| A constant kept in a saved register | [global-alloc.md#constants](global-alloc.md#constants), [loop.md#hoisted-literals](loop.md#hoisted-literals) |
| A test reads the other of two equal registers | [cse.md#class-head](cse.md#class-head) |
| A list walk reads `p->next` through the copy (`lw v1,4(a0)` for `lw v1,4(v1)`) | [cse.md#class-head](cse.md#class-head) |
| An address computed into the base pointer's register where retail computes it into the cursor's and copies; the copy and a derived address in the other order | [cse.md#base-and-cursor](cse.md#base-and-cursor) |
| A stack argument stored before the jal where retail has it in the delay slot | [frontend.md#call-args](frontend.md#call-args) |
| Address kept in an `s` register where retail recomputes it (or the reverse) | [cse.md#same-symbol-twice](cse.md#same-symbol-twice), [cse.md#recompute-address](cse.md#recompute-address), [cse.md#extended-block](cse.md#extended-block) |
| `la sym+K` and offsets from it, or full `lui/addiu` pairs | [cse.md#extended-block](cse.md#extended-block), [cse.md#related-values](cse.md#related-values) |
| `sw v0,0(a0)` where retail has `lui at; sw v0,K(at)` | [cse.md#constant-address-pseudo](cse.md#constant-address-pseudo) |
| A copy retail has twice, the build once (or folded into an argument) | [cse.md#combine-arg](cse.md#combine-arg) |
| `$gp` access where retail uses `lui`, or the reverse | [data.md#gp](data.md#gp), [data.md#per-unit](data.md#per-unit), [assembler.md#indexed-gp](assembler.md#indexed-gp) |
| An array of 8 bytes or less in `.data`, reached with `lui`, in a `-G8` unit | [data.md#unsized-small](data.md#unsized-small) |
| A member's address as the base register, its neighbours at negative offsets (`la a1,sym+4`, `-4(a1)`) | [cse.md#related-values](cse.md#related-values) |
| An extra load-delay `nop` after an indexed load | [assembler.md#indexed-gp](assembler.md#indexed-gp) |
| `bnez; break 7` after a divide | [assembler.md#divide](assembler.md#divide) |
| Struct copy: loads all before stores, or `lwl`/`lwr` | [frontend.md#copies](frontend.md#copies), [alias.md#blkmode](alias.md#blkmode) |
| A body that is a callee's body plus more; three identical arms | [frontend.md#inline](frontend.md#inline) |
| Trapping `add`, data words, `$t`-only code with no frame | [assembler.md#not-compiled](assembler.md#not-compiled) |
| A large function hundreds of lines off | [large-functions.md](large-functions.md) |
| Nothing above fits | [unsolved.md](unsolved.md) |

## Cheap things first

Before any dump, on the first compile:

- **Write the plain C first** and check the obvious: an `int` function that
  falls off its end (a `nop` before the exit), `short` or `unsigned char`
  parameters and locals where values are only stored narrow, `abs()` for a
  magnitude, the SDK macro (`addPrim`, `setXY0`) instead of its expansion.
- **A sibling's or twin's form**: `tools/siblings.py <func>`; check the twin in
  the other programs (`tools/twins.py`).
- **The prototype**: the callee's real argument count and return type
  (callers' use of `v0`, other callers' argument setup, `tools/ghidra.py
  <program> --check-protos` as a lead). A wrong prototype moves registers in
  the caller.
- **Records as structs**: a struct type for a record or a scratchpad save
  buffer decides most load/store order ([alias.md](alias.md)).
- **Read retail at the differing words**, not an old note about the function:
  notes often name a symptom of something else.
- **Statement order and the permuter** for a long run of stores or
  initialisers: `tools/permute.py` (see `docs/workflow.md`) often finds the one
  statement that moves; then write what it found the way a programmer would.

## Files

| File | Owner |
|---|---|
| [sched.md](sched.md) | sched1 and sched2: priorities, raises, ties, anchors |
| [alias.md](alias.md) | which memory accesses may pass which (MEM_IN_STRUCT, bytes, BLKmode) |
| [cse.md](cse.md) | cse, cse2 and combine: addresses kept or recomputed, copies |
| [loop.md](loop.md) | loop.c: preheader, hoisting budget, givs and bivs, goto loops |
| [local-alloc.md](local-alloc.md) | block-local register allocation |
| [global-alloc.md](global-alloc.md) | cross-block allocation: rank, refs, life, reuse |
| [jump-reorg.md](jump-reorg.md) | jump, cross-jumping, delay slots, `int` returns |
| [frontend.md](frontend.md) | expression forms, types, prototypes, switches, macros, inlines |
| [frame.md](frame.md) | frame size, slot order, spills |
| [data.md](data.md) | declarations, `$gp`, volatile, read-only data |
| [assembler.md](assembler.md) | maspsx, the divide check, GTE macros, hand-written code |
| [large-functions.md](large-functions.md) | method for functions over 1 KB |
| [unsolved.md](unsolved.md) | blockers no source form has reversed yet |

Each rule is an entry with an anchor: what you see, why the compiler does it,
the source forms that change it, and functions matched that way.

## Keeping these notes

- A new rule goes into its rule file as an entry (or corrects the existing
  entry in place, keeping one "earlier belief" line if the wrong version is
  tempting). Add an index row above if it is a new symptom.
- A blocker nobody has reversed goes into [unsolved.md](unsolved.md); remove it
  when the function matches.
- Never append pass-by-pass sections to the rule files; examples name
  functions, not batches.
