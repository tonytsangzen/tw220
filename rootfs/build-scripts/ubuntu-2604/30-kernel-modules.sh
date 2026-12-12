#!/bin/bash
# Ubuntu 26.04.1 LTS rootfs 构建 · 阶段 3：接入自编 7.2.12 内核模块
#
# 在 arm64 构建机上以 root 跑：
#   sudo bash $HOME/work/tw220/rootfs/build-scripts/ubuntu-2604/30-kernel-modules.sh
#
# 为什么保留自编内核：Ubuntu 官方内核里没有 RM69380（TW220 双 DSI AMOLED）面板驱动，
# 换官方内核内屏只能退回 simpledrm/fbdev。rootfs 与内核解耦，Ubuntu 用户态配 7.2.12 完全可行。
set -euo pipefail

ROOT=${ROOT:-/var/tmp/u2604}
MODTAR=${MODTAR:-$HOME/work/tw220/kernel/out/modules-7.2.12.tar.gz}
KVER=7.2.12
say() { printf '>> %s\n' "$*"; }

[ -d "$ROOT/etc" ] || { echo "chroot 不存在：$ROOT" >&2; exit 1; }
[ -s "$MODTAR" ] || { echo "缺模块包：$MODTAR" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || { echo "需要 root（sudo）" >&2; exit 1; }

say "铺模块 → $ROOT/usr/lib/modules/$KVER"
mkdir -p "$ROOT/usr/lib/modules"
tar -xzf "$MODTAR" -C "$ROOT/usr/lib/modules"

say "depmod（生成 modules.dep/.bin/alias）"
chroot "$ROOT" depmod -a "$KVER"

say "核对"
chroot "$ROOT" bash -c "ls /usr/lib/modules/$KVER | head -5; ls /usr/lib/modules/$KVER/kernel/drivers/net/wireless/ath/ath11k/ 2>/dev/null | head; find /usr/lib/modules/$KVER -name '*.ko*' | wc -l; grep -c . /usr/lib/modules/$KVER/modules.dep"
