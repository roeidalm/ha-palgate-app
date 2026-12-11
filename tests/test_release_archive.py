"""Build the existing public distribution without accessing an app account."""

import json
import runpy
import zipfile
from pathlib import Path

from custom_components.palgate_app.const import VERSION


def test_release_archive_contains_matching_version_and_public_component():
    root = Path(__file__).resolve().parents[1]
    runpy.run_path(str(root / "scripts/build_release.py"), run_name="__main__")
    with zipfile.ZipFile(root / "dist" / f"palgate_app-{VERSION}.zip") as archive:
        names = archive.namelist()
        assert "LICENSE" in names
        assert "custom_components/palgate_app/static/notifications.mjs" in names
        assert not any(".private" in Path(name).parts for name in names)
        manifest = json.loads(archive.read("custom_components/palgate_app/manifest.json"))
        assert manifest["version"] == VERSION
