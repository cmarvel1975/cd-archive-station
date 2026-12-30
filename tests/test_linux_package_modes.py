"""Debian package tar members must have portable Unix permission bits."""
import importlib.util
import io
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_linux", ROOT / "tools" / "build_linux.py")
build_linux = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_linux)


def test_debian_data_tar_has_executable_launcher_and_safe_file_modes(tmp_path):
    tree = tmp_path / "tree"
    (tree / "usr" / "bin").mkdir(parents=True)
    (tree / "usr" / "share" / "applications").mkdir(parents=True)
    (tree / "usr" / "bin" / build_linux.NAME).write_text("#!/bin/sh\nexit 0\n")
    (tree / "usr" / "share" / "applications" / (build_linux.NAME + ".desktop")).write_text("[Desktop Entry]\n")
    archive = build_linux._tar(
        str(tree),
        ["", "usr", "usr/bin", "usr/bin/" + build_linux.NAME,
         "usr/share", "usr/share/applications",
         "usr/share/applications/" + build_linux.NAME + ".desktop"],
        "data.tar.gz",
    )
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as package:
        modes = {member.name.removeprefix("./"): member.mode for member in package.getmembers()}
    assert modes["usr/bin/" + build_linux.NAME] == 0o755
    assert modes["usr/share/applications/" + build_linux.NAME + ".desktop"] == 0o644
    assert modes["usr/bin"] == 0o755
    assert modes["usr/share/applications"] == 0o755
