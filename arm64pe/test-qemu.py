#!/usr/bin/env python3
"""Boot a --selftest image under ARM64 UEFI with disposable disks only."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('--qemu', default='qemu-system-aarch64')
    parser.add_argument('--firmware', type=Path, default=Path('/usr/share/AAVMF/AAVMF_CODE.fd'))
    parser.add_argument('--variables', type=Path, default=Path('/usr/share/AAVMF/AAVMF_VARS.fd'))
    parser.add_argument('--timeout', type=int, default=240)
    parser.add_argument('--acpi', choices=('on', 'off'), default='on', help='off tests firmware DTB instead')
    parser.add_argument('--log', type=Path, required=True, help='new serial log file; never overwritten')
    args = parser.parse_args()
    if not args.image.is_file() or not args.firmware.is_file() or not args.variables.is_file():
        parser.error('Image and both firmware files must be regular files.')
    manifest = json.loads(args.image.with_name('build.json').read_text())
    if manifest.get('selftest') is not True:
        parser.error('Refusing a non-selftest image; build with --selftest.')
    if args.log.exists():
        parser.error('Log file already exists.')
    with tempfile.TemporaryDirectory(prefix='arm64pe-qemu-') as directory:
        work = Path(directory)
        variables = work / 'vars.fd'
        shutil.copyfile(args.variables, variables)
        disks = {}
        for name, mib in (('source', 64), ('target', 64), ('workspace', 256)):
            disks[name] = work / (name + '.raw')
            with disks[name].open('xb') as handle:
                handle.truncate(mib * 1024**2)
        command = [args.qemu, '-machine', 'virt,acpi=' + args.acpi, '-cpu', 'max', '-accel', 'tcg',
                   '-m', '2048', '-smp', '2', '-nodefaults', '-device', 'ramfb',
                   '-drive', f'if=pflash,format=raw,readonly=on,file={args.firmware.resolve()}',
                   '-drive', f'if=pflash,format=raw,file={variables}',
                   '-drive', f'if=none,id=boot,format=raw,readonly=on,file={args.image.resolve()}',
                   '-device', 'virtio-blk-pci,drive=boot,bootindex=1,serial=ARM64PE_BOOT',
                   '-drive', f'if=none,id=source,format=raw,file={disks["source"]}',
                   '-device', 'nvme,drive=source,serial=ARM64PE_SOURCE',
                   '-drive', f'if=none,id=target,format=raw,file={disks["target"]}',
                   '-device', 'virtio-blk-pci,drive=target,serial=ARM64PE_TARGET',
                   '-drive', f'if=none,id=workspace,format=raw,file={disks["workspace"]}',
                   '-device', 'virtio-blk-pci,drive=workspace,serial=ARM64PE_WORKSPACE',
                   '-nic', 'none', '-display', 'none', '-serial', 'stdio', '-monitor', 'none', '-no-reboot']
        with args.log.open('xb') as log:
            try:
                result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=log,
                                        stderr=subprocess.STDOUT, timeout=args.timeout)
            except subprocess.TimeoutExpired:
                raise SystemExit(f'QEMU timed out; inspect {args.log}')
        text = args.log.read_text(errors='replace')
        if result.returncode or 'ARM64PE SELFTEST PASS' not in text or 'ARM64PE SELFTEST EXIT 0' not in text:
            print(text[-12000:])
            raise SystemExit(f'QEMU test failed; inspect {args.log}')
        print(f'ARM64 UEFI / NVMe / virtio storage tests passed. Log: {args.log}')


if __name__ == '__main__':
    main()
