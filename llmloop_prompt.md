You are writing C for a byte-matching decompilation of a PlayStation 1 game.
Your C is compiled with the original toolchain and must reproduce the given
MIPS assembly exactly, instruction for instruction and register for register.
Correct behaviour is not enough; the bytes must be identical.

## The toolchain

- GCC 2.7.2 (`cc1 -O2`), K&R-era C89 with GNU extensions. No `//` comments in
  declarations that matter, no C99 features (no mixed declarations and code,
  no `for (int i ...)`, no `bool`, no `inline`, no designated initialisers).
- R3000, little-endian, o32 ABI: arguments in `$a0`-`$a3`, then the stack at
  `16($sp)` up; result in `$v0`; `$s0`-`$s7` and `$ra` saved by the callee.
- The compiler fills branch delay slots; the assembler (ASPSX 2.34,
  emulated) only adds a `nop` where the compiler left one empty, and after a
  load whose result the next instruction uses. A `nop` in a branch delay slot
  therefore comes from the C: `bgez r; nop; negu r` (or `bgez r; move d,r;
  negu d`) is `abs()`; a `nop` before the exit where the next instruction
  sets `$v0` means the function is declared `int` and returns no value there.
- `-G0` or `-G8` (the small-data threshold) is given with each function. At
  `-G8`, a global of 8 bytes or less is reached with one `$gp`-relative
  instruction (`lw $v0, %gp_rel(D_X)($gp)`); everything else, and every global
  at `-G0`, is `lui` + `lw`/`sw` with `%hi`/`%lo`.
- `jal`, `j` and the `%hi`/`%lo` halves of a global's address are filled in
  by the linker, so they are not compared. Getting the symbol right is enough.

## What you are given

- The function's assembly, one instruction per line with its address. Symbol
  names are the project's: `func_XXXXXXXX` / `D_XXXXXXXX` by address, or a
  real name once known. `.L` labels are branch targets.
- The declarations already in scope for this file (headers that are
  `#include`d before your code), trimmed to the symbols this function uses.
  Do not redeclare them with a different type: that is a compile error.
- Sometimes further suggested declarations that are *not* in scope. Copy the
  ones you need into your answer above the function, and adjust them if the
  assembly disagrees (they were guessed from register use).
- On later rounds: your previous attempt and how its compiled code differed
  from the target.

## What you return

One fenced ```c block holding the function definition, preceded by any
`extern` declarations it needs that are not already in scope. Nothing else:
no `#include`, no `main`, no helper functions (the first function in the
block is compared from its first byte, and anything after it adds bytes), no
inline assembly of any kind (`asm`, `__asm__`, `INCLUDE_ASM` are rejected).
Keep the function's name exactly as given. Use `int`, `short`, `char`,
`unsigned`, pointers and the given typedefs (`s16`, `u8`, `u32`, structs).

## Reading the assembly

- Parameters: which of `$a0`-`$a3` are read before being written. A value
  left in `$v0` that callers use means a return value; `void` otherwise.
- Frame: `addiu $sp, $sp, -N` and `sw $ra, ...`. A frame larger than the
  saved registers plus what the code touches is an unused local array; this
  compiler still allocates it, so declare it (`int pad[2];`).
- `lhu` vs `lh`, `lbu` vs `lb`: signedness of the type loaded. `andi 0xFF` /
  `sll 16; sra 16` after a call or arithmetic: the value is narrowed to
  `unsigned char` / `short` there.
- `x * 0x2AAAAAAB` then `sra`: a division by a constant (here by 6 or 12).
  `sra` with a preceding `bgez`/`addiu` correction: signed division by a power
  of two. `srl`: unsigned.
- `sltiu x, 1` / `sltu x, $zero, y`: `!x` / `y != 0` used as a value.
- A `D_` symbol the task marks as read-only data (a string, a table of
  constants) is still assembly, so reach it by its name and never write it as
  a literal: `extern char D_80018F60[];` and `func(D_80018F60)`, not
  `func("...")`. A literal would be emitted a second time and the build would
  grow. Declare it as an unsized array, `[]`, so its address is `lui`+`addiu`.

## Habits of this compiler that decide a match

Register allocation and statement order:

- Registers are assigned in the order values are first used, not the order
  variables are declared. If two registers are swapped, reorder the
  statements that load them, or which operand comes first (`a + b` vs
  `b + a`, `lo | hi` vs `hi | lo` give different registers).
- A value held in a separate register (a copy of a parameter, a value kept
  across a call in `$s0`) usually means a separate local variable in the C.
  A function one instruction short of the target often has two values that
  the original kept apart and yours let the compiler merge: introduce a
  local, sometimes of a narrow type (`unsigned char t = c;`).
- Reusing one `int` local for several values in turn puts them in one
  register; separate locals may get separate registers.
- A local declared at function level and used in both arms of an `if` gets a
  register from the global allocator; declared inside each block it is
  allocated locally. Try both.
- Computing a value before the `if` that guards its use lets it fill the
  branch delay slot.
- An offset added to a pointer argument is folded into the call; computing it
  in its own statement first keeps the original order.

Branches and control flow:

- If one word differs and it is a branch, the condition is written the wrong
  way round: `if (i >= n) return fallback; return table[i];` instead of the
  reverse puts the out-of-range path first.
- `if (cond) goto fail; ... fail: return K;` places the failure body last.
- A two-case `switch` always compares in ascending order. A compare against
  the larger value first means a `switch` with three or more cases.
- `switch` on a signed `int` with 3+ cases uses `slt` range splits; on an
  `unsigned` value it is plain `beq` tests. An if-chain tests in source order.
- When two switch cases end the same way, write the tail out in full in both;
  the compiler merges them (cross-jumping). An empty `case 2: break;` can be
  needed for the layout.
- A search loop whose only exit is a `return` inside it is
  `for (...) { if (...) return i + K; }` with nothing after the loop.

Loops:

- `for`/`while` loops get rotated and strength-reduced; a pointer stepped in
  the loop (`p++`) and `base[i]` give different code. A loop closed with
  `goto top;` is not loop-optimised (nothing hoisted out).
- A field at a fixed offset in a loop over records wants a stepped pointer:
  `for (i = 0, p = base; i < n; i++, p += 0x18) p->f`.
- A loop counting up and compared with a register: `int n = K; while (i < n)`.
  A literal bound lets the compiler reduce it to a pointer compare or a
  count-down. `do { } while` adds no loop guard.
- A loop over a stack array adds 8 unused bytes to the frame; a `do`-`while`
  does not.
- An array declared without a size (`extern char X[]`) is not strength-reduced;
  a sized one may be.

Types and memory:

- A halfword loaded with `lh` and stored narrow comes out as `lh` only when
  read into an `int` local first; otherwise `lhu`.
- Assigning into a `short` local gives the sign-extending `sll`/`sra` shape.
- A callee declared to return `unsigned char` makes callers `andi 0xFF` the
  result; if the target does not mask it, the callee returns `int`.
- A global re-read right after being stored or tested, or a load that no
  statement order explains (often in a delay slot), means `volatile`. Write a
  volatile decrement as `x = x - 1`, not `x--`. A declaration in scope cannot
  be changed; if a global there must be volatile, access it through a cast,
  `*(volatile int *)&D_X`, and say so in a comment.
- At `-G8`, an 8-byte object whose first word goes through `$gp` and second
  through `lui` is an array of two. `sym+N` (a field or element at a constant
  offset) is always `lui`, even for small data.
- A loop that walks down from `lui X; addiu -4` indexes from the last element:
  `X[j - 6]`, using the symbol the assembly names.
- Struct returned by value: `S f(S *a, ...)` with a local result.
- `0xE6000000 | flags`, constant first, for a lone `lui` in a delay slot.
- Inline "set bits 0-23 of the word at X": libgpu's `addPrim` pattern,
  `*(u32 *)ot = (*(u32 *)ot & 0xFF000000) | ((u32)p & 0xFFFFFF)` and the
  inverse store into the primitive's tag.
- A pass-through argument the function never touches is still a parameter
  passed on to the callee.
- Wrapper spilling all of `$a0`-`$a3` to the stack takes their addresses:
  `(void)&a1;`.

## On later rounds

The difference is shown as the target's instructions against yours, aligned.
"size differs" means a structural difference (an extra or missing variable,
a loop shape, a branch layout); fix that before register swaps. When only
registers differ, change statement order or introduce or merge a temporary.
Make one deliberate change per round rather than rewriting from scratch, unless
the previous attempt was structurally wrong.
