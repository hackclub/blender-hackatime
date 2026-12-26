import hashlib
import json
import pathlib
import sys
import tomllib
import zipfile

dist = pathlib.Path(sys.argv[1])
archive, = dist.glob("blender_hackatime-*.zip")
with zipfile.ZipFile(archive) as built:
    manifest = tomllib.loads(built.read("blender_manifest.toml").decode())
if archive.name != f"blender_hackatime-{manifest['version']}.zip":
    raise SystemExit(f"{archive.name} holds version {manifest['version']}")
latest = {
    "version": manifest["version"],
    "blender_version_min": manifest["blender_version_min"],
    "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
}
(dist / "latest.json").write_text(json.dumps(latest, indent=2) + "\n")
print(json.dumps(latest))
