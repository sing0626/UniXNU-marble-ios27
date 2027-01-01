"""Check the board checkout, provisioned resources and published image."""
import hashlib
import json
import struct
import os
from pathlib import Path
import shutil
import subprocess
import sys

from target import BOARD, BUILD, DEVICE, IMAGE, INPUTS, KERNEL, OUTPUT, SYSTEM, digest, save, storage


def git(repo, *args):
    return subprocess.check_output(['git', '-C', repo, *args], text=True).strip()


def sources():
    return {row.split('\t', 1)[1]: row.split()[1]
            for row in git(DEVICE, 'ls-files', '-s').splitlines() if row.startswith('160000 ')}


def local_files():
    for line in (DEVICE / 'proprietary-files.txt').read_text().splitlines():
        if line and not line.startswith('#'):
            yield line
    for name in SYSTEM['sha256']:
        yield 'system/ipsw/' + name
    for image in SYSTEM['images'].values():
        yield 'system/' + image['path']
    from marble_native_metal import MESA_LIBS
    for folder in ('mesa-host', 'mesa-build'):
        for lib in MESA_LIBS:
            yield folder + '/' + lib
    if (INPUTS / 'ssh/id_ed25519.pub').is_file():
        yield 'ssh/id_ed25519.pub'
        yield 'ssh/dropbear.tar.bz2'
        yield 'ssh/dash.tar.gz'


def required_hashes():
    from prepare_marble_voice import ROUTES, INPUTS as voice
    hashes = {'system/ipsw/' + name: sha for name, sha in SYSTEM['sha256'].items()}
    hashes.update({'system/' + item['path']: item['sha256'] for item in SYSTEM['images'].values()})
    hashes['sdk/kernelcache.decompressed'] = KERNEL['kernel']['prelink']['kernelcache_sha256']
    hashes['voice/vendor_acdb/Forte_acdb_cal.acdb'] = voice['Forte_acdb_cal.acdb']
    hashes.update({'voice/packs/' + name + '.pack': route[2] for name, route in ROUTES.items()})
    qca = json.loads((DEVICE / 'firmware/bluetooth/manifest.json').read_text())
    hashes.update({'firmware/qca/' + name: spec['sha256'] for name, spec in qca['files'].items()})
    return hashes


def problems(full=False):
    if sys.version_info < (3, 11) or sys.platform != 'darwin':
        yield 'macOS and Python 3.11+ required'
    for name in ('git', 'xcrun', 'xcodebuild', 'codesign', 'dtc', 'mformat', 'mcopy',
                 'make', 'rsync', 'patch', 'plutil', 'tar', 'shasum', 'ar',
                 '/opt/homebrew/opt/llvm/bin/clang', '/opt/homebrew/opt/llvm/bin/llvm-objcopy',
                 '/opt/homebrew/opt/lld/bin/ld.lld'):
        if not shutil.which(name):
            yield 'missing tool: ' + name
    if shutil.which('xcrun'):
        for sdk in ('iphoneos', 'macosx'):
            if subprocess.run(['xcrun', '--sdk', sdk, '--show-sdk-path'], capture_output=True).returncode:
                yield 'missing Xcode SDK: ' + sdk
    rust = shutil.which('rustc', path=str(Path.home()/'.cargo/bin') + os.pathsep + os.environ['PATH'])
    if rust:
        proc = subprocess.run([rust, '+1.98.0', '--print', 'sysroot'], text=True, capture_output=True)
        if proc.returncode or not (Path(proc.stdout.strip()) / 'lib/rustlib/src/rust/library/vendor').is_dir():
            yield 'rustup toolchain install 1.98.0 --component rust-src'
    else:
        yield 'install rustup with Rust 1.98.0 and rust-src'
    for name, expected in sources().items():
        repo = DEVICE / name
        if not (repo / '.git').exists() or git(repo, 'rev-parse', 'HEAD') != expected:
            yield f'{name} needs {expected} (git submodule update --init --recursive)'
        elif full and git(repo, 'status', '--porcelain'):
            yield f'{name} has local changes'
    if full:
        if git(DEVICE, 'status', '--porcelain'):
            yield 'build from a clean board checkout'
        for key in ('MARBLE_SDX70','MARBLE_QCOM_BASEBAND','MARBLE_XIGUA','MARBLE_VOICE_DIR','MARBLE_DISPLAY_MODE'):
            if key in os.environ:
                yield 'unset local override: ' + key
    if not INPUTS.is_dir():
        yield f'provide MARBLE_INPUTS ({INPUTS}) as described in proprietary-files.txt'
        return
    for name in local_files():
        path = INPUTS / name
        if not (path.is_dir() if name.endswith('/') else path.is_file() and path.stat().st_size):
            yield 'missing input: ' + name
    if (INPUTS / 'board.json').is_file():
        try:
            storage()
        except (KeyError, ValueError, TypeError) as exc:
            yield f'board.json: {exc}'
    if full:
        for name, expected in required_hashes().items():
            path = INPUTS / name
            if not path.is_file() or digest(path) != expected:
                yield 'input hash mismatch: ' + name


def doctor(full=False):
    errors = list(problems(full))
    if errors:
        raise SystemExit('\n'.join(errors))
    print(f"marble · {SYSTEM['build']} · XNU {KERNEL['ipsw']['build']} · {INPUTS}")


def verify_graphics():
    from prepare_phone_resources import unpack_addon
    files = unpack_addon(BUILD / 'runtime/runtime.gpuaddon')
    name = 'addons/NativeAdrenoMetal.bundle/'
    bundle = BUILD / 'metal/NativeAdrenoMetal.bundle'
    subprocess.run(['codesign', '--verify', '--strict', bundle], check=True)
    plugin = files[name + 'NativeAdrenoMetal'][1]
    meta = json.loads(files[name + 'gpu-build.json'][1])
    rev = git(DEVICE / 'drivers/NativeMetal', 'rev-parse', '--short', 'HEAD')
    if meta['native_metal_commit'] != rev or plugin != (bundle / 'NativeAdrenoMetal').read_bytes():
        raise SystemExit('packaged NativeMetal differs from the selected driver')
    cache = files[name + 'air-cache.nmpack'][1]
    info = json.loads((BUILD / 'runtime/air-cache-system.json').read_text())
    host = BUILD / 'metal-host/nm_air_precompile'
    if digest(host) != info['compiler'] or hashlib.sha256(cache).hexdigest() != info['sha256']:
        raise SystemExit('AIR cache or host compiler checksum mismatch')
    magic, count, reserved = struct.unpack_from('<8sII', cache)
    if magic != b'NMAIRPK1' or reserved or not count or 16+48*count > len(cache):
        raise SystemExit('invalid AIR cache header')
    revisions = set()
    for i in range(count):
        key, offset, size = struct.unpack_from('<32sQQ', cache, 16+i*48)
        entry = cache[offset:offset+size]
        if (len(entry) != size or size < 128 or key != entry[64:96]
                or hashlib.sha256(entry[:96]+entry[128:]).digest() != entry[96:128]):
            raise SystemExit(f'invalid AIR cache entry {i}')
        _, version, abi, chip, payload, length = struct.unpack_from('<6I', entry)
        if (version, abi, chip, payload) != (13, 6, 0x07030002, size-128) or not 0 < length <= payload:
            raise SystemExit(f'AIR cache ABI mismatch at {i}')
        revisions.add(entry[128:128+length].split(b'-tpcap')[0])
    if len(revisions) != 1 or not all(next(iter(revisions)) in d for d in (plugin, host.read_bytes())):
        raise SystemExit('AIR compiler and driver versions differ')
    return shader_index(cache)


def shader_index(cache):
    count, = struct.unpack_from('<I', cache, 8)
    keys = sorted(cache[16 + i*48:48 + i*48] for i in range(count))
    return dict(count=count, keys_sha256=hashlib.sha256(b''.join(keys)).hexdigest())


def configuration(report):
    keys = ('usb_owner', 'enabled_cpu_affinities', 'panel_hz', 'gpu_abi',
            'hardware_dtb_sha256', 'storage_profile_sha256', 'dsp_sha256')
    return dict({key: report[key] for key in keys},
                boot_args_sha256=hashlib.sha256(report['boot_args'].encode()).hexdigest())


def compare_reference(current, reference):
    # Each boot image carries a freshly generated random seed.
    if current.get('dirty') is not False or reference.get('dirty') is not False:
        raise SystemExit('build comparison requires two clean source revisions')
    fields = ('device', 'modules', 'system', 'kernel', 'source_date_epoch',
              'inputs', 'xcode', 'ssh', 'configuration', 'shader_index')
    changed = [k for k in fields if k not in current or current[k] != reference.get(k)]
    if changed:
        raise SystemExit('build reference differs: ' + ', '.join(changed))
    if current['shader_pack'] != reference['shader_pack']:
        print('AIR payload hashes differ for matching shader keys')


def verify(reference=None):
    report = json.loads((OUTPUT / 'image.json').read_text())
    if report['system_build'] != SYSTEM['build'] or report['kernel_base'] != KERNEL['ipsw']['build']:
        raise SystemExit('image.json targets a different OS or kernel')
    image = OUTPUT / IMAGE
    if not 0 < image.stat().st_size <= BOARD['package']['boot_partition_bytes']:
        raise SystemExit('boot image size mismatch')
    for path, key in ((image, 'image_sha256'), (OUTPUT/'kernel.macho', 'kernel_sha256'),
                      (BUILD/'runtime/runtime.gpuaddon', 'addon_sha256'),
                      (BUILD/'runtime/owner.trustcache', 'owner_trust_cache_sha256')):
        if digest(path) != report[key]:
            raise SystemExit(f'checksum mismatch: {path.name}')
    lock = json.loads((OUTPUT / 'build.json').read_text())
    if lock['device'] != git(DEVICE, 'rev-parse', 'HEAD') or lock['modules'] != sources():
        raise SystemExit('image source revisions differ from checkout')
    if lock['image_sha256'] != report['image_sha256']:
        raise SystemExit('image and build reports differ')
    index = verify_graphics()
    if lock['configuration'] != configuration(report) or lock['shader_index'] != index:
        raise SystemExit('boot configuration or shader keys differ from build.json')
    if lock['shader_pack'] != digest(BUILD / 'runtime/air-cache-system.nmpack'):
        raise SystemExit('shader pack differs from build.json')
    if reference is not None:
        compare_reference(lock, json.loads(reference.read_text()))
    print(f"{report['image_sha256']}  {image.name}")


def record():
    report = json.loads((OUTPUT / 'image.json').read_text())
    save(OUTPUT / 'build.json', dict(device=git(DEVICE, 'rev-parse', 'HEAD'),
         modules=sources(), dirty=bool(git(DEVICE, 'status', '--porcelain')),
         system=SYSTEM['build'], kernel=KERNEL['ipsw']['build'],
         source_date_epoch=int(os.environ['SOURCE_DATE_EPOCH']),
         inputs={name: digest(INPUTS / name) for name in local_files()
                 if name.startswith(('firmware/', 'kernel/', 'mesa-', 'voice/', 'runtime/', 'ssh/'))
                 and not name.endswith('/')},
         configuration=configuration(report),
         shader_index=shader_index((BUILD / 'runtime/air-cache-system.nmpack').read_bytes()),
         shader_pack=digest(BUILD / 'runtime/air-cache-system.nmpack'),
         xcode=subprocess.check_output(['xcodebuild', '-version'], text=True).splitlines(),
         ssh=(INPUTS / 'ssh/id_ed25519.pub').is_file(), image_sha256=report['image_sha256']))
