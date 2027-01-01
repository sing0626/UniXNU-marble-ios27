#!/usr/bin/env python3
"""marble 开发版构建与 RootStage 启动工具。"""
import argparse
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import time

from target import BUILD, IMAGE, OUTPUT, SYSTEM, WORKSPACE

PACKAGE = BUILD / 'package'
SCRIPTS = Path(__file__).resolve().parent
PYTHON = WORKSPACE / 'tools/marble-build/venv/bin/python'
if not PYTHON.is_file():
    PYTHON = Path(sys.executable)


def status():
    print(f"marble 开发版 · iOS {SYSTEM['version']} · RootStage")
    if (OUTPUT / IMAGE).is_file():
        print('启动镜像', OUTPUT / IMAGE)
        print('内核', OUTPUT / 'kernel.macho')
    else:
        print('构建命令  ./marble build')


def fastboot_devices(timeout=8):
    lines = subprocess.check_output(['fastboot', 'devices'], text=True, timeout=timeout).splitlines()
    return [line.split()[0] for line in lines if line.strip()]


def fastboot_var(serial, key, timeout=4):
    info = subprocess.check_output(['fastboot', '-s', serial, 'getvar', key], stderr=subprocess.STDOUT,
                                   text=True, timeout=timeout)
    for line in info.splitlines():
        if line.startswith(key + ':'):
            return line.partition(':')[2].strip()
    raise RuntimeError(f'Fastboot 缺少 {key} 响应')


def bootloader(from_apple=False):
    """Match the installed board. RootUsb checks the RootStage2 protocol."""
    from adt import read_adt
    from target import INPUTS
    tree, _ = read_adt((INPUTS / 'identity.adt').read_bytes())
    chosen = next(n[0] for n in tree[1] if n[0].get('name') == b'chosen\0')
    serial = format(int.from_bytes(chosen['unique-chip-id'], 'little'), 'x')
    if from_apple:
        subprocess.run([PYTHON, SCRIPTS / 'apple_restart.py'], check=True)
    elif serial not in fastboot_devices():
        subprocess.run([PYTHON, SCRIPTS / 'root_control.py', 'reboot-bootloader'], check=True)
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if serial in fastboot_devices():
            if fastboot_var(serial, 'product') != 'marble' or fastboot_var(serial, 'is-userspace') != 'no':
                raise SystemExit('请连接 marble 引导加载器 Fastboot')
            return serial
        time.sleep(0.25)
    raise SystemExit('连接 marble Fastboot 超时')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action')
    sub.add_parser('status', help='显示开发版镜像路径')
    sub.add_parser('build', help='编译内核、NativeMetal 和系统服务，生成开发版镜像')
    check = sub.add_parser('doctor', help='检查构建环境、子模块和本机资源')
    check.add_argument('--full', action='store_true', help='核对固定哈希、工作树和本机覆盖项')
    verify_cmd = sub.add_parser('verify', help='核对镜像、内核、运行资源及源码版本')
    verify_cmd.add_argument('--reference', type=Path, help='核对参考 build.json 中的构建配置和着色器键')
    loader = sub.add_parser('bootloader', help='从 RootStage 进入引导加载器 Fastboot')
    boot = sub.add_parser('boot', help='通过 Fastboot 临时启动开发版')
    for command in (loader, boot):
        command.add_argument('--from-apple', action='store_true', help='通过配对的 Apple USB 重启并等待 RootStage 固件返回')
    d = sub.add_parser('debug', help='查看连接、检查进程、接收和归档 Apple 系统日志')
    d.add_argument('task', nargs='?', choices=('status', 'probe', 'follow', 'archive'), default='status')
    d.add_argument('--via', choices=('auto', 'usb', 'wifi'), default='auto')
    d.add_argument('--kernel', action='store_true', help='筛选内核消息')
    d.add_argument('--seconds', type=int, default=0, help='跟踪时长或归档回溯秒数，默认持续跟踪或回溯 120 秒')
    d.add_argument('--output', type=Path, help='接收日志归档的新文件路径')
    args = parser.parse_args()
    if args.action in (None, 'status'):
        return status()
    if args.action == 'doctor':
        from marble_release import doctor
        return doctor(args.full)
    if args.action == 'verify':
        from marble_release import verify
        return verify(args.reference)
    if args.action == 'debug':
        from marble_debug import debug
        if args.task in ('follow', 'archive'):
            import signal

            # Unwind the capture context even when the terminal closes or
            # a supervisor stops just the parent of idevicesyslog.
            def stop_capture(signum, frame):
                raise SystemExit(128 + signum)

            for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
                signal.signal(signum, stop_capture)
        return debug(args, PACKAGE, fastboot_devices, fastboot_var)
    BUILD.mkdir(parents=True, exist_ok=True)
    with (BUILD / 'marble.lock').open('a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        if args.action == 'build':
            from marble_release import doctor, record, verify, git
            from target import DEVICE
            os.environ.setdefault('SOURCE_DATE_EPOCH', git(DEVICE, 'show', '-s', '--format=%ct', 'HEAD'))
            os.environ['TZ'] = 'UTC'
            os.environ['ZERO_AR_DATE'] = '1'
            doctor()
            from build_device import build
            build()
            record()
            return verify()
        if not (OUTPUT / IMAGE).is_file():
            raise SystemExit('请运行 ./marble build')
        serial = bootloader(args.from_apple)
        if args.action == 'boot':
            subprocess.run(['fastboot', '-s', serial, 'boot', OUTPUT / IMAGE], check=True)
        else:
            print('Fastboot', serial)


if __name__ == '__main__':
    main()
