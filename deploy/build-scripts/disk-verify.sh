#!/bin/bash
# 阶段 D（校验）：分区表 / IDs / 文件系统 / 内容逐字节核对 / Windows 残留检查。
# 全部通过才允许 cleanup。报告写 $BACKUP_DIR/verify-report.txt。
#
# BOOT 校验：只读 fsck.vfat + sha256sums.txt 自检 + EwokOS loader/payload 对
# deploy/assets/ewokos 留档哈希 + 与备份清单 diff。
#
# 用法: sudo bash $HOME/work/tw220/deploy/build-scripts/disk-verify.sh
set -uo pipefail
BASE="$(cd "$(dirname "$0")/../.." && pwd)"
. "$BASE/deploy/build-scripts/disk-common.sh"

DISK=$(find_disk) || { echo "ERROR: 找不到设备盘" >&2; exit 1; }
REPORT="$BACKUP_DIR/verify-report.txt"
: > "$REPORT"
FAILS=0
ok()   { echo "PASS  $*" | tee -a "$REPORT"; }
bad()  { echo "FAIL  $*" | tee -a "$REPORT"; FAILS=$((FAILS+1)); }
chk()  { if eval "$2" 2>>"$REPORT.err"; then ok "$1"; else bad "$1（详见 verify-report.err）"; fi; }

N_ESP=$(part_by_name "$DISK" EFI)     || exit 1
N_BOOT=$(part_by_name "$DISK" BOOT)   || exit 1
N_EWK=$(part_by_name "$DISK" EWOKOS)  || exit 1
N_LNX=$(part_by_name "$DISK" LINUX)   || exit 1
N_REC=$(part_by_name "$DISK" RECOVERY)|| exit 1
BOOT_FAT_UUID_DASH="${BOOT_FAT_UUID:0:4}-${BOOT_FAT_UUID:4}"
REC_FAT_UUID_DASH="${RECOVERY_FAT_UUID:0:4}-${RECOVERY_FAT_UUID:4}"

echo "== TW220 磁盘校验 $(date '+%F %T')  盘=$DISK" >> "$REPORT"

echo "[1/6] 分区表"
T=$(sgdisk -p "$DISK")
nparts=$(grep -cE '^ +[0-9]+' <<<"$T")
[ "$nparts" = 5 ] && ok "恰好 5 个分区" || bad "分区数 $nparts != 5"
chk "GPT 名 EFI/BOOT/EWOKOS/LINUX/RECOVERY 齐全" "grep -qw EFI <<<\"\$T\" && grep -qw BOOT <<<\"\$T\" && grep -qw EWOKOS <<<\"\$T\" && grep -qw LINUX <<<\"\$T\" && grep -qw RECOVERY <<<\"\$T\""
chk "无 Windows 分区类型（MSR 0C01 / recovery 2700 / basic data 0700）" \
    "! grep -qE '0C01| 2700| 0700|Microsoft reserved|Microsoft basic' <<<\"\$T\""
chk "分区类型 BOOT=EA00(/boot)、EWOKOS=8305(arm64 root)——EwokOS rootfs 扫描依赖" \
    "grep -q 'EA00  BOOT' <<<\"\$T\" && grep -q '8305  EWOKOS' <<<\"\$T\""
chk "PARTUUID 与 conf 一致" \
    "blkid | grep -q \$EFI_PARTUUID && blkid | grep -q \$BOOT_PARTUUID && blkid | grep -q \$EWOKOS_PARTUUID && blkid | grep -q \$LINUX_PARTUUID && blkid | grep -q \$RECOVERY_PARTUUID"
chk "fs UUID / FAT 卷 ID 与 conf 一致" \
    "blkid | grep -q 'A022-7755' && blkid | grep -q '$BOOT_FAT_UUID_DASH' && blkid | grep -q \$EWOKOS_FS_UUID && blkid | grep -q \$LINUX_FS_UUID && blkid | grep -q '$REC_FAT_UUID_DASH'"
chk "全盘无 NTFS" "! blkid | grep -qi ntfs"

echo "[2/6] 文件系统检查（只读 fsck）"
chk "fsck.vfat p$N_ESP ESP"  "fsck.vfat -vn ${DISK}${N_ESP}"
chk "fsck.vfat p$N_BOOT BOOT" "fsck.vfat -vn ${DISK}${N_BOOT}"
chk "e2fsck p$N_EWK EWOKOS"  "e2fsck -fn ${DISK}${N_EWK}"
chk "e2fsck p$N_LNX LINUX"   "e2fsck -fn ${DISK}${N_LNX}"
chk "fsck.vfat p$N_REC RECOVERY" "fsck.vfat -vn ${DISK}${N_REC}"

echo "[3/6] 挂载 + 内容核对"
rm -rf "$MNT"; mkdir -p "$MNT"/{esp,boot,ewokos,linux,recovery}
mount -o ro "${DISK}${N_ESP}"  "$MNT/esp"    || bad "挂载 ESP"
mount -o ro "${DISK}${N_BOOT}" "$MNT/boot"   || bad "挂载 BOOT"
mount -o ro "${DISK}${N_EWK}"  "$MNT/ewokos" || bad "挂载 EWOKOS"
mount -o ro "${DISK}${N_LNX}"  "$MNT/linux"  || bad "挂载 LINUX"
mount -o ro "${DISK}${N_REC}"  "$MNT/recovery" || bad "挂载 RECOVERY"
trap 'umount_all' EXIT

# ---- ESP：期望清单 = 备份白名单哈希 + 新 GRUB/菜单哈希；实际清单必须与之完全一致
GRUB=$BASE/deploy/out/grubaa64.efi.signed
MENU=$BASE/deploy/tw220-grub-menu.cfg
WL='./EFI/Boot/BOOTAA64.EFI ./EFI/Boot/mmaa64.efi
./EFI/tw220/shimaa64.efi ./EFI/tw220/mmaa64.efi ./EFI/tw220/MOK.der
./EFI/tw220-enroll/shimaa64.efi ./EFI/tw220-enroll/grubaa64.efi
./mmaa64.efi'
expected=$BACKUP_DIR/esp-expected.txt; : > "$expected"
for p in $WL; do
    h=$(get_manifest_hash "$BACKUP_DIR/esp-manifest.txt" "$p")
    [ -n "$h" ] && echo "$h  $p" >> "$expected" || bad "备份清单缺 $p"
done
g=$(sha256sum "$GRUB" | awk '{print $1}')
echo "$g  ./EFI/Boot/grubaa64.efi"  >> "$expected"
echo "$g  ./EFI/tw220/grubaa64.efi" >> "$expected"
echo "$(sha256sum "$MENU" | awk '{print $1}')  ./grub.cfg" >> "$expected"
LC_ALL=C sort -k2 "$expected" -o "$expected"
manifest_fs "$MNT/esp" /tmp/new-esp-manifest.txt
# Persisted_Capsules.bin = 设备固件每次启动自动写回的 capsule 状态（Windows 时代
# 的 NVRAM pending，只能被 Windows 消费；删除后固件会再生）——记为固件豁免项。
grep -v '  \./Persisted_Capsules\.bin$' /tmp/new-esp-manifest.txt \
    > /tmp/new-esp-manifest.filt.txt && mv /tmp/new-esp-manifest.filt.txt /tmp/new-esp-manifest.txt
if diff -u "$expected" /tmp/new-esp-manifest.txt >> "$REPORT.err" 2>&1; then
    ok "ESP 11 个文件逐字节一致（白名单 + 新 GRUB/菜单）"
else
    bad "ESP 内容与期望不符（详见 verify-report.err）"
fi
chk "ESP 无 EFI/Microsoft"             "! [ -e '$MNT/esp/EFI/Microsoft' ]"
ok "Persisted_Capsules.bin: 固件每次启动自动写回的豁免项（非部署内容,删除会再生）"
chk "ESP 无 bootaa64.efi.winbak"       "! [ -e '$MNT/esp/EFI/Boot/bootaa64.efi.winbak' ]"
chk "ESP 无 System Volume Information" "! [ -e '$MNT/esp/System Volume Information' ]"
chk "ESP 无 /q8b（已迁 BOOT）"          "! [ -e '$MNT/esp/q8b' ]"
chk "ESP 无 /EFI/EWOKOS（已迁 BOOT）"   "! [ -e '$MNT/esp/EFI/EWOKOS' ]"
chk "ESP 无旧内核文件（已挪 BOOT）" \
    "! [ -e '$MNT/esp/EFI/tw220/Image' ] && ! [ -e '$MNT/esp/EFI/tw220/initrd.img' ] && ! [ -e '$MNT/esp/EFI/tw220/sc8280xp-ntmer-tw220.dtb' ]"

# ---- BOOT：清单对备份 + sha256sums 自检 + EwokOS 对本地留档
manifest_fs "$MNT/boot" /tmp/new-boot-manifest.txt
if diff -u "$BACKUP_DIR/boot-manifest.txt" /tmp/new-boot-manifest.txt >> "$REPORT.err" 2>&1; then
    ok "BOOT $(wc -l < /tmp/new-boot-manifest.txt) 个文件与备份逐字节一致"
else
    bad "BOOT 内容与备份不一致（详见 verify-report.err）"
fi
chk "BOOT sha256sums.txt 自检" "( cd '$MNT/boot' && sha256sum -c sha256sums.txt )"
for pair in "q8b/KERNEL.BIN:kernel.bin" "q8b/INITRAMFS.IMG:initramfs.img" \
            "EFI/EWOKOS/BOOTAA64.EFI:BOOTAA64.EFI.signed"; do
    new=${pair%%:*}; ref="$ASSETS_EWOKOS/${pair#*:}"
    a=$(sha256sum "$MNT/boot/$new" 2>/dev/null | awk '{print $1}')
    b=$(sha256sum "$ref" 2>/dev/null | awk '{print $1}')
    if [ -n "$a" ] && [ "$a" = "$b" ]; then ok "BOOT/$new == 留档 ${pair#*:}"; else bad "BOOT/$new 哈希不符"; fi
done
chk "BOOT/linux 三件齐全" \
    "[ -s '$MNT/boot/linux/Image' ] && [ -s '$MNT/boot/linux/initrd.img' ] && [ -s '$MNT/boot/linux/sc8280xp-ntmer-tw220.dtb' ]"

# ---- EWOKOS / LINUX / RECOVERY：全量清单 diff（必须完全一致）
manifest_fs "$MNT/ewokos" /tmp/new-ewokos-manifest.txt
if diff -u "$BACKUP_DIR/ewokos-manifest.txt" /tmp/new-ewokos-manifest.txt >> "$REPORT.err" 2>&1; then
    ok "EWOKOS $(wc -l < /tmp/new-ewokos-manifest.txt) 个文件逐字节一致"
else
    bad "EWOKOS 内容与备份不一致（详见 verify-report.err）"
fi
manifest_fs "$MNT/linux" /tmp/new-rootfs-manifest.txt 1
if diff -u "$BACKUP_DIR/rootfs-manifest.txt" /tmp/new-rootfs-manifest.txt >> "$REPORT.err" 2>&1; then
    ok "LINUX rootfs $(wc -l < /tmp/new-rootfs-manifest.txt) 个文件逐字节一致"
else
    bad "LINUX rootfs 内容与备份不一致（详见 verify-report.err）"
fi
chk "rootfs /etc/fstab 根项 PARTUUID 未变" "grep -q \"PARTUUID=\$LINUX_PARTUUID\" '$MNT/linux/etc/fstab'"
chk "rootfs /etc/fstab ESP 项 UUID=A022-7755 未变" "grep -q 'UUID=A022-7755' '$MNT/linux/etc/fstab'"
chk "rootfs 挂载点目录齐全（proc/sys/dev/run/tmp/mnt/media）" \
    "for d in proc sys dev run tmp mnt media; do [ -d \"$MNT/linux/\$d\" ] || false; done"

manifest_fs "$MNT/recovery" /tmp/new-recovery-manifest.txt
if diff -u "$BACKUP_DIR/recovery-manifest.txt" /tmp/new-recovery-manifest.txt >> "$REPORT.err" 2>&1; then
    ok "RECOVERY $(wc -l < /tmp/new-recovery-manifest.txt) 个文件逐字节一致"
else
    bad "RECOVERY 内容与备份不一致（详见 verify-report.err）"
fi
chk "RECOVERY sha256sums.txt 自检（镜像预校验基准）" "( cd '$MNT/recovery' && sha256sum -c sha256sums.txt )"
chk "RECOVERY EFI 程序 = deploy/out 签名件" "cmp -s '$MNT/recovery/EFI/REC/BOOTAA64.EFI' '$BASE/deploy/out/rec-BOOTAA64.efi.signed'"
chk "RECOVERY 内核 = BOOT/linux/Image（同一颗）" "cmp -s '$MNT/recovery/EFI/REC/Image' '$MNT/boot/linux/Image'"
chk "RECOVERY 恢复三件齐全" \
    "[ -s '$MNT/recovery/rootfs.img.gz' ] && [ -s '$MNT/recovery/boot.img.gz' ] && [ -s '$MNT/recovery/initrd.img' ]"

echo; echo "== 各分区用量" >> "$REPORT"
df -h "$MNT"/esp "$MNT"/boot "$MNT"/ewokos "$MNT"/linux "$MNT"/recovery >> "$REPORT"

if [ "$FAILS" = 0 ]; then
    echo "== 校验结果: PASS（0 失败）" | tee -a "$REPORT"
    exit 0
else
    echo "== 校验结果: FAIL（$FAILS 项失败，见 $REPORT）" | tee -a "$REPORT"
    exit 1
fi
