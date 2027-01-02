/*
 * trainer_name.c - preset player/rival name display conversion.
 * PROTOTYPE, NOT TESTED ON HARDWARE/EMULATOR.
 *
 * The save keeps the Japanese preset name (kana, byte-identical to the
 * Japanese original); the game displays the Chinese preset name from
 * text bank 421. Only exact preset matches convert; a custom kana name
 * is stored and displayed as-is. The user does not enter Chinese
 * names, so no pinyin input path is involved.
 *
 * Hooks (JP Platinum arm9, see ADDRESSES.md):
 *   MiscSaveBlock_RivalName       0x02027420  getter, via loading stub
 *   MiscSaveBlock_SetRivalName    0x0202742C  setter, via loading stub
 *   TrainerInfo_SetNameFromString 0x02025A94  setter, via loading stub
 *   StringTemplate_SetPlayerName  0x0200B3D4  dialogue, via loading stub
 *
 * The rival getter's direct callers in pret/pokeplatinum are
 * StringTemplate_SetRivalName (src/string_template.c, dialogue
 * template) and Trainer_Encounter (src/trainer_data.c, rival battle
 * setup); both copy the returned chars immediately
 * (String_CopyChars / CharCode_Copy) and neither stores the pointer,
 * so returning a pointer into the const table is safe. Overlay
 * callers (journal display, frontier script commands, TV segments,
 * field script commands) reach the getter only through
 * StringTemplate_SetRivalName, so overlay residency does not affect
 * the getter hook, which lives in arm9 via the loading stub. In the
 * JP arm9 binary the getter has exactly two BL call sites
 * (0x0200B404 inside StringTemplate_SetRivalName and 0x02078A66 in
 * the rival-battle Trainer_Encounter; see ADDRESSES.md call-graph
 * scan). Overlay-resident callers have not been enumerated from
 * the binary; the pret evidence above covers the indirect paths.
 * Rival name in dialogue and rival battles remains a mandatory
 * emulator test (TESTING.md). The setters and
 * the dialogue hook are reimplemented in full (their entry bytes are
 * overwritten by trampolines and contain PC-relative loads, so they
 * are not replayed); original behaviour for non-preset names is
 * reproduced exactly. All four trampolines go through the arm9
 * loading stub (stub.S selectors 2-5), which loads the module on
 * first use and falls back to the original behaviour if loading
 * fails, so choosing a preset name without ever opening the pinyin
 * input cannot jump into unloaded memory. UNVERIFIED on
 * hardware/emulator.
 *
 * TrainerInfo_Name readers (trainer card, battle intro, continue
 * screen, OT fields, mail, records) are deliberately NOT hooked:
 * converting there would write Chinese names into save data.
 */

#include <stddef.h>
#include <nds/ndstypes.h>
#include "nd_game.h"
#if defined(ND_VARIANT_DP)
#include "preset_names_DP.h"
#elif defined(ND_VARIANT_HGSS)
#include "preset_names_HGSS.h"
#else
#include "preset_names.h"
#endif

typedef struct String String;

extern void String_CopyChars(String *dest, const u16 *src);
extern void String_ToChars(const String *str, u16 *dest, u32 maxLen);
extern void SetStringTemplateArg(void *template, int idx, String *str, int flag);

enum {
    CHAR_EOS = 0xFFFF,
    TRAINER_NAME_LEN = 8, /* 7 chars + EOS */
    RIVAL_NAME_OFFSET = ND_RIVAL_OFFSET, /* MiscSaveBlock.rivalName */
};

/* side 0 = Japanese (stored), side 1 = Chinese (displayed). */
static const u16 *LookupPreset(const u16 *name, int fromSide)
{
    if (!name)
        return NULL;
    /* Bounded compare: a stored name without a terminator within its
     * 8-u16 field must not scan past the field. */
    int i, j;
    for (i = 0; i < PRESET_NAME_COUNT; i++) {
        const u16 *preset = sPresetNames[i][fromSide];
        for (j = 0; j < TRAINER_NAME_LEN; j++) {
            if (name[j] != preset[j])
                break;
            if (name[j] == CHAR_EOS)
                return sPresetNames[i][fromSide ^ 1];
        }
    }
    return NULL;
}

static void CopyChars8(u16 *dest, const u16 *src)
{
    int i;
    for (i = 0; i < TRAINER_NAME_LEN; i++)
        dest[i] = src[i];
}

/* MiscSaveBlock_RivalName replacement: display Chinese preset name,
 * stored Japanese name untouched. */
const u16 *NameDisplay_RivalName(const void *misc)
{
    if (!misc)
        return NULL;
    const u16 *stored = (const u16 *)((const u8 *)misc + RIVAL_NAME_OFFSET);
    const u16 *cn = LookupPreset(stored, 0);
    return cn ? cn : stored;
}

/* Shared setter body: if the incoming String is a Chinese preset
 * name, store the Japanese preset instead; otherwise store as-is
 * (custom kana names, exactly like the original setters). */
static void StoreName(u16 *dest, const String *str)
{
    if (!dest || !str)
        return;
    u16 buf[TRAINER_NAME_LEN];
    const u16 *jp;
    int k;
    for (k = 0; k < TRAINER_NAME_LEN; k++)
        buf[k] = CHAR_EOS; /* never read uninitialised stack */
    String_ToChars(str, buf, TRAINER_NAME_LEN);
    buf[TRAINER_NAME_LEN - 1] = CHAR_EOS;
    jp = LookupPreset(buf, 1);
    if (jp) {
        CopyChars8(dest, jp);
    } else {
        int i, seenEos = 0;
        for (i = 0; i < TRAINER_NAME_LEN; i++)
            dest[i] = CHAR_EOS; /* no stale save bytes if copy fails */
        String_ToChars(str, dest, TRAINER_NAME_LEN);
        /* Pad after the terminator so no stale bytes stay in the
         * save name field. */
        for (i = 0; i < TRAINER_NAME_LEN; i++) {
            if (seenEos)
                dest[i] = CHAR_EOS;
            else if (dest[i] == CHAR_EOS)
                seenEos = 1;
        }
        dest[TRAINER_NAME_LEN - 1] = CHAR_EOS;
    }
}

/* MiscSaveBlock_SetRivalName replacement. */
void NameDisplay_SetRivalName(void *misc, const String *str)
{
    if (!misc)
        return;
    StoreName((u16 *)((u8 *)misc + RIVAL_NAME_OFFSET), str);
}

/* TrainerInfo_SetNameFromString replacement (name is the first
 * field of TrainerInfo). */
void NameDisplay_SetPlayerNameFromString(void *info, const String *str)
{
    if (!info)
        return;
    StoreName((u16 *)info, str);
}

/* StringTemplate_SetPlayerName replacement: dialogue shows the
 * Chinese preset name. Reimplements the original: copy name chars
 * into the template's scratch String (offset 0xC), then register it
 * as template argument idx with flag 0. The 0xC offset is not an
 * assumption from the US decompilation alone: the JP entry bytes
 * at 0x0200B3D4 disassemble to ldr r0,[r5,#0xc] before
 * String_CopyChars and ldr r2,[r5,#0xc] before SetStringTemplateArg
 * (ADDRESSES.md), and pret's struct StringTemplate has templateBuf
 * at +0xC (maxArgs/heapID/args/templateBuf). The NULL guard below
 * only covers a template whose scratch was never allocated, which
 * the original would dereference. */
void NameDisplay_SetPlayerNameTemplate(void *template, int idx, const void *info)
{
    if (!template || !info)
        return;
    const u16 *stored = (const u16 *)info;
    const u16 *cn = LookupPreset(stored, 0);
    String *scratch = *(String **)((u8 *)template + 0xC);
    if (!scratch)
        return;
    String_CopyChars(scratch, cn ? cn : stored);
    SetStringTemplateArg(template, idx, scratch, 0);
}
