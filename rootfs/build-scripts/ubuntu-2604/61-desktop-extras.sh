#!/bin/bash
# Ubuntu 26.04.1 rootfs 补包 · 阶段 6.1：中文输入法 + 常用桌面应用
#
# 依据：官方 `ubuntu-desktop` 元包在 26.04 的依赖树（apt-get -s install ubuntu-desktop）
# 与当前 rootfs 的差集。刻意排除：
#   snapd / firefox / thunderbird（snap 生态，本机刻意不用）
#   sssd* / cloud-init / kdump-tools / crash / sbsigntool（服务器侧）
#   cups / hplip（没有打印机）/ gnome-initial-setup（已预置用户）
#
# 用法（盘接 USB 盒子）：
#   sudo bash 61-desktop-extras.sh /dev/sda4
set -euo pipefail

DEV=${1:?用法: 61-desktop-extras.sh /dev/sda4}
MNT=${MNT:-/mnt/ubuntu-target}
say() { printf '>> %s\n' "$*"; }

[ "$(id -u)" -eq 0 ] || { echo "需要 root（sudo）" >&2; exit 1; }

say "挂载 $DEV → $MNT"
mkdir -p "$MNT"
mountpoint -q "$MNT" && umount "$MNT"
mount "$DEV" "$MNT"
for m in dev dev/pts proc sys; do
  mkdir -p "$MNT/$m"
  mountpoint -q "$MNT/$m" || mount --bind "/$m" "$MNT/$m"
done
rm -f "$MNT/etc/resolv.conf"    # 悬空软链（指向未安装的 systemd-resolved stub），重定向会 ENOENT
printf 'nameserver 223.5.5.5\n' > "$MNT/etc/resolv.conf"

chroot "$MNT" apt-get update -qq

say "中文输入法（ibus + libpinyin）"
chroot "$MNT" bash -c 'export DEBIAN_FRONTEND=noninteractive; apt-get install -y --no-install-recommends \
  ibus ibus-gtk ibus-gtk3 ibus-table im-config ibus-libpinyin \
  fonts-noto-cjk fonts-noto-color-emoji fonts-font-awesome fonts-lato'

say "常用应用（非 snap；Office 已从发行版剔除，见 customize.list 的 purge 组）"
chroot "$MNT" bash -c 'export DEBIAN_FRONTEND=noninteractive; apt-get install -y --no-install-recommends \
  gnome-calendar shotwell seahorse simple-scan remmina transmission-gtk \
  gnupg xcursor-themes gsettings-ubuntu-schemas'

say "输入法环境（GNOME Wayland 会话生效）"
cat > "$MNT/etc/environment" <<'EOF'
GTK_IM_MODULE=ibus
QT_IM_MODULE=ibus
XMODIFIERS=@im=ibus
EOF
# im-config 记录首选输入法框架
mkdir -p "$MNT/home/tw220"
cat > "$MNT/home/tw220/.xinputrc" <<'EOF'
run_im ibus
EOF
chroot "$MNT" chown 1000:1000 /home/tw220/.xinputrc

say "ibus 自启（GNOME 会话）"
mkdir -p "$MNT/etc/xdg/autostart"
cat > "$MNT/etc/xdg/autostart/ibus-daemon.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=IBus Daemon
Exec=/usr/bin/ibus-daemon -drx
OnlyShowIn=GNOME;
X-GNOME-Autostart-enabled=true
NoDisplay=true
EOF

say "核对"
chroot "$MNT" bash -c 'dpkg -l ibus ibus-libpinyin 2>/dev/null | grep "^ii" | awk "{print \$2, \$3}"; echo 包数: $(dpkg -l | grep -c "^ii")'

say "拆挂载"
for m in dev/pts dev proc sys; do
  mountpoint -q "$MNT/$m" && umount -l "$MNT/$m" || true
done
sync
umount "$MNT"
say "完成"
