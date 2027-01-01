#!/usr/bin/env python3
"""Copy marble's shared sources into a build directory."""
import argparse
from pathlib import Path

from target import BUILD
from marble_sources import stage_shared_stack, stage_shared


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    output = (args.output or BUILD / 'sources').resolve()
    output.mkdir(parents=True, exist_ok=True)
    stage_shared_stack(output / 'stack')
    for name in ('XnuPrelink', 'RamBlock', 'SoftwareAES', 'AppleKeyStoreState', 'GopFramebuffer'):
        stage_shared(name, output / ('NativeRamBlock' if name == 'RamBlock' else name))
    print(output)


if __name__ == '__main__':
    main()
