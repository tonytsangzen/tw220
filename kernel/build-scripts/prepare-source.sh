#!/bin/bash
# 在 VM 大小写敏感盘上解压源码 + 应用 TW220 补丁（补丁全部来自仓库 kernel-patchs/）
#
# 前置：
#   - /var/tmp/lsrc/usr/src/linux-source-7.2.tar.xz（Debian linux-source-7.2 deb 解包产物，
#     获取方式见 fetch-source.sh / README §7 步骤 1）
#   - 无需外部 q8b 目录：曾经从 q8b/robo-kala-ntmer-tw220/devicetree/ 取的 002/003，
#     现已合并进 kernel-patchs/0001、0002
#
# 用法（VM 内）：
#   bash prepare-source.sh              # 应用 0001-0008 + 0010（= 当前运行的内核）
#   WITH_EL2=1 bash prepare-source.sh   # 追加 0009（EL2 dtb，KVM 实验用）
set -eu
SRC=/var/tmp/linux-7.2.12
TW220_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
PATCHDIR="$TW220_ROOT/kernel-patchs"
CONFIG="$TW220_ROOT/kernel/config-7.2.12-arm64"
WITH_EL2=${WITH_EL2:-0}

rm -rf "$SRC" /var/tmp/kbuild
mkdir -p "$SRC"
tar -xf /var/tmp/lsrc/usr/src/linux-source-7.2.tar.xz --strip-components=1 -C "$SRC"
echo "extracted: $(ls "$SRC" | wc -l) entries, version: $(head -4 "$SRC/Makefile" | tail -3 | tr '\n' ' ')"

cd "$SRC"
# 补丁序列：0001 sc8280xp venus/videocc、0002 TW220 板级 dts、0003 Sharp N1 面板驱动、
# 0004 msm fbdev FBINFO_VIRTFB、0005 sysfb 影子拷贝 fence+缓存、0006 ath11k 稳定 MAC、
# 0007 qcom_scm allowlist、0008 PSCI 关机、0010 7nm DSI PHY PLL bias mux；0009 为可选的 EL2 dtb
if [ "$WITH_EL2" = 1 ]; then
	bash "$PATCHDIR/apply-all.sh" --with-el2
else
	bash "$PATCHDIR/apply-all.sh"
fi

# 配置：仓库里那份完整 .config（含 USB/DWC3 builtin、interconnect/RPMH regulator builtin、
# GOODIX_BERLIN_SPI 等全部改动）。build.sh 会在此基础上再关 DWARF/BTF。
if [ ! -f /var/tmp/arm64.config ]; then
	cp "$CONFIG" /var/tmp/arm64.config
	echo "config: installed /var/tmp/arm64.config ($(wc -l < /var/tmp/arm64.config) lines)"
else
	echo "config: /var/tmp/arm64.config 已存在，保留（删掉可回到仓库版本）"
fi

grep -n "ntmer,tw220" arch/arm64/boot/dts/qcom/Makefile arch/arm64/boot/dts/qcom/sc8280xp-ntmer-tw220.dts | head -3
ls -l include/uapi/linux/netfilter/xt_DSCP.h include/uapi/linux/netfilter/xt_dscp.h
echo PREPARE_OK
