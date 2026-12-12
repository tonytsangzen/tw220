#!/bin/bash
# 组装 TW220 msm KMS 显示 + poweroff 修复 更新包（宿主侧运行）
#
# 用法：bash deploy/build-scripts/make-update-package.sh
# 产物：deploy/out/tw220-gpu-update-<date>.tar.gz（gitignored）
#
# 内核 Image 取 deploy/out/Image.kms47.signed —— #47（2026-11-20），含新面板驱动
#   （kernel-patchs/0003：先拉高 blen/blreg 再 reset + DCS）+ 009/010 + 011，MOK 签名。
# msm.ko.xz 取 deploy/out/msm-sysmux-minfix.ko.xz —— 含 kernel-patchs/0010
#   （7nm PHY 使能时补写 PLL bias mux，修右半屏冻结），已用内核模块密钥签名。
#   Image 与 msm.ko 必须成对更新：只换其一会黑屏或右半屏冻结。
# DTB 取 deploy/out/sc8280xp-ntmer-tw220.dtb —— 含 007 initrd 占位（当前产物，
#   见 deploy/README.md §15.5）；kernel/out 那份是旧的，不用。
set -euo pipefail

BASE="$(cd "$(dirname "$0")/../.." && pwd)"
DATE="$(date +%Y%m%d)"
PKG="tw220-gpu-update-$DATE"
OUT="$BASE/deploy/out"
STAGE="$OUT/$PKG"
UPT="$BASE/deploy/update-package"

IMG="$OUT/Image.kms47.signed"
MSM="$OUT/msm-sysmux-minfix.ko.xz"
DTB="$OUT/sc8280xp-ntmer-tw220.dtb"
MENU="$BASE/deploy/tw220-grub-menu.cfg"
FW="$BASE/firmware/qcom"

say() { printf '>> %s\n' "$*"; }

# ---- 源文件清单（缺一个就停）----
SRC_FILES=(
  "$IMG" "$MSM" "$DTB" "$MENU"
  "$FW/a660_sqe.fw" "$FW/a660_gmu.bin" "$FW/sc8280xp/Ntmer/tw220/qcdxkmsuc8280.mbn"
  "$BASE/deploy/tw220-gpu.service"
  "$UPT/update.sh" "$UPT/README.txt"
)
for f in "${SRC_FILES[@]}"; do
  [ -s "$f" ] || { echo "缺源文件：$f" >&2; exit 1; }
done

# ---- 1 暂存目录 ----
say "1/4 暂存产物 → $STAGE"
rm -rf "$STAGE"
mkdir -p "$STAGE/boot" "$STAGE/modules" "$STAGE/firmware" "$STAGE/userspace"
cp "$IMG"  "$STAGE/boot/Image"
cp "$DTB"  "$STAGE/boot/sc8280xp-ntmer-tw220.dtb"
cp "$MENU" "$STAGE/boot/grub.cfg"
cp "$MSM"  "$STAGE/modules/msm.ko.xz"
cp "$FW/a660_sqe.fw"  "$STAGE/firmware/a660_sqe.fw"
cp "$FW/a660_gmu.bin" "$STAGE/firmware/a660_gmu.bin"
cp "$FW/sc8280xp/Ntmer/tw220/qcdxkmsuc8280.mbn" "$STAGE/firmware/qcdxkmsuc8280.mbn"
cp "$BASE/deploy/tw220-gpu.service"   "$STAGE/userspace/tw220-gpu.service"
cp "$UPT/update.sh"  "$STAGE/update.sh"
cp "$UPT/README.txt" "$STAGE/README.txt"
chmod +x "$STAGE/update.sh"

# ---- 2 VERSION.txt ----
say "2/4 生成 VERSION.txt"
IMG_SHA="$(sha256sum "$IMG" | awk '{print $1}')"
DTB_SHA="$(sha256sum "$DTB" | awk '{print $1}')"
MSM_SHA="$(sha256sum "$MSM" | awk '{print $1}')"
{
  echo "package: $PKG"
  echo "built:   $(date '+%Y-%m-%d %H:%M:%S %z')"
  echo "target:  Ntmer TW220 (SC8280XP / Adreno 690), NVMe, kernel 7.2.12"
  echo
  echo "kernel Image (= Image.kms47.signed):"
  echo "  sha256: $IMG_SHA"
  echo "  内容:   #47，新面板驱动(DDIC 供电时序) + 009/010 + 011 poweroff(PSCI SYSTEM_OFF)"
  echo "msm.ko.xz (= msm-sysmux-minfix.ko.xz):"
  echo "  sha256: $MSM_SHA"
  echo "  内容:   7nm DSI PHY 使能时补写 PLL_SYSTEM_MUXES=0xc0（右半屏冻结修复）"
  echo "dtb:"
  echo "  sha256: $DTB_SHA"
  echo "  内容:   含 007 initrd 占位"
  echo
  echo "内核补丁: kernel-patchs/ 序列 0001-0008 + 0010"
} > "$STAGE/VERSION.txt"

# ---- 3 manifest（包内相对路径，不含 manifest 自身）----
say "3/4 生成 manifest.sha256"
( cd "$STAGE" && find boot modules firmware userspace update.sh README.txt VERSION.txt -type f | sort | xargs sha256sum > manifest.sha256 )

# ---- 4 打包 ----
say "4/4 打包 → $OUT/$PKG.tar.gz"
# COPYFILE_DISABLE=1 + --no-mac-metadata + --no-xattrs：禁止 macOS bsdtar 把
# xattr 存成 AppleDouble ._ 文件 / LIBARCHIVE.xattr 扩展头（否则 Linux 解包
# 多出 ._ 垃圾并对 com.apple.provenance 报警告）。
( cd "$OUT" && COPYFILE_DISABLE=1 tar --no-mac-metadata --no-xattrs -czf "$PKG.tar.gz" "$PKG" )
TARBALL="$OUT/$PKG.tar.gz"
say "完成："
ls -l "$TARBALL"
sha256sum "$TARBALL"
echo
say "包内清单："
tar tzf "$TARBALL"
echo
say "设备侧安装：tar xzf $PKG.tar.gz && cd $PKG && sudo bash update.sh --dry-run"