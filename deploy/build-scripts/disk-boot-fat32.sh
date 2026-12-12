#!/bin/bash
# 一次性迁移（2026-11-13）：BOOT ext4 → FAT32，EwokOS loader+payload 从 ESP 整体迁入 BOOT。
#
# 为什么：EwokOS 的 UEFI loader（read_file_sfs，machines/qcom/8gen3/efi/main.c）先在
# **自己被加载的卷**（LoadedImage->DeviceHandle）按 \q8b\ → \ → \EFI\BOOT\ 找 payload，
# 而它只认固件 SimpleFileSystem（FAT）。BOOT 改 FAT32 后，loader + payload 都放 BOOT，
# GRUB chainload BOOT:/EFI/EWOKOS/BOOTAA64.EFI 即可，ESP 不再放任何 EwokOS 文件。
#
# 安全顺序（任何时刻 payload 都至少存在一份）：
#   1. 检查前置（BOOT 还是 ext4 旧 UUID、ESP 有 /q8b、无挂载）
#   2. 暂存 BOOT 全部内容 + ESP /q8b + loader 到 VM /var/tmp，记录哈希
#   3. BOOT 重格 FAT32（卷 ID B007-2026，见 disk-layout.conf）
#   4. 铺回 linux/ + q8b/ + EFI/EWOKOS/ + README + sha256sums.txt，逐文件哈希比对
#   5. 刷新 GRUB EFI（两条 shim 链）+ 新菜单到 ESP；**这时才**删 ESP 的 /q8b 和 /EFI/EWOKOS
#   6. fsck.vfat + ESP 终检
#
# 用法: sudo bash $HOME/work/tw220/deploy/build-scripts/disk-boot-fat32.sh
set -euo pipefail
BASE="$(cd "$(dirname "$0")/../.." && pwd)"
. "$BASE/deploy/build-scripts/disk-common.sh"

DISK=$(find_disk) || { echo "ERROR: 找不到设备盘" >&2; exit 1; }
assert_512_lba "$DISK"
assert_no_mounts "$DISK"

N_ESP=$(part_by_name "$DISK" EFI)
N_BOOT=$(part_by_name "$DISK" BOOT)

echo "== 前置检查"
blkid "${DISK}${N_BOOT}" | grep -q 'b170ef3b-67e0-45eb-98ca-ba2348c93b46' \
    || { echo "ERROR: BOOT 不是预期的旧 ext4（UUID 不符），拒绝操作" >&2; exit 1; }
GRUB=$BASE/deploy/out/grubaa64.efi.signed
MENU=$BASE/deploy/tw220-grub-menu.cfg
[ -s "$GRUB" ] && [ -s "$MENU" ] || { echo "ERROR: 缺新 GRUB/菜单（先 build-grub-efi.sh）" >&2; exit 1; }

M="$MNT-mig"; rm -rf "$M"; mkdir -p "$M"/{esp,boot}
S=/var/tmp/tw220-boot-mig; rm -rf "$S"; mkdir -p "$S"/{boot,esp}
trap 'umount "$M/esp" "$M/boot" 2>/dev/null || true' EXIT

echo "== [1/6] 暂存 + 记录迁移前哈希"
mount -o ro "${DISK}${N_BOOT}" "$M/boot"
cp -r "$M/boot/linux" "$S/boot/linux"
umount "$M/boot"
mount -o ro "${DISK}${N_ESP}" "$M/esp"
[ -d "$M/esp/q8b" ] && [ -d "$M/esp/EFI/EWOKOS" ] \
    || { echo "ERROR: ESP 上没有 /q8b 或 /EFI/EWOKOS，数据源不对" >&2; exit 1; }
cp -r "$M/esp/q8b" "$S/esp/q8b"
cp -r "$M/esp/EFI/EWOKOS" "$S/esp/EFI_EWOKOS"
umount "$M/esp"
( cd "$S" && sha256sum boot/linux/Image boot/linux/sc8280xp-ntmer-tw220.dtb boot/linux/initrd.img \
    esp/EFI_EWOKOS/BOOTAA64.EFI esp/q8b/KERNEL.BIN esp/q8b/INITRAMFS.IMG ) > "$S/before.txt"

echo "== [2/6] BOOT 重格 FAT32（卷 ID $BOOT_FAT_UUID）"
mkfs.vfat -F 32 -n "$BOOT_LABEL" -i "$BOOT_FAT_UUID" "${DISK}${N_BOOT}"

echo "== [3/6] 铺回 BOOT"
mount "${DISK}${N_BOOT}" "$M/boot"
mkdir -p "$M/boot"/{linux,q8b,EFI/EWOKOS}
cp "$S/boot/linux/Image" "$S/boot/linux/initrd.img" "$S/boot/linux/sc8280xp-ntmer-tw220.dtb" "$M/boot/linux/"
cp "$S/esp/q8b/KERNEL.BIN" "$S/esp/q8b/INITRAMFS.IMG" "$M/boot/q8b/"
cp "$S/esp/EFI_EWOKOS/BOOTAA64.EFI" "$M/boot/EFI/EWOKOS/BOOTAA64.EFI"
cat > "$M/boot/README.txt" <<'EOF'
BOOT 分区（FAT32, 2G）—— ewokos/linux 共用的 kernel + initramfs + EwokOS 引导件
  linux/Image                     自编 7.2.12 内核（MOK 签名）
  linux/sc8280xp-ntmer-tw220.dtb  设备树
  linux/initrd.img                Recovery 用 initramfs（busybox + wifi，init=/init）
  EFI/EWOKOS/BOOTAA64.EFI         EwokOS 的 UEFI loader（MOK 签名）——GRUB chainload 它，
                                  它到**自己被加载的卷**按 \q8b\ → \ → \EFI\BOOT\ 找 payload
  q8b/KERNEL.BIN, q8b/INITRAMFS.IMG  EwokOS payload（loader 首选搜索路径 \q8b\）
BOOT 必须保持 FAT32：EwokOS loader 走固件 SimpleFileSystem，只认 FAT。
改任何文件后同步更新 sha256sums.txt（校验脚本会 -c）。
2026-11-13：本分区由 ext4 重格为 FAT32，EwokOS 文件自 ESP 迁入（原 /ewokos/ 目录
更名 /q8b/ 以匹配 loader 的搜索路径）。
EOF
( cd "$M/boot" && sha256sum linux/Image linux/sc8280xp-ntmer-tw220.dtb linux/initrd.img \
    EFI/EWOKOS/BOOTAA64.EFI q8b/KERNEL.BIN q8b/INITRAMFS.IMG > sha256sums.txt )
sync

echo "== [4/6] 逐文件哈希比对（迁移前 vs 迁移后）"
(
  cd "$M/boot"
  sha256sum linux/Image linux/sc8280xp-ntmer-tw220.dtb linux/initrd.img \
            EFI/EWOKOS/BOOTAA64.EFI q8b/KERNEL.BIN q8b/INITRAMFS.IMG
) > "$S/after.txt"
# before.txt 路径前缀 boot/ esp/…，归一成 BOOT 上的相对路径再比
sed -e 's|  boot/|  |' -e 's|  esp/q8b/|  q8b/|' \
    -e 's|  esp/EFI_EWOKOS/BOOTAA64.EFI|  EFI/EWOKOS/BOOTAA64.EFI|' \
    "$S/before.txt" | LC_ALL=C sort -k2 > "$S/before-norm.txt"
LC_ALL=C sort -k2 "$S/after.txt" -o "$S/after.txt"
if diff -u "$S/before-norm.txt" "$S/after.txt"; then
    echo "OK：6 个文件迁移前后逐字节一致"
else
    echo "ERROR: 哈希比对失败，中止（ESP 侧未动，数据仍在）" >&2
    exit 1
fi
umount "$M/boot"

echo "== [5/6] 刷 GRUB + 菜单，然后清理 ESP 的 EwokOS 文件"
mount "${DISK}${N_ESP}" "$M/esp"
cp "$GRUB" "$M/esp/EFI/Boot/grubaa64.efi"
cp "$GRUB" "$M/esp/EFI/tw220/grubaa64.efi"
cp "$MENU" "$M/esp/grub.cfg"
sync
rm -rf "$M/esp/q8b" "$M/esp/EFI/EWOKOS"
sync

echo "== [6/6] 终检（ESP 此刻仍挂着）"
chkf() { eval "$2" >/dev/null 2>&1 && echo "PASS  $1" || { echo "FAIL  $1" >&2; exit 1; }; }
chkf "fsck.vfat BOOT"          "fsck.vfat -vn ${DISK}${N_BOOT}"
chkf "BOOT 卷 ID = B007-2026"  "blkid ${DISK}${N_BOOT} | grep -q 'B007-2026'"
mount "${DISK}${N_BOOT}" "$M/boot"
if ( cd "$M/boot" && sha256sum -c sha256sums.txt ) >/dev/null 2>&1; then echo "PASS  BOOT sha256sums 自检"; else echo "FAIL  BOOT sha256sums 自检" >&2; umount "$M/boot"; exit 1; fi
umount "$M/boot"
chkf "ESP 无 /q8b"             "! [ -e $M/esp/q8b ]"
chkf "ESP 无 /EFI/EWOKOS"      "! [ -e $M/esp/EFI/EWOKOS ]"
chkf "ESP 菜单 = 新菜单"        "cmp -s $M/esp/grub.cfg $MENU"
chkf "ESP GRUB = 新签名 EFI"    "cmp -s $M/esp/EFI/tw220/grubaa64.efi $GRUB && cmp -s $M/esp/EFI/Boot/grubaa64.efi $GRUB"
umount "$M/esp"

cp "$S/before-norm.txt" "$BASE/deploy/out/boot-sha256.txt"
echo "== 迁移完成。BOOT=FAT32(B007-2026)，EwokOS loader+payload 已在 BOOT，ESP 已清空 EwokOS 文件。"
echo "   哈希基准: deploy/out/boot-sha256.txt；下一步建议跑 disk-backup.sh + disk-verify.sh 全量回归。"
