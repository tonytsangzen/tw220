#!/bin/bash
# 在 debootstrap 出来的 /var/tmp/rootfs 里做系统配置（在 VM 里以 root 运行）
# 用法：sudo bash setup-rootfs.sh <rootfs目录> <root分区PARTUUID>
set -euo pipefail
ROOT=${1:-/var/tmp/rootfs}
PARTUUID=${2:-}
R=$ROOT

# 1) 镜像源换科大（宿主实测 4.9MB/s，deb.debian.org 只有 143KB/s）
cat > $R/etc/apt/sources.list <<'SRC'
deb https://mirrors.ustc.edu.cn/debian trixie main contrib non-free-firmware
deb https://mirrors.ustc.edu.cn/debian trixie-updates main contrib non-free-firmware
deb https://mirrors.ustc.edu.cn/debian-security trixie-security main contrib non-free-firmware
SRC

# 2) 主机名 / hosts
echo tw220 > $R/etc/hostname
cat > $R/etc/hosts <<'H'
127.0.0.1 localhost
127.0.1.1 tw220
H

# 3) fstab（root 用 PARTUUID，boot 用 ESP 的 FAT UUID）
cat > $R/etc/fstab <<FST
# <device> <mount> <type> <options> <dump> <pass>
${PARTUUID:+PARTUUID=$PARTUUID / ext4 defaults,noatime 0 1}
UUID=A022-7755 /boot/efi vfat defaults,noatime 0 2
FST

# 4) root 初始密码（来自 TW220_PASS 环境变量，登录后请修改）
echo "root:${TW220_PASS:?请设置 TW220_PASS 环境变量（root 初始密码）}" | chroot $R chpasswd

# 5) 串口与本地控制台都要有 getty（键盘已经可用，tty0 是主要入口）
systemctl --root=$R enable getty@tty0.service 2>/dev/null || \
    ln -sf /lib/systemd/system/getty@.service $R/etc/systemd/system/getty.target.wants/getty@tty0.service 2>/dev/null || true
mkdir -p $R/etc/systemd/system/serial-getty@ttyAMA0.service.d
cat > $R/etc/systemd/system/serial-getty@ttyAMA0.service.d/override.conf <<'O'
[Service]
ExecStart=
ExecStart=-/sbin/agetty -o '-p -- \\u' --keep-baud 115200,38400,9600 ttyAMA0 vt102
O

# 6) 关掉不需要的服务，避免首启卡住
systemctl --root=$R disable e2scrub_reap.service 2>/dev/null || true

# 7) 内核模块目录（模块包解到这里；本次绝大多数关键驱动已 builtin）
mkdir -p $R/lib/modules

echo "--- 骨架配置完成 ---"
ls -l $R/etc/fstab $R/etc/hostname
