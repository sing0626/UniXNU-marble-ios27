"""Install the board's public-key-only development shell when provisioned locally."""
import hashlib
import plistlib
import shutil
import subprocess
from target import BUILD, DEVICE, INPUTS, IOS_TARGET, PAGE_SIZE, digest


def install_ssh(files, cache, hashes):
    from marble_native_metal import sign_binary
    source = INPUTS / 'ssh'
    public = source / 'id_ed25519.pub'
    if not public.is_file():
        return
    key = public.read_text().strip()
    if '\n' in key or not key.startswith('ssh-ed25519 '):
        raise ValueError('Expected one Ed25519 development key')
    subprocess.run(['ssh-keygen', '-lf', public], check=True, stdout=subprocess.DEVNULL)
    builder = DEVICE / 'scripts/build_marble_ssh.sh'
    patch = DEVICE / 'patches/dropbear-2025.89-marble.patch'
    archives = [source / 'dropbear.tar.bz2', source / 'dash.tar.gz']
    version = hashlib.sha256((IOS_TARGET + ''.join(map(digest, [builder, patch, *archives]))).encode()).hexdigest()
    build = BUILD / 'ssh' / version
    programs = {'marble-dropbear': build / 'dropbear-2025.89/dropbear',
                'marble-ssh-shell': build / 'dash-0.5.12/src/dash'}
    if not all(p.is_file() for p in programs.values()):
        if build.exists():
            shutil.rmtree(build)
        build.parent.mkdir(exist_ok=True)
        subprocess.run(['bash', builder, build, *archives], check=True)
    for name, path in programs.items():
        hashes.add(bytes.fromhex(sign_binary(path, 'org.unixnu.' + name, pagesize=PAGE_SIZE)))
        files['bin/' + name] = (0o755, path.read_bytes())
    files['bin/marble-ssh-keys/authorized_keys'] = (0o600, (key + '\n').encode())
    label = 'org.unixnu.marble.ssh'
    job = dict(Label=label, UserName='root', GroupName='wheel', RunAtLoad=True,
               KeepAlive=True, ThrottleInterval=10, ProcessType='Interactive',
               ProgramArguments=['/usr/libexec/marble-dropbear', '-F', '-R', '-s',
                                 '-p', '0.0.0.0:2222', '-D', '/usr/libexec/marble-ssh-keys',
                                 '-P', '/private/var/run/marble-dropbear.pid'])
    files['daemons/' + label + '.plist'] = (0o644, plistlib.dumps(job))
    cache['LaunchDaemons']['/System/Library/LaunchDaemons/' + label + '.plist'] = job

    slotd_src = INPUTS / 'marble-slotd'
    if slotd_src.is_file():
        slotd_work = BUILD / 'slotd' / 'marble-slotd'
        slotd_work.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(slotd_src, slotd_work)
        hashes.add(bytes.fromhex(sign_binary(slotd_work, 'org.unixnu.marble.slotd', pagesize=PAGE_SIZE)))
        files['bin/marble-slotd'] = (0o755, slotd_work.read_bytes())
        slotd_label = 'org.unixnu.marble.slotd'
        slotd_job = dict(Label=slotd_label, UserName='root', GroupName='wheel',
                         RunAtLoad=True, KeepAlive=True, ThrottleInterval=10,
                         ProcessType='Background',
                         ProgramArguments=['/usr/libexec/marble-slotd'])
        files['daemons/' + slotd_label + '.plist'] = (0o644, plistlib.dumps(slotd_job))
        cache['LaunchDaemons']['/System/Library/LaunchDaemons/' + slotd_label + '.plist'] = slotd_job
