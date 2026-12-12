#!/bin/bash
# TW220 poweroff 修复部署：PSCI SYSTEM_OFF 优先于 EFI ResetSystem(Shutdown)
# 用法(宿主侧): deploy-poweroff-fix.sh <device-ip> [signed-image]
# 背景: Ntmer UEFI 把 EfiResetShutdown 当复位 → systemctl poweroff 自动重启。
#       补丁 011 让 PSCI 存在时不注册 EFI poweroff(EwokOS 已实证 PSCI 能断电)。
# 产物: 只换 /mnt/boot/linux/Image(NVMe 启动)，msm.ko/DTB/GRUB 全不动。
# 传输: sshpass + xz 压缩(45MB→11MB)。expect+scp 在本机会挂死(密码提示后
#       不传输、静默超时)，别用；sshpass+scp 与 expect+ssh 命令通道已验证。
set -euo pipefail
IP=${1:?usage: deploy-poweroff-fix.sh <device-ip> [signed-image]}
BASE="$(cd "$(dirname "$0")/../.." && pwd)"
IMG=${2:-$BASE/deploy/out/Image.poweroff.signed}
[ -f "$IMG" ] || { echo "缺少签名 Image: $IMG"; exit 1; }
PASS=${TW220_PASS:?请设置 TW220_PASS 环境变量（设备密码）}
SSHPASS=$(command -v sshpass) || { echo "需要 sshpass (brew install sshpass)"; exit 1; }

run_root() {
  local B64; B64=$(printf '%s' "$1" | base64 | tr -d '\n')
  expect -c "
    set timeout 120
    spawn zsh -c \"ssh -o StrictHostKeyChecking=no -o ConnectTimeout=10 tw220@$IP 'echo $PASS | sudo -S bash -c \\\"echo $B64 | base64 -d | bash\\\"'\"
    expect { \"password:\" { send \"$PASS\r\"; exp_continue } eof }
  " || { echo "run_root 失败(设备离线?)"; exit 1; }
}

LOCAL_SHA=$(sha256sum "$IMG" | awk '{print $1}')
XZ=$(mktemp /tmp/Image.poweroff.XXXXXX.xz)
trap 'rm -f "$XZ"' EXIT
xz -9 -c "$IMG" > "$XZ"

echo "== 1/3 推送压缩 Image ($(du -h "$XZ" | awk '{print $1}'), sha256 $LOCAL_SHA) =="
sshpass -p "$PASS" scp -o StrictHostKeyChecking=no -o ConnectTimeout=10 \
  "$XZ" "tw220@$IP:/tmp/Image.poweroff.signed.xz"

echo "== 2/3 设备侧解压 + 校验 + 备份 + 就位 =="
run_root "
set -e
xz -dkf /tmp/Image.poweroff.signed.xz
REMOTE_SHA=\$(sha256sum /tmp/Image.poweroff.signed | awk '{print \$1}')
[ \"\$REMOTE_SHA\" = '$LOCAL_SHA' ] || { echo \"SHA 不匹配: \$REMOTE_SHA\"; exit 1; }
echo 'sha256 校验通过'
cd /mnt/boot/linux
[ -f Image.bak-pre-poweroff ] || cp Image Image.bak-pre-poweroff
cp /tmp/Image.poweroff.signed Image
sync
echo '--- 部署后 ---'
sha256sum Image Image.bak-pre-poweroff
"

echo "== 3/3 完成。重启后验证: =="
echo "  /proc/version 构建时间应为本次; systemctl poweroff 后设备应保持断电(ping 不再回来)"
echo "  回滚: cp /mnt/boot/linux/Image.bak-pre-poweroff /mnt/boot/linux/Image && reboot"