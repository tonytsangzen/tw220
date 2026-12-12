#!/usr/bin/python3
"""ARM64PE's deliberately conservative, Linux-only disk rescue console."""

import argparse
import contextlib
import dataclasses
import fcntl
import glob
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shlex
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time
import zlib

CHUNK = 1024 * 1024
SIDECAR = ".manifest.json"
RAW_FORMAT = "arm64pe-raw-image"
GPT_FORMAT = "arm64pe-gpt-backup"
PARTCLONE_FORMAT = "arm64pe-partclone-image"
DISK_FORMAT = "arm64pe-disk-image"
DISK_MANIFEST = "disk.manifest.json"
MAX_GPT = 16 * CHUNK
BLKRRPART = 0x125F
BLKFLSBUF = 0x1261
BLOCK_FS = {"ext2", "ext3", "ext4", "vfat", "msdos", "exfat", "xfs",
            "ntfs", "ntfs3", "f2fs", "iso9660", "udf"}
MEMORY_FS = {"tmpfs", "ramfs", "rootfs"}
PARTCLONE_FS = {"ext2": "partclone.ext4", "ext3": "partclone.ext4", "ext4": "partclone.ext4",
                "vfat": "partclone.fat32", "msdos": "partclone.fat32", "exfat": "partclone.exfat",
                "ntfs": "partclone.ntfs", "ntfs3": "partclone.ntfs",
                "xfs": "partclone.xfs", "f2fs": "partclone.f2fs"}
PARTCLONE_HEADER = 110
ZSTD_FRAME_OVERHEAD = CHUNK
EV_KEY = 1
KEY_VOLUMEUP = 115
KEY_VOLUMEDOWN = 114
KEY_POWER = 116
INPUT_EVENT = struct.Struct("llHHi")
KEY_ACTIONS = {KEY_VOLUMEUP: "up", KEY_VOLUMEDOWN: "down", KEY_POWER: "enter"}
KEY_UP = 103
KEY_DOWN = 108
KEY_ENTER = 28
KEY_KPENTER = 96
KEY_BACKSPACE = 14
KEY_A = 30
KEY_1 = 2
# Navigation via evdev: volume keys, power, and keyboard arrow keys all move/select.
NAV_ACTIONS = {KEY_VOLUMEUP: "up", KEY_VOLUMEDOWN: "down", KEY_POWER: "enter",
               KEY_UP: "up", KEY_DOWN: "down"}
SUBMIT_KEYS = {KEY_ENTER, KEY_KPENTER}
# evdev keycode -> character, for typing menu choices and paths through evdev when
# the keyboard does not feed the console tty. Lowercase only; shift is not tracked.
KEY_CHARS = {
    2: "1", 3: "2", 4: "3", 5: "4", 6: "5", 7: "6", 8: "7", 9: "8", 10: "9", 11: "0",
    16: "q", 17: "w", 18: "e", 19: "r", 20: "t", 21: "y", 22: "u", 23: "i", 24: "o", 25: "p",
    30: "a", 31: "s", 32: "d", 33: "f", 34: "g", 35: "h", 36: "j", 37: "k", 38: "l",
    44: "z", 45: "x", 46: "c", 47: "v", 48: "b", 49: "n", 50: "m",
    57: " ", 12: "-", 13: "=", 51: ",", 52: ".", 53: "/",
}


def eviocgbit(ev, size):
    # _IOC(_IOC_READ, 'E', 0x20 + ev, size) — asm-generic ioctl encoding (arm64).
    return (2 << 30) | (size << 16) | (ord("E") << 8) | (0x20 + ev)


def has_navigation_keys(fd):
    # Only watch devices that can actually emit volume/power keys. A touchscreen
    # (EV_ABS, no these keys) floods non-key events and would spin the menu.
    try:
        types = bytearray(8)
        fcntl.ioctl(fd, eviocgbit(0, len(types)), types)
        if not (types[0] & (1 << EV_KEY)):
            return False
        keys = bytearray(256)
        fcntl.ioctl(fd, eviocgbit(EV_KEY, len(keys)), keys)
    except OSError:
        return False
    return any(keys[code // 8] & (1 << (code % 8)) for code in KEY_ACTIONS)


class Refused(Exception):
    pass


class Stalled(Refused):
    """A disk did not answer a probe in time."""


class BackToMenu(Exception):
    pass


_BACK = object()


def require(condition, message):
    if not condition:
        raise Refused(message)


def devnum(number):
    return os.major(number), os.minor(number)


def parse_dev(text):
    a, b = text.strip().split(":")
    return int(a), int(b)


def unescape(text):
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), text)


def read_text(path):
    return Path(path).read_text(encoding="utf-8").strip()


PROBE_TIMEOUT = 8.0
MOUNT_TIMEOUT = 20.0


def bounded(argv, timeout=PROBE_TIMEOUT, stderr=subprocess.PIPE):
    # A stalled disk can block a probe for minutes and ignore SIGKILL while it sits in
    # uninterruptible I/O. Give up after the timeout and leave the child behind.
    child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=stderr,
                             text=True, env={**os.environ, "LC_ALL": "C"})
    try:
        output, errors = child.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        child.kill()
        for pipe in (child.stdout, child.stderr):
            if pipe is not None:
                pipe.close()
        raise Stalled(f"no answer from '{shlex.join(argv)}' within {timeout:.0f}s") from None
    return subprocess.CompletedProcess(argv, child.returncode, output, errors)


def run(argv, fds=(), timeout=None):
    if timeout is None:
        result = subprocess.run(argv, pass_fds=tuple(fds), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, env={**os.environ, "LC_ALL": "C"}, check=False)
    else:
        result = bounded(argv, timeout, subprocess.STDOUT)
    if result.returncode:
        raise Refused(f"Command failed ({result.returncode}): {shlex.join(argv)}\n{result.stdout}")
    return result.stdout


@dataclasses.dataclass(frozen=True)
class Node:
    number: tuple
    path: str
    parent: object
    holders: frozenset
    slaves: frozenset
    sectors: int
    start: int
    sector_size: int
    readonly: bool
    virtual: bool
    zoned: str = "none"
    diskseq: str = ""


@dataclasses.dataclass(frozen=True)
class Mount:
    number: tuple
    point: str
    fs: str


def read_mounts(proc="/proc"):
    mounts = []
    for line in Path(proc, "self/mountinfo").read_text().splitlines():
        left, right = line.split(" - ", 1)
        fields, details = left.split(), right.split()
        require(len(fields) >= 6 and len(details) >= 3, "Malformed mountinfo; refusing.")
        mounts.append(Mount(parse_dev(fields[2]), unescape(fields[4]), details[0]))
    require(mounts, "No mount information; refusing.")
    return mounts


class Topology:
    def __init__(self, sys_class="/sys/class/block", proc="/proc"):
        self.proc = proc
        self.nodes = {}
        for entry in Path(sys_class).iterdir():
            # sysfs is dynamic: a partition can vanish mid-scan (post-BLKRRPART
            # settling). Skip transient entries; the target device is still
            # required present below and rechecked before any write.
            try:
                path = entry.resolve(strict=True)
                number = parse_dev(read_text(path / "dev"))
                partition = (path / "partition").exists()
                parent = parse_dev(read_text(path.parent / "dev")) if partition else None
                queue = path.parent / "queue" if partition else path / "queue"
                holders = frozenset(parse_dev(read_text(p / "dev")) for p in (path / "holders").iterdir())
                slave_dir = path / "slaves"
                slaves = frozenset(parse_dev(read_text(p / "dev")) for p in slave_dir.iterdir()) if slave_dir.is_dir() else frozenset()
                require(partition or slave_dir.is_dir(), f"Missing disk dependency information: {path}")
                self.nodes[number] = Node(
                    number, str(path), parent, holders, slaves,
                    int(read_text(path / "size")), int(read_text(path / "start")) if partition else 0,
                    int(read_text(queue / "logical_block_size")), read_text(path / "ro") != "0",
                    "/devices/virtual/" in str(path),
                    read_text(queue / "zoned") if (queue / "zoned").exists() else "none",
                    read_text(path / "diskseq") if (path / "diskseq").exists() else "")
            except FileNotFoundError:
                continue
        self.mounts = read_mounts(proc)

    def ancestors(self, number):
        result = set()
        while number is not None:
            require(number in self.nodes and number not in result, "Unknown/cyclic block ancestry.")
            result.add(number)
            number = self.nodes[number].parent
        return result

    def descendants(self, number):
        result = {number}
        while True:
            more = {n.number for n in self.nodes.values() if n.parent in result}
            if more <= result:
                return result
            result |= more

    def related(self, number):
        return self.ancestors(number) | self.descendants(number)

    def holder_tree(self, numbers):
        found, pending = set(), list(numbers)
        while pending:
            number = pending.pop()
            require(number in self.nodes, "Unresolved sysfs holder; refusing.")
            for holder in self.nodes[number].holders:
                require(holder in self.nodes, "Unresolved sysfs holder; refusing.")
                if holder not in found:
                    found.add(holder)
                    pending.append(holder)
        return found

    def guard(self, number, writing=False):
        related = self.related(number)
        for item in related:
            node = self.nodes[item]
            require(not node.virtual and not node.slaves and node.zoned == "none",
                    f"Unsupported stacked/virtual/zoned block device: {node.path}")
            require(not (writing and node.readonly), f"Read-only device: {node.path}")
        holders = self.holder_tree(related)
        require(not holders, f"Device has active sysfs holders: {sorted(holders)}")
        busy = [m.point for m in self.mounts if m.number in related]
        require(not busy, f"Device or overlapping disk/partition is mounted: {busy}")
        lines = Path(self.proc, "swaps").read_text().splitlines()
        require(lines and lines[0].startswith("Filename"), "Cannot parse /proc/swaps.")
        for line in lines[1:]:
            fields = line.split()
            require(len(fields) >= 5, "Cannot parse /proc/swaps entry.")
            name = unescape(fields[0])
            info = os.stat(name)
            swapdev = devnum(info.st_rdev if stat.S_ISBLK(info.st_mode) else info.st_dev)
            if stat.S_ISBLK(info.st_mode):
                require(swapdev in self.nodes, "Cannot resolve active swap device.")
            if swapdev in related:
                raise Refused(f"Device overlaps active swap: {name}")

    def fingerprint(self, number):
        return tuple(sorted((n, self.nodes[n]) for n in self.related(number)))

    def storage(self, info, target):
        number = devnum(info.st_dev)
        mounts = [m for m in self.mounts if m.number == number]
        require(mounts, "Cannot identify file storage in mountinfo; refusing.")
        filesystems = {m.fs for m in mounts}
        if filesystems <= MEMORY_FS:
            return
        require(filesystems <= BLOCK_FS and number in self.nodes,
                "Cannot prove file backing storage (overlay, btrfs, network and unknown filesystems are refused).")
        backing = self.ancestors(number)
        for item in backing:
            node = self.nodes[item]
            require(not node.virtual and not node.slaves,
                    "Image/backup storage on virtual or stacked devices is not supported.")
        require(not (backing & self.related(target)),
                "Image/backup storage overlaps the selected disk (including sibling partitions).")


def flock_exclusive(fd, timeout=2.0):
    # LOCK_NB keeps fail-fast for a persistently held disk; the bounded retry only
    # tolerates a transient kernel release lag (e.g. loop/udev settling after close).
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


class Device:
    def __init__(self, path, writing=False):
        self.original = os.path.abspath(path)
        self.path = str(Path(path).resolve(strict=True))
        self.info = os.stat(self.path, follow_symlinks=False)
        require(stat.S_ISBLK(self.info.st_mode), "A real block device is required; regular files are not targets.")
        self.number = devnum(self.info.st_rdev)
        self.writing = writing
        self.topology = Topology()
        require(self.number in self.topology.nodes, "Device is absent from sysfs.")
        self.node = self.topology.nodes[self.number]
        self.size = self.node.sectors * 512
        self.sector_size = self.node.sector_size
        self.whole_disk = self.node.parent is None
        require(self.size > 0 and 512 <= self.sector_size <= 65536 and
                self.sector_size & (self.sector_size - 1) == 0 and self.size % self.sector_size == 0,
                "Invalid device geometry.")
        self.signature = self.topology.fingerprint(self.number)
        self.fd = None

    def recheck(self):
        require(str(Path(self.original).resolve(strict=True)) == self.path, "Device symlink changed.")
        info = os.stat(self.path, follow_symlinks=False)
        require((info.st_dev, info.st_ino, info.st_rdev, info.st_mode) ==
                (self.info.st_dev, self.info.st_ino, self.info.st_rdev, self.info.st_mode),
                "Device path changed.")
        topology = Topology()
        require(topology.fingerprint(self.number) == self.signature, "Device topology/geometry changed.")
        topology.guard(self.number, self.writing)
        self.topology = topology
        if self.fd is not None:
            opened = os.fstat(self.fd)
            require(opened.st_rdev == self.info.st_rdev and stat.S_ISBLK(opened.st_mode),
                    "Opened block device changed.")

    def __enter__(self):
        require(os.geteuid() == 0, "Disk operations require root (including flush and partition-table ioctls).")
        self.recheck()
        flags = (os.O_RDWR if self.writing else os.O_RDONLY) | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
        self.fd = os.open(self.path, flags)
        try:
            flock_exclusive(self.fd)
            self.recheck()
        except BaseException:
            os.close(self.fd)
            self.fd = None
            raise
        return self

    def handoff_format_lock(self):
        self.recheck()
        pinned = os.open(self.fdpath, os.O_RDONLY | os.O_CLOEXEC)
        try:
            opened = os.fstat(pinned)
            require(opened.st_rdev == self.info.st_rdev and stat.S_ISBLK(opened.st_mode),
                    "Formatter device pin changed.")
        except BaseException:
            os.close(pinned)
            raise
        previous, self.fd = self.fd, pinned
        # mkfs owns O_EXCL during its writes; an independent fd keeps our device reference pinned.
        os.close(previous)
        flock_exclusive(self.fd)
        self.recheck()

    def __exit__(self, *exc):
        os.close(self.fd)
        self.fd = None

    @property
    def fdpath(self):
        return f"/proc/self/fd/{self.fd}"


def confirm(action, device, supplied=None):
    expected = f"{action} {device.path}"
    print(f"Required confirmation: {expected}", flush=True)
    if supplied is None:
        require(sys.stdin.isatty(), "Interactive terminal required; alternatively pass --confirm with the exact string.")
        keys = key_devices()
        try:
            if keys:
                def on_line(text):
                    if text == expected:
                        return True
                    if text.lower() in ("q", ""):
                        return False
                    print("Type the exact confirmation, or use volume keys + power.")
                    return None
                items = [("cancel", "CANCEL — do not write anything", False),
                         ("confirm", f"CONFIRM  {expected}", True)]
                approved = pick(items, f"Confirm write: {expected}", keys,
                                cancel=False, default=0, on_line=on_line)
                if not approved:
                    raise Refused("Cancelled; no device writes performed.")
            else:
                try:
                    supplied = input("Type the exact confirmation (anything else cancels): ")
                except (EOFError, KeyboardInterrupt):
                    raise Refused("Cancelled; no device writes performed.") from None
                require(supplied == expected, "Cancelled: confirmation did not match; no device writes performed.")
        finally:
            close_keys(keys)
    else:
        require(supplied == expected, "Cancelled: confirmation did not match; no device writes performed.")
    device.recheck()


def identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


class InputFile:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.fd = None

    def __enter__(self):
        self.fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        try:
            info = os.fstat(self.fd)
            require(stat.S_ISREG(info.st_mode), "Image and manifest must be regular, non-symlink files.")
            fcntl.flock(self.fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            self.saved = identity(info)
            self.check()
        except BaseException:
            os.close(self.fd)
            raise
        return self

    def check(self):
        require(identity(os.fstat(self.fd)) == self.saved and
                identity(os.stat(self.path, follow_symlinks=False)) == self.saved and
                stat.S_ISREG(os.stat(self.path, follow_symlinks=False).st_mode),
                f"Input changed: {self.path}")

    def __exit__(self, *exc):
        os.close(self.fd)


class Outputs:
    """Pin the parent directory and own only exclusive-created output inodes."""
    def __init__(self, path, device, needed):
        absolute = Path(os.path.abspath(path))
        self.parent = absolute.parent.resolve(strict=True)
        self.name = absolute.name
        require(self.name not in ("", ".", ".."), "Invalid output filename.")
        self.device, self.needed = device, needed
        self.created = []
        self.committed = False
        self.dirfd = None

    def __enter__(self):
        self.dirfd = os.open(str(self.parent), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            self.check()
        except BaseException:
            os.close(self.dirfd)
            raise
        return self

    def check(self):
        opened, current = os.fstat(self.dirfd), os.stat(self.parent, follow_symlinks=False)
        require((opened.st_dev, opened.st_ino) == (current.st_dev, current.st_ino), "Output directory changed.")
        self.device.topology.storage(opened, self.device.number)
        for name in (self.name, self.name + SIDECAR):
            try:
                os.stat(name, dir_fd=self.dirfd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise Refused(f"Refusing to overwrite existing output: {self.parent / name}")
        space = os.fstatvfs(self.dirfd)
        require(space.f_bavail * space.f_frsize >= self.needed,
                f"Insufficient output storage; need at least {self.needed} available bytes.")

    def create(self, suffix=""):
        name = self.name + suffix
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                     0o600, dir_fd=self.dirfd)
        self.created.append((name, fd, os.fstat(fd).st_ino))
        return fd

    def finish(self, metadata):
        fd = self.create(SIDECAR)
        write_all(fd, (json.dumps(metadata, indent=2, sort_keys=True) + "\n").encode())
        for name, output, inode in self.created:
            current = os.stat(name, dir_fd=self.dirfd, follow_symlinks=False)
            require(current.st_ino == inode and stat.S_ISREG(current.st_mode), "Output path changed.")
            os.fsync(output)
        os.fsync(self.dirfd)
        self.committed = True

    def __exit__(self, *exc):
        for name, fd, inode in self.created:
            os.close(fd)
            if not self.committed:
                try:
                    current = os.stat(name, dir_fd=self.dirfd, follow_symlinks=False)
                    if current.st_ino == inode and stat.S_ISREG(current.st_mode):
                        os.unlink(name, dir_fd=self.dirfd)
                except FileNotFoundError:
                    pass
        if not self.committed:
            os.fsync(self.dirfd)
        os.close(self.dirfd)


class DiskBundleOut:
    """Exclusive-create a directory bundle; remove it entirely unless committed."""
    def __init__(self, path):
        absolute = Path(os.path.abspath(path))
        self.parent = absolute.parent.resolve(strict=True)
        self.name = absolute.name
        require(self.name not in ("", ".", ".."), "Invalid bundle directory name.")
        self.path = str(absolute)
        self.committed = False
        self.parentfd = None
        self.dirfd = None
        self.inode = None

    def __enter__(self):
        self.parentfd = os.open(str(self.parent), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            opened, current = os.fstat(self.parentfd), os.stat(self.parent, follow_symlinks=False)
            require((opened.st_dev, opened.st_ino) == (current.st_dev, current.st_ino), "Output directory changed.")
            try:
                os.mkdir(self.name, 0o700, dir_fd=self.parentfd)
            except FileExistsError:
                raise Refused(f"Refusing to overwrite existing output: {self.parent / self.name}") from None
            self.dirfd = os.open(self.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                                 dir_fd=self.parentfd)
            self.inode = os.fstat(self.dirfd).st_ino
        except BaseException:
            os.close(self.parentfd)
            self.parentfd = None
            raise
        return self

    def component(self, name):
        require(name == os.path.basename(name), "Unsafe component name.")
        return os.path.join(self.path, name)

    def finish(self, metadata):
        fd = os.open(DISK_MANIFEST, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                     0o600, dir_fd=self.dirfd)
        try:
            write_all(fd, (json.dumps(metadata, indent=2, sort_keys=True) + "\n").encode())
            os.fsync(fd)
        finally:
            os.close(fd)
        os.fsync(self.dirfd)
        self.committed = True

    def __exit__(self, *exc):
        if self.dirfd is not None:
            os.close(self.dirfd)
        if not self.committed and self.parentfd is not None:
            try:
                current = os.stat(self.name, dir_fd=self.parentfd, follow_symlinks=False)
                if stat.S_ISDIR(current.st_mode) and current.st_ino == self.inode:
                    shutil.rmtree(self.path, ignore_errors=True)
            except FileNotFoundError:
                pass
        if self.parentfd is not None:
            os.fsync(self.parentfd)
            os.close(self.parentfd)


def write_all(fd, data):
    view = memoryview(data)
    while view:
        count = os.write(fd, view)
        require(count > 0, "Short write.")
        view = view[count:]


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"Duplicate manifest field: {key}")
        result[key] = value
    return result


def load_manifest(fd, expected_format):
    size = os.fstat(fd).st_size
    require(0 < size <= 65536, "Invalid manifest size.")
    data = json.loads(os.pread(fd, size, 0), object_pairs_hook=unique_object)
    require(isinstance(data, dict), "Manifest must be a JSON object.")
    require(data.get("format") == expected_format and type(data.get("version")) is int and data["version"] == 1,
            "Unsupported manifest format/version.")
    require(type(data.get("sector_size")) is int and data["sector_size"] > 0, "Invalid manifest sector_size.")
    sector = data["sector_size"]
    require(512 <= sector <= 65536 and sector & (sector - 1) == 0, "Invalid sector size.")
    require(isinstance(data.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", data["sha256"]),
            "Invalid SHA256 in manifest.")
    if expected_format == RAW_FORMAT:
        require(type(data.get("bytes")) is int and data["bytes"] > 0, "Invalid manifest bytes.")
        require(type(data.get("whole_disk")) is bool, "Manifest whole_disk must be boolean.")
        require(data.get("compression") in ("none", "gzip"), "Unsupported image compression.")
        require(data["bytes"] % sector == 0, "Image length is not sector-aligned.")
    elif expected_format == PARTCLONE_FORMAT:
        for field in ("device_size", "used_bytes", "block_size"):
            require(type(data.get(field)) is int and data[field] > 0, f"Invalid manifest {field}.")
        require(type(data.get("whole_disk")) is bool, "Manifest whole_disk must be boolean.")
        require(data.get("compression") == "zstd", "partclone image must be zstd-compressed.")
        require(isinstance(data.get("fs"), str) and data["fs"], "Invalid partclone filesystem label.")
        require(data["block_size"] % sector == 0, "partclone block size is not sector-aligned.")
        require(data["device_size"] % sector == 0, "partclone device size is not sector-aligned.")
        require(data["used_bytes"] <= data["device_size"], "partclone used bytes exceed device size.")
        require(data["used_bytes"] % data["block_size"] == 0, "partclone used bytes are not block-aligned.")
    else:
        require(type(data.get("bytes")) is int and data["bytes"] > 0, "Invalid manifest bytes.")
        require(type(data.get("disk_bytes")) is int and data["disk_bytes"] > 0 and
                data["disk_bytes"] % sector == 0, "Invalid GPT disk size.")
        require(data["bytes"] <= MAX_GPT, "GPT backup is too large.")
    return data


def load_disk_manifest(fd):
    size = os.fstat(fd).st_size
    require(0 < size <= 65536, "Invalid disk manifest size.")
    data = json.loads(os.pread(fd, size, 0), object_pairs_hook=unique_object)
    require(isinstance(data, dict), "Disk manifest must be a JSON object.")
    require(data.get("format") == DISK_FORMAT and type(data.get("version")) is int and data["version"] == 1,
            "Unsupported disk manifest format/version.")
    sector = data.get("sector_size")
    require(type(sector) is int and sector == 512, "Disk bundle requires 512-byte logical sectors.")
    require(type(data.get("disk_bytes")) is int and data["disk_bytes"] > 0 and data["disk_bytes"] % sector == 0,
            "Invalid disk size in disk manifest.")
    require(isinstance(data.get("gpt_image"), str) and data["gpt_image"], "Invalid GPT image name.")
    require(isinstance(data.get("gpt_sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", data["gpt_sha256"]),
            "Invalid GPT SHA256 in disk manifest.")
    parts = data.get("partitions")
    require(isinstance(parts, list), "Disk manifest partitions must be a list.")
    seen, names = set(), {data["gpt_image"], DISK_MANIFEST}
    for part in parts:
        require(isinstance(part, dict), "Invalid partition entry in disk manifest.")
        number = part.get("number")
        require(type(number) is int and number > 0 and number not in seen, "Invalid/duplicate partition number.")
        seen.add(number)
        require(type(part.get("start")) is int and type(part.get("end")) is int and
                0 < part["start"] <= part["end"], "Invalid partition LBA range.")
        require(type(part.get("bytes")) is int and part["bytes"] > 0 and part["bytes"] % sector == 0,
                "Invalid partition bytes.")
        require((part["end"] - part["start"] + 1) * sector == part["bytes"],
                "Partition LBA range disagrees with byte size.")
        image = part.get("image")
        require(isinstance(image, str) and image and image not in names, "Invalid/duplicate partition image name.")
        names.add(image)
        require(part.get("format") in (PARTCLONE_FORMAT, RAW_FORMAT), "Unsupported partition image format.")
        require(isinstance(part.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", part["sha256"]),
                "Invalid partition SHA256.")
    for name in names:
        require(name == os.path.basename(name) and name not in ("", ".", ".."),
                "Unsafe component name in disk manifest.")
    return data


class DiskBundle:
    """Read a whole-disk directory bundle and its validated top-level manifest."""
    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.stack = contextlib.ExitStack()
        self.dirfd = None

    def __enter__(self):
        info = os.stat(self.path, follow_symlinks=False)
        require(stat.S_ISDIR(info.st_mode), "Disk bundle must be a real directory, not a symlink.")
        self.dirfd = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        self.stack.callback(os.close, self.dirfd)
        mfd = os.open(DISK_MANIFEST, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=self.dirfd)
        self.stack.callback(os.close, mfd)
        require(stat.S_ISREG(os.fstat(mfd).st_mode), "Disk manifest must be a regular file.")
        self.metadata = load_disk_manifest(mfd)
        return self

    def __exit__(self, *exc):
        self.stack.close()

    def component(self, name):
        require(name == os.path.basename(name), "Unsafe component name.")
        return os.path.join(self.path, name)


class Bundle:
    def __init__(self, path, kind=None):
        self.path, self.kind = path, kind
        self.stack = contextlib.ExitStack()

    def __enter__(self):
        try:
            self.image = self.stack.enter_context(InputFile(self.path))
            self.manifest = self.stack.enter_context(InputFile(self.path + SIDECAR))
            if self.kind is None:
                size = os.fstat(self.manifest.fd).st_size
                require(0 < size <= 65536, "Invalid manifest size.")
                peek = json.loads(os.pread(self.manifest.fd, size, 0), object_pairs_hook=unique_object)
                require(isinstance(peek, dict), "Manifest must be a JSON object.")
                self.kind = peek.get("format")
            self.metadata = load_manifest(self.manifest.fd, self.kind)
            return self
        except BaseException:
            self.stack.close()
            raise

    def __exit__(self, *exc):
        self.stack.close()

    def check(self, device=None):
        self.image.check()
        self.manifest.check()
        if device:
            device.topology.storage(os.fstat(self.image.fd), device.number)
            device.topology.storage(os.fstat(self.manifest.fd), device.number)

    def chunks(self):
        self.check()
        os.lseek(self.image.fd, 0, os.SEEK_SET)
        with os.fdopen(os.dup(self.image.fd), "rb") as raw:
            with contextlib.ExitStack() as stack:
                stream = stack.enter_context(gzip.GzipFile(fileobj=raw, mode="rb")) if self.metadata.get("compression") == "gzip" else raw
                total = 0
                while True:
                    try:
                        data = stream.read(min(CHUNK, self.metadata["bytes"] - total + 1))
                    except (EOFError, gzip.BadGzipFile, zlib.error) as exc:
                        raise Refused(f"Invalid or truncated compressed image: {exc}") from exc
                    if not data:
                        break
                    total += len(data)
                    require(total <= self.metadata["bytes"], "Image exceeds manifest length.")
                    yield data
                require(total == self.metadata["bytes"], "Truncated image: length differs from manifest.")
        self.check()

    def verify(self):
        digest = hashlib.sha256()
        for data in self.chunks():
            digest.update(data)
        require(digest.hexdigest() == self.metadata["sha256"], "Image SHA256 does not match manifest.")
        return digest.hexdigest()


def raw_metadata(device, digest, compression):
    return {"format": RAW_FORMAT, "version": 1, "bytes": device.size,
            "sha256": digest, "sector_size": device.sector_size,
            "whole_disk": device.whole_disk, "compression": compression}


def fstype_of(path):
    data = json.loads(run(["lsblk", "-J", "-b", "-p", "-o", "NAME,FSTYPE", path], timeout=PROBE_TIMEOUT))
    found = []

    def walk(node):
        if node.get("name") == path:
            found.append(node.get("fstype"))
        for child in node.get("children", []):
            walk(child)

    for node in data.get("blockdevices", []):
        walk(node)
    fstype = found[0] if found else None
    if fstype:
        return fstype
    # lsblk reads the udev cache, which can be cold (e.g. freshly scanned partitions);
    # probe the superblock directly so used-block backup still engages.
    return bounded(["blkid", "-p", "-o", "value", "-s", "TYPE", path]).stdout.strip() or None


def parse_partclone_header(buf):
    require(len(buf) >= PARTCLONE_HEADER, "Short partclone image header.")
    require(buf[:16] == b"partclone-image\0", "Not a partclone image (bad magic).")
    require(buf[30:34] == b"0002", "Unsupported partclone image format (need 0002).")
    marker = struct.unpack_from("<H", buf, 34)[0]
    require(marker in (0xC0DE, 0xDEC0), "Invalid partclone endianness marker.")
    endian = "<" if marker == 0xC0DE else ">"
    fs = buf[36:52].split(b"\0", 1)[0].decode("ascii", "replace")
    device_size, total_blocks, used_sb, used_bitmap = struct.unpack_from(endian + "QQQQ", buf, 52)
    block_size = struct.unpack_from(endian + "I", buf, 84)[0]
    checksum_mode, checksum_size = struct.unpack_from(endian + "HH", buf, 96)
    blocks_per_checksum = struct.unpack_from(endian + "I", buf, 100)[0]
    header_crc = struct.unpack_from(endian + "I", buf, 106)[0]
    require((zlib.crc32(buf[:106]) ^ 0xFFFFFFFF) == header_crc, "partclone header CRC mismatch.")
    require(device_size > 0 and block_size > 0 and total_blocks > 0, "Invalid partclone geometry.")
    require(used_sb <= total_blocks and used_bitmap <= total_blocks, "partclone used blocks exceed total blocks.")
    # device_size is the filesystem extent for ext4/FAT but the whole block device for NTFS,
    # which always exceeds clusters * cluster size; only a filesystem past its device is invalid.
    require(total_blocks * block_size - device_size < block_size,
            "partclone filesystem extends past its device size.")
    return {"fs": fs, "device_size": device_size, "total_blocks": total_blocks,
            "used_blocks": used_bitmap, "block_size": block_size,
            "checksum_mode": checksum_mode, "checksum_size": checksum_size,
            "blocks_per_checksum": blocks_per_checksum}


def partclone_image_size(header):
    bitmap_bytes = (header["total_blocks"] + 7) // 8 + 4
    data_bytes = header["used_blocks"] * header["block_size"]
    if header["checksum_mode"] != 0 and header["blocks_per_checksum"] > 0:
        strips = (header["used_blocks"] + header["blocks_per_checksum"] - 1) // header["blocks_per_checksum"]
        data_bytes += strips * header["checksum_size"]
    return PARTCLONE_HEADER + bitmap_bytes + data_bytes


def partclone_metadata(device, header, digest):
    return {"format": PARTCLONE_FORMAT, "version": 1, "device_size": header["device_size"],
            "used_bytes": header["used_blocks"] * header["block_size"],
            "block_size": header["block_size"], "fs": header["fs"],
            "sector_size": device.sector_size, "whole_disk": device.whole_disk,
            "compression": "zstd", "sha256": digest}


def flush_storage():
    # Commit all dirty buffers and flush block-device write caches. Per-file fsync
    # alone does not flush a device's volatile cache, so data can still be lost on
    # power cut; a global sync is what makes a backup durable across reboot.
    os.sync()


def shutdown_system(action):
    # Clean shutdown for the initramfs rescue environment. PID 1 here is a busybox
    # shell, not a real init, so a non-forced reboot may never reach it and could
    # hang. Flush and close disks explicitly first, then force the reboot/poweroff
    # so it actually happens with all data already on stable storage.
    if action not in ("reboot", "poweroff"):
        raise ValueError(f"unsupported shutdown action: {action}")
    with contextlib.suppress(OSError):
        diag_request(signal.SIGTERM)  # final evidence save while the disk is still mounted
    flush_storage()
    subprocess.run(["umount", "-a", "-r"], capture_output=True, text=True)
    flush_storage()
    subprocess.call([action, "-f"])


def backup(args, log=True):
    require_persistent_dest(args.file)
    refuse_same_disk(args.device, args.file)
    kind = "partition"
    result = "ok"
    error = None
    bundle = None
    try:
        with Device(args.device) as device:
            if device.whole_disk and device.sector_size == 512:
                state = gpt_state(device)
                if state is not None:
                    bundle = (disk_partition_layout(device, state),
                              {"disk_bytes": device.size, "sector_size": device.sector_size,
                               "gpt_fingerprint": state.fingerprint})
            if bundle is None:
                kind = "raw" if device.whole_disk else "partition"
                fstype = None if device.whole_disk else fstype_of(device.path)
                if fstype in PARTCLONE_FS:
                    backup_partclone(device, args, fstype)
                else:
                    backup_raw(device, args)
            else:
                kind = "whole-disk"
        if bundle is not None:
            backup_disk(args, *bundle)
    except Exception as exc:
        result = "error"
        error = str(exc)
        raise
    finally:
        if log:
            write_backup_log(args, kind, result, error)
            flush_storage()


def backup_raw(device, args):
    overhead = device.size // 1000 + CHUNK if args.gzip else 65536
    with Outputs(args.file, device, device.size + overhead) as output:
        device.recheck()
        output.check()
        fd = output.create()
        digest = hashlib.sha256()
        update, finish = make_progress("Backup", device.size)
        with os.fdopen(os.dup(fd), "wb") as raw:
            with contextlib.ExitStack() as stack:
                stream = stack.enter_context(gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0)) if args.gzip else raw
                remaining = device.size
                while remaining:
                    data = os.read(device.fd, min(CHUNK, remaining))
                    require(data, "Short block-device read during backup.")
                    digest.update(data)
                    stream.write(data)
                    remaining -= len(data)
                    update(device.size - remaining)
        finish()
        device.recheck()
        output.finish(raw_metadata(device, digest.hexdigest(), "gzip" if args.gzip else "none"))
    print(f"Backup complete: {args.file}\nManifest: {args.file}{SIDECAR}\nSHA256: {digest.hexdigest()}")


def drain_stderr(handle):
    handle.seek(0)
    return handle.read().decode("utf-8", "replace").strip()


def backup_partclone(device, args, fstype):
    tool = PARTCLONE_FS[fstype]
    clone_err, zstd_err = tempfile.TemporaryFile(), tempfile.TemporaryFile()
    with contextlib.ExitStack() as stack:
        stack.enter_context(contextlib.closing(clone_err))
        stack.enter_context(contextlib.closing(zstd_err))
        clone = subprocess.Popen(
            [tool, "-c", "-s", device.fdpath, "-o", "-", "-C", "-L", "/tmp/arm64pe-partclone.log"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=clone_err,
            pass_fds=(device.fd,))
        stack.callback(lambda: clone.kill() if clone.poll() is None else None)
        header = clone.stdout.read(PARTCLONE_HEADER)
        parsed = parse_partclone_header(header)
        # partclone reports the filesystem extent (blocks*block_size), which mkfs can
        # leave a few blocks short of the raw partition size; the source fd is pinned,
        # so the extent must fit within it but need not equal it exactly.
        require(0 < parsed["device_size"] <= device.size, "partclone filesystem extent exceeds source device size.")
        require(parsed["block_size"] % device.sector_size == 0, "partclone block size is not sector-aligned.")
        needed = partclone_image_size(parsed) + ZSTD_FRAME_OVERHEAD
        with Outputs(args.file, device, needed) as output:
            device.recheck()
            output.check()
            fd = output.create()
            zstd = subprocess.Popen(["zstd", "-c"], stdin=subprocess.PIPE,
                                    stdout=fd, stderr=zstd_err, pass_fds=(fd,))
            stack.callback(lambda: zstd.kill() if zstd.poll() is None else None)
            total = partclone_image_size(parsed)
            update, finish = make_progress(f"Backup {fstype}", total)
            fed = 0
            try:
                zstd.stdin.write(header)
                fed += len(header)
                update(fed)
                while True:
                    data = clone.stdout.read(CHUNK)
                    if not data:
                        break
                    zstd.stdin.write(data)
                    fed += len(data)
                    update(fed)
                zstd.stdin.close()
            except BrokenPipeError:
                zstd.wait()
                raise Refused(f"zstd failed during backup: {drain_stderr(zstd_err)}") from None
            finish()
            zstd.wait()
            clone.wait()
            require(clone.returncode == 0, f"partclone clone failed ({clone.returncode}): {drain_stderr(clone_err)}")
            require(zstd.returncode == 0, f"zstd failed ({zstd.returncode}): {drain_stderr(zstd_err)}")
            require(fed == partclone_image_size(parsed), "partclone image length differs from header prediction.")
            device.recheck()
            digest = hashlib.sha256()
            rfd = os.open(output.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=output.dirfd)
            with os.fdopen(rfd, "rb") as compressed:
                for chunk in iter(lambda: compressed.read(CHUNK), b""):
                    digest.update(chunk)
            output.finish(partclone_metadata(device, parsed, digest.hexdigest()))
    print(f"Backup complete (partclone {fstype}, used {parsed['used_blocks'] * parsed['block_size']} bytes, "
          f"free blocks skipped): {args.file}\nManifest: {args.file}{SIDECAR}\nSHA256: {digest.hexdigest()}")


def backup_disk(args, layout, disk_info):
    with DiskBundleOut(args.file) as bundle:
        with Device(args.device) as disk:
            require(disk.whole_disk and disk.size == disk_info["disk_bytes"] and
                    disk.sector_size == disk_info["sector_size"], "Disk geometry changed since layout.")
            state = gpt_state(disk)
            require(state is not None and state.fingerprint == disk_info["gpt_fingerprint"],
                    "GPT changed since layout; refusing.")
            disk.topology.storage(os.fstat(bundle.dirfd), disk.number)
            gpt_path = bundle.component("gpt.bin")
            with Outputs(gpt_path, disk, MAX_GPT + 65536) as output:
                gpt_backup_into(disk, output)
        gpt_meta = json.loads(read_text(bundle.component("gpt.bin" + SIDECAR)))
        components = []
        for part in layout:
            fstype = fstype_of(part["device"])
            name = f"part{part['number']}.img.zst" if fstype in PARTCLONE_FS else f"part{part['number']}.img"
            sub = argparse.Namespace(device=part["device"], file=bundle.component(name), gzip=False)
            backup(sub, log=False)
            meta = json.loads(read_text(bundle.component(name + SIDECAR)))
            require(meta["sha256"] and meta["sector_size"] == disk_info["sector_size"],
                    "Partition manifest disagrees with disk geometry.")
            if meta["format"] == PARTCLONE_FORMAT:
                require(0 < meta["device_size"] <= part["bytes"], "partclone extent exceeds partition size.")
            else:
                require(meta["bytes"] == part["bytes"], "Raw image size differs from partition bytes.")
            components.append({"number": part["number"], "start": part["start"], "end": part["end"],
                               "bytes": part["bytes"], "image": name, "format": meta["format"],
                               "sha256": meta["sha256"], "fs": fstype})
            print(f"  partition {part['number']}: {meta['format']}, image {name}", flush=True)
        bundle.finish({"format": DISK_FORMAT, "version": 1,
                       "disk_bytes": disk_info["disk_bytes"], "sector_size": disk_info["sector_size"],
                       "gpt_fingerprint": disk_info["gpt_fingerprint"],
                       "gpt_image": "gpt.bin", "gpt_sha256": gpt_meta["sha256"],
                       "partitions": components})
    print(f"Whole-disk backup complete (GPT + {len(components)} partitions; partclone skips free blocks): {args.file}\n"
          f"Disk manifest: {os.path.join(args.file, DISK_MANIFEST)}")


def partclone_chkimg(image_fd):
    os.lseek(image_fd, 0, os.SEEK_SET)
    err = tempfile.TemporaryFile()
    with contextlib.ExitStack() as stack:
        stack.enter_context(contextlib.closing(err))
        zstd = subprocess.Popen(["zstd", "-d", "-c", "-"], stdin=image_fd,
                                stdout=subprocess.PIPE, stderr=err)
        stack.callback(lambda: zstd.kill() if zstd.poll() is None else None)
        chk = subprocess.Popen(["partclone.chkimg", "-s", "-", "-L", "/tmp/arm64pe-chkimg.log"],
                               stdin=zstd.stdout, stdout=subprocess.DEVNULL, stderr=err)
        stack.callback(lambda: chk.kill() if chk.poll() is None else None)
        zstd.stdout.close()
        chk.wait()
        zstd.wait()
        require(zstd.returncode == 0, f"zstd decompression failed: {drain_stderr(err)}")
        require(chk.returncode == 0, f"partclone.chkimg CRC verification failed: {drain_stderr(err)}")


def verify_partclone(bundle):
    meta = bundle.metadata
    bundle.check()
    os.lseek(bundle.image.fd, 0, os.SEEK_SET)
    digest = hashlib.sha256()
    with os.fdopen(os.dup(bundle.image.fd), "rb") as compressed:
        for chunk in iter(lambda: compressed.read(CHUNK), b""):
            digest.update(chunk)
    require(digest.hexdigest() == meta["sha256"], "Compressed image SHA256 does not match manifest.")
    partclone_chkimg(bundle.image.fd)
    bundle.check()
    print(f"Verified partclone image: used {meta['used_bytes']} bytes (free blocks skipped), "
          f"original device {meta['device_size']} bytes; SHA256 {digest.hexdigest()}; chkimg CRC OK.")


def verify(args):
    if os.path.isdir(args.file):
        verify_disk(args)
        return
    with Bundle(args.file) as bundle:
        if bundle.kind == PARTCLONE_FORMAT:
            verify_partclone(bundle)
        else:
            digest = bundle.verify()
            print(f"Verified {bundle.metadata['bytes']} uncompressed bytes; SHA256 {digest}")


def verify_disk_bundle(disk):
    meta = disk.metadata
    with Bundle(disk.component(meta["gpt_image"]), GPT_FORMAT) as gpt:
        require(gpt.metadata["disk_bytes"] == meta["disk_bytes"] and
                gpt.metadata["sector_size"] == meta["sector_size"], "GPT component geometry differs from disk manifest.")
        require(gpt.verify() == meta["gpt_sha256"], "GPT component SHA256 differs from disk manifest.")
    for part in meta["partitions"]:
        with Bundle(disk.component(part["image"]), part["format"]) as bundle:
            require(bundle.metadata["sha256"] == part["sha256"], "Partition manifest SHA256 differs from disk manifest.")
            require(bundle.metadata["sector_size"] == meta["sector_size"], "Partition sector size differs from disk manifest.")
            if part["format"] == PARTCLONE_FORMAT:
                require(0 < bundle.metadata["device_size"] <= part["bytes"], "partclone extent exceeds partition size.")
                verify_partclone(bundle)
            else:
                require(bundle.metadata["bytes"] == part["bytes"], "Raw image size differs from partition bytes.")
                bundle.verify()


def verify_disk(args):
    with DiskBundle(args.file) as disk:
        verify_disk_bundle(disk)
        meta = disk.metadata
        print(f"Verified whole-disk bundle: GPT + {len(meta['partitions'])} partitions; "
              f"disk {meta['disk_bytes']} bytes; all SHA256/CRC checks passed.")


def compatible(metadata, device):
    require(metadata["whole_disk"] == device.whole_disk, "Disk/partition kind differs from image.")
    require(metadata["sector_size"] == device.sector_size, "Logical sector size differs from image.")
    require(metadata["bytes"] == device.size if device.whole_disk else metadata["bytes"] <= device.size,
            "Whole-disk restore requires exact size; partition restore requires at least the image size.")


def compatible_partclone(metadata, device):
    require(metadata["whole_disk"] == device.whole_disk, "Disk/partition kind differs from image.")
    require(metadata["sector_size"] == device.sector_size, "Logical sector size differs from image.")
    require(metadata["device_size"] == device.size if device.whole_disk else metadata["device_size"] <= device.size,
            "Whole-disk restore requires exact size; partition restore requires at least the original device size.")


def reread(device):
    try:
        fcntl.ioctl(device.fd, BLKRRPART)
    except OSError as exc:
        raise Refused(f"DEVICE WAS MODIFIED, but partition-table reread failed: {exc}. Reboot before using it.") from exc


def restore(args):
    if os.path.isdir(args.file):
        restore_disk(args)
        return
    with InputFile(args.file + SIDECAR) as manifest:
        size = os.fstat(manifest.fd).st_size
        require(0 < size <= 65536, "Invalid manifest size.")
        peek = json.loads(os.pread(manifest.fd, size, 0), object_pairs_hook=unique_object)
    require(isinstance(peek, dict), "Manifest must be a JSON object.")
    if peek.get("format") == PARTCLONE_FORMAT:
        restore_partclone(args)
    else:
        restore_raw(args)


def restore_raw(args):
    with Bundle(args.file) as bundle, Device(args.device, writing=True) as device:
        compatible(bundle.metadata, device)
        bundle.check(device)
        print("Validating the entire image before any device write...", flush=True)
        bundle.verify()
        print(f"Restore {bundle.metadata['bytes']} bytes to {device.path}; target size {device.size}.")
        if not device.whole_disk and bundle.metadata["bytes"] < device.size:
            print("The remaining partition tail is left unchanged; filesystems are not automatically expanded.")
        confirm("RESTORE", device, args.confirm)
        bundle.check(device)
        os.lseek(device.fd, 0, os.SEEK_SET)
        digest = hashlib.sha256()
        try:
            for data in bundle.chunks():
                write_all(device.fd, data)
                digest.update(data)
            require(digest.hexdigest() == bundle.metadata["sha256"], "Image changed while restoring.")
            os.fsync(device.fd)
            fcntl.ioctl(device.fd, BLKFLSBUF)
            os.lseek(device.fd, 0, os.SEEK_SET)
            remaining, check = bundle.metadata["bytes"], hashlib.sha256()
            while remaining:
                data = os.read(device.fd, min(CHUNK, remaining))
                require(data, "Short readback from restored device.")
                check.update(data)
                remaining -= len(data)
            require(check.hexdigest() == bundle.metadata["sha256"], "RESTORE READBACK HASH MISMATCH.")
            bundle.check(device)
            if device.whole_disk:
                reread(device)
        except BaseException:
            print("WARNING: restore started; the target may be partially modified. Do not use it until checked.", file=sys.stderr)
            raise
    print("Restore complete; fsync and full readback SHA256 verification passed.")


def restore_partclone(args):
    with Bundle(args.file, PARTCLONE_FORMAT) as bundle, Device(args.device, writing=True) as device:
        meta = bundle.metadata
        compatible_partclone(meta, device)
        bundle.check(device)
        print("Validating partclone image (SHA256 + chkimg CRC) before any device write...", flush=True)
        verify_partclone(bundle)
        print(f"Restore partclone image (original device {meta['device_size']} bytes, used {meta['used_bytes']}) "
              f"to {device.path}; target size {device.size}.")
        if not device.whole_disk and meta["device_size"] < device.size:
            print("The remaining partition tail is left unchanged; filesystems are not automatically expanded.")
        confirm("RESTORE", device, args.confirm)
        bundle.check(device)
        device.handoff_format_lock()
        os.lseek(bundle.image.fd, 0, os.SEEK_SET)
        err = tempfile.TemporaryFile()
        with contextlib.ExitStack() as stack:
            stack.enter_context(contextlib.closing(err))
            zstd = subprocess.Popen(["zstd", "-d", "-c", "-"], stdin=bundle.image.fd,
                                    stdout=subprocess.PIPE, stderr=err)
            stack.callback(lambda: zstd.kill() if zstd.poll() is None else None)
            rec = subprocess.Popen(["partclone.restore", "-s", "-", "-O", device.fdpath,
                                    "-L", "/tmp/arm64pe-restore.log"],
                                   stdin=zstd.stdout, stdout=subprocess.DEVNULL,
                                   stderr=err, pass_fds=(device.fd,))
            stack.callback(lambda: rec.kill() if rec.poll() is None else None)
            zstd.stdout.close()
            try:
                rec.wait()
                zstd.wait()
                require(zstd.returncode == 0, f"zstd decompression failed: {drain_stderr(err)}")
                require(rec.returncode == 0, f"partclone restore failed: {drain_stderr(err)}")
                device.recheck()
                os.fsync(device.fd)
                fcntl.ioctl(device.fd, BLKFLSBUF)
                bundle.check(device)
                if device.whole_disk:
                    reread(device)
            except BaseException:
                print("WARNING: restore started; the target may be partially modified. Do not use it until checked.", file=sys.stderr)
                raise
    print("Restore complete; partclone CRC-validated image written, fsync and buffer flush passed.")


def restore_disk(args):
    with DiskBundle(args.file) as disk:
        meta = disk.metadata
        print("Validating whole-disk bundle (GPT + all partitions) before any device write...", flush=True)
        verify_disk_bundle(disk)
        with Device(args.device, writing=True) as device:
            require(device.whole_disk, "Whole-disk restore requires a whole disk, not a partition.")
            require(device.size == meta["disk_bytes"] and device.sector_size == meta["sector_size"],
                    "Whole-disk restore requires the original disk size and logical sector size.")
            device.topology.storage(os.fstat(disk.dirfd), device.number)
            confirm("RESTORE-DISK", device, args.confirm)
            canonical = device.path
            number = device.number
            prechange = None
            if gpt_state(device) is not None:
                prechange = os.path.join(os.path.dirname(disk.path),
                                         os.path.basename(disk.path) + ".prechange-gpt.bin")
        settle_topology(number)
        gpt_args = argparse.Namespace(file=disk.component(meta["gpt_image"]), device=args.device,
                                      confirm=f"GPT-RESTORE {canonical}", backup=prechange)
        gpt_restore(gpt_args)
        if prechange:
            print(f"Prechange GPT backup kept at: {prechange}")
        settle_topology(number)
        with Device(args.device) as disk_dev:
            state = gpt_state(disk_dev)
            require(state is not None, "Restored disk has no valid GPT.")
            current = {p["number"]: p for p in disk_partition_layout(disk_dev, state, wait=5.0)}
        for part in meta["partitions"]:
            require(part["number"] in current, f"Partition {part['number']} missing after GPT restore.")
            cur = current[part["number"]]
            require(cur["start"] == part["start"] and cur["end"] == part["end"] and cur["bytes"] == part["bytes"],
                    f"Restored partition {part['number']} geometry differs from bundle.")
            part_canonical = str(Path(cur["device"]).resolve(strict=True))
            sub = argparse.Namespace(file=disk.component(part["image"]), device=cur["device"],
                                     confirm=f"RESTORE {part_canonical}")
            restore(sub)
            print(f"  partition {part['number']} restored.", flush=True)
    print(f"Whole-disk restore complete: GPT + {len(meta['partitions'])} partitions written and verified.")


def gpt_header(fd, lba, sector, total_lbas):
    block = os.pread(fd, sector, lba * sector)
    require(len(block) == sector and block[:8] == b"EFI PART", "Missing GPT header.")
    revision, length, checksum, reserved = struct.unpack_from("<IIII", block, 8)
    require(revision == 0x10000 and 92 <= length <= sector and reserved == 0, "Invalid GPT header fields.")
    header = bytearray(block[:length])
    header[16:20] = b"\0" * 4
    require(zlib.crc32(header) == checksum, "GPT header CRC mismatch.")
    current, alternate, first, last = struct.unpack_from("<QQQQ", block, 24)
    table, count, entry_size, crc = struct.unpack_from("<QIII", block, 72)
    require(current == lba and alternate == (total_lbas - 1 if lba == 1 else 1) and
            2 <= first <= last < total_lbas - 1, "GPT geometry is invalid.")
    require(count > 0 and entry_size >= 128 and entry_size % 128 == 0 and count * entry_size <= MAX_GPT,
            "Unsupported GPT entry array size.")
    table_sectors = (count * entry_size + sector - 1) // sector
    require((lba == 1 and table >= 2 and table + table_sectors <= first) or
            (lba == total_lbas - 1 and table > last and table + table_sectors <= lba),
            "GPT entries overlap usable data/header.")
    entries = os.pread(fd, count * entry_size, table * sector)
    require(len(entries) == count * entry_size and zlib.crc32(entries) == crc, "GPT entry array CRC mismatch.")
    used, intervals = {}, []
    for index in range(count):
        entry = entries[index * entry_size:(index + 1) * entry_size]
        if entry[:16] == bytes(16):
            continue
        start, end = struct.unpack_from("<QQ", entry, 32)
        require(first <= start <= end <= last, "GPT partition outside usable bounds.")
        used[index + 1] = (start, end)
        intervals.append((start, end))
    intervals.sort()
    require(all(a[1] < b[0] for a, b in zip(intervals, intervals[1:])), "Overlapping GPT partitions.")
    return (first, last, block[56:72], count, entry_size, entries), used


@dataclasses.dataclass(frozen=True)
class GPTState:
    partitions: dict
    fingerprint: str


def read_gpt(fd, size, sector):
    require(size >= sector * 6 and size % sector == 0, "Disk is too small for GPT.")
    total = size // sector
    primary, used = gpt_header(fd, 1, sector, total)
    secondary, other = gpt_header(fd, total - 1, sector, total)
    require(primary == secondary and used == other, "Primary and backup GPT disagree.")
    mbr = os.pread(fd, 512, 0)
    require(len(mbr) == 512 and mbr[510:512] == b"\x55\xaa", "Missing protective MBR.")
    types = [mbr[446 + 16 * i + 4] for i in range(4)]
    require(types.count(0xEE) == 1 and all(t in (0, 0xEE) for t in types),
            "Hybrid/non-protective MBR is unsupported.")
    digest = hashlib.sha256(mbr + os.pread(fd, sector, sector) +
                            os.pread(fd, sector, size - sector) + primary[-1]).hexdigest()
    return GPTState(used, digest)


def gpt_state(device):
    primary = os.pread(device.fd, 8, device.sector_size)
    secondary = os.pread(device.fd, 8, device.size - device.sector_size)
    if b"EFI PART" in (primary, secondary):
        return read_gpt(device.fd, device.size, device.sector_size)
    # A damaged protective MBR must not be silently treated as a blank/MBR disk.
    mbr = os.pread(device.fd, 512, 0)
    require(not (len(mbr) == 512 and mbr[510:512] == b"\x55\xaa" and
                 any(mbr[446 + 16 * i + 4] == 0xEE for i in range(4))),
            "Protective MBR without valid GPT; use dedicated recovery tools or a verified raw image.")
    return None


def disk_partition_layout(device, state, wait=0.0):
    """Map each GPT partition to exactly one kernel partition node by start LBA and size.

    The /dev name is derived from the sysfs node basename (devtmpfs creates it on
    partition add), not /dev/block/M:m symlinks which require udev. With wait>0,
    poll until every partition node exists, tolerating post-BLKRRPART settling.
    """
    deadline = time.monotonic() + wait
    while True:
        children = [n for n in device.topology.nodes.values() if n.parent == device.number]
        layout = []
        failure = None
        for number, (start, end) in sorted(state.partitions.items()):
            matches = [n for n in children if n.start == start and n.sectors == end - start + 1]
            if len(matches) != 1:
                failure = f"GPT partition {number} maps to {len(matches)} kernel partitions; refusing."
                break
            node = matches[0]
            dev = os.path.realpath("/dev/" + Path(node.path).name)
            if not os.path.exists(dev):
                failure = f"GPT partition {number} device node {dev} is not present; refusing."
                break
            layout.append({"number": number, "start": start, "end": end,
                           "device": dev, "bytes": node.sectors * 512})
        if failure is None:
            return layout
        if time.monotonic() >= deadline:
            raise Refused(failure)
        time.sleep(0.1)
        device.topology = Topology()


def settle_topology(number, timeout=5.0):
    """Wait until a disk's block topology stops changing (post-BLKRRPART settling).

    Portable equivalent of udevadm settle: poll until two consecutive sysfs scans
    yield the same fingerprint. Best-effort; a later Device.recheck still refuses
    if the topology is genuinely unstable. No udev dependency.
    """
    deadline = time.monotonic() + timeout
    previous = None
    while True:
        topology = Topology()
        current = topology.fingerprint(number) if number in topology.nodes else None
        if current is not None and current == previous:
            return
        previous = current
        if time.monotonic() >= deadline:
            return
        time.sleep(0.1)


def blank(device):
    offset = 0
    while offset < device.size:
        data = os.pread(device.fd, min(CHUNK, device.size - offset), offset)
        require(data, "Short read while checking for a blank disk.")
        if any(data):
            return False
        offset += len(data)
    return True


def sgdisk(device, options, extra_fds=()):
    return run(["sgdisk", *options, device.fdpath], (device.fd, *extra_fds))


def gpt_backup_into(device, output):
    device.recheck()
    output.check()
    fd = output.create()
    sgdisk(device, ["--pretend", f"--backup=/proc/self/fd/{fd}"], (fd,))
    size = os.fstat(fd).st_size
    require(0 < size <= MAX_GPT, "Unexpected GPT backup size.")
    # The output was opened write-only; read the pinned inode, never its pathname.
    readfd = os.open(f"/proc/self/fd/{fd}", os.O_RDONLY | os.O_CLOEXEC)
    try:
        data = os.pread(readfd, size, 0)
    finally:
        os.close(readfd)
    require(len(data) == size, "Short GPT backup read.")
    output.finish({"format": GPT_FORMAT, "version": 1, "bytes": size,
                   "sha256": hashlib.sha256(data).hexdigest(), "sector_size": device.sector_size,
                   "disk_bytes": device.size})
    print(f"GPT backup: {output.parent / output.name} (+ {SIDECAR})")


def gpt_backup(args):
    with Device(args.device) as device:
        require(device.whole_disk, "GPT commands require a whole disk, not a partition.")
        require(gpt_state(device) is not None, "Source is not a valid GPT disk.")
        with Outputs(args.file, device, MAX_GPT + 65536) as output:
            gpt_backup_into(device, output)


def prechange_output(stack, args, device, state):
    path = getattr(args, "backup", None)
    require(state is None or path, "Modifying existing GPT requires --backup FILE outside the selected disk.")
    require(state is not None or not path, "--backup requires an existing valid GPT; use raw backup for non-GPT data.")
    return stack.enter_context(Outputs(path, device, MAX_GPT + 65536)) if path else None


def gpt_modify(args):
    with Device(args.device, writing=True) as device, contextlib.ExitStack() as stack:
        require(device.whole_disk, "GPT commands require a whole disk, not a partition.")
        state = gpt_state(device)
        output = prechange_output(stack, args, device, state)
        if args.gpt_action == "init":
            require(args.replace or (state is None and blank(device)),
                    "Disk is not blank. Explicit 'gpt init --replace' is required to replace its contents.")
            options = ["--clear"]
        elif args.gpt_action == "add":
            require(state is not None, "Add requires existing valid GPT; initialize explicitly first. No MBR conversion.")
            require(args.number not in state.partitions, "Partition number is already in use.")
            require(args.end >= args.start, "End LBA must be at least start LBA.")
            options = ["--set-alignment=1", f"--new={args.number}:{args.start}:{args.end}",
                       f"--typecode={args.number}:{args.type}", f"--change-name={args.number}:{args.name}"]
        else:
            require(state is not None, "Delete requires existing valid GPT; no MBR conversion.")
            require(args.number in state.partitions, "Partition number does not exist.")
            options = [f"--delete={args.number}"]
        print("SIMULATION (no writes):", shlex.join(["sgdisk", "--pretend", *options, "--print", device.path]))
        print(sgdisk(device, ["--pretend", *options, "--print"]))
        confirm("GPT-" + args.gpt_action.upper(), device, args.confirm)
        require(gpt_state(device) == state, "GPT changed around confirmation.")
        if args.gpt_action == "init" and not args.replace:
            require(blank(device), "Disk is no longer blank.")
        if output:
            gpt_backup_into(device, output)
        device.recheck()
        require(gpt_state(device) == state, "GPT changed after the prechange backup.")
        try:
            print(sgdisk(device, options))
            os.fsync(device.fd)
            read_gpt(device.fd, device.size, device.sector_size)
            reread(device)
        except BaseException:
            print("WARNING: GPT write started; inspect the disk before use. Keep the prechange backup.", file=sys.stderr)
            raise
    print("GPT updated; partition table reread succeeded.")


def gpt_restore(args):
    with Bundle(args.file, GPT_FORMAT) as bundle, Device(args.device, writing=True) as device, contextlib.ExitStack() as stack:
        require(device.whole_disk, "GPT restore requires a whole disk.")
        meta = bundle.metadata
        require(meta["disk_bytes"] == device.size and meta["sector_size"] == device.sector_size,
                "GPT restore requires the original disk size and logical sector size.")
        require(device.sector_size == 512,
                "Offline sgdisk scratch-file validation supports only 512-byte logical sectors; use raw imaging for 4Kn.")
        bundle.check(device)
        bundle.verify()
        state = gpt_state(device)
        output = prechange_output(stack, args, device, state)
        snapshot = stack.enter_context(tempfile.TemporaryFile())
        scratch = stack.enter_context(tempfile.TemporaryFile())
        device.topology.storage(os.fstat(snapshot.fileno()), device.number)
        device.topology.storage(os.fstat(scratch.fileno()), device.number)
        data = b"".join(bundle.chunks())
        require(hashlib.sha256(data).hexdigest() == meta["sha256"], "GPT backup changed.")
        snapshot.write(data)
        snapshot.flush()
        scratch.truncate(device.size)
        load = f"--load-backup=/proc/self/fd/{snapshot.fileno()}"
        fds = (snapshot.fileno(), scratch.fileno())
        print("Validating GPT backup offline on a same-size sparse scratch disk...")
        run(["sgdisk", load, f"/proc/self/fd/{scratch.fileno()}"], fds)
        read_gpt(scratch.fileno(), device.size, device.sector_size)
        report = run(["sgdisk", "--verify", f"/proc/self/fd/{scratch.fileno()}"], fds)
        require("No problems found." in report, f"Offline GPT verification failed:\n{report}")
        print(report)
        print("SIMULATION (no target writes):", shlex.join(["sgdisk", "--pretend", f"--load-backup={args.file}", "--print", device.path]))
        print(sgdisk(device, ["--pretend", load, "--print"], (snapshot.fileno(),)))
        confirm("GPT-RESTORE", device, args.confirm)
        bundle.check(device)
        require(gpt_state(device) == state, "GPT changed around confirmation.")
        if output:
            gpt_backup_into(device, output)
        device.recheck()
        require(gpt_state(device) == state, "GPT changed after the prechange backup.")
        try:
            print(sgdisk(device, [load], (snapshot.fileno(),)))
            os.fsync(device.fd)
            read_gpt(device.fd, device.size, device.sector_size)
            reread(device)
        except BaseException:
            print("WARNING: GPT restore started; the disk may have changed. Keep the prechange backup.", file=sys.stderr)
            raise
    print("GPT restored and validated; partition table reread succeeded.")


def format_partition(args):
    with Device(args.device, writing=True) as device:
        require(not device.whole_disk, "Formatting is restricted to partitions; create GPT and a partition first.")
        command = ["mkfs.ext4", "-F"] if args.filesystem == "ext4" else ["mkfs.vfat", "-F", "32"]
        if args.label:
            limit = 16 if args.filesystem == "ext4" else 11
            require(len(args.label.encode("utf-8")) <= limit and args.label.isprintable(),
                    f"Label must be printable and at most {limit} bytes.")
            if args.filesystem == "fat32":
                require(args.label.isascii() and not re.search(r'["*+,./:;<=>?\[\]\\|]', args.label),
                        "FAT label contains unsupported characters.")
            command += ["-L" if args.filesystem == "ext4" else "-n", args.label]
        print("FORMAT PLAN:", shlex.join([*command, device.path]))
        confirm("FORMAT-" + args.filesystem.upper(), device, args.confirm)
        device.handoff_format_lock()
        try:
            print(run([*command, device.fdpath], (device.fd,)))
            device.recheck()
            os.fsync(device.fd)
        except BaseException:
            print("WARNING: formatting started; target contents may have changed.", file=sys.stderr)
            raise
    print("Format complete.")


def human_size(number):
    value = float(number)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{int(value)}B" if unit == "B" else f"{value:.1f}{unit}"
        value /= 1024


def dir_writable(path):
    try:
        return not (os.statvfs(path).f_flag & os.ST_RDONLY)
    except OSError:
        return False


def make_progress(label, total):
    start = time.monotonic()
    tty = sys.stdout.isatty()
    state = {"next": 10}

    def update(done):
        pct = done * 100 // total if total else 0
        if tty:
            elapsed = max(time.monotonic() - start, 1e-6)
            sys.stdout.write(f"\r{label} {pct:3d}%  {human_size(done)}/{human_size(total)}  "
                             f"{human_size(done / elapsed)}/s   ")
            sys.stdout.flush()
        elif pct >= state["next"]:
            print(f"{label} {pct}%  {human_size(done)}/{human_size(total)}", flush=True)
            state["next"] = (pct // 10 + 1) * 10

    def finish():
        if tty:
            sys.stdout.write("\n")
            sys.stdout.flush()

    return update, finish


def key_devices():
    fds = []
    for path in sorted(glob.glob("/dev/input/event*")):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError:
            continue
        if has_navigation_keys(fd):
            fds.append(fd)
        else:
            os.close(fd)
    return fds


def close_keys(fds):
    for fd in fds:
        try:
            os.close(fd)
        except OSError:
            pass


def poll_key(keys, with_stdin=True):
    watch = list(keys)
    stdin_fd = sys.stdin.fileno() if with_stdin else None
    if stdin_fd is not None:
        watch.append(stdin_fd)
    readable, _, _ = select.select(watch, [], [])
    for fd in readable:
        if fd == stdin_fd:
            line = sys.stdin.readline()
            if line == "":
                raise EOFError
            return "line", line.strip()
        while True:
            try:
                data = os.read(fd, INPUT_EVENT.size)
            except BlockingIOError:
                break
            except OSError:
                # The device went away (a USB keyboard dropping off the bus): stop watching it.
                keys.remove(fd)
                with contextlib.suppress(OSError):
                    os.close(fd)
                break
            if len(data) < INPUT_EVENT.size:
                break
            _, _, kind, code, value = INPUT_EVENT.unpack(data)
            if kind == EV_KEY and value in (1, 2) and code in KEY_ACTIONS:
                return "key", KEY_ACTIONS[code]
    return None


def render_pick(title, items, cursor):
    lines = ["\x1b[2J\x1b[H" + title,
             "(volume up/down = move, power = select; keyboard also works)"]
    for index, (_, label, _) in enumerate(items):
        marker = "\x1b[7m> " if index == cursor else "  "
        suffix = "\x1b[0m" if index == cursor else ""
        lines.append(f"{marker}{label}{suffix}")
    print("\n".join(lines), flush=True)


def pick(items, title, keys, cancel=True, default=0, on_line=None, back=False):
    require(items, "Nothing to select.")
    if back:
        items = list(items) + [("b", "[back to menu]", _BACK)]
    cursor = default
    render_pick(title, items, cursor)

    def resolve(value):
        if value is _BACK:
            raise BackToMenu()
        return value

    while True:
        event = poll_key(keys)
        if event is None:
            continue
        kind, arg = event
        if kind == "key":
            if arg == "up":
                cursor = (cursor - 1) % len(items)
                render_pick(title, items, cursor)
            elif arg == "down":
                cursor = (cursor + 1) % len(items)
                render_pick(title, items, cursor)
            elif arg == "enter":
                return resolve(items[cursor][2])
            continue
        text = arg.lower()
        if cancel and text in ("q", ""):
            raise Refused("Selection cancelled.")
        for keystr, _, value in items:
            if text == keystr.lower():
                return resolve(value)
        if on_line is not None:
            result = on_line(arg)
            if result is not None:
                return result
        print("Not a listed choice; use volume keys + power, or type a listed key.")


def device_entries():
    data = json.loads(run(["lsblk", "-J", "-b", "-p", "-o",
                           "NAME,TYPE,SIZE,FSTYPE,MOUNTPOINTS,MODEL"], timeout=PROBE_TIMEOUT))
    entries = []

    def walk(node):
        if node.get("type") in ("disk", "part"):
            entries.append(node)
        for child in node.get("children", []):
            walk(child)

    for node in data.get("blockdevices", []):
        walk(node)
    return entries


def device_label(node):
    points = node.get("mountpoints") or [node.get("mountpoint")]
    mounted = " [mounted]" if any(points) else ""
    fstype = node.get("fstype") or "-"
    model = (node.get("model") or "").strip()
    return (f"{node['name']:<18} {node['type']:<5} {human_size(node.get('size') or 0):>10}  "
            f"{fstype:<8}{mounted}  {model}")


def is_whole_disk(path):
    return any(node["name"] == path and node["type"] == "disk" for node in device_entries())


def pick_device(title, keys, cancel=True):
    entries = device_entries()
    require(entries, "No selectable disk or partition found.")
    items = [(str(i), device_label(node), node["name"]) for i, node in enumerate(entries, 1)]
    return pick(items, title, keys, cancel=cancel, back=True)


def browse_file(title, keys, start=".", must_exist=True, auto_name=None, allow_dir=False):
    cwd = os.path.abspath(start)

    def listing():
        items = []
        if auto_name and not must_exist:
            items.append(("new", f"[create] {auto_name}", ("file", os.path.join(cwd, auto_name))))
        if cwd != "/":
            items.append(("..", "..  (parent directory)", ("dir", os.path.dirname(cwd))))
        try:
            names = sorted(os.listdir(cwd))
        except OSError as exc:
            raise Refused(f"Cannot list {cwd}: {exc}") from None
        for name in names:
            full = os.path.join(cwd, name)
            if os.path.isdir(full):
                items.append((name, name + "/  (directory)", ("dir", full)))
            else:
                items.append((name, name, ("file", full)))
        if allow_dir and os.path.isfile(os.path.join(cwd, DISK_MANIFEST)):
            items.append(("use", "[select] this directory bundle", ("file", cwd)))
        return items

    def on_line(text):
        if text in ("q", ""):
            raise Refused("File selection cancelled.")
        path = text if os.path.isabs(text) else os.path.join(cwd, text)
        if must_exist and not os.path.exists(path):
            print(f"Not found: {path}")
            return None
        return ("file", path)

    while True:
        items = listing()
        require(items, f"Empty directory: {cwd}")
        mode = "rw" if dir_writable(cwd) else "READ-ONLY"
        chosen = pick(items, f"{title}\nDirectory: {cwd} [{mode}]", keys, cancel=False, on_line=on_line, back=True)
        kind, path = chosen
        if kind == "dir":
            cwd = path
            continue
        if must_exist:
            require(os.path.isfile(path) or (allow_dir and os.path.isdir(path)),
                    f"Not a regular file or bundle directory: {path}")
        else:
            require(dir_writable(os.path.dirname(path)),
                    f"Destination directory is read-only: {os.path.dirname(path)}. "
                    "Mount a writable target first (menu 'm'), then browse into it.")
        return path


def ask_yesno(prompt, keys, default=False):
    if not keys:
        return input(prompt).strip().lower() == "y"
    items = [("n", "No (cancel)", False), ("y", "Yes", True)]
    return pick(items, prompt, keys, cancel=False, default=0 if not default else 1)


def select_source():
    entries = device_entries()
    require(entries, "No selectable disk or partition found.")
    keys = key_devices()
    try:
        if keys:
            return pick_device("Select backup source (whole disk or partition; nothing is written yet)", keys)
        print("\nSelect backup source (whole disk or partition; nothing is written yet):")
        for index, node in enumerate(entries, 1):
            print(f"  {index:>2}  {device_label(node)}")
        print("   b  [back to menu]")
        while True:
            text = input("Source number (b for menu, q to cancel): ").strip()
            if text.lower() == "b":
                raise BackToMenu()
            if text.lower() in ("q", ""):
                raise Refused("Backup source selection cancelled.")
            try:
                index = int(text, 10)
            except ValueError:
                print("Enter a number from the list, or q to cancel.")
                continue
            if 1 <= index <= len(entries):
                return entries[index - 1]["name"]
            print("Out of range; choose a listed number.")
    finally:
        close_keys(keys)


MOUNT_FS = {"ntfs": "ntfs3"}

BOOT_ESP_LABEL = "ARM64PE"
BOOT_BACKUP_LABEL = "ARM64PE-BACKUP"
BOOT_BACKUP_MOUNT = "/mnt/arm64pe-backup"
BACKUP_LOG = "arm64pe-backup.log"
RAM_FS = {"rootfs", "tmpfs", "ramfs", "initramfs"}


def block_tree():
    data = json.loads(run(["lsblk", "-J", "-b", "-p", "-o",
                           "NAME,TYPE,SIZE,FSTYPE,MOUNTPOINTS,MODEL,PARTLABEL"], timeout=PROBE_TIMEOUT))
    return data.get("blockdevices", [])


def gpt_part_name(path, sys_root="/sys"):
    # lsblk's PARTLABEL comes from the udev database, which is empty in the initramfs
    # (mdev, no udevd). The kernel publishes GPT names in sysfs: no udev and no disk I/O,
    # so a stalled stick cannot hang boot-disk detection.
    try:
        uevent = Path(sys_root, "class/block", os.path.basename(os.path.realpath(path)), "uevent").read_text()
    except OSError:
        return None
    for line in uevent.splitlines():
        if line.startswith("PARTNAME="):
            return line.split("=", 1)[1]
    return None


def part_name(node):
    label = (node.get("partlabel") or "").strip()
    if label:
        return label
    return gpt_part_name(node["name"]) or ""


def boot_disk():
    # build.py names the boot ESP "ARM64PE"; its parent disk is the disk we booted from.
    for disk in block_tree():
        if disk.get("type") not in ("disk", "loop"):
            continue
        for part in disk.get("children", []):
            if part_name(part) == BOOT_ESP_LABEL:
                return disk["name"]
    return None


def boot_backup_partition():
    disk = boot_disk()
    if not disk:
        return None
    for node in block_tree():
        if node.get("name") == disk:
            for part in node.get("children", []):
                if part_name(part) == BOOT_BACKUP_LABEL:
                    return part["name"]
    return None


def physical_disk(path):
    # findmnt reports btrfs subvolumes as "/dev/vdb1[/subvol]"; lsblk names have no
    # suffix, so strip it to match the underlying partition. Device names never contain "[".
    path = path.split("[", 1)[0]
    for disk in block_tree():
        if disk.get("type") not in ("disk", "loop"):
            continue
        if disk["name"] == path:
            return disk["name"]
        for part in disk.get("children", []):
            if part["name"] == path:
                return disk["name"]
    return None


def disk_of_mount(path):
    probe = subprocess.run(["findmnt", "-rn", "-T", path, "-o", "SOURCE"],
                           capture_output=True, text=True)
    source = probe.stdout.strip()
    return physical_disk(source) if source else None


def refuse_same_disk(source, dest):
    src_disk = physical_disk(source)
    dst_disk = disk_of_mount(os.path.dirname(os.path.abspath(dest)))
    require(not (src_disk and dst_disk and src_disk == dst_disk),
            f"Backup destination is on the same disk as the source ({src_disk}). "
            "Write the backup to a different disk; choose another target.")


def require_persistent_dest(dest):
    # A backup must land on a mounted physical disk. In the initramfs the rootfs (/mnt,
    # /tmp, /run) is RAM: if the boot-disk backup partition failed to mount, the menu
    # default destination falls back to /mnt and a backup there vanishes on reboot.
    # Refuse before any write when the destination is not backed by a real disk.
    directory = os.path.dirname(os.path.abspath(dest))
    probe = subprocess.run(["findmnt", "-rn", "-T", directory, "-o", "SOURCE,FSTYPE"],
                           capture_output=True, text=True)
    fields = probe.stdout.split()
    source = fields[0] if fields else ""
    fstype = fields[1] if len(fields) > 1 else ""
    disk = physical_disk(source) if source else None
    require(disk is not None and fstype not in RAM_FS,
            f"Backup destination {directory} is on RAM or unmounted storage "
            f"(source={source or 'none'}, fs={fstype or 'unknown'}); the backup would be "
            "lost on reboot. Mount a persistent backup target first (menu 'm'); backup aborted.")


BOOT_RETRY = 30.0
BOOT_RETRY_MAX = 300.0
BOOT_PROBE = {"note": "", "retry_at": 0.0, "stalls": 0}


def boot_probe(note="", stalled_at=None):
    # Every abandoned probe leaves a child stuck on the disk, so back off between attempts.
    stalls = BOOT_PROBE["stalls"] + 1 if stalled_at is not None else 0
    retry_at = 0.0 if stalled_at is None else stalled_at + min(BOOT_RETRY * 2 ** (stalls - 1), BOOT_RETRY_MAX)
    BOOT_PROBE.update(note=note, retry_at=retry_at, stalls=stalls)


def mount_boot_backup(fresh=False, clock=time.monotonic):
    # Writable mount point of the boot disk's backup partition, or None. Never waits on a
    # stick that enumerated but does not answer I/O: that is reported in BOOT_PROBE and
    # the stick is left alone until the retry time unless the caller asks for a fresh attempt.
    if not fresh and clock() < BOOT_PROBE["retry_at"]:
        return None
    part = None
    try:
        part = boot_backup_partition()
        if not part:
            boot_probe()
            return None
        existing = bounded(["findmnt", "-rn", "-S", part, "-o", "TARGET"]).stdout.strip()
        if existing:
            boot_probe()
            return existing if dir_writable(existing) else None
        print(f"Mounting boot-disk backup partition {part}...", flush=True)
        fstype = fstype_of(part)
        if not fstype:
            boot_probe(f"{part} has no recognisable filesystem")
            return None
        os.makedirs(BOOT_BACKUP_MOUNT, exist_ok=True)
        result = bounded(["mount", "-t", MOUNT_FS.get(fstype, fstype), part, BOOT_BACKUP_MOUNT], MOUNT_TIMEOUT)
    except Stalled as exc:
        boot_probe(f"{part or 'the boot disk'} is not answering ({exc})", clock())
        return None
    except (Refused, OSError, ValueError) as exc:
        # The stick can drop off the bus between two probes; that is a state to report, not an error.
        boot_probe(f"probing {part or 'the boot disk'} failed: {(str(exc).strip().splitlines() or ['unknown error'])[-1]}")
        return None
    if result.returncode != 0:
        reason = (result.stderr.strip().splitlines() or [f"mount exit {result.returncode}"])[-1]
        boot_probe(f"mounting {part} failed: {reason}")
        return None
    boot_probe()
    return BOOT_BACKUP_MOUNT if dir_writable(BOOT_BACKUP_MOUNT) else None


def backup_target_line(mount):
    if mount:
        return f"\nBackup target: {mount} (boot disk {BOOT_BACKUP_LABEL})"
    if BOOT_PROBE["note"]:
        return (f"\nBoot-disk backup partition unavailable: {BOOT_PROBE['note']}."
                "\nReplug the stick and press a key, or use 'm' to mount another target.")
    return "\nNo boot-disk backup partition; use 'm' to mount a target."


def write_backup_log(args, kind, result, error=None):
    # Append one audit entry to the boot-disk backup partition so a record survives
    # reboot even when the image itself went elsewhere. Best-effort: never fail the backup.
    mount = mount_boot_backup()
    if not mount:
        print("WARNING: Backup log not written: boot-disk backup partition unavailable.", flush=True)
        return
    entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
             "op": "backup", "kind": kind, "source": args.device,
             "dest": args.file, "result": result}
    if error is not None:
        entry["error"] = error
    if result == "ok":
        manifest = os.path.join(args.file, DISK_MANIFEST) if kind == "whole-disk" else args.file + SIDECAR
        entry["manifest"] = manifest
        try:
            meta = json.loads(read_text(manifest))
            if kind == "whole-disk":
                entry["sha256"] = meta.get("gpt_sha256")
                entry["disk_bytes"] = meta.get("disk_bytes")
                entry["partitions"] = len(meta.get("partitions", []))
            else:
                entry["sha256"] = meta.get("sha256")
                entry["device_size"] = meta.get("device_size", meta.get("bytes"))
                entry["used_bytes"] = meta.get("used_bytes", meta.get("bytes"))
        except (OSError, ValueError) as exc:
            entry["manifest_error"] = str(exc)
    line = json.dumps(entry, sort_keys=True) + "\n"
    try:
        dfd = os.open(mount, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            fd = os.open(BACKUP_LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
                         0o600, dir_fd=dfd)
            try:
                os.write(fd, line.encode("utf-8"))
                os.fsync(fd)
            finally:
                os.close(fd)
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError as exc:
        print(f"WARNING: Backup log not written: {exc}", flush=True)


DIAG_DIR = "arm64pe-diag"
DIAG_RUN = "/run/arm64pe-diag"
DIAG_MAX_RECORDS = 40000
DIAG_SKIP_BLOCK = ("loop", "ram", "zram", "nbd", "dm-", "md")
DIAG_INTEREST = re.compile(r"usb|xhci|dwc3|scsi|\bsd[a-z ]|typec|ucsi|phy|smmu|i/o error|tim(ed|e) ?out|reset|medium|disconnect",
                           re.IGNORECASE)


def sys_attr(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read().strip()
    except OSError:
        return None


def typec_ports(sys_root="/sys"):
    ports = {}
    for path in sorted(glob.glob(os.path.join(sys_root, "class/typec/*"))):
        fields = [f"{attr}={value}" for attr in ("orientation", "data_role", "power_role")
                  if (value := sys_attr(f"{path}/{attr}")) is not None]
        ports["typec " + os.path.basename(path)] = " ".join(fields) or "present"
    return ports


def hardware_state(sys_root="/sys", proc="/proc"):
    # Sysfs/procfs reads only, never device I/O: sampling must not disturb the buses it observes.
    state = typec_ports(sys_root)
    for path in sorted(glob.glob(os.path.join(sys_root, "bus/usb/devices/*"))):
        name = os.path.basename(path)
        if ":" in name:
            continue
        ident = ":".join(filter(None, (sys_attr(path + "/idVendor"), sys_attr(path + "/idProduct"))))
        state["usb " + name] = " ".join(filter(None, (
            ident, (sys_attr(path + "/speed") or "?") + "M", sys_attr(path + "/product"))))
    for path in sorted(glob.glob(os.path.join(sys_root, "block/*"))):
        name = os.path.basename(path)
        if name.startswith(DIAG_SKIP_BLOCK):
            continue
        parts = sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob(path + "/*/partition"))
        state["block " + name] = (f"sectors={sys_attr(path + '/size')} removable={sys_attr(path + '/removable')} "
                                  f"state={sys_attr(path + '/device/state')} parts={','.join(parts) or '-'}")
    for line in (sys_attr(os.path.join(proc, "modules")) or "").splitlines():
        state["module " + line.split()[0]] = "loaded"
    return state


def state_changes(old, new):
    lines = []
    for key in sorted(set(old) | set(new)):
        before, after = old.get(key), new.get(key)
        if before == after:
            continue
        if before is None:
            lines.append(f"+ {key}: {after}")
        elif after is None:
            lines.append(f"- {key} (was: {before})")
        else:
            lines.append(f"~ {key}: {before} -> {after}")
    return lines


def format_kmsg(record):
    # /dev/kmsg record: "prio,seq,usec,flags[,...];message\n" plus " KEY=value" continuation lines.
    head, _, body = record.partition(";")
    message = body.split("\n", 1)[0]
    try:
        usec = int(head.split(",")[2])
    except (IndexError, ValueError):
        return message
    return f"[{usec // 1000000:5d}.{usec % 1000000:06d}] {message}"


class DiagRecorder:
    """Boot evidence held in RAM until the boot-disk backup partition can take it."""

    def __init__(self, sys_root="/sys", proc="/proc", clock=time.monotonic):
        self.sys_root, self.proc, self.clock = sys_root, proc, clock
        self.kmsg, self.timeline, self.state = [], [], {}
        self.lost = self.dropped = 0
        self.dirty = False
        self.name = None

    def add_kmsg(self, line):
        if len(self.kmsg) < DIAG_MAX_RECORDS:
            self.kmsg.append(line)
            self.dirty = True
        else:
            self.dropped += 1

    def drain_kmsg(self, fd):
        while fd is not None:
            try:
                data = os.read(fd, 8192)
            except BlockingIOError:
                return
            except BrokenPipeError:
                self.lost += 1  # ring buffer overwrote records before we read them
                continue
            except OSError:
                return
            if not data:
                return
            self.add_kmsg(format_kmsg(data.decode("utf-8", "replace")))

    def sample(self):
        current = hardware_state(self.sys_root, self.proc)
        changes = state_changes(self.state, current)
        if changes:
            now = self.clock()
            self.timeline.extend(f"{now:9.2f} {line}" for line in changes)
            self.dirty = True
        self.state = current
        return changes

    def summary(self):
        lines = ["ARM64PE boot diagnostics", f"uptime: {self.clock():.2f}",
                 f"boot_id: {sys_attr(os.path.join(self.proc, 'sys/kernel/random/boot_id'))}",
                 f"kernel: {sys_attr(os.path.join(self.proc, 'sys/kernel/osrelease'))}",
                 f"cmdline: {sys_attr(os.path.join(self.proc, 'cmdline'))}",
                 f"kmsg: {len(self.kmsg)} records, {self.lost} lost, {self.dropped} dropped",
                 "== TIMELINE (uptime seconds; + appeared, - gone, ~ changed; modules omitted) =="]
        lines += [entry for entry in self.timeline if " module " not in entry]
        lines.append("== STATE NOW ==")
        lines += [f"{key}: {value}" for key, value in sorted(self.state.items()) if not key.startswith("module ")]
        return lines

    def highlights(self, limit=30):
        # What to photograph when the stick cannot take the full log.
        lines = [line for line in self.kmsg if DIAG_INTEREST.search(line)][-limit:]
        return [f"== LAST {len(lines)} USB/STORAGE KERNEL MESSAGES =="] + lines

    def report(self):
        lines = self.summary()
        lines.append("== MODULE LOAD ORDER ==")
        lines += [entry for entry in self.timeline if " module " in entry]
        lines.append("== DEFERRED PROBES ==")
        lines.append(sys_attr(os.path.join(self.sys_root, "kernel/debug/devices_deferred")) or "(none or debugfs unavailable)")
        lines.append("== KMSG ==")
        return "\n".join(lines + self.kmsg) + "\n"

    def persist(self):
        mount = mount_boot_backup()
        if not mount:
            return None
        directory = os.path.join(mount, DIAG_DIR)
        os.makedirs(directory, exist_ok=True)
        if self.name is None:
            numbers = [int(match.group(1)) for entry in os.listdir(directory)
                       if (match := re.match(r"boot-(\d+)\.txt", entry))]
            self.name = f"boot-{max(numbers, default=0) + 1:04d}.txt"
        path = os.path.join(directory, self.name)
        fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            write_all(fd, self.report().encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(path + ".tmp", path)
        dfd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
        self.dirty = False
        return path

    def save(self, run_dir=None):
        # Persistent copy when possible; the RAM summary and status are always refreshed for the menu.
        run_dir = run_dir or DIAG_RUN
        with contextlib.suppress(OSError):
            os.makedirs(run_dir, exist_ok=True)
            Path(run_dir, "summary.txt").write_text("\n".join(self.summary() + self.highlights()) + "\n",
                                                    encoding="utf-8")
        try:
            saved = self.persist()
            status = (f"saved {saved}" if saved else
                      f"NOT SAVED: {BOOT_PROBE['note'] or 'boot-disk backup partition unavailable'} (kept in RAM)")
        except (OSError, Refused) as exc:
            status = f"NOT SAVED: {exc} (kept in RAM)"
        status = f"{self.clock():.2f} {status}"
        with contextlib.suppress(OSError):
            Path(run_dir, "status.new").write_text(status + "\n", encoding="utf-8")
            os.replace(os.path.join(run_dir, "status.new"), os.path.join(run_dir, "status"))
        return status


def diag_daemon(run_dir=None):
    run_dir = run_dir or DIAG_RUN
    recorder = DiagRecorder()
    os.makedirs(run_dir, exist_ok=True)
    Path(run_dir, "pid").write_text(str(os.getpid()), encoding="utf-8")
    wanted = {"save": False, "stop": False}
    signal.signal(signal.SIGUSR1, lambda *_: wanted.update(save=True))
    signal.signal(signal.SIGTERM, lambda *_: wanted.update(save=True, stop=True))
    try:
        fd = os.open("/dev/kmsg", os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        fd = None
    started, next_save, sampled = recorder.clock(), 0.0, None
    while True:
        now = recorder.clock()
        recorder.drain_kmsg(fd)
        interval = 0.25 if now - started < 30 else 1.0
        if sampled is None or now - sampled >= interval:
            recorder.sample()
            sampled = now
        # Save the moment the boot disk can take it, then keep the copy fresh: a boot
        # that resets seconds after USB comes up must still leave its evidence behind.
        if wanted["save"] or (recorder.dirty and now >= next_save):
            recorder.save(run_dir)
            wanted["save"] = False
            next_save = now + (2.0 if recorder.dirty else 5.0 if now - started < 120 else 30.0)
        if wanted["stop"]:
            return
        select.select([fd] if fd is not None else [], [], [], interval)


def diag_pid(run_dir=None):
    run_dir = run_dir or DIAG_RUN
    try:
        pid = int(read_text(os.path.join(run_dir, "pid")))
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def diag_request(sig, run_dir=None, timeout=8.0):
    # Ask the recorder to save now (SIGUSR1) or save and exit (SIGTERM); wait for its status.
    run_dir = run_dir or DIAG_RUN
    pid = diag_pid(run_dir)
    if pid is None:
        return None
    status = os.path.join(run_dir, "status")
    before = sys_attr(status)
    os.kill(pid, sig)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = sys_attr(status)
        if current and current != before:
            return current
        time.sleep(0.1)
    return "recorder did not answer in time"


def diag(args):
    if getattr(args, "daemon", False):
        return diag_daemon()
    status = diag_request(signal.SIGUSR1)
    if status is None:
        recorder = DiagRecorder()
        for line in subprocess.run(["dmesg"], capture_output=True, text=True).stdout.splitlines():
            recorder.add_kmsg(line)
        recorder.sample()
        status = recorder.save()
    print(sys_attr(os.path.join(DIAG_RUN, "summary.txt")) or "No diagnostics collected.")
    print(f"\nRecorder: {status}", flush=True)


def mount_target(keys):
    entries = [n for n in device_entries() if n.get("type") == "part"]
    require(entries, "No partition found to mount as a backup target.")
    if keys:
        items = [(str(i), device_label(n), n["name"]) for i, n in enumerate(entries, 1)]
        dev = pick(items, "Mount which partition as a backup target? (read-write)", keys, back=True)
    else:
        print("\nMount a partition as a backup target (read-write):")
        for i, n in enumerate(entries, 1):
            print(f"  {i:>2}  {device_label(n)}")
        print("   b  [back to menu]")
        text = input("Partition number (b for menu, q to cancel): ").strip()
        if text.lower() == "b":
            raise BackToMenu()
        if text.lower() in ("q", ""):
            raise Refused("Mount cancelled.")
        index = int(text, 10)
        require(1 <= index <= len(entries), "Out of range; choose a listed number.")
        dev = entries[index - 1]["name"]
    probe = subprocess.run(["findmnt", "-rn", "-S", dev, "-o", "TARGET"],
                           capture_output=True, text=True)
    require(not probe.stdout.strip(), f"{dev} is already mounted at {probe.stdout.strip()}.")
    fstype = fstype_of(dev)
    require(fstype, f"Cannot detect a filesystem on {dev}; format it first (menu '6').")
    mnt = os.path.join("/mnt", os.path.basename(dev))
    os.makedirs(mnt, exist_ok=True)
    result = subprocess.run(["mount", "-t", MOUNT_FS.get(fstype, fstype), dev, mnt],
                            capture_output=True, text=True)
    require(result.returncode == 0, f"Mount failed: {result.stderr.strip()}")
    require(dir_writable(mnt), f"Mounted {dev} at {mnt} but it is read-only; cannot store backups there.")
    print(f"Mounted {dev} ({fstype}) at {mnt} [rw]. Use it as the backup destination (menu '3').")


def list_disks(args):
    print(run(["lsblk", "--bytes", "--paths", "--output",
               "NAME,MAJ:MIN,TYPE,SIZE,MODEL,SERIAL,FSTYPE,MOUNTPOINTS"], timeout=PROBE_TIMEOUT))


def inspect_device(args):
    device = Device(args.device)
    print(run(["lsblk", "--bytes", "--paths", "--output",
               "NAME,MAJ:MIN,TYPE,SIZE,MODEL,SERIAL,FSTYPE,MOUNTPOINTS", device.path], timeout=PROBE_TIMEOUT))
    print(f"Canonical device: {device.path}\nSysfs: {device.node.path}\n"
          f"Kind: {'whole disk' if device.whole_disk else 'partition'}\n"
          f"Bytes: {device.size}\nLogical sector: {device.sector_size}\nRead-only: {device.node.readonly}")
    try:
        device.topology.guard(device.number, writing=True)
        print("Topology/mount/swap preflight: eligible (rechecked and exclusively opened for actual operations).")
    except Refused as exc:
        print(f"Preflight: REFUSED: {exc}")


def positive(text):
    try:
        number = int(text, 10)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a positive decimal integer") from None
    if number <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def typecode(text):
    if not re.fullmatch(r"(?:[0-9a-fA-F]{4}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})", text):
        raise argparse.ArgumentTypeError("must be a four-digit GPT type code or GUID")
    return text


def partition_name(text):
    if len(text.encode("utf-16-le")) > 72 or (text and not text.isprintable()):
        raise argparse.ArgumentTypeError("GPT name must be printable and at most 36 UTF-16 code units")
    return text


def parser():
    root = argparse.ArgumentParser(
        prog="arm64pe", description="Linux disk rescue toolbox. No device is ever selected automatically.",
        epilog="No arguments opens the safe console menu. Requires Linux /proc and /sys, root for disk operations. "
               "Unmount all affected filesystems and disable swap first. Virtual/stacked/zoned targets (including loop, dm, md, zram), "
               "active holders, unsupported file backing storage, and overlapping image/target storage are refused. "
               "Even raw backup requires an idle source. Never run concurrent mount/partition/raw-writer tools. "
               "Checks use the current mount namespace plus kernel exclusive block opens. SHA256 detects corruption, "
               "not authenticity. Keep manifests with their images. No --yes option exists. "
               "Exact write action labels: RESTORE, RESTORE-DISK, GPT-INIT, GPT-ADD, GPT-DELETE, GPT-RESTORE, FORMAT-EXT4, FORMAT-FAT32. "
               "Confirmation is '<ACTION> <canonical-device>', typed interactively or supplied with --confirm. "
               "Memory-backed backup files (tmpfs/ramfs/rootfs) are lost at reboot; copy them to persistent storage.")
    sub = root.add_subparsers(dest="command")
    sub.add_parser("menu", help="open safe interactive menu (also the default)").set_defaults(func=menu)
    sub.add_parser("list", help="list disks/partitions, byte sizes, models, serials, filesystems and mounts").set_defaults(func=list_disks)
    p = sub.add_parser("inspect", help="inspect explicit block device and report safety eligibility")
    p.add_argument("device", metavar="DEVICE")
    p.set_defaults(func=inspect_device)
    p = sub.add_parser("backup", help="exclusive-create a partition image or whole-disk GPT bundle",
                       description="Read an idle block DEVICE into FILE, with FILE.manifest.json. "
                       "A whole GPT disk (512-byte sectors) becomes a directory bundle at FILE: GPT snapshot plus "
                       "per-partition partclone images (free blocks skipped, space reserved per partition by used blocks) "
                       "with raw fallback for unsupported filesystems. Partitions and non-GPT/4Kn disks stay single-file "
                       "images. Never overwrites files/symlinks/directories. --gzip applies only to single-file raw images. "
                       "No disk writes/confirmation.")
    p.add_argument("device", metavar="DEVICE")
    p.add_argument("file", metavar="FILE")
    p.add_argument("--gzip", action="store_true", help="write gzip data (choose e.g. disk.img.gz yourself)")
    p.set_defaults(func=backup)
    p = sub.add_parser("verify", help="verify a raw/gzip/partclone image or whole-disk directory bundle")
    p.add_argument("file", metavar="FILE", help="image with adjacent FILE.manifest.json, or a whole-disk bundle directory; no device needed")
    p.set_defaults(func=verify)
    p = sub.add_parser("restore", help="restore validated image or whole-disk bundle; action RESTORE / RESTORE-DISK",
                       description="Validate all of FILE against its manifest BEFORE any write. "
                       "A whole-disk bundle directory restores the GPT then every partition; action RESTORE-DISK "
                       "(--confirm 'RESTORE-DISK /canonical/device'), target disk bytes and sector size must match exactly. "
                       "Single-file images: target kind and logical sector size must match; whole disks match bytes exactly, "
                       "partitions may be larger (tail unchanged, no filesystem expansion). Action: RESTORE.")
    p.add_argument("file", metavar="FILE")
    p.add_argument("device", metavar="DEVICE")
    add_confirmation(p, "RESTORE")
    p.set_defaults(func=restore)
    gpt = sub.add_parser("gpt", help="GPT init/add/delete/backup/restore; all writes simulate first")
    gs = gpt.add_subparsers(dest="gpt_action", required=True)
    for action in ("init", "add", "delete"):
        p = gs.add_parser(action, help=f"{action} GPT; action GPT-{action.upper()}",
                          description=f"Action GPT-{action.upper()}. Whole disks only. Runs sgdisk --pretend and prints the plan first. "
                          "Existing GPT must be valid, and --backup FILE is mandatory before changing it. "
                          "No automatic MBR-to-GPT conversion. A failed kernel reread is an error, not success.")
        p.add_argument("device", metavar="DEVICE")
        p.add_argument("--backup", metavar="FILE", help="exclusive-create prechange GPT backup + FILE.manifest.json outside this disk")
        if action == "init":
            p.add_argument("--replace", action="store_true", help="explicitly permit replacing nonblank partitioning/data; existing GPT still requires --backup")
        else:
            p.add_argument("--number", type=positive, required=True, help="explicit GPT partition number (1-based)")
        if action == "add":
            p.add_argument("--start", type=positive, required=True, help="exact first logical sector (decimal LBA; choose suitable alignment, commonly 2048)")
            p.add_argument("--end", type=positive, required=True, help="last logical sector, inclusive (decimal LBA)")
            p.add_argument("--type", type=typecode, default="8300", help="GPT hex type/GUID (default: 8300 Linux filesystem; EF00 EFI system)")
            p.add_argument("--name", type=partition_name, default="", help="GPT partition name, at most 36 UTF-16 code units")
        add_confirmation(p, "GPT-" + action.upper())
        p.set_defaults(func=gpt_modify)
    p = gs.add_parser("backup", help="exclusive-create native sgdisk GPT backup and manifest (not partition data)")
    p.add_argument("device", metavar="DEVICE")
    p.add_argument("file", metavar="FILE")
    p.set_defaults(func=gpt_backup)
    p = gs.add_parser("restore", help="offline-validate and restore native GPT backup; action GPT-RESTORE",
                       description="Restore FILE + FILE.manifest.json created by 'gpt backup'. "
                       "Requires exact disk bytes and 512-byte logical sectors. Validates on an equally sized sparse "
                       "temporary file, then simulates on target. Does not restore partition contents. "
                       "An existing GPT requires a separate --backup FILE. Action: GPT-RESTORE.")
    p.add_argument("file", metavar="FILE")
    p.add_argument("device", metavar="DEVICE")
    p.add_argument("--backup", metavar="FILE", help="mandatory exclusive-create prechange backup for an existing GPT")
    add_confirmation(p, "GPT-RESTORE")
    p.set_defaults(func=gpt_restore)
    p = sub.add_parser("diag", help="show boot/USB diagnostics and save them to the boot-disk backup partition")
    p.add_argument("--daemon", action="store_true", help="record kernel log and hardware changes from boot (started by init)")
    p.set_defaults(func=diag)
    p = sub.add_parser("format", help="format an idle partition as ext4/FAT32; action FORMAT-EXT4 or FORMAT-FAT32")
    p.add_argument("filesystem", choices=("ext4", "fat32"))
    p.add_argument("device", metavar="DEVICE")
    p.add_argument("--label", help="filesystem label (ext4: 16 bytes; FAT32: 11 ASCII bytes)")
    add_confirmation(p, "FORMAT-EXT4 or FORMAT-FAT32 (according to filesystem)")
    p.set_defaults(func=format_partition)
    return root


def add_confirmation(p, action):
    p.add_argument("--confirm", metavar="'ACTION /canonical/device'",
                   help=f"exact confirmation instead of interactive typing; action label: {action}. "
                        "Use the resolved canonical DEVICE path, not an alias. No whitespace is stripped.")


def pause_screen(prompt, keys):
    # The menu redraws with a clear-screen; without a pause the output flashes and is
    # wiped before the user can read it. Hold until one key/line is consumed.
    print(prompt, flush=True)
    if keys:
        while poll_key(keys) is None:
            pass
    else:
        try:
            input()
        except EOFError:
            pass


def pause_error(message, keys):
    print(f"ERROR: {message}", flush=True)
    pause_screen("Press power/volume (or Enter) to continue...", keys)


def pause_done(keys):
    pause_screen("Press power/volume (or Enter) to return to the menu...", keys)


def menu(args=None):
    require(sys.stdin.isatty(), "Console menu requires a terminal. Use 'arm64pe --help' for noninteractive CLI usage.")
    cli = parser()
    keys = key_devices()
    menu_items = [
        ("1", "List disks (read-only)", "1"),
        ("2", "Inspect a device (read-only)", "2"),
        ("3", "Backup image (select source)", "3"),
        ("4", "Verify an image", "4"),
        ("5", "Restore an image", "5"),
        ("6", "GPT / format command console", "6"),
        ("m", "Mount a partition (backup target)", "m"),
        ("d", "Diagnostics (save boot/USB log)", "d"),
        ("s", "Interactive shell", "s"),
        ("r", "Reboot", "r"),
        ("p", "Power off", "p"),
        ("h", "Full CLI help", "h"),
        ("q", "Quit", "q"),
    ]
    try:
        while True:
            try:
                # Re-probed on every redraw: a stick that enumerates late or is replugged
                # must not leave a stale "no backup partition" title.
                target_line = backup_target_line(mount_boot_backup())
                if keys:
                    choice = pick(menu_items, "ARM64PE rescue console — nothing is selected automatically"
                                  + target_line, keys, cancel=False)
                else:
                    print("\nARM64PE rescue console — nothing is selected automatically"
                          + target_line + "\n"
                          "  1  List disks (read-only)\n  2  Inspect a device (read-only)\n"
                          "  3  Backup image (select source)\n  4  Verify an image\n"
                          "  5  Restore an image\n  6  GPT / format command console\n"
                          "  m  Mount a partition (backup target)\n"
                          "  d  Diagnostics (save boot/USB log)\n"
                          "  s  Interactive shell\n  r  Reboot\n  p  Power off\n"
                          "  h  Full CLI help\n  q  Quit")
                    choice = input("Choice: ").strip().lower()
                if choice in ("q", "quit"):
                    return
                if choice == "h":
                    cli.print_help()
                    pause_done(keys)
                    continue
                if choice == "s":
                    subprocess.call(["/bin/sh", "-i"])
                    print("\nShell exited; returning to menu.")
                    pause_done(keys)
                    continue
                if choice == "m":
                    mount_target(keys)
                    pause_done(keys)
                    continue
                if choice == "d":
                    diag(None)
                    pause_done(keys)
                    continue
                if choice == "r":
                    if ask_yesno("Reboot now? [y/N]: ", keys):
                        shutdown_system("reboot")
                    continue
                if choice == "p":
                    if ask_yesno("Power off now? [y/N]: ", keys):
                        shutdown_system("poweroff")
                    continue
                if choice == "1":
                    argv = ["list"]
                elif choice == "2":
                    device = pick_device("Inspect DEVICE (read-only)", keys) if keys else input("Explicit DEVICE: ")
                    argv = ["inspect", device]
                elif choice == "3":
                    source = select_source()
                    stamp = time.strftime('%Y%m%d-%H%M%S', time.gmtime())
                    # Force a fresh mount check right before backup; require_persistent_dest
                    # in backup() aborts if the destination is still RAM (no silent RAM writes).
                    backup_mount = mount_boot_backup(fresh=True)
                    start = backup_mount or "/mnt"
                    if is_whole_disk(source):
                        if keys:
                            auto = f"backup-{os.path.basename(source)}-{stamp}.disk"
                            dest = browse_file("New destination DIRECTORY (default: boot backup partition; [create])",
                                               keys, start=start, must_exist=False, auto_name=auto)
                        else:
                            dest = input("New destination DIRECTORY (whole-disk bundle): ")
                        argv = ["backup", source, dest]
                    else:
                        partclone = fstype_of(source) in PARTCLONE_FS
                        if keys:
                            auto = (f"backup-{os.path.basename(source)}-{stamp}"
                                    + (".img.zst" if partclone else ".img"))
                            dest = browse_file("New destination FILE (default: boot backup partition; [create])",
                                               keys, start=start, must_exist=False, auto_name=auto)
                        else:
                            dest = input("New destination FILE: ")
                        argv = ["backup", source, dest]
                        if not partclone and ask_yesno("Compress with gzip? [y/N]: ", keys):
                            argv.append("--gzip")
                elif choice == "4":
                    image = browse_file("Image FILE or directory bundle to verify", keys,
                                        must_exist=True, allow_dir=True) if keys else input("Image FILE: ")
                    argv = ["verify", image]
                elif choice == "5":
                    if keys:
                        image = browse_file("Source image FILE or directory bundle", keys,
                                            must_exist=True, allow_dir=True)
                        device = pick_device("Destination DEVICE (this WRITES)", keys)
                    else:
                        image = input("Source image FILE: ")
                        device = input("Destination DEVICE: ")
                    argv = ["restore", image, device]
                elif choice == "6":
                    print("Enter CLI arguments, e.g. gpt add --help or format --help. No shell is executed.")
                    argv = shlex.split(input("arm64pe "))
                    require(argv and argv[0] in ("gpt", "format"), "Only gpt/format commands are accepted here.")
                else:
                    print("Choose a listed option.")
                    continue
                parsed = cli.parse_args(argv)
                parsed.func(parsed)
                pause_done(keys)
            except SystemExit:
                continue
            except BackToMenu:
                continue
            except (EOFError, KeyboardInterrupt):
                print("\nCancelled; returning from menu.")
                return
            except (Refused, OSError, ValueError, KeyError, gzip.BadGzipFile, zlib.error) as exc:
                print(f"ERROR: {exc}", file=sys.stderr)
                pause_error(str(exc), keys)
    finally:
        close_keys(keys)


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if not args.command:
            menu()
        else:
            args.func(args)
        return 0
    except KeyboardInterrupt:
        print("Cancelled. If a write had started, inspect the target before use.", file=sys.stderr)
        return 130
    except (Refused, OSError, ValueError, KeyError, EOFError, zlib.error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
