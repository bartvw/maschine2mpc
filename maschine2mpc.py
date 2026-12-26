#!/usr/bin/env python3
"""Convert Maschine expansions to MPC projects (.xpj) or drum programs (.xpm).

    python3 maschine2mpc.py "/Users/Shared/Faded Reels Library"

creates

    Converted Expansions/Faded Reels/
      NYC Kit.xpj            one per kit; open it with Load Kit on the MPC
      NYC Kit_[ProjectData]/ the samples that kit uses

With --samples, the expansion's whole Samples folder is added, same structure.

Give it several expansions, or the folder they are in, to convert them all.
The expansions themselves are only read. Python 3.8+, no dependencies.
"""
import argparse
import dataclasses
import errno
import math
import re
import shutil
import struct
import sys
import time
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
# Typical sizes of the files we generate, to estimate without generating them.
GENERATED_SIZE = {".xpj": 37_000, ".xpm": 990_000}
CARD_BLOCK = 128 * 1024     # usual exFAT allocation unit; every file takes whole ones


@dataclasses.dataclass
class Totals:
    expansions: int = 0
    kits: int = 0
    files: int = 0
    size: int = 0
    card: int = 0

    def add(self, other):
        for field in dataclasses.fields(self):
            setattr(self, field.name, getattr(self, field.name) + getattr(other, field.name))


class Progress:
    """A status line that rewrites itself; silent if stderr isn't a terminal."""

    def __init__(self, stream=None):
        self.stream = stream or sys.stderr
        self.active = self.stream.isatty()
        self.width = 0       # of the text now on screen
        self.shown = 0.0

    def show(self, action, done, total, text):
        now = time.monotonic()
        if not self.active or now - self.shown < 0.1:
            return
        self.shown = now
        share = min(done / total, 1.0) if total else 1.0
        bar = "#" * int(share * 20)
        line = f"  {action} [{bar:<20}] {share:4.0%}  {text}"
        line = line[:shutil.get_terminal_size().columns - 1]
        self.stream.write("\r" + line.ljust(self.width))
        self.stream.flush()
        self.width = len(line)

    def clear(self):
        if self.width:
            self.stream.write("\r" + " " * self.width + "\r")
            self.stream.flush()
            self.width = 0

    def print(self, text, **options):
        self.clear()
        print(text, **options)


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


def pick_zones(zones, note):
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


def played_note(sound):
    """The note a pad plays. An Audio module clip has no root note to compare
    it with, so its base key doesn't transpose it."""
    return mxgrp.BASE_KEY if sound.audio_module else sound.base_key


def make_layer(zone, sound, relative, info):
    key = min(max(played_note(sound), zone.key_low), zone.key_high)
    cents = max(-3600, min(3600, round((sound.tune + key - zone.root) * 100)))
    coarse = int(math.copysign((abs(cents) + 50) // 100, cents))
    looped = is_loop(zone) if sound.audio_module else zone.loop and sound.envelope == 2
    end = zone.loop_end if looped else zone.end
    if end == mxgrp.WHOLE_FILE:
        end = info[0] - 1 if info else 0
    # A crossfade mixes in the audio before the loop, so it can't be longer
    # than that audio, or than the loop itself.
    crossfade = max(0, min(zone.crossfade, zone.loop_start - zone.start,
                           end + 1 - zone.loop_start)) if looped else 0
    return xpm.Layer(
        sample_name=PurePosixPath(relative).stem,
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
    for zone in pick_zones(sound.zones, played_note(sound)):
        relative = store.find(zone)
        if relative is None:
            note(f"{sound.name}: sample not found: {zone.path}")
            continue
        info = store.info(relative)
        layer = make_layer(zone, sound, relative, info)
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


def find_kits(source, names=None):
    """The expansion's kits, or only those called one of `names`."""
    wanted = {_key(name) for name in names or ()}
    return sorted(p for p in source.rglob("*")
                  if p.suffix.lower() == ".mxgrp" and not p.name.startswith(".")
                  and (not wanted or _key(p.stem) in wanted))


def find_expansions(folder, names=None):
    """The folder itself, or if it holds "... Library" folders, those with kits."""
    if folder.name.endswith(" Library"):
        return [folder]
    libraries = sorted(p for p in folder.glob("* Library") if p.is_dir())
    if not libraries:
        return [folder]
    return [p for p in libraries if find_kits(p, names)]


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


def find_preview(kit):
    """Maschine's own preview of a kit, or None if the expansion has none."""
    preview = kit.parent / ".previews" / f"{kit.name}.ogg"
    return preview if preview.is_file() else None


def beside(pads, names):
    """The same pads, referring to samples in the program's own folder."""
    return [dataclasses.replace(pad, layers=[
        dataclasses.replace(layer, sample_file=names[layer.sample_file],
                            sample_name=PurePosixPath(names[layer.sample_file]).stem)
        for layer in pad.layers]) for pad in pads]


def plan_kit(title, pads, kit, store, target, args, note, shared):
    """[(destination, source)] for one kit. The source is a file to copy, or a
    function that returns the contents. `shared` holds the names of the samples
    that all .xpm kits of the expansion have in common, and is added to."""
    files = []
    if args.format in ("xpm", "both"):
        # The MPC only finds samples in the .xpm's own folder, so they go side by side.
        known = set(shared)
        files += [(target / name, store.used[relative])
                  for relative, name in xpj.flat_names(pads, shared).items()
                  if relative not in known]
        flat = beside(pads, shared)
        program = target / f"{title}.xpm"
        files.append((program, lambda: xpm.program(title, flat).encode("utf-8")))
        preview = find_preview(kit)
        if preview:
            # Where Load Kit looks for it.
            files.append((target / "[Previews]" / f"{program.name}.ogg", preview))
        else:
            note("no preview in the expansion")
    if args.format in ("xpj", "both"):
        data = target / xpj.data_folder(title)
        files += [(data / name, store.used[relative])
                  for relative, name in xpj.flat_names(pads).items()]
        files.append((target / f"{title}.xpj", lambda: xpj.project(title, pads)[0]))
    return files


def file_size(destination, source):
    if callable(source):
        return GENERATED_SIZE[destination.suffix]
    return source.stat().st_size


def write_files(files, sizes, progress):
    total, done = sum(sizes), 0
    for (destination, source), size in zip(files, sizes):
        progress.show("Writing", done, total,
                      f"{human(done)} of {human(total)}  {destination.name}")
        if callable(source):
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(source())
        else:
            copy_sample(source, destination)
        done += size
    progress.clear()


def human(size):
    """Decimal units, like Finder and the label on an SD card."""
    if size < 999_500_000:
        return f"{size / 1e6:.0f} MB"
    return f"{size / 1e9:.1f} GB"


def size_row(name, totals):
    return (f"{name:<32}{totals.kits:>6}{totals.files:>8}"
            f"{human(totals.size):>10}{human(totals.card):>10}")


def convert(source, output, args, progress, totals, label=""):
    """Convert one expansion, or only measure it, and add it to `totals`.

    Returns False if anything went wrong.
    """
    name = re.sub(r" Library$", "", source.name)
    kits = find_kits(source, args.kit)
    if not kits:
        print(f"{label}{name}: no matching .mxgrp kits found", file=sys.stderr)
        return False
    target = output / name
    if source == target or source in target.parents:
        print(f"{label}{name}: the output folder is inside the expansion", file=sys.stderr)
        return False
    if target.exists() and not args.force and not args.size:
        print(f"{label}{name}: {target} already exists; use --force to update it", file=sys.stderr)
        return False

    if not args.size:
        print(f"{label}{name}: {len(kits)} kits")
    store, taken, failed, notes = SampleStore(source), set(), 0, 0
    count, kit_files, needed, shared = 0, [], set(), {}
    for number, kit in enumerate(kits):
        progress.show("Reading", number, len(kits),
                      f"{name}: {kit.stem}" if args.size else kit.stem)
        messages = []
        try:
            group = mxgrp.read_group(kit)
        except mxgrp.FormatError as exc:
            progress.print(f"  {kit.stem}: SKIPPED, {exc}")
            failed += 1
            continue
        messages += group.warnings
        pads = [make_pad(s, store, args, messages.append) for s in group.sounds]
        usable = any(pad.layers for pad in pads)
        if usable:
            count += 1
            needed.update(layer.sample_file for pad in pads for layer in pad.layers)
            kit_files += plan_kit(unique_name(kit, taken), pads, kit, store, target, args,
                                  messages.append, shared)
        notes += len(messages)
        if args.verbose:
            for message in messages:
                progress.print(f"  {kit.stem}: {message}")
        if not usable and (args.verbose or not args.size):
            progress.print(f"  {kit.stem}: SKIPPED, no usable samples")

    samples, summary = {}, f"{count} kits with {len(needed)} samples"
    if args.samples:
        samples = dict(store.own())
        summary += f", and the whole Samples folder ({len(samples)} files)"
    files = [(target / relative, path) for relative, path in samples.items()] + kit_files
    sizes = [file_size(*file) for file in files]
    progress.clear()
    found = Totals(1, count, len(files), sum(sizes),
                   sum(-(-size // CARD_BLOCK) * CARD_BLOCK for size in sizes))
    if args.size:
        print(size_row(name, found))
    elif args.dry_run:
        print(f"  would write {summary} to {target}")
    else:
        target.mkdir(parents=True, exist_ok=True)
        write_files(files, sizes, progress)
        print(f"  {summary} -> {target}")
    totals.add(found)
    if notes and not args.verbose and not args.size:
        print(f"  {notes} remarks (empty pads, missing samples); show them with -v")
    return not failed


def convert_all(sources, output, args, progress):
    """Convert every expansion; a problem with one doesn't stop the others."""
    ok, totals = True, Totals()
    if args.size:
        print(f"{'Expansion':<32}{'Kits':>6}{'Files':>8}{'Size':>10}{'On card':>10}")
    for number, source in enumerate(sources, 1):
        label = f"[{number}/{len(sources)}] " if len(sources) > 1 and not args.size else ""
        try:
            ok = convert(source, output, args, progress, totals, label) and ok
        except OSError as exc:
            ok = False
            progress.print(f"{label}{source.name}: STOPPED, {exc}; if part of it was written, "
                           "use --force to finish it", file=sys.stderr)
            if exc.errno == errno.ENOSPC:
                break       # the others won't fit either
        finally:
            progress.clear()
    if args.size:
        if len(sources) > 1:
            print(size_row("Total", totals))
        print("Estimates. On card: with the 128 KB blocks an SD card (exFAT) usually has.")
    elif len(sources) > 1:
        verb = "would convert" if args.dry_run else "converted"
        print(f"{verb} {totals.expansions} of {len(sources)} expansions: "
              f"{totals.kits} kits, about {human(totals.size)}")
    return ok


def main():
    parser = argparse.ArgumentParser(description="Convert Maschine expansions to MPC kits.")
    parser.add_argument("expansion", nargs="+", type=Path, help="expansion folder(s), or a folder that holds them")
    parser.add_argument("-o", "--output", type=Path, default=Path("Converted Expansions"),
                        metavar="DIR", help="output folder (default: %(default)s)")
    parser.add_argument("--kit", action="append", metavar="NAME",
                        help="convert only this kit (repeatable)")
    parser.add_argument("--format", choices=("xpm", "xpj", "both"), default="xpj",
                        help="MPC projects (default), drum programs, or both")
    parser.add_argument("--samples", action="store_true",
                        help="also copy the expansion's whole Samples folder, "
                             "including samples no kit uses")
    parser.add_argument("--no-warp", action="store_true",
                        help="play loops at their original tempo")
    parser.add_argument("--force", action="store_true", help="update an existing output folder")
    parser.add_argument("--dry-run", action="store_true", help="write nothing")
    parser.add_argument("--size", action="store_true",
                        help="only report roughly how much space the result takes; write nothing")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    ok, sources = True, []
    for folder in args.expansion:
        folder = folder.resolve()
        found = find_expansions(folder, args.kit) if folder.is_dir() else []
        if not found:
            reason = "no expansions with matching kits" if folder.is_dir() else "not a folder"
            print(f"{folder}: {reason}", file=sys.stderr)
            ok = False
        sources += found
    sources = list(dict.fromkeys(sources))
    if sources:
        ok = convert_all(sources, args.output.resolve(), args, Progress()) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
