/*
 * name_display.c - PROTOTYPE, NOT TESTED ON HARDWARE/EMULATOR.
 *
 * Goal: on top of Xzonn's Gen4 Chinese patch (Platinum), Pokemon display
 * their Chinese species name in-game, while the nickname field stored in
 * the save keeps the Japanese species name, so stock PKHeX shows the
 * Japanese name and legality is unaffected.
 *
 * Strategy (see DESIGN.md): the species-name conversion sits on the
 * two central functions in arm9 pokemon.c (BoxPokemon_GetDataInternal
 * read side, BoxPokemon_SetDataInternal write side); record systems
 * and preset trainer names add their own boundary hooks in
 * record_hooks.c / trainer_name.c. The NPC-trade preset-nickname text
 * bank (fld_trade) stays Japanese at text-build time, exactly like
 * Xzonn's japanese-names variant.
 *
 * JP addresses are in ADDRESSES.md; at build time they are provided
 * via symbols_Pt.ld (see tools/integrate.py in the repository).
 *
 * pret/pokeplatinum order evidence used below (US decompilation;
 * JP binary behaviour itself is unverified):
 *  - Egg_SetInitialData (daycare) writes the egg name via
 *    MON_DATA_NICKNAME_STRING *before* MON_DATA_IS_EGG is set by
 *    Daycare_GiveEggFromDaycare, while Egg_CreateEgg sets isEgg
 *    first. Egg-name substitution therefore must not depend on the
 *    isEgg flag timing on the system paths (117/119).
 *  - Egg_CreateHatchedMon sets isEgg = 70 (not 1), then writes the
 *    species name via MON_DATA_NICKNAME and clears hasNickname;
 *    egg_hatch.c then sets isEgg = FALSE and writes
 *    MON_DATA_SPECIES_NAME. isEgg == 1 is the only true-egg state.
 *  - Pokemon_InitWith sets language (game language) before species
 *    and MON_DATA_SPECIES_NAME. Frontier/photo restore write the
 *    nickname while language is still the game language and only
 *    afterwards restore the recorded language (frontier) or never
 *    (photo); NPC trade writes the preset nickname, then
 *    hasNickname = TRUE, then language. No pret writer sets a
 *    foreign language before a 117/119 nickname write; the GBA
 *    migrator sets language first but writes via
 *    MON_DATA_NICKNAME_AND_FLAG (118) and then explicitly sets
 *    hasNickname for foreign Pokemon.
 *  - Read side bad egg: MON_DATA_NICKNAME (117) loads
 *    SPECIES_BAD_EGG via MessageLoader_GetSpeciesName and
 *    119/120 via MessageUtil_SpeciesName when checksumFailed.
 *    The hook fills the Chinese bad-egg name itself so the result
 *    does not depend on that branch existing in the JP binary.
 */

#include <stddef.h>
#include <nds/ndstypes.h>
#include "jp_species_names.h"
#include "nd_game.h"

/* ---- PokemonDataParam values (pret/pokeplatinum generated list;
 * Diamond/Pearl shift the nickname parameters down by one and
 * HeartGold/SoulSilver raise the ceiling to 187 - see nd_game.h) ---- */
enum {
    MON_DATA_SPECIES = 5,
    MON_DATA_LANGUAGE = 12,
    LANGUAGE_JAPANESE = 1,
    MON_DATA_IS_EGG = 76,
    MON_DATA_HAS_NICKNAME = 77,
    MON_DATA_NICKNAME = ND_MON_NICKNAME,
    MON_DATA_NICKNAME_AND_FLAG = ND_MON_NICKNAME_AND_FLAG,
    MON_DATA_NICKNAME_STRING = ND_MON_NICKNAME_STRING,
    MON_DATA_NICKNAME_STRING_AND_FLAG = ND_MON_NICKNAME_STRING_AND_FLAG,
    MON_DATA_SPECIES_NAME = ND_MON_SPECIES_NAME,
};

enum {
    SPECIES_EGG = 494,
    SPECIES_BAD_EGG = 495,
    MON_NAME_LEN = 10,
    CHAR_EOS = 0xFFFF,
    HEAP_ID_SYSTEM = 0,
};

/* ---- Original game functions (JP addresses in symbols_Pt.ld) ---- */
typedef struct BoxPokemon BoxPokemon;
typedef struct String String;

/* JP Platinum arm9 addresses (see ADDRESSES.md):
 *   BoxPokemon_GetDataInternal 0x02073E58, BoxPokemon_SetDataInternal
 *   0x02074560, MessageLoader_GetSpeciesName 0x0200B1B4,
 *   String_CopyChars 0x0202391C, String_ToChars 0x020239E4.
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

/* Re-entrancy depth counter. The *_Orig replay wrappers bypass the
 * trampolines, so nested hook entry is not expected; the counter is
 * a guard so that any future routing through the trampoline (or a
 * record wrapper calling back into Get/SetValue while a conversion
 * is in progress) degrades to the original function instead of
 * recursing. Every increment is paired with a decrement on all
 * paths through the helpers below. There is deliberately no global
 * "raw mode" switch: record boundaries convert explicitly, so no
 * mode state can leak into unrelated calls. */
static volatile int sHookDepth;

/* Bounded name equality: never scans past limit u16, so a record field
 * without a terminator cannot run away. Equal means both strings end
 * at the same position within the limit. NULL never equals. */
static int NameEqualsBounded(const u16 *a, const u16 *b, int limit)
{
    int i;
    if (!a || !b || limit <= 0)
        return 0;
    for (i = 0; i < limit; i++) {
        if (a[i] != b[i])
            return 0;
        if (a[i] == CHAR_EOS)
            return 1;
    }
    return 0;
}

static int NameEquals(const u16 *a, const u16 *b)
{
    return NameEqualsBounded(a, b, MON_NAME_LEN + 1);
}

/* Copy a name into an 11-u16 field: stop at the first terminator and
 * pad the rest of the field with terminators, so no bytes after the
 * terminator (stack residue, source garbage) reach the save. */
static void CopyName11(u16 *out, const u16 *in)
{
    int i = 0;
    while (i < MON_NAME_LEN && in[i] != CHAR_EOS) {
        out[i] = in[i];
        i++;
    }
    for (; i < MON_NAME_LEN + 1; i++)
        out[i] = CHAR_EOS;
}

/* Single-species Chinese-name cache. MessageLoader_GetSpeciesName
 * allocates a loader, opens the message NARC and frees both on every
 * call; the read hook is called for every party/box/battle name, so
 * caching the last species avoids repeated heap churn in the common
 * case. A full 496-entry cache (or an embedded Chinese table) would
 * cost about 6 KB of overlay arena, which is not justified: reverse
 * lookups (journal records only) still load names sequentially, one
 * loader at a time, and are additionally memoised by last result in
 * FindSpeciesByChineseName below. The game calls these hooks from
 * the main thread only; the cache is filled via a local buffer and
 * the species tag is stored last, so a hypothetical re-entrant call
 * can at worst cause a reload, never a torn name being returned for
 * the wrong species (the tag is re-checked after copying out). */
static volatile u32 sCnCacheSpecies = 0xFFFFFFFFu;
static u16 sCnCacheName[MON_NAME_LEN + 1];

/* Fetch a Chinese species/egg/bad-egg name and force termination.
 * Contract: species must be < JP_SPECIES_NAME_COUNT (callers range
 * check before any text-bank lookup); buf holds MON_NAME_LEN+1 u16. */
static void GetChineseName(u32 species, u16 *buf)
{
    if (species == sCnCacheSpecies) {
        CopyName11(buf, sCnCacheName);
        if (species == sCnCacheSpecies)
            return;
    }
    /* Prefill with terminators: if the loader ever fails to write
     * (heap exhaustion inside MessageLoader), the result is an empty
     * name instead of uninitialised stack bytes being displayed,
     * cached and compared against. */
    {
        int i;
        for (i = 0; i < MON_NAME_LEN + 1; i++)
            buf[i] = CHAR_EOS;
    }
    MessageLoader_GetSpeciesName(species, HEAP_ID_SYSTEM, buf);
    buf[MON_NAME_LEN] = CHAR_EOS;
    /* Normalise padding after the terminator before caching. */
    {
        u16 clean[MON_NAME_LEN + 1];
        CopyName11(clean, buf);
        CopyName11(buf, clean);
        CopyName11(sCnCacheName, clean);
        sCnCacheSpecies = species;
    }
}

/* Write a Japanese table name (or an empty name when jpName is NULL)
 * into the nickname field and set hasNickname accordingly. */
static void WriteStoredName(BoxPokemon *boxMon, const u16 *jpName, int hasNickname)
{
    u16 buf[MON_NAME_LEN + 1];
    u8 flag = hasNickname ? 1 : 0;
    if (jpName) {
        CopyName11(buf, jpName);
    } else {
        int i;
        for (i = 0; i < MON_NAME_LEN + 1; i++)
            buf[i] = CHAR_EOS;
    }
    sHookDepth++;
    BoxPokemon_SetValue_Orig(boxMon, MON_DATA_NICKNAME, buf);
    BoxPokemon_SetValue_Orig(boxMon, MON_DATA_HAS_NICKNAME, &flag);
    sHookDepth--;
}

/* ------------------------------------------------------------------ */
/* Read side: display Chinese species name when not nicknamed.        */
/* Covers StringTemplate_SetNickname (party menu, summary, battle     */
/* healthbox/messages, contest, trade animation, daycare, TV, ...),  */
/* PC boxes, GTS listing, etc., because they all read the nickname    */
/* through BoxPokemon_GetValue(MON_DATA_NICKNAME[_STRING]).           */
/*                                                                    */
/* Contract: dest must point to an 11-u16 buffer (117) or a String    */
/* (119/120), as in the original. NULL dest is rejected without      */
/* calling the original (which would dereference it). Return values  */
/* mirror the original: 117 returns MON_NAME_LEN, 119 returns 0,     */
/* 120 returns hasNickname. The 117 buffer is filled for all 11 u16  */
/* (name + terminator padding), exactly like the original copy.      */
/* ------------------------------------------------------------------ */
u32 NameDisplay_GetValue(BoxPokemon *boxMon, int param, void *dest)
{
    if (!boxMon)
        return 0;
    if (sHookDepth > 0 ||
        (param != MON_DATA_NICKNAME &&
         param != MON_DATA_NICKNAME_STRING &&
         param != MON_DATA_NICKNAME_STRING_AND_FLAG)) {
        return BoxPokemon_GetValue_Orig(boxMon, param, dest);
    }
    if (!dest)
        return 0;

    sHookDepth++;
    u32 checksumFailed = BoxPokemon_GetValue_Orig(boxMon, 3 /* MON_DATA_CHECKSUM_FAILED */, NULL);
    u32 hasNickname = BoxPokemon_GetValue_Orig(boxMon, MON_DATA_HAS_NICKNAME, NULL);
    u32 isEgg = BoxPokemon_GetValue_Orig(boxMon, MON_DATA_IS_EGG, NULL);
    u32 species = BoxPokemon_GetValue_Orig(boxMon, MON_DATA_SPECIES, NULL);
    sHookDepth--;

    u16 nameBuf[MON_NAME_LEN + 1];
    if (checksumFailed) {
        /* Bad egg: fill the Chinese bad-egg name directly for all
         * three params (pret original also looks it up; see header). */
        GetChineseName(SPECIES_BAD_EGG, nameBuf);
    } else if (species >= JP_SPECIES_NAME_COUNT && !hasNickname && !isEgg) {
        /* Corrupt species with no nickname: do NOT delegate to the
         * original, whose nickname branch would index the text bank
         * with the out-of-range species. The stored nickname field
         * is not reachable from here, so show the bad-egg name. */
        GetChineseName(SPECIES_BAD_EGG, nameBuf);
    } else if (hasNickname || species == 0 || species >= JP_SPECIES_NAME_COUNT) {
        /* Real nickname or empty slot: show the stored nickname
         * as-is. A corrupt species reaching here has a nickname or
         * is an egg, so the original copies the nickname / egg name
         * and never looks the species up. */
        return BoxPokemon_GetValue_Orig(boxMon, param, dest);
    } else {
        /* Not nicknamed: Chinese species name from the (Chinese)
         * monsname text bank. Eggs display the Chinese egg name so
         * the species inside the egg is not leaked. A stored species
         * of 494/495 displays the egg/bad-egg name respectively. */
        GetChineseName(isEgg ? SPECIES_EGG : species, nameBuf);
    }

    if (param == MON_DATA_NICKNAME) {
        CopyName11((u16 *)dest, nameBuf);
        return MON_NAME_LEN;
    }
    String_CopyChars((String *)dest, nameBuf);
    return (param == MON_DATA_NICKNAME_STRING_AND_FLAG) ? hasNickname : 0;
}

/* Pure Latin-script name test for the foreign-language guard below.
 * Gen4 charcodes: A-Z 0x012B-0x0144, a-z 0x0145-0x015E, Latin-1
 * letters up to 0x01A2, plus '.' 0x01AE, '-' 0x01BE, space 0x01DE
 * (Xzonn CharTable.txt; kana keep their original codes below
 * 0x012B and Hanzi are appended from 0x01FF). Foreign (EN/FR/DE/
 * ES/IT) species names consist solely of these codes. Korean
 * Hangul names are not covered and remain a documented residual. */
static int IsLatinName(const u16 *name)
{
    int i, letters = 0;
    for (i = 0; i < MON_NAME_LEN && name[i] != CHAR_EOS; i++) {
        u16 c = name[i];
        if (c >= 0x012B && c <= 0x01A2)
            letters++;
        else if (c != 0x01AE && c != 0x01BE && c != 0x01DE)
            return 0;
    }
    return letters > 0;
}

/* ------------------------------------------------------------------ */
/* Write side: never store Chinese-encoded species/egg names.         */
/*                                                                    */
/* - MON_DATA_SPECIES_NAME (179): creation (Pokemon_InitWith), egg    */
/*   hatch, evolution rename and Shedinja funnel through here. The   */
/*   Japanese name is written and hasNickname cleared. Species 0     */
/*   and species >= 496 store an empty name (no text-bank lookup).   */
/*   A true egg (isEgg == 1) stores the Japanese egg name.           */
/* - System paths 117/119 (daycare egg creation, hatch, frontier/    */
/*   photo restore, NPC trade, contest): a Chinese or Japanese egg   */
/*   or bad-egg name always stores the Japanese egg/bad-egg name     */
/*   with hasNickname cleared, regardless of isEgg timing; a         */
/*   Chinese/Japanese species name stores the Japanese species name  */
/*   (Japanese egg name on a true egg). Anything else is a real       */
/*   nickname and is stored sanitised (terminator-padded).           */
/* - Player naming paths 118/120: confirming the Chinese (or typing  */
/*   the Japanese) species name stores the Japanese name with        */
/*   hasNickname cleared. Typing the egg/bad-egg name is a real      */
/*   nickname and is preserved with hasNickname set.                 */
/*                                                                    */
/* Contract: value must be an 11-u16 buffer (117/118) or a String    */
/* (119/120); 179 ignores value. NULL value on nickname params is    */
/* rejected as a no-op (the original would dereference it).          */
/* ------------------------------------------------------------------ */
void NameDisplay_SetValue(BoxPokemon *boxMon, int param, const void *value)
{
    if (!boxMon)
        return;
    if (sHookDepth > 0) {
        BoxPokemon_SetValue_Orig(boxMon, param, value);
        return;
    }

    if (param == MON_DATA_SPECIES_NAME) {
        sHookDepth++;
        u32 species = BoxPokemon_GetValue_Orig(boxMon, MON_DATA_SPECIES, NULL);
        u32 isEgg = BoxPokemon_GetValue_Orig(boxMon, MON_DATA_IS_EGG, NULL);
        sHookDepth--;
        if (species == 0 || species >= JP_SPECIES_NAME_COUNT) {
            /* Empty slot / corrupt species: store an empty name,
             * never look the species up in the text bank. */
            WriteStoredName(boxMon, NULL, 0);
        } else if (isEgg == 1 && species != SPECIES_BAD_EGG) {
            WriteStoredName(boxMon, sJpSpeciesNames[SPECIES_EGG], 0);
        } else {
            WriteStoredName(boxMon, sJpSpeciesNames[species], 0);
        }
        return;
    }

    if (param != MON_DATA_NICKNAME_AND_FLAG &&
        param != MON_DATA_NICKNAME_STRING_AND_FLAG &&
        param != MON_DATA_NICKNAME &&
        param != MON_DATA_NICKNAME_STRING) {
        BoxPokemon_SetValue_Orig(boxMon, param, value);
        return;
    }
    if (!value)
        return;

    const int playerNaming = (param == MON_DATA_NICKNAME_AND_FLAG ||
                              param == MON_DATA_NICKNAME_STRING_AND_FLAG);
    u16 input[MON_NAME_LEN + 1];
    if (param == MON_DATA_NICKNAME_STRING ||
        param == MON_DATA_NICKNAME_STRING_AND_FLAG) {
        u16 raw[MON_NAME_LEN + 1];
        int i;
        for (i = 0; i < MON_NAME_LEN + 1; i++)
            raw[i] = CHAR_EOS; /* never read uninitialised stack */
        String_ToChars((const String *)value, raw, MON_NAME_LEN + 1);
        raw[MON_NAME_LEN] = CHAR_EOS;
        CopyName11(input, raw);
    } else {
        /* Stop at the first terminator; do not read or store any
         * bytes after it. */
        CopyName11(input, (const u16 *)value);
    }

    sHookDepth++;
    u32 species = BoxPokemon_GetValue_Orig(boxMon, MON_DATA_SPECIES, NULL);
    u32 isEgg = BoxPokemon_GetValue_Orig(boxMon, MON_DATA_IS_EGG, NULL);
    u32 language = BoxPokemon_GetValue_Orig(boxMon, MON_DATA_LANGUAGE, NULL);
    sHookDepth--;

    /* Empty name: fall back to species/egg-name behaviour instead of
     * storing a blank nickname with hasNickname set. */
    if (input[0] == CHAR_EOS) {
        if (species == 0 || species >= JP_SPECIES_NAME_COUNT)
            WriteStoredName(boxMon, NULL, 0);
        else if (isEgg == 1 && species != SPECIES_BAD_EGG)
            WriteStoredName(boxMon, sJpSpeciesNames[SPECIES_EGG], 0);
        else
            WriteStoredName(boxMon, sJpSpeciesNames[species], 0);
        return;
    }

    if (!playerNaming) {
        /* System path: egg/bad-egg names convert unconditionally,
         * independent of isEgg timing (daycare writes the egg name
         * before setting isEgg; see header evidence). */
        u16 cnEgg[MON_NAME_LEN + 1];
        GetChineseName(SPECIES_EGG, cnEgg);
        if (NameEquals(input, cnEgg) ||
            NameEquals(input, sJpSpeciesNames[SPECIES_EGG])) {
            WriteStoredName(boxMon, sJpSpeciesNames[SPECIES_EGG], 0);
            return;
        }
        u16 cnBadEgg[MON_NAME_LEN + 1];
        GetChineseName(SPECIES_BAD_EGG, cnBadEgg);
        if (NameEquals(input, cnBadEgg) ||
            NameEquals(input, sJpSpeciesNames[SPECIES_BAD_EGG])) {
            WriteStoredName(boxMon, sJpSpeciesNames[SPECIES_BAD_EGG], 0);
            return;
        }
    }

    if (species >= 1 && species < JP_SPECIES_NAME_COUNT) {
        u16 cnSpecies[MON_NAME_LEN + 1];
        GetChineseName(species, cnSpecies);
        if (NameEquals(input, cnSpecies) ||
            NameEquals(input, sJpSpeciesNames[species])) {
            /* Species name confirmed/written. On a true egg this
             * must not leak or store the species inside: store the
             * Japanese egg name. isEgg == 70 is the hatch-internal
             * marker and stores the species name. */
            if (isEgg == 1 && species != SPECIES_BAD_EGG)
                WriteStoredName(boxMon, sJpSpeciesNames[SPECIES_EGG], 0);
            else
                WriteStoredName(boxMon, sJpSpeciesNames[species], 0);
            return;
        }
    }

    /* Real nickname (or a foreign species name, see below): store
     * the sanitised input. Flag rules:
     *  - Player naming (118/120): hasNickname set, exactly like the
     *    original comparison against the species name.
     *  - System paths (117/119) with Japanese or unset language:
     *    hasNickname set. Restore paths (frontier/photo) build a
     *    Japanese-language temp mon, so a restored true nickname
     *    displays as itself instead of the Chinese species name.
     *  - System paths with a foreign language already set: no pret
     *    writer does this (see header), so this is defensive. A
     *    pure Latin-script name is assumed to be the foreign
     *    species name and is NOT mislabelled as a nickname
     *    (hasNickname cleared; the read hook then shows the
     *    Chinese species name and the stored foreign name stays
     *    legal). Any other name is a true nickname. Residual: a
     *    foreign true nickname in pure Latin script, or a Korean
     *    species name, written this way would be misclassified;
     *    documented in DESIGN.md/TESTING.md. */
    int hasNickname = 1;
    if (!playerNaming && language != LANGUAGE_JAPANESE && language != 0 &&
        IsLatinName(input))
        hasNickname = 0;
    sHookDepth++;
    BoxPokemon_SetValue_Orig(boxMon, MON_DATA_NICKNAME, input);
    {
        u8 flag = hasNickname ? 1 : 0;
        BoxPokemon_SetValue_Orig(boxMon, MON_DATA_HAS_NICKNAME, &flag);
    }
    sHookDepth--;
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
/*                                                                    */
/* Contract: in/stored and out must be non-NULL, outLen >= 2 (name   */
/* plus terminator; record fields are 11 or 12 u16). Invalid         */
/* arguments are a no-op, except that a valid out with invalid       */
/* input is filled with terminators so no stale bytes remain.        */
/* Input is read bounded by outLen; output is always terminator-     */
/* padded to outLen.                                                  */
/*                                                                    */
/* Ambiguity (documented, narrowed where possible): records do not   */
/* store hasNickname/isEgg, so a true nickname exactly equal to the  */
/* species name, egg name or bad-egg name in either language is      */
/* treated as "not nicknamed" at the record boundary. Display        */
/* result is the same name in the other language and storage stays   */
/* Japanese, so the save remains legal; only the nickname/species    */
/* distinction is lost inside that record. Egg names cannot be       */
/* narrowed by species because an egg record stores the species      */
/* inside the egg together with the egg name. Species 0 records      */
/* store an empty name; species >= 496 never indexes the text bank   */
/* and the name passes through (egg/bad-egg names still convert).    */
/* ------------------------------------------------------------------ */
static void CopyName(u16 *out, const u16 *in, int outLen)
{
    /* Fill the whole field: name + terminator + terminator padding,
     * so no uninitialised stack bytes leak into a save record. */
    int i = 0;
    while (i < outLen - 1 && in[i] != CHAR_EOS) {
        out[i] = in[i];
        i++;
    }
    for (; i < outLen; i++)
        out[i] = CHAR_EOS;
}

static void FillEmpty(u16 *out, int outLen)
{
    int i;
    for (i = 0; i < outLen; i++)
        out[i] = CHAR_EOS;
}

/* in: name as read through the display hook (Chinese if not
 * nicknamed). out: name to store in the save (Japanese). */
void NameDisplay_ConvertForStorage(u32 species, const u16 *in, u16 *out, int outLen)
{
    if (!out || outLen < 2)
        return;
    if (!in) {
        FillEmpty(out, outLen);
        return;
    }
    if (species == 0) {
        FillEmpty(out, outLen);
        return;
    }
    /* Egg/bad-egg in a record: the stored species is the species
     * inside the egg (or a corrupt value), but the name is the
     * egg/bad-egg name. Convert regardless of species. */
    {
        u16 cnEgg[MON_NAME_LEN + 1];
        GetChineseName(SPECIES_EGG, cnEgg);
        if (NameEqualsBounded(in, cnEgg, outLen)) {
            CopyName(out, sJpSpeciesNames[SPECIES_EGG], outLen);
            return;
        }
        u16 cnBadEgg[MON_NAME_LEN + 1];
        GetChineseName(SPECIES_BAD_EGG, cnBadEgg);
        if (NameEqualsBounded(in, cnBadEgg, outLen)) {
            CopyName(out, sJpSpeciesNames[SPECIES_BAD_EGG], outLen);
            return;
        }
    }
    if (species >= 1 && species < JP_SPECIES_NAME_COUNT) {
        u16 cn[MON_NAME_LEN + 1];
        GetChineseName(species, cn);
        if (NameEqualsBounded(in, cn, outLen)) {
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
    if (!out || outLen < 2)
        return;
    if (!stored) {
        FillEmpty(out, outLen);
        return;
    }
    /* Stored Japanese egg/bad-egg name (old or new record) displays
     * as the Chinese egg/bad-egg name, whatever species the record
     * carries. */
    if (NameEqualsBounded(stored, sJpSpeciesNames[SPECIES_EGG], outLen)) {
        u16 cnEgg[MON_NAME_LEN + 1];
        GetChineseName(SPECIES_EGG, cnEgg);
        CopyName(out, cnEgg, outLen);
        return;
    }
    if (NameEqualsBounded(stored, sJpSpeciesNames[SPECIES_BAD_EGG], outLen)) {
        u16 cnBadEgg[MON_NAME_LEN + 1];
        GetChineseName(SPECIES_BAD_EGG, cnBadEgg);
        CopyName(out, cnBadEgg, outLen);
        return;
    }
    if (species >= 1 && species < JP_SPECIES_NAME_COUNT &&
        NameEqualsBounded(stored, sJpSpeciesNames[species], outLen)) {
        u16 cn[MON_NAME_LEN + 1];
        GetChineseName(species, cn);
        CopyName(out, cn, outLen);
        return;
    }
    CopyName(out, stored, outLen);
}

/* Species-unknown variants (journal online events store only the
 * name). Reverse lookup over all species including egg (494) and
 * bad egg (495); only used at record creation/display time.
 * Returns species id or -1. Chinese and Japanese species names are
 * unique and cross-disjoint (asserted by tools/gen_jp_names.py;
 * species 0 is the same placeholder in both languages and is
 * excluded here), so the reverse lookup is unambiguous except for
 * the true-nickname-equals-species-name case documented above. */
int NameDisplay_FindSpeciesByJapaneseName(const u16 *name)
{
    int i;
    if (!name)
        return -1;
    for (i = 1; i <= SPECIES_BAD_EGG; i++) {
        if (NameEqualsBounded(name, sJpSpeciesNames[i], 12))
            return i;
    }
    return -1;
}

int NameDisplay_FindSpeciesByChineseName(const u16 *name)
{
    /* Last-result memo: journal creation/display for the same
     * species repeats; the full scan loads each Chinese name once
     * through the single-species cache path (sequential loader
     * init/free, never nested). Batch-loading the whole bank would
     * need either about 6 KB of arena cache or new MessageLoader
     * import addresses that are not verified for the JP binary, so
     * it is deliberately not done. */
    static u16 sLastCnName[MON_NAME_LEN + 1];
    static int sLastCnSpecies = -1;
    int i;
    if (!name)
        return -1;
    if (sLastCnSpecies >= 0 && NameEqualsBounded(name, sLastCnName, 12))
        return sLastCnSpecies;
    for (i = 1; i <= SPECIES_BAD_EGG; i++) {
        u16 cn[MON_NAME_LEN + 1];
        GetChineseName((u32)i, cn);
        if (NameEqualsBounded(name, cn, 12)) {
            CopyName11(sLastCnName, cn);
            sLastCnSpecies = i;
            return i;
        }
    }
    return -1;
}

void NameDisplay_ConvertForStorageNoSpecies(const u16 *in, u16 *out, int outLen)
{
    if (!out || outLen < 2)
        return;
    if (!in) {
        FillEmpty(out, outLen);
        return;
    }
    int species = NameDisplay_FindSpeciesByChineseName(in);
    if (species >= 0)
        CopyName(out, sJpSpeciesNames[species], outLen);
    else
        CopyName(out, in, outLen);
}

void NameDisplay_ConvertForDisplayNoSpecies(const u16 *stored, u16 *out, int outLen)
{
    if (!out || outLen < 2)
        return;
    if (!stored) {
        FillEmpty(out, outLen);
        return;
    }
    int species = NameDisplay_FindSpeciesByJapaneseName(stored);
    if (species >= 0) {
        u16 cn[MON_NAME_LEN + 1];
        GetChineseName((u32)species, cn);
        CopyName(out, cn, outLen);
    } else {
        CopyName(out, stored, outLen);
    }
}
