#!/bin/bash
# TW220 · 把默认桌面从 Plasma(X11/lightdm) 切到 GNOME(Wayland/gdm3)
#
# 依据：已实机验证 gnome-shell 50.1 能在 simpledrm 上以 Wayland 方式起来
#       （mutter 无 EGL 失败，Xwayland 回落 sw）。GNOME 50 没有 Xorg 会话，
#       所以必须用支持 Wayland 的显示管理器：gdm3。
#
# 用法（设备上）：sudo bash ~/switch-to-gnome.sh
# 注：2026-11-16 起 KDE/XFCE/lightdm 已从本发行版剔除，不再提供回滚到 Plasma 的分支；
#     要换会话用 gdm 登录界面的会话选择（GNOME Wayland 是唯一会话）。
set -euo pipefail

BACKUP=/var/backups/tw220-dm-$(date +%Y%m%d%H%M).tar.gz

say() { printf '>> %s\n' "$*"; }

[ "$(id -u)" -eq 0 ] || { echo "需要 root（sudo）" >&2; exit 1; }

say "备份当前 DM 配置 → $BACKUP"
mkdir -p /var/backups
tar -czf "$BACKUP" \
  /etc/gdm3 /etc/systemd/system/display-manager.service \
  /etc/dconf/db/local.d /etc/dconf/profile /var/lib/AccountsService/users/tw220 2>/dev/null || true

say "GDM3：自动登录 tw220 到 ubuntu(Wayland) 会话"
mkdir -p /etc/gdm3
cat > /etc/gdm3/custom.conf <<'EOF'
[daemon]
WaylandEnable=true
AutomaticLoginEnable=true
AutomaticLogin=tw220
AutomaticLoginSession=ubuntu
EOF

say "GNOME 缩放 100%（UI 1x + 文本 1.0）"
mkdir -p /etc/dconf/db/local.d /etc/dconf/profile
cat > /etc/dconf/db/local.d/00-tw220-display <<'EOF'
[org/gnome/desktop/interface]
scaling-factor=uint32 1
text-scaling-factor=1.0
EOF
cat > /etc/dconf/profile/user <<'EOF'
user-db:user
system-db:local
EOF
dconf update 2>/dev/null || true

say "显示管理器切到 gdm3"
systemctl disable lightdm >/dev/null 2>&1 || true
systemctl enable gdm3

say "状态"
readlink /etc/systemd/system/display-manager.service
grep -E "WaylandEnable|AutomaticLogin" /etc/gdm3/custom.conf

say "重启生效（30 秒后回来）"
sleep 2
systemctl reboot
