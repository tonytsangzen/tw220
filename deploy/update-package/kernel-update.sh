#!/bin/bash
# TW220 离线内核升级（EL2 全套）—— 设备侧安装脚本（root 运行，全程本地，不依赖网络）
#
# 用法（包已完整传到设备并解包后）：
#   sudo bash update.sh [--dry-run] [--reboot]
#
# 安装内容（一次换齐，"Linux" 项走 EL2；默认启动项由包内 grub.cfg 决定）：
#   BOOT /linux/Image                          EL1 内核（"Linux (EL1)" 项）
#   BOOT /linux/Image-el2                      EL2 内核（"Linux" 项经 slone.efi）
#   BOOT /linux/sc8280xp-ntmer-tw220.dtb       EL1 dtb
#   BOOT /linux/sc8280xp-ntmer-tw220-el2.dtb   EL2 dtb（0009：ADSP iommus + Q6 映射）
#   ESP  /EFI/tw220/slone.efi                  EL2 单入口加载器（MOK 签名）
#   ESP  /EFI/tw220/slbounce.efi               Secure Launch 驱动（MOK 签名）
#   ESP  /tcblaunch.exe                        微软 TCB 载荷（26100.9457，已验证版）
#   ESP  /grub.cfg                             菜单（整份替换，手工追加项会丢，备份可回滚）
#   /etc/systemd/system/tw220-boot-ok.service  el2_pending 回落标志清理服务（随菜单一起装）
#   /lib/modules/7.2.12                        全模块树（两个内核共用）+ depmod
#
# 流程：包完整性校验 → 前置检查（grubenv 在位）→ 时间戳备份 → 安装 →
#       depmod → 安装后全量哈希校验 → 写 pending-verify 状态 → sync。
# 安装阶段任何一步失败都会自动恢复备份（trap ERR）。
# 重启后运行 verify.sh 完成验证；需要回退时运行 rollback.sh。
set -euo pipefail

DRY=0
REBOOT=0
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    --reboot)  REBOOT=1 ;;
    -h|--help) awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "$0"; exit 0 ;;
    *) echo "未知参数: $a" >&2; exit 1 ;;
  esac
done

say() { printf '>> %s\n' "$*"; }
die() { printf '!! %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "需要 root：sudo bash update.sh"
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"
[ -f manifest.sha256 ] || die "缺 manifest.sha256，请在解包目录里运行"

KREL=7.2.12
BOOT=/mnt/boot/linux
ESP=/boot/efi
UNIT_DIR=/etc/systemd/system
STATE_DIR=/var/lib/tw220-update
TS="$(date +%Y%m%d%H%M%S)"
IMAGE_BAK="$BOOT/Image.bak-$TS"
DTB_BAK="$BOOT/sc8280xp-ntmer-tw220.dtb.bak-$TS"
IMAGE_EL2_BAK="$BOOT/Image-el2.bak-$TS"
DTB_EL2_BAK="$BOOT/sc8280xp-ntmer-tw220-el2.dtb.bak-$TS"
GRUB_BAK="$ESP/grub.cfg.bak-$TS"
SLONE_BAK="$ESP/EFI/tw220/slone.efi.bak-$TS"
SLBOUNCE_BAK="$ESP/EFI/tw220/slbounce.efi.bak-$TS"
TCB_BAK="$ESP/tcblaunch.exe.bak-$TS"
UNIT_BAK="$UNIT_DIR/tw220-boot-ok.service.bak-$TS"
MOD_BAK="/lib/modules/$KREL.bak-$TS"
UNIT_NEW=0
IMAGE_EL2_NEW=0
DTB_EL2_NEW=0
SLONE_NEW=0
SLBOUNCE_NEW=0
TCB_NEW=0

# ---- 1/7 包完整性 ----
say "1/7 校验更新包完整性 (sha256)"
sha256sum -c manifest.sha256 || die "更新包校验失败（传输损坏？），中止——系统未做任何改动"

# ---- 2/7 前置检查 ----
say "2/7 前置检查"
for mp in /mnt/boot /boot/efi; do
  mountpoint -q "$mp" || mount "$mp" 2>/dev/null || true
  mountpoint -q "$mp" || die "$mp 未挂载（检查 /etc/fstab 与 NVMe 分区）"
done
[ -d "$BOOT" ] || die "$BOOT 不存在 —— 不是预期的 NVMe BOOT 布局"
[ -f modules.tar ] || die "包内缺 modules.tar"
# EL2 引导链前提：grubenv 与工具（本包不装；菜单 load_env 和一次性启动依赖它们）。
# slone/slbounce/tcblaunch 由本包安装，不要求在位。
for f in "$ESP/grubenv" /usr/local/bin/tw220-grub-env.py; do
  [ -s "$f" ] || die "缺前提文件 $f（先跑 deploy-reboot-ewokos.sh）"
done
AVAIL_KB="$(df -k / | awk 'NR==2{print $4}')"
[ "$AVAIL_KB" -ge 4194304 ] || die "根分区剩余 ${AVAIL_KB}KB < 4GB（需要容纳备份+新模块树）"
BOOT_KB="$(df -k /mnt/boot | awk 'NR==2{print $4}')"
[ "$BOOT_KB" -ge 153600 ] || die "BOOT 分区剩余 ${BOOT_KB}KB < 150MB（两个内核+dtb 备份约 90MB）"
ESP_KB="$(df -k /boot/efi | awk 'NR==2{print $4}')"
[ "$ESP_KB" -ge 30720 ] || die "ESP 剩余 ${ESP_KB}KB < 30MB（引导链+备份约 4MB）"
say "挂载 ✓  grubenv ✓  根分区剩余 $((AVAIL_KB/1024/1024))GB ✓  BOOT 剩余 $((BOOT_KB/1024))MB ✓  ESP 剩余 $((ESP_KB/1024))MB ✓"

# ---- 失败自动恢复 ----
PHASE=init
restore_backup() {
  say "!! 安装失败，自动恢复备份"
  if [ -d "$MOD_BAK" ]; then
    rm -rf "/lib/modules/$KREL"
    mv "$MOD_BAK" "/lib/modules/$KREL"
  fi
  [ -f "$IMAGE_BAK" ]     && cp -a "$IMAGE_BAK"     "$BOOT/Image"
  [ -f "$DTB_BAK" ]       && cp -a "$DTB_BAK"       "$BOOT/sc8280xp-ntmer-tw220.dtb"
  if [ -f "$IMAGE_EL2_BAK" ]; then cp -a "$IMAGE_EL2_BAK" "$BOOT/Image-el2"
  elif [ "$IMAGE_EL2_NEW" = 1 ]; then rm -f "$BOOT/Image-el2"; fi
  if [ -f "$DTB_EL2_BAK" ]; then cp -a "$DTB_EL2_BAK" "$BOOT/sc8280xp-ntmer-tw220-el2.dtb"
  elif [ "$DTB_EL2_NEW" = 1 ]; then rm -f "$BOOT/sc8280xp-ntmer-tw220-el2.dtb"; fi
  [ -f "$GRUB_BAK" ]      && cp -a "$GRUB_BAK"      "$ESP/grub.cfg"
  if [ -f "$SLONE_BAK" ]; then cp -a "$SLONE_BAK" "$ESP/EFI/tw220/slone.efi"
  elif [ "$SLONE_NEW" = 1 ]; then rm -f "$ESP/EFI/tw220/slone.efi"; fi
  if [ -f "$SLBOUNCE_BAK" ]; then cp -a "$SLBOUNCE_BAK" "$ESP/EFI/tw220/slbounce.efi"
  elif [ "$SLBOUNCE_NEW" = 1 ]; then rm -f "$ESP/EFI/tw220/slbounce.efi"; fi
  if [ -f "$TCB_BAK" ]; then cp -a "$TCB_BAK" "$ESP/tcblaunch.exe"
  elif [ "$TCB_NEW" = 1 ]; then rm -f "$ESP/tcblaunch.exe"; fi
  if [ -f "$UNIT_BAK" ]; then
    cp -a "$UNIT_BAK" "$UNIT_DIR/tw220-boot-ok.service"
  elif [ "$UNIT_NEW" = 1 ]; then
    rm -f "$UNIT_DIR/tw220-boot-ok.service"
    systemctl disable tw220-boot-ok.service 2>/dev/null || true
  fi
  systemctl daemon-reload 2>/dev/null || true
  depmod "$KREL" 2>/dev/null || true
  sync
  say "已恢复到升级前状态（备份时间戳 $TS）"
}
on_err() {
  local rc=$?
  [ "$PHASE" = install ] && restore_backup
  exit "$rc"
}
trap on_err ERR

# ---- 3/7 备份 ----
say "3/7 备份（时间戳 $TS）"
if [ "$DRY" = 1 ]; then
  say "  [dry-run] $BOOT/Image → $IMAGE_BAK"
  say "  [dry-run] $BOOT/sc8280xp-ntmer-tw220.dtb → $DTB_BAK"
  say "  [dry-run] $BOOT/Image-el2 → $IMAGE_EL2_BAK"
  say "  [dry-run] $BOOT/sc8280xp-ntmer-tw220-el2.dtb → $DTB_EL2_BAK"
  say "  [dry-run] $ESP/grub.cfg → $GRUB_BAK"
  say "  [dry-run] $ESP/EFI/tw220/slone.efi → $SLONE_BAK（不存在则记 SLONE_NEW=1）"
  say "  [dry-run] $ESP/EFI/tw220/slbounce.efi → $SLBOUNCE_BAK（不存在则记 SLBOUNCE_NEW=1）"
  say "  [dry-run] $ESP/tcblaunch.exe → $TCB_BAK（不存在则记 TCB_NEW=1）"
  say "  [dry-run] $UNIT_DIR/tw220-boot-ok.service → $UNIT_BAK（不存在则记 UNIT_NEW=1）"
  say "  [dry-run] /lib/modules/$KREL → $MOD_BAK"
else
  cp -a "$BOOT/Image" "$IMAGE_BAK"
  cp -a "$BOOT/sc8280xp-ntmer-tw220.dtb" "$DTB_BAK"
  # EL2 内核/dtb 首次安装时可能不在位（旧机制只装 EL1）：缺了就记新增，回滚时删除
  if [ -f "$BOOT/Image-el2" ]; then cp -a "$BOOT/Image-el2" "$IMAGE_EL2_BAK"; else IMAGE_EL2_NEW=1; fi
  if [ -f "$BOOT/sc8280xp-ntmer-tw220-el2.dtb" ]; then cp -a "$BOOT/sc8280xp-ntmer-tw220-el2.dtb" "$DTB_EL2_BAK"; else DTB_EL2_NEW=1; fi
  cp -a "$ESP/grub.cfg" "$GRUB_BAK"
  if [ -f "$ESP/EFI/tw220/slone.efi" ]; then cp -a "$ESP/EFI/tw220/slone.efi" "$SLONE_BAK"; else SLONE_NEW=1; fi
  if [ -f "$ESP/EFI/tw220/slbounce.efi" ]; then cp -a "$ESP/EFI/tw220/slbounce.efi" "$SLBOUNCE_BAK"; else SLBOUNCE_NEW=1; fi
  if [ -f "$ESP/tcblaunch.exe" ]; then cp -a "$ESP/tcblaunch.exe" "$TCB_BAK"; else TCB_NEW=1; fi
  if [ -f "$UNIT_DIR/tw220-boot-ok.service" ]; then
    cp -a "$UNIT_DIR/tw220-boot-ok.service" "$UNIT_BAK"
  else
    UNIT_NEW=1
  fi
  if [ -d "/lib/modules/$KREL" ]; then
    mv "/lib/modules/$KREL" "$MOD_BAK"
  fi
  say "  Image×2/dtb×2 备份在 BOOT，引导链×3/grub.cfg 备份在 ESP，模块树备份 $MOD_BAK"
fi

# ---- 4/7 安装 ----
say "4/7 安装 Image×2 + dtb×2 + 引导链×3 + grub.cfg + boot-ok 服务 + 全模块树"
PHASE=install
if [ "$DRY" = 1 ]; then
  say "  [dry-run] boot/Image → $BOOT/Image"
  say "  [dry-run] boot/Image-el2 → $BOOT/Image-el2"
  say "  [dry-run] boot/sc8280xp-ntmer-tw220.dtb → $BOOT/sc8280xp-ntmer-tw220.dtb"
  say "  [dry-run] boot/sc8280xp-ntmer-tw220-el2.dtb → $BOOT/sc8280xp-ntmer-tw220-el2.dtb"
  say "  [dry-run] slone.efi → $ESP/EFI/tw220/slone.efi"
  say "  [dry-run] slbounce.efi → $ESP/EFI/tw220/slbounce.efi"
  say "  [dry-run] tcblaunch.exe → $ESP/tcblaunch.exe"
  say "  [dry-run] grub.cfg → $ESP/grub.cfg（整份替换，设备上手工追加的菜单项会丢）"
  say "  [dry-run] tw220-boot-ok.service → $UNIT_DIR/ + daemon-reload + enable"
  say "  [dry-run] modules.tar → /lib/modules/$KREL + depmod"
else
  mkdir -p "/lib/modules/$KREL"
  tar -xf modules.tar -C /lib/modules
  install -m 644 boot/Image "$BOOT/Image"
  install -m 644 boot/Image-el2 "$BOOT/Image-el2"
  install -m 644 boot/sc8280xp-ntmer-tw220.dtb "$BOOT/sc8280xp-ntmer-tw220.dtb"
  install -m 644 boot/sc8280xp-ntmer-tw220-el2.dtb "$BOOT/sc8280xp-ntmer-tw220-el2.dtb"
  install -m 644 slone.efi "$ESP/EFI/tw220/slone.efi"
  install -m 644 slbounce.efi "$ESP/EFI/tw220/slbounce.efi"
  install -m 644 tcblaunch.exe "$ESP/tcblaunch.exe"
  install -m 644 grub.cfg "$ESP/grub.cfg"
  install -m 644 tw220-boot-ok.service "$UNIT_DIR/tw220-boot-ok.service"
  systemctl daemon-reload
  systemctl enable tw220-boot-ok.service
  depmod "$KREL"
  say "  安装完成 + depmod + 服务 enable"
fi

# ---- 5/7 安装后全量校验 ----
say "5/7 安装后校验（内核/dtb/grub/服务 + 模块树全量哈希）"
if [ "$DRY" = 1 ]; then
  say "  [dry-run] 跳过"
else
  expect_hash() { awk -v f="$1" '$2==f{print $1}' manifest.sha256; }
  check_one() {  # <包内名> <目标>
    local got
    got="$(sha256sum "$2" | awk '{print $1}')"
    [ "$got" = "$(expect_hash "$1")" ] || die "安装后校验失败：$2"
    say "  ✓ $2"
  }
  check_one boot/Image "$BOOT/Image"
  check_one boot/Image-el2 "$BOOT/Image-el2"
  check_one boot/sc8280xp-ntmer-tw220.dtb "$BOOT/sc8280xp-ntmer-tw220.dtb"
  check_one boot/sc8280xp-ntmer-tw220-el2.dtb "$BOOT/sc8280xp-ntmer-tw220-el2.dtb"
  check_one slone.efi "$ESP/EFI/tw220/slone.efi"
  check_one slbounce.efi "$ESP/EFI/tw220/slbounce.efi"
  check_one tcblaunch.exe "$ESP/tcblaunch.exe"
  check_one grub.cfg "$ESP/grub.cfg"
  check_one tw220-boot-ok.service "$UNIT_DIR/tw220-boot-ok.service"
  ( cd "/lib/modules/$KREL" && sha256sum -c "$HERE/modules-tree.sha256" --quiet ) \
    || die "模块树校验失败"
  say "  ✓ 模块树 $(wc -l < modules-tree.sha256) 个文件全部一致"
fi

# ---- 6/7 状态记录 ----
say "6/7 写升级状态（pending-verify）"
if [ "$DRY" = 1 ]; then
  say "  [dry-run] 跳过"
else
  mkdir -p "$STATE_DIR"
  EXP_EL1="$(grep '^expected_version_el1:' VERSION.txt | sed 's/^expected_version_el1: //')"
  EXP_EL2="$(grep '^expected_version_el2:' VERSION.txt | sed 's/^expected_version_el2: //')"
  [ -n "$EXP_EL1" ] && [ -n "$EXP_EL2" ] || die "VERSION.txt 缺 expected_version_el1/el2"
  cat > "$STATE_DIR/state" <<EOF
TS=$TS
KREL=$KREL
IMAGE_BAK=$IMAGE_BAK
DTB_BAK=$DTB_BAK
IMAGE_EL2_BAK=$IMAGE_EL2_BAK
DTB_EL2_BAK=$DTB_EL2_BAK
GRUB_BAK=$GRUB_BAK
SLONE_BAK=$SLONE_BAK
SLBOUNCE_BAK=$SLBOUNCE_BAK
TCB_BAK=$TCB_BAK
SLONE_NEW=$SLONE_NEW
SLBOUNCE_NEW=$SLBOUNCE_NEW
TCB_NEW=$TCB_NEW
UNIT_BAK=$UNIT_BAK
UNIT_NEW=$UNIT_NEW
IMAGE_EL2_NEW=$IMAGE_EL2_NEW
DTB_EL2_NEW=$DTB_EL2_NEW
MOD_BAK=$MOD_BAK
PKG_DIR=$HERE
EXPECTED_VERSION_EL1='$EXP_EL1'
EXPECTED_VERSION_EL2='$EXP_EL2'
STATUS=pending-verify
EOF
  say "  $STATE_DIR/state (TS=$TS)"
fi

# ---- 7/7 完成 ----
say "7/7 完成"
if [ "$DRY" = 1 ]; then
  say "dry-run 结束，未写盘。正式安装：sudo bash update.sh"
  exit 0
fi
sync
cat <<EOF

升级已就位（时间戳 $TS）。下一步：
  1) 重启：reboot（或 sudo bash update.sh --reboot 一步到位）
  2) 起来后：sudo bash verify.sh   # 默认按 EL2 验证；手动选了 EL1 时加 --expect-el1
  3) 需要回退：sudo bash rollback.sh [--reboot]

注意：grub.cfg 是整份替换，设备上手工追加的实验菜单项已不在新菜单里（旧文件在 $GRUB_BAK）。
EL2 起不来时菜单会自动回落 "Linux (EL1)"（el2_pending 机制）；两条都起不来时用黑屏兜底：
GRUB 选 "Rescue Mode (shell)"，挂根分区后：
  cp $IMAGE_BAK $BOOT/Image
  cp $DTB_BAK $BOOT/sc8280xp-ntmer-tw220.dtb
  cp $IMAGE_EL2_BAK $BOOT/Image-el2
  cp $DTB_EL2_BAK $BOOT/sc8280xp-ntmer-tw220-el2.dtb
  cp $GRUB_BAK /boot/efi/grub.cfg
  cp $SLONE_BAK /boot/efi/EFI/tw220/slone.efi
  cp $SLBOUNCE_BAK /boot/efi/EFI/tw220/slbounce.efi
  cp $TCB_BAK /boot/efi/tcblaunch.exe
  rm -rf /lib/modules/$KREL && mv $MOD_BAK /lib/modules/$KREL
  sync && reboot
EOF

if [ "$REBOOT" = 1 ]; then
  say "--reboot：5 秒后重启（Ctrl-C 取消）"
  sleep 5
  reboot
fi