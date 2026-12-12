#!/bin/bash
# Ubuntu 26.04.1 rootfs 补包 · 阶段 6：GNOME Wayland 下的 X 兼容层
#
# 政策（2026-11-16 起）：只发行 GNOME（gdm3 + Wayland）。取消 Xorg 会话后，
# xserver-xorg-input-* / -video-* / Xwrapper 这一整套 DDX 驱动都不再需要——
# Wayland 会话里跑 X 应用靠的是 Xwayland（输入由合成器喂，不需要 libinput/evdev DDX）。
#
# 历史：本脚本原先是「lightdm + Xorg fbdev 会话」缺 xserver-xorg 元包导致键鼠全无的修复，
# 那套已经在 2026-11-16 随 KDE/XFCE/lightdm 一起废弃（见 git 历史与 README §13）。
#
# 用法（盘接 USB 盒子）：
#   sudo bash 60-install-missing.sh /dev/sda4
set -euo pipefail

DEV=${1:?用法: 60-install-missing.sh /dev/sda4}
MNT=${MNT:-/mnt/ubuntu-target}
say() { printf '>> %s\n' "$*"; }

[ "$(id -u)" -eq 0 ] || { echo "需要 root（sudo）" >&2; exit 1; }

say "挂载 $DEV → $MNT"
mkdir -p "$MNT"
for p in dev/pts dev proc sys; do
  mountpoint -q "$MNT/$p" && umount -l "$MNT/$p" || true
done
mountpoint -q "$MNT" && umount "$MNT"
mount "$DEV" "$MNT"
for m in dev dev/pts proc sys; do
  mkdir -p "$MNT/$m"
  mountpoint -q "$MNT/$m" || mount --bind "/$m" "$MNT/$m"
done
rm -f "$MNT/etc/resolv.conf"    # 官方镜像是指向未安装 systemd-resolved stub 的悬空软链，重定向会 ENOENT
printf 'nameserver 223.5.5.5\n' > "$MNT/etc/resolv.conf"

say "apt update"
chroot "$MNT" apt-get update -qq

say "Xwayland + X 工具 + portal（Wayland 下跑 X 应用的最小集合）"
chroot "$MNT" bash -c 'export DEBIAN_FRONTEND=noninteractive; apt-get install -y --no-install-recommends \
  xwayland xserver-xorg-core \
  x11-utils x11-xserver-utils dbus-x11 \
  xdg-desktop-portal-gtk'

say "核对：Xwayland 在，且没有 Xorg DDX 输入驱动残留"
chroot "$MNT" bash -c '
ls -l /usr/bin/Xwayland 2>/dev/null || echo "  ! 缺 Xwayland"
ls /usr/lib/xorg/modules/input/ 2>/dev/null || true
dpkg -l | grep -c "^ii"
'

say "拆挂载"
for m in dev/pts dev proc sys; do
  mountpoint -q "$MNT/$m" && umount -l "$MNT/$m" || true
done
sync
umount "$MNT"
say "完成"
