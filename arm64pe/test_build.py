from contextlib import contextmanager
import hashlib
import importlib.util
import io
import json
import stat
import struct
import subprocess
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location('arm64pe_build', Path(__file__).with_name('build.py'))
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


class BuildTests(unittest.TestCase):
    def test_console_nodes_newc_alignment_and_device_numbers(self):
        archive = io.BytesIO()
        build.append_console_nodes(archive)
        archive.seek(0)
        for name, major, minor in (('dev/console', 5, 1), ('dev/null', 1, 3), ('TRAILER!!!', 1, 0)):
            header = archive.read(110)
            self.assertEqual(header[:6], b'070701')
            fields = [int(header[i:i + 8], 16) for i in range(6, 110, 8)]
            self.assertEqual(archive.read(fields[11]), name.encode() + b'\0')
            archive.read(-(110 + fields[11]) % 4)
            self.assertEqual((fields[9], fields[10]), (major, minor))
            if name != 'TRAILER!!!':
                self.assertTrue(stat.S_ISCHR(fields[1]))
            self.assertEqual(archive.tell() % 4, 0)
        self.assertEqual(archive.read(), b'')

    def test_grub_quote_rejects_command_breakout(self):
        for value in ("x' ; reboot", 'x\ny', 'x\ry', 'x\0y'):
            with self.assertRaises(ValueError):
                build.grub_quote(value)
        self.assertEqual(build.grub_quote('console=tty0'), "'console=tty0'")
        self.assertEqual(build.grub_quote('$root; reboot'), "'$root; reboot'")

    def test_kernel_rejects_non_arm64_or_compressed_image(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / 'Image'
            config = Path(directory) / 'config'
            image.write_bytes(b'not a kernel')
            config.write_text('')
            with self.assertRaisesRegex(ValueError, 'ARM64 Image'):
                build.check_kernel(image, config, None)

    def test_kernel_requires_boot_options_and_gop(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / 'Image'
            config = Path(directory) / 'config'
            header = bytearray(64)
            header[:2] = b'MZ'
            header[56:60] = b'ARM\x64'
            image.write_bytes(header)
            keys = ('ARM64 EFI EFI_STUB BLK_DEV_INITRD RD_GZIP DEVTMPFS PROC_FS SYSFS TMPFS '
                    'BINFMT_ELF BINFMT_SCRIPT EFI_PARTITION VT_CONSOLE FRAMEBUFFER_CONSOLE '
                    'BLK_DEV_NVME USB_XHCI_HCD USB_STORAGE USB_HID EXT4_FS VFAT_FS ACPI')
            good = ''.join('CONFIG_' + key + '=y\n' for key in keys.split())
            config.write_text(good)
            with self.assertRaisesRegex(ValueError, 'firmware display'):
                build.check_kernel(image, config, None)
            config.write_text(good + 'CONFIG_DRM_SIMPLEDRM=y\n')
            build.check_kernel(image, config, None)
            config.write_text(good + 'CONFIG_DRM_SIMPLEDRM=y\nCONFIG_DRM_MSM=m\n')
            # Firmware display does not globally prohibit an optional MSM driver.
            build.check_kernel(image, config, None)

    def test_module_drivers_need_supplied_modules(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / 'Image'
            config = Path(directory) / 'config'
            image.write_bytes(b'MZ' + bytes(54) + b'ARM\x64' + bytes(4))
            config.write_text('CONFIG_USB_STORAGE=m\n')
            with self.assertRaisesRegex(ValueError, 'USB_STORAGE'):
                build.check_kernel(image, config, None)


class BuildFixture(unittest.TestCase):
    # Independent config fixture: missing a requirement from build.py must not
    # silently remove that requirement from the tests too.
    BOOT = ('ARM64 EFI EFI_STUB BLK_DEV_INITRD RD_GZIP DEVTMPFS PROC_FS SYSFS TMPFS '
            'BINFMT_ELF BINFMT_SCRIPT EFI_PARTITION VT_CONSOLE FRAMEBUFFER_CONSOLE').split()
    DRIVERS = 'BLK_DEV_NVME USB_XHCI_HCD USB_STORAGE USB_HID EXT4_FS VFAT_FS'.split()
    SOC = ('PCIE_QCOM PHY_QCOM_QMP_PCIE USB_DWC3_QCOM USB_XHCI_PLATFORM '
           'PHY_QCOM_QMP_COMBO PHY_QCOM_USB_SNPS_FEMTO_V2 REGULATOR_FIXED_VOLTAGE '
           'PINCTRL_SC8280XP INTERCONNECT_QCOM_SC8280XP SC_GCC_8280XP '
           'QCOM_RPMH QCOM_RPMHPD ARM_SMMU HWSPINLOCK_QCOM QCOM_SMEM '
           'SCSI BLK_DEV_SD HID_GENERIC I2C_QCOM_GENI').split()
    BOARD = {
        'q8b': 'SCSI_UFSHCD SCSI_UFS_QCOM PHY_QCOM_QMP_UFS MMC_BLOCK MMC_SDHCI_MSM'.split(),
        'tw220': [],
        'gaokun3': 'EC_HUAWEI_GAOKUN UCSI_HUAWEI_GAOKUN'.split(),
    }
    DISPLAY = {
        'q8b': 'DRM_MSM_DP DRM_SIMPLE_BRIDGE'.split(),
        'tw220': 'DRM_MSM_DSI DRM_MSM_DSI_7NM_PHY DRM_PANEL_SHARP_N1_RM69380'.split(),
        'gaokun3': 'DRM_MSM_DSI DRM_MSM_DSI_7NM_PHY DRM_PANEL_HIMAX_HX83121A'.split(),
    }
    MSM = 'DRM_MSM DRM_MSM_DPU DRM_FBDEV_EMULATION'.split()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.image = self.base / 'Image'
        self.image.write_bytes(b'MZ' + bytes(54) + b'ARM\x64' + bytes(4))
        self.config = self.base / 'kernel.config'
        self.write_config()
        self.dtb = self.base / 'board.dtb'
        # fdtget is mocked; the builder's header/size check is exercised here.
        self.dtb.write_bytes(b'\xd0\x0d\xfe\xed' + struct.pack('>I', 40) + bytes(32))
        self.efi = self.base / 'loader.efi'
        self.efi.write_bytes(self.pe_bytes())
        self.tree = self.base / 'esp'
        (self.tree / 'arm64pe/dtb').mkdir(parents=True)
        (self.tree / 'EFI/BOOT').mkdir(parents=True)
        self.output = self.base / 'output'

    @staticmethod
    def pe_bytes(machine=0xaa64, subsystem=10, magic=0x20b):
        header = bytearray(64 + 24 + 240)
        header[:2] = b'MZ'
        struct.pack_into('<I', header, 60, 64)
        header[64:68] = b'PE\0\0'
        struct.pack_into('<H', header, 68, machine)
        struct.pack_into('<H', header, 84, 240)
        struct.pack_into('<H', header, 88, magic)
        struct.pack_into('<H', header, 88 + 68, subsystem)
        return bytes(header)

    def write_config(self, overrides=None):
        keys = self.BOOT + self.DRIVERS + self.SOC + self.MSM + ['ACPI', 'OF', 'DRM_SIMPLEDRM']
        for board in self.BOARD:
            keys += self.BOARD[board] + self.DISPLAY[board]
        values = dict.fromkeys(keys, 'y')
        values.update(overrides or {})
        self.config.write_text(''.join(f'CONFIG_{key}={value}\n' for key, value in values.items()))

    def args(self, *extra):
        return build.parse_args(['--kernel', str(self.image), '--config', str(self.config),
                                 '--systemd-boot', str(self.efi), '--output', str(self.output), *extra])


class KernelBoardTests(BuildFixture):
    def test_common_boot_options_remain_required(self):
        for key in self.BOOT:
            with self.subTest(key=key):
                self.write_config({key: 'm'})
                with self.assertRaisesRegex(ValueError, key):
                    build.check_kernel(self.image, self.config, self.base, 'tw220')

    def test_board_chain_and_storage_required_even_with_firmware_display(self):
        for board in self.BOARD:
            for key in self.SOC + self.BOARD[board]:
                with self.subTest(board=board, key=key):
                    self.write_config({key: 'n'})
                    with self.assertRaisesRegex(ValueError, key):
                        build.check_kernel(self.image, self.config, None, board, 'firmware')

    def test_native_panel_and_display_requirements(self):
        for board in self.BOARD:
            for key in self.MSM + self.DISPLAY[board]:
                with self.subTest(board=board, key=key):
                    self.write_config({key: 'n'})
                    with self.assertRaisesRegex(ValueError, key):
                        build.check_kernel(self.image, self.config, None, board, 'msm')
            # Native display does not require firmware framebuffer drivers.
            self.write_config({'DRM_SIMPLEDRM': 'n', 'FB_EFI': 'n'})
            build.check_kernel(self.image, self.config, None, board)

    def test_modules_require_supplied_bundle_for_selected_drivers(self):
        for board in self.BOARD:
            for key in self.DRIVERS + self.SOC + self.BOARD[board] + self.MSM + self.DISPLAY[board]:
                with self.subTest(board=board, key=key):
                    self.write_config({key: 'm'})
                    with self.assertRaisesRegex(ValueError, key):
                        build.check_kernel(self.image, self.config, None, board)
                    build.check_kernel(self.image, self.config, self.base, board)

    def test_board_of_must_be_builtin_even_with_modules(self):
        for board in self.BOARD:
            for value in ('n', 'm'):
                with self.subTest(board=board, value=value):
                    self.write_config({'OF': value})
                    with self.assertRaisesRegex(ValueError, 'OF'):
                        build.check_kernel(self.image, self.config, self.base, board)

    def test_firmware_display_builtin_alternatives(self):
        for driver in ('DRM_SIMPLEDRM', 'FB_EFI'):
            self.write_config({'DRM_SIMPLEDRM': 'n', 'FB_EFI': 'n', driver: 'm'})
            with self.assertRaisesRegex(ValueError, 'built-in'):
                build.check_kernel(self.image, self.config, self.base)
            self.write_config({'DRM_SIMPLEDRM': 'n', 'FB_EFI': 'n', driver: 'y', 'DRM_MSM': 'm'})
            build.check_kernel(self.image, self.config, None)

    def test_generic_does_not_require_physical_board_drivers(self):
        self.write_config(dict.fromkeys(self.SOC + ['OF'] + sum(self.BOARD.values(), []), 'n'))
        build.check_kernel(self.image, self.config, None)
        self.write_config({'ACPI': 'n', 'OF': 'n'})
        with self.assertRaisesRegex(ValueError, 'ACPI and/or OF'):
            build.check_kernel(self.image, self.config, None)


class ModuleBundleTests(BuildFixture):
    def module_tree(self):
        self.image.write_bytes(self.image.read_bytes() + b'Linux version 7.2.12-test (builder)\0')
        modules = self.base / 'modules'
        release = modules / '7.2.12-test'
        release.mkdir(parents=True)
        (release / 'modules.builtin').write_text('')
        (release / 'driver.ko.xz').write_bytes(b'mock module')
        return modules, release

    def test_matches_image_release_and_module_vermagic(self):
        modules, release = self.module_tree()
        with mock.patch.object(build, 'capture', return_value='7.2.12-test SMP preempt aarch64\n') as capture:
            self.assertEqual(build.select_module_release(self.image, modules), release)
        capture.assert_called_once_with(['modinfo', '-F', 'vermagic', release / 'driver.ko.xz'])

    def test_rejects_missing_release_tree_or_banner(self):
        with self.assertRaisesRegex(ValueError, 'identify kernel release'):
            build.select_module_release(self.image, self.base)
        modules, release = self.module_tree()
        with self.assertRaisesRegex(ValueError, 'matching 7.2.12-test'):
            build.select_module_release(self.image, release)
        (release / 'modules.builtin').unlink()
        with self.assertRaisesRegex(ValueError, 'matching 7.2.12-test'):
            build.select_module_release(self.image, modules)

    def test_rejects_foreign_or_empty_module_vermagic(self):
        modules, _ = self.module_tree()
        for value in ('', '\n', '7.2.12-other SMP aarch64\n'):
            with mock.patch.object(build, 'capture', return_value=value), self.assertRaisesRegex(ValueError, 'vermagic'):
                build.select_module_release(self.image, modules)


class ArgumentAndDtbTests(BuildFixture):
    def test_resolved_defaults_and_explicit_overrides(self):
        args = build.parse_args(['--kernel', str(self.image), '--config', str(self.config)])
        self.assertEqual((args.board, args.display, args.bootloader), ('generic', 'firmware', 'grub'))
        self.assertEqual(args.systemd_boot, Path('/usr/lib/systemd/boot/efi/systemd-bootaa64.efi'))
        for board, loader in (('q8b', 'grub'), ('tw220', 'grub'), ('gaokun3', 'systemd-boot')):
            with self.subTest(board=board):
                args = self.args('--board', board)
                self.assertEqual((args.display, args.bootloader), ('msm', loader))
                args = self.args('--board', board, '--display', 'firmware', '--bootloader', 'grub')
                self.assertEqual((args.display, args.bootloader), ('firmware', 'grub'))
        self.assertEqual(self.args('--display', 'msm').display, 'msm')
        for flag in ('--board', '--display', '--bootloader'):
            with mock.patch('sys.stderr', new=io.StringIO()), self.assertRaises(SystemExit):
                self.args(flag, 'not-a-choice')

    def test_help_makes_asset_and_validation_limitations_explicit(self):
        with mock.patch('sys.stdout', new=io.StringIO()) as output, self.assertRaises(SystemExit) as error:
            build.parse_args(['--help'])
        self.assertEqual(error.exception.code, 0)
        for text in ('NOT three-board compatibility', 'exact matched board-patched',
                     'No hardware validation', 'does NOT always block NVMe', 'MOK trust/enrollment'):
            self.assertIn(text, output.getvalue())

    def test_selftest_only_for_generic(self):
        self.assertTrue(self.args('--selftest').selftest)
        for board in self.BOARD:
            with self.subTest(board=board), self.assertRaisesRegex(ValueError, 'generic/QEMU-only'):
                self.args('--board', board, '--selftest')

    def test_cmdline_control_character_injection_rejected(self):
        for loader in ('grub', 'systemd-boot'):
            for char in ('\n', '\r', '\0'):
                with self.subTest(loader=loader, char=char), self.assertRaisesRegex(ValueError, 'CR, LF or NUL'):
                    self.args('--bootloader', loader, '--cmdline', 'quiet' + char + 'linux /evil')
        with self.assertRaisesRegex(ValueError, 'Single quotes'):
            self.args('--cmdline', "x' ; reboot")
        self.args('--bootloader', 'systemd-boot', '--cmdline', "name='plain-data'")

    def test_shim_requires_grub_and_explicit_key_pair(self):
        for flags in (['--shim', str(self.efi)], ['--sign-key', 'unused-key'],
                      ['--sign-cert', 'unused-cert'],
                      ['--shim', str(self.efi), '--sign-key', 'unused-key'],
                      ['--bootloader', 'systemd-boot', '--shim', str(self.efi),
                       '--sign-key', 'unused-key', '--sign-cert', 'unused-cert']):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                self.args(*flags)
        args = self.args('--shim', str(self.efi), '--sign-key', str(self.base / 'unused-key'),
                         '--sign-cert', str(self.base / 'unused-cert'))
        self.assertEqual(args.shim, self.efi)
        self.assertFalse(args.sign_key.exists())

    def test_physical_board_requires_exactly_one_matching_name(self):
        for board in self.BOARD:
            for items in ([], [f'other={self.dtb}'], [f'{board}={self.dtb}', f'extra={self.dtb}']):
                with self.subTest(board=board, items=items), self.assertRaisesRegex(ValueError, 'exactly one'):
                    build.parse_dtbs(items, board)

    def test_dtb_names_unique_and_safe(self):
        for items in (['x'], ['x='], [f'../x={self.dtb}'], [f'x={self.dtb}', f'x={self.dtb}']):
            with self.subTest(items=items), self.assertRaisesRegex(ValueError, 'unique NAME=FILE'):
                build.parse_dtbs(items, 'generic')

    def test_matching_root_requires_board_and_soc(self):
        for board, compatible in build.BOARD_COMPATIBLES.items():
            with self.subTest(board=board):
                with mock.patch.object(build, 'capture', return_value=f'{compatible} qcom,sc8280xp\n') as capture:
                    self.assertEqual(build.parse_dtbs([f'{board}={self.dtb}'], board), {board: self.dtb})
                capture.assert_called_once_with(['fdtget', '-t', 's', self.dtb, '/', 'compatible'])
                for wrong in ('', compatible, 'qcom,sc8280xp', compatible + '-wrong qcom,sc8280xp'):
                    with mock.patch.object(build, 'capture', return_value=wrong), self.assertRaisesRegex(ValueError, 'root compatible'):
                        build.parse_dtbs([f'{board}={self.dtb}'], board)
                for other in set(build.BOARD_COMPATIBLES) - {board}:
                    with mock.patch.object(build, 'capture', return_value=build.BOARD_COMPATIBLES[other] + ' qcom,sc8280xp'):
                        with self.assertRaisesRegex(ValueError, 'root compatible'):
                            build.parse_dtbs([f'{board}={self.dtb}'], board)

    def test_missing_root_property_reports_validation_error(self):
        with mock.patch.object(build, 'capture', side_effect=subprocess.CalledProcessError(1, 'fdtget')):
            with self.assertRaisesRegex(ValueError, 'missing readable root compatible'):
                build.parse_dtbs([f'q8b={self.dtb}'], 'q8b')

    def test_generic_dtbs_do_not_get_board_assets_or_root_policy(self):
        with mock.patch.object(build, 'capture') as capture:
            self.assertEqual(build.parse_dtbs([], 'generic'), {})
            self.assertEqual(build.parse_dtbs([f'explicit={self.dtb}'], 'generic'), {'explicit': self.dtb})
        capture.assert_not_called()
        for content in (b'invalid', b'\xd0\x0d\xfe\xed' + struct.pack('>I', 9)):
            self.dtb.write_bytes(content)
            with self.assertRaisesRegex(ValueError, 'Invalid DTB'):
                build.parse_dtbs([f'explicit={self.dtb}'], 'generic')


class BootloaderTests(BuildFixture):
    def test_efi_loader_requires_real_arm64_pe_application_headers(self):
        build.check_efi_loader(self.efi)
        invalid = [b'MZ', self.image.read_bytes(), self.pe_bytes(machine=0x8664),
                   self.pe_bytes(machine=0x1c2), self.pe_bytes(subsystem=11),
                   self.pe_bytes(magic=0x10b), self.pe_bytes()[:-1]]
        for offset, value in ((0, b'XX'), (60, struct.pack('<I', 0xffffffff)),
                              (60, struct.pack('<I', 0)), (64, b'NOPE'),
                              (84, struct.pack('<H', 70))):
            header = bytearray(self.pe_bytes())
            header[offset:offset + len(value)] = value
            invalid.append(header)
        for content in invalid:
            with self.subTest(content=bytes(content[:8])):
                self.efi.write_bytes(content)
                with self.assertRaisesRegex(ValueError, 'PE32\\+ ARM64 EFI_APPLICATION'):
                    build.check_efi_loader(self.efi)

    def test_grub_board_menu_never_offers_generic_acpi(self):
        for board in self.BOARD:
            args = self.args('--board', board, '--bootloader', 'grub')
            with mock.patch.object(build, 'run') as run:
                loader = build.write_grub(self.tree, '1234-ABCD', args, {board: self.dtb})
            config = (self.tree / 'arm64pe/grub.cfg').read_text()
            self.assertEqual(config.count('menuentry '), 1)
            self.assertNotIn('Firmware DTB / ACPI', config)
            self.assertIn(f"devicetree '/arm64pe/dtb/{board}.dtb'", config)
            self.assertIn("'acpi=off'", config)
            self.assertNotIn('earlycon=efifb', config)
            self.assertIn('set timeout=-1', config)
            self.assertEqual(loader, self.tree / 'EFI/BOOT/BOOTAA64.EFI')
            self.assertIn(loader, run.call_args.args[0])

    def test_grub_variants_add_entries_replacing_or_removing_base_arguments(self):
        args = self.args('--board', 'gaokun3', '--bootloader', 'grub', '--cmdline', 'arm64pe.usb_gate=phy-x',
                         '--variant', 'baseline=arm64pe.usb_gate=',
                         '--variant', 'lazy iommu=iommu.strict=0 arm64pe.usb_gate=phy-y')
        with mock.patch.object(build, 'run'):
            build.write_grub(self.tree, '3973-E929', args, {'gaokun3': self.dtb})
        entries = (self.tree / 'arm64pe/grub.cfg').read_text().split('menuentry ')[1:]
        self.assertEqual(len(entries), 3)
        self.assertIn("'Explicit DTB: gaokun3' {", entries[0])
        self.assertIn("'arm64pe.usb_gate=phy-x'", entries[0])
        self.assertIn("'Explicit DTB: gaokun3 [baseline]' {", entries[1])
        self.assertNotIn('arm64pe.usb_gate', entries[1])
        self.assertIn("'Explicit DTB: gaokun3 [lazy iommu]' {", entries[2])
        self.assertIn("'iommu.strict=0' 'arm64pe.usb_gate=phy-y'", entries[2])
        self.assertNotIn('phy-x', entries[2])
        for entry in entries:
            self.assertIn("'arm64.nopauth'", entry)
            self.assertIn("'acpi=off'", entry)
            self.assertIn("devicetree '/arm64pe/dtb/gaokun3.dtb'", entry)

    def test_board_build_refuses_missing_backup_tools_unless_waived(self):
        def which(name):
            return None if name.startswith('partclone.') else '/usr/bin/' + name

        for extra, expected in (((), ValueError), (('--without-backup-tools',), None)):
            args = self.args('--board', 'gaokun3', '--bootloader', 'grub', '--dtb', f'gaokun3={self.dtb}', *extra)
            with (mock.patch.object(build, 'parse_args', return_value=args),
                  mock.patch.object(build.platform, 'system', return_value='Linux'),
                  mock.patch.object(build.platform, 'machine', return_value='aarch64'),
                  mock.patch.object(build.shutil, 'which', side_effect=which),
                  mock.patch.object(build, 'check_kernel', side_effect=KeyboardInterrupt)):
                # check_kernel is the first step after the tool checks.
                with self.subTest(extra=extra):
                    if expected:
                        with self.assertRaisesRegex(ValueError, 'Missing tools: partclone.ext4'):
                            build.main()
                    else:
                        with self.assertRaises(KeyboardInterrupt):
                            build.main()

    def test_variant_and_esp_serial_validation(self):
        for bad in (['--variant', 'no-separator'], ['--variant', '=x=1'], ['--variant', 'a=acpi=force'],
                    ['--variant', "it's=x=1"], ['--esp-serial', '3973-E929'], ['--esp-serial', 'XYZ12345']):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.args('--bootloader', 'grub', *bad)
        with self.assertRaisesRegex(ValueError, '--variant requires --bootloader grub'):
            self.args('--bootloader', 'systemd-boot', '--variant', 'a=x=1')
        self.assertEqual(self.args('--esp-serial', '3973e929').esp_serial, '3973e929')

    def test_generic_grub_keeps_firmware_and_explicit_entries(self):
        args = self.args('--cmdline', '$root; reboot')
        with mock.patch.object(build, 'run'):
            build.write_grub(self.tree, '1234-ABCD', args, {'tw220': self.dtb})
        config = (self.tree / 'arm64pe/grub.cfg').read_text()
        self.assertEqual(config.count('menuentry '), 2)
        self.assertIn('Firmware DTB / ACPI', config)
        self.assertEqual(config.count('acpi=off'), 1)
        self.assertEqual(config.count('earlycon=efifb'), 2)
        self.assertIn("'$root;' 'reboot'", config)

    def test_systemd_boot_console_and_selected_dtb_paths(self):
        args = self.args('--board', 'gaokun3')
        loader = build.write_systemd_boot(self.tree, args, {'gaokun3': self.dtb})
        self.assertEqual(loader.read_bytes(), self.efi.read_bytes())
        config = (self.tree / 'loader/loader.conf').read_text()
        self.assertEqual(config, 'default arm64pe-dtb-gaokun3.conf\ntimeout menu-force\n'
                         'console-mode keep\neditor no\nauto-entries no\nauto-firmware no\n')
        entries = list((self.tree / 'loader/entries').iterdir())
        self.assertEqual([p.name for p in entries], ['arm64pe-dtb-gaokun3.conf'])
        content = entries[0].read_text()
        for text in ('linux /arm64pe/Image\n', 'initrd /arm64pe/initrd.img\n',
                     'devicetree /arm64pe/dtb/gaokun3.dtb\n', 'acpi=off'):
            self.assertIn(text, content)
        self.assertNotIn('earlycon=efifb', content)
        self.assertNotIn('Firmware DTB / ACPI', content)

    def test_systemd_boot_editor_flag(self):
        args = self.args('--board', 'gaokun3', '--editor')
        build.write_systemd_boot(self.tree, args, {'gaokun3': self.dtb})
        self.assertIn('editor yes\n', (self.tree / 'loader/loader.conf').read_text())

    def test_editor_requires_systemd_boot(self):
        with self.assertRaises(ValueError):
            self.args('--editor')

    def test_generic_systemd_boot_keeps_explicit_entries_without_name_collision(self):
        args = self.args('--bootloader', 'systemd-boot')
        build.write_systemd_boot(self.tree, args, {'firmware': self.dtb})
        entries = self.tree / 'loader/entries'
        self.assertEqual(len(list(entries.iterdir())), 2)
        generic = (entries / 'arm64pe-firmware.conf').read_text()
        explicit = (entries / 'arm64pe-dtb-firmware.conf').read_text()
        self.assertNotIn('devicetree', generic)
        self.assertNotIn('acpi=off', generic)
        self.assertIn('devicetree /arm64pe/dtb/firmware.dtb', explicit)
        self.assertIn('acpi=off', explicit)

    def test_selftest_timeouts_and_console_on_both_loaders(self):
        for loader in ('grub', 'systemd-boot'):
            args = self.args('--bootloader', loader, '--selftest')
            if loader == 'grub':
                with mock.patch.object(build, 'run'):
                    build.write_grub(self.tree, '1234-ABCD', args, {})
                content = (self.tree / 'arm64pe/grub.cfg').read_text()
                self.assertIn('set timeout=0', content)
            else:
                build.write_systemd_boot(self.tree, args, {})
                self.assertIn('timeout 0\n', (self.tree / 'loader/loader.conf').read_text())
                content = (self.tree / 'loader/entries/arm64pe-firmware.conf').read_text()
            self.assertIn('arm64pe.selftest=1', content)
            self.assertIn('console=ttyAMA0,115200', content)

    def test_writers_reject_injection_even_without_cli_validation(self):
        for loader in ('grub', 'systemd-boot'):
            for char in ('\r', '\n', '\0'):
                args = self.args('--bootloader', loader)
                args.cmdline = 'quiet' + char + 'initrd /evil'
                with mock.patch.object(build, 'run') as run, self.assertRaises(ValueError):
                    if loader == 'grub':
                        build.write_grub(self.tree, '1234-ABCD', args, {})
                    else:
                        build.write_systemd_boot(self.tree, args, {})
                run.assert_not_called()
                self.assertFalse((self.tree / 'loader').exists())
                self.assertFalse((self.tree / 'arm64pe/grub.cfg').exists())

    def test_dtb_acpi_policy_cannot_be_overridden(self):
        for loader in ('grub', 'systemd-boot'):
            for commandline in ('acpi=force', 'quiet -- init-option'):
                args = self.args('--board', 'tw220', '--bootloader', loader, '--cmdline', commandline)
                with self.assertRaisesRegex(ValueError, 'DTB entries require acpi=off'):
                    build.kernel_commandline(args, 'tw220')

    def test_shim_changes_grub_output_to_second_stage(self):
        args = self.args('--shim', str(self.efi), '--sign-key', str(self.base / 'unused-key'),
                         '--sign-cert', str(self.base / 'unused-cert'))
        with mock.patch.object(build, 'run') as run:
            loader = build.write_grub(self.tree, '1234-ABCD', args, {})
        self.assertEqual(loader, self.tree / 'EFI/BOOT/grubaa64.efi')
        self.assertIn(loader, run.call_args.args[0])
        self.assertFalse((self.tree / 'EFI/BOOT/BOOTAA64.EFI').exists())

    def test_sign_verifies_then_replaces_only_requested_stage(self):
        original = self.efi.read_bytes()
        key, cert = self.base / 'unused-key', self.base / 'unused-cert'
        signed = self.efi.with_suffix('.efi.signed')

        def fake_run(command):
            if command[0] == 'sbsign':
                signed.write_bytes(original + b'mock-signature')

        with mock.patch.object(build, 'run', side_effect=fake_run) as run:
            build.sign(self.efi, key, cert)
        self.assertEqual(run.call_args_list, [
            mock.call(['sbsign', '--key', key, '--cert', cert, '--output', signed, self.efi]),
            mock.call(['sbverify', '--cert', cert, signed])])
        self.assertEqual(self.efi.read_bytes(), original + b'mock-signature')
        self.assertFalse(signed.exists())
        self.assertFalse(key.exists())

    def test_package_copies_loader_directory_only_when_present(self):
        for with_loader in (False, True):
            output = self.base / ('pack-loader' if with_loader else 'pack-grub')
            output.mkdir()
            if with_loader:
                (self.tree / 'loader').mkdir()
            # Sparse temporary image files only; no external tool or bulk copy runs.
            with mock.patch.object(build, 'run') as run, mock.patch.object(build.shutil, 'copyfileobj'):
                image = build.package_image(self.tree, output, '1234ABCD')
            copy = next(call.args[0] for call in run.call_args_list if call.args[0][0] == 'mcopy')
            self.assertIn(self.tree / 'EFI', copy)
            self.assertIn(self.tree / 'arm64pe', copy)
            self.assertEqual(self.tree / 'loader' in copy, with_loader)
            self.assertTrue(image.is_file())


class BuildPipelineTests(BuildFixture):
    @contextmanager
    def mocked_build(self, args, compatible=None):
        def fake_run(command, **kwargs):
            if command[0] == 'fdtget':
                if isinstance(compatible, Exception):
                    raise compatible
                root = compatible if compatible is not None else build.BOARD_COMPATIBLES[args.board] + ' qcom,sc8280xp'
                return subprocess.CompletedProcess(command, 0, stdout=root + '\n')
            if command[0] == 'grub-mkstandalone':
                Path(command[command.index('-o') + 1]).write_bytes(self.pe_bytes())
                return subprocess.CompletedProcess(command, 0)
            self.fail(f'Unexpected external command: {command}')

        def fake_rootfs(root, args):
            root.mkdir()
            return ['nvme']

        def fake_initramfs(root, output):
            output.write_bytes(b'mocked initramfs')

        def fake_package(tree, output, serial):
            image = output / 'arm64pe.img'
            image.write_bytes(b'mocked disk image')
            return image

        def fake_sign(path, key, cert):
            # No key/cert is opened and no signing program runs.
            path.write_bytes(path.read_bytes() + b'mocked signature')

        with (mock.patch.object(build, 'parse_args', return_value=args),
              mock.patch.object(build.platform, 'system', return_value='Linux'),
              mock.patch.object(build.platform, 'machine', return_value='aarch64'),
              mock.patch.object(build, 'require_tools') as tools,
              mock.patch.object(build, 'run', side_effect=fake_run) as run,
              mock.patch.object(build, 'ensure_board_framebuffer',
                                return_value={'status': 'mocked'}) as framebuffer,
              mock.patch.object(build, 'make_rootfs', side_effect=fake_rootfs) as rootfs,
              mock.patch.object(build, 'write_initramfs', side_effect=fake_initramfs),
              mock.patch.object(build, 'package_image', side_effect=fake_package) as package,
              mock.patch.object(build, 'sign', side_effect=fake_sign) as sign,
              mock.patch('sys.stdout', new=io.StringIO())):
            yield {'tools': tools, 'run': run, 'rootfs': rootfs, 'package': package,
                   'sign': sign, 'framebuffer': framebuffer}

    def test_mocked_physical_build_manifests_and_conditional_tools(self):
        for board in self.BOARD:
            args = self.args('--board', board, '--dtb', f'{board}={self.dtb}',
                             '--output', str(self.base / ('output-' + board)))
            original = self.dtb.read_bytes()
            with self.mocked_build(args) as calls:
                build.main()
            self.assertEqual(self.dtb.read_bytes(), original)
            manifest = json.loads((args.output / 'build.json').read_text())
            self.assertEqual((manifest['board'], manifest['display'], manifest['bootloader']),
                             (board, 'msm', 'systemd-boot' if board == 'gaokun3' else 'grub'))
            self.assertEqual(manifest['compatible'], build.BOARD_COMPATIBLES[board])
            self.assertEqual(manifest['hardware_validation'], 'not-performed')
            self.assertEqual(manifest['secure_boot_trust'], 'not-verified')
            self.assertFalse(manifest['signed'])
            self.assertFalse(manifest['shim'])
            self.assertIsNone(manifest['firmware_input'])
            self.assertEqual(manifest['dtbs'], [board])
            self.assertEqual(manifest['dtb_hashes'], {board: hashlib.sha256(self.dtb.read_bytes()).hexdigest()})
            self.assertEqual(manifest['framebuffer'], {board: {'status': 'mocked'}})
            calls['framebuffer'].assert_called_once_with(
                args.output / 'esp/arm64pe/dtb' / (board + '.dtb'), board)
            self.assertIn('esp/EFI/BOOT/BOOTAA64.EFI', manifest['files'])
            self.assertIn('arm64pe.img', manifest['files'])
            if board == 'gaokun3':
                self.assertIn('esp/loader/loader.conf', manifest['files'])
                self.assertIn('esp/loader/entries/arm64pe-dtb-gaokun3.conf', manifest['files'])
            self.assertNotIn('supported', manifest)
            notes = ' '.join(manifest['notes'])
            for text in ('matched board-patched', 'bridge compatible/patch correctness',
                         'module ABI compatibility', 'root compatibles only', 'NVMe or fixed-host USB'):
                self.assertIn(text, notes)
            tools = [tool for call in calls['tools'].call_args_list for tool in call.args[0]]
            self.assertIn('fdtget', tools)
            self.assertEqual('fdtput' in tools, board in ('tw220', 'gaokun3'))
            self.assertEqual('grub-mkstandalone' in tools, board != 'gaokun3')
            calls['sign'].assert_not_called()

    def test_generic_main_retains_qemu_default(self):
        args = self.args('--selftest')
        with self.mocked_build(args) as calls:
            build.main()
        manifest = json.loads((args.output / 'build.json').read_text())
        self.assertEqual(manifest['board'], 'generic')
        self.assertEqual(manifest['display'], 'firmware')
        self.assertEqual(manifest['bootloader'], 'grub')
        self.assertIsNone(manifest['compatible'])
        self.assertTrue(manifest['selftest'])
        self.assertEqual(manifest['dtb_hashes'], {})
        self.assertEqual(manifest['framebuffer'], {})
        tools = [tool for call in calls['tools'].call_args_list for tool in call.args[0]]
        self.assertNotIn('fdtget', tools)
        self.assertEqual([call.args[0][0] for call in calls['run'].call_args_list], ['grub-mkstandalone'])

    def test_shim_main_signs_kernel_and_grub_but_not_vendor_shim(self):
        args = self.args('--board', 'q8b', '--dtb', f'q8b={self.dtb}', '--shim', str(self.efi),
                         '--sign-key', str(self.base / 'unused-key'), '--sign-cert', str(self.base / 'unused-cert'))
        original = self.efi.read_bytes()
        with self.mocked_build(args) as calls:
            build.main()
        tree = args.output / 'esp'
        kernel, stage = tree / 'arm64pe/Image', tree / 'EFI/BOOT/grubaa64.efi'
        fallback = tree / 'EFI/BOOT/BOOTAA64.EFI'
        self.assertEqual(calls['sign'].call_args_list, [mock.call(kernel, args.sign_key, args.sign_cert),
                                                      mock.call(stage, args.sign_key, args.sign_cert)])
        self.assertEqual(fallback.read_bytes(), original)
        self.assertEqual(self.efi.read_bytes(), original)
        self.assertTrue(stage.read_bytes().endswith(b'mocked signature'))
        manifest = json.loads((args.output / 'build.json').read_text())
        self.assertTrue(manifest['shim'])
        self.assertTrue(manifest['signed'])
        self.assertEqual(manifest['signed_files'], ['esp/arm64pe/Image', 'esp/EFI/BOOT/grubaa64.efi'])
        for path in (kernel, stage, fallback):
            relative = str(path.relative_to(args.output))
            self.assertEqual(manifest['files'][relative], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertFalse(args.sign_key.exists())
        self.assertFalse(args.sign_cert.exists())

    def test_direct_signing_uses_fallback_for_each_loader(self):
        for loader in ('grub', 'systemd-boot'):
            args = self.args('--bootloader', loader, '--output', str(self.base / ('signed-' + loader)),
                             '--sign-key', str(self.base / 'unused-key'), '--sign-cert', str(self.base / 'unused-cert'))
            with self.mocked_build(args) as calls:
                build.main()
            tree = args.output / 'esp'
            self.assertEqual([call.args[0] for call in calls['sign'].call_args_list],
                             [tree / 'arm64pe/Image', tree / 'EFI/BOOT/BOOTAA64.EFI'])
            manifest = json.loads((args.output / 'build.json').read_text())
            self.assertEqual(manifest['signed_files'], ['esp/arm64pe/Image', 'esp/EFI/BOOT/BOOTAA64.EFI'])
            self.assertFalse(manifest['shim'])
            self.assertFalse((tree / 'EFI/BOOT/grubaa64.efi').exists())

    def test_missing_or_swapped_dtb_rejected_before_output_creation(self):
        cases = [([], None), (['--dtb', f'tw220={self.dtb}'], None),
                 (['--dtb', f'q8b={self.dtb}'], 'ntmer,tw220 qcom,sc8280xp'),
                 (['--dtb', f'q8b={self.dtb}'], 'radxa,dragon-q8b'),
                 (['--dtb', f'q8b={self.dtb}'], subprocess.CalledProcessError(1, 'fdtget'))]
        for flags, compatible in cases:
            args = self.args('--board', 'q8b', *flags)
            with self.subTest(flags=flags, compatible=compatible):
                with self.mocked_build(args, compatible) as calls, self.assertRaises(ValueError):
                    build.main()
                self.assertFalse(args.output.exists())
                calls['rootfs'].assert_not_called()
                calls['package'].assert_not_called()

    def test_wrong_loader_architecture_rejected_before_output_creation(self):
        self.efi.write_bytes(self.pe_bytes(machine=0x8664))
        for flags in (['--bootloader', 'systemd-boot'],
                      ['--shim', str(self.efi), '--sign-key', str(self.base / 'unused-key'),
                       '--sign-cert', str(self.base / 'unused-cert')]):
            args = self.args(*flags)
            with self.mocked_build(args) as calls, self.assertRaisesRegex(ValueError, 'ARM64 EFI_APPLICATION'):
                build.main()
            self.assertFalse(args.output.exists())
            calls['rootfs'].assert_not_called()
            calls['sign'].assert_not_called()

    def test_wrong_generated_grub_architecture_never_signed_or_packaged(self):
        args = self.args('--sign-key', str(self.base / 'unused-key'), '--sign-cert', str(self.base / 'unused-cert'))

        def wrong_grub(tree, fsuuid, args, dtbs):
            path = tree / 'EFI/BOOT/BOOTAA64.EFI'
            path.write_bytes(self.pe_bytes(machine=0x8664))
            return path

        with (self.mocked_build(args) as calls,
              mock.patch.object(build, 'write_grub', side_effect=wrong_grub),
              self.assertRaisesRegex(ValueError, 'ARM64 EFI_APPLICATION')):
            build.main()
        calls['sign'].assert_not_called()
        calls['package'].assert_not_called()

    def test_rootfs_board_metadata_format_without_copying_host_assets(self):
        for board in ('generic', 'q8b', 'tw220', 'gaokun3'):
            args = self.args('--board', board)
            root = self.base / ('rootfs-' + board)
            with (mock.patch.object(build.shutil, 'which', return_value='mock-binary'),
                  mock.patch.object(build, 'add_binary'),
                  mock.patch.object(build, 'capture', return_value=''),
                  mock.patch.object(build, 'copy_file'),
                  mock.patch.object(build.shutil, 'copytree'),
                  mock.patch.object(build.sysconfig, 'get_path', return_value='/usr/lib/python-fixture'),
                  mock.patch.object(Path, 'rglob', return_value=[]),
                  mock.patch.object(Path, 'is_dir', return_value=False),
                  mock.patch.object(Path, 'is_file', return_value=False)):
                build.make_rootfs(root, args)
            metadata = json.loads((root / 'etc/arm64pe-board.json').read_text())
            self.assertEqual(metadata, {'board': board, 'display': args.display,
                                        'compatible': build.BOARD_COMPATIBLES.get(board)})


@unittest.skipUnless(all(shutil.which(tool) for tool in ('dtc', 'fdtget', 'fdtput')),
                     'dtc/fdtget/fdtput are required for real DTB tests')
class FramebufferTests(BuildFixture):
    # Independent fixture: geometry transcribed from the board records
    # (EwokOS 8gen3 reserved-FB constants, q8b community gaokun3/TW220 DTS).
    COMPATIBLE = {'q8b': 'radxa,dragon-q8b', 'tw220': 'ntmer,tw220', 'gaokun3': 'huawei,gaokun3'}
    GEOMETRY = {'gaokun3': (1600, 2560, 6400), 'tw220': (2560, 1600, 10240)}
    NODE = '/chosen/framebuffer@c6200000'

    def make_dtb(self, board='gaokun3', fb_node=None, root_cells=2, chosen_cells=None,
                 with_chosen=True):
        chosen = '\tchosen {\n'
        if chosen_cells is not None:
            chosen += (f'\t\t#address-cells = <{chosen_cells}>;\n'
                       f'\t\t#size-cells = <{chosen_cells}>;\n')
        chosen += (fb_node or '') + '\t};\n'
        source = self.base / 'fixture.dts'
        target = self.base / 'fixture.dtb'
        source.write_text('/dts-v1/;\n/ {\n'
                          f'\t#address-cells = <{root_cells}>;\n'
                          f'\t#size-cells = <{root_cells}>;\n'
                          f'\tcompatible = "{self.COMPATIBLE[board]}", "qcom,sc8280xp";\n'
                          + (chosen if with_chosen else '') + '};\n')
        subprocess.run(['dtc', '-I', 'dts', '-O', 'dtb', '-o', str(target), str(source)],
                       check=True, stderr=subprocess.DEVNULL)
        return target

    def fb_node(self, width, height, stride, size='0x02400000', fmt='a8r8g8b8', complete=True):
        node = ('\t\tframebuffer@c6200000 {\n'
                '\t\t\tcompatible = "simple-framebuffer";\n'
                f'\t\t\treg = <0x0 0xc6200000 0x0 {size}>;\n')
        if complete:
            node += (f'\t\t\twidth = <{width}>;\n\t\t\theight = <{height}>;\n'
                     f'\t\t\tstride = <{stride}>;\n\t\t\tformat = "{fmt}";\n')
        return node + '\t\t};\n'

    def read(self, path, prop, kind='i'):
        return subprocess.check_output(['fdtget', '-t', kind, str(path), self.NODE, prop],
                                       text=True).strip()

    def test_injects_documented_geometry_idempotently(self):
        for board, (width, height, stride) in self.GEOMETRY.items():
            with self.subTest(board=board):
                path = self.make_dtb(board)
                info = build.ensure_board_framebuffer(path, board)
                self.assertEqual(info['status'], 'injected')
                self.assertEqual((info['width'], info['height'], info['stride']),
                                 (width, height, stride))
                self.assertEqual(info['base'], '0xc6200000')
                self.assertEqual(subprocess.check_output(
                    ['fdtget', '-l', str(path), '/'], text=True).split(), ['chosen'])
                self.assertEqual(self.read(path, 'compatible', 's'), 'simple-framebuffer')
                self.assertEqual([int(v) & 0xffffffff for v in self.read(path, 'reg').split()],
                                 [0, 0xc6200000, 0, 0x02400000])
                self.assertEqual(self.read(path, 'width'), str(width))
                self.assertEqual(self.read(path, 'height'), str(height))
                self.assertEqual(self.read(path, 'stride'), str(stride))
                self.assertEqual(self.read(path, 'format', 's'), 'a8r8g8b8')
                first = path.read_bytes()
                again = build.ensure_board_framebuffer(path, board)
                self.assertEqual(again['status'], 'present')
                self.assertEqual(path.read_bytes(), first)

    def test_existing_correct_node_preserved(self):
        for board, geometry in self.GEOMETRY.items():
            with self.subTest(board=board):
                path = self.make_dtb(board, self.fb_node(*geometry))
                original = path.read_bytes()
                info = build.ensure_board_framebuffer(path, board)
                self.assertEqual(info['status'], 'present')
                self.assertEqual(path.read_bytes(), original)

    def test_wrong_geometry_rejected_without_rewrite(self):
        cases = [self.fb_node(2560, 1600, 10240),                    # swapped board layout
                 self.fb_node(1600, 2560, 6400, size='0x00f00000'),  # smaller than pixel buffer
                 self.fb_node(1600, 2560, 6400, size='0x03000000'),  # beyond reserved region
                 self.fb_node(1600, 2560, 6400, fmt='x8r8g8b8')]     # wrong pixel format
        for node in cases:
            path = self.make_dtb('gaokun3', node)
            original = path.read_bytes()
            with self.subTest(node=node), self.assertRaisesRegex(ValueError, 'refusing to rewrite'):
                build.ensure_board_framebuffer(path, 'gaokun3')
            self.assertEqual(path.read_bytes(), original)

    def test_exact_pixel_buffer_size_accepted(self):
        # r4 DTB style: reg covers exactly stride*height, not the whole region.
        path = self.make_dtb('gaokun3', self.fb_node(1600, 2560, 6400, size='0x00fa0000'))
        original = path.read_bytes()
        info = build.ensure_board_framebuffer(path, 'gaokun3')
        self.assertEqual(info['status'], 'present')
        self.assertEqual(info['size'], '0xfa0000')
        self.assertEqual(path.read_bytes(), original)

    def test_incomplete_node_rejected(self):
        path = self.make_dtb('gaokun3', self.fb_node(1600, 2560, 6400, complete=False))
        original = path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'lacks width'):
            build.ensure_board_framebuffer(path, 'gaokun3')
        self.assertEqual(path.read_bytes(), original)

    def test_other_boards_untouched(self):
        for board in ('q8b', 'generic'):
            path = self.make_dtb('q8b')
            original = path.read_bytes()
            self.assertEqual(build.ensure_board_framebuffer(path, board),
                             {'status': 'not-applicable'})
            self.assertEqual(path.read_bytes(), original)

    def test_missing_chosen_created_with_cells(self):
        path = self.make_dtb('gaokun3', with_chosen=False)
        info = build.ensure_board_framebuffer(path, 'gaokun3')
        self.assertEqual(info['status'], 'injected')
        for prop in ('#address-cells', '#size-cells'):
            self.assertEqual(subprocess.check_output(
                ['fdtget', '-t', 'i', str(path), '/chosen', prop], text=True).strip(), '2')
        self.assertEqual(self.read(path, 'width'), '1600')

    def test_address_cells_guard(self):
        for kwargs in ({'chosen_cells': 1}, {'root_cells': 1}):
            path = self.make_dtb('gaokun3', **kwargs)
            original = path.read_bytes()
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                build.ensure_board_framebuffer(path, 'gaokun3')
            self.assertEqual(path.read_bytes(), original)

    def test_gaokun3_console_rotation_default_and_override(self):
        flags = ['--board', 'gaokun3', '--dtb', f'gaokun3={self.dtb}']
        args = self.args(*flags)
        self.assertIn('fbcon=rotate:1', build.kernel_commandline(args, 'gaokun3'))
        args = self.args(*flags, '--cmdline', 'fbcon=rotate:3')
        commandline = build.kernel_commandline(args, 'gaokun3')
        self.assertIn('fbcon=rotate:3', commandline)
        self.assertNotIn('fbcon=rotate:1', commandline)
        for board in ('tw220', 'q8b'):
            args = self.args('--board', board, '--dtb', f'{board}={self.dtb}')
            self.assertNotIn('fbcon=rotate', build.kernel_commandline(args, board))
        self.assertNotIn('fbcon=rotate', build.kernel_commandline(self.args(), None))

    def test_gaokun3_pauth_and_simpledrm_quirks(self):
        flags = ['--board', 'gaokun3', '--dtb', f'gaokun3={self.dtb}']
        commandline = build.kernel_commandline(self.args(*flags), 'gaokun3')
        self.assertIn('arm64.nopauth', commandline)
        self.assertIn('initcall_blacklist=simpledrm_platform_driver_init', commandline)
        self.assertIn('usbhid.quirks=0x12d1:0x10b8:0x20000000', commandline)
        args = self.args(*flags, '--cmdline',
                         'arm64.nopauth initcall_blacklist=simpledrm_platform_driver_init '
                         'usbhid.quirks=0x12d1:0x10b8:0x20000000')
        commandline = build.kernel_commandline(args, 'gaokun3')
        self.assertEqual(commandline.split().count('arm64.nopauth'), 1)
        self.assertEqual(
            commandline.split().count('initcall_blacklist=simpledrm_platform_driver_init'), 1)
        self.assertEqual(commandline.split().count('usbhid.quirks=0x12d1:0x10b8:0x20000000'), 1)
        for board in ('tw220', 'q8b'):
            args = self.args('--board', board, '--dtb', f'{board}={self.dtb}')
            commandline = build.kernel_commandline(args, board)
            self.assertNotIn('arm64.nopauth', commandline)
            self.assertNotIn('initcall_blacklist', commandline)
            self.assertNotIn('usbhid.quirks', commandline)
        self.assertNotIn('arm64.nopauth', build.kernel_commandline(self.args(), None))


if __name__ == '__main__':
    unittest.main()
