#!/bin/bash
# TW220 电源管理/Type-C/音频 上机验证(设备侧 root 执行;ADSP 固件到位后跑)
# 用法(宿主侧): bash check-pm.sh <device-ip>   # 内部经 SSH 以 root 跑本脚本主体
# 输出五段: REMOTEPROC / BATTERY / TYPEC-UCSI / AUDIO / PMIC-GLINK,全绿即电池/TypeC/音频通
PASS=${2:-${TW220_PASS:?请设置 TW220_PASS 环境变量（设备密码）}}
set -u
CMD=$(cat <<'EOF'
echo ===REMOTEPROC===
for f in /sys/class/remoteproc/remoteproc*; do
  printf '%s name=%s state=%s\n' "$f" "$(cat $f/name 2>/dev/null)" "$(cat $f/state 2>/dev/null)"
done
echo ===BATTERY===
ls /sys/class/power_supply/
for ps in /sys/class/power_supply/qcom-battmgr-*; do
  echo "-- $ps"
  for a in online capacity status temp voltage_now current_now charge_full; do
    timeout 3 cat "$ps/$a" 2>/dev/null | head -1
  done
done
echo ===TYPEC-UCSI===
ls /sys/class/typec/ 2>&1
for p in /sys/class/typec/port*; do
  printf '%s orientation=%s source=%s\n' "$p" "$(cat $p/orientation 2>/dev/null)" "$(cat $p/power_role 2>/dev/null)"
done 2>/dev/null
dmesg | grep -iE "ucsi" | tail -5
echo ===AUDIO===
aplay -l 2>&1 | head -6
dmesg | grep -iE "tplg|q6apm|apr|wsa883|audioreach" | tail -10
echo ===PMIC-GLINK===
dmesg | grep -iE "pmic.glink|pdr|charger_pd" | tail -8
EOF
)
B64=$(printf '%s' "$CMD" | base64 | tr -d '\n')
IP=${1:?usage: check-pm.sh <device-ip> [password]}
expect -c "
  set timeout 180
  spawn ssh -o StrictHostKeyChecking=no -o ConnectTimeout=10 tw220@$IP \
    'echo $PASS | sudo -S bash -c \"echo $B64 | base64 -d | bash\"'
  expect { \"password:\" { send \"$PASS\r\"; exp_continue } eof }
"
