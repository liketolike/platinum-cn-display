/*
 * record_hooks.c - boundary conversion for record systems that store a
 * nickname *string* (DESIGN.md section B). Storage side converts a
 * Chinese species name to the Japanese name before it reaches the save;
 * display side converts back on a RAM copy. True nicknames pass through.
 *
 * JP Platinum addresses: see RECORD_ADDRESSES.md (high confidence,
 * NOT verified on emulator/hardware).
 *
 * Hook styles, chosen to minimise trampoline risk:
 *  - Call-site BL rewrite (wrapper calls the original entry directly,
 *    no replay needed): HallOfFame_AddEntry, CopyPokemonToFrontierMon,
 *    PhotoPokemon_SetDataFromMon (2 sites), TV save inner BL.
 *  - Call-site BL rewrite to the arm9 loading stub (selector 6,
 *    dispatch table entry 6): JournalEntry_GetOnlineEventTrade,
 *    reachable from the journal auto-display on continue before
 *    the module is otherwise loaded.
 *  - Program-table pointer rewrite: TV display.
 *  - Entry trampoline (12 bytes, push {r3,lr} prologue in hooks.S,
 *    replay stub generated at build time from the original entry
 *    bytes): HallOfFame_GetEntryPokemonData,
 *    JournalEntry_CreateEventGotPokemonFromTrade/GTS.
 */
#include <stddef.h>
#include <nds/ndstypes.h>
#include "nd_game.h"

typedef struct String String;
extern void String_CopyChars(String *dest, const u16 *src);
extern void String_ToChars(const String *str, u16 *dest, u32 maxLen);

void NameDisplay_ConvertForStorage(u32 species, const u16 *in, u16 *out, int outLen);
void NameDisplay_ConvertForDisplay(u32 species, const u16 *stored, u16 *out, int outLen);
void NameDisplay_ConvertForStorageNoSpecies(const u16 *in, u16 *out, int outLen);
void NameDisplay_ConvertForDisplayNoSpecies(const u16 *stored, u16 *out, int outLen);

/* Original functions (JP addresses in symbols_Pt.ld at build time). */
extern void HallOfFame_AddEntry_Orig(void *hallOfFame, const void *party, const void *date);
extern void HallOfFame_GetEntryPokemonData_Orig(const void *hallOfFame, int entryIndex,
                                                int pokemonIndex, void *pcMon);
#if ND_HAS_FRONTIER
extern void CopyPokemonToFrontierMon_Orig(void *frontierMon, void *mon);
#endif
extern void PhotoPokemon_SetDataFromMon_Orig(void *photoMon, void *mon, u8 xPos, u8 yPos, s8 priority);
#if ND_HAS_TV
extern void FieldSystem_SaveTVSegment(void *fieldSystem, int programType, int segmentId, void *segment);
extern int TVSegment_LoadMessage_RateThatNameChange_Orig(void *fieldSystem, void *template_, void *episode);
#endif
#if ND_HAS_JOURNAL
extern void *JournalEntry_CreateEventGotPokemonFromTrade_Orig(u16 *otName, u8 otGender,
                                                               u16 *pokemonName, u8 pokemonGender, int heapID);
extern void *JournalEntry_CreateEventGotPokemonGTS_Orig(u16 *otName, u8 otGender,
                                                         u16 *pokemonName, u8 pokemonGender, int heapID);
extern void JournalEntry_GetOnlineEventTrade_Orig(u8 *onlineEvent, void *dest);
#endif

static u16 Rd16(const u8 *p, int off) { return *(const u16 *)(p + off); }
static u32 Rd32(const u8 *p, int off) { return *(const u32 *)(p + off); }

/* ---- 1. Hall of Fame ---- */
/* HallOfFame: entries[30] of 0x16C, nextEntryIndex +0x2AA8.
 * HallOfFamePokemon 0x3C: species +0, nickname +0x0C (u16[11]). */
void NameDisplay_HallOfFameAddEntry(void *hallOfFame, const void *party, const void *date)
{
    if (!hallOfFame)
        return;
    HallOfFame_AddEntry_Orig(hallOfFame, party, date);
    u8 *hof = (u8 *)hallOfFame;
    int next = (int)Rd32(hof, 0x2AA8);
    if (next < 0 || next >= 30)
        return; /* corrupt index: do not touch the save */
    int entry = next ? next - 1 : 29; /* just-written entry */
    u8 *mon = hof + entry * 0x16C;
    int i;
    for (i = 0; i < 6; i++, mon += 0x3C) {
        u16 species = Rd16(mon, 0);
        if (species != 0) {
            u16 buf[11];
            NameDisplay_ConvertForStorage(species, (const u16 *)(mon + 0x0C), buf, 11);
            int j;
            for (j = 0; j < 11; j++)
                ((u16 *)(mon + 0x0C))[j] = buf[j];
        }
    }
}

/* PCHallOfFamePokemon: nickname String* +0, species +0x10. */
void NameDisplay_HallOfFameGetEntry(const void *hallOfFame, int entryIndex,
                                    int pokemonIndex, void *pcMon)
{
    HallOfFame_GetEntryPokemonData_Orig(hallOfFame, entryIndex, pokemonIndex, pcMon);
    u8 *pc = (u8 *)pcMon;
    String *nickname = *(String **)(pc + 0x00);
    u16 species = Rd16(pc, 0x10);
    if (nickname && species != 0) {
        u16 stored[11], shown[11];
        int j;
        for (j = 0; j < 11; j++)
            stored[j] = 0xFFFF; /* never read uninitialised stack */
        String_ToChars(nickname, stored, 11);
        stored[10] = 0xFFFF;
        NameDisplay_ConvertForDisplay(species, stored, shown, 11);
        String_CopyChars(nickname, shown);
    }
}

#if ND_HAS_FRONTIER
/* ---- 2. Battle Tower Wi-Fi team ---- */
/* FrontierPokemon 0x38: species/form +0 (low 11 bits species),
 * nickname +0x22 (u16[11]). Display side restores to a Pokemon and
 * the read hook shows Chinese; no display conversion needed. */
void NameDisplay_CopyToFrontierMon(void *frontierMon, void *mon)
{
    if (!frontierMon)
        return;
    CopyPokemonToFrontierMon_Orig(frontierMon, mon);
    u8 *fm = (u8 *)frontierMon;
    u16 species = Rd16(fm, 0) & 0x7FF;
    u16 buf[11];
    NameDisplay_ConvertForStorage(species, (const u16 *)(fm + 0x22), buf, 11);
    int j;
    for (j = 0; j < 11; j++)
        ((u16 *)(fm + 0x22))[j] = buf[j];
}

#endif /* ND_HAS_FRONTIER */

/* ---- 3. Dress-up photo album ---- */
/* PhotoPokemon 0x38: species +0x08, nickname +0x0A (u16[11]). */
void NameDisplay_PhotoSetData(void *photoMon, void *mon, u8 xPos, u8 yPos, s8 priority)
{
    if (!photoMon)
        return;
    PhotoPokemon_SetDataFromMon_Orig(photoMon, mon, xPos, yPos, priority);
    u8 *pm = (u8 *)photoMon;
    u16 species = Rd16(pm, 0x08);
    u16 buf[11];
    NameDisplay_ConvertForStorage(species, (const u16 *)(pm + 0x0A), buf, 11);
    int j;
    for (j = 0; j < 11; j++)
        ((u16 *)(pm + 0x0A))[j] = buf[j];
}

#if ND_HAS_TV
/* ---- 4. TV "Rate That Name Change" ---- */
/* Known residual (no hook added, analysed 2027-01-02 third
 * round): the other TV segments store species + hasNickname and
 * only copy the nickname when nicknamed (pret
 * TVSegment_TryGetPokemonNickname, 5 call sites in tv_segment.c).
 * That static helper does not clear its destination when there is
 * no nickname. Per-caller destination analysis: two callers write
 * directly into the TVBroadcast save struct (stale bytes are the
 * previous broadcast's true nickname), one writes into a
 * MI_CpuClear32'd CaptureAttempt (zeros), and two write into an
 * uninitialised stack TVSegmentData union (RibbonMaster,
 * YourPokemonCorner; stack garbage, a retail bug). Crucially the
 * helper only ever copies the stored nickname when hasNickname is
 * set, and the read hook returns a true nickname unchanged, so
 * this path can never introduce a Chinese-encoded species name
 * into the save; the stale field is dead while hasNickname is
 * false and display ignores it. Fixing the stack-garbage cases
 * would need the helper's unverified JP address or five new
 * direct-overlay call-site rewrites, which is not justified for a
 * dead field; see DESIGN.md known omissions and TESTING.md TV
 * checks. Likewise
 * GBA-migrated Pokemon display their stored (Japanese/foreign)
 * name in Pal Park paths that read the nickname field directly;
 * documented known omission, not hooked. */
/* Segment 0x1C: species +0, nickname +0x06 (u16[11]).
 * Save side: replaces the inner BL to FieldSystem_SaveTVSegment
 * (0x0206CEF0); r3 = segment at that point. Convert in place on the
 * caller's stack segment, then tail into the original save. */
void NameDisplay_TVSaveSegment(void *fieldSystem, int programType, int segmentId, void *segment)
{
    if (!segment) {
        FieldSystem_SaveTVSegment(fieldSystem, programType, segmentId, segment);
        return;
    }
    u8 *seg = (u8 *)segment;
    u16 species = Rd16(seg, 0);
    u16 buf[11];
    NameDisplay_ConvertForStorage(species, (const u16 *)(seg + 0x06), buf, 11);
    int j;
    for (j = 0; j < 11; j++)
        ((u16 *)(seg + 0x06))[j] = buf[j];
    FieldSystem_SaveTVSegment(fieldSystem, programType, segmentId, segment);
}

/* Display side: program-table pointer (0x020EF67C) rewritten to here.
 * Segment location via episode+0x14 -> details+8 is derived from the
 * US decompilation and NOT verified on the JP binary; sanity-check
 * the pointers and fall back to the original untouched if they look
 * wrong. Backup nickname, convert to Chinese, call original, restore
 * Japanese so the save's segment is never polluted. */
int NameDisplay_TVLoadMessage(void *fieldSystem, void *template_, void *episode)
{
    u8 *ep = (u8 *)episode;
    u8 *details = ep ? *(u8 **)(ep + 0x14) : NULL;
    u8 *seg = NULL;
    /* The details+8 segment offset is derived from the US
     * decompilation, not verified on the JP binary. Only rewrite the
     * nickname in place if every check passes: aligned pointer, the
     * whole segment (species + nickname u16[11] at +0x06) inside main
     * RAM, a plausible species, and a terminator inside the nickname
     * field. Any failure leaves memory untouched and runs the
     * original (Japanese name shown, nothing corrupted). */
    /* Upper bound written as a subtraction so a corrupt details
     * value near 0xFFFFFFFF cannot wrap the sum back into range. */
    if (details && ((u32)details & 3) == 0 &&
        (u32)details >= 0x02000000 &&
        (u32)details <= 0x02400000 - (8 + 0x06 + 22))
        seg = details + 8;
    if (!seg)
        return TVSegment_LoadMessage_RateThatNameChange_Orig(fieldSystem, template_, episode);

    u16 species = Rd16(seg, 0);
    if (species == 0 || species > 495)
        return TVSegment_LoadMessage_RateThatNameChange_Orig(fieldSystem, template_, episode);
    {
        int k, terminated = 0;
        for (k = 0; k < 11; k++) {
            if (((u16 *)(seg + 0x06))[k] == 0xFFFF) {
                terminated = 1;
                break;
            }
        }
        if (!terminated)
            return TVSegment_LoadMessage_RateThatNameChange_Orig(fieldSystem, template_, episode);
    }
    u16 backup[11], shown[11];
    int j;
    for (j = 0; j < 11; j++)
        backup[j] = ((u16 *)(seg + 0x06))[j];
    NameDisplay_ConvertForDisplay(species, backup, shown, 11);
    for (j = 0; j < 11; j++)
        ((u16 *)(seg + 0x06))[j] = shown[j];
    int ret = TVSegment_LoadMessage_RateThatNameChange_Orig(fieldSystem, template_, episode);
    for (j = 0; j < 11; j++)
        ((u16 *)(seg + 0x06))[j] = backup[j];
    return ret;
}

#endif /* ND_HAS_TV */

#if ND_HAS_JOURNAL
/* ---- 5. Journal online events (no species stored; reverse lookup) ---- */
/* FriendTrade (event type 9) has no creation function in the
 * pret/pokeplatinum source: the type only appears in the save/get/
 * print dispatch in journal.c, and the only creation call sites are
 * CreateEventGotPokemonFromTrade (trade room) and
 * CreateEventGotPokemonGTS (GTS), both hooked below. A legacy type-9
 * record from another game still displays through
 * JournalEntry_GetOnlineEventTrade, which is hooked for display. */
/* RAM event 0x3A: pokemonName +0x22 (u16[12]). */
static void *JournalCreateConvert(void *event)
{
    if (event) {
        u8 *ev = (u8 *)event;
        u16 buf[12];
        NameDisplay_ConvertForStorageNoSpecies((const u16 *)(ev + 0x22), buf, 12);
        int j;
        for (j = 0; j < 12; j++)
            ((u16 *)(ev + 0x22))[j] = buf[j];
    }
    return event;
}

void *NameDisplay_JournalCreateTrade(u16 *otName, u8 otGender, u16 *pokemonName,
                                     u8 pokemonGender, int heapID)
{
    return JournalCreateConvert(JournalEntry_CreateEventGotPokemonFromTrade_Orig(
        otName, otGender, pokemonName, pokemonGender, heapID));
}

void *NameDisplay_JournalCreateGTS(u16 *otName, u8 otGender, u16 *pokemonName,
                                   u8 pokemonGender, int heapID)
{
    return JournalCreateConvert(JournalEntry_CreateEventGotPokemonGTS_Orig(
        otName, otGender, pokemonName, pokemonGender, heapID));
}

/* Display unpack: dest is a RAM copy, converting it cannot pollute
 * the save. Reached through loading-stub selector 6 (the BL site
 * 0x0202BFF4 is rewritten to the stub, not here): the journal
 * auto-display on continue can unpack online events before any
 * party/box read has loaded the module, so this wrapper must not
 * be entered directly from arm9. */
void NameDisplay_JournalGetOnlineEventTrade(u8 *onlineEvent, void *dest)
{
    if (!dest) {
        JournalEntry_GetOnlineEventTrade_Orig(onlineEvent, dest);
        return;
    }
    JournalEntry_GetOnlineEventTrade_Orig(onlineEvent, dest);
    u8 *d = (u8 *)dest;
    u16 buf[12];
    NameDisplay_ConvertForDisplayNoSpecies((const u16 *)(d + 0x22), buf, 12);
    int j;
    for (j = 0; j < 12; j++)
        ((u16 *)(d + 0x22))[j] = buf[j];
}
#endif /* ND_HAS_JOURNAL */
