"""Build a distributable archive from an explicit allowlist; exclude all secrets."""

import json
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
component = root / "custom_components/palgate_app"
version = json.loads((component / "manifest.json").read_text())["version"]
files = [root / name for name in ("README.md", "LICENSE", "hacs.json")]
files.extend(p for p in component.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
files.append(root / "scripts/export_macos_session.py")
files.append(root / "scripts/export_android_session.py")
output = root / "dist" / f"palgate_app-{version}.zip"
output.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
    for file in sorted(files):
        archive.write(file, file.relative_to(root))
print(f"Built {output} ({len(files)} files)")
