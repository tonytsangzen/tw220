#!/bin/bash
# 阶段 A（备份）：把 5 个分区的内容备份到 Mac（$BACKUP_DIR）。全程只读，不动盘。
# 2026-11-13 起按 GPT 分区名定位（EFI/BOOT/EWOKOS/LINUX/RECOVERY），BOOT 也纳入备份。
#
# 产出：gpt-backup.bin、partitions-before.txt、old-blkid.txt，
#       esp.tar.gz boot.tar.gz ewokos.tar.gz rootfs.tar.gz recovery.tar.gz
#       及各分区同名 -manifest.txt（sha256 清单）、backup-summary.txt
#
# 用法: sudo bash $HOME/work/tw220/deploy/build-scripts/disk-backup.sh
set -euo pipefail
BASE="$(cd "$(dirname "$0")/../.." && pwd)"
. "$BASE/deploy/build-scripts/disk-common.sh"

DISK=$(find_disk) || { echo "ERROR: 找不到设备盘" >&2; exit 1; }
echo "== 设备盘: $DISK"
assert_512_lba "$DISK"
assert_no_mounts "$DISK"

N_ESP=$(part_by_name "$DISK" EFI)
N_BOOT=$(part_by_name "$DISK" BOOT)
N_EWK=$(part_by_name "$DISK" EWOKOS)
N_LNX=$(part_by_name "$DISK" LINUX)
N_REC=$(part_by_name "$DISK" RECOVERY)

mkdir -p "$BACKUP_DIR"
M="$MNT-backup"; rm -rf "$M"; mkdir -p "$M"/{esp,boot,ewokos,root,recovery}
trap 'for s in esp boot ewokos root recovery; do umount "$M/$s" 2>/dev/null || true; done' EXIT

echo "== [1/4] GPT 备份"
sgdisk -b "$BACKUP_DIR/gpt-backup.bin" "$DISK"
sgdisk -p "$DISK" > "$BACKUP_DIR/partitions-before.txt"
blkid | grep -F "$DISK" > "$BACKUP_DIR/old-blkid.txt" || true

echo "== [2/4] 各分区清单（sha256）+ 全量 tar"
mount -o ro "${DISK}${N_ESP}" "$M/esp"
manifest_fs "$M/esp" "$BACKUP_DIR/esp-manifest.txt"
tar -C "$M/esp" -czf "$BACKUP_DIR/esp.tar.gz" .
umount "$M/esp"

mount -o ro "${DISK}${N_BOOT}" "$M/boot"
manifest_fs "$M/boot" "$BACKUP_DIR/boot-manifest.txt"
tar -C "$M/boot" -czf "$BACKUP_DIR/boot.tar.gz" .
umount "$M/boot"

mount -o ro "${DISK}${N_EWK}" "$M/ewokos"
manifest_fs "$M/ewokos" "$BACKUP_DIR/ewokos-manifest.txt"
tar -C "$M/ewokos" -czf "$BACKUP_DIR/ewokos.tar.gz" --exclude=./lost+found .
umount "$M/ewokos"

mount -o ro "${DISK}${N_LNX}" "$M/root"
manifest_fs "$M/root" "$BACKUP_DIR/rootfs-manifest.txt" 1
tar -C "$M/root" -czf "$BACKUP_DIR/rootfs.tar.gz" \
    --numeric-owner --xattrs --xattrs-include='*' --acls \
    --exclude=./proc --exclude=./sys --exclude=./dev --exclude=./run \
    --exclude=./tmp --exclude=./mnt --exclude=./media --exclude=./lost+found \
    .
umount "$M/root"

mount -o ro "${DISK}${N_REC}" "$M/recovery"
manifest_fs "$M/recovery" "$BACKUP_DIR/recovery-manifest.txt"
tar -C "$M/recovery" -czf "$BACKUP_DIR/recovery.tar.gz" .
umount "$M/recovery"

echo "== [3/4] 归档完整性（gzip -t）"
for f in esp.tar.gz boot.tar.gz ewokos.tar.gz rootfs.tar.gz recovery.tar.gz; do
    gzip -t "$BACKUP_DIR/$f"
done

echo "== [4/4] 汇总"
{
    echo "备份时间: $(date '+%F %T')"
    echo "设备盘: $DISK（分区号 ESP=$N_ESP BOOT=$N_BOOT EWOKOS=$N_EWK LINUX=$N_LNX RECOVERY=$N_REC）"
    du -sh "$BACKUP_DIR"/* | sort -k2
    echo
    echo "ESP 文件数:    $(wc -l < "$BACKUP_DIR/esp-manifest.txt")"
    echo "BOOT 文件数:   $(wc -l < "$BACKUP_DIR/boot-manifest.txt")"
    echo "EWOKOS 文件数: $(wc -l < "$BACKUP_DIR/ewokos-manifest.txt")"
    echo "rootfs 文件数: $(wc -l < "$BACKUP_DIR/rootfs-manifest.txt")"
    echo "RECOVERY 文件数: $(wc -l < "$BACKUP_DIR/recovery-manifest.txt")"
} > "$BACKUP_DIR/backup-summary.txt"
cat "$BACKUP_DIR/backup-summary.txt"

for f in gpt-backup.bin esp.tar.gz boot.tar.gz ewokos.tar.gz rootfs.tar.gz recovery.tar.gz \
         esp-manifest.txt boot-manifest.txt ewokos-manifest.txt rootfs-manifest.txt recovery-manifest.txt; do
    [ -s "$BACKUP_DIR/$f" ] || { echo "ERROR: 缺 $BACKUP_DIR/$f" >&2; exit 1; }
done
echo "== 备份完成：$BACKUP_DIR"
