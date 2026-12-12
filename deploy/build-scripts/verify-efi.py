#!/usr/bin/env python3
"""校验 EFI 镜像是否满足 TW220 固件 LoadImage 的要求：
  - IMAGE_FILE_RELOCS_STRIPPED(0x0001) 必须为 0
  - 必须有 BaseRelocationTable 数据目录（dir[5]），RVA 指向 .reloc 节且在 SizeOfImage 内
用法：python3 verify-efi.py <a.efi> [b.efi ...]
"""
import struct
import sys


def check(p):
    d = open(p, "rb").read()
    e = struct.unpack("<I", d[0x3c:0x40])[0]
    if d[e:e + 4] != b"PE\x00\x00":
        print("%-24s 不是 PE" % p.split("/")[-1])
        return False
    foff = e + 4
    ns = struct.unpack("<H", d[foff + 2:foff + 4])[0]
    ch = struct.unpack("<H", d[foff + 18:foff + 20])[0]
    opt = e + 24
    osz = struct.unpack("<H", d[foff + 16:foff + 18])[0]
    subsys = struct.unpack("<H", d[opt + 68:opt + 70])[0]
    sizeimg = struct.unpack("<I", d[opt + 56:opt + 60])[0]
    ddoff = opt + 112
    rva, sz = struct.unpack("<II", d[ddoff + 5 * 8:ddoff + 5 * 8 + 8])
    sh = e + 24 + osz
    reloc = None
    for i in range(ns):
        o = sh + i * 40
        nm = d[o:o + 8].rstrip(b"\x00").decode(errors="replace")
        vsize, va, rsize, roff = struct.unpack("<IIII", d[o + 8:o + 24])
        if nm == ".reloc":
            reloc = (va, vsize, rsize)
    ok = (ch & 1) == 0 and sz > 0 and reloc is not None and rva == reloc[0] and rva + sz <= sizeimg
    print("%-24s subsys=%-2d chars=0x%04x dir5=(0x%x,0x%x) .reloc=%-9s SizeOfImage=0x%x  %s"
          % (p.split("/")[-1], subsys, ch, rva, sz,
             ("VA=0x%x" % reloc[0]) if reloc else "NONE", sizeimg,
             "OK" if ok else "!!FAIL"))
    return ok


def main():
    res = [check(p) for p in sys.argv[1:]]
    sys.exit(0 if all(res) else 1)


if __name__ == "__main__":
    main()
