import hashlib, json, types, unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from zipfile import ZipFile
from prepare_update_delta import delta_base_input
from update_source import PublicReleaseManager
from update_transport import validate_url


class DeltaInputTests(unittest.TestCase):
    def test_non_ascii_package_files_are_sent_whole_and_the_original_is_preserved(self):
        with TemporaryDirectory() as folder:
            source, staged = (Path(folder) / f"{name}.nupkg" for name in ("base", "staged"))
            unicode_stub = "lib/app/바꾸리_ExecutionStub.exe"
            files = {
                "Bakuri.nuspec": b"manifest",
                "lib/app/Bakuri.exe": b"app",
                unicode_stub: b"stub",
            }
            with ZipFile(source, "w") as archive:
                for name, payload in files.items():
                    archive.writestr(name, payload)
            before = source.read_bytes()
            self.assertEqual(delta_base_input(source, staged), staged)
            with ZipFile(staged) as archive:
                self.assertEqual(
                    {name: archive.read(name) for name in archive.namelist()},
                    {name: data for name, data in files.items() if name != unicode_stub},
                )
            self.assertEqual(source.read_bytes(), before)


class PublicSourceTests(unittest.TestCase):
    def setUp(self):
        self.payload = b"verified test package"
        self.calls = []
        self.asset = dict(
            PackageId="Bakuri.FileConverter",
            Version="0.14.8",
            Type="Full",
            FileName="Bakuri.FileConverter-0.14.8-stable-full.nupkg",
            Size=len(self.payload),
            SHA256=hashlib.sha256(self.payload).hexdigest(),
        )
        self.info = types.SimpleNamespace(TargetFullRelease=types.SimpleNamespace(**self.asset))
        self.sdk = Mock()
        self.sdk.check_for_updates.return_value = self.info

    def fetch(self, url, path, limit):
        self.calls.append(url)
        feed = {"Assets": [self.asset], **getattr(self, "extras", {})}
        Path(path).write_bytes(json.dumps(feed).encode() if url.endswith(".json") else self.payload)

    def manager(self, fetch=None):
        manager = PublicReleaseManager(
            "https://github.com/example/bakuri",
            sdk_factory=lambda source: self.sdk,
            downloader=fetch or self.fetch,
        )
        self.addCleanup(manager.folder.cleanup)
        return manager

    def test_check_does_not_download_package_and_download_pins_checked_version(self):
        manager = self.manager()
        self.assertIs(manager.check_for_updates(), self.info)
        self.assertEqual(
            self.calls,
            ["https://github.com/example/bakuri/releases/latest/download/releases.stable.json"],
        )
        manager.download_updates(self.info)
        self.assertIn("/releases/download/v0.14.8/", self.calls[-1])
        self.assertEqual((manager.cache / self.asset["FileName"]).read_bytes(), self.payload)
        self.sdk.download_updates.assert_called_once_with(self.info)
        manager.apply_updates_and_restart(self.info)
        self.sdk.apply_updates_and_restart.assert_called_once_with(self.info)

    def test_https_fallback_fetches_both_feed_and_package(self):
        with patch(
            "update_source.download_to",
            side_effect=lambda url, path, limit, **_: self.fetch(url, path, limit),
        ) as download:
            manager = PublicReleaseManager(
                "https://github.com/example/bakuri",
                sdk_factory=lambda source: self.sdk,
                standard_https=True,
            )
            self.addCleanup(manager.folder.cleanup)
            manager.download_updates(manager.check_for_updates())
        self.assertEqual(download.call_count, 2)
        self.assertTrue(all(call.kwargs["standard_https"] for call in download.call_args_list))

    def test_corrupt_or_partial_download_never_reaches_sdk(self):
        for body in [b"bad", b"x" * len(self.payload)]:
            manager = self.manager()
            manager.check_for_updates()

            def corrupt(url, path, limit):
                Path(path).write_bytes(body)

            manager.fetch = corrupt
            with self.assertRaises(ValueError):
                manager.download_updates(self.info)
            self.assertFalse((manager.cache / self.asset["FileName"]).exists())
            self.assertFalse(list(manager.cache.glob("*.partial")))
        self.sdk.download_updates.assert_not_called()

    def test_invalid_feed_filenames_or_hashes_are_rejected(self):
        for key, value in [
            ("FileName", "../unexpected.nupkg"),
            ("SHA256", ""),
            ("PackageId", "OtherApp"),
            ("Size", -1),
            ("Version", "../../file"),
        ]:
            old = self.asset[key]
            self.asset[key] = value
            with self.assertRaises(ValueError):
                self.manager().check_for_updates()
            self.asset[key] = old
        self.sdk.check_for_updates.assert_not_called()

    def test_only_https_github_download_hosts_are_allowed(self):
        for url in [
            "http://github.com/file",
            "https://github.com.evil.example/file",
            "https://github.com@evil.example/file",
            "https://github.com:8080/file",
            "https://evil.example/file",
        ]:
            with self.assertRaises(ValueError):
                validate_url(url)
        validate_url("https://release-assets.githubusercontent.com/file")

    def test_prerelease_asset_passes_validation_and_pins_exact_tag(self):
        self.asset["Version"] = "1.0.0-beta.1"
        self.asset["FileName"] = "Bakuri.FileConverter-1.0.0-beta.1-stable-full.nupkg"
        self.info.TargetFullRelease = types.SimpleNamespace(**self.asset)
        manager = self.manager()
        manager.check_for_updates()
        manager.download_updates(self.info)
        self.assertIn("/releases/download/v1.0.0-beta.1/", self.calls[-1])

    def configure_delta(self):
        patch = b"patch"
        delta = {
            **self.asset,
            "Type": "Delta",
            "BaseVersion": "0.14.7",
            "FileName": "Bakuri.FileConverter-0.14.8-stable-delta.nupkg",
            "Size": len(patch),
            "SHA256": hashlib.sha256(patch).hexdigest(),
        }
        self.extras = {"BakuriDelta": delta}
        self.sdk.get_current_version.return_value = "0.14.7"
        delta_info = types.SimpleNamespace(
            BaseRelease=types.SimpleNamespace(Version="0.14.7"),
            DeltasToTarget=[types.SimpleNamespace(**delta)],
        )
        self.sdk.check_for_updates.side_effect = [self.info, delta_info]
        return delta, delta_info, patch

    def test_compatible_delta_downloads_only_the_patch(self):
        delta, delta_info, patch = self.configure_delta()

        def fetch(url, path, limit):
            if url.endswith(delta["FileName"]):
                self.calls.append(url)
                self.assertEqual(limit, len(patch))
                path.write_bytes(patch)
            else:
                self.fetch(url, path, limit)

        manager = self.manager(fetch)
        manager.download_updates(manager.check_for_updates())
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(self.calls[-1].endswith(delta["FileName"]))
        self.sdk.download_updates.assert_called_once_with(delta_info)

    def test_failed_delta_download_falls_back_to_verified_full(self):
        delta, _, _ = self.configure_delta()
        manager = self.manager()  # The normal test downloader returns full bytes for the delta.
        manager.download_updates(manager.check_for_updates())
        self.assertTrue(self.calls[1].endswith(delta["FileName"]))
        self.assertTrue(self.calls[2].endswith(self.asset["FileName"]))
        self.sdk.download_updates.assert_called_once_with(self.info)

    def test_unmatched_base_downloads_full_without_fetching_delta(self):
        self.configure_delta()
        self.sdk.get_current_version.return_value = "0.14.6"
        manager = self.manager()
        manager.download_updates(manager.check_for_updates())
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(self.calls[-1].endswith(self.asset["FileName"]))
