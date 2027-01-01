/*
 * name_display.c - PROTOTYPE SKELETON, NOT TESTED ON HARDWARE/EMULATOR.
 *
 * Goal: on top of Xzonn's Gen4 Chinese patch (Platinum), Pokemon display
 * their Chinese species name in-game, while the nickname field stored in
 * the save keeps the Japanese species name, so stock PKHeX shows the
 * Japanese name and legality is unaffected.
 *
 * Strategy (see DESIGN.md): hook only the two central functions in
 * arm9 pokemon.c:
 *   1. BoxPokemon_GetValue  (read/display side)
 *   2. BoxPokemon_SetValue  (write side)
 * plus keep the NPC-trade preset-nickname text bank (fld_trade) Japanese
 * at text-build time, exactly like Xzonn's japanese-names variant.
 *
 * JP addresses are in ADDRESSES.md; at build time they are provided
 * via symbols_Pt.ld (see tools/integrate.py in the repository).
 */

#include <stddef.h>
#include <nds/ndstypes.h>
#include "jp_species_names.h"

/* ---- PokemonDataParam values (pret/pokeplatinum generated list) ---- */
enum {
    MON_DATA_SPECIES = 5,          /* verify against generated/pokemon_data_params.txt */
    MON_DATA_IS_EGG = 76,          /* verify */
    MON_DATA_HAS_NICKNAME = 77,
    MON_DATA_NICKNAME = 117,
    MON_DATA_NICKNAME_AND_FLAG = 118,
    MON_DATA_NICKNAME_STRING = 119,
    MON_DATA_NICKNAME_STRING_AND_FLAG = 120,
    MON_DATA_SPECIES_NAME = 179,
};

enum {
    SPECIES_EGG = 494,
    SPECIES_BAD_EGG = 495,
    MON_NAME_LEN = 10,
    CHAR_EOS = 0xFFFF,
    HEAP_ID_SYSTEM = 0, /* verify */
};

/* ---- Original game functions (JP addresses TBD, see symbols_Pt.x) ---- */
typedef struct BoxPokemon BoxPokemon;
typedef struct String String;

/* JP Platinum arm9 addresses (see ADDRESSES.md):
 *   BoxPokemon_GetDataInternal 0x02073E58, BoxPokemon_SetDataInternal
 *   0x02074560, MessageLoader_GetSpeciesName 0x0200B1B4,
 *   String_CopyChars 0x0202391C, String_ToChars 0x020239E4,
 *   CharCode_Compare 0x0200220C.
 * The *_Orig symbols are replay wrappers in hooks.S that execute the
 * 8 bytes overwritten by the entry trampolines, then jump to entry+8.
 * Hooks sit on the *Internal functions (data already decrypted), so
 * both Pokemon_Get/SetValue and BoxPokemon_Get/SetValue paths are
 * covered: the Pokemon wrappers delegate nickname params to the box
 * internal functions. */
extern u32 BoxPokemon_GetValue_Orig(BoxPokemon *boxMon, int param, void *dest);
extern void BoxPokemon_SetValue_Orig(BoxPokemon *boxMon, int param, const void *value);
extern void MessageLoader_GetSpeciesName(u32 species, int heapID, u16 *dst);
extern void String_CopyChars(String *dest, const u16 *src);
extern void String_ToChars(const String *str, u16 *dest, u32 maxLen);
extern int CharCode_Compare(const u16 *a, const u16 *b); /* 0 if equal (verify) */

/* Recursion guard: our hooks call the original Get/SetValue with other
 * params; the trampoline must route those to the original directly.
 * Simplest: trampoline checks this flag. */
static volatile int sInHook;
static volatile int sRawMode;

/* Record writers that must store the raw Japanese nickname can bracket
 * their GetValue call with this. Prefer the conversion helpers below
 * at storage/display boundaries; raw mode is the fallback for call
 * sites that cannot be converted centrally. */
void NameDisplay_SetRawMode(int raw) { sRawMode = raw; }

/* ------------------------------------------------------------------ */
/* Read side: display Chinese species name when not nicknamed.        */
/* Covers StringTemplate_SetNickname (party menu, summary, battle     */
/* healthbox/messages, contest, trade animation, daycare, TV, ...),  */
/* PC boxes, GTS listing, etc., because they all read the nickname    */
/* through BoxPokemon_GetValue(MON_DATA_NICKNAME[_STRING]).           */
/* ------------------------------------------------------------------ */
u32 NameDisplay_GetValue(BoxPokemon *boxMon, int param, void *dest)
{
    if (sInHook || sRawMode ||
        (param != MON_DATA_NICKNAME &&
         param != MON_DATA_NICKNAME_STRING &&
         param != MON_DATA_NICKNAME_STRING_AND_FLAG)) {
        return BoxPokemon_GetValue_Orig(boxMon, param, dest);
    }

    sInHook = 1;
    u32 checksumFailed = BoxPokemon_GetValue_Orig(boxMon, 3 /* MON_DATA_CHECKSUM_FAILED */, NULL);
    u32 hasNickname = BoxPokemon_GetValue_Orig(boxMon, MON_DATA_HAS_NICKNAME, NULL);
    u32 isEgg = BoxPokemon_GetValue_Orig(boxMon, MON_DATA_IS_EGG, NULL);
    u32 species = BoxPokemon_GetValue_Orig(boxMon, MON_DATA_SPECIES, NULL);
    sInHook = 0;

    if (checksumFailed || hasNickname || species == 0 || species >= JP_SPECIES_NAME_COUNT) {
        /* Bad egg: original returns the (Chinese) bad-egg name. */
        /* Real nickname (or empty slot): show stored nickname as-is. */
        return BoxPokemon_GetValue_Orig(boxMon, param, dest);
    }

    /* Not nicknamed: display Chinese species name from the (Chinese)
     * monsname text bank. Eggs display the Chinese egg name, matching
     * what the stored nickname would have shown, so the species inside
     * the egg is not leaked. */
    u16 nameBuf[MON_NAME_LEN + 1];
    MessageLoader_GetSpeciesName(isEgg ? SPECIES_EGG : species,
                                 HEAP_ID_SYSTEM, nameBuf);

    if (param == MON_DATA_NICKNAME) {
        u16 *buf = (u16 *)dest;
        int i;
        for (i = 0; i < MON_NAME_LEN && nameBuf[i] != CHAR_EOS; i++)
            buf[i] = nameBuf[i];
        buf[i] = CHAR_EOS;
        return i;
    } else {
        String_CopyChars((String *)dest, nameBuf);
        return hasNickname; /* STRING_AND_FLAG returns the flag */
    }
}

/* ------------------------------------------------------------------ */
/* Write side: never store Chinese-encoded species/egg names.         */
/*                                                                    */
/* - MON_DATA_SPECIES_NAME: creation (Pokemon_InitWith), egg hatch,   */
/*   evolution rename and Shedinja all funnel through this case in    */
/*   BoxPokemon_SetDataInternal. Intercept at BoxPokemon_SetValue     */
/*   entry and write the Japanese name instead.                       */
/* - MON_DATA_NICKNAME_AND_FLAG / _STRING_AND_FLAG: naming screen.    */
/*   If the player confirms the Chinese species name (which the       */
/*   naming screen shows as the initial text thanks to the read       */
/*   hook) or types the Japanese species name, store the Japanese     */
/*   name with hasNickname = FALSE. Any other input is a real         */
/*   nickname and is stored as-is (warn the user: Chinese nicknames   */
/*   break stock-PKHeX legality, same as in Xzonn's patch).           */
/* - MON_DATA_NICKNAME / _STRING with the Chinese egg name: daycare   */
/*   egg creation writes MessageUtil_SpeciesName(SPECIES_EGG).         */
/*   Substitute the Japanese egg name. (Daycare also writes the       */
/*   species name directly in one path; that is caught by comparing   */
/*   against the Chinese species name of this mon.)                   */
/* ------------------------------------------------------------------ */
static int NameEquals(const u16 *a, const u16 *b)
{
    return CharCode_Compare(a, b) == 0;
}

void NameDisplay_SetValue(BoxPokemon *boxMon, int param, const void *value)
{
    if (sInHook) {
        BoxPokemon_SetValue_Orig(boxMon, param, value);
        return;
    }

    if (param == MON_DATA_SPECIES_NAME) {
        sInHook = 1;
        u32 species = BoxPokemon_GetValue_Orig(boxMon, MON_DATA_SPECIES, NULL);
        sInHook = 0;
        if (species < JP_SPECIES_NAME_COUNT) {
            /* Write Japanese species name into nickname field.
             * NOTE: MON_DATA_NICKNAME copies MON_NAME_LEN+1 u16 from
             * the source buffer, so pass a full-size buffer. */
            u16 buf[MON_NAME_LEN + 1];
            int i;
            for (i = 0; i < 6; i++)
                buf[i] = sJpSpeciesNames[species][i];
            for (; i < MON_NAME_LEN + 1; i++)
                buf[i] = CHAR_EOS;
            sInHook = 1;
            BoxPokemon_SetValue_Orig(boxMon, MON_DATA_NICKNAME, buf);
            sInHook = 0;
            return;
        }
        BoxPokemon_SetValue_Orig(boxMon, param, value);
        return;
    }

    if (param == MON_DATA_NICKNAME_AND_FLAG ||
        param == MON_DATA_NICKNAME_STRING_AND_FLAG ||
        param == MON_DATA_NICKNAME ||
        param == MON_DATA_NICKNAME_STRING) {
        u16 input[MON_NAME_LEN + 1];
        if (param == MON_DATA_NICKNAME_STRING ||
            param == MON_DATA_NICKNAME_STRING_AND_FLAG) {
            String_ToChars((const String *)value, input, MON_NAME_LEN + 1);
        } else {
            const u16 *src = (const u16 *)value;
            int i;
            for (i = 0; i < MON_NAME_LEN + 1; i++)
                input[i] = src[i];
        }

        sInHook = 1;
        u32 species = BoxPokemon_GetValue_Orig(boxMon, MON_DATA_SPECIES, NULL);
        sInHook = 0;

        u16 cnSpecies[MON_NAME_LEN + 1];
        u16 cnEgg[MON_NAME_LEN + 1];
        MessageLoader_GetSpeciesName(species, HEAP_ID_SYSTEM, cnSpecies);
        MessageLoader_GetSpeciesName(SPECIES_EGG, HEAP_ID_SYSTEM, cnEgg);

        const u16 *jpName = NULL;
        if (species < JP_SPECIES_NAME_COUNT &&
            (NameEquals(input, cnSpecies) ||
             NameEquals(input, sJpSpeciesNames[species]))) {
            jpName = sJpSpeciesNames[species];
        } else if (NameEquals(input, cnEgg) ||
                   NameEquals(input, sJpSpeciesNames[SPECIES_EGG])) {
            jpName = sJpSpeciesNames[SPECIES_EGG];
        }

        if (jpName) {
            u16 buf[MON_NAME_LEN + 1];
            int i;
            for (i = 0; i < 6; i++)
                buf[i] = jpName[i];
            for (; i < MON_NAME_LEN + 1; i++)
                buf[i] = CHAR_EOS;
            sInHook = 1;
            BoxPokemon_SetValue_Orig(boxMon, MON_DATA_NICKNAME, buf);
            {
                u8 hasNickname = 0;
                BoxPokemon_SetValue_Orig(boxMon, MON_DATA_HAS_NICKNAME,
                                         &hasNickname);
            }
            sInHook = 0;
            return;
        }

        /* A stored name that is neither the Chinese nor the Japanese
         * species/egg name is a real nickname. Some restore paths
         * (Battle Tower Wi-Fi team, photo album) write it back via
         * MON_DATA_NICKNAME[_STRING] without setting hasNickname;
         * without the flag the read hook would show the Chinese
         * species name and hide the real nickname. Set the flag so
         * the nickname displays as-is. (Stage 3, unverified.) */
        if (param == MON_DATA_NICKNAME || param == MON_DATA_NICKNAME_STRING) {
            BoxPokemon_SetValue_Orig(boxMon, param, value);
            sInHook = 1;
            u8 hasNickname = 1;
            BoxPokemon_SetValue_Orig(boxMon, MON_DATA_HAS_NICKNAME,
                                     &hasNickname);
            sInHook = 0;
            return;
        }
    }

    BoxPokemon_SetValue_Orig(boxMon, param, value);
}

/* ------------------------------------------------------------------ */
/* Record-system conversion helpers.                                  */
/*                                                                    */
/* Some save records store a nickname *string* plus species (Hall of  */
/* Fame, Wi-Fi Battle Tower team, dress-up photo album), some store   */
/* only a name string (journal online trade/GTS events), and some     */
/* store species + hasNickname + nickname-only-if-nicknamed (most TV  */
/* segments, battle videos) and need no conversion at all.            */
/*                                                                    */
/* For string-storage records: convert at the storage boundary        */
/* (Chinese species name -> Japanese, so the save stays Japanese)     */
/* and at the display boundary (Japanese species name -> Chinese).    */
/* True nicknames pass through unchanged in both directions.          */
/* Ambiguity: a true nickname exactly equal to the species name in    */
/* either language is treated as "not nicknamed"; display result is   */
/* the same name in the other language, storage stays Japanese.       */
/* ------------------------------------------------------------------ */
static void CopyName(u16 *out, const u16 *in, int outLen)
{
    int i;
    for (i = 0; i < outLen - 1 && in[i] != CHAR_EOS; i++)
        out[i] = in[i];
    out[i] = CHAR_EOS;
}

/* in: name as read through the display hook (Chinese if not
 * nicknamed). out: name to store in the save (Japanese). */
void NameDisplay_ConvertForStorage(u32 species, const u16 *in, u16 *out, int outLen)
{
    if (species < JP_SPECIES_NAME_COUNT) {
        u16 cn[MON_NAME_LEN + 1];
        MessageLoader_GetSpeciesName(species, HEAP_ID_SYSTEM, cn);
        if (NameEquals(in, cn)) {
            CopyName(out, sJpSpeciesNames[species], outLen);
            return;
        }
    }
    CopyName(out, in, outLen);
}

/* stored: name from the save (Japanese if not nicknamed).
 * out: name to display (Chinese species name). */
void NameDisplay_ConvertForDisplay(u32 species, const u16 *stored, u16 *out, int outLen)
{
    if (species < JP_SPECIES_NAME_COUNT &&
        NameEquals(stored, sJpSpeciesNames[species])) {
        u16 cn[MON_NAME_LEN + 1];
        MessageLoader_GetSpeciesName(species, HEAP_ID_SYSTEM, cn);
        CopyName(out, cn, outLen);
        return;
    }
    CopyName(out, stored, outLen);
}

/* Species-unknown variants (journal online events store only the
 * name). Reverse lookup over all species; only used at record
 * creation/display time, so the linear scan is acceptable.
 * Returns species id or -1. */
int NameDisplay_FindSpeciesByJapaneseName(const u16 *name)
{
    int i;
    for (i = 1; i < JP_SPECIES_NAME_COUNT; i++) {
        if (NameEquals(name, sJpSpeciesNames[i]))
            return i;
    }
    return -1;
}

int NameDisplay_FindSpeciesByChineseName(const u16 *name)
{
    int i;
    for (i = 1; i < JP_SPECIES_NAME_COUNT; i++) {
        u16 cn[MON_NAME_LEN + 1];
        MessageLoader_GetSpeciesName(i, HEAP_ID_SYSTEM, cn);
        if (NameEquals(name, cn))
            return i;
    }
    return -1;
}

void NameDisplay_ConvertForStorageNoSpecies(const u16 *in, u16 *out, int outLen)
{
    int species = NameDisplay_FindSpeciesByChineseName(in);
    if (species >= 0)
        CopyName(out, sJpSpeciesNames[species], outLen);
    else
        CopyName(out, in, outLen);
}

void NameDisplay_ConvertForDisplayNoSpecies(const u16 *stored, u16 *out, int outLen)
{
    int species = NameDisplay_FindSpeciesByJapaneseName(stored);
    if (species >= 0) {
        u16 cn[MON_NAME_LEN + 1];
        MessageLoader_GetSpeciesName(species, HEAP_ID_SYSTEM, cn);
        CopyName(out, cn, outLen);
    } else {
        CopyName(out, stored, outLen);
    }
}
