# shellcheck shell=bash
# TW220 磁盘操作公共函数 —— 被 disk-backup/init/restore/verify/cleanup source。
# 所有脚本在 arm64 构建机上以 root 跑（设备盘挂在那里，README §1）。

_DISK_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=disk-layout.conf
. "$_DISK_SCRIPT_DIR/disk-layout.conf"

MNT=/mnt/tw220-disk    # 各阶段的统一挂载点根

# 扫描设备盘：只认 /dev/sdX，按 GPT 分区名特征识别，绝不默认 sda。
# 构建机 VM 自己的根盘可能是 /dev/vdb，认错盘 = 抹掉 VM，所以这里必须强校验。
# 旧表特征：EWOKOS + TW220ROOT + DEBISO；新表特征：EFI + BOOT + EWOKOS + LINUX + RECOVERY。
find_disk() {
    local d out
    for d in /dev/sd[a-z] /dev/sd[a-z][a-z]; do
        [ -e "$d" ] || continue
        out=$(sgdisk -p "$d" 2>/dev/null) || continue
        if grep -qw EWOKOS <<<"$out" && grep -qw TW220ROOT <<<"$out" \
           && grep -qw DEBISO <<<"$out"; then
            echo "$d"; return 0    # 旧表
        fi
        if grep -qxE ' +1 +[0-9]+ +[0-9]+ +[0-9.]+ [MG]iB +EF00 +EFI\b' <<<"$out" \
           && grep -qw BOOT <<<"$out" && grep -qw EWOKOS <<<"$out" \
           && grep -qw LINUX <<<"$out" && grep -qw RECOVERY <<<"$out"; then
            echo "$d"; return 0    # 新表
        fi
    done
    return 1
}

# 按 GPT 分区名取分区号（新表 5 分区名固定：EFI/BOOT/EWOKOS/LINUX/RECOVERY）。
# 所有阶段脚本都用它定位分区，不再硬编码 sda2/sda3 —— 设备枚举顺序变过（sda/sdb）。
part_by_name() {
    local disk=$1 name=$2 num
    num=$(sgdisk -p "$disk" | awk -v n="$name" '$NF == n {print $1; exit}')
    [ -n "$num" ] || { echo "ERROR: $disk 上找不到 GPT 分区名 '$name'" >&2; return 1; }
    echo "$num"
}

# 断言盘上没有任何分区被挂载（备份/抹盘/恢复前都要过这一关）
assert_no_mounts() {
    local disk=$1 mp
    mp=$(lsblk -nro MOUNTPOINT "$disk" | tr -d '[:space:]')
    if [ -n "$mp" ]; then
        echo "ERROR: $disk 有分区仍被挂载（$mp），先 umount 再跑本脚本" >&2
        return 1
    fi
}

# 断言是 512B 逻辑扇区（本文件的 sector 计算全部按 512 写死）
assert_512_lba() {
    local disk=$1 ss
    ss=$(blockdev --getss "$disk")
    [ "$ss" = 512 ] || { echo "ERROR: $disk 逻辑扇区 $ss != 512，sector 计算不适用" >&2; return 1; }
}

# 生成 fs 内容清单（相对路径 + sha256，已排序，可直接 diff）。
# $1=挂载点 $2=输出文件 $3=prune(0/1)：rootfs 传 1（排除虚拟/易变目录），
# 备份侧和校验侧用同一份 prune 列表，两侧清单才能对上。
manifest_fs() {
    local mnt=$1 out=$2 prune=${3:-0}
    if [ "$prune" = 1 ]; then
        (cd "$mnt" && find . -xdev \
            \( -path ./proc -o -path ./sys -o -path ./dev -o -path ./run \
               -o -path ./tmp -o -path ./mnt -o -path ./media \
               -o -path ./lost+found \) -prune \
            -o -type f -print0 \
          | LC_ALL=C sort -z | xargs -0 sha256sum) > "$out"
    else
        (cd "$mnt" && find . -xdev -type f -print0 \
          | LC_ALL=C sort -z | xargs -0 sha256sum) > "$out"
    fi
}

# 从备份清单里按路径取 sha256：get_manifest_hash <清单文件> <相对路径如 ./EFI/tw220/Image>
get_manifest_hash() {
    awk -v p="$2" '$2 ~ (p "$") {print $1; exit}' "$1"
}

# 恢复阶段挂载新盘 5 个分区（rw），参数为盘名；挂载点 $MNT/{esp,boot,ewokos,linux,recovery}
mount_new_all() {
    local disk=$1
    rm -rf "$MNT"; mkdir -p "$MNT"/{esp,boot,ewokos,linux,recovery}
    mount "${disk}1" "$MNT/esp"
    mount "${disk}2" "$MNT/boot"
    mount "${disk}3" "$MNT/ewokos"
    mount "${disk}4" "$MNT/linux"
    mount "${disk}5" "$MNT/recovery"
}

umount_all() {
    sync
    local m
    for m in "$MNT"/esp "$MNT"/boot "$MNT"/ewokos "$MNT"/linux "$MNT"/recovery; do
        mountpoint -q "$m" && umount "$m"
    done
}
