"""Writer for MPC projects (.xpj) that hold one drum kit.

A project is a gzipped five-line header plus JSON. Its samples sit side by side
in a folder next to it, "<name>_[ProjectData]".
"""
import copy
import gzip
import json
import math
from pathlib import Path, PurePosixPath

import xpm

TEMPLATE = Path(__file__).with_name("project-template.json.gz")
ONE_SHOT, NOTE_ON = 0, 2
_cache = []


def data_folder(name):
    return f"{name}_[ProjectData]"


def _template():
    if not _cache:
        text = gzip.decompress(TEMPLATE.read_bytes()).decode()
        split = text.index("{")
        _cache.append((text[:split], text[split:]))
    header, body = _cache[0]
    return header, json.loads(body)


def _put(node, **values):
    """Set existing keys only, so a typo can't add a key the MPC doesn't know."""
    for key, value in values.items():
        if key not in node:
            raise KeyError(key)
        node[key] = value


def flat_names(pads, names=None):
    """Relative sample path -> unique file name in one flat folder.

    Kits that share a folder pass the same `names`, which is added to.
    """
    names = {} if names is None else names
    taken = {name.casefold() for name in names.values()}
    for pad in pads:
        for layer in pad.layers:
            if layer.sample_file in names:
                continue
            path, number = PurePosixPath(layer.sample_file), 2
            name = path.name
            while name.casefold() in taken:
                name = f"{path.stem} ({number}){path.suffix}"
                number += 1
            taken.add(name.casefold())
            names[layer.sample_file] = name
    return names


def _set_layer(node, layer, file_name):
    gain = 10 ** (40 * math.log10(max(layer.volume, 1e-4) / xpm.UNITY) / 20)
    _put(node, sampleName=PurePosixPath(file_name).stem, sampleFile=file_name,
         coarseTune=layer.coarse, fineTune=layer.fine,
         velocityStart=layer.vel_low, velocityEnd=layer.vel_high,
         direction=int(layer.reverse))
    _put(node["volume"], gainCoefficient=gain, controlValue=gain)
    _put(node["sliceInfo"], Start=layer.start, End=layer.end)
    if layer.loop:
        _put(node, sampleStart=layer.start, sampleEnd=layer.end, loop=True, loopMode=1,
             loopStart=layer.loop_start, loopEnd=layer.end,
             loopCrossfadeLength=layer.crossfade,
             layerLoopModeOverridesSliceLoopMode=True)
        _put(node["sliceInfo"], LoopStart=layer.loop_start, LoopMode=1,
             LoopCrossfadeLength=layer.crossfade)


def _set_instrument(node, pad, names):
    _put(node, triggerMode=ONE_SHOT if pad.one_shot else NOTE_ON,
         whichMuteGroup=pad.mute_group, warpEnable=pad.warp_tempo > 0,
         tempo=float(pad.warp_tempo or 120.0))
    _put(node["mixable"], volume=pad.volume, pan=pad.pan)
    synth = node["synthSection"]
    _put(synth["filterData"]["value0"], filterType=pad.filter, filterCutoff=pad.cutoff,
         filterResonance=pad.resonance)
    envelope = synth["ampEnvelope"]
    for key, value in dict(
            Attack=pad.attack, Hold=pad.hold, Decay=pad.decay, Sustain=pad.sustain,
            Release=pad.release, AD=pad.ad_envelope, DecayFromEnd=pad.ad_envelope,
            OneShot=pad.one_shot).items():
        _put(envelope[key], value0=value)
    for slot, layer in zip(node["layersv"], pad.layers):
        _set_layer(slot, layer, names[layer.sample_file])


def project(name, pads):
    """(.xpj bytes, {relative sample path: file name in the data folder})."""
    header, document = _template()
    data, names = document["data"], flat_names(pads)
    track = data["tracks"][0]
    program = track["program"]
    _put(track, name=name)
    _put(program, name=name)
    colors = program["programPads"]["pads"]
    for i in range(xpm.PADS):
        pad = pads[i] if i < len(pads) else None
        colors[f"value{i}"] = pad.color if pad else 0
        if pad and pad.layers:
            _set_instrument(program["drum"]["instruments"][i], pad, names)
    samples = [{"version": 1, "name": PurePosixPath(n).stem, "path": n, "loadImpl": 0,
                "metadata": {"tempo": 0.0, "rootNote": 60, "tune": 0.0, "key": ""}}
               for n in names.values()]
    data["samples"], track["samples"] = samples, copy.deepcopy(samples)
    # The first loop sets the project tempo, so it starts out unstretched.
    tempo = next((p.warp_tempo for p in pads if p.warp_tempo), None)
    for sequence in data["sequences"]:
        if tempo:
            _put(sequence["value"], bpm=float(tempo))
        for clips in sequence["value"]["trackClipMaps"]:
            for clip in clips:
                clip["key"] = clip["value"]["name"] = name
    if tempo:
        _put(data, masterTempo=float(tempo))
    body = json.dumps(document, separators=(",", ":"), ensure_ascii=False)
    return gzip.compress((header + body).encode(), 9, mtime=0), names
