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
for Jun) while the save keeps the Japanese preset name.

Status: **not yet verified on real hardware or an emulator**. Builds run
on GitHub Actions with static checks; in-game behavior still needs to be
verified in melonDS following [TESTING.md](TESTING.md). Back up your save
and test on a copy first.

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
- The module is merged into Xzonn's pinyin overlay 0, with a stub in
  arm9 that loads it before first use through the main and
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
- Text: species names (file 408) and preset names (file 421) stay
  Chinese for display; in-game trade preset nicknames (file 369) stay
  Japanese.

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
`tools/integrate.py` to integrate this module, builds the Platinum
patch, runs static checks, and uploads the artifact. This repository
contains no ROM or original game binaries; build inputs come from the
Xzonn repository.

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
- [TESTING.md](TESTING.md) — melonDS verification checklist
