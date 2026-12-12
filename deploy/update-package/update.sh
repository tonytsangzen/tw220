#!/bin/bash
# TW220 msm KMS 显示 + poweroff 修复 更新包 —— 设备侧安装脚本（root 运行）
#
# 用法（把 tar.gz 拷到设备后）：
#   tar xzf tw220-gpu-update-<date>.tar.gz
#   cd tw220-gpu-update-<date>
#   sudo bash update.sh [--dry-run] [--reboot]
#
# 本包更新什么（NVMe 启动布局）：
#   boot/Image        → /mnt/boot/linux/Image          新面板驱动(DDIC 供电时序) + 009/010 + 011 poweroff
#   boot/*.dtb        → /mnt/boot/linux/*.dtb          含 007 initrd 占位
#   boot/grub.cfg     → /boot/efi/grub.cfg             7 项菜单，默认 "Linux"
#   modules/msm.ko.xz → /lib/modules/7.2.12/kernel/drivers/gpu/drm/msm/msm.ko.xz
#                                                      7nm DSI PHY PLL bias mux 修复（右半屏冻结）
#   firmware/*        → /lib/firmware/qcom/...         Adreno 690 ZAP/SQE/GMU
#   userspace/*       → tw220-gpu.service（display-manager 前加载 msm KMS）
#   并停用旧方案的 /etc/environment.d/99-tw220-kmsro.conf（EGL shim，KMS 下不需要）。
#
# Image（面板驱动内建）与 msm.ko 必须成对更新：只换其一会黑屏或右半屏冻结。
#
# 不动什么：其余内核模块、GRUB EFI 二进制（菜单经 configfile 加载，无需重签）、
#           initrd、EwokOS、Windows。
#
# 前置：目标已是 TW220 Ubuntu 基础系统（内核 7.2.12 模块已装、MOK 已 enroll、
#       NVMe 五分区布局、/mnt/boot 与 /boot/efi 在 fstab）。
set -euo pipefail

DRY=0
REBOOT=0
usage() {
  awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "$0"
}
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    --reboot)  REBOOT=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数: $a" >&2; usage; exit 1 ;;
  esac
done

say() { printf '>> %s\n' "$*"; }
die() { printf '!! %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "需要 root：sudo bash update.sh"

HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"
[ -f manifest.sha256 ] || die "缺 manifest.sha256，请在解包目录里运行 update.sh"

# ---- 1/6 校验更新包完整性 ----
say "1/6 校验更新包完整性 (sha256)"
sha256sum -c manifest.sha256 || die "更新包校验失败（传输损坏？），中止"

# ---- 2/6 前置检查 ----
say "2/6 前置检查"
KREL="$(uname -r)"
case "$KREL" in
  7.2.12*) say "内核 $KREL ✓" ;;
  *) say "警告：当前内核 $KREL 非 7.2.12*。本包只换 Image 和 msm.ko；"
     say "      若基础系统其余模块不是 7.2.12，GPU/显示可能异常。仍继续。" ;;
esac
MSM_DST=/lib/modules/7.2.12/kernel/drivers/gpu/drm/msm/msm.ko.xz
[ -f "$MSM_DST" ] || die "$MSM_DST 不存在 —— 基础系统没有 7.2.12 模块树"

# 挂载 BOOT(p2) 与 ESP(p1)（fstab 已含；nofail 项可能未自动挂）
for mp in /mnt/boot /boot/efi; do
  if ! mountpoint -q "$mp"; then
    mount "$mp" 2>/dev/null || die "无法挂载 $mp（检查 /etc/fstab 与 NVMe 分区）"
  fi
  mountpoint -q "$mp" || die "$mp 仍未挂载"
done
[ -d /mnt/boot/linux ] || die "/mnt/boot/linux 不存在 —— 不是预期的 NVMe BOOT 布局"
say "BOOT=/mnt/boot  ESP=/boot/efi 已挂载 ✓"

# 包内文件齐全
for f in boot/Image boot/sc8280xp-ntmer-tw220.dtb boot/grub.cfg modules/msm.ko.xz \
         firmware/a660_sqe.fw firmware/a660_gmu.bin firmware/qcdxkmsuc8280.mbn \
         userspace/tw220-gpu.service; do
  [ -f "$f" ] || die "包内缺文件：$f"
done

# ---- 3/6 备份现有文件 ----
TS="$(date +%Y%m%d%H%M%S)"
UBK="/var/backups/tw220-update-$TS"
say "3/6 备份（时间戳 $TS）"
backup() { # src dst
  local src=$1 dst=$2
  [ -e "$src" ] || { say "  跳过（不存在）：$src"; return 0; }
  if [ "$DRY" = 1 ]; then say "  [dry-run] 备份 $src → $dst"; else
    mkdir -p "$(dirname "$dst")"; cp -a "$src" "$dst"; say "  备份 $src → $dst"
  fi
}
# 启动文件就地备份在各自分区（GRUB rescue / 离线恢复可直接取回滚）
backup /mnt/boot/linux/Image                       "/mnt/boot/linux/Image.bak-$TS"
backup /mnt/boot/linux/sc8280xp-ntmer-tw220.dtb    "/mnt/boot/linux/sc8280xp-ntmer-tw220.dtb.bak-$TS"
backup /boot/efi/grub.cfg                          "/boot/efi/grub.cfg.bak-$TS"
# 用户态文件备份到根分区
backup /etc/systemd/system/tw220-gpu.service       "$UBK/tw220-gpu.service"
backup "$MSM_DST"                                  "$UBK/msm.ko.xz"
backup /etc/environment.d/99-tw220-kmsro.conf      "$UBK/99-tw220-kmsro.conf"
backup /lib/firmware/qcom/a660_sqe.fw              "$UBK/a660_sqe.fw"
backup /lib/firmware/qcom/a660_gmu.bin             "$UBK/a660_gmu.bin"
backup /lib/firmware/qcom/sc8280xp/Ntmer/tw220/qcdxkmsuc8280.mbn "$UBK/qcdxkmsuc8280.mbn"

# ---- 4/6 安装启动文件 + 固件 + 用户态 ----
say "4/6 安装"
install_f() { # src dst mode
  local src=$1 dst=$2 mode=${3:-644}
  if [ "$DRY" = 1 ]; then say "  [dry-run] $src → $dst"; else
    install -D -m "$mode" "$src" "$dst"; say "  $src → $dst"
  fi
}
install_f boot/Image        /mnt/boot/linux/Image
install_f boot/sc8280xp-ntmer-tw220.dtb /mnt/boot/linux/sc8280xp-ntmer-tw220.dtb
install_f boot/grub.cfg     /boot/efi/grub.cfg
install_f firmware/a660_sqe.fw  /lib/firmware/qcom/a660_sqe.fw
install_f firmware/a660_gmu.bin /lib/firmware/qcom/a660_gmu.bin
install_f firmware/qcdxkmsuc8280.mbn /lib/firmware/qcom/sc8280xp/Ntmer/tw220/qcdxkmsuc8280.mbn
install_f userspace/tw220-gpu.service      /etc/systemd/system/tw220-gpu.service
install_f modules/msm.ko.xz "$MSM_DST"
# 旧方案的 EGL shim 环境变量在 msm KMS 下不需要（上一步已备份到 $UBK）
if [ -e /etc/environment.d/99-tw220-kmsro.conf ]; then
  if [ "$DRY" = 1 ]; then say "  [dry-run] 停用 /etc/environment.d/99-tw220-kmsro.conf"; else
    rm -f /etc/environment.d/99-tw220-kmsro.conf; say "  停用 /etc/environment.d/99-tw220-kmsro.conf"
  fi
fi

# ---- 5/6 启用服务 + 落盘 + 安装后校验 ----
say "5/6 启用 tw220-gpu.service + sync + 安装后校验"
if [ "$DRY" = 1 ]; then
  say "  [dry-run] systemctl daemon-reload && systemctl enable tw220-gpu.service"
else
  systemctl daemon-reload
  systemctl enable tw220-gpu.service
  sync
  # 关键文件安装后哈希必须与包内一致
  expect_hash() { awk -v f="$1" '$2==f{print $1}' manifest.sha256; }
  check_installed() { # pkgpath installedpath
    local want got
    want="$(expect_hash "$1")"
    got="$(sha256sum "$2" | awk '{print $1}')"
    [ "$want" = "$got" ] || die "安装后校验失败：$2 ($got != $want)"
    say "  ✓ $2"
  }
  check_installed boot/Image        /mnt/boot/linux/Image
  check_installed boot/sc8280xp-ntmer-tw220.dtb /mnt/boot/linux/sc8280xp-ntmer-tw220.dtb
  check_installed boot/grub.cfg     /boot/efi/grub.cfg
  check_installed modules/msm.ko.xz "$MSM_DST"
  say "  tw220-gpu.service: $(systemctl is-enabled tw220-gpu.service 2>&1)"
fi

# ---- 6/6 完成提示 ----
say "6/6 完成"
cat <<EOF

更新已就位（时间戳 $TS）。下一步：
  1) 重启：reboot
  2) GRUB 默认项 "Linux"（default=1，3 秒倒计时，按任意键可停）
  3) 进桌面后验证：
       cat /proc/fb                           # 0 msmdrmfb（msm KMS 接管内屏）
       ls /sys/class/drm                      # card*-DSI-1 与 renderD128
       EGL_PLATFORM=surfaceless eglinfo | grep -i 'FD690\|freedreno'   # 硬件加速
       cat /proc/version                      # 构建时间应为本次
       # 整屏（左右两半）都随画面更新、无残影、无撕裂（用户目视确认）
  4) poweroff 验证：systemctl poweroff 后设备应保持断电（ping 不再回来），
     而不是自动重启（011 修复：PSCI SYSTEM_OFF 优先于 EFI ResetSystem）。

回滚（如需，Image 与 msm.ko 要一起回）：
  cp /mnt/boot/linux/Image.bak-$TS                    /mnt/boot/linux/Image
  cp /mnt/boot/linux/sc8280xp-ntmer-tw220.dtb.bak-$TS /mnt/boot/linux/sc8280xp-ntmer-tw220.dtb
  cp /boot/efi/grub.cfg.bak-$TS                       /boot/efi/grub.cfg
  cp $UBK/msm.ko.xz                                   $MSM_DST
  # 其余用户态备份在 $UBK（服务/env/固件），按需 cp 回原位
  sync && reboot

黑屏兜底：GRUB 里选 "Rescue Mode (shell)"（initrd 里的 busybox shell），挂根分区后按上面回滚。
EOF

if [ "$REBOOT" = 1 ] && [ "$DRY" = 0 ]; then
  say "--reboot：5 秒后重启（Ctrl-C 取消）"
  sleep 5
  reboot
fi