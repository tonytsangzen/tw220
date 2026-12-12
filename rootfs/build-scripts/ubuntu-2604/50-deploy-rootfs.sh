#!/bin/bash
# Ubuntu 26.04.1 LTS rootfs 构建 · 阶段 5：写入 LINUX 分区（破坏性，需人工确认）
#
# 在 arm64 构建机上以 root 跑，盘通过 USB 盒子（RTL9210）接构建机：
#   sudo bash $HOME/work/tw220/rootfs/build-scripts/ubuntu-2604/50-deploy-rootfs.sh --yes
#
# 只替换 LINUX 分区内容；EFI / BOOT / EWOKOS / RECOVERY 一律不碰。
# GRUB 的 "Linux" 项写的是 root=PARTUUID=12646726-…（LINUX 分区 PARTUUID 不变），
# 内核在 BOOT 分区，因此启动链零改动。
#
# 回滚：RECOVERY 分区里的 rootfs.img.gz（离线恢复程序 full 模式）或本脚本留下的备份目录。
set -euo pipefail

ROOT=${ROOT:-/var/tmp/u2604}
LINUX_PARTUUID=12646726-27da-47c6-ab03-0a53ae1ede0c
MNT=${MNT:-/mnt/ubuntu-target}
say() { printf '>> %s\n' "$*"; }

[ "$(id -u)" -eq 0 ] || { echo "需要 root（sudo）" >&2; exit 1; }
[ "${1:-}" = "--yes" ] || { echo "破坏性操作：确认后加 --yes 再跑" >&2; exit 1; }
[ -d "$ROOT/etc" ] || { echo "chroot 不存在：$ROOT" >&2; exit 1; }

say "按 PARTUUID 找 LINUX 分区（设备内部是 nvme0n1p4，USB 盒子里是 sda4）"
DEV=""
for d in /dev/sd* /dev/nvme*n*; do
  [ -b "$d" ] || continue
  pu=$(lsblk -no PARTUUID "$d" 2>/dev/null | tr -d ' ' || true)
  [ "$pu" = "$LINUX_PARTUUID" ] && DEV=$d
done
[ -n "$DEV" ] || { echo "找不到 PARTUUID=$LINUX_PARTUUID 的分区" >&2; lsblk -o NAME,SIZE,PARTUUID,LABEL,FSTYPE; exit 1; }

say "目标分区：$DEV"
lsblk -no NAME,SIZE,FSTYPE,LABEL,PARTUUID "$DEV"
fs=$(lsblk -no FSTYPE "$DEV" | tr -d ' ')
[ "$fs" = "ext4" ] || { echo "目标不是 ext4（$fs），停止" >&2; exit 1; }

mkdir -p "$MNT"
mountpoint -q "$MNT" && umount "$MNT"
mount "$DEV" "$MNT"
say "挂载 OK：$(df -h "$MNT" | awk 'NR==2{print $2" 总 / "$4" 可用"}')"

say "rsync 新 rootfs → $MNT（保留 xattr/ACL/硬链接，删除多余文件）"
rsync -aHAX --numeric-ids --delete "$ROOT"/ "$MNT"/
sync

say "写后核对"
[ -f "$MNT/etc/os-release" ] && . "$MNT/etc/os-release" && say "$PRETTY_NAME"
[ -x "$MNT/usr/bin/gnome-shell" ] && say "gnome-shell OK"
[ -f "$MNT/etc/fstab" ] && grep -c PARTUUID "$MNT/etc/fstab" | xargs -I{} echo "  fstab PARTUUID 行数：{}"
ls -d "$MNT/usr/lib/modules/"*/ 2>/dev/null | sed 's/^/  模块：/'

umount "$MNT"
say "完成。重启前确认 GRUB 默认项仍是 1 = Linux（root=PARTUUID 不变，无需改菜单）"
