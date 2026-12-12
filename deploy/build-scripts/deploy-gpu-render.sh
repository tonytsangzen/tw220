#!/bin/bash
# TW220 显示 + Adreno 690 部署：GPU 固件 + tw220-gpu.service（msm KMS 直接驱动内屏）
# 用法(宿主侧): deploy-gpu-render.sh <device-ip>
# 依赖: expect、ssh。
# 说明:
#   - 2026-11-20 起显示走 msm KMS（DPU + 双 DSI + Sharp N1 面板），GPU 与显示同在一个
#     DRM 设备上；不再用「simpledrm 显示 + separate_gpu_kms=1 render-only GPU + Mesa kmsro」。
#     脚本名沿用旧名。
#   - 前置（本脚本不装，缺了会黑屏/右半屏冻结）：
#       内核 Image 含 kernel-patchs/0003 的新面板驱动（先拉高 blen/blreg 再 reset + DCS）；
#       msm.ko 含 kernel-patchs/0010（7nm PHY 使能时补写 PLL bias mux）。
#     设备上若还是旧面板驱动（/sys/module/panel_sharp_n1_rm69380/parameters/mode_select_high
#     存在），脚本拒绝安装服务。
#   - GPU ZAP  shader 跨 OEM 可用：qcdxkmsuc8280.mbn 用的是高通通用根签版（原始来源 X13s/21BX，现已归档在本仓库 firmware/qcom/sc8280xp/Ntmer/tw220/），GPU PAS
#     用 SoC 共享的高通量产根认证（不像 ADSP 锁 OEM），故在 TW220 上过认证。
#   - 固件来源 ewokos/machines/qcom/8gen3/firmware/adreno，已镜像到 firmware/qcom。
#   - 服务开机无条件生效；cmdline 仍保留 modprobe.blacklist=msm，由服务在 display-manager
#     之前加载 msm（见 tw220-gpu.service 注释）。菜单用 deploy-to-esp.sh 部署 tw220-grub-menu.cfg。
#   - 旧方案的 /etc/environment.d/99-tw220-kmsro.conf（LD_PRELOAD EGL shim + 强制全幅重绘）
#     在 KMS 下不需要，脚本把它改名为 .disabled-kms 停用。
#   - 验证：重启后 cat /proc/fb 应为 "0 msmdrmfb"；ls /sys/class/drm 应见 card*-DSI-1 与
#     renderD128；EGL_PLATFORM=surfaceless eglinfo 应报 FD690 / freedreno。
set -euo pipefail
IP=${1:?usage: deploy-gpu-render.sh <device-ip>}
DEV_USER=${TW220_USER:-tw220}
DEV_PASS=${TW220_PASS:?请设置 TW220_PASS 环境变量（设备密码）}
BASE="$(cd "$(dirname "$0")/../.." && pwd)"
FW="$BASE/firmware/qcom"
SQE="$FW/a660_sqe.fw"
GMU="$FW/a660_gmu.bin"
ZAP="$FW/sc8280xp/Ntmer/tw220/qcdxkmsuc8280.mbn"
UNIT="$BASE/deploy/tw220-gpu.service"
[ -f "$SQE" ] && [ -f "$GMU" ] && [ -f "$ZAP" ] && [ -f "$UNIT" ] || { echo "缺少源文件"; exit 1; }

run_root() {  # 设备侧 root 执行,base64 包裹防引号地狱(对齐 deploy-pm-audio.sh 已验证模式)
  local B64; B64=$(printf '%s' "$1" | base64 | tr -d '\n')
  expect -c "
    set timeout 120
    spawn zsh -c \"ssh -o StrictHostKeyChecking=no -o ConnectTimeout=10 -o PreferredAuthentications=password -o PubkeyAuthentication=no $DEV_USER@$IP 'echo $DEV_PASS | sudo -S bash -c \\\"echo $B64 | base64 -d | bash\\\"'\"
    expect { \"password:\" { send \"$DEV_PASS\r\"; exp_continue } eof }
  " || { echo "run_root 失败(设备离线?)"; exit 1; }
}
put() {  # scp 推送
  expect -c "
    set timeout 300
    spawn zsh -c \"scp -o StrictHostKeyChecking=no -o PreferredAuthentications=password -o PubkeyAuthentication=no $1 $DEV_USER@$IP:$2\"
    expect { \"password:\" { send \"$DEV_PASS\r\"; exp_continue } eof }
  " || { echo "put 失败(设备离线?)"; exit 1; }
}

echo "== 1/3 推固件与服务到 /tmp =="
put "$SQE" /tmp/a660_sqe.fw
put "$GMU" /tmp/a660_gmu.bin
put "$ZAP" /tmp/qcdxkmsuc8280.mbn
put "$UNIT" /tmp/tw220-gpu.service

echo "== 2/3 设备侧就位 =="
run_root '
set -e
if [ -e /sys/module/panel_sharp_n1_rm69380/parameters/mode_select_high ]; then
  echo "!! 设备内核还是旧面板驱动，装上 msm KMS 服务会黑屏：先更新 Image 和 msm.ko"
  exit 1
fi
install -D -m644 /tmp/a660_sqe.fw /lib/firmware/qcom/a660_sqe.fw
install -D -m644 /tmp/a660_gmu.bin /lib/firmware/qcom/a660_gmu.bin
install -D -m644 /tmp/qcdxkmsuc8280.mbn /lib/firmware/qcom/sc8280xp/Ntmer/tw220/qcdxkmsuc8280.mbn
install -D -m644 /tmp/tw220-gpu.service /etc/systemd/system/tw220-gpu.service
if [ -e /etc/environment.d/99-tw220-kmsro.conf ]; then
  mv /etc/environment.d/99-tw220-kmsro.conf /etc/environment.d/99-tw220-kmsro.conf.disabled-kms
fi
rm -f /tmp/a660_sqe.fw /tmp/a660_gmu.bin /tmp/qcdxkmsuc8280.mbn /tmp/tw220-gpu.service
systemctl daemon-reload
systemctl enable tw220-gpu.service
sync
echo "--- 固件 sha256 ---"
sha256sum /lib/firmware/qcom/a660_sqe.fw /lib/firmware/qcom/a660_gmu.bin /lib/firmware/qcom/sc8280xp/Ntmer/tw220/qcdxkmsuc8280.mbn
echo "--- 服务状态 ---"
systemctl is-enabled tw220-gpu.service
'

echo "== 3/3 完成。重启进 \"Linux\" 即走 msm KMS；验证见脚本头注释 =="