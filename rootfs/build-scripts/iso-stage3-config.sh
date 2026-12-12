#!/bin/bash
# 在 chroot 内执行：系统配置（与原 rootfs 的定制保持一致）
set -eu

echo tw220 > /etc/hostname
cat > /etc/hosts <<'EOF'
127.0.0.1	localhost
127.0.1.1	tw220
::1		localhost ip6-localhost ip6-loopback
EOF

cat > /etc/fstab <<'EOF'
# <device> <mount> <type> <options> <dump> <pass>
PARTUUID=27763913-f36c-42a4-8b6f-f8d62c8ab614  /         ext4  defaults,noatime  0 1
UUID=A022-7755                                /boot/efi vfat  defaults,noatime  0 2
EOF

echo "root:${TW220_PASS:?请设置 TW220_PASS 环境变量（root 初始密码，经 chroot-do.sh 传入）}" | chpasswd

mkdir -p /etc/lightdm /etc/X11/xorg.conf.d
cat > /etc/lightdm/lightdm.conf <<'EOF'
[LightDM]
logind-check-graphical=false

[Seat:*]
autologin-user=root
autologin-user-timeout=0
autologin-session=xfce
user-session=xfce
greeter-session=lightdm-gtk-greeter
session-wrapper=/etc/X11/Xsession
EOF

cat > /etc/X11/Xwrapper.config <<'EOF'
allowed_users=anybody
needs_root_rights=yes
EOF

cp /tmp/cfg/20-fbdev.conf /etc/X11/xorg.conf.d/20-fbdev.conf

# 串口 getty 保留（可用串口抓日志）
mkdir -p /etc/systemd/system/serial-getty@ttyAMA0.service.d
cp /tmp/cfg/serial-getty-override.conf /etc/systemd/system/serial-getty@ttyAMA0.service.d/override.conf

# 系统级 xfconf（缩放 2x / 壁纸）
mkdir -p /etc/xdg/xfce4/xfconf/xfce-perchannel-xml
cp /tmp/cfg/xsettings.xml /tmp/cfg/xfce4-desktop.xml /etc/xdg/xfce4/xfconf/xfce-perchannel-xml/
# root 个人 xfconf（首次登录直接生效）
mkdir -p /root/.config/xfce4/xfconf/xfce-perchannel-xml
cp /tmp/cfg/xsettings.xml /tmp/cfg/xfce4-desktop.xml /root/.config/xfce4/xfconf/xfce-perchannel-xml/

# 壁纸文件
mkdir -p /usr/share/backgrounds/xfce
cp /tmp/cfg/xfce-blue.jpg /usr/share/backgrounds/xfce/

# 服务开机启用（chroot 里没有 systemd，用符号链接）
ln -sf /usr/lib/systemd/system/lightdm.service /etc/systemd/system/display-manager.service
mkdir -p /etc/systemd/system/multi-user.target.wants
for u in NetworkManager.service; do
  ln -sf /usr/lib/systemd/system/$u /etc/systemd/system/multi-user.target.wants/$u 2>/dev/null || true
done

# 默认启动到图形目标
ln -sf /usr/lib/systemd/system/graphical.target /etc/systemd/system/default.target

# dbus 需要 machine-id
[ -s /etc/machine-id ] || systemd-machine-id-setup >/dev/null 2>&1 || dbus-uuidgen > /etc/machine-id

# 重建 initramfs（确保 usb-storage/sd_mod/ext4 等都在里面）
update-initramfs -u -k all >/dev/null 2>&1 || update-initramfs -c -k all

echo "== 配置完成 =="
ls -l /boot/vmlinuz-* /boot/initrd.img-* 2>/dev/null | awk '{print $5, $9}'
cat /etc/fstab
du -sh / | tail -1
