#!/bin/bash
# 在 /var/tmp/newroot 里执行命令（自动 bind /dev /proc /sys /mnt/iso）
# 用法：sudo bash chroot-do.sh <command...>
set -euo pipefail
R=/var/tmp/newroot
ISO=/mnt/iso

mkdir -p "$R/mnt/iso"
mountpoint -q "$ISO" || mount -o loop,ro $HOME/work/tw220/iso/debian-13.7.0-arm64-DVD-1.iso "$ISO"
mountpoint -q "$R/mnt/iso" || mount --bind "$ISO" "$R/mnt/iso"
for d in dev proc sys; do
  mountpoint -q "$R/$d" || mount --bind "/$d" "$R/$d"
done
mountpoint -q "$R/dev/pts" || mount --bind /dev/pts "$R/dev/pts"

rc=0
chroot "$R" /usr/bin/env -i \
  HOME=/root TERM=xterm PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
  DEBIAN_FRONTEND=noninteractive LC_ALL=C \
  ${TW220_PASS:+TW220_PASS="$TW220_PASS"} \
  "$@" || rc=$?

for d in dev/pts dev proc sys mnt/iso; do umount "$R/$d" 2>/dev/null || true; done
exit $rc
