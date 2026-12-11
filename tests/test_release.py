"""The archive must be reproducible and exclude arbitrary private files."""

import json
import runpy
import zipfile
from pathlib import Path

import pytest

from custom_components.palgate_app.const import VERSION
from scripts import build_release as release


@pytest.fixture
def project(tmp_path):
    for name in release.RELEASE_FILES:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("public fixture")
    (tmp_path / release.COMPONENT / "manifest.json").write_text(json.dumps({"version": "0.1.5"}))
    return tmp_path


def test_archive_uses_only_allowlisted_bytes_and_stable_metadata(project):
    (project / release.COMPONENT / "private-session.json").write_text("private fixture")
    output = release.build_release(project)
    expected = output.read_bytes()
    with zipfile.ZipFile(output) as archive:
        assert archive.namelist() == sorted(release.RELEASE_FILES)
        for item in archive.infolist():
            assert item.date_time == (1980, 1, 1, 0, 0, 0)
            assert item.external_attr >> 16 == 0o100644
            assert archive.read(item) == (project / item.filename).read_bytes()
    assert release.build_release(project).read_bytes() == expected


def test_missing_file_blocks_release(project):
    (project / "README.md").unlink()
    with pytest.raises(ValueError, match="Missing release file"):
        release.build_release(project)


@pytest.mark.parametrize("directory", [False, True])
def test_symlink_blocks_release(project, tmp_path, directory):
    path = project / release.COMPONENT / "brand" if directory else project / "README.md"
    target = tmp_path / "moved"
    path.rename(target)
    path.symlink_to(target, target_is_directory=directory)
    with pytest.raises(ValueError, match="symlinks"):
        release.build_release(project)


@pytest.mark.parametrize("version", ["../unsafe", "1.0", False])
def test_invalid_version_cannot_choose_output_path(project, version):
    (project / release.COMPONENT / "manifest.json").write_text(json.dumps({"version": version}))
    with pytest.raises(ValueError, match="Invalid release version"):
        release.build_release(project)
    assert not (project / "dist").exists()


def test_cli_builds_same_archive_without_printing_home_directory(project, monkeypatch, capsys):
    monkeypatch.setattr(release, "__file__", str(project / "scripts/build_release.py"))
    release.main()
    assert str(project) not in capsys.readouterr().out
    assert (project / "dist/palgate_app-0.1.5.zip").exists()


def test_real_cli_entrypoint(monkeypatch):
    monkeypatch.setattr(Path, "write_bytes", lambda *args: None)
    # The real builder is safe: it reads only public allowlisted project files.
    runpy.run_path(str(release.__file__), run_name="__main__")


def test_frontend_cache_version_matches_manifest():
    root = Path(release.__file__).resolve().parents[1]
    manifest = json.loads((root / release.COMPONENT / "manifest.json").read_text())
    assert VERSION == manifest["version"]
