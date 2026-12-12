#!/bin/bash
# 在 rootfs 里装桌面（XFCE + Xorg fbdev 驱动，先走固件 framebuffer，不依赖 MSM 驱动）
# 用法：sudo bash install-desktop.sh [/var/tmp/rootfs]
set -euo pipefail
R=${1:-/var/tmp/rootfs}

# chroot 需要的挂载
for d in proc sys dev dev/pts; do mount --bind /$d $R/$d 2>/dev/null || mount -t ${d%%/*} ${d%%/*} $R/$d 2>/dev/null || true; done
rm -f $R/etc/resolv.conf                # 悬空软链会让 cp 写失败
cp -f /etc/resolv.conf $R/etc/resolv.conf

chroot $R env DEBIAN_FRONTEND=noninteractive apt-get update -qq

# 桌面 + 显示 + 输入 + 中文字体 + 无线/固件 + 常用工具
chroot $R env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    xserver-xorg xserver-xorg-video-fbdev xserver-xorg-input-libinput xinit \
    xfce4 xfce4-terminal xfce4-taskmanager lightdm lightdm-gtk-greeter \
    dbus-x11 x11-xserver-utils \
    fonts-dejavu fonts-noto-cjk fonts-noto-core \
    network-manager wpasupplicant iw rfkill \
    firmware-linux firmware-atheros firmware-misc-nonfree \
    sudo htop psmisc less bash-completion locales console-setup \
    > /var/tmp/desktop-apt.log 2>&1

# 中文 locale
chroot $R sed -i 's/# en_US.UTF-8/en_US.UTF-8/' /etc/locale.gen
chroot $R sed -i 's/# zh_CN.UTF-8/zh_CN.UTF-8/' /etc/locale.gen
chroot $R locale-gen >> /var/tmp/desktop-apt.log 2>&1
echo 'LANG=en_US.UTF-8' > $R/etc/default/locale

# X 用 fbdev 驱动（固件帧缓冲 1920x1200，由简单 fbcon 控制台接管）
cat > $R/etc/X11/xorg.conf.d/20-fbdev.conf <<'C'
Section "Device"
    Identifier  "Framebuffer"
    Driver      "fbdev"
    Option      "fbdev" "/dev/fb0"
EndSection
Section "ServerFlags"
    Option "DontZap" "false"
EndSection
C

# lightdm：本地自动登录到 xfce 会话
# 关键：logind-check-graphical=false
#   本机目前只有 fbdev simplefb（没有 /dev/dri/card0），logind 不把 seat0 当图形 seat，
#   lightdm 1.32 默认 logind-check-graphical=true 会一直等 seat，表现为「起来但不建 X、日志停在
#   Monitoring logind for seats」。把这项关掉才能用 fbdev 开 X。
mkdir -p $R/etc/lightdm
cat > $R/etc/lightdm/lightdm.conf <<'L'
[LightDM]
logind-check-graphical=false

[Seat:*]
autologin-user=root
autologin-user-timeout=0
autologin-session=xfce
user-session=xfce
greeter-session=lightdm-gtk-greeter
session-wrapper=/etc/X11/Xsession
L

# root 自动登录需要 nopasswdlogin 组，否则 lightdm 拒绝自动登录
grep -q "^nopasswdlogin:" $R/etc/group || echo "nopasswdlogin:x:110:" >> $R/etc/group
sed -i "s/^nopasswdlogin:x:110:.*/nopasswdlogin:x:110:root/" $R/etc/group
grep -q "^nopasswdlogin:" $R/etc/gshadow || echo "nopasswdlogin:!::" >> $R/etc/gshadow

# lightdm 的 user data 目录（缺了会 warn，自动登录也可能失败）
mkdir -p $R/var/lib/lightdm/data && chown 100:103 $R/var/lib/lightdm/data

# root 直跑 Xorg 时的包装器许可
cat > $R/etc/X11/Xwrapper.config <<'W'
allowed_users=anybody
needs_root_rights=yes
W

systemctl --root=$R enable lightdm 2>/dev/null || true

# 系统级默认 UI 缩放 2x（XFCE 4.20 Appearance → Settings → Window Scaling 就是
# xsettings 通道的 /Gdk/WindowScalingFactor，只有 1 / 2 两档）。
# 这是「新用户/无个人配置」时的默认值；用户自己改过 ~/.config 里的值会覆盖它。
D_X=$R/etc/xdg/xfce4/xfconf/xfce-perchannel-xml
mkdir -p $D_X
cat > $D_X/xsettings.xml <<'XS'
<?xml version="1.0" encoding="UTF-8"?>

<channel name="xsettings" version="1.0">
  <property name="Gdk" type="empty">
    <property name="WindowScalingFactor" type="int" value="2"/>
  </property>
  <property name="Xft" type="empty">
    <property name="DPI" type="int" value="96"/>
    <property name="Antialias" type="int" value="1"/>
    <property name="HintStyle" type="string" value="hintslight"/>
    <property name="RGBA" type="string" value="rgb"/>
  </property>
</channel>
XS

# 桌面背景：缺失 image-style 时 xfdesktop 只画底色（看起来像"没有背景"）。
# image-style=5 是 zoom（等比铺满），必须与 last-image 同时存在。
cat > $D_X/xfce4-desktop.xml <<'XD'
<?xml version="1.1" encoding="UTF-8"?>

<channel name="xfce4-desktop" version="1.0">
  <property name="backdrop" type="empty">
    <property name="screen0" type="empty">
      <property name="monitor0" type="empty">
        <property name="workspace0" type="empty">
          <property name="last-image" type="string" value="/usr/share/backgrounds/xfce/xfce-blue.jpg"/>
          <property name="image-style" type="int" value="5"/>
          <property name="color-style" type="int" value="0"/>
        </property>
      </property>
    </property>
  </property>
</channel>
XD


# 卸载绑定
for d in dev/pts dev sys proc; do umount $R/$d 2>/dev/null || true; done

echo "--- 桌面安装完成 ---"
du -sh $R 2>/dev/null
