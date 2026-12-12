#!/bin/bash
# 把 /var/tmp/rootfs 写到 /dev/sda5（需已 mkfs.ext4），并写 fstab
# 用法：sudo bash deploy-rootfs.sh [/var/tmp/rootfs] [/dev/sda5]
set -euo pipefail
SRC=${1:-/var/tmp/rootfs}
DEV=${2:-/dev/sda5}
MNT=/mnt/tw220root

PARTUUID=$(/usr/sbin/blkid -s PARTUUID -o value "$DEV")
UUID=$(/usr/sbin/blkid -s UUID -o value "$DEV")
echo ">> $DEV  PARTUUID=$PARTUUID  UUID=$UUID"

mkdir -p "$MNT"
mount "$DEV" "$MNT"

echo ">> 同步 rootfs（保留权限/属主/设备节点）"
rsync -aH --numeric-ids --exclude=/proc/* --exclude=/sys/* --exclude=/dev/* \
      "$SRC"/ "$MNT"/

# 用真实 PARTUUID 重写 fstab
cat > "$MNT/etc/fstab" <<FST
# <device> <mount> <type> <options> <dump> <pass>
PARTUUID=$PARTUUID / ext4 defaults,noatime 0 1
UUID=A022-7755 /boot/efi vfat defaults,noatime 0 2
FST

mkdir -p "$MNT/boot/efi"
sync
echo ">> 内容占用：$(du -sh "$MNT" | cut -f1)"
umount "$MNT"
echo ">> 完成，已卸载"
