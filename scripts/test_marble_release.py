"""Exercise the public build contract without a device or a provisioned SDK."""
import configparser
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import marble_release as release
from marble_xigua import SDX_REVISION
from target import DEVICE


class ReleaseTests(unittest.TestCase):
    def test_submodules(self):
        config = configparser.ConfigParser()
        config.read(DEVICE / '.gitmodules')
        paths = {config[section]['path'] for section in config.sections()}
        pins = release.sources()
        self.assertEqual(set(pins), paths)
        self.assertEqual(pins['drivers/QcomSdx70Baseband'], SDX_REVISION)
        for section in config.sections():
            self.assertTrue(config[section]['url'].startswith('https://github.com/'))
            self.assertTrue(config[section]['path'].startswith('drivers/'))

    def test_board_headers_resolve_from_driver_source(self):
        # A build nested under the checkout can mask stale relative includes via -I.
        includes = re.compile(r'^\s*#\s*include\s+"((?:\.\./)+package/[^"]+)"', re.M)
        files = subprocess.check_output(
            ['git', 'ls-files', '-z', 'drivers'], cwd=DEVICE, text=True)
        for name in files.split('\0'):
            path = DEVICE / name
            if path.suffix in ('.c', '.cpp', '.h', '.hpp', '.mm'):
                for header in includes.findall(path.read_text(errors='replace')):
                    resolved = (path.parent / header).resolve()
                    self.assertTrue(resolved.is_relative_to(DEVICE / 'package')
                                    and resolved.is_file(), f'{name}: {header}')

    def test_local_material(self):
        for name in ['out/development/marble.img', 'inputs/board.json', '.env',
                     'keys/id_ed25519', 'log/device.logarchive/data', 'build/obj/a.o',
                     'inputs/identity.adt', 'private/signing.p12', 'keys/device.key']:
            with self.subTest(name=name):
                self.assertEqual(subprocess.run(['git', 'check-ignore', '-q', name],
                                               cwd=DEVICE).returncode, 0)
        self.assertFalse(any('id_ed25519' in name and name != 'ssh/id_ed25519.pub'
                             for name in release.local_files()))

    def test_missing_resources(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, MARBLE_INPUTS=str(Path(tmp) / 'missing'),
                       MARBLE_OUTPUT=str(Path(tmp) / 'output'))
            result = subprocess.run([sys.executable, DEVICE / 'scripts/marble.py', 'doctor'],
                                    cwd=tmp, env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('proprietary-files.txt', result.stderr)
            self.assertFalse(Path(env['MARBLE_OUTPUT']).exists())

    def test_manifest(self):
        for name in release.local_files():
            key = Path(name)
            self.assertFalse(key.is_absolute() or '..' in key.parts)
        records = json.loads((DEVICE / 'firmware/source_origins.json').read_text())['sources']
        for record in records:
            self.assertRegex(record['upstream_commit'], '^[a-f0-9]{40}$')
            self.assertTrue(Path(record['local']).is_relative_to('firmware/source'))

    def test_reference_compares_recipe_and_shader_coverage(self):
        data = dict(dirty=False, device='a', modules={}, system='b', kernel='c',
                    source_date_epoch=1, inputs={}, xcode=['Xcode'], ssh=False,
                    configuration={'panel_hz': 120}, shader_index={'count': 2},
                    shader_pack='cache', image_sha256='image1')
        release.compare_reference(data, dict(data, image_sha256='image2'))
        for key in ('configuration', 'modules', 'inputs', 'shader_index'):
            with self.subTest(key=key), self.assertRaisesRegex(SystemExit, key):
                release.compare_reference(data, dict(data, **{key: 'different'}))
        with self.assertRaisesRegex(SystemExit, 'clean'):
            release.compare_reference(data, dict(data, dirty=True))

    def test_corrupted_image(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(release, 'OUTPUT', Path(tmp)):
            root = Path(tmp)
            (root / 'image.json').write_text(json.dumps({
                'system_build': release.SYSTEM['build'], 'kernel_base': release.KERNEL['ipsw']['build'],
                'image_sha256': '0' * 64}))
            (root / release.IMAGE).write_bytes(b'corrupt')
            with self.assertRaisesRegex(SystemExit, 'checksum mismatch'):
                release.verify()
