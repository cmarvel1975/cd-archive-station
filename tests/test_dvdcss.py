import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import dvdcss


class FakeLibrary:
    def __init__(self):
        self.calls = []
        self.dvdcss_open = Mock(return_value=123)
        self.dvdcss_seek = Mock(return_value=0)
        self.dvdcss_read = Mock(side_effect=self._read)
        self.dvdcss_close = Mock()
        self.dvdcss_error = Mock(return_value=b"mock error")

    def _read(self, handle, buf, blocks, flags):
        self.calls.append(("read", blocks, flags))
        import ctypes
        ctypes.memmove(buf, b"X" * (blocks * dvdcss.SECTOR_SIZE), blocks * dvdcss.SECTOR_SIZE)
        return blocks


class DvdCssLoaderTests(unittest.TestCase):
    def test_search_order_and_platform_names(self):
        c = dvdcss.search_candidates("/custom/libdvdcss-2.dll", "C:/app", "C:/app/tools",
                                     "win32", "")
        self.assertEqual(c[:3], [os.path.abspath("/custom/libdvdcss-2.dll"),
                                  os.path.join("C:/app", "libdvdcss-2.dll"),
                                  os.path.join("C:/app/tools", "libdvdcss-2.dll")])
        self.assertEqual(dvdcss.library_names("linux"), ("libdvdcss.so.2",))
        self.assertEqual(dvdcss.library_names("darwin"), ("libdvdcss.2.dylib",))

    def test_macos_search_includes_homebrew_and_usr_local(self):
        c = dvdcss.search_candidates(app_dir="/app", helper_dir="/app/tools", platform="darwin", path="")
        self.assertIn("/opt/homebrew/lib/libdvdcss.2.dylib", c)
        self.assertIn("/usr/local/lib/libdvdcss.2.dylib", c)

    def test_macos_device_resolution_uses_the_raw_parent_disk(self):
        import plistlib
        with patch.object(dvdcss.sys, "platform", "darwin"), \
             patch.object(dvdcss.subprocess, "check_output",
                          return_value=plistlib.dumps({"ParentWholeDisk": "disk3"})):
            self.assertEqual(dvdcss.device_for_source("/Volumes/MOVIE"), "/dev/rdisk3")

    def test_linux_search_order_is_explicit_app_helpers_then_path(self):
        c = dvdcss.search_candidates("/custom/libdvdcss.so.2", "/app", "/helper-tools",
                                     "linux", "/usr/lib")
        self.assertEqual(c[:4], ["/custom/libdvdcss.so.2", "/app/libdvdcss.so.2",
                                 "/helper-tools/libdvdcss.so.2", "/usr/lib/libdvdcss.so.2"])

    def test_missing_library_has_platform_specific_guidance(self):
        with self.assertRaises(dvdcss.LibraryNotFound) as e:
            dvdcss.load_library(platform="win32", app_dir="/missing", helper_dir="/missing/tools",
                                path="", exists=lambda p: False)
        self.assertIn("libdvdcss-2.dll", str(e.exception))
        self.assertIn("beside CD Archive Station", str(e.exception))

    def test_loader_binds_required_symbols(self):
        lib = FakeLibrary()
        loaded, path = dvdcss.load_library("/fake/libdvdcss.so.2", platform="linux",
                                            loader=lambda p: lib, exists=lambda p: True)
        self.assertIs(loaded, lib)
        self.assertEqual(path, os.path.abspath("/fake/libdvdcss.so.2"))
        self.assertEqual(lib.dvdcss_read.restype, __import__("ctypes").c_int)

    def test_linux_loader_cache_soname_is_tried_without_a_filesystem_path(self):
        lib = FakeLibrary()
        loaded, path = dvdcss.load_library(platform="linux", app_dir="/missing",
                                            helper_dir="/missing/tools", path="",
                                            loader=lambda name: lib if name == "libdvdcss.so.2" else (_ for _ in ()).throw(OSError()),
                                            exists=lambda _: False)
        self.assertIs(loaded, lib)
        self.assertEqual(path, "libdvdcss.so.2")

    def test_sector_alignment_is_enforced(self):
        lib = FakeLibrary()
        with dvdcss.DvdCss("/dev/sr0", library=lib) as css:
            with self.assertRaises(ValueError):
                css.read(2049)
            with self.assertRaises(ValueError):
                css.copy_extent(10, 2049, "/tmp/never-created-vob")

    def test_seek_key_and_mpeg_and_decrypt_flags(self):
        lib = FakeLibrary()
        with dvdcss.DvdCss("/dev/sr0", library=lib) as css:
            css.seek(17, key=True, mpeg=True)
            self.assertEqual(lib.dvdcss_seek.call_args.args[2],
                             dvdcss.DVDCSS_SEEK_KEY | dvdcss.DVDCSS_SEEK_MPEG)
            data = css.read(2048, decrypt=True)
            self.assertEqual(data, b"X" * 2048)
            self.assertEqual(lib.calls[-1], ("read", 1, dvdcss.DVDCSS_READ_DECRYPT))
        lib.dvdcss_close.assert_called_once_with(123)

    def test_environment_controls_are_optional_and_validated(self):
        env = {}
        dvdcss.apply_environment("disc", "/tmp/cache", True, env)
        self.assertEqual(env, {"DVDCSS_METHOD": "disc", "DVDCSS_CACHE": "/tmp/cache", "DVDCSS_VERBOSE": "1"})
        with self.assertRaises(ValueError):
            dvdcss.apply_environment("invalid", environ={})


class DvdCssMovieIntegrationTests(unittest.TestCase):
    def test_cli_movie_css_command_persists_runtime_settings(self):
        import json
        import cdarchive
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as temp:
            config_path = str(Path(temp) / "config.json")
            args = SimpleNamespace(enabled=True, library="/opt/libdvdcss.so.2", method="title",
                                   cache="/tmp/css-cache", verbose=True, quiet=False)
            with patch.object(cdarchive, "CONFIG", config_path), \
                 patch.object(cdarchive.hostos, "read_config", return_value={}):
                cdarchive.cmd_movie_css(args)
            saved = json.loads(Path(config_path).read_text(encoding="utf-8"))
            self.assertTrue(saved["movie_css_enabled"])
            self.assertEqual(saved["movie_css_library_path"], "/opt/libdvdcss.so.2")
            self.assertEqual(saved["movie_css_method"], "title")
            self.assertEqual(saved["movie_css_cache"], "/tmp/css-cache")
            self.assertEqual(saved["movie_css_verbose"], 1)

    def test_gui_settings_endpoint_persists_css_toggle_and_library_path(self):
        import station_ui
        config = {}
        with patch.object(station_ui, "cfg", return_value=config), patch.object(station_ui, "save_cfg") as save:
            ok, result = station_ui.movie_op({"op": "save_css_settings", "enabled": True,
                                              "library_path": "/opt/libdvdcss.so.2",
                                              "method": "disc", "cache": "/tmp/dvdcss", "verbose": True})
        self.assertTrue(ok)
        self.assertTrue(result["enabled"])
        self.assertEqual(config["movie_css_library_path"], "/opt/libdvdcss.so.2")
        self.assertEqual(config["movie_css_method"], "disc")
        self.assertEqual(config["movie_css_cache"], "/tmp/dvdcss")
        self.assertEqual(config["movie_css_verbose"], 1)
        save.assert_called_once_with(config)

    def test_css_metadata_and_hashes_are_written_for_access_copy(self):
        import json
        import movies
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            vts = root / "source" / "VIDEO_TS"
            vts.mkdir(parents=True)
            vob = vts / "VTS_01_1.VOB"
            vob.write_bytes(b"R" * 2048)
            (vts / "VIDEO_TS.IFO").write_bytes(b"IFO")
            scan = {"source": str(vts.parent), "kind": "dvd", "label": "TEST_DVD", "whole_disc": False,
                    "items": [{"id": "01", "name": "Title set 1", "files": [str(vob)], "size": 2048}]}
            class CssContext:
                def __init__(self, *args, **kwargs): pass
                def __enter__(self): return self
                def __exit__(self, *args): return False
            def fake_decrypt(css, source, target):
                Path(target).parent.mkdir(parents=True, exist_ok=True)
                Path(target).write_bytes(b"D" * 2048)
                return target
            def fake_encode(ff, inputs, out, *args, **kwargs):
                Path(out).parent.mkdir(parents=True, exist_ok=True)
                Path(out).write_bytes(b"MP4" * 1024)
                return [out]
            with patch.object(movies, "check_not_encrypted", side_effect=movies.Encrypted(movies.CSS_REFUSED)), \
                 patch.object(movies.tools, "ffmpeg", return_value="ffmpeg"), \
                 patch.object(movies, "probe", return_value=60), \
                 patch.object(movies, "encode", side_effect=fake_encode), \
                 patch.object(dvdcss, "load_library", return_value=(FakeLibrary(), "/opt/libdvdcss.so.2")), \
                 patch.object(dvdcss, "device_for_source", return_value="/dev/mock"), \
                 patch.object(dvdcss, "DvdCss", CssContext), \
                 patch.object(dvdcss, "decrypt_file", side_effect=fake_decrypt):
                meta = movies.backup(scan, ["01"], str(root / "library"), "Test DVD",
                                     css_enabled=True, css_library_path="/opt/libdvdcss.so.2",
                                     log=lambda _: None, status=lambda *_: None)
            disc = root / "library" / "Test_DVD" / "Disc_01"
            saved = disc / "original" / "VIDEO_TS" / "VTS_01_1.VOB"
            access = disc / "access_source" / "VIDEO_TS" / "VTS_01_1.VOB"
            self.assertEqual(saved.read_bytes(), b"R" * 2048)
            self.assertEqual(access.read_bytes(), b"D" * 2048)
            self.assertTrue(meta["css_detected"])
            self.assertTrue(meta["css_decryption_used"])
            self.assertEqual(meta["css_library"], "libdvdcss.so.2")
            self.assertEqual(meta["css_input_hashes"][0]["sha256"], movies.sha256(str(access)))
            movie_json = json.loads((disc / "movie.json").read_text(encoding="utf-8"))
            self.assertTrue(movie_json["css_decryption_used"])
            self.assertTrue(any(x["file"].endswith("VTS_01_1.VOB") for x in movie_json["file_hashes"]))
            log = (disc / "Test_DVD_Disc_01.log").read_text(encoding="utf-8")
            self.assertIn("CSS: detected=True, decryption_used=True", log)
            self.assertIn("SHA-256 ", log)
            hashes = (disc / "Test_DVD_Disc_01.hashes.txt").read_text(encoding="utf-8")
            self.assertIn("access_source/VIDEO_TS/VTS_01_1.VOB", hashes)
            self.assertIn("# css_decryption_used: true", hashes)
            self.assertIn("# retry_count:", hashes)

    def test_missing_library_fails_after_preservation_and_keeps_pending_record(self):
        import movies
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            vts = root / "source" / "VIDEO_TS"
            vts.mkdir(parents=True)
            vob = vts / "VTS_01_1.VOB"
            vob.write_bytes(b"R" * 2048)
            scan = {"source": str(vts.parent), "kind": "dvd", "label": "TEST_DVD", "whole_disc": False,
                    "items": [{"id": "01", "name": "Title set 1", "files": [str(vob)], "size": 2048}]}
            with patch.object(movies, "check_not_encrypted", side_effect=movies.Encrypted(movies.CSS_REFUSED)), \
                 patch.object(movies.tools, "ffmpeg", return_value="ffmpeg"), \
                 patch.object(dvdcss, "load_library", side_effect=dvdcss.LibraryNotFound("Place libdvdcss-2.dll beside the app.")):
                with self.assertRaisesRegex(dvdcss.LibraryNotFound, "libdvdcss-2.dll"):
                    movies.backup(scan, ["01"], str(root / "library"), "Test DVD",
                                  css_enabled=True, log=lambda _: None, status=lambda *_: None)
            disc = root / "library" / "Test_DVD" / "Disc_01"
            self.assertEqual((disc / "original" / "VIDEO_TS" / "VTS_01_1.VOB").read_bytes(), b"R" * 2048)
            self.assertTrue((disc / "pending.json").is_file())

    def test_saved_css_original_can_be_retried_after_library_is_supplied(self):
        import movies
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            vts = root / "source" / "VIDEO_TS"
            vts.mkdir(parents=True)
            vob = vts / "VTS_01_1.VOB"
            vob.write_bytes(b"R" * 2048)
            scan = {"source": str(vts.parent), "kind": "dvd", "label": "TEST_DVD", "whole_disc": False,
                    "items": [{"id": "01", "name": "Title set 1", "files": [str(vob)], "size": 2048}]}
            library = root / "library"
            with patch.object(movies, "check_not_encrypted", side_effect=movies.Encrypted(movies.CSS_REFUSED)), \
                 patch.object(movies.tools, "ffmpeg", return_value="ffmpeg"):
                with self.assertRaises(movies.Encrypted):
                    movies.backup(scan, ["01"], str(library), "Test DVD", css_enabled=False,
                                  log=lambda _: None, status=lambda *_: None)
            class CssContext:
                def __init__(self, *args, **kwargs): pass
                def __enter__(self): return self
                def __exit__(self, *args): return False
            def fake_decrypt(css, source, target):
                Path(target).parent.mkdir(parents=True, exist_ok=True)
                Path(target).write_bytes(b"D" * 2048)
                return target
            def fake_encode(ff, inputs, out, *args, **kwargs):
                Path(out).parent.mkdir(parents=True, exist_ok=True)
                Path(out).write_bytes(b"MP4" * 1024)
                return [out]
            with patch.object(movies.tools, "ffmpeg", return_value="ffmpeg"), \
                 patch.object(movies, "probe", return_value=60), \
                 patch.object(movies, "encode", side_effect=fake_encode), \
                 patch.object(dvdcss, "load_library", return_value=(FakeLibrary(), "/opt/libdvdcss.so.2")), \
                 patch.object(dvdcss, "device_for_source", return_value="/dev/mock"), \
                 patch.object(dvdcss, "DvdCss", CssContext), \
                 patch.object(dvdcss, "decrypt_file", side_effect=fake_decrypt):
                meta = movies.retry(str(library), "Test_DVD", 1, css_enabled=True,
                                    css_library_path="/opt/libdvdcss.so.2",
                                    log=lambda _: None, status=lambda *_: None)
            disc = library / "Test_DVD" / "Disc_01"
            self.assertTrue(meta["css_decryption_used"])
            self.assertEqual((disc / "original" / "VIDEO_TS" / "VTS_01_1.VOB").read_bytes(), b"R" * 2048)
            self.assertEqual((disc / "access_source" / "VIDEO_TS" / "VTS_01_1.VOB").read_bytes(), b"D" * 2048)

    def test_css_without_enabled_runtime_keeps_original_and_pending_record(self):
        import movies
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            vts = root / "source" / "VIDEO_TS"
            vts.mkdir(parents=True)
            vob = vts / "VTS_01_1.VOB"
            vob.write_bytes(b"R" * 2048)
            scan = {"source": str(vts.parent), "kind": "dvd", "label": "TEST_DVD", "whole_disc": False,
                    "items": [{"id": "01", "name": "Title set 1", "files": [str(vob)], "size": 2048}]}
            with patch.object(movies, "check_not_encrypted", side_effect=movies.Encrypted(movies.CSS_REFUSED)), \
                 patch.object(movies.tools, "ffmpeg", return_value="ffmpeg"):
                with self.assertRaises(movies.Encrypted):
                    movies.backup(scan, ["01"], str(root / "library"), "Test DVD",
                                  css_enabled=False, log=lambda _: None, status=lambda *_: None)
            disc = root / "library" / "Test_DVD" / "Disc_01"
            self.assertEqual((disc / "original" / "VIDEO_TS" / "VTS_01_1.VOB").read_bytes(), b"R" * 2048)
            self.assertTrue((disc / "pending.json").is_file())


if __name__ == "__main__":
    unittest.main()
