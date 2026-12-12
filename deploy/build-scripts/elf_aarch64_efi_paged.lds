OUTPUT_FORMAT("elf64-littleaarch64", "elf64-littleaarch64", "elf64-littleaarch64")
OUTPUT_ARCH(aarch64)
ENTRY(_start)
/*
 * 与 gnu-efi 自带的 elf_aarch64_efi.lds 的差别：每个输出节按 4 KB 对齐，且 .text 从
 * 0x1000 开始。原因：TW220 的固件要求 PE 的每个段 VirtualAddress 是 SectionAlignment
 * 的整数倍（gnu-efi 原脚本让 .text 落在 VA 0、.dynamic 落在 0x80d0 这种非对齐位置，
 * 固件直接 LoadImage 失败）。
 *
 * 同时把 .rela.dyn/.rela.plt/.rela.got 丢弃，只保留 .rela.data —— 用 -fno-pic 链接后
 * 只剩 R_AARCH64_RELATIVE 这一类，由 elf2pe.py 转成 PE 的 DIR64 基址重定位。
 * .dynamic 保留但内容被清零（首项即 DT_NULL），使 crt0 的 _relocate 变成空操作，
 * 避免"固件重定位 + crt0 自重定位"双重应用。
 */
SECTIONS
{
  . = 0x1000;
  .text : {
    _text = .;
    *(.text.head)
    *(.text)
    *(.text.*)
    *(.gnu.linkonce.t.*)
    *(.srodata)
    *(.rodata*)
    . = ALIGN(16);
  }
  _etext = .;
  _text_size = . - _text;

  . = ALIGN(4096);
  .data : {
    _data = .;
    *(.sdata)
    *(.data)
    *(.data1)
    *(.data.*)
    *(.got.plt)
    *(.got)
    . = ALIGN(16);
    _bss = .;
    *(.sbss)
    *(.scommon)
    *(.dynbss)
    *(.bss)
    *(COMMON)
    . = ALIGN(16);
    _bss_end = .;
  }
  . = ALIGN(512);
  _edata = .;
  _data_size = . - _data;

  . = ALIGN(4096);
  .dynamic : { *(.dynamic) }
  .rela.data : { *(.rela.data) *(.rela.data*) }

  /DISCARD/ :
  {
    *(.rel.reloc)
    *(.eh_frame)
    *(.note.GNU-stack)
    *(.note.gnu.build-id)
    *(.comment)
    *(.dynsym)
    *(.dynstr)
    *(.rela.dyn)
    *(.rela.plt)
    *(.rela.got)
    *(.interp)
    *(.hash)
    *(.gnu.hash)
  }
}
