"""Build the marble board sources with the kernel SDK and ABI bindings."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sys
from pathlib import Path
import subprocess

import kernel_toolchain as k
from target import SDK as ROOT, DEVICE, BUILD, SYSTEM
from marble_gpu_sources import gpu_sources
from marble_panel_commands import generate

OUT = BUILD/'kernel'
PKG = DEVICE/'package'
SRC = DEVICE/'drivers'
IRIS = SRC/'QcomIris'
LINUX = IRIS/'deps/linux/drivers/media/platform/qcom/iris'
BOOT = ROOT/'marble-boot/obj'
STORAGE = ROOT/'marble-storage/obj'
LATE = {'MarbleBattery', 'MarbleBootWatchdog', 'MarbleUsb', 'NativeHomeInput',
        'MarbleWifiNet', 'NativeAES', 'NativeKeyStoreEvents', 'MarbleRootDisk',
        'IOBlockStorageDevice', 'VtParavirt', 'coachz_baseband', 'MarbleCodecDevice'}
INCLUDES = [PKG/'MarblePkg/Include', SRC/'ArmSmmu4K', SRC/'Ath12kWifi/include',
            SRC/'QcomGeniSpi', SRC/'QcaBluetooth/include', SRC/'QcaBluetooth/src',
            SRC/'QcaBluetooth/shim', SRC/'QcaBluetooth/out/linux',
            IRIS/'include', IRIS/'shim', IRIS/'kernel', LINUX]


def board_sources():
    subprocess.run([sys.executable, IRIS/'tools/fetch-sources.py'], check=True)
    subprocess.run([sys.executable, SRC/'QcaBluetooth/tools/prepare-linux.py'], check=True)
    qbt = SRC/'QcaBluetooth'
    bluetooth_sources = [
        PKG/'MarbleBluetooth.cpp', PKG/'MarbleBluetoothFirmware.c',
        qbt/'src/qbt_core.c', qbt/'src/qbt_linux.c', qbt/'src/qbt_geni.c',
        qbt/'src/qbt_transport.c', qbt/'out/linux/btqca.c',
    ]
    bluetooth_records = dict.fromkeys(source.name for source in bluetooth_sources)
    has_display_helpers = False
    for record in sorted(BOOT.glob('*.command.json')):
        old = Path(json.loads(record.read_text())['source'])
        group = old.parent.name
        source = PKG/old.name
        if group == 'generated':
            source = OUT/old.name
        elif group == 'audio':
            source = PKG/group/old.name
        elif group != 'marble':
            source = SRC/group/old.name
        if old.stem == 'NativeLegacyDisplayHelpers':
            has_display_helpers = True
            source = PKG/old.name
            yield record, source
            continue
        if old.stem == 'MarbleCpuPowerProfile':
            source = PKG/'MarbleCpuSleep.c'
        # These units are compiled explicitly by build_device or returned by
        # prepare_cellular; their SDK records still point at the old checkout.
        if old.stem in ('ArmCpu27', 'MarbleExecutableDirectory27', 'coachz_baseband',
                        'MarbleModem', 'MarbleCodecDevice', 'MarbleIpaFirmware',
                        'MarbleBluetoothDisabled'):
            continue
        if old.name in bluetooth_records:
            bluetooth_records[old.name] = record
            continue
        if old.stem.startswith('qbt_'):
            source = SRC/'QcaBluetooth/src'/old.name
        elif old.stem == 'btqca':
            source = SRC/'QcaBluetooth/out/linux'/old.name
        if old.stem == 'MarbleUiPolicy27':
            source = PKG/'runtime/MarbleUiPolicy27.c'
        elif group.endswith(('-runtime', '-display', '-ioav')) or old.stem in ('MarbleSurfaceClock', 'MarbleSystemOS', 'MarbleUiPolicy'):
            continue
        yield record, source
    # Older SDKs ship a prebuilt helper without a compilation record.
    if not has_display_helpers:
        yield None, PKG/'NativeLegacyDisplayHelpers.cpp'
    for source in bluetooth_sources:
        yield bluetooth_records[source.name], source
    for name in ('MarblePerfHud.cpp', 'MarbleVrr.cpp', 'MarbleSsc.c', 'MarbleVideoCc.c', 'MarbleAppsSmmu.c', 'MarbleVideoFirmware.c',
                 'MarbleVideo.cpp', 'MarbleVideoToolbox.cpp'):
        yield None, PKG/name
    yield None, LINUX/'iris_vpu_buffer.c'
    for name in ('IrisBuffers', 'IrisCore', 'IrisHfi', 'IrisIova', 'IrisMmu', 'IrisSession', 'IrisSystem', 'IrisVpu'):
        yield None, IRIS/'src'/(name + '.c')
    for name in ('IrisMedia', 'VtHost', 'VtParavirt'):
        yield None, IRIS/'kernel'/(name + '.cpp')


def compile_unit(pair, cellular, incremental=False):
    record, source = pair
    if not record:
        record = BOOT/('MarbleMetal.command.json' if source.suffix == '.c' else 'MarbleDisplay.command.json')
    flags = ['-I'+str(folder) for folder in INCLUDES] + ['-I'+str(OUT)]
    if source.stem in ('MarbleBacklight', 'MarbleQrtr', 'MarbleAdsp', 'MarbleSsc', 'NativeHomeInput', 'MarbleHid18'):
        flags += ['-DMARBLE_ALS_BRIDGE=1']
    qcom, slots = cellular
    flags += ['-I'+str(folder) for folder in (PKG, PKG/'audio', qcom/'baseband', qcom/'ipa', source.parent)]
    if source.stem == 'MarbleUiPolicy27' and SYSTEM['build'] == '24C101':
        flags.append('-DMARBLE_CACHE_24C101=1')
    if source.stem == 'MarbleRuntime18':
        flags.append('-DMARBLE_CELLULAR=1')
    if source.stem == 'MarbleAudio':
        flags += ['-DMARBLE_VOICE_INPUTS=1', '-Oz']
    if source.stem == 'coachz_baseband':
        flags += ['-DCBS_CHIP_ID=0x001FE0E1u', '-Oz']
    if source.stem.startswith(('MarbleBluetooth', 'qbt_', 'btqca')):
        flags += ['-Oz']
    if source.stem == 'btqca' and record.stem == 'MarbleMetal.command':
        flags.append('-Wno-error=sign-compare')
    if source.stem == 'MarbleCodecDevice':
        return k.compile_source(record, source, flags, late_init=True, audio_slots=slots, incremental=incremental)
    if source.stem == 'MarbleBootWatchdog':
        flags += ['-Dmarble_original_watchdog_start=marble_original_watchdog_initialize']
    if source.is_relative_to(IRIS) or source.stem.startswith('MarbleVideo'):
        flags += ['-Wno-error']
    return k.compile_source(record, source, flags, source.stem in LATE, incremental=incremental)


def archive_replace(target, objects):
    if not objects:
        return
    if target.is_file():
        members = set(subprocess.check_output(['ar', 't', target], text=True).splitlines())
        stale = []
        if 'MarbleBluetoothDisabled.o' in members and any(Path(obj).name == 'MarbleBluetooth.o' for obj in objects):
            stale.append('MarbleBluetoothDisabled.o')
        for obj in objects:
            name = Path(obj).name
            alt = name[:-7] + '.o' if name.endswith('.late.o') else name[:-2] + '.late.o'
            if alt in members:
                stale.append(alt)
        if stale:
            subprocess.run(['ar', 'd', target, *stale], check=True)
    objects = list({Path(o).name: o for o in objects}.values())
    subprocess.run(['ar', 'rcs', target, *objects], check=True)


def prepare_cellular(out, voice_dir):
    import build_ioaudio as audio
    import audio_abi as abi
    from marble_xigua import prepare_bridge, qcom_source
    qcom = qcom_source()
    extra_units = []
    bridge = prepare_bridge(qcom, out)
    from prepare_marble_voice import header
    voice = Path(voice_dir).resolve()
    from prepare_marble_speaker import speaker_header, feedback_header
    speaker_header(voice.parent/'vendor_acdb', out/'MarbleSpeakerInputs.inc')
    feedback_header(voice.parent/'vendor_acdb', out/'MarbleFeedbackInputs.inc')
    inc = out/'MarbleVoiceInputs.inc'
    header(voice/'single.pack', inc, voice)
    audio.prepare(out)
    slots = audio.stock(abi.Collection(abi.DEFAULT_KERNELCACHE), abi.derive_class)
    extra_units.extend((None, PKG/name) for name in ('MarbleModem.cpp', 'MarbleCodecDevice.cpp', 'MarbleIpaFirmware.c'))
    extra_units.append((None, bridge))
    extra_units.append((None, bridge.parent.parent / 'transport' / 'MarbleSdxQrtr.c'))
    return extra_units, (qcom, slots), audio, abi
