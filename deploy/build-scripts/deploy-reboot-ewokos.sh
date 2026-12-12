#!/bin/bash
# TW220「重启到 EwokOS」部署：reboot 命令改造 + 桌面图标 + GRUB grubenv 支持。
# 用法(宿主侧): deploy-reboot-ewokos.sh <device-ip> [--grub]
# 环境变量: TW220_USER 默认 tw220；TW220_PASS 必填（设备密码）。
#
# 机制: `reboot ewokos`（或桌面「重启到 EwokOS」图标）经 pkexec 调
#       tw220-boot-flag 往 ESP(/boot/efi)/grubenv 写 next_entry=Ewokos，
#       然后正常重启；GRUB 菜单消费该标志直入 Ewokos 并写回清除，
#       再下次启动回到 Linux 默认（qemu+AAVMF 已端到端验证）。
#
# 默认只装用户态（wrapper/helper/GUI/polkit/桌面项）+ 初始化 grubenv。
# --grub: 同时刷新 GRUB EFI（deploy/out/grubaa64.efi.signed，须先跑
#         build-grub-efi.sh，MODS 已含 loadenv）与 ESP 菜单（tw220-grub-menu.cfg）。
#         两者都先备份再写、写后 sha256 比对。
#
# 本脚本不重启设备。物理验证（需人工）:
#   1. 桌面应用菜单出现「重启到 EwokOS」，点击弹确认框，取消无副作用
#   2. 确认后设备重启直入 EwokOS；EwokOS 里再重启回到 Ubuntu
#   3. CLI: sudo reboot ewokos 等效
# 回滚: dpkg-divert --remove --rename /usr/sbin/reboot（还原原版 reboot）;
#       rm /usr/local/bin/tw220-{grub-env.py,reboot-ewokos-gui} \
#          /usr/local/libexec/tw220-boot-flag \
#          /usr/share/applications/tw220-reboot-ewokos.desktop \
#          /etc/polkit-1/rules.d/50-tw220-boot-flag.rules
#       GRUB 回滚用 EFI/Boot/grubaa64.efi.bak.<ts>（--grub 时生成）。
set -euo pipefail
IP=${1:?usage: deploy-reboot-ewokos.sh <device-ip> [--grub]}
WITH_GRUB=${2:-}
BASE="$(cd "$(dirname "$0")/../.." && pwd)"
SRC="$BASE/deploy/reboot-ewokos"
HERE="$(cd "$(dirname "$0")" && pwd)"
RUN="$HERE/tw220-run.sh"
DEV_USER=${TW220_USER:-tw220}
DEV_PASS=${TW220_PASS:?请设置 TW220_PASS 环境变量（设备密码）}
export TW220_USER="$DEV_USER" TW220_PASS="$DEV_PASS"
command -v sshpass >/dev/null || { echo "需要 sshpass (brew install sshpass)"; exit 1; }
[ -f "$RUN" ] || { echo "缺少 $RUN"; exit 1; }

run_root() { bash "$RUN" "$1" "${2:-120}" "$IP"; }
put() {
  sshpass -p "$DEV_PASS" scp -o StrictHostKeyChecking=no -o ConnectTimeout=10 \
    "$1" "$DEV_USER@$IP:/tmp/$(basename "$1")"
}

echo "== 1/4 推送组件 =="
put "$SRC/tw220-grub-env.py"
put "$SRC/tw220-boot-flag"
put "$SRC/reboot-wrapper.sh"
put "$SRC/tw220-reboot-ewokos-gui.py"
put "$SRC/tw220-reboot-ewokos.desktop"
put "$SRC/50-tw220-boot-flag.rules"
if [ "$WITH_GRUB" = "--grub" ]; then
  [ -s "$BASE/deploy/out/grubaa64.efi.signed" ] || {
    echo "缺 deploy/out/grubaa64.efi.signed（先跑 build-grub-efi.sh）"; exit 1; }
  put "$BASE/deploy/out/grubaa64.efi.signed"
  put "$BASE/deploy/tw220-grub-menu.cfg"
fi

echo "== 2/4 安装用户态 + 初始化 grubenv =="
run_root '
set -e
install -m 0755 /tmp/tw220-grub-env.py /usr/local/bin/tw220-grub-env.py
install -m 0755 /tmp/tw220-boot-flag /usr/local/libexec/tw220-boot-flag
install -m 0755 /tmp/tw220-reboot-ewokos-gui.py /usr/local/bin/tw220-reboot-ewokos-gui
install -m 0644 /tmp/tw220-reboot-ewokos.desktop /usr/share/applications/tw220-reboot-ewokos.desktop
# polkit 免密规则按目标桌面用户生成（源文件里写的是 tw220）
sed "s/subject.user == \"tw220\"/subject.user == \"'"$DEV_USER"'\"/" \
  /tmp/50-tw220-boot-flag.rules > /etc/polkit-1/rules.d/50-tw220-boot-flag.rules
chmod 0644 /etc/polkit-1/rules.d/50-tw220-boot-flag.rules

# GUI 依赖（ubuntu-desktop-minimal 不一定带 python3-gi）
if ! python3 -c "import gi; gi.require_version(\"Gtk\",\"3.0\"); from gi.repository import Gtk" 2>/dev/null; then
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3-gi gir1.2-gtk-3.0
fi

# reboot wrapper：divert 原版（systemd 的 systemctl 符号链接）再占位。幂等。
if ! dpkg-divert --list /usr/sbin/reboot | grep -q .; then
  dpkg-divert --add --rename --divert /usr/sbin/reboot.distrib /usr/sbin/reboot
fi
install -m 0755 /tmp/reboot-wrapper.sh /usr/sbin/reboot

# ESP 必须挂着的（fstab 默认挂 /boot/efi）；grubenv 不存在才初始化
mountpoint -q /boot/efi || { echo "ERROR: ESP 未挂载在 /boot/efi"; exit 1; }
if [ ! -f /boot/efi/grubenv ]; then
  python3 - <<PYEOF
import importlib.util
spec = importlib.util.spec_from_file_location("ge", "/usr/local/bin/tw220-grub-env.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.write_entries("/boot/efi/grubenv", [])
PYEOF
  echo "grubenv 已初始化（空环境块 1024B）"
fi
' 180

if [ "$WITH_GRUB" = "--grub" ]; then
echo "== 3/4 刷新 GRUB EFI + ESP 菜单（先备份，写后校验）=="
run_root '
set -e
TS=$(date +%Y%m%d%H%M%S)
for p in /boot/efi/EFI/Boot/grubaa64.efi /boot/efi/EFI/tw220/grubaa64.efi; do
  [ -f "$p" ] && cp -a "$p" "$p.bak.$TS"
done
cp -a /boot/efi/grub.cfg /boot/efi/grub.cfg.bak.$TS
install -m 0644 /tmp/grubaa64.efi.signed /boot/efi/EFI/Boot/grubaa64.efi
install -m 0644 /tmp/grubaa64.efi.signed /boot/efi/EFI/tw220/grubaa64.efi
install -m 0644 /tmp/tw220-grub-menu.cfg /boot/efi/grub.cfg
sync
echo "--- sha256（设备侧）---"
sha256sum /boot/efi/EFI/Boot/grubaa64.efi /boot/efi/EFI/tw220/grubaa64.efi /boot/efi/grub.cfg
' 120
echo "--- sha256（宿主侧基准，应与上面一致）---"
shasum -a 256 "$BASE/deploy/out/grubaa64.efi.signed" "$BASE/deploy/tw220-grub-menu.cfg"
else
echo "== 3/4 跳过 GRUB 刷新（未加 --grub）=="
fi

echo "== 4/4 验证（不重启）=="
run_root '
set -e
echo "--- grubenv helper selftest ---"
python3 /usr/local/bin/tw220-grub-env.py --selftest
echo "--- wrapper 干跑（TW220_REBOOT_REAL=/bin/echo，不会真重启）---"
TW220_REBOOT_REAL=/bin/echo /usr/sbin/reboot
TW220_REBOOT_REAL=/bin/echo /usr/sbin/reboot -f
echo "--- 写标志 -> 读回 -> 清除（root 路径）---"
/usr/local/libexec/tw220-boot-flag ewokos
python3 /usr/local/bin/tw220-grub-env.py get /boot/efi/grubenv next_entry
/usr/local/libexec/tw220-boot-flag clear
python3 /usr/local/bin/tw220-grub-env.py list /boot/efi/grubenv
echo "(上一行无输出 = 已清除)"
echo "--- $DEV_USER 用户 pkexec 免密通路 ---"
sudo -u '"$DEV_USER"' pkexec /usr/local/libexec/tw220-boot-flag ewokos
python3 /usr/local/bin/tw220-grub-env.py get /boot/efi/grubenv next_entry
/usr/local/libexec/tw220-boot-flag clear
echo "--- 桌面项 / polkit 规则在位 ---"
ls -l /usr/share/applications/tw220-reboot-ewokos.desktop /etc/polkit-1/rules.d/50-tw220-boot-flag.rules
echo "--- divert 状态 ---"
dpkg-divert --list /usr/sbin/reboot
ls -l /usr/sbin/reboot /usr/sbin/reboot.distrib
' 120

echo "完成（未重启设备）。物理验证:"
echo "  1. 桌面应用菜单找「重启到 EwokOS」→ 点击 → 确认框选取消（应无副作用）"
echo "  2. 再点 → 确认 → 设备应重启直入 EwokOS；EwokOS 里重启应回 Ubuntu"
echo "  3. 等效 CLI: sudo reboot ewokos"
[ "$WITH_GRUB" = "--grub" ] || echo "  注意: 未刷 GRUB（--grub），设备上的旧 GRUB 无 loadenv，标志不会被消费！"