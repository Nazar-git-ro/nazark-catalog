import http.client
import json
import base64
import threading
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from nazark import main
from scripts import update_catalog


class CatalogUpdateTests(unittest.TestCase):
    def test_admin_save_endpoint_publishes_catalog(self):
        package = {
            "id": "browser", "name": "Browser", "version": "1.0", "type": "dmg",
            "url": "https://example.test/browser.dmg", "sha256": "a" * 64,
        }
        with tempfile.TemporaryDirectory() as temp:
            catalog_path = Path(temp) / "catalog.json"
            catalog_path.write_text(json.dumps([{**package, "version": "0.9"}]))
            server = main.ThreadingHTTPServer(("127.0.0.1", 0), main.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with mock.patch.object(main, "C", catalog_path), mock.patch.object(
                    main, "admin_password", return_value="test-password"
                ), mock.patch.object(
                    main, "sync_catalog", return_value={"message": "Синхронізовано з GitHub: 1 пакетів."}
                ) as sync:
                    connection = http.client.HTTPConnection("127.0.0.1", server.server_port)
                    connection.request(
                        "POST", "/api/login",
                        body=json.dumps({"password": "test-password"}),
                        headers={"Content-Type": "application/json"},
                    )
                    response = connection.getresponse()
                    cookie = response.getheader("Set-Cookie").split(";", 1)[0]
                    response.read()
                    self.assertEqual(response.status, 200)

                    connection.request(
                        "POST", "/api/catalog",
                        body=json.dumps(package),
                        headers={"Content-Type": "application/json", "Cookie": cookie},
                    )
                    response = connection.getresponse()
                    result = json.loads(response.read())
                    self.assertEqual(response.status, 200)
                    self.assertIn("Синхронізовано", result["message"])
                    sync.assert_called_once_with()
                    saved = json.loads(catalog_path.read_text())[0]
                    self.assertEqual(saved["version"], package["version"])
                    datetime.fromisoformat(saved["version_updated_at"].replace("Z", "+00:00"))
                    connection.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_github_publish_updates_catalog_contents_with_existing_file_sha(self):
        packages = [{"id": "browser", "version": "2.0"}]
        responses = [
            mock.Mock(stdout='{"sha":"existing-sha"}'),
            mock.Mock(stdout="{}"),
        ]
        with mock.patch.object(main.subprocess, "run", side_effect=responses) as run:
            main.publish_catalog(packages)
        request = run.call_args_list[1]
        self.assertIn("--method", request.args[0])
        self.assertTrue(any("catalog/catalog.json" in arg for arg in request.args[0]))
        payload = json.loads(request.kwargs["input"])
        self.assertEqual(payload["sha"], "existing-sha")
        self.assertEqual(payload["branch"], main.CATALOG_BRANCH)
        committed = json.loads(base64.b64decode(payload["content"]))
        self.assertEqual(committed, packages)

    def test_update_merges_remote_updates_without_dropping_local_packages(self):
        firefox = {
            "id": "firefox", "name": "Firefox", "version": "1.0", "type": "dmg",
            "url": "https://example.test/old.dmg", "sha256": "0" * 64,
            "description": "Locally added",
        }
        remote_firefox = {
            **firefox, "version": "2.0", "url": "https://example.test/new.dmg",
            "sha256": "a" * 64, "publisher": "Mozilla",
        }
        remote_editor = {
            "id": "editor", "name": "Editor", "version": "1.0", "type": "dmg",
            "url": "https://example.test/editor.dmg", "sha256": "b" * 64,
        }
        with tempfile.TemporaryDirectory() as temp:
            catalog_path = Path(temp) / "catalog.json"
            catalog_path.write_text(json.dumps([firefox]))
            with mock.patch.object(main, "C", catalog_path), mock.patch.object(
                main, "fetch_catalog", return_value=[remote_firefox, remote_editor]
            ):
                main.update_catalog()
            updated = json.loads(catalog_path.read_text())
        self.assertEqual([package["id"] for package in updated], ["firefox", "editor"])
        self.assertEqual(updated[0]["version"], "2.0")
        self.assertEqual(updated[0]["description"], "Locally added")
        self.assertEqual(updated[0]["publisher"], "Mozilla")

    def test_sync_publishes_union_and_can_propagate_local_deletions(self):
        local_package = {
            "id": "local", "name": "Local", "version": "1.0", "type": "dmg",
            "url": "https://example.test/local.dmg", "sha256": "a" * 64,
        }
        remote_package = {
            "id": "remote", "name": "Remote", "version": "1.0", "type": "dmg",
            "url": "https://example.test/remote.dmg", "sha256": "b" * 64,
        }
        deleted_package = {
            "id": "deleted", "name": "Deleted", "version": "1.0", "type": "dmg",
            "url": "https://example.test/deleted.dmg", "sha256": "c" * 64,
        }
        with tempfile.TemporaryDirectory() as temp:
            catalog_path = Path(temp) / "catalog.json"
            catalog_path.write_text(json.dumps([local_package]))
            with mock.patch.object(main, "C", catalog_path), mock.patch.object(
                main, "fetch_catalog", return_value=[remote_package, deleted_package]
            ), mock.patch.object(main, "publish_catalog") as publish:
                result = main.sync_catalog(exclude_ids=("deleted",))
            synced = json.loads(catalog_path.read_text())
        self.assertEqual(result["message"], "Синхронізовано з GitHub: 2 пакетів.")
        self.assertEqual({package["id"] for package in synced}, {"local", "remote"})
        publish.assert_called_once_with(synced)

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

    def test_version_from_metadata_supports_google_and_vscode_responses(self):
        self.assertEqual(
            update_catalog.version_from_metadata({
                "releases": [
                    {"version": "2.0", "fraction": 0.5},
                    {"version": "1.9", "fraction": 1},
                ]
            }),
            "1.9",
        )
        self.assertEqual(
            update_catalog.version_from_metadata({
                "version": "c1c08d4bc39acf595a956a93846b9cd257d466af",
                "productVersion": "1.150.0",
            }),
            "1.150.0",
        )
        self.assertEqual(
            update_catalog.version_from_metadata({"version": "13.5.0,283726"}),
            "13.5.0",
        )
        self.assertEqual(
            update_catalog.version_from_metadata({"LATEST_FIREFOX_VERSION": "162.0"}),
            "162.0",
        )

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
        datetime.fromisoformat(updated["version_updated_at"].replace("Z", "+00:00"))

    def test_update_script_accepts_vscode_hash_field(self):
        package = {
            "id": "editor",
            "name": "Editor",
            "version": "1.0",
            "type": "zip-app",
            "url": "https://example.test/old.zip",
            "sha256": "0" * 64,
            "version_url": "https://example.test/latest.json",
        }
        metadata = {
            "productVersion": "2.0",
            "url": "https://example.test/editor.zip",
            "sha256hash": "a" * 64,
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
        self.assertEqual(updated["sha256"], "a" * 64)

    def test_update_script_hashes_official_download_when_version_changes(self):
        package = {
            "id": "browser",
            "name": "Browser",
            "version": "1.0",
            "type": "dmg",
            "url": "https://publisher.test/old.dmg",
            "sha256": "a" * 64,
            "version_url": "https://example.test/latest.json",
            "sha256_from_download": True,
        }
        metadata = {
            "releases": [{"version": "2.0", "fraction": 1}],
        }
        with tempfile.TemporaryDirectory() as temp:
            catalog_path = Path(temp) / "catalog.json"
            catalog_path.write_text(json.dumps([package]))
            with mock.patch.object(update_catalog, "CATALOG", catalog_path), mock.patch.object(
                update_catalog, "fetch_json", return_value=metadata
            ), mock.patch.object(update_catalog, "download_sha256", return_value="b" * 64) as download_sha:
                update_catalog.main()
            updated = json.loads(catalog_path.read_text())[0]
        self.assertEqual(updated["version"], "2.0")
        self.assertEqual(updated["url"], package["url"])
        self.assertEqual(updated["sha256"], "b" * 64)
        download_sha.assert_called_once_with(package["url"])

    def test_update_script_preserves_publisher_url_when_version_api_uses_another_asset(self):
        package = {
            "id": "steam",
            "name": "Steam",
            "version": "6.0",
            "type": "dmg",
            "url": "https://publisher.test/steam.dmg",
            "sha256": "a" * 64,
            "version_url": "https://example.test/latest.json",
            "sha256_from_download": True,
            "preserve_download_url": True,
        }
        metadata = {
            "version": "6.1",
            "url": "https://formulae.test/steam.zip",
            "sha256": "b" * 64,
        }
        with tempfile.TemporaryDirectory() as temp:
            catalog_path = Path(temp) / "catalog.json"
            catalog_path.write_text(json.dumps([package]))
            with mock.patch.object(update_catalog, "CATALOG", catalog_path), mock.patch.object(
                update_catalog, "fetch_json", return_value=metadata
            ), mock.patch.object(
                update_catalog, "download_sha256", return_value="c" * 64
            ) as download_sha:
                update_catalog.main()
            updated = json.loads(catalog_path.read_text())[0]
        self.assertEqual(updated["version"], "6.1")
        self.assertEqual(updated["url"], package["url"])
        self.assertEqual(updated["sha256"], "c" * 64)
        download_sha.assert_called_once_with(package["url"])

    def test_update_script_reuses_checksum_when_version_is_unchanged(self):
        package = {
            "id": "browser",
            "name": "Browser",
            "version": "2.0",
            "type": "dmg",
            "url": "https://publisher.test/latest.dmg",
            "sha256": "a" * 64,
            "version_url": "https://example.test/latest.json",
            "sha256_from_download": True,
        }
        metadata = {
            "version": "2.0",
            "url": "https://publisher.test/latest.dmg",
            "sha256": "no_check",
        }
        with tempfile.TemporaryDirectory() as temp:
            catalog_path = Path(temp) / "catalog.json"
            catalog_path.write_text(json.dumps([package]))
            with mock.patch.object(update_catalog, "CATALOG", catalog_path), mock.patch.object(
                update_catalog, "fetch_json", return_value=metadata
            ), mock.patch.object(update_catalog, "download_sha256") as download_sha:
                update_catalog.main()
            updated = json.loads(catalog_path.read_text())[0]
        self.assertEqual(updated["sha256"], "a" * 64)
        download_sha.assert_not_called()


if __name__ == "__main__":
    unittest.main()
