#!/bin/bash
# VM 内编译 EL2 用的内核 Image 和 dtb —— 默认 "Linux" 菜单项经 slone.efi 启动的那一套
# （BOOT 分区的 /linux/Image-el2 + /linux/sc8280xp-ntmer-tw220-el2.dtb）。
#
# 与 build.sh 的差别只有 config-el2.fragment（TZMEM 走 SHM bridge）。模块不单独出：
# EL2 内核用的就是 EL1 内核那套 /lib/modules/7.2.12（同一源码树，真机已测能加载）。
# 所以内核源码或 config 变了，build.sh 和本脚本要一起重跑，两个 Image 一起换。
#
# 前提：prepare-source.sh 已准备好 /var/tmp/linux-7.2.12。EL2 dtb 需要 0009，源码树里
# 没有就在这里补打（只多一个 dtb 目标，不影响 build.sh 的产物）。
# 产物：deploy/out/Image-el2.signed（MOK 签名）、deploy/out/sc8280xp-ntmer-tw220-el2.dtb，
# 由 deploy/build-scripts/deploy-el2-default.sh 装机。
#
# 用法：bash $HOME/work/tw220/kernel/build-scripts/build-el2.sh
set -eu
SRC=/var/tmp/linux-7.2.12
BUILD=${BUILD:-/var/tmp/kbuild-el2}
JOBS=${JOBS:-7}
TW220_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
OUT=$TW220_ROOT/deploy/out
DTB=sc8280xp-ntmer-tw220-el2.dtb

cd "$SRC"
if ! grep -q 'sc8280xp-ntmer-tw220-el2-dtbs' arch/arm64/boot/dts/qcom/Makefile; then
	patch -p1 -f < "$TW220_ROOT"/kernel-patchs/0009-*.patch
fi

if [ ! -f "$BUILD/.config" ]; then
	mkdir -p "$BUILD"
	cp "$TW220_ROOT/kernel/config-7.2.12-arm64" "$BUILD/.config"
	# 与 build.sh 一致：关 DWARF/BTF
	scripts/config --file "$BUILD/.config" -d DEBUG_INFO -d DEBUG_INFO_BTF -d DEBUG_INFO_BTF_MODULES -e DEBUG_INFO_NONE
	ARCH=arm64 scripts/kconfig/merge_config.sh -m -O "$BUILD" "$BUILD/.config" "$TW220_ROOT/kernel/config-el2.fragment"
	make O="$BUILD" ARCH=arm64 olddefconfig
fi
grep -q '^CONFIG_QCOM_TZMEM_MODE_SHMBRIDGE=y' "$BUILD/.config" || {
	echo "ERROR: $BUILD/.config 里 SHM bridge 没生效" >&2; exit 1; }

echo "=== Image + $DTB $(date -Is)"
make O="$BUILD" ARCH=arm64 -j"$JOBS" Image "qcom/$DTB"

mkdir -p "$OUT"
cp "$BUILD/arch/arm64/boot/dts/qcom/$DTB" "$OUT/$DTB"
bash "$TW220_ROOT/sign/build-scripts/sign-efi.sh" "$BUILD/arch/arm64/boot/Image" "$OUT/Image-el2.signed" >/dev/null
sha256sum "$OUT/Image-el2.signed" "$OUT/$DTB"
echo "=== BUILD_EL2_OK $(date -Is)"
