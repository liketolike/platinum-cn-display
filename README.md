# Pokémon Platinum Chinese Display-Layer Patch

An add-on patch built on top of
[Xzonn's Generation IV Chinese translation patch](https://github.com/Xzonn/PokemonChineseTranslationRevise)
(Platinum, Japanese ROM): the game UI is fully in Chinese and Pokémon
are shown with **Chinese species names** in the party, boxes, summary
screens, battles, and elsewhere, while the nickname field stored in
the save data keeps the **Japanese species name**, so the save is
designed to stay byte-compatible with the Japanese original.
Record systems such as the Hall of Fame, TV programs, and the adventure
log likewise store Japanese names and display Chinese names, so records
stay readable when the save is loaded in the unmodified Japanese game.
Preset player and rival names work the same way: the Chinese preset
name is displayed (for example, the rival shows as the Chinese name
for Jun) while the save keeps the Japanese preset name. The main
text below describes Platinum; Diamond/Pearl/HeartGold/SoulSilver
status and differences are in the last section.

Status: the **Platinum build has been verified in melonDS** by the
user. The Diamond/Pearl/HeartGold/
SoulSilver builds below are **not yet verified** in an emulator and
are built in bootstrap mode only (see the last section). Builds run
on GitHub Actions with static checks. Back up your save and test on
a copy first, following [TESTING.md](TESTING.md).

## How it works

Species-name conversion sits on the two central functions
(`BoxPokemon_GetDataInternal` / `BoxPokemon_SetDataInternal`;
Japanese-version addresses are documented in ADDRESSES.md), with
additional boundary hooks for record systems and preset trainer
names:

- Read: Pokémon without a nickname are displayed with the Chinese
  species name looked up by species ID; real nicknames are shown as-is;
  eggs are shown as "Egg".
- Write: when a name is written into the nickname field (catching,
  hatching, evolving, and so on), the Japanese species name is stored;
  confirming the Chinese species name on the naming screen stores the
  Japanese name without setting the nickname flag.
- Record systems (Hall of Fame, Battle Tower Wi-Fi team, dress-up album
  photos, the TV name-rating segment, and adventure-log online events)
  convert names at the storage/display boundary; addresses and methods
  are documented in RECORD_ADDRESSES.md.
- The module is merged into Xzonn's pinyin overlay (overlay 0 for
  Diamond/Pearl/Platinum, overlay 11 for HeartGold/SoulSilver),
  with a stub that loads it before first use through the main and
  preset-name hooks and falls back to stock behavior for those hooks
  if loading fails (the preset-name setters then store a chosen
  Chinese preset as-is, like the stock translation). Record-system
  hooks enter the overlay directly and rely on the module already
  having been loaded through the main hooks during normal play; if
  the module load itself failed, those record paths are not safe.
  See LOADING.md and AUDIT.md for the exact residual risk.
- Preset player/rival names: the rival-name getter returns the Chinese
  preset name for display where the game reads the rival name through
  that getter (dialogue and rival battles); the name setters convert
  a chosen Chinese preset back to Japanese before storing;
  player-name dialogue shows the Chinese preset. Names copied into
  records (Hall of Fame OT name, photo/TV trainer names, adventure-log
  player names) and screens that read the stored player name directly
  (trainer card, continue screen, battle intro, summary OT name)
  still show Japanese by design, since converting there would write
  Chinese names into save data. Custom kana names are stored and
  shown unchanged.
- Text: species names and preset names stay Chinese for display;
  in-game trade preset nicknames stay Japanese (Platinum files
  408/421/369; Diamond/Pearl 356/368/324; HeartGold/SoulSilver
  232/247/198).

## Requirements

- The original ROM is Japanese Pokémon Platinum
  (MD5 `8271f64f5c7fb299adf937a8be6d8c88`); apply the build artifact
  `Patch-Pt.xzp` with NitroPatcher.
- **Do not give Pokémon Chinese nicknames**, and do not rename boxes
  in Chinese: those are outside the scope of this patch and would be
  stored as garbled text in the save. Box names, mail text and
  easy-chat phrases are likewise outside the scope: Chinese input
  there is stored as Chinese-encoded text. For the player and rival,
  use a preset name (displayed in Chinese, stored in Japanese) or a
  kana name (shown as-is).
- Records already created with the stock translation patch cannot be
  repaired retroactively.
- Known omissions: trainer-card/continue/battle-intro/OT player
  names and trainer names already copied into records still show
  Japanese; in-game trade preset nicknames show Japanese;
  GBA-migrated Pokémon may show their stored Japanese/foreign name
  in Pal Park paths that read the nickname field directly; a true
  nickname exactly equal to a species/egg/bad-egg name is treated
  as "not nicknamed" at record boundaries (the save stays Japanese,
  only the distinction inside that record is lost).

## Building

GitHub Actions builds automatically (see `.github/workflows/build.yml`):
it clones the Xzonn repository at a pinned commit, runs
`tools/integrate.py` to integrate this module, builds the DP, Pt and
HGSS patch groups, runs static checks (strict verify plus the
mutation harness) for every game, and uploads the artifacts
(`Patch-Pt-name-display`; the not-yet-releasable bootstrap groups as
`Patch-DP-name-display-bootstrap` and
`Patch-HGSS-name-display-bootstrap`, each containing
`Patch-<game>.xzp` files). This repository contains no ROM or
original game binaries; build inputs come from the Xzonn
repository.

## License and credits

- The translation patch and translated text are by Xzonn and the
  original translation team, under CC BY-NC-SA 3.0
  (see LICENSE.texts.txt in the Xzonn repository).
- Xzonn's build code is GPLv3 (see LICENSE.txt in the Xzonn repository).
- The display-layer module code in this repository (`src/`, `tools/`)
  is released under GPLv3 (see LICENSE).
- Pokémon and related names are trademarks of Nintendo, Creatures, and
  GAME FREAK. This is an unofficial fan patch, not affiliated with the
  official rights holders, and must not be used commercially.

## Documentation

- [DESIGN.md](DESIGN.md) — design notes and list of changes
- [ADDRESSES.md](ADDRESSES.md) — evidence for the Japanese-version
  function addresses
- [RECORD_ADDRESSES.md](RECORD_ADDRESSES.md) — evidence for the
  record-system addresses
- [LOADING.md](LOADING.md) — load timing and stub design
- [BUILD_REPORT.md](BUILD_REPORT.md) — build integration report
- [AUDIT.md](AUDIT.md) — adversarial audit notes and residual risks
- [TESTING.md](TESTING.md) — melonDS verification checklist

## Diamond / Pearl / HeartGold / SoulSilver status

The same display-layer mechanism is implemented for Diamond, Pearl,
HeartGold and SoulSilver (per-game configuration in
`tools/game_config.py`, Japanese ROMs; apply `Patch-D.xzp` /
`Patch-P.xzp` / `Patch-HG.xzp` / `Patch-SS.xzp` with NitroPatcher,
same save-copy precautions as Platinum). Platinum remains the only
build verified in an emulator. The four new games are **not
golden-pinned and not verified in an emulator**: CI builds them in
bootstrap mode (structural checks only, artifacts explicitly not
releasable and named with a `-bootstrap` suffix) until golden
manifests are reviewed and pinned and melonDS testing passes.

Known omissions / open items for the new games, beyond the Platinum
omissions above:

- Diamond/Pearl: the Battle Tower record copy path was not located
  in the provided overlays, so Battle Tower records are not covered.
- HeartGold/SoulSilver: the adventure-log online-event path was not
  located (no journal hook), TV text appears to be unused Platinum
  residue (no TV hook), and the PokéWalker diary nickname copy is
  not covered.
- Diamond/Pearl and HeartGold/SoulSilver move the pinyin overlay up
  (0x100 / 0x180 bytes of main arena heap) so the loading stub fits
  an autoload loader region; this needs emulator verification.
- HeartGold/SoulSilver have no journal/TV hooks (6 stub selectors
  instead of 7), so adventure-log and TV names there follow the
  stock translation behavior; Diamond/Pearl have journal/TV hooks
  but no Battle Tower (frontier) record copy hook.
