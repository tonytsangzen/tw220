#!/bin/bash
# Ubuntu 26.04.1 LTS rootfs 构建 · 阶段 2：系统配置（用户/主机名/fstab/locale/服务）
#
# 在 arm64 构建机上以 root 跑（先跑 00、10）：
#   sudo bash $HOME/work/tw220/rootfs/build-scripts/ubuntu-2604/20-configure-system.sh
set -euo pipefail

ROOT=${ROOT:-/var/tmp/u2604}
export DEBIAN_FRONTEND=noninteractive
say() { printf '>> %s\n' "$*"; }

[ -d "$ROOT/etc" ] || { echo "chroot 不存在：$ROOT" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || { echo "需要 root（sudo）" >&2; exit 1; }

# 盘上 ID（deploy/build-scripts/disk-layout.conf）
LINUX_PARTUUID=12646726-27da-47c6-ab03-0a53ae1ede0c
ESP_UUID=A022-7755

say "主机名 / hosts"
echo tw220 > "$ROOT/etc/hostname"
cat > "$ROOT/etc/hosts" <<'EOF'
127.0.0.1	localhost
127.0.1.1	tw220
::1		localhost ip6-localhost ip6-loopback
EOF

say "root 口令 + 普通用户 tw220"
PASS=${TW220_PASS:?请设置 TW220_PASS 环境变量（root/用户初始密码）}
echo "root:$PASS" | chroot "$ROOT" chpasswd
if ! chroot "$ROOT" id tw220 >/dev/null 2>&1; then
  chroot "$ROOT" useradd -m -s /bin/bash -G sudo,adm,video,render,audio,netdev tw220
fi
echo "tw220:$PASS" | chroot "$ROOT" chpasswd
chroot "$ROOT" usermod -aG sudo,adm,video,render,audio,netdev tw220

say "默认浏览器：Chromium（10 阶段已装）"
mkdir -p "$ROOT/home/tw220/.config"
cat > "$ROOT/home/tw220/.config/mimeapps.list" <<'EOF'
[Default Applications]
x-scheme-handler/http=chromium.desktop
x-scheme-handler/https=chromium.desktop
text/html=chromium.desktop
EOF
chroot "$ROOT" chown -R tw220:tw220 /home/tw220/.config

say "locale（zh_CN.UTF-8 + en_US.UTF-8）"
chroot "$ROOT" sed -i 's/^# *zh_CN.UTF-8/zh_CN.UTF-8/; s/^# *en_US.UTF-8/en_US.UTF-8/' /etc/locale.gen
chroot "$ROOT" locale-gen
cat > "$ROOT/etc/default/locale" <<'EOF'
LANG=zh_CN.UTF-8
LANGUAGE=zh_CN:zh
LC_ALL=zh_CN.UTF-8
EOF
chroot "$ROOT" ln -sf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime
echo 'Asia/Shanghai' > "$ROOT/etc/timezone"

say "fstab（root=PARTUUID，ESP 挂 /boot/efi）"
cat > "$ROOT/etc/fstab" <<EOF
# <file system>                        <mount point>  <type>  <options>                     <dump> <pass>
PARTUUID=$LINUX_PARTUUID                /              ext4    rw,relatime,errors=remount-ro 0      1
UUID=$ESP_UUID                          /boot/efi      vfat    rw,relatime,fmask=0022,dmask=0022,codepage=437,iocharset=ascii,shortname=mixed,errors=remount-ro 0 2
EOF
mkdir -p "$ROOT/boot/efi"

say "GDM 自动登录 tw220"
mkdir -p "$ROOT/etc/gdm3"
cat > "$ROOT/etc/gdm3/custom.conf" <<'EOF'
[daemon]
AutomaticLoginEnable=true
AutomaticLogin=tw220
WaylandEnable=true
EOF

say "启用服务（chroot 里只建 symlink）"
for unit in gdm3 NetworkManager ssh systemd-timesyncd; do
  chroot "$ROOT" systemctl enable "$unit" >/dev/null 2>&1 || echo "  ! $unit enable 跳过"
done

say "卸载 policy-rc.d（否则开机上所有服务都不会被 systemd 拉起）"
rm -f "$ROOT/usr/sbin/policy-rc.d"

say "machine-id 清空（开机重新生成）"
: > "$ROOT/etc/machine-id"

say "apt 源换回 https（ca-certificates 已装）"
sed -i 's|http://mirrors.aliyun.com/ubuntu|https://mirrors.aliyun.com/ubuntu|' "$ROOT/etc/apt/sources.list"

say "清理"
chroot "$ROOT" apt-get clean
rm -rf "$ROOT"/var/lib/apt/lists/* "$ROOT"/tmp/* "$ROOT"/var/tmp/*

say "配置结果"
chroot "$ROOT" bash -c 'grep -E "^(LANG|LC_ALL)" /etc/default/locale; getent passwd tw220; ls -l /etc/gdm3/custom.conf; cat /etc/fstab | grep -v "#" | sed "/^$/d"'
