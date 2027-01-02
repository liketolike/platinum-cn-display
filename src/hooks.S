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
@ The prologues below pop {r3,lr} and branch to the C wrapper, which
@ then sees the original arguments, stack (incl. 5th arg) and lr.
@ Record trampolines enter the overlay directly (no stub selector:
@ the arm9 zero area cannot fit three more fallback replays). Their
@ callers (PC Hall of Fame, trade room, GTS) are only reachable
@ in-game after party/box data has been read through the main get
@ hook, which loads the module first; see AUDIT.md. If the module
@ load itself failed earlier, these paths are not safe - accepted
@ residual risk, load failure is not expected in normal play.
@ Their *_Orig replay stubs are generated at build time from the
@ original 12 entry bytes (tools/integrate.py, with instruction
@ sanity checks) into replay_gen.S; they are not in this file.

    .syntax unified
    .thumb

@ --- Module magic word + hook dispatch table: stub.S checks the
@ magic after loading overlay 0, then dispatches through this table
@ (selector order: get, set, rival getter, rival setter, player
@ setter, player dialogue). Keeping the table in the overlay saves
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

@ --- Main-hook replay wrappers (called from C hooks as *_Orig) ---
    .section .text.name_display_replay, "ax", %progbits
    .align 2
    .global BoxPokemon_GetValue_Orig
    .thumb_func
BoxPokemon_GetValue_Orig:
    push {r4, r5, r6, r7, lr}
    sub sp, #0xc
    str r1, [sp, #4]
    adds r1, r0, #0
    ldr r3, .Lget_orig
    bx r3
    .align 2
.Lget_orig:
    .word 0x02073E58 + 8 + 1

    .global BoxPokemon_SetValue_Orig
    .thumb_func
BoxPokemon_SetValue_Orig:
    push {r3, r4, r5, r6, r7, lr}
    sub sp, #0x50
    str r1, [sp, #4]
    adds r1, r0, #0
    ldr r3, .Lset_orig
    bx r3
    .align 2
.Lset_orig:
    .word 0x02074560 + 8 + 1

@ --- Record entry-trampoline prologues (pop r3/lr saved by the
@ 12-byte trampoline, then branch to the C wrapper) ---
    .section .text.name_display_prologue, "ax", %progbits
    .align 2
@ Each prologue: stack on entry is [saved r3][saved lr] from the
@ 12-byte trampoline. Restore r3/lr/sp exactly, preserve r4 (via
@ the saved-r3 stack slot), and jump to the C wrapper through a
@ literal pool word so link distance cannot break the branch.
    .macro ND_PROLOGUE name, wrapper
    .global \name
    .thumb_func
\name:
    ldr r3, [sp]                @ restore r3 argument
    str r4, [sp]                @ save r4 in the freed slot
    ldr r4, [sp, #4]            @ saved lr
    mov lr, r4
    ldr r4, .L\name\()_wrapper
    str r4, [sp, #4]            @ wrapper address into lr slot
    ldr r4, [sp]                @ restore r4
    add sp, #4
    pop {r3}                    @ wrapper address
    bx r3
    .align 2
.L\name\()_wrapper:
    .word \wrapper + 1
    .endm
    ND_PROLOGUE NameDisplay_HallGetPrologue, NameDisplay_HallOfFameGetEntry
    ND_PROLOGUE NameDisplay_JournalTradePrologue, NameDisplay_JournalCreateTrade
    ND_PROLOGUE NameDisplay_JournalGTSPrologue, NameDisplay_JournalCreateGTS
