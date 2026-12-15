#!/bin/bash
# Ubuntu 26.04.1 LTS rootfs 构建 · 阶段 1：装 Ubuntu 官方 GNOME 桌面
#
# 在 arm64 构建机上以 root 跑（先跑 00-chroot-env.sh）：
#   sudo bash $HOME/work/tw220/rootfs/build-scripts/ubuntu-2604/10-install-desktop.sh
#
# 设计：ubuntu-desktop-minimal 用 --no-install-recommends 装（snapd 只是 Recommends，天然避开 snap），
#      需要的组件显式列出，避免把 firefox/snapd/ubuntu-insights 之类带进来。
set -euo pipefail

ROOT=${ROOT:-/var/tmp/u2604}
export DEBIAN_FRONTEND=noninteractive

say() { printf '>> %s\n' "$*"; }

[ -d "$ROOT/etc" ] || { echo "chroot 不存在：$ROOT（先跑 00-chroot-env.sh）" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || { echo "需要 root（sudo）" >&2; exit 1; }

# 装机基础（CA 证书先上，之后源可以切 https）
BASE_PKGS=(
  ca-certificates apt-utils
  sudo vim less rsync curl wget git htop
  usbutils pciutils iproute2 iputils-ping net-tools
  xz-utils zip unzip bash-completion
  locales tzdata console-setup keyboard-configuration
  python3 alsa-utils
  openssh-server
)
# 桌面主干（minimal 不带 recommends）
DESKTOP_PKGS=(
  ubuntu-desktop-minimal
)
# 补上的必要组件（本来在 minimal 的 Recommends 里）
EXTRA_PKGS=(
  network-manager network-manager-config-connectivity-ubuntu
  yaru-theme-gnome-shell yaru-theme-gtk yaru-theme-icon yaru-theme-sound
  ubuntu-wallpapers ubuntu-settings ubuntu-session
  fonts-noto-cjk fonts-noto-core fonts-noto-color-emoji fonts-ubuntu fonts-liberation
  gnome-text-editor gnome-calculator gnome-disk-utility gnome-font-viewer
  gnome-keyring gnome-logs gnome-clocks gnome-characters
  loupe papers ptyxis
  xdg-desktop-portal-gnome xdg-user-dirs-gtk gvfs-fuse
  libglib2.0-bin libnss-mdns policykit-desktop-privileges packagekit appstream
  bluez libspa-0.2-bluetooth
  # GNOME Wayland 会话只需要 Xwayland；Xorg 的 DDX 输入/视频驱动不再装（政策见 README §13）
  xwayland
  mesa-utils libgl1-mesa-dri
  linux-firmware
  initramfs-tools
)

say "apt install 基础包"
chroot "$ROOT" apt-get install -y --no-install-recommends "${BASE_PKGS[@]}"

say "apt install 桌面（ubuntu-desktop-minimal，不含 snapd）"
chroot "$ROOT" apt-get install -y --no-install-recommends "${DESKTOP_PKGS[@]}"

say "apt install 补齐组件"
chroot "$ROOT" apt-get install -y --no-install-recommends "${EXTRA_PKGS[@]}"

say "浏览器：Chromium（Debian trixie 实 deb；Ubuntu 的 chromium 是 snap 壳，本构建不装 snapd）"
# 临时加 Debian trixie 源（trusted=yes，同 ISO 源模式）+ 低优先级 pin：
# 依赖优先用 Ubuntu 包，只有 chromium 本身与 Ubuntu 缺的库从 Debian 取。装完即撤源。
cat > "$ROOT/etc/apt/sources.list.d/debian-trixie.list" <<'EOF'
deb [trusted=yes] http://deb.debian.org/debian trixie main
EOF
cat > "$ROOT/etc/apt/preferences.d/debian-lowprio" <<'EOF'
Package: *
Pin: release o=Debian
Pin-Priority: 100
EOF
chroot "$ROOT" apt-get update -qq
chroot "$ROOT" bash -c 'export DEBIAN_FRONTEND=noninteractive; apt-get install -y --no-install-recommends chromium chromium-sandbox'
rm -f "$ROOT/etc/apt/sources.list.d/debian-trixie.list" "$ROOT/etc/apt/preferences.d/debian-lowprio"
chroot "$ROOT" apt-get update -qq

say "结果"
chroot "$ROOT" bash -c '. /etc/os-release; echo "$PRETTY_NAME"; dpkg -l | grep -c "^ii"; ls /usr/bin/gnome-shell /usr/sbin/gdm3 >/dev/null && echo "gnome-shell+gdm3 OK"; dpkg -l snapd 2>/dev/null | tail -1 || echo "snapd 未安装（预期）"; dpkg -l chromium 2>/dev/null | tail -1'
