#!/usr/bin/env python3
"""Lav en nøgle uden for projektet, eller underskriv den færdige kildepakke."""
import argparse
import hashlib
import os
import re
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("handling", choices=("ny", "signer"))
    parser.add_argument("noegle", type=Path, help="Sti til den private nøgle uden for projektet")
    parser.add_argument("pakke", type=Path, nargs="?", help="ai-cli-hub-vX.Y.Z[-beta.N].tar.gz")
    parser.add_argument("--offentlig", help="Tjek mod den offentlige nøgle fra udgivelsen")
    args = parser.parse_args()
    path = args.noegle.resolve()
    if any(path.is_relative_to(folder) for folder in (Path(__file__).resolve().parents[1], Path.cwd().resolve())):
        parser.error("Læg den private nøgle uden for projektet og arbejdsmappen")
    if args.handling == "ny":
        if args.pakke or args.noegle.is_symlink():
            parser.error("Giv kun stien til en ny nøglefil")
        key = Ed25519PrivateKey.generate()
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as file:
            file.write(key.private_bytes_raw())
        print(key.public_key().public_bytes_raw().hex())
        return

    package = args.pakke
    if not package or not re.fullmatch(r"ai-cli-hub-v\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)\.?\d+)?\.tar\.gz", package.name):
        parser.error("Angiv kildepakken med det fulde versionsmærke i navnet")
    if path.is_relative_to(package.resolve().parent) or not path.is_file() or path.stat().st_mode & 0o077 or path.stat().st_nlink != 1:
        parser.error("Kun ejeren må kunne læse nøglen. Læg den uden for mappen med pakken")
    key = Ed25519PrivateKey.from_private_bytes(path.read_bytes())
    if args.offentlig is not None and key.public_key().public_bytes_raw().hex() != args.offentlig:
        parser.error("Den private nøgle passer ikke til udgivelsens offentlige nøgle")
    with package.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    checksum = f"{digest}  {package.name}\n".encode()
    for suffix, data in [(".sha256", checksum), (".sha256.sig", key.sign(checksum))]:
        with package.with_name(package.name + suffix).open("xb") as file:
            file.write(data)


if __name__ == "__main__":
    main()
