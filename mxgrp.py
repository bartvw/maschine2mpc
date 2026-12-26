"""Reader for Maschine 2 group files (.mxgrp).

The format has no official documentation. A group is a binary boost archive in which every
automatable parameter is preceded by three or four object ids that count up by
one. Those ids are what we synchronise on. Verified against ~2400 NI kits
written by Maschine 2.0 to 2.14, and cross-checked with ConvertWithMoss'
documentation/design/MASCHINE_MXGRP_FORMAT.md. See README.md for the limits.
"""
import re
import struct
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field

AUDIO = re.compile(rb"[^\x00-\x1f]{3,400}?\.(?:wav|aiff?)(?=[\x00\x01\x02])", re.I)
BASE_KEY = 60
UNITY_GAIN = 0.75
WHOLE_FILE = -1
# Type sequence of the sampler's voice/envelope parameters (I = int, F = float).
ENGINE_SIGNATURE = "IFFIIIFFFFFFIF"


class FormatError(ValueError):
    pass


@dataclass
class Zone:
    path: str            # as stored: "Samples/Drums/Kick/Kick 1.wav"
    library: str         # "Faded Reels"; may be another expansion
    start: int
    end: int             # last frame, inclusive
    loop_start: int
    loop_end: int
    loop: bool
    root: int
    key_low: int
    key_high: int
    vel_low: int
    vel_high: int
    gain: float          # UNITY_GAIN = 0 dB
    beats: float = 0.0   # Audio module only: length in quarter notes
    crossfade: int = 0       # frames, into the loop start


@dataclass
class Sound:
    name: str
    zones: list = field(default_factory=list)
    audio_module: bool = False   # loop player; Maschine stretches it to the tempo
    has_settings: bool = False
    volume: float = 0.75
    pan: float = 0.0             # -1..1
    choke: int = 0
    base_key: int = BASE_KEY     # the note the pad plays
    envelope: int = 0    # 0 one-shot, 1 AHD, 2 ADSR
    reverse: bool = False
    tune: float = 0.0    # semitones
    attack: float = 0.0  # attack..release are normalised knob positions
    decay: float = 0.5
    sustain: float = 1.0
    release: float = 0.5
    hold: float = 0.5
    filter: int = 0      # 0 off, 1 low-pass, 2 band-pass, 3 high-pass, 4 EQ
    cutoff: float = 0.5
    resonance: float = 0.0


@dataclass
class Group:
    name: str
    sounds: list
    warnings: list


def _encode(n):
    size = 1 if n < 0x100 else 2 if n < 0x10000 else 3
    return bytes([size]) + n.to_bytes(size, "little")


class _Cursor:
    """Walks parameters. `lead` is 1 for Maschine >= 2.5, which puts an extra
    zero byte before each value, and 0 for older files."""

    def __init__(self, data, pos, next_id, lead):
        self.data, self.pos, self.next_id, self.lead = data, pos, next_id, lead

    def skip_ids(self):
        count = 0
        while self.data.startswith(_encode(self.next_id), self.pos):
            self.pos += len(_encode(self.next_id))
            self.next_id += 1
            count += 1
        return count

    def _int(self):
        size = struct.unpack_from("b", self.data, self.pos)[0]
        width = abs(size)
        if width > 8 or self.pos + 1 + width > len(self.data):
            raise FormatError("bad integer")
        value = int.from_bytes(self.data[self.pos + 1:self.pos + 1 + width], "little")
        self.pos += 1 + width
        return value if size >= 0 else -value

    def _begin(self):
        if self.lead and self.data[self.pos]:
            raise FormatError("bad parameter")
        self.pos += self.lead

    def _finish(self):
        if not self.skip_ids():
            raise FormatError("lost synchronisation")

    def int_param(self):
        self._begin()
        value = [self._int() for _ in range(3)][0]
        self.pos += 2
        self._finish()
        return value

    def float_value(self):
        self._begin()
        value = struct.unpack_from("<f", self.data, self.pos)[0]
        self.pos += 17
        return value

    def float_param(self):
        value = self.float_value()
        self._finish()
        return value

    def params(self, limit):
        """Loosely typed (kind, value) list; '?' for anything not I or F."""
        out = []
        while len(out) < limit:
            end = self.data.find(_encode(self.next_id), self.pos, self.pos + 700)
            if end < 0:
                break
            out.append(_classify(self.data[self.pos:end], self.lead))
            self.pos = end
            self.skip_ids()
        return out


def _classify(chunk, lead):
    body = chunk[lead:]
    if len(body) == 17:
        return "F", struct.unpack_from("<f", body)[0]
    if 5 <= len(body) <= 20:
        cursor = _Cursor(body, 0, 0, 0)
        try:
            value = [cursor._int() for _ in range(3)][0]
        except (FormatError, struct.error, IndexError):
            return "?", 0
        if cursor.pos + 2 == len(body):
            return "I", value
    return "?", 0


_PARSE_ERRORS = (FormatError, struct.error, IndexError)


def _string(data, pos):
    while data[pos] == 0:
        pos += 1
    size = data[pos]
    if size not in (1, 2):
        raise FormatError("bad string")
    length = int.from_bytes(data[pos + 1:pos + 1 + size], "little")
    start = pos + 1 + size
    return data[start:start + length].decode("utf-8", "replace"), start + length


def _first_id(data, pos):
    for p in range(pos, min(pos + 60, len(data) - 8)):
        size = data[p]
        if size not in (1, 2, 3):
            continue
        n = int.from_bytes(data[p + 1:p + 1 + size], "little")
        if n <= 30:
            continue
        after = p + 1 + size
        if data.startswith(_encode(n + 1), after):
            return p, n
        if data[after:after + 2] == b"\0\0" and data.startswith(_encode(n + 1), after + 2):
            return after + 2, n + 1
    raise FormatError("no ids")


def _path_at(data, match):
    """The regex may swallow the length prefix ('!' = 33); use it to find the
    real start of the string."""
    for start in range(match.start(), match.start() + 3):
        length = match.end() - start
        if data[start - 2:start] == bytes([1, length & 0xFF]) and length < 256:
            return data[start:match.end()].decode("utf-8", "replace")
        if length > 255 and data[start - 3:start] == b"\x02" + length.to_bytes(2, "little"):
            return data[start:match.end()].decode("utf-8", "replace")
    raise FormatError("bad path")


def _read_zone(data, match):
    path = _path_at(data, match)
    _, pos = _string(data, match.end())      # path on the author's machine
    library, pos = _string(data, pos)
    pos, first = _first_id(data, pos)
    error = None
    for lead in (1, 0):
        cursor = _Cursor(data, pos, first, lead)
        cursor.skip_ids()
        try:
            v = [cursor.int_param() for _ in range(13)]
            gain = cursor.float_param()
            cursor.float_param()
            cursor.float_param()
        except _PARSE_ERRORS as exc:
            error = exc
            continue
        if not all(0 <= x <= 127 for x in v[8:13]) or v[1] < v[0]:
            raise FormatError("implausible zone")
        zone = Zone(path, library, v[0], v[1], v[2], v[3], bool(v[4]),
                    v[8], v[9], v[10], v[11], v[12], gain, crossfade=max(v[5], 0))
        return zone, cursor
    raise error


def _read_audio_clip(data, match, lead):
    """Sample reference of the Audio module: length in beats, start, end, ...
    The Sampler stores one of these next to its zones as well."""
    path = _path_at(data, match)
    _, pos = _string(data, match.end())
    library, pos = _string(data, pos)
    pos, first = _first_id(data, pos)
    cursor = _Cursor(data, pos, first, lead)
    cursor.skip_ids()
    beats = cursor.float_value()
    start, end = 0, WHOLE_FILE              # older files don't store a range
    if data.startswith(b"\x01\x01\0", cursor.pos):    # class info, first use only
        cursor.pos, cursor.next_id = _first_id(data, cursor.pos)
    if cursor.skip_ids():
        start, end = cursor.int_param(), cursor.int_param()
    if not 0.01 < beats < 10000 or start < 0 or start >= end != WHOLE_FILE:
        raise FormatError("implausible clip")
    last = end if end == WHOLE_FILE else end - 1
    return Zone(path, library, start, last, start, last, True,
                BASE_KEY, 0, 127, 0, 127, UNITY_GAIN, beats)


def _find_names(data):
    """Offsets of the 16 sound names followed by the group name."""
    found = []
    for match in re.finditer(rb"(?=\x01([\x01-\xff]))", data, re.S):
        begin = match.start() + 2
        end = begin + match.group(1)[0]
        raw = data[begin:end]
        if end > len(data) - 40 or data[end] not in (1, 2, 3) or min(raw) < 32:
            continue
        first = int.from_bytes(data[end + 1:end + 1 + data[end]], "little")
        for lead in (1, 0):
            cursor = _Cursor(data, end, first, lead)
            if cursor.skip_ids() != 3 + lead:
                continue
            try:
                cursor.float_param()
                cursor.int_param()
                cursor.int_param()
            except _PARSE_ERRORS:
                continue
            found.append((match.start(), raw.decode("utf-8", "replace"), first, lead))
            break
    return found


def _rows_before(data, name):
    """Map row distance (-1, -2, ...) to the bytes stored there, going back
    from a sound's name. One row per object id."""
    pos, _, first, _ = name
    rows = {}
    for n in range(first - 1, max(first - 620, 0), -1):
        encoded = _encode(n)
        at = data.rfind(encoded, max(0, pos - 300), pos)
        if at < 0:
            break
        rows[n - first] = data[at + len(encoded):pos]
        pos = at
    return rows


def _read_pad_settings(data, names, sounds):
    """Volume, pan and choke group sit at fixed rows around the pad's base key,
    which itself is a fixed (per file) distance before the name."""
    rows = [_rows_before(data, name) for name in names[:len(sounds)]]
    lead = names[0][3]
    marker = bytes(lead) + b"\x01\x3c\x01\x3c\0\0\0"      # base key 60, the default
    found = Counter(max((k for k, v in r.items() if v == marker), default=0) for r in rows[1:])
    volume, pan, choke = (-46, -42, 5) if lead else (-36, -33, 4)

    def settings(index, base):
        # The first sound carries extra class information, 3 or 4 rows' worth.
        at = base - 3 - lead if index == 0 else base
        kinds = [_classify(rows[index].get(at + k, b""), lead) for k in (0, volume, pan, choke)]
        if [k for k, _ in kinds] != ["I", "F", "F", "I"]:
            return None
        key, v, p, c = (value for _, value in kinds)
        good = 0 <= key <= 127 and 0 <= v <= 1 and -1 <= p <= 1 and 0 <= c <= 16
        return (v, p, c, key) if good else None

    # Without any default base key, try the distances seen in other files.
    candidates = [k for k, _ in found.most_common(3) if k] + ([-44, -568] if lead else [-34])
    best = max(candidates, key=lambda b: sum(settings(i, b) is not None for i in range(len(rows))))
    for index, sound in enumerate(sounds):
        values = settings(index, best)
        if values:
            sound.volume, sound.pan, sound.choke, sound.base_key = values
            sound.has_settings = True


def read_group(path):
    with open(path, "rb") as handle:
        data = handle.read()
    names = _find_names(data)
    if not names:
        raise FormatError("no sounds found; not a Maschine 2 group?")
    warnings = []
    if len(names) != 17:
        warnings.append(f"found {len(names) - 1} sounds instead of 16; pads may have shifted")
    sounds = [Sound(name) for _, name, _, _ in names[:-1]]
    _read_pad_settings(data, names, sounds)
    unread = [s.name for s in sounds if not s.has_settings]
    if unread:
        warnings.append(f"volume, pan, choke and base key not readable for: {', '.join(unread)}")

    starts = [n[0] for n in names]
    cursors, clips = {}, {}
    for match in AUDIO.finditer(data):
        index = bisect_right(starts, match.start()) - 1
        if not 0 <= index < len(sounds):
            continue
        try:
            zone, cursor = _read_zone(data, match)
        except _PARSE_ERRORS:
            try:
                clips.setdefault(index, _read_audio_clip(data, match, names[0][3]))
            except _PARSE_ERRORS:
                pass        # plug-in state
            continue
        sounds[index].zones.append(zone)
        cursors[index] = cursor

    for index, clip in clips.items():
        if not sounds[index].zones:
            sounds[index].zones, sounds[index].audio_module = [clip], True

    for index, cursor in cursors.items():
        params = cursor.params(80)
        at = "".join(kind for kind, _ in params).find(ENGINE_SIGNATURE)
        values = [value for _, value in params[at:]]
        sound = sounds[index]
        if at < 0 or len(values) < 31 or values[4] not in (0, 1, 2):
            warnings.append(f"{sound.name}: tuning and envelope not readable")
            continue
        sound.envelope, sound.reverse = values[4], bool(values[5])
        sound.tune = values[6] * 36
        sound.attack, sound.decay, sound.sustain, sound.release = (
            values[26], values[28], values[29], values[30])
        sound.hold = values[27]
        sound.filter, sound.cutoff, sound.resonance = values[12:15]
    return Group(names[-1][1], sounds, warnings)
