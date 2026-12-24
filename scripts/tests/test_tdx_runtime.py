import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from operations import export_public_repo
from operations.tdx_runtime import CODE_ROOT, LAYOUT_VERSION, activate, build, current, files, verify


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / 'data').mkdir()
        for source in files(CODE_ROOT):
            target = self.root / source.relative_to(CODE_ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)

    def tearDown(self):
        self.tmp.cleanup()

    def test_build_is_deterministic_has_no_symlinks_and_supports_rollback(self):
        first = build(self.root)
        self.assertEqual(build(self.root), first)
        release_first = verify(self.root, first)
        self.assertFalse((release_first / 'data').exists())
        self.assertFalse((release_first / 'data').is_symlink())
        manifest = json.loads((release_first / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['layout_version'], LAYOUT_VERSION)

        activate(self.root, first)
        source = self.root / 'scripts/tools/tdx_observation.py'
        source.write_text(source.read_text(encoding='utf-8') + '\n# new release\n', encoding='utf-8')
        second = build(self.root)
        self.assertNotEqual(first, second)
        self.assertEqual(current(self.root)['version'], first)
        activate(self.root, second)
        self.assertEqual(current(self.root)['previous'], first)
        # Rollback back to first v2 release via CLI
        env = dict(os.environ, MIS_PROJECT_ROOT=str(self.root))
        res = subprocess.run(
            [sys.executable, str(CODE_ROOT / 'operations/tdx_runtime.py'), 'rollback'],
            env=env, capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(res.stdout)['version'], first)
        self.assertEqual(current(self.root)['version'], first)

    def test_build_with_separate_source_root_for_external_project_root(self):
        external_data_root = self.root / 'external_project'
        (external_data_root / 'data').mkdir(parents=True)
        # No scripts/ or config/ inside external_data_root
        version = build(external_data_root, source_root=self.root)
        release = verify(external_data_root, version)
        manifest = json.loads((release / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['data_root'], str((external_data_root / 'data').resolve()))
        self.assertFalse((release / 'data').exists())

    def test_modified_source_missing_or_added_bytecode_is_rejected(self):
        version = build(self.root)
        release = verify(self.root, version)
        source = release / 'scripts/tools/tdx_observation.py'
        source.chmod(0o644)
        original = source.read_bytes()
        source.write_bytes(original + b'\n# tampered\n')
        with self.assertRaisesRegex(ValueError, 'content changed'):
            activate(self.root, version)
        source.write_bytes(original)
        (source.parent / 'unexpected.pyc').write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            verify(self.root, version)
        (source.parent / 'unexpected.pyc').unlink()
        source.unlink()
        with self.assertRaisesRegex(ValueError, 'Missing release member'):
            verify(self.root, version)

    def test_symlinks_special_files_legacy_layout_and_path_injection_are_rejected(self):
        version = build(self.root)
        release = verify(self.root, version)

        # Adding a data symlink inside release must be rejected
        (release / 'data').symlink_to(self.root / 'data')
        with self.assertRaisesRegex(ValueError, 'Unexpected release entry'):
            activate(self.root, version)
        (release / 'data').unlink()

        # Symlink inside scripts/ must be rejected before hashing
        (release / 'scripts/evil_link').symlink_to('/tmp')
        with self.assertRaisesRegex(ValueError, 'Symlink forbidden'):
            verify(self.root, version)
        (release / 'scripts/evil_link').unlink()

        # Special file (FIFO) inside scripts/ must be rejected before reading
        if hasattr(os, 'mkfifo'):
            fifo = release / 'scripts/evil_fifo'
            os.mkfifo(fifo)
            try:
                with self.assertRaisesRegex(ValueError, 'Special file forbidden'):
                    verify(self.root, version)
            finally:
                fifo.unlink()

        # Symlinked manifest.json must be rejected before read
        manifest_bytes = (release / 'manifest.json').read_bytes()
        outside_manifest = self.root / 'outside_manifest.json'
        outside_manifest.write_bytes(manifest_bytes)
        (release / 'manifest.json').unlink()
        (release / 'manifest.json').symlink_to(outside_manifest)
        with self.assertRaisesRegex(ValueError, 'Symlink forbidden'):
            verify(self.root, version)
        (release / 'manifest.json').unlink()
        (release / 'manifest.json').write_bytes(manifest_bytes)

        # Symlinked release dir itself must be rejected
        real_copy = self.root / 'moved_release'
        release.rename(real_copy)
        release.symlink_to(real_copy)
        with self.assertRaisesRegex(ValueError, 'Symlink forbidden'):
            verify(self.root, version)
        release.unlink()
        real_copy.rename(release)

        # Legacy v1 manifest (no layout_version) must be rejected
        legacy_manifest = json.loads(manifest_bytes.decode('utf-8'))
        legacy_manifest.pop('layout_version', None)
        import hashlib
        from operations.tdx_runtime import encoded
        legacy_ver = hashlib.sha256(encoded(legacy_manifest)).hexdigest()
        legacy_dir = self.root / 'data/tdx_runtime/releases' / legacy_ver
        shutil.copytree(release, legacy_dir)
        (legacy_dir / 'manifest.json').chmod(0o644)
        (legacy_dir / 'manifest.json').write_bytes(encoded(legacy_manifest))
        with self.assertRaisesRegex(ValueError, 'Unsupported release layout version'):
            verify(self.root, legacy_ver)

        with self.assertRaisesRegex(ValueError, 'identifier'):
            verify(self.root, '../outside')

    def test_launch_injects_project_root_and_separates_pinned_config_from_data(self):
        version = build(self.root)
        release = verify(self.root, version)
        activate(self.root, version)

        # Mutate live repo config AFTER building release; pinned release must ignore live mutation
        live_cfg = self.root / 'config/tdx_observation.json'
        live_data = json.loads(live_cfg.read_text(encoding='utf-8'))
        live_data['primary_channel'] = 'corrupted_live'
        live_cfg.write_text(json.dumps(live_data), encoding='utf-8')

        env = dict(os.environ, MIS_PROJECT_ROOT=str(self.root))
        # 1) report target
        rep = subprocess.run(
            [sys.executable, str(CODE_ROOT / 'operations/tdx_runtime.py'), 'launch', 'report'],
            env=env, cwd=self.root, capture_output=True, text=True, check=True,
        )
        summary = json.loads(rep.stdout)
        self.assertEqual(summary['primary_channel'], 'official')
        self.assertIn('metrics', summary)
        self.assertTrue((self.root / 'data/tdx_observation/observation.sqlite').is_file())
        self.assertFalse((release / 'data').exists())

        # 2) official dry-run target
        off = subprocess.run(
            [sys.executable, str(CODE_ROOT / 'operations/tdx_runtime.py'), 'launch', 'official', '--', '--dry-run', '--date', '2026-10-26'],
            env=env, cwd=self.root, capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(off.stdout)['channel'], 'official')

        # 3) desktop dry-run target
        desk = subprocess.run(
            [sys.executable, str(CODE_ROOT / 'operations/tdx_runtime.py'), 'launch', 'desktop', '--', '--dry-run', '--date', '2026-10-26'],
            env=env, cwd=self.root, capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(desk.stdout)['channel'], 'desktop')

        # 4) financial target (--help smoke verifies launch wiring and env injection)
        fin = subprocess.run(
            [sys.executable, str(CODE_ROOT / 'operations/tdx_runtime.py'), 'launch', 'financial', '--', '--help'],
            env=env, cwd=self.root, capture_output=True, text=True, check=True,
        )
        self.assertIn('--financial-only', fin.stdout)

        # 5) notify target: uses pinned config (not corrupted live), writes delivery under PROJECT/data
        notif_cfg = json.loads((release / 'config/tdx_observation.json').read_text(encoding='utf-8'))
        notif_cfg['notifications'] = {'enabled': False}
        tmp_notif_cfg = self.root / 'notif_disabled.json'
        tmp_notif_cfg.write_text(json.dumps(notif_cfg), encoding='utf-8')
        notif = subprocess.run(
            [sys.executable, str(CODE_ROOT / 'operations/tdx_runtime.py'), 'launch', 'notify', '--', '--config', str(tmp_notif_cfg)],
            env=env, cwd=self.root, capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(notif.stdout)['enabled'], False)
        self.assertTrue((self.root / 'data/tdx_observation/notifications').is_dir())
        self.assertFalse((release / 'data').exists())

    def test_notifications_module_uses_code_root_for_helper_and_project_for_data(self):
        version = build(self.root)
        release = verify(self.root, version)
        code = (
            "import json, sys; "
            f"sys.path.insert(0, {str(release / 'scripts/tools')!r}); "
            "import tdx_notifications as n; "
            "print(json.dumps({'code_root': str(n.CODE_ROOT), 'project': str(n.PROJECT), 'config_root': str(n.CONFIG_ROOT)}))"
        )
        env = dict(os.environ, MIS_PROJECT_ROOT=str(self.root))
        res = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, check=True)
        info = json.loads(res.stdout)
        self.assertEqual(info['code_root'], str(release.resolve()))
        self.assertEqual(info['config_root'], str(release.resolve()))
        self.assertEqual(info['project'], str(self.root.resolve()))

    def test_frozen_or_direct_mode_without_manifest_uses_project_config(self):
        # Simulate frozen desktop app: code bundle (no manifest.json) + separate user_root (MIS_PROJECT_ROOT)
        user_root = self.root / 'user_data_root'
        (user_root / 'data').mkdir(parents=True)
        shutil.copytree(self.root / 'config', user_root / 'config')
        code = (
            "import json, sys; "
            f"sys.path.insert(0, {str(self.root / 'scripts/tools')!r}); "
            "import tdx_observation as o; "
            "print(json.dumps({'code_root': str(o.CODE_ROOT), 'project': str(o.PROJECT), 'config_root': str(o.CONFIG_ROOT)}))"
        )
        env = dict(os.environ, MIS_PROJECT_ROOT=str(user_root))
        res = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, check=True)
        info = json.loads(res.stdout)
        self.assertEqual(info['code_root'], str(self.root.resolve()))
        self.assertEqual(info['project'], str(user_root.resolve()))
        self.assertEqual(info['config_root'], str(user_root.resolve()))

    def test_export_public_repo_replacements_match_tdx_runtime(self):
        src = (CODE_ROOT / 'operations/tdx_runtime.py').read_text(encoding='utf-8')
        for old, _new in export_public_repo.FILE_REPLACEMENTS['operations/tdx_runtime.py']:
            self.assertIn(old, src)
