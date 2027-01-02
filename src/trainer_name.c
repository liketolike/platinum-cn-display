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
 * The rival getter has exactly two callers in arm9 (dialogue template
 * and rival battle setup), both copy the returned chars immediately,
 * so returning a pointer into the const table is safe. The setters and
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
#include "preset_names.h"

typedef struct String String;

extern void String_CopyChars(String *dest, const u16 *src);
extern void String_ToChars(const String *str, u16 *dest, u32 maxLen);
extern void SetStringTemplateArg(void *template, int idx, String *str, int flag);

enum {
    CHAR_EOS = 0xFFFF,
    TRAINER_NAME_LEN = 8, /* 7 chars + EOS */
    RIVAL_NAME_OFFSET = 0x724, /* MiscSaveBlock.rivalName */
};

/* side 0 = Japanese (stored), side 1 = Chinese (displayed). */
static const u16 *LookupPreset(const u16 *name, int fromSide)
{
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
    const u16 *stored = (const u16 *)((const u8 *)misc + RIVAL_NAME_OFFSET);
    const u16 *cn = LookupPreset(stored, 0);
    return cn ? cn : stored;
}

/* Shared setter body: if the incoming String is a Chinese preset
 * name, store the Japanese preset instead; otherwise store as-is
 * (custom kana names, exactly like the original setters). */
static void StoreName(u16 *dest, const String *str)
{
    u16 buf[TRAINER_NAME_LEN];
    const u16 *jp;
    String_ToChars(str, buf, TRAINER_NAME_LEN);
    buf[TRAINER_NAME_LEN - 1] = CHAR_EOS;
    jp = LookupPreset(buf, 1);
    if (jp) {
        CopyChars8(dest, jp);
    } else {
        int i, seenEos = 0;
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
    StoreName((u16 *)((u8 *)misc + RIVAL_NAME_OFFSET), str);
}

/* TrainerInfo_SetNameFromString replacement (name is the first
 * field of TrainerInfo). */
void NameDisplay_SetPlayerNameFromString(void *info, const String *str)
{
    StoreName((u16 *)info, str);
}

/* StringTemplate_SetPlayerName replacement: dialogue shows the
 * Chinese preset name. Reimplements the original: copy name chars
 * into the template's scratch String (offset 0xC), then register it
 * as template argument idx with flag 0. */
void NameDisplay_SetPlayerNameTemplate(void *template, int idx, const void *info)
{
    const u16 *stored = (const u16 *)info;
    const u16 *cn = LookupPreset(stored, 0);
    String *scratch = *(String **)((u8 *)template + 0xC);
    String_CopyChars(scratch, cn ? cn : stored);
    SetStringTemplateArg(template, idx, scratch, 0);
}
