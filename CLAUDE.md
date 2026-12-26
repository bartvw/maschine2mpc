# CLAUDE.md

Guidance for Claude Code when working in this folder.

## What this is

maschine2mpc converts Native Instruments Maschine expansions to kits for the
Akai MPC Sample: one `.xpj` per kit (a project file, loaded as a kit) with the samples it
uses, and with `--samples` the expansion's `Samples` folder, structure intact. [README.md](README.md) covers usage, options
and what is and isn't converted.

## Commands

```sh
python3 maschine2mpc.py "/Users/Shared/<Name> Library" --kit "NYC Kit" -v
python3 maschine2mpc.py "/Users/Shared/<Name> Library" --dry-run    # writes nothing
python3 maschine2mpc.py /Users/Shared --size                        # space needed, writes nothing
python3 -m unittest                                                 # run after every change
```

Python 3.8+, standard library only. Keep it free of dependencies.

## Files

- `mxgrp.py`: reads Maschine groups (`.mxgrp`).
- `maschine2mpc.py`: command line, sample lookup, and the translation of
  Maschine values to MPC values (`make_pad`, `make_layer`, `set_envelope`).
  `plan_kit` lists every output file; `--size`, the progress line and the writing
  all use that list, so add new output files there.
- `xpj.py`: writes projects, by filling in `project-template.json.gz`.
- `xpm.py`: writes drum programs. Also holds the `Pad` and `Layer` classes that
  both writers use.
- `make_template.py`: makes the template from an existing one-kit project.

## Rules

- The expansions in `/Users/Shared/* Library` are read-only source material.
  Reading all of them for a test is fine; convert only the ones the user names.
- By default write only what the kits need. The whole `Samples` folder, also samples
  no kit uses, is opt-in with `--samples`.
- Ask before writing to the MPC's card (`/Volumes/MPCSAMPLE`), and never
  overwrite or delete existing folders there. After copying, compare only
  file names and sizes, not contents (the user finds that too slow). Ignore `._*` and
  `.DS_Store`; macOS adds those files itself.
- Don't commit or publish `Converted Expansions/`: the samples are licensed.
- Ask before downloading or installing anything.

## What the MPC Sample does

Tested on the device in December 2026, with SampQOL 0.6a1 on the card:

- Load a `.xpj` with "Load Kit" in the project browser, not as a project: that can
  fail with "This project is not supported". On stock firmware Load Kit replaces
  all banks but keeps the sequences and notes; with SampQOL it puts the kit on a
  track in the current project.
- `.xpj` with `<kit>_[ProjectData]/` next to it loads and plays. The samples must
  be flat in that folder, so names that clash get a number (`flat_names`).
- `.xpm` is loaded by SampQOL, not by Akai's firmware, and only with the samples in
  the `.xpm`'s own folder. Subfolders fail with "No samples found next to the .xpm
  file". All kits of an expansion share one folder with their samples (the user wants
  this), so `plan_kit` keeps the names unique across the expansion (`shared`). That is why `.xpj` is the default.
- With 0.6a1 a `.xpm` loads with tuning, warp tempo, choke groups and
  one-shot/note-on, and reverse if written as `Direction` 1 (`SliceLoop` 3 does
  nothing). Loops don't load, whether written as `SliceLoop`, `Loop` or both.
- Also working from a `.xpm`: sample start and end, pan, pad and layer volume, low- and
  high-pass filter, resonance, attack and release. On a one-shot, hold and decay need
  `VolumeDecayType` False; True times the decay to the end of the sample. Note On pads
  ignore decay and sustain (tested with sustain 0). Pad colors came out all blue.
  Tuning is right over the whole range of -36 to +36 semitones, with fine tune and base key.
- Loops need Maschine's crossfade, or they click. The MPC applies
  `loopCrossfadeLength` (frames).
- Kit previews: `[Previews]/<kit>.xpm.ogg` next to the `.xpm` (name taken from
  existing Kit Maker kits). OGG and WAV both play in Sample Select.
- Choke groups and reverse work in a `.xpj`.
- Loop settings in a `.xpj`, tested with SampQOL on the card:
  - `loopMode` 1 is forward, 2 ping-pong, 3 reverse. Modes 2 and 3 loop with
    `triggerMode` 2 (note on) but play once with 0 (one-shot).
  - The amp envelope's `Looped` works: attack and decay repeat while held.
  - `TailLength` (longer value, longer tail) works on a one-shot without a loop,
    with some clicks. `TailLoopPosition` was only tested at 0.5. Not tested
    without SampQOL, which has a Tail feature of its own.
  - No effect: `loopEnd` before the sample end (it plays on to the end),
    `loopFineTune` 100 and `NumLoopRepeats` 2.
  - The crossfade is linear with `LoopCrossfadeType` 0 (noise dips in volume at the
    loop). Type 1 sounded about the same; judged by ear, not measured.
  - In ping-pong and reverse loops a crossfade makes no audible difference.
  - With `layerLoopModeOverridesSliceLoopMode` false, a pad loops if the layer's
    `loop` is true and `loopMode` 1, but not with false and 0, even if `sliceInfo`
    has the loop.

## Format notes

- `.mxgrp` is an undocumented binary boost archive. The reader syncs on object
  ids that count up by one; Maschine 2.5 and later has one extra id and zero byte
  per value (`lead`). Don't hard-code offsets from one kit: the distances differ
  per Maschine version. After changing `mxgrp.py`, parse all installed `.mxgrp`
  files. The last full run read all 2,455 without errors.
- A pad plays its `base_key`, not always 60: it sets the pitch relative to the zone's
  root and picks the zone or slice. Sliced loops often start at key 0.
- Zone `end` and `loop_end` are inclusive; `Layer.end` and the MPC are exclusive.
- MPC volume 0.707946 is 0 dB and 1.0 is +6 dB. A layer's `gainCoefficient` in a
  `.xpj` is linear instead, with 1.0 as 0 dB.
- Envelope times are logarithmic, 1 ms to 100 s.
- An Audio module clip is only looped and warped if it is a whole number of
  beats. Warping uneven clips would mangle them.
- `xpj._put` refuses keys the template doesn't have, so typos fail loudly.
- ConvertWithMoss (https://github.com/git-moss/ConvertWithMoss) is the best
  reference for both formats.
