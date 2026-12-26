"""Writer for MPC drum programs (.xpm, file version 2.1)."""
import json
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

PADS = 128
LAYERS = 4
UNITY = 0.707946
# Pad 1..128 -> MIDI note, the MPC's own default map.
PAD_NOTES = [
    37, 36, 42, 82, 40, 38, 46, 44, 48, 47, 45, 43, 49, 55, 51, 53, 54, 69, 81, 80, 65,
    66, 76, 77, 56, 62, 63, 64, 73, 74, 71, 39, 52, 57, 58, 59, 60, 61, 67, 68, 70, 72,
    75, 78, 79, 35, 41, 50, 83, 84, 85, 86, 87, 88, 89, 90, 91, 92, 93, 94, 95, 96, 97,
    98, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 99, 100, 101,
    102, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112, 113, 114, 115, 116, 117,
    118, 119, 120, 121, 122, 123, 124, 125, 126, 127, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10,
    11, 12, 13, 14, 15, 16, 17, 18
]
assert len(PAD_NOTES) == PADS


@dataclass
class Layer:
    sample_name: str
    sample_file: str
    start: int
    end: int
    volume: float = UNITY
    coarse: int = 0
    fine: int = 0
    vel_low: int = 0
    vel_high: int = 127
    loop: bool = False
    reverse: bool = False
    loop_start: int = 0
    crossfade: int = 0       # frames


@dataclass
class Pad:
    layers: list = field(default_factory=list)
    one_shot: bool = True
    mute_group: int = 0
    color: int = 0
    attack: float = 0.0
    decay: float = 0.047244
    sustain: float = 1.0
    release: float = 0.0
    hold: float = 0.0
    ad_envelope: bool = True
    volume: float = UNITY
    pan: float = 0.5
    filter: int = 2          # 2 = 2-pole low-pass
    cutoff: float = 1.0
    resonance: float = 0.0
    warp_tempo: float = 0.0  # 0 = no warp


def _tags(indent, pairs):
    return "".join(f"{' ' * indent}<{k}>{escape(_text(v))}</{k}>\n" for k, v in pairs)


def _text(value):
    if isinstance(value, float):
        return f"{value:.6f}"
    return str(value)


def _route(indent, first):
    pad = " " * indent
    return (f"{pad}<AudioRoute>\n" + _tags(indent + 2, [
        ("AudioRoute", first), ("AudioRouteSubIndex", 0),
        ("AudioRouteChannelBitmap", 3), ("InsertsEnabled", True)])
        + f"{pad}</AudioRoute>\n")


def _mix(volume=UNITY, pan=0.5):
    return [("Send1", 0.0), ("Send2", 0.0), ("Send3", 0.0), ("Send4", 0.0),
            ("Volume", volume), ("Mute", False), ("Solo", False), ("Pan", pan),
            ("AutomationFilter", 1)]


def _layer(number, layer):
    used = layer or Layer("", "", 0, 0)
    return f'          <Layer number="{number}">\n' + _tags(12, [
        ("Active", True), ("Volume", used.volume), ("Pan", 0.5), ("Pitch", 0.0),
        ("TuneCoarse", used.coarse), ("TuneFine", used.fine),
        ("VelStart", used.vel_low), ("VelEnd", used.vel_high),
        ("SampleStart", 0), ("SampleEnd", 0), ("Loop", False),
        ("LoopStart", 0), ("LoopEnd", 0), ("LoopCrossfadeLength", 0), ("LoopTune", 0),
        ("Mute", False), ("RootNote", 0), ("KeyTrack", False),
        ("SampleName", used.sample_name), ("SampleFile", used.sample_file),
        ("SliceIndex", 129), ("Direction", int(used.reverse)), ("Offset", 0),
        ("SliceStart", used.start), ("SliceEnd", used.end),
        ("SliceLoopStart", used.loop_start), ("SliceLoop", int(used.loop)),
        ("SliceLoopCrossFadeLength", used.crossfade)]) + "          </Layer>\n"


def _instrument(number, pad):
    layers = (pad.layers + [None] * LAYERS)[:LAYERS]
    return (
        f'      <Instrument number="{number}">\n' + _route(8, 0) + _tags(8, _mix(pad.volume, pad.pan) + [
            ("TuneCoarse", 0), ("TuneFine", 0), ("Mono", True), ("Polyphony", 1),
            ("FilterKeytrack", 0.0), ("LowNote", 0), ("HighNote", 127),
            ("IgnoreBaseNote", False), ("ZonePlay", 1), ("MuteGroup", pad.mute_group)]
            + [(f"MuteTarget{i}", 0) for i in range(1, 5)]
            + [(f"SimultTarget{i}", 0) for i in range(1, 5)] + [
            ("LfoPitch", 0.0), ("LfoCutoff", 0.0), ("LfoVolume", 0.0), ("LfoPan", 0.0),
            ("OneShot", pad.one_shot), ("FilterType", pad.filter),
            ("Cutoff", pad.cutoff), ("Resonance", pad.resonance),
            ("FilterEnvAmt", 0.0), ("AfterTouchToFilter", 0.0), ("VelocityToStart", 0.0),
            ("VelocityToFilterAttack", 0.0), ("VelocityToFilter", 0.0),
            ("VelocityToFilterEnvelope", 0.0), ("FilterAttack", 0.0),
            ("FilterDecay", 0.047244), ("FilterSustain", 1.0), ("FilterRelease", 0.0),
            ("FilterHold", 0.0), ("FilterDecayType", True), ("FilterADEnvelope", True),
            ("VolumeHold", pad.hold),
            # True times the decay to end with the sample, False starts it after the hold.
            ("VolumeDecayType", pad.ad_envelope), ("VolumeADEnvelope", pad.ad_envelope),
            ("VolumeAttack", pad.attack), ("VolumeDecay", pad.decay),
            ("VolumeSustain", pad.sustain), ("VolumeRelease", pad.release),
            ("VelocityToPitch", 0.0), ("VelocityToVolumeAttack", 0.0),
            ("VelocitySensitivity", 1.0), ("VelocityToPan", 0.0)])
        + "        <LFO>\n" + _tags(10, [
            ("Type", "Sine"), ("Rate", 0.5), ("Sync", 0), ("Reset", False)])
        + "        </LFO>\n" + _tags(8, [
            ("WarpTempo", pad.warp_tempo or 120.0), ("BpmLock", True),
            ("WarpEnable", pad.warp_tempo > 0),
            ("StretchPercentage", 100)])
        + "        <Layers>\n"
        + "".join(_layer(i, layer) for i, layer in enumerate(layers, 1))
        + "        </Layers>\n      </Instrument>\n")


def program(name, pads):
    """XML for a drum program; `pads` holds up to 128 Pad objects."""
    pads = list(pads) + [Pad() for _ in range(PADS - len(pads))]
    colors = json.dumps({"ProgramPads": {
        "Universal": {"value0": False}, "Type": {"value0": 5}, "universalPad": 32512,
        "pads": {f"value{i}": pad.color for i, pad in enumerate(pads)},
        "UnusedPads": {"value0": 1}}}, indent=4)
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n\n<MPCVObject>\n  <Version>\n',
           _tags(4, [("File_Version", "2.1"), ("Application", "MPC-V"),
                     ("Application_Version", "2.6.0.16"), ("Platform", "OSX")]),
           '  </Version>\n  <Program type="Drum">\n',
           _tags(4, [("ProgramName", name)]),
           f"    <ProgramPads>{escape(colors, {chr(34): '&quot;'})}</ProgramPads>\n",
           _route(4, 2),
           _tags(4, _mix() + [("Pitch", 0.0), ("TuneCoarse", 0), ("TuneFine", 0),
                            ("Mono", False), ("Program_Polyphony", 0)]),
           "    <Instruments>\n"]
    out += [_instrument(i, pad) for i, pad in enumerate(pads, 1)]
    out.append("    </Instruments>\n    <PadNoteMap>\n")
    out += [f'      <PadNote number="{i}">\n        <Note>{note}</Note>\n      </PadNote>\n'
            for i, note in enumerate(PAD_NOTES, 1)]
    out.append("    </PadNoteMap>\n    <PadGroupMap>\n")
    out += [f'      <PadGroup number="{i}">\n        <Group>0</Group>\n      </PadGroup>\n'
            for i in range(1, PADS + 1)]
    out.append("    </PadGroupMap>\n    <QLinkAssignments/>\n  </Program>\n</MPCVObject>\n")
    return "".join(out)
