#!/bin/bash
# TW220：把默认的 "Linux" 菜单项切到 EL2（slone.efi → Secure Launch → Linux@EL2，硬件 KVM）。
# 用法(宿主侧): deploy-el2-default.sh <device-ip> [--menu]
# 环境变量: TW220_USER 默认 tw220；TW220_PASS 必填（设备密码）。
#
# 装这些（先比对，内容不同才备份成 <文件>.bak.<时间戳> 再替换，写后 sha256 校验）：
#   deploy/slboot/out/slone.signed.efi        → ESP  /EFI/tw220/slone.efi
#   deploy/out/Image-el2.signed               → BOOT /linux/Image-el2
#   deploy/out/sc8280xp-ntmer-tw220-el2.dtb   → BOOT /linux/sc8280xp-ntmer-tw220-el2.dtb
#   deploy/el2-default/tw220-boot-ok.service  → /etc/systemd/system/（并 enable）
#   --menu：deploy/tw220-grub-menu.cfg        → ESP  /grub.cfg
# 产物来源：build-sl-efi.sh（slone）、kernel/build-scripts/build-el2.sh（内核 + dtb）。
#
# 不加 --menu 只是把文件备齐，默认启动项不变；加了 --menu 才真正切换。菜单是整份替换，
# 设备上手工追加的实验菜单项会丢（旧菜单留有备份）。
#
# 不装、只检查在位的前提：
#   ESP /EFI/tw220/slbounce.efi、ESP /tcblaunch.exe   Secure Launch 驱动和微软的 TCB 载荷
#   /usr/local/bin/tw220-grub-env.py、ESP /grubenv    deploy-reboot-ewokos.sh 装的 grubenv 工具
#   qcom_q6v5_pas 模块含 kernel-patchs/0011          否则 EL2 下 ADSP 不启动、没有电量
#
# 菜单里的回落逻辑（deploy/tw220-grub-menu.cfg 有详细注释）依赖 tw220-boot-ok.service：
# "Linux" 项启动前写 el2_pending=1，系统起来后由该服务清掉；标志残留时下一次启动改走
# "Linux (EL1)"。没装这个服务的系统会在两项之间交替启动。
#
# 本脚本不重启设备。重启后验证：
#   dmesg | grep "All CPU(s) started at EL2"; ls /dev/kvm
#   cat /sys/class/power_supply/qcom-battmgr-bat/capacity
#   python3 /usr/local/bin/tw220-grub-env.py list /boot/efi/grubenv   # 不应有 el2_pending=1
# 单次改走 EL1（不需要键盘）：
#   sudo python3 /usr/local/bin/tw220-grub-env.py set /boot/efi/grubenv next_entry "Linux (EL1)"
# 回滚：把 /boot/efi/grub.cfg.bak.<时间戳> 拷回 /boot/efi/grub.cfg；其余文件留着无妨。
set -euo pipefail
IP=${1:?usage: deploy-el2-default.sh <device-ip> [--menu]}
WITH_MENU=${2:-}
BASE="$(cd "$(dirname "$0")/../.." && pwd)"
HERE="$(cd "$(dirname "$0")" && pwd)"
RUN="$HERE/tw220-run.sh"
DEV_USER=${TW220_USER:-tw220}
DEV_PASS=${TW220_PASS:?请设置 TW220_PASS 环境变量（设备密码）}
export TW220_USER="$DEV_USER" TW220_PASS="$DEV_PASS"
command -v sshpass >/dev/null || { echo "需要 sshpass (brew install sshpass)"; exit 1; }

SLONE="$BASE/deploy/slboot/out/slone.signed.efi"
IMAGE="$BASE/deploy/out/Image-el2.signed"
DTB="$BASE/deploy/out/sc8280xp-ntmer-tw220-el2.dtb"
UNIT="$BASE/deploy/el2-default/tw220-boot-ok.service"
MENU="$BASE/deploy/tw220-grub-menu.cfg"
for f in "$SLONE" "$IMAGE" "$DTB" "$UNIT" "$MENU"; do
  [ -s "$f" ] || { echo "缺 $f（见脚本头的产物来源）"; exit 1; }
done

run_root() { bash "$RUN" "$1" "${2:-120}" "$IP"; }
# scp/SFTP 在这台设备上会挂起，走 ssh exec 通道
put() {
  sshpass -p "$DEV_PASS" ssh -o StrictHostKeyChecking=no -o ConnectTimeout=10 \
    "$DEV_USER@$IP" "cat > /tmp/el2d-$2" < "$1"
}
sha() { shasum -a 256 "$1" | awk '{print $1}'; }

echo "== 1/3 推送 =="
put "$SLONE" slone.efi
put "$IMAGE" Image-el2
put "$DTB"   el2.dtb
put "$UNIT"  boot-ok.service
[ "$WITH_MENU" = "--menu" ] && put "$MENU" grub.cfg

echo "== 2/3 检查前提 + 安装 =="
run_root "
SHA_SLONE=$(sha "$SLONE") SHA_IMAGE=$(sha "$IMAGE") SHA_DTB=$(sha "$DTB")
SHA_UNIT=$(sha "$UNIT") SHA_MENU=$(sha "$MENU") WITH_MENU=$WITH_MENU
"'
set -e
ESP=/boot/efi; BOOT=/mnt/boot
mountpoint -q $ESP  || { echo "ERROR: ESP 未挂载在 $ESP"; exit 1; }
mountpoint -q $BOOT || { echo "ERROR: BOOT 分区未挂载在 $BOOT"; exit 1; }
for f in $ESP/EFI/tw220/slbounce.efi $ESP/tcblaunch.exe $ESP/grubenv /usr/local/bin/tw220-grub-env.py; do
  [ -s $f ] || { echo "ERROR: 缺前提文件 $f"; exit 1; }
done
KO=/lib/modules/$(uname -r)/kernel/drivers/remoteproc/qcom_q6v5_pas.ko.xz
xz -dc $KO | grep -qa qdsp6ss || { echo "ERROR: $KO 不含 0011（EL2 下不会有电量）"; exit 1; }

TS=$(date +%Y%m%d%H%M%S)
inst() {  # <推送名> <目标> <sha256>
  echo "$3  /tmp/el2d-$1" | sha256sum -c --quiet
  if [ -f "$2" ] && ! cmp -s "/tmp/el2d-$1" "$2"; then
    cp -a "$2" "$2.bak.$TS"; echo "备份 $2.bak.$TS"
  fi
  install -m 0644 "/tmp/el2d-$1" "$2.new"; mv -f "$2.new" "$2"; rm -f "/tmp/el2d-$1"
  echo "$3  $2" | sha256sum -c
}
inst slone.efi       $ESP/EFI/tw220/slone.efi                    $SHA_SLONE
inst Image-el2       $BOOT/linux/Image-el2                       $SHA_IMAGE
inst el2.dtb         $BOOT/linux/sc8280xp-ntmer-tw220-el2.dtb    $SHA_DTB
inst boot-ok.service /etc/systemd/system/tw220-boot-ok.service   $SHA_UNIT
systemctl daemon-reload
systemctl enable tw220-boot-ok.service
if [ "$WITH_MENU" = "--menu" ]; then
  inst grub.cfg $ESP/grub.cfg $SHA_MENU
fi
sync
' 600

echo "== 3/3 状态（不重启）=="
run_root '
echo "--- 服务 ---";  systemctl is-enabled tw220-boot-ok.service
echo "--- grubenv ---"; python3 /usr/local/bin/tw220-grub-env.py list /boot/efi/grubenv
echo "--- 菜单默认项 ---"; grep -n "set default" /boot/efi/grub.cfg
echo "--- 菜单是否已是 EL2 默认版 ---"
grep -q "chainloader /EFI/tw220/slone.efi" /boot/efi/grub.cfg && grep -q "^menuentry \"Linux (EL1)\"" /boot/efi/grub.cfg \
  && echo yes || echo "no（未加 --menu，默认启动项没变）"
echo "--- 当前这次启动 ---"
dmesg | grep -q "All CPU(s) started at EL2" && echo EL2 || echo EL1
' 60

echo "完成（未重启设备）。重启后的验证命令见脚本头注释。"
