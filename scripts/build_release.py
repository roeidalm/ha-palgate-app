"""Build a deterministic archive from an explicit public-file allowlist."""

import json
import re
import zipfile
from pathlib import Path

COMPONENT = "custom_components/palgate_app"
RELEASE_FILES = (
    "README.md",
    "LICENSE",
    "SECURITY.md",
    "hacs.json",
    *(
        f"{COMPONENT}/{name}"
        for name in (
            "__init__.py",
            "binary_sensor.py",
            "button.py",
            "client.py",
            "config_flow.py",
            "const.py",
            "coordinator.py",
            "cover.py",
            "diagnostics.py",
            "entity.py",
            "frontend.py",
            "protocol.py",
            "sensor.py",
            "manifest.json",
            "strings.json",
            "services.yaml",
            "translations/en.json",
            "translations/he.json",
            "brand/icon.png",
            "brand/icon@2x.png",
            "static/notifications.mjs",
        )
    ),
    "scripts/export_macos_session.py",
    "scripts/export_android_session.py",
)


def build_release(root: Path) -> Path:
    """Reject missing files and symlinks; never discover additional files."""
    root = root.resolve()
    files = {}
    for name in sorted(RELEASE_FILES):
        path = root
        for part in Path(name).parts:
            path /= part
            if path.is_symlink():
                raise ValueError(f"Release file must not use symlinks: {name}")
        if not path.is_file():
            raise ValueError(f"Missing release file: {name}")
        files[name] = path.read_bytes()
    version = json.loads(files[f"{COMPONENT}/manifest.json"])["version"]
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Invalid release version")
    output = root / "dist" / f"palgate_app-{version}.zip"
    output.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data)
    return output


def main() -> None:
    output = build_release(Path(__file__).resolve().parents[1])
    print(f"Built {output.name} ({len(RELEASE_FILES)} public files)")


if __name__ == "__main__":
    main()
