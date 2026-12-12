#!/bin/bash
# 把 Secure Boot 链 + GRUB + 内核部署到 TW220 系统盘的 ESP
#
#   ESP 布局（默认 /dev/sda2，label SYSTEM，UUID A022-7755）：
#     /EFI/tw220/         正常启动链：shim → grubaa64.efi(签名) → Image(签名) + dtb + initrd
#     /EFI/tw220-enroll/  首次 enroll MOK 用：shim + grubaa64.efi(=MokManager)
#
# 不动 Windows 的任何文件，也不改 EFI/Boot/bootaa64.efi
# 用法：sudo bash $HOME/work/tw220/deploy/build-scripts/deploy-to-esp.sh [--dry-run]
set -euo pipefail

ESP_DEV=${ESP_DEV:-/dev/sda2}
BASE="$(cd "$(dirname "$0")/../.." && pwd)"
MNT=${MNT:-/mnt/esp-deploy}
DRY=${1:-}

say() { printf '>> %s\n' "$*"; }

[ -n "$DRY" ] || { [ "$(id -u)" -eq 0 ] || { echo "需要 root（sudo）" >&2; exit 1; }; }

# 源文件清单（缺一个就停，避免部署半个系统）
BOOT_FILES=(
  "$BASE/deploy/assets/shimaa64.efi"
  "$BASE/deploy/out/grubaa64.efi.signed"
  "$BASE/deploy/assets/mmaa64.efi"
  "$BASE/deploy/out/Image"
  "$BASE/deploy/out/initrd.img"
  "$BASE/kernel/out/dtb-qcom/sc8280xp-ntmer-tw220.dtb"
  "$BASE/sign/keys/MOK.der"
  "$BASE/deploy/tw220-grub-menu.cfg"
  "$BASE/deploy/assets/ewokos/BOOTAA64.EFI.signed"
  "$BASE/deploy/assets/ewokos/kernel.bin"
  "$BASE/deploy/assets/ewokos/initramfs.img"
)
for f in "${BOOT_FILES[@]}"; do
  [ -s "$f" ] || { echo "缺文件：$f" >&2; exit 1; }
done

mkdir -p "$MNT"
mountpoint -q "$MNT" || mount -t vfat "$ESP_DEV" "$MNT"
say "ESP 已挂载：$ESP_DEV → $MNT"

put() { # src dstname destdir
  local src=$1 name=$2 dir=$3
  if [ -n "$DRY" ]; then
    say "[dry-run] $src → $dir/$name"
  else
    mkdir -p "$dir"
    cp -f "$src" "$dir/$name"
  fi
}

D="$MNT/EFI/tw220"

# 只换 initrd（改 initramfs 时用这个，避免顺带覆盖 Image / dtb / grub / EwokOS）
#   ONLY_INITRD=1 sudo bash deploy/build-scripts/deploy-to-esp.sh
if [ "${ONLY_INITRD:-0}" = "1" ]; then
  [ -s "$BASE/deploy/out/initrd.img" ] || { echo "缺 $BASE/deploy/out/initrd.img" >&2; exit 1; }
  say "只更新 initrd.img（不动 Image / dtb / grub / EwokOS）"
  put "$BASE/deploy/out/initrd.img" initrd.img "$D"
  sync
  umount "$MNT" && say "已写入并卸载 $ESP_DEV"
  exit 0
fi

put "$BASE/deploy/assets/shimaa64.efi"            shimaa64.efi                   "$D"
put "$BASE/deploy/out/grubaa64.efi.signed"        grubaa64.efi                   "$D"
put "$BASE/deploy/assets/mmaa64.efi"              mmaa64.efi                     "$D"
put "$BASE/deploy/out/Image"                      Image                          "$D"
put "$BASE/deploy/out/initrd.img"                 initrd.img                     "$D"
put "$BASE/kernel/out/dtb-qcom/sc8280xp-ntmer-tw220.dtb" sc8280xp-ntmer-tw220.dtb "$D"
put "$BASE/sign/keys/MOK.der"                     MOK.der                        "$D"
# /grub.cfg = 生效菜单（引导头用 configfile 加载）；tw220-grub.cfg 只是内嵌的引导头，不上 ESP
put "$BASE/deploy/tw220-grub-menu.cfg"            grub.cfg                       "$D"

# 首次 enroll MOK 用的目录：shim 的同一目录里把 MokManager 冒充成 grubaa64.efi
E="$MNT/EFI/tw220-enroll"
put "$BASE/deploy/assets/shimaa64.efi"            shimaa64.efi                   "$E"
put "$BASE/deploy/assets/mmaa64.efi"              grubaa64.efi                   "$E"

# ---- 默认启动路径 \EFI\Boot\BOOTAA64.EFI：换成我们的 SB 链，Windows 的 fallback 引导器改名留档 ----
# 固件在 BootOrder 失效/无启动项时就会落到这个路径，留着微软那份 bootaa64.efi 就等于回 Windows
if [ ! -f "$MNT/EFI/Boot/bootaa64.efi.winbak" ] && [ -f "$MNT/EFI/Boot/bootaa64.efi" ]; then
  if [ -n "$DRY" ]; then say "[dry-run] 改名 EFI/Boot/bootaa64.efi → bootaa64.efi.winbak"
  else mv "$MNT/EFI/Boot/bootaa64.efi" "$MNT/EFI/Boot/bootaa64.efi.winbak"; fi
fi
put "$BASE/deploy/assets/shimaa64.efi"            BOOTAA64.EFI                   "$MNT/EFI/Boot"
put "$BASE/deploy/out/grubaa64.efi.signed"        grubaa64.efi                   "$MNT/EFI/Boot"
put "$BASE/deploy/assets/mmaa64.efi"              mmaa64.efi                     "$MNT/EFI/Boot"
# shim 验签失败时会去 ESP 根找 MokManager：\mmaa64.efi
put "$BASE/deploy/assets/mmaa64.efi"              mmaa64.efi                     "$MNT"

# ---- EwokOS：loader 放 /EFI/EWOKOS，payload 放 /q8b ----
# EwokOS 自己的 loader 按 \q8b\ → \ → \EFI\BOOT\ 的顺序找 KERNEL.BIN / INITRAMFS.IMG，
# 放 /q8b 既命中首选路径，也不跟 /EFI/BOOT 里的 shim 抢名字。
W="$MNT/EFI/EWOKOS"
put "$BASE/deploy/assets/ewokos/BOOTAA64.EFI.signed" BOOTAA64.EFI "$W"
put "$BASE/deploy/assets/ewokos/kernel.bin"          KERNEL.BIN   "$MNT/q8b"
put "$BASE/deploy/assets/ewokos/initramfs.img"       INITRAMFS.IMG "$MNT/q8b"

if [ -z "$DRY" ]; then
  sync
  say "== ESP 上的部署结果 =="
  ls -l "$D" "$E" "$MNT/EFI/Boot" "$MNT/EFI/EWOKOS" "$MNT/q8b"
  df -h "$MNT" | tail -1
fi

umount "$MNT" && say "已卸载 $MNT（数据已 sync）"
