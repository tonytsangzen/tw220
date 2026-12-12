#!/bin/bash
# 用法: arm-test.sh <菜单项标题>  —— 写 grubenv 一次性启动并重启
set -eu
ENTRY="$1"
python3 /tmp/tw220-grub-env.py set /boot/efi/grubenv next_entry "$ENTRY"
python3 /tmp/tw220-grub-env.py list /boot/efi/grubenv
sync
nohup sh -c 'sleep 1; reboot' >/dev/null 2>&1 &
echo "ARMED_AND_REBOOTING: $ENTRY"