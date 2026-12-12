import os
import shutil
import tempfile
import time
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from nazark import main


class InstallerTests(unittest.TestCase):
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

    def test_background_install_job_reports_completion(self):
        package = {
            'id': 'demo',
            'name': 'Demo',
            'version': '1.0',
            'url': 'https://example.test/demo.zip',
            'sha256': '0' * 64,
            'type': 'zip-app',
        }

        def fake_install(_pid, _location, progress):
            progress('verified', 'Файл перевірено')
            return {'message': 'Встановлено Demo.app'}

        with mock.patch.object(main, 'cat', return_value=[package]), mock.patch.object(
            main, 'install', side_effect=fake_install
        ):
            job_id = main.start_install_job('demo', '~/Applications')
            for _ in range(100):
                with main.INSTALL_JOBS_LOCK:
                    job = main.INSTALL_JOBS[job_id].copy()
                if job['state'] != 'running':
                    break
                time.sleep(0.01)

        self.assertEqual(job['state'], 'success')
        self.assertEqual(job['stage'], 'done')
        self.assertEqual(job['message'], 'Встановлено Demo.app')


if __name__ == '__main__':
    unittest.main()
