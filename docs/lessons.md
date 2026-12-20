# Lessons for the next game

What this project had to discover, stated so that the next decompilation in
the series can start from it. Details and evidence are in the documents named.

## Setup

- Identify the toolchain from the binary before writing C: the SDK's version
  stamps in the data, the compiler's prologue and delay-slot habits. Here it
  was GCC 2.7.2 with Sony's assembler, which maspsx emulates
  (`docs/toolchain.md`).
- Build the period compiler from source rather than trusting a prebuilt one;
  it is a few minutes and removes a variable. Name it in the project file
  (`[build] compiler`) so every tool compiles with it: Ace Combat 3 is GCC
  2.8.1, and its first functions were matched with the tools' 2.7.2 default
  overridden by hand until they read it.
- Date the assembler from the image too: an address of small data formed
  with `addiu r,$gp` means ASPSX 2.80 or later (maspsx's `--aspsx-version`
  2.80 and up), proven in C on Ace Combat 3.
- Count the `break`s against the `div`s before choosing where division is
  expanded with its checks: per unit in Ace Combat 2, every unit (game and
  SDK) in Ace Combat 3 (`docs/toolchain.md`, "Division checks").
- Get a byte-identical build from pure assembly first, then convert. Every
  commit stays green and progress is measured, not asserted.
- Check C with a modern compiler before the period one. GCC 2.7.2 segfaults on
  undeclared names and missing prototypes instead of reporting them.
- Decide the licence when the repository is made. Ace Combat 2 had none
  until its tools were mostly written, which meant nobody else could reuse
  them. They are MIT now
  (`tools/LICENSE`), kept in the game's repository: split the tools into
  their own repository when the second game starts and shows which parts
  are general, not before. Check a reference project's licence before
  reading it into drafts (sotn-decomp's AGPL-3.0 means read, never copy).
- Describe the game once, in `stagecoach.toml` (README, "Starting a new
  game"), and have every tool read it through `project.py`; give a tool a
  game-specific step as a hook in the game repository, not a table in the
  tool. Ace Combat 2's tools grew a copy of the program list, load addresses
  and release names each, and the copies drifted: one tool's code ranges ran
  on to `$gp` and took in the data that another's stopped short of.

## Layout

- Find where code really starts: an empty `jr ra; nop` function can hide as
  the delay slot of something else (`docs/executable.md`).
- The linker laid sections out per object in link order — read-only data
  first here — so each unit's slice of read-only data and bss can be found by
  which code references it.
- Only one unit was built with a small-data threshold. Applying `-G` globally
  breaks the data; set it per file, and undo GCC 2.7.2's deferral of function
  bodies under `-G` (`tools/ungpopt.py`).
  GCC 2.8.1 does not defer them: its output under `-G8` keeps each body in
  place, and `ungpopt.py` must stay out of its build (it refuses, finding
  text after the last body). Seen on Ace Combat 3, whose retail `-G8`
  objects nonetheless have every literal before every jump table: the
  compiler that built them deferred (`docs/toolchain.md`, "The small-data
  threshold").
- Measure `-G` per release and per program, not once for the game. Ace
  Combat 3's boot program is `-G8` in Japan's Rev 1 game unit where USA's was
  measured `-G0`; its overlays share the game program's `$gp` value but no
  instruction of theirs uses it, so they are `-G0`. Look for `$gp`
  instructions in a program before choosing (`docs/toolchain.md`, "The
  small-data threshold").
- An object's edges cannot come from padding when the linker left none:
  splat's `find_file_boundaries` finds no edge in Ace Combat 3's code. Cut
  the first units where the code starts using a new slice of read-only
  data, and refine them as functions are matched.
- Overlays that share one slot (Ace Combat 3's four archive entries, all
  loaded at the end of the game's cleared data) are separate programs to
  the split, each linked at the same address, calling into the game by
  address. Their load address comes from their own `jal` targets when no
  header gives it.
- Take an archive's units from the code that reads it, not from what looks
  plausible. Here sizes are in words and offsets in 2048-byte sectors; read as
  bytes and 512-byte units the table still looked consistent, covered a
  quarter of the file, and cut two programs into seven false "overlays". A
  table that ends exactly at the end of its file is the check
  (`docs/disc.md`).
- Before assuming overlays, look for whole programs: a PS-X EXE header at an
  entry's start, and a loader that ends in `Exec`. Each such program has its
  own crt0, `$gp` and copy of the SDK, and links on its own.
- Pin every converted function's address, or the splitter lets a BIOS stub
  without a `jr ra` run into it.
- When several programs link the same SDK, match their functions with
  relocated fields masked before converting much: one conversion then counts
  in every program. Here 103 functions of entry 1 came over from the boot
  module's C unchanged but for names, and rebuilt byte-identical first time
  (`tools/twins.py`, `docs/workflow.md`).
- Derive the address correspondence from matched instruction pairs, check it
  by calls landing on the callee's twin, and rename per pair: a library
  function linked twice can touch different globals in each copy.
- Keep each program's declarations to itself. The programs' address ranges
  overlap, so a shared variables header collides.
- Jump tables place object boundaries better than anything else in the
  binary: each is aligned to 8 from its object's start, and under `-G` they
  follow the object's other read-only data. But they only say *between
  which functions* a boundary lies. Functions that touch no string, static
  or table cannot be assigned, and here that is a third of the game: expect
  ranges, and give a range a file of its own rather than a side
  (`docs/dat00.md`, `tools/analysis/units.py`).
- What a C file needs in order to own jump tables is weaker than being one
  object: a contiguous run of tables aligned from its first. Cut for that
  and every `switch` is convertible long before the objects are known.
- Initialised data follows its users' order almost everywhere, and common
  variables are in no order related to the link: `.data` helps find units,
  commons do not.
- The commons can still be C, though no linker repeats the original's
  order: one stand-in file per program defines each, by name and size, in
  retail's order, built with `-fno-common` and a section attribute on each
  definition (GCC 2.7.2 ignores the attribute on an uninitialised common
  otherwise); the units keep their `int x;` declarations, which resolve to
  the definitions, so `$gp` reaches are unchanged. PsyLink put each common
  on its size rounded up to a power of two, at most 8; a hole that rule
  does not explain is a common no code uses (`tools/commons.py`,
  `tools/docs/workflow.md`, "Cleared data").
- The data that only hand-written routines reach (crt0's stack size and
  saved return address, the SDK's patch objects' `.sbss`) is assembly data
  like the routines: a raw piece marked `HASM(data)`.
- Have every tool read the unit list from one place (which units are `-G8`,
  which own read-only data). A list of files kept by hand in the Makefile
  and parsed by two tools would have needed editing at every split.
- Read-only data that seems to interleave two owners usually has one: the
  compiler emits a literal where its function is defined (an inline
  function's at its definition, not its uses) and a string in a table's
  initialiser where the table is defined, so the order of a slice gives the
  order of the source, definitions among the functions included.
- Art and other binary objects inside a C unit's slice (compressed title
  screens between two functions' strings) need not be typed into the
  source: define the array with a generated `#include` as its initialiser
  and let the build write the list from the user's own image
  (`tools/bininc.py`). The unit's slice becomes whole and the repository
  still holds no game data.
- A twin unit's read-only data lines up too: the jump tables of entry 1's
  loader sit at the same offsets from their slices' starts as in the boot
  module, which is enough to place them.

## Read-only data per unit

From Ace Combat 3, whose read-only data was cut among the units while most
of its code was assembly (`tools/rocut.py`, `docs/workflow.md`, "A
program's read-only data, unit by unit"):

- Whether the compiler deferred the function bodies shows in the image: a
  literal that precedes the jump table of an earlier function of its unit
  (`rocut.py --deferred`). Zero means the bodies are in place; more means
  they were deferred, and a literal written in C comes out in retail's
  order only if the build defers them too. Count before promising literals
  in C.
- A unit's `.rodata` piece comes from who uses each object, not from
  splat's suggested cuts, which fall at the first table with a new
  alignment (`rocut.py --cuts`). Every table must be 8-aligned from its
  piece's start; one that is not means the piece holds two objects.
- splat writes an object no stub's file carries only if the C names it in
  an `INCLUDE_RODATA` line: add the lines, then split again. Each goes by
  address among the objects the stubs carry (`rocut.py --place --write`).
- A label inside a string (code that reads it at an offset) gets no file:
  leave out symbols that are not 4-aligned.
- A "data" object with two users can be a literal they share followed by
  strings only data points to; pin those strings, and the literal can go to
  C.
- At `-G8`, literals of 8 bytes or less are in `.sdata`, not `.rodata`.

## The archive's data

- To learn who loads what, start from the loader's request functions, not
  from the entry numbers: here three call sites of one function cover the
  whole archive, and one per-scene dispatcher above them gives the entry
  ranges of every scene at once. The indices are mostly a base plus a field
  of the game state, so searching for the constants finds little
  (`docs/dat00.md`, "Loading the archive").
- Check the program that looks idle before assuming it loads something: the
  first program links the whole loader, and its request functions have no
  caller.
- Count `jr $ra` words to tell code from data. Zero in 224 entries settled
  that none is an overlay. Fixed-length text fields here are padded with
  whatever was in the authoring tool's memory, x86 code included, which
  looks like code to the eye and is not.
- Decode one image from a pack before reading the code that uses it. The
  logo, a menu sheet and a texture sheet named three scenes in minutes.
- A bump allocator with constant sizes makes load addresses computable
  without an emulator: add up the allocations on the path. Say they are
  derived, and what would confirm them.
- Which parts of a pack are transient shows in the loader's caller: the
  heap is advanced only up to the first part that is uploaded (images to
  VRAM, sound to the SPU) and the rest is given back.

## Converting

- Most mismatches are statement order, branch sense, signedness, or a value
  held in a temporary or pointer. `docs/matching/README.md` indexes them by symptom.
- Register allocation follows the order values are first used, not the order
  variables are declared. When registers are permuted, permute the order of
  the statements that load them, not the declarations.
- An unused local is how an oversized stack frame is reproduced.
- An argument copied to another register at entry (`move a1,a0`) is ordinary
  C: the value is the second argument of the first call, or the function
  switches on a field of its pointer argument. Look for those before trying
  register tricks.
- Old GCC (2.7) separates struct-member accesses from scalar ones for alias
  purposes. A global pointer kept in a register across stores through it, or
  a load scheduled above such a store, means the code accessed a struct
  member, not `*(int *)`.
- An assembler that picks `$gp` only for small data defined in the same file
  leaves evidence of the original file layout: a variable reached with `lui`
  in one function and `$gp` in its neighbour was defined between them or in
  another file.
- Shared-with-interrupt globals are `volatile`; which ones shows in the output
  and can be searched for (`tools/volsearch.py`).
- Strings belong to the unit's read-only data. Reach them by name until every
  user is C, then make the slice the file's own and write literals.
- The read-only data records the source's order: literals come out as each
  function is expanded, and an inline function is expanded where it is
  defined. Strings that come before the function that prints them are an
  inline helper's, defined ahead of it.
- A thunk that forwards its argument registers untouched still takes those
  arguments; give it the parameters and pass them on.
- GCC 2.8.1's cross-jumping of identical return blocks keeps the earlier
  block, and a `return 1` reached by falling through is not merged that
  way. Where retail jumps back to an earlier `return 1`, the if-chain fell
  into the inner switch's own `case 1: return 1;` (Ace Combat 3's ovl1).
- A byte store through a global pointer makes GCC 2.8.1 load the pointer
  again for the next access (the store may have changed it), so the order
  of the statements shows in the base register of the int stores around it.
- GCC 2.8.1 does not carry a global pointer across an if/else join:
  `G->a = c ? G->b : G->c` loads `G` again after the join. Where retail
  keeps it, the C had a pointer local.

- Find out which tool fills branch delay slots before blaming the assembler.
  With GCC 2.7.2 and ASPSX the compiler fills them (`.set noreorder` in its
  output) and the assembler only pads the rest with `nop`. Functions parked as
  "differs only in a delay slot" were all C: `abs()` instead of a hand-written
  negate, a function declared `int` that returns nothing (which keeps `$v0`
  live and its setter out of the slot), or struct-field stores instead of
  casts. Make the tool that prints the compiler's assembly show which slots
  are filled; a listing that hides `.set noreorder` sent five functions to the
  wrong suspect (`docs/matching/jump-reorg.md`).

### GCC 2.8.1

What a C file written for 2.8.1 needed that the 2.7.2 entries above do not
say, from ten lanes that matched a game's code built with it. Each entry is what to write and
what it produces; where 2.7.2 does the same, it is marked "as 2.7.2".

Returns, branches and tests

- A nop in a delay slot where the draft fills it (after a conditional branch
  with `li v0,K` below it, in a `j`'s slot that the draft fills with the
  target's first store, at the bottom of a loop that the draft fills with a
  copy of the loop head) is an `int` function with a path that ends without
  a return: `$v0` stays live and its setter cannot move up. Declare it
  `s32` and leave the return off that path. The other way round, a filled
  slot where the draft has a nop, is a function declared `int` that returns
  nothing: declare it `void`. `break` instead of a bare `return` gives the
  same code with one exit.
- Range tests merge: `c == A || c == B` on neighbouring constants,
  `y > A || y < B`, and `a.f6 == 0xC && a.f4 == 1` on adjacent halfwords
  (one word load and compare) become one unsigned compare. They merge only
  when each test reads a fresh expression: `(m = G->x) == 5 || m == 6` stays
  two. To keep retail's two tests write nested ifs
  (`if (c != A) { if (c != B) continue; }`) or separate
  `if (range) return 0;` statements; `t >= A && t < B` needs two ifs.
- The shape of an early return decides where its block goes.
  `if (c) { ...; return 1; } else { return 0; }` puts `return 0` inline
  after the test, `if (!c) return 0;` at the end; `if (f) return A; else
  return B;` puts B first after the `bnez`, `if (!f) return B; return A;`
  gives `beqz`. A tail repeated in every arm (`p->f38++; return 1;`) is
  merged by cross-jumping and keeps the first arm above the else-chain; a
  shared `goto` tail schedules differently. One trailing `return -1` after
  nested ifs gives `bne ..., end` with `li v0,-1` in the slot; an early
  `if (x != K) return -1;` gives a return of its own. Two identical return
  paths share one tail only if both make their calls and stores in the same
  order. In a frameless leaf `if (c == 0) return x; ... return x;` keeps two
  `jr ra; move v0,x` tails with the early-out last.
- `a = (f(0) == 5 || f(1) == 5)` becomes a set-on-condition in every form
  but a `goto` one. `abs` is inlined (`bgez`/`negu`) only with
  `extern int abs(int);`.
- A switch's `sll v1,v1,2` in the slot of the range check's `beqz`, ahead of
  the table's `lui`/`addiu`, is not what cc1 writes for a `switch`: it puts
  the `lui`/`addiu` first. Known limit; compare the tables' words by hand.

Registers

- A constant kept in a saved register across calls, or loaded before an
  early return, came from a named local (`s32 one = 1;`); with a call in a
  loop only the first literal of life 1 is hoisted. Reusing the name for a
  second constant (`c = 0x6B;` then `c = 0xD5;`) reproduces a register
  reused for two.
- Saved registers go by priority arithmetic, and one reference more or less
  decides: `k = x; k++;` against `k = x + 1;`, or a duplicated store
  (`if (a) x = 1; else if (b) x = 1; else x = 2;`), fixed three-register
  permutations. `tools/ccdump.py rank` prints the order.
- After `p = q;` the copy is the canonical register if its last reference is
  later than the original's, and a later assignment to the original flips
  it. A copy made before the first call always wins (the parameter is tied
  to its incoming register): put `p = arg;` just before `arg = f();`.
- A block-local temporary per arm takes `v0` where a function-scope one
  takes `a0`; retail's `v1` came from one function-scope variable shared by
  the arms. A variable reused across unrelated uses often lands in a saved
  or argument register. Spill slots follow declaration order.
- A single-use product stays in LO and comes out through reload's first
  unused register (`mflo a3`); used twice it gets an ordinary register.
- Narrow types change code: `arg1 + t[0]` with an `s16` argument gives
  `addu v0,a1,v0`, with `s32` `addu v0,v0,a1`; an `s16` limit puts a
  `move` before the branch; a short loaded and widened gives `lhu; sll;
  sra`; a callee that returns `short` makes its callers sign-extend (declare
  it `int` where retail's callers do not); a `u8` parameter makes callers add
  an `andi` (take `s32`).
- `do { ... } while (0)` in a statement macro triples the references through
  loop depth and swaps saved registers: plain braces. A declaration inside a
  `for (;;)` body block keeps the loop from being rolled (test at the top,
  `j` at the bottom).
- A constant passed to an `"r"` asm operand is reloaded into the lowest
  register the function does not otherwise use, once per asm statement;
  locals loaded just before a three-operand asm fold into it, reloaded in
  operand order. A GTE routine reuses x, y, z as temporaries after `mfc2`.

Addresses, hoisting and aliasing

- A store through a cast pointer in a loop (`*(s32 *)(q + 2) = x;`, or a
  word store into `u8[4]` fields) stops scalar-global loads from being
  lifted above it, in the loop or out of it, and keeps the load below the
  store; a store to a struct member (even through a cast to a small local
  struct type) or `q[2] = x;` does not, and sched2 lifts the load. A cast to
  the same type folds away and does nothing. Plain-pointer stores
  (`q = p->f8; *q++ = a;`) hold a later load below them, as members or
  `q[0]`, `q[1]` they sink below the reload. A byte global that a load must
  stay below has to be a struct member (as 2.7.2).
- Operand order follows the address form. Base first: `(p + i)[off]`,
  `q->arr[j]`, `(int)G + (b << 2) + K` (integer arithmetic, not `G[i]`),
  `T *r = &G[i];` (which also ties `r` to the base's register), and
  `p = (T *)(i * 0x18 + base); p->f4 = ...;` (index first, one shared
  address). Index first: `p[i + K]`, `*(int *)&G + i * 4`, repeated `G[i].f`.
  Writing `(b << 2)` inside a loop stops it being hoisted into a saved
  register. `&arr[i]` of an extern array expands the index shift before the
  symbol's `lui`/`addiu`, a load `arr[i]` the symbol first; repeating
  `arr[i]` lets cse keep the address in a saved register.
- `e + 8` at each use gives the in-place `addiu s1,s1,8`; `e += 8; use(e);`
  makes a copy. `p = f; p++;` is the in-place register, `p = f + 1;` keeps
  an extra copy. `new = G->f; new += n * 4; ...; return G->f;` loads `f`
  again as retail does, `new = G->f + n * 4;` reuses the first load.
- A global that is a field of an existing struct loads as `lui v0` then
  `lw v1,(v0)`: look for a struct before taking a `lui` for a plain extern.
  Reading `G.f` for some accesses and `p = &G; p->f` for others reproduces
  retail's mix of `%lo(sym)(reg)` and pointer-offset accesses; direct
  accesses alone make one `lui`/`addiu` per section and no pointer local.
  `(&G)[-1]` gives a `lui` address, `u8 *u = &G; u[-1]` gives `lbu -1(s5)`.
  Walking pointers whose globals are reloaded each pass: index the globals in
  every statement.
- A struct copy from a scalar extern struct is `lui t1; addiu t1,t1,lo`; from
  element 0 of an extern array `lui v0; addiu t1,v0,lo` (declare the array
  where retail copies that way). A 24-byte word-aligned struct is copied as
  four words then two; an `SVECTOR` copy alone uses `lwl`/`lwr`.
- Chained assignment stores in reverse: `a = b = K;` stores `b` first, and
  `a[3] = a[4] = x;` stores `a[4]` first so cse forgets it and a later
  `a[4] |= k;` reloads; write two stores. Through a global pointer
  `G->a = G->b = K;` does not reload the pointer between byte stores, two
  statements do, and sched1 may lift the pair above earlier word stores.
  Moving a statement after a neighbouring field's store makes retail reload
  the field.

Arithmetic

- `*ot = ((u32)prim << 8) >> 8;` keeps `sll 8; srl 8`, `& 0xFFFFFF` loads a
  mask. `u * 4 + u * 2` is `sll 2; sll 1; addu`, `u * 6` is `sll 1; addu;
  sll 1`. `(x % 64) * 4` into a `u8` keeps `sll 16; sra 14`, `<< 2` drops it.
  A variable that is only ever 1 or 2 loses its `& 3`.
  `(((c & 0x100) << 16) >> 20)` must stay `int`; a `(short)` cast in the
  middle folds it to zero. The constant of `a * K1 + K2 + b * K3` attaches to
  whichever term is first in the source. A table index written with its mask
  (`tbl[x & 0x3FFF]`) keeps `sll 10; sll 1` apart, without it combine makes
  `sll 11`. `~0xFF00FF` on `u16` operands gives `sra`, `0xFF00FF00` `srl`.
- `size += 3; size >>= 2;` in place is not raised by sched1, `(size + 3) >> 2`
  floats its `lui`/`ori` to the top. Three `&=` on one field are not folded
  (one load, three `and`, one store) and which constant is hoisted depends on
  an unrelated statement between them. `x << 3` in a loop after a hoisted
  `li reg,3` is shifted by the register (`sllv`). Division by 29 is the magic
  `0x8D3DCB09` with `sra 4`; `/1800` and `/30` are chained
  (`m = t / 1800; s = t / 30 - m * 60;`).
- Loops: `for (i = 5; i >= 0; i--, p++)` gives `li 5 ... bgez`, `i < 6` with
  indexing `slti` and a recomputed address. One stepped pointer in a
  three-iteration loop is `q[i * 2]`, `q[i * 2 + 1]` off `q = pt;`; `q += 2;`
  or `*q++` gave two pointers. `tbl = G->arr;` before a loop with `&tbl[i]`
  gives one stepped pointer, stepping in the `for` header two givs. With
  `xx * s` and `xx += 0x400` in a loop the reduced giv recomputes `s << 10`
  every pass; an explicit `acc += s << 10;` is hoisted. Strength reduction
  shows as register copies (`move s2,v0; addiu s2,s2,2`). The statements
  before a loop set the order its hoisted constants and pointers are saved in.

Calls and delay slots

- A store inside an argument expression, `f(a, (*p = s, K))` or
  `f(1, 0, 0, D[9] = 0)`, puts it in the call's delay slot with a shared
  global load. Where a comma expression does not, read the argument into a
  local, then the store, then the call. A value computed before a test shows
  as that instruction in the test's delay slot; `r = 0; x = ...; if (x == 0)
  ... else if (x == 1)` puts `move a0,zero` in the branch's slot.
  `p[1] = p[1] + 1;` and `p[1] += 1;` differ in the filler. `jal f; addu
  s0,v0,zero` means `s0` takes the previous call's result.
- A callee's unused extra argument can fix a register (a value in `a1`
  passed as a second argument the callee ignores). A callee retail calls with
  `a0` unset needs an unprototyped declaration; a `void *` parameter forces
  `move a0,zero`.
- `dir = 0;` before `if (flags & A)` moves the `$gp` load after `addiu sp`;
  `if (A) dir = 0; else if (B) dir = 1; else return 0;` keeps it first with
  `move a1,zero` in the slot.
- A local struct copy that is never read (`VECTOR v = o->f8;`) is real code
  in a frameless leaf.

When reasoning stops: try the orders. `sched1` reorders independent stores
through one pointer, and a brute-force scan of the written order of the
statements of a block (120 orders of five) matched functions where reading
the assembly did not; `tools/permute.py --reorder` does it. Two lanes found
that independently.

## Working

- Park a function after a fixed number of attempts and note what differs. The
  note is usually what solves it later, often alongside its neighbours.
- A standalone diff that masks relocations cannot see addends: a table indexed
  from the wrong symbol "matches" until it is linked. Integrate in small
  batches so the build points at the culprit.
- Before converting a program in batches, make every tool take the program
  as an argument and list the functions that need no unit-owned data (no jump
  table, no read-only data). In the game program that was 787 of 910 stubs.
- ASPSX used `$gp` only for small data defined or common in the same file. A
  variable initialised in one unit and read from others is reached with `lui`
  there, whatever its size.
- For any PSX game built at `-G8`: declare each small global that `-G8` code
  reaches through `$gp` from more than its own file as a common (`int x;`, no
  `extern`, no initialiser) in the shared header, and keep `extern` for one
  reached with `lui`. Run maspsx unmodified with `--use-comm-section`, and
  GNU as at `-G0`, so maspsx alone decides what is `$gp`, by ASPSX's rule. The
  linker resolves each common to the variable's address in the split data or
  the generated symbol assignments and allocates nothing. No assembler patch
  and no exception list are needed: here 845 declarations changed from
  `extern` to common and the build stayed byte-identical. Watch for one gap:
  maspsx puts a `nop` before an indexed access of a small common when the
  previous instruction loads the index, where ASPSX did not
  (`docs/toolchain.md`, "Small data and $gp").
- Two conversions can run at once in separate worktrees; expect merge
  conflicts in each unit's declaration block and the symbol list,
  and in a function both converted.
- A union merge garbles a multi-line typedef in `structs.h`: take both
  parents' versions and rebuild the file, not the merged text.
- Before giving a failure a name ("relocation addend?"), check its real
  cause: that guess was wrong for all eight functions it was applied to.
- GCC 2.8.1 did not common up `&sym` used three times: Ace Combat 3's
  `func_8004291C` stores to a struct global's fields at three offsets, and
  matched only once the C took the address into a pointer local
  (`p = &D_800BCFD8; p->f1 = ...`). Where 2.8.1 rematerialises an address
  per use and retail keeps it in a register, write the pointer.
- ASPSX 2.34 reached small data through `$gp` only as a bare symbol: `sym+N`
  of a common or extern used `lui`, while `.sbss` statics were reached through
  `$gp` at offsets too. A field access at `lui` next to a `$gp` access is one
  object, not two variables.
- Keep the batch picker and the list of parked functions in the repository
  from the start (`tools/batch.py` reads the list), not in an issue or a
  scratch script. Issues are for things that can be closed.
- Every batch on its own branch and PR, with the rebuild hashes in the PR
  description, since the build needs a disc and cannot run in CI.
- Give each program one shared header of globals and prototypes from its first
  converted function. Per-file declaration blocks drift apart in type, and in
  dat00 had grown to 680 lines before they were merged. The worry that a
  declaration's form must differ per unit to get `$gp` or `lui` right turned
  out to be unfounded once the assembler's rules were modelled.

## Naming the SDK

- Name the SDK before converting much of it. A reader or a model that sees
  `printf(...)` knows the arguments; one that sees `func_801D0F60(...)`
  guesses, and ten callers here guessed printf's arguments ten ways.
- Find the SDK release by counting, for every release the signature tables
  have, the library objects that match exactly once. Here 3.7 gave about 300
  per program, 4.0 about 200 and 3.6.1 under 100, and 4.0 added nothing 3.7
  lacked. The source stamps in the image agree: `sys.c 1.129 1996/12/25`
  (libgpu), `bios.c 1.81 1996/12/16` (libcd), `intr.c 1.74 1996/12/04`
  (libetc), an SDK from early 1997.
- Name only from an object that matches once and has real fixed bytes: two
  empty functions in a row match a libsnd object, and a 0x20-byte wrapper
  matches 17 places. A static that every object of a library carries
  (libetc's `memclr`) cannot be given one global name.
- BIOS call stubs name themselves: `li $t2, 0xA0/B0/C0; jr $t2; li $t1, N`
  is (vector, N). Script it (`tools/analysis/biosnames.py`); the table
  carries to any PsyQ game. The library's spelling is not always the
  header's: the pad and card stubs are `InitPAD2`, `StartCARD2` and so on,
  with `InitPAD` a C wrapper in another object. Where signatures exist,
  their spelling wins.
- Library calls that print their own name in a debug string
  (`ResetGraph:jtb=...`, `CdInit: Init failed`) are named by the string.
  Two functions printing `CdRead: ...` means at most one is `CdRead`.
- GCC 2.7.2 knows `memcpy`, `strlen`, `strcmp`, `abs`, `exit` and others as
  built-ins (no `-fno-builtin`): test each such name with a build before
  using it. A prototype that differs from the built-in's turns it off with a
  warning; game code that relies on the built-in (inline `memcpy`) keeps the
  library function from taking the name.
- Tools must not parse addresses out of `func_XXXXXXXX` names, and anything
  keyed by function name must also be keyed by program: once named, `printf`
  is a function in every program. Take addresses from the symbol file or the
  assembly.
- A signature label inside a function splat produced is a boundary it
  missed (a BIOS stub running into the next function): pin it and add the
  `INCLUDE_ASM` line, and the merged function splits.
- Then convert the SDK as Sony wrote it: the public prototype (`u_char`
  command bytes, `u_short` texture pages), the library's macros as single
  expressions, its static helpers as `static __inline__`. Functions that
  had resisted blind attempts for register order or tail layout matched at
  once that way (`docs/workflow.md`, "SDK functions under their PsyQ
  names"), and each landed in all three programs through its twins.
- When the PsyQ form is right but the order is not, look for `volatile`
  before reordering statements: Sony declared most library globals
  volatile (queues, request words, saved environments, transfer state),
  and retail keeping a load or store in place is the sign. Search subsets
  of a function's globals; a match often needs three or four at once.
- Retail reaching several globals from one base register means one
  aggregate in the source (a struct of a module's statics, the saved
  `DISPENV`), and a library's `char *` global inside a struct schedules
  differently from a bare one.
- A long function that is mostly mechanical (field copies by type, a
  sparse `switch`) can be written by a script from its assembly and match
  at once; save the hand work for the shape around it.
- Where retail's order differs and the code is right, read the compiler's
  pass dumps (`cc1 -ds -dt -dL -dc`): they name the pass that moved or
  folded the value, and say whether any source form can survive it
  (`setIntr`, folded back by the second cse pass). When no form survives,
  question the declarations before the compiler: `setIntr` matched as plain
  C once its environment was declared as the one struct variable the
  library has, not as a symbol per field.

## An SDK built by other tools than the game

In Ace Combat 3 (Psy-Q 4.3 in the boot program, 4.5 in the game program)
the libraries were not built by the game's compiler or assembler, and the
image says so before any C is written:

- Classify epilogues by what they restore, not only by whether the slot of
  `jr $ra` is filled. Three toolchains give three patterns: 2.7.2 through
  ASPSX never fills it; 2.8.1 always does, with a nop after the load when
  only `$ra` is restored; the libraries fill it except when only `$ra` is
  restored. Counted as filled or not, the last reads as two compilers mixed
  inside one object.
- That third pattern is an assembler filling slots in reorder regions, as
  gas does: give such a unit to gas itself (`ASSEMBLER := gas`,
  `docs/toolchain.md`), and expect each object's code padded to 16 bytes.
- An identical twin from another game cannot tell compilers apart: it
  already matches under that game's compiler. Test with a near twin that
  has a frame and reaches a struct's members.
- Per library, count the signature objects that match exactly once for
  every SDK release: the programs of one disc need not link the same
  release (111 objects at 4.3 in the boot program, 163 at 4.5 in the game
  program), while the RCS stamps in both are the same three strings.
- Carry another game's library C across by its twins: pair the relocated
  fields of the matched instructions to get the address each of its names
  has here, per function (two callers of `CD_getsector` and
  `CD_getsector2` are the same code), and take each declaration from the
  file the function came from. A look-alike from another library (a
  wrapper of the same shape) gives correct code and a wrong name: keep the
  code, drop its comments.
- Until read-only data is divided per unit, a function with a string
  literal or a switch stays assembly, or reaches its strings as `extern`
  arrays.

## Building in a loop on macOS

The make that macOS ships (3.81) compares file times to the second. A tool
that edits a source and rebuilds several times a second (undoing a group,
retrying one function) can rewrite a file within the second of the last
build, and make then links the old object and reports success. Delete the
objects a change affects before each build; `tools/integrate.py` does.

## The permuter

Set up decomp-permuter (`tools/permute.py`) as soon as the first near-misses
are parked. It needs only a compile script and the function's assembly, and
it costs processor time, not model usage. Drafts that differed only in
register allocation or scheduling were the largest class of parked function
in Ace Combat 2 (about 65 of 147 in dat00), and each attempt on one by a
model cost far more than the ones that matched.

Read a permuter match as evidence, not as source. Its first match here
(`StGetNext`) dropped a `volatile` and added a `do { } while (0)`; the real
cause was that the draft reached a buffer through a struct pointer where the
library used a plain `u_short *`, which changes what GCC 2.7 may move across
the store. Sony's libraries reach hardware and ring buffers through plain
pointers far more often than through structs: start library drafts that way.

Keep parked drafts compiling. Each integration can change a header that an
older draft declared differently; after a few weeks 29 of 70 parked drafts
here no longer compiled, and every retry began by rediscovering that.
Compile every parked draft after each landing, or in the build.

A draft that matches but fails to integrate is a function left on the table,
not a parked one. Eight of those 29 stale drafts matched as soon as they
compiled: each had been set aside for a declaration conflict (a callee's
argument count, a `void` callee whose value is returned, a global typed
`int *` that is a counter, a `volatile` nobody needed). Fix the header the
same day; the conflict is nearly always the header being wrong, since the
draft is the one that reproduces retail.

Give every callee its real return type from the start. `printf` declared
`void` (no caller used the value) kept one function parked through two
attempts, and Ghidra's list of void prototypes on functions that set `$v0`
(`tools/ghidra.py <program> --check-protos`) is the place to look for more.

Run the permuter on every parked draft that compiles before another attempt
by hand or by a model. Two ten-minute sweeps cost no model time and gave five
matches directly
and leads to more; the matches came in under a minute or not at all, so a
two-minute limit would have found the same ones.

## Free sources first

Before writing library code, look for another project that
has already decompiled the same SDK (the PsyQ libraries are in
`Xeeynamo/sotn-decomp`), and check which compiler it used: the library and
the game need not have been built with the same one. Ghidra's decompilation
(`tools/ghidra.py`) is a cheap second reading of a large function, and its
inferred signatures catch wrong prototypes.

## For a port

- Tag what the logic counts in steps while decompiling it (`PERFRAME`,
  `docs/tags.md`): a port that steps the logic at the display's rate starts
  from that list, and reading the code once more for it costs more later.
- Keep the game's own step whole and run it at the whole times; convert one
  system at a time beside it, each checked against the console's game,
  which a port with steps of exactly one game step must still be, state for
  state ([`delta-time.md`](delta-time.md)).
- Compare the port with the console's game in an emulator, not with the
  port's own console mode: what the port supplies (the SDK's math, the C
  library) is wrong in both of its modes alike. Trace both at the game's
  controller read, feed both the same recorded controller, and compare by
  script ([`console-traces.md`](console-traces.md)).
- Draw frames between the game's steps before stepping the logic finer:
  it finds what the drawing writes that the logic reads (a camera's
  smoothing, a HUD's timers, the random seed), which every later step needs
  put back.
