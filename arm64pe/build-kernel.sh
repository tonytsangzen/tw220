#!/bin/bash
set -euo pipefail
BASE=$(cd -- "$(dirname -- "$0")" && pwd)
if [[ ${1:-} == --help || -z ${KERNEL_SRC:-} ]]; then
    printf '%s\n' 'Build on Linux with a clean ARM64 kernel source tree:' \
        '  KERNEL_SRC=/path/to/linux BUILD_DIR=/var/tmp/arm64pe-kernel bash build-kernel.sh' \
        'Optional: BASE_CONFIG=/path/to/config CROSS_COMPILE=aarch64-linux-gnu- JOBS=8' \
        'Outputs: Image, .config, DTBs, modules/ (pass to build.py --modules).' \
        'Supply a matched board-patched source and BASE_CONFIG for Q8B/TW220/gaokun3.' \
        'The stock base alone does not provide three-board display/DTB compatibility.' \
        'No source edits, package installs, signing, deployment or physical-disk writes.'
    [[ ${1:-} == --help ]] && exit 0
    exit 2
fi
[[ $(uname -s) == Linux ]] || { printf 'Run this build inside Linux.\n' >&2; exit 1; }
KERNEL_SRC=$(realpath "$KERNEL_SRC")
BUILD_DIR=${BUILD_DIR:-$BASE/out/kernel}
[[ ! -e $BUILD_DIR ]] || { printf 'BUILD_DIR must be a new directory.\n' >&2; exit 1; }
mkdir -p "$BUILD_DIR"
BUILD_DIR=$(realpath "$BUILD_DIR")
[[ -f $KERNEL_SRC/Makefile ]] || { printf 'Missing kernel source Makefile.\n' >&2; exit 1; }
export ARCH=arm64
if [[ $(uname -m) != aarch64 ]]; then export CROSS_COMPILE=${CROSS_COMPILE:-aarch64-linux-gnu-}; fi
if [[ -n ${BASE_CONFIG:-} ]]; then
    cp -- "$BASE_CONFIG" "$BUILD_DIR/.config"
else
    make -C "$KERNEL_SRC" O="$BUILD_DIR" defconfig
fi
"$KERNEL_SRC/scripts/kconfig/merge_config.sh" -m -O "$BUILD_DIR" "$BUILD_DIR/.config" "$BASE/kernel.config"
make -C "$KERNEL_SRC" O="$BUILD_DIR" olddefconfig
python3 - "$BUILD_DIR/.config" <<'PY'
import sys
from pathlib import Path
config = dict(line.split('=', 1) for line in Path(sys.argv[1]).read_text().splitlines() if line.startswith('CONFIG_') and '=' in line)
required = 'ARM64 EFI EFI_STUB ACPI OF BLK_DEV_INITRD RD_GZIP DEVTMPFS PROC_FS SYSFS TMPFS BINFMT_ELF BINFMT_SCRIPT EFI_PARTITION BLK_DEV_NVME USB_XHCI_HCD USB_DWC3_QCOM USB_STORAGE USB_HID VT_CONSOLE DRM_SIMPLEDRM FRAMEBUFFER_CONSOLE EXT4_FS VFAT_FS PCIE_QCOM PHY_QCOM_QMP_PCIE PHY_QCOM_QMP_COMBO PHY_QCOM_USB_SNPS_FEMTO_V2 PINCTRL_SC8280XP INTERCONNECT_QCOM_SC8280XP SC_GCC_8280XP QCOM_RPMH QCOM_RPMHPD ARM_SMMU'
missing = [key for key in required.split() if config.get('CONFIG_' + key) != 'y']
if missing:
    raise SystemExit('Required built-in options missing after dependency resolution: ' + ', '.join(missing))
board_io = 'REGULATOR_FIXED_VOLTAGE HWSPINLOCK_QCOM QCOM_SMEM SCSI BLK_DEV_SD SCSI_UFS_QCOM PHY_QCOM_QMP_UFS MMC_BLOCK MMC_SDHCI_MSM USB_XHCI_PLATFORM'
missing = [key for key in board_io.split() if config.get('CONFIG_' + key) != 'y']
if missing:
    raise SystemExit('Required board I/O providers missing after dependency resolution: ' + ', '.join(missing))
PY
make -C "$KERNEL_SRC" O="$BUILD_DIR" -j"${JOBS:-8}" Image dtbs modules
make -C "$KERNEL_SRC" O="$BUILD_DIR" INSTALL_MOD_PATH="$BUILD_DIR/modules" modules_install
printf '\nKernel: %s/arch/arm64/boot/Image\nConfig: %s/.config\nModules: %s/modules/lib/modules\n' "$BUILD_DIR" "$BUILD_DIR" "$BUILD_DIR"
