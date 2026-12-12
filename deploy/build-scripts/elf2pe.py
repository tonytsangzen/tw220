#!/usr/bin/env python3
"""把 gnu-efi 风格的 aarch64 ELF 直接打包成 TW220 固件能装的 PE32+ 镜像。

为什么不用 objcopy：`objcopy --target efi-app-aarch64` 的产物段不按 4 KB 对齐
（.text VA 0、.dynamic 落在 0x80d0），FileAlignment 也只有 0x200，TW220 的固件对这种
布局直接 LoadImage 失败。能装的 GRUB / MokManager 都是 SectionAlignment =
FileAlignment = SizeOfHeaders = 0x1000、段首页对齐。

打包规则：
  - PE 头占用 RVA 0 .. 0x1000（SizeOfHeaders=0x1000）
  - 段按 ELF 的 VMA 原样落到 PE（lds 已保证 4 KB 对齐），文件数据也按 0x1000 对齐
  - .text → CODE|EXEC|READ，.data → INIT_DATA|READ|WRITE，.dynamic → READ|INIT
  - .dynamic 的内容清零（首项即 DT_NULL）：crt0 的 _relocate 会立刻返回，
    重定位完全交给 PE 的基址重定位表
  - .reloc 由 ELF 的 .rela.data 里 R_AARCH64_RELATIVE 条目生成 DIR64 块
  - Characteristics=0x0206（同 MokManager），不带 RELOCS_STRIPPED

用法：python3 elf2pe.py <in.elf> <out.efi> <subsystem>
"""
import struct
import sys

IMAGE_REL_BASED_DIR64 = 10
R_AARCH64_RELATIVE = 1027

SEC_CH = {
    ".text": 0x60000020,       # CODE | MEM_EXECUTE | MEM_READ
    ".data": 0xC0000040,       # INITIALIZED_DATA | MEM_READ | MEM_WRITE
    ".dynamic": 0x40000040,    # INITIALIZED_DATA | MEM_READ
    ".reloc": 0x42000040,      # INITIALIZED_DATA | MEM_READ | MEM_DISCARDABLE
}


def elf_sections(d):
    shoff = struct.unpack("<Q", d[0x28:0x30])[0]
    shentsize = struct.unpack("<H", d[0x3a:0x3c])[0]
    shnum = struct.unpack("<H", d[0x3c:0x3e])[0]
    shstrndx = struct.unpack("<H", d[0x3e:0x40])[0]
    raw = []
    for i in range(shnum):
        o = shoff + i * shentsize
        nameoff, stype, flags, addr, off, size, link, info, align, entsize = struct.unpack(
            "<IIQQQQIIQQ", d[o:o + 64])
        raw.append(dict(nameoff=nameoff, type=stype, addr=addr, off=off, size=size,
                        entsize=entsize, link=link, info=info))
    shstr = raw[shstrndx]

    def nm(o):
        s = d[shstr["off"] + o:]
        return s[:s.index(b"\x00")].decode()

    for s in raw:
        s["name"] = nm(s["nameoff"])
    return raw


def build_reloc(secs):
    pages = {}
    for s in secs:
        if s["type"] != 4 or not s["name"].startswith(".rela"):
            continue
        entsize = s["entsize"] or 24
        for k in range(s["size"] // entsize):
            o = s["off"] + k * entsize
            r_offset, r_info, _addend = struct.unpack("<QQq", d_elf[o:o + 24])
            rtype = r_info & 0xffffffff
            if rtype == R_AARCH64_RELATIVE:
                pages.setdefault(r_offset & ~0xfff, []).append(r_offset & 0xfff)
            elif rtype != 0:
                raise SystemExit("不支持的 ELF 重定位类型 %d @0x%x" % (rtype, r_offset))
    blob = b""
    for page in sorted(pages):
        offs = sorted(pages[page])
        entries = [(IMAGE_REL_BASED_DIR64 << 12) | o for o in offs] + [0]
        blob += struct.pack("<II", page, 8 + 2 * len(entries))
        blob += b"".join(struct.pack("<H", e) for e in entries)
    return blob


def entry_point(d, secs):
    """优先用符号表里已定义的 _start；否则退回 ELF 的 e_entry。

    为什么要查符号表：crt0 里既有一个 LOCAL 的 `_start`（真正入口，0x1000 之后，
    因 `.align 12` 落在下一页），又因为 `.text.head` 里的 PE 头引用而留下一个 UND 的
    `_start`；`-e _start` 会挑到 UND 那个，e_entry 就成了 0。
    """
    for s in secs:
        if s["type"] != 2:              # SHT_SYMTAB
            continue
        strtab = secs[s["link"]] if s["link"] < len(secs) else None
        if not strtab:
            continue
        n = s["size"] // 24
        for k in range(n):
            o = s["off"] + k * 24
            nameoff, info, other, shndx, value, size = struct.unpack("<IBBHQQ", d[o:o + 24])
            if shndx == 0:              # UND
                continue
            nm = d[strtab["off"] + nameoff:]
            nm = nm[:nm.index(b"\x00")].decode(errors="replace")
            if nm == "_start":
                return value
    return struct.unpack("<Q", d[0x18:0x20])[0]


def main():
    global d_elf
    src, dst, subsys = sys.argv[1], sys.argv[2], int(sys.argv[3])
    d_elf = open(src, "rb").read()
    assert d_elf[:4] == b"\x7fELF" and d_elf[4] == 2, "不是 ELF64"
    secs = elf_sections(d_elf)
    entry = entry_point(d_elf, secs)

    reloc = build_reloc(secs)

    # PE 里要保留的节，按 VA 顺序
    wanted = [s for s in secs
              if s["name"] in (".text", ".data", ".dynamic") and s["size"]]
    wanted.sort(key=lambda s: s["addr"])
    pe_secs = []
    for s in wanted:
        data = d_elf[s["off"]:s["off"] + s["size"]]
        if s["name"] == ".dynamic":
            data = b"\x00" * len(data)          # 首项 DT_NULL -> crt0 不再重定位
        pe_secs.append(dict(name=s["name"], va=s["addr"], data=data))
    pe_secs.append(dict(name=".reloc", va=None, data=reloc))

    file_align = 0x1000
    sec_align = 0x1000
    size_hdrs = 0x1000

    def align(v, a):
        return (v + a - 1) & ~(a - 1)

    # 布局
    last = max(s["va"] + align(len(s["data"]), 1) for s in pe_secs if s["va"] is not None)
    reloc_va = align(last, sec_align)
    pe_secs[-1]["va"] = reloc_va
    size_img = align(reloc_va + len(reloc), sec_align)

    # 头
    hdr = bytearray(size_hdrs)
    hdr[0:2] = b"MZ"
    struct.pack_into("<I", hdr, 0x3c, 0x40)
    hdr[0x40:0x44] = b"PE\x00\x00"
    coff = dict(machine=0xaa64, nsect=len(pe_secs), ts=0, psym=0, nsym=0,
                sizeopt=0xf0, chars=0x0206)
    struct.pack_into("<HHIIIHH", hdr, 0x44,
                     coff["machine"], coff["nsect"], coff["ts"], coff["psym"],
                     coff["nsym"], coff["sizeopt"], coff["chars"])
    opt = 0x44 + 20
    text_raw = align(len(pe_secs[0]["data"]), file_align)
    init_raw = sum(align(len(s["data"]), file_align) for s in pe_secs[1:])
    struct.pack_into("<HBBIIIII", hdr, opt, 0x20b, 0, 0,
                     text_raw, init_raw, 0, entry, pe_secs[0]["va"])
    struct.pack_into("<QIIHHHHHHIIIIHH", hdr, opt + 24, 0, sec_align, file_align,
                     0, 0, 0, 0, 0, 0, 0, size_img, size_hdrs, 0, subsys, 0)
    struct.pack_into("<QQQQII", hdr, opt + 72, 0, 0, 0, 0, 0, 16)   # stack/heap 0
    dirs = opt + 112
    struct.pack_into("<II", hdr, dirs + 5 * 8, reloc_va, len(reloc))

    # 段表
    st = opt + 0xf0
    raw_off = size_hdrs
    body = bytearray()
    for i, s in enumerate(pe_secs):
        name = s["name"].encode()[:8]
        vsize = len(s["data"])
        raw_size = align(vsize, file_align)
        struct.pack_into("<8sIIII", hdr, st + i * 40, name, vsize, s["va"],
                         raw_size, raw_off)
        struct.pack_into("<IIHHI", hdr, st + i * 40 + 24, 0, 0, 0, 0,
                         SEC_CH.get(s["name"], 0x40000040))
        body += s["data"] + b"\x00" * (raw_size - vsize)
        raw_off += raw_size

    open(dst, "wb").write(bytes(hdr) + bytes(body))
    print("%s: entry=0x%x sections=%d reloc=VA0x%x(%dB) SizeOfImage=0x%x 文件=%dB"
          % (dst.split("/")[-1], entry, len(pe_secs), reloc_va, len(reloc), size_img,
             size_hdrs + len(body)))


if __name__ == "__main__":
    main()
