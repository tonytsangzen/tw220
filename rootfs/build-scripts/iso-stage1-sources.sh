#!/bin/bash
# 在 chroot 内执行：配 ISO 源 + 检查关键包
set -eu
cat > /etc/apt/sources.list <<'EOF'
deb [trusted=yes] file:///mnt/iso trixie main contrib non-free non-free-firmware
EOF
apt-get update -qq
for p in task-xfce-desktop xfce4 lightdm xorg linux-image-arm64 initramfs-tools \
         locales systemd-sysv sudo non-free-firmware firmware-linux-free \
         dbus-x11 xfce4-terminal thunar network-manager rsync vim; do
  c=$(apt-cache policy "$p" 2>/dev/null | awk '/Candidate:/{print $2}')
  printf '%-28s %s\n' "$p" "${c:-MISSING}"
done
