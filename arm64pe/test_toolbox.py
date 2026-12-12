"""No live devices: topology fixtures, temporary regular files and syscall mocks."""

import argparse
import contextlib
import dataclasses
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import struct
import shutil
import sys
import tempfile
import time
import types
import unittest
from unittest import mock
import zlib

import toolbox as t

_REAL_REFUSE_SAME_DISK = t.refuse_same_disk
_REAL_MOUNT_BOOT_BACKUP = t.mount_boot_backup
_REAL_REQUIRE_PERSISTENT_DEST = t.require_persistent_dest


class TempCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.quiet = contextlib.ExitStack()
        self.quiet.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.quiet.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.quiet.enter_context(mock.patch.object(t, "refuse_same_disk", return_value=None))
        self.quiet.enter_context(mock.patch.object(t, "mount_boot_backup", return_value=None))
        self.quiet.enter_context(mock.patch.object(t, "require_persistent_dest", return_value=None))
        self.quiet.enter_context(mock.patch.object(t.os, "sync", return_value=None))
        self.quiet.enter_context(mock.patch.object(t, "DIAG_RUN", str(self.root / "diag-run")))
        self.addCleanup(self.quiet.close)

    def image(self, data=None, compressed=False, whole=True):
        data = data if data is not None else b"0123456789abcdef" * 128
        path = self.root / "image.bin"
        path.write_bytes(gzip.compress(data) if compressed else data)
        metadata = {"format": t.RAW_FORMAT, "version": 1, "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(), "sector_size": 512,
                    "whole_disk": whole, "compression": "gzip" if compressed else "none"}
        Path(str(path) + t.SIDECAR).write_text(json.dumps(metadata))
        return path, data, metadata

    def fake_device(self, size=2048, whole=True):
        path = self.root / "fake-target"
        path.write_bytes(b"X" * size)
        fd = os.open(path, os.O_RDWR)
        self.addCleanup(os.close, fd)
        device = mock.MagicMock()
        device.path = "/dev/canonical"
        device.original = "/dev/alias"
        device.fd = fd
        device.size = size
        device.sector_size = 512
        device.whole_disk = whole
        device.number = (8, 0)
        device.__enter__.return_value = device
        device.__exit__.return_value = False
        return device, path


class ConfirmationTests(TempCase):
    def test_wrong_confirmation_never_rechecks_or_writes(self):
        device, path = self.fake_device()
        for text in ("yes", "RESTORE /dev/alias", "RESTORE /dev/canonical ", ""):
            with self.assertRaises(t.Refused):
                t.confirm("RESTORE", device, text)
        device.recheck.assert_not_called()
        self.assertEqual(path.read_bytes(), b"X" * 2048)

    def test_exact_confirmation(self):
        device, _ = self.fake_device()
        t.confirm("GPT-INIT", device, "GPT-INIT /dev/canonical")
        device.recheck.assert_called_once()

    def test_noninteractive_requires_explicit_confirmation(self):
        device, _ = self.fake_device()
        with mock.patch.object(t.sys.stdin, "isatty", return_value=False), self.assertRaises(t.Refused):
            t.confirm("RESTORE", device)

    def test_interactive_eof_and_interrupt_cancel(self):
        device, _ = self.fake_device()
        for error in (EOFError, KeyboardInterrupt):
            with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                    mock.patch("builtins.input", side_effect=error), self.assertRaises(t.Refused):
                t.confirm("RESTORE", device)
        device.recheck.assert_not_called()

    def test_device_alias_retarget_is_detected(self):
        first, second = self.root / "first", self.root / "second"
        first.write_bytes(b"first")
        second.write_bytes(b"second")
        alias = self.root / "device-alias"
        alias.symlink_to(first)
        device = t.Device.__new__(t.Device)
        device.original, device.path = str(alias), str(first.resolve())
        alias.unlink()
        alias.symlink_to(second)
        with self.assertRaisesRegex(t.Refused, "symlink changed"):
            device.recheck()

    def test_nonroot_refused_before_device_open(self):
        device = t.Device.__new__(t.Device)
        with mock.patch.object(t.os, "geteuid", return_value=1000), \
                mock.patch.object(t.os, "open") as opened, self.assertRaisesRegex(t.Refused, "root"):
            device.__enter__()
        opened.assert_not_called()

    def test_postconfirmation_device_change_refused(self):
        device, _ = self.fake_device()
        device.recheck.side_effect = t.Refused("changed")
        with self.assertRaisesRegex(t.Refused, "changed"):
            t.confirm("RESTORE", device, "RESTORE /dev/canonical")


class ImageTests(TempCase):
    def test_backup_creates_verifiable_raw_and_gzip_bundles(self):
        for compressed in (False, True):
            device, target = self.fake_device()
            path = self.root / ("backup.gz" if compressed else "backup.raw")
            args = argparse.Namespace(device="/dev/alias", file=str(path), gzip=compressed)
            with mock.patch.object(t, "Device", return_value=device):
                t.backup(args)
            with t.Bundle(str(path)) as bundle:
                self.assertEqual(bundle.verify(), hashlib.sha256(target.read_bytes()).hexdigest())
                self.assertTrue(bundle.metadata["whole_disk"])
                self.assertEqual(bundle.metadata["sector_size"], 512)

    def test_backup_short_read_cleans_partial_output(self):
        device, _ = self.fake_device()
        device.size = 4096
        path = self.root / "partial"
        args = argparse.Namespace(device="/dev/alias", file=str(path), gzip=True)
        with mock.patch.object(t, "Device", return_value=device), self.assertRaisesRegex(t.Refused, "Short"):
            t.backup(args)
        self.assertFalse(path.exists())
        self.assertFalse(Path(str(path) + t.SIDECAR).exists())

    def test_raw_and_gzip_verify(self):
        for compressed in (False, True):
            path, data, _ = self.image(compressed=compressed)
            with t.Bundle(str(path)) as bundle:
                self.assertEqual(bundle.verify(), hashlib.sha256(data).hexdigest())

    def test_truncated_raw_and_gzip(self):
        for compressed in (False, True):
            path, _, _ = self.image(compressed=compressed)
            path.write_bytes(path.read_bytes()[:-5])
            with t.Bundle(str(path)) as bundle, self.assertRaises((t.Refused, EOFError, OSError)):
                bundle.verify()

    def test_corrupt_gzip_trailer(self):
        path, _, _ = self.image(compressed=True)
        content = bytearray(path.read_bytes())
        content[-8] ^= 1
        path.write_bytes(content)
        with t.Bundle(str(path)) as bundle, self.assertRaises((t.Refused, OSError)):
            bundle.verify()

    def test_trailing_raw_and_gzip_data_rejected(self):
        for compressed in (False, True):
            path, _, _ = self.image(compressed=compressed)
            with path.open("ab") as stream:
                stream.write(gzip.compress(b"extra") if compressed else b"extra")
            with t.Bundle(str(path)) as bundle, self.assertRaises(t.Refused):
                bundle.verify()

    def test_bad_digest(self):
        path, _, meta = self.image()
        meta["sha256"] = "0" * 64
        Path(str(path) + t.SIDECAR).write_text(json.dumps(meta))
        with t.Bundle(str(path)) as bundle, self.assertRaisesRegex(t.Refused, "SHA256"):
            bundle.verify()

    def test_bad_manifest_fields(self):
        changes = [("version", 2), ("version", True), ("format", "unknown"), ("bytes", -1),
                   ("bytes", True), ("bytes", 513), ("sector_size", 513),
                   ("sha256", "not-a-digest"), ("whole_disk", "true"), ("compression", "xz")]
        for key, value in changes:
            with self.subTest(key=key, value=value):
                path, _, meta = self.image()
                meta[key] = value
                Path(str(path) + t.SIDECAR).write_text(json.dumps(meta))
                with self.assertRaises(t.Refused), t.Bundle(str(path)):
                    pass

    def test_missing_duplicate_truncated_and_oversized_manifest(self):
        path, _, _ = self.image()
        manifest = Path(str(path) + t.SIDECAR)
        manifest.unlink()
        with self.assertRaises(FileNotFoundError), t.Bundle(str(path)):
            pass
        for content in ('{"format":"a","format":"b"}', '{"version":', " " * 65537):
            manifest.write_text(content)
            with self.assertRaises((t.Refused, ValueError)), t.Bundle(str(path)):
                pass

    def test_input_symlinks_and_regular_device_targets_rejected(self):
        path, _, _ = self.image()
        link = self.root / "alias"
        link.symlink_to(path)
        with self.assertRaises(OSError), t.InputFile(str(link)):
            pass
        with self.assertRaisesRegex(t.Refused, "block device"):
            t.Device(str(path), writing=True)
        with self.assertRaisesRegex(t.Refused, "block device"):
            t.Device(str(link), writing=True)

    def test_input_replacement_and_manifest_edits_detected(self):
        path, data, _ = self.image()
        with t.Bundle(str(path)) as bundle:
            path.unlink()
            path.write_bytes(data)
            with self.assertRaises(t.Refused):
                bundle.check()
        path, _, _ = self.image()
        with t.Bundle(str(path)) as bundle:
            with Path(str(path) + t.SIDECAR).open("a") as stream:
                stream.write(" ")
            with self.assertRaises(t.Refused):
                bundle.check()

    def test_restore_corruption_and_cancellation_write_nothing(self):
        for corrupt in (False, True):
            path, _, _ = self.image(compressed=True)
            if corrupt:
                path.write_bytes(path.read_bytes()[:-4])
            device, target = self.fake_device()
            args = argparse.Namespace(file=str(path), device="/dev/alias", confirm="wrong")
            with mock.patch.object(t, "Device", return_value=device), \
                    self.assertRaises((t.Refused, EOFError, OSError)):
                t.restore(args)
            self.assertEqual(target.read_bytes(), b"X" * 2048)

    def test_successful_restore_readback_and_larger_partition_tail(self):
        for whole in (True, False):
            path, data, _ = self.image(compressed=True, whole=whole)
            size = len(data) if whole else len(data) + 512
            device, target = self.fake_device(size=size, whole=whole)
            args = argparse.Namespace(file=str(path), device="/dev/alias", confirm="RESTORE /dev/canonical")
            with mock.patch.object(t, "Device", return_value=device), mock.patch.object(t.fcntl, "ioctl") as ioctl:
                t.restore(args)
            self.assertEqual(target.read_bytes(), data + b"X" * (size - len(data)))
            self.assertIn(mock.call(device.fd, t.BLKFLSBUF), ioctl.call_args_list)
            self.assertEqual(mock.call(device.fd, t.BLKRRPART) in ioctl.call_args_list, whole)

    def test_readback_failure_is_not_success(self):
        path, _, _ = self.image()
        device, _ = self.fake_device()
        args = argparse.Namespace(file=str(path), device="/dev/alias", confirm="RESTORE /dev/canonical")
        with mock.patch.object(t, "Device", return_value=device), mock.patch.object(t.fcntl, "ioctl"), \
                mock.patch.object(t.os, "read", return_value=b"Z" * 2048), \
                self.assertRaisesRegex(t.Refused, "READBACK"):
            t.restore(args)

    def test_compatibility_rules(self):
        _, _, meta = self.image()
        device, _ = self.fake_device()
        for changed in ({"whole_disk": False}, {"sector_size": 4096}, {"size": 4096}, {"size": 512}):
            altered = types.SimpleNamespace(whole_disk=True, sector_size=512, size=2048)
            for key, value in changed.items():
                setattr(altered, key, value)
            with self.assertRaises(t.Refused):
                t.compatible(meta, altered)
        meta["whole_disk"] = False
        device.whole_disk, device.size = False, 4096
        t.compatible(meta, device)


class OutputTests(TempCase):
    def output_device(self):
        return types.SimpleNamespace(topology=mock.Mock(), number=(8, 0))

    def test_no_overwrite_file_sidecar_or_dangling_symlink(self):
        for suffix, symlink in (("", False), (t.SIDECAR, False), ("", True), (t.SIDECAR, True)):
            destination = self.root / "backup"
            existing = Path(str(destination) + suffix)
            if symlink:
                existing.symlink_to(self.root / "missing")
            else:
                existing.write_bytes(b"preserve me")
            with self.assertRaises(t.Refused), t.Outputs(str(destination), self.output_device(), 1):
                pass
            if not symlink:
                self.assertEqual(existing.read_bytes(), b"preserve me")
            existing.unlink()

    def test_exclusive_create_handles_race(self):
        path = self.root / "backup"
        with t.Outputs(str(path), self.output_device(), 1) as output:
            path.write_bytes(b"someone else's file")
            with self.assertRaises(FileExistsError):
                output.create()
        self.assertEqual(path.read_bytes(), b"someone else's file")

    def test_failure_cleans_only_owned_files(self):
        path = self.root / "backup"
        with self.assertRaises(RuntimeError):
            with t.Outputs(str(path), self.output_device(), 1) as output:
                t.write_all(output.create(), b"partial")
                raise RuntimeError("interrupted")
        self.assertFalse(path.exists())
        with self.assertRaises(RuntimeError):
            with t.Outputs(str(path), self.output_device(), 1) as output:
                output.create()
                path.unlink()
                path.write_bytes(b"replacement")
                raise RuntimeError("interrupted")
        self.assertEqual(path.read_bytes(), b"replacement")

    def test_sidecar_race_preserves_foreign_sidecar(self):
        path = self.root / "backup"
        manifest = Path(str(path) + t.SIDECAR)
        with self.assertRaises(FileExistsError):
            with t.Outputs(str(path), self.output_device(), 1) as output:
                output.create()
                manifest.write_bytes(b"other writer")
                output.finish({})
        self.assertFalse(path.exists())
        self.assertEqual(manifest.read_bytes(), b"other writer")

    def test_success_retains_both_outputs(self):
        path = self.root / "backup"
        with t.Outputs(str(path), self.output_device(), 1) as output:
            t.write_all(output.create(), b"content")
            output.finish({"test": 1})
        self.assertEqual(path.read_bytes(), b"content")
        self.assertEqual(json.loads(Path(str(path) + t.SIDECAR).read_text()), {"test": 1})

    def test_insufficient_space(self):
        with mock.patch.object(t.os, "fstatvfs", return_value=types.SimpleNamespace(f_bavail=0, f_frsize=4096)), \
                self.assertRaisesRegex(t.Refused, "Insufficient"), \
                t.Outputs(str(self.root / "backup"), self.output_device(), 1):
            pass

    def test_storage_overlap_checked_before_creation(self):
        device = self.output_device()
        device.topology.storage.side_effect = t.Refused("overlap")
        with self.assertRaisesRegex(t.Refused, "overlap"), t.Outputs(str(self.root / "backup"), device, 1):
            pass
        self.assertFalse((self.root / "backup").exists())


class TopologyTests(TempCase):
    def setUp(self):
        super().setUp()
        self.proc = self.root / "proc"
        (self.proc / "self").mkdir(parents=True)
        (self.proc / "swaps").write_text("Filename\tType\tSize\tUsed\tPriority\n")
        (self.proc / "self/mountinfo").write_text("1 0 0:1 / / rw - tmpfs tmpfs rw\n")
        self.topo = t.Topology.__new__(t.Topology)
        self.topo.proc = str(self.proc)
        self.topo.mounts = []
        self.topo.nodes = {}
        for number, parent in (((8, 0), None), ((8, 1), (8, 0)), ((8, 2), (8, 0)),
                               ((65, 0), None), ((65, 9), (65, 0))):
            self.topo.nodes[number] = t.Node(number, f"/sys/odd/{number}", parent, frozenset(),
                                            frozenset(), 4096, 0, 512, False, False)

    def test_mountinfo_unescapes_and_uses_major_minor(self):
        (self.proc / "self/mountinfo").write_text("1 0 8:1 / /media/a\\040b rw - ext4 /dev/alias rw\n")
        mounts = t.read_mounts(str(self.proc))
        self.assertEqual(mounts, [t.Mount((8, 1), "/media/a b", "ext4")])

    def test_disk_sequence_is_part_of_recheck_fingerprint(self):
        before = self.topo.fingerprint((8, 1))
        self.topo.nodes[(8, 0)] = dataclasses.replace(self.topo.nodes[(8, 0)], diskseq="new-media")
        self.assertNotEqual(before, self.topo.fingerprint((8, 1)))

    def test_idle_disk_and_partition_allowed(self):
        self.topo.guard((8, 0), writing=True)
        self.topo.guard((8, 1))

    def test_mounted_child_blocks_whole_disk(self):
        self.topo.mounts = [t.Mount((8, 1), "/media/alias", "ext4")]
        with self.assertRaisesRegex(t.Refused, "mounted"):
            self.topo.guard((8, 0))

    def test_mounted_ancestor_blocks_partition(self):
        self.topo.mounts = [t.Mount((8, 0), "/media/disk", "ext4")]
        with self.assertRaisesRegex(t.Refused, "mounted"):
            self.topo.guard((8, 1), writing=True)

    def test_swap_block_and_swap_file_guard(self):
        (self.proc / "swaps").write_text("Filename Type Size Used Priority\n/dev/alias partition 1 0 -2\n")
        for mode in (stat.S_IFBLK, stat.S_IFREG):
            info = types.SimpleNamespace(st_mode=mode, st_rdev=os.makedev(8, 1), st_dev=os.makedev(8, 1))
            with mock.patch.object(t.os, "stat", return_value=info), self.assertRaisesRegex(t.Refused, "swap"):
                self.topo.guard((8, 0))

    def test_unknown_swap_refused(self):
        (self.proc / "swaps").write_text("Filename Type Size Used Priority\n/dev/unknown partition 1 0 -2\n")
        info = types.SimpleNamespace(st_mode=stat.S_IFBLK, st_rdev=os.makedev(99, 9), st_dev=0)
        with mock.patch.object(t.os, "stat", return_value=info), self.assertRaises(t.Refused):
            self.topo.guard((8, 0))

    def test_recursive_holders_block_backup_and_write(self):
        self.topo.nodes[(8, 1)] = dataclasses.replace(self.topo.nodes[(8, 1)], holders=frozenset({(65, 0)}))
        self.topo.nodes[(65, 0)] = dataclasses.replace(self.topo.nodes[(65, 0)], holders=frozenset({(65, 9)}))
        self.assertEqual(self.topo.holder_tree({(8, 0), (8, 1)}), {(65, 0), (65, 9)})
        for writing in (False, True):
            with self.assertRaisesRegex(t.Refused, "holders"):
                self.topo.guard((8, 0), writing)

    def test_virtual_slaves_and_readonly_refused(self):
        original = self.topo.nodes[(8, 0)]
        for change in ({"virtual": True}, {"slaves": frozenset({(65, 0)})}, {"readonly": True}, {"zoned": "host-managed"}):
            self.topo.nodes[(8, 0)] = dataclasses.replace(original, **change)
            with self.assertRaises(t.Refused):
                self.topo.guard((8, 0), writing=True)

    def test_file_storage_on_same_disk_and_sibling_refused(self):
        self.topo.mounts = [t.Mount((8, 2), "/backup", "ext4")]
        info = types.SimpleNamespace(st_dev=os.makedev(8, 2))
        for target in ((8, 0), (8, 1)):
            with self.assertRaisesRegex(t.Refused, "overlaps"):
                self.topo.storage(info, target)

    def test_separate_disk_and_memory_storage_allowed(self):
        self.topo.mounts = [t.Mount((65, 9), "/backup", "ext4"), t.Mount((0, 1), "/tmp", "tmpfs")]
        for number in ((65, 9), (0, 1)):
            self.topo.storage(types.SimpleNamespace(st_dev=os.makedev(*number)), (8, 0))

    def test_unknown_and_multidevice_storage_refused(self):
        for fs in ("overlay", "btrfs", "nfs", "unknown"):
            self.topo.mounts = [t.Mount((65, 9), "/backup", fs)]
            with self.assertRaises(t.Refused):
                self.topo.storage(types.SimpleNamespace(st_dev=os.makedev(65, 9)), (8, 0))
        self.topo.mounts = [t.Mount((65, 9), "/backup", "ext4")]
        self.topo.nodes[(65, 0)] = dataclasses.replace(self.topo.nodes[(65, 0)], virtual=True)
        with self.assertRaises(t.Refused):
            self.topo.storage(types.SimpleNamespace(st_dev=os.makedev(65, 9)), (8, 0))

    def test_sysfs_ancestry_does_not_use_names_or_require_partition_slaves(self):
        sys_class = self.root / "class/block"
        sys_class.mkdir(parents=True)
        disk = self.root / "devices/platform/block/arbitrary-disk"
        partition = disk / "unrelated-partition-name"
        for path, number, ispart in ((disk, "8:0", False), (partition, "8:7", True)):
            (path / "holders").mkdir(parents=True)
            for name, value in {"dev": number, "size": "4096", "ro": "0"}.items():
                (path / name).write_text(value)
            if ispart:
                (path / "partition").write_text("1")
                (path / "start").write_text("64")
            else:
                (path / "slaves").mkdir()
                (path / "queue").mkdir()
                (path / "queue/logical_block_size").write_text("512")
            (sys_class / path.name).symlink_to(path)
        topo = t.Topology(str(sys_class), str(self.proc))
        self.assertEqual(topo.nodes[(8, 7)].parent, (8, 0))
        self.assertEqual(topo.descendants((8, 0)), {(8, 0), (8, 7)})
        topo.guard((8, 7), writing=True)


class GPTTests(TempCase):
    def gpt_disk(self):
        sector, sectors, count = 512, 256, 128
        entries = bytearray(count * 128)
        entries[:16] = b"T" * 16
        entries[16:32] = b"U" * 16
        struct.pack_into("<QQ", entries, 32, 40, 80)
        mbr = bytearray(sector)
        mbr[450] = 0xEE
        mbr[510:512] = b"\x55\xaa"
        disk = bytearray(sector * sectors)
        disk[:sector] = mbr
        for lba, alternate, table in ((1, sectors - 1, 2), (sectors - 1, 1, sectors - 33)):
            header = bytearray(sector)
            header[:8] = b"EFI PART"
            struct.pack_into("<IIIIQQQQ", header, 8, 0x10000, 92, 0, 0, lba, alternate, 34, sectors - 34)
            header[56:72] = b"G" * 16
            struct.pack_into("<QIII", header, 72, table, count, 128, zlib.crc32(entries))
            struct.pack_into("<I", header, 16, zlib.crc32(header[:92]))
            disk[lba * sector:(lba + 1) * sector] = header
            disk[table * sector:table * sector + len(entries)] = entries
        path = self.root / "gpt-scratch"
        path.write_bytes(disk)
        fd = os.open(path, os.O_RDWR)
        self.addCleanup(os.close, fd)
        return fd, len(disk)

    def test_valid_gpt_and_crc_rejection(self):
        fd, size = self.gpt_disk()
        self.assertEqual(t.read_gpt(fd, size, 512).partitions, {1: (40, 80)})
        os.pwrite(fd, b"BAD!", 512 + 16)
        with self.assertRaisesRegex(t.Refused, "CRC"):
            t.read_gpt(fd, size, 512)

    def test_backup_array_corruption_and_hybrid_mbr_rejected(self):
        fd, size = self.gpt_disk()
        os.pwrite(fd, b"bad", size - 33 * 512)
        with self.assertRaisesRegex(t.Refused, "CRC"):
            t.read_gpt(fd, size, 512)
        fd, size = self.gpt_disk()
        os.pwrite(fd, b"\x83", 466)
        with self.assertRaisesRegex(t.Refused, "Hybrid"):
            t.read_gpt(fd, size, 512)

    def test_gpt_add_delete_refuse_non_gpt(self):
        for action in ("add", "delete"):
            device, _ = self.fake_device()
            args = t.parser().parse_args(["gpt", action, "/dev/alias", "--number", "1"] +
                                         (["--start", "34", "--end", "100"] if action == "add" else []))
            with mock.patch.object(t, "Device", return_value=device), mock.patch.object(t, "gpt_state", return_value=None), \
                    mock.patch.object(t, "sgdisk") as command, self.assertRaises(t.Refused):
                t.gpt_modify(args)
            command.assert_not_called()

    def test_existing_gpt_requires_prechange_backup(self):
        device, _ = self.fake_device()
        args = t.parser().parse_args(["gpt", "delete", "/dev/alias", "--number", "1"])
        with mock.patch.object(t, "Device", return_value=device), \
                mock.patch.object(t, "gpt_state", return_value=t.GPTState({1: (34, 100)}, "abc")), \
                self.assertRaisesRegex(t.Refused, "--backup"):
            t.gpt_modify(args)

    def test_init_nonblank_requires_replace(self):
        device, _ = self.fake_device()
        args = t.parser().parse_args(["gpt", "init", "/dev/alias"])
        with mock.patch.object(t, "Device", return_value=device), mock.patch.object(t, "gpt_state", return_value=None), \
                self.assertRaisesRegex(t.Refused, "--replace"):
            t.gpt_modify(args)

    def gpt_bundle(self, disk_bytes=2048, sector=512):
        path = self.root / "native-gpt-backup"
        payload = b"mock native GPT backup"
        path.write_bytes(payload)
        Path(str(path) + t.SIDECAR).write_text(json.dumps({
            "format": t.GPT_FORMAT, "version": 1, "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(), "sector_size": sector,
            "disk_bytes": disk_bytes}))
        return path

    def test_gpt_restore_offline_failure_precedes_confirmation_and_target_commands(self):
        path = self.gpt_bundle()
        device, _ = self.fake_device()
        args = t.parser().parse_args(["gpt", "restore", str(path), "/dev/alias"])
        with mock.patch.object(t, "Device", return_value=device), mock.patch.object(t, "gpt_state", return_value=None), \
                mock.patch.object(t, "run", return_value=""), \
                mock.patch.object(t, "read_gpt", side_effect=t.Refused("invalid offline table")), \
                mock.patch.object(t, "confirm") as confirm, mock.patch.object(t, "sgdisk") as command, \
                self.assertRaisesRegex(t.Refused, "offline"):
            t.gpt_restore(args)
        confirm.assert_not_called()
        command.assert_not_called()

    def test_gpt_restore_cancellation_only_simulates_target(self):
        path = self.gpt_bundle()
        device, target = self.fake_device()
        args = t.parser().parse_args(["gpt", "restore", str(path), "/dev/alias", "--confirm", "wrong"])
        with mock.patch.object(t, "Device", return_value=device), mock.patch.object(t, "gpt_state", return_value=None), \
                mock.patch.object(t, "run", return_value="No problems found."), \
                mock.patch.object(t, "read_gpt", return_value=t.GPTState({}, "abc")), \
                mock.patch.object(t, "sgdisk", return_value="plan") as command, self.assertRaises(t.Refused):
            t.gpt_restore(args)
        self.assertEqual(command.call_count, 1)
        self.assertIn("--pretend", command.call_args.args[1])
        self.assertEqual(target.read_bytes(), b"X" * 2048)

    def test_gpt_restore_rejects_4kn_and_size_mismatch(self):
        for sector, size in ((4096, 4096), (512, 4096)):
            path = self.gpt_bundle(disk_bytes=size, sector=sector)
            device, _ = self.fake_device()
            device.sector_size = sector
            if sector == 4096:
                device.size = size
            args = t.parser().parse_args(["gpt", "restore", str(path), "/dev/alias"])
            with mock.patch.object(t, "Device", return_value=device), mock.patch.object(t, "run") as command, \
                    self.assertRaises(t.Refused):
                t.gpt_restore(args)
            command.assert_not_called()

    def test_gpt_source_snapshot_digest_precedes_offline_commands(self):
        path = self.gpt_bundle()
        path.write_bytes(b"corrupted payload")
        device, _ = self.fake_device()
        args = t.parser().parse_args(["gpt", "restore", str(path), "/dev/alias"])
        with mock.patch.object(t, "Device", return_value=device), mock.patch.object(t, "run") as command, \
                self.assertRaises(t.Refused):
            t.gpt_restore(args)
        command.assert_not_called()

    def test_reread_failure_is_reported(self):
        device, _ = self.fake_device()
        with mock.patch.object(t.fcntl, "ioctl", side_effect=OSError("busy")), \
                self.assertRaisesRegex(t.Refused, "DEVICE WAS MODIFIED"):
            t.reread(device)


@unittest.skipUnless(sys.platform == 'linux' and shutil.which('sgdisk'), 'requires Linux sgdisk')
class NativeGPTTests(TempCase):
    def test_native_file_descriptor_backup_restore(self):
        source = self.root / 'source-gpt'
        with source.open('wb') as handle:
            handle.truncate(4 * 1024 * 1024)
        t.run(['sgdisk', '--clear', '--new=1:2048:4095', str(source)])
        source_fd = os.open(source, os.O_RDONLY)
        self.addCleanup(os.close, source_fd)
        state = t.read_gpt(source_fd, source.stat().st_size, 512)
        self.assertEqual(state.partitions, {1: (2048, 4095)})
        device = mock.MagicMock()
        device.fd = source_fd
        device.fdpath = f'/proc/self/fd/{source_fd}'
        device.size = source.stat().st_size
        device.sector_size = 512
        backup = self.root / 'table.gpt'
        with t.Outputs(str(backup), device, t.MAX_GPT + 65536) as output:
            t.gpt_backup_into(device, output)
        with t.Bundle(str(backup), t.GPT_FORMAT) as bundle:
            bundle.verify()
        target, target_path = self.fake_device(size=source.stat().st_size)
        target.fdpath = f'/proc/self/fd/{target.fd}'
        args = t.parser().parse_args(['gpt', 'restore', str(backup), '/dev/canonical',
                                      '--confirm', 'GPT-RESTORE /dev/canonical'])
        with mock.patch.object(t, 'Device', return_value=target), mock.patch.object(t, 'reread'):
            t.gpt_restore(args)
        self.assertEqual(t.read_gpt(target.fd, target.size, 512).partitions, state.partitions)


class FormatTests(TempCase):
    def test_formatter_handoff_pins_before_releasing_exclusive_fd(self):
        device = object.__new__(t.Device)
        device.fd = 17
        device.info = types.SimpleNamespace(st_rdev=os.makedev(8, 1))
        device.recheck = mock.Mock()
        opened = types.SimpleNamespace(st_rdev=device.info.st_rdev, st_mode=stat.S_IFBLK | 0o600)
        operations = mock.Mock()
        with mock.patch.object(t.os, 'open', return_value=18) as pin, \
                mock.patch.object(t.os, 'fstat', return_value=opened), \
                mock.patch.object(t.os, 'close') as close, mock.patch.object(t.fcntl, 'flock') as flock:
            operations.attach_mock(pin, 'pin')
            operations.attach_mock(close, 'close')
            operations.attach_mock(flock, 'flock')
            device.handoff_format_lock()
        self.assertEqual(device.fd, 18)
        self.assertEqual(operations.mock_calls, [
            mock.call.pin('/proc/self/fd/17', os.O_RDONLY | os.O_CLOEXEC),
            mock.call.close(17), mock.call.flock(18, t.fcntl.LOCK_EX | t.fcntl.LOCK_NB)])
        self.assertEqual(device.recheck.call_count, 2)

    def test_formatter_handoff_rejects_changed_pin_without_releasing_lock(self):
        device = object.__new__(t.Device)
        device.fd = 17
        device.info = types.SimpleNamespace(st_rdev=os.makedev(8, 1))
        device.recheck = mock.Mock()
        opened = types.SimpleNamespace(st_rdev=os.makedev(8, 2), st_mode=stat.S_IFBLK | 0o600)
        with mock.patch.object(t.os, 'open', return_value=18), \
                mock.patch.object(t.os, 'fstat', return_value=opened), mock.patch.object(t.os, 'close') as close, \
                self.assertRaisesRegex(t.Refused, 'pin changed'):
            device.handoff_format_lock()
        close.assert_called_once_with(18)
        self.assertEqual(device.fd, 17)

    def test_formatter_handoff_refusal_never_runs_mkfs(self):
        device, path = self.fake_device(whole=False)
        device.handoff_format_lock.side_effect = OSError('exclusive lock raced')
        args = t.parser().parse_args(['format', 'ext4', '/dev/alias',
                                     '--confirm', 'FORMAT-EXT4 /dev/canonical'])
        with mock.patch.object(t, 'Device', return_value=device), mock.patch.object(t, 'run') as command, \
                self.assertRaises(OSError):
            t.format_partition(args)
        command.assert_not_called()
        self.assertEqual(path.read_bytes(), b'X' * 2048)

    def test_format_refuses_whole_disk_before_command(self):
        device, _ = self.fake_device()
        args = t.parser().parse_args(['format', 'ext4', '/dev/alias'])
        with mock.patch.object(t, 'Device', return_value=device), mock.patch.object(t, 'run') as command, \
                self.assertRaisesRegex(t.Refused, 'restricted to partitions'):
            t.format_partition(args)
        command.assert_not_called()

    def test_format_requires_exact_confirmation(self):
        device, path = self.fake_device(whole=False)
        args = t.parser().parse_args(['format', 'fat32', '/dev/alias', '--confirm', 'WRONG'])
        with mock.patch.object(t, 'Device', return_value=device), mock.patch.object(t, 'run') as command, \
                self.assertRaises(t.Refused):
            t.format_partition(args)
        command.assert_not_called()
        self.assertEqual(path.read_bytes(), b'X' * 2048)

    def test_format_uses_packaged_binary_and_pinned_descriptor(self):
        for filesystem, binary, options in (('ext4', 'mkfs.ext4', ['-F', '-L', 'DATA']),
                                             ('fat32', 'mkfs.vfat', ['-F', '32', '-n', 'DATA'])):
            device, _ = self.fake_device(whole=False)
            device.fdpath = f'/proc/self/fd/{device.fd}'
            args = t.parser().parse_args(['format', filesystem, '/dev/alias', '--label', 'DATA',
                                         '--confirm', f'FORMAT-{filesystem.upper()} /dev/canonical'])
            with mock.patch.object(t, 'Device', return_value=device), \
                    mock.patch.object(t, 'run', return_value='') as command:
                t.format_partition(args)
            command.assert_called_once_with([binary, *options, device.fdpath], (device.fd,))

    def test_format_rejects_invalid_labels(self):
        for filesystem, label in (('ext4', 'a' * 17), ('ext4', 'line\nbreak'),
                                  ('fat32', 'a' * 12), ('fat32', 'a/b'), ('fat32', '数据')):
            device, _ = self.fake_device(whole=False)
            args = t.parser().parse_args(['format', filesystem, '/dev/alias', '--label', label])
            with mock.patch.object(t, 'Device', return_value=device), mock.patch.object(t, 'run') as command, \
                    self.assertRaises(t.Refused):
                t.format_partition(args)
            command.assert_not_called()


class ArgumentTests(TempCase):
    def test_invalid_args(self):
        invalid = [["backup"], ["restore", "image"], ["gpt"], ["format", "ntfs", "/dev/x"],
                   ["restore", "image", "/dev/x", "--yes"],
                   ["gpt", "add", "/dev/x", "--number", "0", "--start", "34", "--end", "90"],
                   ["gpt", "add", "/dev/x", "--number", "1", "--start", "-1", "--end", "90"],
                   ["gpt", "add", "/dev/x", "--number", "1", "--start", "34", "--end", "90", "--type", "--zap-all"]]
        for argv in invalid:
            with self.subTest(argv=argv), self.assertRaises(SystemExit) as result:
                t.parser().parse_args(argv)
            self.assertEqual(result.exception.code, 2)

    def test_noargs_noninteractive_is_safe(self):
        with mock.patch.object(t.sys.stdin, "isatty", return_value=False), mock.patch.object(t, "Device") as device:
            self.assertEqual(t.main([]), 1)
            self.assertEqual(t.main(["menu"]), 1)
        device.assert_not_called()

    def test_types_names_and_help(self):
        self.assertEqual(t.typecode("EF00"), "EF00")
        self.assertEqual(t.partition_name("Linux"), "Linux")
        for text in ("a" * 37, "line\nbreak"):
            with self.assertRaises(argparse.ArgumentTypeError):
                t.partition_name(text)
        for argv in (["--help"], ["gpt", "restore", "--help"], ["restore", "--help"]):
            with self.assertRaises(SystemExit) as result:
                t.parser().parse_args(argv)
            self.assertEqual(result.exception.code, 0)

    def test_subprocess_uses_no_shell_and_fixed_locale(self):
        with mock.patch.object(t.subprocess, "run", return_value=types.SimpleNamespace(returncode=0, stdout="ok")) as run:
            self.assertEqual(t.run(["tool", "; dangerous text"], (3,)), "ok")
        self.assertNotIn("shell", run.call_args.kwargs)
        self.assertEqual(run.call_args.kwargs["env"]["LC_ALL"], "C")
        self.assertEqual(run.call_args.kwargs["pass_fds"], (3,))


class MenuTests(TempCase):
    def test_shell_entry_spawns_interactive_shell_and_returns(self):
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch("builtins.input", side_effect=["s", "", "q"]), \
                mock.patch.object(t.subprocess, "call", return_value=0) as call, \
                contextlib.redirect_stdout(io.StringIO()):
            t.menu()
        call.assert_called_once_with(["/bin/sh", "-i"])

    def test_menu_lists_shell_option(self):
        out = io.StringIO()
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch("builtins.input", side_effect=["q"]), \
                contextlib.redirect_stdout(out):
            t.menu()
        self.assertIn("Interactive shell", out.getvalue())

    def test_reboot_entry_confirms_and_calls_reboot(self):
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch("builtins.input", side_effect=["r", "y", "q"]), \
                mock.patch.object(t, "shutdown_system") as shutdown, \
                contextlib.redirect_stdout(io.StringIO()):
            t.menu()
        shutdown.assert_called_once_with("reboot")

    def test_poweroff_entry_confirms_and_calls_poweroff(self):
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch("builtins.input", side_effect=["p", "y", "q"]), \
                mock.patch.object(t, "shutdown_system") as shutdown, \
                contextlib.redirect_stdout(io.StringIO()):
            t.menu()
        shutdown.assert_called_once_with("poweroff")

    def test_reboot_declined_does_not_call(self):
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch("builtins.input", side_effect=["r", "n", "q"]), \
                mock.patch.object(t, "shutdown_system") as shutdown, \
                contextlib.redirect_stdout(io.StringIO()):
            t.menu()
        shutdown.assert_not_called()

    def test_menu_lists_reboot_and_poweroff_options(self):
        out = io.StringIO()
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch("builtins.input", side_effect=["q"]), \
                contextlib.redirect_stdout(out):
            t.menu()
        self.assertIn("Reboot", out.getvalue())
        self.assertIn("Power off", out.getvalue())


class SourcePickerTests(TempCase):
    LSBLK = json.dumps({"blockdevices": [
        {"name": "/dev/sda", "type": "disk", "size": 62914560000, "fstype": None,
         "mountpoints": [None], "model": "U330", "children": [
             {"name": "/dev/sda1", "type": "part", "size": 268435456, "fstype": "vfat",
              "mountpoints": [None], "model": None},
             {"name": "/dev/sda2", "type": "part", "size": 62646124544, "fstype": "ext4",
              "mountpoints": ["/mnt"], "model": None}]},
        {"name": "/dev/nvme0n1", "type": "disk", "size": 512110190592, "fstype": None,
         "mountpoints": [None], "model": "SSD", "children": [
             {"name": "/dev/nvme0n1p1", "type": "part", "size": 512109142016,
              "fstype": "ntfs", "mountpoints": [None], "model": None}]},
    ]})

    def pick(self, responses, payload=None):
        out = io.StringIO()
        with mock.patch.object(t, "run", return_value=self.LSBLK if payload is None else payload), \
                mock.patch("builtins.input", side_effect=responses), \
                contextlib.redirect_stdout(out):
            result = t.select_source()
        return result, out.getvalue()

    def test_select_whole_disk(self):
        result, _ = self.pick(["1"])
        self.assertEqual(result, "/dev/sda")

    def test_select_partition(self):
        result, _ = self.pick(["3"])
        self.assertEqual(result, "/dev/sda2")

    def test_cancel_with_q(self):
        with self.assertRaises(t.Refused):
            self.pick(["q"])

    def test_cancel_with_empty(self):
        with self.assertRaises(t.Refused):
            self.pick([""])

    def test_out_of_range_then_valid(self):
        result, out = self.pick(["9", "1"])
        self.assertEqual(result, "/dev/sda")
        self.assertIn("Out of range", out)

    def test_non_numeric_then_valid(self):
        result, out = self.pick(["abc", "2"])
        self.assertEqual(result, "/dev/sda1")
        self.assertIn("Enter a number", out)

    def test_lists_disks_partitions_and_mounted_marker(self):
        _, out = self.pick(["1"])
        for token in ("/dev/sda", "/dev/sda1", "/dev/sda2", "/dev/nvme0n1p1", "[mounted]"):
            self.assertIn(token, out)

    def test_no_devices_refused(self):
        with self.assertRaises(t.Refused):
            self.pick(["1"], payload=json.dumps({"blockdevices": []}))

    def test_backup_menu_uses_source_picker(self):
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch("builtins.input", side_effect=["3", "", "q"]), \
                mock.patch.object(t, "select_source", side_effect=t.Refused("cancelled")) as picker, \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            t.menu()
        picker.assert_called_once_with()


class PartcloneTests(TempCase):
    HEADER = (b'partclone-image\x000.3.36\x00\x00\x00\x00\x00\x00\x00\x000002\xde\xc0'
              b'EXTFS\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x04\x00\x00\x00\x00\x00\x00\x01'
              b'\x00\x00\x00\x00\x00JE\x00\x00\x00\x00\x00\x00JE\x00\x00\x00\x00\x00\x00\x00\x04\x00\x00'
              b'\x12\x00\x00\x00\x02\x00@\x00 \x00\x04\x00\x00\x04\x00\x00\x01\x01\xecQ\x16v')

    def make_header(self, device_size=67108864, total=65536, used=17738,
                    block_size=1024, bpc=1024, ckmode=32, cksize=4):
        b = bytearray(t.PARTCLONE_HEADER)
        b[0:16] = b"partclone-image\0"
        b[16:30] = b"0.3.36".ljust(14, b"\0")
        b[30:34] = b"0002"
        struct.pack_into("<H", b, 34, 0xC0DE)
        b[36:52] = b"EXTFS".ljust(16, b"\0")
        struct.pack_into("<QQQQ", b, 52, device_size, total, used, used)
        struct.pack_into("<I", b, 84, block_size)
        struct.pack_into("<HH", b, 96, ckmode, cksize)
        struct.pack_into("<I", b, 100, bpc)
        b[104] = 1
        b[105] = 1
        struct.pack_into("<I", b, 106, zlib.crc32(bytes(b[:106])) ^ 0xFFFFFFFF)
        return bytes(b)

    def test_real_header_parses(self):
        h = t.parse_partclone_header(self.HEADER)
        self.assertEqual(h["fs"], "EXTFS")
        self.assertEqual(h["device_size"], 67108864)
        self.assertEqual(h["total_blocks"], 65536)
        self.assertEqual(h["used_blocks"], 17738)
        self.assertEqual(h["block_size"], 1024)
        self.assertEqual(h["blocks_per_checksum"], 1024)
        self.assertEqual(h["checksum_size"], 4)

    def test_synthetic_header_matches_real(self):
        self.assertEqual(t.parse_partclone_header(self.make_header()),
                         t.parse_partclone_header(self.HEADER))

    def test_image_size_formula_exact(self):
        h = t.parse_partclone_header(self.HEADER)
        self.assertEqual(t.partclone_image_size(h), 18172090)

    def test_image_size_without_checksum(self):
        h = t.parse_partclone_header(self.make_header(ckmode=0))
        self.assertEqual(t.partclone_image_size(h), 110 + 8196 + 17738 * 1024)

    def test_bad_magic_refused(self):
        bad = b"X" + self.HEADER[1:]
        with self.assertRaises(t.Refused):
            t.parse_partclone_header(bad)

    def test_bad_format_refused(self):
        bad = bytearray(self.HEADER)
        bad[30:34] = b"0001"
        with self.assertRaises(t.Refused):
            t.parse_partclone_header(bytes(bad))

    def test_bad_crc_refused(self):
        bad = bytearray(self.HEADER)
        bad[60] ^= 0xFF
        with self.assertRaises(t.Refused):
            t.parse_partclone_header(bytes(bad))

    def test_short_header_refused(self):
        with self.assertRaises(t.Refused):
            t.parse_partclone_header(self.HEADER[:100])

    def test_used_exceeds_total_refused(self):
        with self.assertRaises(t.Refused):
            t.parse_partclone_header(self.make_header(used=70000))

    def test_filesystem_past_device_refused(self):
        for total in (65537, 131072):
            with self.subTest(total=total), self.assertRaisesRegex(t.Refused, "extends past its device"):
                t.parse_partclone_header(self.make_header(total=total))

    # First 110 bytes written by partclone.ntfs 0.3.36 for a 64 MiB + 5 sector NTFS volume.
    NTFS_HEADER = (b'partclone-image\x000.3.36\x00\x00\x00\x00\x00\x00\x00\x000002\xde\xc0'
                   b'NTFS\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\n\x00\x04\x00\x00\x00\x00'
                   b'\x00@\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00q\x02\x00\x00\x00\x00\x00\x00'
                   b'\x00\x10\x00\x00\x12\x00\x00\x00\x02\x00@\x00 \x00\x04\x00\x00\x01\x00\x00\x01\x01\xb50\xad/')

    def test_real_ntfs_header_device_larger_than_clusters_is_accepted(self):
        h = t.parse_partclone_header(self.NTFS_HEADER)
        self.assertEqual((h["fs"], h["device_size"], h["total_blocks"], h["block_size"], h["used_blocks"]),
                         ("NTFS", 64 * 1024 * 1024 + 5 * 512, 16384, 4096, 625))
        self.assertGreater(h["device_size"], h["total_blocks"] * h["block_size"])
        meta = t.partclone_metadata(mock.Mock(sector_size=512, whole_disk=False), h, "a" * 64)
        self.assertLessEqual(meta["used_bytes"], meta["device_size"])

    def test_device_much_larger_than_filesystem_is_accepted(self):
        h = t.parse_partclone_header(self.make_header(device_size=67108864 * 4))
        self.assertEqual(h["total_blocks"] * h["block_size"], 67108864)

    def test_fs_map(self):
        self.assertEqual(t.PARTCLONE_FS["ext4"], "partclone.ext4")
        self.assertEqual(t.PARTCLONE_FS["vfat"], "partclone.fat32")
        self.assertEqual(t.PARTCLONE_FS["ntfs"], "partclone.ntfs")
        self.assertEqual(t.PARTCLONE_FS["exfat"], "partclone.exfat")
        self.assertNotIn("iso9660", t.PARTCLONE_FS)

    def test_fstype_of(self):
        payload = json.dumps({"blockdevices": [
            {"name": "/dev/sda", "type": "disk", "fstype": None, "children": [
                {"name": "/dev/sda1", "type": "part", "fstype": "ext4"}]}]})
        with mock.patch.object(t, "run", return_value=payload) as listing, \
                mock.patch.object(t, "bounded", return_value=types.SimpleNamespace(stdout="")):
            self.assertEqual(t.fstype_of("/dev/sda1"), "ext4")
            self.assertIsNone(t.fstype_of("/dev/sda"))
        self.assertEqual(listing.call_args.kwargs, {"timeout": t.PROBE_TIMEOUT})

    def test_fstype_of_blkid_fallback_when_udev_cold(self):
        payload = json.dumps({"blockdevices": [
            {"name": "/dev/sda1", "type": "part", "fstype": None}]})
        with mock.patch.object(t, "run", return_value=payload), \
                mock.patch.object(t, "bounded", return_value=types.SimpleNamespace(stdout="ext4\n")) as probe:
            self.assertEqual(t.fstype_of("/dev/sda1"), "ext4")
        self.assertEqual(probe.call_args[0][0], ["blkid", "-p", "-o", "value", "-s", "TYPE", "/dev/sda1"])

    def test_manifest_roundtrip(self):
        dev = types.SimpleNamespace(sector_size=512, whole_disk=False)
        h = t.parse_partclone_header(self.HEADER)
        meta = t.partclone_metadata(dev, h, "a" * 64)
        with tempfile.NamedTemporaryFile("w+", suffix=".json") as f:
            json.dump(meta, f)
            f.flush()
            fd = os.open(f.name, os.O_RDONLY)
            try:
                loaded = t.load_manifest(fd, t.PARTCLONE_FORMAT)
            finally:
                os.close(fd)
        self.assertEqual(loaded["used_bytes"], 17738 * 1024)
        self.assertEqual(loaded["device_size"], 67108864)
        self.assertEqual(loaded["compression"], "zstd")

    def test_manifest_rejects_used_over_device(self):
        dev = types.SimpleNamespace(sector_size=512, whole_disk=False)
        meta = t.partclone_metadata(dev, t.parse_partclone_header(self.HEADER), "a" * 64)
        meta["used_bytes"] = meta["device_size"] + 1024
        with tempfile.NamedTemporaryFile("w+", suffix=".json") as f:
            json.dump(meta, f)
            f.flush()
            fd = os.open(f.name, os.O_RDONLY)
            try:
                with self.assertRaises(t.Refused):
                    t.load_manifest(fd, t.PARTCLONE_FORMAT)
            finally:
                os.close(fd)

    def test_manifest_rejects_non_zstd(self):
        dev = types.SimpleNamespace(sector_size=512, whole_disk=False)
        meta = t.partclone_metadata(dev, t.parse_partclone_header(self.HEADER), "a" * 64)
        meta["compression"] = "gzip"
        with tempfile.NamedTemporaryFile("w+", suffix=".json") as f:
            json.dump(meta, f)
            f.flush()
            fd = os.open(f.name, os.O_RDONLY)
            try:
                with self.assertRaises(t.Refused):
                    t.load_manifest(fd, t.PARTCLONE_FORMAT)
            finally:
                os.close(fd)

    def test_compatible_partclone(self):
        dev = types.SimpleNamespace(whole_disk=False, sector_size=512, size=67108864)
        meta = {"whole_disk": False, "sector_size": 512, "device_size": 67108864}
        t.compatible_partclone(meta, dev)
        t.compatible_partclone(dict(meta, device_size=1024), dev)
        with self.assertRaises(t.Refused):
            t.compatible_partclone(dict(meta, device_size=67108864 + 512), dev)
        with self.assertRaises(t.Refused):
            t.compatible_partclone(dict(meta, whole_disk=True), dev)

    def test_backup_dispatches_partclone_for_supported_partition(self):
        dev = mock.MagicMock(whole_disk=False, path="/dev/sda1")
        args = types.SimpleNamespace(device="/dev/sda1", file="/tmp/x", gzip=False)
        with mock.patch.object(t, "Device") as D, \
                mock.patch.object(t, "fstype_of", return_value="ext4"), \
                mock.patch.object(t, "backup_partclone") as bp, \
                mock.patch.object(t, "backup_raw") as br:
            D.return_value.__enter__.return_value = dev
            t.backup(args)
        bp.assert_called_once_with(dev, args, "ext4")
        br.assert_not_called()

    def test_backup_dispatches_raw_for_whole_disk(self):
        dev = mock.MagicMock(whole_disk=True, path="/dev/sda")
        args = types.SimpleNamespace(device="/dev/sda", file="/tmp/x", gzip=False)
        with mock.patch.object(t, "Device") as D, \
                mock.patch.object(t, "backup_partclone") as bp, \
                mock.patch.object(t, "backup_raw") as br:
            D.return_value.__enter__.return_value = dev
            t.backup(args)
        br.assert_called_once_with(dev, args)
        bp.assert_not_called()

    def test_backup_dispatches_raw_for_unsupported_fs(self):
        dev = mock.MagicMock(whole_disk=False, path="/dev/sda1")
        args = types.SimpleNamespace(device="/dev/sda1", file="/tmp/x", gzip=False)
        with mock.patch.object(t, "Device") as D, \
                mock.patch.object(t, "fstype_of", return_value="iso9660"), \
                mock.patch.object(t, "backup_partclone") as bp, \
                mock.patch.object(t, "backup_raw") as br:
            D.return_value.__enter__.return_value = dev
            t.backup(args)
        br.assert_called_once_with(dev, args)
        bp.assert_not_called()


def ev(code, value=1, kind=None):
    return struct.pack("llHHi", 0, 0, t.EV_KEY if kind is None else kind, code, value)


class KeyInputTests(TempCase):
    def pipe(self):
        r, w = os.pipe()
        os.set_blocking(r, False)
        self.addCleanup(os.close, r)
        self.addCleanup(os.close, w)
        return r, w

    def test_poll_key_maps_volume_and_power(self):
        r, w = self.pipe()
        for code, action in ((t.KEY_VOLUMEUP, "up"), (t.KEY_VOLUMEDOWN, "down"), (t.KEY_POWER, "enter")):
            os.write(w, ev(code))
            self.assertEqual(t.poll_key([r], with_stdin=False), ("key", action))

    def test_poll_key_accepts_autorepeat(self):
        r, w = self.pipe()
        os.write(w, ev(t.KEY_POWER, value=2))
        self.assertEqual(t.poll_key([r], with_stdin=False), ("key", "enter"))

    def test_poll_key_ignores_release_and_other_types(self):
        r, w = self.pipe()
        os.write(w, ev(t.KEY_POWER, value=0))
        os.write(w, ev(0, value=1, kind=3))
        self.assertIsNone(t.poll_key([r], with_stdin=False))


class PickTests(TempCase):
    ITEMS = [("1", "Alpha", "a"), ("2", "Beta", "b"), ("3", "Gamma", "c")]

    def pick(self, events, **kw):
        with mock.patch.object(t, "poll_key", side_effect=events), contextlib.redirect_stdout(io.StringIO()):
            return t.pick(self.ITEMS, "T", [1], **kw)

    def test_down_then_enter(self):
        self.assertEqual(self.pick([("key", "down"), ("key", "enter")]), "b")

    def test_up_wraps_to_last(self):
        self.assertEqual(self.pick([("key", "up"), ("key", "enter")]), "c")

    def test_keyboard_keystr_parallel(self):
        self.assertEqual(self.pick([("line", "2")]), "b")

    def test_cancel_q(self):
        with self.assertRaises(t.Refused):
            self.pick([("line", "q")])

    def test_on_line_handles_unmatched(self):
        self.assertEqual(self.pick([("line", "/x")], on_line=lambda s: s), "/x")

    def test_invalid_then_valid(self):
        self.assertEqual(self.pick([("line", "zzz"), ("line", "1")]), "a")

    def test_empty_items_refused(self):
        with mock.patch.object(t, "poll_key", side_effect=[]), self.assertRaises(t.Refused):
            t.pick([], "T", [1])


class VanishedKeyDeviceTests(TempCase):
    def pipes(self):
        gone, gone_w = os.pipe()
        alive, alive_w = os.pipe()
        for fd in (gone_w, alive, alive_w):
            self.addCleanup(lambda fd=fd: contextlib.suppress(OSError).__enter__() or os.close(fd))
        os.write(gone_w, b"x")
        return gone, alive, alive_w

    def test_vanished_device_is_dropped_and_closed_not_raised(self):
        gone, alive, _ = self.pipes()
        keys = [gone, alive]
        real_read = os.read

        def read(fd, size):
            if fd == gone:
                raise OSError(19, "No such device")
            return real_read(fd, size)

        with mock.patch.object(t.os, "read", side_effect=read):
            self.assertIsNone(t.poll_key(keys, with_stdin=False))
        self.assertEqual(keys, [alive])
        with self.assertRaises(OSError):
            os.fstat(gone)

    def test_remaining_device_still_delivers_keys(self):
        gone, alive, alive_w = self.pipes()
        keys = [gone, alive]
        real_read = os.read

        def read(fd, size):
            if fd == gone:
                raise OSError(19, "No such device")
            return real_read(fd, size)

        os.set_blocking(alive, False)
        with mock.patch.object(t.os, "read", side_effect=read):
            t.poll_key(keys, with_stdin=False)
            os.write(alive_w, t.INPUT_EVENT.pack(0, 0, t.EV_KEY, t.KEY_POWER, 1))
            self.assertEqual(t.poll_key(keys, with_stdin=False), ("key", "enter"))


class HasNavigationKeysTests(TempCase):
    def ioctl(self, types_byte, key_codes):
        def call(fd, req, buf):
            if (req & 0xFF) == 0x20:
                buf[0] = types_byte
            else:
                for code in key_codes:
                    buf[code // 8] |= 1 << (code % 8)
            return buf
        return call

    def test_touchscreen_without_ev_key_excluded(self):
        with mock.patch.object(t.fcntl, "ioctl", side_effect=self.ioctl(1 << 3, [])):
            self.assertFalse(t.has_navigation_keys(7))

    def test_volume_keys_device_included(self):
        with mock.patch.object(t.fcntl, "ioctl",
                               side_effect=self.ioctl(1 << t.EV_KEY, [t.KEY_VOLUMEUP, t.KEY_VOLUMEDOWN])):
            self.assertTrue(t.has_navigation_keys(7))

    def test_power_key_device_included(self):
        with mock.patch.object(t.fcntl, "ioctl", side_effect=self.ioctl(1 << t.EV_KEY, [t.KEY_POWER])):
            self.assertTrue(t.has_navigation_keys(7))

    def test_keyboard_without_navigation_keys_excluded(self):
        with mock.patch.object(t.fcntl, "ioctl", side_effect=self.ioctl(1 << t.EV_KEY, [30])):
            self.assertFalse(t.has_navigation_keys(7))

    def test_ioctl_error_excluded(self):
        with mock.patch.object(t.fcntl, "ioctl", side_effect=OSError("no ioctl")):
            self.assertFalse(t.has_navigation_keys(7))


class KeyDevicesFilterTests(TempCase):
    def test_only_navigation_capable_fds_kept(self):
        opened = {"/dev/input/event0": 10, "/dev/input/event1": 11, "/dev/input/event2": 12}
        with mock.patch.object(t.glob, "glob", return_value=list(opened)), \
                mock.patch.object(t.os, "open", side_effect=lambda p, f: opened[p]), \
                mock.patch.object(t, "has_navigation_keys", side_effect=[False, True, False]), \
                mock.patch.object(t.os, "close") as close:
            self.assertEqual(t.key_devices(), [11])
        self.assertEqual(close.call_args_list, [mock.call(10), mock.call(12)])

    def test_open_failure_skipped(self):
        with mock.patch.object(t.glob, "glob", return_value=["/dev/input/event0"]), \
                mock.patch.object(t.os, "open", side_effect=OSError("busy")), \
                mock.patch.object(t.os, "close") as close:
            self.assertEqual(t.key_devices(), [])
        close.assert_not_called()


class PickRedrawTests(TempCase):
    ITEMS = [("1", "Alpha", "a"), ("2", "Beta", "b")]

    def test_no_redraw_on_none_events(self):
        with mock.patch.object(t, "poll_key", side_effect=[None, None, ("key", "down"), ("key", "enter")]), \
                mock.patch.object(t, "render_pick") as render, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(t.pick(self.ITEMS, "T", [1]), "b")
        self.assertEqual(render.call_count, 2)

    def test_redraw_on_each_cursor_move(self):
        with mock.patch.object(t, "poll_key", side_effect=[("key", "down"), ("key", "up"), ("key", "enter")]), \
                mock.patch.object(t, "render_pick") as render, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(t.pick(self.ITEMS, "T", [1]), "a")
        self.assertEqual(render.call_count, 3)


class BrowseTests(TempCase):
    def setUp(self):
        super().setUp()
        (self.root / "sub").mkdir()
        (self.root / "sub" / "img.zst").write_bytes(b"x")
        (self.root / "top.img").write_bytes(b"y")

    def browse(self, events, **kw):
        with mock.patch.object(t, "poll_key", side_effect=events), contextlib.redirect_stdout(io.StringIO()):
            return t.browse_file("T", [1], start=str(self.root), **kw)

    def test_select_file_by_name(self):
        self.assertEqual(self.browse([("line", "top.img")]), str(self.root / "top.img"))

    def test_enter_dir_then_file(self):
        self.assertEqual(self.browse([("line", "sub"), ("line", "img.zst")]),
                         str(self.root / "sub" / "img.zst"))

    def test_auto_name_create_entry(self):
        self.assertEqual(self.browse([("line", "new")], must_exist=False, auto_name="backup.img.zst"),
                         str(self.root / "backup.img.zst"))

    def test_typed_absolute_path(self):
        self.assertEqual(self.browse([("line", str(self.root / "top.img"))]),
                         str(self.root / "top.img"))

    def test_missing_then_valid_redraws(self):
        self.assertEqual(self.browse([("line", "nope.img"), ("line", "top.img")]),
                         str(self.root / "top.img"))

    def test_power_navigates_into_dir(self):
        # items: [.., sub/, top.img]; down->sub, enter->dir, then down->img.zst? listing [.., img.zst]
        self.assertEqual(self.browse([("key", "down"), ("key", "enter"), ("key", "down"), ("key", "enter")]),
                         str(self.root / "sub" / "img.zst"))

    def test_create_entry_is_first_one_press(self):
        # [create] is now cursor 0 in create mode: a single power press accepts the auto name
        self.assertEqual(self.browse([("key", "enter")], must_exist=False, auto_name="backup.img.zst"),
                         str(self.root / "backup.img.zst"))

    def test_create_in_readonly_dir_refused(self):
        with mock.patch.object(t, "dir_writable", return_value=False):
            with self.assertRaises(t.Refused) as ctx:
                self.browse([("key", "enter")], must_exist=False, auto_name="backup.img.zst")
        self.assertIn("read-only", str(ctx.exception))

    def test_title_marks_readonly(self):
        buf = io.StringIO()
        with mock.patch.object(t, "poll_key", side_effect=[("line", "top.img")]), \
                mock.patch.object(t, "dir_writable", return_value=False), \
                contextlib.redirect_stdout(buf):
            t.browse_file("T", [1], start=str(self.root))
        self.assertIn("READ-ONLY", buf.getvalue())


class KeyConfirmTests(TempCase):
    def run_confirm(self, device, events):
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(t, "key_devices", return_value=[1]), \
                mock.patch.object(t, "close_keys"), \
                mock.patch.object(t, "poll_key", side_effect=events), \
                contextlib.redirect_stdout(io.StringIO()):
            t.confirm("RESTORE", device)

    def test_default_highlight_cancel_no_recheck(self):
        device, _ = self.fake_device()
        with self.assertRaises(t.Refused):
            self.run_confirm(device, [("key", "enter")])
        device.recheck.assert_not_called()

    def test_power_on_confirm_rechecks(self):
        device, _ = self.fake_device()
        self.run_confirm(device, [("key", "down"), ("key", "enter")])
        device.recheck.assert_called_once()

    def test_keyboard_exact_string_still_works(self):
        device, _ = self.fake_device()
        self.run_confirm(device, [("line", "RESTORE /dev/canonical")])
        device.recheck.assert_called_once()

    def test_keyboard_wrong_string_redraws_then_cancel(self):
        device, _ = self.fake_device()
        with self.assertRaises(t.Refused):
            self.run_confirm(device, [("line", "RESTORE /dev/alias"), ("key", "enter")])
        device.recheck.assert_not_called()


class KeyMenuTests(TempCase):
    def test_menu_key_quit_renders_hint(self):
        out = io.StringIO()
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(t, "key_devices", return_value=[1]), \
                mock.patch.object(t, "close_keys"), \
                mock.patch.object(t, "poll_key", side_effect=[("line", "q")]), \
                contextlib.redirect_stdout(out):
            t.menu()
        self.assertIn("volume", out.getvalue())

    def test_menu_key_reboot_via_yesno(self):
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(t, "key_devices", return_value=[1]), \
                mock.patch.object(t, "close_keys"), \
                mock.patch.object(t, "poll_key", side_effect=[("line", "r"), ("key", "down"), ("key", "enter"), ("line", "q")]), \
                mock.patch.object(t, "shutdown_system") as shutdown, \
                contextlib.redirect_stdout(io.StringIO()):
            t.menu()
        shutdown.assert_called_once_with("reboot")

    def test_menu_key_error_returns_to_menu(self):
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(t, "key_devices", return_value=[1]), \
                mock.patch.object(t, "close_keys"), \
                mock.patch.object(t, "poll_key", side_effect=[("line", "3"), ("key", "enter"), ("line", "q")]), \
                mock.patch.object(t, "select_source", side_effect=t.Refused("cancelled")), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            t.menu()


class DiskCase(TempCase):
    def disk_manifest(self, **over):
        data = {"format": t.DISK_FORMAT, "version": 1, "disk_bytes": 8192 * 512, "sector_size": 512,
                "gpt_fingerprint": "fp", "gpt_image": "gpt.bin", "gpt_sha256": "a" * 64,
                "partitions": [{"number": 1, "start": 2048, "end": 4095, "bytes": 2048 * 512,
                                "image": "part1.img.zst", "format": t.PARTCLONE_FORMAT,
                                "sha256": "b" * 64, "fs": "ext4"}]}
        data.update(over)
        return data

    def write_manifest(self, data):
        path = self.root / t.DISK_MANIFEST
        path.write_text(json.dumps(data))
        fd = os.open(path, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        return fd


class FlockExclusiveTests(TempCase):
    def test_retries_transient_eagain_then_succeeds(self):
        calls = {"n": 0}

        def fake_flock(fd, flags):
            calls["n"] += 1
            if calls["n"] < 3:
                raise BlockingIOError(11, "Resource temporarily unavailable")

        with mock.patch.object(t.fcntl, "flock", side_effect=fake_flock) as flock, \
                mock.patch.object(t.time, "sleep"):
            t.flock_exclusive(7)
        self.assertEqual(calls["n"], 3)
        flock.assert_called_with(7, t.fcntl.LOCK_EX | t.fcntl.LOCK_NB)

    def test_persistent_holder_refused_after_timeout(self):
        with mock.patch.object(t.fcntl, "flock", side_effect=BlockingIOError(11, "busy")), \
                mock.patch.object(t.time, "sleep"), \
                mock.patch.object(t.time, "monotonic", side_effect=[0.0, 0.0, 3.0]):
            with self.assertRaises(BlockingIOError):
                t.flock_exclusive(7, timeout=2.0)

    def test_success_first_try_no_sleep(self):
        with mock.patch.object(t.fcntl, "flock") as flock, \
                mock.patch.object(t.time, "sleep") as sleep:
            t.flock_exclusive(7)
        flock.assert_called_once_with(7, t.fcntl.LOCK_EX | t.fcntl.LOCK_NB)
        sleep.assert_not_called()


class SettleTopologyTests(TempCase):
    def test_returns_when_fingerprint_stable(self):
        topo = mock.MagicMock()
        topo.nodes = {(8, 0): object()}
        topo.fingerprint.return_value = "fp"
        with mock.patch.object(t, "Topology", return_value=topo), \
                mock.patch.object(t.time, "sleep") as sleep:
            t.settle_topology((8, 0))
        self.assertEqual(sleep.call_count, 1)
        self.assertEqual(topo.fingerprint.call_count, 2)

    def test_waits_until_stable(self):
        topo = mock.MagicMock()
        topo.nodes = {(8, 0): object()}
        topo.fingerprint.side_effect = ["a", "b", "b"]
        with mock.patch.object(t, "Topology", return_value=topo), \
                mock.patch.object(t.time, "sleep") as sleep:
            t.settle_topology((8, 0))
        self.assertEqual(sleep.call_count, 2)

    def test_timeout_best_effort_returns(self):
        topo = mock.MagicMock()
        topo.nodes = {(8, 0): object()}
        topo.fingerprint.side_effect = ["a", "b", "c", "d"]
        with mock.patch.object(t, "Topology", return_value=topo), \
                mock.patch.object(t.time, "sleep"), \
                mock.patch.object(t.time, "monotonic", side_effect=[0.0, 0.0, 0.0, 6.0]):
            t.settle_topology((8, 0), timeout=5.0)


class DiskLayoutTests(DiskCase):
    def setUp(self):
        super().setUp()
        self.topo = t.Topology.__new__(t.Topology)
        self.topo.nodes = {}
        for number, parent, sectors, start in (((8, 0), None, 16384, 0),
                                               ((8, 1), (8, 0), 2048, 2048),
                                               ((8, 2), (8, 0), 4096, 4096)):
            self.topo.nodes[number] = t.Node(number, f"/sys/x/{number}", parent, frozenset(),
                                             frozenset(), sectors, start, 512, False, False)
        self.device = mock.MagicMock(number=(8, 0), sector_size=512)
        self.device.topology = self.topo
        self.state = types.SimpleNamespace(partitions={1: (2048, 4095), 2: (4096, 8191)})

    def test_maps_by_start_lba_and_size(self):
        resolved = {"/dev/(8, 1)": "/dev/sda1", "/dev/(8, 2)": "/dev/sda2"}
        with mock.patch.object(t.os.path, "realpath", side_effect=lambda p: resolved.get(p, p)), \
                mock.patch.object(t.os.path, "exists", return_value=True):
            layout = t.disk_partition_layout(self.device, self.state)
        self.assertEqual(layout, [
            {"number": 1, "start": 2048, "end": 4095, "device": "/dev/sda1", "bytes": 2048 * 512},
            {"number": 2, "start": 4096, "end": 8191, "device": "/dev/sda2", "bytes": 4096 * 512}])

    def test_missing_device_node_refused(self):
        with mock.patch.object(t.os.path, "realpath", side_effect=lambda p: p), \
                mock.patch.object(t.os.path, "exists", return_value=False):
            with self.assertRaisesRegex(t.Refused, "not present"):
                t.disk_partition_layout(self.device, self.state)

    def test_wait_retries_until_node_present(self):
        topo2 = t.Topology.__new__(t.Topology)
        topo2.nodes = dict(self.topo.nodes)
        exists = {"n": 0}

        def fake_exists(p):
            exists["n"] += 1
            return exists["n"] > 1

        with mock.patch.object(t.os.path, "realpath", side_effect=lambda p: p), \
                mock.patch.object(t.os.path, "exists", side_effect=fake_exists), \
                mock.patch.object(t, "Topology", return_value=topo2), \
                mock.patch.object(t.time, "sleep"):
            layout = t.disk_partition_layout(self.device, self.state, wait=5.0)
        self.assertEqual(len(layout), 2)
        self.assertIs(self.device.topology, topo2)

    def test_unmatched_partition_refused(self):
        self.state.partitions[1] = (9999, 10000)
        with self.assertRaisesRegex(t.Refused, "maps to 0"):
            t.disk_partition_layout(self.device, self.state)

    def test_ambiguous_partition_refused(self):
        self.topo.nodes[(8, 3)] = t.Node((8, 3), "/sys/x/8:3", (8, 0), frozenset(),
                                         frozenset(), 2048, 2048, 512, False, False)
        with self.assertRaisesRegex(t.Refused, "maps to 2"):
            t.disk_partition_layout(self.device, self.state)


class DiskManifestTests(DiskCase):
    def test_valid_manifest(self):
        data = t.load_disk_manifest(self.write_manifest(self.disk_manifest()))
        self.assertEqual(data["format"], t.DISK_FORMAT)
        self.assertEqual(len(data["partitions"]), 1)

    def test_bad_format_version_sector_refused(self):
        for over in ({"format": "other"}, {"version": 2}, {"sector_size": 4096}, {"disk_bytes": 0}):
            with self.assertRaises(t.Refused):
                t.load_disk_manifest(self.write_manifest(self.disk_manifest(**over)))

    def test_unsafe_component_name_refused(self):
        for name in ("../escape", "sub/dir", ".."):
            data = self.disk_manifest()
            data["partitions"][0]["image"] = name
            with self.assertRaises(t.Refused):
                t.load_disk_manifest(self.write_manifest(data))

    def test_duplicate_number_or_image_refused(self):
        data = self.disk_manifest()
        data["partitions"].append(dict(data["partitions"][0]))
        with self.assertRaises(t.Refused):
            t.load_disk_manifest(self.write_manifest(data))
        data = self.disk_manifest()
        second = dict(data["partitions"][0], number=2, start=4096, end=8191, bytes=4096 * 512)
        data["partitions"].append(second)
        with self.assertRaises(t.Refused):
            t.load_disk_manifest(self.write_manifest(data))

    def test_lba_bytes_mismatch_refused(self):
        data = self.disk_manifest()
        data["partitions"][0]["bytes"] = 999 * 512
        with self.assertRaises(t.Refused):
            t.load_disk_manifest(self.write_manifest(data))

    def test_bad_sha_refused(self):
        data = self.disk_manifest(gpt_sha256="zz")
        with self.assertRaises(t.Refused):
            t.load_disk_manifest(self.write_manifest(data))


class DiskBundleOutTests(DiskCase):
    def test_commit_creates_dir_and_manifest(self):
        path = self.root / "b.disk"
        with t.DiskBundleOut(str(path)) as bundle:
            self.assertTrue(path.is_dir())
            bundle.finish({"format": t.DISK_FORMAT})
        self.assertTrue((path / t.DISK_MANIFEST).is_file())

    def test_existing_output_refused(self):
        path = self.root / "b.disk"
        path.mkdir()
        with self.assertRaises(t.Refused):
            with t.DiskBundleOut(str(path)):
                pass

    def test_failure_removes_whole_dir(self):
        path = self.root / "b.disk"
        with self.assertRaises(RuntimeError):
            with t.DiskBundleOut(str(path)):
                (path / "part1.img").write_bytes(b"x")
                raise RuntimeError("boom")
        self.assertFalse(path.exists())


class BackupDiskDispatchTests(DiskCase):
    def test_whole_gpt_dispatches_bundle(self):
        dev = mock.MagicMock(whole_disk=True, sector_size=512, size=8192 * 512, path="/dev/sda")
        state = mock.MagicMock(fingerprint="fp")
        layout = [{"number": 1}]
        args = types.SimpleNamespace(device="/dev/sda", file="/tmp/b.disk", gzip=False)
        with mock.patch.object(t, "Device") as D, \
                mock.patch.object(t, "gpt_state", return_value=state), \
                mock.patch.object(t, "disk_partition_layout", return_value=layout), \
                mock.patch.object(t, "backup_disk") as bd, \
                mock.patch.object(t, "backup_raw") as br:
            D.return_value.__enter__.return_value = dev
            t.backup(args)
        bd.assert_called_once()
        passed = bd.call_args[0]
        self.assertEqual(passed[0], args)
        self.assertEqual(passed[1], layout)
        self.assertEqual(passed[2]["gpt_fingerprint"], "fp")
        br.assert_not_called()

    def test_non_gpt_whole_disk_raw(self):
        dev = mock.MagicMock(whole_disk=True, sector_size=512, path="/dev/sda")
        args = types.SimpleNamespace(device="/dev/sda", file="/tmp/x", gzip=False)
        with mock.patch.object(t, "Device") as D, \
                mock.patch.object(t, "gpt_state", return_value=None), \
                mock.patch.object(t, "backup_disk") as bd, \
                mock.patch.object(t, "backup_raw") as br:
            D.return_value.__enter__.return_value = dev
            t.backup(args)
        br.assert_called_once_with(dev, args)
        bd.assert_not_called()

    def test_4kn_whole_disk_raw(self):
        dev = mock.MagicMock(whole_disk=True, sector_size=4096, path="/dev/sda")
        args = types.SimpleNamespace(device="/dev/sda", file="/tmp/x", gzip=False)
        with mock.patch.object(t, "Device") as D, \
                mock.patch.object(t, "gpt_state") as gs, \
                mock.patch.object(t, "backup_disk") as bd, \
                mock.patch.object(t, "backup_raw") as br:
            D.return_value.__enter__.return_value = dev
            t.backup(args)
        gs.assert_not_called()
        br.assert_called_once_with(dev, args)
        bd.assert_not_called()


class BackupDiskTests(DiskCase):
    def test_backup_disk_writes_bundle_manifest(self):
        path = self.root / "b.disk"
        layout = [{"number": 1, "start": 2048, "end": 4095, "device": "/dev/block/8:1", "bytes": 2048 * 512}]
        info = {"disk_bytes": 8192 * 512, "sector_size": 512, "gpt_fingerprint": "fp"}
        args = types.SimpleNamespace(device="/dev/sda", file=str(path), gzip=False)
        disk = mock.MagicMock(whole_disk=True, size=8192 * 512, sector_size=512, number=(8, 0))
        state = mock.MagicMock(fingerprint="fp")

        def fake_gpt(dev, output):
            (path / "gpt.bin").write_bytes(b"gpt")
            (path / ("gpt.bin" + t.SIDECAR)).write_text(json.dumps(
                {"format": t.GPT_FORMAT, "sha256": "c" * 64, "sector_size": 512, "disk_bytes": 8192 * 512}))

        def fake_backup(sub, log=True):
            name = os.path.basename(sub.file)
            (path / name).write_bytes(b"img")
            (path / (name + t.SIDECAR)).write_text(json.dumps(
                {"format": t.PARTCLONE_FORMAT, "sha256": "d" * 64, "sector_size": 512, "device_size": 2048 * 512}))

        with mock.patch.object(t, "Device") as D, \
                mock.patch.object(t, "gpt_state", return_value=state), \
                mock.patch.object(t, "Outputs") as O, \
                mock.patch.object(t, "gpt_backup_into", side_effect=fake_gpt), \
                mock.patch.object(t, "fstype_of", return_value="ext4"), \
                mock.patch.object(t, "backup", side_effect=fake_backup):
            D.return_value.__enter__.return_value = disk
            O.return_value.__enter__.return_value = mock.MagicMock()
            t.backup_disk(args, layout, info)
        meta = json.loads((path / t.DISK_MANIFEST).read_text())
        self.assertEqual(meta["format"], t.DISK_FORMAT)
        self.assertEqual(meta["gpt_sha256"], "c" * 64)
        self.assertEqual(meta["gpt_fingerprint"], "fp")
        self.assertEqual(len(meta["partitions"]), 1)
        self.assertEqual(meta["partitions"][0]["image"], "part1.img.zst")
        self.assertEqual(meta["partitions"][0]["sha256"], "d" * 64)
        self.assertEqual(meta["partitions"][0]["bytes"], 2048 * 512)

    def test_gpt_change_since_layout_refused(self):
        path = self.root / "b.disk"
        layout = [{"number": 1, "start": 2048, "end": 4095, "device": "/dev/block/8:1", "bytes": 2048 * 512}]
        info = {"disk_bytes": 8192 * 512, "sector_size": 512, "gpt_fingerprint": "fp"}
        args = types.SimpleNamespace(device="/dev/sda", file=str(path), gzip=False)
        disk = mock.MagicMock(whole_disk=True, size=8192 * 512, sector_size=512, number=(8, 0))
        with mock.patch.object(t, "Device") as D, \
                mock.patch.object(t, "gpt_state", return_value=mock.MagicMock(fingerprint="changed")):
            D.return_value.__enter__.return_value = disk
            with self.assertRaisesRegex(t.Refused, "GPT changed"):
                t.backup_disk(args, layout, info)
        self.assertFalse(path.exists())


class VerifyDiskTests(DiskCase):
    def test_verify_disk_checks_gpt_and_partitions(self):
        meta = self.disk_manifest()
        disk = mock.MagicMock()
        disk.metadata = meta
        disk.component = lambda n: "/b/" + n
        gpt = mock.MagicMock()
        gpt.metadata = {"disk_bytes": meta["disk_bytes"], "sector_size": 512}
        gpt.verify.return_value = "a" * 64
        part = mock.MagicMock()
        part.metadata = {"sha256": "b" * 64, "sector_size": 512, "device_size": 2048 * 512}
        with mock.patch.object(t, "DiskBundle") as DB, \
                mock.patch.object(t, "Bundle") as B, \
                mock.patch.object(t, "verify_partclone") as vp:
            DB.return_value.__enter__.return_value = disk
            B.return_value.__enter__.side_effect = [gpt, part]
            t.verify_disk(types.SimpleNamespace(file="/b"))
        gpt.verify.assert_called_once()
        vp.assert_called_once_with(part)

    def test_gpt_sha_mismatch_refused(self):
        meta = self.disk_manifest()
        disk = mock.MagicMock()
        disk.metadata = meta
        disk.component = lambda n: "/b/" + n
        gpt = mock.MagicMock()
        gpt.metadata = {"disk_bytes": meta["disk_bytes"], "sector_size": 512}
        gpt.verify.return_value = "f" * 64
        with mock.patch.object(t, "DiskBundle") as DB, mock.patch.object(t, "Bundle") as B:
            DB.return_value.__enter__.return_value = disk
            B.return_value.__enter__.side_effect = [gpt]
            with self.assertRaisesRegex(t.Refused, "GPT component SHA256"):
                t.verify_disk(types.SimpleNamespace(file="/b"))


class RestoreDiskTests(DiskCase):
    def test_confirms_once_then_gpt_and_partitions(self):
        meta = self.disk_manifest()
        disk = mock.MagicMock()
        disk.metadata = meta
        disk.path = "/b/b.disk"
        disk.dirfd = os.open(self.root, os.O_RDONLY)
        self.addCleanup(os.close, disk.dirfd)
        disk.component = lambda n: "/b/b.disk/" + n
        dev = mock.MagicMock(whole_disk=True, size=meta["disk_bytes"], sector_size=512,
                             path="/dev/sda", number=(8, 0))
        cur = [{"number": 1, "start": 2048, "end": 4095, "device": "/dev/block/8:1", "bytes": 2048 * 512}]
        args = types.SimpleNamespace(file="/b/b.disk", device="/dev/sda", confirm="RESTORE-DISK /dev/sda")
        with mock.patch.object(t, "DiskBundle") as DB, \
                mock.patch.object(t, "verify_disk_bundle"), \
                mock.patch.object(t, "Device") as D, \
                mock.patch.object(t, "confirm") as C, \
                mock.patch.object(t, "gpt_state", return_value=mock.MagicMock()), \
                mock.patch.object(t, "gpt_restore") as GR, \
                mock.patch.object(t, "settle_topology"), \
                mock.patch.object(t, "disk_partition_layout", return_value=cur), \
                mock.patch.object(t, "restore") as R, \
                mock.patch.object(t.Path, "resolve", return_value=Path("/dev/sda1")):
            DB.return_value.__enter__.return_value = disk
            D.return_value.__enter__.return_value = dev
            t.restore_disk(args)
        C.assert_called_once_with("RESTORE-DISK", dev, "RESTORE-DISK /dev/sda")
        GR.assert_called_once()
        gargs = GR.call_args[0][0]
        self.assertEqual(gargs.confirm, "GPT-RESTORE /dev/sda")
        self.assertTrue(gargs.backup.endswith(".prechange-gpt.bin"))
        R.assert_called_once()
        self.assertEqual(R.call_args[0][0].confirm, "RESTORE /dev/sda1")

    def test_blank_target_no_prechange(self):
        meta = self.disk_manifest()
        disk = mock.MagicMock()
        disk.metadata = meta
        disk.path = "/b/b.disk"
        disk.dirfd = os.open(self.root, os.O_RDONLY)
        self.addCleanup(os.close, disk.dirfd)
        disk.component = lambda n: "/b/b.disk/" + n
        dev = mock.MagicMock(whole_disk=True, size=meta["disk_bytes"], sector_size=512,
                             path="/dev/sda", number=(8, 0))
        cur = [{"number": 1, "start": 2048, "end": 4095, "device": "/dev/block/8:1", "bytes": 2048 * 512}]
        args = types.SimpleNamespace(file="/b/b.disk", device="/dev/sda", confirm=None)
        with mock.patch.object(t, "DiskBundle") as DB, \
                mock.patch.object(t, "verify_disk_bundle"), \
                mock.patch.object(t, "Device") as D, \
                mock.patch.object(t, "confirm"), \
                mock.patch.object(t, "gpt_state", side_effect=[None, mock.MagicMock()]), \
                mock.patch.object(t, "gpt_restore") as GR, \
                mock.patch.object(t, "settle_topology"), \
                mock.patch.object(t, "disk_partition_layout", return_value=cur), \
                mock.patch.object(t, "restore"), \
                mock.patch.object(t.Path, "resolve", return_value=Path("/dev/sda1")):
            DB.return_value.__enter__.return_value = disk
            D.return_value.__enter__.return_value = dev
            t.restore_disk(args)
        self.assertIsNone(GR.call_args[0][0].backup)

    def test_size_mismatch_refused_before_write(self):
        meta = self.disk_manifest()
        disk = mock.MagicMock()
        disk.metadata = meta
        disk.path = "/b/b.disk"
        disk.dirfd = 3
        dev = mock.MagicMock(whole_disk=True, size=meta["disk_bytes"] + 512, sector_size=512, path="/dev/sda")
        args = types.SimpleNamespace(file="/b/b.disk", device="/dev/sda", confirm=None)
        with mock.patch.object(t, "DiskBundle") as DB, \
                mock.patch.object(t, "verify_disk_bundle"), \
                mock.patch.object(t, "Device") as D, \
                mock.patch.object(t, "gpt_restore") as GR:
            DB.return_value.__enter__.return_value = disk
            D.return_value.__enter__.return_value = dev
            with self.assertRaisesRegex(t.Refused, "original disk size"):
                t.restore_disk(args)
        GR.assert_not_called()


class BrowseBundleTests(DiskCase):
    def test_type_bundle_path_selects_dir(self):
        bundle = self.root / "b.disk"
        bundle.mkdir()
        (bundle / t.DISK_MANIFEST).write_text("{}")
        with mock.patch.object(t, "poll_key", side_effect=[("line", str(bundle))]):
            got = t.browse_file("pick", [], start=str(self.root), must_exist=True, allow_dir=True)
        self.assertEqual(got, str(bundle))

    def test_select_item_inside_bundle(self):
        bundle = self.root / "b.disk"
        bundle.mkdir()
        (bundle / t.DISK_MANIFEST).write_text("{}")
        with mock.patch.object(t, "poll_key", side_effect=[("line", "use")]):
            got = t.browse_file("pick", [], start=str(bundle), must_exist=True, allow_dir=True)
        self.assertEqual(got, str(bundle))

    def test_without_allow_dir_bundle_refused(self):
        bundle = self.root / "b.disk"
        bundle.mkdir()
        (bundle / t.DISK_MANIFEST).write_text("{}")
        with mock.patch.object(t, "poll_key", side_effect=[("line", str(bundle))]):
            with self.assertRaises(t.Refused):
                t.browse_file("pick", [], start=str(self.root), must_exist=True)


class MenuWholeDiskTests(DiskCase):
    def test_whole_disk_backup_no_gzip_prompt(self):
        captured = {}
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(t, "key_devices", return_value=[]), \
                mock.patch.object(t, "close_keys"), \
                mock.patch.object(t, "select_source", return_value="/dev/sda"), \
                mock.patch.object(t, "is_whole_disk", return_value=True), \
                mock.patch.object(t, "fstype_of") as FT, \
                mock.patch.object(t, "backup", side_effect=lambda a: captured.update(args=a)), \
                mock.patch("builtins.input", side_effect=["3", "/tmp/b.disk", "", "q"]):
            t.menu()
        self.assertEqual(captured["args"].device, "/dev/sda")
        self.assertEqual(captured["args"].file, "/tmp/b.disk")
        self.assertFalse(captured["args"].gzip)
        FT.assert_not_called()


class DirWritableTests(TempCase):
    def test_writable(self):
        with mock.patch.object(t.os, "statvfs", return_value=types.SimpleNamespace(f_flag=0)):
            self.assertTrue(t.dir_writable("/x"))

    def test_readonly_flag(self):
        with mock.patch.object(t.os, "statvfs", return_value=types.SimpleNamespace(f_flag=os.ST_RDONLY)):
            self.assertFalse(t.dir_writable("/x"))

    def test_oserror_false(self):
        with mock.patch.object(t.os, "statvfs", side_effect=OSError):
            self.assertFalse(t.dir_writable("/x"))


class MakeProgressTests(TempCase):
    def test_tty_single_line_refresh(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), mock.patch.object(buf, "isatty", return_value=True):
            update, finish = t.make_progress("Backup", 100)
            update(50)
            finish()
        out = buf.getvalue()
        self.assertIn("\r", out)
        self.assertIn("50%", out)
        self.assertTrue(out.endswith("\n"))

    def test_nontty_milestones_every_10pct(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            update, finish = t.make_progress("Backup", 100)
            for d in (5, 10, 15, 20):
                update(d)
            finish()
        out = buf.getvalue()
        self.assertNotIn("\r", out)
        self.assertIn("10%", out)
        self.assertIn("20%", out)
        self.assertNotIn("15%", out)


class MountTargetTests(TempCase):
    def entries(self):
        return [{"name": "/dev/sda1", "type": "part", "size": 1024, "fstype": "ext4", "mountpoints": []}]

    def fake_run(self, calls, findmnt="", mount_rc=0, mount_err=""):
        def run(cmd, **kw):
            calls.append(cmd)
            r = mock.MagicMock()
            if cmd[0] == "findmnt":
                r.stdout = findmnt
            else:
                r.returncode = mount_rc
                r.stderr = mount_err
            r.returncode = 0 if cmd[0] == "findmnt" else mount_rc
            return r
        return run

    def test_success_mounts_rw(self):
        calls = []
        with mock.patch.object(t, "device_entries", return_value=self.entries()), \
                mock.patch.object(t, "fstype_of", return_value="ext4"), \
                mock.patch.object(t.subprocess, "run", side_effect=self.fake_run(calls)), \
                mock.patch.object(t.os, "makedirs"), \
                mock.patch.object(t, "dir_writable", return_value=True), \
                mock.patch("builtins.input", side_effect=["1"]):
            t.mount_target([])
        self.assertTrue(any(c[0] == "mount" and "/dev/sda1" in c and "/mnt/sda1" in c for c in calls))

    def test_already_mounted_refused(self):
        calls = []
        with mock.patch.object(t, "device_entries", return_value=self.entries()), \
                mock.patch.object(t.subprocess, "run", side_effect=self.fake_run(calls, findmnt="/mnt/existing")), \
                mock.patch("builtins.input", side_effect=["1"]):
            with self.assertRaises(t.Refused) as ctx:
                t.mount_target([])
        self.assertIn("already mounted", str(ctx.exception))

    def test_no_filesystem_refused(self):
        calls = []
        with mock.patch.object(t, "device_entries", return_value=self.entries()), \
                mock.patch.object(t, "fstype_of", return_value=None), \
                mock.patch.object(t.subprocess, "run", side_effect=self.fake_run(calls)), \
                mock.patch("builtins.input", side_effect=["1"]):
            with self.assertRaises(t.Refused) as ctx:
                t.mount_target([])
        self.assertIn("filesystem", str(ctx.exception))

    def test_mount_failure_refused(self):
        calls = []
        with mock.patch.object(t, "device_entries", return_value=self.entries()), \
                mock.patch.object(t, "fstype_of", return_value="ext4"), \
                mock.patch.object(t.subprocess, "run", side_effect=self.fake_run(calls, mount_rc=32, mount_err="wrong fs type")), \
                mock.patch.object(t.os, "makedirs"), \
                mock.patch("builtins.input", side_effect=["1"]):
            with self.assertRaises(t.Refused) as ctx:
                t.mount_target([])
        self.assertIn("Mount failed", str(ctx.exception))

    def test_readonly_mount_refused(self):
        calls = []
        with mock.patch.object(t, "device_entries", return_value=self.entries()), \
                mock.patch.object(t, "fstype_of", return_value="ext4"), \
                mock.patch.object(t.subprocess, "run", side_effect=self.fake_run(calls)), \
                mock.patch.object(t.os, "makedirs"), \
                mock.patch.object(t, "dir_writable", return_value=False), \
                mock.patch("builtins.input", side_effect=["1"]):
            with self.assertRaises(t.Refused) as ctx:
                t.mount_target([])
        self.assertIn("read-only", str(ctx.exception))

    def test_ntfs_maps_to_ntfs3(self):
        calls = []
        with mock.patch.object(t, "device_entries", return_value=self.entries()), \
                mock.patch.object(t, "fstype_of", return_value="ntfs"), \
                mock.patch.object(t.subprocess, "run", side_effect=self.fake_run(calls)), \
                mock.patch.object(t.os, "makedirs"), \
                mock.patch.object(t, "dir_writable", return_value=True), \
                mock.patch("builtins.input", side_effect=["1"]):
            t.mount_target([])
        mnt = [c for c in calls if c[0] == "mount"][0]
        self.assertIn("ntfs3", mnt)


class PauseErrorTests(TempCase):
    def test_keys_waits_for_event(self):
        buf = io.StringIO()
        with mock.patch.object(t, "poll_key", side_effect=[None, ("key", "enter")]) as pk, \
                contextlib.redirect_stdout(buf):
            t.pause_error("boom", [1])
        self.assertEqual(pk.call_count, 2)
        self.assertIn("ERROR: boom", buf.getvalue())

    def test_nokeys_uses_input(self):
        with mock.patch("builtins.input", return_value="") as inp, \
                contextlib.redirect_stdout(io.StringIO()):
            t.pause_error("boom", [])
        inp.assert_called_once()


class PauseDoneTests(TempCase):
    def test_keys_waits_for_event(self):
        buf = io.StringIO()
        with mock.patch.object(t, "poll_key", side_effect=[None, ("key", "enter")]) as pk, \
                contextlib.redirect_stdout(buf):
            t.pause_done([1])
        self.assertEqual(pk.call_count, 2)
        self.assertIn("return to the menu", buf.getvalue())
        self.assertNotIn("ERROR", buf.getvalue())

    def test_nokeys_uses_input(self):
        with mock.patch("builtins.input", return_value="") as inp, \
                contextlib.redirect_stdout(io.StringIO()):
            t.pause_done([])
        inp.assert_called_once()

    def test_menu_pauses_after_successful_execution(self):
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(t, "key_devices", return_value=[]), \
                mock.patch.object(t, "close_keys"), \
                mock.patch.object(t, "select_source", return_value="/dev/sda"), \
                mock.patch.object(t, "is_whole_disk", return_value=True), \
                mock.patch.object(t, "backup", side_effect=lambda a: None), \
                mock.patch.object(t, "pause_done") as pd, \
                mock.patch("builtins.input", side_effect=["3", "/tmp/b.disk", "q"]), \
                contextlib.redirect_stdout(io.StringIO()):
            t.menu()
        pd.assert_called_once_with([])


class MenuMountTests(TempCase):
    def test_menu_m_calls_mount_target_keys(self):
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(t, "key_devices", return_value=[1]), \
                mock.patch.object(t, "close_keys"), \
                mock.patch.object(t, "poll_key", side_effect=[("line", "m"), ("key", "enter"), ("line", "q")]), \
                mock.patch.object(t, "mount_target") as mt, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            t.menu()
        mt.assert_called_once_with([1])

    def test_menu_m_keyboard(self):
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(t, "key_devices", return_value=[]), \
                mock.patch.object(t, "close_keys"), \
                mock.patch.object(t, "mount_target") as mt, \
                mock.patch("builtins.input", side_effect=["m", "", "q"]), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            t.menu()
        mt.assert_called_once_with([])


class BackupProgressTests(TempCase):
    def test_backup_raw_reports_progress(self):
        device, _ = self.fake_device(size=2048)
        out = self.root / "out.img"
        update = mock.MagicMock()
        finish = mock.MagicMock()
        with mock.patch.object(t, "make_progress", return_value=(update, finish)) as mp:
            t.backup_raw(device, argparse.Namespace(file=str(out), gzip=False))
        mp.assert_called_once_with("Backup", 2048)
        self.assertTrue(update.called)
        finish.assert_called_once()
        self.assertEqual(update.call_args_list[-1].args[0], 2048)


class BootDetectionTests(TempCase):
    TREE = [
        {"name": "/dev/sda", "type": "disk", "size": 62914560000, "children": [
            {"name": "/dev/sda1", "type": "part", "partlabel": "ARM64PE", "fstype": "vfat"},
            {"name": "/dev/sda2", "type": "part", "partlabel": "ARM64PE-BACKUP", "fstype": "ext4"}]},
        {"name": "/dev/nvme0n1", "type": "disk", "size": 512110190592, "children": [
            {"name": "/dev/nvme0n1p1", "type": "part", "partlabel": "ESP", "fstype": "vfat"}]},
    ]

    def test_boot_disk_from_esp_label(self):
        with mock.patch.object(t, "block_tree", return_value=self.TREE):
            self.assertEqual(t.boot_disk(), "/dev/sda")

    def test_boot_disk_none_without_label(self):
        tree = [{"name": "/dev/sda", "type": "disk", "children": [
            {"name": "/dev/sda1", "type": "part", "partlabel": "OTHER"}]}]
        with mock.patch.object(t, "block_tree", return_value=tree):
            self.assertIsNone(t.boot_disk())

    def test_boot_backup_partition(self):
        with mock.patch.object(t, "block_tree", return_value=self.TREE):
            self.assertEqual(t.boot_backup_partition(), "/dev/sda2")

    def test_boot_backup_partition_absent(self):
        tree = [{"name": "/dev/sda", "type": "disk", "children": [
            {"name": "/dev/sda1", "type": "part", "partlabel": "ARM64PE"}]}]
        with mock.patch.object(t, "block_tree", return_value=tree):
            self.assertIsNone(t.boot_backup_partition())

    def test_boot_backup_partition_no_boot_disk(self):
        with mock.patch.object(t, "block_tree", return_value=[]):
            self.assertIsNone(t.boot_backup_partition())

    def test_physical_disk_partition_and_whole(self):
        with mock.patch.object(t, "block_tree", return_value=self.TREE):
            self.assertEqual(t.physical_disk("/dev/sda1"), "/dev/sda")
            self.assertEqual(t.physical_disk("/dev/sda"), "/dev/sda")
            self.assertEqual(t.physical_disk("/dev/nvme0n1p1"), "/dev/nvme0n1")
            self.assertIsNone(t.physical_disk("/dev/unknown"))


class BootDetectionNoUdevTests(TempCase):
    # initramfs has mdev but no udevd: lsblk PARTLABEL is empty, so boot-disk detection
    # reads the GPT names the kernel publishes in sysfs. No disk I/O: a stick that
    # enumerated but stopped answering must not hang detection.
    TREE = [
        {"name": "/dev/sda", "type": "disk", "size": 62914560000, "children": [
            {"name": "/dev/sda1", "type": "part", "partlabel": None, "fstype": None},
            {"name": "/dev/sda2", "type": "part", "partlabel": None, "fstype": None}]},
        {"name": "/dev/nvme0n1", "type": "disk", "size": 512110190592, "children": [
            {"name": "/dev/nvme0n1p1", "type": "part", "partlabel": None, "fstype": None}]},
    ]
    NAMES = {"/dev/sda1": "ARM64PE", "/dev/sda2": "ARM64PE-BACKUP", "/dev/nvme0n1p1": "ESP"}

    def sysfs(self, names):
        for index, (path, name) in enumerate(names.items(), 1):
            entry = self.root / "sys/class/block" / os.path.basename(path)
            entry.mkdir(parents=True)
            lines = ["MAJOR=8", f"MINOR={index}", f"DEVNAME={os.path.basename(path)}", "DEVTYPE=partition"]
            if name is not None:
                lines.append(f"PARTNAME={name}")
            (entry / "uevent").write_text("\n".join(lines) + "\n")
        real = t.gpt_part_name
        return mock.patch.object(t, "gpt_part_name", lambda path: real(path, str(self.root / "sys")))

    def no_disk_io(self):
        return mock.patch.object(t.subprocess, "Popen", side_effect=AssertionError("boot detection touched the disk"))

    def test_boot_disk_from_sysfs_when_no_udev(self):
        with mock.patch.object(t, "block_tree", return_value=self.TREE), self.sysfs(self.NAMES), \
                self.no_disk_io(), mock.patch.object(t.subprocess, "run", side_effect=AssertionError):
            self.assertEqual(t.boot_disk(), "/dev/sda")
            self.assertEqual(t.boot_backup_partition(), "/dev/sda2")

    def test_boot_disk_none_when_no_partition_carries_the_name(self):
        tree = [{"name": "/dev/sda", "type": "disk", "children": [
            {"name": "/dev/sda1", "type": "part", "partlabel": None}]}]
        with mock.patch.object(t, "block_tree", return_value=tree), self.sysfs({"/dev/sda1": None}):
            self.assertIsNone(t.boot_disk())

    def test_partlabel_preferred_without_sysfs_lookup(self):
        with mock.patch.object(t, "block_tree", return_value=BootDetectionTests.TREE), \
                mock.patch.object(t, "gpt_part_name") as lookup:
            self.assertEqual(t.boot_disk(), "/dev/sda")
            self.assertEqual(t.boot_backup_partition(), "/dev/sda2")
        lookup.assert_not_called()

    def test_gpt_part_name_keeps_spaces_and_handles_missing_entries(self):
        with self.sysfs({"/dev/sda1": "Basic data partition", "/dev/sda2": None}):
            self.assertEqual(t.gpt_part_name("/dev/sda1"), "Basic data partition")
            self.assertIsNone(t.gpt_part_name("/dev/sda2"))
            self.assertIsNone(t.gpt_part_name("/dev/gone1"))

    def test_part_name_empty_label_falls_back(self):
        with self.sysfs(self.NAMES):
            self.assertEqual(t.part_name({"name": "/dev/sda2", "partlabel": ""}), "ARM64PE-BACKUP")


class BoundedTests(TempCase):
    def test_returns_output_and_status(self):
        result = t.bounded(["sh", "-c", "echo out; echo err >&2; exit 3"])
        self.assertEqual((result.returncode, result.stdout, result.stderr), (3, "out\n", "err\n"))

    def test_gives_up_on_a_command_that_never_answers(self):
        started = time.monotonic()
        with self.assertRaises(t.Stalled) as caught:
            t.bounded(["sleep", "30"], timeout=0.3)
        self.assertLess(time.monotonic() - started, 5)
        self.assertIn("no answer from 'sleep 30'", str(caught.exception))

    def test_run_with_timeout_merges_stderr_and_refuses_failures(self):
        self.assertEqual(t.run(["sh", "-c", "echo a; echo b >&2"], timeout=5), "a\nb\n")
        with self.assertRaises(t.Refused):
            t.run(["false"], timeout=5)
        with self.assertRaises(t.Stalled):
            t.run(["sleep", "30"], timeout=0.3)

    def test_every_lsblk_call_is_bounded(self):
        source = Path(t.__file__).read_text()
        calls = re.findall(r'run\(\["lsblk".*?\]([^\n]*)', source, re.S)
        self.assertEqual(len(calls), 5)
        for tail in calls:
            self.assertIn("timeout=PROBE_TIMEOUT", tail)


class DiskOfMountTests(TempCase):
    def test_resolves_source_to_disk(self):
        probe = mock.MagicMock(stdout="/dev/sda2\n")
        with mock.patch.object(t.subprocess, "run", return_value=probe) as run, \
                mock.patch.object(t, "physical_disk", return_value="/dev/sda") as pd:
            self.assertEqual(t.disk_of_mount("/mnt/arm64pe-backup"), "/dev/sda")
        self.assertEqual(run.call_args.args[0], ["findmnt", "-rn", "-T", "/mnt/arm64pe-backup", "-o", "SOURCE"])
        pd.assert_called_once_with("/dev/sda2")

    def test_empty_source_none(self):
        probe = mock.MagicMock(stdout="")
        with mock.patch.object(t.subprocess, "run", return_value=probe), \
                mock.patch.object(t, "physical_disk") as pd:
            self.assertIsNone(t.disk_of_mount("/mnt/x"))
        pd.assert_not_called()


class RefuseSameDiskTests(TempCase):
    def test_same_disk_refused(self):
        with mock.patch.object(t, "refuse_same_disk", _REAL_REFUSE_SAME_DISK), \
                mock.patch.object(t, "physical_disk", return_value="/dev/sda"), \
                mock.patch.object(t, "disk_of_mount", return_value="/dev/sda"):
            with self.assertRaises(t.Refused) as ctx:
                t.refuse_same_disk("/dev/sda1", "/mnt/arm64pe-backup/x.img.zst")
        self.assertIn("same disk", str(ctx.exception))

    def test_different_disk_allowed(self):
        with mock.patch.object(t, "refuse_same_disk", _REAL_REFUSE_SAME_DISK), \
                mock.patch.object(t, "physical_disk", return_value="/dev/nvme0n1"), \
                mock.patch.object(t, "disk_of_mount", return_value="/dev/sda"):
            t.refuse_same_disk("/dev/nvme0n1p1", "/mnt/arm64pe-backup/x.img.zst")

    def test_unknown_disk_allowed(self):
        with mock.patch.object(t, "refuse_same_disk", _REAL_REFUSE_SAME_DISK), \
                mock.patch.object(t, "physical_disk", return_value=None), \
                mock.patch.object(t, "disk_of_mount", return_value="/dev/sda"):
            t.refuse_same_disk("/dev/alias", "/tmp/x.img")

    def test_backup_invokes_guard(self):
        device, _ = self.fake_device()
        path = self.root / "b.raw"
        args = argparse.Namespace(device="/dev/alias", file=str(path), gzip=False)
        with mock.patch.object(t, "Device", return_value=device), \
                mock.patch.object(t, "refuse_same_disk") as guard:
            t.backup(args)
        guard.assert_called_once_with("/dev/alias", str(path))


class RequirePersistentDestTests(TempCase):
    def probe(self, source_fstype):
        return mock.MagicMock(stdout=source_fstype)

    def test_ram_rootfs_refused(self):
        with mock.patch.object(t, "require_persistent_dest", _REAL_REQUIRE_PERSISTENT_DEST), \
                mock.patch.object(t.subprocess, "run", return_value=self.probe("rootfs rootfs\n")) as run, \
                mock.patch.object(t, "physical_disk", return_value=None):
            with self.assertRaises(t.Refused) as ctx:
                t.require_persistent_dest("/mnt/backup.img.zst")
        self.assertIn("RAM", str(ctx.exception))
        self.assertEqual(run.call_args.args[0],
                         ["findmnt", "-rn", "-T", "/mnt", "-o", "SOURCE,FSTYPE"])

    def test_tmpfs_refused(self):
        with mock.patch.object(t, "require_persistent_dest", _REAL_REQUIRE_PERSISTENT_DEST), \
                mock.patch.object(t.subprocess, "run", return_value=self.probe("tmpfs tmpfs\n")), \
                mock.patch.object(t, "physical_disk", return_value=None):
            with self.assertRaises(t.Refused):
                t.require_persistent_dest("/tmp/backup.img.zst")

    def test_unmounted_empty_refused(self):
        with mock.patch.object(t, "require_persistent_dest", _REAL_REQUIRE_PERSISTENT_DEST), \
                mock.patch.object(t.subprocess, "run", return_value=self.probe("")), \
                mock.patch.object(t, "physical_disk") as pd:
            with self.assertRaises(t.Refused):
                t.require_persistent_dest("/mnt/backup.img.zst")
        pd.assert_not_called()

    def test_real_disk_allowed(self):
        with mock.patch.object(t, "require_persistent_dest", _REAL_REQUIRE_PERSISTENT_DEST), \
                mock.patch.object(t.subprocess, "run", return_value=self.probe("/dev/sda2 ext4\n")), \
                mock.patch.object(t, "physical_disk", return_value="/dev/sda") as pd:
            t.require_persistent_dest("/mnt/arm64pe-backup/backup.img.zst")
        pd.assert_called_once_with("/dev/sda2")

    def test_ram_fs_refused_even_if_disk_resolves(self):
        with mock.patch.object(t, "require_persistent_dest", _REAL_REQUIRE_PERSISTENT_DEST), \
                mock.patch.object(t.subprocess, "run", return_value=self.probe("/dev/sda2 tmpfs\n")), \
                mock.patch.object(t, "physical_disk", return_value="/dev/sda"):
            with self.assertRaises(t.Refused):
                t.require_persistent_dest("/mnt/backup.img.zst")

    def test_backup_aborts_before_any_write_on_ram(self):
        args = argparse.Namespace(device="/dev/sda1", file="/mnt/backup.img.zst", gzip=False)
        with mock.patch.object(t, "require_persistent_dest", _REAL_REQUIRE_PERSISTENT_DEST), \
                mock.patch.object(t.subprocess, "run", return_value=self.probe("rootfs rootfs\n")), \
                mock.patch.object(t, "physical_disk", return_value=None), \
                mock.patch.object(t, "Device") as device, \
                mock.patch.object(t, "write_backup_log") as log:
            with self.assertRaises(t.Refused):
                t.backup(args)
        device.assert_not_called()
        log.assert_not_called()
        self.assertFalse(os.path.exists("/mnt/backup.img.zst"))

    def test_backup_invokes_persistent_guard(self):
        device, _ = self.fake_device()
        path = self.root / "b.raw"
        args = argparse.Namespace(device="/dev/alias", file=str(path), gzip=False)
        with mock.patch.object(t, "Device", return_value=device), \
                mock.patch.object(t, "require_persistent_dest") as guard:
            t.backup(args)
        guard.assert_called_once_with(str(path))


class MountBootBackupTests(TempCase):
    def setUp(self):
        super().setUp()
        self.quiet.enter_context(mock.patch.object(t, "mount_boot_backup", _REAL_MOUNT_BOOT_BACKUP))
        self.quiet.enter_context(mock.patch.dict(t.BOOT_PROBE, {"note": "", "retry_at": 0.0, "stalls": 0}))
        self.calls = []
        self.out = io.StringIO()
        self.quiet.enter_context(contextlib.redirect_stdout(self.out))

    def answers(self, findmnt="", mount_rc=0, mount_err="", stall=()):
        def bounded(cmd, timeout=t.PROBE_TIMEOUT, stderr=None):
            self.calls.append((cmd, timeout))
            if cmd[0] in stall:
                raise t.Stalled(f"no answer from '{cmd[0]}' within {timeout:.0f}s")
            if cmd[0] == "findmnt":
                return types.SimpleNamespace(stdout=findmnt, stderr="", returncode=0)
            return types.SimpleNamespace(stdout="", stderr=mount_err, returncode=mount_rc)
        return mock.patch.object(t, "bounded", side_effect=bounded)

    def commands(self):
        return [cmd[0] for cmd, _ in self.calls]

    def test_no_partition_none(self):
        with mock.patch.object(t, "boot_backup_partition", return_value=None):
            self.assertIsNone(t.mount_boot_backup())
        self.assertEqual(t.BOOT_PROBE["note"], "")

    def test_already_mounted_writable_reused(self):
        with mock.patch.object(t, "boot_backup_partition", return_value="/dev/sda2"), \
                self.answers(findmnt="/mnt/existing"), mock.patch.object(t, "dir_writable", return_value=True):
            self.assertEqual(t.mount_boot_backup(), "/mnt/existing")
        self.assertEqual(self.commands(), ["findmnt"])
        self.assertEqual(self.out.getvalue(), "")

    def test_already_mounted_readonly_none(self):
        with mock.patch.object(t, "boot_backup_partition", return_value="/dev/sda2"), \
                self.answers(findmnt="/mnt/ro"), mock.patch.object(t, "dir_writable", return_value=False):
            self.assertIsNone(t.mount_boot_backup())

    def test_fresh_mount_success(self):
        with mock.patch.object(t, "boot_backup_partition", return_value="/dev/sda2"), self.answers(), \
                mock.patch.object(t, "fstype_of", return_value="ext4"), mock.patch.object(t.os, "makedirs"), \
                mock.patch.object(t, "dir_writable", return_value=True):
            self.assertEqual(t.mount_boot_backup(), t.BOOT_BACKUP_MOUNT)
        self.assertEqual(self.calls[-1], (["mount", "-t", "ext4", "/dev/sda2", t.BOOT_BACKUP_MOUNT], t.MOUNT_TIMEOUT))
        self.assertIn("Mounting boot-disk backup partition /dev/sda2", self.out.getvalue())

    def test_mount_failure_none_with_reason(self):
        with mock.patch.object(t, "boot_backup_partition", return_value="/dev/sda2"), \
                self.answers(mount_rc=32, mount_err="mount: /mnt/arm64pe-backup: can't read superblock on /dev/sda2.\n"), \
                mock.patch.object(t, "fstype_of", return_value="ext4"), mock.patch.object(t.os, "makedirs"):
            self.assertIsNone(t.mount_boot_backup())
        self.assertIn("can't read superblock", t.BOOT_PROBE["note"])
        self.assertEqual(t.BOOT_PROBE["retry_at"], 0.0)

    def test_no_filesystem_none(self):
        with mock.patch.object(t, "boot_backup_partition", return_value="/dev/sda2"), self.answers(), \
                mock.patch.object(t, "fstype_of", return_value=None):
            self.assertIsNone(t.mount_boot_backup())
        self.assertNotIn("mount", self.commands())

    def test_stalled_mount_is_reported_and_left_alone_until_retry_time(self):
        clock = FakeClock(100.0)
        with mock.patch.object(t, "boot_backup_partition", return_value="/dev/sda2") as detect, \
                self.answers(stall=("mount",)), mock.patch.object(t, "fstype_of", return_value="ext4"), \
                mock.patch.object(t.os, "makedirs"):
            self.assertIsNone(t.mount_boot_backup(clock=clock))
            self.assertIn("/dev/sda2 is not answering", t.BOOT_PROBE["note"])
            self.assertEqual(t.BOOT_PROBE["retry_at"], 100.0 + t.BOOT_RETRY)
            attempts = len(self.calls)
            clock.now = 100.0 + t.BOOT_RETRY - 1
            self.assertIsNone(t.mount_boot_backup(clock=clock))
            self.assertEqual((len(self.calls), detect.call_count), (attempts, 1))  # redraws do not touch the stick
            self.assertIsNone(t.mount_boot_backup(fresh=True, clock=clock))
            self.assertGreater(len(self.calls), attempts)  # an explicit request tries again
            self.assertEqual(t.BOOT_PROBE["retry_at"], clock.now + 2 * t.BOOT_RETRY)  # and backs off further

    def test_stall_in_any_step_never_raises(self):
        for step in ("detect", "findmnt", "fstype"):
            with self.subTest(step=step), mock.patch.dict(t.BOOT_PROBE, {"note": "", "retry_at": 0.0, "stalls": 0}):
                detect = mock.patch.object(t, "boot_backup_partition", return_value="/dev/sda2",
                                           side_effect=t.Stalled("no answer from 'lsblk' within 8s") if step == "detect" else None)
                fstype = mock.patch.object(t, "fstype_of", return_value="ext4",
                                           side_effect=t.Stalled("no answer from 'blkid' within 8s") if step == "fstype" else None)
                with detect, fstype, self.answers(stall=("findmnt",) if step == "findmnt" else ()), \
                        mock.patch.object(t.os, "makedirs"):
                    self.assertIsNone(t.mount_boot_backup(clock=FakeClock(5.0)))
                self.assertIn("is not answering", t.BOOT_PROBE["note"])
                self.assertGreater(t.BOOT_PROBE["retry_at"], 5.0)

    def test_stick_vanishing_between_probes_is_reported_not_raised(self):
        gone = t.Refused("Command failed (32): lsblk -J /dev/sda2\nlsblk: /dev/sda2: not a block device")
        with mock.patch.object(t, "boot_backup_partition", return_value="/dev/sda2"), self.answers(), \
                mock.patch.object(t, "fstype_of", side_effect=gone):
            self.assertIsNone(t.mount_boot_backup())
        self.assertIn("probing /dev/sda2 failed: lsblk: /dev/sda2: not a block device", t.BOOT_PROBE["note"])
        self.assertEqual(t.BOOT_PROBE["retry_at"], 0.0)

    def test_recovery_clears_the_note_and_backoff(self):
        clock = FakeClock(10.0)
        with mock.patch.object(t, "boot_backup_partition", return_value="/dev/sda2"), \
                mock.patch.object(t, "fstype_of", return_value="ext4"), mock.patch.object(t.os, "makedirs"), \
                mock.patch.object(t, "dir_writable", return_value=True):
            with self.answers(stall=("mount",)):
                self.assertIsNone(t.mount_boot_backup(clock=clock))
            clock.now += t.BOOT_RETRY
            with self.answers():
                self.assertEqual(t.mount_boot_backup(clock=clock), t.BOOT_BACKUP_MOUNT)
        self.assertEqual(t.BOOT_PROBE, {"note": "", "retry_at": 0.0, "stalls": 0})

    def test_menu_title_tells_a_stalled_stick_from_a_missing_partition(self):
        self.assertIn("Backup target: /mnt/b", t.backup_target_line("/mnt/b"))
        self.assertIn("No boot-disk backup partition", t.backup_target_line(None))
        with mock.patch.dict(t.BOOT_PROBE, {"note": "/dev/sda2 is not answering (no answer from 'mount' within 20s)"}):
            line = t.backup_target_line(None)
        self.assertIn("unavailable: /dev/sda2 is not answering", line)
        self.assertIn("Replug the stick", line)


class MenuBackupTargetTests(TempCase):
    def drive(self, backup_mount):
        captured = {}
        out = io.StringIO()
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(t, "key_devices", return_value=[1]), \
                mock.patch.object(t, "close_keys"), \
                mock.patch.object(t, "mount_boot_backup", return_value=backup_mount), \
                mock.patch.object(t, "poll_key", side_effect=[("line", "3"), ("line", "q")]), \
                mock.patch.object(t, "select_source", return_value="/dev/sda"), \
                mock.patch.object(t, "is_whole_disk", return_value=True), \
                mock.patch.object(t, "browse_file", side_effect=lambda *a, **k: captured.update(k) or "/mnt/x/b.disk"), \
                mock.patch.object(t, "backup", side_effect=lambda a: None), \
                mock.patch.object(t, "pause_done"), \
                contextlib.redirect_stdout(out):
            t.menu()
        return captured, out.getvalue()

    def test_default_start_is_boot_backup_mount(self):
        captured, out = self.drive("/mnt/arm64pe-backup")
        self.assertEqual(captured["start"], "/mnt/arm64pe-backup")
        self.assertIn("Backup target: /mnt/arm64pe-backup", out)

    def test_fallback_start_mnt_without_backup_partition(self):
        captured, out = self.drive(None)
        self.assertEqual(captured["start"], "/mnt")
        self.assertIn("No boot-disk backup partition", out)


class BackToMenuTests(TempCase):
    ENTRIES = [{"name": "/dev/sda", "type": "disk", "size": 1024, "fstype": None,
                "mountpoints": [], "model": "X"}]
    PARTS = [{"name": "/dev/sda1", "type": "part", "size": 1024, "fstype": "ext4",
              "mountpoints": [], "model": None}]

    def test_pick_back_entry_rendered_and_line_b_raises(self):
        out = io.StringIO()
        with mock.patch.object(t, "poll_key", side_effect=[("line", "b")]), \
                contextlib.redirect_stdout(out):
            with self.assertRaises(t.BackToMenu):
                t.pick([("1", "one", 1)], "T", [1], back=True)
        self.assertIn("[back to menu]", out.getvalue())

    def test_pick_back_via_navigation_enter(self):
        with mock.patch.object(t, "poll_key", side_effect=[("key", "down"), ("key", "enter")]), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(t.BackToMenu):
                t.pick([("1", "one", 1)], "T", [1], back=True)

    def test_pick_without_back_has_no_entry(self):
        out = io.StringIO()
        with mock.patch.object(t, "poll_key", side_effect=[("line", "1")]), \
                contextlib.redirect_stdout(out):
            self.assertEqual(t.pick([("1", "one", 1)], "T", [1]), 1)
        self.assertNotIn("[back to menu]", out.getvalue())

    def test_browse_file_back_raises(self):
        with mock.patch.object(t, "poll_key", side_effect=[("line", "b")]), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(t.BackToMenu):
                t.browse_file("T", [1], start=str(self.root))

    def test_pick_device_back_raises(self):
        with mock.patch.object(t, "device_entries", return_value=self.ENTRIES), \
                mock.patch.object(t, "poll_key", side_effect=[("line", "b")]), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(t.BackToMenu):
                t.pick_device("T", [1])

    def test_select_source_keyboard_b_raises(self):
        with mock.patch.object(t, "device_entries", return_value=self.ENTRIES), \
                mock.patch.object(t, "key_devices", return_value=[]), \
                mock.patch.object(t, "close_keys"), \
                mock.patch("builtins.input", side_effect=["b"]), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(t.BackToMenu):
                t.select_source()

    def test_select_source_keys_b_raises(self):
        with mock.patch.object(t, "device_entries", return_value=self.ENTRIES), \
                mock.patch.object(t, "key_devices", return_value=[1]), \
                mock.patch.object(t, "close_keys"), \
                mock.patch.object(t, "poll_key", side_effect=[("line", "b")]), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(t.BackToMenu):
                t.select_source()

    def test_mount_target_keyboard_b_raises(self):
        with mock.patch.object(t, "device_entries", return_value=self.PARTS), \
                mock.patch("builtins.input", side_effect=["b"]), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(t.BackToMenu):
                t.mount_target([])

    def test_mount_target_keys_b_raises(self):
        with mock.patch.object(t, "device_entries", return_value=self.PARTS), \
                mock.patch.object(t, "poll_key", side_effect=[("line", "b")]), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(t.BackToMenu):
                t.mount_target([1])

    def test_menu_back_to_menu_is_clean_no_error_no_pause(self):
        err = io.StringIO()
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(t, "key_devices", return_value=[]), \
                mock.patch.object(t, "close_keys"), \
                mock.patch.object(t, "device_entries", return_value=self.ENTRIES), \
                mock.patch.object(t, "pause_error") as pe, \
                mock.patch("builtins.input", side_effect=["3", "b", "q"]), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            t.menu()
        pe.assert_not_called()
        self.assertNotIn("ERROR", err.getvalue())


class BackupLogTests(TempCase):
    def mount(self):
        d = self.root / "bootbackup"
        d.mkdir()
        return d

    def read_log(self, mount):
        p = mount / t.BACKUP_LOG
        if not p.exists():
            return []
        return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]

    def part_manifest(self, path, **over):
        meta = {"format": t.PARTCLONE_FORMAT, "version": 1, "sha256": "e" * 64,
                "used_bytes": 1234, "device_size": 5678, "sector_size": 512,
                "whole_disk": False, "compression": "zstd"}
        meta.update(over)
        Path(str(path) + t.SIDECAR).write_text(json.dumps(meta))

    def test_ok_partition_appends_entry(self):
        mount = self.mount()
        img = self.root / "x.img.zst"
        self.part_manifest(img)
        args = argparse.Namespace(device="/dev/sda1", file=str(img), gzip=False)
        with mock.patch.object(t, "mount_boot_backup", return_value=str(mount)):
            t.write_backup_log(args, "partition", "ok")
        entries = self.read_log(mount)
        self.assertEqual(len(entries), 1)
        e = entries[0]
        self.assertEqual(e["op"], "backup")
        self.assertEqual(e["kind"], "partition")
        self.assertEqual(e["source"], "/dev/sda1")
        self.assertEqual(e["dest"], str(img))
        self.assertEqual(e["result"], "ok")
        self.assertEqual(e["sha256"], "e" * 64)
        self.assertEqual(e["used_bytes"], 1234)
        self.assertEqual(e["device_size"], 5678)
        self.assertEqual(e["manifest"], str(img) + t.SIDECAR)
        self.assertRegex(e["ts"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_ok_whole_disk_entry(self):
        mount = self.mount()
        bundle = self.root / "b.disk"
        bundle.mkdir()
        (bundle / t.DISK_MANIFEST).write_text(json.dumps(
            {"format": t.DISK_FORMAT, "gpt_sha256": "a" * 64, "disk_bytes": 8192 * 512,
             "partitions": [{"number": 1}, {"number": 2}]}))
        args = argparse.Namespace(device="/dev/sda", file=str(bundle), gzip=False)
        with mock.patch.object(t, "mount_boot_backup", return_value=str(mount)):
            t.write_backup_log(args, "whole-disk", "ok")
        e = self.read_log(mount)[0]
        self.assertEqual(e["kind"], "whole-disk")
        self.assertEqual(e["sha256"], "a" * 64)
        self.assertEqual(e["disk_bytes"], 8192 * 512)
        self.assertEqual(e["partitions"], 2)
        self.assertEqual(e["manifest"], str(bundle / t.DISK_MANIFEST))

    def test_error_entry_records_message_without_manifest(self):
        mount = self.mount()
        args = argparse.Namespace(device="/dev/sda1", file=str(self.root / "missing.img"), gzip=False)
        with mock.patch.object(t, "mount_boot_backup", return_value=str(mount)):
            t.write_backup_log(args, "partition", "error", "boom")
        e = self.read_log(mount)[0]
        self.assertEqual(e["result"], "error")
        self.assertEqual(e["error"], "boom")
        self.assertNotIn("sha256", e)
        self.assertNotIn("manifest", e)

    def test_append_not_overwrite(self):
        mount = self.mount()
        img = self.root / "x.img.zst"
        self.part_manifest(img)
        args = argparse.Namespace(device="/dev/sda1", file=str(img), gzip=False)
        with mock.patch.object(t, "mount_boot_backup", return_value=str(mount)):
            t.write_backup_log(args, "partition", "ok")
            t.write_backup_log(args, "partition", "error", "second")
        entries = self.read_log(mount)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["result"], "ok")
        self.assertEqual(entries[1]["error"], "second")

    def test_unavailable_warns_and_writes_nothing(self):
        out = io.StringIO()
        args = argparse.Namespace(device="/dev/sda1", file=str(self.root / "x.img"), gzip=False)
        with mock.patch.object(t, "mount_boot_backup", return_value=None), \
                contextlib.redirect_stdout(out):
            t.write_backup_log(args, "partition", "ok")
        self.assertIn("Backup log not written", out.getvalue())
        self.assertFalse((self.root / t.BACKUP_LOG).exists())

    def test_backup_ok_logs_once(self):
        mount = self.mount()
        device, _ = self.fake_device(whole=False)
        img = self.root / "x.img.zst"
        args = argparse.Namespace(device="/dev/sda1", file=str(img), gzip=False)

        def fake_pc(dev, a, fstype):
            self.part_manifest(Path(a.file))

        with mock.patch.object(t, "Device", return_value=device), \
                mock.patch.object(t, "fstype_of", return_value="ext4"), \
                mock.patch.object(t, "backup_partclone", side_effect=fake_pc), \
                mock.patch.object(t, "mount_boot_backup", return_value=str(mount)):
            t.backup(args)
        entries = self.read_log(mount)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["result"], "ok")
        self.assertEqual(entries[0]["kind"], "partition")

    def test_backup_error_logs_and_reraises(self):
        mount = self.mount()
        device, _ = self.fake_device(whole=False)
        args = argparse.Namespace(device="/dev/sda1", file=str(self.root / "x.img.zst"), gzip=False)
        with mock.patch.object(t, "Device", return_value=device), \
                mock.patch.object(t, "fstype_of", return_value="ext4"), \
                mock.patch.object(t, "backup_partclone", side_effect=t.Refused("nope")), \
                mock.patch.object(t, "mount_boot_backup", return_value=str(mount)):
            with self.assertRaisesRegex(t.Refused, "nope"):
                t.backup(args)
        e = self.read_log(mount)[0]
        self.assertEqual(e["result"], "error")
        self.assertIn("nope", e["error"])

    def test_backup_log_false_suppresses(self):
        device, _ = self.fake_device(whole=False)
        args = argparse.Namespace(device="/dev/sda1", file=str(self.root / "x.img.zst"), gzip=False)
        with mock.patch.object(t, "Device", return_value=device), \
                mock.patch.object(t, "fstype_of", return_value="ext4"), \
                mock.patch.object(t, "backup_partclone"), \
                mock.patch.object(t, "write_backup_log") as log:
            t.backup(args, log=False)
        log.assert_not_called()

    def test_guard_runs_before_log(self):
        args = argparse.Namespace(device="/dev/sda1", file=str(self.root / "x.img"), gzip=False)
        with mock.patch.object(t, "refuse_same_disk", side_effect=t.Refused("same disk")), \
                mock.patch.object(t, "write_backup_log") as log:
            with self.assertRaisesRegex(t.Refused, "same disk"):
                t.backup(args)
        log.assert_not_called()

    def test_whole_disk_subcalls_pass_log_false(self):
        path = self.root / "b.disk"
        layout = [{"number": 1, "start": 2048, "end": 4095, "device": "/dev/block/8:1", "bytes": 2048 * 512}]
        info = {"disk_bytes": 8192 * 512, "sector_size": 512, "gpt_fingerprint": "fp"}
        args = argparse.Namespace(device="/dev/sda", file=str(path), gzip=False)
        disk = mock.MagicMock(whole_disk=True, size=8192 * 512, sector_size=512, number=(8, 0))

        def fake_gpt(dev, output):
            (path / "gpt.bin").write_bytes(b"gpt")
            (path / ("gpt.bin" + t.SIDECAR)).write_text(json.dumps(
                {"format": t.GPT_FORMAT, "sha256": "c" * 64, "sector_size": 512, "disk_bytes": 8192 * 512}))

        def fake_backup(sub, log=True):
            name = os.path.basename(sub.file)
            (path / name).write_bytes(b"img")
            (path / (name + t.SIDECAR)).write_text(json.dumps(
                {"format": t.PARTCLONE_FORMAT, "sha256": "d" * 64, "sector_size": 512, "device_size": 2048 * 512}))

        with mock.patch.object(t, "Device") as D, \
                mock.patch.object(t, "gpt_state", return_value=mock.MagicMock(fingerprint="fp")), \
                mock.patch.object(t, "Outputs") as O, \
                mock.patch.object(t, "gpt_backup_into", side_effect=fake_gpt), \
                mock.patch.object(t, "fstype_of", return_value="ext4"), \
                mock.patch.object(t, "backup", side_effect=fake_backup) as spy:
            D.return_value.__enter__.return_value = disk
            O.return_value.__enter__.return_value = mock.MagicMock()
            t.backup_disk(args, layout, info)
        self.assertTrue(spy.call_args.kwargs.get("log") is False)


class ShutdownTests(TempCase):
    def test_flush_storage_calls_sync(self):
        with mock.patch.object(t.os, "sync") as sync:
            t.flush_storage()
        sync.assert_called_once_with()

    def test_shutdown_reboot_sequence(self):
        calls = []
        with mock.patch.object(t.os, "sync", side_effect=lambda: calls.append("sync")), \
                mock.patch.object(t.subprocess, "run", side_effect=lambda *a, **k: calls.append(("run", a[0]))) as run, \
                mock.patch.object(t.subprocess, "call", side_effect=lambda *a, **k: calls.append(("call", a[0]))) as call:
            t.shutdown_system("reboot")
        self.assertEqual(calls, ["sync", ("run", ["umount", "-a", "-r"]), "sync", ("call", ["reboot", "-f"])])
        run.assert_called_once_with(["umount", "-a", "-r"], capture_output=True, text=True)
        call.assert_called_once_with(["reboot", "-f"])

    def test_shutdown_poweroff_sequence(self):
        with mock.patch.object(t.os, "sync") as sync, \
                mock.patch.object(t.subprocess, "run") as run, \
                mock.patch.object(t.subprocess, "call", return_value=0) as call:
            t.shutdown_system("poweroff")
        self.assertEqual(sync.call_count, 2)
        run.assert_called_once_with(["umount", "-a", "-r"], capture_output=True, text=True)
        call.assert_called_once_with(["poweroff", "-f"])

    def test_shutdown_invalid_action_raises(self):
        with mock.patch.object(t.os, "sync") as sync, \
                mock.patch.object(t.subprocess, "run") as run, \
                mock.patch.object(t.subprocess, "call") as call:
            with self.assertRaises(ValueError):
                t.shutdown_system("halt")
        sync.assert_not_called()
        run.assert_not_called()
        call.assert_not_called()

    def test_shutdown_umount_failure_still_reboots(self):
        with mock.patch.object(t.os, "sync") as sync, \
                mock.patch.object(t.subprocess, "run", return_value=mock.MagicMock(returncode=1)), \
                mock.patch.object(t.subprocess, "call", return_value=0) as call:
            t.shutdown_system("poweroff")
        self.assertEqual(sync.call_count, 2)
        call.assert_called_once_with(["poweroff", "-f"])


class BackupFlushTests(TempCase):
    def args(self):
        return argparse.Namespace(device="/dev/sda1", file=str(self.root / "x.img.zst"), gzip=False)

    def test_backup_success_flushes_once(self):
        device, _ = self.fake_device(whole=False)
        with mock.patch.object(t, "Device", return_value=device), \
                mock.patch.object(t, "fstype_of", return_value="ext4"), \
                mock.patch.object(t, "backup_partclone"), \
                mock.patch.object(t, "write_backup_log"), \
                mock.patch.object(t.os, "sync") as sync:
            t.backup(self.args())
        sync.assert_called_once_with()

    def test_backup_log_false_does_not_flush(self):
        device, _ = self.fake_device(whole=False)
        with mock.patch.object(t, "Device", return_value=device), \
                mock.patch.object(t, "fstype_of", return_value="ext4"), \
                mock.patch.object(t, "backup_partclone"), \
                mock.patch.object(t, "write_backup_log"), \
                mock.patch.object(t.os, "sync") as sync:
            t.backup(self.args(), log=False)
        sync.assert_not_called()

    def test_backup_error_still_flushes(self):
        device, _ = self.fake_device(whole=False)
        with mock.patch.object(t, "Device", return_value=device), \
                mock.patch.object(t, "fstype_of", return_value="ext4"), \
                mock.patch.object(t, "backup_partclone", side_effect=t.Refused("nope")), \
                mock.patch.object(t, "write_backup_log"), \
                mock.patch.object(t.os, "sync") as sync:
            with self.assertRaisesRegex(t.Refused, "nope"):
                t.backup(self.args())
        sync.assert_called_once_with()


class FakeSys:
    """Minimal sysfs/procfs tree for the diagnostics sampler."""

    def __init__(self, root):
        self.sys = root / "sys"
        self.proc = root / "proc"
        (self.proc / "sys/kernel/random").mkdir(parents=True)
        (self.proc / "sys/kernel/random/boot_id").write_text("boot-id-1\n")
        (self.proc / "sys/kernel/osrelease").write_text("7.2.5-test\n")
        (self.proc / "cmdline").write_text("rdinit=/init arm64pe.diag=1\n")
        (self.proc / "modules").write_text("")
        self.sys.mkdir()

    def write(self, relative, text):
        path = self.sys / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n")

    def usb(self, name, speed, vendor="346d", product="5678", label="U330"):
        self.write(f"bus/usb/devices/{name}/speed", speed)
        self.write(f"bus/usb/devices/{name}/idVendor", vendor)
        self.write(f"bus/usb/devices/{name}/idProduct", product)
        self.write(f"bus/usb/devices/{name}/product", label)

    def typec(self, name, orientation="unknown"):
        self.write(f"class/typec/{name}/orientation", orientation)
        self.write(f"class/typec/{name}/data_role", "[host] device")

    def disk(self, name, sectors, parts=(), removable="1", state="running"):
        self.write(f"block/{name}/size", str(sectors))
        self.write(f"block/{name}/removable", removable)
        self.write(f"block/{name}/device/state", state)
        for part in parts:
            self.write(f"block/{name}/{part}/partition", part[-1])


class FakeClock:
    def __init__(self, now=0.0):
        self.now = now

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class DiagStateTests(TempCase):
    def setUp(self):
        super().setUp()
        self.fake = FakeSys(self.root)

    def state(self):
        return t.hardware_state(str(self.fake.sys), str(self.fake.proc))

    def test_state_covers_usb_typec_block_and_modules_without_interfaces_or_loops(self):
        self.fake.usb("2-1", "5000")
        self.fake.write("bus/usb/devices/2-1:1.0/bInterfaceClass", "08")
        self.fake.typec("port0", "reverse")
        self.fake.disk("sda", 122880000, parts=("sda1", "sda2"))
        self.fake.disk("loop0", 8)
        (self.fake.proc / "modules").write_text("uas 28672 0 - Live 0x0\nusb_storage 81920 1 uas, Live 0x0\n")
        state = self.state()
        self.assertEqual(state["usb 2-1"], "346d:5678 5000M U330")
        self.assertEqual(state["typec port0"], "orientation=reverse data_role=[host] device")
        self.assertEqual(state["block sda"], "sectors=122880000 removable=1 state=running parts=sda1,sda2")
        self.assertEqual(state["module uas"], "loaded")
        self.assertNotIn("usb 2-1:1.0", state)
        self.assertNotIn("block loop0", state)

    def test_changes_report_appeared_gone_and_changed(self):
        self.assertEqual(t.state_changes({"a": "1", "b": "2"}, {"b": "3", "c": "4"}),
                         ["- a (was: 1)", "~ b: 2 -> 3", "+ c: 4"])

    def test_format_kmsg_timestamps_and_drops_continuation_lines(self):
        self.assertEqual(t.format_kmsg("6,812,3456789,-;usb 2-1: USB disconnect\n SUBSYSTEM=usb\n"),
                         "[    3.456789] usb 2-1: USB disconnect")
        self.assertEqual(t.format_kmsg("garbage"), "")

    def test_recorder_timeline_shows_medium_loss_with_uptime(self):
        clock = FakeClock()
        recorder = t.DiagRecorder(str(self.fake.sys), str(self.fake.proc), clock)
        self.fake.disk("sda", 122880000, parts=("sda1", "sda2"))
        clock.now = 2.5
        recorder.sample()
        self.fake.disk("sda", 0)
        shutil.rmtree(self.fake.sys / "block/sda/sda1")
        shutil.rmtree(self.fake.sys / "block/sda/sda2")
        clock.now = 6.25
        recorder.sample()
        self.assertIn("     6.25 ~ block sda: sectors=122880000 removable=1 state=running parts=sda1,sda2 "
                      "-> sectors=0 removable=1 state=running parts=-", recorder.timeline)
        self.assertEqual(recorder.sample(), [])

    def test_drain_kmsg_reads_records_and_counts_overruns(self):
        recorder = t.DiagRecorder(str(self.fake.sys), str(self.fake.proc))
        reads = [b"6,1,1000000,-;first\n", BrokenPipeError(), b"6,9,2000000,-;second\n", BlockingIOError()]

        def fake_read(fd, size):
            item = reads.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        with mock.patch.object(t.os, "read", side_effect=fake_read):
            recorder.drain_kmsg(7)
        self.assertEqual(recorder.kmsg, ["[    1.000000] first", "[    2.000000] second"])
        self.assertEqual(recorder.lost, 1)

    def test_kmsg_cap_counts_dropped_records(self):
        recorder = t.DiagRecorder(str(self.fake.sys), str(self.fake.proc))
        with mock.patch.object(t, "DIAG_MAX_RECORDS", 2):
            for index in range(5):
                recorder.add_kmsg(str(index))
        self.assertEqual((recorder.kmsg, recorder.dropped), (["0", "1"], 3))


class DiagPersistTests(TempCase):
    def setUp(self):
        super().setUp()
        self.fake = FakeSys(self.root)
        self.mount = self.root / "backup"
        self.mount.mkdir()
        self.recorder = t.DiagRecorder(str(self.fake.sys), str(self.fake.proc), FakeClock())
        self.recorder.add_kmsg("[    1.000000] hello")
        self.fake.typec("port0")
        self.recorder.sample()

    def test_persist_numbers_boots_and_rewrites_the_same_file(self):
        (self.mount / t.DIAG_DIR).mkdir()
        (self.mount / t.DIAG_DIR / "boot-0007.txt").write_text("older boot")
        with mock.patch.object(t, "mount_boot_backup", return_value=str(self.mount)):
            first = self.recorder.persist()
            self.assertFalse(self.recorder.dirty)
            self.recorder.add_kmsg("[    2.000000] again")
            second = self.recorder.persist()
        self.assertEqual(first, str(self.mount / t.DIAG_DIR / "boot-0008.txt"))
        self.assertEqual(second, first)
        text = Path(first).read_text()
        self.assertIn("cmdline: rdinit=/init arm64pe.diag=1", text)
        self.assertIn("+ typec port0: orientation=unknown", text)
        self.assertTrue(text.endswith("[    1.000000] hello\n[    2.000000] again\n"))
        self.assertEqual(sorted(os.listdir(self.mount / t.DIAG_DIR)), ["boot-0007.txt", "boot-0008.txt"])

    def test_save_without_backup_partition_keeps_evidence_in_ram(self):
        status = self.recorder.save()
        self.assertIn("NOT SAVED", status)
        self.assertTrue(self.recorder.dirty)
        self.assertIn("typec port0", Path(t.DIAG_RUN, "summary.txt").read_text())
        self.assertEqual(Path(t.DIAG_RUN, "status").read_text().strip(), status)

    def test_summary_ends_with_recent_usb_and_storage_messages_and_exists_before_persisting(self):
        for index in range(40):
            self.recorder.add_kmsg(f"[   {index}.000000] usb 2-1: reset SuperSpeed USB device number {index}")
        self.recorder.add_kmsg("[   50.000000] wlan0: link becomes ready")
        self.recorder.add_kmsg("[   51.000000] sd 0:0:0:0: [sda] tag#0 timing out command, waited 180s")
        seen = {}

        def persist():
            seen["summary"] = Path(t.DIAG_RUN, "summary.txt").read_text()
            raise t.Stalled("no answer from 'mount' within 20s")

        with mock.patch.object(self.recorder, "persist", side_effect=persist):
            status = self.recorder.save()
        self.assertIn("NOT SAVED: no answer from 'mount'", status)
        lines = seen["summary"].splitlines()
        self.assertEqual(lines[-31], "== LAST 30 USB/STORAGE KERNEL MESSAGES ==")
        self.assertIn("timing out command", lines[-1])
        self.assertIn("device number 11", lines[-30])
        self.assertNotIn("wlan0", seen["summary"])

    def test_save_names_the_stall_when_the_stick_does_not_answer(self):
        with mock.patch.dict(t.BOOT_PROBE, {"note": "/dev/sda2 is not answering (no answer from 'mount' within 20s)"}):
            status = self.recorder.save()
        self.assertIn("NOT SAVED: /dev/sda2 is not answering", status)

    def test_save_reports_write_failure_instead_of_raising(self):
        with mock.patch.object(t, "mount_boot_backup", return_value=str(self.mount)), \
                mock.patch.object(t.os, "fsync", side_effect=OSError(5, "Input/output error")):
            status = self.recorder.save()
        self.assertIn("NOT SAVED", status)
        self.assertIn("Input/output error", status)

    def test_summary_omits_module_noise(self):
        (self.fake.proc / "modules").write_text("uas 1 0 - Live 0x0\n")
        self.recorder.sample()
        self.assertFalse(any("module uas" in line for line in self.recorder.summary()))
        self.assertIn("== MODULE LOAD ORDER ==", self.recorder.report())
        self.assertIn("+ module uas: loaded", self.recorder.report())


class DiagCommandTests(TempCase):
    def test_request_without_recorder_returns_none_and_shutdown_still_works(self):
        self.assertIsNone(t.diag_request(t.signal.SIGTERM))
        with mock.patch.object(t.subprocess, "run"), mock.patch.object(t.subprocess, "call") as call:
            t.shutdown_system("reboot")
        call.assert_called_once_with(["reboot", "-f"])

    def test_shutdown_asks_recorder_for_final_save_before_unmount(self):
        calls = []
        with mock.patch.object(t, "diag_request", side_effect=lambda sig: calls.append(("diag", sig))), \
                mock.patch.object(t.subprocess, "run", side_effect=lambda *a, **k: calls.append("umount")), \
                mock.patch.object(t.subprocess, "call"):
            t.shutdown_system("poweroff")
        self.assertEqual(calls, [("diag", t.signal.SIGTERM), "umount"])

    def test_request_signals_live_recorder_and_returns_new_status(self):
        os.makedirs(t.DIAG_RUN)
        Path(t.DIAG_RUN, "pid").write_text(str(os.getpid()))
        Path(t.DIAG_RUN, "status").write_text("1.00 old\n")

        def fake_kill(pid, sig):
            if sig:
                Path(t.DIAG_RUN, "status").write_text("2.00 saved /mnt/x/boot-0001.txt\n")

        with mock.patch.object(t.os, "kill", side_effect=fake_kill) as kill:
            status = t.diag_request(t.signal.SIGUSR1)
        self.assertEqual(status, "2.00 saved /mnt/x/boot-0001.txt")
        kill.assert_called_with(os.getpid(), t.signal.SIGUSR1)

    def test_diag_without_recorder_takes_one_snapshot(self):
        out = io.StringIO()
        dmesg = types.SimpleNamespace(stdout="[    0.000000] Booting Linux\n")
        with mock.patch.object(t.subprocess, "run", return_value=dmesg), \
                mock.patch.object(t, "hardware_state", return_value={"usb 2-1": "346d:5678 5000M U330"}), \
                contextlib.redirect_stdout(out):
            t.diag(argparse.Namespace(daemon=False))
        self.assertIn("usb 2-1: 346d:5678 5000M U330", out.getvalue())
        self.assertIn("Recorder:", out.getvalue())
        self.assertIn("NOT SAVED", out.getvalue())

    def test_menu_d_runs_diagnostics_then_pauses(self):
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch("builtins.input", side_effect=["d", "q"]), \
                mock.patch.object(t, "diag") as diag, \
                mock.patch.object(t, "pause_done") as pause:
            t.menu()
        diag.assert_called_once_with(None)
        pause.assert_called_once()

    def test_menu_title_follows_late_boot_disk(self):
        out = io.StringIO()
        with mock.patch.object(t.sys.stdin, "isatty", return_value=True), \
                mock.patch("builtins.input", side_effect=["x", "q"]), \
                mock.patch.object(t, "mount_boot_backup", side_effect=[None, "/mnt/arm64pe-backup"]), \
                contextlib.redirect_stdout(out):
            t.menu()
        text = out.getvalue()
        self.assertLess(text.index("No boot-disk backup partition"), text.index("Backup target: /mnt/arm64pe-backup"))


if __name__ == "__main__":
    unittest.main()
