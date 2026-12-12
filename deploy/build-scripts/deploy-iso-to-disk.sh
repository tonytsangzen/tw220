#!/bin/bash
# 把 Debian 安装用的 ISO + hd-media 引导文件写进尾部 DEBISO 分区（sda6）
#
# 前置：sda6 已格式化（FAT32，label DEBISO）——这一步需要用户自己执行：
#   sudo mkfs.vfat -F 32 -n DEBISO /dev/sda6
#
# 用法：sudo bash $HOME/work/tw220/deploy/build-scripts/deploy-iso-to-disk.sh
set -euo pipefail

BASE="$(cd "$(dirname "$0")/../.." && pwd)"
ISO_DIR=$BASE/iso
DEV=${ISO_DEV:-/dev/sda6}
MNT=${ISO_MNT:-/mnt/isodisk}

ISO_NAME=debian-13.7.0-arm64-DVD-1.iso
ISO_SUM=8a205a71b64d4e1667adcdb4b3c4e7dce914845e8afdca5a189972b06f92f9d7

say() { printf '>> %s\n' "$*"; }

[ "$(id -u)" -eq 0 ] || { echo "需要 root（sudo）" >&2; exit 1; }
for f in "$ISO_DIR/$ISO_NAME" "$ISO_DIR/hd-media/vmlinuz" "$ISO_DIR/hd-media/initrd.gz"; do
  [ -s "$f" ] || { echo "缺文件：$f" >&2; exit 1; }
done

mkdir -p "$MNT"
mountpoint -q "$MNT" && umount "$MNT"
mount -t vfat "$DEV" "$MNT" || { echo "挂不上 $DEV（是不是还没格式化？）" >&2; exit 1; }
say "$DEV → $MNT（剩余空间：$(df -h "$MNT" | awk 'NR==2{print $4}')）"

say "拷贝 ISO（3.7 GiB，FAT32 单文件上限 4 GiB，刚好放得下）"
cp -f "$ISO_DIR/$ISO_NAME" "$MNT/"
cp -f "$ISO_DIR/hd-media/vmlinuz"   "$MNT/"
cp -f "$ISO_DIR/hd-media/initrd.gz" "$MNT/"
sync

say "== 校验（盘上读回的 SHA256）=="
got=$(sha256sum "$MNT/$ISO_NAME" | awk '{print $1}')
[ "$got" = "$ISO_SUM" ] && say "ISO OK  $got" || { say "ISO 校验失败：$got"; exit 1; }
ls -l "$MNT"

umount "$MNT"
say "已卸载 $MNT"
