#!/bin/sh
# 由 tw220-dm-watchdog.timer 在开机 2 分钟后触发。
# 没有 gnome-shell（GDM 卡死/黑屏）就重启 gdm；三轮回检，避免误判。
for i in 1 2 3; do
    if pgrep -x gnome-shell >/dev/null 2>&1; then
        logger -t tw220-wd "gnome-shell alive (pid=$(pgrep -x gnome-shell | head -1)), ok"
        exit 0
    fi
    sleep 10
done
logger -t tw220-wd "no gnome-shell after 3 checks -> restart gdm"
systemctl restart gdm.service
