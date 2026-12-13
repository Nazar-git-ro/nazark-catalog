import os
import shutil
import tempfile
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from nazark import main


class InstallerTests(unittest.TestCase):
    def test_resumed_download_reports_progress(self):
        class FakeProcess:
            returncode = 0

            def __init__(self):
                self.poll_count = 0

            def poll(self):
                self.poll_count += 1
                return None if self.poll_count == 1 else 0

            def communicate(self):
                return None, b""

        with tempfile.TemporaryDirectory() as temp:
            partial = Path(temp) / "download.part"
            headers = Path(temp) / "headers"
            partial.write_bytes(b"old")
            progress = []

            def fake_popen(command, **_kwargs):
                self.assertIn("--continue-at", command)
                self.assertEqual(command[command.index("--continue-at") + 1], "-")
                output = Path(command[command.index("--output") + 1])
                with output.open("ab") as stream:
                    stream.write(b"-new")
                Path(command[command.index("--dump-header") + 1]).write_text(
                    "HTTP/1.1 206 Partial Content\nContent-Range: bytes 3-6/7\n"
                )
                return FakeProcess()

            with mock.patch.object(main.subprocess, "Popen", side_effect=fake_popen), mock.patch.object(
                main.time, "sleep", return_value=None
            ):
                main.download_resumable(
                    "https://example.test/download",
                    partial,
                    headers,
                    lambda stage, message: progress.append((stage, message)),
                    initial_size=3,
                )

            self.assertEqual(partial.read_bytes(), b"old-new")
            self.assertTrue(any("100%" in message for _, message in progress))

    def test_cancelled_download_keeps_partial_for_resume(self):
        class FakeProcess:
            returncode = None

            def __init__(self):
                self.terminated = False

            def poll(self):
                return None

            def terminate(self):
                self.terminated = True
                self.returncode = -15

            def wait(self):
                return self.returncode

            def communicate(self):
                return None, b""

        with tempfile.TemporaryDirectory() as temp:
            partial = Path(temp) / "download.part"
            headers = Path(temp) / "headers"
            partial.write_bytes(b"partial bytes")
            process = FakeProcess()
            with mock.patch.object(main.subprocess, "Popen", return_value=process), mock.patch.object(
                main.time, "sleep", side_effect=KeyboardInterrupt
            ):
                with self.assertRaises(main.DownloadCancelled):
                    main.download_resumable(
                        "https://example.test/download", partial, headers, None, initial_size=13
                    )

            self.assertTrue(process.terminated)
            self.assertEqual(partial.read_bytes(), b"partial bytes")

    def test_only_supported_install_locations_are_allowed(self):
        self.assertEqual(main.normalize_install_location('~/Applications'), (Path.home() / 'Applications').resolve())
        self.assertEqual(main.normalize_install_location('/Applications'), Path('/Applications').resolve())
        with self.assertRaises(ValueError):
            main.normalize_install_location('/tmp')

    def test_nested_app_bundles_are_not_separate_install_targets(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            main_app = root / 'Firefox.app'
            nested_app = main_app / 'Contents' / 'Helpers' / 'Updater.app'
            (nested_app / 'Contents').mkdir(parents=True)

            self.assertEqual(
                main.find_app_bundles([root], {'id': 'firefox', 'name': 'Firefox'}),
                [main_app],
            )

    def test_failed_replacement_restores_existing_app(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'source' / 'Demo.app'
            destination = root / 'Applications' / 'Demo.app'
            (source / 'Contents').mkdir(parents=True)
            (destination / 'Contents').mkdir(parents=True)
            (source / 'Contents' / 'version').write_text('new')
            old_version = destination / 'Contents' / 'version'
            old_version.write_text('old')
            real_replace = os.replace

            def fail_staged_app(src, dst):
                src = Path(src)
                if src.name == 'Demo.app' and src.parent.name.startswith('.nazark-install-'):
                    raise OSError('simulated replacement failure')
                return real_replace(src, dst)

            with mock.patch.object(main.os, 'replace', side_effect=fail_staged_app):
                with self.assertRaisesRegex(OSError, 'simulated replacement failure'):
                    main.install_bundle(source, destination)

            self.assertEqual(old_version.read_text(), 'old')
            self.assertFalse(any(p.name.startswith('.nazark-install-') for p in destination.parent.iterdir()))

    def test_zip_install_updates_registry_and_reports_stages(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data_dir = root / '.nazark'
            data_dir.mkdir()
            archive = root / 'demo.zip'
            with zipfile.ZipFile(archive, 'w') as bundle:
                bundle.writestr('Demo.app/Contents/version', '1.0')
            package = {
                'id': 'demo',
                'name': 'Demo',
                'version': '1.0',
                'url': 'https://example.test/demo.zip',
                'sha256': '0' * 64,
                'type': 'zip-app',
            }
            stages = []

            def fake_download(_package, progress):
                progress('download', 'Downloading')
                progress('verified', 'Verified')
                return archive

            with ExitStack() as stack:
                stack.enter_context(mock.patch.object(main, 'B', data_dir))
                stack.enter_context(mock.patch.object(main, 'I', data_dir / 'installed.json'))
                stack.enter_context(mock.patch.object(main, 'cat', return_value=[package]))
                stack.enter_context(mock.patch.object(main, 'download', side_effect=fake_download))
                stack.enter_context(mock.patch.object(main, 'normalize_install_location', return_value=root / 'Applications'))
                result = main.install('demo', progress=lambda stage, _message: stages.append(stage))

            installed_app = root / 'Applications' / 'Demo.app'
            self.assertTrue((installed_app / 'Contents' / 'version').is_file())
            self.assertEqual(stages, ['download', 'verified', 'prepare', 'install', 'done'])
            self.assertEqual(main.read(data_dir / 'installed.json', [])[0]['path'], str(installed_app))
            self.assertIn('Встановлено', result['message'])

    def test_install_does_not_overwrite_untracked_app(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data_dir = root / '.nazark'
            data_dir.mkdir()
            archive = root / 'demo.zip'
            with zipfile.ZipFile(archive, 'w') as bundle:
                bundle.writestr('Demo.app/Contents/version', 'new')
            existing_app = root / 'Applications' / 'Demo.app'
            (existing_app / 'Contents').mkdir(parents=True)
            version_file = existing_app / 'Contents' / 'version'
            version_file.write_text('user-installed')
            package = {
                'id': 'demo',
                'name': 'Demo',
                'version': '1.0',
                'url': 'https://example.test/demo.zip',
                'sha256': '0' * 64,
                'type': 'zip-app',
            }

            with ExitStack() as stack:
                stack.enter_context(mock.patch.object(main, 'B', data_dir))
                stack.enter_context(mock.patch.object(main, 'cat', return_value=[package]))
                stack.enter_context(mock.patch.object(main, 'ins', return_value=[]))
                stack.enter_context(mock.patch.object(main, 'download', return_value=archive))
                stack.enter_context(mock.patch.object(main, 'normalize_install_location', return_value=existing_app.parent))
                with self.assertRaisesRegex(ValueError, 'не зареєстрована'):
                    main.install('demo')

            self.assertEqual(version_file.read_text(), 'user-installed')


if __name__ == '__main__':
    unittest.main()
