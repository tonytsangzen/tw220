#!/bin/bash
# 离线生成恢复镜像并导入 RECOVERY 分区（FAT32 只读恢复分区的"离线生成"端）。
# 在 arm64 构建机上以 root 跑；RECOVERY 分区会被重新格式化——它上面
# 任何旧内容（如 Debian 安装器 payload）都会被丢弃。
#
# 产出（RECOVERY 分区根目录）：
#   EFI/REC/BOOTAA64.EFI  恢复 EFI 程序（MOK 签名，build-recovery-efi.sh 产物）
#   EFI/REC/Image         恢复内核（取自 BOOT 分区 /linux/Image，与日常引导同一颗）
#   initrd.img            恢复 initramfs（deploy/out/initrd.img，含 recovery-run + e2fsprogs）
#   rootfs.img.gz         紧凑 ext4 镜像（当前 LINUX 分区内容的整树拷贝，6G 容器）
#   boot.img.gz           BOOT 分区原始镜像（dd | gzip）
#   sha256sums.txt        两个镜像的哈希（recovery-run 写入前强制预校验）
#   README.txt
#
# 前置：build-recovery-efi.sh 与 build-initramfs.sh 已跑过。
# 用法: sudo bash $HOME/work/tw220/deploy/build-scripts/recovery-build.sh
set -euo pipefail
BASE="$(cd "$(dirname "$0")/../.." && pwd)"
. "$BASE/deploy/build-scripts/disk-common.sh"

IMG_SIZE_GB=${IMG_SIZE_GB:-6}
# gzip 级别：默认 -6（比 -9 快约 2 倍、体积只差 5%，8G 分区装得下）。
# 恢复端是不论级别的 .gz，recovery-run 用 gunzip/zcat 读，无差别。
GZIP_OPT=${GZIP_OPT:--6}

DISK=$(find_disk) || { echo "ERROR: 找不到设备盘" >&2; exit 1; }
N_BOOT=$(part_by_name "$DISK" BOOT)
N_LNX=$(part_by_name "$DISK" LINUX)
N_REC=$(part_by_name "$DISK" RECOVERY)
assert_no_mounts "$DISK"

REC_SIGNED=$BASE/deploy/out/rec-BOOTAA64.efi.signed
INITRD=$BASE/deploy/out/initrd.img
DTB=$BASE/deploy/out/sc8280xp-ntmer-tw220.dtb
for f in "$REC_SIGNED" "$INITRD" "$DTB"; do
    [ -s "$f" ] || { echo "ERROR: 缺 $f（先跑 build-recovery-efi.sh / build-initramfs.sh）" >&2; exit 1; }
done

WORK=/var/tmp/tw220-rec-build
rm -rf "$WORK"; mkdir -p "$WORK"/{rootmnt,imgmnt}
trap 'umount "$WORK"/rootmnt "$WORK"/imgmnt 2>/dev/null || true; [ -n "${LOOPDEV:-}" ] && losetup -d "$LOOPDEV" 2>/dev/null; true' EXIT

echo "== [1/6] rootfs.img.gz：当前 LINUX 整树 → 紧凑 ext4 镜像（${IMG_SIZE_GB}G 容器）"
if [ -s "$WORK/rootfs.img.gz" ]; then
    echo "   已存在，跳过（$WORK 是上次中断的产物）"
else
mkdir -p "$WORK"/rootmnt
mount -o ro "${DISK}${N_LNX}" "$WORK"/rootmnt
tar -C "$WORK"/rootmnt -czf "$WORK"/rootfs.tar.gz \
    --numeric-owner --xattrs --xattrs-include='*' --acls \
    --exclude=./proc --exclude=./sys --exclude=./dev --exclude=./run \
    --exclude=./tmp --exclude=./mnt --exclude=./media --exclude=./lost+found \
    .
umount "$WORK"/rootmnt
echo "   rootfs.tar.gz: $(du -h "$WORK"/rootfs.tar.gz | cut -f1)"

ROOTFS_IMG=$WORK/rootfs.img
rm -f "$ROOTFS_IMG"
truncate -s "${IMG_SIZE_GB}G" "$ROOTFS_IMG"
mkfs.ext4 -q -F -L "$LINUX_LABEL" -U "$LINUX_FS_UUID" "$ROOTFS_IMG"
LOOPDEV=$(losetup -f) || { echo "ERROR: 没有空闲 loop 设备" >&2; exit 1; }
echo "   使用空闲 loop: $LOOPDEV"
losetup "$LOOPDEV" "$ROOTFS_IMG"
mkdir -p "$WORK"/imgmnt
mount "$LOOPDEV" "$WORK"/imgmnt
echo "   解包到镜像（保留 xattr/ACL/owner，几分钟）..."
tar -C "$WORK"/imgmnt -xzf "$WORK"/rootfs.tar.gz \
    --numeric-owner --preserve-permissions --same-owner \
    --xattrs --xattrs-include='*' --acls
mkdir -p "$WORK"/imgmnt/{proc,sys,dev,run,tmp,mnt,media}
chmod 1777 "$WORK"/imgmnt/tmp
umount "$WORK"/imgmnt
losetup -d "$LOOPDEV"
LOOPDEV=
e2fsck -fy "$ROOTFS_IMG" || { echo "ERROR: 镜像 e2fsck 未过" >&2; exit 1; }
echo "   gzip $GZIP_OPT（几分钟）..."
gzip "$GZIP_OPT"c "$ROOTFS_IMG" > "$WORK"/rootfs.img.gz
rm -f "$ROOTFS_IMG" "$WORK"/rootfs.tar.gz
echo "   rootfs.img.gz: $(du -h "$WORK"/rootfs.img.gz | cut -f1)"
fi

echo "== [2/6] boot.img.gz：BOOT 分区原始镜像"
if [ -s "$WORK/boot.img.gz" ]; then
    echo "   已存在，跳过"
else
dd "if=${DISK}${N_BOOT}" bs=4M 2>/dev/null | gzip "${GZIP_OPT}"c > "$WORK"/boot.img.gz
echo "   boot.img.gz: $(du -h "$WORK"/boot.img.gz | cut -f1)"
fi

echo "== [3/6] 恢复内核（取自 BOOT /linux/Image）"
if [ -s "$WORK/Image" ]; then
    echo "   已存在，跳过"
else
mkdir -p "$WORK"/bootmnt
mount -o ro "${DISK}${N_BOOT}" "$WORK"/bootmnt
cp "$WORK"/bootmnt/linux/Image "$WORK"/Image
umount "$WORK"/bootmnt
echo "   Image: $(du -h "$WORK"/Image | cut -f1)"
fi

echo "== [4/6] 镜像哈希清单"
( cd "$WORK" && sha256sum rootfs.img.gz boot.img.gz ) > "$WORK"/sha256sums.txt
cat "$WORK"/sha256sums.txt

echo "== [5/6] 格式化 RECOVERY 分区为 FAT32（uuid $RECOVERY_FAT_UUID）★丢弃旧内容★"
if blkid "${DISK}${N_REC}" 2>/dev/null | grep -q "${RECOVERY_FAT_UUID:0:4}-${RECOVERY_FAT_UUID:4}"; then
    echo "   已是目标 FAT32（上次中断的重跑），跳过格式化"
else
mkfs.vfat -F 32 -n "$RECOVERY_LABEL" -i "$RECOVERY_FAT_UUID" "${DISK}${N_REC}"
blockdev --rereadpt "$DISK" 2>/dev/null || true; sleep 1
fi

echo "== [6/6] 导入恢复资产"
mkdir -p "$WORK"/recmnt
mount "${DISK}${N_REC}" "$WORK"/recmnt
mkdir -p "$WORK"/recmnt/EFI/REC
cp "$REC_SIGNED"                      "$WORK"/recmnt/EFI/REC/BOOTAA64.EFI
cp "$WORK"/Image                      "$WORK"/recmnt/EFI/REC/Image
cp "$INITRD"                          "$WORK"/recmnt/initrd.img
cp "$WORK"/rootfs.img.gz              "$WORK"/recmnt/rootfs.img.gz
cp "$WORK"/boot.img.gz                "$WORK"/recmnt/boot.img.gz
cp "$WORK"/sha256sums.txt             "$WORK"/recmnt/sha256sums.txt
cat > "$WORK"/recmnt/README.txt <<EOF
TW220 离线恢复分区（FAT32 8G，只读用途）
================================================================
本分区内容只能在设备外离线生成/更新（deploy/build-scripts/recovery-build.sh），
设备端流程只读不写。

  EFI/REC/BOOTAA64.EFI  恢复菜单程序（MOK 签名）
                        GRUB 菜单 RecoveryFS 项 chainload 进入（SB 开）
                        或固件 Boot From File（SB 关）
  EFI/REC/Image         恢复内核（= BOOT 分区 /linux/Image 的副本）
  initrd.img            恢复 initramfs：挂分区/校验/写入全在这里
  rootfs.img.gz         LINUX 分区镜像（紧凑 ext4 容器，写入后 resize2fs 撑满）
  boot.img.gz           BOOT 分区镜像
  sha256sums.txt        镜像哈希；恢复程序写入前强制校验，坏镜像不落盘

恢复模式（GRUB 菜单统一管理，GRUB 菜单项 chainloader 传参直达）：
  RecoveryFS: restore KEEP /home  → recovery_mode=keephome（旧 /home 迁移）
  RecoveryFS: restore FULL wipe   → recovery_mode=full（整盘覆盖）
  直接(固件 Boot From File)启动本程序且无参数时，走程序内置菜单
  （KEEP /home / FULL wipe / Exit）。
  实际写入由 initramfs 的 /bin/recovery-run 执行。

更新本分区：在设备外挂上盘，重跑 recovery-build.sh（它重格整个分区）。
EOF
sync
df -h "$WORK"/recmnt | tail -1
umount "$WORK"/recmnt

echo
echo "== 完成。RECOVERY 分区已变成离线恢复分区。"
echo "   下一步：更新 GRUB 菜单（RecoveryFS 项）并重刷 /grub.cfg。"
