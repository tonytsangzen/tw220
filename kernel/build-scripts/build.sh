#!/bin/bash
# VM 内编译 arm64 内核（case-sensitive 源码树）
set -eu
SRC=/var/tmp/linux-7.2.12
BUILD=/var/tmp/kbuild
JOBS=${JOBS:-7}
mkdir -p "$BUILD"

if [ ! -f "$BUILD/.config" ]; then
  cp /var/tmp/arm64.config "$BUILD/.config"
  # 沿用 Debian arm64 配置，仅关闭 DWARF/BTF（避免 pahole 依赖、显著缩短构建时间）
  "$SRC/scripts/config" --file "$BUILD/.config" -d DEBUG_INFO -d DEBUG_INFO_BTF -d DEBUG_INFO_BTF_MODULES -e DEBUG_INFO_NONE
  make -C "$SRC" O="$BUILD" ARCH=arm64 olddefconfig
fi

echo "=== Image $(date -Is)"
time make -C "$SRC" O="$BUILD" ARCH=arm64 -j"$JOBS" Image
echo "=== dtbs $(date -Is)"
time make -C "$SRC" O="$BUILD" ARCH=arm64 -j"$JOBS" dtbs
echo "=== modules $(date -Is)"
time make -C "$SRC" O="$BUILD" ARCH=arm64 -j"$JOBS" modules
echo "=== BUILD_DONE $(date -Is)"
