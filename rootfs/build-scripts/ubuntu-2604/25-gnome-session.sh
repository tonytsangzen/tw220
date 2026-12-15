#!/bin/bash
# Ubuntu 26.04.1 LTS rootfs 构建 · 阶段 2.5：GNOME 会话固定项
#
# 政策（2026-11-16 起）：发行版只用 **GNOME**（gdm3 + Wayland），不再引入 KDE/XFCE/lightdm。
# 依据：simpledrm 没有 render node，但 GNOME 50（mutter 50.1）在 Mesa 26 的 kms_swrast 路径上
#       实测可用（README §11：Xwayland fallback sw、card0 正常占用）；KDE/XFCE 那套
#       「Xorg fbdev + llvmpipe」属于过渡方案，已从脚本里移除。
#
# 本阶段做四件事：清历史 Xorg 配置 / 固定用户会话 / 写 dconf 默认项 / 确认 gdm3 接管
set -euo pipefail

ROOT=${ROOT:-/var/tmp/u2604}
export DEBIAN_FRONTEND=noninteractive
say() { printf '>> %s\n' "$*"; }

[ -d "$ROOT/etc" ] || { echo "chroot 不存在：$ROOT" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || { echo "需要 root（sudo）" >&2; exit 1; }

say "apt 索引（阶段 2 清过 /var/lib/apt/lists）"
chroot "$ROOT" apt-get update -qq

say "补齐 GNOME 默认项需要的工具（dconf 离线写、timesyncd）"
chroot "$ROOT" apt-get install -y --no-install-recommends dconf-cli systemd-timesyncd

say "清掉 Xorg 会话时代的配置文件（Wayland 下无用，留着只会误导排查）"
rm -f "$ROOT"/etc/X11/xorg.conf.d/20-fbdev.conf \
      "$ROOT"/etc/X11/xorg.conf.d/20-fbdev.conf.disabled \
      "$ROOT"/etc/X11/xorg.conf.d/20-fbdev.conf.bak \
      "$ROOT"/etc/X11/xorg.conf.d/20-modesetting.conf \
      "$ROOT"/etc/X11/Xwrapper.config

say "用户默认会话 = GNOME（Wayland，ubuntu.desktop）"
mkdir -p "$ROOT/var/lib/AccountsService/users"
cat > "$ROOT/var/lib/AccountsService/users/tw220" <<'EOF'
[User]
Language=
XSession=ubuntu
SystemAccount=false
EOF
chmod 600 "$ROOT/var/lib/AccountsService/users/tw220"

say "dconf 默认项（登录即生效，不依赖会话总线）"
mkdir -p "$ROOT/etc/dconf/profile" "$ROOT/etc/dconf/db/local.d"
cat > "$ROOT/etc/dconf/profile/user" <<'EOF'
user-db:user
system-db:local
EOF
cat > "$ROOT/etc/dconf/db/local.d/00-tw220" <<'EOF'
# TW220 默认项（由 25-gnome-session.sh 生成）
[org/gnome/desktop/interface]
scaling-factor=uint32 1
text-scaling-factor=1.0
font-name='Noto Sans 11'
monospace-font-name='Noto Sans Mono 11'
[org/gnome/desktop/background]
picture-uri='file:///usr/share/backgrounds/warty-final-ubuntu.png'
picture-uri-dark='file:///usr/share/backgrounds/warty-final-ubuntu.png'
[org/gnome/mutter]
experimental-features=['scale-monitor-framebuffer']
[org/gnome/settings-daemon/plugins/power]
power-button-action='nothing'
# 电源键交给 tw220-powerkey.service（customize.list 的电源组），这里只让 GNOME 闭嘴
EOF
chroot "$ROOT" dconf update >/dev/null 2>&1 || say "  ! dconf update 跳过（dconf 还没就位？）"

say "显示管理器 = gdm3（lightdm 若存在则撤掉）"
chroot "$ROOT" systemctl disable lightdm >/dev/null 2>&1 || true
chroot "$ROOT" systemctl enable gdm3 >/dev/null 2>&1 || say "  ! gdm3 enable 失败"

say "启用 timesyncd"
chroot "$ROOT" systemctl enable systemd-timesyncd >/dev/null 2>&1 || true

say "核对"
chroot "$ROOT" bash -c '
echo "wayland-sessions:"; ls /usr/share/wayland-sessions/ 2>/dev/null
echo "xsessions:"; ls /usr/share/xsessions/ 2>/dev/null || true
echo "display-manager: $(readlink /etc/systemd/system/display-manager.service 2>/dev/null || echo 未指向)"
echo "包数: $(dpkg -l | grep -c "^ii")"
'
echo GNOME_SESSION_OK
