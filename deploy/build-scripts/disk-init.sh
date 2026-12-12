#!/bin/bash
# 阶段 B（初始化）：抹掉旧表，重建 5 分区 GPT 并格式化。★破坏性操作★
#
# 三道闸门，缺一不执行：
#   1. find_disk 认出的盘必须符合已知布局（旧 6 分区表或新 5 分区表，扇区数核对）
#   2. $BACKUP_DIR 里阶段 A 的产物必须齐全
#   3. 盘上没有挂载点
#
# 布局见 disk-layout.conf。PARTUUID / fs UUID 按 conf 设置（多数沿用旧值，
# 所以 GRUB 菜单和 rootfs /etc/fstab 的引用一行不用改）。
#
# 用法: sudo bash $HOME/work/tw220/deploy/build-scripts/disk-init.sh
set -euo pipefail
BASE="$(cd "$(dirname "$0")/../.." && pwd)"
. "$BASE/deploy/build-scripts/disk-common.sh"

DISK=$(find_disk) || { echo "ERROR: 找不到设备盘" >&2; exit 1; }
assert_512_lba "$DISK"
assert_no_mounts "$DISK"

echo "== 闸门 1：现有表核对（$DISK，接受旧 6 分区表或新 5 分区表）"
T=$(sgdisk -p "$DISK")
total=$(cat /sys/block/$(basename "$DISK")/size)
[ "$total" = "$OLD_DISK_SECTORS" ] || { echo "ERROR: 扇区数 $total != $OLD_DISK_SECTORS" >&2; exit 1; }
nparts=$(grep -cE '^ +[0-9]+' <<<"$T")
if [ "$nparts" = 6 ] && grep -qw DEBISO <<<"$T"; then
    guid=$(awk -F': ' '/Disk identifier/{print $2}' <<<"$T")
    [ "$guid" = "$OLD_DISK_GUID" ] || { echo "ERROR: 磁盘 GUID $guid != $OLD_DISK_GUID" >&2; exit 1; }
    for name in 'Microsoft reserved' 'EFI system partition' EWOKOS TW220ROOT; do
        grep -qw "$name" <<<"$T" || { echo "ERROR: 旧表缺分区名 $name" >&2; exit 1; }
    done
    echo "OK：旧表特征匹配（将从 6 分区重建为 5 分区）"
elif [ "$nparts" = 5 ]; then
    for name in EFI BOOT EWOKOS LINUX RECOVERY; do
        grep -qw "$name" <<<"$T" || { echo "ERROR: 新表缺分区名 $name" >&2; exit 1; }
    done
    echo "OK：已是新 5 分区表（原地重初始化）"
else
    echo "ERROR: 分区数 $nparts 既不是旧 6 分区表也不是新 5 分区表，拒绝操作" >&2
    exit 1
fi

echo "== 闸门 2：备份产物检查"
for f in gpt-backup.bin esp.tar.gz boot.tar.gz ewokos.tar.gz rootfs.tar.gz recovery.tar.gz \
         esp-manifest.txt boot-manifest.txt ewokos-manifest.txt rootfs-manifest.txt recovery-manifest.txt; do
    [ -s "$BACKUP_DIR/$f" ] || { echo "ERROR: 缺 $BACKUP_DIR/$f —— 先跑 disk-backup.sh" >&2; exit 1; }
done
echo "OK：$BACKUP_DIR"

echo "== 闸门 3 通过，5 秒后抹盘（Ctrl-C 取消）…"
sleep 5

# ---- 分区几何（512B 扇区；MiB×2048）----
last_usable=$((OLD_DISK_SECTORS - 34))                    # GPT 备份头前的最后可用扇区
rec_sect=$((RECOVERY_SIZE_MIB * 2048))
p5_start=$((last_usable - rec_sect + 1))                  # RECOVERY 钉在盘尾
p4_end=$((p5_start - 1))
p1_start=2048;                p1_end=$((p1_start + EFI_SIZE_MIB    * 2048 - 1))
p2_start=$((p1_end + 1));     p2_end=$((p2_start + BOOT_SIZE_MIB   * 2048 - 1))
p3_start=$((p2_end + 1));     p3_end=$((p3_start + EWOKOS_SIZE_MIB * 2048 - 1))
p4_start=$((p3_end + 1))

echo "== 抹旧表 + 建 5 分区（每条独立 sgdisk 调用——13.1 的教训：同命令删+建不生效）"
sgdisk --zap-all "$DISK"
sgdisk --new=1:$p1_start:$p1_end "$DISK"
sgdisk --new=2:$p2_start:$p2_end "$DISK"
sgdisk --new=3:$p3_start:$p3_end "$DISK"
sgdisk --new=4:$p4_start:$p4_end "$DISK"
sgdisk --new=5:$p5_start:$last_usable "$DISK"
# 类型 / GPT 名 / PARTUUID（对已存在分区设属性，一分区一条命令）。
# p2 EA00(Linux /boot)、p3 8305(Linux root arm64)——EwokOS rootfs 扫描依赖，见 disk-layout.conf。
sgdisk --typecode=1:EF00 --change-name=1:EFI      --partition-guid=1:$EFI_PARTUUID      "$DISK"
sgdisk --typecode=2:EA00 --change-name=2:BOOT     --partition-guid=2:$BOOT_PARTUUID     "$DISK"
sgdisk --typecode=3:8305 --change-name=3:EWOKOS   --partition-guid=3:$EWOKOS_PARTUUID   "$DISK"
sgdisk --typecode=4:8300 --change-name=4:LINUX    --partition-guid=4:$LINUX_PARTUUID    "$DISK"
sgdisk --typecode=5:8300 --change-name=5:RECOVERY --partition-guid=5:$RECOVERY_PARTUUID "$DISK"

blockdev --rereadpt "$DISK"; sleep 2; partx -u "$DISK" 2>/dev/null || true

echo "== 格式化（fs UUID 按 conf，沿用旧值；BOOT/RECOVERY 是 FAT32——前者 EwokOS loader 只读 FAT 卷，后者是恢复分区走 UEFI SimpleFileSystem）"
mkfs.vfat -F 32 -n "$EFI_LABEL" -i "$EFI_FAT_UUID" "${DISK}1"
mkfs.vfat -F 32 -n "$BOOT_LABEL" -i "$BOOT_FAT_UUID" "${DISK}2"
mkfs.ext3 -F                      -U "$EWOKOS_FS_UUID"   "${DISK}3"
mkfs.ext4 -F -L "$LINUX_LABEL"    -U "$LINUX_FS_UUID"    "${DISK}4"
mkfs.vfat -F 32 -n "$RECOVERY_LABEL" -i "$RECOVERY_FAT_UUID" "${DISK}5"

echo "== 结果"
sgdisk -p "$DISK" | tee "$BASE/deploy/out/partitions-after.txt"
blkid | grep -F "$DISK"

# 自检：恰好 5 个分区、名字/类型/IDs 与 conf 一致
T=$(sgdisk -p "$DISK")
nparts=$(grep -cE '^ +[0-9]+' <<<"$T")
[ "$nparts" = 5 ] || { echo "ERROR: 新表分区数 $nparts != 5" >&2; exit 1; }
grep -qw DEBISO <<<"$T" && { echo "ERROR: 新表残留 DEBISO" >&2; exit 1; }
grep -qE 'Microsoft reserved|EF00 +EFI system' <<<"$T" && { echo "ERROR: 新表残留 Windows 分区类型" >&2; exit 1; }
for pair in "EFI:$EFI_PARTUUID" "BOOT:$BOOT_PARTUUID" "EWOKOS:$EWOKOS_PARTUUID" \
            "LINUX:$LINUX_PARTUUID" "RECOVERY:$RECOVERY_PARTUUID"; do
    grep -q "${pair#*:}" <<<"$(blkid)" || { echo "ERROR: PARTUUID ${pair#*:} 未生效" >&2; exit 1; }
done
echo "== 初始化完成（5 分区，无 Windows 残留）。下一步: disk-restore.sh"
