import errno
import gzip
import io
import itertools
import json
import shutil
import struct
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import maschine2mpc
import mxgrp
import xpj
import xpm

FADED_REELS = Path("/Users/Shared/Faded Reels Library")
ARGS = types.SimpleNamespace(no_warp=False)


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

    def test_base_key_sets_the_pitch(self):
        layer = self.pad(zones=[zone(root=65)], base_key=65).layers[0]
        self.assertEqual((layer.coarse, layer.fine), (0, 0))
        layer = self.pad(zones=[zone()], base_key=48).layers[0]
        self.assertEqual(layer.coarse, -12)

    def test_base_key_picks_the_slice(self):
        slices = [zone(root=k, key_low=k, key_high=k, start=k * 100, end=k * 100 + 99)
                  for k in range(4)]
        layers = self.pad(zones=slices, base_key=0).layers
        self.assertEqual([(x.start, x.coarse) for x in layers], [(0, 0)])

    def test_base_key_does_not_transpose_audio_clips(self):
        pad = self.pad(zones=[zone(beats=4.0)], audio_module=True, base_key=67)
        self.assertEqual(pad.layers[0].coarse, 0)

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

    def test_decay_starts_after_the_hold(self):
        for envelope, from_end in ((0, True), (1, False), (2, False)):
            pad = self.pad(zones=[zone(end=88199)], envelope=envelope, hold=0.2, decay=0.3)
            node = ET.fromstring(xpm.program("Kit", [pad])).find(".//Instrument")
            self.assertEqual(node.findtext("VolumeDecayType"), str(from_end))
            text = gzip.decompress(xpj.project("Kit", [pad])[0]).decode()
            data = json.loads(text[text.index("{"):])["data"]
            synth = data["tracks"][0]["program"]["drum"]["instruments"][0]["synthSection"]
            self.assertEqual(synth["ampEnvelope"]["DecayFromEnd"]["value0"], from_end)

    def test_equal_file_names_stay_apart(self):
        pads = [xpm.Pad(layers=[xpm.Layer("K", f"Samples/{d}/K.wav", 0, 9)]) for d in "ab"]
        names = xpj.flat_names(pads)
        self.assertEqual(list(names.values()), ["K.wav", "K (2).wav"])
        layers = [pad.layers[0] for pad in maschine2mpc.beside(pads, names)]
        self.assertEqual([(x.sample_name, x.sample_file) for x in layers],
                         [("K", "K.wav"), ("K (2)", "K (2).wav")])
        self.assertEqual(pads[1].layers[0].sample_file, "Samples/b/K.wav")


class Terminal(io.StringIO):
    def isatty(self):
        return True


class Batch(unittest.TestCase):
    """Whole runs on made-up expansions; only the .mxgrp reader is faked."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.shared, self.output = self.root / "Shared", self.root / "Out"
        for name in ("A", "B"):
            samples = self.shared / f"{name} Library/Samples"
            samples.mkdir(parents=True)
            (samples / "K.wav").write_bytes(bytes(200_000))
            (samples / "Unused.wav").write_bytes(bytes(1_000))
            previews = samples.parent / "Groups/.previews"
            previews.mkdir(parents=True)
            (previews / f"{name} Kit.mxgrp.ogg").write_bytes(b"OggS")
            (previews.parent / f"{name} Kit.mxgrp").touch()
        (self.shared / "Piano Library/Samples").mkdir(parents=True)     # no kits
        group = types.SimpleNamespace(
            warnings=[], sounds=[mxgrp.Sound("K", zones=[zone("Samples/K.wav")])])
        patcher = mock.patch.object(mxgrp, "read_group", return_value=group)
        self.read_group = patcher.start()
        self.addCleanup(patcher.stop)

    def run_main(self, *options, terminal=False):
        """(exit code, stdout, stderr)"""
        out, err = io.StringIO(), Terminal() if terminal else io.StringIO()
        argv = ["maschine2mpc.py", "-o", str(self.output), *map(str, options)]
        with mock.patch("sys.argv", argv), redirect_stdout(out), redirect_stderr(err):
            code = maschine2mpc.main()
        return code, out.getvalue(), err.getvalue()

    def written(self):
        return {p.relative_to(self.output).as_posix(): p.stat().st_size
                for p in self.output.rglob("*") if p.is_file()}

    def test_a_folder_of_expansions_goes_to_the_output_folder(self):
        code, out, err = self.run_main(self.shared, self.shared / "A Library")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(set(self.written()), {
            f"{n}/{file}" for n in "AB" for file in (
                f"{n} Kit.xpj", f"{n} Kit_[ProjectData]/K.wav")})
        self.assertIn("converted 2 of 2 expansions: 2 kits", out)

    def test_programs_get_samples_and_preview_beside_them(self):
        self.run_main(self.shared / "A Library", "--format", "xpm")
        self.assertEqual(set(self.written()), {
            "A/K.wav", "A/A Kit.xpm", "A/[Previews]/A Kit.xpm.ogg"})

    def test_programs_of_an_expansion_share_a_folder(self):
        # Two kits use K.wav, and one also a different sample with the same name.
        library = self.shared / "A Library"
        (library / "Samples/Other").mkdir()
        (library / "Samples/Other/K.wav").write_bytes(b"other")
        (library / "Groups/B Kit.mxgrp").touch()
        def read(kit):
            paths = ["Samples/K.wav"] + ["Samples/Other/K.wav"] * (kit.stem == "B Kit")
            return types.SimpleNamespace(
                warnings=[], sounds=[mxgrp.Sound("K", zones=[zone(p)]) for p in paths])
        self.read_group.side_effect = read
        self.run_main(library, "--format", "xpm")
        self.assertEqual(set(self.written()), {
            "A/K.wav", "A/K (2).wav", "A/A Kit.xpm", "A/B Kit.xpm",
            "A/[Previews]/A Kit.xpm.ogg"})
        self.assertEqual((self.output / "A/K (2).wav").read_bytes(), b"other")
        tree = ET.parse(self.output / "A/B Kit.xpm")
        self.assertEqual([x.text for x in tree.iter("SampleFile") if x.text],
                         ["K.wav", "K (2).wav"])

    def test_samples_option_adds_the_whole_folder(self):
        self.run_main(self.shared / "A Library", "--samples")
        self.assertEqual(set(self.written()), {
            "A/Samples/K.wav", "A/Samples/Unused.wav", "A/A Kit.xpj",
            "A/A Kit_[ProjectData]/K.wav"})

    def test_size_writes_nothing_and_matches_the_result(self):
        for options in ([], ["--samples"], ["--format", "xpm"], ["--format", "both"]):
            totals = []
            add = maschine2mpc.Totals.add
            with mock.patch.object(maschine2mpc.Totals, "add",
                                   lambda t, other: (totals.append(other), add(t, other))):
                code, out, _ = self.run_main(self.shared, "--size", *options)
            self.assertEqual(code, 0)
            self.assertFalse(self.output.exists())
            self.assertIn("Total", out)
            self.run_main(self.shared, *options)
            sizes = self.written().values()
            self.assertEqual(sum(t.files for t in totals), len(sizes))
            self.assertAlmostEqual(sum(t.size for t in totals) / sum(sizes), 1, delta=0.1)
            shutil.rmtree(self.output)

    def test_size_counts_whole_blocks_and_ignores_existing_output(self):
        self.run_main(self.shared / "A Library")
        code, out, _ = self.run_main(self.shared / "A Library", "--size", "--samples")
        self.assertEqual(code, 0)
        # 2 x 200 kB, 1 kB and the .xpj: 2 + 2 + 1 + 1 blocks of 131 kB
        self.assertIn(maschine2mpc.size_row("A", maschine2mpc.Totals(
            1, 1, 4, 438_000, 6 * 131_072)), out)

    def test_one_bad_expansion_does_not_stop_the_rest(self):
        (self.output / "A").mkdir(parents=True)
        code, out, err = self.run_main(self.shared)
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)
        self.assertIn("converted 1 of 2", out)
        self.assertIn("B/B Kit.xpj", self.written())

    def test_errors_continue_but_a_full_disk_ends_the_batch(self):
        for number, attempts in ((errno.EACCES, 2), (errno.ENOSPC, 1)):
            with mock.patch.object(maschine2mpc, "write_files",
                                   side_effect=OSError(number, "x")) as write:
                code, _, err = self.run_main(self.shared, "--force")
            self.assertEqual((code, write.call_count), (1, attempts))
            self.assertIn("STOPPED", err)

    def test_output_inside_an_expansion_is_refused(self):
        self.output = self.shared / "A Library"
        self.assertEqual(self.run_main(self.shared / "A Library")[0], 1)
        self.assertFalse((self.output / "A").exists())

    def test_progress_only_on_a_terminal(self):
        self.assertEqual(self.run_main(self.shared, "--force")[2], "")
        with mock.patch.object(maschine2mpc.time, "monotonic", side_effect=itertools.count(1)):
            err = self.run_main(self.shared, "--force", terminal=True)[2]
        self.assertIn("Reading [", err)
        self.assertIn("Writing [", err)
        self.assertTrue(err.endswith("\r"))


@unittest.skipUnless(FADED_REELS.is_dir(), "Faded Reels is not installed")
class RealKit(unittest.TestCase):
    def test_preview_is_found(self):
        kit = FADED_REELS / "Groups/Kits/NYC Kit.mxgrp"
        self.assertEqual(maschine2mpc.find_preview(kit).read_bytes()[:4], b"OggS")
        self.assertIsNone(maschine2mpc.find_preview(kit.with_name("X.mxgrp")))

    def test_nyc_kit(self):
        group = mxgrp.read_group(FADED_REELS / "Groups/Kits/NYC Kit.mxgrp")
        self.assertEqual((group.name, len(group.sounds), group.warnings), ("NYC Kit", 16, []))
        snare, bass, synth = group.sounds[1], group.sounds[14], group.sounds[15]
        self.assertEqual(snare.zones[0].path, "Samples/Drums/Snare/Snare NYC 1.wav")
        self.assertEqual(round(snare.tune, 1), 10.0)
        self.assertEqual(bass.name, "Bass C NYC")
        self.assertEqual([s.base_key for s in group.sounds], [60] * 15 + [72])
        self.assertFalse(synth.zones)


if __name__ == "__main__":
    unittest.main()
