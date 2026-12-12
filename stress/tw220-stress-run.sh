#!/bin/bash
# GLES3 压测 + 监控（tw220 真机）
# 用法: tw220-stress-run.sh [秒数=1800] [passes=4] [instances=4096]
set -u
DUR=${1:-1800}
PASSES=${2:-4}
INST=${3:-4096}
PASS=${TW220_PASS:?请设置 TW220_PASS 环境变量（设备密码）}
OUT=/tmp/gles3-stress
mkdir -p "$OUT"
STAMP=$(date +%Y%m%d-%H%M%S)
LOG=$OUT/stress-$STAMP.log
MON=$OUT/monitor-$STAMP.csv
FAULT=$OUT/faults-$STAMP.log

echo "[$(date '+%F %T')] start: dur=${DUR}s passes=$PASSES inst=$INST" > "$LOG"
printf "time\tload1\tgpu_c\tcpu0_c\tskin_c\tgpu_hz\tmem_avail_mb\tfps\n" > "$MON"

setsid nohup /tmp/gles3_stress --duration "$DUR" --passes "$PASSES" --instances "$INST" \
    >> "$LOG" 2>&1 < /dev/null &
PID=$!
echo "[$(date '+%F %T')] pid=$PID log=$LOG mon=$MON" >> "$LOG"

last_dmesg=0
while kill -0 "$PID" 2>/dev/null; do
    now=$(date +%s)
    load=$(cut -d' ' -f1 /proc/loadavg)
    gpu=$(cat /sys/class/thermal/thermal_zone1/temp 2>/dev/null)
    cpu0=$(cat /sys/class/thermal/thermal_zone2/temp 2>/dev/null)
    skin=$(cat /sys/class/thermal/thermal_zone16/temp 2>/dev/null)
    hz=$(cat /sys/class/devfreq/3d00000.gpu/cur_freq 2>/dev/null)
    mem=$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo)
    fps=$(grep -o 'fps=[0-9.]*' "$LOG" | tail -1 | cut -d= -f2)
    printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n" \
        "$(date '+%H:%M:%S')" "$load" "$gpu" "$cpu0" "$skin" "$hz" "$mem" "${fps:--}" >> "$MON"

    # 每 60 秒抓一次内核日志里的 GPU/DRM 异常
    if [ $((now - last_dmesg)) -ge 60 ]; then
        echo "== $(date '+%H:%M:%S') dmesg ==" >> "$FAULT"
        echo "$PASS" | sudo -S dmesg 2>/dev/null | tail -n 40 >> "$FAULT"
        last_dmesg=$now
    fi
    sleep 5
done
wait "$PID" 2>/dev/null
RC=$?
echo "[$(date '+%F %T')] demo exited rc=$RC" >> "$LOG"
echo "== final dmesg ==" >> "$FAULT"
echo "$PASS" | sudo -S dmesg 2>/dev/null | tail -n 60 >> "$FAULT"
grep -iE "gpu fault|hangcheck|recover|timeout|error|Oops|BUG:|panic" "$FAULT" > "$OUT/faults-filtered-$STAMP.txt" 2>/dev/null
echo "[$(date '+%F %T')] monitor done" >> "$LOG"
