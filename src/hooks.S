@ hooks.S - PROTOTYPE, NOT TESTED ON EMULATOR/HARDWARE.
@
@ JP Platinum arm9 addresses (ADDRESSES.md / RECORD_ADDRESSES.md):
@   BoxPokemon_GetDataInternal  0x02073E58 (main read hook)
@   BoxPokemon_SetDataInternal  0x02074560 (main write hook)
@   HallOfFame_GetEntryPokemonData        0x0202DD9C (entry trampoline)
@   JournalEntry_CreateEventGotPokemonFromTrade 0x0202BCC4 (entry trampoline)
@   JournalEntry_CreateEventGotPokemonGTS       0x0202BD94 (entry trampoline)
@
@ This file is linked into Xzonn's pinyin overlay 0 (only sections
@ named .text* survive that linker script). Entry trampolines and
@ call-site BL rewrites in arm9 are written by the build integration
@ (tools/integrate.py patches gen4_binaries.py), which verifies the
@ original bytes before overwriting. Main-hook trampolines point at
@ the arm9 loading stub (stub.S); record entry trampolines point at
@ the asm prologues below.
@
@ Replay wrappers for the two main hooks re-execute the 8 entry bytes
@ overwritten by their trampolines (verified in JP arm9):
@   GetDataInternal: push {r4,r5,r6,r7,lr}; sub sp,#0xc;
@                    str r1,[sp,#4]; adds r1,r0,#0
@   SetDataInternal: push {r3,r4,r5,r6,r7,lr}; sub sp,#0x50;
@                    str r1,[sp,#4]; adds r1,r0,#0
@ then tail-jump to entry+8. Called with BL from the C hooks, so the
@ original epilogue returns into the hook.
@
@ Record entry trampolines are 12 bytes because r3 is a live argument:
@   push {r3,lr}        (preserves r3 and lr, keeps sp 8-aligned)
@   ldr r3,[pc,#4]      (loads wrapper address word at +8)
@   bx r3
@   nop                 (padding)
@   .word prologue|1
@ The prologues below restore r3/lr/sp exactly and branch to the C
@ wrapper, which then sees the original arguments, stack (incl.
@ 5th arg) and lr. r3 is a live argument in all three functions
@ (Hall of Fame pcMon pointer, journal pokemonGender); an earlier
@ prologue overwrote r3 with the wrapper address - do not regress.
@ Record trampolines enter the overlay directly (no stub selector:
@ the arm9 zero area cannot fit three more fallback replays). Their
@ callers (PC Hall of Fame, trade room, GTS) are only reachable
@ in-game, after the main-menu continue render has already called
@ StringTemplate_SetPlayerName through the stub and loaded the
@ module (pret RenderContinueOption; new-game naming loads it via
@ the setters). The one record path reachable before that - the
@ journal online-event unpack on the continue auto-display - goes
@ through stub selector 6 instead. If the module load itself
@ failed and latched earlier, the remaining direct paths are not
@ safe - accepted residual risk, load failure is not expected in
@ normal play; see AUDIT.md.
@ Their *_Orig replay stubs are generated at build time from the
@ original 12 entry bytes (tools/integrate.py, with instruction
@ sanity checks) into replay_gen.S; they are not in this file.

    .syntax unified
    .thumb
#include "nd_game.h"

@ --- Module magic word + hook dispatch table: stub.S checks the
@ magic on every dispatch, then dispatches through this table
@ (selector order: get, set, rival getter, rival setter, player
@ setter, player dialogue, journal unpack). Keeping the table in
@ the overlay saves
@ arm9 zero-area space in the stub. Magic address is exported to
@ the stub build via generated nd_addrs.h; the table follows it.
    .section .text.name_display_magic, "ax", %progbits
    .align 2
    .global NameDisplay_Magic
NameDisplay_Magic:
    .word 0x4E445350            @ 'NDSP'
    .word NameDisplay_GetValue + 1
    .word NameDisplay_SetValue + 1
    .word NameDisplay_RivalName + 1
    .word NameDisplay_SetRivalName + 1
    .word NameDisplay_SetPlayerNameFromString + 1
    .word NameDisplay_SetPlayerNameTemplate + 1
#if ND_HAS_JOURNAL
    .word NameDisplay_JournalGetOnlineEventTrade + 1
#endif

@ --- Main-hook replay wrappers (called from C hooks as *_Orig) ---
    .section .text.name_display_replay, "ax", %progbits
    .align 2
    .global BoxPokemon_GetValue_Orig
    .thumb_func
BoxPokemon_GetValue_Orig:
#if defined(ND_VARIANT_DP)
    push {r4, r5, r6, r7, lr}
    sub sp, #0xc
    str r0, [sp]
    str r1, [sp, #4]
#else
    push {r4, r5, r6, r7, lr}
    sub sp, #0xc
    str r1, [sp, #4]
    adds r1, r0, #0
#endif
    ldr r3, .Lget_orig
    bx r3
    .align 2
.Lget_orig:
    .word ND_GET_ENTRY + 8 + 1

    .global BoxPokemon_SetValue_Orig
    .thumb_func
BoxPokemon_SetValue_Orig:
#if defined(ND_VARIANT_DP)
    push {r4, r5, r6, r7, lr}
    sub sp, #0x4c
    str r0, [sp]
    str r1, [sp, #4]
#else
    push {r3, r4, r5, r6, r7, lr}
    sub sp, #0x50
    str r1, [sp, #4]
    adds r1, r0, #0
#endif
    ldr r3, .Lset_orig
    bx r3
    .align 2
.Lset_orig:
    .word ND_SET_ENTRY + 8 + 1

@ --- Record entry-trampoline prologues (pop r3/lr saved by the
@ 12-byte trampoline, then branch to the C wrapper) ---
    .section .text.name_display_prologue, "ax", %progbits
    .align 2
@ Each prologue: stack on entry is [saved r3][saved lr] from the
@ 12-byte trampoline. Restore r0-r3, lr, sp and r4 exactly and jump
@ to the C wrapper through ip (caller-saved scratch, not an
@ argument) loaded from a literal pool word, so link distance
@ cannot break the branch. Stack after push {r4}:
@ [saved r4][saved r3][saved lr], hence the #8/#4 offsets.
    .macro ND_PROLOGUE name, wrapper
    .global \name
    .thumb_func
\name:
    push {r4}
    ldr r4, [sp, #8]            @ saved lr
    mov lr, r4
    ldr r3, [sp, #4]            @ restore r3 argument
    ldr r4, .L\name\()_wrapper
    mov ip, r4
    pop {r4}                    @ restore r4
    add sp, #8                  @ drop saved r3/lr slots
    bx ip
    .align 2
.L\name\()_wrapper:
    .word \wrapper + 1
    .endm
    ND_PROLOGUE NameDisplay_HallGetPrologue, NameDisplay_HallOfFameGetEntry
#if ND_HAS_JOURNAL
    ND_PROLOGUE NameDisplay_JournalTradePrologue, NameDisplay_JournalCreateTrade
    ND_PROLOGUE NameDisplay_JournalGTSPrologue, NameDisplay_JournalCreateGTS
#endif
