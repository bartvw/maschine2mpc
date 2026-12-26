#!/usr/bin/env python3
"""Convert Maschine expansions to MPC projects (.xpj) or drum programs (.xpm).

    python3 maschine2mpc.py "/Users/Shared/Faded Reels Library"

creates

    Converted Expansions/Faded Reels/
      Samples/...            same folders as in the expansion
      NYC Kit.xpj            one per kit; open it with Load Kit on the MPC
      NYC Kit_[ProjectData]/ the samples that kit uses

The expansion itself is only read. Python 3.8+, no dependencies.
"""
import argparse
import dataclasses
import math
import re
import shutil
import struct
import sys
import unicodedata
from pathlib import Path, PurePosixPath

import mxgrp
import xpj
import xpm

AUDIO_SUFFIXES = {".wav", ".aif", ".aiff"}
COLORS = [  # first match on the sample's path wins
    (r"open ?h", 0xFF7C00), (r"hi-?hat|closed ?h|hh", 0xFFAE00), (r"kick", 0xFF0000),
    (r"snare|clap|rim", 0xFFF600), (r"drums/", 0x23D100), (r"sfx|vocal|fx", 0x23D100),
]
DEFAULT_COLOR = 0x8C1BFF
MPC_FILTERS = {1: 2, 2: 11, 3: 7}      # low-, band-, high-pass, all 2-pole


class SampleStore:
    """Finds samples in the expansion, or in the library a kit borrows from."""

    def __init__(self, source):
        self.source = source
        self.index = {}
        self.infos = {}
        self.used = {}       # relative path -> source file

    def _files(self, root):
        if root not in self.index:
            files = {}
            base = root / "Samples"
            if base.is_dir():
                for path in base.rglob("*"):
                    if path.suffix.lower() in AUDIO_SUFFIXES and not path.name.startswith("."):
                        files[_key(path.relative_to(root).as_posix())] = path
            self.index[root] = files
        return self.index[root]

    def own(self):
        return [(p.relative_to(self.source).as_posix(), p)
                for p in self._files(self.source).values()]

    def find(self, zone):
        """Relative output path for a zone's sample, or None if missing."""
        # Older kits write "//Samples/...". Only files found by scanning a
        # Samples folder can match, so odd paths can't escape it.
        stored = zone.path.replace("\\", "/").lstrip("/")
        roots = [self.source]
        if zone.library and not set(zone.library) & set("/\\"):
            roots.append(self.source.parent / f"{zone.library} Library")
        for root in roots:
            path = self._files(root).get(_key(stored))
            if path:
                relative = path.relative_to(root).as_posix()
                if self.used.setdefault(relative, path) != path:
                    return None     # same path, different library: don't mix up
                return relative
        return None

    def info(self, relative):
        path = self.used[relative]
        if path not in self.infos:
            self.infos[path] = wav_info(path)
        return self.infos[path]


def _key(path):
    return unicodedata.normalize("NFC", path).casefold()


def pick_zones(zones, note=mxgrp.BASE_KEY):
    """Zones that sound when a Maschine pad is hit (it plays `note`)."""
    hit = [z for z in zones if z.key_low <= note <= z.key_high]
    if not hit and zones:
        def distance(z):
            return min(abs(z.key_low - note), abs(z.key_high - note))
        best = min(map(distance, zones))
        hit = [z for z in zones if distance(z) == best]
    return hit


def wav_info(path):
    """(frames, sample rate) or None if this isn't a readable WAV file."""
    with open(path, "rb") as handle:
        head = handle.read(12)
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            return None
        rate = block = 0
        while True:
            header = handle.read(8)
            if len(header) < 8:
                return None
            kind, size = struct.unpack("<4sI", header)
            if kind == b"fmt ":
                fmt = handle.read(size + (size & 1))
                rate, block = struct.unpack_from("<I", fmt, 4)[0], struct.unpack_from("<H", fmt, 12)[0]
            elif kind == b"data":
                return (size // block, rate) if block and rate else None
            else:
                handle.seek(size + (size & 1), 1)


# Knob position -> milliseconds in Maschine, from ConvertWithMoss.
ATTACK_MS = [(0, 0), (0.5, 171), (0.85, 2100), (1, 7700)]           # also hold
DECAY_MS = [(0, 2.9), (0.29, 72.7), (0.5, 217), (0.77, 1500), (1, 12300)]  # also release


def seconds(curve, knob):
    knob = min(max(knob, 0.0), 1.0)
    for (x0, y0), (x1, y1) in zip(curve, curve[1:]):
        if knob <= x1:
            return (y0 + (y1 - y0) * (knob - x0) / (x1 - x0)) / 1000
    return curve[-1][1] / 1000


def mpc_time(secs):
    """MPC envelope times are logarithmic, 1 ms to 100 s."""
    return math.log(min(max(secs, 0.001), 100) / 0.001) / math.log(100 / 0.001)


def decibels(gain):
    return 80 * math.log10(max(gain, 1e-4) / mxgrp.UNITY_GAIN)


def mpc_volume(db):
    return min(1.0, xpm.UNITY * 10 ** (db / 40))       # 1.0 is +6 dB


def mpc_cutoff(knob):
    hertz = min(max(51.0917 * math.exp(5.9497 * knob), 43.7), 19600)
    return min(max((math.log2(hertz / 880) * 12 + 57) / 140, 0.0), 1.0)


def is_loop(zone):
    """Audio module clips cut to whole beats are loops; the rest are one-shots
    that merely use that module, and warping those would mangle them."""
    return zone.beats >= 1 and abs(zone.beats - round(zone.beats)) < 0.005


def make_layer(zone, sound, relative, reference, info):
    key = min(max(mxgrp.BASE_KEY, zone.key_low), zone.key_high)
    cents = max(-3600, min(3600, round((sound.tune + key - zone.root) * 100)))
    coarse = int(math.copysign((abs(cents) + 50) // 100, cents))
    path = PurePosixPath(relative)
    looped = is_loop(zone) if sound.audio_module else zone.loop and sound.envelope == 2
    end = zone.loop_end if looped else zone.end
    if end == mxgrp.WHOLE_FILE:
        end = info[0] - 1 if info else 0
    # A crossfade mixes in the audio before the loop, so it can't be longer
    # than that audio, or than the loop itself.
    crossfade = max(0, min(zone.crossfade, zone.loop_start - zone.start,
                           end + 1 - zone.loop_start)) if looped else 0
    return xpm.Layer(
        sample_name=path.stem if reference == "file" else str(path.with_suffix("")),
        sample_file=relative, start=zone.start, end=end + 1,
        volume=mpc_volume(decibels(zone.gain)),
        coarse=coarse, fine=cents - coarse * 100,
        vel_low=zone.vel_low, vel_high=zone.vel_high,
        loop=looped, reverse=sound.reverse,
        loop_start=zone.loop_start if looped else 0, crossfade=crossfade)


def loop_tempo(zone, layer, info):
    """Original BPM of an Audio module loop, from its length in beats."""
    frames = layer.end - layer.start
    if not info or not zone.beats or frames <= 0:
        return 0.0
    tempo = zone.beats * 60 * info[1] / frames
    return round(tempo, 2) if 20 <= tempo <= 400 else 0.0


def set_envelope(pad, sound, duration):
    attack, hold = seconds(ATTACK_MS, sound.attack), seconds(ATTACK_MS, sound.hold)
    if sound.envelope == 2:                                 # ADSR: plays while held
        pad.one_shot = pad.ad_envelope = False
        pad.sustain = min(max(sound.sustain, 0.0), 1.0)
        pad.release = mpc_time(seconds(DECAY_MS, sound.release))
    elif sound.envelope == 1 and (duration is None or attack + hold < duration):
        pad.ad_envelope = False                             # AHD: fades out by itself
        pad.hold, pad.sustain = mpc_time(hold), 0.0
    else:
        return
    pad.attack = mpc_time(attack)
    pad.decay = mpc_time(seconds(DECAY_MS, sound.decay))


def make_pad(sound, store, args, note):
    if not sound.zones:
        if sound.name and not re.fullmatch(r"Sound \d+", sound.name):
            note(f"{sound.name}: no sample (synth or plug-in), pad left empty")
        return xpm.Pad()
    layers, tempo, duration = [], 0.0, None
    for zone in pick_zones(sound.zones):
        relative = store.find(zone)
        if relative is None:
            note(f"{sound.name}: sample not found: {zone.path}")
            continue
        info = store.info(relative)
        layer = make_layer(zone, sound, relative, args.reference, info)
        layers.append(layer)
        if info:
            duration = max(duration or 0, (layer.end - layer.start) / info[1])
        if layer.loop and sound.audio_module:
            tempo = loop_tempo(zone, layer, info)
            if not tempo:
                note(f"{sound.name}: tempo unknown, loop not warped")
    if not layers:
        return xpm.Pad()
    if len(layers) > xpm.LAYERS:
        note(f"{sound.name}: {len(layers)} layers, kept the {xpm.LAYERS} hardest-hit ones")
        layers = sorted(layers, key=lambda layer: layer.vel_high)[-xpm.LAYERS:]
        layers[0].vel_low = 0
    look = layers[0].sample_file.lower()
    pad = xpm.Pad(
        layers=layers, mute_group=sound.choke,
        color=next((c for rx, c in COLORS if re.search(rx, look)), DEFAULT_COLOR),
        volume=mpc_volume(decibels(sound.volume)), pan=(sound.pan + 1) / 2)
    if sound.audio_module:
        if layers[0].loop:                                  # loops play while held
            pad.one_shot = pad.ad_envelope = False
        pad.warp_tempo = 0.0 if args.no_warp else tempo
        return pad
    set_envelope(pad, sound, duration)
    if sound.filter in MPC_FILTERS:
        pad.filter = MPC_FILTERS[sound.filter]
        pad.cutoff = mpc_cutoff(sound.cutoff)
        pad.resonance = min(max(sound.resonance, 0.0), 1.0)
    return pad


def find_kits(source):
    return sorted(p for p in source.rglob("*")
                  if p.suffix.lower() == ".mxgrp" and not p.name.startswith("."))


def unique_name(kit, taken):
    name, number = kit.stem, 2
    if _key(name) in taken:
        name = f"{kit.stem} ({kit.parent.name})"
    while _key(name) in taken:
        name = f"{kit.stem} ({kit.parent.name} {number})"
        number += 1
    taken.add(_key(name))
    return name


def copy_sample(path, destination):
    if destination.exists() and destination.stat().st_size == path.stat().st_size:
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, destination)


def copy_preview(kit, program):
    """Put Maschine's preview of a kit where Load Kit looks for it.

    Returns False if the expansion has none.
    """
    source = kit.parent / ".previews" / f"{kit.name}.ogg"
    if not source.is_file():
        return False
    copy_sample(source, program.parent / "[Previews]" / f"{program.name}.ogg")
    return True


def beside(pads, names):
    """The same pads, referring to samples in the program's own folder."""
    return [dataclasses.replace(pad, layers=[
        dataclasses.replace(layer, sample_file=names[layer.sample_file],
                            sample_name=PurePosixPath(names[layer.sample_file]).stem)
        for layer in pad.layers]) for pad in pads]


def convert(source, output, args):
    name = re.sub(r" Library$", "", source.name)
    kits = find_kits(source)
    if args.kit:
        wanted = {_key(k) for k in args.kit}
        kits = [k for k in kits if _key(k.stem) in wanted]
    if not kits:
        print(f"{name}: no matching .mxgrp kits found", file=sys.stderr)
        return False
    target = output / name
    if target.exists() and not args.force:
        print(f"{name}: {target} already exists; use --force to update it", file=sys.stderr)
        return False

    print(f"{name}: {len(kits)} kits")
    store, programs, taken, failed, notes = SampleStore(source), {}, set(), 0, 0
    origin = {}
    for kit in kits:
        messages = []
        try:
            group = mxgrp.read_group(kit)
        except mxgrp.FormatError as exc:
            print(f"  {kit.stem}: SKIPPED, {exc}")
            failed += 1
            continue
        messages += group.warnings
        pads = [make_pad(s, store, args, messages.append) for s in group.sounds]
        notes += len(messages)
        if args.verbose:
            for message in messages:
                print(f"  {kit.stem}: {message}")
        if not any(pad.layers for pad in pads):
            print(f"  {kit.stem}: SKIPPED, no usable samples")
            continue
        title = unique_name(kit, taken)
        programs[title], origin[title] = pads, kit

    samples = dict(store.used) if args.used_only else {**dict(store.own()), **store.used}
    if args.dry_run:
        print(f"  would write {len(programs)} kits and {len(samples)} samples to {target}")
    else:
        target.mkdir(parents=True, exist_ok=True)
        for relative, path in samples.items():
            copy_sample(path, target / relative)
        for title, pads in programs.items():
            if args.format in ("xpm", "both"):
                folder = target
                if args.flat:
                    folder, names = target / title, xpj.flat_names(pads)
                    for relative, name in names.items():
                        copy_sample(store.used[relative], folder / name)
                    pads_out = beside(pads, names)
                else:
                    pads_out = pads
                program = folder / f"{title}.xpm"
                program.write_text(xpm.program(title, pads_out), encoding="utf-8")
                if not copy_preview(origin[title], program):
                    notes += 1
                    if args.verbose:
                        print(f"  {title}: no preview in the expansion")
            if args.format in ("xpj", "both"):
                blob, names = xpj.project(title, pads)
                for relative, name in names.items():
                    copy_sample(store.used[relative], target / xpj.data_folder(title) / name)
                (target / f"{title}.xpj").write_bytes(blob)
        print(f"  {len(programs)} kits, {len(samples)} samples -> {target}")
    if notes and not args.verbose:
        print(f"  {notes} remarks (empty pads, missing samples); show them with -v")
    return not failed


def main():
    parser = argparse.ArgumentParser(description="Convert Maschine expansions to MPC kits.")
    parser.add_argument("expansion", nargs="+", type=Path, help="expansion folder(s)")
    parser.add_argument("-o", "--output", type=Path, default=Path("Converted Expansions"))
    parser.add_argument("--kit", action="append", metavar="NAME",
                        help="convert only this kit (repeatable)")
    parser.add_argument("--format", choices=("xpm", "xpj", "both"), default="xpj",
                        help="MPC projects (default), drum programs, or both")
    parser.add_argument("--flat", action="store_true",
                        help="for .xpm: a folder per kit, with its samples next to the .xpm")
    parser.add_argument("--used-only", action="store_true",
                        help="copy only samples the kits use, not the whole Samples folder")
    parser.add_argument("--reference", choices=("file", "name"), default="file",
                        help="for .xpm, where the subfolder goes: only in SampleFile (default), "
                             "or in SampleName too")
    parser.add_argument("--no-warp", action="store_true",
                        help="play loops at their original tempo")
    parser.add_argument("--force", action="store_true", help="update an existing output folder")
    parser.add_argument("--dry-run", action="store_true", help="write nothing")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    if args.flat and args.format == "xpj":
        parser.error("--flat needs --format xpm or both")
    ok = True
    for source in args.expansion:
        source = source.resolve()
        if not source.is_dir():
            print(f"{source}: not a folder", file=sys.stderr)
            ok = False
            continue
        ok = convert(source, args.output.resolve(), args) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
