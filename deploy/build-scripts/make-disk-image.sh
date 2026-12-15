#!/bin/bash
# 组装 TW220 CI 磁盘镜像：raw GPT .img → .img.xz（balenaEtcher 可直接刷 .img.xz）
#
# 在 arm64 构建机上以 root 跑。输入是各构建阶段的产物：
#   deploy/out/{grubaa64.efi.signed,Image,initrd.img}   （build-grub-efi / sign-efi / build-initramfs）
#   kernel/out/dtb-qcom/sc8280xp-ntmer-tw220.dtb        （build.sh）
#   sign/keys/MOK.der                                  （gen-mok-key.sh）
#   ROOTFS_TAR（默认 /var/tmp/ubuntu-2604-rootfs.tar.zst，40-package-rootfs.sh 产物）
#   SHIM_EFI / MM_EFI：shim 与 MokManager EFI（如 Ubuntu shim-signed 包解出的
#             usr/lib/shim/shimaa64.efi.signed.latest 与 mmaa64.efi，均 Canonical 签名）
#
# 布局与 disk-layout.conf 一致（5 分区，UUID 沿用）。EwokOS 启动已预置：菜单 Ewokos 项 +
# BOOT /q8b/ 与 /EFI/EWOKOS/ 目录 + EWOKOS 分区格式化就绪，用户装入 EwokOS loader/内核/
# 系统文件系统即可启动。RECOVERY 为空占位。菜单用 deploy/tw220-grub-menu-ci.cfg（EL1 默认）。
# LINUX 分区额外铺：仓库 firmware/（Ntmer 原厂固件等，linux-firmware 包没有的）
# + tw220-gpu.service（msm KMS 接管内屏）。
#
# 用法：sudo SHIM_EFI=<shim> MM_EFI=<mm> bash make-disk-image.sh [输出.img]
#   可选：IMAGE_SIZE_GB=27（默认；LINUX 拿剩余空间）、FORCE=1 覆盖已有输出、
#         ROOTFS_TAR / TC（grub 工具链，默认 /var/tmp/grub-tc）
set -euo pipefail

BASE="$(cd "$(dirname "$0")/../.." && pwd)"
. "$BASE/deploy/build-scripts/disk-layout.conf"

IMG_OUT=${1:-$BASE/deploy/out/tw220-disk.img}
IMAGE_SIZE_GB=${IMAGE_SIZE_GB:-27}
ROOTFS_TAR=${ROOTFS_TAR:-/var/tmp/ubuntu-2604-rootfs.tar.zst}
TC=${TC:-/var/tmp/grub-tc}
SHIM_EFI=${SHIM_EFI:?请设置 SHIM_EFI（shim EFI 文件路径）}
MM_EFI=${MM_EFI:?请设置 MM_EFI（MokManager EFI 文件路径）}
MENU="$BASE/deploy/tw220-grub-menu-ci.cfg"
MNT=/mnt/tw220-image

say() { printf '>> %s\n' "$*"; }
[ "$(id -u)" -eq 0 ] || { echo "需要 root（sudo）" >&2; exit 1; }

for f in "$SHIM_EFI" "$MM_EFI" "$MENU" "$ROOTFS_TAR" \
         "$BASE/deploy/out/grubaa64.efi.signed" "$BASE/deploy/out/Image" \
         "$BASE/deploy/out/initrd.img" \
         "$BASE/kernel/out/dtb-qcom/sc8280xp-ntmer-tw220.dtb" \
         "$BASE/sign/keys/MOK.der" "$TC/bin/grub-editenv"; do
  [ -s "$f" ] || { echo "缺输入: $f" >&2; exit 1; }
done
if [ -e "$IMG_OUT" ] && [ "${FORCE:-0}" != "1" ]; then
  echo "输出已存在: $IMG_OUT（要覆盖设 FORCE=1）" >&2; exit 1
fi
mkdir -p "$(dirname "$IMG_OUT")" "$MNT"

say "创建 ${IMAGE_SIZE_GB}G 稀疏镜像: $IMG_OUT"
truncate -s "${IMAGE_SIZE_GB}G" "$IMG_OUT"
LOOP=""
LOOP=$(losetup -fP --show "$IMG_OUT")
say "loop 设备: $LOOP"

cleanup() {
  for p in esp boot linux; do umount "$MNT/$p" 2>/dev/null || true; done
  umount /mnt/tw220-image-rec 2>/dev/null || true
  umount /mnt/tw220-image-ewok 2>/dev/null || true
  losetup -d "$LOOP" 2>/dev/null || true
}
trap cleanup EXIT

# ---- 分区几何（与 disk-init.sh 同一套算法；512B 扇区，MiB×2048）----
total_sect=$((IMAGE_SIZE_GB * 1024 * 1024 * 1024 / 512))
last_usable=$((total_sect - 34))
rec_sect=$((RECOVERY_SIZE_MIB * 2048))
p5_start=$((last_usable - rec_sect + 1))
p4_end=$((p5_start - 1))
p1_start=2048;            p1_end=$((p1_start + EFI_SIZE_MIB    * 2048 - 1))
p2_start=$((p1_end + 1)); p2_end=$((p2_start + BOOT_SIZE_MIB   * 2048 - 1))
p3_start=$((p2_end + 1)); p3_end=$((p3_start + EWOKOS_SIZE_MIB * 2048 - 1))
p4_start=$((p3_end + 1))
[ "$p4_end" -gt "$p4_start" ] || { echo "镜像太小，LINUX 分区放不下" >&2; exit 1; }

say "建 5 分区 GPT（UUID/类型码按 disk-layout.conf）"
sgdisk --zap-all "$LOOP"
sgdisk --new=1:$p1_start:$p1_end "$LOOP"
sgdisk --new=2:$p2_start:$p2_end "$LOOP"
sgdisk --new=3:$p3_start:$p3_end "$LOOP"
sgdisk --new=4:$p4_start:$p4_end "$LOOP"
sgdisk --new=5:$p5_start:$last_usable "$LOOP"
sgdisk --typecode=1:EF00 --change-name=1:EFI      --partition-guid=1:$EFI_PARTUUID      "$LOOP"
sgdisk --typecode=2:EA00 --change-name=2:BOOT     --partition-guid=2:$BOOT_PARTUUID     "$LOOP"
sgdisk --typecode=3:8305 --change-name=3:EWOKOS   --partition-guid=3:$EWOKOS_PARTUUID   "$LOOP"
sgdisk --typecode=4:8300 --change-name=4:LINUX    --partition-guid=4:$LINUX_PARTUUID    "$LOOP"
sgdisk --typecode=5:8300 --change-name=5:RECOVERY --partition-guid=5:$RECOVERY_PARTUUID "$LOOP"
blockdev --rereadpt "$LOOP"; sleep 1; partx -u "$LOOP" 2>/dev/null || true

say "格式化"
mkfs.vfat -F 32 -n "$EFI_LABEL" -i "$EFI_FAT_UUID" "${LOOP}p1"
mkfs.vfat -F 32 -n "$BOOT_LABEL" -i "$BOOT_FAT_UUID" "${LOOP}p2"
mkfs.ext3 -F -q                    -U "$EWOKOS_FS_UUID" "${LOOP}p3"
mkfs.ext4 -F -q -L "$LINUX_LABEL"  -U "$LINUX_FS_UUID"  "${LOOP}p4"
mkfs.vfat -F 32 -n "$RECOVERY_LABEL" -i "$RECOVERY_FAT_UUID" "${LOOP}p5"

mkdir -p "$MNT"/{esp,boot,linux}
mount "${LOOP}p1" "$MNT/esp"
mount "${LOOP}p2" "$MNT/boot"
mount "${LOOP}p4" "$MNT/linux"

say "铺 ESP（shim → GRUB → MOK 链 + CI 菜单 + grubenv）"
E="$MNT/esp"
for d in "$E/EFI/Boot" "$E/EFI/tw220" "$E/EFI/tw220-enroll"; do mkdir -p "$d"; done
cp "$SHIM_EFI" "$E/EFI/Boot/BOOTAA64.EFI"
cp "$BASE/deploy/out/grubaa64.efi.signed" "$E/EFI/Boot/grubaa64.efi"
cp "$MM_EFI"   "$E/EFI/Boot/mmaa64.efi"
cp "$SHIM_EFI" "$E/EFI/tw220/shimaa64.efi"
cp "$BASE/deploy/out/grubaa64.efi.signed" "$E/EFI/tw220/grubaa64.efi"
cp "$MM_EFI"   "$E/EFI/tw220/mmaa64.efi"
cp "$BASE/sign/keys/MOK.der" "$E/EFI/tw220/MOK.der"
# 首次 enroll：shim 同目录把 MokManager 冒充 grubaa64.efi
cp "$SHIM_EFI" "$E/EFI/tw220-enroll/shimaa64.efi"
cp "$MM_EFI"   "$E/EFI/tw220-enroll/grubaa64.efi"
cp "$MM_EFI"   "$E/mmaa64.efi"   # shim 验签失败时到 ESP 根找 MokManager
cp "$MENU"     "$E/grub.cfg"
"$TC/bin/grub-editenv" "$E/grubenv" create

say "铺 BOOT（内核/initrd/dtb + 哈希清单 + EwokOS 预置目录）"
B="$MNT/boot"
mkdir -p "$B/linux" "$B/q8b" "$B/EFI/EWOKOS"
cp "$BASE/deploy/out/Image"      "$B/linux/Image"
cp "$BASE/deploy/out/initrd.img" "$B/linux/initrd.img"
cp "$BASE/kernel/out/dtb-qcom/sc8280xp-ntmer-tw220.dtb" "$B/linux/sc8280xp-ntmer-tw220.dtb"
( cd "$B/linux" && sha256sum Image initrd.img sc8280xp-ntmer-tw220.dtb > ../sha256sums.txt )
cat > "$B/README.txt" <<'EOF'
TW220 BOOT 分区（FAT32，卷 ID B007-2026）
/linux/{Image,initrd.img,sc8280xp-ntmer-tw220.dtb}：EL1 内核 + 救援 initrd + dtb
Image 已用随镜像发布的 MOK 签名（MOK.der 在 ESP /EFI/tw220/）。

EwokOS 启动已预置（GRUB 菜单 Ewokos 项 + 本分区目录），装入以下文件即可启动：
  /EFI/EWOKOS/BOOTAA64.EFI   EwokOS UEFI loader（EwokOS 项目 machines/q8b/efi 构建，
                             Secure Boot 开启时需 MOK 签名：sbsign --key MOK.key --cert MOK.crt）
  /q8b/KERNEL.BIN            EwokOS 内核 payload
  /q8b/INITRAMFS.IMG         EwokOS initramfs payload
loader 只在自己被加载的卷（本分区）按 \q8b\ → \ → \EFI\BOOT\ 找 payload，勿放 ESP。
EwokOS 系统文件系统装到 EWOKOS 分区（p3，ext3，见该分区 README）。
EOF
cat > "$B/q8b/README.txt" <<'EOF'
放 EwokOS payload：KERNEL.BIN、INITRAMFS.IMG（EwokOS 项目构建产物）。
loader（/EFI/EWOKOS/BOOTAA64.EFI）按 \q8b\ 首选路径找这两个文件。
EOF
cat > "$B/EFI/EWOKOS/README.txt" <<'EOF'
放 EwokOS UEFI loader：BOOTAA64.EFI（EwokOS 项目 machines/q8b/efi 构建）。
Secure Boot 开启时需 MOK 签名（sbsign），否则固件拒绝加载。
GRUB 菜单 Ewokos 项 chainload 本文件。
EOF

say "铺 LINUX（rootfs + 固件 + tw220-gpu.service）"
L="$MNT/linux"
tar --numeric-owner --xattrs --xattrs-include='*' --acls -xpf "$ROOTFS_TAR" -C "$L"
# 仓库固件覆盖/补齐（Ubuntu linux-firmware 包没有 Ntmer/tw220 原厂件）
mkdir -p "$L/lib/firmware"
for d in qcom ath11k qca; do
  [ -d "$BASE/firmware/$d" ] && cp -a "$BASE/firmware/$d" "$L/lib/firmware/"
done
# msm KMS 接管服务（cmdline 里 modprobe.blacklist=msm 由它在 display-manager 前加载）
install -m 0644 "$BASE/deploy/tw220-gpu.service" "$L/etc/systemd/system/tw220-gpu.service"
mkdir -p "$L/etc/systemd/system/graphical.target.wants"
ln -sf /etc/systemd/system/tw220-gpu.service \
       "$L/etc/systemd/system/graphical.target.wants/tw220-gpu.service"
# 救援 initrd 无 wifi（WIFI=0），rescue shell 里联网需手工 modprobe + wpa_supplicant

say "EWOKOS 预置说明（分区已格式化 ext3，装系统文件系统即用）"
mkdir -p /mnt/tw220-image-ewok
mount "${LOOP}p3" /mnt/tw220-image-ewok
cat > /mnt/tw220-image-ewok/README.txt <<'EOF'
EWOKOS 系统分区（ext3，类型码 8305 = Linux root arm64，EwokOS sdfsd 按类型扫描挂 rootfs）。
已格式化就绪：把 EwokOS 系统文件系统整树铺进本分区即可（保留 lost+found）。
配合 BOOT 分区的 loader + payload（见 BOOT README.txt），GRUB 选 Ewokos 启动。
EOF
umount /mnt/tw220-image-ewok

say "RECOVERY 占位说明"
mkdir -p /mnt/tw220-image-rec
mount "${LOOP}p5" /mnt/tw220-image-rec
cat > /mnt/tw220-image-rec/README.txt <<'EOF'
RECOVERY 占位分区（FAT32，卷 ID 5EC0-2026）。CI 镜像不含离线恢复镜像。
填充方法（设备盘挂到 arm64 构建机后）：
  build-recovery-efi.sh → build-initramfs.sh → recovery-build.sh
并把主菜单 tw220-grub-menu.cfg 的 Recovery 子菜单拷进 ESP /grub.cfg。
EOF
umount /mnt/tw220-image-rec

sync
say "卸载 + fsck 自检"
for p in esp boot linux; do umount "$MNT/$p"; done
fsck.vfat -n "${LOOP}p1" && fsck.vfat -n "${LOOP}p2" && fsck.vfat -n "${LOOP}p5"
e2fsck -fy "${LOOP}p3" && e2fsck -fy "${LOOP}p4"
sgdisk -p "$LOOP"
losetup -d "$LOOP"
trap - EXIT

say "压缩（xz -T0，Etcher 可直接刷 .img.xz）"
# CI runner 磁盘紧张：LINUX 已铺完，压缩前可丢掉 rootfs tar（DROP_ROOTFS_TAR=1）
[ "${DROP_ROOTFS_TAR:-0}" = "1" ] && rm -f "$ROOTFS_TAR"
xz -T0 -f "$IMG_OUT"
sha256sum "$IMG_OUT.xz" | tee "$IMG_OUT.xz.sha256"
ls -l "$IMG_OUT.xz"
say "IMAGE_DONE $IMG_OUT.xz"