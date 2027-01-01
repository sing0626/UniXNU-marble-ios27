"""Rebuild the XNU core with signing-ID NECP and edge stickiness patches."""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from target import DEVICE, XNU_16K_DIR, BUILD
from kernel_toolchain import relocate


def _compile_patched(out, src, patch, record, name):
    source = out / name
    shutil.copyfile(src, source)
    subprocess.run(['patch', '-s', '-F0', str(source), str(patch)], check=True)
    obj = out / (Path(name).stem + '.o')
    cmd = json.loads(record.read_text().strip().rstrip(','))
    args = [relocate(arg) for arg in cmd['arguments']]
    args[args.index(relocate(cmd['file']))] = str(source)
    args[args.index('-o') + 1] = str(obj)
    subprocess.run(args + ['-iquote', str(src.parent)], cwd=relocate(cmd['directory']), check=True)
    return obj


def network_core(archive):
    obj = archive.parent.parent
    necp_src = XNU_16K_DIR / 'source/bsd/net/necp.c'
    necp_patch = DEVICE / 'patches/network/necp-signing-id.patch'
    necp_rec = obj / 'bsd/RELEASE/necp.o.json'
    clutch_src = XNU_16K_DIR / 'source/osfmk/kern/sched_clutch.c'
    clutch_patch = DEVICE / 'patches/xnu-11417/marble-edge-stickiness.patch'
    clutch_rec = obj / 'osfmk/RELEASE/sched_clutch.o.json'
    trust_src = XNU_16K_DIR / 'source/bsd/kern/kern_trustcache.c'
    trust_inc = trust_src.with_name('appsync_trust.inc')
    trust_rec = obj / 'bsd/RELEASE/kern_trustcache.o.json'
    exec_src = XNU_16K_DIR / 'source/bsd/kern/kern_exec.c'
    exec_rec = obj / 'bsd/RELEASE/kern_exec.o.json'
    mac_src = XNU_16K_DIR / 'source/security/mac_file.c'
    mac_rec = obj / 'security/RELEASE/mac_file.o.json'
    vfs_src = XNU_16K_DIR / 'source/security/mac_vfs.c'
    vfs_rec = obj / 'security/RELEASE/mac_vfs.o.json'
    filelist = obj / 'ltolink.filelist'
    exports = obj / 'justlto_all.exp'
    out = BUILD / 'network-core'
    out.mkdir(exist_ok=True)
    core = out / archive.name
    inputs = [necp_src, necp_patch, necp_rec, clutch_src, clutch_patch, clutch_rec,
              trust_src, trust_inc, trust_rec, exec_src, exec_rec,
              mac_src, mac_rec, vfs_src, vfs_rec, filelist, exports, archive, __file__]
    if core.exists() and all(Path(f).stat().st_mtime_ns < core.stat().st_mtime_ns for f in inputs):
        return core
    necp_obj = _compile_patched(out, necp_src, necp_patch, necp_rec, 'necp.c')
    clutch_obj = _compile_patched(out, clutch_src, clutch_patch, clutch_rec, 'sched_clutch.c')
    # The core archive contains a merged LTO object, not individual C objects.
    # Recompile the prepared XNU trust source and substitute it before LTO;
    # changing appsync_trust.inc alone would otherwise reuse stale kernel code.
    trust_obj = out / 'kern_trustcache.o'
    trust_cmd = json.loads(trust_rec.read_text().strip().rstrip(','))
    trust_args = [relocate(arg) for arg in trust_cmd['arguments']]
    trust_args[trust_args.index(relocate(trust_cmd['file']))] = str(trust_src)
    trust_args[trust_args.index('-o') + 1] = str(trust_obj)
    subprocess.run(trust_args, cwd=relocate(trust_cmd['directory']), check=True)
    # The exec-time MAC label carve-out lives in kern_exec.c; compile it here
    # and substitute the fresh object so the LTO merge carries the change.
    exec_obj = out / 'kern_exec.o'
    exec_cmd = json.loads(exec_rec.read_text().strip().rstrip(','))
    exec_args = [relocate(arg) for arg in exec_cmd['arguments']]
    exec_args[exec_args.index(relocate(exec_cmd['file']))] = str(exec_src)
    exec_args[exec_args.index('-o') + 1] = str(exec_obj)
    subprocess.run(exec_args, cwd=relocate(exec_cmd['directory']), check=True)
    # The executable-mapping carve-out lives in security/mac_file.c.
    mac_obj = out / 'mac_file.o'
    mac_cmd = json.loads(mac_rec.read_text().strip().rstrip(','))
    mac_args = [relocate(arg) for arg in mac_cmd['arguments']]
    mac_args[mac_args.index(relocate(mac_cmd['file']))] = str(mac_src)
    mac_args[mac_args.index('-o') + 1] = str(mac_obj)
    subprocess.run(mac_args, cwd=relocate(mac_cmd['directory']), check=True)
    # The exec carve-out lives in security/mac_vfs.c.
    vfs_obj = out / 'mac_vfs.o'
    vfs_cmd = json.loads(vfs_rec.read_text().strip().rstrip(','))
    vfs_args = [relocate(arg) for arg in vfs_cmd['arguments']]
    vfs_args[vfs_args.index(relocate(vfs_cmd['file']))] = str(vfs_src)
    vfs_args[vfs_args.index('-o') + 1] = str(vfs_obj)
    subprocess.run(vfs_args, cwd=relocate(vfs_cmd['directory']), check=True)
    files = [relocate(line) for line in filelist.read_text().splitlines()]
    trust_input = str(trust_rec.with_suffix(''))
    if files.count(trust_input) != 1:
        raise ValueError('Expected exactly one kern_trustcache LTO input')
    files[files.index(str(necp_rec.with_suffix('')))] = str(necp_obj)
    files[files.index(str(clutch_rec.with_suffix('')))] = str(clutch_obj)
    files[files.index(trust_input)] = str(trust_obj)
    exec_input = str(exec_rec.with_suffix(''))
    if files.count(exec_input) != 1:
        raise ValueError('Expected exactly one kern_exec LTO input')
    files[files.index(exec_input)] = str(exec_obj)
    mac_input = str(mac_rec.with_suffix(''))
    if files.count(mac_input) != 1:
        raise ValueError('Expected exactly one mac_file LTO input')
    files[files.index(mac_input)] = str(mac_obj)
    vfs_input = str(vfs_rec.with_suffix(''))
    if files.count(vfs_input) != 1:
        raise ValueError('Expected exactly one mac_vfs LTO input')
    files[files.index(vfs_input)] = str(vfs_obj)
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
