"""Other programs' disc images become the library's own redump-style BIN/CUE: one BIN per track, the audio
track starting with its INDEX 00 pregap, the 150-sector lead-in left out. Every format must give the same
bytes as redump.org's tracks, so redump.org can prove the copy."""
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import imageconv  # noqa: E402
import rawgen  # noqa: E402
from fakeimages import RAW, FakeDisc  # noqa: E402

CUE_2T = ('FILE "G (Track 1).bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
          'FILE "G (Track 2).bin" BINARY\n  TRACK 02 AUDIO\n    INDEX 00 00:00:00\n    INDEX 01 00:02:00\n')


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.tmp.name, "src")
        self.out = os.path.join(self.tmp.name, "out")
        os.makedirs(self.src)
        os.makedirs(self.out)
        self.disc = FakeDisc()

    def tearDown(self):
        self.tmp.cleanup()

    def convert(self, path):
        lay = imageconv.open_image(path)
        return lay, imageconv.write_bincue(lay, self.out, "G")

    def assert_redump(self, res, disc=None):
        disc = disc or self.disc
        self.assertEqual(len(res["bins"]), len(disc.redump))
        for name, want in zip(res["bins"], disc.redump):
            got = open(os.path.join(self.out, name), "rb").read()
            self.assertEqual(len(got), len(want), name)
            self.assertTrue(got == want, f"{name} differs from the redump track")


class FormatTests(_Base):
    def test_cue_with_one_bin_for_all_tracks_is_split_per_track(self):
        lay, res = self.convert(self.disc.write_cue_single(self.src))
        self.assert_redump(res)
        self.assertEqual(open(os.path.join(self.out, res["cue"])).read(), CUE_2T)
        self.assertEqual(lay.format, "CUE/BIN")

    def test_cue_with_wav_audio_tracks(self):
        open(os.path.join(self.src, "data.bin"), "wb").write(self.disc.t1)
        pcm = self.disc.audio
        wav = (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 2, 44100, 176400, 4, 16)
               + b"LIST" + struct.pack("<I", 4) + b"INFO" + b"data" + struct.pack("<I", len(pcm)) + pcm)
        open(os.path.join(self.src, "Track02.wav"), "wb").write(wav)
        cue = os.path.join(self.src, "game.cue")
        open(cue, "w").write('FILE "data.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
                             'FILE "Track02.wav" WAVE\n  TRACK 02 AUDIO\n    PREGAP 00:02:00\n    INDEX 01 00:00:00\n')
        _, res = self.convert(cue)
        self.assert_redump(res)
        self.assertEqual(open(os.path.join(self.out, res["cue"])).read(), CUE_2T)

    def test_redump_style_cue_stays_the_same(self):
        _, res = self.convert(self.disc.write_cue_split(self.src))
        self.assert_redump(res)

    def test_clonecd_ccd_img_sub(self):
        lay, res = self.convert(self.disc.write_ccd(self.src))
        self.assert_redump(res)
        self.assertEqual(lay.format, "CloneCD (CCD/IMG)")
        self.assertIn(os.path.join(self.src, "game.sub"), lay.files)

    def test_picking_the_img_finds_its_ccd(self):
        self.disc.write_ccd(self.src)
        lay = imageconv.open_image(os.path.join(self.src, "game.img"))
        self.assertEqual(lay.format, "CloneCD (CCD/IMG)")
        self.assertEqual([t.mode for t in lay.tracks], ["MODE1/2352", "AUDIO"])

    def test_alcohol_mds_mdf_pregap_not_stored(self):
        lay, res = self.convert(self.disc.write_mds(self.src))
        self.assert_redump(res)
        self.assertEqual(lay.format, "Alcohol 120% (MDS/MDF)")

    def test_alcohol_with_subchannel_in_the_mdf(self):
        _, res = self.convert(self.disc.write_mds(self.src, with_sub=True))
        self.assert_redump(res)

    def test_picking_the_mdf_finds_its_mds(self):
        self.disc.write_mds(self.src)
        lay = imageconv.open_image(os.path.join(self.src, "game.mdf"))
        self.assertEqual(len(lay.tracks), 2)

    def test_nero_nrg_new_format(self):
        lay, res = self.convert(self.disc.write_nrg(self.src))
        self.assert_redump(res)
        self.assertEqual(lay.format, "Nero (NRG)")

    def test_nero_nrg_old_format(self):
        _, res = self.convert(self.disc.write_nrg(self.src, old=True))
        self.assert_redump(res)

    def test_nero_with_2048_byte_data_sectors_is_rebuilt_raw(self):
        _, res = self.convert(self.disc.write_nrg(self.src, cooked=True))
        self.assert_redump(res)

    def test_ecm(self):
        lay, res = self.convert(self.disc.write_ecm(self.src))
        self.assertEqual(lay.format, "ECM")
        self.assert_redump(res)

    def test_iso_becomes_a_raw_mode1_track(self):
        d = FakeDisc(with_audio=False)
        lay, res = self.convert(d.write_iso(self.src))
        self.assert_redump(res, d)
        self.assertEqual(res["bins"], ["G.bin"])
        self.assertEqual(lay.tracks[0].mode, "MODE1/2352")

    def test_bin_without_a_cue(self):
        d = FakeDisc(with_audio=False)
        _, res = self.convert(d.write_bare_bin(self.src))
        self.assert_redump(res, d)
        self.assertEqual(open(os.path.join(self.out, res["cue"])).read(),
                         'FILE "G.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')

    def test_bin_with_a_cue_next_to_it_uses_the_cue(self):
        self.disc.write_cue_single(self.src)
        lay = imageconv.open_image(os.path.join(self.src, "game.bin"))
        self.assertEqual(len(lay.tracks), 2)

    def test_iso_sized_bin_is_read_as_iso(self):
        d = FakeDisc(with_audio=False)
        p = os.path.join(self.src, "game.bin")
        open(p, "wb").write(d.user)
        _, res = self.convert(p)
        self.assert_redump(res, d)


@unittest.skipUnless(__import__("shutil").which("chdman"), "chdman (mame-tools) not installed")
class ChdTests(_Base):
    def test_chd_made_by_chdman(self):
        import subprocess
        cue = self.disc.write_cue_split(self.src)
        chd = os.path.join(self.src, "game.chd")
        subprocess.run(["chdman", "createcd", "-i", cue, "-o", chd], check=True, capture_output=True)
        lay, res = self.convert(chd)
        self.assertEqual(lay.format, "MAME CHD")
        self.assert_redump(res)


class GuardTests(_Base):
    def test_missing_mdf_is_named(self):
        self.disc.write_mds(self.src)
        os.remove(os.path.join(self.src, "game.mdf"))
        with self.assertRaisesRegex(ValueError, "game.mdf"):
            imageconv.open_image(os.path.join(self.src, "game.mds"))

    def test_short_download_is_reported(self):
        p = self.disc.write_cue_single(self.src)
        b = os.path.join(self.src, "game.bin")
        os.truncate(b, os.path.getsize(b) - RAW * 10 - 1000)   # a download cut off mid-sector
        with self.assertRaisesRegex(ValueError, "shorter"):
            imageconv.open_image(p)

    def test_unknown_file_is_refused_plainly(self):
        p = os.path.join(self.src, "notes.txt")
        open(p, "w").write("hi")
        with self.assertRaisesRegex(ValueError, "isn't a disc image"):
            imageconv.open_image(p)

    def test_damaged_ecm_is_refused(self):
        p = self.disc.write_ecm(self.src)
        b = bytearray(open(p, "rb").read())
        b[-1] ^= 0xFF
        open(p, "wb").write(b)
        with self.assertRaisesRegex(ValueError, "damaged"):
            imageconv.write_bincue(imageconv.open_image(p), self.out, "G")

    def test_progress_reaches_the_end(self):
        seen = []
        lay = imageconv.open_image(self.disc.write_ccd(self.src))
        imageconv.write_bincue(lay, self.out, "G", progress=lambda a, b: seen.append((a, b)))
        self.assertEqual(seen[-1][0], seen[-1][1])
        self.assertEqual(seen[-1][1], sum(len(t) for t in self.disc.redump) // RAW)


class SectorMathTests(unittest.TestCase):
    def test_edc_of_matches_the_slow_reference(self):
        data = os.urandom(RAW * 5 + 77)
        self.assertEqual(rawgen.edc_of(data), rawgen._edc_ref(data))

    def test_mode2_form1_matches_a_reference_sector(self):
        sub = bytes([0, 0, 8, 0] * 2)
        user = os.urandom(2048)
        got = rawgen.mode2_sectors([sub[:4] + user], 1)
        s = bytearray(rawgen.SYNC + bytes(4) + sub + user + bytes(280))
        s[0x818:0x81C] = rawgen._edc_ref(s[0x10:0x818]).to_bytes(4, "little")
        s[0x81C:0x8C8] = rawgen._ecc_block_ref(s[0xC:], 86, 24, 2, 86)
        s[0x8C8:0x930] = rawgen._ecc_block_ref(s[0xC:], 52, 43, 86, 88)
        self.assertEqual(got, bytes(s[0x10:]))

    def test_mode2_form2_edc(self):
        sub = bytes([0, 0, 0x28, 0])
        user = os.urandom(2324)
        got = rawgen.mode2_sectors([sub + user], 2)
        self.assertEqual(got[-4:], rawgen._edc_ref(sub * 2 + user).to_bytes(4, "little"))

    def test_mode1_with_given_headers(self):
        user = os.urandom(2048 * 3)
        hdrs = [rawgen.header(500 + i) for i in range(3)]
        self.assertEqual(rawgen.sectors(0, user, headers=hdrs), rawgen.sectors(500, user))


if __name__ == "__main__":
    unittest.main()
