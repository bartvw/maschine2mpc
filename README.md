# maschine2mpc

Converts Maschine expansions to MPC projects (`.xpj`), one per kit. Python 3.8+, no
dependencies; the expansion itself is only read.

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

| Option | Effect |
| --- | --- |
| `-o DIR` | output folder (default `Converted Expansions`) |
| `--kit NAME` | only this kit; repeatable |
| `--format xpm` | write drum programs instead of `.xpj`; `both` writes both |
| `--flat` | `.xpm` only: a folder per kit, with its samples next to the `.xpm` |
| `--used-only` | copy only the samples the kits use |
| `--reference name` | `.xpm` only: put the subfolder in `SampleName` as well as `SampleFile` |
| `--no-warp` | play loops at their original tempo |
| `--force` | update an existing output folder |
| `--dry-run`, `-v` | write nothing; list every remark |

## Why `.xpj` and not `.xpm`

Each `.xpj` is an MPC project with one kit, including its pad settings, tested
on the MPC Sample. Load it with `SHIFT` + `PAD 16` > `Load Project`; it replaces
the current project. Kit samples are stored twice: in `Samples/` and in the
flat `_[ProjectData]` folder the MPC needs.

`--format xpm` writes drum programs that refer to `Samples/...`. SampQOL's Load
Kit can't use those: it only looks in the folder the `.xpm` is in ("No samples
found next to the .xpm file"). Add `--flat` to put the samples there. Up to 0.5.2
it loads only the samples, first layer only. 0.6a1 also loads pad settings, but no
loops: those pads play once.

The projects are built on `project-template.json.gz`, made with
`make_template.py` from an existing one-kit project (MPC 3.7.1).

## What is converted

- Pads 1-16, sample start/end, velocity layers (at most 4), tuning, reverse.
- Volume, pan, choke groups (as mute groups), 2-pole filter, volume envelope.
- Loops, with their crossfade (shortened if the audio before the loop is shorter).
- Audio module loops: looped and warped, with the BPM computed from the length
  in beats. Clips that aren't a whole number of beats stay one-shots.

Not converted: effects, modulation, patterns, keyboard-mapped instruments (only
the zone a pad plays is kept) and synths or plug-ins, whose pads stay empty.

## Sources and certainty

The `.mxgrp` layout was worked out from the installed kits and matches
ConvertWithMoss' `documentation/design/MASCHINE_MXGRP_FORMAT.md`. Envelope and
filter curves are taken from that project too, so treat them as approximations.
Not confirmed on an MPC Sample: how closely envelopes and filters match Maschine in a `.xpj`.

Tests: `python3 -m unittest` in this folder.
