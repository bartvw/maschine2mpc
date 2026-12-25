import gzip
import json
import struct
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import maschine2mpc
import mxgrp
import xpj
import xpm

FADED_REELS = Path("/Users/Shared/Faded Reels Library")
ARGS = types.SimpleNamespace(reference="file", no_warp=False)


def zone(path="Samples/Drums/Kick/K.wav", **changes):
    values = dict(path=path, library="X", start=0, end=99, loop_start=0, loop_end=99,
                  loop=False, root=60, key_low=0, key_high=127, vel_low=0, vel_high=127,
                  gain=0.75)
    values.update(changes)
    return mxgrp.Zone(**values)


class Synthetic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name) / "X Library"
        file = root / "Samples/Drums/Kick/K.wav"
        file.parent.mkdir(parents=True)
        frames = 88200
        file.write_bytes(b"RIFF" + struct.pack("<I", 36 + frames * 2) + b"WAVEfmt "
                         + struct.pack("<IHHIIHH", 16, 1, 1, 44100, 88200, 2, 16)
                         + b"data" + struct.pack("<I", frames * 2) + bytes(frames * 2))
        self.store = maschine2mpc.SampleStore(root)
        self.notes = []

    def pad(self, **sound):
        return maschine2mpc.make_pad(mxgrp.Sound("S", **sound), self.store, ARGS, self.notes.append)

    def test_loop_is_warped_at_its_own_tempo(self):
        pad = self.pad(zones=[zone(end=mxgrp.WHOLE_FILE, loop_end=mxgrp.WHOLE_FILE, beats=4.0)],
                       audio_module=True)
        self.assertEqual((pad.warp_tempo, pad.layers[0].loop, pad.one_shot), (120.0, 1, False))
        self.assertEqual(pad.layers[0].end, 88200)

    def test_uneven_clip_stays_a_one_shot(self):
        pad = self.pad(zones=[zone(beats=1.99)], audio_module=True)
        self.assertEqual((pad.warp_tempo, pad.layers[0].loop, pad.one_shot), (0.0, 0, True))

    def test_defaults_are_neutral(self):
        pad = self.pad(zones=[zone()])
        self.assertAlmostEqual(pad.volume, xpm.UNITY)
        self.assertEqual((pad.pan, pad.filter, pad.cutoff), (0.5, 2, 1.0))

    def test_tuning_splits_into_semitones_and_cents(self):
        layer = self.pad(zones=[zone()], tune=-7.25).layers[0]
        self.assertEqual((layer.coarse, layer.fine), (-7, -25))

    def test_missing_and_escaping_paths_are_refused(self):
        for path in ("Samples/none.wav", "../../etc/x.wav", "/etc/x.wav"):
            self.assertFalse(self.pad(zones=[zone(path)]).layers)
        self.assertEqual(len(self.notes), 3)

    def test_old_double_slash_path(self):
        self.assertTrue(self.pad(zones=[zone("//Samples/Drums/Kick/K.wav")]).layers)

    def test_program_escapes_names(self):
        tree = ET.fromstring(xpm.program("R&B <1>", []))
        self.assertEqual(tree.findtext("Program/ProgramName"), "R&B <1>")
        self.assertEqual(len(tree.findall(".//Instrument")), 128)

    def test_project_holds_the_pad_settings(self):
        loop = self.pad(zones=[zone(end=mxgrp.WHOLE_FILE, loop_end=mxgrp.WHOLE_FILE, beats=4.0)],
                        audio_module=True, choke=3)
        shot = self.pad(zones=[zone(gain=0.5)], tune=-7.25)
        blob, names = xpj.project("Kit", [loop, shot])
        text = gzip.decompress(blob).decode()
        data = json.loads(text[text.index("{"):])["data"]
        first, second = data["tracks"][0]["program"]["drum"]["instruments"][:2]
        self.assertEqual((first["triggerMode"], first["warpEnable"], first["tempo"],
                          first["whichMuteGroup"]), (2, True, 120.0, 3))
        self.assertEqual((first["layersv"][0]["loopMode"], first["layersv"][0]["loopEnd"]), (1, 88200))
        self.assertEqual((second["layersv"][0]["coarseTune"], second["layersv"][0]["fineTune"]), (-7, -25))
        self.assertAlmostEqual(second["layersv"][0]["volume"]["gainCoefficient"], (0.5 / 0.75) ** 4, 4)
        self.assertEqual(list(names.values()), [s["path"] for s in data["samples"]])

    def test_crossfade_fits_the_audio_before_the_loop(self):
        for start, wanted in ((5000, 3000), (2000, 2000), (0, 0)):
            pad = self.pad(zones=[zone(end=88199, loop=True, loop_start=start, loop_end=44099,
                                       crossfade=3000)], envelope=2)
            self.assertEqual(pad.layers[0].crossfade, wanted)
            text = gzip.decompress(xpj.project("Kit", [pad])[0]).decode()
            layer = json.loads(text[text.index("{"):])["data"]["tracks"][0]["program"]["drum"][
                "instruments"][0]["layersv"][0]
            self.assertEqual((layer["loopCrossfadeLength"], layer["sliceInfo"]["LoopCrossfadeLength"]),
                             (wanted, wanted))

    def test_reverse_is_written_as_direction(self):
        pad = self.pad(zones=[zone()], reverse=True)
        layer = ET.fromstring(xpm.program("Kit", [pad])).find(".//Layer")
        self.assertEqual((layer.findtext("Direction"), layer.findtext("SliceLoop")), ("1", "0"))
        text = gzip.decompress(xpj.project("Kit", [pad])[0]).decode()
        data = json.loads(text[text.index("{"):])["data"]
        first = data["tracks"][0]["program"]["drum"]["instruments"][0]["layersv"][0]
        self.assertEqual((first["direction"], first["loop"]), (1, False))

    def test_equal_file_names_stay_apart(self):
        pads = [xpm.Pad(layers=[xpm.Layer("K", f"Samples/{d}/K.wav", 0, 9)]) for d in "ab"]
        names = xpj.flat_names(pads)
        self.assertEqual(list(names.values()), ["K.wav", "K (2).wav"])
        layers = [pad.layers[0] for pad in maschine2mpc.beside(pads, names)]
        self.assertEqual([(x.sample_name, x.sample_file) for x in layers],
                         [("K", "K.wav"), ("K (2)", "K (2).wav")])
        self.assertEqual(pads[1].layers[0].sample_file, "Samples/b/K.wav")


@unittest.skipUnless(FADED_REELS.is_dir(), "Faded Reels is not installed")
class RealKit(unittest.TestCase):
    def test_preview_is_named_after_the_program(self):
        kit = FADED_REELS / "Groups/Kits/NYC Kit.mxgrp"
        with tempfile.TemporaryDirectory() as folder:
            program = Path(folder) / "NYC Kit.xpm"
            self.assertTrue(maschine2mpc.copy_preview(kit, program))
            copy = Path(folder) / "[Previews]/NYC Kit.xpm.ogg"
            self.assertEqual(copy.read_bytes()[:4], b"OggS")
            self.assertFalse(maschine2mpc.copy_preview(kit.with_name("X.mxgrp"), program))

    def test_nyc_kit(self):
        group = mxgrp.read_group(FADED_REELS / "Groups/Kits/NYC Kit.mxgrp")
        self.assertEqual((group.name, len(group.sounds), group.warnings), ("NYC Kit", 16, []))
        snare, bass, synth = group.sounds[1], group.sounds[14], group.sounds[15]
        self.assertEqual(snare.zones[0].path, "Samples/Drums/Snare/Snare NYC 1.wav")
        self.assertEqual(round(snare.tune, 1), 10.0)
        self.assertEqual(bass.name, "Bass C NYC")
        self.assertFalse(synth.zones)


if __name__ == "__main__":
    unittest.main()
