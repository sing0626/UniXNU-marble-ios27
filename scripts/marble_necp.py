"""Rebuild the XNU core with signing-ID NECP and edge stickiness patches."""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from target import DEVICE, XNU_16K_DIR, BUILD


def _compile_patched(out, src, patch, record, name):
    source = out / name
    shutil.copyfile(src, source)
    subprocess.run(['patch', '-s', '-F0', str(source), str(patch)], check=True)
    obj = out / (Path(name).stem + '.o')
    cmd = json.loads(record.read_text().strip().rstrip(','))
    args = list(cmd['arguments'])
    args[args.index(cmd['file'])] = str(source)
    args[args.index('-o') + 1] = str(obj)
    subprocess.run(args + ['-iquote', str(src.parent)], cwd=cmd['directory'], check=True)
    return obj


def network_core(archive):
    obj = archive.parent.parent
    necp_src = XNU_16K_DIR / 'source/bsd/net/necp.c'
    necp_patch = DEVICE / 'patches/network/necp-signing-id.patch'
    necp_rec = obj / 'bsd/RELEASE/necp.o.json'
    clutch_src = XNU_16K_DIR / 'source/osfmk/kern/sched_clutch.c'
    clutch_patch = DEVICE / 'patches/xnu-11417/marble-edge-stickiness.patch'
    clutch_rec = obj / 'osfmk/RELEASE/sched_clutch.o.json'
    filelist = obj / 'ltolink.filelist'
    exports = obj / 'justlto_all.exp'
    out = BUILD / 'network-core'
    out.mkdir(exist_ok=True)
    core = out / archive.name
    inputs = [necp_src, necp_patch, necp_rec, clutch_src, clutch_patch, clutch_rec,
              filelist, exports, archive, __file__]
    if core.exists() and all(Path(f).stat().st_mtime_ns < core.stat().st_mtime_ns for f in inputs):
        return core
    necp_obj = _compile_patched(out, necp_src, necp_patch, necp_rec, 'necp.c')
    clutch_obj = _compile_patched(out, clutch_src, clutch_patch, clutch_rec, 'sched_clutch.c')
    files = filelist.read_text().splitlines()
    files[files.index(str(necp_rec.with_suffix('')))] = str(necp_obj)
    files[files.index(str(clutch_rec.with_suffix('')))] = str(clutch_obj)
    (out / 'objects').write_text('\n'.join(files) + '\n')
    lto = out / 'justlto_new.o'
    subprocess.run(['xcrun', 'clang++', '-arch', 'arm64e', '-miphoneos-version-min=27.2',
                    '-nostdlib', '-r', 'nonlto.o', '-Wl,-filelist,' + str(out / 'objects'),
                    '-Wl,-mllvm,-inline-threshold=100', '-Wl,-exported_symbols_list,' + str(exports),
                    '-Wl,-object_path_lto,' + str(lto), '-o', str(out / 'linked.o')], cwd=obj, check=True)
    tmp = out / 'core.tmp.a'
    replaced = {'justlto.o', 'version.o', 'lastkerneldataconst.o'}
    with tempfile.TemporaryDirectory(dir=out) as td:
        subprocess.run(['xcrun', 'ar', 'x', str(archive)], cwd=td, check=True)
        members = sorted(path for path in Path(td).iterdir()
                         if path.name != '__.SYMDEF' and path.name not in replaced)
        if tmp.exists():
            tmp.unlink()
        subprocess.run(['xcrun', 'ar', 'qc', str(tmp), *map(str, members)], check=True)
    subprocess.run(['xcrun', 'ar', 'r', str(tmp), str(lto)], check=True)
    subprocess.run(['xcrun', 'ranlib', str(tmp)], check=True)
    tmp.replace(core)
    return core
