#!/bin/bash
# TW220 电源管理/音频预部署:ALSA UCM + AudioReach 拓扑(X13s 同构图,拓扑不过 PAS 认证)
# 用法(宿主侧): deploy-pm-audio.sh <device-ip>
# 依赖: expect、ssh。
# 说明:
#   - 拓扑加载路径由内核决定: qcom/<driver_name>/<card_name>-tplg.bin
#     = qcom/sc8280xp/SC8280XP-NTMER-TW220-tplg.bin (sound/soc/qcom/qdsp6/topology.c)
#   - X13s audioreach-tplg.bin 与 TW220 的 SC8280XP-NTMER-TW220.m4 图结构一致
#     (WSA RX0/VA TX0/MultiMedia1-2、IID 同构),可复用;若 dmesg 报 tplg load failed 再换自编译
#   - UCM 文件来自 q8b/robo-kala-ntmer-tw220/alsa-ucm-conf(其 HiFi 即 X13s 官方版改名)
#   - 音频真正出声仍需 ADSP 固件(见 kernel/README 2026-11-12 PMIC 节);本脚本只是预放置
set -euo pipefail
IP=${1:?usage: deploy-pm-audio.sh <device-ip>}
PASS=${TW220_PASS:?请设置 TW220_PASS 环境变量（设备密码）}
BASE="$(cd "$(dirname "$0")/../.." && pwd)"
# 仓库不再携带 X13s 固件（2026-11-16 移出），拓扑文件用 TPLG= 指定：
#   TPLG=/lib/firmware/qcom/sc8280xp/LENOVO/21BX/audioreach-tplg.bin bash deploy-pm-audio.sh <ip>
#   （Linux 侧 apt install linux-firmware 即有；宿主侧可从 linux-firmware.git 取同名文件）
TPLG=${TPLG:-}
[ -n "$TPLG" ] && [ -f "$TPLG" ] || {
  echo "缺拓扑文件：请用 TPLG=<audioreach-tplg.bin 路径> 指定（来自 linux-firmware 的 qcom/sc8280xp/LENOVO/21BX/）" >&2
  exit 1
}
# UCM 源文件来自 q8b 材料仓库（不随本仓库分发），默认取兄弟目录 ../q8b，可用 Q8B_DIR 指定
Q8B_DIR=${Q8B_DIR:-$BASE/../q8b}
UCM_CARD="$Q8B_DIR/robo-kala-ntmer-tw220/alsa-ucm-conf/NTMER-TW220.conf"
UCM_HIFI="$Q8B_DIR/robo-kala-ntmer-tw220/alsa-ucm-conf/NTMER-TW220-HiFi.conf"
[ -f "$UCM_CARD" ] && [ -f "$UCM_HIFI" ] || { echo "缺少 UCM 源文件（Q8B_DIR/robo-kala-ntmer-tw220/alsa-ucm-conf/，用 Q8B_DIR= 指定位置）" >&2; exit 1; }

run_root() {  # 设备侧 root 执行,base64 包裹防引号地狱(严格对齐 /tmp/tw220-run.sh 已验证模式)
  local B64; B64=$(printf '%s' "$1" | base64 | tr -d '\n')
  expect -c "
    set timeout 120
    spawn zsh -c \"ssh -o StrictHostKeyChecking=no -o ConnectTimeout=10 tw220@$IP 'echo $PASS | sudo -S bash -c \\\"echo $B64 | base64 -d | bash\\\"'\"
    expect { \"password:\" { send \"$PASS\r\"; exp_continue } eof }
  " || { echo "run_root 失败(设备离线?)"; exit 1; }
}
put() {  # scp 推送
  expect -c "
    set timeout 300
    spawn zsh -c \"scp -o StrictHostKeyChecking=no $1 tw220@$IP:$2\"
    expect { \"password:\" { send \"$PASS\r\"; exp_continue } eof }
  " || { echo "put 失败(设备离线?)"; exit 1; }
}

echo "== 1/3 推拓扑与 UCM 到 /tmp =="
XZ=/tmp/tw220-tplg.xz; xz -k -9 -c "$TPLG" > "$XZ"
put "$XZ" /tmp/tw220-tplg.xz
put "$UCM_CARD" /tmp/NTMER-TW220.conf
put "$UCM_HIFI" /tmp/NTMER-TW220-HiFi.conf

echo "== 2/3 设备侧就位 =="
run_root '
python3 -c "import lzma; open(\"/tmp/tw220-tplg.bin\",\"wb\").write(lzma.open(\"/tmp/tw220-tplg.xz\").read())"
D=/lib/firmware/qcom/sc8280xp
cp /tmp/tw220-tplg.bin "$D/SC8280XP-NTMER-TW220-tplg.bin"
echo "内容来源: X13s LENOVO/21BX audioreach-tplg.bin (linux-firmware); 图结构与 SC8280XP-NTMER-TW220.m4 同构, 拓扑不过 PAS 认证" > "$D/NOTE-tplg-is-x13s.txt"
chmod 644 "$D/SC8280XP-NTMER-TW220-tplg.bin" "$D/NOTE-tplg-is-x13s.txt"
mkdir -p /usr/share/alsa/ucm2/conf.d/sc8280xp /usr/share/alsa/ucm2/Qualcomm/sc8280xp
cp /tmp/NTMER-TW220-HiFi.conf /usr/share/alsa/ucm2/Qualcomm/sc8280xp/NTMER-TW220-HiFi.conf
cp /tmp/NTMER-TW220.conf /usr/share/alsa/ucm2/conf.d/sc8280xp/SC8280XP-NTMER-TW220.conf
rm -f /tmp/tw220-tplg.xz /tmp/tw220-tplg.bin
sync
ls -la "$D"/SC8280XP-NTMER-TW220-tplg.bin /usr/share/alsa/ucm2/conf.d/sc8280xp/ /usr/share/alsa/ucm2/Qualcomm/sc8280xp/
'

echo "== 3/3 完成。验证见 kernel/README 2026-11-12 PMIC 节(需 ADSP 在线后 aplay 实测) =="
