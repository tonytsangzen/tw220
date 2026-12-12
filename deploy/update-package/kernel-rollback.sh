#!/bin/bash
# TW220 离线内核升级（EL2 全套）—— 一键回滚（root 运行）
#
# 用法：sudo bash rollback.sh [--ts=<时间戳>] [--reboot] [--dry-run]
# 默认回滚最近一次升级（读 /var/lib/tw220-update/state）。
# 恢复 Image/Image-el2/两个 dtb/引导链×3/grub.cfg/boot-ok 服务/整棵模块树到备份，depmod + sync。
# 升级前不存在的文件（首次装 EL2 时的 Image-el2 等，state 里 *_NEW=1）回滚时删除。
# --dry-run 只列出将执行的动作，不写盘。
set -euo pipefail

say() { printf '>> %s\n' "$*"; }
die() { printf '!! %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "需要 root：sudo bash rollback.sh"
STATE_DIR=/var/lib/tw220-update
REBOOT=0
TSC=""
DRY=0
for a in "$@"; do
  case "$a" in
    --ts=*) TSC="${a#--ts=}" ;;
    --reboot) REBOOT=1 ;;
    --dry-run) DRY=1 ;;
    -h|--help) awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "$0"; exit 0 ;;
    *) die "未知参数: $a" ;;
  esac
done

KREL=7.2.12
if [ -n "$TSC" ]; then
  TS="$TSC"
else
  [ -f "$STATE_DIR/state" ] || die "无升级记录（$STATE_DIR/state），可用 --ts=<时间戳> 指定备份"
  . "$STATE_DIR/state"
fi
BOOT=/mnt/boot/linux
ESP=/boot/efi
UNIT_DIR=/etc/systemd/system
IMAGE_BAK="${IMAGE_BAK:-$BOOT/Image.bak-$TS}"
DTB_BAK="${DTB_BAK:-$BOOT/sc8280xp-ntmer-tw220.dtb.bak-$TS}"
IMAGE_EL2_BAK="${IMAGE_EL2_BAK:-$BOOT/Image-el2.bak-$TS}"
DTB_EL2_BAK="${DTB_EL2_BAK:-$BOOT/sc8280xp-ntmer-tw220-el2.dtb.bak-$TS}"
GRUB_BAK="${GRUB_BAK:-$ESP/grub.cfg.bak-$TS}"
SLONE_BAK="${SLONE_BAK:-$ESP/EFI/tw220/slone.efi.bak-$TS}"
SLBOUNCE_BAK="${SLBOUNCE_BAK:-$ESP/EFI/tw220/slbounce.efi.bak-$TS}"
TCB_BAK="${TCB_BAK:-$ESP/tcblaunch.exe.bak-$TS}"
UNIT_BAK="${UNIT_BAK:-$UNIT_DIR/tw220-boot-ok.service.bak-$TS}"
MOD_BAK="${MOD_BAK:-/lib/modules/$KREL.bak-$TS}"

for mp in /mnt/boot /boot/efi; do
  mountpoint -q "$mp" || mount "$mp" 2>/dev/null || true
  mountpoint -q "$mp" || die "$mp 未挂载"
done
[ -f "$IMAGE_BAK" ] || die "缺备份 $IMAGE_BAK"
[ -f "$DTB_BAK" ] || die "缺备份 $DTB_BAK"
[ -d "$MOD_BAK" ] || die "缺备份 $MOD_BAK（可能已被 cleanup.sh 清理）"

# restore <备份> <目标> <升级前不存在标志>：备份在→拷回；不在且标志=1→删除目标；否则跳过
restore() {
  local bak="$1" dst="$2" new="${3:-0}"
  if [ -f "$bak" ]; then
    if [ "$DRY" = 1 ]; then say "  [dry-run] $bak → $dst"; else cp -a "$bak" "$dst"; say "  ✓ $dst"; fi
  elif [ "$new" = 1 ]; then
    if [ "$DRY" = 1 ]; then say "  [dry-run] 删除 $dst（升级前不存在）"; else rm -f "$dst"; say "  ✓ 删除 $dst（升级前不存在）"; fi
  else
    say "  · 跳过 $dst（无备份 $bak）"
  fi
}

say "回滚到备份 $TS$([ "$DRY" = 1 ] && echo '（dry-run）')"
restore "$IMAGE_BAK" "$BOOT/Image"
restore "$DTB_BAK" "$BOOT/sc8280xp-ntmer-tw220.dtb"
restore "$IMAGE_EL2_BAK" "$BOOT/Image-el2" "${IMAGE_EL2_NEW:-0}"
restore "$DTB_EL2_BAK" "$BOOT/sc8280xp-ntmer-tw220-el2.dtb" "${DTB_EL2_NEW:-0}"
restore "$GRUB_BAK" "$ESP/grub.cfg"
restore "$SLONE_BAK" "$ESP/EFI/tw220/slone.efi" "${SLONE_NEW:-0}"
restore "$SLBOUNCE_BAK" "$ESP/EFI/tw220/slbounce.efi" "${SLBOUNCE_NEW:-0}"
restore "$TCB_BAK" "$ESP/tcblaunch.exe" "${TCB_NEW:-0}"
restore "$UNIT_BAK" "$UNIT_DIR/tw220-boot-ok.service" "${UNIT_NEW:-0}"
if [ "$DRY" = 1 ]; then
  say "  [dry-run] rm -rf /lib/modules/$KREL && mv $MOD_BAK /lib/modules/$KREL"
  say "  [dry-run] daemon-reload + depmod $KREL + sync"
  say "dry-run 结束，未写盘"
  exit 0
fi
if [ "${UNIT_NEW:-0}" = 1 ] && [ ! -f "$UNIT_BAK" ]; then
  systemctl disable tw220-boot-ok.service 2>/dev/null || true
fi
systemctl daemon-reload
rm -rf "/lib/modules/$KREL"
mv "$MOD_BAK" "/lib/modules/$KREL"
depmod "$KREL"
if [ -f "$STATE_DIR/state" ]; then
  sed -i "s/^STATUS=.*/STATUS=rolled-back/" "$STATE_DIR/state"
fi
sync
say "回滚完成 ✓"
if [ "$REBOOT" = 1 ]; then
  say "--reboot：5 秒后重启（Ctrl-C 取消）"
  sleep 5
  reboot
else
  say "重启生效：reboot"
fi