/*
 * imports.c - Thumb game-function imports for the name-display
 * module, defined the same way Xzonn defines its own imports
 * (IMPORT macro in overlay/src/native_namein.c): naked empty
 * function definitions whose symbol values symbols_Pt.ld then
 * overrides to the real JP addresses (addr|1, appended by
 * tools/integrate.py SYMBOLS_Pt_EXTRA).
 *
 * Why definitions, not extern declarations (build #9 evidence):
 * with plain externs the symbols are NOTYPE undefined, the
 * absolute assignment in symbols_Pt.ld yields a NOTYPE symbol,
 * and GNU ld --use-blx treats it as ARM state and encodes every
 * call as BLX-immediate - even at addr|1 (build #9: imports
 * already addr|1, still 17 BLX sites, same as build #5). In the
 * same link Xzonn's naked-defined imports encode as BL. The
 * STT_FUNC type from a Thumb function definition is what makes
 * ld keep the call in Thumb state; parity alone does not.
 *
 * The empty bodies are never executed: the linker script value
 * replaces each symbol's address, so calls go straight to the
 * game function. `used` keeps even the currently-uncalled
 * CharCode_Compare present so verify_patch.py can assert every
 * import is STT_FUNC at its exact addr|1 value.
 */
#include <nds/ndstypes.h>
#include "nd_game.h"

#define IMPORT __attribute__((naked, used))

typedef struct String String;

IMPORT void MessageLoader_GetSpeciesName(u32 species, int heapID, u16 *dst) {}
IMPORT void String_CopyChars(String *dest, const u16 *src) {}
IMPORT void String_ToChars(const String *str, u16 *dest, u32 maxLen) {}
IMPORT int CharCode_Compare(const u16 *a, const u16 *b) {}
IMPORT void HallOfFame_AddEntry_Orig(void *hallOfFame, const void *party,
                                     const void *date) {}
#if ND_HAS_FRONTIER
IMPORT void CopyPokemonToFrontierMon_Orig(void *frontierMon, void *mon) {}
#endif
IMPORT void PhotoPokemon_SetDataFromMon_Orig(void *photoMon, void *mon,
                                              u8 xPos, u8 yPos, s8 priority) {}
#if ND_HAS_TV
IMPORT void FieldSystem_SaveTVSegment(void *fieldSystem, int programType,
                                      int segmentId, void *segment) {}
IMPORT int TVSegment_LoadMessage_RateThatNameChange_Orig(
    void *fieldSystem, void *template_, void *episode) {}
#endif
#if ND_HAS_JOURNAL
IMPORT void JournalEntry_GetOnlineEventTrade_Orig(u8 *onlineEvent,
                                                  void *dest) {}
#endif
IMPORT void SetStringTemplateArg(void *template_, int idx, String *str,
                                 int flag) {}
