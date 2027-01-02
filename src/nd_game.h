/* nd_game.h - per-game constants for the name-display module.
 *
 * One variant is selected at build time by tools/integrate.py via
 * the overlay/loader Makefile CFLAGS:
 *   ND_PLATINUM     Platinum (values unchanged from the shipped
 *                   Platinum-only build; also the #else default if
 *                   no variant define reaches the compiler, which
 *                   is why integrate.py must insert the define
 *                   after the Makefile CFLAGS := assignment)
 *   ND_VARIANT_DP   Diamond/Pearl (JP; hook addresses identical in
 *                   both, verified against both arm9 binaries)
 *   ND_VARIANT_HGSS HeartGold/SoulSilver (JP; hook addresses
 *                   identical in both, verified likewise)
 *
 * tools/game_config.py carries the same values for the Python
 * tools; tools/verify_patch.py cross-checks the two (the stub
 * pool-word and replay-template gates fail if they disagree with
 * the linked artifact).
 */
#pragma once

#if defined(ND_VARIANT_DP)
/* Diamond/Pearl: MON_DATA nickname parameters are one less than
 * Platinum from the nickname onward (jump tables decoded in both
 * internal functions; species/language/isEgg/hasNickname same). */
#define ND_MON_NICKNAME 116
#define ND_MON_NICKNAME_AND_FLAG 117
#define ND_MON_NICKNAME_STRING 118
#define ND_MON_NICKNAME_STRING_AND_FLAG 119
#define ND_MON_SPECIES_NAME 178
#define ND_MON_PARAM_MAX 178
#define ND_GET_ENTRY 0x0206E194
#define ND_SET_ENTRY 0x0206D960
#define ND_TEMPLATE_ENTRY 0x0200BDAC
#define ND_RIVAL_OFFSET 0x724
#define ND_STRING_TO_CHARS 0x02022C3C
#define ND_JOURNAL_GET_ORIG 0x0202A0D4
#define ND_SELECTOR_COUNT 7
#define ND_HAS_FRONTIER 0
#define ND_HAS_TV 1
#define ND_HAS_JOURNAL 1
#elif defined(ND_VARIANT_HGSS)
/* HeartGold/SoulSilver: MON_DATA numbering matches Platinum, the
 * parameter ceiling rises from 179 to 187 (180-187 pass through
 * the hooks untouched). No TV "Rate That Name Change" and no
 * journal online-event system was found in arm9 or the provided
 * overlays, so those hooks are compiled out (6 stub selectors);
 * see the HGSS research notes in the repository history. */
#define ND_MON_NICKNAME 117
#define ND_MON_NICKNAME_AND_FLAG 118
#define ND_MON_NICKNAME_STRING 119
#define ND_MON_NICKNAME_STRING_AND_FLAG 120
#define ND_MON_SPECIES_NAME 179
#define ND_MON_PARAM_MAX 187
#define ND_GET_ENTRY 0x0206E0E0
#define ND_SET_ENTRY 0x0206E828
#define ND_TEMPLATE_ENTRY 0x0200BD60
#define ND_RIVAL_OFFSET 0x270
#define ND_STRING_TO_CHARS 0x0202662C
#define ND_SELECTOR_COUNT 6
#define ND_HAS_FRONTIER 1
#define ND_HAS_TV 0
#define ND_HAS_JOURNAL 0
#else
/* Platinum (default). */
#define ND_MON_NICKNAME 117
#define ND_MON_NICKNAME_AND_FLAG 118
#define ND_MON_NICKNAME_STRING 119
#define ND_MON_NICKNAME_STRING_AND_FLAG 120
#define ND_MON_SPECIES_NAME 179
#define ND_MON_PARAM_MAX 179
#define ND_GET_ENTRY 0x02073E58
#define ND_SET_ENTRY 0x02074560
#define ND_TEMPLATE_ENTRY 0x0200B3D4
#define ND_RIVAL_OFFSET 0x724
#define ND_STRING_TO_CHARS 0x020239E4
#define ND_JOURNAL_GET_ORIG 0x0202C0F4
#define ND_SELECTOR_COUNT 7
#define ND_HAS_FRONTIER 1
#define ND_HAS_TV 1
#define ND_HAS_JOURNAL 1
#endif
