#!/usr/bin/env python3
"""GRUB 2.14 efidisk：容忍固件返回非法 Media.IoAlign（非 2 的幂）。

Qualcomm EDK2（TW220）给部分分区返回的 IoAlign 是垃圾值（实测 0x9D8Fxxxx），
GRUB 2.12+ 在 grub_efidisk_open() 里对非 2 的幂直接报
"invalid buffer alignment" 并拒绝打开该盘，导致 search --fs-uuid 找不到 ext4 根分区。

处理：
  * open 里不再硬失败，只打 debug 日志；
  * read/write 里遇到非 2 的幂时退化成 block_size 对齐（不会传给 grub_memalign）。
"""
import sys

PATH = "/var/tmp/grub-2.14/grub-core/disk/efi/efidisk.c"

OLD_OPEN = """  /* Ensure required buffer alignment is a power of two (or is zero). */
  if (m->io_align & (m->io_align - 1))
    return grub_error (GRUB_ERR_IO, "invalid buffer alignment %d", m->io_align);
"""

NEW_OPEN = """  /* Ensure required buffer alignment is a power of two (or is zero). */
  /* tw220: 个别 UEFI 实现（Qualcomm EDK2）会给出非 2 的幂的垃圾 IoAlign，
   * 原来这里直接返回错误会让整块盘打不开；改成只记日志，读路径再退化对齐。 */
  if (m->io_align & (m->io_align - 1))
    grub_dprintf ("efidisk", "bogus io_align %x, ignoring\\n", m->io_align);
"""

OLD_READ = """  if (bio->media->io_align < bio->media->block_size)
    io_align = bio->media->block_size;
  else
    io_align = bio->media->io_align;
"""

NEW_READ = """  if (bio->media->io_align & (bio->media->io_align - 1))
    io_align = bio->media->block_size;   /* tw220: 非 2 的幂视为无要求 */
  else if (bio->media->io_align < bio->media->block_size)
    io_align = bio->media->block_size;
  else
    io_align = bio->media->io_align;
"""


def main():
    s = open(PATH).read()
    changed = False
    if OLD_OPEN in s:
        s = s.replace(OLD_OPEN, NEW_OPEN, 1)
        changed = True
    elif "bogus io_align" not in s:
        print("open hunk not found", file=sys.stderr)
        return 1
    if OLD_READ in s:
        s = s.replace(OLD_READ, NEW_READ, 1)
        changed = True
    elif "非 2 的幂视为无要求" not in s:
        print("read hunk not found", file=sys.stderr)
        return 1
    if changed:
        open(PATH, "w").write(s)
        print("patched")
    else:
        print("already patched")
    return 0


if __name__ == "__main__":
    sys.exit(main())
