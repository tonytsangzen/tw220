#!/usr/bin/env python3
"""Build a standalone ARM64 UEFI rescue USB image without mounting any disk."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import stat
import struct
import subprocess
import sys
import sysconfig
import tempfile

BASE = Path(__file__).resolve().parent
os.environ['PATH'] = os.environ.get('PATH', '') + ':/usr/sbin:/sbin'
TOOLS = ('bash', 'busybox', 'sgdisk', 'lsblk', 'findmnt', 'blockdev', 'mount',
         'umount', 'swapon', 'swapoff', 'losetup', 'blkid', 'wipefs', 'sfdisk',
         'mkfs.ext4', 'e2fsck', 'resize2fs', 'mkfs.vfat', 'fsck.fat', 'dd',
         'sha256sum', 'gzip', 'tar', 'modprobe', 'modinfo', 'depmod')
OPTIONAL_TOOLS = ('parted', 'ddrescue', 'partclone.ext4', 'partclone.ntfs',
                  'partclone.fat32', 'partclone.exfat', 'partclone.xfs', 'partclone.f2fs',
                  'partclone.restore', 'partclone.chkimg', 'partclone.info',
                  'mkfs.exfat', 'fsck.exfat', 'nvme', 'lsusb', 'lspci', 'zstd')
# The toolbox's filesystem-aware backup engine; without these a board image cannot back up partitions.
BACKUP_TOOLS = ('partclone.ext4', 'partclone.ntfs', 'partclone.fat32', 'partclone.exfat',
                'partclone.restore', 'partclone.chkimg', 'zstd')
BOARD_COMPATIBLES = {'q8b': 'radxa,dragon-q8b', 'tw220': 'ntmer,tw220',
                     'gaokun3': 'huawei,gaokun3'}
BOARD_COMMON_DRIVERS = (
    'PCIE_QCOM PHY_QCOM_QMP_PCIE USB_DWC3_QCOM USB_XHCI_PLATFORM '
    'PHY_QCOM_QMP_COMBO PHY_QCOM_USB_SNPS_FEMTO_V2 REGULATOR_FIXED_VOLTAGE '
    'PINCTRL_SC8280XP INTERCONNECT_QCOM_SC8280XP SC_GCC_8280XP '
    'QCOM_RPMH QCOM_RPMHPD ARM_SMMU HWSPINLOCK_QCOM QCOM_SMEM '
    'SCSI BLK_DEV_SD HID_GENERIC I2C_QCOM_GENI').split()
BOARD_DRIVERS = {
    'q8b': 'SCSI_UFSHCD SCSI_UFS_QCOM PHY_QCOM_QMP_UFS MMC_BLOCK MMC_SDHCI_MSM'.split(),
    'tw220': [],
    'gaokun3': 'EC_HUAWEI_GAOKUN UCSI_HUAWEI_GAOKUN'.split(),
}
BOARD_DISPLAY_DRIVERS = {
    'q8b': 'DRM_MSM_DP DRM_SIMPLE_BRIDGE'.split(),
    'tw220': 'DRM_MSM_DSI DRM_MSM_DSI_7NM_PHY DRM_PANEL_SHARP_N1_RM69380'.split(),
    'gaokun3': 'DRM_MSM_DSI DRM_MSM_DSI_7NM_PHY DRM_PANEL_HIMAX_HX83121A'.split(),
}
# GOP base-0 tablets: firmware hides the scanout address, but the DPU keeps
# scanning this EfiReserved region after ExitBootServices. Geometry comes from
# board records (EwokOS 8gen3 loader, q8b community DTS), not runtime probing.
RESERVED_FB_BASE = 0xc6200000
RESERVED_FB_SIZE = 0x02400000
BOARD_FRAMEBUFFER = {
    'gaokun3': {'width': 1600, 'height': 2560, 'stride': 6400, 'format': 'a8r8g8b8'},
    'tw220': {'width': 2560, 'height': 1600, 'stride': 10240, 'format': 'a8r8g8b8'},
}
BUILD_NOTES = [
    'Board targets require an explicitly supplied, matched board-patched kernel/DTB/modules/firmware '
    'bundle; preserve the exact bundle. The base stock kernel is NOT three-board compatibility.',
    'Config checks cannot prove bridge compatible/patch correctness, module ABI compatibility or '
    'asset trust. Native drivers do not replace missing board patches/assets.',
    'Physical-board DTB validation checks root compatibles only, not display node topology or '
    'bridge driver matches. No hardware validation has been performed.',
    'gaokun3/tw220 GOP reports FrameBufferBase=0; their DTB simple-framebuffer node uses the '
    'documented EfiReserved scanout region 0xc6200000. Geometry is board-documented, not '
    'runtime Blt-verified (only possible before ExitBootServices).',
    'Absent optional firmware does not always block NVMe or fixed-host USB.',
    'Signing does not prove firmware or shim/MOK trust; no certificate enrollment is performed.',
]


def run(args, **kwargs):
    return subprocess.run([str(x) for x in args], check=True, **kwargs)


def capture(args):
    return run(args, stdout=subprocess.PIPE, text=True).stdout


def require_tools(names):
    missing = [name for name in names if not shutil.which(name)]
    if missing:
        raise ValueError('Missing tools: ' + ', '.join(missing))


def copy_file(source, root, destination=None, mode=None):
    source = Path(source)
    destination = root / str(destination or source).lstrip('/')
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_symlink():
        destination.unlink()
    shutil.copy2(source, destination)
    if mode is not None:
        destination.chmod(mode)
    return destination


def dependencies(binary):
    result = subprocess.run(['ldd', str(binary)], text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)
    if 'not a dynamic executable' in result.stdout or 'statically linked' in result.stdout:
        return []
    if result.returncode or 'not found' in result.stdout:
        raise ValueError(f'Cannot resolve libraries for {binary}: {result.stdout}')
    return re.findall(r'(?:=>\s+|^\s*)(/[^\s]+)', result.stdout, re.MULTILINE)


def add_binary(source, root, destination=None):
    copied = copy_file(source, root, destination)
    for library in dependencies(source):
        copy_file(library, root)
    return copied


def config_values(path):
    return dict(line.split('=', 1) for line in path.read_text().splitlines()
                if line.startswith('CONFIG_') and '=' in line)


def check_kernel(image, config, modules, board='generic', display=None):
    display = display or ('firmware' if board == 'generic' else 'msm')
    with image.open('rb') as handle:
        header = handle.read(64)
    if len(header) != 64 or header[:2] != b'MZ' or header[56:60] != b'ARM\x64':
        raise ValueError('Kernel must be an uncompressed ARM64 Image with EFI stub.')
    values = config_values(config)
    required = 'ARM64 EFI EFI_STUB BLK_DEV_INITRD RD_GZIP DEVTMPFS PROC_FS SYSFS TMPFS BINFMT_ELF BINFMT_SCRIPT EFI_PARTITION VT_CONSOLE FRAMEBUFFER_CONSOLE'
    missing = [key for key in required.split() if values.get('CONFIG_' + key) != 'y']
    drivers = ['BLK_DEV_NVME', 'USB_XHCI_HCD', 'USB_STORAGE', 'USB_HID', 'EXT4_FS', 'VFAT_FS']
    if board != 'generic':
        if values.get('CONFIG_OF') != 'y':
            missing.append('OF')
        drivers += BOARD_COMMON_DRIVERS + BOARD_DRIVERS[board]
    if display == 'msm':
        drivers += ['DRM_MSM', 'DRM_MSM_DPU', 'DRM_FBDEV_EMULATION']
        drivers += BOARD_DISPLAY_DRIVERS.get(board, [])
    for key in drivers:
        value = values.get('CONFIG_' + key)
        if value != 'y' and not (value == 'm' and modules):
            missing.append(key)
    if missing:
        raise ValueError('Kernel lacks required options (or matching modules): ' + ', '.join(missing))
    if display == 'firmware' and not any(values.get('CONFIG_' + key) == 'y'
                                       for key in ('DRM_SIMPLEDRM', 'FB_EFI')):
        raise ValueError('Kernel needs built-in DRM_SIMPLEDRM or FB_EFI for firmware display.')
    if not any(values.get('CONFIG_' + key) == 'y' for key in ('ACPI', 'OF')):
        raise ValueError('Kernel needs ACPI and/or OF firmware descriptions.')
    return values


def select_module_release(image, modules):
    match = re.search(rb'Linux version ([0-9][A-Za-z0-9._+~-]*) ', image.read_bytes())
    if not match:
        raise ValueError('Cannot identify kernel release for matching modules.')
    release = match[1].decode('ascii')
    directory = modules.resolve() / release
    if not directory.is_dir() or not (directory / 'modules.builtin').is_file():
        raise ValueError(f'--modules must contain the matching {release}/ module tree.')
    files = sorted(path for path in directory.rglob('*.ko*')
                   if re.search(r'\.ko(?:\.(?:xz|gz|zst))?$', path.name))
    for start in range(0, len(files), 128):
        group = files[start:start + 128]
        versions = capture(['modinfo', '-F', 'vermagic', *group]).splitlines()
        if len(versions) != len(group) or any(not value.split() or value.split()[0] != release
                                             for value in versions):
            raise ValueError(f'Module vermagic does not match kernel release {release}.')
    return directory


def parse_dtbs(items, board):
    dtbs = {}
    for item in items:
        name, separator, filename = item.partition('=')
        if not separator or not filename or not re.fullmatch(r'[A-Za-z0-9_-]+', name) or name in dtbs:
            raise ValueError('DTBs require unique NAME=FILE with a simple alphanumeric name.')
        dtbs[name] = Path(filename)
    if board != 'generic' and list(dtbs) != [board]:
        raise ValueError(f'--board {board} requires exactly one --dtb {board}=FILE.')
    for name, path in dtbs.items():
        with path.open('rb') as handle:
            header = handle.read(8)
        if (len(header) != 8 or header[:4] != b'\xd0\x0d\xfe\xed'
                or struct.unpack('>I', header[4:])[0] != path.stat().st_size):
            raise ValueError(f'Invalid DTB: {path}')
        if board != 'generic':
            try:
                compatible = capture(['fdtget', '-t', 's', path, '/', 'compatible']).split()
            except subprocess.CalledProcessError as error:
                raise ValueError(f'DTB {name} is missing readable root compatible strings.') from error
            expected = {BOARD_COMPATIBLES[board], 'qcom,sc8280xp'}
            if not expected.issubset(compatible):
                raise ValueError(f'DTB {name} root compatible must include '
                                 + ' and '.join(sorted(expected)))
    return dtbs


def fdt_cell(path, node, prop, default):
    try:
        values = capture(['fdtget', '-t', 'i', path, node, prop]).split()
    except subprocess.CalledProcessError:
        return default
    if len(values) != 1:
        raise ValueError(f'DTB {node} {prop} must be a single cell.')
    return int(values[0]) & 0xffffffff


def ensure_board_framebuffer(path, board):
    """Give simpledrm the documented reserved scanout region on GOP base-0
    tablets. Runs on the build-tree copy, never the caller's input file.
    Existing nodes are validated, never rewritten: a mismatch means the bundle
    disagrees with the board records and must be reviewed by a human."""
    geometry = BOARD_FRAMEBUFFER.get(board)
    if geometry is None:
        return {'status': 'not-applicable'}
    node = f'/chosen/framebuffer@{RESERVED_FB_BASE:x}'
    facts = {'base': hex(RESERVED_FB_BASE), 'size': hex(RESERVED_FB_SIZE), **geometry}
    try:
        children = capture(['fdtget', '-l', path, '/chosen']).split()
        chosen_exists = True
    except subprocess.CalledProcessError:
        children = []
        chosen_exists = False
    if node.rsplit('/', 1)[1] in children:
        expected = [('compatible', 's', 'simple-framebuffer'),
                    ('width', 'i', [geometry['width']]),
                    ('height', 'i', [geometry['height']]),
                    ('stride', 'i', [geometry['stride']]),
                    ('format', 's', geometry['format'])]
        for prop, kind, want in expected:
            try:
                got = capture(['fdtget', '-t', kind, path, node, prop]).strip()
            except subprocess.CalledProcessError as error:
                raise ValueError(f'DTB {node} lacks {prop}; refusing to rewrite the node.') from error
            if kind == 'i':
                got = [int(value) & 0xffffffff for value in got.split()]
            if got != want:
                raise ValueError(f'DTB {node} {prop} is {got!r}, expected {want!r} for {board}; '
                                 'refusing to rewrite the node.')
        try:
            reg = [int(value) & 0xffffffff
                   for value in capture(['fdtget', '-t', 'i', path, node, 'reg']).split()]
        except subprocess.CalledProcessError as error:
            raise ValueError(f'DTB {node} lacks reg; refusing to rewrite the node.') from error
        if len(reg) != 4 or reg[:3] != [0, RESERVED_FB_BASE, 0]:
            raise ValueError(f'DTB {node} reg address is {reg!r}, expected base '
                             f'{hex(RESERVED_FB_BASE)}; refusing to rewrite the node.')
        # The node may cover just the pixel buffer (r4 DTB: 0xfa0000) or the
        # whole documented reserved region; it must stay inside that region.
        minimum = geometry['stride'] * geometry['height']
        if not minimum <= reg[3] <= RESERVED_FB_SIZE:
            raise ValueError(f'DTB {node} reg size {hex(reg[3])} must cover {hex(minimum)} '
                             f'within {hex(RESERVED_FB_SIZE)}; refusing to rewrite the node.')
        return {'status': 'present', 'base': hex(RESERVED_FB_BASE),
                'size': hex(reg[3]), **geometry}
    if not chosen_exists:
        run(['fdtput', '-c', '-p', path, '/chosen'])
    for prop in ('#address-cells', '#size-cells'):
        chosen = fdt_cell(path, '/chosen', prop, None)
        if chosen is None:
            if fdt_cell(path, '/', prop, 1) != 2:
                raise ValueError(f'DTB root {prop} is not 2; cannot safely address {node}.')
            run(['fdtput', '-t', 'i', path, '/chosen', prop, '2'])
        elif chosen != 2:
            raise ValueError(f'DTB /chosen {prop} is {chosen}, expected 2 for {node}.')
    # fdtput -c is node-creation mode: property writes must be separate calls.
    run(['fdtput', '-c', '-p', path, node])
    run(['fdtput', '-t', 's', path, node, 'compatible', 'simple-framebuffer'])
    run(['fdtput', '-t', 'i', path, node, 'reg',
         '0', hex(RESERVED_FB_BASE), '0', hex(RESERVED_FB_SIZE)])
    for prop in ('width', 'height', 'stride'):
        run(['fdtput', '-t', 'i', path, node, prop, str(geometry[prop])])
    run(['fdtput', '-t', 's', path, node, 'format', geometry['format']])
    return {'status': 'injected', **facts}


def check_efi_loader(path):
    """Check PE headers, not just MZ; this does not authenticate the loader."""
    message = f'EFI loader must be a PE32+ ARM64 EFI_APPLICATION: {path}'
    with path.open('rb') as handle:
        dos = handle.read(64)
        if len(dos) != 64 or dos[:2] != b'MZ':
            raise ValueError(message)
        offset = struct.unpack_from('<I', dos, 60)[0]
        if offset < 64 or offset + 24 > path.stat().st_size:
            raise ValueError(message)
        handle.seek(offset)
        pe = handle.read(24)
        if pe[:4] != b'PE\0\0' or struct.unpack_from('<H', pe, 4)[0] != 0xaa64:
            raise ValueError(message)
        optional_size = struct.unpack_from('<H', pe, 20)[0]
        optional = handle.read(optional_size)
        if (optional_size < 112 or len(optional) != optional_size
                or struct.unpack_from('<H', optional, 0)[0] != 0x20b
                or struct.unpack_from('<H', optional, 68)[0] != 10):
            raise ValueError(message)


def board_metadata(args):
    return {'board': args.board, 'display': args.display,
            'compatible': BOARD_COMPATIBLES.get(args.board)}


def append_console_nodes(archive):
    for name, minor, mode in (('dev/console', 1, stat.S_IFCHR | 0o600),
                              ('dev/null', 3, stat.S_IFCHR | 0o666),
                              ('TRAILER!!!', 0, 0)):
        encoded = name.encode() + b'\0'
        major = 5 if name == 'dev/console' else 1
        fields = (0, mode, 0, 0, 1, 0, 0, 0, 0, major, minor, len(encoded), 0)
        record = b'070701' + ''.join(f'{value:08x}' for value in fields).encode() + encoded
        archive.write(record + b'\0' * (-len(record) % 4))


def write_initramfs(root, output):
    paths = sorted(str(path.relative_to(root)) for path in root.rglob('*'))
    listing = ('\0'.join(['.'] + paths) + '\0').encode()
    with tempfile.TemporaryFile() as archive:
        run(['cpio', '--null', '-o', '-H', 'newc', '--owner=0:0', '--reproducible'],
            input=listing, cwd=root, stdout=archive)
        # PID 1 needs /dev/console before devtmpfs; a newc suffix avoids privileged mknod.
        append_console_nodes(archive)
        archive.seek(0)
        with output.open('xb') as target:
            run(['gzip', '-n', '-6'], stdin=archive, stdout=target)


def make_rootfs(root, args):
    for directory in ('bin', 'sbin', 'usr/bin', 'usr/sbin', 'dev', 'proc', 'sys',
                      'tmp', 'run', 'mnt', 'root', 'etc', 'lib'):
        (root / directory).mkdir(parents=True, exist_ok=True)
    busybox = shutil.which('busybox')
    add_binary(busybox, root, '/bin/busybox')
    for applet in capture([busybox, '--list']).splitlines():
        target = root / 'bin' / applet
        if not target.exists():
            target.symlink_to('busybox')
    for tool in TOOLS:
        if tool != 'busybox':
            add_binary(shutil.which(tool), root, '/usr/bin/' + tool)
    available = [tool for tool in OPTIONAL_TOOLS if shutil.which(tool)]
    for tool in available:
        add_binary(shutil.which(tool), root, '/usr/bin/' + tool)
    add_binary(sys.executable, root, '/usr/bin/python3')
    stdlib = Path(sysconfig.get_path('stdlib'))
    if not str(stdlib).startswith('/usr/lib/'):
        raise ValueError('Use the distribution /usr/bin/python3, not a virtualenv or /usr/local Python.')
    shutil.copytree(stdlib, root / str(stdlib).lstrip('/'),
                    ignore=shutil.ignore_patterns('__pycache__', 'site-packages', 'dist-packages',
                                                 'test', 'tests', 'idlelib', 'tkinter', 'turtledemo'))
    for library in stdlib.rglob('*.so'):
        if not (root / str(library).lstrip('/')).exists():
            continue
        for dependency in dependencies(library):
            copy_file(dependency, root)
    copy_file(BASE / 'toolbox.py', root, '/usr/bin/arm64pe', 0o755)
    copy_file(BASE / 'init', root, '/init', 0o755)
    if args.selftest:
        copy_file(BASE / 'selftest.sh', root, '/usr/lib/arm64pe/selftest', 0o755)
    if args.modules:
        release = args.module_release
        shutil.copytree(release, root / 'lib/modules' / release.name,
                        ignore=shutil.ignore_patterns('build', 'source'))
        run(['depmod', '-b', root, release.name])
    if args.firmware:
        shutil.copytree(args.firmware, root / 'lib/firmware')
    for source in ('/usr/share/terminfo', '/lib/terminfo', '/usr/share/misc/pci.ids',
                   '/usr/share/hwdata/usb.ids'):
        path = Path(source)
        if path.is_dir():
            shutil.copytree(path, root / source.lstrip('/'), dirs_exist_ok=True)
        elif path.is_file():
            copy_file(path, root)
    (root / 'etc/passwd').write_text('root:x:0:0:root:/root:/bin/sh\n')
    (root / 'etc/group').write_text('root:x:0:\n')
    (root / 'etc/os-release').write_text('NAME=ARM64PE\nID=arm64pe\nPRETTY_NAME="ARM64PE Linux Toolbox"\n')
    (root / 'etc/arm64pe-board.json').write_text(json.dumps(board_metadata(args), indent=2) + '\n')
    (root / 'etc/fstab').write_text('')
    (root / 'etc/mdev.conf').write_text('$MODALIAS=.* 0:0 660 @/usr/bin/modprobe -q "$MODALIAS"\n')
    (root / 'etc/mtab').symlink_to('/proc/self/mounts')
    return available


def grub_quote(text):
    if any(c in text for c in "'\n\r\0"):
        raise ValueError('Single quotes and control characters are not allowed in GRUB parameters.')
    return "'" + text + "'"


def validate_cmdline(text, bootloader):
    if any(c in text for c in '\r\n\0'):
        raise ValueError('--cmdline must not contain CR, LF or NUL.')
    if bootloader == 'grub':
        grub_quote(text)


def boot_entries(args, dtbs):
    if args.board != 'generic':
        if list(dtbs) != [args.board]:
            raise ValueError(f'--board {args.board} requires exactly one selected DTB.')
        return [('Explicit DTB: ' + args.board, args.board)]
    return [('Firmware DTB / ACPI (no board override)', None)] + [
        ('Explicit DTB: ' + name, name) for name in dtbs]


def kernel_commandline(args, dtb):
    validate_cmdline(args.cmdline, args.bootloader)
    commandline = 'rdinit=/init ro console=tty0 '
    if args.display == 'firmware':
        commandline += 'earlycon=efifb '
    commandline += 'clk_ignore_unused pd_ignore_unused '
    if dtb and args.board == 'gaokun3' and not any(
            arg.startswith('fbcon=rotate:') for arg in args.cmdline.split()):
        # Portrait scanout layout; flip to rotate:3 on-device if upside down.
        commandline += 'fbcon=rotate:1 '
    if dtb and args.board == 'gaokun3':
        # gaokun3 quirks: PAuth traps hang, simpledrm FB write, Huawei keyboard needs NO_INIT_REPORTS.
        for arg in ('arm64.nopauth', 'initcall_blacklist=simpledrm_platform_driver_init',
                    'usbhid.quirks=0x12d1:0x10b8:0x20000000'):
            if arg not in args.cmdline.split():
                commandline += arg + ' '
    commandline += args.cmdline.strip()
    if args.selftest:
        commandline += ' arm64pe.selftest=1 console=ttyAMA0,115200'
    if dtb:
        # Do not allow extra arguments to bypass the DTB route's ACPI policy.
        if any(arg == '--' or (arg.startswith('acpi=') and arg != 'acpi=off')
               for arg in args.cmdline.split()):
            raise ValueError('DTB entries require acpi=off; conflicting acpi= or -- is not allowed.')
        commandline += ' acpi=off'
    return commandline.strip()


def parse_variants(values, bootloader):
    variants = []
    for value in values:
        title, separator, extra = value.partition('=')
        if not separator or not title.strip():
            raise ValueError('--variant must be TITLE=ARGS.')
        validate_cmdline(title + extra, bootloader)
        if any(arg == '--' or arg.startswith('acpi=') for arg in extra.split()):
            raise ValueError('--variant must not change the ACPI policy.')
        variants.append((title.strip(), extra))
    return variants


def apply_variant(commandline, extra):
    # KEY=VALUE replaces every base KEY=...; an empty VALUE only removes it.
    arguments = commandline.split()
    for arg in extra.split():
        key, separator, value = arg.partition('=')
        if separator:
            arguments = [old for old in arguments if not old.startswith(key + '=')]
            if not value:
                continue
        arguments.append(arg)
    return ' '.join(arguments)


def write_grub(tree, fsuuid, args, dtbs):
    lines = ['terminal_input console', 'terminal_output console',
             f'search --no-floppy --fs-uuid --set=root {grub_quote(fsuuid)}',
             'set default=0', 'set timeout=' + ('0' if args.selftest else '-1')]
    for title, name in boot_entries(args, dtbs):
        base = kernel_commandline(args, name)
        for label, text in [(title, base)] + [(f'{title} [{variant}]', apply_variant(base, extra))
                                              for variant, extra in args.variants]:
            # Quote each argument so config text can never introduce another GRUB command.
            commandline = ' '.join(grub_quote(arg) for arg in text.split())
            lines.append('menuentry ' + grub_quote(label) + ' {')
            if name:
                lines.append('    devicetree ' + grub_quote('/arm64pe/dtb/' + name + '.dtb'))
            lines.append('    linux /arm64pe/Image ' + commandline)
            lines.append('    initrd /arm64pe/initrd.img')
            lines.append('}')
    config = tree / 'arm64pe/grub.cfg'
    config.write_text('\n'.join(lines) + '\n')
    directory = ['--directory=' + str(args.grub_directory)] if args.grub_directory else []
    loader = tree / 'EFI/BOOT' / ('grubaa64.efi' if args.shim else 'BOOTAA64.EFI')
    run(['grub-mkstandalone', '-O', 'arm64-efi', '--locales=', '--fonts='] + directory + [
         '--modules=part_gpt part_msdos fat ext2 normal linux search search_fs_uuid configfile',
         '-o', loader, f'boot/grub/grub.cfg={config}'])
    return loader


def write_systemd_boot(tree, args, dtbs):
    entries = boot_entries(args, dtbs)
    # Validate all options before emitting loader configuration.
    commandlines = [kernel_commandline(args, name) for _, name in entries]
    directory = tree / 'loader/entries'
    directory.mkdir(parents=True)
    default = 'arm64pe-dtb-' + args.board if args.board != 'generic' else 'arm64pe-firmware'
    (tree / 'loader/loader.conf').write_text(
        f'default {default}.conf\n'
        + ('timeout 0\n' if args.selftest else 'timeout menu-force\n')
        + 'console-mode keep\neditor ' + ('yes' if args.editor else 'no')
        + '\nauto-entries no\nauto-firmware no\n')
    for (title, name), commandline in zip(entries, commandlines):
        entry = 'arm64pe-dtb-' + name if name else 'arm64pe-firmware'
        lines = [f'title ARM64PE — {title}', 'linux /arm64pe/Image',
                 'initrd /arm64pe/initrd.img']
        if name:
            lines.append(f'devicetree /arm64pe/dtb/{name}.dtb')
        lines.append('options ' + commandline)
        (directory / (entry + '.conf')).write_text('\n'.join(lines) + '\n')
    return copy_file(args.systemd_boot, tree, '/EFI/BOOT/BOOTAA64.EFI')


def sign(path, key, cert):
    signed = path.with_suffix(path.suffix + '.signed')
    run(['sbsign', '--key', key, '--cert', cert, '--output', signed, path])
    run(['sbverify', '--cert', cert, signed])
    signed.replace(path)


def package_image(tree, output, serial):
    total = sum(path.stat().st_size for path in tree.rglob('*') if path.is_file())
    esp_mib = max(256, (total + 96 * 1024**2) // 1024**2 + 1)
    esp = output / 'esp.fat'
    with esp.open('xb') as handle:
        handle.truncate(esp_mib * 1024**2)
    run(['mkfs.vfat', '-F', '32', '-n', 'ARM64PE', '-i', serial, esp])
    directories = [tree / 'EFI', tree / 'arm64pe']
    if (tree / 'loader').is_dir():
        directories.append(tree / 'loader')
    run(['mcopy', '-s', '-i', esp] + directories + ['::/'])
    image = output / 'arm64pe.img'
    with image.open('xb') as handle:
        handle.truncate((esp_mib + 2) * 1024**2)
    run(['sgdisk', '--clear', f'--new=1:2048:+{esp_mib}M', '--typecode=1:ef00',
         '--change-name=1:ARM64PE', image])
    with image.open('r+b') as target, esp.open('rb') as source:
        target.seek(1024**2)
        shutil.copyfileobj(source, target, 4 * 1024**2)
        target.flush()
        os.fsync(target.fileno())
    run(['sgdisk', '--verify', image])
    return image


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''Run as a normal user on ARM64 Linux with distribution /usr/bin/python3.
Debian packages: python3 busybox-static bash gdisk util-linux mount kmod
  e2fsprogs dosfstools coreutils gzip tar cpio mtools; GRUB: grub-efi-arm64-bin;
  systemd-boot: systemd-boot-efi; physical-board DTB checks: device-tree-compiler.
No downloads, physical disks, mounts, NVRAM changes or automatic asset selection.
The output directory must not exist; build failures leave diagnostics there.
The base stock kernel / build-kernel.sh is NOT three-board compatibility.
Native drivers do not solve missing board patches/assets: supply and preserve
an exact matched board-patched kernel/DTB/modules/firmware bundle. Config cannot
prove bridge compatible/patch correctness, module ABI compatibility or trust.
DTB checks validate root compatibles, not display topology. No hardware validation.
gaokun3/tw220 DTB copies get a documented reserved-framebuffer node (GOP base-0
workaround, region 0xc6200000); existing nodes are validated, never rewritten.
The geometry is board-documented, not runtime-verified.
Optional firmware absent does NOT always block NVMe or fixed-host USB.
Generic firmware boot depends on valid firmware DTB/ACPI, not guaranteed on
Windows ARM machines. Physical boards require their explicit DTB and acpi=off.
Unsigned EFI requires an appropriate existing trusted boot chain or signing
with a key trusted by the firmware. MOK signing alone does not make firmware
trust a directly launched EFI binary. --shim does not prove MOK trust/enrollment;
the vendor shim is copied unchanged. No keys are generated or enrolled.''')
    parser.add_argument('--kernel', type=Path, required=True, help='uncompressed ARM64 EFI-stub Image')
    parser.add_argument('--config', type=Path, required=True, help='config matching the supplied kernel')
    parser.add_argument('--board', choices=['generic', *BOARD_COMPATIBLES], default='generic',
                        help='explicit build target, not a hardware support claim (default: generic/QEMU)')
    parser.add_argument('--display', choices=['firmware', 'msm'],
                        help='display driver checks (default: firmware for generic, msm for physical boards)')
    parser.add_argument('--bootloader', choices=['grub', 'systemd-boot'],
                        help='EFI loader (default: systemd-boot for gaokun3, grub otherwise)')
    parser.add_argument('--systemd-boot', type=Path,
                        default=Path('/usr/lib/systemd/boot/efi/systemd-bootaa64.efi'),
                        help='explicit ARM64 systemd-boot binary (default: %(default)s)')
    parser.add_argument('--modules', type=Path, help='lib/modules root; only the release matching Image is included')
    parser.add_argument('--firmware', type=Path, help='optional lib/firmware tree; nothing fetched automatically')
    parser.add_argument('--dtb', action='append', default=[], metavar='NAME=FILE',
                        help='physical boards require exactly one BOARD=FILE matching --board; generic adds DTB entries')
    parser.add_argument('--cmdline', default='', help='extra Linux arguments; no CR/LF/NUL; DTB entries force acpi=off')
    parser.add_argument('--variant', action='append', default=[], metavar='TITLE=ARGS',
                        help='GRUB only: extra menu entry per boot entry; KEY=VALUE in ARGS replaces the '
                             'base KEY=..., an empty VALUE removes it; repeatable')
    parser.add_argument('--esp-serial', metavar='XXXXXXXX',
                        help='8 hex digits: fixed ESP volume serial instead of a random one, so files '
                             'built here can replace those on an existing ESP with that UUID')
    parser.add_argument('--without-backup-tools', action='store_true',
                        help='board builds: allow an image without partclone/zstd (partition backup will not work)')
    parser.add_argument('--grub-directory', type=Path, help='custom arm64-efi GRUB module directory')
    parser.add_argument('--shim', type=Path,
                        help='ARM64 vendor shim, GRUB only; requires explicit --sign-key and --sign-cert')
    parser.add_argument('--output', type=Path, default=BASE / 'out/image', help='new output directory')
    parser.add_argument('--sign-key', type=Path, help='explicit private key for kernel and second-stage/direct loader')
    parser.add_argument('--sign-cert', type=Path, help='corresponding signing certificate; trust is not verified')
    parser.add_argument('--selftest', action='store_true',
                        help='TEST-ONLY generic image: automatically exercises QEMU-labelled test disks')
    parser.add_argument('--editor', action='store_true',
                        help='systemd-boot only: allow on-device kernel command line editing (menu key e)')
    args = parser.parse_args(argv)
    args.display = args.display or ('firmware' if args.board == 'generic' else 'msm')
    args.bootloader = args.bootloader or ('systemd-boot' if args.board == 'gaokun3' else 'grub')
    if bool(args.sign_key) != bool(args.sign_cert):
        raise ValueError('--sign-key and --sign-cert must be supplied together.')
    if args.shim and (args.bootloader != 'grub' or not args.sign_key):
        raise ValueError('--shim requires --bootloader grub, --sign-key and --sign-cert.')
    if args.selftest and args.board != 'generic':
        raise ValueError('--selftest is generic/QEMU-only; QEMU is not the selected physical board.')
    if args.editor and args.bootloader != 'systemd-boot':
        raise ValueError('--editor requires --bootloader systemd-boot.')
    validate_cmdline(args.cmdline, args.bootloader)
    if args.variant and args.bootloader != 'grub':
        raise ValueError('--variant requires --bootloader grub.')
    args.variants = parse_variants(args.variant, args.bootloader)
    if args.esp_serial and not re.fullmatch('[0-9A-Fa-f]{8}', args.esp_serial):
        raise ValueError('--esp-serial must be exactly 8 hex digits.')
    return args


def make_manifest(output, tree, image, args, dtbs, optional, loader, framebuffer):
    signed_files = [tree / 'arm64pe/Image', loader] if args.sign_key else []
    manifest = {'architecture': 'aarch64', **board_metadata(args), 'bootloader': args.bootloader,
                'kernel_input': str(args.kernel.resolve()), 'config_input': str(args.config.resolve()),
                'modules_input': str(args.modules.resolve()) if args.modules else None,
                'firmware_input': str(args.firmware.resolve()) if args.firmware else None,
                'dtbs': list(dtbs), 'dtb_hashes': {}, 'framebuffer': framebuffer,
                'hardware_validation': 'not-performed', 'notes': BUILD_NOTES,
                'signed': bool(args.sign_key), 'shim': bool(args.shim),
                'signed_files': [str(path.relative_to(output)) for path in signed_files],
                'secure_boot_trust': 'not-verified', 'selftest': args.selftest,
                'optional_tools': optional, 'files': {}}
    for path in sorted(p for p in tree.rglob('*') if p.is_file()) + [image]:
        with path.open('rb') as handle:
            manifest['files'][str(path.relative_to(output))] = hashlib.file_digest(handle, 'sha256').hexdigest()
    for name in dtbs:
        path = tree / 'arm64pe/dtb' / (name + '.dtb')
        manifest['dtb_hashes'][name] = manifest['files'][str(path.relative_to(output))]
    return manifest


def main():
    args = parse_args()
    if platform.system() != 'Linux' or platform.machine() != 'aarch64':
        raise ValueError('Build the userspace on ARM64 Linux (for example an ARM64 Debian VM).')
    require_tools(TOOLS + ('ldd', 'cpio', 'mcopy', 'mkfs.vfat'))
    if args.bootloader == 'grub':
        require_tools(('grub-mkstandalone',))
    else:
        check_efi_loader(args.systemd_boot)
    if args.shim:
        check_efi_loader(args.shim)
    if args.sign_key:
        require_tools(('sbsign', 'sbverify'))
    if args.board != 'generic':
        require_tools(('fdtget',))
        if not args.without_backup_tools:
            require_tools(BACKUP_TOOLS)
    if args.board in BOARD_FRAMEBUFFER:
        require_tools(('fdtput',))
    check_kernel(args.kernel, args.config, args.modules, args.board, args.display)
    args.module_release = select_module_release(args.kernel, args.modules) if args.modules else None
    dtbs = parse_dtbs(args.dtb, args.board)
    for _, name in boot_entries(args, dtbs):
        kernel_commandline(args, name)
    args.output.mkdir(parents=True, exist_ok=False)
    output = args.output.resolve()
    tree = output / 'esp'
    (tree / 'EFI/BOOT').mkdir(parents=True)
    (tree / 'arm64pe/dtb').mkdir(parents=True)
    root = output / 'rootfs'
    print('Building self-contained userspace...', flush=True)
    optional = make_rootfs(root, args)
    copy_file(args.kernel, tree, '/arm64pe/Image')
    copy_file(args.config, tree, '/arm64pe/kernel.config')
    framebuffer = {}
    for name, path in dtbs.items():
        destination = copy_file(path, tree, '/arm64pe/dtb/' + name + '.dtb')
        framebuffer[name] = ensure_board_framebuffer(destination, args.board)
    write_initramfs(root, tree / 'arm64pe/initrd.img')
    serial = (args.esp_serial or secrets.token_hex(4)).upper()
    if args.bootloader == 'grub':
        loader = write_grub(tree, serial[:4] + '-' + serial[4:], args, dtbs)
    else:
        loader = write_systemd_boot(tree, args, dtbs)
    check_efi_loader(loader)
    if args.shim:
        copy_file(args.shim, tree, '/EFI/BOOT/BOOTAA64.EFI')
    if args.sign_key:
        for path in (tree / 'arm64pe/Image', loader):
            sign(path, args.sign_key, args.sign_cert)
    image = package_image(tree, output, serial)
    manifest = make_manifest(output, tree, image, args, dtbs, optional, loader, framebuffer)
    (output / 'build.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(f'Created {image}\nESP tree: {tree}\nNo physical disks were modified.')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f'build: {error}')
