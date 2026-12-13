import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nazark import main
from scripts import update_catalog


class CatalogUpdateTests(unittest.TestCase):
    def test_outdated_packages_use_catalog_version(self):
        packages = [
            {"id": "browser", "name": "Browser", "version": "2.0"},
            {"id": "editor", "name": "Editor", "version": "1.5"},
        ]
        installed = [
            {"id": "browser", "name": "Browser", "version": "1.9"},
            {"id": "editor", "name": "Editor", "version": "2.0"},
        ]
        with mock.patch.object(main, "cat", return_value=packages), mock.patch.object(main, "ins", return_value=installed):
            self.assertEqual(main.outdated_packages(), [{**installed[0], "latest_version": "2.0"}])

    def test_version_comparison_handles_prereleases_and_unknown_versions(self):
        self.assertTrue(main.is_outdated({"version": "2.0-rc1"}, {"version": "2.0"}))
        self.assertFalse(main.is_outdated({"version": "2.0"}, {"version": "2.0-beta"}))
        self.assertFalse(main.is_outdated({"version": "unknown"}, {"version": "2.0"}))

    def test_github_latest_asset_requires_sha256_and_matches_pattern(self):
        release = {
            "tag_name": "v2.1",
            "assets": [
                {"name": "Browser.dmg", "browser_download_url": "https://example.test/Browser.dmg",
                 "digest": "sha256:" + "a" * 64, "size": 1048576},
                {"name": "Browser.zip", "browser_download_url": "https://example.test/Browser.zip",
                 "digest": "sha256:" + "b" * 64, "size": 2097152},
            ],
        }
        with mock.patch.object(update_catalog, "fetch_json", return_value=release):
            result = update_catalog.latest_from_github({
                "id": "browser",
                "github_release": "vendor/browser",
                "github_asset_pattern": "*.dmg",
            })
        self.assertEqual(result["version"], "v2.1")
        self.assertEqual(result["sha256"], "a" * 64)
        self.assertEqual(result["size_mb"], 1.0)

    def test_update_script_refreshes_catalog_from_metadata_url(self):
        package = {
            "id": "browser",
            "name": "Browser",
            "version": "1.0",
            "type": "dmg",
            "url": "https://example.test/old.dmg",
            "sha256": "0" * 64,
            "version_url": "https://example.test/latest.json",
        }
        metadata = {
            "version": "2.0",
            "url": "https://example.test/new.dmg",
            "sha256": "a" * 64,
            "size_mb": 12,
        }
        with tempfile.TemporaryDirectory() as temp:
            catalog_path = Path(temp) / "catalog.json"
            catalog_path.write_text(json.dumps([package]))
            with mock.patch.object(update_catalog, "CATALOG", catalog_path), mock.patch.object(
                update_catalog, "fetch_json", return_value=metadata
            ):
                update_catalog.main()
            updated = json.loads(catalog_path.read_text())[0]
        self.assertEqual(updated["version"], "2.0")
        self.assertEqual(updated["url"], metadata["url"])
        self.assertEqual(updated["sha256"], "a" * 64)


if __name__ == "__main__":
    unittest.main()
