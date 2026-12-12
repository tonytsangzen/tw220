#!/bin/bash
# 一条命令做完：格式化 sda5 → 写入 rootfs → 写 fstab → 校验
# 由用户在 VM 里执行（mkfs 属不可逆清盘操作）：
#   sudo bash $HOME/work/tw220/rootfs/build-scripts/format-and-deploy.sh
set -euo pipefail

SRC=/var/tmp/rootfs
DEV=${DEV:-/dev/sda5}
MNT=/mnt/tw220root

[ -d "$SRC" ] || { echo "缺 $SRC（先跑 build-scripts/setup-rootfs.sh + install-desktop.sh）" >&2; exit 1; }

PARTUUID=$(/usr/sbin/blkid -s PARTUUID -o value "$DEV")
echo ">> $DEV  PARTUUID=$PARTUUID"

# 1) 格式化（保留 1% 给 root，方便救援）
/usr/sbin/mkfs.ext4 -F -L TW220ROOT -m 1 "$DEV"
/usr/sbin/e2fsck -f -y "$DEV" >/dev/null 2>&1 || true

# 2) 挂载 + 同步
mkdir -p "$MNT"
mount "$DEV" "$MNT"
rsync -aH --numeric-ids --exclude=/proc/'*' --exclude=/sys/'*' --exclude=/dev/'*' "$SRC"/ "$MNT"/

# 3) fstab（root 用真实 PARTUUID；ESP 用 FAT UUID）
cat > "$MNT/etc/fstab" <<FST
# <device> <mount> <type> <options> <dump> <pass>
PARTUUID=$PARTUUID / ext4 defaults,noatime 0 1
UUID=A022-7755 /boot/efi vfat defaults,noatime 0 2
FST
mkdir -p "$MNT/boot/efi"

# 4) 校验关键文件
echo ">> 关键文件检查:"
for f in etc/fstab etc/hostname sbin/init usr/bin/Xorg usr/lib/modules/7.2.12/modules.dep; do
    if [ -e "$MNT/$f" ]; then echo "   OK  /$f"; else echo "   缺  /$f"; fi
done
echo ">> 占用: $(du -sh "$MNT" | cut -f1)  （分区 229G）"

sync
umount "$MNT"
echo ">> 完成。可以拔盘开机、选 GRUB 第一项了。"
