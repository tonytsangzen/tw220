#!/bin/bash
# TW220 GNOME 电源下拉菜单「重启到 EwokOS」扩展部署。
# 用法(宿主侧): deploy-gnome-ext-ewokos.sh <device-ip>
# 环境变量: TW220_USER 默认 tw220；TW220_PASS 必填（设备密码）。
#
# 把 reboot-ewokos@tw220.local 装到系统扩展目录并启用。点击菜单项拉起
# 已部署的 /usr/local/bin/tw220-reboot-ewokos-gui 确认对话框（先跑
# deploy-reboot-ewokos.sh）。Wayland 下 gnome-shell 不能热重启，
# **装完需注销重登或重启一次**才加载（本脚本不重启设备）。
#
# 回滚: gnome-extensions disable reboot-ewokos@tw220.local
#       rm -rf /usr/share/gnome-shell/extensions/reboot-ewokos@tw220.local
set -euo pipefail
IP=${1:?usage: deploy-gnome-ext-ewokos.sh <device-ip>}
BASE="$(cd "$(dirname "$0")/../.." && pwd)"
SRC="$BASE/deploy/gnome-ext-reboot-ewokos"
HERE="$(cd "$(dirname "$0")" && pwd)"
RUN="$HERE/tw220-run.sh"
DEV_USER=${TW220_USER:-tw220}
DEV_PASS=${TW220_PASS:?请设置 TW220_PASS 环境变量（设备密码）}
export TW220_USER="$DEV_USER" TW220_PASS="$DEV_PASS"
command -v sshpass >/dev/null || { echo "需要 sshpass (brew install sshpass)"; exit 1; }
UUID=reboot-ewokos@tw220.local

echo "== 1/3 推送扩展 =="
sshpass -p "$DEV_PASS" ssh -o StrictHostKeyChecking=no -o ConnectTimeout=10 \
  -o PreferredAuthentications=password -o PubkeyAuthentication=no \
  "$DEV_USER@$IP" 'mkdir -p /tmp/ext-ewokos'
sshpass -p "$DEV_PASS" scp -o StrictHostKeyChecking=no \
  -o PreferredAuthentications=password -o PubkeyAuthentication=no \
  "$SRC/metadata.json" "$SRC/extension.js" "$DEV_USER@$IP:/tmp/ext-ewokos/"

echo "== 2/3 安装 + 启用 =="
bash "$RUN" "
set -e
[ -x /usr/local/bin/tw220-reboot-ewokos-gui ] || { echo 'ERROR: 先跑 deploy-reboot-ewokos.sh'; exit 1; }
mkdir -p /usr/share/gnome-shell/extensions/$UUID
install -m 0644 /tmp/ext-ewokos/metadata.json /tmp/ext-ewokos/extension.js \
  /usr/share/gnome-shell/extensions/$UUID/
U=$DEV_USER
UID_U=\$(id -u \$U)
BUS=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/\$UID_U/bus
# Ubuntu 默认 disable-user-extensions=true（会禁掉一切用户扩展），必须关掉。
sudo -u \$U \$BUS gsettings set org.gnome.shell disable-user-extensions false
# 追加启用（保留已有扩展，不整表覆盖）
CUR=\$(sudo -u \$U \$BUS gsettings get org.gnome.shell enabled-extensions)
case \"\$CUR\" in
  *$UUID*) ;;
  '@as []') sudo -u \$U \$BUS gsettings set org.gnome.shell enabled-extensions \"['$UUID']\" ;;
  *) sudo -u \$U \$BUS gsettings set org.gnome.shell enabled-extensions \"\${CUR%]}, '$UUID']\" ;;
esac
sudo -u \$U \$BUS gsettings get org.gnome.shell enabled-extensions
" 90 "$IP"

echo "== 3/3 验证（扩展要等注销/重启后才加载）=="
bash "$RUN" "
U=$DEV_USER
UID_U=\$(id -u \$U)
sudo -u \$U DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/\$UID_U/bus \
  gnome-extensions info $UUID
ls -l /usr/share/gnome-shell/extensions/$UUID/
" 60 "$IP"

echo "完成。Wayland 下需注销重登或重启一次加载扩展。"
echo "验证: 顶栏快速设置 → 电源图标下拉 → 应出现 'Reboot to EwokOS…'（Power Off 之后）"