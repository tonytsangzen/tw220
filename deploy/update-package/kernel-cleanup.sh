#!/bin/bash
# TW220 离线内核升级（EL2 全套）—— 手工备份清理（root 运行）
#
# 用法：sudo bash cleanup.sh [--yes] [--older] [--dry-run]
# 前提：最近一次升级已 verify.sh 通过（state STATUS=verified），否则拒绝执行。
# 默认清理：本次升级的 Image/Image-el2/dtb×2/引导链×3/grub.cfg/boot-ok 服务/模块树备份
#           + 包解包目录（保留包 tarball 供离线重装）。
# --older：连同清理本机制产生的其它时间戳备份（Image.bak-<14位TS>、grub.cfg.bak-<14位TS> 等），
#          不动历史命名备份（.bak-ghost / .bak-pre-gpurestore / .bak.<TS> 之类）。
# --yes：跳过交互确认。--dry-run：只列出将删除的内容和大小，不删除。
set -euo pipefail

say() { printf '>> %s\n' "$*"; }
die() { printf '!! %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "需要 root：sudo bash cleanup.sh"
STATE_DIR=/var/lib/tw220-update
[ -f "$STATE_DIR/state" ] || die "无升级记录（$STATE_DIR/state）"
. "$STATE_DIR/state"
[ "${STATUS:-}" = verified ] || die "当前状态 STATUS=${STATUS:-未知}，须先 verify.sh 通过（verified）才能清理备份"

YES=0
OLDER=0
DRY=0
for a in "$@"; do
  case "$a" in
    --yes) YES=1 ;;
    --older) OLDER=1 ;;
    --dry-run) DRY=1 ;;
    -h|--help) awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "$0"; exit 0 ;;
    *) die "未知参数: $a" ;;
  esac
done

TARGETS=()
for p in "${IMAGE_BAK:-}" "${DTB_BAK:-}" "${IMAGE_EL2_BAK:-}" "${DTB_EL2_BAK:-}" \
         "${SLONE_BAK:-}" "${SLBOUNCE_BAK:-}" "${TCB_BAK:-}" \
         "${GRUB_BAK:-}" "${UNIT_BAK:-}" "${MOD_BAK:-}" "${PKG_DIR:-}"; do
  [ -n "$p" ] && [ -e "$p" ] && TARGETS+=("$p")
done
if [ "$OLDER" = 1 ]; then
  # 只清本机制启用日（2026-11-21）起的时间戳备份；更早的历史时间戳备份保留
  while IFS= read -r p; do TARGETS+=("$p"); done < <(
    {
      find /mnt/boot/linux -maxdepth 1 -regextype posix-extended \
        -regex '.*(Image|Image-el2|sc8280xp-ntmer-tw220\.dtb|sc8280xp-ntmer-tw220-el2\.dtb)\.bak-[0-9]{14}' 2>/dev/null
      find /lib/modules -maxdepth 1 -regextype posix-extended \
        -regex '.*/7\.2\.12\.bak-[0-9]{14}' 2>/dev/null
      find /boot/efi -maxdepth 1 -regextype posix-extended \
        -regex '.*/(grub\.cfg|tcblaunch\.exe)\.bak-[0-9]{14}' 2>/dev/null
      find /boot/efi/EFI/tw220 -maxdepth 1 -regextype posix-extended \
        -regex '.*/(slone|slbounce)\.efi\.bak-[0-9]{14}' 2>/dev/null
      find /etc/systemd/system -maxdepth 1 -regextype posix-extended \
        -regex '.*/tw220-boot-ok\.service\.bak-[0-9]{14}' 2>/dev/null
      find /var/backups -maxdepth 1 -regextype posix-extended \
        -regex '.*/tw220-update-[0-9]{14}' 2>/dev/null
    } | awk -F'bak-' '$2 >= "20261121000000"'
  )
fi
# 去重
UNIQ=()
for p in "${TARGETS[@]}"; do
  dup=0
  for q in "${UNIQ[@]:-}"; do [ "$p" = "$q" ] && dup=1; done
  [ "$dup" = 0 ] && UNIQ+=("$p")
done
[ "${#UNIQ[@]}" -gt 0 ] || { say "没有可清理的备份"; exit 0; }

say "将删除以下备份（STATUS=verified，TS=$TS）$([ "$DRY" = 1 ] && echo '［dry-run］')："
TOTAL_KB=0
for p in "${UNIQ[@]}"; do
  sz="$(du -sk "$p" | awk '{print $1}')"
  TOTAL_KB=$((TOTAL_KB+sz))
  awk -v sz="$sz" -v p="$p" 'BEGIN{printf "   %8.1f MB  %s\n", sz/1024, p}'
done
awk -v kb="$TOTAL_KB" 'BEGIN{printf "   合计 %.1f GB\n", kb/1024/1024}'

if [ "$DRY" = 1 ]; then
  say "dry-run 结束，未删除任何文件"
  exit 0
fi
if [ "$YES" != 1 ]; then
  read -r -p "确认删除？[y/N] " ans
  case "$ans" in y|Y|yes) ;; *) say "取消"; exit 0 ;; esac
fi

AVAIL_BEFORE="$(df -k / | awk 'NR==2{print $4}')"
for p in "${UNIQ[@]}"; do rm -rf "$p"; say "  已删除 $p"; done
sync
AVAIL_AFTER="$(df -k / | awk 'NR==2{print $4}')"
say "清理完成，根分区释放 $(( (AVAIL_AFTER-AVAIL_BEFORE)/1024 )) MB"
say "包 tarball 保留在 /var/tmp/tw220-update/（离线重装用），如需删除自行 rm"