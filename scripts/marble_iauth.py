"""Install the iauth (tiann/iauth) Apple Account compatibility layer.

Stages the prebuilt iauth v0.8.2 payload from the workspace's iauth-port
output into the runtime addon and registers its three LaunchDaemons:

  * AuthCompat.dylib + AuthCompat.plist go to ``appsync/lib`` so the
    existing ``appsync=1`` bindfs branch mounts them at /usr/lib, matching
    the DYLD_INSERT_LIBRARIES=/usr/lib/AuthCompat.dylib path that the
    kernel policy (MarbleUiPolicy27.c) injects for iauth executables.
    AuthCompat.dylib is re-signed here and its cdhash is added to the
    owner trust cache: the dylib is loaded by AMFI-validated processes,
    so an untrusted cdhash is rejected exactly like an untrusted daemon.
  * idroid-{anisetted,fairplayd,nacd,auth-selftest} are written to BOTH
    ``appsync/libexec`` and ``bin``.  Both directories are union-mounted
    over /usr/libexec (appsync=1 and marble-wifi-service=1), and older
    d83 images left idroid-* copies in ``bin`` (Data persists across
    boots).  The wifi_service mount is created after the appsync mount,
    so a stale bin/idroid-* shadows the new appsync/libexec copy and
    AMFI rejects it (cdhash not in the current trust cache).  Writing the
    freshly signed bytes to both paths makes either union order resolve
    to the trusted binary.
  * The payload LaunchDaemon plists reference /var/jb (absent on this
    board), so jobs are rebuilt with /usr/libexec program paths plus the
    IDROID_JB_ROOT=/private/var/iauth environment the daemons expect.

The upstream iauth release ships no prebuilt iAuth.ipa; the importer app
(AppleAuthImporter.app) is not staged — daemon + AuthCompat coverage is
the critical path for the Apple Account verification flow.
"""
import plistlib
from pathlib import Path

from target import WORKSPACE, PAGE_SIZE

PAYLOAD = WORKSPACE / 'work/iauth-port/out/payload'

# name -> (addon path, executable)
_DAEMONS = {
    'dev.idroid.ext.anisetted': ('idroid-anisetted', '6969'),
    'dev.idroid.ext.fairplayd': ('idroid-fairplayd', '6968'),
    'dev.idroid.ext.nacd': ('idroid-nacd', '19836'),
}


def install_iauth(files, cache, hashes):
    from marble_native_metal import sign_binary

    tweak = PAYLOAD / 'usr/lib/TweakInject'
    dylib = tweak / 'AuthCompat.dylib'
    plist = tweak / 'AuthCompat.plist'
    for source in (dylib, plist):
        if not source.is_file():
            raise FileNotFoundError(f'Missing iauth payload: {source}')
    hashes.add(bytes.fromhex(sign_binary(dylib, 'dev.idroid.ext.authcompat',
                                         pagesize=PAGE_SIZE)))
    files['appsync/lib/AuthCompat.dylib'] = (0o755, dylib.read_bytes())
    files['appsync/lib/AuthCompat.plist'] = (0o644, plist.read_bytes())

    for job_name, (binary, port) in sorted(_DAEMONS.items()):
        source = PAYLOAD / 'usr/libexec' / binary
        if not source.is_file():
            raise FileNotFoundError(f'Missing iauth payload: {source}')
        hashes.add(bytes.fromhex(sign_binary(source, job_name, pagesize=PAGE_SIZE)))
        data = source.read_bytes()
        files['appsync/libexec/' + binary] = (0o755, data)
        files['bin/' + binary] = (0o755, data)
        job = dict(Label=job_name, UserName='root', RunAtLoad=True, KeepAlive=True,
                   EnvironmentVariables={'IDROID_JB_ROOT': '/private/var/iauth'},
                   ProgramArguments=['/usr/libexec/' + binary, '--port', port])
        files['daemons/' + job_name + '.plist'] = (0o644, plistlib.dumps(job))
        cache['LaunchDaemons']['/System/Library/LaunchDaemons/' + job_name + '.plist'] = job

    selftest = PAYLOAD / 'usr/libexec/idroid-auth-selftest'
    if selftest.is_file():
        hashes.add(bytes.fromhex(sign_binary(selftest, 'dev.idroid.auth-selftest',
                                             pagesize=PAGE_SIZE)))
        data = selftest.read_bytes()
        files['appsync/libexec/idroid-auth-selftest'] = (0o755, data)
        files['bin/idroid-auth-selftest'] = (0o755, data)

    jbtool = PAYLOAD / 'usr/libexec/marble-jbtool'
    if jbtool.is_file():
        jb_ent = PAYLOAD / 'usr/libexec/marble-jbtool.entitlements'
        hashes.add(bytes.fromhex(sign_binary(jbtool, 'org.unixnu.marble.jbtool',
                                             pagesize=PAGE_SIZE,
                                             entitlements=jb_ent if jb_ent.is_file() else None)))
        data = jbtool.read_bytes()
        files['appsync/libexec/marble-jbtool'] = (0o755, data)
        files['bin/marble-jbtool'] = (0o755, data)
        # Root launchd helper: started by launchd directly, outside the SSH
        # session's process tree. It logs fixed status tokens describing
        # whether a launchd-started daemon can mmap/exec under /var/jb.
        job_label = 'org.unixnu.marble.jbd'
        job = dict(Label=job_label, UserName='root', RunAtLoad=True, KeepAlive=False,
                   ProgramArguments=['/usr/libexec/marble-jbtool', 'daemon-probe',
                                     '/private/var/tmp/marble-jbd.log'])
        files['daemons/' + job_label + '.plist'] = (0o644, plistlib.dumps(job))
        cache['LaunchDaemons']['/System/Library/LaunchDaemons/' + job_label + '.plist'] = job

    # Irisin (rootless package manager) ships its own root daemon; stock
    # launchd never reads /var/jb/Library/LaunchDaemons, so register the same
    # job here with its Mach service.
    irisind_label = 'wiki.qaq.irisind'
    irisind = dict(Label=irisind_label, UserName='root', RunAtLoad=True, KeepAlive=True,
                   AbandonProcessGroup=True, ProcessType='Background', Umask=18,
                   EnvironmentVariables={'DISABLE_TWEAKS': '1'},
                   MachServices={'wiki.qaq.irisin.service': True},
                   ProgramArguments=['/var/jb/usr/libexec/irisind'])
    files['daemons/' + irisind_label + '.plist'] = (0o644, plistlib.dumps(irisind))
    cache['LaunchDaemons']['/System/Library/LaunchDaemons/' + irisind_label + '.plist'] = irisind
    if jb_ent.is_file():
        files['appsync/libexec/marble-jbtool.entitlements'] = (0o644, jb_ent.read_bytes())
    ldid = PAYLOAD / 'usr/libexec/marble-ldid'
    if ldid.is_file():
        hashes.add(bytes.fromhex(sign_binary(ldid, 'org.unixnu.marble.ldid',
                                             pagesize=PAGE_SIZE,
                                             entitlements=jb_ent if jb_ent.is_file() else None)))
        data = ldid.read_bytes()
        files['appsync/libexec/marble-ldid'] = (0o755, data)
        files['bin/marble-ldid'] = (0o755, data)
