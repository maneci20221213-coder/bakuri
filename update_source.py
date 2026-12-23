"""Fetch public release assets, then let Velopack verify and apply locally."""

import hashlib
import json
import re
import tempfile
from functools import partial
from pathlib import Path

from update_transport import download_to, validate_url

PACKAGE_ID = "Bakuri.FileConverter"
FEED = "releases.stable.json"
VERSION_PATTERN = re.compile(r"\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)\.\d+)?")


def valid_asset(asset, kind):
    if not isinstance(asset, dict):
        return False
    version = asset.get("Version")
    digest = asset.get("SHA256")
    return (
        asset.get("PackageId") == PACKAGE_ID
        and asset.get("Type") == kind
        and isinstance(version, str)
        and VERSION_PATTERN.fullmatch(version) is not None
        and asset.get("FileName") == f"{PACKAGE_ID}-{version}-stable-{kind.lower()}.nupkg"
        and type(asset.get("Size")) is int
        and 0 < asset["Size"] <= 1024**3
        and isinstance(digest, str)
        and re.fullmatch(r"[0-9A-Fa-f]{64}", digest) is not None
    )


def verify_file(path, size, sha256):
    if path.stat().st_size != size:
        raise ValueError("Incomplete update package")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest.lower() != sha256.lower():
        raise ValueError("Update checksum mismatch")


class PublicReleaseManager:
    def __init__(self, repository, sdk_factory=None, downloader=None, *, standard_https=False):
        self.repository = repository.rstrip("/")
        validate_url(self.repository)
        self.factory = sdk_factory
        self.fetch = downloader or partial(download_to, standard_https=standard_https)
        self.fetch_feed = downloader or partial(
            download_to, timeout=18, standard_https=standard_https
        )
        self.folder = tempfile.TemporaryDirectory(prefix="BakuriUpdate-")
        self.cache = Path(self.folder.name)
        self.manager = None
        self.feed = None

    def check_for_updates(self):
        feed = self.cache / FEED
        self.fetch_feed(f"{self.repository}/releases/latest/download/{FEED}", feed, 2 * 1024 * 1024)
        self.feed = json.loads(feed.read_text(encoding="utf-8-sig"))
        assets = self.feed.get("Assets", [])
        if not isinstance(assets, list) or not assets:
            raise ValueError("Missing stable release assets")
        if not all(valid_asset(asset, "Full") for asset in assets):
            raise ValueError("Invalid stable update asset")
        if self.factory is None:
            import velopack

            self.factory = velopack.UpdateManager
        self.manager = self.factory(str(self.cache))
        return self.manager.check_for_updates()

    def _fetch_package(self, version, filename, size, digest):
        url = f"{self.repository}/releases/download/v{version}/{filename}"
        target = self.cache / filename
        partial = target.with_suffix(".partial")
        try:
            self.fetch(url, partial, size)
            verify_file(partial, size, digest)
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)

    def _download_delta(self, target):
        delta = self.feed.get("BakuriDelta")
        if not valid_asset(delta, "Delta"):
            return False
        current = self.manager.get_current_version()
        if (
            delta["Version"] != str(target.Version)
            or delta.get("BaseVersion") != current
            or delta["Size"] >= target.Size
        ):
            return False

        # The public feed stays compatible with earlier clients that only accept full assets.
        feed_path = self.cache / FEED
        enriched_assets = [*self.feed["Assets"], delta]
        feed_path.write_text(json.dumps({"Assets": enriched_assets}), encoding="utf-8")
        try:
            info = self.manager.check_for_updates()
            if (
                not info
                or not info.BaseRelease
                or str(info.BaseRelease.Version) != current
                or [asset.FileName for asset in info.DeltasToTarget] != [delta["FileName"]]
            ):
                return False
            self._fetch_package(delta["Version"], delta["FileName"], delta["Size"], delta["SHA256"])
            self.manager.download_updates(info)
            return True
        except (OSError, ValueError, RuntimeError):
            # The SDK may try the full package locally after a failed patch. This
            # cache only has the delta, so fetch the verified full package below.
            return False
        finally:
            feed_path.write_text(json.dumps(self.feed), encoding="utf-8")
            (self.cache / delta["FileName"]).unlink(missing_ok=True)

    def download_updates(self, info):
        target = info.TargetFullRelease
        if self._download_delta(target):
            return
        self._fetch_package(str(target.Version), target.FileName, target.Size, target.SHA256)
        self.manager.download_updates(info)

    def apply_updates_and_restart(self, info):
        return self.manager.apply_updates_and_restart(info)
