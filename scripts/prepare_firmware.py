#!/usr/bin/env python3
"""Stage locked firmware projects for optional EDK II development."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from marble_sources import DEVICE, copy_sources
from target import BUILD, WORKSPACE


def checkout(record, tree, cache):
    relative = Path(record['local']).relative_to('firmware/source')
    revision = record['upstream_commit']
    repo = cache / revision
    if not repo.is_dir():
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            subprocess.run(['git', 'init', '-q', tmp], check=True)
            subprocess.run(['git', '-C', tmp, 'fetch', '--no-tags', '--depth=1',
                            record['upstream_url'], revision], check=True)
            Path(tmp).rename(repo)
    dest = tree / relative
    dest.mkdir(parents=True, exist_ok=True)
    # Only marble's device blobs belong in the build tree.
    paths = ['marble'] if relative == Path('Binaries') else []
    with tempfile.TemporaryFile() as archive:
        subprocess.run(['git', '-C', repo, 'archive', revision, *paths], stdout=archive, check=True)
        archive.seek(0)
        subprocess.run(['tar', '-xf', '-', '-C', dest], stdin=archive, check=True)


def link(path, target):
    if path.is_symlink():
        path.unlink()
    path.symlink_to(target.resolve(), target_is_directory=target.is_dir())


def prepare():
    platform = DEVICE / 'firmware'
    tools = Path(os.environ.get('MARBLE_EDK_TOOLS', WORKSPACE / 'tools/marble-build'))
    cache = BUILD / 'firmware/repos'
    cache.mkdir(parents=True, exist_ok=True)
    tree = BUILD / 'firmware/tree'
    if not tree.exists():
        with tempfile.TemporaryDirectory(dir=tree.parent) as tmp:
            for record in json.loads((platform / 'source_origins.json').read_text())['sources']:
                checkout(record, Path(tmp), cache)
            Path(tmp).rename(tree)
    copy_sources(platform / 'source', tree)
    nasm = shutil.which('nasm')
    if nasm:
        link(tree / 'Platforms/Xiaomi/marblePkg/HostTools/nasm', Path(nasm))
    for name in ('bin', 'venv'):
        link(platform / name, tools / name)
    link(platform / 'Mu-Silicium', tree)
    for name in ('marble_live.dtb', 'marble_live.dts'):
        link(platform / name, platform / 'inputs' / name)
    return platform


if __name__ == '__main__':
    print(prepare())
