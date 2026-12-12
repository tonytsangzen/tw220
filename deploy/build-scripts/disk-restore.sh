#!/bin/bash
# 阶段 C（恢复）：把备份内容按白名单铺回新分区，刷入新 GRUB/菜单，放安装器 payload。
# 前置：阶段 B 已完成（新 5 分区）、build-grub-efi.sh 已产出 deploy/out/grubaa64.efi.signed。
#
# 分区内容映射（2026-11-13 BOOT 改 FAT32、EwokOS 整体迁入 BOOT 之后）：
#   ESP(p1)      ← 白名单：shim/GRUB/MokManager/MOK.der + 新 /grub.cfg
#                  **不进**：EFI/Microsoft、bootaa64.efi.winbak、Persisted_Capsules.bin、
#                  System Volume Information、/q8b、/EFI/EWOKOS（已迁 BOOT）、旧内核文件
#   BOOT(p2,FAT32) ← /linux/{Image,initrd.img,dtb} + /q8b/{KERNEL.BIN,INITRAMFS.IMG}
#                  + /EFI/EWOKOS/BOOTAA64.EFI（EwokOS loader——它只读自己所在的 FAT 卷）
#                  + README.txt + sha256sums.txt
#   EWOKOS(p3)   ← 全量
#   LINUX(p4)    ← 全量（PARTUUID/fs UUID 已沿用，fstab 免改）
#   RECOVERY(p5) ← 全量（Debian 安装器 payload）
#
# 用法: sudo bash $HOME/work/tw220/deploy/build-scripts/disk-restore.sh
set -euo pipefail
BASE="$(cd "$(dirname "$0")/../.." && pwd)"
. "$BASE/deploy/build-scripts/disk-common.sh"

DISK=$(find_disk) || { echo "ERROR: 找不到设备盘" >&2; exit 1; }
assert_512_lba "$DISK"
assert_no_mounts "$DISK"

N_ESP=$(part_by_name "$DISK" EFI)
N_BOOT=$(part_by_name "$DISK" BOOT)
N_EWK=$(part_by_name "$DISK" EWOKOS)
N_LNX=$(part_by_name "$DISK" LINUX)
N_REC=$(part_by_name "$DISK" RECOVERY)

echo "== 确认备份与构建产物"
for f in esp.tar.gz boot.tar.gz ewokos.tar.gz rootfs.tar.gz recovery.tar.gz; do
    [ -s "$BACKUP_DIR/$f" ] || { echo "ERROR: 缺 $BACKUP_DIR/$f" >&2; exit 1; }
done
GRUB_SIGNED=$BASE/deploy/out/grubaa64.efi.signed
MENU=$BASE/deploy/tw220-grub-menu.cfg
[ -s "$GRUB_SIGNED" ] || { echo "ERROR: 缺 $GRUB_SIGNED —— 先跑 build-grub-efi.sh" >&2; exit 1; }
[ -s "$MENU" ] || { echo "ERROR: 缺 $MENU" >&2; exit 1; }

rm -rf "$MNT"; mkdir -p "$MNT"/{esp,boot,ewokos,linux,recovery}
mount "${DISK}${N_ESP}"  "$MNT/esp"
mount "${DISK}${N_BOOT}" "$MNT/boot"
mount "${DISK}${N_EWK}"  "$MNT/ewokos"
mount "${DISK}${N_LNX}"  "$MNT/linux"
mount "${DISK}${N_REC}"  "$MNT/recovery"
trap 'umount_all' EXIT

echo "== [1/5] ESP 白名单恢复"
STAGE=/var/tmp/tw220-stage; rm -rf "$STAGE"; mkdir -p "$STAGE"/{esp,boot}
tar -xzf "$BACKUP_DIR/esp.tar.gz" -C "$STAGE/esp"
mkdir -p "$MNT/esp"/EFI/{Boot,tw220,tw220-enroll}
cp "$STAGE/esp/EFI/Boot/BOOTAA64.EFI" "$STAGE/esp/EFI/Boot/mmaa64.efi" "$MNT/esp/EFI/Boot/"  # shim + MokManager
cp "$STAGE/esp/EFI/tw220/shimaa64.efi" "$STAGE/esp/EFI/tw220/mmaa64.efi" "$STAGE/esp/EFI/tw220/MOK.der" "$MNT/esp/EFI/tw220/"
cp "$STAGE/esp/EFI/tw220-enroll/shimaa64.efi" "$STAGE/esp/EFI/tw220-enroll/grubaa64.efi" "$MNT/esp/EFI/tw220-enroll/"
cp "$STAGE/esp/mmaa64.efi" "$MNT/esp/"                                                       # shim 失败兜底查找位
cp "$GRUB_SIGNED" "$MNT/esp/EFI/Boot/grubaa64.efi"                                           # 新 GRUB：两条 shim 链同文件
cp "$GRUB_SIGNED" "$MNT/esp/EFI/tw220/grubaa64.efi"
cp "$MENU"        "$MNT/esp/grub.cfg"                                                        # 新菜单（BOOT 分区路径）

echo "== [2/5] BOOT（FAT32）：两系统共用 kernel+initramfs + EwokOS loader/payload"
tar -xzf "$BACKUP_DIR/boot.tar.gz" -C "$STAGE/boot"
mkdir -p "$MNT/boot"/linux "$MNT/boot/q8b" "$MNT/boot/EFI/EWOKOS"
# linux 三件：优先 BOOT 备份；旧备份（BOOT 还挂在 ESP 的时代）回退到 ESP 备份
for f in Image initrd.img sc8280xp-ntmer-tw220.dtb; do
    if [ -s "$STAGE/boot/linux/$f" ]; then cp "$STAGE/boot/linux/$f" "$MNT/boot/linux/$f"
    elif [ -s "$STAGE/esp/EFI/tw220/$f" ]; then cp "$STAGE/esp/EFI/tw220/$f" "$MNT/boot/linux/$f"
    else echo "ERROR: 内核文件 $f 在两份备份里都没有" >&2; exit 1; fi
done
# EwokOS payload + loader：优先 BOOT 备份，回退 ESP 备份（迁移前的老备份）
for f in KERNEL.BIN INITRAMFS.IMG; do
    if [ -s "$STAGE/boot/q8b/$f" ]; then cp "$STAGE/boot/q8b/$f" "$MNT/boot/q8b/$f"
    elif [ -s "$STAGE/esp/q8b/$f" ]; then cp "$STAGE/esp/q8b/$f" "$MNT/boot/q8b/$f"
    else echo "ERROR: EwokOS payload $f 缺失" >&2; exit 1; fi
done
if [ -s "$STAGE/boot/EFI/EWOKOS/BOOTAA64.EFI" ]; then
    cp "$STAGE/boot/EFI/EWOKOS/BOOTAA64.EFI" "$MNT/boot/EFI/EWOKOS/BOOTAA64.EFI"
elif [ -s "$STAGE/esp/EFI/EWOKOS/BOOTAA64.EFI" ]; then
    cp "$STAGE/esp/EFI/EWOKOS/BOOTAA64.EFI" "$MNT/boot/EFI/EWOKOS/BOOTAA64.EFI"
else
    echo "ERROR: EwokOS loader 缺失" >&2; exit 1
fi
cat > "$MNT/boot/README.txt" <<'EOF'
BOOT 分区（FAT32, 2G）—— ewokos/linux 共用的 kernel + initramfs + EwokOS 引导件
  linux/Image                     自编 7.2.12 内核（MOK 签名）
  linux/sc8280xp-ntmer-tw220.dtb  设备树
  linux/initrd.img                Recovery 用 initramfs（busybox + wifi，init=/init）
  EFI/EWOKOS/BOOTAA64.EFI         EwokOS 的 UEFI loader（MOK 签名）——GRUB chainload 它，
                                  它到**自己被加载的卷**按 \q8b\ → \ → \EFI\BOOT\ 找 payload
  q8b/KERNEL.BIN, q8b/INITRAMFS.IMG  EwokOS payload（loader 首选搜索路径 \q8b\）
BOOT 必须保持 FAT32：EwokOS loader 走固件 SimpleFileSystem，只认 FAT。
改任何文件后同步更新 sha256sums.txt（校验脚本会 -c）。
EOF
( cd "$MNT/boot" && sha256sum linux/Image linux/sc8280xp-ntmer-tw220.dtb linux/initrd.img \
    EFI/EWOKOS/BOOTAA64.EFI q8b/KERNEL.BIN q8b/INITRAMFS.IMG > sha256sums.txt )
rm -rf "$STAGE"

echo "== [3/5] EWOKOS：全量恢复"
tar -xzf "$BACKUP_DIR/ewokos.tar.gz" -C "$MNT/ewokos"

echo "== [4/5] LINUX：全量恢复（保留 xattr/ACL/owner）"
tar -xzf "$BACKUP_DIR/rootfs.tar.gz" -C "$MNT/linux" \
    --numeric-owner --preserve-permissions --same-owner \
    --xattrs --xattrs-include='*' --acls
# tar 排除掉的虚拟/易变目录补回空挂载点
mkdir -p "$MNT/linux"/{proc,sys,dev,run,tmp,mnt,media}
chmod 1777 "$MNT/linux/tmp"

echo "== [5/5] RECOVERY：全量恢复（离线恢复分区：EFI 程序 + 镜像 + README）"
tar -xzf "$BACKUP_DIR/recovery.tar.gz" -C "$MNT/recovery"
[ -s "$MNT/recovery/README.txt" ] || cat > "$MNT/recovery/README.txt" <<EOF
TW220 离线恢复分区（FAT32 8G，只读用途）
内容与用法见 deploy/README.md §15；更新走 deploy/build-scripts/recovery-build.sh。
EOF
sync

echo "== 恢复完成。各分区用量："
df -h "$MNT"/esp "$MNT"/boot "$MNT"/ewokos "$MNT"/linux "$MNT"/recovery | grep -v Filesystem
echo "下一步: disk-verify.sh"
