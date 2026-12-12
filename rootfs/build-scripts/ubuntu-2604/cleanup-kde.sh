#!/bin/bash
# TW220：KDE 清理收尾（autoremove / 移除 lightdm / 清测试文件 / 修正兜底逻辑）
export DEBIAN_FRONTEND=noninteractive
set -o pipefail

say() { echo "== $*"; }

say "autoremove 预演"
apt-get -s autoremove --purge > /tmp/ar-sim.txt 2>&1 || true
echo "将移除: $(grep -c '^Remv' /tmp/ar-sim.txt)"
HITS=$(grep -E '^Remv' /tmp/ar-sim.txt | grep -icE 'gnome|gdm3|mutter|ibus|libadwaita' || true)
if [ "$HITS" -eq 0 ]; then
    say "执行 autoremove --purge"
    apt-get autoremove --purge -y > /tmp/ar.log 2>&1
    tail -3 /tmp/ar.log
else
    say "跳过 autoremove：模拟显示会牵连 GNOME（$HITS 项）"
    grep -E '^Remv' /tmp/ar-sim.txt | grep -iE 'gnome|gdm3|mutter|ibus|libadwaita'
fi

say "预演移除 lightdm"
apt-get -s purge lightdm lightdm-gtk-greeter > /tmp/ldm-sim.txt 2>&1 || true
grep -E '^Purg' /tmp/ldm-sim.txt | head -12
LHITS=$(grep -E '^Purg' /tmp/ldm-sim.txt | grep -icE 'gnome|gdm3|mutter' || true)
if [ "$LHITS" -eq 0 ]; then
    say "执行移除 lightdm"
    apt-get purge -y lightdm lightdm-gtk-greeter > /tmp/ldm.log 2>&1
    tail -3 /tmp/ldm.log
else
    say "跳过 lightdm 移除：会牵连 GNOME"
fi

say "清测试文件与 KDE 残留配置"
rm -f /home/tw220/test-gnome-wayland.sh /tmp/wd.sh /tmp/kde-sim.txt /tmp/purge.log \
      /tmp/ar-sim.txt /tmp/ldm-sim.txt /tmp/gnome-wayland-test.log /tmp/g.log
rm -rf /home/tw220/.config/kde* /home/tw220/.config/k*rc /home/tw220/.config/plasma* \
       /home/tw220/.config/kscreenlockerrc /home/tw220/.config/kwinrc \
       /home/tw220/.local/share/k* /home/tw220/.cache/k* /home/tw220/.kde
chown -R 1000:1000 /home/tw220 2>/dev/null || true
ls -la /home/tw220 | head -20

say "修正兜底逻辑：lightdm 没了，改成重启 gdm"
cat > /usr/local/bin/tw220-dm-watchdog.sh <<'EOS'
#!/bin/sh
# 开机约 2 分钟后仍无任何 gnome-shell 进程 → 重启 gdm（不再依赖 lightdm）
sleep 120
for i in 1 2 3; do
    if pgrep -x gnome-shell >/dev/null 2>&1; then
        logger -t tw220-wd "gnome-shell alive, ok"
        exit 0
    fi
    sleep 10
done
logger -t tw220-wd "no gnome-shell after ~150s -> restart gdm"
systemctl restart gdm.service
EOS
chmod 755 /usr/local/bin/tw220-dm-watchdog.sh

cat > /usr/local/bin/tw220-dm-fallback.sh <<'EOS'
#!/bin/sh
logger -t tw220-gdm "gdm failed -> restart gdm"
systemctl restart gdm.service
EOS
chmod 755 /usr/local/bin/tw220-dm-fallback.sh

say "确保 gdm3 是唯一 DM"
systemctl enable gdm3 >/dev/null 2>&1 || true
systemctl disable lightdm >/dev/null 2>&1 || true
readlink /etc/systemd/system/display-manager.service || true
echo /usr/sbin/gdm3 > /etc/X11/default-display-manager

say "状态汇总"
systemctl is-active gdm.service || true
pgrep -a gnome-shell || true
echo "包数: $(dpkg -l | grep -c '^ii')"
df -h / | tail -1
