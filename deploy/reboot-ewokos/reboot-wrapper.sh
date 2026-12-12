#!/bin/bash
# TW220 reboot wrapper —— 在 Ubuntu 原版 reboot 之上加「重启到 EwokOS」目标。
#
# 安装：dpkg-divert 把原 /usr/sbin/reboot（systemd 的 systemctl 符号链接）挪到
#       /usr/sbin/reboot.distrib，本脚本占据 /usr/sbin/reboot。
#
#   reboot            / reboot -f / systemctl reboot …  -> 原样透传，行为不变
#   reboot ewokos     （或 --ewokos，大小写不敏感）      -> 先写 ESP grubenv
#                       next_entry=Ewokos，再走原 reboot。GRUB 下次启动消费
#                       该标志直入 Ewokos 并清除，再下次回到 Linux 默认。
#
# 标志写入需要 root：root 直接调 helper；普通用户经 pkexec（polkit 规则
# 50-tw220-boot-flag.rules 对 tw220 本地活跃会话免密）。写标志失败则不重启。
#
# TW220_REBOOT_REAL 可覆盖透传目标（仅测试用，如 =/bin/echo 做干跑）。
set -eu
REAL=${TW220_REBOOT_REAL:-/usr/sbin/reboot.distrib}
FLAG_HELPER=/usr/local/libexec/tw220-boot-flag

target=""
args=()
for a in "$@"; do
    # tr 而非 ${a,,}：兼容 bash 3.2（宿主侧干跑测试），设备 bash 5 同样工作
    lower=$(printf '%s' "$a" | tr '[:upper:]' '[:lower:]')
    case "$lower" in
        ewokos|--ewokos) target=ewokos ;;
        *) args+=("$a") ;;
    esac
done

if [ -n "$target" ]; then
    if [ "$(id -u)" -eq 0 ]; then
        "$FLAG_HELPER" "$target" || exit 1
    else
        pkexec "$FLAG_HELPER" "$target" || exit 1
    fi
fi

exec "$REAL" ${args[@]+"${args[@]}"}