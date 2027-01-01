"""Host-only regression tests for the XNU appsync LTO build connection."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / 'marble_necp.py'


class TrustCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.xnu = self.root / 'xnu'
        self.obj = self.xnu / 'obj/RELEASE_ARM64_BCM2837'
        self.archive = self.obj / 'mach.release.bcm2837.link/mach.release.bcm2837.a'
        self.device = self.root / 'device'
        self.build = self.root / 'build'
        self.build.mkdir()
        self.trust_src = self.xnu / 'source/bsd/kern/kern_trustcache.c'
        self.trust_inc = self.trust_src.with_name('appsync_trust.inc')
        self.trust_rec = self.obj / 'bsd/RELEASE/kern_trustcache.o.json'
        sources = [self.xnu / 'source/bsd/net/necp.c',
                   self.xnu / 'source/osfmk/kern/sched_clutch.c', self.trust_src]
        records = [self.obj / 'bsd/RELEASE/necp.o.json',
                   self.obj / 'osfmk/RELEASE/sched_clutch.o.json', self.trust_rec]
        dependencies = [self.archive, self.trust_inc,
                        self.obj / 'justlto_all.exp',
                        self.device / 'patches/network/necp-signing-id.patch',
                        self.device / 'patches/xnu-11417/marble-edge-stickiness.patch']
        for p in sources + records + dependencies:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('fixture')
        for src, rec in zip(sources, records):
            rec.write_text(json.dumps(dict(file=str(src), directory=str(rec.parent),
                arguments=['clang', '-xc', str(src), '-o', rec.stem, '-c',
                           '-flto=full', '--target=arm64e-apple-ios27.2.0'])) + ',')
        self.filelist = self.obj / 'ltolink.filelist'
        self.filelist.write_text('\n'.join(str(r.with_suffix('')) for r in records) + '\n')
        target = types.ModuleType('target')
        target.DEVICE, target.XNU_16K_DIR, target.BUILD = self.device, self.xnu, self.build
        spec = importlib.util.spec_from_file_location('marble_necp_under_test', SCRIPT)
        self.module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, target=target):
            spec.loader.exec_module(self.module)
        self.calls = []

    def fake_run(self, args, **kwargs):
        args = list(map(str, args))
        self.calls.append((args, kwargs))
        if args[:3] == ['xcrun', 'ar', 'qc']:
            Path(args[3]).write_bytes(b'new archive')
        elif '-o' in args:
            Path(args[args.index('-o') + 1]).write_bytes(b'new object')
        return subprocess.CompletedProcess(args, 0)

    def run_core(self):
        with patch.object(self.module, '_compile_patched',
                          side_effect=lambda out, src, patchfile, record, name: out / (Path(name).stem + '.o')):
            with patch.object(self.module.subprocess, 'run', side_effect=self.fake_run):
                return self.module.network_core(self.archive)

    def make_cached(self):
        out = self.build / 'network-core'
        out.mkdir()
        core = out / self.archive.name
        core.write_bytes(b'cached archive')
        stamp = time.time_ns() + 10_000_000_000
        os.utime(core, ns=(stamp, stamp))
        return core, stamp

    def test_substitutes_trust_before_lto_and_preserves_flags(self):
        core = self.run_core()
        self.assertEqual(core.read_bytes(), b'new archive')
        files = (core.parent / 'objects').read_text().splitlines()
        self.assertIn(str(core.parent / 'kern_trustcache.o'), files)
        self.assertNotIn(str(self.trust_rec.with_suffix('')), files)
        compile_call = next(c for c in self.calls if c[0][0] == 'clang')
        self.assertIn(str(self.trust_src), compile_call[0])
        self.assertIn('-flto=full', compile_call[0])
        self.assertIn('--target=arm64e-apple-ios27.2.0', compile_call[0])
        self.assertEqual(compile_call[1]['cwd'], str(self.trust_rec.parent))

    def test_unchanged_dependencies_reuse_cached_core(self):
        core, _ = self.make_cached()
        self.assertEqual(self.run_core(), core)
        self.assertEqual(self.calls, [])

    def test_include_change_invalidates_cached_core(self):
        core, stamp = self.make_cached()
        os.utime(self.trust_inc, ns=(stamp + 1, stamp + 1))
        self.run_core()
        self.assertEqual(core.read_bytes(), b'new archive')
        self.assertTrue(any(c[0][0] == 'clang' for c in self.calls))

    def test_source_and_record_change_invalidate_cache(self):
        core, stamp = self.make_cached()
        for dependency in (self.trust_src, self.trust_rec):
            with self.subTest(dependency=dependency.name):
                core.write_bytes(b'cached archive')
                os.utime(core, ns=(stamp, stamp))
                os.utime(dependency, ns=(stamp + 1, stamp + 1))
                self.calls.clear()
                self.run_core()
                self.assertTrue(any(c[0][0] == 'clang' for c in self.calls))
                os.utime(dependency, ns=(stamp - 1, stamp - 1))

    def test_compile_failure_keeps_existing_archive(self):
        core, stamp = self.make_cached()
        os.utime(self.trust_inc, ns=(stamp + 1, stamp + 1))
        with patch.object(self.module, '_compile_patched', return_value=self.root / 'patched.o'):
            with patch.object(self.module.subprocess, 'run',
                              side_effect=subprocess.CalledProcessError(1, ['clang'])):
                with self.assertRaises(subprocess.CalledProcessError):
                    self.module.network_core(self.archive)
        self.assertEqual(core.read_bytes(), b'cached archive')

    def test_missing_or_duplicate_trust_input_fails_before_lto(self):
        original = self.filelist.read_text().splitlines()
        for count in (0, 2):
            with self.subTest(count=count):
                files = original[:2] + [str(self.trust_rec.with_suffix(''))] * count
                self.filelist.write_text('\n'.join(files) + '\n')
                self.calls.clear()
                with self.assertRaisesRegex(ValueError, 'exactly one'):
                    self.run_core()
                self.assertFalse(any(c[0][:2] == ['xcrun', 'clang++'] for c in self.calls))


if __name__ == '__main__':
    unittest.main()
