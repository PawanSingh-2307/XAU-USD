"""Verify shipped files in a fresh extraction using only the Python standard library.

The outer ZIP checksum must first be compared with an independently trusted value.
A manifest is an inventory, not a digital signature.
"""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re


def verify(root):
    root = root.resolve(strict=True)
    manifest = json.loads((root / "RELEASE-MANIFEST.json").read_bytes())
    files = manifest["files"]
    if manifest["schema"] != 1 or not isinstance(files, dict) or not files:
        raise ValueError("Unsupported or empty release manifest")
    for name, expected in files.items():
        relative = PurePosixPath(name)
        if (not relative.parts or relative.is_absolute() or ".." in relative.parts
                or str(relative) != name or "\\" in name or ":" in name
                or not re.fullmatch(r"[0-9a-f]{64}", expected)):
            raise ValueError("Invalid release manifest entry")
        path = (root / relative).resolve(strict=True)
        if not path.is_relative_to(root) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Release mismatch: {name}")
    return len(files)


if __name__ == "__main__":
    print(f"Verified {verify(Path(__file__).resolve().parents[1])} shipped files.")
