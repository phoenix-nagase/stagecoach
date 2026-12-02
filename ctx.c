/* Context for m2c: every declaration the drafts should know about.
   M2CTX makes INCLUDE_ASM expand to nothing so the file stays parseable. */
#define M2CTX 1
#include "types.h"
#include "common.h"
#include "structs.h"
#include "variables.h"
#include "psyq/libgpu.h"
#include "functions.h"
