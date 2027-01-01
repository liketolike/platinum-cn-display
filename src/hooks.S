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
@ Their *_Orig replay stubs are generated at build time from the
@ original 12 entry bytes (tools/integrate.py, with instruction
@ sanity checks) into replay_gen.S; they are not in this file.

    .syntax unified
    .thumb

@ --- Module magic word: stub.S checks this after loading overlay 0.
@ Address is exported to the stub build via generated nd_addrs.h.
    .section .text.name_display_magic, "ax", %progbits
    .align 2
    .global NameDisplay_Magic
NameDisplay_Magic:
    .word 0x4E445350            @ 'NDSP'

@ --- Main-hook replay wrappers (called from C hooks as *_Orig) ---
    .section .text.name_display_replay, "ax", %progbits
    .global BoxPokemon_GetValue_Orig
    .thumb_func
BoxPokemon_GetValue_Orig:
    push {r4, r5, r6, r7, lr}
    sub sp, #0xc
    str r1, [sp, #4]
    adds r1, r0, #0
    ldr r3, .Lget_orig
    bx r3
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
.Lset_orig:
    .word 0x02074560 + 8 + 1

@ --- Record entry-trampoline prologues (pop r3/lr saved by the
@ 12-byte trampoline, then branch to the C wrapper) ---
    .section .text.name_display_prologue, "ax", %progbits
    .global NameDisplay_HallGetPrologue
    .thumb_func
NameDisplay_HallGetPrologue:
    push {r0}
    ldr r0, [sp, #8]            @ saved lr (stack: r0, r3, lr)
    mov lr, r0
    pop {r0}
    pop {r3}
    add sp, #4
    b NameDisplay_HallOfFameGetEntry
    .global NameDisplay_JournalTradePrologue
    .thumb_func
NameDisplay_JournalTradePrologue:
    push {r0}
    ldr r0, [sp, #8]
    mov lr, r0
    pop {r0}
    pop {r3}
    add sp, #4
    b NameDisplay_JournalCreateTrade
    .global NameDisplay_JournalGTSPrologue
    .thumb_func
NameDisplay_JournalGTSPrologue:
    push {r0}
    ldr r0, [sp, #8]
    mov lr, r0
    pop {r0}
    pop {r3}
    add sp, #4
    b NameDisplay_JournalCreateGTS
