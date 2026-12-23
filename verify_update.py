"""CI-only: real Windows download transport and installed Velopack SDK check/download."""

import json, shutil, subprocess, sys, tempfile, xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile
import velopack
from update_transport import download_to
from update_source import FEED, PACKAGE_ID, PublicReleaseManager
from version import VERSION


def verify(root, releases):
    with tempfile.TemporaryDirectory(prefix="BakuriUpdateTest-") as folder:
        folder = Path(folder)
        public_feed = folder / "public.json"
        download_to(
            "https://github.com/maneci20221213-coder/bakuri/releases/latest/download/releases.stable.json",
            public_feed,
            2 * 1024 * 1024,
        )
        assert json.loads(public_feed.read_text(encoding="utf-8-sig"))["Assets"]
        print("Windows Internet HTTPS download verification passed.")
        # Reproduce the reported WinINet reset and require the independent HTTPS
        # implementation to retrieve the real feed with normal certificate checks.
        from unittest.mock import patch

        reset = OSError("simulated WinINet connection reset")
        reset.winerror = 12031
        with patch("update_transport._windows_download", side_effect=reset):
            download_to(
                "https://github.com/maneci20221213-coder/bakuri/releases/latest/download/releases.stable.json",
                public_feed,
                2 * 1024 * 1024,
            )
        assert json.loads(public_feed.read_text(encoding="utf-8-sig"))["Assets"]
        print("Windows 12031 recovery through independent HTTPS verification passed.")
        manifest = root / "current" / "sq.version"
        tree = ET.parse(manifest)
        node = next(x for x in tree.iter() if x.tag.rsplit("}", 1)[-1] == "version")
        # Exercise the exact parser shipped in 0.15.0, not just its replacement.
        legacy_source = subprocess.check_output(
            ["git", "show", "dbc2eaada3b62c813095645289e934a3f79bde47:update_source.py"],
            text=True,
            encoding="utf-8",
        )
        namespace = {"__name__": "bakuri_legacy_update_verification"}
        exec(compile(legacy_source, "released-0.15.0/update_source.py", "exec"), namespace)
        for baseline in ("0.15.0", "1.0.0-beta.1", "1.0.2", "1.0.4", "1.0.6", "1.0.11", "1.0.12"):
            node.text = baseline
            older = folder / "older.version"
            tree.write(older, encoding="utf-8", xml_declaration=True)
            locator = velopack.VelopackLocatorConfig(
                root, root / "Update.exe", root / "packages", older, root / "current", False
            )

            def factory(source):
                return velopack.UpdateManager(source, locator=locator)

            def copy_asset(url, target, limit):
                name = url.rsplit("/", 1)[-1]
                source = releases / name
                assert source.stat().st_size <= limit
                shutil.copyfile(source, target)

            for label, manager_type in [
                ("released-0.15.0", namespace["PublicReleaseManager"]),
                ("current", PublicReleaseManager),
            ]:
                manager = manager_type(
                    "https://github.com/maneci20221213-coder/bakuri",
                    sdk_factory=factory,
                    downloader=copy_asset,
                )
                try:
                    info = manager.check_for_updates()
                    assert info and str(info.TargetFullRelease.Version) == VERSION
                    package = root / "packages" / info.TargetFullRelease.FileName
                    package.unlink(missing_ok=True)
                    manager.download_updates(info)
                    assert (
                        package.is_file() and package.stat().st_size == info.TargetFullRelease.Size
                    )
                    print(
                        f"Installed SDK update verification passed: baseline={baseline}, client={label}, target={VERSION}"
                    )
                finally:
                    manager.folder.cleanup()
        delta = json.loads((releases / FEED).read_text(encoding="utf-8-sig")).get("BakuriDelta")
        if delta:
            verify_delta(root, releases, folder, tree, node, delta)


def verify_delta(root, releases, folder, tree, node, delta):
    base_version = delta["BaseVersion"]
    node.text = base_version
    manifest = folder / "delta-base.version"
    tree.write(manifest, encoding="utf-8", xml_declaration=True)
    packages = folder / "delta-packages"
    packages.mkdir()
    basename = f"{PACKAGE_ID}-{base_version}-stable-full.nupkg"
    shutil.copyfile(Path(".release-venv/update-baseline") / basename, packages / basename)
    locator = velopack.VelopackLocatorConfig(
        root, root / "Update.exe", packages, manifest, root / "current", False
    )
    downloaded = []

    def fetch(url, target, limit):
        name = url.rsplit("/", 1)[-1]
        source = releases / name
        assert source.stat().st_size <= limit
        downloaded.append(name)
        shutil.copyfile(source, target)

    manager = PublicReleaseManager(
        "https://github.com/maneci20221213-coder/bakuri",
        sdk_factory=lambda source: velopack.UpdateManager(source, locator=locator),
        downloader=fetch,
    )
    try:
        update = manager.check_for_updates()
        assert update and str(update.TargetFullRelease.Version) == VERSION
        manager.download_updates(update)
        package_name = update.TargetFullRelease.FileName
        assert downloaded == [FEED, delta["FileName"]], downloaded
        with (
            ZipFile(packages / package_name) as built,
            ZipFile(releases / package_name) as expected,
        ):
            assert built.testzip() is None
            expected_files = {
                entry.filename: entry.CRC for entry in expected.infolist() if not entry.is_dir()
            }
            rebuilt_files = {
                entry.filename: entry.CRC for entry in built.infolist() if not entry.is_dir()
            }
            assert rebuilt_files == expected_files, {
                name
                for name in rebuilt_files.keys() | expected_files.keys()
                if rebuilt_files.get(name) != expected_files.get(name)
            }
        print(
            f"Windows SDK successfully rebuilt {base_version} -> {VERSION} by downloading only {delta['Size']:,} bytes."
        )
    finally:
        manager.folder.cleanup()


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
