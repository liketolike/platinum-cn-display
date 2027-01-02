@ stub.S - PROTOTYPE, NOT TESTED ON EMULATOR/HARDWARE.
@
@ Arm9-resident loading stub for the name-display module.
@
@ Problem: the module lives in the arena carve-out next to (recommended:
@ appended to) Xzonn's pinyin overlay 0 at 0x0226FFC0+.  That overlay is
@ loaded lazily by Xzonn's loader from overlay 60's static initializer,
@ which may run long after the first BoxPokemon_Get/SetDataInternal call
@ (continue flow, field, ...).  A trampoline straight into the module
@ would jump into unloaded memory.
@
@ Solution: the entry trampolines (0x02073E58 / 0x02074560 main hooks,
@ 0x02027420 rival-name getter, 0x0202742C rival-name setter,
@ 0x02025A94 player-name setter, 0x0200B3D4 player-name dialogue,
@ 8 bytes each, see hooks.S) point here instead of into the module,
@ as does the journal online-event unpack BL site 0x0202BFF4
@ (selector 6; reachable from the journal auto-display on
@ continue, before any party/box read - see AUDIT.md).
@ Selector: 0=get, 1=set, 2=rival getter, 3=rival setter,
@ 4=player setter, 5=player dialogue, 6=journal unpack.  This stub
@ lives in arm9 itself, in the 0x020F8834 zero area shared with Xzonn's
@ pinyin loader (300 bytes total, loader capped at 0x12C by
@ gen4_binaries.py).  On the first hooked call it loads overlay 0 once,
@ verifies the module magic word, and only then tail-jumps to the C hook.
@ If loading fails, or a hooked call re-enters while loading is in
@ progress (interrupt/task), it replays the overwritten entry bytes and
@ tail-jumps to the original function, i.e. it degrades to retail
@ behaviour instead of crashing.  The full magic word is re-checked
@ on every dispatch, not only after loading, so an overwritten
@ overlay region also degrades to retail instead of jumping through
@ a stale dispatch table.  A failed load is retried on the next
@ hooked call (stub state reset to 0); the loader cookie caps the
@ number of FS_LoadOverlay attempts (see Pinyin_LoadOnce in
@ tools/integrate.py: 2=not loaded, 1=loading, 0=loaded,
@ 3/4=failed attempts, 5=latched failure; LoadOnce returns 2 when
@ loaded, which the stub stores directly as its state), so a
@ permanently failing load cannot retry-storm the filesystem, and a
@ concurrent overlay-60 static-init load cannot double-load overlay 0:
@ whichever path starts first marks the cookie "loading" and the other
@ path observes it and does not call FS_LoadOverlay again.  Stub state
@ and loader cookie stay consistent: the stub only latches "loaded"
@ after LoadOnce success, and dispatch still verifies the magic
@ before using the table; every failure or re-entrant path leaves
@ the stub state at 0 (retry) while the cookie alone decides
@ whether another FS attempt is allowed.
@
@ Integration requirements (build side, not done here):
@   1. Append the name-display module to Xzonn's pinyin overlay 0 (same
@      overlay id 0, same arena carve-out; extend __size__/__ram_size__
@      and the arena-low bump in install_keyboard accordingly).  Do NOT
@      allocate a new overlay id: that would need a new overlay-table
@      entry and ROM file id.  The first word of the module must be
@      ND_MODULE_MAGIC (hooks.S NameDisplay_CodeStart currently emits
@      .word 0; change it to the magic when integrating).
@   2. Export Pinyin_LoadOnce from the pinyin loader: the cookie check +
@      FS_LoadOverlay(0, 0) half of overlay_ldr.c LoadOverlay(), WITHOUT
@      the trailing loop over Orig_OverlayStaticInitBegin/End (those
@      pointers aim into overlay 60's RAM and are only valid while
@      overlay 60 is loaded).  It must be idempotent, return nonzero on
@      success (including "already loaded"; the stub expects the
@      return value 2, its "loaded" state), and clear the loader cookie
@      so overlay 60's static init does not load overlay 0 a second time
@      (a reload would reset the module's .data/.bss and re-run
@      NativeNameIn_Install).  The overlay-60 wrapper keeps calling
@      Pinyin_LoadOnce() and then the original static initializers.
@      Alternative if the loader cannot be split: define
@      ND_STUB_DIRECT_FS and ND_LOADER_COOKIE_ADDR (address of the
@      loader's loadCookie, exported at build time); the stub then calls
@      FS_LoadOverlay(0, 0) itself and clears the cookie afterwards.
@   3. Provide ND_MODULE_MAGIC_ADDR (generated nd_addrs.h) from the
@      final overlay layout; the hook dispatch table follows the
@      magic word in the overlay (hooks.S).  There are no placeholder
@      defaults: assembling without nd_addrs.h is a build error, so a
@      placeholder address can never ship silently.
@   4. Place this section in the zero area after the pinyin loader (or
@      merge it into the loader ELF) and assert in the build that
@      loader + stub <= 0x12C bytes.  For Platinum the loader's
@      NativeNameIn_LazyMain is dead code (the lazy slot is only used for
@      DP/HGSS; Pt uses the overlay-60 static init), so dropping it for
@      Pt frees roughly 40-56 bytes if space is tight.
@
@ Register contract: entered by tail jump from the entry trampolines
@ with the original arguments in r0-r2 (main hooks: r0=mon, r1=param,
@ r2=dest/value; rival getter: r0=misc), lr=original caller, r3
@ already clobbered by the trampoline (none of the hooked functions
@ takes an argument in r3).  All argument registers and lr are preserved across
@ the load; the hook / original function is reached by tail jump with
@ the original stack pointer, so return goes straight to the caller.
@
@ FS_LoadOverlay: bool FS_LoadOverlay(u32 target, u32 id), target
@ MI_PROCESSOR_ARM9=0, id=0; JP Platinum address 0x020C82F8 (even =
@ ARM code, call with BLX from Thumb).  FS is initialized in InitSystem
@ (pret src/system.c) before any game code can call the hooked
@ functions.  In practice the first hooked call is expected at the
@ main-menu continue render (pret RenderContinueOption calls
@ StringTemplate_SetPlayerName, selector 5) or at new-game naming
@ (selectors 3/4): main thread, no FS operation in flight, and the
@ overlay-60 wrapper already performs the same FS_LoadOverlay
@ nested inside another overlay's static-init phase in the stock
@ Xzonn design.  No pret IRQ handler or VBlank task calls a hooked
@ function (VBlank tasks are graphics animation), so an
@ interrupt-context first load is not expected; the state=1
@ re-entry fallback covers it regardless.  All of this is
@ UNVERIFIED on hardware/emulator.

    .syntax unified
    .thumb

#if defined(ND_PLATINUM) || defined(ND_VARIANT_DP) || defined(ND_VARIANT_HGSS)
#include "nd_game.h"

@ Generated by tools/gen_stub_addrs.py after the overlay is linked:
@ ND_MODULE_MAGIC_ADDR (magic word, followed by the 7-entry hook
@ dispatch table in hooks.S). No placeholders: without the generated
@ header the assembly fails instead of shipping a guessed address.
#if defined(__has_include)
# if __has_include("nd_addrs.h")
#  include "nd_addrs.h"
# endif
#endif
#ifndef ND_MODULE_MAGIC_ADDR
#error "nd_addrs.h missing: run tools/gen_stub_addrs.py before building the loader stub"
#endif
#if ND_MODULE_MAGIC_ADDR < 0x02260000 || ND_MODULE_MAGIC_ADDR >= 0x02400000
#error "ND_MODULE_MAGIC_ADDR outside overlay RAM range"
#endif
#ifndef ND_MODULE_MAGIC
#define ND_MODULE_MAGIC 0x4E445350   @ 'NDSP'
#endif
#ifndef ND_FS_LOAD_OVERLAY_ADDR
#define ND_FS_LOAD_OVERLAY_ADDR 0x020C82F8
#endif

@ Fallback replay tails jump to the original functions at entry+8
@ through literal pool words (0x02073E61 / 0x02074569 / 0x0200B3DD,
@ Thumb bit set) with ldr/bx, never BL, so the original lr saved by
@ the replayed entry push is the only return path.  The journal
@ fallback tail-jumps to the original entry 0x0202C0F5 the same
@ way (its wrapper signature matches the original, r3 unused).

    .section .text.name_display_stub, "ax", %progbits
    .align 2
    .global NameDisplay_StubPlayerTemplate
    .thumb_func
NameDisplay_StubPlayerTemplate:
    movs r3, #5                 @ selector: player-name dialogue
    b .Lstub_common
    .global NameDisplay_StubPlayerSetter
    .thumb_func
NameDisplay_StubPlayerSetter:
    movs r3, #4                 @ selector: player-name setter
    b .Lstub_common
    .global NameDisplay_StubRivalSetter
    .thumb_func
NameDisplay_StubRivalSetter:
    movs r3, #3                 @ selector: rival-name setter
    b .Lstub_common
    .global NameDisplay_StubRivalName
    .thumb_func
NameDisplay_StubRivalName:
    movs r3, #2                 @ selector: rival-name getter
    b .Lstub_common
    .global NameDisplay_StubSet
    .thumb_func
NameDisplay_StubSet:
    movs r3, #1                 @ selector: set
    b .Lstub_common
    .global NameDisplay_StubGet
    .thumb_func
NameDisplay_StubGet:
    movs r3, #0                 @ selector: get
#if ND_HAS_JOURNAL
    b .Lstub_common
    .global NameDisplay_StubJournalGet
    .thumb_func
NameDisplay_StubJournalGet:
    movs r3, #6                 @ selector: journal online-event unpack
#endif
    @ fall through to common (saves one branch)
.Lstub_common:
    .global NameDisplay_StubCommon
NameDisplay_StubCommon:
    push {r0, r1, r2, r3, r4, lr}   @ 24 bytes: keeps sp 8-byte aligned
    adr r4, .Lfallback_offsets   @ state byte is at table+ND_SELECTOR_COUNT
    ldrb r0, [r4, #ND_SELECTOR_COUNT]
    cmp r0, #1
    beq .Lfallback              @ re-entrant call while loading: retail
    bhi .Ldispatch              @ state 2 = already loaded (latched)
    @ No magic pre-check: Pinyin_LoadOnce is idempotent and returns
    @ success immediately if overlay 60 already loaded overlay 0; the
    @ full magic check in dispatch covers both paths and every later
    @ call. The cookie inside LoadOnce (2/1/0/3/4/5) prevents a
    @ concurrent overlay-60 static-init load from double-loading
    @ overlay 0 and caps failed FS attempts; this stub state only
    @ tracks not-loaded/loading/loaded for dispatch vs fallback.
    movs r0, #1
    strb r0, [r4, #ND_SELECTOR_COUNT] @ state = loading
#ifdef ND_STUB_DIRECT_FS
    movs r0, #0                 @ MI_PROCESSOR_ARM9
    movs r1, #0                 @ overlay id 0 (pinyin + this module)
    ldr r3, .Lfs_load_overlay
    blx r3                      @ ARM code; returns bool in r0
    cmp r0, #0
    beq .Lload_failed
    @ Prevent overlay 60's static init from loading overlay 0 again.
    @ (Cleared before the dispatch magic check in this unused
    @ variant: FS success with a bad magic means a wrong overlay
    @ file, which a retry cannot fix.)
    ldr r0, .Lloader_cookie_addr
    movs r1, #0
    str r1, [r0]
    movs r0, #2
#else
    bl Pinyin_LoadOnce          @ idempotent; returns 2 = loaded, 0 = not
    cmp r0, #0
    beq .Lload_failed
#endif
    strb r0, [r4, #ND_SELECTOR_COUNT] @ state = loaded (r0 == 2)
    @ fall through to dispatch
.Ldispatch:
    @ Magic re-checked on every dispatch, not only after loading:
    @ if the overlay region was ever overwritten (or the load
    @ silently produced the wrong image), degrade to the retail
    @ fallback instead of jumping through a stale dispatch table.
    ldr r2, .Lmagic_addr
    ldr r0, [r2]
    ldr r1, .Lmagic_value
    cmp r0, r1                 @ full 32-bit magic compare
    bne .Lload_failed           @ resets state to 0, then fallback
    ldr r3, [sp, #12]           @ selector
    lsls r3, r3, #2
    adds r3, #4                 @ table follows the magic word
    ldr r3, [r2, r3]
    b .Lstore_target
.Lload_failed:
    movs r0, #0
    strb r0, [r4, #ND_SELECTOR_COUNT] @ state = not loaded; retry next call
    @ fall through to fallback (the loader cookie caps FS retries)
.Lfallback:
    ldr r3, [sp, #12]           @ selector
    ldrb r3, [r4, r3]           @ offset from table + 1 (Thumb bit)
    adds r3, r3, r4
    @ fall through to store_target
.Lstore_target:
    str r3, [sp, #12]           @ overwrite saved selector with target
    ldr r3, [sp, #20]           @ saved lr (Thumb-1 pop cannot restore lr)
    mov lr, r3
    pop {r0, r1, r2, r3, r4}    @ r3 = target, args and r4 restored
    add sp, #4                  @ skip saved-lr slot
    bx r3
@ Fallback offset table + stub state byte, placed immediately before
@ the replay blocks: each offset byte is (replay - table + 1), so the
@ fallback path needs no separate base computation, and the state
@ byte occupies what would otherwise be alignment padding.
@ State: 0=not loaded, 1=loading, 2=loaded. The table itself
@ must be 4-aligned for the adr that loads its address.
    .align 2
    .global NameDisplay_StubFallbackOffsets
NameDisplay_StubFallbackOffsets:
.Lfallback_offsets:
    .byte .Lreplay_get - .Lfallback_offsets + 1
    .byte .Lreplay_set - .Lfallback_offsets + 1
    .byte .Lreplay_rival - .Lfallback_offsets + 1
    .byte .Lreplay_rival_setter - .Lfallback_offsets + 1
    .byte .Lreplay_player_setter - .Lfallback_offsets + 1
    .byte .Lreplay_player_template - .Lfallback_offsets + 1
#if ND_HAS_JOURNAL
    .byte .Lreplay_journal_get - .Lfallback_offsets + 1
#endif
    .global NameDisplay_StubState
NameDisplay_StubState:
.Lstate:
    .byte 0
    @ Alignment padding after the state byte: with 6 selectors
    @ (HGSS, no journal) table+state is 7 bytes, so without this
    @ the replay blocks would start at an odd address (misaligned
    @ Thumb code, and fallback offsets would come out even).
    @ With 7 selectors (Pt/DP) this is already 4-aligned: no-op.
    .align 2
    .global NameDisplay_StubFallbackBase
NameDisplay_StubFallbackBase:
.Lreplay_get:
    @ Replay BoxPokemon_GetDataInternal entry bytes (see hooks.S), with
    @ original arguments and lr; its epilogue returns to the caller.
    @ ldr/bx into entry+8 (not BL): the replayed push saved the
    @ original lr on the stack and the original epilogue pops it into
    @ pc, so lr must not be overwritten here and the return path must
    @ not depend on the epilogue form beyond that saved lr.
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
    ldr r3, .Lorig_get_entry8
    bx r3
.Lreplay_set:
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
    ldr r3, .Lorig_set_entry8
    bx r3
.Lreplay_rival:
    @ Reimplement MiscSaveBlock_RivalName (misc + 0x724).
    ldr r1, .Lrival_offset
    adds r0, r0, r1
    bx lr
.Lreplay_rival_setter:
    @ Reimplement MiscSaveBlock_SetRivalName: store the String chars
    @ at misc + 0x724 (original preset conversion skipped on load
    @ failure; a Chinese preset chosen in that state would be stored
    @ as-is, exactly like the stock translation patch). Falls through
    @ into the shared setter body; the player setter entry is the
    @ shared body itself.
    ldr r3, .Lrival_offset
    adds r0, r0, r3
.Lreplay_player_setter:
    @ Reimplement TrainerInfo_SetNameFromString (name at info + 0).
.Lsetter_common:
    movs r3, r0                  @ dest
    movs r0, r1                  @ String
    movs r1, r3
    movs r2, #8                 @ TRAINER_NAME_LEN
    ldr r3, .Lstring_to_chars
    bx r3
.Lreplay_player_template:
    @ Replay StringTemplate_SetPlayerName entry bytes (no PC-relative
    @ instructions: push {r3,r4,r5,lr}; movs r5,r0; movs r0,r2;
    @ movs r4,r1), then continue at entry+8 via ldr/bx (not BL, for
    @ the same saved-lr reason as the main-hook replays).
#if defined(ND_VARIANT_DP)
    push {r4, r5, lr}
    sub sp, #4
    movs r5, r0
    movs r4, r1
#else
    push {r3, r4, r5, lr}
    movs r5, r0
    movs r0, r2
    movs r4, r1
#endif
    ldr r3, .Lorig_template_entry8
    bx r3
#if ND_HAS_JOURNAL
.Lreplay_journal_get:
    @ JournalEntry_GetOnlineEventTrade fallback: the wrapper has the
    @ same signature as the original (r0=onlineEvent, r1=dest, r3
    @ unused), so retail degradation is a plain tail jump to the
    @ original entry. This BL site is reachable from the journal
    @ auto-display on continue, before any party/box read, so it
    @ must not jump straight into the overlay (see AUDIT.md).
    ldr r3, .Lorig_journal_get
    bx r3
#endif

    .align 2
.Lmagic_addr:
    .word ND_MODULE_MAGIC_ADDR
.Lmagic_value:
    .word ND_MODULE_MAGIC
.Lrival_offset:
    .word ND_RIVAL_OFFSET
.Lstring_to_chars:
    .word ND_STRING_TO_CHARS + 1
.Lorig_get_entry8:
    .word ND_GET_ENTRY + 8 + 1
.Lorig_set_entry8:
    .word ND_SET_ENTRY + 8 + 1
.Lorig_template_entry8:
    .word ND_TEMPLATE_ENTRY + 8 + 1
#if ND_HAS_JOURNAL
.Lorig_journal_get:
    .word ND_JOURNAL_GET_ORIG + 1
#endif
#ifdef ND_STUB_DIRECT_FS
.Lfs_load_overlay:
    .word ND_FS_LOAD_OVERLAY_ADDR
.Lloader_cookie_addr:
    .word ND_LOADER_COOKIE_ADDR
#endif
    .global NameDisplay_StubEnd
NameDisplay_StubEnd:

#endif /* ND_PLATINUM / ND_VARIANT_DP / ND_VARIANT_HGSS */
