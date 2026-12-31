# Stardew Valley PSP English Patch

English translation patch for the Russian-language Stardew Valley PSP homebrew port.

This repository contains the ready-to-install English `EBOOT.PBP`, the seven translated `.pak` files, documentation, and the original format tools used during the translation work.

## Support

If this patch helped you and you would like to buy me a coffee or support future language patches, you can do so here:

**[Support suppanikkaa on SociaBuzz](https://sociabuzz.com/suppanikkaa/tribe)**

Support is completely optional. The patch remains free to download and use.

## Source and credits

- **PSP port source and porting credits:** [Stardew Valley PSP post by PortShelf on Telegram](https://t.me/PSPHB_Channel/764) ([PortShelf channel](https://t.me/PSPHB_Channel))
- **Original game:** Stardew Valley by ConcernedApe.
- **English translation, format research, EBOOT text patch, and QWERTY keyboard fix:** this project.

Please credit PortShelf for the PSP port itself. The English patch only translates and adapts the Russian-language port; it does not claim authorship of the original port or the original game.

This is an unofficial fan project. It is not affiliated with or endorsed by ConcernedApe, PortShelf, Sony, or PlayStation.

## What is included

```text
stardew-valley/
  EBOOT.PBP
  data/
    strings.pak
    dialogue.pak
    festivals.pak
    events.pak
    data.pak
    title.pak
    common.pak
tools/
  svpak.py
  svdt.py
  svtex.py
```

The patch covers:

- 12,775 unique Cyrillic SVST strings across `strings.pak`, `dialogue.pak`, and `festivals.pak`
- 2,285 displayed dialogue segments in `events.pak`
- 303 displayed strings in `data.pak` for hats, boots, and Community Center bundles
- Baked-in texture text in `title.pak` and `common.pak`, including New Game, Load, Co-op, Exit, Back, and Credits
- 555 hardcoded Russian strings in `EBOOT.PBP`, including save-slot text, control hints, gold formatting, and keyboard labels
- A normal English QWERTY on-screen keyboard layout

`ui.pak` was audited and contained no text requiring changes, so it is not included. Keep the other original `.pak` files and the original `audio` folder from your existing installation.

## Installation

### 1. Download the original PSP port

Download the original Russian Stardew Valley PSP port from the source post by PortShelf on Telegram:

**[Stardew Valley PSP by PortShelf](https://t.me/PSPHB_Channel/764)**

Extract the downloaded port so that its folder is placed at:

```text
PSP/GAME/stardew-valley/
  EBOOT.PBP
  data/
    audio/
    *.pak
```

Run the original port once if you want to confirm that the unpatched installation works before applying the English patch.

### 2. Download the English patch

Download `stardew-valley-psp-english-patch-v1.0.0.zip` from the [latest GitHub Release](https://github.com/suppanikkaa/stardew-valley-PSP-English/releases/latest).

The patch contains:

```text
stardew-valley/
  EBOOT.PBP
  data/
    strings.pak
    dialogue.pak
    festivals.pak
    events.pak
    data.pak
    title.pak
    common.pak
```

### 3. Apply the patch

1. Back up your existing `PSP/GAME/stardew-valley` folder.
2. Extract the patch ZIP into `PSP/GAME`.
3. When asked, allow the extraction to merge folders and overwrite existing files.
4. Confirm that `EBOOT.PBP` and the seven `.pak` files listed above were replaced.
5. Do not rename anything.
6. Keep the original `audio` folder and every other original `.pak` file that is not included in this patch.
7. Fully close the game before testing. Do not test from a suspended session, because the port caches string tables in RAM.

The final installation should contain the patched `EBOOT.PBP`, the seven translated `.pak` files, and the remaining original files from the PortShelf port.

## Keyboard

The on-screen keyboard now opens with the English QWERTY layout:

```text
1 2 3 4 5 6 7 8 9 0 - !
Q W E R T Y U I O P ' &
A S D F G H J K L ( ) :
Z X C V B N M . , ? « »
```

Press `L` to switch between uppercase and lowercase. Pressing `R` keeps the QWERTY layout.

## Format notes

The port uses custom `SVPK` packages. Entry data may be LZ4-block compressed. When rebuilding a package, preserve every original entry name hash and the original entry order exactly. Recomputing entry hashes causes the game to reject the package with a `pak: bad entry` error.

Rebuilt LZ4 blocks must follow the standard LZ4 end-of-block rules. The game uses a bounds-checked decoder and rejects nonstandard blocks even if a permissive decoder can read them.

String tables use the custom `SVST` format. Preserve file hashes, key hashes, record order, placeholders such as `{0}`, dialogue codes such as `$h`, and slash-delimited data fields.

## Tools

- `tools/svpak.py`: SVPK and SVST parsing, LZ4 handling, extraction, and rebuilding helpers.
- `tools/svdt.py`: SVDT data-table parsing and rebuilding helpers.
- `tools/svtex.py`: SVTX texture, SVAT atlas, and SVFN font helpers.

Set `PAK_DIR` to the directory containing your own `.pak` files when using helpers that load packages by name.

## Status

Tested on a real PSP-2000. The title screen, character creation labels, save-slot screen, control hints, and QWERTY keyboard display in English.

Please report any remaining Russian text with a photo or screenshot of the exact screen.
