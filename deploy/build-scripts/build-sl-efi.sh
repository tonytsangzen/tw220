#!/bin/bash
# 构建 TW220 上要在固件 LoadImage 里能装的 EFI 镜像
#
# 背景：gnu-efi 的 aarch64 产物（objcopy --target efi-app-aarch64）段不按 4 KB 对齐、
# .text 落在 VA 0、FileAlignment 只有 0x200，TW220 的固件直接 "cannot load image"。
# 能装的 GRUB / MokManager 都是 SectionAlignment = FileAlignment = SizeOfHeaders =
# 0x1000、段首页对齐。所以这里走自建的链接脚本 + PE 打包器：
#
#   elf_aarch64_efi_paged.lds  .text 从 0x1000 起，每个段 4 KB 对齐
#   elf2pe.py                  按 PE 规则重排（1:1 复用 ELF 的 VMA），生成
#                              .reloc（把 R_AARCH64_RELATIVE 转成 DIR64）、
#                              并把 .dynamic 清零让 crt0 的 _relocate 变成空操作
#                              （重定位只由固件按 PE 表做一次，不双重应用）
#   sign-efi.sh                MOK 签名（Secure Boot 开启，必须）
#
# 覆盖三个镜像：
#   slboot.efi   装 slbounce 驱动再交棒 GRUB
#   slone.efi    EL2 单入口：装驱动 + 载内核/dtb + 启动（生产默认项）
#   slbounce.efi 上游 Secure Launch 驱动（subsystem 12）
#
# 用法：
#   bash $HOME/work/tw220/deploy/build-scripts/build-sl-efi.sh
set -eu

TW220_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
SLBOUNCE=${SLBOUNCE_DIR:-$TW220_ROOT/.buildlog/slbounce}
GNUEFI=$SLBOUNCE/external/gnu-efi
SRCDIR=$TW220_ROOT/deploy/slboot
OUT=$SRCDIR/out
S=$TW220_ROOT/deploy/build-scripts
LDS=$S/elf_aarch64_efi_paged.lds
ARCH=aarch64
CROSS=aarch64-linux-gnu-
mkdir -p "$OUT"

[ -f "$GNUEFI/$ARCH/lib/libefi.a" ] || make -C "$GNUEFI" ARCH=$ARCH CROSS_COMPILE=$CROSS lib gnuefi

# ELF -> 合规 PE
to_efi()
{
	local elf=$1 subsys=$2 efi=$3
	python3 "$S/elf2pe.py" "$elf" "$efi" "$subsys"
	python3 "$S/verify-efi.py" "$efi"
}

build_own()
{
	local name=$1
	${CROSS}gcc \
		-I"$GNUEFI/inc" -I"$GNUEFI/inc/$ARCH" -I"$GNUEFI/inc/protocol" \
		-fno-pic -fshort-wchar -fno-stack-protector -ffreestanding \
		-DGNU_EFI_USE_MS_ABI -mstrict-align \
		-Wl,--no-wchar-size-warning -Wl,--defsym=EFI_SUBSYSTEM=10 \
		-Wl,--exclude-libs,ALL \
		-e _start -nostdlib -shared -Wl,-Bsymbolic \
		-L"$GNUEFI/$ARCH/lib" -L"$GNUEFI/$ARCH/gnuefi" \
		-T"$LDS" \
		"$GNUEFI/$ARCH/gnuefi/crt0-efi-$ARCH.o" "$SRCDIR/$name.c" \
		-lefi -lgnuefi \
		-o "$OUT/$name.elf" 2>&1 | grep -v 'LOAD segment with RWX' || true
	to_efi "$OUT/$name.elf" 10 "$OUT/$name.efi"
}

build_own slboot
build_own slone

# 上游 slbounce：Makefile 已改成 -fno-pic + paged lds + -e _start，这里只取 .so
make -C "$SLBOUNCE" >/dev/null
to_efi "$SLBOUNCE/out/slbounce.so" 12 "$OUT/slbounce.efi"

for n in slboot slone slbounce; do
	bash "$TW220_ROOT/sign/build-scripts/sign-efi.sh" "$OUT/$n.efi" "$OUT/$n.signed.efi" >/dev/null
	python3 "$S/verify-efi.py" "$OUT/$n.signed.efi"
done

echo "=== 产物 ==="
ls -l "$OUT"/*.signed.efi
echo BUILD_SL_EFI_OK
