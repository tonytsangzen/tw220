#!/bin/bash
# TW220 启动提速：
# 1) 看门狗从 multi-user.target 的阻塞服务改为 timer 触发（不再卡 target 完成）
# 2) GRUB 菜单等待 15s -> 3s
set -e

# ---------- 1) 看门狗改 timer ----------
cat > /usr/local/bin/tw220-dm-watchdog.sh <<'EOS'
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
EOS
chmod 755 /usr/local/bin/tw220-dm-watchdog.sh

cat > /etc/systemd/system/tw220-dm-watchdog.service <<'EOS'
[Unit]
Description=TW220 display-manager watchdog (restart gdm when gnome-shell is missing)
After=gdm.service
StartLimitIntervalSec=0

[Service]
Type=oneshot
ExecStart=/usr/local/bin/tw220-dm-watchdog.sh
EOS

cat > /etc/systemd/system/tw220-dm-watchdog.timer <<'EOS'
[Unit]
Description=Trigger the TW220 display-manager watchdog 2 minutes after boot

[Timer]
OnBootSec=2min
AccuracySec=1s
Unit=tw220-dm-watchdog.service

[Install]
WantedBy=timers.target
EOS

systemctl disable tw220-dm-watchdog.service 2>/dev/null || true
systemctl stop tw220-dm-watchdog.service 2>/dev/null || true
systemctl daemon-reload
systemctl enable tw220-dm-watchdog.timer
systemctl start tw220-dm-watchdog.timer

# ---------- 2) GRUB 超时 15s -> 3s ----------
cp -a /boot/efi/grub.cfg "/boot/efi/grub.cfg.bak.$(date +%Y%m%d%H%M%S)"
sed -i 's/^set timeout=15$/set timeout=3/' /boot/efi/grub.cfg
if command -v grub-script-check >/dev/null 2>&1; then
    grub-script-check /boot/efi/grub.cfg && echo "GRUB_SCRIPT_CHECK=OK"
fi

echo "== timeout"
grep -n "set timeout" /boot/efi/grub.cfg
echo "== sha256"
sha256sum /boot/efi/grub.cfg
echo "== watchdog units"
systemctl is-enabled tw220-dm-watchdog.timer tw220-dm-watchdog.service 2>&1
ls -l /etc/systemd/system/timers.target.wants/ | grep tw220 || true
echo "== target"
systemctl is-system-running
