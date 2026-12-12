#!/usr/bin/bash
set -euo pipefail
export PATH=/usr/bin:/usr/sbin:/bin:/sbin
fail() { printf 'ARM64PE SELFTEST FAIL: %s\n' "$*"; exit 1; }
find_disk() {
    local block serial value
    for block in /sys/class/block/*; do
        [[ ! -f $block/partition ]] || continue
        for serial in "$block/serial" "$block/device/serial"; do
            [[ -f $serial ]] || continue
            read -r value < "$serial"
            if [[ $value == "$1" ]]; then
                printf '/dev/%s\n' "${block##*/}"
                break
            fi
        done
    done
}
python3 - <<'PY'
from pathlib import Path
vendor = Path('/sys/class/dmi/id/sys_vendor')
compatible = Path('/proc/device-tree/compatible')
is_qemu = vendor.exists() and 'QEMU' in vendor.read_text()
is_virt = compatible.exists() and b'linux,dummy-virt\0' in compatible.read_bytes()
if not (is_qemu or is_virt):
    raise SystemExit('Selftest refuses non-QEMU hardware.')
PY
source=$(find_disk ARM64PE_SOURCE)
target=$(find_disk ARM64PE_TARGET)
workspace=$(find_disk ARM64PE_WORKSPACE)
if [[ -z $source || -z $target || -z $workspace ]]; then
    lsblk -dn -o PATH,SERIAL,MODEL
    for serial in /sys/class/block/*/serial /sys/class/block/*/device/serial; do
        [[ ! -f $serial ]] || printf '%s: %s\n' "$serial" "$(cat "$serial")"
    done
    fail 'QEMU test disk serials missing'
fi
[[ $source != "$target" && $source != "$workspace" && $target != "$workspace" ]] || fail 'overlapping test devices'
[[ $(blockdev --getsize64 "$source") == 67108864 ]] || fail 'source size'
[[ $(blockdev --getsize64 "$target") == 67108864 ]] || fail 'target size'
[[ $(blockdev --getsize64 "$workspace") == 268435456 ]] || fail 'workspace size'
for disk in "$source" "$target" "$workspace"; do
    [[ -b $disk ]] || fail 'not a block device'
    [[ -z $(lsblk -n -o MOUNTPOINTS "$disk" | tr -d '[:space:]') ]] || fail 'test disk already mounted'
    signatures=$(wipefs --no-act --noheadings --output TYPE "$disk")
    [[ -z $signatures ]] || fail 'test disk contains existing signatures'
done
printf 'ARM64PE SELFTEST BEGIN\n'
arm64pe --help
arm64pe list
mkfs.ext4 -q "$workspace"
mkdir -p /mnt/test
mount "$workspace" /mnt/test
arm64pe gpt init "$source" --confirm "GPT-INIT $source"
arm64pe gpt add "$source" --number 1 --start 2048 --end 120831 --type 8300 --name DATA \
    --backup /mnt/test/before-add.gpt --confirm "GPT-ADD $source"
arm64pe gpt backup "$source" /mnt/test/partition-table.gpt
arm64pe gpt delete "$source" --number 1 --backup /mnt/test/before-delete.gpt --confirm "GPT-DELETE $source"
arm64pe gpt restore /mnt/test/partition-table.gpt "$source" --backup /mnt/test/before-gpt-restore.gpt \
    --confirm "GPT-RESTORE $source"
partition=$(lsblk -ln -o PATH,TYPE "$source" | awk '$2 == "part" {print $1}')
[[ -b $partition ]] || fail 'partition missing'
arm64pe format ext4 "$partition" --label TESTDATA --confirm "FORMAT-EXT4 $partition"
mkdir -p /mnt/source
mount "$partition" /mnt/source
printf 'firmware-described ARM64 Linux toolbox\n' > /mnt/source/payload
if arm64pe backup "$source" /mnt/test/busy.img; then fail 'accepted mounted source'; fi
if arm64pe format ext4 "$partition" --confirm "FORMAT-EXT4 $partition"; then fail 'formatted mounted partition'; fi
[[ $(cat /mnt/source/payload) == 'firmware-described ARM64 Linux toolbox' ]] || fail 'mounted payload changed'
umount /mnt/source
arm64pe backup "$source" /mnt/test/disk.img
arm64pe verify /mnt/test/disk.img
if arm64pe backup "$source" /mnt/test/disk.img; then fail 'overwrote backup'; fi
if arm64pe restore /mnt/test/disk.img "$target" --confirm WRONG; then fail 'accepted wrong confirmation'; fi
arm64pe restore /mnt/test/disk.img "$target" --confirm "RESTORE $target"
cmp "$source" "$target"
arm64pe backup "$partition" /mnt/test/part.img.gz --gzip
arm64pe verify /mnt/test/part.img.gz
restore_partition=$(lsblk -ln -o PATH,TYPE "$target" | awk '$2 == "part" {print $1}')
[[ -b $restore_partition ]] || fail 'restored partition missing'
arm64pe restore /mnt/test/part.img.gz "$restore_partition" --confirm "RESTORE $restore_partition"
printf 'broken' | dd of=/mnt/test/disk.img bs=1 seek=4096 conv=notrunc status=none
before=$(sha256sum "$target")
if arm64pe restore /mnt/test/disk.img "$target" --confirm "RESTORE $target"; then fail 'accepted corrupt image'; fi
[[ $(sha256sum "$target") == "$before" ]] || fail 'corrupt image changed destination'
mount "$restore_partition" /mnt/source
[[ $(cat /mnt/source/payload) == 'firmware-described ARM64 Linux toolbox' ]] || fail 'payload mismatch'
if arm64pe restore /mnt/test/part.img.gz "$restore_partition" --confirm "RESTORE $restore_partition"; then fail 'accepted mounted destination'; fi
umount /mnt/source
arm64pe format fat32 "$restore_partition" --label TESTFAT --confirm "FORMAT-FAT32 $restore_partition"
[[ $(blkid -p -s TYPE -o value "$restore_partition") == vfat ]] || fail 'FAT32 signature missing'
fsck.fat -n "$restore_partition"
umount /mnt/test
printf 'ARM64PE SELFTEST PASS\n'
