#!/bin/bash
# TW220 电源键行为部署：短按=休眠(suspend/s2idle)，长按>=2s=弹关机对话框。
# 用法(宿主侧): deploy-powerkey.sh <device-ip>
# 机制: root 守护进程直读 pmic_pwrkey(event6)计时；经 systemd-inhibit 自持
#       handle-power-key block 抑制器 => logind 必然让位(无需重启 logind)。
#       GNOME power-button-action 设 'nothing' 让 gnome-shell/gsd 也静默；
#       logind.conf.d HandlePowerKey/LongPress=ignore 作重启后兜底。
#       无 swap => 休眠只能是 s2idle(非 hibernate)。
# 依赖: 同目录 tw220-run.sh(已验证可靠的 expect+ssh+sudo 通道)、sshpass。
set -euo pipefail
IP=${1:?usage: deploy-powerkey.sh <device-ip>}
BASE="$(cd "$(dirname "$0")/../.." && pwd)"
SRC="$BASE/deploy/powerkey"
HERE="$(cd "$(dirname "$0")" && pwd)"
RUN="$HERE/tw220-run.sh"
PASS=${TW220_PASS:?请设置 TW220_PASS 环境变量（设备密码）}
export TW220_PASS="$PASS"
command -v sshpass >/dev/null || { echo "需要 sshpass (brew install sshpass)"; exit 1; }
[ -x "$RUN" ] || [ -f "$RUN" ] || { echo "缺少 $RUN"; exit 1; }

run_root() { bash "$RUN" "$1" "${2:-120}" "$IP"; }

echo "== 1/3 推送守护进程 + systemd 单元 + logind drop-in =="
sshpass -p "$PASS" scp -o StrictHostKeyChecking=no -o ConnectTimeout=10 \
  "$SRC/tw220-powerkey.py" "tw220@$IP:/tmp/tw220-powerkey.py"
sshpass -p "$PASS" scp -o StrictHostKeyChecking=no -o ConnectTimeout=10 \
  "$SRC/tw220-powerkey.service" "tw220@$IP:/tmp/tw220-powerkey.service"
sshpass -p "$PASS" scp -o StrictHostKeyChecking=no -o ConnectTimeout=10 \
  "$SRC/tw220-powerkey-logind.conf" "tw220@$IP:/tmp/tw220-powerkey-logind.conf"

echo "== 2/3 安装 + 让出 GNOME/logind 处理权 + 启用服务 =="
run_root '
set -e
install -m 0755 /tmp/tw220-powerkey.py /usr/local/bin/tw220-powerkey.py
install -m 0644 /tmp/tw220-powerkey.service /etc/systemd/system/tw220-powerkey.service
mkdir -p /etc/systemd/logind.conf.d
install -m 0644 /tmp/tw220-powerkey-logind.conf /etc/systemd/logind.conf.d/tw220-powerkey.conf
sudo -u tw220 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus \
  gsettings set org.gnome.settings-daemon.plugins.power power-button-action "nothing"
systemctl daemon-reload
systemctl enable --now tw220-powerkey.service
echo "--- selftest(设备侧) ---"
PWRKEY_DRY=1 /usr/bin/python3 /usr/local/bin/tw220-powerkey.py --selftest
' 90

echo "== 3/3 验证 =="
run_root '
echo "--- service ---"; systemctl is-active tw220-powerkey.service; systemctl is-enabled tw220-powerkey.service
echo "--- power-button-action ---"; sudo -u tw220 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus gsettings get org.gnome.settings-daemon.plugins.power power-button-action
echo "--- handle-power-key 抑制器(应由 tw220-powerkey 持 block) ---"; systemd-inhibit --list --no-legend | grep -i power-key || echo "(警告: 无 power-key 抑制器)"
echo "--- 关机对话框 D-Bus 通路(非破坏性 Ping, 不弹窗) ---"; sudo -u tw220 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus dbus-send --session --dest=org.gnome.SessionManager --print-reply /org/gnome/SessionManager org.freedesktop.DBus.Peer.Ping 2>&1 | head -2
echo "--- 守护进程持有 event6 ---"; fuser -v /dev/input/event6 2>&1 | grep -i python3 || echo "(警告: python 未打开 event6)"
echo "--- 最近日志 ---"; journalctl -u tw220-powerkey.service -n 4 --no-pager
' 60

echo "完成。物理验证: 短按电源键应休眠(s2idle,再按唤醒); 长按>=2s 应弹关机对话框(可取消)。"
echo "回滚: systemctl disable --now tw220-powerkey.service; rm /etc/systemd/logind.conf.d/tw220-powerkey.conf;"
echo "      gsettings set org.gnome.settings-daemon.plugins.power power-button-action 'interactive'"