#!/usr/bin/env python3
"""Writes latest.json, the file installed desktop apps read to find a new version.

Fails if a package is missing on the release, so an app is never sent to something that is not there.
"""
import argparse
import base64
import json
from datetime import datetime, timezone
from pathlib import Path

PACKAGES = {
    "darwin-aarch64": "arm64-mac.app.tar.gz",
    "darwin-x86_64": "intel-mac.app.tar.gz",
    "windows-x86_64": "win-setup.exe",
}


def build(repo: str, tag: str, signatures: Path, assets: dict) -> dict:
    full = tag.removeprefix("v")
    version = full.split("-")[0]  # The app only knows itself as X.Y.Z
    sizes = {a["name"]: a["size"] for a in assets["assets"]}
    platforms = {}
    for platform, ending in PACKAGES.items():
        name = f"AI.CLI.Hub-{full}-{ending}"
        if not sizes.get(name):
            raise SystemExit(f"{name} is not on the release {tag}")
        file = signatures / f"{name}.sig"
        if not file.is_file():
            raise SystemExit(f"{file.name} is missing")
        signature = file.read_text().strip()
        # Apps refuse a package that is not signed for exactly this version, so find out now and not at the users.
        if f"version:{version}" not in base64.b64decode(signature).decode().replace("\n", "\t").split("\t"):
            raise SystemExit(f"{file.name} is not signed for version {version}")
        platforms[platform] = {
            "signature": signature,
            "url": f"https://github.com/{repo}/releases/download/{tag}/{name}",
        }
    return {
        "version": version,
        "notes": f"https://github.com/{repo}/releases/tag/{tag}",
        "pub_date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "platforms": platforms,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True)
    p.add_argument("--tag", required=True)
    p.add_argument("--signatures", type=Path, required=True)
    p.add_argument("--assets", type=Path, required=True, help="output of: gh release view TAG --json assets")
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    a.out.write_text(json.dumps(build(a.repo, a.tag, a.signatures, json.loads(a.assets.read_text())), indent=2) + "\n")
