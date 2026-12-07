/* Context for m2c: every declaration the drafts should know about, the boot
   program's headers (tools/autodraft.py). A game's SDK headers come in
   through its functions.h, as Bellissima's include/psyq/ do.
   M2CTX makes INCLUDE_ASM expand to nothing so the file stays parseable. */
#define M2CTX 1
#include "types.h"
#include "common.h"
#include "structs.h"
#include "variables.h"
#include "functions.h"
