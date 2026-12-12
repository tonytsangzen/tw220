#!/bin/bash
# 在 Debian 13 arm64 构建机内构建 TW220 用的 GRUB 2.14 aarch64-efi
# 前提：源码已解压到 $SRC（默认 /var/tmp/grub-2.14），且已装好 gcc/make/bison/flex/gettext/gawk/pkg-config/python3
# 用法：bash -lc 'bash $HOME/work/tw220/grub/build-scripts/build-grub.sh'
set -euo pipefail

SRC=${SRC:-/var/tmp/grub-2.14}
PREFIX=${PREFIX:-/var/tmp/grub-inst}
ROOT=${ROOT:-/var/tmp/grub-root}
CFG_IN=${CFG_IN:-$HOME/work/tw220/deploy/tw220-grub.cfg}
OUT=${OUT:-$HOME/work/tw220/grub/out}
JOBS=${JOBS:-$(nproc)}

# 需要的模块：
#  normal/linux   —— linux 命令（arm64 上加载 EFI-stub 内核）
#  fdt            —— devicetree 命令（把 FDT 挂进 EFI 配置表，TW220 必须）
#  chain          —— chainloader 命令（EL2/自研 EFI 载荷）
#  其余为菜单、shell、文件系统、终端
MODS="normal linux fdt chain search search_label search_fs_uuid part_gpt part_msdos fat ext2 all_video gfxterm gfxmenu font serial terminal test echo ls cat configfile reboot halt sleep date gzio xzio lzopio"

cd "$SRC"
# 关键：Debian 默认 awk 是 mawk，没有 asorti()，genmoddep.awk 会失败 → 必须用 gawk
AWK=/usr/bin/gawk ./configure --target=aarch64 --with-platform=efi \
    --disable-werror --prefix="$PREFIX"
make -j"$JOBS"
rm -rf "$ROOT"
make install DESTDIR="$ROOT"

BIN="$ROOT$PREFIX/bin"
LIBDIR="$ROOT$PREFIX/lib/grub/arm64-efi"
mkdir -p "$OUT"

# 1) 单文件 EFI（grub 本体 + 模块 + 内嵌引导头 deploy/tw220-grub.cfg），可直接放进 ESP / 用 MOK 私钥签名
"$BIN/grub-mkstandalone" --directory="$LIBDIR" -O arm64-efi --compress=xz \
    --modules="$MODS" -o "$OUT/grubaa64.efi" "boot/grub/grub.cfg=$CFG_IN"

# 2) grub-install 可用的完整工具链（bin + 501 个模块 + share）
tar -C "$ROOT$PREFIX" -czf "$OUT/grub-arm64-efi-toolchain.tar.gz" bin sbin lib/grub/arm64-efi share

ls -l "$OUT"
