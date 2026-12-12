#!/bin/bash
# 在 chroot 内执行：装完整 Debian（桌面 + 官方内核），包源只有 ISO
set -eu
export DEBIAN_FRONTEND=noninteractive

# 先定 locale / tz / 键盘，避免交互
echo "Asia/Shanghai" > /etc/timezone
ln -sf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime 2>/dev/null || true
cat > /etc/default/locale <<'EOF'
LANG=en_US.UTF-8
EOF
cat > /etc/default/keyboard <<'EOF'
XKBMODEL="pc105"
XKBLAYOUT="us"
XKBVARIANT=""
XKBOPTIONS=""
BACKSPACE="guess"
EOF

apt-get install -y --no-install-recommends \
  systemd systemd-sysv dbus dbus-user-session \
  linux-image-arm64 initramfs-tools firmware-linux-free \
  task-xfce-desktop \
  xfce4-terminal thunar xfce4-screenshooter xfce4-taskmanager \
  sudo vim less rsync usbutils pciutils iproute2 iputils-ping \
  locales tzdata console-setup keyboard-configuration \
  fonts-dejavu-core fonts-noto-core alsa-utils network-manager

locale-gen en_US.UTF-8
dpkg-reconfigure -f noninteractive tzdata
echo "== 安装完成清单 =="
dpkg -l | awk '/^ii/{n++} END{print "installed pkgs:", n}'
du -sh / | tail -1
