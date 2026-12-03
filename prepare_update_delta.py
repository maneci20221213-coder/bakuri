"""Build a verified patch against the previous public stable release."""

import hashlib
import json
from pathlib import Path
import re
from shutil import copyfileobj
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from update_source import FEED, PACKAGE_ID, valid_asset, verify_file
from update_transport import download_to
from version import VERSION


def delta_base_input(base, destination):
    """Old Windows zstd cannot patch a file at a non-ASCII path."""
    with ZipFile(base) as source:
        entries = source.infolist()
        omitted = {
            entry.filename
            for entry in entries
            if entry.filename.startswith("lib/") and not entry.filename.isascii()
        }
        if not omitted:
            return base
        # Velopack includes these files in full in the patch. The installed
        # baseline, package identity and all published full packages stay intact.
        with ZipFile(destination, "w") as sanitized:
            for entry in entries:
                if entry.filename not in omitted:
                    with source.open(entry) as original, sanitized.open(entry, "w") as output:
                        copyfileobj(original, output)
        return destination


def prepare_delta(repository, releases, baseline, vpk):
    if "-" in VERSION:
        return
    baseline.mkdir(parents=True, exist_ok=True)
    feed_path = releases / FEED
    feed = json.loads(feed_path.read_text(encoding="utf-8-sig"))
    previous_feed = baseline / FEED
    download_to(f"{repository}/releases/latest/download/{FEED}", previous_feed, 2 * 1024**2)
    candidates = json.loads(previous_feed.read_text(encoding="utf-8-sig"))["Assets"]
    target_version = tuple(map(int, VERSION.split(".")))
    full_assets = [
        asset
        for asset in candidates
        if valid_asset(asset, "Full") and re.fullmatch(r"\d+\.\d+\.\d+", asset["Version"])
    ]
    previous = max(full_assets, key=lambda asset: tuple(map(int, asset["Version"].split("."))))
    base_version = previous["Version"]
    if tuple(map(int, base_version.split("."))) >= target_version:
        raise ValueError("The release must be newer than the public stable release")
    base = baseline / previous["FileName"]
    download_to(
        f"{repository}/releases/download/v{base_version}/{base.name}",
        base,
        previous["Size"],
    )
    verify_file(base, previous["Size"], previous["SHA256"])

    target = releases / f"{PACKAGE_ID}-{VERSION}-stable-full.nupkg"
    delta = releases / f"{PACKAGE_ID}-{VERSION}-stable-delta.nupkg"
    delta.unlink(missing_ok=True)
    with TemporaryDirectory(prefix="delta-input-", dir=baseline) as folder:
        delta_input = delta_base_input(base, Path(folder) / base.name)
        subprocess.run(
            [
                str(vpk),
                "delta",
                "generate",
                "--base",
                str(delta_input),
                "--new",
                str(target),
                "--output",
                str(delta),
            ],
            check=True,
        )
    size = delta.stat().st_size
    if size >= target.stat().st_size:
        print("The generated patch is larger than the full package. Publishing the full package.")
        delta.unlink()
        return
    with delta.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    feed["BakuriDelta"] = {
        "PackageId": PACKAGE_ID,
        "Type": "Delta",
        "Version": VERSION,
        "BaseVersion": base_version,
        "FileName": delta.name,
        "Size": size,
        "SHA256": digest,
        "SHA1": "",
        "NotesMarkdown": "",
        "NotesHTML": "",
    }
    feed_path.write_text(json.dumps(feed, ensure_ascii=False), encoding="utf-8")
    print(f"Delta {base_version} -> {VERSION}: {size:,} of {target.stat().st_size:,} bytes")


if __name__ == "__main__":
    prepare_delta(sys.argv[1], *(Path(path).resolve() for path in sys.argv[2:]))
