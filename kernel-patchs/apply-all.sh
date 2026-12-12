#!/bin/bash
# 在当前目录（7.2.12 源码树根）按序应用 TW220 补丁。
# 用法：./apply-all.sh [--with-el2]
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
WITH_EL2=0
[ "${1:-}" = "--with-el2" ] && WITH_EL2=1

while read -r p; do
	[ -z "$p" ] && continue
	echo "apply $p"
	patch -p1 -f < "$HERE/$p"
done < "$HERE/series"

if [ "$WITH_EL2" = 1 ]; then
	p="0009-arm64-dts-qcom-build-an-EL2-device-tree-for-the-Ntme.patch"
	echo "apply $p (EL2)"
	patch -p1 -f < "$HERE/$p"
fi

echo "--- sanity checks"
grep -q 'ntmer,tw220' drivers/firmware/qcom/qcom_scm.c && echo "ok qcom_scm allowlist"
grep -q 'sc8280xp-ntmer-tw220.dtb' arch/arm64/boot/dts/qcom/Makefile && echo "ok dtb target"
grep -q 'FBINFO_VIRTFB' drivers/gpu/drm/msm/msm_fbdev.c && echo "ok msm fbdev"
grep -q 'drm_sysfb_sync_fb_for_cpu' drivers/gpu/drm/sysfb/drm_sysfb_modeset.c && echo "ok sysfb shadow copy"
test -f drivers/gpu/drm/panel/panel-sharp-n1-rm69380.c && echo "ok panel driver"
grep -q 'writel(0xc0, phy->pll_base + REG_DSI_7nm_PHY_PLL_SYSTEM_MUXES)' drivers/gpu/drm/msm/dsi/phy/dsi_phy_7nm.c && echo "ok dsi 7nm pll bias mux"
grep -q 'qcom_pas_q6_start' drivers/remoteproc/qcom_q6v5_pas.c && echo "ok qcom_pas host Q6 boot"
grep -q 'a7 = QCOM_SCM_VMID_HLOS' drivers/firmware/qcom/qcom_scm-smc.c && echo "ok smc client id at EL2"
echo APPLY_OK
