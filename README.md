# maschine2mpc

Converts Native Instruments Maschine expansions to kits for the Akai MPC Sample:
one `.xpj` file per kit, with the pad settings, plus the expansion's
samples in their original folders.

Python 3.8+, no dependencies. The expansion itself is only read.

## Usage

```sh
python3 maschine2mpc.py "/Users/Shared/Faded Reels Library"
```

```
Converted Expansions/
  Faded Reels/
    Samples/Drums/Kick/...     same folders as in the expansion
    NYC Kit.xpj
    NYC Kit_[ProjectData]/     the samples this kit uses
```

Copy the whole `Faded Reels` folder to the SD card. On the MPC:

1. Open the project browser: `SHIFT` + `PAD 16` > `Load Project`.
2. Go to the folder and select the kit's `.xpj`.
3. Choose `Load Kit`. Don't open the file as a project: it is meant as a kit, and
   the MPC can refuse it with "This project is not supported".

On the stock firmware, `Load Kit` replaces the pads in all banks but keeps your
sequences and their notes. Save your project first if you want to keep its sounds.
With [SampQOL](https://github.com/snarebes/SampQOL-OS), it puts the kit on a track
in your current project.

All samples are copied, also those no kit uses. Samples that are in a kit are
stored twice, because the MPC needs them together in `_[ProjectData]`.

| Option | Effect |
| --- | --- |
| `-o DIR` | output folder (default `Converted Expansions`) |
| `--kit NAME` | only this kit; repeatable |
| `--used-only` | copy only the samples the kits use |
| `--no-warp` | play loops at their original tempo |
| `--force` | update an existing output folder |
| `--dry-run` | write nothing |
| `-v` | list every remark, such as pads that stay empty |
| `--format xpm` | write drum programs instead of `.xpj`; `both` writes both |
| `--flat` | `.xpm` only: a folder per kit, with its samples next to the `.xpm` |
| `--reference name` | `.xpm` only: put the subfolder in `SampleName` as well as `SampleFile` |

## `.xpj` or `.xpm`

Both load with `Load Kit`, but a `.xpm` needs SampQOL. Tested on an MPC Sample with
SampQOL 0.6a1:

| | `.xpj` | `.xpm` with `--flat` |
| --- | --- | --- |
| `Load Kit` with SampQOL | onto a track | onto a track |
| `Load Kit` on stock firmware | replaces all banks, keeps the sequences | not possible |
| Tuning, choke groups, reverse, warp | yes | yes |
| Loops, with crossfade | yes | no, the pad plays once |

- Without `--flat`, a `.xpm` refers to `Samples/...`. Load Kit can't follow that
  and says "No samples found next to the .xpm file".
- Each `.xpm` gets the preview Maschine has for the kit, as
  `[Previews]/<kit>.xpm.ogg`. SampQOL plays it when you select the kit in Sample
  Select (OGG previews need SampQOL 0.5.0 or later).
- Up to SampQOL 0.5.2, Load Kit loads only the samples of a `.xpm`, without the
  pad settings.

## What is converted

- Pads 1-16, sample start and end, velocity layers (at most 4), tuning, reverse.
- Volume, pan, choke groups (as mute groups), 2-pole filter, volume envelope.
- Loops, with their crossfade. It is shortened if there is less audio before the loop.
- Audio module loops: looped and warped, with the BPM computed from the length
  in beats. The first one also sets the project tempo. Clips that aren't a whole
  number of beats stay one-shots.
- Pads with an ADSR envelope stop when you let go (Note On), as in Maschine. The
  others are one-shots.

Not converted: effects, modulation, patterns, keyboard-mapped instruments (only
the zone a pad plays is kept) and synths or plug-ins, whose pads stay empty.

Envelope and filter curves are approximations taken from ConvertWithMoss, so
those can sound a little different from Maschine.

## How it works

- `mxgrp.py` reads Maschine's group files. The format is undocumented; the layout
  was worked out from installed kits and matches ConvertWithMoss'
  `documentation/design/MASCHINE_MXGRP_FORMAT.md`.
- `xpj.py` fills in `project-template.json.gz`, an empty project made with
  `make_template.py` from an existing one-kit project (MPC 3.7.1).
- `xpm.py` writes the drum programs.

Tests: `python3 -m unittest` in this folder.

The samples in an expansion are licensed, so don't share converted kits.
`Converted Expansions/` is in `.gitignore` for that reason.
